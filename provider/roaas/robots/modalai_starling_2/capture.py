"""Record one sensor_capture: probe, the operator's approval, voxl-logger on the drone, copy back, sign.

No motor turns and nothing is sent to PX4: the drone stays disarmed, on its pad or carried by hand with the
propellers off. The manifest's common fields are the service's (robots/base.py); the rest is this device's.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import threading
from pathlib import Path

from ...core import signing
from ...core.canonical import canonical, sha256_file
from ...core.model import Cancelled, Deal, Episode, NotReady, Task
from . import logdata
from .link import REMOTE_ROOT, logger_args

# The lab's thresholds the signed summary used: signed, so that any verifier recomputes the same summary.
THRESHOLDS = ("min_vio_ok_permille", "still_max_displacement_mm", "handheld_min_path_mm")
RECORDER_VERSION = "roaas-0.1.0+voxl-logger"
MANIFEST_SCHEMA = "starling-capture/1"

# Ctrl+C in `roaas agent` reaches only the main thread: the adapter's halt() sets ABORT and waits for IDLE.
ABORT = threading.Event()
IDLE = threading.Event()
IDLE.set()


def record(task: Task, *, drone, plan_text: str, limits: dict, robot_info: dict, approval, signer, out_dir: Path,
           deal: Deal) -> Episode:
    st = drone.probe()
    problems = st.problems(limits)
    if problems:
        raise NotReady("; ".join(problems))
    if not approval.request(plan_text, drone.host):
        raise Cancelled("cancelled by the operator, nothing recorded")

    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    outdir = Path(out_dir) / f"{task.order_id}_{stamp}"
    outdir.mkdir(parents=True)
    (outdir / "order.json").write_bytes(task.raw)
    duration = int(task.params["duration_s"])
    remote_dir = f"{REMOTE_ROOT}/{task.order_id}_{stamp}"
    ABORT.clear()
    IDLE.clear()
    try:
        print(f"[1] voxl-logger on the drone for {duration} s ({remote_dir})", flush=True)
        try:
            drone.capture(duration, remote_dir, ABORT, motion=task.params["motion"])
        except Exception as e:  # noqa: BLE001
            print(f"[!] Aborted: {e}", flush=True)
            return Episode(path=outdir, status="aborted", abort_reason=str(e))
        print("[2] copying the log from the drone", flush=True)
        log = drone.fetch(remote_dir, outdir / "raw")
    finally:
        IDLE.set()
    return write_episode(task, outdir, log, limits=limits, robot_info=robot_info, signer=signer, deal=deal,
                         stamp=stamp, simulator=drone.simulator, probe=st)


def write_episode(task, outdir: Path, log: Path, *, limits, robot_info, signer, deal, stamp, simulator, probe) -> Episode:
    stats, summary, preview = logdata.analyse(log, task.params, limits)
    logdata.pack(log, outdir / "telemetry.tar.gz")
    pub = signer.public_key()
    (outdir / "pubkey.pem").write_bytes(signing.public_pem(pub))
    files = {name: {"sha256": sha256_file(outdir / name), "bytes": (outdir / name).stat().st_size}
             for name in ("telemetry.tar.gz", "pubkey.pem", "order.json")}
    manifest = {
        "schema": MANIFEST_SCHEMA,
        "status": "completed",
        "abort_reason": None,
        "deal": deal.as_manifest(),
        "task": {"robot": task.robot, "task": task.task, "legacy_order": False, "params": dict(task.params)},
        "order": {"order_id": task.order_id, "nonce": task.nonce, "order_sha256": hashlib.sha256(task.raw).hexdigest(),
                  "issued_at_utc": task.issued_at_utc},
        "program": {"record_only": False, "motors": "off: the drone is never armed in a sensor_capture",
                    "duration_s": int(task.params["duration_s"]), "motion": task.params["motion"],
                    "thresholds": {k: int(limits[k]) for k in THRESHOLDS},
                    "logger_command": " ".join(logger_args(int(task.params["duration_s"]), "<job folder>")),
                    "channels": [{k: c[k] for k in ("pipe", "skip", "what")} for c in logdata.CHANNELS]},
        "robot": {"model": robot_info.get("model"), "controller_firmware": robot_info.get("controller_firmware"),
                  "battery_percent_at_start": probe.battery_percent, "vio_features_at_start": probe.vio_features},
        "recorder": {"version": RECORDER_VERSION, "simulator": bool(simulator)},
        "signer": {"type": signer.kind, "description": signer.description,
                   "algorithm": "ECDSA P-256 with SHA-256, DER signature, base64 in manifest.sig",
                   "pubkey_sha256": signing.fingerprint(pub), "key_attestation": None},
        "clock": {"drone": "timestamp(ns) in every data.csv is the drone's monotonic clock; preview t_ms counts from "
                           "the first VIO sample",
                  "pc": "recorded_at_utc is the lab PC's clock when the capture started"},
        "recorded_at_utc": stamp,
        "recorded_at_utc_iso": dt.datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").strftime("%Y-%m-%dT%H:%M:%SZ"),
        "telemetry": {"archive": "telemetry.tar.gz", "layout": "capture/ = the voxl-logger folder: info.json, "
                      "run/mpa/<channel>/data.csv and images, calibration files from etc/modalai and data/modalai",
                      "units": {"position": "m", "attitude": "rad", "acceleration": "m/s2", "angular_rate": "rad/s",
                                "time": "ns (drone monotonic clock)"}},
        "files": files,
        "stats": stats,
        "summary": summary,
        "preview": preview,
    }
    body = canonical(manifest)
    (outdir / "manifest.json").write_bytes(body)
    (outdir / "manifest.sig").write_text(base64.b64encode(signer.sign(body)).decode())
    print(f"[3] Episode saved in {outdir} (key {signing.fingerprint(pub)[:16]}...), "
          f"{files['telemetry.tar.gz']['bytes'] // 1024} KB of data, VIO OK {summary['vio_ok_permille']} per mille, "
          f"all checks {'passed' if summary['all_ok'] else 'NOT passed'}", flush=True)
    return Episode(path=outdir, status="completed")
