"""The DOBOT kit's v0.4.x order file, read as a roaas-task/1 order (backwards compatible).

  {"order_id", "nonce", "speed_factor", "waypoints", "issued_at_utc"?, "notes"?}
is robot "dobot_cr3a", task "joint_waypoints", params {speed_factor, waypoints}.
The job API reads it the same way (cloud/src/order.ts, LEGACY_ORDER).
"""
from __future__ import annotations

from typing import Tuple

ROBOT, TASK = "dobot_cr3a", "joint_waypoints"
REQUIRED = ("order_id", "nonce", "speed_factor", "waypoints")
KEYS = {"order_id", "nonce", "speed_factor", "waypoints", "issued_at_utc", "notes"}


def read(obj: dict) -> Tuple[str, str, dict, set, list]:
    params = {"speed_factor": obj.get("speed_factor"), "waypoints": obj.get("waypoints")}
    return ROBOT, TASK, params, KEYS, [k for k in REQUIRED if k not in obj]
