"""The lab agent (docs/ARCHITECTURE.md §3.3, Cloudflare version).

It opens ONE outbound WebSocket to the job API's Durable Object and keeps it open:
  cloud -> lab  {"type": "validate", "id", "order_text"}   validate a quote with the lab's own rules (Python)
                {"type": "job", "job": {...}}               a funded job to run
                {"type": "cancel", "job_id"}                the operator declined it: do not start it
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
import os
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
from ..core import signing
from ..core.model import Cancelled, Deal, Declined, NotReady
from ..core.packaging import build_delivery, telemetry_file_of
from ..core.tasks import TaskError, parse_task
from ..robots import DEFAULT_ROBOT, get_adapter
from ..settlement import crow_checks

STATUS_EVERY_S = 10
DEADLINE_MARGIN_S = 600          # never start a run this close to the delivery deadline (as Crow's pilot bridge)
CROW_OPERATORS = "https://api.crow.direct,https://api2.crow.direct"
COMMITMENT_ID = re.compile(r"^0x[0-9a-f]{64}$")
UPLOAD_WAITS_S = (5, 15, 30, 60, 120, 240)       # between the tries of an upload: about 8 minutes of a bad network
PARK_S = 60                      # a job held only because the operator's state was unreadable is tried again after this
LEDGER_DAYS = 30


class UploadRefused(RuntimeError):
    """The job API read the upload and refuses it: sending it again changes nothing."""


class StateUnreadable(OnHold):
    """On hold only because the operator's switches could not be read: tried again without waiting for the cloud."""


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
        # Jobs, shared by the connection thread and the worker, under _jobs_lock (bug hunt 2026-12-09, S2, S3, Q2):
        self._jobs_lock = threading.RLock()
        self.seen: set = set()                  # taken once: sent again without `retry`, they are not run again
        self.held: dict = {}                    # in hand now, queued or being handled: id -> the newest message of it
        self.cancelled: set = set()             # in hand, but declined by the operator meanwhile
        self.parked: dict = {}                  # id -> (when to try again, job): the operator's state was unreadable
        self._retried: dict = {}                # id -> the operator's last retry we took (`retry_at`): taken once
        self._last: dict = {}                   # id -> the last event sent about it, said again if the cloud missed it
        self._unsent: list = []                 # events of the time without a connection, sent on the next one
        self.state_retries_s = (2, 5)
        self.upload_waits_s = UPLOAD_WAITS_S
        self.busy = False
        self.current: Optional[str] = None      # the job being handled; the cloud fails a 'running' job that is not this
        self.fetch_terms = fetch_terms or crow_terms_fetcher()
        self.operator_state = operator_state or self._cloud_status
        self.policy_key = policy_key                # the administrator's public key (D28); policies need it
        self.policy_file = self.out_dir / "policy.json"
        self.ledger_file = self.out_dir / "started-jobs.json"
        self.ledger = self._read_ledger()           # jobs whose run this lab PC started, across restarts (L4, L5)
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
        """To the cloud, now. A job's event that cannot go now is kept for the next connection (L4); the rest is not
        worth keeping (a status is sent every few seconds)."""
        with self._send_lock:
            if self._ws is not None:
                try:
                    self._ws.send(json.dumps(msg))
                    return
                except Exception as e:  # noqa: BLE001 - the receive loop reconnects
                    self.log(f"[agent] send failed: {e}")
            if msg.get("type") == "job_event":
                self._unsent.append(msg)

    def _attach(self, ws) -> None:
        """Use a new connection: first what the cloud missed, in order, so that its state of each job is right before
        our hello (which fails the 'running' jobs we do not have in hand)."""
        with self._send_lock:
            while self._unsent:
                ws.send(json.dumps(self._unsent[0]))
                self._unsent.pop(0)
            self._ws = ws

    def event(self, job_id: str, state: str, detail: str = "") -> None:
        self.log(f"[agent] job {job_id}: {state} {detail}".rstrip())
        msg = {"type": "job_event", "job_id": job_id, "state": state, "detail": detail}
        self._last[job_id] = msg
        self.send(msg)

    def _end(self, job_id: str, state: str, detail: str = "") -> None:
        """The job's last event: it is no longer in hand, so a retry may send it again."""
        with self._jobs_lock:
            self.held.pop(job_id, None)
        self.event(job_id, state, detail)

    def _hold(self, job: dict, detail: str, again: bool = False) -> None:
        """The job waits and is given back: the cloud sends it again (on resume, on the operator's approval, on our next
        connection). `again`: we also try it ourselves in PARK_S, since the cloud does not know that we waited (Q3)."""
        with self._jobs_lock:
            self.seen.discard(job["id"])
            self.held.pop(job["id"], None)
            if again:
                self.parked[job["id"]] = (time.monotonic() + PARK_S, job)
        self.event(job["id"], "awaiting_approval", detail)

    # ------------------------------------------------------------------ the runs this lab PC started
    def _read_ledger(self) -> dict:
        try:
            d = json.loads(self.ledger_file.read_text(encoding="utf-8"))
            return {k: v for k, v in d.items() if isinstance(v, dict) and v.get("at", 0) > time.time() - LEDGER_DAYS * 86400}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, AttributeError) as e:
            self.log(f"[agent] {self.ledger_file.name} unreadable ({e}): a job cut by the last restart may be asked again")
            return {}

    def _write_ledger(self, job_id: str, run: bool = True, episode: Optional[str] = None) -> None:
        """On disk before anything moves: raises when it cannot be written, and then nothing starts. `run`: a run of
        this job started, so no restart starts it again. `episode`: the folder of a good recording that still has to
        reach the cloud."""
        self.ledger[job_id] = {"at": int(time.time()), "run": run, "retry": self._retried.get(job_id), "episode": episode}
        self.ledger_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.ledger_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.ledger), encoding="utf-8")
        os.replace(tmp, self.ledger_file)

    def status(self) -> dict:
        st = {"robot": self.adapter.robot_id, "agent_version": __version__, "on_duty": self.on_duty, "busy": self.busy,
              "paused": False, "job_id": self.current, "held": list(self.held), "approval": getattr(self.approval, "name", str(self.approval)),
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

    def _check_switches(self, retry: bool = True) -> None:
        """Raise OnHold when the operator is off duty or has paused the lab. Unreadable means stop too, after a few
        tries (`retry`; none after the warning: the arm must not start long after it)."""
        for wait in (*(self.state_retries_s if retry else ()), None):
            try:
                st = self.operator_state()
                break
            except Exception as e:  # noqa: BLE001
                if wait is None:
                    raise StateUnreadable(f"the operator's state is unreadable ({e})") from None
                self.stop.wait(wait)
        if not st.get("on_duty"):
            raise OnHold("the operator is off duty")
        if st.get("paused"):
            raise OnHold("the operator paused the lab")

    def _on_hold(self, job: dict, e: OnHold, moved: str = "") -> None:
        again = isinstance(e, StateUnreadable)
        self._hold(job, f"on hold: {e}; {moved}it starts when " + (f"the state can be read (tried again in {PARK_S} s)" if again
                                                                 else "the operator resumes"), again=again)

    # ------------------------------------------------------------------ HTTPS uploads
    def put(self, path: str, data: bytes, content_type: str) -> dict:
        req = urllib.request.Request(self.cloud + path, data=data, method="PUT",
                                     headers={"Authorization": f"Bearer {self.token}", "Content-Type": content_type,
                                              "User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            kind = UploadRefused if 400 <= e.code < 500 and e.code not in (408, 429) else RuntimeError
            raise kind(f"PUT {path}: {e.code} {e.read()[:300]!r}") from None

    def _upload(self, path: str, data: bytes, content_type: str) -> None:
        """`put`, again after each of upload_waits_s: a lost connection must not cost a run (L5)."""
        for wait in (*self.upload_waits_s, None):
            try:
                self.put(path, data, content_type)
                return
            except UploadRefused:
                raise
            except Exception as e:  # noqa: BLE001
                if wait is None or self.stop.is_set():
                    raise
                self.log(f"[agent] upload failed ({e}); again in {wait} s")
                self.stop.wait(wait)

    # ------------------------------------------------------------------ one job
    def run_job(self, job: dict) -> None:
        self.current = job["id"]
        try:
            self._run_job(job)
        finally:
            with self._jobs_lock:
                self.held.pop(job["id"], None)
                self.cancelled.discard(job["id"])
            self.current = None

    def _run_job(self, job: dict) -> None:
        jid = job["id"]
        if jid in self.cancelled:
            return self._end(jid, "declined", "declined by the operator before it started")
        self.event(jid, "claimed")
        raw = job["scope"]["orderText"].encode("utf-8")
        try:
            task, _ = parse_task(raw)
        except TaskError as e:
            return self._end(jid, "declined", "order does not parse: " + "; ".join(e.errors))
        v = self.validate(job["scope"]["orderText"], quote=False)
        if not v["ok"]:
            return self._end(jid, "declined", "rejected by the lab's limits: " + "; ".join(v["errors"]))

        # The deal's terms, read from Crow (not from the cloud): they must name this order and suit this robot.
        try:
            terms = self.fetch_terms(job)
            checks = crow_checks.deal_checks(terms)
        except Exception as e:  # noqa: BLE001
            return self._end(jid, "failed", f"could not read the deal's terms from Crow: {e}")
        t = terms.get("terms", terms)
        if hashlib.sha256(raw).hexdigest() not in str((t.get("deliverable") or {}).get("description", "")):
            return self._end(jid, "declined", "the deal's terms do not name this order (orderSha256)")
        simulator = is_local_host(self.host)
        wants = crow_checks.accepts_simulator(checks)
        if wants is None:
            return self._end(jid, "declined", "the deal's terms do not say whether a simulator run is accepted")
        if wants != simulator:
            return self._end(jid, "declined", "rehearsal terms (simulator only) but this agent drives the real robot"
                             if wants else "production terms (real robot only) but this agent drives the simulator")
        # A missing or moved key folder makes a new key silently, and every delivery would then fail the deal's
        # signature check after the run (L6).
        pinned, ours = crow_checks.pinned_keys(checks), signing.fingerprint(self.signer.public_key())
        if pinned and ours not in pinned:
            return self._end(jid, "failed", f"this lab PC signs with key {ours[:16]}…, but the deal wants {sorted(pinned)[0][:16]}…: "
                             "nothing ran. Is the key folder (--keys-dir) the right one? Then `roaas ops retry`")
        recorded = self.ledger.get(jid, {}).get("episode")
        if recorded and (self.out_dir / recorded).is_dir():     # the run is done and good: only its upload failed
            self.log(f"[agent] job {jid}: already recorded in {recorded}: uploading it, no new run")
            return self._deliver(job, raw, checks, self.out_dir / recorded)
        auto = self.approval if isinstance(self.approval, Automatic) else None
        if auto:
            b = t.get("buyer")
            buyer = b if isinstance(b, str) else (b or {}).get("address", "")       # from Crow's terms, not the cloud
            refused = auto.refuse(task, buyer)
            if refused and refused[0] == "hold":
                return self._hold(job, f"on hold: {refused[1]}")          # sent again with the policy, or on resume
            if refused:
                return self._end(jid, *refused)
        email = self.approval if isinstance(self.approval, EmailApproved) else None
        if email:
            err = email.quote_error(task)
            if err:
                return self._end(jid, "declined", "approval by email: " + err)
            with self._jobs_lock:                         # with _take: an approval that arrives now is not lost (Q2)
                job = self.held.get(jid, job)
                waiting = not email.approved(job)
                if waiting:
                    self._hold(job, "waiting for the operator's approval by email")
            if waiting:                                   # sent again, marked approved, when the operator clicks
                return
        if auto or email:
            try:
                self._check_switches()
            except OnHold as e:
                return self._on_hold(job, e)

        upper_s = v["estimate"]["recording_upper_s"]
        left_s = job["deliver_by_ms"] / 1000 - time.time()
        if left_s < upper_s + DEADLINE_MARGIN_S:
            return self._end(jid, "failed", f"too close to the delivery deadline ({left_s:.0f} s left)")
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
                self._check_switches(retry=False)         # checked again after the warning: a pause wins
            if jid in self.cancelled:
                raise Declined("declined by the operator with `roaas ops decline` or from the email; nothing moved")
            self._write_ledger(jid)                       # from here on a restart does not start this job again (L4)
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
            return self._end(jid, "failed", f"robot not ready: {e}")
        except TooLate as e:
            return self._end(jid, "failed", f"{e}; nothing moved")
        except OnHold as e:
            return self._on_hold(job, e, "nothing moved; ")
        except Declined as e:
            return self._end(jid, "declined", str(e))
        except Cancelled:
            return self._end(jid, "failed", "left for later by the operator: `roaas ops retry " + jid + "` asks again")
        except Exception as e:  # noqa: BLE001
            return self._end(jid, "failed", f"run error: {e}")
        finally:
            self.busy = False
            self.robot_lock.release()
        if ep.status != "completed":
            return self._end(jid, "failed", f"run aborted: {ep.abort_reason}")
        self._deliver(job, raw, checks, Path(ep.path))

    def _deliver(self, job: dict, raw: bytes, checks: list, episode: Path) -> None:
        """Check a recorded run, package it and upload it. If only the upload fails, the recording is remembered:
        `roaas ops retry` then uploads it again without moving the robot."""
        jid = job["id"]
        self.ledger.get(jid, {}).pop("episode", None)     # not remembered as good until it is
        results = self.adapter.verify_episode_dir(episode, raw)
        bad = [r.line().strip() for r in results if not r.ok]
        if bad:
            return self._end(jid, "failed", "episode not valid: " + "; ".join(bad[:5]))
        try:
            doc, ciphertext = build_delivery(episode, telemetry_url=job["telemetry_url"],
                                            telemetry_file=telemetry_file_of(self.adapter))
        except Exception as e:  # noqa: BLE001
            return self._end(jid, "failed", f"packaging failed: {e}")
        # The deal's own checks, here, before anything is uploaded: a delivery Crow would refuse stays in the lab.
        verdict = crow_checks.evaluate(checks, doc)
        for r in verdict:
            self.log("[agent]" + r.line())
        refused = crow_checks.blocking(checks, verdict)
        if refused:
            return self._end(jid, "failed", "the deal's checks would refuse this delivery, so it was not uploaded: "
                             + "; ".join(r.line().strip() for r in refused[:5]))
        try:
            self._write_ledger(jid, episode=episode.name)
        except OSError as e:                              # only a later retry needs it: go on and upload
            self.log(f"[agent] job {jid}: could not note its recording ({e})")
        try:
            self._upload(f"/api/lab/jobs/{jid}/telemetry", ciphertext, "application/octet-stream")
            self._upload(f"/api/lab/jobs/{jid}/episode", doc, "application/json")
        except Exception as e:  # noqa: BLE001
            return self._end(jid, "failed", f"upload failed: {e}. The recording is good and kept: `roaas ops retry {jid}` "
                             "uploads it again, without a new run")
        self.log(f"[agent] job {jid}: delivered to the cloud ({len(doc) // 1024} KB), episode {episode}")

    def _worker(self) -> None:
        while not self.stop.is_set():
            try:
                job = self.jobs.get(timeout=0.5)
            except queue.Empty:
                self._unpark()
                continue
            try:
                self.run_job(self.held.get(job["id"], job))     # the newest message: it may be approved by now
            except Exception as e:  # noqa: BLE001
                self.log(f"[agent] job {job.get('id')} crashed: {e}")
                self._end(str(job.get("id")), "failed", f"lab agent error: {e}")
            self.send({"type": "status", "status": self.status()})

    def _unpark(self) -> None:
        with self._jobs_lock:
            due = [self.parked.pop(jid)[1] for jid, (when, _) in list(self.parked.items()) if when <= time.monotonic()]
        for job in due:
            self._take(job)

    def _take(self, job: dict, retry: bool = False) -> None:
        """A job from the cloud: queued once. One already in hand is never queued twice, also on a retry (S2)."""
        jid, asked = job["id"], job.get("retry_at")
        with self._jobs_lock:
            if retry and asked is not None:
                if asked == self._retried.get(jid, self.ledger.get(jid, {}).get("retry")):
                    retry = False                           # the same request again, after a reconnect or a restart
                self._retried[jid] = asked
            last, interrupted = self._last.get(jid), False
            if jid in self.held:
                if EmailApproved.approved(job):
                    self.held[jid] = job                    # the approval of a job already queued here (Q2)
                if retry and jid in self.cancelled:
                    self.cancelled.discard(jid)             # declined, then wanted again, before we got to it
                    self.log(f"[agent] job {jid}: wanted again by the operator")
            elif jid not in self.seen or retry:
                noted = self.ledger.get(jid)
                interrupted = bool(noted and noted.get("run")) and jid not in self.seen and not retry
                if noted and retry:                         # wanted again: a restart from here on may start it
                    try:
                        self._write_ledger(jid, run=False, episode=noted.get("episode"))
                    except OSError as e:
                        self.log(f"[agent] job {jid}: could not note the retry ({e})")
                self.seen.add(jid)
                self.parked.pop(jid, None)
                self.cancelled.discard(jid)
                if not interrupted:
                    self._last.pop(jid, None)
                    self.held[jid] = job
                    self.log(f"[agent] new job {jid} for commitment {job['commitment_id'][:18]}…")
                    self.jobs.put(job)
                    return
        if interrupted:                                     # the run started before this process did
            self.event(jid, "failed", "interrupted: the lab agent stopped during this job's run. Nothing is run again by "
                       "itself; `roaas ops retry` asks for it again")
        elif last and last["state"] != job.get("state"):    # the cloud missed what we said about it (L4)
            self.send(last)

    def _cancel(self, jid: str) -> None:
        with self._jobs_lock:
            self.parked.pop(jid, None)
            if jid not in self.held:
                return
            self.cancelled.add(jid)
        self.log(f"[agent] job {jid}: declined by the operator" + ("; the robot is already running it: the emergency stop, or "
                 "Ctrl+C here, stops it" if self._last.get(jid, {}).get("state") == "running" else ": it will not start"))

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
                    self._attach(ws)
                    backoff = 1
                    self.log(f"[agent] connected to {self.ws_url}")
                    # `fresh` only on this process's first connection: a reconnect must not undo `roaas ops close`
                    self.send({"type": "hello", "status": self.status(), "fresh": not self._said_hello})
                    self._said_hello = True
                    try:
                        while not self.stop.is_set():
                            try:
                                raw = ws.recv(timeout=1)
                            except TimeoutError:
                                continue
                            self._handle(json.loads(raw))
                    except KeyboardInterrupt:
                        # The robot first: closing the connection can take 10 s when the network is down. Then a
                        # normal close, which tells the cloud that this stop is on purpose.
                        self.stop.set()
                        self.adapter.halt()
                        ws.close(1000, "stopped by the operator")
                        raise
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
            what = {"quote": "a quote", "validation": "a public validation"}.get(m.get("kind"), "a quote or a public validation")
            self.log(f"[agent] order check ({what}): {_order_line(text)}: "
                     + ("OK" if r["ok"] else "refused: " + "; ".join(r["errors"])[:200]))
        elif m.get("type") == "policy":
            if self._accept_policy(m.get("signed"), "cloud"):
                self.send({"type": "status", "status": self.status()})
        elif m.get("type") == "job":
            self._take(m["job"], retry=bool(m.get("retry")))
        elif m.get("type") == "cancel":
            self._cancel(str(m.get("job_id", "")))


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
