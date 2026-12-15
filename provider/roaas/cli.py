"""ROaaS command line (phase 3: lab-side commands; queue and agent commands come in phases 5-6).

  roaas validate ORDER [--limits FILE]          parse, validate, estimate, print the program
  roaas probe --host IP                         read-only robot status (ready = disabled, no alarm)
  roaas run ORDER --robot-info FILE [--host IP --live] [--crow-delivery]
                                                manual path: approve, run, record, sign, verify, zip
  roaas verify-delivery DOC [--order FILE --fingerprint HEX --telemetry FILE]
  roaas offers build --fingerprint HEX [--job-api URL --payout 0x.. --pricing FILE --out DIR]
                                                Crow deal template, seller adapter config, offer catalogue
  roaas scope ORDER                             the Crow scope a buyer sends for this order
  roaas terms ORDER --template FILE             the filled deal terms for this order (for check-delivery.ts)
  roaas agent --cloud URL --robot-info FILE [--host IP --live]
                                                the lab agent: connects out to the job API, runs approved jobs
  roaas ops status|queue|open|close|pause|resume|retry JOB|decline JOB --cloud URL
                                                the operator's commands (ROAAS_LAB_TOKEN in the environment)

Moving a robot that is not on this machine needs --live, and then the operator types ENABLE.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path

from . import USER_AGENT
from .core import approval as approvals
from .core import console
from .core.model import Cancelled, Deal, NotReady
from .core.packaging import build_delivery, telemetry_file_of
from .core.tasks import TaskError, parse_task
from .core.verify import verify_delivery
from .robots import DEFAULT_ROBOT, get_adapter


def _load_task(path):
    try:
        task, warnings = parse_task(Path(path).read_bytes())
    except TaskError as e:
        sys.exit("Order REJECTED:\n  " + "\n  ".join(e.errors))
    for w in warnings:
        print(f"  WARNING  {w}")
    return task


def cmd_validate(a):
    task = _load_task(a.order)
    adapter = get_adapter(task.robot)
    limits = json.loads(Path(a.limits).read_text()) if a.limits else None
    v = adapter.validate(task, limits)
    for w in v.warnings:
        print(f"  WARNING  {w}")
    for e in v.errors:
        print(f"  ERROR    {e}")
    if not v.ok:
        sys.exit("\nThe order will be REJECTED.")
    print(f"Order {task.order_id} OK ({task.robot} / {task.task})")
    print(adapter.plan_text(task, limits))
    est = adapter.estimate(task, limits)
    print(f"  recording at most ~{est.recording_upper_s:.0f} s")


def _connection(adapter, a) -> dict:
    """How to reach the device: the adapter's defaults, then --connection NAME=VALUE, then the DOBOT's port flags."""
    conn = dict(adapter.default_connection())
    for item in getattr(a, "connection", None) or []:
        name, sep, value = item.partition("=")
        if not sep or not name.strip():
            sys.exit(f"--connection {item!r}: write NAME=VALUE")
        value = value.strip()
        conn[name.strip().replace("-", "_")] = int(value) if value.isdigit() else value
    for name in ("dashboard_port", "feedback_port"):
        if getattr(a, name, None) is not None:
            conn[name] = getattr(a, name)
    return conn


def _connection_args(p, feedback: bool = True) -> None:
    p.add_argument("--connection", action="append", metavar="NAME=VALUE",
                   help="how to reach the device besides --host (repeatable), e.g. dashboard_port=29999")
    p.add_argument("--dashboard-port", type=int, help="DOBOT: the dashboard port (default 29999)")
    if feedback:
        p.add_argument("--feedback-port", type=int, help="DOBOT: the feedback port (default 30004)")


def cmd_probe(a):
    adapter = get_adapter(a.robot)
    st = adapter.probe(a.host, **_connection(adapter, a))
    print(json.dumps(st.__dict__, indent=2))
    sys.exit(0 if st.ready else 1)


def cmd_run(a):
    from .core import signing
    from .settlement.manual import package_zip

    task = _load_task(a.order)
    adapter = get_adapter(task.robot)
    info = json.loads(Path(a.robot_info).read_text(encoding="utf-8"))
    local = approvals.is_local_host(a.host)
    if not local and not a.live:
        sys.exit("Non-local host: add --live to move a real robot (and stay next to the emergency stop).")
    if local and a.live:
        sys.exit("--live is for the real robot; the simulator on this machine runs without it.")
    policy = approvals.OnSiteConsole() if a.live else approvals.SimulatorOnly()
    signer = signing.make_signer(a.signer, a.keys_dir)
    try:
        ep = adapter.execute(task, host=a.host, robot_info=info, approval=policy, signer=signer,
                             out_dir=Path(a.out), deal=Deal(settlement="manual"), **_connection(adapter, a))
    except (NotReady, Cancelled, ValueError) as e:
        sys.exit(f"[run] {type(e).__name__}: {e}")
    print("\n[verify]")
    results = adapter.verify_episode_dir(ep.path, task.raw)
    for r in results:
        print(r.line())
    if ep.status != "completed" or not all(r.ok for r in results):
        sys.exit(f"[deliver] NOT packaged: the episode is not valid ({ep.path})")
    z = package_zip(ep.path, Path(a.deliveries))
    print(f"\n[deliver] {z}")
    if a.crow_delivery:
        doc, ct = build_delivery(ep.path, telemetry_url=a.telemetry_url or f"file:{ep.path.name}.telemetry.enc",
                                 available_until=(dt.date.today() + dt.timedelta(days=30)).isoformat(),
                                 telemetry_file=telemetry_file_of(adapter))
        (Path(a.deliveries) / f"{ep.path.name}.roaas-episode.json").write_bytes(doc)
        (Path(a.deliveries) / f"{ep.path.name}.telemetry.enc").write_bytes(ct)
        print(f"[deliver] {ep.path.name}.roaas-episode.json ({len(doc) / 1024:.0f} KB) + encrypted telemetry")


def cmd_verify_delivery(a):
    results = verify_delivery(
        Path(a.delivery).read_bytes(),
        expected_order=Path(a.order).read_bytes() if a.order else None,
        fingerprint=a.fingerprint,
        telemetry_ciphertext=Path(a.telemetry).read_bytes() if a.telemetry else None)
    for r in results:
        print(r.line())
    ok = all(r.ok for r in results)
    print("\nRESULT:", "delivery VALID" if ok else "delivery NOT valid")
    sys.exit(0 if ok else 1)


def default_pricing(adapter) -> dict:
    """Placeholder prices for a device's task types. The job API prices `base + per_waypoint x waypoints`, times the
    order's `repetitions` when the formula names them, or `base + per_second x duration_s` (cloud/src/order.ts); an
    adapter with `price_formula(task_type)` says which."""
    def entry(name):
        if hasattr(adapter, "price_formula"):
            return adapter.price_formula(name)
        return {"formula": "base + per_waypoint x waypoints", "base": "PLACEHOLDER", "per_waypoint": "PLACEHOLDER"}
    return {"token": "PLACEHOLDER: Crow Test USDC token address on Sepolia", "deliver_within_sec": 259200,
            **{name: entry(name) for name in adapter.task_types()}}


def cmd_offers(a):
    from .settlement import crow_terms as ct

    adapter = get_adapter(a.robot)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    pricing_path = Path(a.pricing) if a.pricing else out / "pricing.json"
    if not pricing_path.exists():
        pricing_path.write_text(ct.dumps(default_pricing(adapter)))
        print(f"[offers] wrote placeholder prices to {pricing_path}: fill them in")
    pricing = json.loads(pricing_path.read_text())
    tmpl = ct.template(adapter, a.fingerprint.lower(), rehearsal=a.rehearsal)
    bad = ct.floats_in(tmpl)
    if bad:
        sys.exit(f"[offers] the template holds non-integer numbers (Crow ADR-0022): {bad[:5]}")
    cfg = ct.adapter_config(adapter, a.job_api, a.payout, {"deliverWithinSec": int(pricing.get("deliver_within_sec", 259200))},
                            quote_auth=not a.no_quote_auth)
    (out / "template.json").write_text(ct.dumps(tmpl))
    (out / "seller.json").write_text(ct.dumps(cfg))
    (out / "offers.json").write_text(ct.dumps(ct.offers_catalog(adapter, pricing, a.job_api, card_url=a.card)))
    print(f"[offers] wrote {out / 'template.json'} ({len(tmpl['checks'])} checks), {out / 'seller.json'}, "
          f"{out / 'offers.json'} ({len(adapter.task_types())} offers)")


def cmd_scope(a):
    from .settlement import crow_terms as ct
    print(json.dumps(ct.scope_for_order(Path(a.order).read_bytes()), indent=2))


def cmd_terms(a):
    from .settlement import crow_terms as ct
    terms = ct.terms_for(json.loads(Path(a.template).read_text()), ct.scope_for_order(Path(a.order).read_bytes()))
    text = ct.dumps(terms)
    if a.out:
        Path(a.out).write_text(text)
        print(f"[terms] wrote {a.out}")
    else:
        print(text)


def cmd_agent(a):
    import os
    from .agent.agent import LabAgent, crow_terms_fetcher
    from .core import signing

    token = os.environ.get(a.token_env, "")
    if not token:
        sys.exit(f"[agent] set {a.token_env} to the lab token (never put it in a file you share)")
    local = approvals.is_local_host(a.host)
    if not local and not a.live:
        sys.exit("[agent] a robot that is not on this machine needs --live (the operator types ENABLE for each job)")
    if local and a.live:
        sys.exit("[agent] --live is for the real robot; the simulator on this machine runs without it "
                 "(and takes only rehearsal deals)")
    adapter = get_adapter(a.robot)
    if a.approval in ("auto", "email") and not getattr(adapter, "unattended", False):
        sys.exit(f"[agent] {adapter.model} may not run with nobody at it: --approval on-site only")
    policy_key = None
    if a.approval == "auto":
        from .core import policy as policies
        if not a.policy_key:
            sys.exit("[agent] --approval auto needs --policy-key FILE: the administrator's public key "
                     "(one line, ed25519:...). The robot's rules then come signed from the cloud (D28).")
        try:
            policy_key = policies.load_public(a.policy_key)
        except (OSError, ValueError) as e:
            sys.exit(f"[agent] --policy-key: {e}")
        policy = approvals.Automatic(counter_file=Path(a.out) / "auto-runs.json")
        print(f"[agent] AUTOMATIC MODE: no ENABLE. Rules: the robot's signed policy (administrator key "
              f"{policies.key_id(policy_key)[:24]}...). Pause with `roaas ops pause` before anyone enters the cell.")
    elif a.approval == "email":
        policy = approvals.EmailApproved()
        print(f"[agent] APPROVAL BY EMAIL: no ENABLE. A job runs once the operator approves it from the email's link, "
              f"after a {policy.warning_s:g} s warning, at {policy.max_speed}% of the device's speed at most. "
              f"Pause with `roaas ops pause` before anyone enters the cell.")
    else:
        policy = "on-site-job" if a.live else approvals.SimulatorOnly()
    agent = LabAgent(cloud=a.cloud, token=token, robot_info=json.loads(Path(a.robot_info).read_text(encoding="utf-8")),
                     host=a.host, approval=policy, robot_id=a.robot,
                     signer=signing.make_signer(a.signer, a.keys_dir), out_dir=Path(a.out),
                     on_duty=not a.off_duty, fetch_terms=crow_terms_fetcher(a.crow_operators), policy_key=policy_key,
                     **_connection(adapter, a))
    # A click in the Windows console would pause the agent at its next line of output (2026-12-09: an approved job
    # waited for Enter): QuickEdit off while the agent runs.
    previous_mode, note = console.disable_quick_edit()
    if note:
        print("[agent] " + note)
    try:
        agent.run()
    except KeyboardInterrupt:
        agent.stop.set()
        halt_robot(a.robot)
        print("\n[agent] stopped")
    finally:
        console.restore_mode(previous_mode)


def halt_robot(robot_id: str, wait_s: float = 20.0) -> bool:
    """Ctrl+C in the agent window: the device's adapter stops any motion and makes the device safe before the process
    exits (for the DOBOT: stop and disable the arm). True when nothing is left moving."""
    return get_adapter(robot_id).halt(wait_s)


def _lab_http(cloud: str, token: str, method: str, path: str, body=None):
    import urllib.error
    import urllib.request
    req = urllib.request.Request(cloud.rstrip("/") + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json",
                                          "User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"null")
        except ValueError:
            return e.code, None


def cmd_policy(a):
    """The robot's signed policy (D28): `keygen` once on the administrator's computer, then `set` and `show`."""
    import os
    from .core import policy as policies
    if a.action == "keygen":
        try:
            line = policies.keygen(Path(a.key))
        except policies.PolicyError as e:
            sys.exit(f"[policy] {e}")
        pub = Path(str(a.key) + ".pub")
        pub.write_text(line + "\n", encoding="utf-8")
        print(f"[policy] private key: {a.key} (keep it on this computer only; never in the repository or the cloud)")
        print(f"[policy] public key:  {pub}  -> copy this file to every lab PC and pass it as --policy-key")
        print(f"         {line}")
        return
    spec = {}
    if getattr(a, "from_file", None):                   # a policy file from the administration repository (D29)
        try:
            spec = json.loads(Path(a.from_file).read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            sys.exit(f"[policy] {a.from_file}: {e}")
        a.cloud = a.cloud or spec.get("cloud")
    if not a.cloud:
        sys.exit("[policy] --cloud URL is required (or a `cloud` field in the --from file)")
    token = os.environ.get(a.token_env, "")
    if not token:
        sys.exit(f"[policy] set {a.token_env} to the lab token")
    code, current = _lab_http(a.cloud, token, "GET", "/api/lab/policy")
    if code not in (200, 404):
        sys.exit(f"[policy] the cloud answered {code}: {current}")
    if a.action == "show":
        if code == 404:
            print("[policy] no policy in the cloud yet")
            return
        p = current["policy"]
        print("[policy] " + policies.describe(p))
        for b in p["auto"]["buyers"]:
            print(f"           buyer {b}")
        if a.policy_key:
            try:
                policies.verify(current, policies.load_public(a.policy_key), robot=p["robot"])
                print("[policy] signature: VALID for " + a.policy_key)
            except (policies.PolicyError, OSError) as e:
                print(f"[policy] signature: NOT valid ({e})")
        return
    # set
    auto = spec.get("auto", {})
    robot = spec.get("robot", a.robot)
    buyers = auto.get("buyers", [b for b in (a.buyers or "").split(",") if b.strip()])
    tasks = auto.get("tasks", [t for t in a.tasks.split(",") if t] if a.tasks else None)
    args = dict(buyers=buyers, max_speed=auto.get("max_speed", a.max_speed),
                jobs_per_day=auto.get("jobs_per_day", a.jobs_per_day), warning_s=auto.get("warning_s", a.warning_s),
                tasks=tasks, note=spec.get("note", a.note or ""))
    version = (current["policy"]["version"] + 1) if code == 200 else 1
    try:
        p = policies.make(robot, version, **args)
        if a.if_changed and code == 200:
            same = lambda q: {k: v for k, v in q.items() if k not in ("version", "issued_at")}  # noqa: E731
            if same(p) == same(current["policy"]):
                print(f"[policy] {robot}: unchanged (v{current['policy']['version']} in the cloud), nothing published")
                return
        if a.key_env:
            pem = os.environ.get(a.key_env, "")
            if not pem:
                sys.exit(f"[policy] {a.key_env} is empty")
            key = policies.load_private_pem(pem.encode())
        else:
            key = policies.load_private(Path(a.key))
        signed = policies.sign(p, key)
    except (policies.PolicyError, OSError, ValueError) as e:
        sys.exit(f"[policy] {e}")
    code, body = _lab_http(a.cloud, token, "PUT", "/api/lab/policy", signed)
    if code != 200:
        sys.exit(f"[policy] the cloud refused it ({code}): {body}")
    print("[policy] published " + policies.describe(p))
    print(f"[policy] the lab agent {'received it' if body.get('pushed') else 'gets it when it connects'}")


def cmd_ops(a):
    import os
    import urllib.error
    import urllib.request

    token = os.environ.get(a.token_env, "")
    if not token:
        sys.exit(f"[ops] set {a.token_env} to the lab token")
    base = a.cloud.rstrip("/")

    def call(method, path, body=None):
        req = urllib.request.Request(base + path, method=method, data=json.dumps(body or {}).encode() if method == "POST" else None,
                                     headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json",
                                              "User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            sys.exit(f"[ops] {method} {path}: {e.code} {e.read()[:300].decode(errors='replace')}")

    def show_status(st):
        flag = "ACCEPTING JOBS" if st["accepting"] else "not accepting"
        print(f"{st['robot']}: {flag}" + (f" ({st['reason']})" if st.get("reason") else ""))
        print(f"  agent online: {st['online']}   robot ready: {st['ready']}   on duty: {st['on_duty']}   "
              f"paused: {st.get('paused')}   queue: {st['queue']}   last seen: {st['last_seen_s']} s ago")
        if st.get("approval"):
            mode = {"auto": "AUTOMATIC (no ENABLE)", "email": "BY EMAIL (no ENABLE)"}.get(st["approval"], st["approval"])
            pv = st.get("policy_version")
            print(f"  approval: {mode}" + (f"   signed policy: v{pv}" if pv else
                                           ("   signed policy: NONE (no automatic runs)" if st["approval"] == "auto" else "")))

    if a.action == "status":
        show_status(call("GET", "/api/status"))
    elif a.action == "queue":
        jobs = call("GET", "/api/lab/jobs")
        if not jobs:
            print("no jobs")
        for j in jobs:
            due = dt.datetime.fromtimestamp(j["deliver_by_ms"] / 1000).strftime("%Y-%m-%d %H:%M")
            ok = "approved" if j.get("approved_by") else "        "
            print(f"{j['id']}  {j['state']:<17} {ok}  due {due}  {j['commitment_id'][:14]}…  {(j.get('detail') or '')[:60]}")
    elif a.action in ("open", "close", "pause", "resume"):
        show_status(call("POST", f"/api/lab/ops/{a.action}"))
    elif a.action == "decline" and a.job and a.job.startswith("0x"):
        print(call("POST", f"/api/lab/inbox/{a.job}/decline"))
    elif a.action in ("retry", "decline"):
        if not a.job:
            sys.exit(f"[ops] {a.action} needs a job id (see `roaas ops queue`)")
        print(call("POST", f"/api/lab/jobs/{a.job}/{a.action}", {"reason": a.reason} if a.reason else {}))
    elif a.action == "proposals":
        rows = call("GET", "/api/lab/proposals")
        if not rows:
            print("no price proposals")
        for p in rows:
            print(f"{p['id']}  {p['state']:<9} {_tokens(p['offerPrice'])} for {_tokens(p['listPrice'])}, "
                  f"deliver within {p['deliverWithinSec'] / 3600:g} h, until {p['expiresAt'][:16]}Z  "
                  f"order {p['orderSha256'][:12]}…")
    elif a.action == "test-email":
        req = urllib.request.Request(base + "/api/lab/test-email", method="POST", data=b"{}",
                                     headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json",
                                              "User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                print("email sent:", json.loads(r.read()))
        except urllib.error.HTTPError as e:
            sys.exit(f"[ops] email NOT sent: {e.read()[:500].decode(errors='replace')}")
    elif a.action in ("accept", "refuse"):
        if not a.job:
            sys.exit(f"[ops] {a.action} needs a proposal id (see `roaas ops proposals`)")
        print(call("POST", f"/api/lab/proposals/{a.job}/{a.action}"))
    elif a.action == "job":
        d = call("GET", f"/api/lab/jobs/{a.job or 'last'}")
        j, r = d["job"], d.get("request")
        when = lambda ms: dt.datetime.fromtimestamp(ms / 1000).strftime("%Y-%m-%d %H:%M:%S")   # noqa: E731
        print(f"{j['id']}  {j['state']}" + (f"  ({j['detail']})" if j.get("detail") else ""))
        print(f"  order       {j['order']}   sha {j['orderSha256'][:16]}…")
        print(f"  commitment  {j['commitment_id']}")
        print(f"  buyer       {j.get('buyer') or '?'}")
        ours = f"our quote {_tokens(j['quotedPrice'])}" if j.get("quotedPrice") else "our quote ?"
        deal = f"{_tokens(r['price'])} the deal (offered on approval), " if r and r.get("price") else ""
        print(f"  price       {deal}{ours}" + (f" (proposal {j['proposal']})" if j.get("proposal") else ""))
        print(f"  deliver by  {when(j['deliver_by_ms'])}")
        print(f"  approved    " + (f"{j['approved_by']}, {when(j['approved_ms'])}" if j.get("approved_by") else "no"))
        if r:
            print(f"  request     {r['id']}: {_tokens(r['proposed'])} proposed (ours {_tokens(r['catalogue'])}), "
                  f"{r['state']} {r.get('via') or ''}, offered at {_tokens(r['price']) if r.get('price') else '?'}")
        print("  timeline")
        for e in d["events"]:
            print(f"    {when(e['ts'])}  {e['state']:<17} {(e.get('detail') or '')[:90]}")
    elif a.action == "inbox":
        rows = call("GET", "/api/lab/inbox")
        if not rows:
            print("no requests from Crow's inbox")
        for r in rows:
            print(f"{r['id'][:18]}…  {r['state']:<9} {_tokens(r['proposed'])} (ours {_tokens(r['catalogue'])})  "
                  f"buyer {r['buyer'][:10]}…  until {r['expiresAt'][:16]}Z  {r.get('via') or ''}  "
                  f"{('job-' + r['commitmentId'][2:26]) if r.get('commitmentId') else ''}  {(r.get('detail') or '')[:50]}")
    elif a.action == "approve":
        if not a.job:
            sys.exit("[ops] approve needs a request id (0x…, see `roaas ops inbox`) or a job id (see `roaas ops queue`)")
        if a.job.startswith("0x"):
            print(call("POST", f"/api/lab/inbox/{a.job}/approve"))
        else:
            print(call("POST", f"/api/lab/jobs/{a.job}/approve"))


def _tokens(base_units: str, decimals: int = 6) -> str:
    """Base units of Crow Test USDC (6 decimals) as tUSDC, e.g. '199000000' -> '199 tUSDC'."""
    whole, frac = divmod(int(base_units), 10 ** decimals)
    return f"{whole}{('.' + str(frac).rjust(decimals, '0').rstrip('0')) if frac else ''} tUSDC"


def _cloud_arg() -> dict:
    """--cloud may be left out when ROAAS_CLOUD is set (the lab PC's roaas-env.ps1 sets it)."""
    cloud = os.environ.get("ROAAS_CLOUD", "").strip()
    return {"default": cloud} if cloud else {"required": True}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="roaas", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("validate")
    p.add_argument("order")
    p.add_argument("--limits")
    p.set_defaults(func=cmd_validate)
    p = sub.add_parser("probe")
    p.add_argument("--host", required=True)
    p.add_argument("--robot", default=DEFAULT_ROBOT)
    _connection_args(p, feedback=False)
    p.set_defaults(func=cmd_probe)
    p = sub.add_parser("run")
    p.add_argument("order")
    p.add_argument("--robot-info", required=True)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--live", action="store_true")
    p.add_argument("--signer", choices=["software", "tpm"], default="software")
    p.add_argument("--keys-dir", default="keys")
    p.add_argument("--out", default="episodes")
    p.add_argument("--deliveries", default="deliveries")
    _connection_args(p)
    p.add_argument("--crow-delivery", action="store_true", help="also write a roaas-episode/1 delivery (test)")
    p.add_argument("--telemetry-url", help="where the encrypted full telemetry will be served (https://...)")
    p.set_defaults(func=cmd_run)
    p = sub.add_parser("verify-delivery")
    p.add_argument("delivery")
    p.add_argument("--order")
    p.add_argument("--fingerprint")
    p.add_argument("--telemetry", help="the encrypted full telemetry downloaded from the delivery's URL")
    p.set_defaults(func=cmd_verify_delivery)
    p = sub.add_parser("offers")
    p.add_argument("action", choices=["build"])
    p.add_argument("--robot", default=DEFAULT_ROBOT)
    p.add_argument("--fingerprint", required=True, help="SHA-256 hex of the lab key (printed after every run)")
    p.add_argument("--job-api", default="https://PLACEHOLDER.vercel.app", help="base URL of the ROaaS job API")
    p.add_argument("--payout", default="PLACEHOLDER", help="0x address that receives payments")
    p.add_argument("--pricing", help="pricing JSON (default: <out>/pricing.json, created with placeholders)")
    p.add_argument("--out", default="crow")
    p.add_argument("--rehearsal", action="store_true", help="terms for simulator runs only (never for a deal)")
    p.add_argument("--no-quote-auth", action="store_true", help="let anyone ask for a quote (no buyer credential)")
    p.add_argument("--card", help="URL of the seller Worker's card (agent.json): the catalogue tells buyers to order there")
    p.set_defaults(func=cmd_offers)
    p = sub.add_parser("scope")
    p.add_argument("order")
    p.set_defaults(func=cmd_scope)
    p = sub.add_parser("terms")
    p.add_argument("order")
    p.add_argument("--template", required=True)
    p.add_argument("--out")
    p.set_defaults(func=cmd_terms)
    p = sub.add_parser("agent")
    p.add_argument("--cloud", **_cloud_arg(), help="base URL of the ROaaS job API, e.g. https://roaas.<you>.workers.dev "
                                                  "(default: $ROAAS_CLOUD)")
    p.add_argument("--robot", default=DEFAULT_ROBOT, help="the device this lab PC drives (default: $ROAAS_ROBOT, "
                                                           "else dobot_cr3a)")
    p.add_argument("--robot-info", required=True)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--live", action="store_true")
    p.add_argument("--signer", choices=["software", "tpm"], default="software")
    p.add_argument("--keys-dir", default="keys")
    p.add_argument("--out", default="episodes")
    _connection_args(p)
    p.add_argument("--token-env", default="ROAAS_LAB_TOKEN")
    p.add_argument("--off-duty", action="store_true", help="connect, but accept no quotes")
    p.add_argument("--crow-operators", default="https://api.crow.direct,https://api2.crow.direct",
                   help="Crow operators the agent reads each deal's terms from (comma-separated)")
    p.add_argument("--approval", choices=["on-site", "auto", "email"], default="on-site",
                   help="on-site: the operator types ENABLE <code> for each job (default); auto: no ENABLE, the "
                        "signed policy decides (D27); email: no ENABLE, the operator approves each job by email (D35)")
    p.add_argument("--policy-key", help="auto: file with the administrator's public key (ed25519:...), D28")
    p.set_defaults(func=cmd_agent)
    p = sub.add_parser("policy", help="the robot's signed policy for automatic runs (D28)")
    p.add_argument("action", choices=["keygen", "set", "show"])
    p.add_argument("--key", default="secrets/admin-policy.pem", help="keygen/set: the administrator's private key")
    p.add_argument("--cloud", help="set/show: base URL of the job API")
    p.add_argument("--robot", default=DEFAULT_ROBOT)
    p.add_argument("--buyers", help="set: comma-separated 0x addresses allowed to run the robot without ENABLE")
    p.add_argument("--max-speed", type=int, default=75)
    p.add_argument("--jobs-per-day", type=int, default=10)
    p.add_argument("--warning-s", type=int, default=10)
    p.add_argument("--tasks", help="set: comma-separated task types allowed automatically (default: all)")
    p.add_argument("--note", help="set: a short note kept in the policy")
    p.add_argument("--policy-key", help="show: also check the signature with this public key file")
    p.add_argument("--from", dest="from_file", help="set/show: a policy file (robot, auto rules, cloud URL), D29")
    p.add_argument("--key-env", help="set: read the private key (PEM) from this environment variable instead of --key")
    p.add_argument("--if-changed", action="store_true", help="set: publish only if the rules differ from the cloud's")
    p.add_argument("--token-env", default="ROAAS_ADMIN_TOKEN",
                   help="the administrator's token (publishing needs it; showing also works with the lab token)")
    p.set_defaults(func=cmd_policy)
    p = sub.add_parser("ops")
    p.add_argument("action", choices=["status", "queue", "open", "close", "pause", "resume", "retry", "decline",
                                      "proposals", "accept", "refuse", "test-email", "inbox", "approve", "job"])
    p.add_argument("job", nargs="?", help="a job id (retry, decline, approve, job: default the newest), a proposal id (accept, refuse) or a "
                                          "request id from Crow's inbox, 0x… (approve, decline)")
    p.add_argument("--cloud", **_cloud_arg(), help="base URL of the job API (default: $ROAAS_CLOUD)")
    p.add_argument("--reason", help="for decline: why (sent to the operator's email log)")
    p.add_argument("--token-env", default="ROAAS_LAB_TOKEN")
    p.set_defaults(func=cmd_ops)
    a = ap.parse_args(argv)
    a.func(a)


if __name__ == "__main__":
    main()
