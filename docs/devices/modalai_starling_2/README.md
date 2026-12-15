# ModalAI Starling 2: `sensor_capture` (built), then a flight task (plan)

The second device: the lab's **ModalAI Starling 2 PX4 Developer Kit**, a development drone for indoor flight. Its
computer, VOXL 2, runs Linux and the PX4 autopilot; it flies without GPS on visual-inertial odometry (VIO: position
from the tracking camera and the IMU). It has **no depth sensor** (no ToF, no stereo pair). Figures from ModalAI's
pages (2026-12-14): 285 g at take-off (182 g without battery), 230 mm diagonal, more than 35 minutes of flight, 2S
18650 battery, RC over 915 MHz ELRS or 2.4 GHz Ghost, Wi-Fi through a USB adapter.

## Built: `sensor_capture` (D42)

The first task sold, on the ground: **the motors stay off and nothing talks to PX4**. The drone records its sensors
for the order's time, on its pad or carried by hand, and the lab signs what it recorded. Code:
`provider/roaas/robots/modalai_starling_2/` (adapter, `link.py` SSH, `logdata.py` analysis, `capture.py`, `fake.py`);
tests: `provider/tests/test_starling.py`; Crow files: `crow/devices/modalai_starling_2/`.

**Order** (`params`):

| Field | Meaning | Limits (published) |
| --- | --- | --- |
| `duration_s` | Seconds of recording | 10 to 60 |
| `motion` | `still`: on its pad; `handheld`: the operator carries it slowly round the lab at chest height, propellers off | One of the two |

**Recorded** (`voxl-logger`, flags read from `voxl-logger -h` on the drone): `hires_small_color` (colour, 1024×768
JPEG, 1 fps), `tracking` (greyscale 1280×800 lossless PNG, 0.5 fps: the VIO camera), `imu_apps` (about 1 kHz),
`qvio` (VIO, 30 Hz), `vvhub_body_wrt_local` (pose, 30 Hz). At most about 1 MB/s, so 60 s stay under 80 MB.

**A run, step by step:**

1. **Probe** (every 10 s, read-only, one SSH call of about 3 s): the camera, IMU, VIO and vision-hub services active,
   no `voxl-logger` running, at least 2 GB free in `/data`, battery at least 25 % (`voxl-inspect-battery`), VIO OKAY
   (`voxl-inspect-qvio`; FAILED usually means the lens caps are on).
2. **On-site approval** (`unattended = False`): the plan text asks for propellers off, lens caps off, the room lit and
   nobody in the cameras' view.
3. **Capture:** `voxl-logger -t <duration_s> -d /data/roaas/<order>_<time> ...` over SSH. Ctrl+C in the agent window
   stops it (SIGINT); nothing moves either way.
4. **Copy back** with `tar` over SSH (no rsync or scp needed on a Windows lab PC), into the episode folder.
5. **Analyse and sign** (`starling-capture/1`): per channel the samples, gaps (an interval over about 6 nominal
   periods), dropped data and, for cameras, one image per row; VIO: share of OK samples, median features, path length,
   largest distance from the start. The lab's checks: every channel present, the full duration, enough samples (80 %
   of nominal), counts as the logger reports them, images matching rows, no dropped data, no gap, VIO OK at least
   900 ‰, and the motion: `still` moves less than 150 mm, `handheld` covers at least 2 m. The thresholds used are
   signed too.
6. **Pack** `telemetry.tar.gz` byte-reproducibly: `info.json`, the five channels, and only the calibration files
   (`extrinsics.conf`, `vio_cams.conf`, `voxl-camera-server.conf`, the OpenCV intrinsics). Network and modem settings
   stay in the lab.

**Crow's checks** (the service's eight, plus): `channels` (each channel with enough samples for a 10 s capture),
`vio-ok` (at least 900 ‰), `duration` (9 to 65 s), `preview-bounds` (the VIO path, 30 Hz integer series `t_ms`,
`x_mm`, `y_mm`, `z_mm`, `yaw_mdeg`, `features`, `vio_ok`, inside ±15 m, ±15 m, ±5 m). A buyer with the full telemetry
recomputes the stats, the summary and the preview from the archive and finds them equal to the signed ones.

**Price:** `base + per_second × duration_s` = 50 tUSDC + 2 per second (30 s = 110, 60 s = 170).

**Proven so far (2026-12-15):** the probe and the logger's flags on the real drone (read-only); the analysis on
the real `log0001` (90 s by hand: all channels, no gap, VIO OK throughout, 23 m path); with the fake drone: signed
captures, their deliveries against Crow's own check code, a full job through the Worker with
`ROBOT_ID=modalai_starling_2` (price by the second, the archive served in chunks), and a full deal on Crow's simulator
(`scripts/crow_sim_rehearsal.py ... --robot modalai_starling_2`), Released. **Not yet:** a capture on the real drone
from the agent, the drone's lab PC and its signing key, its job API and seller Worker (staging first), prices.

**Lab PC:** the CR3A's mini PC, as a second agent: [`minipc.md`](minipc.md) (SSH key on the drone, the probe from the
mini PC, the drone agent's token and shortcuts). **Staging:** `roaas-starling-staging` and
`roaas-seller-starling-staging` (`staging/starling/`, `.github/workflows/staging-starling.yml`), tested with
`scripts/staging_e2e.py --robot modalai_starling_2` and the fake drone; see `docs/setup/staging.md`.

## Later: a flight task (plan, not built)

The rest of this note is the plan of the first flight task, written on 2026-12-14 before the drone's sensors were
read; it assumed a ToF sensor the drone does not have. It stays the plan for a flight on the same base.

**The lab's drone as it is (read on 2026-12-14, `voxl-version`):** VOXL 2 (M0054), system image 1.8.06 on Ubuntu
18.04, VOXL SDK (`voxl-suite`) 1.6.0, **PX4 1.14**, camera configuration C20 (to identify). Installed and useful here:
two VIO servers (`voxl-open-vins-server`, `voxl-qvio-server`), a small ToF depth sensor (`qrb5165-mini-tof-server`),
depth from stereo (`qrb5165-dfs-server`), a rangefinder, optical flow, `voxl-vision-hub` (obstacle avoidance,
offboard), `voxl-tag-detector` (AprilTag), `voxl-logger`, ROS 2 Foxy with `voxl-mpa-to-ros2`, `voxl-mavlink-server`,
`voxl-portal`, `voxl-remote-id`, ELRS. **Not installed: `voxl-mapper`**, ModalAI's 3D mapping: so the map is ours
(below). Ubuntu 18.04 no longer gets standard security updates: one more reason for a network of its own.

**Cameras, read the same day (`voxl-camera-server.conf`, `voxl-camera-server -l`, and a look at the drone):** only
`hires` (IMX412, colour) and `tracking` (AR0144, the one camera VIO uses). The lab's drone is the **Starling 2 PX4
Developer Kit**, which has **no ToF and no stereo pair**, so the drone has no depth sensor: the depth
steps below (the scan's depth, obstacle avoidance as a safety net) need either a ToF module or a map made from the
colour camera's photos and the VIO poses (photogrammetry, slower and done after the flight). Until then a flight may
only go through a space the lab has checked empty. To decide (question 7).

## Rules that do not change

- **A pilot at every flight.** The adapter says `unattended = False`: approval on-site only, never by email or
  automatic (D41). The pilot holds the RC transmitter, which overrides the lab PC at any moment.
- **Indoors, in a closed space** (a room or a net cage) whose size the lab publishes as limits. Outdoors is not
  planned: the drone weighs more than 250 g, so it would need D-Flight registration, the pilot's certificate and
  insurance.
- **The service stays the same:** orders (`roaas-task/1`), Crow deals and the request inbox, the signed manifest and
  delivery, prices, emails, operator commands. The drone gets its own job API, seller Worker, card, Crow files, lab
  token and signing key (one job API per device).

## The flight task: `explore_map`

The buyer orders the map of the lab's flight space, made by the drone during one flight. The path is not in the order:
the drone's sensors decide it, in two phases, and the pilot approves the second one.

**Order** (`params`, all integers so they can travel in Crow's terms):

| Field | Meaning | Limits (published) |
| --- | --- | --- |
| `box_cm` | `[[x_min, x_max], [y_min, y_max], [z_min, z_max]]`, the volume to map, from the take-off pad | Inside the flight space, minus a margin from the walls and the net |
| `voxel_cm` | The map's resolution | e.g. 5 to 20 |
| `speed_percent` | Speed as a percentage of the lab's maximum for this space | e.g. at most 50 |
| `max_flight_s` | The longest flight the buyer accepts | At most what one battery allows, with a reserve |

**The flight, step by step:**

1. **Checks before anything** (the adapter's `probe`, ready only if all hold): MAVLink link up, disarmed and landed,
   VIO healthy, battery above its threshold, ToF and cameras streaming, PX4's geofence set to the published space, RC
   link present (the pilot is there), no pre-arm failure.
2. **Phase A, the scan, fixed and known in advance.** The operator's plan text shows it; the pilot approves it like
   today's ENABLE: take off on the pad, climb to the middle of `box_cm`'s height, turn slowly through 360° in place,
   land. The drone records its depth (ToF, stereo) and its VIO pose.
3. **The map, ours.** On the lab PC, a voxel occupancy grid built from the recorded depth and poses (Python,
   deterministic). Because it is rebuilt from data that travels in the delivery, a buyer can rebuild it and compare.
4. **The plan.** On the lab PC, from phase A's map: a coverage path through the free part of `box_cm` that keeps a
   margin from every obstacle seen, ends on the pad, and fits in `max_flight_s` with the battery's reserve. The
   planner is ours (Python, deterministic, tested on recorded maps), so the same map always gives the same plan, and
   the plan travels in the delivery. If no safe plan exists, the job fails here, before phase B, with the reason.
5. **Phase B, the pilot's approval.** The agent's window shows the plan (its points, length, duration, the closest
   distance to an obstacle); the pilot types `ENABLE <code>` or declines. Nothing flies without it.
6. **Phase B, the flight.** The drone follows the plan's points; VOXL's obstacle avoidance and PX4's geofence stay on as
   safety nets, and the pilot keeps the transmitter. Landing on the pad, then
   disarm.
7. **Recording and signing.** The lab PC records the MAVLink stream (position, attitude, speed, battery, status); on
   the drone `voxl-logger` records depth and pose during both phases. After landing the lab PC fetches those logs and
   the PX4 flight log, and builds the final map from them (see "Talking to the drone"). The
   manifest, signed by the lab's key, holds the order, both maps' SHA-256, the plan, the flight's summary and a
   preview of the path.

**Ctrl+C** (`halt`): Hold, then Land. Never the motors off in the air.

## What the buyer gets, and what Crow checks

**Delivery** (`roaas-episode/1`, under Crow's 1,000,000 bytes): the signed manifest with the plan, the summary and an
integer preview (`t_ms`, `x_mm`, `y_mm`, `z_mm`, speeds in mm/s, `yaw_mdeg`). The final map (a voxel grid), phase A's
map, the full telemetry and the PX4 flight log go in the encrypted full telemetry (up to 200 MB in today's terms),
their hashes in the manifest.

**The drone's own Crow checks** (`crow_checks`, deterministic, on the signed manifest; the service adds its 8):

| Check | What it requires |
| --- | --- |
| `inside-space` | Every preview point inside the published space (fixed bounds in the terms) |
| `plan-followed` | Every plan point reached within a fixed distance, e.g. 200 mm |
| `landed` | Landed on the pad and disarmed at the end; no failsafe triggered |
| `coverage` | The map covers at least a fixed share of the free volume, e.g. 800 ‰ |
| `map` | The map's hash, size and voxel count present and plausible |

**A limit of Crow's checks:** a threshold in the terms can only be fixed when the offer is written (by task, in the
catalogue), or come from the order's own text, its nonce and hash. So `box_cm` and `max_flight_s` are checked by the
lab and reported in `summary.all_ok`. Bounds that do not depend on the order (the published space, the 200 mm, the
800 ‰) are checked by Crow's adjudicators directly.

## Talking to the drone

The lab PC talks to the drone in two ways, both on a Wi-Fi network that only the lab PC and the drone use:

- **MAVLink over UDP** (`voxl-mavlink-server`, port 14550), from the agent (pymavlink or MAVSDK): status, checks,
  take-off, points, landing, the telemetry recorded at a fixed rate.
- **SSH, with a key**, from the agent: starting and stopping VOXL's services (`systemctl`), reading the VIO and ToF
  status, fetching the PX4 flight log and the map files after landing (`scp`). Never to arm or move the drone: that
  goes only through MAVLink, after the pilot's ENABLE.
- **The pilot's view:** `voxl-portal` (VOXL's web page) in a browser on the lab PC, for the cameras and the map live.

Setup on the drone: SSH by key only, the default password changed, the drone in station mode on the lab's dedicated
network or with the lab PC on the drone's own access point. The CR3A's mini PC uses its Wi-Fi for the internet, so a
second Wi-Fi adapter or another PC is needed (question 4).

## Tests before the real drone

- PX4's simulator (SITL) on the Mac for the MAVLink side: take-off, points, landing, Hold and Land, the recorder,
  the checks. ModalAI also offers simulation on the hardware (HITL, SIH): to read before choosing.
- The planner on recorded maps: maps saved from the drone in the lab (on the ground, motors off), plus made-up maps
  with obstacles and dead ends.
- A staging pair for the drone, as the CR3A's (D34), with the simulator.
- The first real flight with the pilot, phase A only; then phase B.

## Questions to answer first

1. **The space:** a room or a net cage, its size, what is inside it, and where the take-off pad goes.
2. **The pilot**, for every flight, and whether the safety office's approval of 2026-12-03 (for the arm) extends to
   the drone.
3. **The drone as it is:** VOXL SDK version, camera set (C26 or C27), RC transmitter, prop guards, how many batteries
   and the charger.
4. **The lab PC:** the same mini PC (it needs a second Wi-Fi adapter for the drone) or another PC.
5. **What makes the map worth buying:** the space as it is, or a space the buyer may ask to arrange (boxes, obstacles
   from a published list), and whether raw sensor data (camera, ToF, IMU) is sold with the map.
6. **The map's format** for buyers (a voxel grid, a point cloud, both), and the depth sensor to build it from (the
   small ToF, depth from stereo, or both), decided after recording a scan on the ground.
7. **Depth:** add ModalAI's ToF module (a map in the flight, obstacle avoidance on), or make the map from the colour
   camera's photos after the flight (no new hardware, no obstacle avoidance: an empty, checked space only).
