"""Record one field_survey (D44): probe, the approval, voxl-logger on the drone, the flight over MAVLink, copy back,
the field's image, sign.

The flight is automatic (flight.py) and never without the pilot: the probe and the flight both refuse unless the
pilot's RC transmitter is connected, and the pilot can take over at any moment. The manifest's common fields are the
service's (robots/base.py); the rest is this device's.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import threading
import time
from pathlib import Path

from ...core import signing
from ...core.canonical import canonical, sha256_file
from ...core.model import Cancelled, Deal, Episode, NotReady, Task
from . import field as F
from . import flight, logdata, mosaic, survey
from .link import REMOTE_ROOT, logger_args

RECORDER_VERSION = "roaas-0.2.0+voxl-logger+pymavlink"
MANIFEST_SCHEMA = "starling-survey/1"
PRE_FLIGHT_S = 3.0          # the logger runs on the pad this long before the flight (the pad's frame: its first second)
POST_LANDING_S = 2.0

# Ctrl+C in `roaas agent` reaches only the main thread: the adapter's halt() sets ABORT and waits for IDLE.
ABORT = threading.Event()
IDLE = threading.Event()
IDLE.set()


def flight_limits(limits: dict) -> flight.Limits:
    """The flight's watch, from the lab's limits. The pilot's transmitter is always required (D44)."""
    return flight.Limits(space_mm=limits["space_mm"], min_battery_percent=int(limits["min_battery_percent"]),
                         land_battery_percent=int(limits["land_battery_percent"]), require_rc=True)


def max_flight_s(plan: F.Plan) -> float:
    return plan.predicted_flight_s * 1.5 + 20


def _importable(module: str) -> bool:
    try:
        __import__(module)
        return True
    except ImportError:
        return False


def px4_problems(drone, limits: dict) -> list:
    """Why PX4 may not fly now (empty: it may), from its own messages. On the real drone, also what the lab PC lacks:
    without pymavlink it cannot fly, without numpy and Pillow it would deliver no image of the field."""
    if not getattr(drone, "simulator", False):
        missing = [m for m in ("pymavlink", "numpy", "PIL") if not _importable(m)]
        if missing:
            return [f"the lab PC lacks {', '.join(missing)}: pip install -e \".[agent,drone]\" in C:\\roaas\\provider"]
    try:
        state, now = drone.px4_state()
    except Exception as e:  # noqa: BLE001
        return [f"PX4 not reachable over MAVLink: {e} (the drone off, the network, a firewall on the lab PC, or the "
                "drone's voxl-mavlink-server)"]
    return flight.ready(state, flight_limits(limits), now)


def record(task: Task, *, drone, plan: F.Plan, plan_text: str, limits: dict, robot_info: dict, approval, signer,
           out_dir: Path, deal: Deal) -> Episode:
    st = drone.probe()
    problems = st.problems(limits) + px4_problems(drone, limits)
    if problems:
        raise NotReady("; ".join(problems))
    if not approval.request(plan_text, drone.host):
        raise Cancelled("cancelled by the operator, nothing flown")

    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    name = f"{task.order_id}_{stamp}"
    for n in range(2, 100):         # a second attempt of the same order within the same second gets its own folder
        try:
            (Path(out_dir) / name).mkdir()
            break
        except FileExistsError:
            name = f"{task.order_id}_{stamp}-{n}"
    else:
        raise RuntimeError(f"no free episode folder for {task.order_id}_{stamp}")
    outdir = Path(out_dir) / name
    sdir = outdir / "survey"
    sdir.mkdir()
    (outdir / "order.json").write_bytes(task.raw)
    (sdir / "plan.json").write_text(json.dumps(plan.as_json(), sort_keys=True, indent=1) + "\n", encoding="utf-8")
    remote_dir = f"{REMOTE_ROOT}/{name}"
    logger_s = int(max_flight_s(plan) + PRE_FLIGHT_S + 60)
    ABORT.clear()
    IDLE.clear()
    outcome = flight.Outcome(reason="not started")
    try:
        with open(sdir / "mavlink.jsonl", "w", encoding="utf-8") as rec:
            link = drone.mavlink(record_to=rec)
            try:
                link.open()
                print(f"[1] voxl-logger on the drone (at most {logger_s} s, {remote_dir})", flush=True)
                drone.start_logger(logger_s, remote_dir)
                try:
                    link.sleep(PRE_FLIGHT_S)
                    print(f"[2] flight: {plan.passes} passes at {plan.height_mm / 1000:g} m, {plan.speed_mm_s} mm/s, "
                          f"about {plan.predicted_flight_s} s", flush=True)
                    outcome = flight.Flight(link, plan.waypoints, flight_limits(limits), speed_mm_s=plan.speed_mm_s,
                                            max_flight_s=max_flight_s(plan), abort=ABORT,
                                            say=lambda m: print(f"    {m}", flush=True)).run()
                    link.sleep(POST_LANDING_S)
                finally:
                    drone.finish_logger()
            finally:
                link.close()
        (sdir / "flight.json").write_text(json.dumps(outcome.as_json(), sort_keys=True, indent=1) + "\n",
                                          encoding="utf-8")
        print("[3] copying the log from the drone", flush=True)
        log = drone.fetch(remote_dir, outdir / "raw")
    except Exception as e:  # noqa: BLE001: nothing is signed; the reason goes to the job
        print(f"[!] Aborted: {e}", flush=True)
        return Episode(path=outdir, status="aborted", abort_reason=str(e))
    finally:
        IDLE.set()
    if not outcome.completed:
        print(f"[!] The flight did not complete: {outcome.reason}. The data stays in {outdir}, unsigned.", flush=True)
        return Episode(path=outdir, status="aborted", abort_reason=f"flight: {outcome.reason}")
    return write_episode(task, outdir, log, sdir, limits=limits, robot_info=robot_info, signer=signer, deal=deal,
                         stamp=stamp, simulator=drone.simulator, probe=st, plan=plan)


def field_image(log: Path, sdir: Path, limits: dict):
    """survey/field.png from the tracking frames (None without numpy and Pillow)."""
    if not mosaic.available():
        return None
    _, rows = logdata.channel_stats(log)
    t, local = survey.body_poses(rows["vvhub_body_wrt_local"])
    pad = survey.pad_frame(t, local)
    cam, ground, _ = F.camera_from_files(log)
    shots = survey.frame_poses(rows["tracking"], t, local, pad)
    frames = [(log / "run" / "mpa" / "tracking" / f"{p.t_ms:05d}.png", p) for p in shots]
    png, about = mosaic.make(frames, cam, F.Field.from_limits(limits), ground, float(limits["max_range_mm"]))
    (Path(sdir) / "field.png").write_bytes(png)
    return {**about, "sha256": hashlib.sha256(png).hexdigest(), "bytes": len(png)}


def write_episode(task, outdir: Path, log: Path, sdir: Path, *, limits, robot_info, signer, deal, stamp, simulator,
                  probe, plan: F.Plan) -> Episode:
    t = time.monotonic()
    image = field_image(log, sdir, limits)
    stats, summary, preview, coverage = survey.analyse(log, sdir, task.params, limits)
    print(f"[4] the field: {coverage['nx']} x {coverage['ny']} cells, {coverage['unseen']} unseen, fewest views "
          f"{coverage['min']}; image {'made' if image else 'NOT made (numpy and Pillow missing)'} "
          f"({time.monotonic() - t:.0f} s)", flush=True)
    logdata.pack(log, sdir, outdir / "telemetry.tar.gz")
    pub = signer.public_key()
    (outdir / "pubkey.pem").write_bytes(signing.public_pem(pub))
    files = {name: {"sha256": sha256_file(outdir / name), "bytes": (outdir / name).stat().st_size}
             for name in ("telemetry.tar.gz", "pubkey.pem", "order.json")}
    lim = flight_limits(limits)
    manifest = {
        "schema": MANIFEST_SCHEMA,
        "status": "completed",
        "abort_reason": None,
        "deal": deal.as_manifest(),
        "task": {"robot": task.robot, "task": task.task, "legacy_order": False, "params": dict(task.params)},
        "order": {"order_id": task.order_id, "nonce": task.nonce, "order_sha256": hashlib.sha256(task.raw).hexdigest(),
                  "issued_at_utc": task.issued_at_utc},
        "program": {"record_only": False,
                    "motors": "on: an automatic flight from the lab PC over MAVLink (OFFBOARD), with the pilot's "
                              "transmitter connected throughout",
                    "plan": plan.as_json(),
                    "flight_watch": {"space_mm": [[int(v) for v in a] for a in lim.space_mm],
                                     "min_battery_percent": lim.min_battery_percent,
                                     "land_battery_percent": lim.land_battery_percent, "require_rc": lim.require_rc,
                                     "position_timeout_ms": int(lim.position_timeout_s * 1000),
                                     "max_flight_s": int(max_flight_s(plan))},
                    "thresholds": {k: limits[k] for k in survey.THRESHOLDS},
                    "logger_command": " ".join(logger_args(0, "<job folder>")).replace(" -t 0 ", " -t <seconds> "),
                    "channels": [{k: c[k] for k in ("pipe", "skip", "what")} for c in logdata.CHANNELS]},
        "robot": {"model": robot_info.get("model"), "controller_firmware": robot_info.get("controller_firmware"),
                  "battery_percent_at_start": probe.battery_percent, "vio_features_at_start": probe.vio_features},
        "recorder": {"version": RECORDER_VERSION, "simulator": bool(simulator)},
        "signer": {"type": signer.kind, "description": signer.description,
                   "algorithm": "ECDSA P-256 with SHA-256, DER signature, base64 in manifest.sig",
                   "pubkey_sha256": signing.fingerprint(pub), "key_attestation": None},
        "clock": {"drone": "timestamp(ns) in every data.csv is the drone's monotonic clock; preview t_ms counts from "
                           "the first body pose",
                  "pc": "t_lab_ms in survey/mavlink.jsonl is the lab PC's monotonic clock; recorded_at_utc is its "
                        "UTC clock when the flight was set up"},
        "recorded_at_utc": stamp,
        "recorded_at_utc_iso": dt.datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").strftime("%Y-%m-%dT%H:%M:%SZ"),
        "telemetry": {"archive": "telemetry.tar.gz",
                      "layout": "capture/ = the voxl-logger folder: info.json, run/mpa/<channel>/data.csv and images, "
                                "calibration files from etc/modalai and data/modalai; survey/ = mavlink.jsonl (PX4's "
                                "messages and the lab's commands), plan.json, flight.json (the lab's account of the "
                                "flight), field.png (the field from above)",
                      "units": {"position": "m", "attitude": "rad", "acceleration": "m/s2", "angular_rate": "rad/s",
                                "time": "ns (drone monotonic clock)"}},
        "files": files,
        "flight": survey.read_outcome(sdir),
        "field_image": image,
        "stats": stats,
        "summary": summary,
        "coverage": coverage,
        "preview": preview,
    }
    body = canonical(manifest)
    (outdir / "manifest.json").write_bytes(body)
    (outdir / "manifest.sig").write_text(base64.b64encode(signer.sign(body)).decode())
    failed = ", ".join(c["id"] for c in summary["checks"] if not c["ok"])
    print(f"[5] Episode saved in {outdir} (key {signing.fingerprint(pub)[:16]}...), "
          f"{files['telemetry.tar.gz']['bytes'] // 1024} KB of data, VIO OK {summary['vio_ok_permille']} per mille, "
          f"all checks {'passed' if summary['all_ok'] else 'NOT passed: ' + failed}", flush=True)
    return Episode(path=outdir, status="completed")
