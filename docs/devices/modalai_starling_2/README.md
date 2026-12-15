# ModalAI Starling 2: plan, starting from the map of a space (not built)

The second device: the lab's **ModalAI Starling 2**, a development drone for indoor flight. Its computer, VOXL 2, runs
Linux and the PX4 autopilot; it flies without GPS on visual-inertial odometry (VIO: position from the tracking
cameras and the IMU), and has a time-of-flight depth sensor (ToF). This note plans its first task, **the map of a
space**, on the service's device interface (`provider/roaas/robots/base.py`, `docs/devices/README.md`).

**Nothing here is built, and no code may command the drone before the questions at the end are answered.** Figures
from ModalAI's pages (2026-12-14): 285 g at take-off (182 g without battery), 230 mm diagonal, more than 35 minutes of
flight, 2S 18650 battery, RC over 915 MHz ELRS or 2.4 GHz Ghost, Wi-Fi through a USB adapter.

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

## The task: `explore_map`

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
