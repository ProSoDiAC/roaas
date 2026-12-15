"""A fake Starling 2 for tests and staging: the same calls as SshDrone, answered on this machine.

It writes a voxl-logger folder in the drone's own format (info.json, data.csv per channel, one image per camera
row) with made-up values: a still drone, or a walk round a 2 m circle when the order says `handheld`. Images are
tiny placeholders with the right file signatures. Nothing real is read or moved.

Options (`--connection NAME=VALUE` on `roaas agent`/`roaas run`, or keyword arguments in tests):
  fake_root           where the "drone's" /data/roaas lives (default: a temporary folder)
  fake_battery        battery percent (default 80)
  fake_vio            VIO state at probe time (default OKAY)
  fake_vio_ok_permille  share of VIO OK samples in the log (default 1000)
  fake_sleep_s        how long a capture really waits (default 1; the timestamps always span the ordered time)
"""
from __future__ import annotations

import json
import math
import random
import tempfile
import threading
import time
from pathlib import Path

from . import logdata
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


class FakeDrone:
    def __init__(self, host: str = "127.0.0.1", fake_root: str = "", fake_battery: int = 80, fake_vio: str = "OKAY",
                 fake_vio_ok_permille: int = 1000, fake_sleep_s: float = 1.0, **_):
        self.host = host
        self.simulator = True
        self._root = Path(fake_root) if fake_root else None
        self.battery, self.vio = int(fake_battery), str(fake_vio)
        self.vio_ok_permille, self.sleep_s = int(fake_vio_ok_permille), float(fake_sleep_s)
        self.logger_running = False
        self._stop = threading.Event()

    @property
    def root(self) -> Path:
        if self._root is None:                  # made on the first capture only: the probe runs every 10 s
            self._root = Path(tempfile.mkdtemp(prefix="fake-starling-"))
        return self._root

    def _local(self, remote_dir: str) -> Path:
        return self.root / remote_dir.strip("/").replace("/", "_")

    def probe(self) -> DroneState:
        return DroneState(services={s: "active" for s in SERVICES}, logger_running=self.logger_running,
                          free_kb=60_000_000, battery_v=7.6, battery_percent=self.battery, vio_state=self.vio,
                          vio_features=18)

    def capture(self, duration_s: int, remote_dir: str, abort: threading.Event, motion: str = "still") -> None:
        self.logger_running, self._stop = True, threading.Event()
        try:
            end = time.time() + min(self.sleep_s, duration_s)
            while time.time() < end:
                if abort.is_set() or self._stop.is_set():
                    raise RuntimeError("stopped by the operator (Ctrl+C in the agent window)")
                time.sleep(0.05)
            write_log(self._local(remote_dir) / "log0000", duration_s, motion, self.vio_ok_permille,
                      seed=remote_dir)
        finally:
            self.logger_running = False

    def stop_logger(self) -> None:
        self._stop.set()

    def fetch(self, remote_dir: str, local_dir: Path) -> Path:
        import shutil
        dest = Path(local_dir) / remote_dir.rstrip("/").rsplit("/", 1)[-1]
        shutil.copytree(self._local(remote_dir), dest)
        return logdata.find_log(dest)


def write_log(log: Path, duration_s: int, motion: str, vio_ok_permille: int = 1000, seed: str = "") -> Path:
    rnd = random.Random(seed)
    log.mkdir(parents=True)
    t0 = 588_662_582_358
    channels = []
    for i, ch in enumerate(logdata.CHANNELS):
        pipe, hz = ch["pipe"], RATES_HZ[ch["pipe"]]
        period_ns = int(1e9 / hz) * (ch["skip"] + 1)
        n = int(duration_s * 1e9 // period_ns)
        d = log / "run" / "mpa" / pipe
        d.mkdir(parents=True)
        times = [t0 + 40_000_000 + k * period_ns + rnd.randint(0, period_ns // 50) for k in range(n)]
        rows = []
        for k, t in enumerate(times):
            if ch["kind"] == "cam":
                rows.append(f"{k},{t},{rnd.randint(500, 2000)},33000000,{1 if ch['image'] == '.jpg' else 0},"
                            f"{768 if ch['image'] == '.jpg' else 800},{1024 if ch['image'] == '.jpg' else 1280},{k},0")
                (d / f"{k:05d}{ch['image']}").write_bytes((JPEG if ch["image"] == ".jpg" else PNG) + rnd.randbytes(64))
            elif ch["kind"] == "imu":
                rows.append(f"{k},{t},1,{rnd.gauss(0.15, 0.02):.6f},{rnd.gauss(0.23, 0.02):.6f},"
                            f"{rnd.gauss(-9.99, 0.02):.6f},{rnd.gauss(0, 0.003):.5f},{rnd.gauss(0, 0.003):.5f},"
                            f"{rnd.gauss(0, 0.003):.5f},34.1")
            else:
                s = (t - t0) / 1e9
                if motion == "handheld":
                    a = 2 * math.pi * s / max(duration_s, 1)
                    x, y, z, yaw = 1.0 * math.sin(a), 1.0 - 1.0 * math.cos(a), 0.9, math.atan2(math.sin(a), math.cos(a))
                else:
                    x, y, z, yaw = rnd.gauss(0, 0.002), rnd.gauss(0, 0.002), rnd.gauss(0, 0.002), 0.0
                state = 2 if k * 1000 < n * vio_ok_permille else 1
                if ch["kind"] == "vio":
                    tail = (f"0.0,0.0,{yaw:.4f},0.0,0.0,0.0,0.0,0.0,0.0,-0.1,-0.2,9.8,0.023,0.006,0.023,0.0,0.698,1.571,"
                            f"{rnd.randint(12, 25)},{rnd.randint(30, 90)},{state},0")
                    rows.append(f"{k},{t},{x:.4f},{y:.4f},{z:.4f},{tail}")
                    if k == n // 3:                 # the real drone repeats a timestamp now and then (2026-12-15)
                        rows.append(f"{k},{t},{x + 0.0001:.4f},{y:.4f},{z:.4f},{tail}")
                else:
                    rows.append(f"{k},{t},{x:.3f},{y:.3f},{-z:.3f},0.0,0.0,{yaw:.3f},0.0,0.0,0.0,0.0,0.0,0.0,")
        header = {"cam": CAM_HEADER, "imu": IMU_HEADER, "vio": VIO_HEADER, "pose": POSE_HEADER}[ch["kind"]]
        rows = [f"{k}," + r.split(",", 1)[1] for k, r in enumerate(rows)]
        (d / "data.csv").write_text(header + "\n" + "".join(r + "\n" for r in rows))
        channels.append({"channel": i, "n_samples": len(rows), "n_to_skip": ch["skip"], "dropped_data": False,
                         "type_string": ch["kind"], "pipe_path": f"/run/mpa/{pipe}/"})
    (log / "etc" / "modalai").mkdir(parents=True)
    (log / "etc" / "modalai" / "extrinsics.conf").write_text('{"extrinsics": []}\n')
    (log / "etc" / "modalai" / "voxl-modem.conf").write_text('{"secret": "never travels"}\n')
    (log / "info.json").write_text(json.dumps({
        "log_format_version": 1, "note": "roaas", "n_channels": len(channels), "start_time_monotonic_ns": t0,
        "start_time_date": time.strftime("%Y-%m-%d %H:%M:%S"), "duration_s": duration_s + 0.05,
        "channels": channels}, indent="\t"))
    return log
