"""The interface every device adapter implements (docs/ARCHITECTURE.md §3.2, docs/devices/README.md).

ROaaS itself (the job API, the lab agent, approvals, Crow's terms, the catalogue) knows nothing about a particular
robot: whatever depends on the device is asked of its adapter, through the methods below. A device is one
subpackage of `roaas.robots` plus one line in the registry (`roaas/robots/__init__.py`).

"Pure" methods never open a connection: the job API's quotes and `roaas offers build` use them.
"Lab" methods talk to the device and run only on the lab PC.

What every adapter's signed manifest must hold, because the service's own Crow checks read it (`crow_terms.template`):
`schema` (= `manifest_schema`), `status`, `program.record_only`, `recorder.simulator`, `signer.pubkey_sha256`,
`summary.all_ok`, `summary.spec_violations`, `summary.continuity_violations`, `order.nonce`, `order.order_sha256`,
`task.robot`, `task.task`, and a `preview` object of integer series named in `preview_series`, `t_ms` first.
"""
from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional, Protocol, Tuple

from ..core.approval import Approval
from ..core.model import CheckResult, Deal, Episode, Estimate, RobotStatus, Task, Validation


class TaskType(Protocol):
    name: str
    description: str


class RobotAdapter(Protocol):
    robot_id: str                   # e.g. "dobot_cr3a": the order's `robot`, the cloud's ROBOT_ID
    model: str                      # e.g. "DOBOT CR3A": shown to buyers

    # what the signed manifest and its preview look like (read by the service's Crow checks)
    manifest_schema: str
    preview_series: Tuple[str, ...]  # "t_ms" first
    max_preview_samples: int
    max_preview_step_ms: int
    telemetry_note: str              # e.g. "125 Hz": how the full telemetry is described to buyers
    # Optional, with the DOBOT CR3A's values as defaults: the full telemetry's file in the episode folder (encrypted
    # and linked from the delivery, its SHA-256 in the manifest's `files`), and its largest size in the deal's terms.
    # telemetry_file: str = "telemetry.csv.gz"
    # max_telemetry_bytes: int = 200_000_000   (the job API takes at most 100 MB: a new device stays under it)

    # how fast an order asks the device to go, as a percentage of the device's own maximum; the lab's limit for runs
    # with nobody at the device (approval by email or automatic) is a percentage too
    speed_name: str                  # the order's parameter, e.g. "speed_factor"

    # may the lab PC approve its runs by email (D35) or automatically (D27)? False: on-site only (the operator types
    # ENABLE). A device that needs a person in control can still say True if its probe refuses without that person's
    # own control (the Starling 2: no flight unless the pilot's transmitter is connected, D44).
    unattended: bool

    # ---- pure
    def task_types(self) -> Dict[str, str]:
        """Task type name -> one-line description."""

    def public_limits(self) -> dict:
        """The limits the lab publishes (and buyers check against)."""

    def validate(self, task: Task, limits: Optional[dict] = None) -> Validation:
        """Errors and warnings against `limits` (default: the public ones). Never clamps."""

    def estimate(self, task: Task, limits: Optional[dict] = None) -> Estimate: ...

    def program(self, task: Task, limits: Optional[dict] = None) -> List[list]:
        """The device-level program (for an arm: the joint targets in order, home included)."""

    def plan_text(self, task: Task, limits: Optional[dict] = None) -> str:
        """The program as the operator reads it before approving."""

    def speed_percent(self, task: Task) -> int:
        """The order's speed as a percentage of the device's maximum (100 when the order does not say)."""

    def limits_for_unattended(self, limits: dict, max_percent: int) -> dict:
        """The published limits as the catalogue offers them: a speed above `max_percent` is never offered (D38)."""

    def params_schema(self, task_type: str, limits: Optional[dict] = None) -> dict:
        """JSON Schema of the order's `params` for this task type (published in the catalogue)."""

    def example_order(self, task_type: str) -> dict: ...

    # Optional: the placeholder price entry of a task type for `roaas offers build` (default: base + per_waypoint x
    # waypoints). The job API also knows base + per_second x duration_s (cloud/src/order.ts).
    # def price_formula(self, task_type: str) -> dict: ...

    def duration_note(self) -> str: ...

    def check_bounds(self, limits: Optional[dict] = None) -> Dict[str, List[int]]:
        """Integer [min, max] per preview series, for Crow's json_schema checks."""

    def crow_checks(self, limits: Optional[dict] = None) -> List[dict]:
        """The device's own deterministic Crow checks (on the signed manifest), added to the service's."""

    def deliverable_claims(self) -> str:
        """What a completed run proves, in the deal's description: '<claims> inside the lab's published envelope'."""

    def verify_preview(self, preview: dict, manifest: dict) -> List[CheckResult]:
        """Checks on the delivered preview alone (what Crow's adjudicators can also read)."""

    def verify_episode_dir(self, episode_dir: Path, order_raw: Optional[bytes]) -> List[CheckResult]:
        """Every device-specific check on a full episode folder (full telemetry)."""

    # ---- lab
    def default_connection(self) -> dict:
        """How the lab PC reaches the device besides its host (ports, links), as keyword arguments."""

    def probe(self, host: str, **connection) -> RobotStatus: ...

    def execute(self, task: Task, *, host: str, robot_info: dict, approval: Approval, signer,
                out_dir: Path, deal: Deal, **connection) -> Episode: ...

    def halt(self, wait_s: float = 20.0) -> bool:
        """Ctrl+C in the agent's window: stop any motion and make the device safe before the process exits.
        True when nothing is left moving. Never raises."""
