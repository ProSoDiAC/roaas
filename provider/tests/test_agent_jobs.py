"""The jobs in the lab agent's hands when things go wrong around them (bug hunt of 2026-12-09): a retry or an approval
of a job it already has, a decline, a lost connection, a restart in mid-run, a failed upload, the wrong key, a dead
dashboard. Fake CR3A, no cloud (as test_agent_safety.py)."""
import json
import threading
import time
from types import SimpleNamespace

import pytest

from roaas.agent.agent import UploadRefused
from test_agent_safety import BUYER, ORDER_75, Recorder, approved, auto, email_mode, job, make_agent, states
from test_order_guards import A, _mode, order

pytestmark = pytest.mark.robot
JID = job()["id"]


def drain(a):
    """Run every queued job here, as the worker thread would."""
    while not a.jobs.empty():
        j = a.jobs.get()
        a.run_job(a.held.get(j["id"], j))


def episodes(out):
    return [p.name for p in out.iterdir() if p.is_dir()]


# ------------------------------------------------------------------------------------------------ retry, approval, decline
def test_a_retry_of_a_job_in_hand_does_not_run_it_twice(fake_robot, robot_info, signer, tmp_path):
    a, sent, uploads = make_agent(fake_robot, robot_info, signer, tmp_path)
    a._take(job())
    a._take(dict(job(), retry_at=111), retry=True)                       # queued here already
    assert a.jobs.qsize() == 1 and a.status()["held"] == [JID]
    drain(a)
    assert len(episodes(tmp_path)) == 1 and len(uploads) == 2 and a.status()["held"] == []
    a._take(dict(job(), retry_at=111), retry=True)                       # the same request again, after a reconnect
    a._take(job())                                                       # and the job without one
    assert a.jobs.empty()
    a._take(dict(job(), retry_at=222), retry=True)                       # a new request of the operator
    assert a.jobs.qsize() == 1


def test_an_approval_reaches_a_job_already_in_hand(fake_robot, robot_info, signer, tmp_path):
    a, sent, uploads = make_agent(fake_robot, robot_info, signer, tmp_path, policy=email_mode())
    a._take(job(order=ORDER_75))
    a._take(approved(job(order=ORDER_75)))                               # the click arrives while it is queued
    assert a.jobs.qsize() == 1
    drain(a)
    assert [s for s, _ in states(sent)] == ["claimed", "awaiting_approval", "running"], states(sent)
    assert len(uploads) == 2


def test_an_approval_after_the_job_was_given_back_runs_it(fake_robot, robot_info, signer, tmp_path):
    a, sent, uploads = make_agent(fake_robot, robot_info, signer, tmp_path, policy=email_mode())
    a._take(job(order=ORDER_75))
    drain(a)
    assert states(sent)[-1] == ("awaiting_approval", "waiting for the operator's approval by email") and uploads == []
    a._take(approved(job(order=ORDER_75)))
    drain(a)
    assert len(uploads) == 2


def test_a_declined_job_does_not_start(fake_robot, robot_info, signer, tmp_path):
    pol = Recorder(tmp_path)
    a, sent, uploads = make_agent(fake_robot, robot_info, signer, tmp_path, policy=pol)
    a._take(job())
    a._handle({"type": "cancel", "job_id": JID})                         # still queued
    drain(a)
    assert [s for s, _ in states(sent)] == ["declined"] and pol.asked_at is None and uploads == []
    a._handle({"type": "cancel", "job_id": JID})                         # not in hand any more: nothing to remember
    assert a.cancelled == set()
    a._take(dict(job(), retry_at=5), retry=True)                         # wanted again: it runs
    drain(a)
    assert len(uploads) == 2


def test_a_decline_during_the_approval_wins_over_it(fake_robot, robot_info, signer, tmp_path):
    pol = Recorder(tmp_path, then=lambda: a._handle({"type": "cancel", "job_id": JID}))      # then the operator says yes
    a, sent, uploads = make_agent(fake_robot, robot_info, signer, tmp_path, policy=pol)
    a._take(job())
    drain(a)
    last = states(sent)[-1]
    assert last[0] == "declined" and "nothing moved" in last[1], states(sent)
    assert "running" not in [s for s, _ in states(sent)] and uploads == [] and episodes(tmp_path) == []


# ------------------------------------------------------------------------------------------------ connection and restarts
class Socket:
    def __init__(self, fail_after=None):
        self.sent, self.fail_after = [], fail_after

    def send(self, text):
        if self.fail_after is not None and len(self.sent) >= self.fail_after:
            raise OSError("connection reset")
        self.sent.append(json.loads(text))


def test_events_without_a_connection_go_first_on_the_next_one(fake_robot, robot_info, signer, tmp_path):
    a, _, _ = make_agent(fake_robot, robot_info, signer, tmp_path)
    del a.send                                                           # the real one
    a.event(JID, "running")                                              # no connection yet
    a._attach(first := Socket(fail_after=1))
    a.send({"type": "status", "status": {}})                             # lost: a status is not worth keeping
    a.event(JID, "failed", "x")                                          # lost too, but kept
    a._attach(second := Socket())
    a.send({"type": "hello"})
    assert [m.get("state", m["type"]) for m in first.sent] == ["running"]
    assert [m.get("state", m["type"]) for m in second.sent] == ["failed", "hello"]


def test_the_cloud_is_told_again_what_it_missed(fake_robot, robot_info, signer, tmp_path):
    a, sent, _ = make_agent(fake_robot, robot_info, signer, tmp_path)
    a._take(dict(job(), state="started"))
    a.event(JID, "running")
    sent.clear()
    a._take(dict(job(), state="awaiting_approval"))                      # sent again: the cloud never saw 'running'
    assert states(sent) == [("running", "")] and a.jobs.qsize() == 1
    sent.clear()
    a._take(dict(job(), state="running"))
    assert sent == []


def test_a_restart_in_mid_run_never_starts_the_job_again_by_itself(fake_robot, robot_info, signer, tmp_path):
    a, _, _ = make_agent(fake_robot, robot_info, signer, tmp_path)
    a.adapter = SimpleNamespace(**{k: getattr(a.adapter, k) for k in ("robot_id", "validate", "estimate")},
                                execute=lambda task, approval, **kw: approval.request("", "127.0.0.1") and exec("raise SystemExit"))
    with pytest.raises(SystemExit):                                      # the process dies once the run has started
        a.run_job(job())
    b, sent, uploads = make_agent(fake_robot, robot_info, signer, tmp_path)   # the same lab PC, a new process
    b._take(job())                                                       # the cloud never knew that it was running
    assert b.jobs.empty() and states(sent)[0][0] == "failed" and "interrupted" in states(sent)[0][1]
    b._take(dict(job(), retry_at=7), retry=True)                         # the operator wants it
    c, sent, uploads = make_agent(fake_robot, robot_info, signer, tmp_path)   # restarted again, before it ran
    c._take(dict(job(), retry_at=7), retry=True)
    assert c.jobs.qsize() == 1
    drain(c)
    assert len(uploads) == 2


def test_an_unreadable_ledger_is_said_and_not_fatal(fake_robot, robot_info, signer, tmp_path):
    (tmp_path / "started-jobs.json").write_text("{broken")
    a, _, _ = make_agent(fake_robot, robot_info, signer, tmp_path)
    assert a.ledger == {}


def test_nothing_starts_when_the_run_cannot_be_noted(fake_robot, robot_info, signer, tmp_path):
    a, sent, uploads = make_agent(fake_robot, robot_info, signer, tmp_path)
    a.ledger_file = tmp_path / "taken" / "started-jobs.json"
    (tmp_path / "taken").write_text("a file where the folder should be")
    a.run_job(job())
    assert states(sent)[-1][0] == "failed" and "running" not in [s for s, _ in states(sent)]
    assert uploads == [] and episodes(tmp_path) == []


# ------------------------------------------------------------------------------------------------ uploads
def test_an_upload_is_tried_again(fake_robot, robot_info, signer, tmp_path):
    a, sent, _ = make_agent(fake_robot, robot_info, signer, tmp_path)
    a.upload_waits_s, calls = (0, 0, 0), []

    def put(path, data, ctype):
        calls.append(path.rsplit("/", 1)[1])
        if len(calls) in (1, 2, 4):
            raise OSError("network down")
    a.put = put
    a.run_job(job())
    assert calls == ["telemetry", "telemetry", "telemetry", "episode", "episode"]
    assert states(sent)[-1][0] == "running"                              # the cloud sets 'packaged' itself


def test_a_failed_upload_is_retried_without_a_new_run(fake_robot, robot_info, signer, tmp_path):
    a, sent, _ = make_agent(fake_robot, robot_info, signer, tmp_path)
    a.put = lambda *_: (_ for _ in ()).throw(OSError("network down"))
    a._take(job())
    drain(a)
    assert states(sent)[-1][0] == "failed" and "without a new run" in states(sent)[-1][1], states(sent)[-1]
    before = episodes(tmp_path)
    pol = Recorder(tmp_path)
    b, sent, uploads = make_agent(fake_robot, robot_info, signer, tmp_path, policy=pol)       # even after a restart
    b._take(dict(job(), retry_at=9), retry=True)
    drain(b)
    assert [p.rsplit("/", 1)[1] for p, _ in uploads] == ["telemetry", "episode"]
    assert pol.asked_at is None and episodes(tmp_path) == before and [s for s, _ in states(sent)] == ["claimed"]


def test_a_refused_upload_is_not_sent_again(fake_robot, robot_info, signer, tmp_path):
    a, sent, _ = make_agent(fake_robot, robot_info, signer, tmp_path)
    a.upload_waits_s, calls = (0, 0), []
    a.put = lambda path, *_: calls.append(path) or (_ for _ in ()).throw(UploadRefused("PUT: 422 episode refused"))
    a.run_job(job())
    assert len(calls) == 1 and states(sent)[-1][0] == "failed" and "422" in states(sent)[-1][1]


# ------------------------------------------------------------------------------------------------ before the run
def test_the_wrong_signing_key_stops_the_job_before_the_run(fake_robot, robot_info, signer, tmp_path):
    pol = Recorder(tmp_path)
    a, sent, uploads = make_agent(fake_robot, robot_info, signer, tmp_path, fp="1" * 64, policy=pol)
    a.run_job(job())
    last = states(sent)[-1]
    assert last[0] == "failed" and "the deal wants 1111111111111111" in last[1] and "nothing ran" in last[1], last
    assert pol.asked_at is None and uploads == [] and episodes(tmp_path) == []


@pytest.mark.parametrize("mode", ["email", "auto"])
def test_a_job_parked_by_an_unreadable_state_starts_by_itself_later(fake_robot, robot_info, signer, tmp_path, mode):
    broken = [True]

    def state():
        if broken[0]:
            raise OSError("no network")
        return {"on_duty": True, "paused": False}
    (tmp_path / "ep").mkdir()
    a, sent, uploads = make_agent(fake_robot, robot_info, signer, tmp_path / "ep", buyer=BUYER, operator_state=state,
                                  policy=email_mode() if mode == "email" else auto(tmp_path))
    a._take(approved(job(order=ORDER_75)))
    drain(a)
    assert states(sent)[-1][0] == "awaiting_approval" and "unreadable" in states(sent)[-1][1] and uploads == []
    a._unpark()
    assert a.jobs.empty() and list(a.parked) == [JID]                    # not yet
    broken[0] = False
    a.parked[JID] = (0, a.parked[JID][1])                                # a minute later
    a._unpark()
    drain(a)
    assert len(uploads) == 2 and a.parked == {}


def test_one_failed_read_of_the_state_does_not_hold_the_job(fake_robot, robot_info, signer, tmp_path):
    answers = iter([OSError("blip"), {"on_duty": True, "paused": False}, {"on_duty": True, "paused": False}])

    def state():
        r = next(answers)
        if isinstance(r, Exception):
            raise r
        return r
    a, sent, uploads = make_agent(fake_robot, robot_info, signer, tmp_path, policy=email_mode(), operator_state=state)
    a.state_retries_s = (0,)
    a.run_job(approved(job(order=ORDER_75)))
    assert len(uploads) == 2, states(sent)


# ------------------------------------------------------------------------------------------------ the arm
def test_a_dead_dashboard_in_mid_motion_still_disables_the_arm(fresh_fake_robot, robot_info, signer, tmp_path, monkeypatch):
    from roaas.robots.dobot_cr3a import episode
    from roaas.robots.dobot_cr3a.kit import dobot_proto as dp
    opened, real = [], episode.Dashboard
    monkeypatch.setattr(episode, "Dashboard", lambda *args: opened.append(real(*args)) or opened[-1])
    slow = order([[20, -20, 30, 30, -30, 60], [-20, 20, -30, -30, 30, -60]], speed=5)
    a, sent, uploads = make_agent(fresh_fake_robot, robot_info, signer, tmp_path)
    worker = threading.Thread(target=a.run_job, args=(job(order=slow),), daemon=True)
    worker.start()
    t0 = time.time()
    while time.time() - t0 < 30 and _mode(fresh_fake_robot) != dp.MODE_RUNNING:
        time.sleep(0.1)
    assert _mode(fresh_fake_robot) == dp.MODE_RUNNING
    opened[0].s.close()                                                  # the run's own connection dies
    worker.join(20)
    assert not worker.is_alive() and _mode(fresh_fake_robot) == dp.MODE_DISABLED
    assert len(opened) == 2 and not episode.UNSAFE.is_set()
    assert states(sent)[-1][0] == "failed" and uploads == []


def test_an_arm_that_cannot_be_reached_is_said_loudly(monkeypatch, capsys):
    from roaas.robots import get_adapter
    from roaas.robots.dobot_cr3a import episode

    def dead(*_, **__):
        raise ConnectionError("no route")
    monkeypatch.setattr(episode.time, "sleep", lambda s: None)
    try:
        with pytest.raises(RuntimeError, match="PRESS THE EMERGENCY STOP"):
            episode._make_safe(SimpleNamespace(cmd=dead), dead)
        assert get_adapter("dobot_cr3a").halt(wait_s=1) is False         # Ctrl+C now does not say that all is well
        assert capsys.readouterr().out.lower().count("emergency stop") == 2
    finally:
        episode.UNSAFE.clear()
        episode.ABORT.clear()


def test_ctrl_c_stops_the_robot_before_closing_the_connection(fake_robot, robot_info, signer, tmp_path):
    a, _, _ = make_agent(fake_robot, robot_info, signer, tmp_path)
    did = []

    class Connection(Socket):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            did.append("exit")

        def recv(self, timeout=None):
            raise KeyboardInterrupt

        def close(self, code=1000, reason=""):
            did.append(("close", code))
    a.status = dict
    a.adapter = SimpleNamespace(halt=lambda: did.append("halt"))
    with pytest.raises(KeyboardInterrupt):
        a.run(connect=lambda *args, **kw: Connection())
    assert did == ["halt", ("close", 1000), "exit"] and a.stop.is_set()


# ------------------------------------------------------------------------------------------------ words
def test_the_last_waypoint_at_home_is_named(robot_info):
    from roaas.core.tasks import parse_task
    from roaas.robots import get_adapter
    task, _ = parse_task(order([A, [0, 0, 0, 0, 0, 0]]))
    errors = get_adapter("dobot_cr3a").validate(task).errors
    assert len(errors) == 1 and errors[0].startswith("waypoint 1 is within 2° of home"), errors


@pytest.mark.parametrize("kind, words", [("quote", "(a quote)"), ("validation", "(a public validation)"),
                                         (None, "(a quote or a public validation)")])
def test_the_window_says_what_an_order_check_is_for(fake_robot, robot_info, signer, tmp_path, kind, words):
    a, _, _ = make_agent(fake_robot, robot_info, signer, tmp_path)
    lines = []
    a.log = lines.append
    a._handle({"type": "validate", "id": "1", "kind": kind, "order_text": ORDER_75.decode()})
    assert words in lines[-1] and lines[-1].endswith(": OK")
