# ROaaS infrastructure: how it works

ROaaS sells recorded runs of real robots through [Crow](https://crow.direct), an escrow on the Ethereum Sepolia
testnet. A buyer pays into escrow, the robot runs the order, and the signed recording is checked by Crow's
adjudicators. The payment is released only if every check passes.

Every piece runs on a service, not on anyone's computer (D29). Nothing in the lab accepts connections from
outside.

> **Changing a robot's rules** (buyers allowed, speed, runs a day, warning):
>
> 1. Edit `policies/<robot>.json` in the private repository
>    [`roaas-ops`](https://github.com/matteopiccadaci/roaas-ops), in the browser.
> 2. Commit. GitHub signs the new version and publishes it by itself.
>
> The robot picks it up at once. `roaas ops status` on the lab PC shows the version.

## 1. The pieces and where they run

```mermaid
flowchart LR
  subgraph Buyer["Buyer"]
    B["Buyer agent<br/>(holds a quote credential)"]
  end

  subgraph Crow["Crow (Sepolia testnet)"]
    O["Operators<br/>api.crow.direct, api2<br/>(+ request inbox)"]
    J["Adjudicators<br/>run the deal's checks"]
  end

  subgraph CF["Cloudflare (Workers free plan)"]
    A["Crow's seller Worker (D33)<br/>roaas-seller.roaas-cloud.workers.dev<br/>selling key, card, /inbox"]
    W["ROaaS Worker<br/>roaas.roaas-cloud.workers.dev"]
    D[("Durable Object, one per robot<br/>quotes, job queue, files,<br/>signed policy, operator switches")]
    W --- D
  end

  subgraph Lab["Lab"]
    L["Lab PC agent<br/>(mini PC, Raspberry Pi…)"]
    R["Robot<br/>DOBOT CR3A"]
    L -- "wired, TCP 29999 / 30004" --> R
  end

  subgraph GH["GitHub"]
    P["roaas (public)<br/>code + deploy workflow"]
    S["roaas-ops (private)<br/>policies + signing workflow"]
  end

  B -- "reads the card; quote<br/>(credential)" --> A
  B -- "sealed proposal, pay" --> O
  A -- "reads the inbox" --> O
  A -- "quote, start, result<br/>(ADAPTER_KEY)" --> W
  A -- "offer, delivery" --> O
  O --- J
  L -- "one outbound WebSocket<br/>(LAB_TOKEN)" --> W
  L -- "reads each deal's terms" --> O
  P -- "deploys" --> W
  P -- "deploys (by hand)" --> A
  S -- "publishes signed policy<br/>(ADMIN_TOKEN)" --> W
  P -. "git pull" .-> L
  W -- "emails: Approve / Decline links (D35),<br/>funded, completed and paid" --> M["Operator's mailbox"]
```

| Piece | Runs on | Job |
| --- | --- | --- |
| **Seller Worker** (Crow's own code, D33) | Our Cloudflare | Talks to buyers and to Crow, and holds the selling key. It publishes our card, reads Crow's request inbox (each proposal waits for the operator on its `/inbox` page), serves direct quotes only to holders of one of our credentials, offers and delivers. Its settings are `crow/seller.json` and `crow/template.json`, deployed by `.github/workflows/seller-worker.yml` |
| **Worker + Durable Object** | Our Cloudflare | The job API. It keeps quotes and the job queue, receives deliveries, holds the robot's signed policy and the operator's switches, and refuses quotes when the robot is not ready |
| **Lab agent** | Lab PC | It connects out, and nothing in the lab is reachable from the internet. It checks every order against the robot's own limits and runs approved jobs. It records, signs and checks the delivery before upload |
| **Remote access** (D40) | Lab PC, Tailscale | The operator reaches the lab PC's own session by Remote Desktop, from their tailnet only and for maintenance only (restart the agent, log on after a restart). Tailscale there accepts no subnet routes, so the robot stays reached over Ethernet only (`docs/setup/remote-access.md`) |
| **`roaas` (public repo)** | GitHub | The code. Every change to `main` is tested and deployed by `.github/workflows/deploy.yml` |
| **`roaas-ops` (private repo)** | GitHub | One policy file per robot. Its workflow signs a policy with the administrator's key and publishes it |
| **Emails** | Resend, sent by the job API | Each proposal and each funded job reaches the operator with a one-time Approve / Decline link (D35); the last email says whether the deal was paid or refunded |

**Staging (D34).** A second pair, `roaas-staging` and `roaas-seller-staging`, runs the same code with rehearsal
terms, a test signing key and its own selling key. `scripts/staging_e2e.py` runs whole deals on Sepolia against it
with the fake robot, from any test computer (`docs/setup/staging.md`). It cannot drive the real arm: the lab's agent
declines rehearsal terms.

**The drone (D42, D45).** The ModalAI Starling 2 has its own pairs, beside the CR3A's: `roaas-starling` and
`roaas-seller-starling` in production, `roaas-starling-staging` and `roaas-seller-starling-staging` for staging. Same
code, chosen by `ROBOT_ID`; its own credentials, selling key, signing key (on the mini PC) and lab agent. `deploy.yml`
deploys both production job APIs; each seller Worker has its own workflow.

## 2. The life of one job

The path in use since D33 and D35: the buyer proposes through Crow's request inbox, and the operator approves from
an email.

```mermaid
sequenceDiagram
  autonumber
  participant B as Buyer
  participant C as Crow operators + adjudicators
  participant A as Seller Worker (Crow's code, ours)
  participant W as ROaaS Worker
  participant O as Operator (email)
  participant L as Lab agent
  participant R as Robot

  B->>A: read the card (agent.json) and the catalogue
  B->>C: sealed proposal (the order, the price in terms.price)
  A->>C: read the inbox, open the proposal
  A->>W: quote (the order)
  W->>L: validate this order
  L-->>W: OK (lab limits, speed ≤ 75%) or refused
  W-->>A: price (the request waits for approval)
  W->>O: email with the order, buyer, prices, Approve / Decline
  O->>W: Approve (one-time link)
  W->>A: approve the request
  A->>C: offer at the proposed price
  B->>C: agree and fund (escrow Held)
  A->>W: start
  W->>C: is it Held? which buyer? which order?
  W->>L: job, marked approved (only if on duty and not paused)
  L->>C: read the deal's terms itself
  L->>L: 10 s warning, pause checked again
  L->>R: enable, move, disable (recorded at 125 Hz)
  L->>L: sign, verify, run the deal's own checks
  L->>W: upload delivery + encrypted full telemetry
  A->>W: result
  A->>C: deliver
  C->>C: adjudicators run the checks
  C-->>B: Released: payment to the lab, key to the buyer
  W->>O: email (completed and paid)
```

- **If the quote fails** (agent off, arm busy, order outside the limits), the seller Worker drops the request and
  the buyer hears nothing (D38): one proposal at a time.
- **Other ways to approve:** the operator can also answer a request on the seller Worker's `/inbox` page, or with
  `roaas ops approve`. A buyer holding one of our quote credentials can ask the seller Worker's `/quote` directly;
  its funded job then gets an Approve link of its own.
- **Other approval modes on the lab PC (D27):** in on-site mode the operator also types `ENABLE <code>` at the lab PC,
  in place of the warning at step 17. In automatic mode the lab PC runs the job without anyone's approval, only for a
  buyer holding a quote credential and listed in the signed policy (D28).

## 3. Administration: code and rules

```mermaid
flowchart TB
  subgraph Code["Code: public repo roaas"]
    C1["push to main"] --> C2["Actions: tests"] --> C3["Actions: wrangler deploy<br/>(CLOUDFLARE_API_TOKEN)"]
  end
  C3 --> W["Worker"]
  C1 -. "git pull" .-> LP["Lab PC"]

  subgraph Rules["Rules: private repo roaas-ops"]
    R1["edit policies/robot.json<br/>and commit"] --> R2["Actions: sign v(n+1)<br/>(ADMIN_POLICY_KEY)"] --> R3["publish<br/>(ADMIN_TOKEN)"]
  end
  R3 --> W
  W -- "signed policy" --> LP
  LP -- "verifies with admin-policy.pub;<br/>applies only a newer version<br/>for its own robot" --> LP
```

- **The cloud cannot write the rules.** Only the signing key can, and it exists only as a GitHub secret. The lab PC
  keeps the matching public key and refuses anything else (D28).
- **An old policy cannot come back.** The lab PC saves the last version it accepted.
- **Replacing a lab PC:**
  - install the agent;
  - give it `admin-policy.pub` and the lab token;
  - move or replace the robot's signing key. A new key changes the fingerprint, so the Crow templates are rebuilt.

## 4. Where every secret lives

| Secret | Used by | Kept in | People's copy |
| --- | --- | --- | --- |
| `ADAPTER_KEY` | Seller Worker → job API | Both Workers' secrets (`ROAAS_JOB_API_KEY` in the seller Worker); `roaas` secret `ROAAS_JOB_API_KEY` | User's backup |
| `LAB_TOKEN` | Lab agent, `roaas ops` | Worker secret; typed at the lab PC | User's backup |
| `ADMIN_TOKEN` | Signing workflow → Worker | Worker secret; `roaas-ops` secret | None (rotate if lost) |
| Policy signing key | Signing workflow | `roaas-ops` secret only | None, on purpose |
| Quote credentials | Buyers → seller Worker's `/quote` | Seller Worker (`QUOTE_CREDENTIALS`); `roaas` secret `ROAAS_QUOTE_CREDENTIALS`; each buyer has its own | User's backup |
| Selling key (`HOLDBACK_KEY`) | Seller Worker: signs offers and deliveries; its address is paid (D33) | Seller Worker secret only, made there by the workflow | None, on purpose |
| Inbox approval credential | The operator, on the seller Worker's `/inbox` page | Seller Worker (`INBOX_APPROVERS`); `roaas` secret `ROAAS_INBOX_APPROVERS` | User's backup |
| Owner key | Exports the seller Worker's journal | `roaas` secret `ROAAS_SELLER_OWNER_KEY` only | None, on purpose |
| `CLOUDFLARE_API_TOKEN` | Deploy workflow | `roaas` secret | None (new one from the dashboard) |
| `INBOX_APPROVER` | Job API → seller Worker's `/requests` (approval by email, D35) | Job API secret, set by the deploy from `ROAAS_INBOX_APPROVERS` | User's backup (the inbox credential) |
| `RESEND_API_KEY`, `NOTIFY_TO` | Job API → the operator's emails | Job API secrets (the address is a secret because this repository is public) | None needed (a new key from Resend) |
| Robot signing key | Lab agent (signs recordings) | Lab PC | User's backup |
| The drone's own set | The drone's production pair (D45) | Repository secrets `STARLING_*` (its own `ADAPTER_KEY`, `LAB_TOKEN`, quote and inbox credentials); its selling key in its seller Worker only; its signing key on the mini PC | User's backup |
| Staging's own set | The staging pair (D34) | Repository secrets `STAGING_*`; the test signing key on the test computer only | User's backup |

The public half of each key is not secret: the robot key's fingerprint is in `crow/template.json`, and the
policy key's public line is in `roaas-ops/admin-policy.pub`.

## 5. What keeps the arm safe

| Layer | What it stops |
| --- | --- |
| Quote credential at the seller Worker; the operator's approval on `/inbox` for proposals | Strangers getting offers |
| Buyer listed in the signed policy | A leaked credential, or a misconfigured adapter |
| Lab limits checked on the lab PC | Orders outside the envelope (rejected, never clamped) |
| The operator's Approve, from the email (D35) or `ENABLE` at the arm (on-site) | Runs nobody decided |
| Speed at most 75% without `ENABLE` (email and automatic modes); runs a day (10, policy) | Fast or repeated runs without a person |
| Terms read from Crow by the lab PC | A cloud that lies about the deal; rehearsal terms on the real robot, or the reverse |
| Operator switches: `roaas ops pause`, `close` | Runs while someone is in the cell. **Pause before entering** |
| 10 s warning, pause checked again | A pause typed at the last moment |
| Emergency stop | Everything else |

The university safety office's approval for unattended use is reported by the user (2026-12-03); a camera that sees
the cell will come later. What is still missing before a run with nobody at the arm: D27.

## 6. Adding a robot

1. **An adapter:** a robot adapter in `provider/roaas/robots/<robot>/` (its task types, limits, recording,
   checks).
2. **Its cloud:** a Worker deployment (or a Durable Object name) with its own `ROBOT_ID`.
3. **Its lab PC:** the agent and `admin-policy.pub`.
4. **Its rules:** `policies/<robot>.json` in `roaas-ops`, committed.
5. **Its Crow files:** `roaas offers build`, for its template and adapter settings.

Details: `docs/ARCHITECTURE.md` (design), `docs/decisions.md` (D1–D40, the reasons), `docs/OPERATOR.md`
(the operator's day).
