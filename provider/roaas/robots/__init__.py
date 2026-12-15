"""Device adapters and their registry. Adding a device = one subpackage + one line in _FACTORIES (docs/devices/).

Nothing outside a device's own subpackage may import from it: the service asks the adapter (robots/base.py).
"""
from __future__ import annotations

import os
from typing import Dict, Optional, Tuple

from .base import RobotAdapter

_FACTORIES = {
    "dobot_cr3a": lambda: __import__("roaas.robots.dobot_cr3a.adapter", fromlist=["DobotCR3A"]).DobotCR3A(),
    "modalai_starling_2": lambda: __import__("roaas.robots.modalai_starling_2.adapter",
                                             fromlist=["ModalAIStarling2"]).ModalAIStarling2(),
}
_CACHE: Dict[str, RobotAdapter] = {}

# The device a lab PC drives when no --robot is given: ROAAS_ROBOT, else the first lab's arm.
DEFAULT_ROBOT = os.environ.get("ROAAS_ROBOT", "").strip() or "dobot_cr3a"


def get_adapter(robot_id: str) -> RobotAdapter:
    if robot_id not in _FACTORIES:
        raise KeyError(f"unknown robot '{robot_id}' (known: {', '.join(sorted(_FACTORIES))})")
    if robot_id not in _CACHE:
        _CACHE[robot_id] = _FACTORIES[robot_id]()
    return _CACHE[robot_id]


def known_robots():
    return sorted(_FACTORIES)


def read_legacy_order(obj: dict) -> Tuple[str, str, dict, set, list]:
    """An order without "schema": the DOBOT kit's v0.4.x order file, the only legacy format (cloud/src/order.ts
    reads it the same way). Returns (robot, task, params, allowed keys, missing keys)."""
    from .dobot_cr3a import legacy
    return legacy.read(obj)


def legacy_robot() -> Optional[str]:
    """The robot a legacy order (no "schema") is for."""
    from .dobot_cr3a import legacy
    return legacy.ROBOT
