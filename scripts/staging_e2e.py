"""One whole ROaaS deal on Sepolia with the fake robot, through the staging pair (decision D34).

Runs on a test computer, never on the lab PC, and never touches a real robot: the lab kit's fake controller runs here,
and the agent runs without --live, so it takes only a robot on this machine and accepts only the rehearsal terms of
staging/crow/ (simulator runs only, pinned to a test signing key). By default the agent runs in the lab PC's mode of
decision D35, `--approval email`: a job runs only once the operator has approved it.

  provider/.venv/bin/python scripts/staging_e2e.py [--case ok|out-of-limits|decline|agent-off] [--by-email | --by-hand]

  1. Checks the staging job API (roaas-staging), the staging seller Worker (roaas-seller-staging) and Crow's operators,
     and that no other agent holds the staging connection.
  2. Starts the fake robot and the agent, connected to roaas-staging (not for --case agent-off).
  3. Writes an order (the three waypoints of 2026-11-25, speed 30%) and its scope.
  4. Runs scripts/crow_inbox_buyer.mts: a throwaway buyer on Sepolia seals a proposal at 199 tUSDC (one below the list
     price) to the staging card and posts it to Crow's request inbox. The buyer is funded from Crow's faucet only once
     an offer has come.
  5. The operator's answer (D35). The staging job API reads the request from the seller Worker and emails the operator
     (once RESEND_API_KEY and NOTIFY_TO are set on roaas-staging). Then it approves it (`ok`) or declines it
     (`decline`) through the job API, as `roaas ops approve|decline` does; or it waits for you to click in the email
     (--by-email) or to answer on the seller Worker's /inbox page (--by-hand).
  6. Follows the deal to its end and prints the time of each stage.

`--order random` (case `ok` only) replaces step 3's fixed order with one a buyer could pick from the catalogue
(crow/offers.json), drawn with `--seed`: the task, 1 to 10 waypoints (1 to 5 for repeatability, with 2 to 10
repetitions), every joint anywhere in the public envelope with 0 to 3 decimals, the speed up to the lab's limit for
runs approved by email (75), a price anywhere from 80 % to 120 % of the list price, and sometimes a longer delivery
window (options.deliverWithinSec, as in Rafa's test). Only orders the lab's own validation accepts are drawn, as a
buyer that asks /api/validate first would send.

`--robot modalai_starling_2` (D42) runs the same deal with the fake Starling 2 through the drone's staging pair
(roaas-starling-staging, roaas-seller-starling-staging; secrets in ~/dev/roaas/secrets/starling-staging.json): the
order is a sensor_capture (30 s, carried by hand; `out-of-limits` asks for 90 s; `--order random` draws 10 to 60 s,
still or by hand), proposed one tUSDC below the list price. The drone takes no approval by email (D41): its agent runs
here as the simulator's, so `--approval simulator` is implied.

Expected endings: `ok` is Released at the proposed price; `out-of-limits` (J1 = 25 deg), `decline` and `agent-off`
get no offer. `agent-off` shows the gap of D33: a proposal that arrives while the agent is off gets no offer. With
Crow's seller Worker at b2186768 or later (D36) it is asked again every 900 s, at most 5 times, then dropped; with
17ab3bcf it is dropped at once. With b2186768, `out-of-limits` also tells the buyer why, in a sealed decline.
Exit 0 when the case ends as expected.

Secrets, never printed: a JSON file (default ~/dev/roaas/secrets/staging.json) with STAGING_LAB_TOKEN and
STAGING_INBOX_APPROVERS, and the test signing key in ~/dev/roaas/secrets/staging/keys/. Needs Crow's repository,
built (default ~/dev/crow), and Node 22.18 or later. Logs and episodes stay in the work directory it prints.
"""
import argparse
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
KIT = REPO / "kits" / "dobot_kit"
sys.path.insert(0, str(REPO / "provider"))
from roaas import USER_AGENT  # noqa: E402
from roaas.core.tasks import encode_task, parse_task  # noqa: E402
from roaas.robots import get_adapter  # noqa: E402
from roaas.robots.dobot_cr3a.adapter import PUBLIC_LIMITS, DobotCR3A  # noqa: E402
from roaas.settlement import crow_terms  # noqa: E402

API = "https://roaas-staging.roaas-cloud.workers.dev"
SELLER = "https://roaas-seller-staging.roaas-cloud.workers.dev"
OPS = "https://api.crow.direct,https://api2.crow.direct"
PROVEN = [[12.5, -15, 25, 30, -40, 45], [-10, 18, -20, -50, 35, -90], [5, -22, 38, 70, 20, 120]]
CASES = ("ok", "out-of-limits", "decline", "agent-off")
PRICING = json.loads((REPO / "crow" / "pricing.json").read_text())
EMAIL_MAX_SPEED = 75          # the lab's limit for runs approved by email (D35)
WINDOWS = (None, None, 4 * 86400, 7 * 86400)     # no option (the catalogue's 3 days), or a longer window
DRONE = "modalai_starling_2"
DRONE_API = "https://roaas-starling-staging.roaas-cloud.workers.dev"
DRONE_SELLER = "https://roaas-seller-starling-staging.roaas-cloud.workers.dev"
DRONE_PRICING = json.loads((REPO / "crow" / "devices" / DRONE / "pricing.json").read_text())


def drone_order(rng, case, random_draw):
    """A sensor_capture order, its list price and its description."""
    p = DRONE_PRICING["sensor_capture"]
    if random_draw:
        duration, motion = rng.randint(10, 60), rng.choice(("still", "handheld"))
    else:
        duration, motion = (90 if case == "out-of-limits" else 30), "handheld"
    now = datetime.now(timezone.utc)
    order = encode_task(DRONE, "sensor_capture", f"staging-{now:%Y%m%dT%H%M%S}-{rng.randint(0, 9999):04d}",
                        secrets.token_hex(16), {"duration_s": duration, "motion": motion},
                        issued_at_utc=f"{now:%Y-%m-%dT%H:%M:%SZ}")
    list_price = int(p["base"]) + int(p["per_second"]) * duration
    return order, list_price, f"sensor_capture {duration} s {motion}, list {list_price / 1e6:g} tUSDC"


def random_order(rng, task_type, max_recording_s):
    """An order a buyer could pick from the catalogue, its list price, and the order's description."""
    adapter = DobotCR3A()
    for _ in range(5000):
        t = task_type or rng.choice(("joint_waypoints", "repeatability"))
        n = rng.randint(1, 10 if t == "joint_waypoints" else 5)
        wps = []
        for _ in range(n):
            point = []
            for lo, hi in PUBLIC_LIMITS["allowed_envelope_deg"]:
                digits = rng.choice((0, 1, 2, 3))
                v = round(rng.uniform(lo, hi), digits)
                point.append(int(v) if digits == 0 else v)
            wps.append(point)
        params = {"speed_factor": rng.randint(1, EMAIL_MAX_SPEED), "waypoints": wps}
        if t == "repeatability":
            params["repetitions"] = rng.randint(2, 10)
        now = datetime.now(timezone.utc)
        order = encode_task("dobot_cr3a", t, f"buyer-{now:%Y%m%dT%H%M%S}-{rng.randint(0, 9999):04d}",
                            secrets.token_hex(16), params, issued_at_utc=f"{now:%Y-%m-%dT%H:%M:%SZ}")
        task, _ = parse_task(order)
        if not adapter.validate(task).ok or adapter.estimate(task).recording_upper_s > max_recording_s:
            continue
        p = PRICING[t]
        units = n * params.get("repetitions", 1)
        list_price = int(p["base"]) + int(p["per_waypoint"]) * units
        est = adapter.estimate(task).recording_upper_s
        what = (f"{t}, {n} waypoints" + (f" x {params['repetitions']}" if t == "repeatability" else "")
                + f", speed {params['speed_factor']}%, recording up to {est:.0f} s, list {list_price / 1e6:g} tUSDC")
        return order, list_price, what
    sys.exit("[e2e] no random order passed the lab's validation in 5000 draws")

T0 = time.time()
stages = []


def mark(name, detail=""):
    stages.append((name, time.time() - T0, detail))
    print(f"[e2e {time.time() - T0:6.1f} s] {name}{': ' + detail if detail else ''}", flush=True)


def http(method, url, body=None, token=None, timeout=30):
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            text = r.read().decode()
            return r.status, (json.loads(text) if text.strip() else {})
    except urllib.error.HTTPError as e:
        text = e.read().decode(errors="replace")
        try:
            return e.code, json.loads(text)
        except ValueError:
            return e.code, {"text": text[:300]}


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_port(port, timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.2)
    sys.exit(f"[e2e] nothing listens on port {port}")


def wait_in(path, needle, timeout):
    end = time.time() + timeout
    while time.time() < end:
        if path.exists() and needle in path.read_text(errors="replace"):
            return True
        time.sleep(0.3)
    return False


def tail(path, seen, prefix):
    """Print the lines of `path` added since the last call (`seen` holds the count)."""
    if not path.exists():
        return
    lines = path.read_text(errors="replace").splitlines()
    for line in lines[seen.get(path, 0):]:
        print(f"  {prefix} {line[:220]}", flush=True)
    seen[path] = len(lines)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--case", choices=CASES, default="ok")
    ap.add_argument("--robot", choices=("dobot_cr3a", DRONE), default="dobot_cr3a",
                    help="the device: the CR3A (default) or the Starling 2, each through its own staging pair")
    ap.add_argument("--by-hand", action="store_true", help="answer the request yourself on the /inbox page")
    ap.add_argument("--by-email", action="store_true", help="answer the request yourself from the email's link (D35)")
    ap.add_argument("--approval", choices=["email", "simulator"], default="email",
                    help="the agent's mode: email (D35, the lab PC's), or simulator (runs every job, as before D35)")
    ap.add_argument("--crow", default=str(Path.home() / "dev" / "crow"), help="Crow's repository, built")
    ap.add_argument("--secrets", help="default ~/dev/roaas/secrets/staging.json (starling-staging.json for the drone)")
    ap.add_argument("--keys", default=str(Path.home() / "dev" / "roaas" / "secrets" / "staging" / "keys"),
                    help="the test signing key (staging/crow/template.json pins its fingerprint)")
    ap.add_argument("--work", help="work directory (default: a new temporary one)")
    ap.add_argument("--price", help="proposed price, base units (default 199 tUSDC; the drone: one below its list)")
    ap.add_argument("--budget", help="the most the buyer pays, fee included (default: the price + 6 tUSDC)")
    ap.add_argument("--speed", type=int, default=30)
    ap.add_argument("--offer-wait", type=int, help="seconds the buyer waits for an offer (default 900 for ok, else 120)")
    ap.add_argument("--order", choices=("proven", "random"), default="proven",
                    help="the order: the three waypoints of 2026-11-25, or one a buyer picks from the catalogue")
    ap.add_argument("--seed", type=int, help="with --order random: the draw's seed (printed, to repeat a run)")
    ap.add_argument("--task", choices=("joint_waypoints", "repeatability"), help="with --order random: this task only")
    ap.add_argument("--max-recording", type=float, default=240,
                    help="with --order random: the longest estimated recording to draw, s (the lab refuses over 600)")
    a = ap.parse_args()
    if a.order == "random" and a.case != "ok":
        sys.exit("[e2e] --order random is for --case ok")
    global API, SELLER
    drone = a.robot == DRONE
    if drone:
        API, SELLER = DRONE_API, DRONE_SELLER
        if a.approval == "email" and "--approval" in sys.argv:
            sys.exit("[e2e] the drone takes no approval by email (D41)")
        a.approval = "simulator"
    a.secrets = a.secrets or str(Path.home() / "dev" / "roaas" / "secrets" /
                                 ("starling-staging.json" if drone else "staging.json"))
    if not drone:
        a.price = a.price or "199000000"
        a.budget = a.budget or "205000000"

    sec = json.loads(Path(a.secrets).read_text())
    lab_token, approver = sec.get("STAGING_LAB_TOKEN", ""), sec.get("STAGING_INBOX_APPROVERS", "").split(",")[0]
    if not lab_token or not approver:
        sys.exit(f"[e2e] {a.secrets} lacks STAGING_LAB_TOKEN or STAGING_INBOX_APPROVERS")
    if not (Path(a.keys) / "recorder_key.pem").exists():
        sys.exit(f"[e2e] no test signing key in {a.keys}")
    work = Path(a.work) if a.work else Path(tempfile.mkdtemp(prefix="roaas-staging-"))
    work.mkdir(parents=True, exist_ok=True)
    if a.by_hand and a.by_email:
        sys.exit("[e2e] --by-hand or --by-email, not both")
    how = " (by hand)" if a.by_hand else " (by email)" if a.by_email else ""
    print(f"[e2e] case {a.case}{how}, agent approval {a.approval}; logs in {work}")

    # 1. The three services, and nobody else on the staging connection.
    st, status = http("GET", f"{API}/api/status")
    if st != 200:
        sys.exit(f"[e2e] {API}/api/status answered {st}: deploy staging first (.github/workflows/staging.yml)")
    if status.get("online"):
        sys.exit("[e2e] an agent is already connected to roaas-staging: stop it first (two agents replace each other)")
    st, health = http("GET", f"{SELLER}/health")
    st2, card = http("GET", f"{SELLER}/agent.json")
    if st != 200 or health.get("status") != "operational" or st2 != 200:
        sys.exit(f"[e2e] the staging seller Worker is not operational: /health {st} {health}, /agent.json {st2}")
    st, disc = http("GET", f"{OPS.split(',')[0]}/.well-known/holdback.json")
    if st != 200:
        sys.exit(f"[e2e] Crow's operator answered {st}")
    mark("checked", f"seller {card.get('seller')}, chain {disc['domain']['chainId']}, config {health.get('configSha256', '')[:12]}")

    procs = []
    env_py = {**os.environ, "PYTHONPATH": str(REPO / "provider"), "PYTHONUNBUFFERED": "1"}
    try:
        # 2. The fake robot and the agent (no --live: simulator only, no ENABLE).
        agent_log = work / "agent.log"
        if a.case != "agent-off" and drone:         # the fake drone runs inside the agent (host 127.0.0.1)
            (work / "drone_info.json").write_text(json.dumps({"model": "ModalAI Starling 2 (fake, staging)"}))
            procs.append(subprocess.Popen(
                [sys.executable, "-m", "roaas.cli", "agent", "--cloud", API, "--robot", DRONE,
                 "--robot-info", str(work / "drone_info.json"), "--connection", "fake_sleep_s=5", "--keys-dir", a.keys,
                 "--out", str(work / "episodes"), "--crow-operators", OPS],
                cwd=work, stdin=subprocess.DEVNULL, stdout=open(agent_log, "w"), stderr=subprocess.STDOUT,
                env={**env_py, "ROAAS_LAB_TOKEN": lab_token}))
            if not wait_in(agent_log, "connected to", 30):
                sys.exit(f"[e2e] the agent did not connect: see {agent_log}")
            mark("agent connected", "fake drone on this machine")
        elif a.case != "agent-off":
            dash, feed = free_port(), free_port()
            procs.append(subprocess.Popen([sys.executable, "fake_dobot.py", "--dashboard-port", str(dash),
                                           "--feedback-port", str(feed)], cwd=KIT, stdin=subprocess.DEVNULL,
                                          stdout=open(work / "fake.log", "w"), stderr=subprocess.STDOUT))
            wait_port(dash)
            procs.append(subprocess.Popen(
                [sys.executable, "-m", "roaas.cli", "agent", "--cloud", API, "--robot-info", str(KIT / "lab_limits_cr3a.json"),
                 "--dashboard-port", str(dash), "--feedback-port", str(feed), "--keys-dir", a.keys,
                 "--out", str(work / "episodes"), "--crow-operators", OPS,
                 *(["--approval", "email"] if a.approval == "email" else [])],
                cwd=work, stdin=subprocess.DEVNULL, stdout=open(agent_log, "w"), stderr=subprocess.STDOUT,
                env={**env_py, "ROAAS_LAB_TOKEN": lab_token}))
            if not wait_in(agent_log, "connected to", 30):
                sys.exit(f"[e2e] the agent did not connect: see {agent_log}")
            mark("agent connected", "fake robot on this machine")

        # 3. The order and its scope.
        options = None
        if drone:
            import random
            seed = a.seed if a.seed is not None else secrets.randbits(32)
            rng = random.Random(seed)
            order, list_price, what = drone_order(rng, a.case, a.order == "random")
            if a.order == "random":
                a.price = a.price or str(int(round(list_price * rng.uniform(0.8, 1.2), -4)))
            a.price = a.price or str(list_price - 1_000_000)
            a.budget = a.budget or str(int(a.price) + 6_000_000)
            (work / "order.json").write_bytes(order)
            scope = crow_terms.scope_for_order(order)
            (work / "order.scope.json").write_text(json.dumps(scope))
            mark("order written", f"{what}; proposes {int(a.price) / 1e6:g} tUSDC, sha {scope['orderSha256'][:12]}")
        elif a.order == "random":
            import random
            seed = a.seed if a.seed is not None else secrets.randbits(32)
            rng = random.Random(seed)
            order, list_price, what = random_order(rng, a.task, a.max_recording)
            a.price = str(int(round(list_price * rng.uniform(0.8, 1.2), -4)))      # to 0.01 tUSDC
            a.budget = str(int(a.price) + 10_000_000)
            window = rng.choice(WINDOWS)
            options = {"deliverWithinSec": window} if window else None
            (work / "order.json").write_bytes(order)
            scope = crow_terms.scope_for_order(order)
            (work / "order.scope.json").write_text(json.dumps(scope))
            mark("order drawn", f"seed {seed}: {what}; proposes {int(a.price) / 1e6:g} tUSDC"
                 + (f", window {window // 86400} days" if window else "") + f", sha {scope['orderSha256'][:12]}")
            print(f"  order | {order.decode()[:600]}", flush=True)
        else:
            waypoints = [list(w) for w in PROVEN]
            if a.case == "out-of-limits":
                waypoints[0][0] = 25
            now = datetime.now(timezone.utc)
            order = encode_task("dobot_cr3a", "joint_waypoints", f"staging-{now:%Y%m%dT%H%M%S}", secrets.token_hex(16),
                                {"speed_factor": a.speed, "waypoints": waypoints}, issued_at_utc=f"{now:%Y-%m-%dT%H:%M:%SZ}")
            (work / "order.json").write_bytes(order)
            scope = crow_terms.scope_for_order(order)
            (work / "order.scope.json").write_text(json.dumps(scope))
            mark("order written", f"{len(waypoints)} waypoints, J1 {waypoints[0][0]}, speed {a.speed}%, sha {scope['orderSha256'][:12]}")

        # 4. The buyer.
        offer_wait = a.offer_wait or (900 if a.case == "ok" else 120)
        buyer_log, buyer_out = work / "buyer.log", work / "buyer.out"
        buyer = subprocess.Popen(
            ["node", str(REPO / "scripts" / "crow_inbox_buyer.mts"), f"{SELLER}/agent.json", str(work / "buyer-keys"),
             str(work / "order.scope.json"), a.price, a.budget, str(offer_wait),
             *([json.dumps(options)] if options else [])],
            cwd=work, stdin=subprocess.DEVNULL, stdout=open(buyer_out, "w"), stderr=open(buyer_log, "w"),
            env={**os.environ, "CROW_REPO": a.crow, "HOLDBACK_OPERATORS": OPS, "DELIVERY_TIMEOUT_S": "1800"})
        procs.append(buyer)
        request_id = None
        end = time.time() + 120
        while request_id is None and time.time() < end and buyer.poll() is None:
            for line in buyer_log.read_text(errors="replace").splitlines() if buyer_log.exists() else []:
                try:
                    request_id = request_id or json.loads(line).get("requestId")
                except ValueError:
                    pass
            time.sleep(0.5)
        if request_id is None:
            sys.exit(f"[e2e] the buyer posted no request: see {buyer_log}")
        mark("proposal posted", f"request {request_id[:18]}..., {int(a.price) / 1e6:g} tUSDC")

        # 5. The operator's answer (D35): through the job API, which read the request from the seller Worker.
        seen = {}
        if a.by_hand:
            print(f"[e2e] open {SELLER}/inbox, type the staging approval credential, and approve or decline the request")
        elif a.case in ("ok", "decline"):
            row, end = None, time.time() + 180
            while time.time() < end and buyer.poll() is None:
                st, rows = http("GET", f"{API}/api/lab/inbox", token=lab_token)
                row = next((r for r in rows if r.get("id") == request_id), None) if st == 200 and isinstance(rows, list) else None
                if row:
                    break
                tail(agent_log, seen, "agent |")
                time.sleep(3)
            if not row or row.get("state") != "pending":
                sys.exit(f"[e2e] the job API did not list the request as pending: {row}; see {agent_log}")
            mark("emailed to the operator", f"proposed {row['proposed']}, our price {row['catalogue']}")
            if a.by_email:
                print("[e2e] open the email \"[ROaaS] proposal: ...\" and click Approve (or Decline) on its page")
                end = time.time() + 900
                while time.time() < end and buyer.poll() is None:
                    st, rows = http("GET", f"{API}/api/lab/inbox", token=lab_token)
                    row = next((r for r in rows if r.get("id") == request_id), row) if st == 200 and isinstance(rows, list) else row
                    if row.get("state") not in ("pending", "deciding"):
                        break
                    time.sleep(3)
                mark(f"{row.get('state')} {row.get('via') or ''}".strip(), json.dumps(row)[:200])
            else:
                verb = "approve" if a.case == "ok" else "decline"
                t = time.time()
                st, ans = http("POST", f"{API}/api/lab/inbox/{request_id}/{verb}", token=lab_token, timeout=60)
                mark(f"{verb}d", f"HTTP {st} in {time.time() - t:.1f} s: {json.dumps(ans)[:200]}")
                if st != 200:
                    sys.exit("[e2e] the answer failed (a CPU-limit error of the seller Worker shows here as 502)")
        if not a.by_hand and not a.by_email and a.case not in ("ok", "decline"):   # no offer expected: watch the seller
            row, end = None, time.time() + offer_wait
            while time.time() < end and buyer.poll() is None:
                st, page = http("GET", f"{SELLER}/requests", token=approver)
                row = next((r for r in page.get("items", []) if r.get("requestId") == request_id), None) if st == 200 else None
                if row and row.get("status") != "pending":
                    break
                if row and row.get("status") == "pending":
                    mark("held for approval", f"proposed {row['proposed']['amount']}, our price {row['catalogue']['amount']}")
                    break
                tail(agent_log, seen, "agent |")
                time.sleep(3)
            if row:
                mark("request listed", f"status {row.get('status')}")

        # 6. Follow the deal to its end.
        last = {}
        while buyer.poll() is None:
            tail(agent_log, seen, "agent |")
            if "run approved" not in seen and "RUN APPROVED BY EMAIL" in agent_log.read_text(errors="replace"):
                seen["run approved"] = True
                mark("run started without ENABLE", "approved job, after the agent's warning")
            for line in buyer_log.read_text(errors="replace").splitlines()[last.get("n", 0):]:
                last["n"] = last.get("n", 0) + 1
                try:
                    ev = json.loads(line)
                except ValueError:
                    print(f"  buyer | {line[:220]}")
                    continue
                for key in ("offerFound", "funded", "error"):
                    if key in ev:
                        mark({"offerFound": "offer found", "funded": "funded", "error": "buyer error"}[key],
                             json.dumps(ev)[:200])
                if "offerFound" not in ev and "funded" not in ev:
                    print(f"  buyer | {line[:220]}")
            time.sleep(2)
        tail(agent_log, seen, "agent |")
        result = {}
        for line in buyer_out.read_text().splitlines():
            try:
                result = json.loads(line)
            except ValueError:
                pass
        code = buyer.returncode
        mark("buyer finished", f"exit {code}: {json.dumps(result)[:300]}")
    finally:
        for p in procs:
            if p.poll() is None:
                p.terminate()
        for p in procs:
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()

    if a.case == "ok":
        passed = code == 0 and result.get("outcome") == "Released" and result.get("price", {}).get("amount") == a.price
    else:
        passed = code == 4 and result.get("offered") is False
    print("\n[e2e] stages (seconds from start):")
    for name, t, _ in stages:
        print(f"  {t:7.1f}  {name}")
    print(f"\n[e2e] case {a.case}: {'PASSED' if passed else 'FAILED'} (logs in {work})")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
