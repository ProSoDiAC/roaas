"""ModalAI Starling 2 adapter (the second device of ROaaS; the interface is roaas/robots/base.py, D41, D44).

Task type
  field_survey  params {height_cm, duration_s}   the drone flies over the lab's published field at the ordered height
                for about the ordered time, recording its cameras, IMU, VIO and PX4's messages, and delivers the
                field's state: every 10 cm cell seen by the calibrated tracking camera, a top-down image of the field,
                and the flight's sensor data, signed

The flight is automatic, from the lab PC over MAVLink (flight.py), in any of the lab PC's approval modes (on-site,
email, automatic: the user, 2026-12-15), but never without the pilot: no mode flies unless the pilot's RC
transmitter is connected, and the pilot can take over at any moment, as the CR3A's controller can stop the arm. The
recording goes over SSH (link.py). A host on this machine means the fake drone (fake.py, a simulated flight), and the
manifest then says `recorder.simulator: true`.

`sensor_capture` (D42: a recording with the motors off) was the base this task is built on; it is no longer sold
(D44): a buyer buys a flight.
"""
from __future__ import annotations

import base64
import datetime as dt
import json
import math
import tempfile
from pathlib import Path
from typing import Dict, List, Optional

from ...core.approval import is_local_host
from ...core.canonical import sha256_file, sha256_hex
from ...core.model import CheckResult, Deal, Episode, Estimate, RobotStatus, Task, Validation
from ...core.tasks import ISSUED_AHEAD_MAX_S
from . import capture, logdata, survey
from .field import PlanError

PUBLIC_LIMITS = json.loads((Path(__file__).parent / "public_limits.json").read_text(encoding="utf-8"))
FETCH_AND_SIGN_S = 120                  # copying the log back, the field's image, packing and signing, at most
MAX_PREVIEW_STEP_MS = 500
POSE_HZ = 30
# Bytes per second at most in the archive while the logger runs: tracking PNG 1.03 MB every 2 s (stored without
# compression; about half once packed), colour JPEG up to 450 kB every 5 s, IMU about 1 kHz of 90-byte rows, VIO and
# pose at 30 Hz.
BYTES_PER_S_UPPER = 515_000 + 90_000 + 100_000 + 20_000
MAX_TELEMETRY_BYTES = 100_000_000       # the job API's upload limit (cloud/src/lab.ts)
PLANNED_TELEMETRY_BYTES = 80_000_000    # an order whose upper estimate exceeds this is refused
PARAMS = ("height_cm", "duration_s")

TASKS = {
    "field_survey": "an automatic flight over the lab's published field (4 x 2 m of floor, kept clear) at 1.0 to 1.5 m "
                    "for 40 to 90 s: every 10 cm cell seen by the calibrated tracking camera, a top-down image of the "
                    "field, and the flight's sensor data (cameras, IMU, VIO, PX4's messages), signed; the pilot's "
                    "transmitter connected throughout",
}


def _max_logged_s(lim: dict) -> float:
    """The longest a log can run: the longest flight's watch, the time on the pad before it, and the logger's margin."""
    return int(lim["max_duration_s"]) * 1.5 + 20 + capture.PRE_FLIGHT_S + 60


class ModalAIStarling2:
    robot_id = "modalai_starling_2"
    model = "ModalAI Starling 2"

    manifest_schema = capture.MANIFEST_SCHEMA
    preview_series = tuple(survey.SERIES)
    max_preview_step_ms = MAX_PREVIEW_STEP_MS
    max_preview_samples = int(_max_logged_s(PUBLIC_LIMITS) * POSE_HZ * 1.25)
    telemetry_note = "camera, IMU, VIO and flight"
    telemetry_file = "telemetry.tar.gz"
    max_telemetry_bytes = MAX_TELEMETRY_BYTES
    speed_name = "speed (percent of 1 m/s, chosen by the lab's plan)"
    # The lab PC may approve by email or automatically (D44): the probe still refuses unless the pilot's transmitter
    # is connected, so no approval mode flies without the pilot.
    unattended = True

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

    def plan(self, task: Task, limits: Optional[dict] = None):
        return survey.plan_of(task.params, self._limits(limits))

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
        v.errors += [f"params: unknown field '{k}'" for k in sorted(set(p) - set(PARAMS))]
        for name, lo, hi in (("height_cm", lim["min_height_cm"], lim["max_height_cm"]),
                             ("duration_s", lim["min_duration_s"], lim["max_duration_s"])):
            x = p.get(name)
            if not isinstance(x, int) or isinstance(x, bool) or not int(lo) <= x <= int(hi):
                v.errors.append(f"{name}: integer from {lo} to {hi}")
        if not v.ok:
            return v
        try:
            plan = self.plan(task, lim)
        except PlanError as e:
            v.errors.append(f"no path over the field fits this order: {e}")
            return v
        if self.telemetry_upper_bytes(task, plan) > PLANNED_TELEMETRY_BYTES:
            v.errors.append(f"the data of a {p['duration_s']} s flight could exceed "
                            f"{PLANNED_TELEMETRY_BYTES // 1_000_000} MB: a shorter flight")
        return v

    def telemetry_upper_bytes(self, task: Task, plan=None) -> int:
        plan = plan or self.plan(task)
        seconds = plan.predicted_flight_s + capture.PRE_FLIGHT_S + capture.POST_LANDING_S + 10
        return int(seconds * BYTES_PER_S_UPPER) + 1_000_000

    def estimate(self, task: Task, limits: Optional[dict] = None) -> Estimate:
        plan = self.plan(task, limits)
        return Estimate(motion_s=float(plan.predicted_flight_s), motion_upper_s=capture.max_flight_s(plan),
                        recording_upper_s=capture.max_flight_s(plan) + capture.PRE_FLIGHT_S + FETCH_AND_SIGN_S,
                        segments=plan.passes)

    def program(self, task: Task, limits: Optional[dict] = None) -> List[list]:
        """The plan's waypoints in the pad's frame: [what, x_mm, y_mm, z_mm (down), yaw_mdeg]."""
        return [[w["what"], w["x_mm"], w["y_mm"], w["z_mm"], w["yaw_mdeg"]]
                for w in self.plan(task, limits).as_json()["waypoints"]]

    def plan_text(self, task: Task, limits: Optional[dict] = None) -> str:
        lim = self._limits(limits)
        plan = self.plan(task, lim)
        (fx0, fx1), (fy0, fy1) = lim["field_mm"]
        (sx0, sx1), (sy0, sy1), (_, sh1) = lim["space_mm"]
        lines = [
            f"  device {self.model}, task {task.task}, order {task.order_id}",
            f"  AN AUTOMATIC FLIGHT over the field ({(fx1 - fx0) / 1000:g} x {(fy1 - fy0) / 1000:g} m), "
            f"{plan.passes} pass{'es' if plan.passes > 1 else ''} at {plan.height_mm / 1000:g} m, "
            f"{plan.speed_mm_s} mm/s, about {plan.predicted_flight_s} s in the air",
            f"  flight space: x {sx0 / 1000:g} to {sx1 / 1000:g} m ahead of the pad, y {sy0 / 1000:g} to "
            f"{sy1 / 1000:g} m to its right, up to {sh1 / 1000:g} m: it lands if it leaves it",
            "  waypoints (from the pad, m): " + ", ".join(
                f"{w.what} ({w.x / 1000:g}, {w.y / 1000:g})" for w in plan.waypoints),
            "  BEFORE YOU APPROVE: the pilot holds the transmitter, linked; propellers and guards ON; lens caps OFF;",
            "  the field and the flight space clear of people, robots and things; the drone on its pad, facing the mark.",
            "  The pilot can take over at any moment (the lab then stops commanding). Ctrl+C here: hold, then land.",
            f"  The flight counts only if every cell is seen, the drone stays in the space at "
            f"{plan.height_mm / 1000:g} m (+/- {lim['height_tolerance_mm'] / 1000:g}), and lands and disarms.",
        ]
        return "\n".join(lines)

    def speed_percent(self, task: Task) -> int:
        try:
            plan = self.plan(task)
        except (PlanError, KeyError, TypeError, ValueError):
            return 100
        return int(math.ceil(100 * plan.speed_mm_s / int(PUBLIC_LIMITS["full_speed_mm_s"])))

    def limits_for_unattended(self, limits: dict, max_percent: int) -> dict:
        lim = dict(limits)
        cap = int(lim.get("full_speed_mm_s", PUBLIC_LIMITS["full_speed_mm_s"])) * int(max_percent) // 100
        lim["max_speed_mm_s"] = min(int(lim.get("max_speed_mm_s", PUBLIC_LIMITS["max_speed_mm_s"])), cap)
        return lim

    def params_schema(self, task_type: str, limits: Optional[dict] = None) -> dict:
        lim = self._limits(limits)
        return {"type": "object", "additionalProperties": False, "required": list(PARAMS),
                "properties": {
                    "height_cm": {"type": "integer", "minimum": int(lim["min_height_cm"]),
                                  "maximum": int(lim["max_height_cm"]),
                                  "description": "the flight's height above the floor (lower: sharper images)"},
                    "duration_s": {"type": "integer", "minimum": int(lim["min_duration_s"]),
                                   "maximum": int(lim["max_duration_s"]),
                                   "description": "seconds in the air, about: a longer flight flies more passes, "
                                                  "slower, and sees every cell more times"}}}

    def example_order(self, task_type: str) -> dict:
        return {"schema": "roaas-task/1", "robot": self.robot_id, "task": task_type, "order_id": "my-survey-0001",
                "nonce": "<32 random lowercase hex characters, new for every order>",
                "issued_at_utc": "<now, e.g. 2026-12-15T10:00:00Z>", "params": {"height_cm": 125, "duration_s": 60}}

    def duration_note(self) -> str:
        return (f"The flight lasts about duration_s; copying the log from the drone, making the field's image and "
                f"signing take up to {FETCH_AND_SIGN_S} s more. The pilot must be at the drone with the transmitter.")

    def price_formula(self, task_type: str) -> dict:
        return {"formula": "base + per_second x duration_s", "base": "PLACEHOLDER", "per_second": "PLACEHOLDER"}

    def check_bounds(self, limits: Optional[dict] = None) -> Dict[str, List[int]]:
        lim = self._limits(limits)
        (x0, x1), (y0, y1), (h0, h1) = lim["space_mm"]
        return {"t_ms": [0, int(_max_logged_s(lim) * 1000)], "x_mm": [x0, x1], "y_mm": [y0, y1], "h_mm": [h0, h1],
                "yaw_mdeg": [-180_001, 180_001], "features": [0, 1000], "vio_ok": [0, 1]}

    def crow_checks(self, limits: Optional[dict] = None) -> List[dict]:
        """Every channel with enough samples for the shortest flight, VIO OK for the published share, the lab's account
        of the flight (completed, not taken over, no failsafe, landed and disarmed), PX4's own (armed long enough,
        landed and disarmed at the end, no failsafe message), every cell of the field seen, and the path (the
        preview) inside the published flight space."""
        from ...settlement.crow_terms import manifest_check
        lim = self._limits(limits)
        bounds = self.check_bounds(lim)
        lo_d, hi_d = int(lim["min_duration_s"]), int(lim["max_duration_s"])
        mins = logdata.min_samples(lo_d)
        longest = _max_logged_s(lim)
        chan = {c["pipe"]: _obj_req("samples", {"type": "integer", "minimum": mins[c["pipe"]],
                                                "maximum": int(longest * 1000 / c["period_ms"] * 1.25) + 10})
                for c in logdata.CHANNELS}
        series = list(self.preview_series)
        preview_props = {"t_ms": {"type": "array", "minItems": lo_d * POSE_HZ * 8 // 10, "maxItems": self.max_preview_samples,
                                  "items": {"type": "integer", "minimum": bounds["t_ms"][0], "maximum": bounds["t_ms"][1]}}}
        for s in series[1:]:
            lo, hi = bounds[s]
            preview_props[s] = {"type": "array", "items": {"type": "integer", "minimum": lo, "maximum": hi}}
        (fx0, fx1), (fy0, fy1) = lim["field_mm"]
        cell = int(lim["cell_mm"])
        nx, ny = (fx1 - fx0) // cell, (fy1 - fy0) // cell
        return [
            manifest_check("channels", ["stats", "channels"], {"type": "object", "required": logdata.PIPES,
                                                               "properties": chan}),
            manifest_check("vio-ok", ["summary", "vio_ok_permille"],
                           {"type": "integer", "minimum": int(lim["min_vio_ok_permille"]), "maximum": 1000}),
            manifest_check("flight", ["flight"], {
                "type": "object", "required": ["completed", "took_over", "failsafe", "landed", "disarmed"],
                "properties": {"completed": {"const": True}, "took_over": {"const": False}, "failsafe": {"const": False},
                               "landed": {"const": True}, "disarmed": {"const": True}}}),
            manifest_check("landed", ["stats", "flight"], {
                "type": "object", "required": ["armed", "armed_ms", "landed_at_end", "disarmed_at_end", "failsafe_messages"],
                "properties": {"armed": {"const": True},
                               "armed_ms": {"type": "integer", "minimum": lo_d * int(lim["min_flight_permille"]),
                                            "maximum": int((hi_d * 1.5 + 20) * 1000)},
                               "landed_at_end": {"const": True}, "disarmed_at_end": {"const": True},
                               "failsafe_messages": {"type": "integer", "minimum": 0, "maximum": 0}}}),
            manifest_check("coverage", ["coverage"], {
                "type": "object", "required": ["cell_mm", "field_mm", "nx", "ny", "counts"],
                "properties": {"cell_mm": {"const": cell}, "field_mm": {"const": [[fx0, fx1], [fy0, fy1]]},
                               "nx": {"const": nx}, "ny": {"const": ny},
                               "counts": {"type": "array", "minItems": nx * ny, "maxItems": nx * ny,
                                          "items": {"type": "integer", "minimum": int(lim["min_cell_views"]),
                                                    "maximum": 100_000}}}}),
            manifest_check("preview-bounds", ["preview"], {"type": "object", "required": series,
                                                           "properties": preview_props}),
        ]

    def deliverable_claims(self) -> str:
        return ("an automatic flight over the published field, completed, landed and disarmed, never taken over and "
                "with no failsafe; every 10 cm cell of the field seen by the calibrated tracking camera (the coverage "
                "grid); every sensor channel recorded with enough samples and no gap, VIO OK for most of the flight; "
                "and a preview of the path in the pad's frame as integer series (time in ms, position and height in "
                "mm, yaw in millidegrees, tracked features, VIO OK)")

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
        """Every check on a full episode: signature, files, order, and the stats, summary, preview and coverage
        recomputed from the archive must equal the signed ones; the plan, the flight's account and the field's image
        in the archive must be the signed ones."""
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
                log_dir, sdir = logdata.unpack(ep / self.telemetry_file, Path(d))
                stats, summary, preview, coverage = survey.analyse(log_dir, sdir, m["task"]["params"], lim)
                plan_doc = json.loads((sdir / "plan.json").read_text(encoding="utf-8"))
                image = sdir / "field.png"
                image_sha = sha256_file(image) if image.is_file() else None
            except (logdata.LogError, OSError, ValueError, KeyError) as e:
                return res + [CheckResult("archive", False, str(e))]
            outcome = survey.read_outcome(sdir)
        res.append(CheckResult("stats-match-data", stats == m["stats"]))
        res.append(CheckResult("summary-matches-data", summary == m["summary"],
                               ", ".join(c["id"] for c in summary["checks"] if not c["ok"]) or "all lab checks passed"))
        res.append(CheckResult("preview-matches-data", preview == m["preview"], f"{preview['samples']} poses"))
        res.append(CheckResult("coverage-matches-data", coverage == m["coverage"],
                               f"{coverage['nx'] * coverage['ny']} cells, fewest views {coverage['min']}"))
        res.append(CheckResult("plan-is-signed", plan_doc == m["program"]["plan"]))
        res.append(CheckResult("flight-is-signed", outcome == m["flight"], outcome.get("reason", "")))
        res.append(CheckResult("field-image-is-signed",
                               image_sha == ((m.get("field_image") or {}).get("sha256")),
                               "no image" if image_sha is None else f"sha256 {image_sha[:16]}..."))
        res.append(CheckResult("lab-checks", summary["all_ok"]))
        return res

    # ------------------------------------------------------------------ lab
    def default_connection(self) -> dict:
        return {"ssh_user": "root", "ssh_key": "", "ssh_port": 22, "ssh_known_hosts": "", "mavlink_url": ""}

    def _drone_for(self, host: str, **connection):
        if is_local_host(host):
            from .fake import FakeDrone
            return FakeDrone(host, **connection)
        from .link import SshDrone
        return SshDrone(host, **connection)

    def probe(self, host: str, **connection) -> RobotStatus:
        """Read-only: services, logger idle, free space, battery, VIO over SSH; PX4 over MAVLink (listening only):
        disarmed, on the ground, local position, the pilot's transmitter, pre-arm checks. Ready = no problem found."""
        try:
            drone = self._drone_for(host, **connection)
            st = drone.probe()
        except Exception as e:  # noqa: BLE001
            return RobotStatus(reachable=False, ready=False, reason=f"drone unreachable over SSH: {e}")
        lim = self._limits(None)
        problems = st.problems(lim) + capture.px4_problems(drone, lim)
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
            return capture.record(task, drone=self._drone, plan=self.plan(task, lab),
                                  plan_text=self.plan_text(task, lab), limits=lab, robot_info=robot_info,
                                  approval=approval, signer=signer, out_dir=Path(out_dir), deal=deal)
        finally:
            self._drone = None

    def halt(self, wait_s: float = 20.0) -> bool:
        """Ctrl+C: the flight holds, then lands, and waits for PX4's disarm (the flight's own fault path); the logger
        is stopped after it. Waits for the landing up to 90 s. Never raises."""
        capture.ABORT.set()
        if capture.IDLE.is_set():
            return True
        print("\n[agent] Ctrl+C during a flight: hold, then land; the pilot keeps the transmitter...", flush=True)
        return capture.IDLE.wait(max(wait_s, 90.0))


def _obj_req(name: str, node: dict) -> dict:
    return {"type": "object", "required": [name], "properties": {name: node}}
