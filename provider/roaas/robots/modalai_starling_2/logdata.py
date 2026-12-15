"""Read one `voxl-logger` folder: what the lab signs (stats, summary, preview) and what a buyer recomputes.

Everything here is a pure function of the files, so the lab (before signing) and any verifier (from the full
telemetry) get the same numbers. Layout of a logger folder (voxl-logger on voxl-suite 1.6, read on 2026-12-15):

  info.json                          log_format_version, duration_s, start_time_date, channels[{pipe_path, n_samples,
                                     n_to_skip, dropped_data, type_string}]
  run/mpa/<pipe>/data.csv            one row per logged sample, `i,timestamp(ns),...`
  run/mpa/<camera>/00000.jpg|png     one image per row of its data.csv (colour as JPEG, greyscale as lossless PNG)
  etc/modalai/, data/modalai/        copies of the drone's configuration (only CALIBRATION_FILES travel to buyers)

VIO `state`: 0 failed, 1 initialising, 2 OK (ModalAI's vio_data_t).
"""
from __future__ import annotations

import csv
import io
import json
import math
import statistics
from pathlib import Path
from typing import Dict, List, Optional, Tuple

# The channels of a sensor_capture, in the logger's order. `skip`: samples skipped between logged ones (the
# cameras run at 30 fps, so 29 = 1 frame per second). `period_ms`: the nominal period once skipped. `gap_ms`: a
# larger interval between two logged samples counts as a continuity violation.
CHANNELS = [
    {"pipe": "hires_small_color", "kind": "cam", "flag": "-c", "skip": 29, "period_ms": 1000, "gap_ms": 6000,
     "image": ".jpg", "what": "colour camera, IMX412, 1024x768, JPEG"},
    {"pipe": "tracking", "kind": "cam", "flag": "-c", "skip": 59, "period_ms": 2000, "gap_ms": 12000,
     "image": ".png", "what": "tracking camera, AR0144, 1280x800 greyscale, lossless PNG (the one VIO uses)"},
    {"pipe": "imu_apps", "kind": "imu", "flag": "-i", "skip": 0, "period_ms": 1, "gap_ms": 10,
     "what": "IMU, about 1 kHz: accelerations (m/s2), angular rates (rad/s), temperature"},
    {"pipe": "qvio", "kind": "vio", "flag": "-v", "skip": 0, "period_ms": 33, "gap_ms": 200,
     "what": "VIO, about 30 Hz: position, attitude, velocity, features, quality, state"},
    {"pipe": "vvhub_body_wrt_local", "kind": "pose", "flag": "-f", "skip": 0, "period_ms": 33, "gap_ms": 200,
     "what": "body pose in the local frame from voxl-vision-hub, about 30 Hz"},
]
PIPES = [c["pipe"] for c in CHANNELS]
# Configuration files that travel with the data: what a buyer needs to use the images (camera intrinsics and
# extrinsics, camera settings). Nothing else from etc/ or data/ (network and modem settings stay in the lab).
CALIBRATION_FILES = ["etc/modalai/extrinsics.conf", "etc/modalai/vio_cams.conf", "etc/modalai/voxl-camera-server.conf",
                     "data/modalai/opencv_tracking_intrinsics.yml", "data/modalai/opencv_uvc_intrinsics.yml"]

SERIES = ["t_ms", "x_mm", "y_mm", "z_mm", "yaw_mdeg", "features", "vio_ok"]
VIO_OK = 2
TS = "timestamp(ns)"


class LogError(ValueError):
    """The folder is not a complete voxl-logger log of a sensor_capture."""


def find_log(root: Path) -> Path:
    """The logger folder inside `root` (voxl-logger writes logNNNN/ under its -d directory)."""
    root = Path(root)
    if (root / "info.json").is_file():
        return root
    found = sorted(p.parent for p in root.glob("*/info.json"))
    if len(found) != 1:
        raise LogError(f"expected one voxl-logger folder in {root}, found {len(found)}")
    return found[0]


def _rows(path: Path) -> List[Dict[str, str]]:
    with open(path, newline="", encoding="utf-8") as f:
        return [{k: v for k, v in r.items() if k} for r in csv.DictReader(f)]


def read_channel(log: Path, pipe: str) -> List[Dict[str, str]]:
    p = log / "run" / "mpa" / pipe / "data.csv"
    if not p.is_file():
        raise LogError(f"channel {pipe}: no data.csv")
    return _rows(p)


def _ts(rows) -> List[int]:
    return [int(r[TS]) for r in rows]


def last_per_timestamp(rows) -> Tuple[List[Dict[str, str]], int]:
    """VIO and pose rows with one row per timestamp: the last of a repeated one (the server published an update of
    the same sample; seen on the real drone, 2026-12-15: one repeat in 450 rows, under 0.1 mm apart). Returns the
    rows kept and how many were dropped. The archive keeps every row."""
    kept = [r for r, nxt in zip(rows, rows[1:] + [None]) if nxt is None or nxt[TS] != r[TS]]
    return kept, len(rows) - len(kept)


def analyse(log: Path, params: dict, limits: dict) -> Tuple[dict, dict, dict]:
    """(stats, summary, preview) of one capture. `params`: the order's (duration_s, motion); `limits`: the lab's."""
    log = Path(log)
    try:
        info = json.loads((log / "info.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise LogError(f"info.json: {e}") from None
    by_pipe = {str(c.get("pipe_path", "")).strip("/").split("/")[-1]: c for c in info.get("channels", [])}
    duration_ms = int(round(float(info.get("duration_s", 0)) * 1000))

    channels, gaps, dropped, frames_ok, missing = {}, 0, 0, True, []
    vio_rows: List[Dict[str, str]] = []
    for ch in CHANNELS:
        pipe = ch["pipe"]
        meta = by_pipe.get(pipe)
        if meta is None:
            missing.append(pipe)
            channels[pipe] = {"samples": 0}
            continue
        rows = read_channel(log, pipe)
        n_rows = len(rows)
        repeats = 0
        if ch["kind"] in ("vio", "pose"):
            rows, repeats = last_per_timestamp(rows)
        t = _ts(rows)
        steps = [b - a for a, b in zip(t, t[1:])]
        n_gaps = sum(1 for d in steps if d > ch["gap_ms"] * 1_000_000)
        increasing = all(d > 0 for d in steps)
        entry = {"samples": n_rows, "logger_samples": int(meta.get("n_samples", -1)), "repeated_timestamps": repeats,
                 "skip": int(meta.get("n_to_skip", 0)), "dropped_data": bool(meta.get("dropped_data", False)),
                 "gaps": n_gaps, "timestamps_increasing": increasing,
                 "median_period_us": int(statistics.median(steps) // 1000) if steps else 0}
        if ch["kind"] == "cam":
            files = sorted(p.name for p in (log / "run" / "mpa" / pipe).iterdir() if p.name != "data.csv")
            expected = [f"{i:05d}{ch['image']}" for i in range(n_rows)]
            entry["images"] = len(files)
            entry["images_match_rows"] = files == expected
            frames_ok &= files == expected
        channels[pipe] = entry
        gaps += n_gaps + (0 if increasing else 1)
        dropped += 1 if entry["dropped_data"] else 0
        if ch["kind"] == "vio":
            vio_rows = rows

    vio = _vio_stats(vio_rows)
    stats = {"duration_ms": duration_ms, "start_time_date": info.get("start_time_date"),
             "log_format_version": info.get("log_format_version"), "channels": channels, "vio": vio}

    d = int(params.get("duration_s", 0))
    mins = min_samples(d)
    enough = all(channels[p]["samples"] >= mins[p] for p in PIPES)
    counted = all(channels[p].get("logger_samples") == channels[p]["samples"] for p in PIPES if p not in missing)
    motion = params.get("motion")
    if motion == "still":
        motion_ok = vio["max_displacement_mm"] <= int(limits["still_max_displacement_mm"])
    else:
        motion_ok = vio["path_mm"] >= int(limits["handheld_min_path_mm"])
    checks = [
        {"id": "all-channels", "ok": not missing},
        {"id": "duration", "ok": duration_ms >= (d - 1) * 1000},
        {"id": "enough-samples", "ok": enough},
        {"id": "samples-match-logger", "ok": counted},
        {"id": "images-match-rows", "ok": frames_ok},
        {"id": "no-dropped-data", "ok": dropped == 0},
        {"id": "continuity", "ok": gaps == 0},
        {"id": "vio-ok", "ok": vio["ok_permille"] >= int(limits["min_vio_ok_permille"])},
        {"id": f"motion-{motion}", "ok": motion_ok},
    ]
    summary = {"checks": checks, "spec_violations": dropped, "continuity_violations": gaps,
               "vio_ok_permille": vio["ok_permille"], "all_ok": all(c["ok"] for c in checks)}
    return stats, summary, preview(vio_rows)


def min_samples(duration_s: int) -> Dict[str, int]:
    """The fewest samples a capture of `duration_s` must hold per channel: 80 % of the nominal count."""
    return {c["pipe"]: int(duration_s * 1000 / c["period_ms"] * 0.8) for c in CHANNELS}


def _vio_stats(rows) -> dict:
    if not rows:
        return {"samples": 0, "ok_permille": 0, "features_median": 0, "path_mm": 0, "max_displacement_mm": 0,
                "extent_mm": [0, 0, 0]}
    ok = sum(1 for r in rows if int(r["state"]) == VIO_OK)
    pts = [(float(r["T_imu_wrt_vio_x(m)"]), float(r["T_imu_wrt_vio_y(m)"]), float(r["T_imu_wrt_vio_z(m)"])) for r in rows]
    path = sum(math.dist(a, b) for a, b in zip(pts, pts[1:]))
    disp = max(math.dist(pts[0], p) for p in pts)
    ext = [max(p[i] for p in pts) - min(p[i] for p in pts) for i in range(3)]
    return {"samples": len(rows), "ok_permille": ok * 1000 // len(rows),
            "features_median": int(statistics.median(int(r["features"]) for r in rows)),
            "path_mm": int(round(path * 1000)), "max_displacement_mm": int(round(disp * 1000)),
            "extent_mm": [int(round(e * 1000)) for e in ext]}


def preview(vio_rows) -> dict:
    """The checkable preview: every VIO sample as INTEGER series (Crow's checks read integers only): time in ms from
    the first VIO sample, position in mm, yaw in millidegrees, tracked features, and 1 where VIO was OK."""
    if not vio_rows:
        return {"samples": 0, **{s: [] for s in SERIES}}
    t = _ts(vio_rows)
    t0 = t[0]
    p = {"samples": len(vio_rows), "source": "qvio",
         "t_ms": [(x - t0) // 1_000_000 for x in t],
         "x_mm": [int(round(float(r["T_imu_wrt_vio_x(m)"]) * 1000)) for r in vio_rows],
         "y_mm": [int(round(float(r["T_imu_wrt_vio_y(m)"]) * 1000)) for r in vio_rows],
         "z_mm": [int(round(float(r["T_imu_wrt_vio_z(m)"]) * 1000)) for r in vio_rows],
         "yaw_mdeg": [_mdeg(float(r["yaw(rad)"])) for r in vio_rows],
         "features": [int(r["features"]) for r in vio_rows],
         "vio_ok": [1 if int(r["state"]) == VIO_OK else 0 for r in vio_rows]}
    return p


def _mdeg(rad: float) -> int:
    """An angle in millidegrees, wrapped into [-180000, 180000]."""
    return int(round(math.degrees(math.atan2(math.sin(rad), math.cos(rad))) * 1000))


def files_to_pack(log: Path) -> List[Tuple[Path, str]]:
    """(local path, name in the archive) of everything that travels to the buyer, in a fixed order."""
    log = Path(log)
    out = [(log / "info.json", "capture/info.json")]
    for pipe in PIPES:
        d = log / "run" / "mpa" / pipe
        if d.is_dir():
            out += [(p, f"capture/run/mpa/{pipe}/{p.name}") for p in sorted(d.iterdir()) if p.is_file()]
    out += [(log / rel, f"capture/{rel}") for rel in CALIBRATION_FILES if (log / rel).is_file()]
    return out


def pack(log: Path, dest: Path) -> Path:
    """telemetry.tar.gz: the files above, byte-reproducible (fixed order, times, owners, gzip header)."""
    import gzip
    import tarfile

    dest = Path(dest)
    with open(dest, "wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0, compresslevel=6) as gz, \
            tarfile.open(fileobj=gz, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for path, name in files_to_pack(log):
            ti = tarfile.TarInfo(name)
            ti.size, ti.mtime, ti.mode, ti.uid, ti.gid, ti.uname, ti.gname = path.stat().st_size, 0, 0o644, 0, 0, "", ""
            with open(path, "rb") as f:
                tar.addfile(ti, f)
    return dest


def unpack(archive: Path, dest: Path) -> Path:
    """Extract a telemetry.tar.gz safely (regular files under capture/ only). Returns the capture folder."""
    import tarfile

    dest = Path(dest)
    with tarfile.open(archive, "r:gz") as tar:
        for m in tar.getmembers():
            parts = Path(m.name).parts
            if not m.isfile() or not parts or parts[0] != "capture" or ".." in parts or Path(m.name).is_absolute():
                raise LogError(f"unexpected entry in the archive: {m.name}")
            target = dest.joinpath(*parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with tar.extractfile(m) as src, open(target, "wb") as out:
                out.write(src.read())
    return dest / "capture"


