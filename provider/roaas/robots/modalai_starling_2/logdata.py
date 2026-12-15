"""Read one `voxl-logger` folder, and pack it with the flight's own files into the archive a buyer gets.

Everything here is a pure function of the files, so the lab (before signing) and any verifier (from the full
telemetry) get the same numbers. Layout of a logger folder (voxl-logger on voxl-suite 1.6, read on 2026-12-15):

  info.json                          log_format_version, duration_s, start_time_date, channels[{pipe_path, n_samples,
                                     n_to_skip, dropped_data, type_string}]
  run/mpa/<pipe>/data.csv            one row per logged sample, `i,timestamp(ns),...`
  run/mpa/<camera>/00000.jpg|png     one image per row of its data.csv (colour as JPEG, greyscale as PNG)
  etc/modalai/, data/modalai/        copies of the drone's configuration (only CALIBRATION_FILES travel to buyers)

VIO `state`: 0 failed, 1 initialising, 2 OK (ModalAI's vio_data_t). Positions are north-east-down (z down): the
drone lifted 0.6 m off a table read z -0.62 in both `qvio` and `vvhub_body_wrt_local` (log of 2026-12-15).
"""
from __future__ import annotations

import csv
import json
import math
import statistics
from pathlib import Path
from typing import Dict, List, Tuple

# The channels of a field_survey, in the logger's order. `skip`: samples skipped between logged ones (the cameras
# run at 30 fps, so 59 = one frame every 2 s). `period_ms`: the nominal period once skipped. `gap_ms`: a larger
# interval between two logged samples counts as a continuity violation. The tracking camera's PNGs are stored without
# compression by voxl-logger (1,026,518 bytes each) and shrink to about half in the archive.
CHANNELS = [
    {"pipe": "hires_small_color", "kind": "cam", "flag": "-c", "skip": 149, "period_ms": 5000, "gap_ms": 30000,
     "image": ".jpg", "what": "colour camera, IMX412, 1024x768, JPEG, one frame every 5 s (it looks ahead, not down)"},
    {"pipe": "tracking", "kind": "cam", "flag": "-c", "skip": 59, "period_ms": 2000, "gap_ms": 12000,
     "image": ".png", "what": "tracking camera, AR0144, 1280x800 greyscale PNG, one frame every 2 s: forward and 50 "
                              "degrees down, calibrated; the coverage and the field's image come from it"},
    {"pipe": "imu_apps", "kind": "imu", "flag": "-i", "skip": 0, "period_ms": 1, "gap_ms": 10,
     "what": "IMU, about 1 kHz: accelerations (m/s2), angular rates (rad/s), temperature"},
    {"pipe": "qvio", "kind": "vio", "flag": "-v", "skip": 0, "period_ms": 33, "gap_ms": 200,
     "what": "VIO, about 30 Hz: position, attitude, velocity, features, quality, state"},
    {"pipe": "vvhub_body_wrt_local", "kind": "pose", "flag": "-f", "skip": 0, "period_ms": 33, "gap_ms": 200,
     "what": "body pose in the local frame from voxl-vision-hub (what PX4 flies on), about 30 Hz"},
]
PIPES = [c["pipe"] for c in CHANNELS]
# Configuration files that travel with the data: what a buyer needs to use the images (camera intrinsics and
# extrinsics, camera settings). Nothing else from etc/ or data/ (network and modem settings stay in the lab).
CALIBRATION_FILES = ["etc/modalai/extrinsics.conf", "etc/modalai/vio_cams.conf", "etc/modalai/voxl-camera-server.conf",
                     "data/modalai/opencv_tracking_intrinsics.yml", "data/modalai/opencv_uvc_intrinsics.yml"]
# The flight's own files, made on the lab PC, under survey/ in the archive.
SURVEY_FILES = ["mavlink.jsonl", "plan.json", "flight.json", "field.png"]

VIO_OK = 2
TS = "timestamp(ns)"


class LogError(ValueError):
    """The folder is not a complete voxl-logger log of a field_survey."""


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


def timestamps(rows) -> List[int]:
    return [int(r[TS]) for r in rows]


def last_per_timestamp(rows) -> Tuple[List[Dict[str, str]], int]:
    """VIO and pose rows with one row per timestamp: the last of a repeated one (the server published an update of
    the same sample; seen on the real drone, 2026-12-15: one repeat in 450 rows, under 0.1 mm apart). Returns the
    rows kept and how many were dropped. The archive keeps every row."""
    kept = [r for r, nxt in zip(rows, rows[1:] + [None]) if nxt is None or nxt[TS] != r[TS]]
    return kept, len(rows) - len(kept)


def read_info(log: Path) -> dict:
    try:
        return json.loads((Path(log) / "info.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise LogError(f"info.json: {e}") from None


def channel_stats(log: Path) -> Tuple[dict, dict]:
    """Per channel: samples, the logger's own count, repeats, gaps, images. Returns (channels, rows by pipe, with VIO
    and pose rows one per timestamp). A missing channel has {"samples": 0} and no rows."""
    log = Path(log)
    by_pipe = {str(c.get("pipe_path", "")).strip("/").split("/")[-1]: c for c in read_info(log).get("channels", [])}
    channels, rows_by = {}, {}
    for ch in CHANNELS:
        pipe = ch["pipe"]
        meta = by_pipe.get(pipe)
        if meta is None:
            channels[pipe] = {"samples": 0}
            rows_by[pipe] = []
            continue
        rows = read_channel(log, pipe)
        n_rows, repeats = len(rows), 0
        if ch["kind"] in ("vio", "pose"):
            rows, repeats = last_per_timestamp(rows)
        t = timestamps(rows)
        steps = [b - a for a, b in zip(t, t[1:])]
        entry = {"samples": n_rows, "logger_samples": int(meta.get("n_samples", -1)), "repeated_timestamps": repeats,
                 "skip": int(meta.get("n_to_skip", 0)), "dropped_data": bool(meta.get("dropped_data", False)),
                 "gaps": sum(1 for d in steps if d > ch["gap_ms"] * 1_000_000),
                 "timestamps_increasing": all(d > 0 for d in steps),
                 "median_period_us": int(statistics.median(steps) // 1000) if steps else 0}
        if ch["kind"] == "cam":
            files = sorted(p.name for p in (log / "run" / "mpa" / pipe).iterdir() if p.name != "data.csv")
            entry["images"] = len(files)
            entry["images_match_rows"] = files == [f"{i:05d}{ch['image']}" for i in range(n_rows)]
        channels[pipe] = entry
        rows_by[pipe] = rows
    return channels, rows_by


def min_samples(seconds: float) -> Dict[str, int]:
    """The fewest samples `seconds` of recording must hold per channel: 80 % of the nominal count."""
    return {c["pipe"]: int(seconds * 1000 / c["period_ms"] * 0.8) for c in CHANNELS}


def vio_stats(rows) -> dict:
    if not rows:
        return {"samples": 0, "ok_permille": 0, "features_median": 0}
    ok = sum(1 for r in rows if int(r["state"]) == VIO_OK)
    return {"samples": len(rows), "ok_permille": ok * 1000 // len(rows),
            "features_median": int(statistics.median(int(r["features"]) for r in rows))}


def mdeg(rad: float) -> int:
    """An angle in millidegrees, wrapped into [-180000, 180000]."""
    return int(round(math.degrees(math.atan2(math.sin(rad), math.cos(rad))) * 1000))


def files_to_pack(log: Path, survey_dir: Path) -> List[Tuple[Path, str]]:
    """(local path, name in the archive) of everything that travels to the buyer, in a fixed order."""
    log = Path(log)
    out = [(log / "info.json", "capture/info.json")]
    for pipe in PIPES:
        d = log / "run" / "mpa" / pipe
        if d.is_dir():
            out += [(p, f"capture/run/mpa/{pipe}/{p.name}") for p in sorted(d.iterdir()) if p.is_file()]
    out += [(log / rel, f"capture/{rel}") for rel in CALIBRATION_FILES if (log / rel).is_file()]
    out += [(Path(survey_dir) / n, f"survey/{n}") for n in SURVEY_FILES if (Path(survey_dir) / n).is_file()]
    return out


def pack(log: Path, survey_dir: Path, dest: Path) -> Path:
    """telemetry.tar.gz: the files above, byte-reproducible (fixed order, times, owners, gzip header)."""
    import gzip
    import tarfile

    dest = Path(dest)
    with open(dest, "wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0, compresslevel=6) as gz, \
            tarfile.open(fileobj=gz, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for path, name in files_to_pack(log, survey_dir):
            ti = tarfile.TarInfo(name)
            ti.size, ti.mtime, ti.mode, ti.uid, ti.gid, ti.uname, ti.gname = path.stat().st_size, 0, 0o644, 0, 0, "", ""
            with open(path, "rb") as f:
                tar.addfile(ti, f)
    return dest


def unpack(archive: Path, dest: Path) -> Tuple[Path, Path]:
    """Extract a telemetry.tar.gz safely (regular files under capture/ and survey/ only). Returns the capture and
    survey folders."""
    import tarfile

    dest = Path(dest)
    with tarfile.open(archive, "r:gz") as tar:
        for m in tar.getmembers():
            parts = Path(m.name).parts
            if (not m.isfile() or not parts or parts[0] not in ("capture", "survey") or ".." in parts
                    or Path(m.name).is_absolute()):
                raise LogError(f"unexpected entry in the archive: {m.name}")
            target = dest.joinpath(*parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with tar.extractfile(m) as src, open(target, "wb") as out:
                out.write(src.read())
    (dest / "survey").mkdir(exist_ok=True)
    return dest / "capture", dest / "survey"
