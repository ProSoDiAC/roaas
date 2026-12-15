"""What the lab signs about a field_survey, and what a buyer recomputes from the archive (D44).

From the drone's log (`capture/`) and the lab PC's files (`survey/`: PX4's messages, the plan, the flight's outcome):
the path in the pad's frame, how many tracking frames saw each cell of the field, the flight's facts as PX4 reported
them, the lab's checks, and the integer preview Crow's adjudicators read. Pure Python and a pure function of the
files: the lab before signing and any verifier get the same numbers.

The pad's frame: the mean body pose (`vvhub_body_wrt_local`, what PX4 flies on) over the log's first second, when the
drone stands on its pad (the logger starts before the flight). x ahead, y right, z down; heights are -z.
"""
from __future__ import annotations

import bisect
import json
import math
import statistics
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from . import field as F
from . import logdata

SERIES = ["t_ms", "x_mm", "y_mm", "h_mm", "yaw_mdeg", "features", "vio_ok"]
PAD_WINDOW_NS = 1_000_000_000
# The lab's limits the signed summary used: signed with it, so any verifier recomputes the same summary.
THRESHOLDS = ("field_mm", "cell_mm", "space_mm", "min_vio_ok_permille", "min_cell_views", "reach_check_mm",
              "height_tolerance_mm", "min_flight_permille", "max_range_mm", "max_speed_mm_s", "min_speed_mm_s",
              "plan_min_views", "max_passes")
ARMED_FLAG = 128
LANDED_ON_GROUND = 1


def plan_of(params: dict, limits: dict, cam: Optional[F.Camera] = None) -> F.Plan:
    """The plan of an order, from the published field and camera model (never from a flight's files)."""
    return F.plan_for(F.Field.from_limits(limits), int(params["height_cm"]) * 10, int(params["duration_s"]),
                      cam or F.starling2_tracking(), max_speed_mm_s=int(limits["max_speed_mm_s"]),
                      min_speed_mm_s=int(limits["min_speed_mm_s"]), frame_period_s=_tracking_period_s(),
                      max_range_mm=float(limits["max_range_mm"]), min_views=int(limits["plan_min_views"]),
                      max_passes=int(limits["max_passes"]))


def _tracking_period_s() -> float:
    return next(c["period_ms"] for c in logdata.CHANNELS if c["pipe"] == "tracking") / 1000


# --- poses ------------------------------------------------------------------------------------------------------

def body_poses(rows) -> Tuple[List[int], List[F.Pose]]:
    """`vvhub_body_wrt_local` rows as (timestamps in ns, poses in mm and radians, local frame)."""
    t = logdata.timestamps(rows)
    poses = [F.Pose(0, 1000 * float(r["T_ch_wrt_par_x(m)"]), 1000 * float(r["T_ch_wrt_par_y(m)"]),
                    1000 * float(r["T_ch_wrt_par_z(m)"]), float(r["roll(rad)"]), float(r["pitch(rad)"]),
                    float(r["yaw(rad)"])) for r in rows]
    return t, poses


def pad_frame(t: Sequence[int], poses: Sequence[F.Pose]) -> F.PadFrame:
    if not poses:
        raise logdata.LogError("no body pose in the log")
    first = [p for ti, p in zip(t, poses) if ti - t[0] <= PAD_WINDOW_NS]
    return F.PadFrame.mean_of(first)


def pose_at(t_ns: int, t: Sequence[int], poses: Sequence[F.Pose]) -> Optional[F.Pose]:
    """The pose at `t_ns`, interpolated between the two samples around it; None outside the samples."""
    i = bisect.bisect_left(t, t_ns)
    if i < len(t) and t[i] == t_ns:
        return poses[i]
    if i == 0 or i >= len(t):
        return None
    a, b = poses[i - 1], poses[i]
    f = (t_ns - t[i - 1]) / (t[i] - t[i - 1])
    dyaw = math.atan2(math.sin(b.yaw - a.yaw), math.cos(b.yaw - a.yaw))
    return F.Pose(0, a.x + f * (b.x - a.x), a.y + f * (b.y - a.y), a.z + f * (b.z - a.z),
                  a.roll + f * (b.roll - a.roll), a.pitch + f * (b.pitch - a.pitch), a.yaw + f * dyaw)


def frame_poses(frame_rows, t: Sequence[int], poses: Sequence[F.Pose], pad: F.PadFrame) -> List[F.Pose]:
    """The body's pose, in the pad's frame, when each camera frame was taken (frames outside the poses are left out);
    `t_ms` is the frame's index."""
    out = []
    for i, ts in enumerate(logdata.timestamps(frame_rows)):
        p = pose_at(ts, t, poses)
        if p is not None:
            q = pad.pose(p)
            out.append(F.Pose(i, q.x, q.y, q.z, q.roll, q.pitch, q.yaw))
    return out


# --- PX4's own account ----------------------------------------------------------------------------------------

def mode_name(custom_mode: int) -> str:
    from .flight import mode_name as name, mode_of
    return name(mode_of(int(custom_mode)))


def flight_facts(mavlink_jsonl: Path) -> dict:
    """What PX4 said during the job (`mavlink.jsonl`, as the lab PC received it): how long it was armed, the modes in
    order, whether it ended landed and disarmed, its failsafe messages, the highest point above the start."""
    armed_t, modes, last_armed, last_landed, failsafes, z0, top, n = [], [], None, None, 0, None, 0.0, 0
    p = Path(mavlink_jsonl)
    if p.is_file():
        for line in p.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            m = json.loads(line)
            n += 1
            kind = m.get("msg")
            if kind == "HEARTBEAT":
                last_armed = bool(int(m["base_mode"]) & ARMED_FLAG)
                if last_armed:
                    armed_t.append(int(m["t_lab_ms"]))
                name = mode_name(m["custom_mode"])
                if not modes or modes[-1] != name:
                    modes.append(name)
            elif kind == "EXTENDED_SYS_STATE":
                last_landed = int(m["landed_state"])
            elif kind == "STATUSTEXT" and "failsafe" in str(m.get("text", "")).lower():
                failsafes += 1
            elif kind == "LOCAL_POSITION_NED":
                z = float(m["z"]) * 1000
                z0 = z if z0 is None else z0
                top = max(top, z0 - z)
    return {"messages": n, "armed": bool(armed_t), "armed_ms": armed_t[-1] - armed_t[0] if armed_t else 0,
            "modes": modes, "disarmed_at_end": last_armed is False, "landed_at_end": last_landed == LANDED_ON_GROUND,
            "failsafe_messages": failsafes, "max_height_mm": int(round(top))}


def read_outcome(survey_dir: Path) -> dict:
    p = Path(survey_dir) / "flight.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}


# --- the whole analysis ---------------------------------------------------------------------------------------

def analyse(log: Path, survey_dir: Path, params: dict, limits: dict) -> Tuple[dict, dict, dict, dict]:
    """(stats, summary, preview, coverage) of one field_survey. `params`: the order's; `limits`: the lab's (the
    THRESHOLDS among them are signed in the manifest)."""
    log, survey_dir = Path(log), Path(survey_dir)
    info = logdata.read_info(log)
    channels, rows = logdata.channel_stats(log)
    missing = [p for p in logdata.PIPES if not rows[p] and channels[p]["samples"] == 0]
    gaps = sum(c.get("gaps", 0) + (0 if c.get("timestamps_increasing", True) else 1) for c in channels.values())
    dropped = sum(1 for c in channels.values() if c.get("dropped_data"))
    frames_ok = all(c.get("images_match_rows", True) for c in channels.values())
    vio = logdata.vio_stats(rows["qvio"])

    t, local = body_poses(rows["vvhub_body_wrt_local"])
    pad = pad_frame(t, local)
    poses = [pad.pose(p) for p in local]
    cam, ground, cam_source = F.camera_from_files(log)
    fld = F.Field.from_limits(limits)
    shots = frame_poses(rows["tracking"], t, local, pad)
    counts = F.coverage(cam, fld, shots, float(limits["max_range_mm"]), floor_z_mm=ground)
    coverage = {"cell_mm": fld.cell_mm, "field_mm": [list(fld.x_mm), list(fld.y_mm)], "nx": fld.nx, "ny": fld.ny,
                "frames": len(shots), "min": min(counts), "unseen": sum(1 for c in counts if c == 0),
                "counts": counts}

    plan_file = survey_dir / "plan.json"
    plan_doc = json.loads(plan_file.read_text(encoding="utf-8")) if plan_file.is_file() else None
    try:
        expected = plan_of(params, limits).as_json()
    except F.PlanError:
        expected = None
    height = int(params["height_cm"]) * 10
    heights = [-p.z for p in poses]
    aloft = [h for h in heights if h > height / 2]
    median_h = int(statistics.median(aloft)) if aloft else 0
    reach = float(limits["reach_check_mm"])
    wps = (plan_doc or {}).get("waypoints", [])
    far = [w["what"] for w in wps
           if min((math.dist((w["x_mm"], w["y_mm"], w["z_mm"]), (p.x, p.y, p.z)) for p in poses), default=1e12) > reach]
    (x0, x1), (y0, y1), (h0, h1) = limits["space_mm"]
    outside = sum(1 for p in poses if not (x0 <= p.x <= x1 and y0 <= p.y <= y1 and h0 <= -p.z <= h1))
    facts = flight_facts(survey_dir / "mavlink.jsonl")
    outcome = read_outcome(survey_dir)

    stats = {"duration_ms": int(round(float(info.get("duration_s", 0)) * 1000)),
             "start_time_date": info.get("start_time_date"), "log_format_version": info.get("log_format_version"),
             "channels": channels, "vio": vio,
             "pad": {"x_mm": int(round(pad.x)), "y_mm": int(round(pad.y)), "z_mm": int(round(pad.z)),
                     "yaw_mdeg": logdata.mdeg(pad.yaw)},
             "path": {"samples": len(poses), "max_height_mm": int(round(max(heights, default=0))),
                      "median_height_aloft_mm": median_h, "outside_space": outside, "waypoints_missed": far},
             "camera": cam_source, "floor_below_body_mm": int(round(ground)), "flight": facts}

    d = int(params["duration_s"])
    mins = logdata.min_samples(d)
    checks = [
        {"id": "all-channels", "ok": not missing},
        {"id": "enough-samples", "ok": all(channels[p]["samples"] >= mins[p] for p in logdata.PIPES)},
        {"id": "samples-match-logger",
         "ok": all(channels[p].get("logger_samples") == channels[p]["samples"] for p in logdata.PIPES if p not in missing)},
        {"id": "images-match-rows", "ok": frames_ok},
        {"id": "no-dropped-data", "ok": dropped == 0},
        {"id": "continuity", "ok": gaps == 0},
        {"id": "vio-ok", "ok": vio["ok_permille"] >= int(limits["min_vio_ok_permille"])},
        {"id": "plan-matches-order", "ok": plan_doc is not None and plan_doc == expected},
        {"id": "flown", "ok": bool(outcome.get("completed")) and not outcome.get("took_over")},
        {"id": "landed-disarmed", "ok": facts["armed"] and facts["landed_at_end"] and facts["disarmed_at_end"]},
        {"id": "no-failsafe", "ok": facts["failsafe_messages"] == 0 and not outcome.get("failsafe")},
        {"id": "long-enough", "ok": facts["armed_ms"] >= d * int(limits["min_flight_permille"])},
        {"id": "inside-space", "ok": outside == 0},
        {"id": "height", "ok": abs(median_h - height) <= int(limits["height_tolerance_mm"])},
        {"id": "waypoints-reached", "ok": bool(wps) and not far},
        {"id": "every-cell-seen", "ok": coverage["min"] >= int(limits["min_cell_views"])},
    ]
    summary = {"checks": checks, "spec_violations": dropped, "continuity_violations": gaps,
               "vio_ok_permille": vio["ok_permille"], "cells_unseen": coverage["unseen"],
               "all_ok": all(c["ok"] for c in checks)}
    return stats, summary, preview(rows["vvhub_body_wrt_local"], poses, rows["qvio"]), coverage


def preview(pose_rows, poses: Sequence[F.Pose], vio_rows) -> dict:
    """The checkable preview: every body pose as INTEGER series (Crow's checks read integers only), in the pad's frame:
    time in ms from the first pose, position in mm, height above the pad in mm, yaw in millidegrees, and VIO's tracked
    features and OK flag at that moment (its latest sample)."""
    if not poses:
        return {"samples": 0, **{s: [] for s in SERIES}}
    t = logdata.timestamps(pose_rows)
    tv = logdata.timestamps(vio_rows)
    feats, oks = [], []
    for ts in t:
        i = max(0, bisect.bisect_right(tv, ts) - 1)
        r = vio_rows[i] if vio_rows else None
        feats.append(int(r["features"]) if r else 0)
        oks.append(1 if r and int(r["state"]) == logdata.VIO_OK else 0)
    return {"samples": len(poses), "source": "vvhub_body_wrt_local in the pad's frame; features and vio_ok from qvio",
            "t_ms": [(x - t[0]) // 1_000_000 for x in t],
            "x_mm": [int(round(p.x)) for p in poses],
            "y_mm": [int(round(p.y)) for p in poses],
            "h_mm": [int(round(-p.z)) for p in poses],
            "yaw_mdeg": [logdata.mdeg(p.yaw) for p in poses],
            "features": feats, "vio_ok": oks}


def grid_text(coverage: Dict) -> str:
    """The coverage as text rows (y from the field's right edge down), one character per cell: '.' unseen, 1-9, '+'."""
    nx, c = coverage["nx"], coverage["counts"]
    rows = []
    for j in reversed(range(coverage["ny"])):
        rows.append("".join("." if v == 0 else str(v) if v < 10 else "+" for v in c[j * nx:(j + 1) * nx]))
    return "\n".join(rows)
