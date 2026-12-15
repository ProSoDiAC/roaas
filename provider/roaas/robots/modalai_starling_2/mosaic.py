"""The field now, seen from above: `field.png`, made from the tracking camera's frames, the poses and the calibration
(D44). Needs numpy and Pillow (`pip install roaas[drone]`).

Every pixel of the image is a point of the floor (MM_PER_PX millimetres a side, the field's own rectangle, x to the
right, y downwards: the field seen from above with the drone's take-off heading to the right). Its grey is read from
the frame that saw that point from closest, through the camera's fisheye model, nearest pixel. A point no frame saw
stays black. A buyer remakes the image from the archive with the same code; it is not part of Crow's checks.

`ray_table` and `render` go the other way (a floor seen by the camera): the fake drone draws its frames with them.
"""
from __future__ import annotations

import io
import math
from pathlib import Path
from typing import Callable, Optional, Sequence

from . import field as F

MM_PER_PX = 5


def available() -> bool:
    try:
        import numpy  # noqa: F401
        import PIL  # noqa: F401
        return True
    except ImportError:
        return False


def _np():
    import numpy as np
    return np


def _cam_arrays(cam: F.Camera, pose: F.Pose):
    np = _np()
    r_lb = np.array(F.attitude(pose.roll, pose.pitch, pose.yaw))
    r_bc = np.array(cam.r_body_cam)
    centre = np.array([pose.x, pose.y, pose.z]) + r_lb @ np.array(cam.t_body_cam_mm)
    return r_lb @ r_bc, centre


def project(cam: F.Camera, pose: F.Pose, pts):
    """Floor points (N x 3, the pad's frame, mm) to pixels: (u, v, valid, range in mm)."""
    np = _np()
    r_lc, c = _cam_arrays(cam, pose)
    d = pts - c
    p = d @ r_lc                                      # = (R_lc^T d^T)^T: the points in the camera's frame
    x, y, z = p[:, 0], p[:, 1], p[:, 2]
    r = np.hypot(x, y)
    theta = np.arctan2(r, z)
    t2 = theta * theta
    k1, k2, k3, k4 = cam.k
    theta_d = theta * (1 + t2 * (k1 + t2 * (k2 + t2 * (k3 + t2 * k4))))
    scale = np.where(r > 1e-9, theta_d / np.maximum(r, 1e-9), 0.0)
    u = cam.fx * x * scale + cam.cx
    v = cam.fy * y * scale + cam.cy
    m = cam.margin_px
    valid = ((theta <= math.radians(cam.max_theta_deg)) & (u >= m) & (u <= cam.width - 1 - m)
             & (v >= m) & (v <= cam.height - 1 - m))
    return u, v, valid, np.linalg.norm(d, axis=1)


def read_grey(path: Path):
    """A frame as a 2-D uint8 array, or None if it cannot be read."""
    from PIL import Image
    np = _np()
    try:
        with Image.open(path) as im:
            im.load()
            return np.asarray(im.convert("L"))
    except Exception:  # noqa: BLE001: a damaged or placeholder frame is skipped
        return None


def make(frames: Sequence[tuple[Path, F.Pose]], cam: F.Camera, field: F.Field, floor_z_mm: float,
         max_range_mm: float) -> tuple[bytes, dict]:
    """field.png's bytes, and what went into it."""
    from PIL import Image
    np = _np()
    w = (field.x_mm[1] - field.x_mm[0]) // MM_PER_PX
    h = (field.y_mm[1] - field.y_mm[0]) // MM_PER_PX
    xs = field.x_mm[0] + (np.arange(w) + 0.5) * MM_PER_PX
    ys = field.y_mm[0] + (np.arange(h) + 0.5) * MM_PER_PX
    gx, gy = np.meshgrid(xs, ys)
    pts = np.stack([gx.ravel(), gy.ravel(), np.full(gx.size, float(floor_z_mm))], axis=1)
    best = np.full(gx.size, np.inf)
    grey = np.zeros(gx.size, dtype=np.uint8)
    used = unreadable = 0
    for path, pose in frames:
        if pose.z > floor_z_mm - 200:                 # on the ground: not a survey frame
            continue
        img = read_grey(path)
        if img is None or img.shape != (cam.height, cam.width):
            unreadable += 1
            continue
        u, v, valid, rng = project(cam, pose, pts)
        better = valid & (rng <= max_range_mm) & (rng < best)
        if not better.any():
            continue
        used += 1
        best[better] = rng[better]
        grey[better] = img[np.rint(v[better]).astype(int), np.rint(u[better]).astype(int)]
    image = Image.fromarray(grey.reshape(h, w), mode="L")
    buf = io.BytesIO()
    image.save(buf, format="PNG", optimize=False, compress_level=6)
    seen = int(np.isfinite(best).sum())
    return buf.getvalue(), {"file": "survey/field.png", "mm_per_px": MM_PER_PX, "width": w, "height": h,
                            "frames_used": used, "frames_unreadable": unreadable,
                            "seen_permille": seen * 1000 // gx.size,
                            "axes": "x (the take-off heading) to the right, y (its right) downwards"}


# --- the other way: what the camera sees of a floor (the fake drone's frames) ----------------------------------

def ray_table(cam: F.Camera):
    """Unit rays (H x W x 3, the camera's frame) of every pixel, through the inverse fisheye model (Newton)."""
    np = _np()
    u, v = np.meshgrid(np.arange(cam.width, dtype=float), np.arange(cam.height, dtype=float))
    xd, yd = (u - cam.cx) / cam.fx, (v - cam.cy) / cam.fy
    theta_d = np.hypot(xd, yd)
    k1, k2, k3, k4 = cam.k
    theta = theta_d.copy()
    for _ in range(12):
        t2 = theta * theta
        f = theta * (1 + t2 * (k1 + t2 * (k2 + t2 * (k3 + t2 * k4)))) - theta_d
        df = 1 + t2 * (3 * k1 + t2 * (5 * k2 + t2 * (7 * k3 + t2 * 9 * k4)))
        theta = theta - f / df
    s = np.where(theta_d > 1e-12, np.sin(theta) / np.maximum(theta_d, 1e-12), 0.0)
    return np.stack([xd * s, yd * s, np.cos(theta)], axis=-1)


def render(cam: F.Camera, rays, pose: F.Pose, floor_z_mm: float, texture: Callable, background: int = 40) -> bytes:
    """A PNG of what the camera at `pose` sees of a flat floor whose grey at (x, y) is texture(x, y)."""
    from PIL import Image
    np = _np()
    r_lc, c = _cam_arrays(cam, pose)
    d = rays @ r_lc.T                                 # the rays in the pad's frame
    dz = d[..., 2]
    s = np.where(dz > 1e-6, (floor_z_mm - c[2]) / np.maximum(dz, 1e-6), -1.0)
    hit = s > 0
    x = c[0] + s * d[..., 0]
    y = c[1] + s * d[..., 1]
    grey = np.where(hit, texture(x, y), background).astype(np.uint8)
    buf = io.BytesIO()
    Image.fromarray(grey, mode="L").save(buf, format="PNG", compress_level=1)
    return buf.getvalue()


def lab_floor(seed: int = 7, field: Optional[F.Field] = None) -> Callable:
    """A floor like the lab's: 200 mm tiles with dark grout, the field outlined with white tape, and some dark
    round things on it (the "potatoes"), placed by `seed`."""
    np = _np()
    fld = field or F.Field((500, 4500), (-1000, 1000))
    rnd = np.random.default_rng(seed)
    spots = [(rnd.uniform(fld.x_mm[0] + 150, fld.x_mm[1] - 150), rnd.uniform(fld.y_mm[0] + 150, fld.y_mm[1] - 150),
              rnd.uniform(60, 130)) for _ in range(24)]

    def texture(x, y):
        tile = ((np.floor(x / 200) + np.floor(y / 200)) % 2) * 30 + 120
        grout = (np.abs(((x + 100) % 200) - 100) > 96) | (np.abs(((y + 100) % 200) - 100) > 96)
        g = np.where(grout, 70, tile)
        x0, x1 = fld.x_mm
        y0, y1 = fld.y_mm
        tape = (((np.abs(x - x0) < 25) | (np.abs(x - x1) < 25)) & (y > y0 - 25) & (y < y1 + 25)) | \
               (((np.abs(y - y0) < 25) | (np.abs(y - y1) < 25)) & (x > x0 - 25) & (x < x1 + 25))
        g = np.where(tape, 230, g)
        for sx, sy, sr in spots:
            g = np.where((x - sx) ** 2 + (y - sy) ** 2 < sr * sr, 45, g)
        return g
    return texture
