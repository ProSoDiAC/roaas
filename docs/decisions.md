# Decision log

Newest last. "Open" items are waiting for a decision.

## 2026-11-25

**D1. Name: ROaaS.** "RaaS" was dropped: in security it usually means *Ransomware-as-a-Service*.
"ROAAS" is also an aviation acronym (Runway Overrun Awareness and Alerting System). That is a different
field, so the clash is acceptable. No trademark search was done.

**D2. Testnet only.** Sepolia and Crow Test USDC. No institutional approval is needed for the testnet
demo. Before any real-value use, the following must be cleared:

- use of the lab's robot by the lab head or supervisor;
- running jobs for outside parties, and unattended mode, with the university's safety office (the user reports its
  approval on 2026-12-03, see D27);
- network use of the lab PC with IT;
- commercial activity "conto terzi" (invoicing, VAT, receiving crypto as a public body);
- compatibility with the PhD scholarship.

**D3. Hosting.**

- **Crow seller adapter:** hosted by Crow on Cloudflare (hosted sellers, Crow ADR-0037). This is assumed
  while the confirmation from Crow is pending. Fallback 1: our own Cloudflare Worker using Crow's
  `apps/hosted-sellers`. Fallback 2: the Node adapter behind a tunnel.
- **Public job API and site:** Vercel. The Hobby plan is for non-commercial use only; real sales need Pro.
- **Lab agent:** runs on the lab mini PC and makes outbound connections only. No open ports, no VPN, no
  tunnel. It re-validates every job against its local limits and does not trust the cloud.

**D4. Checks: deterministic only.** Template `checks-only`, no AI rubric. Adopt Crow's `signature_valid`
check (ADR-0045, proposed 2026-11-25) as soon as the adjudicators run it.

**D5. Approval policy.** It is configurable.

- Now: `on-site`. The operator is notified by email and types `ENABLE` at the mini PC console.
- Later: `auto`. According to the lab, the cell's physical safety measures are already in place; only the
  camera is missing. Switching to `auto` also requires revising the project brief, which today calls
  operator approval non-negotiable.

**D6. Keys (testnet).** One new secp256k1 key, used only for this project. It is stored as a secret of the
service that hosts the adapter, with an encrypted backup protected by a passphrase. Payout goes to the
same address for now.

**Required before any real-value deployment:**

- the hot signing key is kept separate from the payout address (`payoutAddress`), which lives on a
  hardware wallet;
- a separate signer (`CROW_SIGNER_URL`) where possible;
- a fresh key, never reused from testnet;
- a written plan for key rotation and for a compromised key.

**D7. Privacy of the delivery.**

- `recorder.target_host` and `recorder.host_os` are removed.
- `serial_hmac_sha256` is kept, which requires `DOBOT_SERIAL_SALT` on the lab PC.
- The buyer's nonce and waypoints become public in the deal terms. This is acceptable: it reveals what was
  ordered and creates no security risk.

**D8. The deal is bound into the signed manifest.** The manifest carries `commitmentId` and the buyer's
address (manifest schema `dobot-episode/0.6`). The verifier stays backwards compatible.

**D9. Online gating.** The lab agent sends a heartbeat with the robot's status. Quotes are refused when:

- the last heartbeat is older than 30 s;
- the robot is not ready (an alarm is active, or it is not in TCP mode);
- (on-site phase) the operator is off duty.

**D10. Manual path kept.** Orders by email or Telegram still work. `run_order.py` keeps working as a
fallback, and manual orders can enter the same queue (`--manual`) so that the robot runs one job at a time.

**D11. Offers.** Two very simple templates. Prices and deadlines are placeholders.
`max_speed_factor` stays at 100; lowering it for unknown buyers is a possible future change.

**D12. Notifications** to the operator by email.

**D13. Language.** Code and docs in English.

**D14. Two-level delivery (option A)** removes the about-60-s limit set by Crow's 1 MiB cap.

- **The Crow delivery (at most 1 MiB)** holds:
  - the signed manifest and a summary (status, arrivals at each waypoint, violations);
  - a telemetry preview in **plain JSON**, so that the checks can read it: time, positions and speeds,
    downsampled just enough to fit. Measured on the real CR3A: at 125 Hz the preview fits about 1.6 min,
    at 25 Hz about 8 min;
  - a link, a random decryption key and the SHA-256 of the full 125 Hz telemetry.
- **The full telemetry** is stored encrypted by us (Vercel Blob). The buyer gets the key only when the deal
  is released, and the hash is already in the signed manifest.
- **The trade-off:** the availability of the full file depends on us and is not held in escrow, so we
  commit to keeping it for N days (placeholder).
- **Follow-ups:**
  - a more compact encoding (option B) is a later optimisation;
  - a larger limit is asked of Crow (`questions-for-crow.md`, Q3);
  - the kit's fixed 90 s motion timeout becomes derived from the estimated duration.

**D15. Wired robot link in place (kit v0.4.5).**
- The controller's LAN1 is `192.168.5.1`.
- The mini PC's Ethernet is `192.168.5.100/24`, with no gateway and no DNS; internet goes over the PC's
  Wi-Fi.
- The first real recording over the cable has no resyncs and no gaps (`CROW_SELLER_REPORT.md`, section 8).

**D16. The robot must start disabled.** The lab agent starts a job only when:
- the dashboard answers, which means TCP mode is on and DobotStudio Pro is not holding the robot in online
  mode;
- `RobotMode` is 4, "disabled";
- there are no alarms.

Otherwise the robot is reported as not ready, and quotes are refused. Context: in the first real recording the
arm was already enabled (mode 5) before the operator confirmed.

**D17. Robot metadata.**
- Fill in the real factory `calibration_date` in the private `robot_info_cr3a.json` on the mini PC.
- If DobotStudio Pro allows it, set the controller clock, which is about 7 h off.
- Neither blocks the work: absolute time comes from the PC's NTP clock.
- **Update 2026-12-02:** DobotStudio Pro allows it (Settings → System settings → System time, administrator
  role, Default or Manual mode, no project running); the TCP/IP protocol has no command for it. Steps in
  `docs/setup/controller-clock.md`.

**D18. Crow's one-run pilot coexists with ROaaS.** Rafa's setup page "Sell one robot run through Crow"
describes a pilot run entirely on the robot PC:
- `crow_bridge.py` on 127.0.0.1:8790;
- Crow's `serve.mjs` adapter on 127.0.0.1:8791;
- the offer is made by the seller, with Crow's order and Crow's buyer agent, and coordinated with Rafa on
  Telegram;
- the telemetry is gzipped inside one JSON file of at most 1 MiB.

It uses the same kit, the same rules (the arm moves only once the payment is locked, and only after the
operator's `ENABLE`) and the same kind of signed bundle, so it is a valid first step. ROaaS generalises it
into an always-on service: a Vercel job API, a hosted adapter, an outbound-only lab agent and two-level
deliveries.

To keep the pilot intact, ROaaS never edits the kit on the robot PC (`C:\dobot_kit`): its code lives in
`provider/`.

Fact learnt from the page: the operators refuse `deliverWithinSec` ≤ 7200 s (`fundBy < deliverBy`), so
every deal's delivery window must exceed 2 h, even in `auto` mode.

**D19. Phase 4: the checks use Crow's new proof kinds** (added to Crow on 2026-11-25:
`signature_valid`, `equal_lengths`, `monotonic_column`, `passes_through`).

- **The checkable preview moves inside the signed manifest,** as integer series (ms, millidegrees,
  millidegrees per second), with every arrival sample kept. `signature_valid` with `jsonEquals: /manifest`
  ties every series the other checks read to the lab's key; a hash alone would not tie them.
- **`recorder.simulator`** replaces `target_host` for the "not a simulator" check.
- **Rehearsal terms** (`crow/rehearsal/`) accept simulator runs only, as in Crow's pilot bridge.
- **Scope fields:** `task`, `orderText`, `nonce`, `orderSha256`, the pilot bridge's fields plus `task`.
- **`passes_through`** against the buyer's waypoints waits for per-deal integer waypoints in the terms (Q11).
- **Verified offline with Crow's adjudicator code** (commit `423ffcd`): good deliveries are accepted and every
  tampering is rejected (ARCHITECTURE §4.5).

**D20. Cloudflare instead of Vercel** (phase 5, on advice received by the lab). The job API is a Cloudflare
Worker on the free plan, with one SQLite Durable Object per robot.

- **The Durable Object holds** the quotes, the job queue, the robot's status, and the files (deliveries and
  encrypted telemetry, in 1 MB chunks, deleted after the retention period). There is no R2, which might need
  a payment method.
- **The lab agent connects OUT over one WebSocket** (WebSocket hibernation, free while idle). It validates
  every quote with the lab's own Python rules, so the rules have one source; it receives jobs and uploads
  results over HTTPS.
- **"Robot online"** means: the socket is connected, there is a fresh status, the robot is ready (D16) and
  the operator is on duty.
- **At start, the Worker reads from Crow's operators** that the hold is funded, the real `deliverBy`, the
  buyer's address, and that the terms name the quoted order (`orderSha256`).
- **The quote rate limit is global:** the seller adapter does not pass the buyer to `quote`.
- **Verified locally:** with `wrangler dev`, the lab agent and the fake robot (`tests/test_cloud_local.py`).
  A full deal on Crow's simulator (`scripts/crow_sim_rehearsal.py`), with Crow's own seller adapter and buyer,
  ends **Released**.

**D21. Phase 6: operator controls.**

- **Operator state lives in the cloud** (`on_duty`, `paused`), changed with `roaas ops open|close|pause|resume`.
  The agent's `hello` sets `on_duty`.
- **On-site approval is per job:** the operator types `ENABLE <code>` (the job's last 4 characters), so a
  prompt left on screen cannot approve another job. `DECLINE` refuses the job for good; Enter leaves it
  waiting, and `roaas ops retry` asks again. `roaas ops decline` refuses from anywhere.
- **Emails** (when Resend is configured): a funded job, a failed or declined job, and the agent disconnecting
  while the operator is on duty.
- **No web page for now:** the CLI covers the routine (docs/OPERATOR.md).

## 2026-11-26

**D22. The lab agent gets the pilot bridge's safety guards.** The mini PC passed the read-only checks, the test
suite (first run on Windows) and the rehearsal on the fake robot (`docs/setup/minipc-agent-brief.md`, parts 1
and 3). Compared with what Crow's pilot bridge does on the same PC, the agent lacked five guards. Now:

- **Type-ahead is discarded** before the approval prompt (`msvcrt` on Windows, `termios` elsewhere): nothing
  typed earlier can answer it. To try by hand on the mini PC.
- **The recorder starts only after approval:** a test now proves it (no episode folder while the operator is
  asked; the first sample is later than the answer).
- **The deal's own checks run in the lab before upload** (`roaas.settlement.crow_checks`): json_schema (Crow's
  subset), signature_valid, equal_lengths, monotonic_column, hidden_characters_max. A delivery Crow would refuse
  ends as a failed job that can be retried, instead of a lost order. On six deliveries (good, production terms
  on the simulator, edited manifest, re-signed bad previews, a hidden character) the verdicts equal those of
  Crow's `check-delivery.ts`, check by check. A kind the lab does not run fails closed: before adding
  `passes_through` (Q11) to the templates, port it too.
- **The terms come from Crow, not from our cloud:** the agent reads them from the operators, declines a deal
  whose terms do not name the order, and declines rehearsal terms on the real robot or production terms on the
  simulator. `--live` is refused on `127.0.0.1`. Record-only runs do not exist in ROaaS (the manifest says
  `record_only: false`, and the templates check it).
- **The deadline is checked again after `ENABLE`** (600 s margin plus the estimate), before anything starts.
- **A run cut by a crash becomes `failed`** ("interrupted") when the agent reconnects without it in hand, and is
  never sent again by itself; only `roaas ops retry` does. Before, the Durable Object re-sent `running` and
  `failed` jobs to every new connection.

Verified: 76 tests on Python 3.10 (with the local Worker and Crow's code), 67 on 3.9 and 3.14, and a full deal
on Crow's local simulator, Released, with the agent reading the terms from the simulated operators.

**D23. Worker deployed on Cloudflare** (`https://roaas.roaas-cloud.workers.dev`, the account's own workers.dev
subdomain, chosen by wrangler at the first deploy). Secrets `ADAPTER_KEY` and `LAB_TOKEN` are uploaded with the
deploy; the Worker refuses every protected route while they are missing. Checked from the Mac: protected routes
answer 401 without the key or token, and an agent with the fake robot, off duty, shows as online in
`roaas ops status`. Found on the way: Cloudflare refuses Python's default User-Agent (403, error 1010) on our
Worker **and on Crow's API**, so every request of the `roaas` package now names itself. `crow/` is rebuilt with
the real URL and the Crow Test USDC address; the prices are still placeholders, so quotes fail until they are
set.

## 2026-11-30

**D24. Checked against Crow's repository of 2026-11-30 (commit `29814a5d`, 203 commits after `423ffcd`).**
Rafa announced a deploy and a clean-up "to make the outcome more reliable". What changes for us:

- **Nothing in the seller adapter's contract with our Worker:** quote, start, result, `X-ROaaS-Key` and
  `Idempotency-Key` are unchanged. The new optional settings (`rubricTiming`, `shareDelivery`) concern deals
  judged by a panel; ours are checks-only.
- **Three rules in the checks**, now ported to `roaas.settlement.crow_checks`: a `pattern` that meets a string over
  10,000 code points fails its check, even under `not`, `anyOf` or `oneOf` (D103); a value nested deeper than
  1,000 levels fails `const`, `enum` and `uniqueItems`; judgment reads at most 1 MiB of plaintext, also counted
  once normalized (D108). Our patterns apply only to short strings, so our deliveries are not affected.
- **Verified:** on eight deliveries (the six of D22, plus an over-long string and an over-deep value) our
  verdicts equal those of Crow's `check-delivery.ts` at `29814a5d`, check by check. 77 tests pass on Python 3.14
  (with the local Worker and Crow's code), 68 on 3.9.
- **Q2 answered:** the three Sepolia adjudicators list all the check kinds our templates use.
- **Crow's clone now lives in `~/dev/crow`** (built with `corepack pnpm install --frozen-lockfile && corepack
  pnpm build`), and the provider's test environment in `provider/.venv` (Python 3.14), so a new session can run
  the cross-checks without setting anything up.

**D25. Prices anchored at 200 tUSDC per run.** For Crow's pilot Rafa asked for a price of 200 tUSDC ("$200"),
not 200 base units (0.0002 tUSDC); Crow Test USDC has 6 decimals, so 200 tUSDC is `200000000`. ROaaS takes the
same anchor:

- **`joint_waypoints`:** 170 tUSDC plus 10 per waypoint. The pilot's order (`crow-case-0001`, 3 waypoints)
  costs exactly 200 under ROaaS too, by the Worker's own `priceFor`.
- **`repeatability`:** 170 tUSDC plus 10 per waypoint and repetition (3 waypoints × 5 repetitions: 320).
- **Funds:** the testnet faucet grants 1,000 tUSDC per request (up to 1,000,000), so a buyer can pay this.
- These are test tokens with no value; real prices are a later decision (D2).

## 2026-12-01

**D26. Crow's one-run pilot: Released on Sepolia with the real CR3A.** The lab ran Crow's pilot (D18): Rafa's
bridge and Crow's seller tool on the mini PC, kit v0.4.5, one order from Crow's buyer agent. ROaaS code was not
used. From Crow's public API and the episode's manifest:

| | |
|---|---|
| Commitment | `0x4fa1d608600532ea539fc9013ea013f0182924affd2f3dff2e16774194fcbea7`, **Released** 2026-12-01 10:09:00 UTC |
| Price | 200 tUSDC (`200000000`), plus 1 tUSDC adjudicator fee paid by the buyer; delivery window 24 h |
| Times (UTC) | offered 10:03:04, adjudicator accepted 10:03:06, agreed and funded 10:07:24, delivered 10:08:48 (84 s after funding, ENABLE included), judged and released 10:09:00 (12 s after delivery) |
| Order | 3 waypoints at 30% speed, legacy CR3A order format |
| Run | 22.18 s recorded, 2,770 samples (125 Hz; controller period median 8 ms, max 13 ms, no gap over 16 ms), 1440-byte messages only, robot modes 4 → 5 → 7 |
| Quality | 0 spec violations, 0 continuity violations, 0 resyncs, 0 dropped frames |
| Delivery | 153,927 bytes (gzipped telemetry inside one JSON); all 11 of the pilot's checks passed, `target-host` included |
| Clock | PC minus controller: 25,246 s (7.01 h), spread 5.7 ms: the controller clock is still off (D17) |

**What it proves:** the Crow leg end to end on Sepolia with data from the real arm: offer, funding, an on-site
ENABLE, a signed recording from the wired link, delivery, the adjudicator's checks and the payment. The lab's
key (fingerprint `0e811c50…289af`), the network set-up (D15) and the "robot starts disabled" rule (D16) held.

**What it does not prove yet:** our cloud (Worker and Durable Object), the `roaas` agent, manifest
`dobot-episode/0.6`, our 11 checks and the two-level delivery, and a seller adapter hosted by Crow. Phase 8
covers them.

**Calibration from it:**

- **Recording time:** our estimate for this order was 6.7 s of motion and at most 15.6 s of recording; the run
  recorded 22.18 s. Motion matches the model; enabling, settling, stopping and disabling take about 15 s, not
  3.5 s. `RECORDING_OVERHEAD_S` is now 15 s (interim: to refine with the pilot's telemetry split by robot mode),
  and a test guards the pilot-like case. The motion timeout (1.5 × the motion bound + 30 s, 48 s here) was
  never at risk.
- **Size:** 22 s of real telemetry made 153,927 bytes in the pilot's format (about 6.9 KB/s), so that format would
  fit about 150 s in 1 MiB. Our preview (integer series, uncompressed so that the checks can read it) fits about
  1.6 min at 125 Hz and is downsampled beyond (D14): no change.
- **Delivery window:** the pilot used 24 h and delivered 84 s after funding. Ours stays 72 h for now, which leaves
  the operator time to reach the arm; to revisit with the approval policy.
- **Price:** 200 tUSDC, as D25.

## 2026-12-02

**D27. Automatic runs on the real arm, without ENABLE, with access by credentials.** The user, who wrote the
project brief, revised its rule that every real job needs the operator's confirmation (D5). The on-site
`ENABLE <code>` stays available and is still the default (`--approval on-site`); automatic mode is chosen when
the agent starts: `roaas agent --live --approval auto --policy-key <administrator's public key>`.

**Who can order.** Two independent gates:

- **Quote credentials.** Crow's seller adapter serves a quote only to a buyer that sends one of our credentials
  (`quoteAuth`, bearer). The adapter's host sets `ROAAS_QUOTE_CREDENTIALS` to all of them, comma-separated;
  each buyer gets only its own and sends it as `CROW_QUOTE_CREDENTIAL`. There are two to start, one for
  Crow's buyer (Rafa) and one for the lab's future site; they are in `secrets/quote-credentials.json`, never in
  the repository. Without a credential, or with a wrong one, the adapter answers 401: verified on Crow's
  simulator, where a deal with the right credential ends Released.
- **The robot's own list of buyers.** The agent reads the buyer from the deal's terms on Crow (not from our
  cloud) and runs automatically only for an address listed in the robot's **signed policy** (D28; first drafted
  as a file on the lab PC, replaced by D28 before any deployment). Any other buyer is declined before anything
  moves. If a credential leaks, or the adapter is misconfigured, a stranger still cannot run the arm.

**Limits of an automatic run** (the user's parameters):

These limits travel in the signed policy (D28); the values chosen are:

| Limit | Value | Enforced |
|---|---|---|
| Highest `speed_factor` | 75% | At quote time (refused, never clamped) and again before the run |
| Runs per day | 10 | Counted on the lab PC (`<out>/auto-runs.json`); beyond, the job fails and can be retried the next day |
| Hours | none | The operator's switches decide |
| Warning before the arm is enabled | 10 s | Shown on the lab PC, with the program |

Everything else stays as before: lab limits, deadline checks, terms that must match the robot, the deal's checks
before upload, one run at a time.

**The operator's switches now stop jobs, not only quotes.**

- **Pause:** while the lab is paused (`roaas ops pause`) or off duty (`roaas ops close`), the cloud keeps funded
  jobs waiting and sends them on `resume` or `open`.
- **Before the run:** the agent checks the switches before the warning and again after it, so a pause typed
  during the warning still wins. Nothing has started at that point.
- **Reconnects:** a reconnecting agent no longer resets the on-duty switch; only a newly started agent sets it.
- **Rule:** before anyone enters the cell, `roaas ops pause`.

**Notifications.** The Worker can email when a job is funded, starts, is delivered, fails, or the agent
disconnects. It needs a Resend key, `RESEND_API_KEY`, and the address, `NOTIFY_TO`, both set as Worker
secrets (the repository is public). They are not set yet.

**Safety office and camera (updated 2026-12-03).** The user reports that the university safety office has given
its approval for runs without the operator present (D2). The camera will come later, by the user's decision. Until
it does, nothing detects a person in the cell: the pause switch is the only protection while someone is in it
("pause before entering"), and the CR3A's collision detection is a last resort, not a safeguard. The first real ROaaS
job (phase 8) runs in automatic mode with the user watching at the arm.

**Before the first run with nobody at the arm** (checked 2026-12-03):

1. **Crow's seller Worker must keep its inbox entries across restarts** (Q15, second bug). Until then an automatic
   approval would offer the same request again after every restart of its Durable Object.
2. **Proposals approved by a rule, not by a person:** Crow's `floor` approval in `crow/seller.json`, at a price the
   user picks (today every proposal waits on `/inbox`, D33).
3. **The buyer checked before the offer, not after the payment.** The job API's quote does not see the buyer: Crow's
   default quote call sends only the scope and options. An address missing from the signed policy would get an offer,
   pay, and be declined by the lab PC; its money comes back only after the deadline. Crow's quote call can carry
   `{{buyer}}` in a custom body; the job API would then refuse, in automatic mode, a buyer the policy does not list.
   To build and prove on staging.
4. **The buyer in the policy and the lab PC in automatic mode:** the buyer's address in `roaas-ops`
   (`policies/dobot_cr3a.json`), `C:\roaas\admin-policy.pub` on the lab PC, and the D31 autostart switched to
   `--approval auto`.
5. **The agent online all the time:** a proposal priced while the agent is offline is dropped for good (Q13). The
   disconnect email warns; the autostart (D31) brings it back after a restart.
6. **After a protective stop or a failure** a person must come to the arm; the job is declined and the buyer's payment
   returns after the deadline. A short written procedure is still missing.
7. **The project brief** still calls operator approval non-negotiable (D5): the user revises it.

**D28. Each robot's rules are a signed policy in the cloud; the lab PC keeps only the administrator's public
key.** With more robots, each with its own task types and limits, a file on every lab PC does not scale. Keeping
the rules in the cloud's database alone would let anyone who controls the cloud add a buyer and move an arm. So
the rules live in the cloud but only the administrator can write them:

- **The policy** (`roaas-policy/1`) names the robot, a version, and its `auto` rules: buyers, highest speed, runs
  a day, warning length, and optionally the task types allowed automatically. It is kept in the robot's Durable
  Object.
- **The signature:** an **Ed25519** key signs it, over the canonical JSON of the policy. Where that key lives
  and who signs: D29.
- **On the lab PC** (mini PC, Raspberry Pi or any other) the agent keeps only the administrator's **public key**
  (`--policy-key`). It applies a policy only when the signature verifies, the robot is its own, and the version
  is higher than the last one it accepted. The last accepted policy is saved on the lab PC, so an older one, for
  example one still listing a removed buyer, cannot be served again, even after a restart.
- **What the cloud can and cannot do:** it stores policies and hands them on. It refuses another robot's policy
  and older versions, but it cannot forge or change one. If it withholds an update, the lab keeps the last one.
- **Without a valid policy, nothing runs automatically:** automatic quotes are refused, and funded jobs wait.
  They start when a policy arrives or the operator resumes.
- **The administrator's tools:** `roaas policy set` signs the next version and publishes it, from a policy file
  (`--from`) or options; `roaas policy show` reads it back. In practice the administration workflow of D29 runs
  them.
- **Replacing a lab PC:** install the agent and give it the administrator's public key and the lab token. The
  robot's signing key is either moved to the new PC or replaced; a new one changes the fingerprint, so the Crow
  templates are rebuilt and sent again.
- **Losing the administrator's key:** generate a new one, update the public key on every lab PC, and publish the
  policies again.
- **Verified:**
  - another key, an edited policy, another robot, an older version and a missing policy are all refused or held;
  - in the cloud, publishing, version order, robot check, lab-token access and delivery to the agent work;
  - 98 tests on Python 3.14, 87 on 3.9.

**D29. Nothing depends on anyone's personal computer.** The user asked that no key, secret, deploy or rule be
tied to their private machine. Running was already independent: the Worker on Cloudflare, the agent on the lab
PC, the adapter at Crow, and the code on GitHub. Administration moves to GitHub too:

- **Deploys.** `.github/workflows/deploy.yml` runs the tests and deploys the Worker on every change to `main`
  (or by hand). It uses a Cloudflare API token kept as a GitHub secret (`CLOUDFLARE_API_TOKEN`,
  `CLOUDFLARE_ACCOUNT_ID`). The `wrangler login` on a personal computer is then revoked.
- **Rules.**
  - The robots' policies live in a **private** repository, `roaas-ops`, one file per robot. They list buyers,
    which need not be public, unlike this repository.
  - Its workflow signs and publishes a policy when its file changes. Only the administrator can push to that
    repository, so the commit is the approval. GitHub Free offers no approval button on private repositories; with
    GitHub Pro, an environment with a required reviewer can be added.
  - The signing key exists **only** as that repository's secret (`ADMIN_POLICY_KEY`). It is created straight
    into it, never written to a disk, and has no backup on purpose: if lost or leaked, a new key is made and its
    public half replaces the old one on the lab PCs.
- **A separate administrator token.** Publishing a policy needs the Worker's `ADMIN_TOKEN`, held only by that
  workflow; the lab's `LAB_TOKEN` can read the policy but not replace it.
- **Trust.** GitHub becomes the place administration happens. It was already trusted, because the lab PCs take
  their code from it. Cloudflare still cannot write a rule.
- **Copies kept by people.** Secrets that a person hands over (`ADAPTER_KEY` and the quote credentials to Crow,
  `LAB_TOKEN` to the lab PC) are also kept by the user as a backup on a personal device. The lab has no password
  manager, and the user accepts this compromise. Nothing *runs* from those copies, and every one can be rotated.
- **Accounts.** GitHub and Cloudflare stay on the user's university e-mail. Two-factor authentication is
  required on both.
- **Development.** The repository is the only source of truth; work can be done from any computer, or from
  Claude Code on the web.

**D30. A buyer's proposed price is decided by the operator, not by a rule.** Rafa's next test (2026-12-02): his
buyer agent reads our catalogue and asks for a job at a different price (1 tUSDC less), at a time he does not
announce, with 4 days to deliver. The user's decision, after talking to Rafa: no automatic discount; the person
responsible for the robot accepts or refuses the proposed price.

- **The way in.** Crow's protocol has no negotiation message (its PRD: "agents negotiate out of band"; ADR-0055:
  "choosing among quotes and asking again"). Crow's seller adapter does take buyer `options`, declared in
  `seller.json` and passed to our quote API. We declare two: `offerPrice` (base units, a decimal string) and
  `deliverWithinSec` (7201 s to 14 days).
- **What needs the operator.** A price below the list, or a window shorter than ours. At or above the list price,
  the list price is charged; a longer window is granted at once.
- **The quote is synchronous,** so it cannot wait for a person. The first quote is refused (503); the Worker stores
  the proposal, emails the operator a one-time link, and publishes the proposal's state at
  `GET /api/proposals/<orderSha256>`. Once accepted, the same quote asked again within a day is priced at the
  proposal. Crow's adapter turns our refusal into a generic 502 (Q4), so the buyer learns the state from that
  address, and from our catalogue's `how_to_order.propose`.
- **The link.** 32 random bytes; only its SHA-256 is stored, and it is cleared at the decision. It works for a
  day. `GET` shows the proposal; only the page's buttons (`POST`) decide, because mail scanners open links.
  Whoever reads the operator's mailbox can decide a price, but cannot move the arm: a funded job still needs
  `ENABLE` or the signed policy (D27, D28). `roaas ops accept|refuse` does the same from the lab PC.
- **Limits.** A proposal is bound to one order (its SHA-256, which includes the order's nonce), price and window.
  One accepted proposal serves one deal. At most 5 wait at the same time, which bounds the emails; the quote
  credentials (D27) already bound who can ask.
- **Email.** Operator notifications go to the user's own address through Resend; `RESEND_API_KEY` and `NOTIFY_TO`
  are Worker secrets (the repository is public).

**D31. The lab PC is ready after a restart, in on-site mode.** The user asked that switching the mini PC off and
on leave it ready without retyping the environment and the token. `scripts/windows/`:

- **The token** is saved once, encrypted with Windows DPAPI for that user on that PC (`Export-Clixml` of a
  SecureString), in `%LOCALAPPDATA%\roaas`, outside the repository. A plain user environment variable was
  rejected: it is stored unencrypted in the registry and every process inherits it.
- **The agent** starts at the Windows logon from the Startup folder, in a visible window, because on-site
  approvals are typed there. It runs the real robot with on-site approval only; automatic mode (D27) is still
  started by hand, by the operator's choice. It refuses to start a second agent (two agents with one token
  replace each other's connection).
- **No update at start.** The code changes only when the operator runs `git pull`, never by itself at boot.
- **`--cloud`** defaults to `ROAAS_CLOUD`, which the scripts set.
- **Not covered:** the Windows logon itself. Automatic logon would store the Windows password on the PC; it is
  the lab's choice, not set by these scripts.

**D32. An exhibition demo outside ROaaS.** The user asked for a way to show the arm moving at an exhibition
(2026-12-03), without Crow. `scripts/cr3a_demo.py`, started on the lab PC by `scripts/windows/demo.ps1`:

- **Only the dashboard.** No cloud, token, job, recording or signature; the same commands and the same ending as
  the kit's `episode.py` (`EnableRobot`, `SpeedFactor`, `MovJ(joint=...)`, then `Stop()` and `DisableRobot()`).
- **The program.** `show` (default): a wave of the wrist, then the three waypoints of the first recordings on
  this arm (2026-11-25); every joint value stays within the range those runs covered. `proven`: those three
  waypoints only. `--order` takes any kit order file.
- **Limits.** Every point, home included, inside the lab's public envelope; speed at most 50% (default 30%).
  Out of limits is refused, never clamped.
- **The operator.** The program is printed and the operator types `ENABLE` once, at the arm. Each cycle starts
  from a disabled robot and ends disabled at home; the next one starts on Enter, or after a pause with `--loop`.
  Ctrl+C sends `Stop()` and `DisableRobot()` (tested on the fake robot during the motion); the emergency stop
  stays the first way to stop.
- **The agent** started at logon (D31) must be closed first: the launcher refuses to start while it runs.

**D33. Crow's own seller Worker on our Cloudflare account; buyers' proposals through Crow's request inbox.**
Replaces D3's plan of a seller adapter hosted by Crow (Q1). On 2026-12-03 Rafa proposed it: Crow is a standard,
so a seller runs Crow's seller itself, and any two parties with Crow can make a deal even without Crow's own
services. The user decided on 2026-12-03:

- **What runs.** Crow's pinned `site/seller-worker.mjs` (Crow T-478, `apps/own-seller`: the same adapter core Crow
  hosts) as the Worker `roaas-seller` at `https://roaas-seller.roaas-cloud.workers.dev/`, beside our job API. Its
  configuration is our `crow/seller.json` and `crow/template.json`, built into Crow's bundle by Crow's own functions
  (`bundleFrom`, `wranglerConfigFor`) at a pinned Crow commit, with the file's SHA-256 checked against Crow's pin and
  ours (`scripts/seller-worker/`). Our job API stays its `sellerApi`, so the robot's checks and limits decide every
  order as before.
- **Deployed from GitHub,** by `.github/workflows/seller-worker.yml`, run by hand (D29). Crow's own `setup.mjs`
  needs a Cloudflare login on a personal computer and refuses an API token, so the workflow imports Crow's
  functions instead.
- **Keys.**
  - **The selling key** (`HOLDBACK_KEY`, secp256k1) is made once by the workflow, in memory, and piped to the
    Worker's secret store. It is never printed; only its address is, and that address goes on the card. The intake
    key that opens sealed proposals is derived from it by Crow's code.
  - **Payout = the selling address** (test tokens only; a separate payout address before any real value, D6).
  - **A second key, the owner,** whose signature exports the Worker's journal. It exists only as the GitHub secret
    `ROAAS_SELLER_OWNER_KEY`; its address is the repository variable `SELLER_OWNER`.
- **Proposals: Crow's request inbox, approved by a person (approach A).** The Worker's `inbox` block is
  `approve: "manual"`: each proposal waits on the Worker's `/inbox` page until the operator approves it (at the
  proposed price, or another) or declines it, with the credential `INBOX_APPROVERS`. Measured on Crow's simulator
  (2026-12-03): a proposal at list − 1 approved there ended Released at the proposed price, with the request ID as
  the offer's nonce; a list-price proposal under `floor` ended Released with no person.
  - D30's email does not work through the inbox: a proposal carrying `options.offerPrice` makes our quote answer
    503 (waiting for the operator), and Crow's adapter then drops the request for good. Asked of Crow (Q13): retry on
    503. Until then the inbox page is where prices are approved; a notice of waiting requests is still to design.
  - Our job API's start accepts a deal priced below its quote (the operator approved it on `/inbox`); the "funded"
    email now shows the deal's own price and the buyer.
- **Quote credentials** stay (`QUOTE_CREDENTIALS`, Crow's name): direct quotes need one; the inbox needs none,
  because a person approves each proposal.
- **The bridge built on 2026-12-03** (our Worker reading the inbox and calling the adapter's `/quote`) is dropped:
  Crow's adapter reads the inbox itself and binds each offer to its request.
- **Risks at the first deploy:**
  - Error 1042 (a Worker calling another Worker on the same `workers.dev` subdomain) does **not** occur: on
    2026-12-03 a test quote sent to the seller Worker's `/quote` reached our job API and the lab agent, which
    refused J1 = 25° with its reason (the configuration adds `global_fetch_strictly_public`).
  - The Workers Free plan's 10 ms CPU per request is still unmeasured on Cloudflare: the first signed offer will
    tell. Crow measured about 1 ms per signature on a laptop (Q14).
- **The lab agent must be online when a proposal arrives** (found on 2026-12-03 in Crow's adapter at `17ab3bcf`):
  the adapter asks our job API for the catalogue price as soon as it opens a proposal, and any failure, including
  "lab agent not connected", marks the request ignored for good, with no notice to anyone. Hence the D31 autostart
  matters, and a waiting-proposal alert is still to build.

**D34. A staging pair on Sepolia, for whole deals with the fake robot from a test computer.** The user decided on
2026-12-03 (after asking for a test from the Mac, without the lab):

- **Why.** Crow's local simulator (`scripts/crow_sim_rehearsal.py`) proves the code, not Sepolia, Cloudflare or
  Crow's seller Worker. Production cannot serve a fake robot: a second agent with the lab token would replace the lab
  PC's, production terms refuse a simulator run (D19), and the lab's signing key stays on the lab PC.
- **What runs.** Two more Workers on our Cloudflare account, deployed by hand from `.github/workflows/staging.yml`
  (D29):
  - `roaas-staging`: the job API's own code (`cloud/`), with `staging/wrangler.jsonc`: its own Durable Object, no
    signed policy; emails from "ROaaS staging" once the user sets `RESEND_API_KEY` and `NOTIFY_TO` on it;
  - `roaas-seller-staging`: Crow's pinned seller Worker, as in D33, configured with `staging/crow/` (rehearsal terms:
    `recorder.simulator` must be true, pinned to a test signing key, quotes and jobs at `roaas-staging`), with manual
    approval of inbox requests like production.
  Production's files and Workers are untouched (`prepare.mts` takes `SELLER_CONFIG` and `SELLER_NAME`; the
  production bundle's configuration hash is unchanged).
- **Keys and secrets, all made for staging.** Its own selling key (made by the workflow, payout = its address), the
  same owner address as production, and four credentials (`STAGING_ADAPTER_KEY`, `STAGING_LAB_TOKEN`,
  `STAGING_QUOTE_CREDENTIALS`, `STAGING_INBOX_APPROVERS`) as repository secrets, with a backup in the user's
  `secrets/staging.json`. The test signing key lives only on the test computer (`secrets/staging/keys/`). Nothing
  operational depends on the test computer: it only runs tests.
- **The test.** `scripts/staging_e2e.py` starts the fake robot and the agent (without `--live`: simulator only, no
  ENABLE), and `scripts/crow_inbox_buyer.mts` as a throwaway buyer funded by Crow's faucet. It proposes 199 tUSDC
  through Crow's request inbox, approves it through the seller Worker's API (or waits on `/inbox` with `--by-hand`),
  and follows the deal to Released. Cases `out-of-limits`, `decline` and `agent-off` must end with no offer.
- **Cost.** The free plan: the staging seller Worker reads the inbox every 15 s when idle. Each `ok` run takes one
  faucet grant (test tokens).
- **First runs (2026-12-03).** The staging log showed that Crow's seller Worker never reads the inbox on Cloudflare
  (Q15, problem 1). With a one-line patch, applied in staging only (`PATCH_INBOX_FETCH=1` in `staging.yml`, after the
  pin is checked on Crow's file), the first ROaaS deal through the request inbox went **Released** on Sepolia:
  proposal 199 tUSDC, held for approval in 8 s, approved through the API, offer signed in 2.8 s with no CPU-limit
  error on the Free plan, nonce = request ID, funded, the fake robot's run delivered (328,702 bytes, all 13 lab-side
  checks), Released 90 s after the proposal. The same log showed Q15's problem 2: the inbox journal is lost at each
  Durable Object restart. **Production's seller Worker has the same two problems:** a buyer's proposal to
  `roaas-seller` is not seen until Crow's fix is pinned, or the same patch is applied there.
- **Production patched (2026-12-03, the user's decision):** `seller-worker.yml` sets `PATCH_INBOX_FETCH=1` too, so
  `roaas-seller` reads the inbox; the patch goes when Crow pins its fix. Problem 2 remains: answer each request once.

**D35. The operator approves each job from an email, instead of the /inbox page and the ENABLE.** The user
decided on 2026-12-03: "for now I want to press Approve in the email, and avoid typing ENABLE at the mini PC". The
safety office's approval of runs without the operator present is reported by the user (D27).

- **Proposals in Crow's inbox.** After each quote, the job API reads the seller Worker's `GET /requests` (with one of
  its `INBOX_APPROVERS`, the job API's secret `INBOX_APPROVER`) every 10 s for 2 minutes: the seller Worker holds a
  request for approval right after our quote prices it. Each new pending request is emailed once, with a one-time
  link `/r/<token>`: its page shows the order, the buyer, the proposed price and ours, and **Approve** / **Decline**
  (a POST: mail scanners open links). Approve calls the seller Worker's `POST /requests/<id>/approve`, which offers
  at the proposed price; the offer's commitment is kept. At most 20 such emails an hour.
- **The run.** When that commitment is funded, the job is marked approved. Requests answered on the `/inbox` page
  count too (the job API sees them on its next read). A funded job approved neither way (a direct quote, a D30
  proposal) gets its own link `/j/<token>` in the "funded" email: **Approve the run**, **Decline**, and **Pause the
  lab** (always there: the safe direction). `roaas ops inbox`, `roaas ops approve <request or job>` and
  `roaas ops decline <request>` do the same from a terminal.
- **The lab PC** runs in `--approval email` (`start-agent.ps1`, chosen by `C:\roaas\approval-mode.txt`; on-site
  stays the default). A job runs only when the cloud marks it approved (`approved: {by: "operator"}`), after a 10 s
  warning, with speed_factor at most 75 (refused at quote time too), and only while the operator is on duty and not
  paused (checked before and after the warning). A job without the mark waits, and the link releases it. On-site and
  automatic agents ignore the mark.
- **The trade-off.** In this mode the cloud's word, not a person at the arm, releases a run: whoever controls the job
  API's Worker could approve a funded job. What the lab PC keeps in its own hands: the lab's limits, the speed cap,
  the deal's terms read from Crow (a real funded deal naming this order), the deadline, the pause and on-duty
  switches, and the warning. A later step could sign each approval with a key the cloud does not hold (a passkey on
  the operator's phone), as D28 does for the policy.
- **Nobody watches the cell.** There is no camera yet (D27): pause before anyone enters it, and tell the lab.

**D36. Crow at `b2186768` (2026-12-05): checked; staging moves first, production after the 2026-12-09 tests.** 472
commits since the pinned `17ab3bcf`, read on 2026-12-07.

- **What changed in Crow.**
  - The repository is now `crow-direct/crow` (the old address redirects). The ADRs, the decision log and the protocol
    prose moved to `crow-direct/crow-spec` (Crow pins spec `v0.20013`).
  - Schema 0.16 → 0.19, additive. Judgment notes are sealed to the parties, and a final deal's terms may be pruned
    to their two hashes (ADR-0058). Adjudicators may make a key for one deal (ADR-0059): a seller seals the delivery to
    it when there is one, and an adjudicator still opens a delivery sealed to its registration key. The EIP-712
    domain (0.8), the Sepolia contract (`0xaAF8…3d56`) and commitment IDs are unchanged; both live operators serve 0.19.
  - The seller tool asks again after a 503 or 429 from our quote (T-672; Q13), and a 4xx with a short `reason` is
    passed on to the buyer, for an inbox request as a sealed decline (T-666).
  - `site/seller-worker.mjs` and its pin leave git and are built by `pnpm build` (T-680). Our build of `b2186768` is
    byte-identical to the file crow.direct serves (SHA-256 `70021d52…e092`).
  - Q15 is not fixed: both problems are still on main.
  - Buyer side, unused here so far: passkey-owned vaults, Spend Controls, approve.crow.direct links, `vault-buy`
    (for the site's purchase phases).
- **Checked on 2026-12-07.**
  - Our suite with `CROW_REPO` at `b2186768`: 115 passed, including the check-by-check comparison with Crow's
    `examples/check-delivery.ts`. A full deal on Crow's simulator: Released.
  - A staging deal on Sepolia through the inbox, with the Workers as deployed (seller `17ab3bcf` patched, buyer at
    `b2186768`): Released (`0x938eced5…909a`, 199 tUSDC, 116 s).
  - `prepare.mts` at `b2186768` gives the live Workers' configuration hashes (production `e66dc595…`, staging
    `bedf9429…`): only the Worker's code changes. The patch of Q15 (1) applies once.
  - `wrangler deploy --dry-run`: 554 KiB gzip.
- **Our side.**
  - The job API answers every 503 to a quote (lab agent not connected, paused, off duty, busy, queue full) with
    `Retry-After: 900`: a proposal that arrives while the lab PC restarts is asked again for about an hour (5 tries),
    instead of being dropped. A validation that fails because the lab cannot be reached is now a 503, not a 422
    "order refused".
  - A 400 or 422 carries a `reason` that names the order's problem, never the lab's state.
  - With the `17ab3bcf` Worker nothing changes: it drops a request on any error.
  - `prepare.mts` reads Crow's pin from `examples/seller-worker-pin.mjs` (or `.ts` up to `17ab3bcf`). Both workflows
    check Crow out from `crow-direct/crow`.
- **Pins.** `staging.yml` pins `b2186768` (Worker `70021d52…`), with `PATCH_INBOX_FETCH` as before. `seller-worker.yml`
  stays at `17ab3bcf` through the 2026-12-09 tests (the user's decision, 2026-12-07).
- **Staging on `b2186768` (2026-12-07, run 47785050514; the job API's change in production since run 47784723752).**
  - `ok`: Released (`0x52037bbc…a4da`, 199 tUSDC, 110 s).
  - `agent-off`: the staging log shows "Request … waits: the seller API answered 503 to the quote, Retry-After 900 s.
    The adapter asks again in 900 s (attempt 2 of at most 5…)".
  - `out-of-limits`: "Quote refused by the seller API: "The lab's limits refuse this order: point 1, J1 = 25 outside
    [-20, 20]"", then "the decline … with your reason went to <the buyer's from>: api.crow.direct 200,
    api2.crow.direct 200".
  - The card is unchanged (same fields, selling address and intake key).
- **Seen in the staging log, and why production waits for Q15 (2).**
  - The Durable Object restarts about every 50 s when idle and forgets the inbox journal, so every unexpired request is
    read and priced again, deals already Released included.
    - With the lab agent off, each such request gets a 503 every ~50 s until it expires, so the "5 tries" never count
      up. This is harmless: a 503 stores no quote.
    - With the agent on, a refused request is refused again at each restart, and the buyer gets the decline again,
      every ~50 s until the request expires. The 20-a-day cap on declines is counted in the same lost journal.
    - A request already answered is priced again too. The job API emails it only once and refuses a second approval
      from its link, but each pricing stores a quote: one request that stays in the inbox makes about 72 an hour,
      over `QUOTES_PER_HOUR` (60), and then every quote gets a 429 until the hour clears. `17ab3bcf` does the same,
      so this holds in production now (Q15).
  - Once, right after the deploy and a Released deal, the log showed nothing for 4.5 minutes (09:01:28 to 09:06:14
    UTC), then every 16 s again. Later runs show why: `wrangler tail` shows a Durable Object's events only from its
    first restart after the tail connects, so the Worker was working, unseen (D37).
  - So production moves only once Crow fixes Q15 (2), or once we patch `journalStore` to store `journal.inbox`, as
    `PATCH_INBOX_FETCH` does for (1). That patch is the user's decision.
- **What stays.** D31's agent always online: after the fifth try a request is still dropped. Q15's problem 2: a
  restart forgets the inbox journal, retries included; answer each request once.

**D37. A workaround for Q15 (2): our seller Workers keep Crow's inbox journal across restarts.** The user decided on
2026-12-07: prepare our fix on staging and, if it works there, put it in production. It is a workaround: once Crow
fixes the bug, we drop it and take Crow's fix.

- **The problem (Q15 (2), D36).** Crow's `journalStore` keeps deals, quotes and mandates in the Durable Object, but not
  `journal.inbox`. The object restarts about every 50 s when idle, and every unexpired request is then read and
  priced again: an answered request comes back pending (it could be approved twice on `/inbox`), a refused one is
  declined to the buyer again (with Crow `b2186768`), and the quotes pile up against `QUOTES_PER_HOUR`.
- **The workaround.** `PATCH_INBOX_JOURNAL=1` in `scripts/seller-worker/prepare.mts` makes three exact edits in
  Crow's `journalStore`: each inbox entry is stored under `inbox:<request id>` and loaded back with the deals. Each
  edit is marked `/* ROaaS D37 */`.
  - The deploy stops, and nothing is written, if an anchor is not in Crow's file exactly once, or if the file already
    reads `inbox:` keys.
  - Both Workers set the flag (`staging.yml`, `seller-worker.yml`), beside `PATCH_INBOX_FETCH`. `deploy.mts` reports
    the patches and the patched file's SHA-256.
- **Tested.**
  - Unit test: a fake storage, on both Crow files. The code is the same in `17ab3bcf` and `b2186768`.
  - Staging at `b2186768` (run 47791884932, patched `5c4e165a…`): `ok` Released (`0xa1425915…da2d`),
    `out-of-limits` declined, then 36 restarts in 10 minutes with no request read again.
  - Staging at production's `17ab3bcf` (run 47795042164 from a temporary branch, patched `da4458a5…`): `ok` Released
    (`0xd5d0afc1…a12e`), `out-of-limits` refused, then 34 restarts in 13.5 minutes. Each request was handled once
    (held, approved, refused), with no storage error.
- **In production (`roaas-seller`, `17ab3bcf`).** A request that arrives while the lab agent is off is now ignored for
  good, as Crow designed it. Before, the restarts read it again by accident. D31 (agent always online) holds. With
  `b2186768` it is asked again after `Retry-After` (T-672), and the retry state now survives restarts.
- **Storage.** One key per request addressed to us, never deleted (a few a week). Acceptable for a workaround.
- **The job API's part (in production since 2026-12-23, the user's yes).** The same ask (buyer, scope,
  options) gets the same quote while a minute of its validity (15 min) is left: no new row, no lab check, not counted
  against `QUOTES_PER_HOUR`. Quotes priced from a D30 proposal are never reused, and a full queue or a paused lab
  still answers 503. Crow has since fixed the restarts (D46); it stays as a guard against any other re-asking.
- **When Crow fixes Q15 (2).**
  1. The deploy stops at the anchor check (or the `inbox:` check).
  2. Pin Crow's fixed commit and drop `PATCH_INBOX_JOURNAL` from both workflows and its code in `prepare.mts`.
  3. Check that Crow's own storage keeps what our keys kept. If Crow uses other key names, our `inbox:` keys are
     ignored, and requests already answered may be read once more.
  4. Test on staging first, as here.
  5. `PATCH_INBOX_FETCH` goes the same way once (1) is fixed.

**D38. Rafa's test is a real purchase: the catalogue leads to the card, and offers only what an unattended run takes.**
The user, 2026-12-08: Rafa's test must be a real purchase, with no values agreed beforehand.

- **What was proven before.** Every staging deal so far used one order: the three waypoints of 2026-11-25, speed 30 %,
  199 tUSDC.
- **Random orders on staging (2026-12-08).** `staging_e2e.py --order random` draws an order from the catalogue. Three
  runs, all Released on Sepolia with the fake robot, the offer at the proposed price each time:
  - 8 waypoints at 25 %, 289.35 tUSDC (list 250), the catalogue's 3-day window;
  - repeatability, 1 waypoint x 8 at 14 %, 259.37 tUSDC (list 250);
  - 7 waypoints at 31 %, 227.70 tUSDC (list 240), `options.deliverWithinSec` 4 days (`deliverBy` 4 days later).
  Deliveries were 467 to 608 KB. A 660 s recording at 125 Hz makes a 5 Hz preview of about 300 KB, carried twice:
  under Crow's 1 MiB at the longest order the lab accepts.
- **Gaps found, with Crow's seller Worker at `17ab3bcf` in production.** It drops a request for good, and tells the
  buyer nothing, when our quote fails for any reason, a 503 included:
  1. The card does not lead to the catalogue, and the catalogue did not name the card: a buyer reading one could not
     find how to order through the other.
  2. The catalogue's `propose` told buyers to put a lower price in `options.offerPrice`. Through the inbox, that makes
     a D30 proposal, whose 503 the Worker treats as a refusal.
  3. The catalogue allowed speeds up to 100 %, but the lab refuses more than 75 % at quote time when runs are
     approved by email (D35) or automatically (D27).
  4. An order outside the limits, or one that arrives while the lab agent is off, gets no answer (D33, D37).
- **Decided.**
  - `offers build --card URL`: each offer's `how_to_order` names the seller Worker's card and says how to order
    through Crow's request inbox, with the price in the proposal's `terms.price` and never in `options.offerPrice`;
    `propose` says it is for direct quotes only. `crow/offers.json` names `roaas-seller`, `staging/crow/offers.json`
    `roaas-seller-staging`.
  - The catalogue offers speeds up to 75 % (`EmailApproved.MAX_SPEED`, the user's choice). The lab's own limits
    (`public_limits.json`, the lab PC's robot info) are unchanged: on-site approval still runs up to 100 % for an
    order that asks for it.
  - Only `offers.json` changes: the seller Workers' configuration (`seller.json`, `template.json`) is byte-identical,
    so only the job API is deployed.
- **What Rafa gets.** The two public addresses, the catalogue (`/api/offers`) and the card (`/agent.json`), and no
  order, price or waypoint from us. His agent picks them; the operator approves or declines from the email (D35).

**D39. The lab's own test with the real arm is a production purchase by a throwaway buyer, approved by email.** The
user, 2026-12-08: on 2026-12-09, first a test with the real arm, then Rafa's test, both approved by email (D35), with
no ENABLE.

- **Not on staging.** Staging's terms accept only a simulator run signed by the test key (D34). An agent driving the
  real arm declines them ("rehearsal terms (simulator only) but this agent drives the real robot"), and the buyer's
  payment would come back only after `deliverBy`.
- **`scripts/real_test_buyer.py`**, on a test computer:
  1. It checks `/api/status`: the agent online and accepting, approving by email (or `--any-approval`).
  2. It writes the order: the three waypoints of 2026-11-25 at 30 %, or `--order random` as in D38.
  3. It validates the order at `/api/validate`, so the lab PC answers.
  4. It runs `crow_inbox_buyer.mts` against the production card, at the list price minus 1 tUSDC unless `--price`.
  The operator approves from the email; the script prints each stage and ends `PASSED` when the deal is Released at
  the proposed price. It never touches the robot. The buyer is a throwaway key funded from Crow's faucet (test
  tokens), and the payment goes to our own selling address.
- **Tested on staging** (`--target staging`, fake robot, agent in email mode, approval through the job API):
  Released at 199 tUSDC, 147 s.
- **`crow_inbox_buyer.mts`** names the card's only offer (`dobot_cr3a` in production) when no offer id ends in the
  task.
- **The day's guide** stays with the user (private notes): the lab PC in email mode, the test, Rafa's test, and the
  way back to on-site approval at the end of the day.

**D40. Remote access to the lab PC: Tailscale and Remote Desktop, for maintenance only.** The user, 2026-12-09:
reach the lab PC from home, as the user already reaches another robot of the lab, with the coding agent on the lab PC
doing as much of the setup as it can.

- **Why.** The service needs the agent online: in production a proposal that arrives while the agent is off is lost
  (D37). Until now, a stopped agent or a Windows Update restart meant going to the lab.
- **How.**
  - Tailscale on the lab PC, set up to change nothing in how it reaches the robot or the internet. It runs
    unattended, accepts no subnet routes, offers none, uses no exit node, no Tailscale DNS, and no serve or funnel.
  - Windows Remote Desktop with Network Level Authentication, reachable only from Tailscale addresses: the firewall
    rule `ROaaS-RDP-Tailscale`, with Windows' own Remote Desktop rules off.
  - The PC never sleeps on mains power, and Tailscale's key does not expire for this machine.
  - `scripts/windows/remote-access.ps1` reports (read-only) and applies; the guide is `docs/setup/remote-access.md`.
- **Accepted routes are a safety matter, not only a network one.** Tailscale on Windows accepts other devices'
  subnet routes by default. A device of the tailnet that routes a network containing `192.168.5.1` (another lab robot
  behind a subnet router, for example) could then receive this PC's robot commands. So the first login already sets
  `--accept-routes=false`, and the report stops on it.
- **Amends D3 for the PC, not for the agent.** The agent still makes outbound connections only. The PC now accepts
  Remote Desktop from the operator's tailnet.
- **Remote Desktop rather than SSH.**
  - The agent runs in a window of the operator's session (D31), and Remote Desktop opens that same session.
  - A program started over SSH ends with the SSH session.
  - The lab token saved with DPAPI is usually not readable in an SSH session that logged in with a key.
- **Limits.** This is maintenance only:
  - no `ENABLE` from home: on-site means someone at the arm, and from home there is email approval (D35);
  - no alarm cleared, no arm enabled, no DobotStudio Pro from home: there is no camera yet;
  - Ctrl+C, never the window's X, to stop the agent during a run.
- **Accepted risk.** Whoever holds the tailnet's login account and the Windows password controls this PC. The login
  account has two-factor authentication. If others share the tailnet, an access rule limits this PC to the operator's
  devices.

**D41. The service and its devices, separated; the second device is a ModalAI Starling 2 drone.** The user,
2026-12-14: ROaaS grows beyond the DOBOT CR3A, and the next device is the lab's ModalAI Starling 2 (an indoor drone,
VOXL 2 with PX4), whose first task is the map of a space.

- **The boundary.** The service (job API, lab agent, approvals and policies, Crow's terms, checks and catalogue,
  operator commands) asks the device's adapter (`provider/roaas/robots/base.py`) for everything that depends on the
  device, and imports nothing from a device's package (`tests/test_devices.py`). Moved into the CR3A's adapter: its
  Crow checks (arrivals, samples, preview bounds) and the sentence that says what a run proves, the speed as a
  percentage and its cap in the catalogue, the controller's ports, the Ctrl+C halt, the kit's legacy order file. The
  job API takes its task types from the device's `pricing.json`, and multiplies by `repetitions` when the formula
  names them, instead of naming the CR3A's tasks.
- **Nothing changes for the CR3A.** All nine Crow files (production, rehearsal, staging) rebuild byte for byte, so the
  seller Workers' configuration does not change; the CLI keeps `--dashboard-port` and `--feedback-port`; the lab PC's
  shortcuts and `start-agent.ps1` stay where they are. Only the exhibition demo moved, to
  `scripts/devices/dobot_cr3a/`.
- **A device may refuse runs with nobody at it** (`unattended = False`): the lab agent and the CLI then accept only
  on-site approval. A drone needs its remote pilot for every flight, so email and automatic approval (D27, D35) are
  not for it.
- **One job API per device**, as the Worker was designed. A second device gets its own Worker, seller Worker, card,
  Crow files, lab token, signing key and policy. Before its Worker is deployed, the Worker must take its offers and
  prices from the device's own folder instead of `crow/` (not built yet).
- **Layout.** Each device's documents in `docs/devices/<id>/`, its scripts in `scripts/devices/<id>/`; the CR3A's code
  stays in `provider/roaas/robots/dobot_cr3a/` and its kit in `kits/`.
- **The drone is a plan only** (`docs/devices/modalai_starling_2/README.md`). Its first task, `explore_map`, flies in
  two phases: a fixed scan, then a path planned on the lab PC from the scan's map, which the pilot approves before it
  flies. The lab PC talks to the drone over MAVLink (commands and telemetry) and SSH with a key (services, logs, maps;
  never motion). The space, the pilot, the safety office, the drone's exact setup, the lab PC and what makes the map
  worth buying come first. No code drives it.

**D42. The drone's first task is `sensor_capture`, on the ground with the motors off.** The user, 2026-12-15: the map
need not be good (the lab's windows cannot be covered, and the drone has no depth sensor); what matters is the
interface with Crow, a flight being only one example of a purchasable performance. So the first task sold for the
ModalAI Starling 2 records its sensors, and a flight task comes later on the same base.

- **The order:** `duration_s` (10 to 60) and `motion` (`still`: on its pad; `handheld`: the operator carries it slowly
  round the lab, propellers off). Nothing in the task talks to PX4, arms or turns a motor. On-site approval only (D41).
- **How:** the lab agent reaches the drone over SSH with a key: a read-only probe every 10 s (services, logger idle,
  free space, battery, VIO, read with `voxl-inspect-*` under `timeout`), then `voxl-logger` for the order's time
  (colour camera 1 fps, tracking camera 0.5 fps, IMU, VIO, pose), the log copied back with `tar` over SSH (Windows has
  no rsync), packed byte-reproducibly as `telemetry.tar.gz` with a closed list of calibration files (network and modem
  settings never travel), and signed (`starling-capture/1`). Ctrl+C stops the logger.
- **What Crow checks** (fixed bounds in the terms): every channel with enough samples for the shortest capture, VIO OK
  for at least 900 per mille, a plausible duration, the preview (the VIO path at 30 Hz, integers) inside the published
  space. What depends on the order (the duration, still or handheld) the lab checks and signs in `summary.all_ok`; the
  thresholds it used are signed too, so a buyer recomputes the same summary from the archive.
- **Sizes:** at most 60 s, about 1 MB/s at worst, so the archive stays under 80 MB; the job API takes 100 MB, and now
  serves a stored file one chunk at a time (a Durable Object would not hold tens of MB twice in its 128 MB).
- **Prices by the second:** `base + per_second x duration_s` (the job API knows both formulas): 50 tUSDC + 2 per
  second (the user, 2026-12-15), so 30 s = 110 and 60 s = 170.
- **The lab PC:** the mini PC beside the CR3A (the user, 2026-12-15), with a second agent, its own token and key.
- **Names:** job API `roaas-starling`, seller Worker `roaas-seller-starling`.
- **One Worker per device, by `ROBOT_ID`:** the Worker bundles each device's catalogue and prices; the CR3A's stay in
  `crow/`, the drone's in `crow/devices/modalai_starling_2/`. Its terms and seller configuration wait for the drone's
  lab PC and signing key.
- **The service learned two optional adapter attributes** (`telemetry_file`, `max_telemetry_bytes`) and
  `price_formula`; their defaults are the CR3A's, and its Crow files (production and staging) rebuild byte for byte.
- **Staging first:** `roaas-starling-staging` + `roaas-seller-starling-staging` (`staging/starling/`, workflow
  "Staging drone", secrets `STARLING_STAGING_*`), tested by `scripts/staging_e2e.py --robot modalai_starling_2` with the
  fake drone. The seller Worker's scripts take the device and its tasks from the terms (the CR3A's configuration hash is
  unchanged). On the mini PC the drone's agent has its own shortcuts and token (`-Robot modalai_starling_2` in
  `scripts/windows/`), beside the CR3A's: `docs/devices/modalai_starling_2/minipc.md`. Deployed on 2026-12-15 (run
  49552286261, staging selling key `0xaa7a…e113`); the first deal, a 30 s capture by the fake drone proposed at
  109 tUSDC, was Released on Sepolia 89 s after the start (`0x8cc85c65…72d8`, delivery 65,284 bytes).

**D43. Crow at `cea63db9` (2026-12-14): ROaaS sells public deals only.** 366 commits since `f3023aeb` (the check of
2026-12-09), read on 2026-12-15.

- **What changed in Crow.**
  - **Private deals by default (T-207, crow#1205, 2026-12-11).** A quote may ask for `disclosure: "private"`, and
    Crow's buyer tools (`buy-with-signer`, the try commands) ask for it first. The seller adapter grants it unless its
    configuration says `disclosure: "public"`, a new field. At `private` an operator serves the terms only to a
    party or an involved adjudicator holding a ReadToken; anyone else gets the projection (amounts, addresses,
    deadlines, the hashes of the bodies), with no deliverable. Offers made from the request inbox stay `public`.
  - Schema 0.20 → 0.23, additive (panel numbers, signed verdicts with nothing held, ADR-0074). The EIP-712 domain
    (0.8) and `commitment.schemaVersion` are unchanged; both live operators serve 0.23. The hold protocol's tags may
    now start with `v0.3` (Crow's D140); the pin did not move. Party appeals and bonds are out of phase one
    (crow#1129); our terms already set `appealWindowSec` to 0.
  - Checks Crow's checker refuses (crow#1092): the seller adapter offers no such terms, the buyer tool `procure`
    refuses such an offer, and the operators add a notice. Every check of ours passes Crow's `validateCheck` (the
    CR3A's filled `example-terms.json`, all four templates).
  - A refusal to price now names its cause (crow#1157). `examples/check-delivery.ts`: the deterministic checks are
    unchanged (`test_crow_checks.py` agrees).
  - Q15 is not fixed (both problems are still on main). Both of our patches apply to the new Worker build
    (`ac73276c…`).
- **What it did to us.** The production seller Worker (`17ab3bcf`) and the staging ones (`b2186768`) predate T-207:
  they offer public terms only, so nothing broke there. Our simulator rehearsal, which runs Crow's current adapter
  and buyer, made a private deal: the job API found no order in the funded terms, answered 409 to every start, and
  the buyer's payment would have waited for `deliverBy` before its refund.
- **The decision.** The job API checks a funded deal against the quoted order through the deliverable's description
  in the terms (the buyer and the order's SHA-256), which a private deal seals. The delivery itself stays encrypted to
  the buyer at every level. So:
  - `scripts/seller-worker/prepare.mts` adds `disclosure: "public"` to the configuration it hands to Crow whenever
    the pinned Crow's adapter takes the field. The day a seller Worker moves past `b2186768`, it answers a private ask
    with 400, and Crow's buyer tools ask again for public terms. A Crow from before T-207 refuses the field, so it is
    not added there: production's configuration hash stays `e66dc595…` and its patched Worker `da4458a5…` (checked
    by preparing both at `17ab3bcf`). `crow/seller.json` does not change.
  - `scripts/crow_sim_rehearsal.py` does the same, and stops with a clear message if an offer is not public.
- **Verified on Crow `cea63db9`:** 159 tests (Crow's own checks included); simulator deals Released for the CR3A
  (19 checks passed; Crow's buyer asked for private terms, was refused with 400, and asked again for public ones) and
  for the drone; `prepare.mts` with both patches, for the CR3A and the drone's staging configuration.
- **Later, if wanted:** private deals would need the job API to read sealed terms, which takes a party's ReadToken
  (the selling key lives only in the seller Worker), or the seller Worker to pass the order to our start call.

**D44. The drone sells a flight: `field_survey`, "the current state of the whole field".** The user, 2026-12-15:
a still recording sells the data of a drone standing still, which makes no sense; the buyer buys a flight and the
sensor data of that flight, as one would buy "the current state of the whole field" from a large drone above a
well-defined potato field. `sensor_capture` (D42) is no longer sold; its logger, copy, analysis, signature and delivery
are the base of the flight. Details: `docs/devices/modalai_starling_2/README.md`.

- **The field:** a fixed rectangle of the lab's floor, kept clear, published in the catalogue; not the whole lab, since
  the drone has no depth sensor and cannot see obstacles. 4 × 2 m (800 cells of 10 cm) in the middle of the open floor,
  the flight space 0.5 m wider and up to 2 m, take-off from a marked pad 0.5 m before the field (the user's OK for now;
  to mark on site). Coordinates are the pad's: the flight takes them from PX4's position and heading on the pad just
  before arming, the analysis from the log's first second, so VIO's origin does not matter.
- **The order:** `height_cm` (100 to 150) and `duration_s` (40 to 90, seconds in the air). The path is the lab's:
  parallel passes along the field, the most (up to 4) whose speed, set so the flight lasts the ordered time, stays
  within 150 to 500 mm/s and lets the tracking camera (forward and 50° down, fisheye, calibrated) see every cell at
  least twice by prediction. The flight-time model matched PX4's simulator within 1 s.
- **Price** (example values, the user: "base + durata"): `base + per_second × duration_s`, 100 tUSDC + 2 per second,
  so 180 to 280 tUSDC.
- **Automatic, also without ENABLE (the user),** but never without the pilot: the adapter says `unattended = True`, so
  the drone takes the lab PC's approval modes (on-site, email, automatic) as the CR3A, which changes D41's on-site only
  for the drone; and no mode flies unless the pilot's RC transmitter is connected (the probe and the flight both check
  it), as the CR3A's controller. The pilot can take over at any moment. The safety office agrees to the flights (the
  user, 2026-12-15).
- **How:** MAVLink from the lab PC (`flight.py`, pymavlink, with the lab PC's own heartbeat): setpoints in OFFBOARD,
  arm, the waypoints, AUTO.LAND, PX4's own disarm. It changes no parameter and never fights the pilot: if the mode
  leaves OFFBOARD without the lab asking, it stops commanding and records until the drone is down and disarmed. Every
  fault (Ctrl+C, VIO lost, battery below 25 %, transmitter lost, outside the space, a waypoint not reached, too long)
  holds, then lands. A flight that did not complete is kept unsigned and nothing is delivered.
- **The delivery** (`starling-survey/1`): the logger's channels (colour every 5 s, tracking every 2 s, IMU, VIO, pose),
  PX4's MAVLink messages with the lab's commands, the plan, the outcome, and `field.png`: a top-down image of the
  field at 5 mm per pixel from the tracking frames, their poses and the calibration (signed by its SHA-256, not checked
  by Crow). At most about 78 MB.
- **Crow's checks** (14: the service's eight and six of the drone): `channels`, `vio-ok`, `flight` (completed, not
  taken over, no failsafe, landed, disarmed), `landed` (from PX4's own messages), `coverage` (exactly 800 cells, each
  seen), `preview-bounds` (the path inside the flight space). What depends on the order (height, waypoints, a flight
  as long as ordered) the lab checks and signs in its 16 checks; a buyer recomputes the grid, the summary and the image
  from the archive. One Crow template per device, so the drone sells only `field_survey`.
- **Tested** against PX4 v1.14.3's simulator (SITL with SIH) on the Mac: the plan flown from a pad frame, Ctrl+C
  half-way, a take-over from a second MAVLink link. The fake drone flies a simulated PX4 in virtual time over a
  synthetic floor, with faults on demand; its surveys pass Crow's own check code, and the image rebuilt from its frames
  matches the floor. The lab PC needs the `drone` extra (pymavlink, numpy, Pillow): without it the real drone is "not
  ready". Live on 2026-12-15: commit ea843ad (deploy run 49599510270, the CR3A's catalogue unchanged), the drone's
  staging pair redeployed (run 49600084556); a 60 s flight at 1.25 m by the fake drone, proposed at 219 tUSDC (list
  220), was Released on Sepolia 78 s after the start (`0x54ee7fa3…4f35`, the 14 Crow checks passed).
- **The network:** MAVLink has no authentication; once the flight works it is accepted from the mini PC only (the
  user).

**D45. The drone's production pair: `roaas-starling` and `roaas-seller-starling`.** The user, 2026-12-17: set it up
now, so that only the flights are left for January 2027.

- **Job API `roaas-starling`** (`cloud/wrangler.starling.jsonc`): the same code as `roaas`, `ROBOT_ID`
  `modalai_starling_2`, 30-day retention, emails from "ROaaS drone". `deploy.yml` deploys it beside `roaas` on every
  push that changes `cloud/`, `crow/` or `provider/`, so a change reaches both devices; only once the repository
  variable `STARLING_LIVE` is `1`. Its `ADAPTER_KEY`, `LAB_TOKEN` and `INBOX_APPROVER` come from the repository secrets
  `STARLING_*` on every deploy, as staging's do (the CR3A's stay in Cloudflare only). `RESEND_API_KEY` and `NOTIFY_TO`
  are set by the user in the Cloudflare dashboard, as for `roaas`.
- **Seller Worker `roaas-seller-starling`:** workflow "Seller Worker (drone)" (`seller-worker-starling.yml`), by hand;
  `make_key` the first time makes its own selling key, whose address is the payout (repository variable
  `STARLING_SELLER_PAYOUT`); the owner is the CR3A's owner address. Card name `roaas-starling`. Made on 2026-12-17
  (run 50045788364): selling address = payout `0x2ecdf1b42a85a2a6ad86966346f19a9caba60939`, configuration
  `410a5761…`, patched Worker `5c4e165a…`.
- **Crow `b2186768`, with both patches** (Q15, D37): the commit of the drone's staging, where a `field_survey` deal was
  Released (D44). It asks again after a 503 (T-672), which matters for a drone that is "not ready" whenever the pilot's
  transmitter is off; at `17ab3bcf` such a proposal would be dropped for good. The CR3A's seller stays at `17ab3bcf`.
- **Crow `dd375116` (2026-12-17) checked**, 168 commits since `cea63db9`: nothing to change. Schema 0.28, additive:
  a new check `files_present` (ADR-0075: deliveries of large encrypted files kept in stores, judged for named sellers
  only, by arrangement), which may suit the drone's full recordings later; the operators serve 0.28 on Sepolia, EIP-712
  domain still 0.8. The check code changes only for the new check. Both Q15 problems are still there and both patches
  apply (Worker `958f6cbb…`); the prepared configuration asks for public deals (D43). Verified: 182 tests with the local
  Worker and Crow's checks, and a simulator `field_survey` deal Released with the fake drone. Crow now pins pnpm 12.16.1
  (a native binary): build it with `corepack pnpm`. The drone's production seller stays at `b2186768`, the commit its
  staging proved on Sepolia; a move to a newer Crow goes through the drone's staging first.
- **Terms:** `crow/devices/modalai_starling_2/seller.json` and `template.json`, from `roaas offers build --robot
  modalai_starling_2 --fingerprint <the drone's key> --job-api https://roaas-starling.roaas-cloud.workers.dev --card
  https://roaas-seller-starling.roaas-cloud.workers.dev/agent.json --pricing crow/devices/modalai_starling_2/pricing.json
  --out crow/devices/modalai_starling_2`. The key is the drone's own, a software key on the mini PC in
  `C:\roaas\keys-starling`, made on 2026-12-17: fingerprint
  `2191fe903c9a0d41540c88e8ed6b5e00cbd34b3e15ba0223c254e05ac86bade2`. `test_the_drones_production_pair` keeps the
  Worker's configuration, the catalogue and the terms in agreement, and refuses rehearsal terms or staging's test key;
  the workflow also refuses rehearsal terms.
- **The key folder:** `keys-*/` and `episodes-*/` are now git-ignored (since 4d1ce6e the drone's folders in `C:\roaas`
  were not). The kit's `chmod 600` does nothing on Windows, so a key folder inherits `C:\roaas`'s permissions (every
  user may read it, authenticated users may change it; the CR3A's `C:\dobot_kit\keys` is the same): `minipc.md`
  restricts it to the agent's user, SYSTEM and Administrators.
- **Prices:** staging's, 100 tUSDC + 2 per second (180 to 280 tUSDC), confirmed by the user on 2026-12-17.
- **The lab PC:** the drone's agent, with its own token (`save-lab-token.ps1 -Robot modalai_starling_2`), starts with
  on-site approval (no mode file). While the drone is off, its battery below 40 % or the transmitter off, it is "not
  ready" and gets no quote.
- **Order of the steps:** the credentials (backup on the user's Mac, set as repository secrets); `STARLING_LIVE`, the
  job API's first deploy; the key's fingerprint, then the terms; the seller Worker with `make_key`, then
  `STARLING_SELLER_PAYOUT`; the lab token on the mini PC and the drone's agent; a first real purchase after the first
  flights with the pilot.

**D46. Crow at `527059fc` (2026-12-19): Crow's own Q15 fixes and sealed notes; every seller Worker moves, our patches
go.** The user, 2026-12-19, after Rafa's message (notes on Crow, the Q15 bugs fixed, a note waiting for the CR3A
seller): "sì, effettua l'aggiornamento ed eventualmente aggiorna pure lo starling".

- **What changed in Crow** (299 commits since `dd375116`, read for the seller Worker):
  - **Q15 fixed** in `34531262`: the inbox fetch works on Cloudflare; `journalStore` stores the inbox journal under
    `inbox:<request id>`, the keys of our D37 patch, so a Durable Object keeps its entries across the move; it
    deletes an entry 24 h after its request expires (or after it was read, without an expiry); an inbox request whose
    offer exists is marked offered and never offered twice.
  - **Sealed notes** (`527059fc`, Crow's `site/ref/requests.txt`, "Send a note"): a `crow-note` sealed to the
    receiver's intake key and posted as a request, kept at most 7 days; it binds nobody and moves no money. With
    `approve: manual` (ours) the seller Worker lists notes on `/inbox` with a reply box, at `GET /notes`, dismisses at
    `POST /notes/<id>/dismiss`, and sends with `POST /notes` (`to`, `toKey`, `text`, `about`), all under the approval
    credential; at most 20 sent a day, 100 kept (10 per sender). `examples/note.ts` does the same from a clone, with
    the key in `HOLDBACK_KEY`.
  - Operators serve schema 0.28, EIP-712 domain 0.8: unchanged since D45.
- **Not `note.ts` with our key.** Rafa asked us to read his note with `note.ts` and the CR3A seller's key. Reading
  needs that key twice: to list the inbox, and to open the note (the intake key is
  `keccak256(key ‖ "crow.seller-adapter.intake/1")`). The selling key exists only in the Worker's secrets (D33), which
  Cloudflare never returns, and taking it out would undo D29/D33. The Worker reads the notes itself.
- **Pins.** All four workflows pin `527059fc`, Worker file `dba9ac03…a558` (our build = the file crow.direct serves);
  `PATCH_INBOX_FETCH` and `PATCH_INBOX_JOURNAL` are no longer set, and `prepare.mts` stops either one on a Worker
  with Crow's fix. Wrangler 4.151.3, the Durable Object class `OwnSeller` and its migration `v1`, the secrets and the
  public-deals rule (D43) are unchanged.
- **Verified.** 187 tests with the local Worker and Crow's checks (the 2 PX4 simulator tests skipped); Crow simulator
  deals Released for the CR3A and the fake drone (19 checks each). Staging from the branch (runs 50506771987 and
  50506774891, configurations `0c176a44…` and `099ffa65…`): the seven requests of 2026-12-09, long expired, were
  dropped by Crow's 24 h rule; Sepolia deals Released, CR3A `0xad15aa0f…0e6d` (199 tUSDC, 120 s) and drone
  `0x3c9aacfa…5cf9` (219 tUSDC + 1 fee, 89 s); their entries still there after restarts. Notes: the CR3A's staging
  seller wrote to the drone's, which answered with the note's `replyKey`; each was on the other's `GET /notes` within
  15 s.
- **Production (2026-12-19).** `roaas-seller` (run 50507775084, configuration `4ec78f80…`, was `e66dc595…`) and
  `roaas-seller-starling` (run 50507777752, `d16e50f8…`, was `410a5761…`): the same selling keys and payouts, no deal
  open and no request waiting at the switch. The CR3A's production seller now asks our job API again after a 503 (the
  agent off, the arm busy: T-672), and a refusal's reason reaches the buyer (T-666), as staging since D36.
- **Rafa's first note.** It reached `roaas-seller` at `17ab3bcf`, which opened it, could not read it as a proposal
  and stored it as ignored, without its text. Crow's new Worker drops that entry 24 h after it was read and then
  reads the note again while it lasts (7 days): it appears on `/inbox` by itself, or at once if Rafa sends it again.
- **Not yet:** the job API emails proposals (D35) but not notes; the operator looks at `/inbox`.

**D47. The rest of the 2026-12-09 bug hunt (2026-12-23): what the agent and the job API do when something goes wrong
around a job.**

- **Safety.**
  - S2: a job is in the agent's hands once. The agent's status lists them (`held`), and the job API refuses
    `roaas ops retry` for one of them. A retry carries the time of the operator's request (`retry_at`), so the same
    request sent twice, after a reconnect or a restart, runs once.
  - S3: a decline is final until the operator retries the job. The job API ignores the agent's later events and sends
    `cancel`; the agent drops the job from its queue, and reads the decline again after the approval or the warning,
    before anything moves. A job the robot is running cannot be declined: the emergency stop or Ctrl+C stops it.
  - S4: if the dashboard connection dies in mid-run, the CR3A adapter sends `Stop()` and `DisableRobot()` on fresh
    ones (4 tries). If none answers, the run fails with "PRESS THE EMERGENCY STOP", and Ctrl+C no longer says that the
    arm is stopped. With the old code the fake arm kept moving.
  - Ctrl+C stops the robot first and closes the connection afterwards: closing can take 10 s without a network.
- **Runs no longer lost.**
  - L4: the agent keeps the job events it could not send and sends them first on the next connection. It writes each
    run to `started-jobs.json` **before** anything moves; if it cannot, nothing starts. After a restart in mid-run the
    job is "interrupted" even if the cloud never heard "running". The job API accepts a delivery without that event.
  - L5: an upload is tried again for about 8 minutes, except when the job API refuses it (4xx). If it still fails, the
    good recording is kept, and `roaas ops retry` uploads it without moving the robot.
  - L6: the signing key is compared with the deal's before the approval, not after the run.
- **No more silences.**
  - Q1: a failed job no longer takes one of the 3 places in the queue until its deadline.
  - Q2: an approval that arrives while the agent has the job, or is giving it back, is no longer lost.
  - Q3: one failed reading of the operator's switches is tried again, and then the job starts by itself a minute after
    they can be read. Unreadable still means: do not move.
  - Q4: a quote during the inbox reading that closes the previous watch no longer loses its proposal's email. Every
    outbound request has a 20 s limit.
  - Q6: `/api/validate` applies the quote's own rules on the order's length and nonce.
  - R2: one email when the agent has been silent for 5 minutes on duty; none on Ctrl+C. The old one never went out.
  - R6: the agent's window says whether an order check is for a quote or for a public validation.
- **Old agent, new job API:** they work together, so the job API can go first. A retry sent again after a reconnect
  goes without `retry` to an agent that does not report `held`, as before.
- **Left open.** S1, only for closing the window: Windows ends the process at once, to be tried on the mini PC. Q5 (a
  delivery window shorter than 3 days): Crow's repeated requests (D46) should now get their answer after the
  operator's yes; not verified. R4: no allowed order reaches the size limit. R5: needs the real arm.
- **Verified** on the fake arm and drone and the local Worker, with Crow's checks: 34 new tests, of which 32
  fail on the old code (13 only because the function they drive was not there); the other two hold what was already
  right. Q4 with a one-off run on shortened timers: email lost with the old code, sent with the new one. Crow simulator
  deals Released for the CR3A and the fake drone. Staging from the branch (runs 51305475662 and 51305482261): Sepolia
  deals Released, CR3A `0x5e2ac31b…f8cd` (199 tUSDC, 132 s) and drone `0x4c446176…36a7` (219 tUSDC, 87 s).

**D48. Our own inbox page for the operator (2026-12-23).** The user, after using Crow's `/inbox` page for the first
time: make it nicer.

- **Where:** `/inbox` on each device's job API, in the site's design (variant D). Crow's page is part of its seller
  Worker, which we run unpatched (D46), so it is left as it is and still works.
- **What it adds:** prices in tUSDC instead of base units; messages laid out (paragraphs, lists, bold, code); a copy of
  each reply under its message; drafts that survive a reload; a refresh every 30 s that does not touch what is being
  typed; a question before removing a message.
- **How:** the page calls `/api/inbox` on its own origin with the same approval credential as Crow's page
  (`INBOX_APPROVER`, D35), kept for the tab only. The job API asks the seller Worker. An answer to a request takes the
  same path as the email's buttons, so the funded job arrives approved. A reply goes only to the address and key of the
  note it answers, which the job API reads again; the page does not choose them.
- **What others wrote is only text:** no HTML from a message reaches the page, links are not clickable, and the site's
  Content-Security-Policy allows no inline script.
- **Copies of replies** are in the Durable Object until their note is removed or Crow deletes it (7 days at most).
- **Emails** also name the drone's height and duration in an order's summary.
- **Verified:** 5 tests of the routes; the page used in Chromium (wide and phone) and in Safari's engine. Staging (runs
  51370286553 and 51370293239): a note from the drone's staging seller read and answered on the CR3A's page, the
  answer read on the drone's; a proposal approved from the page, whose job arrived approved and ran without `ENABLE`:
  Released on Sepolia (`0x0c349664…287b`, 199 tUSDC, 145 s).
- **Not yet:** no email announces a message (done: D49).

**D49. An email announces each new sealed note (2026-12-23).** The user's request, after a note waited unseen until
the page was opened.

- **How:** every 5 minutes the Durable Object's alarm reads the seller Worker's `GET /notes` with the approval
  credential, and emails the operator (`NOTIFY_TO`) about the notes it has not told yet. The alarm starts by itself at
  the first request after a deploy, with no agent connected. No Cron Trigger: the free plan allows only a few.
- **What the email says:** the sender's address, when the note arrived, when Crow deletes it, and the link to `/inbox`.
  Not the text: the note is sealed so that only the seller opens it, and an email is not.
- **Anyone may write to a seller**, and Resend's free quota (100 emails a day) also carries the approvals: one email per
  look, whatever the number of notes, and at most 10 a day per device. What exceeds them is told together the next day.
- **Told once:** a note counts as told when Resend has taken its email; a refused one is tried again at the next look.
  At the first look ever, notes older than a day are left out.
- **Verified:** 3 tests with stand-ins for the seller Worker and Resend. Staging (runs 51377485781 and 51377492305): a
  note between the two staging sellers announced at the first look, a second one at the look 5 minutes later, each once.
  The first try on staging sent nothing: the daily clean-up had already set the alarm for the next day, and the looks
  waited for it. Fixed, with a test that fails on that code.

Open questions for Crow are tracked in `questions-for-crow.md`.
