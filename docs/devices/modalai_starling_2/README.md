# ModalAI Starling 2: `field_survey`, a flight over a field of the lab

The second device: the lab's **ModalAI Starling 2 PX4 Developer Kit**, a development drone for indoor flight. Its
computer, VOXL 2, runs Linux and the PX4 autopilot; it flies without GPS on visual-inertial odometry (VIO: position
from the tracking camera and the IMU). It has **no depth sensor** (no ToF, no stereo pair). Figures from ModalAI's
pages (2026-12-14): 285 g at take-off (182 g without battery), 230 mm diagonal, more than 35 minutes of flight, 2S
18650 battery, RC over 915 MHz ELRS or 2.4 GHz Ghost, Wi-Fi through a USB adapter.

## What is sold (D44)

The user, 2026-12-15: the buyer buys **a flight and the sensor data of that flight**, as if a large drone were above a
well-defined potato field and someone said "I buy the current state of the whole field". The drone sells one task,
`field_survey`. The ground recording of D42, `sensor_capture`, is no longer sold: its logger, copy, analysis,
signature and delivery are the base the flight is built on.

Code: `provider/roaas/robots/modalai_starling_2/`

| File | What it does |
| --- | --- |
| `adapter.py` | The service's interface: validation, plan, plan text, Crow checks, verification |
| `field.py` | The field, its cells, the camera model, the plan that fills the ordered time, coverage, the pad frame |
| `flight.py` | MAVLink (pymavlink): readiness, OFFBOARD flight, faults |
| `link.py` | SSH: probe, logger, copy back; the MAVLink link |
| `capture.py` | One flight, start to signed episode |
| `survey.py` | The analysis a buyer can redo from the archive |
| `logdata.py` | The logger's files, packing |
| `mosaic.py` | The top-down image of the field |
| `fake.py` | The fake drone, with a simulated PX4 |

Tests: `provider/tests/test_starling.py`, `provider/tests/test_starling_flight.py`. Crow files:
`crow/devices/modalai_starling_2/`.

## The field

A fixed rectangle of the lab's floor, published in the catalogue (`public_limits.json`), kept clear: desks, shelves,
robots and people stay outside it. Not the whole lab: the drone cannot see an obstacle, so it flies only over space the
lab keeps empty. Coordinates are the **pad's**: x ahead of the pad, y to its right, height above the floor, in mm.

| | Value (the user's OK for now, 2026-12-15; to mark on site) |
| --- | --- |
| Field | x 0.5 to 4.5 m, y −1.0 to 1.0 m: 4 × 2 m, 800 cells of 10 cm |
| Flight space | x −0.5 to 5.0 m, y −1.5 to 1.5 m, height up to 2.0 m: the drone lands if it leaves it |
| Take-off pad | A marked square 0.5 m before the field's short side; the drone set down facing the mark |
| Later | Four AprilTags at the field's corners in `tag_locations.conf`, so VOXL corrects its drift on them (a change on the drone: the user's yes) |

The flight takes its frame from PX4's own position and heading on the pad just before arming, so the field stays the
same wherever VIO's origin happens to be. The analysis does the same from the log's first second.

## The order

| Field (`params`) | Meaning | Limits (published) |
| --- | --- | --- |
| `height_cm` | Height of the passes above the floor | 100 to 150 |
| `duration_s` | Seconds in the air, take-off to landing | 40 to 90 |

**The path is the lab's** (deterministic, signed in `plan.json`): parallel passes along the field's long side, take-off
from the pad, the passes, back above the pad, landing. For the ordered height and time, the lab picks the most passes
(at most 4) whose speed, chosen so that the flight lasts the ordered time, stays between 150 and 500 mm/s and lets the
tracking camera (forward and 50° down, fisheye, calibrated) see every cell at least twice by prediction. More time
buys more passes, so more views of each cell. Examples:

| Order | Passes | Speed | Predicted flight | Archive at most |
| --- | --- | --- | --- | --- |
| 100 cm, 40 s | 1 | 345 mm/s | 41 s | 42 MB |
| 125 cm, 60 s | 2 | 314 mm/s | 61 s | 56 MB |
| 150 cm, 90 s | 4 | 385 mm/s | 91 s | 78 MB |

The flight-time model (climb 0.4 m/s, 6 s per turn, landing 0.7 m/s, 10 s fixed) matched PX4's simulator within 1 s.

**Price** (example values, the user's "base + duration", 2026-12-15): `base + per_second × duration_s` = 100 tUSDC +
2 tUSDC per second: 40 s = 180, 60 s = 220, 90 s = 280.

## Approval: automatic, never without the pilot

The user, 2026-12-15: automatic flight, also without ENABLE, with the pilot's transmitter as the CR3A's controller.
So the drone takes every approval mode of the lab PC (on-site, email, automatic: `unattended = True`), with one
condition that no mode skips: **the pilot's RC transmitter connected**. Without it the probe says "not ready": no quote,
no flight. The pilot can take the drone over at any moment; the lab then stops commanding.

The plan text the approver reads says what to check: the pilot holds the transmitter, propellers and guards on, lens
caps off, the field and the flight space clear, the drone on its pad facing the mark.

## A flight, step by step

1. **Probe** (read-only, every 10 s). Over SSH: camera, IMU, VIO and vision-hub services active, no `voxl-logger`
   running, at least 2 GB free in `/data`, battery at least 40 %, VIO OKAY. Over MAVLink, listening only: PX4's
   heartbeat, disarmed, on the ground, a local position, battery at least 40 %, the transmitter connected, PX4's
   pre-arm checks passing.
2. **Approval**, in the lab PC's mode.
3. **Recording:** `voxl-logger` over SSH for longer than the flight can last, and PX4's MAVLink messages on the lab PC
   (`mavlink.jsonl`, with every command the lab sent).
4. **Flight** over MAVLink from the lab PC (`flight.py`): position setpoints streamed at 20 Hz, OFFBOARD, arm, climb
   above the pad, the passes, back above the pad, AUTO.LAND, PX4's own disarm. It changes no PX4 parameter.
5. **Faults** (Ctrl+C, VIO lost, battery below 25 %, the transmitter lost, outside the flight space, a waypoint not
   reached, too long): hold, then land. If the mode leaves OFFBOARD without the lab asking (the pilot took over), the
   lab stops commanding and records until the drone is down and disarmed. If the lab PC disappears, PX4's
   offboard-loss failsafe acts (its parameter to check on site).
6. **Stop the logger, copy back** with `tar` over SSH, **analyse, pack, sign** (`starling-survey/1`). A flight that did
   not complete is recorded, unsigned, and nothing is delivered.

## What the buyer gets

`telemetry.tar.gz`, byte-reproducible:

- `capture/`: the logger's channels (colour camera every 5 s, tracking camera every 2 s, IMU at about 1 kHz, VIO and
  pose at 30 Hz) and the calibration files only (network and modem settings stay in the lab);
- `survey/`: `plan.json`, `flight.json` (the outcome), `mavlink.jsonl`, and **`field.png`, the field now**: a
  top-down image at 5 mm per pixel (800 × 400), made by projecting the tracking frames onto the floor with their poses
  and the camera's calibration. It is not one of Crow's checks; its SHA-256 is signed, and a buyer can remake it.

The signed manifest also carries the coverage grid (how many frames saw each cell), the lab's 16 checks with the
thresholds they used, and the preview: the path flown at 30 Hz in the pad's frame (`t_ms`, `x_mm`, `y_mm`, `h_mm`,
`yaw_mdeg`, `features`, `vio_ok`).

## Crow's checks

The service's eight, plus:

| Check | What the adjudicators verify |
| --- | --- |
| `channels` | Every channel with enough samples for the shortest flight |
| `vio-ok` | VIO OK for at least 900 ‰ of the samples |
| `flight` | The lab's outcome: completed, not taken over, no failsafe, landed, disarmed |
| `landed` | From PX4's own messages: armed for at least 70 % of the shortest flight, landed and disarmed at the end, no failsafe |
| `coverage` | The grid has exactly the field's 800 cells, and every one was seen |
| `preview-bounds` | Every point of the path inside the flight space |

What depends on the order (the height flown within ±0.2 m, the waypoints reached, a flight as long as ordered, the plan
matching the order) the lab checks and signs in `summary.all_ok`. A failed check refunds the buyer: "the whole field"
is a promise the adjudicators verify.

## Tests without the drone

- **PX4's simulator on the Mac** (PX4 v1.14.3 with SIH, the drone runs 1.14; `scripts/devices/modalai_starling_2/`):
  the whole plan flown from the pad frame, Ctrl+C half-way (hold, land, disarm), a take-over from a second MAVLink link.
- **The fake drone** (`fake.py`, used by the tests and the staging deals): a simulated PX4 in virtual time (no waiting),
  a synthetic lab floor rendered into the tracking frames, faults on demand (take-over, VIO lost, transmitter off, wind).
  Its signed surveys pass Crow's own check code, each check catches its fault, and the image rebuilt from its frames
  matches the synthetic floor.

## Talking to the drone

MAVLink over UDP to `voxl-mavlink-server` (port 14550) from the lab PC, which sends its own heartbeat so the drone
knows where to answer; SSH by key for the logger and the files. For now both over Stack4Things; once the flight works,
MAVLink is accepted from the mini PC only (the user, 2026-12-15).

**Lab PC:** the CR3A's mini PC, as a second agent: [`minipc.md`](minipc.md). **Staging:** `roaas-starling-staging` and
`roaas-seller-starling-staging` (`staging/starling/`, `.github/workflows/staging-starling.yml`), tested with
`scripts/staging_e2e.py --robot modalai_starling_2` and the fake drone; see `docs/setup/staging.md`.

## Before the first real flight (on site)

- Mark the field and the pad; check the camera model on the floor tiles.
- PX4's geofence and offboard-loss parameters (a change on the drone: the user's yes).
- MAVLink from the mini PC only.
- The first flight with the user and the pilot at the drone.

The plan of 2026-12-14, `explore_map` (a map of the space, a scan then a planned flight), is superseded: it needed a
depth sensor the drone does not have.
