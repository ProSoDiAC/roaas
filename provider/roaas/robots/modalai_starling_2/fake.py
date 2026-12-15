"""A fake Starling 2 for tests and staging: the same calls as SshDrone and flight.Link, answered on this machine.

`FakePX4` stands in for PX4 behind MAVLink: a small kinematic quadcopter in virtual time (it moves towards the lab's
setpoints in OFFBOARD, holds in AUTO.LOITER, comes down in AUTO.LAND and disarms itself on the ground), so a whole
field_survey "flies" in well under a second, the same way every time. `FakeDrone` then writes the voxl-logger folder
of that flight in the drone's own format (info.json, data.csv per channel, the calibration files), with tracking
frames drawn through the camera model over a made-up tiled floor (mosaic.lab_floor) when numpy and Pillow are
installed, and placeholder images otherwise. Nothing real is read or moved.

Options (`--connection NAME=VALUE` on `roaas agent`/`roaas run`, or keyword arguments in tests):
  fake_root            where the "drone's" /data/roaas lives (default: a temporary folder)
  fake_battery         battery percent (default 80)
  fake_vio             VIO state at probe time (default OKAY)
  fake_vio_ok_permille share of VIO OK samples in the log (default 1000)
  fake_rc              1: the pilot's transmitter is connected (default), 0: it is not
  fake_takeover_s      seconds after arming at which "the pilot" switches to POSCTL, then lands (default: never)
  fake_vio_lost_s      seconds after arming at which the position stops updating (default: never)
  fake_wind_mm         a steady push sideways, mm off the setpoint (default 0)
  fake_pad             "x,y,yaw_deg": where the pad is in the fake's local frame (default 320,-150,17)
"""
from __future__ import annotations

import json
import math
import random
import tempfile
import threading
from pathlib import Path
from typing import List, Optional

from . import field as F
from . import logdata, mosaic
from .flight import ARMED_FLAG, HOLD, LAND, LANDED_ON_GROUND, OFFBOARD, PREARM_OK, SENSOR_RC, State, mode_of
from .link import SERVICES, DroneState

JPEG = bytes.fromhex("ffd8ffe000104a46494600010100000100010000ffd9")
PNG = bytes.fromhex("89504e470d0a1a0a")
RATES_HZ = {"hires_small_color": 30, "tracking": 30, "imu_apps": 1024, "qvio": 30, "vvhub_body_wrt_local": 30}
CAM_HEADER = "i,timestamp(ns),gain,exposure(ns),format,height,width,frame_id,reserved"
IMU_HEADER = "i,timestamp(ns),batch_id,AX(m/s2),AY(m/s2),AZ(m/s2),GX(rad/s),GY(rad/s),GZ(rad/s),T(C)"
VIO_HEADER = ("i,timestamp(ns),T_imu_wrt_vio_x(m),T_imu_wrt_vio_y(m),T_imu_wrt_vio_z(m),roll(rad),pitch(rad),yaw(rad),"
              "vel_imu_wrt_vio_x(m/s),vel_imu_wrt_vio_y(m/s),vel_imu_wrt_vio_z(m/s),angular_vel_x(rad/s),"
              "angular_vel_y(rad/s),angular_vel_z(rad/s),gravity_vector_x(m/s2),gravity_vector_y(m/s2),"
              "gravity_vector_z(m/s2),T_cam_wrt_imu_x(m),T_cam_wrt_imu_y(m),T_cam_wrt_imu_z(m),imu_to_cam_roll_x(rad),"
              "imu_to_cam_pitch_y(rad),imu_to_cam_yaw_z(rad),features,quality,state,error_code")
POSE_HEADER = ("i,timestamp(ns),T_ch_wrt_par_x(m),T_ch_wrt_par_y(m),T_ch_wrt_par_z(m),roll(rad),pitch(rad),yaw(rad),"
               "vel_ch_wrt_par_x(m/s),vel_ch_wrt_par_y(m/s),vel_ch_wrt_par_z(m/s),angular_vel_x(rad/s),"
               "angular_vel_y(rad/s),angular_vel_z(rad/s)")
T0_NS = 588_662_582_358                     # the drone's monotonic clock when the fake logger starts
STEP_S = 0.01
POSCTL = (3, 0)
# The drone's own calibration files (format and values as read on the lab's drone, 2026-12-15).
EXTRINSICS = """/**
 * The rotation is stored in the file as a Tait-Bryan rotation sequence in intrinsic XYZ order in units of degrees.
 **/
{
\t"name":\t"fake_starling",
\t"extrinsics": [{
\t\t\t"parent": "imu_apps",
\t\t\t"child":  "tracking",
\t\t\t"T_child_wrt_parent": [0.0229, 0.006, 0.023],
\t\t\t"RPY_parent_to_child":    [0, 40, 90]
\t\t}, {
\t\t\t"parent": "body",
\t\t\t"child":  "imu_apps",
\t\t\t"T_child_wrt_parent": [0.0407, -0.006, -0.0188],
\t\t\t"RPY_parent_to_child":    [0, 0, 0]
\t\t}, {
\t\t\t"parent": "body",
\t\t\t"child":  "ground",
\t\t\t"T_child_wrt_parent": [0, 0, 0.0309],
\t\t\t"RPY_parent_to_child":    [0, 0, 0]
\t\t}]
}
"""
INTRINSICS = """%YAML:1.0
---
M: !!opencv-matrix
   rows: 3
   cols: 3
   dt: d
   data: [ 5.4481206089398120e+02, 0., 6.6471312456535179e+02, 0.,
       5.4507335039582347e+02, 3.9266412852780860e+02, 0., 0., 1. ]
D: !!opencv-matrix
   rows: 4
   cols: 1
   dt: d
   data: [ -4.4427369563753330e-02, 5.4997787163051585e-02,
       -4.1851121753051009e-02, 9.3308351015763593e-03 ]
reprojection_error: 3.2540683872010268e-01
width: 1280
height: 800
distortion_model: fisheye
calibration_time: "2023-03-02 13:06:16"
"""


class _NoThread:
    def is_alive(self) -> bool:
        return True

    def start(self) -> None:
        pass


class FakePX4:
    """flight.Link's interface over a simulated quadcopter. Time is virtual: `sleep` moves the simulation."""

    def __init__(self, *, pad=(320.0, -150.0, 17.0), battery=80, rc=True, takeover_s=None, vio_lost_s=None,
                 wind_mm=0.0, record_to=None, say=print):
        self.t = 1000.0
        self.say = say
        self.record = record_to
        self.lock = threading.Lock()
        self.streaming = threading.Event()
        self.writer = _NoThread()
        self.target: Optional[tuple] = None
        px, py, pyaw = pad
        self.x, self.y, self.z, self.yaw = float(px), float(py), 0.0, math.radians(pyaw)
        self.ground = 0.0
        self.armed, self.mode, self.landed = False, HOLD, LANDED_ON_GROUND
        self.battery, self.rc = int(battery), bool(rc)
        self.takeover_s, self.vio_lost_s, self.wind = takeover_s, vio_lost_s, float(wind_mm)
        self.armed_at: Optional[float] = None
        self.on_ground_since: Optional[float] = self.t
        self.hold_at: Optional[tuple] = None
        self.position_s = self.t
        self.samples: List[tuple] = []          # (t, x, y, z, roll, pitch, yaw) at 30 Hz
        self._next_sample = self.t
        self._next_msg = {"HEARTBEAT": self.t, "LOCAL_POSITION_NED": self.t, "EXTENDED_SYS_STATE": self.t,
                          "SYS_STATUS": self.t}
        self.texts: List[tuple] = []

    # -- flight.Link's interface -----------------------------------------------------------------------------
    def clock(self) -> float:
        return self.t

    def open(self, timeout_s: float = 10.0, set_rates: bool = True) -> None:
        self._msgs(force=True)

    def close(self) -> None:
        self.streaming.clear()

    def set_mode(self, m) -> None:
        self._sent(176, m)
        if m == OFFBOARD and not self.streaming.is_set():
            return                                    # PX4 refuses OFFBOARD without setpoints
        self._set_mode(m)

    def arm(self) -> None:
        self._sent(400, 1)
        if self.mode == OFFBOARD and self.landed == LANDED_ON_GROUND and self._prearm():
            self.armed, self.armed_at = True, self.t

    def disarm(self) -> None:
        self._sent(400, 0)
        if self.landed == LANDED_ON_GROUND:
            self.armed = False

    def snapshot(self) -> State:
        with self.lock:
            return State(heartbeat_s=self.t, armed=self.armed, mode=self.mode, system_status=4 if self.armed else 3,
                         landed_state=self.landed, position_s=self.position_s, x=self.x, y=self.y, z=self.z,
                         yaw=self.yaw, battery_percent=self.battery, voltage_mv=7600, rc_present=True,
                         rc_ok=self.rc, prearm_ok=self._prearm(), texts=list(self.texts))

    def sleep(self, seconds: float) -> None:
        end = self.t + max(0.0, seconds)
        while self.t < end - 1e-9:
            self._step(min(STEP_S, end - self.t))

    # -- the simulation ----------------------------------------------------------------------------------------
    def _prearm(self) -> bool:
        return self.battery >= 20

    def _set_mode(self, m) -> None:
        if m == HOLD:
            self.hold_at = (self.x, self.y, self.z, self.yaw)
        self.mode = m

    def _sent(self, cmd, *params) -> None:
        if self.record is not None:
            self.record.write(json.dumps({"t_lab_ms": int(self.t * 1000), "sent": "COMMAND_LONG", "command": cmd,
                                          "params": [list(p) if isinstance(p, tuple) else p for p in params]},
                                         sort_keys=True, separators=(",", ":")) + "\n")

    def _step(self, dt: float) -> None:
        with self.lock:
            self.t += dt
            since = self.t - self.armed_at if self.armed_at is not None else None
            if self.takeover_s is not None and since is not None and since >= self.takeover_s and self.mode != POSCTL \
                    and self.mode != LAND:
                self._set_mode(POSCTL)                # the pilot's switch on the transmitter
                self._pilot_lands_at = self.t + 3.0
            if self.mode == POSCTL and getattr(self, "_pilot_lands_at", 1e18) <= self.t:
                self._set_mode(LAND)
            target = None
            if self.armed and self.mode == OFFBOARD and self.streaming.is_set() and self.target is not None:
                target = self.target
            elif self.armed and self.mode in (HOLD, POSCTL):
                target = self.hold_at or (self.x, self.y, self.z, self.yaw)
                if self.hold_at is None:
                    self.hold_at = target
            if self.armed and self.mode == LAND:
                self.z = min(self.ground, self.z + 700 * dt)
            elif target is not None:
                tx, ty, tz, tyaw = target
                ty += self.wind
                vx, vy, vz = (tx - self.x) / 0.35, (ty - self.y) / 0.35, (tz - self.z) / 0.35
                sp = math.hypot(vx, vy)
                if sp > 1200:
                    vx, vy = vx * 1200 / sp, vy * 1200 / sp
                vz = max(-800.0, min(800.0, vz))
                self.x += vx * dt
                self.y += vy * dt
                self.z = min(self.ground, self.z + vz * dt)
                dyaw = math.atan2(math.sin(tyaw - self.yaw), math.cos(tyaw - self.yaw))
                self.yaw += max(-math.radians(120) * dt, min(math.radians(120) * dt, dyaw))
            on_ground = self.z >= self.ground - 20
            self.landed = LANDED_ON_GROUND if on_ground else 2
            if on_ground:
                self.on_ground_since = self.on_ground_since or self.t
                if self.armed and self.mode == LAND and self.t - self.on_ground_since >= 2.0:
                    self.armed = False                # PX4's own disarm, 2 s after landing (COM_DISARM_LAND)
            else:
                self.on_ground_since = None
            lost = self.vio_lost_s is not None and since is not None and since >= self.vio_lost_s
            if not lost:
                self.position_s = self.t
            if self.t >= self._next_sample:
                self._next_sample += 1 / 30
                self.samples.append((self.t, self.x, self.y, self.z, 0.0, 0.0, self.yaw))
        self._msgs()

    def _msgs(self, force: bool = False) -> None:
        if self.record is None:
            return
        rates = {"HEARTBEAT": 2, "LOCAL_POSITION_NED": 10, "EXTENDED_SYS_STATE": 5, "SYS_STATUS": 2}
        for name, hz in rates.items():
            if not force and self.t < self._next_msg[name]:
                continue
            self._next_msg[name] = self.t + 1 / hz
            if name == "HEARTBEAT":
                d = {"type": 2, "autopilot": 12, "base_mode": 1 | (ARMED_FLAG if self.armed else 0),
                     "custom_mode": (self.mode[0] << 16) | (self.mode[1] << 24), "system_status": 4 if self.armed else 3,
                     "mavlink_version": 3}
            elif name == "LOCAL_POSITION_NED":
                d = {"time_boot_ms": int(self.t * 1000), "x": round(self.x / 1000, 4), "y": round(self.y / 1000, 4),
                     "z": round(self.z / 1000, 4), "vx": 0.0, "vy": 0.0, "vz": 0.0}
            elif name == "EXTENDED_SYS_STATE":
                d = {"vtol_state": 0, "landed_state": self.landed}
            else:
                health = SENSOR_RC * int(self.rc) | PREARM_OK * int(self._prearm())
                d = {"onboard_control_sensors_present": SENSOR_RC | PREARM_OK,
                     "onboard_control_sensors_health": health, "battery_remaining": self.battery,
                     "voltage_battery": 7600}
            self.record.write(json.dumps({"t_lab_ms": int(self.t * 1000), "msg": name, **d}, sort_keys=True,
                                         separators=(",", ":")) + "\n")


class FakeDrone:
    def __init__(self, host: str = "127.0.0.1", fake_root: str = "", fake_battery: int = 80, fake_vio: str = "OKAY",
                 fake_vio_ok_permille: int = 1000, fake_rc: int = 1, fake_takeover_s=None, fake_vio_lost_s=None,
                 fake_wind_mm: float = 0.0, fake_pad: str = "320,-150,17", **_):
        self.host = host
        self.simulator = True
        self._root = Path(fake_root) if fake_root else None
        self.battery, self.vio = int(fake_battery), str(fake_vio)
        self.vio_ok_permille = int(fake_vio_ok_permille)
        self.rc = str(fake_rc) not in ("0", "false", "False")
        self.takeover_s = None if fake_takeover_s in (None, "") else float(fake_takeover_s)
        self.vio_lost_s = None if fake_vio_lost_s in (None, "") else float(fake_vio_lost_s)
        self.wind = float(fake_wind_mm)
        self.pad = tuple(float(v) for v in str(fake_pad).split(","))
        self.logger_running = False
        self._px4: Optional[FakePX4] = None
        self._logging = None                       # (remote_dir, t_start, seconds)

    @property
    def root(self) -> Path:
        if self._root is None:                  # made on the first flight only: the probe runs every 10 s
            self._root = Path(tempfile.mkdtemp(prefix="fake-starling-"))
        return self._root

    def _local(self, remote_dir: str) -> Path:
        return self.root / remote_dir.strip("/").replace("/", "_")

    def probe(self) -> DroneState:
        return DroneState(services={s: "active" for s in SERVICES}, logger_running=self.logger_running,
                          free_kb=60_000_000, battery_v=7.6, battery_percent=self.battery, vio_state=self.vio,
                          vio_features=18)

    def _new_px4(self, record_to=None) -> FakePX4:
        return FakePX4(pad=self.pad, battery=self.battery, rc=self.rc, takeover_s=self.takeover_s,
                       vio_lost_s=self.vio_lost_s, wind_mm=self.wind, record_to=record_to)

    def px4_state(self):
        px4 = self._new_px4()
        return px4.snapshot(), px4.clock()

    def mavlink(self, record_to=None) -> FakePX4:
        self._px4 = self._new_px4(record_to)
        return self._px4

    def start_logger(self, seconds: int, remote_dir: str) -> None:
        self.logger_running = True
        self._logging = (remote_dir, self._px4.clock() if self._px4 else 0.0, int(seconds))

    def finish_logger(self) -> None:
        if not self._logging:
            return
        remote_dir, t_start, _ = self._logging
        self._logging = None
        self.logger_running = False
        samples = [s for s in (self._px4.samples if self._px4 else []) if s[0] >= t_start]
        write_log(self._local(remote_dir) / "log0000", samples, t_start, self.vio_ok_permille, seed=remote_dir)

    def stop_logger(self) -> None:
        self.logger_running = False

    def fetch(self, remote_dir: str, local_dir: Path) -> Path:
        import shutil
        dest = Path(local_dir) / remote_dir.rstrip("/").rsplit("/", 1)[-1]
        shutil.copytree(self._local(remote_dir), dest)
        return logdata.find_log(dest)


def _interp(samples, t):
    """The sample at virtual time t (the last at or before it)."""
    lo, hi = 0, len(samples) - 1
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if samples[mid][0] <= t:
            lo = mid
        else:
            hi = mid - 1
    return samples[lo]


def write_log(log: Path, samples, t_start: float, vio_ok_permille: int = 1000, seed: str = "") -> Path:
    """A voxl-logger folder of the fake flight: poses and VIO from the simulation's samples, IMU noise, frames."""
    rnd = random.Random(seed)
    log.mkdir(parents=True)
    if not samples:
        samples = [(t_start, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)]
    duration_s = samples[-1][0] - t_start
    can_draw = mosaic.available()
    if can_draw:
        cam = F.starling2_tracking()
        rays = mosaic.ray_table(cam)
        floor = mosaic.lab_floor()
        pad = F.PadFrame.mean_of([F.Pose(0, s[1], s[2], s[3], s[4], s[5], s[6]) for s in samples
                                  if s[0] - samples[0][0] <= 1.0])
    channels = []
    for i, ch in enumerate(logdata.CHANNELS):
        pipe, hz = ch["pipe"], RATES_HZ[ch["pipe"]]
        period_ns = int(1e9 / hz) * (ch["skip"] + 1)
        n = int(duration_s * 1e9 // period_ns) + 1
        d = log / "run" / "mpa" / pipe
        d.mkdir(parents=True)
        times = [T0_NS + k * period_ns + (rnd.randint(0, period_ns // 50) if ch["kind"] in ("cam", "imu") else 0)
                 for k in range(n)]
        rows = []
        for k, t in enumerate(times):
            tv = t_start + (t - T0_NS) / 1e9
            _, x, y, z, roll, pitch, yaw = _interp(samples, tv)
            if ch["kind"] == "cam":
                rows.append(f"{k},{t},{rnd.randint(500, 2000)},12000000,{1 if ch['image'] == '.jpg' else 0},"
                            f"{768 if ch['image'] == '.jpg' else 800},{1024 if ch['image'] == '.jpg' else 1280},{k},0")
                if ch["image"] == ".png" and can_draw:
                    q = pad.pose(F.Pose(0, x, y, z, roll, pitch, yaw))
                    body = (d / f"{k:05d}.png")
                    body.write_bytes(mosaic.render(cam, rays, q, F.GROUND_MM, floor))
                else:
                    (d / f"{k:05d}{ch['image']}").write_bytes((JPEG if ch["image"] == ".jpg" else PNG) + rnd.randbytes(64))
            elif ch["kind"] == "imu":
                rows.append(f"{k},{t},1,{rnd.gauss(0.15, 0.02):.6f},{rnd.gauss(0.23, 0.02):.6f},"
                            f"{rnd.gauss(-9.99, 0.02):.6f},{rnd.gauss(0, 0.003):.5f},{rnd.gauss(0, 0.003):.5f},"
                            f"{rnd.gauss(0, 0.003):.5f},34.1")
            elif ch["kind"] == "vio":
                state = 2 if k * 1000 < n * vio_ok_permille else 1
                rows.append(f"{k},{t},{x / 1000:.4f},{y / 1000:.4f},{z / 1000:.4f},{roll:.4f},{pitch:.4f},{yaw:.4f},"
                            f"0.0,0.0,0.0,0.0,0.0,0.0,-0.1,-0.2,9.8,0.023,0.006,0.023,0.0,0.698,1.571,"
                            f"{rnd.randint(12, 25)},{rnd.randint(30, 90)},{state},0")
                if k == n // 3:                 # the real drone repeats a timestamp now and then (2026-12-15)
                    rows.append(rows[-1])
            else:
                rows.append(f"{k},{t},{x / 1000:.3f},{y / 1000:.3f},{z / 1000:.3f},{roll:.3f},{pitch:.3f},{yaw:.3f},"
                            "0.0,0.0,0.0,0.0,0.0,0.0,")
        header = {"cam": CAM_HEADER, "imu": IMU_HEADER, "vio": VIO_HEADER, "pose": POSE_HEADER}[ch["kind"]]
        rows = [f"{k}," + r.split(",", 1)[1] for k, r in enumerate(rows)]
        (d / "data.csv").write_text(header + "\n" + "".join(r + "\n" for r in rows))
        channels.append({"channel": i, "n_samples": len(rows), "n_to_skip": ch["skip"], "dropped_data": False,
                         "type_string": ch["kind"], "pipe_path": f"/run/mpa/{pipe}/"})
    (log / "etc" / "modalai").mkdir(parents=True)
    (log / "data" / "modalai").mkdir(parents=True)
    (log / "etc" / "modalai" / "extrinsics.conf").write_text(EXTRINSICS)
    (log / "data" / "modalai" / "opencv_tracking_intrinsics.yml").write_text(INTRINSICS)
    (log / "etc" / "modalai" / "voxl-modem.conf").write_text('{"secret": "never travels"}\n')
    (log / "info.json").write_text(json.dumps({
        "log_format_version": 1, "note": "roaas", "n_channels": len(channels), "start_time_monotonic_ns": T0_NS,
        "start_time_date": "2026-12-15 12:00:00", "duration_s": round(duration_s + 0.05, 3),
        "channels": channels}, indent="\t"))
    return log
