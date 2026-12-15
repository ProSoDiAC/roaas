# ROaaS: Robot as a Service

A small, robot-agnostic provider that sells recorded robot work through
[Crow](https://crow.direct), an escrow service: the buyer's payment is locked, the delivery is checked
against agreed criteria, and the payment is released only when the checks pass.

The first device is a DOBOT CR3A arm; the second is a ModalAI Starling 2 drone (it sells an automatic flight over a field of the lab and that flight's sensor data; built and tested in simulation, not yet flown or deployed). Each device
plugs in as one adapter, without changing the service: see [`docs/devices/`](docs/devices/README.md).

> **Status: testnet only.** Deals settle on Ethereum Sepolia in a test token with no value. No real funds,
> no mainnet keys. The first purchases on the real CR3A were Released on 2026-12-09.

- **Site and catalogue:** https://roaas.roaas-cloud.workers.dev (`/api/offers`)
- **Card for buyer agents:** https://roaas-seller.roaas-cloud.workers.dev/agent.json (order through Crow's request
  inbox, the price in the proposal's `terms.price`)

**How it all fits together, with diagrams: [`docs/INFRASTRUCTURE.md`](docs/INFRASTRUCTURE.md).**

> **To change a robot's rules,** edit `policies/<robot>.json` in the private repository `roaas-ops`, in the
> browser, and commit. GitHub signs and publishes it by itself (D28, D29).

## Layout

**The service**, the same for every device (`provider/tests/test_devices.py` keeps device code out of it):

| Path | What it is |
| --- | --- |
| `provider/roaas/` | Python package `roaas`: `core/` (tasks, policy, approval, packaging, signing), `settlement/` (Crow terms and checks), `agent/` (the lab agent), `robots/base.py` and `robots/__init__.py` (the device interface and registry), `cli.py` (`roaas agent`, `roaas ops`, `roaas offers`); see `provider/README.md` |
| `cloud/` | Job API on Cloudflare Workers (free plan): Worker and SQLite Durable Object, emails, the public site in `cloud/public/` |
| `crow/` | Generated Crow files for the production device (the CR3A): deal template, seller Worker configuration, offer catalogue, prices (`pricing.json`, the only one edited by hand) |
| `staging/` | The staging pair's configuration (D34): Worker settings and its Crow files |
| `.github/workflows/` | `deploy.yml` (tests, then deploys the job API on a push to `main` that changes `cloud/`, `crow/` or `provider/`), `seller-worker.yml` (Crow's seller Worker, by hand), `staging.yml` and `staging-tail.yml` (staging, by hand) |
| `scripts/` | Test buyers and rehearsals: `staging_e2e.py` (whole deals on staging, fake robot), `real_test_buyer.py` (one purchase on production), `crow_sim_rehearsal.py` (Crow's local simulator), `crow_inbox_buyer.mts`; `seller-worker/` (builds Crow's seller Worker) |
| `docs/` | `INFRASTRUCTURE.md` (how it runs), `OPERATOR.md` (the operator's day), `decisions.md` (every decision and its reason), `questions-for-crow.md`, `ARCHITECTURE.md` and `CROW_SELLER_REPORT.md` (the design of 2026-11-25) |
| `docs/setup/` | `cloudflare.md` (deploys and secrets), `staging.md`, `site.md` |
| `docs/devices/` | How a device plugs in (`README.md`), one folder per device |
| `CLAUDE.md` | Context for coding agents and new sessions: status, next steps, commands, rules |

**The DOBOT CR3A** ([`docs/devices/dobot_cr3a/`](docs/devices/dobot_cr3a/README.md)):

| Path | What it is |
| --- | --- |
| `kits/dobot_kit/` | The lab kit, v0.4.5, unchanged (the robot's private `robot_info_cr3a.json` is replaced by `robot_info_cr3a.example.json`); `fake_dobot.py` is the fake robot every test uses |
| `kits/dobot_kit_client/` | The buyer edition of the same kit, v0.4.5 |
| `provider/roaas/robots/dobot_cr3a/` | The CR3A adapter: tasks, limits (`public_limits.json`), controller, recording, checks, the kit's legacy order file (`legacy.py`), and a byte-identical copy of the kit's modules |
| `cloud/public/robots/dobot_cr3a/` | The robot's page on the site |
| `scripts/devices/dobot_cr3a/` | The exhibition demo, outside ROaaS (D32): `cr3a_demo.py`, `demo.ps1` |
| `docs/devices/dobot_cr3a/` | Setting the controller's clock, the mini PC's network to the arm, the first real job's guide (superseded) |

**The ModalAI Starling 2 drone:** [`docs/devices/modalai_starling_2/`](docs/devices/modalai_starling_2/README.md): its
task `field_survey`, an automatic flight over a published field of the lab's floor, sold with the flight's sensor data
and the field's state (D44), built on `sensor_capture` (D42).

**The lab PC** (the Windows mini PC beside the arm):

| Path | What it is |
| --- | --- |
| `scripts/windows/` | `start-agent.ps1` (the agent at logon, approval mode from `C:\roaas\approval-mode.txt`), `install-autostart.ps1`, `save-lab-token.ps1`, `roaas-env.ps1` (D31), `remote-access.ps1` (Remote Desktop over Tailscale, D40). The mini PC's shortcuts point here |
| `docs/setup/minipc-agent-brief.md` | The brief for the mini PC's coding agent |
| `docs/setup/remote-access.md` | Remote access to the mini PC from home (Tailscale + Remote Desktop, D40), set up by its coding agent |

## Safety rules

- A real robot moves only within the limits it publishes; out-of-limits jobs are rejected, never clamped.
- Approval, one of three modes on the lab PC:
  - on site (the default): the operator types `ENABLE <code>` at the lab PC for each job;
  - by email (D35): the operator approves each job from a one-time link; at most 75% speed, a 10 s warning;
  - automatic (D27): only buyers holding a credential and listed in the robot's policy signed by the administrator
    (D28), at most 75% speed and 10 runs a day.
- The operator's pause and off-duty switches hold every funded job, in every mode.
- Rate limits, a maximum queue length, and jobs offered only while the robot is online and ready.
