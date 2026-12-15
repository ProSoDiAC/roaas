"""Full local rehearsal of one ROaaS deal on Crow's simulator.

pnpm sim (local chain + 2 operators + adjudicators)  <-  Crow seller adapter --sim (our seller.json, rehearsal terms)
      ^                                                        |  quote/start/result
      |                                                        v
buy-with-signer.ts (Crow's buyer)                       ROaaS Worker (wrangler dev)  <-WS-  lab agent  ->  fake CR3A

Nothing touches a real robot (fake_dobot.py) or a real network (Crow's local chain, test tokens only).

Usage, from the roaas repository:
  python scripts/crow_sim_rehearsal.py <built clone of github.com/crow-direct/crow> . <empty work dir> <python with roaas deps> [--proposal] [--robot modalai_starling_2]

With --proposal (D30) the buyer proposes 1 tUSD below the list price and a 4-day window: the first quote is refused,
the operator accepts through the email's one-time link (read from the Worker's log), and the second quote is offered
at the proposed price. With --robot modalai_starling_2 the device is the fake Starling 2 (a 20 s sensor_capture,
carried by hand), priced by the second, and the Worker runs with ROBOT_ID=modalai_starling_2 (D41).
Needs: Node >= 22.18 with corepack (pnpm 12.16.1), `npm install` in cloud/, Python with cryptography + websockets.
Logs of every process stay in the work dir (sim.log, worker.log, fake.log, agent.log, adapter.log, buyer-*.out).
"""
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

PROPOSAL = "--proposal" in sys.argv
ARGV = [a for a in sys.argv[1:] if a != "--proposal"]
ROBOT = "dobot_cr3a"
if "--robot" in ARGV:
    i = ARGV.index("--robot")
    ROBOT = ARGV[i + 1]
    del ARGV[i:i + 2]
DRONE = ROBOT == "modalai_starling_2"
ARGS = ARGV
CROW, REPO, WORK = (Path(a).resolve() for a in ARGS[0:3])
PY = Path(os.path.abspath(ARGS[3]))                     # absolute, but not resolved: a venv's python is a symlink
WORK.mkdir(parents=True, exist_ok=True)
KIT = REPO / "kits" / "dobot_kit"
ADAPTER_KEY, LAB_TOKEN = "sim-adapter-key-123", "sim-lab-token-456"
QUOTE_CREDENTIAL = "sim-buyer-credential-789"
OPS = "http://127.0.0.1:8787,http://127.0.0.1:8788"
PRICING = {"token": "tUSD", "deliver_within_sec": 86400,
           "joint_waypoints": {"formula": "base + per_waypoint x waypoints", "base": "20000000", "per_waypoint": "1000000"},
           "repeatability": {"formula": "x", "base": "30000000", "per_waypoint": "1000000"}}
if DRONE:                                               # 20 + 1 x 20 s = 40 tUSD
    PRICING = {"token": "tUSD", "deliver_within_sec": 86400,
               "sensor_capture": {"formula": "base + per_second x duration_s", "base": "20000000", "per_second": "1000000"}}
procs = []


def start(name, args, cwd, env=None):
    log = open(WORK / f"{name}.log", "w")
    p = subprocess.Popen(args, cwd=cwd, stdout=log, stderr=subprocess.STDOUT, env={**os.environ, **(env or {})},
                         start_new_session=True)
    procs.append((name, p))
    return p


def wait_port(port, timeout=120, name=""):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
            return
        except OSError:
            time.sleep(0.5)
    raise SystemExit(f"{name}: port {port} never opened; see {WORK}/{name}.log")


def wait_log(name, pattern, timeout=120):
    t0 = time.time()
    while time.time() - t0 < timeout:
        text = (WORK / f"{name}.log").read_text(errors="replace")
        if re.search(pattern, text):
            return text
        time.sleep(0.5)
    raise SystemExit(f"{name}: '{pattern}' not seen; see {WORK}/{name}.log")


def stop_all():
    for name, p in reversed(procs):
        try:
            os.killpg(p.pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):      # already gone (macOS answers EPERM for a dead group)
            try:
                p.terminate()
            except ProcessLookupError:
                pass


try:
    pnpm = ["corepack", "pnpm@12.16.1"]
    start("sim", pnpm + ["sim"], CROW, {"COREPACK_ENABLE_DOWNLOAD_PROMPT": "0"})
    wait_port(8780, name="sim"); wait_port(8787, name="sim"); wait_port(8788, name="sim")
    print("[e2e] Crow sim up")

    start("worker", ["npx", "--no-install", "wrangler", "dev", "--port", "8799", "--ip", "127.0.0.1",
                     "--persist-to", str(WORK / "wstate"), "--var", f"ADAPTER_KEY:{ADAPTER_KEY}",
                     "--var", f"LAB_TOKEN:{LAB_TOKEN}", "--var", f"OPERATORS:{OPS}",
                     "--var", "PUBLIC_BASE:https://roaas-dev.example.workers.dev", "--var", "LOG_NOTIFY_BODY:1",
                     "--var", f"PRICING_JSON:{json.dumps(PRICING)}", "--var", f"ROBOT_ID:{ROBOT}"], REPO / "cloud",
          {"WRANGLER_SEND_METRICS": "false", "CI": "1"})
    wait_port(8799, name="worker")
    print("[e2e] ROaaS Worker up (wrangler dev :8799)")

    if not DRONE:                                       # the fake drone runs inside the agent (host 127.0.0.1)
        start("fake", [str(PY), "fake_dobot.py", "--dashboard-port", "39997", "--feedback-port", "39002"], KIT)
        wait_port(39997, name="fake")

    # the lab key, then the rehearsal terms pinned to it
    env_py = {"PYTHONPATH": str(REPO / "provider")}
    fp = subprocess.run([str(PY), "-c", "from roaas.robots.dobot_cr3a.kit import signers as s; import sys;"
                         "print(s.fingerprint(s.make_signer('software', sys.argv[1]).public_key()))", str(WORK / "keys")],
                        capture_output=True, text=True, env={**os.environ, **env_py}).stdout.strip().splitlines()[-1]
    (WORK / "pricing.json").write_text(json.dumps(PRICING))
    subprocess.run([str(PY), "-m", "roaas.cli", "offers", "build", "--robot", ROBOT, "--fingerprint", fp, "--job-api", "http://127.0.0.1:8799",
                    "--out", str(WORK / "seller"), "--rehearsal", "--pricing", str(WORK / "pricing.json")],
                   check=True, env={**os.environ, **env_py})
    print(f"[e2e] rehearsal terms pinned to lab key {fp[:16]}…")
    # D43: public terms only, as scripts/seller-worker/prepare.mts sets them. Crow's adapter takes `disclosure` since
    # T-207 (2026-12-11), and its buyer asks for a private deal first; a Crow from before refuses the field.
    core = (CROW / "examples" / "seller-adapter-core.ts").read_text()
    keys = re.search(r"export const FILE_KEYS = \[([^\]]*)\]", core)
    if not keys:
        raise SystemExit(f"{CROW}/examples/seller-adapter-core.ts lists no FILE_KEYS")
    if "'disclosure'" in keys.group(1):
        seller_file = WORK / "seller" / "seller.json"
        seller_file.write_text(json.dumps({**json.loads(seller_file.read_text()), "disclosure": "public"}, indent=2) + "\n")
        print("[e2e] seller adapter: public terms only (D43)")

    if DRONE:
        (WORK / "drone_info.json").write_text(json.dumps({"model": "ModalAI Starling 2 (fake)"}))
        device = ["--robot", ROBOT, "--robot-info", str(WORK / "drone_info.json"), "--connection", "fake_sleep_s=3"]
    else:
        device = ["--robot-info", str(KIT / "lab_limits_cr3a.json"), "--dashboard-port", "39997", "--feedback-port", "39002"]
    start("agent", [str(PY), "-m", "roaas.cli", "agent", "--cloud", "http://127.0.0.1:8799", *device,
                    "--keys-dir", str(WORK / "keys"), "--out", str(WORK / "episodes"), "--crow-operators", OPS], WORK,
          {**env_py, "ROAAS_LAB_TOKEN": LAB_TOKEN, "PYTHONUNBUFFERED": "1"})
    wait_log("agent", r"connected to")
    print("[e2e] lab agent connected")

    start("adapter", ["node", str(CROW / "examples" / "seller-adapter.ts"), str(WORK / "seller" / "seller.json"), "--sim"],
          WORK, {"ROAAS_JOB_API_KEY": ADAPTER_KEY, "ROAAS_QUOTE_CREDENTIALS": "sim-other-buyer," + QUOTE_CREDENTIAL})
    wait_log("adapter", r"serves POST", 180)
    print("[e2e] Crow seller adapter up (:8791)")
    import urllib.error
    import urllib.request
    for cred in (None, "wrong-credential"):                       # D27: no quote without one of our credentials
        req = urllib.request.Request("http://127.0.0.1:8791/quote", data=b"{}", method="POST",
                                     headers={"content-type": "application/json",
                                              **({"authorization": f"Bearer {cred}"} if cred else {})})
        try:
            urllib.request.urlopen(req, timeout=20)
            raise SystemExit(f"quote served without a valid credential ({cred})")
        except urllib.error.HTTPError as e:
            if e.code != 401:
                raise SystemExit(f"quote without a valid credential answered {e.code}, not 401")
    print("[e2e] quotes without a valid credential: 401")

    what = ("'modalai_starling_2','sensor_capture','sim-deal-001','5a5a5a5a5a5a5a5a5a5a5a5a5a5a5a5a',"
            "{'duration_s':20,'motion':'handheld'}," if DRONE else
            "'dobot_cr3a','joint_waypoints','sim-deal-001','5a5a5a5a5a5a5a5a5a5a5a5a5a5a5a5a',"
            "{'speed_factor':100,'waypoints':[[5,-5,10,10,-10,20],[-5,5,-10,-10,10,-20]]},")
    order = subprocess.run([str(PY), "-c", "from roaas.core.tasks import encode_task; import sys; sys.stdout.write("
                            "encode_task(" + what + "issued_at_utc='2026-11-25T00:00:00Z').decode())"],
                           capture_output=True, text=True, env={**os.environ, **env_py}).stdout
    (WORK / "order.json").write_text(order)
    scope = json.loads(subprocess.run([str(PY), "-m", "roaas.cli", "scope", str(WORK / "order.json")],
                                      capture_output=True, text=True, env={**os.environ, **env_py}).stdout)
    buyer_env = {"HOLDBACK_OPERATORS": OPS, "CROW_QUOTE_CREDENTIAL": QUOTE_CREDENTIAL}   # D27: quotes need a credential
    options = {"offerPrice": "21000000", "deliverWithinSec": 4 * 86400} if PROPOSAL else None   # list price: 22 tUSD

    def buyer_quote(tag):
        return subprocess.run(["node", str(CROW / "examples" / "buy-with-signer.ts"), "http://127.0.0.1:8791/quote",
                               str(WORK / "buyer-keys"), json.dumps(scope), "100000000", "http://127.0.0.1:8791/defaults",
                               *([json.dumps(options)] if options else [])],
                              cwd=WORK, capture_output=True, text=True, env={**os.environ, **buyer_env}, timeout=300)

    for _ in range(120):                                          # the lab must be accepting before any quote
        st = json.loads(urllib.request.urlopen("http://127.0.0.1:8799/api/status").read())
        if st.get("accepting"):
            break
        time.sleep(0.5)
    else:
        raise SystemExit(f"the lab never accepted quotes: {st}")
    if PROPOSAL:
        r = buyer_quote("proposal")
        (WORK / "buyer-proposal.out").write_text(r.stdout + "\n--- stderr ---\n" + r.stderr)
        if r.returncode == 3:
            raise SystemExit(f"the proposal was offered before the operator decided; see {WORK}/buyer-proposal.out")
        status = json.loads(urllib.request.urlopen(f"http://127.0.0.1:8799/api/proposals/{scope['orderSha256']}").read())
        print(f"[e2e] proposal refused for now (buyer exit {r.returncode}); status: {status['proposals'][0]['state']}")
        token = re.findall(r"/p/([A-Za-z0-9_-]{43})", (WORK / "worker.log").read_text(errors="replace"))[-1]
        page = urllib.request.urlopen(f"http://127.0.0.1:8799/p/{token}").read().decode()
        assert "21 tUSDC" in page and "22 tUSDC" in page, page
        done = urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:8799/p/{token}", data=b"decision=accept",
                                                             method="POST")).read().decode()
        assert "Accepted" in done, done
        print("[e2e] the operator accepted through the email's link")
    r = buyer_quote("offer")
    (WORK / "buyer-quote.out").write_text(r.stdout + "\n--- stderr ---\n" + r.stderr)
    print(f"[e2e] buyer quote: exit {r.returncode}")
    approve = [l for l in r.stderr.splitlines() if "approve" in l and "buy-with-signer" in l]
    if r.returncode != 3 or not approve:
        raise SystemExit(f"buyer did not stop for approval; see {WORK}/buyer-quote.out")
    cid = re.search(r"0x[0-9a-f]{64}", approve[-1]).group(0)
    # D43: a private deal seals the order, so our job API would refuse its start (409) until deliverBy.
    served = json.loads(urllib.request.urlopen(f"http://127.0.0.1:8787/v1/commitments/{cid}/terms").read())
    level = (served.get("terms", served).get("disclosure") or {}).get("level")
    if level != "public":
        raise SystemExit(f"the offer {cid[:18]}… is at disclosure level {level}, not public: the job API cannot read "
                         f"its order (D43); see {WORK}/adapter.log")
    print("[e2e] the offer's terms are public")
    if PROPOSAL:
        try:
            terms = json.loads(urllib.request.urlopen(f"http://127.0.0.1:8787/v1/commitments/{cid}/terms").read())
            t = terms.get("terms", terms)
            print(f"[e2e] offered price {t['price']['amount']} (proposed 21000000), timing {json.dumps(t['timing'])}")
        except Exception as e:                                  # only a report: the buyer's own output has the price
            print(f"[e2e] terms not read from the operator ({e}); see {WORK}/buyer-quote.out")
    print(f"[e2e] offer {cid[:18]}… shown to the buyer; approving (funds the hold)")
    r = subprocess.run(["node", str(CROW / "examples" / "buy-with-signer.ts"), "approve", str(WORK / "buyer-keys"), cid,
                        "100000000"], cwd=WORK, capture_output=True, text=True, env={**os.environ, **buyer_env}, timeout=900)
    (WORK / "buyer-approve.out").write_text(r.stdout + "\n--- stderr ---\n" + r.stderr)
    print(f"[e2e] buyer approve: exit {r.returncode}")
    tail = (r.stderr.strip().splitlines() or [""])[-12:]
    print("\n".join("    " + l for l in tail))
finally:
    stop_all()
