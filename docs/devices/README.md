# Devices

ROaaS is the service: the job API (`cloud/`), the lab agent and the operator's commands (`provider/roaas/agent/`,
`cli.py`), approvals and signed policies (`core/`), Crow's terms, checks and catalogue (`settlement/`), the seller
Worker, emails, the site. A **device** is one robot or instrument the service sells runs of. The service knows a
device only through its adapter (D41).

| Device | Id | State | Its folder |
| --- | --- | --- | --- |
| DOBOT CR3A (6-axis arm) | `dobot_cr3a` | In production since 2026-12-09 | [`dobot_cr3a/`](dobot_cr3a/README.md) |
| ModalAI Starling 2 (indoor drone, VOXL 2 with PX4) | `modalai_starling_2` | `field_survey` (D44, an automatic flight over a published field) built and flown in PX4's simulator and by the fake drone; staging pair live (D42); not in production, never flown for real | [`modalai_starling_2/`](modalai_starling_2/README.md) |

## The boundary

- **Code.** A device is one package, `provider/roaas/robots/<id>/`, with an adapter that implements
  `provider/roaas/robots/base.py`, and one line in the registry (`provider/roaas/robots/__init__.py`). Nothing outside
  its package imports from it; `tests/test_devices.py` fails if something does. Two exceptions, both in one place:
  the registry reads the DOBOT kit's legacy order file, and `core/signing.py` uses the signer that lives in the DOBOT
  kit (the kit stays byte-identical).
- **What the adapter answers.** Task types and their `params` schema, published limits, validation (never clamping),
  the duration estimate, the operator's plan text, the speed as a percentage of the device's maximum, whether the
  device may run with nobody at it (`unattended`), how the lab PC reaches it (`default_connection`), its probe
  (ready or not), the run itself (record, sign), its own Crow checks and the sentence that says what a run proves,
  the checks on a full episode, and how to make it safe on Ctrl+C (`halt`).
- **What stays the service's, the same for every device.** The order format `roaas-task/1`, the delivery
  `roaas-episode/1`, the signed manifest's common fields (listed in `base.py`), the generic Crow checks (format,
  order, signature, completed run, preview shape, hidden characters), approvals and policies, the job API, prices
  (`base + per_waypoint × waypoints`, times `repetitions` when the formula names them), emails, operator commands.
- **Deployment: one job API per device.** A job API Worker serves one device (`ROBOT_ID`) and one lab agent
  (`cloud/wrangler.jsonc`: "one Worker and one SQLite Durable Object per robot"). A second device gets its own
  Worker, its own seller Worker and card, its own Crow files (template, seller configuration, catalogue, prices), its
  own lab token and signing key, and its own policy in `roaas-ops`. The Worker bundles every device's catalogue and
  prices and serves the ones of its `ROBOT_ID` (`cloud/src/devices.ts`): the CR3A's in `crow/`, another device's in
  `crow/devices/<id>/` (D42).

## Adding a device

1. Answer the device's open questions (for the drone: [`modalai_starling_2/README.md`](modalai_starling_2/README.md)), with the
   safety office and, for a drone, the aviation rules.
2. A fake device for tests and staging (the CR3A has `kits/dobot_kit/fake_dobot.py`; a PX4 drone has PX4's own
   software-in-the-loop simulator, and maps recorded on the ground).
3. The adapter in `provider/roaas/robots/<id>/`, its line in the registry, its tests. `tests/test_devices.py` shows the
   smallest adapter the service accepts (a toy rover).
4. Its documents in `docs/devices/<id>/`, its scripts in `scripts/devices/<id>/`.
5. `roaas offers build --robot <id> ...` writes its Crow files. A staging pair first, then production, as for the CR3A
   (D34).
