"""Guards added after the bug hunt of 2026-12-09: orders that used to pass validation, move the arm, and then fail the
deal's checks (no delivery, the buyer refunded) are now refused before anything moves; the order check never raises;
Ctrl+C in mid-motion stops and disables the arm."""
import datetime as dt
import json
import threading
import time

import pytest

from roaas.core import approval
from roaas.core.tasks import TaskError, encode_task, parse_task
from roaas.robots import get_adapter

from test_agent_safety import job, make_agent, states

CR3A = get_adapter("dobot_cr3a")
A, B, H = [5, -5, 10, 10, -10, 20], [-5, 5, -10, -10, 10, -20], [0, 0, 0, 0, 0, 0]
NONCE = "0f1e2d3c4b5a69788796a5b4c3d2e1f0"


def order(wps, task="joint_waypoints", reps=None, issued=None, speed=75):
    params = {"speed_factor": speed, "waypoints": wps}
    if reps:
        params["repetitions"] = reps
    return encode_task("dobot_cr3a", task, "guard-001", NONCE, params, issued_at_utc=issued)


def errors(raw):
    task, _ = parse_task(raw)
    return CR3A.validate(task).errors


@pytest.mark.parametrize("wps, task, reps", [
    ([H, A, B], "joint_waypoints", None),                       # home as the first waypoint
    ([A, B, H], "joint_waypoints", None),                       # home as the last waypoint
    ([A, A, B], "joint_waypoints", None),                       # the same point twice
    ([[0.3, 0, 0, 0, 0, 0], A], "joint_waypoints", None),       # within a degree of home
    ([A, [5.5, -5, 10, 10, -10, 20]], "joint_waypoints", None),  # within a degree of the previous point
    ([A, H], "repeatability", 2),                               # home inside a repeated set
])
def test_targets_too_close_are_refused(wps, task, reps):
    errs = errors(order(wps, task, reps))
    assert any("move it at least 2°" in e for e in errs), errs


def test_targets_apart_are_accepted():
    assert errors(order([A, B])) == []
    assert errors(order([[2.5, 0, 0, 0, 0, 0], A])) == []
    assert errors(order([A, B], "repeatability", 3)) == []


def _utc(delta_s):
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=delta_s)).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_an_order_dated_in_the_future_is_refused():
    with pytest.raises(TaskError) as e:
        parse_task(order([A, B], issued=_utc(3600)))                # local time written with a Z, one hour ahead
    assert "in the future" in "; ".join(e.value.errors)
    parse_task(order([A, B], issued=_utc(30)))                      # a little clock skew is fine
    parse_task(order([A, B], issued=_utc(-120)))


def test_the_order_check_never_raises(fake_robot, robot_info, signer, tmp_path):
    a, _, _ = make_agent(fake_robot, robot_info, signer, tmp_path)
    huge = order([A, B]).decode().replace("[5,", "[5" + "0" * 400 + ",", 1)
    for text in (huge, '{"order_id":"\ud800"}', "not json", ""):
        v = a.validate(text)
        assert v["ok"] is False and v["errors"], (text[:40], v)
    hidden = json.loads(order([A, B]))
    hidden["notes"] = "test run​"
    v = a.validate(json.dumps(hidden, ensure_ascii=False))
    assert v["ok"] is False and "invisible" in v["errors"][0]
    assert a.validate(order([A, B]).decode())["ok"] is True


def test_an_order_dated_a_little_ahead_still_delivers(fake_robot, robot_info, signer, tmp_path):
    a, sent, uploads = make_agent(fake_robot, robot_info, signer, tmp_path)
    a.run_job(job(order=order([[4, -4, 8, 8, -8, 16]], issued=_utc(50), speed=100)))
    assert [s for s, _ in states(sent)] == ["claimed", "awaiting_approval", "running"], states(sent)
    assert len(uploads) == 2


def test_an_order_dated_an_hour_ahead_is_declined_before_moving(fake_robot, robot_info, signer, tmp_path):
    import hashlib
    raw = order([A, B], issued=_utc(3600))            # a buyer's own scope: our scope_for_order refuses it now
    j = dict(job(), scope={"task": "joint_waypoints", "orderText": raw.decode(), "nonce": NONCE,
                           "orderSha256": hashlib.sha256(raw).hexdigest()})
    a, sent, uploads = make_agent(fake_robot, robot_info, signer, tmp_path)
    a.run_job(j)
    assert states(sent)[-1][0] == "declined" and "in the future" in states(sent)[-1][1]
    assert uploads == [] and list(tmp_path.iterdir()) == []


def _mode(fake_robot):
    from roaas.robots.dobot_cr3a.controller import Dashboard
    d = Dashboard("127.0.0.1", fake_robot.ports["dashboard_port"])
    try:
        return d.robot_mode()
    finally:
        d.s.close()


def test_ctrl_c_mid_motion_stops_and_disables_the_arm(fake_robot, robot_info, signer, tmp_path):
    from roaas.cli import halt_robot
    from roaas.robots.dobot_cr3a import episode
    from roaas.robots.dobot_cr3a.kit import dobot_proto as dp
    slow = order([[20, -20, 30, 30, -30, 60], [-20, 20, -30, -30, 30, -60]], speed=5)
    a, sent, _ = make_agent(fake_robot, robot_info, signer, tmp_path)
    worker = threading.Thread(target=a.run_job, args=(job(order=slow),), daemon=True)
    try:
        worker.start()
        t0 = time.time()
        while time.time() - t0 < 30 and _mode(fake_robot) != dp.MODE_RUNNING:
            time.sleep(0.1)
        assert _mode(fake_robot) == dp.MODE_RUNNING
        assert halt_robot("dobot_cr3a", wait_s=15) is True
        assert _mode(fake_robot) == dp.MODE_DISABLED
        worker.join(30)
        assert not worker.is_alive()
        assert "stopped by the operator" in json.dumps(states(sent)) or states(sent)[-1][0] == "failed", states(sent)
    finally:
        episode.ABORT.clear()
