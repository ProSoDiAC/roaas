# Staging: whole deals on Sepolia with the fake robot (D34)

A copy of the service that sells runs of the **fake robot** on Crow's real test network (Sepolia), so that a whole
deal can be tested from any computer, without the lab, the lab PC or the arm. Production is untouched.

| Piece | Address | What it is |
| --- | --- | --- |
| Job API | `https://roaas-staging.roaas-cloud.workers.dev` | The job API's own code (`cloud/`), configured by `staging/wrangler.jsonc` |
| Seller Worker | `https://roaas-seller-staging.roaas-cloud.workers.dev` | Crow's seller Worker (as D33), configured by `staging/crow/` |
| Card | `https://roaas-seller-staging.roaas-cloud.workers.dev/agent.json` | What a buyer reads |
| Agent + fake robot | the test computer | `roaas agent` without `--live`, and the lab kit's `fake_dobot.py` |

The terms in `staging/crow/` accept **only** a simulator run (`recorder.simulator` true), signed by a test key, so a
staging deal can never be mistaken for a real run, and the lab's agent declines it.

## Setting it up (done on 2026-12-03)

1. **The test signing key**, on the test computer, never on the lab PC:
   ```bash
   PYTHONPATH=provider provider/.venv/bin/python -c "from roaas.robots.dobot_cr3a.kit import signers as s; import sys; \
     print(s.fingerprint(s.make_signer('software', sys.argv[1]).public_key()))" ~/dev/roaas/secrets/staging/keys
   ```
2. **The staging terms**, pinned to that key's fingerprint, then commit them:
   ```bash
   PYTHONPATH=provider python3 -m roaas.cli offers build --fingerprint <fp> \
     --job-api https://roaas-staging.roaas-cloud.workers.dev --out staging/crow --rehearsal --pricing crow/pricing.json
   ```
3. **Four credentials,** random and for staging only, as repository secrets (`gh secret set NAME`, value on standard
   input): `STAGING_ADAPTER_KEY`, `STAGING_LAB_TOKEN`, `STAGING_QUOTE_CREDENTIALS`, `STAGING_INBOX_APPROVERS`. The
   test computer keeps a copy in `~/dev/roaas/secrets/staging.json` (mode 600; the test reads the lab token and the
   approval credential from it).
4. **Deploy:** Actions → **Staging** → Run workflow, type `DEPLOY STAGING`, tick `make_key` the first time. The log
   prints the staging selling address; set the repository variable `STAGING_SELLER_PAYOUT` to it. Run the workflow
   again after a change to `cloud/`, `staging/` or the Crow pins.

## Running a test

From the repository, on the test computer, with Crow's repository built in `~/dev/crow` (Node 22.18 or later):

```bash
provider/.venv/bin/python scripts/staging_e2e.py                     # a whole deal: must end Released
provider/.venv/bin/python scripts/staging_e2e.py --by-email          # you click Approve in the email (D35)
provider/.venv/bin/python scripts/staging_e2e.py --by-hand           # you approve on the staging /inbox page
provider/.venv/bin/python scripts/staging_e2e.py --case out-of-limits   # J1 = 25 deg: no offer
provider/.venv/bin/python scripts/staging_e2e.py --case decline        # the operator declines: no offer
provider/.venv/bin/python scripts/staging_e2e.py --case agent-off      # the agent is off: the proposal is dropped
provider/.venv/bin/python scripts/staging_e2e.py --order random       # an order a buyer picks from the catalogue (D38)
```

`--order random` draws what a buyer could ask for from `crow/offers.json`: the task, the waypoints and every joint
in the envelope, the speed (up to 75), a price from 80 % to 120 % of the list, and sometimes a longer window. It
prints the seed: `--seed N` repeats a draw, `--task` keeps one task, `--max-recording` bounds the run's length.

The agent runs as the lab PC does with approval by email (D35, `--approval email`; `--approval simulator` runs every
job as before). It prints each stage with its time and ends `PASSED` or `FAILED`; logs, the order and the episode stay in the work
directory it names. A run of the `ok` case takes one grant from Crow's faucet (test tokens), so keep to a few runs a
day.

- **After a deploy, wait two minutes before a test.** The job API's Durable Object can keep the old code for a
  minute or more after the workflow ends (on 2026-12-04 a job started 72 s after a deploy ran on the old code, so it
  got no settlement watch). The same holds for production: deploy when no job is in progress.
- **Emails, as on a real job** ("funded", "delivered", and the last one, "COMPLETED AND PAID" when Crow releases the
  payment, or "NOT paid" when it refunds the buyer), come from "ROaaS staging" once `RESEND_API_KEY` and
  `NOTIFY_TO` are set as secrets of the Worker `roaas-staging` in the Cloudflare dashboard (Workers & Pages →
  roaas-staging → Settings → Variables and Secrets, type Secret). A separate Resend API key for staging is best.
- **One agent at a time.** The test refuses to start if an agent already holds the staging connection.
- **The approval answer** comes back with the time the seller Worker took to sign the offer. A CPU-limit error
  (Workers Free plan, 10 ms) shows there as HTTP 503.
- **Nothing here reaches production:** other Workers, other credentials, another selling key, another signing key.
- **Known issues (Q15).** The staging seller Worker carries a one-line patch to Crow's code so that it can read the
  inbox on Cloudflare (`PATCH_INBOX_FETCH`). Crow's Worker forgets its inbox entries whenever its Durable Object
  restarts (about every 50 s when idle), so an answered request can show up again on `/inbox` while it has not
  expired: answer each request once.
- **Watching everything** (four terminals, from the repository; the tokens are read from the backup file, never
  printed):
  ```bash
  # in each terminal
  export ROAAS_CLOUD=https://roaas-staging.roaas-cloud.workers.dev
  export ROAAS_LAB_TOKEN=$(python3 -c "import json;print(json.load(open('secrets/staging.json'))['STAGING_LAB_TOKEN'])")
  # 1. the deal: stages, the agent's window (what the lab PC shows) and the buyer's side
  provider/.venv/bin/python scripts/staging_e2e.py --by-email
  # 2. the job API, every 3 s
  while true; do clear; date; for c in status inbox queue job; do provider/.venv/bin/roaas ops $c | head -14; echo; done; sleep 3; done
  # 3. the newest job's deal on Crow (Held, Delivered, Released), every 5 s
  while true; do CID=$(provider/.venv/bin/roaas ops job | sed -n 's/^  commitment  //p'); curl -s https://api.crow.direct/v1/commitments/$CID | python3 -c "import json,sys;d=json.load(sys.stdin);print(d.get('commitmentId','?')[:14],d.get('updatedAt','-'),d.get('escrowState','not on Crow yet'))"; sleep 5; done
  # 4. the seller Worker's requests
  APPROVER=$(python3 -c "import json;print(json.load(open('secrets/staging.json'))['STAGING_INBOX_APPROVERS'].split(',')[0])")
  curl -s -H "Authorization: Bearer $APPROVER" https://roaas-seller-staging.roaas-cloud.workers.dev/requests | python3 -m json.tool
  ```
- **The live log:** Actions → **Staging log** → Run workflow (Worker, minutes); start it, wait a minute, then run a
  test. It prints each request's outcome and the Worker's own log lines (public: staging only).

## The drone's staging pair (D42, D44)

The ModalAI Starling 2 has its own pair, beside the CR3A's: the job API `roaas-starling-staging`
(`staging/starling/wrangler.jsonc`, ROBOT_ID modalai_starling_2) and the seller Worker `roaas-seller-starling-staging`
(rehearsal terms in `staging/starling/crow/`, pinned to the same staging test key). Deployed by
`.github/workflows/staging-starling.yml` ("Staging drone", type DEPLOY DRONE STAGING; `make_key` the first time, then
set the variable STARLING_STAGING_SELLER_PAYOUT to the printed address). Its credentials are the repository secrets
STARLING_STAGING_ADAPTER_KEY, _LAB_TOKEN, _QUOTE_CREDENTIALS, _INBOX_APPROVERS, backed up in
`~/dev/roaas/secrets/starling-staging.json` (the same key names as `staging.json`).

```
provider/.venv/bin/python scripts/staging_e2e.py --robot modalai_starling_2            # ok: Released at list - 1 tUSDC
provider/.venv/bin/python scripts/staging_e2e.py --robot modalai_starling_2 --case out-of-limits   # 120 s: no offer
provider/.venv/bin/python scripts/staging_e2e.py --robot modalai_starling_2 --order random
provider/.venv/bin/python scripts/staging_e2e.py --robot modalai_starling_2 --approval email      # as the CR3A (D35)
```

The order is a `field_survey` (1.25 m, 60 s; `--order random` draws 100 to 150 cm and 40 to 90 s). The fake drone runs
inside the agent on this computer and flies its simulated PX4 in virtual time, so a flight takes a few seconds; its
transmitter is always "connected". Its agent runs as the simulator's unless `--approval email` is given (the drone
takes every approval mode since D44, never without the pilot's transmitter); the operator's step is the request's
approval through the job API, as for the CR3A. The pair needs a redeploy ("Staging drone") whenever the drone's Crow
checks change, so that its seller Worker offers the new template.
