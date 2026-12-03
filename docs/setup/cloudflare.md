# Deploying ROaaS on Cloudflare (free plan) and connecting the lab

What runs where:

- **Our job API:** a Worker and a SQLite Durable Object, on **your** Cloudflare account.
- **The seller adapter:** Crow's own seller Worker, `roaas-seller`, on **your** Cloudflare account too (D33;
  section 1b).
- **The lab agent:** on the mini PC, connecting out.

Nothing here costs money: Workers Free, no R2, test tokens only.

**Deployed on 2026-11-26 at `https://roaas.roaas-cloud.workers.dev`.** Since D29, deploys run on GitHub
(`.github/workflows/deploy.yml`) at every change to `main`, never from a personal computer. One-time set-up:

1. **Cloudflare dashboard:**
   - **API token:** My Profile → API Tokens → Create Token → template **"Edit Cloudflare Workers"**, limited to this
     account.
   - **Account ID:** Workers & Pages → the right-hand column.
2. **GitHub:** this repository → Settings → Secrets and variables → Actions. Add `CLOUDFLARE_API_TOKEN` and
   `CLOUDFLARE_ACCOUNT_ID`. Paste them there directly, in the browser.
3. **The Worker's own secrets:** set once, from the Cloudflare dashboard (Workers & Pages → roaas → Settings →
   Variables and secrets) or with `wrangler secret put`. A deploy never touches them:
   - `ADAPTER_KEY`, for Crow's adapter;
   - `LAB_TOKEN`, for the lab PC;
   - `ADMIN_TOKEN`, for the administration workflow (D29).

The people's copies of `ADAPTER_KEY`, `LAB_TOKEN` and the quote credentials are kept by the user as a backup
(D29).

**Every HTTP client must send its own User-Agent.** Cloudflare answers 403 "error code: 1010" to Python's default
one (`Python-urllib/3.x`), on our Worker and on Crow's API alike. The `roaas` package sends
`roaas/<version>`; WebSocket clients are not affected.

## 1. First deploy by hand (history: how the Worker was first created, 2026-11-26)

```bash
cd ~/dev/roaas/cloud
npm install                                     # wrangler and TypeScript, inside this folder only
npx wrangler login                              # opens the browser: log in to your Cloudflare account
python3 -c "import secrets; print(secrets.token_urlsafe(32))"    # run twice: one ADAPTER_KEY, one LAB_TOKEN
npx wrangler secret put ADAPTER_KEY             # paste the first value
npx wrangler secret put LAB_TOKEN               # paste the second value
npx wrangler deploy                             # prints https://roaas.<your-subdomain>.workers.dev
```

- **Keep both values in a password manager.** Never put them in the repository or in a chat.
  - `ADAPTER_KEY` goes to Rafa over a private channel, for the hosted adapter.
  - `LAB_TOKEN` goes only to the mini PC.
- **Check:** `https://roaas.<your-subdomain>.workers.dev/api/status` answers `"online": false` until the lab
  agent connects.
- **Optional, operator emails** (decision D27). Both values are Worker **secrets**, never in `wrangler.jsonc`: the
  repository is public, and a plain variable with the same name would make the next deploy fail.
  1. Sign up at [resend.com](https://resend.com) with the address that should receive the emails. Without a
     domain of your own, Resend sends only from `onboarding@resend.dev` (the Worker's `NOTIFY_FROM`) and only to
     the account's own address, which is what the operator needs.
  2. In Resend, **API Keys > Create API Key**: permission **Sending access**. Copy the key (`re_…`); it is shown once.
  3. In the Cloudflare dashboard, **Workers & Pages > roaas > Settings > Variables and Secrets > Add**, type
     **Secret**: `RESEND_API_KEY` with the key, and `NOTIFY_TO` with the address. Save and deploy.
  4. Check: `roaas ops test-email --cloud <cloud>` sends one email and prints Resend's answer (a wrong key, or an
     address other than the Resend account's, shows there). Look in the junk folder the first time and mark it
     as not junk. If Resend accepted it (`email sent`) but nothing arrives, the receiving mail server held it:
     Resend's **Emails** page shows whether it was delivered or bounced.

## 1b. Crow's seller Worker (D33)

Crow's own seller (`site/seller-worker.mjs`, pinned by SHA-256) runs as the Worker `roaas-seller` at
`https://roaas-seller.roaas-cloud.workers.dev/`. It holds the selling key, answers Crow's request inbox, and quotes,
offers and delivers through our job API. It serves:

| Path | What |
| --- | --- |
| `/agent.json` | The card: our selling address, the intake key, the offer. This is the address buyers are given |
| `/inbox` | The operator's page: approve or decline each buyer's proposal (credential `INBOX_APPROVERS`) |
| `/quote` | Direct quotes, for buyers holding a quote credential |
| `/health` | Its state |

**Deploy:** Actions → **Seller Worker** → Run workflow, type `DEPLOY SELLER WORKER`
(`.github/workflows/seller-worker.yml`, `scripts/seller-worker/`). Run it again after a change to `crow/seller.json`,
`crow/template.json` or the Crow pin. It needs, in this repository's Settings → Secrets and variables → Actions:

| Kind | Name | Value |
| --- | --- | --- |
| Variable | `SELLER_HOST` | `roaas-seller.roaas-cloud.workers.dev` |
| Variable | `SELLER_OWNER` | The owner key's address (exports the Worker's journal) |
| Variable | `SELLER_PAYOUT` | The selling address, printed by the first run (D33: payout = selling address) |
| Secret | `ROAAS_JOB_API_KEY` | The job API's `ADAPTER_KEY` |
| Secret | `ROAAS_QUOTE_CREDENTIALS` | The quote credentials, comma-separated |
| Secret | `ROAAS_INBOX_APPROVERS` | The operator's credential for `/inbox`; the job API's deploy also sets the first one as its `INBOX_APPROVER` (D35, approval by email) |
| Secret | `ROAAS_SELLER_OWNER_KEY` | The owner key; the deploy never reads it |

**The first run** has `make_key` ticked. The workflow makes the selling key in memory, only if the Worker has none,
uses its address as the payout, deploys, and pipes the key to the Worker's secret store. It prints only the address.
Then set `SELLER_PAYOUT` to that address. Every run uploads the three credentials again from the secrets above.

**Check after a run:** the log ends with the Worker's `/health` and `/agent.json`. On the free plan, watch for a
CPU-time error on signed offers (10 ms per request; not yet measured). Error 1042 when the seller Worker calls the
job API does not occur (checked on 2026-12-03; the configuration sets `global_fetch_strictly_public`).

## 2. Prices and the Crow files

1. Fill `crow/pricing.json`:
   - `token`: Crow Test USDC on Sepolia, `0xf1a4b68b201e9eddef8a054fb6a931b849d18504`;
   - the amounts, in base units with 6 decimals: `"20000000"` is 20.00.
2. Rebuild the files with the real URL:

```bash
cd ~/dev/roaas
PYTHONPATH=provider python3 -m roaas.cli offers build --fingerprint 0e811c503e02aa59faa288365e0f80023603ee9cfcd64f3ac4e67200960289af \
    --job-api https://roaas.<your-subdomain>.workers.dev --out crow
cd cloud && npx wrangler deploy                 # the Worker serves crow/pricing.json and crow/offers.json
```

Send Rafa `crow/seller.json` and `crow/template.json`, plus, over a private channel, `ADAPTER_KEY` and the
quote credentials (`secrets/quote-credentials.json`). His adapter needs `ROAAS_JOB_API_KEY` = `ADAPTER_KEY`
and `ROAAS_QUOTE_CREDENTIALS` = both credentials, comma-separated. Crow's buyer agent needs only its own
credential, as `CROW_QUOTE_CREDENTIAL` (D27).

## 3. The lab agent (mini PC, Windows)

The agent reuses the kit's key, so the fingerprint stays `0e811c50…289af`, and the kit's private
`robot_info_cr3a.json`.

```powershell
# once: a copy of the repository's provider/ folder in C:\roaas\provider, then
cd C:\roaas\provider
python -m venv .venv; .venv\Scripts\Activate.ps1
pip install -e ".[agent]"

# each session (PowerShell):
Set-PSReadLineOption -HistorySaveStyle SaveNothing
$env:ROAAS_LAB_TOKEN = "<LAB_TOKEN>"
$env:DOBOT_SERIAL_SALT = "<the lab's serial salt>"
roaas agent --cloud https://roaas.<your-subdomain>.workers.dev --robot-info C:\dobot_kit\robot_info_cr3a.json `
    --host 192.168.5.1 --live --keys-dir C:\dobot_kit\keys --out C:\roaas\episodes
```

- **Crow:** the agent reads each deal's terms from Crow's operators (`api.crow.direct`, `api2.crow.direct`,
  option `--crow-operators`), so the mini PC must reach them over the Wi-Fi.
- **Ready:** the agent prints `connected to wss://…/api/lab/ws`. `/api/status` then shows `"accepting": true`
  when the robot is disabled (mode 4), in TCP mode, without alarms, and DobotStudio Pro is closed.
- **Each funded job prints its program and asks for `ENABLE`.** Type it only with the emergency stop within
  reach. Ctrl+C stops the agent, and the cloud then refuses new quotes.
- **The kit in `C:\dobot_kit` is not modified.** Crow's pilot bridge keeps working.

## 4. A rehearsal before the first live deal

- **On the Mac, a full deal on Crow's local simulator** (fake robot, local chain):
  `python scripts/crow_sim_rehearsal.py <built Crow clone> . <empty folder> <python>` must end
  `"kind":"released"`.
- **On testnet with the fake robot,** Rafa deploys `crow/rehearsal/seller.json` and `template.json`
  (simulator-only terms), and the agent runs against `fake_dobot.py` on the mini PC (`--host 127.0.0.1`,
  without `--live`, and `--keys-dir C:\dobot_kit\keys` so the fingerprint matches the rehearsal terms). The
  agent declines production terms on the simulator before asking anyone, and Crow's checks would refuse such a
  run anyway.
