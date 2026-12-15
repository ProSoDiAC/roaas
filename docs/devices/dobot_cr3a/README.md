# DOBOT CR3A (`dobot_cr3a`)

The first device: a 6-axis DOBOT CR3A arm, controller firmware 4.5.1.1, on a Windows 10 mini PC in the lab (Ethernet
to the controller at `192.168.5.1`). In production since 2026-12-09.

| Where | What |
| --- | --- |
| `provider/roaas/robots/dobot_cr3a/` | The adapter: tasks `joint_waypoints` and `repeatability`, published limits (`public_limits.json`), controller, recording at 125 Hz, checks, the legacy v0.4.x order file (`legacy.py`), and a byte-identical copy of the kit's modules (`kit/`) |
| `kits/dobot_kit/`, `kits/dobot_kit_client/` | The lab kit and the buyer's kit, v0.4.5, unchanged; `fake_dobot.py` is the fake controller every test uses |
| `cloud/public/robots/dobot_cr3a/` | The arm's page on the site |
| `crow/` | Its Crow files: deal template, seller Worker configuration, catalogue, prices (`pricing.json`) |
| [`controller-clock.md`](controller-clock.md) | Setting the controller's clock |
| [`minipc-network.md`](minipc-network.md) | The mini PC: the arm over Ethernet, the internet over Wi-Fi |
| [`first-real-job.md`](first-real-job.md) | The run-day guide for the first real job (superseded on 2026-12-09) |
| `scripts/devices/dobot_cr3a/` | The exhibition demo (D32), outside ROaaS: `cr3a_demo.py` and `demo.ps1` |

The lab PC's own scripts (`scripts/windows/`: agent at logon, lab token, remote access) and documents
(`docs/setup/minipc-agent-brief.md`, `remote-access.md`) are the lab PC's, not the arm's: a second device on another
PC reuses them.
