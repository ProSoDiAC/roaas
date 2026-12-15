"""The service/device boundary (docs/devices/README.md): the service asks the adapter, never a device's own code;
a second device plugs in with one adapter and one registry line."""
import json
import re
from pathlib import Path

import pytest

from roaas import robots
from roaas.core.approval import EmailApproved
from roaas.core.model import CheckResult, Estimate, Task, Validation
from roaas.core.tasks import encode_task, parse_task
from roaas.settlement import crow_terms as ct

ROAAS = Path(robots.__file__).resolve().parents[1]
FP = "0e811c503e02aa59faa288365e0f80023603ee9cfcd64f3ac4e67200960289af"
NONCE = "0123456789abcdef0123456789abcdef"
# The only service modules that may name a device's package: the registry, and the signer that lives in the DOBOT
# kit (kept byte-identical, so it cannot move).
ALLOWED = {"robots/__init__.py", "core/signing.py"}


def test_the_service_imports_no_device_code():
    offenders = []
    for path in ROAAS.rglob("*.py"):
        rel = path.relative_to(ROAAS).as_posix()
        if rel in ALLOWED or re.match(r"robots/[a-z0-9_]+/", rel):
            continue
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r"^\s*(from|import)\s+\S*robots\.[a-z0-9_]+(\.| |$)", line) or "robots.dobot_cr3a" in line:
                offenders.append(f"{rel}:{n}: {line.strip()}")
    assert not offenders, "service code reaching into a device package:\n" + "\n".join(offenders)


class ToyRover:
    """A device that is not an arm, with pure methods only: enough for quotes, terms and the catalogue."""
    robot_id, model = "toy_rover", "Toy Rover"
    manifest_schema = "toy-episode/1"
    preview_series = ("t_ms", "x_mm", "y_mm")
    max_preview_samples, max_preview_step_ms = 2000, 500
    telemetry_note = "10 Hz"
    speed_name = "speed_percent"
    unattended = False

    def task_types(self):
        return {"drive": "visit 1 to 5 points on the floor, in order"}

    def public_limits(self):
        return {"max_speed_percent": 100, "area_mm": [[0, 5000], [0, 5000]]}

    def validate(self, task, limits=None):
        v = Validation()
        if task.task != "drive":
            v.errors.append("unknown task")
        return v

    def estimate(self, task, limits=None):
        return Estimate(10, 20, 30, len(task.params["waypoints"]))

    def program(self, task, limits=None):
        return list(task.params["waypoints"])

    def plan_text(self, task, limits=None):
        return f"  drive through {len(task.params['waypoints'])} points"

    def speed_percent(self, task):
        return int(task.params.get("speed_percent", 100))

    def limits_for_unattended(self, limits, max_percent):
        return dict(limits, max_speed_percent=min(limits["max_speed_percent"], max_percent))

    def params_schema(self, task_type, limits=None):
        return {"type": "object", "required": ["waypoints"]}

    def example_order(self, task_type):
        return {"schema": "roaas-task/1", "robot": self.robot_id, "task": task_type, "params": {"waypoints": [[1, 1]]}}

    def duration_note(self):
        return "about 2 s per metre"

    def check_bounds(self, limits=None):
        return {"t_ms": [0, 600_000], "x_mm": [0, 5000], "y_mm": [0, 5000]}

    def crow_checks(self, limits=None):
        return [ct.manifest_check("visited", ["summary", "visited"], {"type": "integer", "minimum": 1, "maximum": 5})]

    def deliverable_claims(self):
        return "every point visited within 50 mm, and a preview of the path as integer series (time in ms, x and y in mm)"

    def verify_preview(self, preview, manifest):
        return [CheckResult("toy", True)]

    def verify_episode_dir(self, episode_dir, order_raw=None):
        return []

    def default_connection(self):
        return {"port": 14550}

    def halt(self, wait_s=20.0):
        return True


@pytest.fixture
def rover(monkeypatch):
    monkeypatch.setitem(robots._FACTORIES, "toy_rover", ToyRover)
    robots._CACHE.pop("toy_rover", None)
    yield robots.get_adapter("toy_rover")
    robots._CACHE.pop("toy_rover", None)


def _order(rover, speed=50):
    return encode_task("toy_rover", "drive", "rover-0001", NONCE, {"waypoints": [[100, 200], [300, 400]],
                                                                   "speed_percent": speed})


def test_a_second_device_gets_its_own_terms(rover):
    t = ct.template(rover, FP)
    ids = [c["id"] for c in t["checks"]]
    assert ids == ["format", "order-text", "manifest-signature", "order", "run", "visited", "preview-lengths",
                   "preview-time", "hidden"]
    text = json.dumps(t)
    assert "Toy Rover" in text and "10 Hz" in text and "every point visited" in text
    assert not re.search(r"joint|millidegree|125 Hz|arrivals", text)        # nothing of the arm's
    order_check = next(c for c in t["checks"] if c["id"] == "order")
    assert '"const": "toy_rover"' in json.dumps(order_check)
    assert ct.scope_rules(rover)["task"]["pattern"] == "^(drive)$"
    assert ct.adapter_config(rover, "https://rover.example.app")["scope"]["task"]["pattern"] == "^(drive)$"


def test_a_second_device_in_scope_catalogue_and_approval(rover):
    raw = _order(rover, speed=90)
    task, _ = parse_task(raw)
    assert (task.robot, task.task) == ("toy_rover", "drive")
    assert ct.scope_for_order(raw)["task"] == "drive"
    cat = ct.offers_catalog(rover, {"token": "0x1", "drive": {"formula": "base + per_waypoint x waypoints"}},
                            "https://rover.example.app")
    assert [o["id"] for o in cat["offers"]] == ["toy_rover/drive"]
    assert cat["offers"][0]["limits"]["max_speed_percent"] == EmailApproved.MAX_SPEED
    assert EmailApproved().quote_error(task) == \
        "speed_percent 90 is above the lab's limit for runs approved by email (75)"
    from roaas.cli import default_pricing
    assert set(default_pricing(rover)) == {"token", "deliver_within_sec", "drive"}


def test_a_legacy_order_is_still_the_dobot_kit_file():
    raw = json.dumps({"order_id": "kit-1", "nonce": NONCE, "speed_factor": 30,
                      "waypoints": [[5, -5, 10, 10, -10, 20]]}).encode()
    task, _ = parse_task(raw)
    assert (task.robot, task.task, task.legacy) == ("dobot_cr3a", "joint_waypoints", True)
    assert robots.legacy_robot() == "dobot_cr3a"


def test_a_device_that_needs_a_person_takes_on_site_approval_only(rover, tmp_path):
    from roaas.agent.agent import LabAgent
    for approval in (EmailApproved(), __import__("roaas.core.approval", fromlist=["Automatic"]).Automatic(
            counter_file=tmp_path / "runs.json")):
        with pytest.raises(ValueError, match="on-site only"):
            LabAgent(cloud="http://127.0.0.1:9", token="t", robot_info={}, host="127.0.0.1", approval=approval,
                     signer=None, out_dir=tmp_path, robot_id="toy_rover")
    LabAgent(cloud="http://127.0.0.1:9", token="t", robot_info={}, host="127.0.0.1", approval="on-site-job",
             signer=None, out_dir=tmp_path, robot_id="toy_rover")


def test_the_cli_refuses_unattended_modes_for_such_a_device(rover, tmp_path, monkeypatch):
    from roaas import cli
    monkeypatch.setenv("ROAAS_LAB_TOKEN", "x")
    info = tmp_path / "info.json"
    info.write_text("{}")
    with pytest.raises(SystemExit, match="on-site only"):
        cli.main(["agent", "--cloud", "http://127.0.0.1:9", "--robot", "toy_rover", "--robot-info", str(info),
                  "--approval", "email", "--out", str(tmp_path)])
