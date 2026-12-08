"""One real purchase on production, made the way a buyer's agent makes it: the lab's own test with the real arm (D39).

Runs on a test computer (the Mac), never on the lab PC, and never touches the robot. The lab PC's agent runs the order
on the real CR3A once the operator approves the proposal from the email (D35). Testnet only: a throwaway buyer whose
keys stay in the work directory, funded with Crow Test USDC from Crow's faucet once an offer has come.

  provider/.venv/bin/python scripts/real_test_buyer.py                     # the three waypoints of 2026-11-25, 30 %
  provider/.venv/bin/python scripts/real_test_buyer.py --order random      # an order a buyer could pick (D38)

  1. Checks the job API: the lab agent online and accepting, approving by email (or --any-approval).
  2. Writes the order and validates it at /api/validate, as a buyer's agent does: the lab PC answers.
  3. Runs scripts/crow_inbox_buyer.mts against the card: the proposal goes through Crow's request inbox, at the list
     price minus 1 tUSDC unless --price says otherwise. The operator opens the email "[ROaaS] proposal: ..." and
     clicks Approve.
  4. The buyer checks the offer (the card's seller, the proposed price), is funded from the faucet, funds the deal and
     follows it to its end. Each stage is printed with its time.

Exit 0 when the deal is Released at the proposed price. `--target staging` runs the same against the staging pair,
to test this script with the fake robot.
"""
import argparse
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "provider"))
sys.path.insert(0, str(REPO / "scripts"))
from roaas import USER_AGENT  # noqa: E402
from roaas.core.tasks import encode_task  # noqa: E402
from roaas.settlement import crow_terms  # noqa: E402
from staging_e2e import PRICING, PROVEN, random_order  # noqa: E402

TARGETS = {
    "production": ("https://roaas.roaas-cloud.workers.dev", "https://roaas-seller.roaas-cloud.workers.dev"),
    "staging": ("https://roaas-staging.roaas-cloud.workers.dev", "https://roaas-seller-staging.roaas-cloud.workers.dev"),
}
OPS = "https://api.crow.direct,https://api2.crow.direct"
T0 = time.time()
stages = []


def mark(name, detail=""):
    stages.append((name, time.time() - T0))
    print(f"[buyer {time.time() - T0:7.1f} s] {name}{': ' + detail if detail else ''}", flush=True)


def http(method, url, body=None, timeout=60):
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    data = None
    if body is not None:
        data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except ValueError:
            return e.code, {}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--order", choices=("proven", "random"), default="proven",
                    help="the three waypoints of 2026-11-25 (default), or one a buyer picks from the catalogue")
    ap.add_argument("--speed", type=int, default=30, help="with --order proven: the speed, percent (default 30)")
    ap.add_argument("--seed", type=int, help="with --order random: the draw's seed (printed, to repeat a draw)")
    ap.add_argument("--task", choices=("joint_waypoints", "repeatability"), help="with --order random: this task only")
    ap.add_argument("--max-recording", type=float, default=240, help="with --order random: longest recording, s")
    ap.add_argument("--price", help="proposed price, base units (default: the list price minus 1 tUSDC)")
    ap.add_argument("--window-days", type=float, help="ask for a longer delivery window (options.deliverWithinSec)")
    ap.add_argument("--offer-wait", type=int, default=1800, help="seconds to wait for the operator's approval")
    ap.add_argument("--any-approval", action="store_true", help="run even if the lab PC is not approving by email")
    ap.add_argument("--target", choices=tuple(TARGETS), default="production")
    ap.add_argument("--crow", default=str(Path.home() / "dev" / "crow"), help="Crow's repository, built")
    ap.add_argument("--work", help="work directory (default: a new temporary one)")
    a = ap.parse_args()
    api, seller = TARGETS[a.target]
    work = Path(a.work) if a.work else Path(tempfile.mkdtemp(prefix=f"roaas-buyer-{a.target}-"))
    work.mkdir(parents=True, exist_ok=True)
    print(f"[buyer] {a.target}: job API {api}, card {seller}/agent.json; logs in {work}")

    # 1. The lab must be there: a proposal that finds the agent off is dropped for good (D37).
    st, status = http("GET", f"{api}/api/status")
    if st != 200:
        sys.exit(f"[buyer] {api}/api/status answered {st}")
    if not status.get("online") or not status.get("accepting"):
        sys.exit(f"[buyer] the lab is not taking orders: {status.get('reason') or status}. On the lab PC: start the "
                 "agent, then `roaas ops status` (on duty, not paused).")
    if status.get("approval") != "email" and not a.any_approval:
        sys.exit(f"[buyer] the lab PC approves '{status.get('approval')}', not by email (D35): "
                 "Set-Content C:\\roaas\\approval-mode.txt email, then restart the agent (or --any-approval)")
    st, card = http("GET", f"{seller}/agent.json")
    if st != 200 or card.get("type") != "crow-agent":
        sys.exit(f"[buyer] the card answered {st}")
    mark("lab ready", f"agent online, approval {status.get('approval')}; card seller {card.get('seller')}")

    # 2. The order, validated by the lab PC as a buyer's agent would.
    if a.order == "random":
        import random
        seed = a.seed if a.seed is not None else secrets.randbits(32)
        order, list_price, what = random_order(random.Random(seed), a.task, a.max_recording)
        what = f"seed {seed}: {what}"
    else:
        now = datetime.now(timezone.utc)
        order = encode_task("dobot_cr3a", "joint_waypoints", f"labtest-{now:%Y%m%dT%H%M%S}", secrets.token_hex(16),
                            {"speed_factor": a.speed, "waypoints": [list(w) for w in PROVEN]},
                            issued_at_utc=f"{now:%Y-%m-%dT%H:%M:%SZ}")
        p = PRICING["joint_waypoints"]
        list_price = int(p["base"]) + int(p["per_waypoint"]) * len(PROVEN)
        what = f"joint_waypoints, {len(PROVEN)} waypoints of 2026-11-25, speed {a.speed}%, list {list_price / 1e6:g} tUSDC"
    st, v = http("POST", f"{api}/api/validate", {"orderText": order.decode()})
    if st != 200 or not v.get("ok"):
        sys.exit(f"[buyer] the lab refused the order ({st}): {v.get('errors') or v}")
    est = (v.get("estimate") or {}).get("recording_upper_s")
    (work / "order.json").write_bytes(order)
    scope = crow_terms.scope_for_order(order)
    (work / "order.scope.json").write_text(json.dumps(scope))
    price = a.price or str(list_price - 1_000_000)
    budget = str(int(price) + 10_000_000)
    options = {"deliverWithinSec": int(a.window_days * 86400)} if a.window_days else None
    mark("order validated by the lab", f"{what}; recording up to {est:.0f} s" if est else what)
    print(f"  order | {order.decode()}", flush=True)

    # 3. The buyer: proposal, the operator's approval, offer, funding, delivery, settlement.
    buyer_log, buyer_out = work / "buyer.log", work / "buyer.out"
    buyer = subprocess.Popen(
        ["node", str(REPO / "scripts" / "crow_inbox_buyer.mts"), f"{seller}/agent.json", str(work / "buyer-keys"),
         str(work / "order.scope.json"), price, budget, str(a.offer_wait), *([json.dumps(options)] if options else [])],
        cwd=work, stdin=subprocess.DEVNULL, stdout=open(buyer_out, "w"), stderr=open(buyer_log, "w"),
        env={**os.environ, "CROW_REPO": a.crow, "HOLDBACK_OPERATORS": OPS, "DELIVERY_TIMEOUT_S": "3600"})
    seen = 0
    try:
        while True:
            done = buyer.poll() is not None
            lines = buyer_log.read_text(errors="replace").splitlines() if buyer_log.exists() else []
            for line in lines[seen:]:
                try:
                    ev = json.loads(line)
                except ValueError:
                    print(f"  buyer | {line[:240]}", flush=True)
                    continue
                if "requestId" in ev and "posted" in ev and not any(s[0] == "proposal posted" for s in stages):
                    mark("proposal posted", f"request {ev['requestId']}, {int(price) / 1e6:g} tUSDC"
                         + (f", window {a.window_days:g} days" if options else ""))
                    print("\n  >>> Open the email \"[ROaaS] proposal: ...\", check the order and the price, and click "
                          "Approve.\n  >>> Then stand clear of the arm: it starts 10 s after the buyer pays.\n", flush=True)
                elif "offerFound" in ev:
                    mark("offer found (approved)", f"{ev['offerFound']}, nonce = request id: {ev.get('nonceIsRequestId')}")
                elif "offer" in ev and isinstance(ev["offer"], dict):
                    o = ev["offer"]
                    print(f"  offer | seller {o.get('seller')}, price {o.get('price', {}).get('amount')}, "
                          f"deliver by {o.get('deliverBy')}", flush=True)
                elif "funded" in ev:
                    mark("funded", f"paid {ev.get('paid', {}).get('amount')} base units: the lab PC starts the run")
                elif "error" in ev:
                    mark("buyer error", str(ev["error"])[:300])
                elif "proposal" not in ev and "posted" not in ev:
                    print(f"  buyer | {line[:240]}", flush=True)
            seen = len(lines)
            if done:
                break
            time.sleep(2)
    except KeyboardInterrupt:
        buyer.terminate()
        sys.exit("[buyer] stopped: a funded deal goes on without this script (follow it with `roaas ops job`)")
    result = {}
    for line in buyer_out.read_text().splitlines():
        try:
            result = json.loads(line)
        except ValueError:
            pass
    mark("buyer finished", f"exit {buyer.returncode}: outcome {result.get('outcome')}, "
         f"delivery {result.get('deliveryBytes')} bytes, commitment {result.get('commitmentId')}")
    passed = buyer.returncode == 0 and result.get("outcome") == "Released" \
        and result.get("price", {}).get("amount") == price
    print("\n[buyer] stages (seconds from start):")
    for name, t in stages:
        print(f"  {t:7.1f}  {name}")
    print(f"\n[buyer] {'PASSED: Released at the proposed price' if passed else 'NOT PASSED'} (logs in {work})")
    if result.get("offered") is False:
        print("[buyer] no offer came: the operator did not approve in time, or the proposal was dropped "
              "(`roaas ops inbox` on the lab PC shows what the lab saw)")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
