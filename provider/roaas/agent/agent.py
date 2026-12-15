"""The lab agent (docs/ARCHITECTURE.md §3.3, Cloudflare version).

It opens ONE outbound WebSocket to the job API's Durable Object and keeps it open:
  cloud -> lab  {"type": "validate", "id", "order_text"}   validate a quote with the lab's own rules (Python)
                {"type": "job", "job": {...}}               a funded job to run
  lab -> cloud  {"type": "hello" | "status", "status": {...}} robot status (probe) every STATUS_EVERY_S
                {"type": "validate_result", "id", "ok", "errors", "warnings", "estimate"}
                {"type": "job_event", "job_id", "state", "detail"}
Results go up over HTTPS (PUT the encrypted telemetry, then the delivery document). Nothing in a job is executed: it
is an order, parsed and validated again against the LOCAL limits before the operator is asked.

The agent does not trust the cloud with the deal: it reads the deal's terms from Crow's operators itself, refuses a
deal whose terms do not name this order or do not match the robot it drives (rehearsal terms need the simulator,
production terms the real robot), and runs the deal's own checks on the delivery before uploading it.
"""
from __future__ import annotations

import hashlib
import json
import queue
import re
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, Optional

from .. import USER_AGENT, __version__
from ..core import policy as policies
from ..core.approval import Automatic, EmailApproved, OnHold, OnSiteJobConsole, is_local_host
from ..core.model import Cancelled, Deal, Declined, NotReady
from ..core.packaging import build_delivery, telemetry_file_of
from ..core.tasks import TaskError, parse_task
from ..robots import DEFAULT_ROBOT, get_adapter
from ..settlement import crow_checks

STATUS_EVERY_S = 10
DEADLINE_MARGIN_S = 600          # never start a run this close to the delivery deadline (as Crow's pilot bridge)
CROW_OPERATORS = "https://api.crow.direct,https://api2.crow.direct"
COMMITMENT_ID = re.compile(r"^0x[0-9a-f]{64}$")


class TooLate(RuntimeError):
    """The operator approved, but the delivery deadline is now too close: nothing was started."""


class ApprovalWithHook:
    """Wraps an approval policy. Once the operator approves, `on_approved` runs BEFORE the recorder or any motion
    starts: it may raise (TooLate) to stop the job there, or tell the cloud that the job is running."""

    def __init__(self, policy, on_approved: Callable[[], None]):
        self.policy, self.on_approved, self.name = policy, on_approved, policy.name

    def request(self, program_text: str, host: str) -> bool:
        ok = self.policy.request(program_text, host)
        if ok:
            self.on_approved()
        return ok


def crow_terms_fetcher(operators: str = CROW_OPERATORS, timeout_s: float = 20) -> Callable[[dict], dict]:
    """Reads a job's terms from Crow's operators (GET /v1/commitments/{id}/terms). Every operator that answers must
    serve the same checks; at least one must answer."""
    ops = [o.strip().rstrip("/") for o in operators.split(",") if o.strip()]

    def fetch(job: dict) -> dict:
        cid = str(job.get("commitment_id", ""))
        if not COMMITMENT_ID.match(cid):
            raise ValueError("not a commitment id")
        got, errors = [], []
        for op in ops:
            try:
                req = urllib.request.Request(f"{op}/v1/commitments/{cid}/terms",
                                             headers={"Accept": "application/json", "User-Agent": USER_AGENT})
                with urllib.request.urlopen(req, timeout=timeout_s) as r:
                    got.append(json.loads(r.read()))
            except Exception as e:  # noqa: BLE001
                errors.append(f"{op}: {e}")
        if not got:
            raise RuntimeError("no Crow operator served the terms (" + "; ".join(errors) + ")")
        if any(crow_checks.deal_checks(t) != crow_checks.deal_checks(got[0]) for t in got[1:]):
            raise RuntimeError("Crow's operators serve different checks for this deal")
        return got[0]
    return fetch


class LabAgent:
    def __init__(self, *, cloud: str, token: str, robot_info: dict, host: str, approval, signer, out_dir: Path,
                 robot_id: str = DEFAULT_ROBOT, on_duty: bool = True, log: Callable[[str], None] = print,
                 fetch_terms: Optional[Callable[[dict], dict]] = None,
                 operator_state: Optional[Callable[[], dict]] = None, policy_key=None, **connection):
        """`connection`: how to reach the device besides `host`, on top of its adapter's defaults (for the DOBOT
        CR3A: dashboard_port, feedback_port)."""
        self.cloud = cloud.rstrip("/")
        self.ws_url = self.cloud.replace("https://", "wss://", 1).replace("http://", "ws://", 1) + "/api/lab/ws"
        self.token, self.robot_info, self.host = token, robot_info, host
        self.approval, self.signer, self.out_dir = approval, signer, Path(out_dir)
        self.adapter = get_adapter(robot_id)
        if isinstance(approval, (Automatic, EmailApproved)) and not getattr(self.adapter, "unattended", False):
            raise ValueError(f"{self.adapter.model} may not run with nobody at it: approval on-site only")
        self.ports = {**self.adapter.default_connection(), **connection}
        self.on_duty, self.log = on_duty, log
        self.jobs: "queue.Queue[dict]" = queue.Queue()
        self.seen: set = set()
        self.busy = False
        self.current: Optional[str] = None      # the job being handled; the cloud fails a 'running' job that is not this
        self.fetch_terms = fetch_terms or crow_terms_fetcher()
        self.operator_state = operator_state or self._cloud_status
        self.policy_key = policy_key                # the administrator's public key (D28); policies need it
        self.policy_file = self.out_dir / "policy.json"
        if isinstance(self.approval, Automatic) and policy_key is not None and self.policy_file.exists():
            try:                                    # the last policy this lab PC accepted: no older one can replace it
                self._accept_policy(json.loads(self.policy_file.read_text(encoding="utf-8")), "saved", save=False)
            except ValueError as e:
                self.log(f"[agent] saved policy unreadable: {e}")
        self.robot_lock = threading.Lock()      # one dashboard user at a time: probe or job
        self.stop = threading.Event()
        self._ws = None
        self._said_hello = False
        self._send_lock = threading.Lock()

    # ------------------------------------------------------------------ messages
    def send(self, msg: dict) -> None:
        ws = self._ws
        if ws is None:
            return
        try:
            with self._send_lock:
                ws.send(json.dumps(msg))
        except Exception as e:  # noqa: BLE001 - the receive loop reconnects
            self.log(f"[agent] send failed: {e}")

    def event(self, job_id: str, state: str, detail: str = "") -> None:
        self.log(f"[agent] job {job_id}: {state} {detail}".rstrip())
        self.send({"type": "job_event", "job_id": job_id, "state": state, "detail": detail})

    def status(self) -> dict:
        st = {"robot": self.adapter.robot_id, "agent_version": __version__, "on_duty": self.on_duty, "busy": self.busy,
              "paused": False, "job_id": self.current, "approval": getattr(self.approval, "name", str(self.approval)),
              "policy_version": self.approval.version if isinstance(self.approval, Automatic) else None}
        if self.busy or not self.robot_lock.acquire(blocking=False):
            return dict(st, busy=True, ready=False, reason="running a job")
        try:
            p = self.adapter.probe(self.host, **self.ports)
        finally:
            self.robot_lock.release()
        return dict(st, ready=p.ready, reason=p.reason, mode=p.mode)

    def validate(self, order_text: str, quote: bool = True) -> dict:
        """The lab's rules for an order. `quote`: also the automatic-mode rules a quote must meet (at job time the
        policy decides instead, and a missing policy makes the job wait rather than refuses it). Never raises: an
        exception here would end the receive loop, so one public /api/validate could drop the agent's connection
        (bug hunt 2026-12-09, R1)."""
        try:
            return self._validate(order_text, quote)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "errors": [f"the order could not be checked ({type(e).__name__}): use plain numbers "
                                            "and plain text"], "warnings": []}

    def _validate(self, order_text: str, quote: bool) -> dict:
        if crow_checks.count_hidden(order_text)["total"]:
            # Crow's `hidden` check would reject the delivery after the run (bug hunt 2026-12-09, L3).
            return {"ok": False, "errors": ["the order contains invisible or formatting characters (for example a "
                                            "zero-width space or an emoji variation selector): use plain text"],
                    "warnings": []}
        try:
            task, warnings = parse_task(order_text.encode("utf-8"))
        except TaskError as e:
            return {"ok": False, "errors": e.errors, "warnings": []}
        if task.robot != self.adapter.robot_id:
            return {"ok": False, "errors": [f"this lab runs {self.adapter.robot_id}, not {task.robot}"], "warnings": []}
        pub, lab = self.adapter.validate(task), self.adapter.validate(task, self.robot_info)
        errors = pub.errors + [e for e in lab.errors if e not in pub.errors]
        if errors:
            return {"ok": False, "errors": errors, "warnings": warnings + pub.warnings}
        if quote and isinstance(self.approval, (Automatic, EmailApproved)) and self.approval.quote_error(task):
            return {"ok": False, "errors": [self.approval.quote_error(task)], "warnings": warnings + pub.warnings}
        est = self.adapter.estimate(task, self.robot_info)
        return {"ok": True, "errors": [], "warnings": warnings + pub.warnings,
                "estimate": {"motion_s": est.motion_s, "motion_upper_s": est.motion_upper_s,
                             "recording_upper_s": est.recording_upper_s, "segments": est.segments}}

    def _accept_policy(self, signed, source: str, save: bool = True) -> bool:
        """Verify a signed policy (D28) and use it when it is newer than the one in use."""
        if not isinstance(self.approval, Automatic):
            return False
        if self.policy_key is None:
            self.log("[agent] policy ignored: no administrator public key (--policy-key)")
            return False
        try:
            p = policies.verify(signed, self.policy_key, robot=self.adapter.robot_id, newer_than=self.approval.version)
        except policies.PolicyError as e:
            if "not newer" not in str(e):             # the same policy again is normal on every reconnect
                self.log(f"[agent] policy from the {source} REFUSED: {e}")
            return False
        self.approval.apply(p)
        if save:
            self.policy_file.parent.mkdir(parents=True, exist_ok=True)
            self.policy_file.write_text(policies.dumps(signed), encoding="utf-8")
        self.log(f"[agent] {policies.describe(p)} (from the {source}, signature verified)")
        return True

    def _cloud_status(self) -> dict:
        req = urllib.request.Request(self.cloud + "/api/status", headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read())

    def _hold_reason(self) -> str:
        """Why the operator's switches stop a job now ('' when on duty and not paused). Unreadable means stop."""
        try:
            st = self.operator_state()
        except Exception as e:  # noqa: BLE001
            return f"the operator's state is unreadable ({e})"
        if not st.get("on_duty"):
            return "the operator is off duty"
        if st.get("paused"):
            return "the operator paused the lab"
        return ""

    # ------------------------------------------------------------------ HTTPS uploads
    def put(self, path: str, data: bytes, content_type: str) -> dict:
        req = urllib.request.Request(self.cloud + path, data=data, method="PUT",
                                     headers={"Authorization": f"Bearer {self.token}", "Content-Type": content_type,
                                              "User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"PUT {path}: {e.code} {e.read()[:300]!r}") from None

    # ------------------------------------------------------------------ one job
    def run_job(self, job: dict) -> None:
        self.current = job["id"]
        try:
            self._run_job(job)
        finally:
            self.current = None

    def _run_job(self, job: dict) -> None:
        jid = job["id"]
        self.event(jid, "claimed")
        raw = job["scope"]["orderText"].encode("utf-8")
        try:
            task, _ = parse_task(raw)
        except TaskError as e:
            return self.event(jid, "declined", "order does not parse: " + "; ".join(e.errors))
        v = self.validate(job["scope"]["orderText"], quote=False)
        if not v["ok"]:
            return self.event(jid, "declined", "rejected by the lab's limits: " + "; ".join(v["errors"]))

        # The deal's terms, read from Crow (not from the cloud): they must name this order and suit this robot.
        try:
            terms = self.fetch_terms(job)
            checks = crow_checks.deal_checks(terms)
        except Exception as e:  # noqa: BLE001
            return self.event(jid, "failed", f"could not read the deal's terms from Crow: {e}")
        t = terms.get("terms", terms)
        if hashlib.sha256(raw).hexdigest() not in str((t.get("deliverable") or {}).get("description", "")):
            return self.event(jid, "declined", "the deal's terms do not name this order (orderSha256)")
        simulator = is_local_host(self.host)
        wants = crow_checks.accepts_simulator(checks)
        if wants is None:
            return self.event(jid, "declined", "the deal's terms do not say whether a simulator run is accepted")
        if wants != simulator:
            return self.event(jid, "declined", "rehearsal terms (simulator only) but this agent drives the real robot"
                              if wants else "production terms (real robot only) but this agent drives the simulator")
        auto = self.approval if isinstance(self.approval, Automatic) else None
        if auto:
            b = t.get("buyer")
            buyer = b if isinstance(b, str) else (b or {}).get("address", "")       # from Crow's terms, not the cloud
            refused = auto.refuse(task, buyer)
            if refused and refused[0] == "hold":
                self.seen.discard(jid)                    # sent again with the policy, or on resume
                return self.event(jid, "awaiting_approval", f"on hold: {refused[1]}")
            if refused:
                return self.event(jid, *refused)
            hold = self._hold_reason()
            if hold:
                self.seen.discard(jid)                    # sent again when the operator opens or resumes
                return self.event(jid, "awaiting_approval", f"on hold: {hold}; it starts when the operator resumes")
        email = self.approval if isinstance(self.approval, EmailApproved) else None
        if email:
            err = email.quote_error(task)
            if err:
                return self.event(jid, "declined", "approval by email: " + err)
            if not email.approved(job):
                self.seen.discard(jid)                    # sent again, marked approved, when the operator clicks
                return self.event(jid, "awaiting_approval", "waiting for the operator's approval by email")
            hold = self._hold_reason()
            if hold:
                self.seen.discard(jid)
                return self.event(jid, "awaiting_approval", f"on hold: {hold}; it starts when the operator resumes")

        upper_s = v["estimate"]["recording_upper_s"]
        left_s = job["deliver_by_ms"] / 1000 - time.time()
        if left_s < upper_s + DEADLINE_MARGIN_S:
            return self.event(jid, "failed", f"too close to the delivery deadline ({left_s:.0f} s left)")
        self.event(jid, "awaiting_approval")
        policy = self.approval
        if policy == "on-site-job":                 # the operator approves THIS job at the robot (ENABLE <code>)
            header = (f"  job {jid}   commitment {job['commitment_id'][:18]}…   buyer {job.get('buyer') or '?'}\n"
                      f"  deliver before {time.strftime('%Y-%m-%d %H:%M', time.localtime(job['deliver_by_ms'] / 1000))}")
            policy = OnSiteJobConsole(jid, header)

        def approved() -> None:
            # Checked again once the operator answers, who may do so hours later. Nothing has started yet.
            left = job["deliver_by_ms"] / 1000 - time.time()
            if left < upper_s + DEADLINE_MARGIN_S:
                raise TooLate(f"approved with {left:.0f} s left before the delivery deadline: too late to run")
            if auto or email:
                hold = self._hold_reason()                # checked again after the warning: a pause wins
                if hold:
                    raise OnHold(hold)
            if auto:
                auto.record_run()
            self.event(jid, "running")

        approval = ApprovalWithHook(policy, approved)
        deal = Deal(settlement="crow", commitment_id=job["commitment_id"], buyer=job.get("buyer"), job_id=jid)
        self.robot_lock.acquire()
        self.busy = True
        try:
            ep = self.adapter.execute(task, host=self.host, robot_info=self.robot_info, approval=approval,
                                      signer=self.signer, out_dir=self.out_dir, deal=deal, **self.ports)
        except NotReady as e:
            return self.event(jid, "failed", f"robot not ready: {e}")
        except TooLate as e:
            return self.event(jid, "failed", f"{e}; nothing moved")
        except OnHold as e:
            self.seen.discard(jid)
            return self.event(jid, "awaiting_approval", f"on hold: {e}; nothing moved; it starts when the operator resumes")
        except Declined as e:
            return self.event(jid, "declined", str(e))
        except Cancelled:
            return self.event(jid, "failed", "left for later by the operator: `roaas ops retry " + jid + "` asks again")
        except Exception as e:  # noqa: BLE001
            return self.event(jid, "failed", f"run error: {e}")
        finally:
            self.busy = False
            self.robot_lock.release()
        if ep.status != "completed":
            return self.event(jid, "failed", f"run aborted: {ep.abort_reason}")
        results = self.adapter.verify_episode_dir(ep.path, raw)
        bad = [r.line().strip() for r in results if not r.ok]
        if bad:
            return self.event(jid, "failed", "episode not valid: " + "; ".join(bad[:5]))
        try:
            doc, ciphertext = build_delivery(ep.path, telemetry_url=job["telemetry_url"],
                                            telemetry_file=telemetry_file_of(self.adapter))
        except Exception as e:  # noqa: BLE001
            return self.event(jid, "failed", f"packaging failed: {e}")
        # The deal's own checks, here, before anything is uploaded: a delivery Crow would refuse stays in the lab.
        verdict = crow_checks.evaluate(checks, doc)
        for r in verdict:
            self.log("[agent]" + r.line())
        refused = crow_checks.blocking(checks, verdict)
        if refused:
            return self.event(jid, "failed", "the deal's checks would refuse this delivery, so it was not uploaded: "
                              + "; ".join(r.line().strip() for r in refused[:5]))
        try:
            self.put(f"/api/lab/jobs/{jid}/telemetry", ciphertext, "application/octet-stream")
            self.put(f"/api/lab/jobs/{jid}/episode", doc, "application/json")
        except Exception as e:  # noqa: BLE001
            return self.event(jid, "failed", f"upload failed: {e}")
        self.log(f"[agent] job {jid}: delivered to the cloud ({len(doc) // 1024} KB), episode {ep.path}")

    def _worker(self) -> None:
        while not self.stop.is_set():
            try:
                job = self.jobs.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                self.run_job(job)
            except Exception as e:  # noqa: BLE001
                self.log(f"[agent] job {job.get('id')} crashed: {e}")
                self.event(str(job.get("id")), "failed", f"lab agent error: {e}")
            self.send({"type": "status", "status": self.status()})

    def _status_loop(self) -> None:
        while not self.stop.wait(STATUS_EVERY_S):
            self.send({"type": "status", "status": self.status()})

    # ------------------------------------------------------------------ main loop
    def run(self, connect=None) -> None:
        """Connect, reconnect with backoff, and serve until stop is set (Ctrl+C)."""
        if connect is None:
            from websockets.sync.client import connect
        threading.Thread(target=self._worker, daemon=True).start()
        threading.Thread(target=self._status_loop, daemon=True).start()
        backoff = 1
        while not self.stop.is_set():
            try:
                with connect(self.ws_url, additional_headers={"Authorization": f"Bearer {self.token}"},
                             open_timeout=10, max_size=2 ** 20) as ws:
                    self._ws, backoff = ws, 1
                    self.log(f"[agent] connected to {self.ws_url}")
                    # `fresh` only on this process's first connection: a reconnect must not undo `roaas ops close`
                    self.send({"type": "hello", "status": self.status(), "fresh": not self._said_hello})
                    self._said_hello = True
                    while not self.stop.is_set():
                        try:
                            raw = ws.recv(timeout=1)
                        except TimeoutError:
                            continue
                        self._handle(json.loads(raw))
            except Exception as e:  # noqa: BLE001
                if self.stop.is_set():
                    break
                self.log(f"[agent] connection lost ({e}); retrying in {backoff} s")
            finally:
                self._ws = None
            self.stop.wait(backoff)
            backoff = min(backoff * 2, 60)

    def _handle(self, m: dict) -> None:
        if m.get("type") == "validate":
            text = str(m.get("order_text", ""))
            r = self.validate(text)
            self.send(dict(r, type="validate_result", id=m.get("id")))
            self.log(f"[agent] order check (a quote or a public validation): {_order_line(text)}: "
                     + ("OK" if r["ok"] else "refused: " + "; ".join(r["errors"])[:200]))
        elif m.get("type") == "policy":
            if self._accept_policy(m.get("signed"), "cloud"):
                self.send({"type": "status", "status": self.status()})
        elif m.get("type") == "job":
            job = m["job"]
            if job["id"] in self.seen and not m.get("retry"):
                return
            self.seen.add(job["id"])
            self.log(f"[agent] new job {job['id']} for commitment {job['commitment_id'][:18]}…")
            self.jobs.put(job)


def _order_line(order_text: str) -> str:
    """One line about an order for the agent's window: id, task, waypoints, speed."""
    try:
        o = json.loads(order_text)
        params = o.get("params", o)
        wps = params.get("waypoints")
        return (f"{str(o.get('order_id', '?'))[:40]}, {o.get('task', 'legacy order')}"
                + (f", {len(wps)} waypoints" if isinstance(wps, list) else "")
                + (f", speed {params['speed_factor']}%" if "speed_factor" in params else ""))
    except Exception:
        return "unreadable order"
