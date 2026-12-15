"""ModalAI Starling 2 adapter (the second device of ROaaS; the interface is roaas/robots/base.py, D41).

Task type
  sensor_capture  params {duration_s, motion}   the drone records its cameras, IMU, VIO and pose for duration_s,
                  motors off: on its pad (`still`) or carried slowly round the room by the operator (`handheld`)

The drone is reached over SSH with a key (link.py); nothing here talks to PX4, arms or turns a motor. A person is at
the drone for every run (`unattended = False`): on-site approval only. A host on this machine means the fake drone
(fake.py), and the manifest then says `recorder.simulator: true`.
"""
from __future__ import annotations

import base64
import datetime as dt
import json
import tempfile
from pathlib import Path
from typing import Dict, List, Optional

from ...core.approval import is_local_host
from ...core.canonical import sha256_file, sha256_hex
from ...core.model import CheckResult, Deal, Episode, Estimate, RobotStatus, Task, Validation
from ...core.tasks import ISSUED_AHEAD_MAX_S
from . import capture, logdata

PUBLIC_LIMITS = json.loads((Path(__file__).parent / "public_limits.json").read_text(encoding="utf-8"))
MOTIONS = {
    "still": "the drone stays on its pad for the whole capture: the cameras see one view, VIO stays put",
    "handheld": "the operator carries the drone slowly round the lab at chest height, propellers off: the cameras see "
                "the room, VIO follows the path",
}
FETCH_AND_SIGN_S = 60                   # copying the log back, packing and signing, at most
MAX_PREVIEW_STEP_MS = 500
VIO_HZ = 30
# Bytes per second at most in the archive (images are already compressed): colour JPEG up to 400 kB at 1 fps,
# tracking PNG up to 1.1 MB every 2 s, IMU about 1 kHz of 90-byte rows, VIO and pose at 30 Hz.
BYTES_PER_S_UPPER = 400_000 + 550_000 + 100_000 + 10_000
MAX_TELEMETRY_BYTES = 100_000_000       # the job API's upload limit (cloud/src/lab.ts)
PLANNED_TELEMETRY_BYTES = 80_000_000    # an order whose upper estimate exceeds this is refused

TASKS = {
    "sensor_capture": "the drone's colour camera (1 fps), tracking camera (0.5 fps), IMU (1 kHz), VIO and pose "
                      "(30 Hz) recorded for 10 to 60 s, motors off, on its pad or carried by hand; signed",
}


class ModalAIStarling2:
    robot_id = "modalai_starling_2"
    model = "ModalAI Starling 2"

    manifest_schema = capture.MANIFEST_SCHEMA
    preview_series = tuple(logdata.SERIES)
    max_preview_step_ms = MAX_PREVIEW_STEP_MS
    max_preview_samples = int(PUBLIC_LIMITS["max_duration_s"] * VIO_HZ * 1.5)
    telemetry_note = "camera, IMU and VIO"
    telemetry_file = "telemetry.tar.gz"
    max_telemetry_bytes = MAX_TELEMETRY_BYTES
    speed_name = "speed_percent"        # nothing moves by itself: no speed in the order
    unattended = False                  # a person at the drone for every run (D41)

    def __init__(self):
        self._drone = None

    # ------------------------------------------------------------------ pure
    def task_types(self) -> Dict[str, str]:
        return dict(TASKS)

    def public_limits(self) -> dict:
        return dict(PUBLIC_LIMITS)

    @staticmethod
    def _limits(limits: Optional[dict]) -> dict:
        """The lab's file may hold only some limits (and model, firmware): the rest are the published ones."""
        return {**PUBLIC_LIMITS, **(limits or {})}

    def validate(self, task: Task, limits: Optional[dict] = None) -> Validation:
        lim = self._limits(limits)
        v = Validation()
        if task.robot != self.robot_id:
            v.errors.append(f"robot '{task.robot}' is not {self.robot_id}")
            return v
        if task.task not in TASKS:
            v.errors.append(f"task '{task.task}' unknown for {self.robot_id} (known: {', '.join(TASKS)})")
            return v
        p = task.params
        v.errors += [f"params: unknown field '{k}'" for k in sorted(set(p) - {"duration_s", "motion"})]
        d = p.get("duration_s")
        lo, hi = int(lim["min_duration_s"]), int(lim["max_duration_s"])
        if not isinstance(d, int) or isinstance(d, bool) or not lo <= d <= hi:
            v.errors.append(f"duration_s: integer from {lo} to {hi}")
        if p.get("motion") not in lim["motions"]:
            v.errors.append(f"motion: one of {', '.join(lim['motions'])}")
        if v.ok and self.telemetry_upper_bytes(task) > PLANNED_TELEMETRY_BYTES:
            v.errors.append(f"the data of {d} s could exceed {PLANNED_TELEMETRY_BYTES // 1_000_000} MB: a shorter capture")
        return v

    @staticmethod
    def telemetry_upper_bytes(task: Task) -> int:
        return int(task.params["duration_s"]) * BYTES_PER_S_UPPER + 1_000_000

    def estimate(self, task: Task, limits: Optional[dict] = None) -> Estimate:
        d = float(task.params["duration_s"])
        return Estimate(motion_s=d, motion_upper_s=d + 5, recording_upper_s=d + 5 + FETCH_AND_SIGN_S, segments=1)

    def program(self, task: Task, limits: Optional[dict] = None) -> List[list]:
        return [["voxl-logger", int(task.params["duration_s"]), task.params["motion"]]]

    def plan_text(self, task: Task, limits: Optional[dict] = None) -> str:
        p = task.params
        lim = self._limits(limits)
        return "\n".join([
            f"  device {self.model}, task {task.task}, order {task.order_id}",
            f"  record for {p['duration_s']} s: colour camera 1 fps, tracking camera 0.5 fps, IMU, VIO, pose",
            f"  motion: {p['motion']}: {MOTIONS[p['motion']]}",
            "  BEFORE YOU APPROVE: propellers OFF, lens caps OFF, the room lit, nobody in the cameras' view.",
            "  The drone is never armed and no motor turns; Ctrl+C stops the recording.",
            f"  The run counts only if VIO is OK for at least {lim['min_vio_ok_permille'] / 10:g}% of the time"
            + (f" and the drone moves less than {lim['still_max_displacement_mm']} mm." if p["motion"] == "still"
               else f" and the path is at least {lim['handheld_min_path_mm'] / 1000:g} m long."),
        ])

    def speed_percent(self, task: Task) -> int:
        return 0

    def limits_for_unattended(self, limits: dict, max_percent: int) -> dict:
        return dict(limits)

    def params_schema(self, task_type: str, limits: Optional[dict] = None) -> dict:
        lim = self._limits(limits)
        return {"type": "object", "additionalProperties": False, "required": ["duration_s", "motion"],
                "properties": {
                    "duration_s": {"type": "integer", "minimum": int(lim["min_duration_s"]),
                                   "maximum": int(lim["max_duration_s"]), "description": "seconds of recording"},
                    "motion": {"enum": list(lim["motions"]),
                               "description": "; ".join(f"{k}: {v}" for k, v in MOTIONS.items())}}}

    def example_order(self, task_type: str) -> dict:
        return {"schema": "roaas-task/1", "robot": self.robot_id, "task": task_type, "order_id": "my-capture-0001",
                "nonce": "<32 random lowercase hex characters, new for every order>",
                "issued_at_utc": "<now, e.g. 2026-12-15T10:00:00Z>", "params": {"duration_s": 30, "motion": "still"}}

    def duration_note(self) -> str:
        return (f"The capture lasts duration_s; copying the log from the drone and signing take up to "
                f"{FETCH_AND_SIGN_S} s more. The operator starts it at the drone.")

    def price_formula(self, task_type: str) -> dict:
        return {"formula": "base + per_second x duration_s", "base": "PLACEHOLDER", "per_second": "PLACEHOLDER"}

    def check_bounds(self, limits: Optional[dict] = None) -> Dict[str, List[int]]:
        lim = self._limits(limits)
        (x0, x1), (y0, y1), (z0, z1) = lim["space_mm"]
        return {"t_ms": [0, (int(lim["max_duration_s"]) + 5) * 1000], "x_mm": [x0, x1], "y_mm": [y0, y1],
                "z_mm": [z0, z1], "yaw_mdeg": [-180_001, 180_001], "features": [0, 1000], "vio_ok": [0, 1]}

    def crow_checks(self, limits: Optional[dict] = None) -> List[dict]:
        """Every channel with enough samples for the shortest capture, VIO OK for the published share, a plausible
        duration, and the preview (the VIO path) inside the published space."""
        from ...settlement.crow_terms import manifest_check
        lim = self._limits(limits)
        bounds = self.check_bounds(lim)
        lo_d, hi_d = int(lim["min_duration_s"]), int(lim["max_duration_s"])
        mins, maxs = logdata.min_samples(lo_d), logdata.min_samples(hi_d)
        chan = {p: _obj_req("samples", {"type": "integer", "minimum": mins[p], "maximum": maxs[p] * 2 + 10})
                for p in logdata.PIPES}
        series = list(self.preview_series)
        preview_props = {"t_ms": {"type": "array", "minItems": lo_d * VIO_HZ * 8 // 10, "maxItems": self.max_preview_samples,
                                  "items": {"type": "integer", "minimum": bounds["t_ms"][0], "maximum": bounds["t_ms"][1]}}}
        for s in series[1:]:
            lo, hi = bounds[s]
            preview_props[s] = {"type": "array", "items": {"type": "integer", "minimum": lo, "maximum": hi}}
        return [
            manifest_check("channels", ["stats", "channels"], {"type": "object", "required": logdata.PIPES,
                                                               "properties": chan}),
            manifest_check("vio-ok", ["summary", "vio_ok_permille"],
                           {"type": "integer", "minimum": int(lim["min_vio_ok_permille"]), "maximum": 1000}),
            manifest_check("duration", ["stats", "duration_ms"],
                           {"type": "integer", "minimum": (lo_d - 1) * 1000, "maximum": (hi_d + 5) * 1000}),
            manifest_check("preview-bounds", ["preview"], {"type": "object", "required": series,
                                                           "properties": preview_props}),
        ]

    def deliverable_claims(self) -> str:
        return ("motors off, every sensor channel recorded with enough samples and no gap, VIO OK for most of the "
                "capture, and a preview of the VIO path as integer series (time in ms, position in mm, yaw in "
                "millidegrees, tracked features, VIO OK)")

    def verify_preview(self, preview: dict, manifest: dict) -> List[CheckResult]:
        res = []
        bounds = self.check_bounds()
        n = len(preview.get("t_ms", []))
        res.append(CheckResult("preview-equal-lengths",
                               all(len(preview.get(s, [])) == n for s in self.preview_series) and n == preview.get("samples"),
                               f"{n} samples"))
        res.append(CheckResult("preview-integers", all(isinstance(x, int) and not isinstance(x, bool)
                                                       for s in self.preview_series for x in preview.get(s, []))))
        out = [f"{s}={x}" for s, (lo, hi) in bounds.items() for x in preview.get(s, []) if not lo <= x <= hi]
        res.append(CheckResult("preview-bounds", not out, f"{len(out)} outside" + (f", first {out[:3]}" if out else "")))
        t = preview.get("t_ms", [])
        steps = [b - a for a, b in zip(t, t[1:])]
        res.append(CheckResult("preview-time", all(1 <= d <= MAX_PREVIEW_STEP_MS for d in steps),
                               f"steps {min(steps, default=0)}..{max(steps, default=0)} ms"))
        return res

    def verify_episode_dir(self, episode_dir: Path, order_raw: Optional[bytes] = None,
                           fingerprint: Optional[str] = None) -> List[CheckResult]:
        """Every check on a full episode: signature, files, order, and the stats, summary and preview recomputed
        from the archive must equal the signed ones."""
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec

        ep = Path(episode_dir)
        res: List[CheckResult] = []
        body = (ep / "manifest.json").read_bytes()
        pub = serialization.load_pem_public_key((ep / "pubkey.pem").read_bytes())
        try:
            pub.verify(base64.b64decode((ep / "manifest.sig").read_text()), body, ec.ECDSA(hashes.SHA256()))
            res.append(CheckResult("signature", True))
        except InvalidSignature:
            return [CheckResult("signature", False, "manifest signature does not verify")]
        m = json.loads(body)
        fp = sha256_hex(pub.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo))
        res.append(CheckResult("manifest-names-signer", m.get("signer", {}).get("pubkey_sha256") == fp))
        if fingerprint:
            res.append(CheckResult("fingerprint", fp == fingerprint.lower().strip(), f"key {fp}"))
        for name, meta in m["files"].items():
            res.append(CheckResult(f"hash:{name}", (ep / name).is_file() and sha256_file(ep / name) == meta["sha256"]))
        res.append(CheckResult("status", m.get("status") == "completed", m.get("abort_reason") or ""))
        if order_raw is not None:
            res.append(CheckResult("order-bytes", sha256_hex(order_raw) == m["order"]["order_sha256"]))
        issued = m["order"].get("issued_at_utc")
        if issued and m.get("recorded_at_utc_iso"):
            t_i = dt.datetime.fromisoformat(issued.replace("Z", "+00:00"))
            t_r = dt.datetime.fromisoformat(m["recorded_at_utc_iso"].replace("Z", "+00:00"))
            res.append(CheckResult("recorded-after-issued", t_r >= t_i - dt.timedelta(seconds=2 * ISSUED_AHEAD_MAX_S)))
        if not all(r.ok for r in res):
            return res
        lim = {**PUBLIC_LIMITS, **m["program"]["thresholds"]}
        with tempfile.TemporaryDirectory() as d:
            try:
                log = logdata.unpack(ep / self.telemetry_file, Path(d))
                stats, summary, preview = logdata.analyse(log, m["task"]["params"], lim)
            except (logdata.LogError, OSError, ValueError, KeyError) as e:
                return res + [CheckResult("archive", False, str(e))]
        res.append(CheckResult("stats-match-data", stats == m["stats"]))
        res.append(CheckResult("summary-matches-data", summary == m["summary"],
                               ", ".join(c["id"] for c in summary["checks"] if not c["ok"]) or "all lab checks passed"))
        res.append(CheckResult("preview-matches-data", preview == m["preview"], f"{preview['samples']} VIO samples"))
        res.append(CheckResult("lab-checks", summary["all_ok"]))
        return res

    # ------------------------------------------------------------------ lab
    def default_connection(self) -> dict:
        return {"ssh_user": "root", "ssh_key": "", "ssh_port": 22, "ssh_known_hosts": ""}

    def _drone_for(self, host: str, **connection):
        if is_local_host(host):
            from .fake import FakeDrone
            return FakeDrone(host, **connection)
        from .link import SshDrone
        return SshDrone(host, **connection)

    def probe(self, host: str, **connection) -> RobotStatus:
        """Read-only: services, logger idle, free space, battery, VIO. Ready = no problem found."""
        try:
            st = self._drone_for(host, **connection).probe()
        except Exception as e:  # noqa: BLE001
            return RobotStatus(reachable=False, ready=False, reason=f"drone unreachable over SSH: {e}")
        problems = st.problems(self._limits(None))
        return RobotStatus(reachable=True, ready=not problems, reason="; ".join(problems))

    def execute(self, task: Task, *, host: str, robot_info: dict, approval, signer, out_dir: Path,
                deal: Deal, **connection) -> Episode:
        lab = self._limits(robot_info)
        for which, lim in (("public", PUBLIC_LIMITS), ("lab", lab)):
            v = self.validate(task, lim)
            if not v.ok:
                raise ValueError(f"task rejected by the {which} limits: " + "; ".join(v.errors))
        self._drone = self._drone_for(host, **connection)
        try:
            return capture.record(task, drone=self._drone, plan_text=self.plan_text(task, lab), limits=lab,
                                  robot_info=robot_info, approval=approval, signer=signer, out_dir=Path(out_dir),
                                  deal=deal)
        finally:
            self._drone = None

    def halt(self, wait_s: float = 20.0) -> bool:
        """Nothing on the drone moves by itself in a sensor_capture: stop the recording and return. Never raises."""
        capture.ABORT.set()
        if capture.IDLE.is_set():
            return True
        print("\n[agent] Ctrl+C during a capture: stopping voxl-logger on the drone (no motor is on)...", flush=True)
        drone = self._drone
        if drone is not None:
            try:
                drone.stop_logger()
            except Exception:  # noqa: BLE001
                pass
        capture.IDLE.wait(wait_s)
        return True


def _obj_req(name: str, node: dict) -> dict:
    return {"type": "object", "required": [name], "properties": {name: node}}
