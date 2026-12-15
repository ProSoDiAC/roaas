"""The field of `field_survey` (D44): its geometry, the tracking camera's model, the path and the coverage.

Frames. The local frame is PX4's (and VOXL's VIO): north-east-down from the take-off pad, x along the drone's heading
when it was set down, y to its right, z down; the drone is always set down on the pad facing the same way, so the
field's coordinates hold from flight to flight. Everything here is in millimetres, degrees and seconds unless a name
says otherwise. The field is a rectangle of the floor (z = 0, the pad's level).

The camera. The tracking camera (AR0144, 1280x800, global shutter) has an OpenCV fisheye calibration on the drone
(`/data/modalai/opencv_tracking_intrinsics.yml`) and a mount in `extrinsics.conf` (`imu_apps -> tracking`, RPY in
degrees, intrinsic X-Y-Z: R = Rx(roll) Ry(pitch) Rz(yaw)). With the Starling 2's [0, 40, 90] the optical axis looks
forward and 50 degrees below the horizon, image right is the drone's right: it sees the floor from just behind the
drone to several metres ahead. The body's attitude is PX4's: R = Rz(yaw) Ry(pitch) Rx(roll).

Pure Python on purpose: the lab PC computes the coverage, a buyer recomputes it, and neither needs numpy.
"""
from __future__ import annotations

import math
import functools
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional, Sequence

Vec = tuple[float, float, float]
Mat = tuple[Vec, Vec, Vec]


# --- small linear algebra -------------------------------------------------------------------------------------

def _rx(a: float) -> Mat:
    c, s = math.cos(a), math.sin(a)
    return ((1.0, 0.0, 0.0), (0.0, c, -s), (0.0, s, c))


def _ry(a: float) -> Mat:
    c, s = math.cos(a), math.sin(a)
    return ((c, 0.0, s), (0.0, 1.0, 0.0), (-s, 0.0, c))


def _rz(a: float) -> Mat:
    c, s = math.cos(a), math.sin(a)
    return ((c, -s, 0.0), (s, c, 0.0), (0.0, 0.0, 1.0))


def _mm(a: Mat, b: Mat) -> Mat:
    return tuple(tuple(sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)) for i in range(3))  # type: ignore


def _mv(a: Mat, v: Sequence[float]) -> Vec:
    return tuple(a[i][0] * v[0] + a[i][1] * v[1] + a[i][2] * v[2] for i in range(3))  # type: ignore


def _mtv(a: Mat, v: Sequence[float]) -> Vec:
    """a transposed times v."""
    return tuple(a[0][i] * v[0] + a[1][i] * v[1] + a[2][i] * v[2] for i in range(3))  # type: ignore


def attitude(roll: float, pitch: float, yaw: float) -> Mat:
    """Body to local, PX4's convention (radians)."""
    return _mm(_rz(yaw), _mm(_ry(pitch), _rx(roll)))


def mount(rpy_deg: Sequence[float]) -> Mat:
    """Child to parent from an `extrinsics.conf` RPY (degrees, intrinsic X-Y-Z)."""
    r, p, y = (math.radians(a) for a in rpy_deg)
    return _mm(_rx(r), _mm(_ry(p), _rz(y)))


# --- the camera -----------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Camera:
    """OpenCV fisheye (Kannala-Brandt, four coefficients) and its mount on the body."""
    fx: float
    fy: float
    cx: float
    cy: float
    k: tuple[float, float, float, float]
    width: int
    height: int
    r_body_cam: Mat               # camera axes in the body frame (columns: image right, image down, optical axis)
    t_body_cam_mm: Vec            # camera centre in the body frame
    max_theta_deg: float = 75.0   # rays further from the optical axis are not used (the calibration's edge)
    margin_px: int = 16

    def project(self, p_cam_mm: Sequence[float]) -> Optional[tuple[float, float]]:
        x, y, z = p_cam_mm
        r = math.hypot(x, y)
        theta = math.atan2(r, z)
        if theta > math.radians(self.max_theta_deg):
            return None
        t2 = theta * theta
        k1, k2, k3, k4 = self.k
        theta_d = theta * (1 + t2 * (k1 + t2 * (k2 + t2 * (k3 + t2 * k4))))
        scale = theta_d / r if r > 1e-9 else 1.0 / max(z, 1e-9)
        u = self.fx * x * scale + self.cx
        v = self.fy * y * scale + self.cy
        m = self.margin_px
        if not (m <= u <= self.width - 1 - m and m <= v <= self.height - 1 - m):
            return None
        return u, v


def starling2_tracking(intrinsics: Optional[dict] = None, extrinsics: Optional[dict] = None) -> Camera:
    """The Starling 2's tracking camera, from the drone's own files when given (as parsed dicts), else the values
    read on the lab's drone on 2026-12-15 (calibration of 2023-03-02, reprojection error 0.33 px)."""
    intr = intrinsics or {
        "M": [544.81206089398120, 0.0, 664.71312456535179, 0.0, 545.07335039582347, 392.66412852780860, 0, 0, 1],
        "D": [-0.044427369563753330, 0.054997787163051585, -0.041851121753051009, 0.0093308351015763593],
        "width": 1280, "height": 800,
    }
    ext = extrinsics or {
        "body_imu": {"T": [0.0407, -0.006, -0.0188], "RPY": [0, 0, 0]},
        "imu_cam": {"T": [0.0229, 0.006, 0.023], "RPY": [0, 40, 90]},
    }
    r_bi, r_ic = mount(ext["body_imu"]["RPY"]), mount(ext["imu_cam"]["RPY"])
    t = _mv(r_bi, ext["imu_cam"]["T"])
    t_bc = tuple(1000.0 * (ext["body_imu"]["T"][i] + t[i]) for i in range(3))
    m = intr["M"]
    return Camera(fx=m[0], fy=m[4], cx=m[2], cy=m[5], k=tuple(intr["D"]), width=int(intr["width"]),
                  height=int(intr["height"]), r_body_cam=_mm(r_bi, r_ic), t_body_cam_mm=t_bc)  # type: ignore


# --- the field ------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Field:
    """A rectangle of the floor, `x` and `y` in mm in the pad's frame, cut into square cells."""
    x_mm: tuple[int, int]
    y_mm: tuple[int, int]
    cell_mm: int = 100

    @property
    def nx(self) -> int:
        return (self.x_mm[1] - self.x_mm[0]) // self.cell_mm

    @property
    def ny(self) -> int:
        return (self.y_mm[1] - self.y_mm[0]) // self.cell_mm

    @property
    def cells(self) -> int:
        return self.nx * self.ny

    def centres(self) -> list[tuple[float, float]]:
        """Cell centres, row by row: y outer (from y_min), x inner (from x_min)."""
        c = self.cell_mm
        return [(self.x_mm[0] + (i + 0.5) * c, self.y_mm[0] + (j + 0.5) * c)
                for j in range(self.ny) for i in range(self.nx)]

    @classmethod
    def from_limits(cls, limits: dict) -> "Field":
        f = limits["field_mm"]
        return cls(x_mm=(int(f[0][0]), int(f[0][1])), y_mm=(int(f[1][0]), int(f[1][1])),
                   cell_mm=int(limits.get("cell_mm", 100)))


# --- what a frame sees ----------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Pose:
    """The body in the local frame: position in mm (NED), attitude in radians."""
    t_ms: int
    x: float
    y: float
    z: float
    roll: float = 0.0
    pitch: float = 0.0
    yaw: float = 0.0


def sees(cam: Camera, pose: Pose, point_mm: Sequence[float], max_range_mm: float) -> bool:
    """Whether the frame taken at `pose` shows the floor point (x, y, 0) sharp enough: inside the image's useful part
    and no further than `max_range_mm` from the camera."""
    r_lb = attitude(pose.roll, pose.pitch, pose.yaw)
    c = _mv(r_lb, cam.t_body_cam_mm)
    cam_w = (pose.x + c[0], pose.y + c[1], pose.z + c[2])
    d = (point_mm[0] - cam_w[0], point_mm[1] - cam_w[1], (point_mm[2] if len(point_mm) > 2 else 0.0) - cam_w[2])
    if d[0] * d[0] + d[1] * d[1] + d[2] * d[2] > max_range_mm * max_range_mm:
        return False
    p_body = _mtv(r_lb, d)
    p_cam = _mtv(cam.r_body_cam, p_body)
    return cam.project(p_cam) is not None


def coverage(cam: Camera, field: Field, poses: Iterable[Pose], max_range_mm: float,
             floor_z_mm: float = 0.0) -> list[int]:
    """For every cell (row by row), how many of the frames taken at `poses` show its centre. `floor_z_mm`: the floor's
    z in the poses' frame (the pad frame: the body stands GROUND_MM above the floor on its pad, so the floor is at
    +GROUND_MM, z being down)."""
    centres = field.centres()
    counts = [0] * len(centres)
    for pose in poses:
        if pose.z > floor_z_mm - 200:           # on the ground or nearly: not a survey frame
            continue
        for i, (x, y) in enumerate(centres):
            if sees(cam, pose, (x, y, floor_z_mm), max_range_mm):
                counts[i] += 1
    return counts


# --- the path -------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Waypoint:
    x: float
    y: float
    z: float        # down: negative above the pad
    yaw_deg: float
    what: str


@dataclass(frozen=True)
class Plan:
    height_mm: int
    passes: int
    speed_mm_s: int
    waypoints: tuple[Waypoint, ...]
    predicted_min_views: int
    predicted_flight_s: int

    def as_json(self) -> dict:
        return {"height_mm": self.height_mm, "passes": self.passes, "speed_mm_s": self.speed_mm_s,
                "predicted_min_views": self.predicted_min_views, "predicted_flight_s": self.predicted_flight_s,
                "waypoints": [{"x_mm": round(w.x), "y_mm": round(w.y), "z_mm": round(w.z),
                               "yaw_mdeg": round(w.yaw_deg * 1000), "what": w.what} for w in self.waypoints]}


def lawnmower(field: Field, height_mm: int, passes: int) -> list[Waypoint]:
    """Take-off on the pad, `passes` parallel passes along x (alternating), back above the pad. The drone faces where
    it goes, so the forward-looking camera sweeps the floor ahead of it."""
    z = -float(height_mm)
    w = field.y_mm[1] - field.y_mm[0]
    ys = [field.y_mm[0] + (i + 0.5) * w / passes for i in range(passes)]
    out = [Waypoint(0.0, 0.0, z, 0.0, "take-off")]
    for i, y in enumerate(ys):
        x_from, x_to = (field.x_mm[0], field.x_mm[1]) if i % 2 == 0 else (field.x_mm[1], field.x_mm[0])
        yaw = 0.0 if x_to > x_from else 180.0
        out.append(Waypoint(float(x_from), y, z, yaw, f"pass {i + 1} start"))
        out.append(Waypoint(float(x_to), y, z, yaw, f"pass {i + 1} end"))
    out.append(Waypoint(0.0, 0.0, z, 0.0, "above the pad"))
    return out


def heading_deg(a: Waypoint, b: Waypoint, default: float) -> float:
    dx, dy = b.x - a.x, b.y - a.y
    if math.hypot(dx, dy) < 1.0:
        return default
    return math.degrees(math.atan2(dy, dx))


def sample_poses(waypoints: Sequence[Waypoint], speed_mm_s: float, period_s: float,
                 start: Pose = Pose(0, 0.0, 0.0, 0.0)) -> list[Pose]:
    """The poses at which frames are taken (every `period_s`) when the path is flown at `speed_mm_s`, level, facing
    each segment's direction (the take-off: straight up). A prediction, for planning; the delivery uses the poses
    flown."""
    pts = [(start.x, start.y, start.z, 0.0)] + [(w.x, w.y, w.z, w.yaw_deg) for w in waypoints]
    segs = []
    for a, b in zip(pts, pts[1:]):
        length = math.dist(a[:3], b[:3])
        yaw = b[3] if math.hypot(b[0] - a[0], b[1] - a[1]) < 1.0 else math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))
        segs.append((a, b, length, yaw))
    total = sum(s[2] for s in segs)
    out, t, step = [], 0.0, speed_mm_s * period_s
    while t <= total + 1e-6:
        acc = 0.0
        for a, b, length, yaw in segs:
            if t <= acc + length or (a, b) == segs[-1][:2]:
                f = 0.0 if length < 1e-9 else min(1.0, (t - acc) / length)
                p = [a[i] + f * (b[i] - a[i]) for i in range(3)]
                out.append(Pose(int(round(1000 * t / speed_mm_s)), p[0], p[1], p[2], 0.0, 0.0, math.radians(yaw)))
                break
            acc += length
        t += step
    return out


# --- how long a path takes, and the path for an ordered duration ---------------------------------------------

CLIMB_MM_S = 400            # the take-off's climb (flight.Limits.climb_mm_s)
LAND_MM_S = 700             # PX4's landing speed (MPC_LAND_SPEED, 1.14's default)
TURN_S = 6.0                # a turn in place (45 degrees per second, then settling)
FIXED_S = 10.0              # arming, waiting for each waypoint, landing detection, disarm


class PlanError(ValueError):
    """No path fits the order."""


def horizontal_mm(waypoints: Sequence[Waypoint]) -> float:
    """The path's length after the take-off (every waypoint at the same height)."""
    return sum(math.hypot(b.x - a.x, b.y - a.y) for a, b in zip(waypoints, waypoints[1:]))


def turns(waypoints: Sequence[Waypoint]) -> int:
    return sum(1 for a, b in zip(waypoints, waypoints[1:]) if abs(((b.yaw_deg - a.yaw_deg) + 180) % 360 - 180) > 1)


def fixed_s(waypoints: Sequence[Waypoint], height_mm: int) -> float:
    """The part of a flight that does not depend on the speed: climb, turns, landing and the rest."""
    return height_mm / CLIMB_MM_S + TURN_S * turns(waypoints) + height_mm / LAND_MM_S + FIXED_S


def flight_s(waypoints: Sequence[Waypoint], height_mm: int, speed_mm_s: float) -> float:
    """The predicted flight, from arming to the disarm (PX4's simulator flew the one-pass path at 1.25 m and 500 mm/s
    in 33.5 s; this says 32.9)."""
    return fixed_s(waypoints, height_mm) + horizontal_mm(waypoints) / speed_mm_s


def plan_for(field: Field, height_mm: int, duration_s: int, cam: Camera, *, max_speed_mm_s: int = 500,
             min_speed_mm_s: int = 150, frame_period_s: float = 2.0, max_range_mm: float = 2500.0,
             min_views: int = 2, max_passes: int = 4) -> Plan:
    """The path for an order: the most passes (the denser the views, from both directions) whose speed, chosen so that
    the flight lasts `duration_s`, stays between the bounds, and whose predicted frames show every cell at least
    `min_views` times. The same field, height and duration always give the same plan."""
    return _plan_for(field, int(height_mm), int(duration_s), cam, int(max_speed_mm_s), int(min_speed_mm_s),
                     float(frame_period_s), float(max_range_mm), int(min_views), int(max_passes))


@functools.lru_cache(maxsize=256)
def _plan_for(field, height_mm, duration_s, cam, max_speed, min_speed, frame_period_s, max_range_mm, min_views,
              max_passes) -> Plan:
    why = []
    for n in range(max_passes, 0, -1):
        wps = lawnmower(field, height_mm, n)
        left = duration_s - fixed_s(wps, height_mm)
        if left <= 0:
            why.append(f"{n} passes: {math.ceil(fixed_s(wps, height_mm))} s without moving")
            continue
        speed = int(horizontal_mm(wps) / left)            # rounded down: the flight lasts at least duration_s
        if speed > max_speed:
            why.append(f"{n} passes: {speed} mm/s needed")
            continue
        if speed < min_speed:
            raise PlanError(f"duration_s {duration_s} is too long for this field: {n} passes at {min_speed} mm/s "
                            f"last {math.ceil(flight_s(wps, height_mm, min_speed))} s")
        counts = coverage(cam, field, sample_poses(wps, speed, frame_period_s), max_range_mm)
        worst = min(counts) if counts else 0
        if worst < min_views:
            why.append(f"{n} passes: a cell seen {worst} times")
            continue
        return Plan(height_mm=height_mm, passes=n, speed_mm_s=speed, waypoints=tuple(wps),
                    predicted_min_views=worst, predicted_flight_s=math.ceil(flight_s(wps, height_mm, speed)))
    raise PlanError(f"no path fits {duration_s} s at {height_mm} mm (" + "; ".join(reversed(why)) + ")")


# --- the pad's frame ------------------------------------------------------------------------------------------

GROUND_MM = 31.0            # the body's centre above the floor on its landing gear (`extrinsics.conf`: body -> ground)


@dataclass(frozen=True)
class PadFrame:
    """The pad's frame in the drone's local frame: where the body stood, and which way it faced, before the flight.
    The field and the plan are in the pad's frame (x ahead, y right, z down, origin at the body on its pad), so they
    hold wherever VIO's origin happens to be; what makes them land on the same floor every time is the pad's mark and
    the drone set down facing the marked way."""
    x: float
    y: float
    z: float
    yaw: float                                      # radians

    def to_pad(self, x: float, y: float, z: float) -> Vec:
        dx, dy = x - self.x, y - self.y
        c, s = math.cos(self.yaw), math.sin(self.yaw)
        return (c * dx + s * dy, -s * dx + c * dy, z - self.z)

    def to_local(self, x: float, y: float, z: float) -> Vec:
        c, s = math.cos(self.yaw), math.sin(self.yaw)
        return (self.x + c * x - s * y, self.y + s * x + c * y, self.z + z)

    def pose(self, p: Pose) -> Pose:
        x, y, z = self.to_pad(p.x, p.y, p.z)
        yaw = math.atan2(math.sin(p.yaw - self.yaw), math.cos(p.yaw - self.yaw))
        return Pose(p.t_ms, x, y, z, p.roll, p.pitch, yaw)

    @classmethod
    def mean_of(cls, poses: Sequence[Pose]) -> "PadFrame":
        """The mean of poses taken on the pad (the yaw averaged on the circle)."""
        n = len(poses)
        if not n:
            raise ValueError("no pose on the pad")
        yaw = math.atan2(sum(math.sin(p.yaw) for p in poses), sum(math.cos(p.yaw) for p in poses))
        return cls(sum(p.x for p in poses) / n, sum(p.y for p in poses) / n, sum(p.z for p in poses) / n, yaw)


# --- the drone's own calibration files ------------------------------------------------------------------------

_COMMENT = re.compile(r"/\*.*?\*/|//[^\n]*", re.S)
_MATRIX = re.compile(r"^(\w+):\s*!!opencv-matrix.*?data:\s*\[(.*?)\]", re.S | re.M)
_SCALAR = re.compile(r"^(\w+):\s*([-0-9.eE+]+)\s*$", re.M)


def parse_extrinsics(text: str) -> dict:
    """`extrinsics.conf` (JSON after C comments) as {(parent, child): {"T": [...], "RPY": [...]}}. A repeated key in an
    entry (the drone's own file names two children in one entry) keeps the first, as VOXL's own reader does."""
    def first(pairs):
        out = {}
        for k, v in pairs:
            out.setdefault(k, v)
        return out
    doc = json.loads(_COMMENT.sub("", text), object_pairs_hook=first)
    return {(e["parent"], e["child"]): {"T": [float(x) for x in e["T_child_wrt_parent"]],
                                        "RPY": [float(x) for x in e["RPY_parent_to_child"]]}
            for e in doc.get("extrinsics", [])}


def parse_opencv_yaml(text: str) -> dict:
    """The few fields of an OpenCV calibration file that a fisheye model needs: M, D, width, height."""
    out: dict = {k: [float(x) for x in v.replace("\n", " ").split(",") if x.strip()] for k, v in _MATRIX.findall(text)}
    for k, v in _SCALAR.findall(text):
        out[k] = float(v)
    return {"M": out["M"], "D": out["D"], "width": int(out["width"]), "height": int(out["height"])}


def camera_from_files(root: Path) -> tuple[Camera, float, str]:
    """The tracking camera from a log's copies of the drone's files (`etc/modalai/extrinsics.conf`,
    `data/modalai/opencv_tracking_intrinsics.yml`), with the floor's height under the body; the defaults where a file
    is missing. Also says where the values came from."""
    root = Path(root)
    ext_p, intr_p = root / "etc/modalai/extrinsics.conf", root / "data/modalai/opencv_tracking_intrinsics.yml"
    intr = ext = None
    ground = GROUND_MM
    src = []
    if intr_p.is_file():
        intr = parse_opencv_yaml(intr_p.read_text(encoding="utf-8"))
        src.append("intrinsics from the drone")
    if ext_p.is_file():
        e = parse_extrinsics(ext_p.read_text(encoding="utf-8"))
        if ("body", "imu_apps") in e and ("imu_apps", "tracking") in e:
            ext = {"body_imu": e[("body", "imu_apps")], "imu_cam": e[("imu_apps", "tracking")]}
            src.append("extrinsics from the drone")
        if ("body", "ground") in e:
            ground = 1000.0 * e[("body", "ground")]["T"][2]
    return starling2_tracking(intr, ext), ground, ", ".join(src) or "the defaults of 2026-12-15"
