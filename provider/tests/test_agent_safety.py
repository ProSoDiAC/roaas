"""The lab agent's safety guards, one job at a time, against the kit's fake CR3A (no cloud: the agent's messages and
uploads are captured). They mirror what Crow's one-run pilot bridge does on the robot PC."""
import base64
import json
import os
import subprocess
import sys
import time

import pytest

from conftest import KIT, REPO
from roaas.agent.agent import LabAgent
from roaas.core import approval
from roaas.core.tasks import encode_task
from roaas.robots import get_adapter
from roaas.settlement import crow_terms as ct

pytestmark = pytest.mark.robot
CR3A = get_adapter("dobot_cr3a")
ORDER = encode_task("dobot_cr3a", "joint_waypoints", "agent-safety-001", "0f1e2d3c4b5a69788796a5b4c3d2e1f0",
                    {"speed_factor": 100, "waypoints": [[4, -4, 8, 8, -8, 16]]}, issued_at_utc="2026-11-26T00:00:00Z")


class Recorder:
    """An approval policy that remembers when it was asked and what existed on disk at that moment."""

    def __init__(self, out_dir, answer=True, then=None):
        self.out_dir, self.answer, self.then = out_dir, answer, then
        self.name, self.asked_at, self.dirs_at_approval = "test", None, None

    def request(self, program_text, host):
        self.asked_at = time.time()
        self.dirs_at_approval = sorted(p.name for p in self.out_dir.iterdir())
        if self.then:
            self.then()
        time.sleep(1.0)                          # the operator takes a moment: nothing may record meanwhile
        self.approved_at = time.time()
        return self.answer


def make_agent(fake_robot, robot_info, signer, out, *, rehearsal=True, fp=None, policy=None, terms=None,
               buyer=None, operator_state=None):
    fp = fp or CR3A_fp(signer)
    sent, uploads = [], []

    def fetch(job):
        if isinstance(terms, Exception):
            raise terms
        t = terms if terms is not None else ct.terms_for(ct.template(CR3A, fp, rehearsal=rehearsal), job["scope"])
        return dict(t, buyer=buyer) if buyer else t

    a = LabAgent(cloud="http://127.0.0.1:9", token="t", robot_info=robot_info, host="127.0.0.1",
                 approval=policy or approval.SimulatorOnly(), signer=signer, out_dir=out, log=lambda s: None,
                 fetch_terms=fetch, operator_state=operator_state or (lambda: {"on_duty": True, "paused": False}),
                 **fake_robot.ports)
    a.send = sent.append
    a.state_retries_s = a.upload_waits_s = ()           # no waiting between tries: the tests of the tries set their own
    a.put = lambda path, data, ctype: uploads.append((path, len(data))) or {"ok": True}
    return a, sent, uploads


def CR3A_fp(signer):
    from roaas.robots.dobot_cr3a.kit import signers
    return signers.fingerprint(signer.public_key())


def job(deliver_in_s=86400, order=ORDER):
    return {"id": "job-0123456789abcdef01234567", "commitment_id": "0x" + "ee" * 32, "buyer": "0x" + "bb" * 20,
            "scope": ct.scope_for_order(order), "deliver_by_ms": int((time.time() + deliver_in_s) * 1000),
            "telemetry_url": "https://roaas-dev.example.workers.dev/t/job-0123456789abcdef01234567.enc"}


def states(sent):
    return [(m["state"], m.get("detail", "")) for m in sent if m.get("type") == "job_event"]


def test_rehearsal_deal_is_checked_then_uploaded(fake_robot, robot_info, signer, tmp_path):
    pol = Recorder(tmp_path)
    a, sent, uploads = make_agent(fake_robot, robot_info, signer, tmp_path, policy=pol)
    a.run_job(job())
    assert [s for s, _ in states(sent)] == ["claimed", "awaiting_approval", "running"], states(sent)
    assert [p for p, _ in uploads] == ["/api/lab/jobs/job-0123456789abcdef01234567/telemetry",
                                       "/api/lab/jobs/job-0123456789abcdef01234567/episode"]
    # the recorder starts only after approval: no episode folder while the operator was asked, and the first
    # telemetry sample is later than the answer
    assert pol.dirs_at_approval == []
    import csv, gzip
    ep = next(p for p in tmp_path.iterdir() if p.is_dir())
    with gzip.open(ep / "telemetry.csv.gz", "rt") as f:
        first_pc_s = int(next(csv.DictReader(f))["t_pc_ns"]) / 1e9
    assert first_pc_s >= pol.approved_at
    assert a.current is None


def test_production_terms_against_the_simulator_are_declined_before_asking(fake_robot, robot_info, signer, tmp_path):
    pol = Recorder(tmp_path)
    a, sent, uploads = make_agent(fake_robot, robot_info, signer, tmp_path, rehearsal=False, policy=pol)
    a.run_job(job())
    assert states(sent)[-1][0] == "declined" and "production terms" in states(sent)[-1][1]
    assert pol.asked_at is None and uploads == [] and list(tmp_path.iterdir()) == []


def test_terms_that_do_not_name_the_order_are_declined(fake_robot, robot_info, signer, tmp_path):
    other = encode_task("dobot_cr3a", "joint_waypoints", "other-001", "ffffffffffffffffffffffffffffffff",
                        {"speed_factor": 100, "waypoints": [[1, 1, 1, 1, 1, 1]]})
    wrong = ct.terms_for(ct.template(CR3A, CR3A_fp(signer), rehearsal=True), ct.scope_for_order(other))
    a, sent, _ = make_agent(fake_robot, robot_info, signer, tmp_path, terms=wrong)
    a.run_job(job())
    assert states(sent)[-1] == ("declined", "the deal's terms do not name this order (orderSha256)")


def test_unreadable_terms_fail_the_job_and_ask_nobody(fake_robot, robot_info, signer, tmp_path):
    pol = Recorder(tmp_path)
    a, sent, _ = make_agent(fake_robot, robot_info, signer, tmp_path, policy=pol, terms=RuntimeError("operators down"))
    a.run_job(job())
    assert states(sent)[-1][0] == "failed" and "operators down" in states(sent)[-1][1] and pol.asked_at is None


def test_deadline_is_checked_again_after_approval(fake_robot, robot_info, signer, tmp_path):
    j = job()
    pol = Recorder(tmp_path, then=lambda: j.update(deliver_by_ms=int((time.time() + 300) * 1000)))   # hours pass
    a, sent, uploads = make_agent(fake_robot, robot_info, signer, tmp_path, policy=pol)
    a.run_job(j)
    last = states(sent)[-1]
    assert last[0] == "failed" and "too late to run" in last[1] and "nothing moved" in last[1], last
    assert "running" not in [s for s, _ in states(sent)]
    assert uploads == [] and list(tmp_path.iterdir()) == []              # the recorder never started


def test_a_delivery_the_deal_would_refuse_is_not_uploaded(fake_robot, robot_info, signer, tmp_path):
    terms = ct.terms_for(ct.template(CR3A, CR3A_fp(signer), rehearsal=True), ct.scope_for_order(ORDER))
    t = terms.get("terms", terms)
    t["acceptance"]["deterministicChecks"].append({"id": "not-ours", "type": "json_schema", "required": True,
                                                    "schema": {"properties": {"format": {"const": "another-format/1"}}}})
    a, sent, uploads = make_agent(fake_robot, robot_info, signer, tmp_path, terms=terms)
    a.run_job(job())
    last = states(sent)[-1]
    assert last[0] == "failed" and "would refuse this delivery" in last[1] and "not-ours" in last[1], last
    assert uploads == []


def test_a_crash_inside_a_job_is_reported_as_failed(fake_robot, robot_info, signer, tmp_path):
    a, sent, _ = make_agent(fake_robot, robot_info, signer, tmp_path)
    a.run_job = lambda j: (_ for _ in ()).throw(KeyError("scope"))
    a.jobs.put(job())
    import threading
    th = threading.Thread(target=a._worker, daemon=True)
    th.start()
    t0 = time.time()
    while time.time() - t0 < 10 and not states(sent):
        time.sleep(0.1)
    a.stop.set()
    assert states(sent) and states(sent)[0][0] == "failed" and "lab agent error" in states(sent)[0][1]


def test_status_names_the_job_in_hand(fake_robot, robot_info, signer, tmp_path):
    seen = []
    pol = Recorder(tmp_path, answer=False, then=lambda: seen.append(a.status()["job_id"]))
    a, sent, _ = make_agent(fake_robot, robot_info, signer, tmp_path, policy=pol)
    a.run_job(job())
    assert seen == ["job-0123456789abcdef01234567"] and a.status()["job_id"] is None


# ------------------------------------------------------------------------------------------------ the console
def test_typeahead_is_dropped_before_the_prompt():
    calls = []
    c = approval.OnSiteJobConsole("job-abcd", ask=lambda p: calls.append("ask") or "ENABLE ABCD",
                                  show=lambda s: calls.append("show"), flush=lambda: calls.append("flush"))
    assert c.request("program", "192.168.5.1") is True
    assert calls == ["show", "flush", "ask"]
    calls.clear()
    c = approval.OnSiteConsole(ask=lambda p: calls.append("ask") or "", show=lambda s: calls.append("show"),
                               flush=lambda: calls.append("flush"))
    assert c.request("program", "192.168.5.1") is False and calls == ["show", "flush", "ask"]


@pytest.mark.skipif(os.name == "nt", reason="POSIX terminal; on Windows the msvcrt path is tried by hand on the mini PC")
def test_flush_really_discards_keys_typed_in_advance():
    import pty
    master, slave = pty.openpty()
    with os.fdopen(slave, "r", closefd=True) as tty:
        os.write(master, b"ENABLE ABCD\n")                     # typed before the prompt appeared
        time.sleep(0.2)
        approval.flush_typeahead(tty)
        os.write(master, b"DECLINE\n")                         # typed after
        assert tty.readline().strip() == "DECLINE"
    os.close(master)


# ------------------------------------------------------------------------------------------------ the CLI
@pytest.mark.parametrize("cmd", [
    ["run", str(KIT / "example_order.json"), "--robot-info", str(KIT / "lab_limits_cr3a.json"), "--live"],
    ["agent", "--cloud", "https://example.invalid", "--robot-info", str(KIT / "lab_limits_cr3a.json"), "--live"],
])
def test_live_is_refused_on_the_simulator(cmd, tmp_path):
    r = subprocess.run([sys.executable, "-m", "roaas.cli", *cmd], cwd=tmp_path, capture_output=True, text=True,
                       timeout=60, env=dict(os.environ, ROAAS_LAB_TOKEN="x", PYTHONPATH=str(REPO / "provider")))
    assert r.returncode != 0 and "--live is for the real robot" in r.stderr, r.stdout + r.stderr


def test_every_http_request_names_roaas():
    """Cloudflare answers 403 (error 1010) to Python's default user agent, on our Worker and on Crow's API."""
    import roaas
    for f in ("roaas/agent/agent.py", "roaas/cli.py"):
        src = (REPO / "provider" / f).read_text()
        assert src.count("urllib.request.Request(") == src.count('"User-Agent": USER_AGENT'), f
    assert roaas.USER_AGENT.startswith("roaas/") and "Python-urllib" not in roaas.USER_AGENT


# ------------------------------------------------------------------------------------------------ automatic mode (D27, D28)
BUYER = "0x" + "ab" * 20
ORDER_75 = encode_task("dobot_cr3a", "joint_waypoints", "agent-auto-001", "1a2b3c4d5e6f708192a3b4c5d6e7f801",
                       {"speed_factor": 75, "waypoints": [[4, -4, 8, 8, -8, 16]]}, issued_at_utc="2026-12-02T00:00:00Z")


def policy_dict(version=1, **kw):
    from roaas.core import policy as P
    args = dict(buyers=[BUYER], max_speed=75, jobs_per_day=10, warning_s=0)
    args.update(kw)
    return P.make("dobot_cr3a", version, **args)


def auto(tmp_path, **kw):
    pol = approval.Automatic(counter_file=tmp_path / "state" / "auto-runs.json", show=lambda s: None)
    pol.apply(policy_dict(**kw))
    return pol


def test_auto_runs_a_listed_buyers_job_without_enable(fake_robot, robot_info, signer, tmp_path):
    pol = auto(tmp_path)
    a, sent, uploads = make_agent(fake_robot, robot_info, signer, tmp_path / "ep", policy=pol, buyer=BUYER)
    (tmp_path / "ep").mkdir()
    a.run_job(job(order=ORDER_75))
    assert [s for s, _ in states(sent)] == ["claimed", "awaiting_approval", "running"], states(sent)
    assert len(uploads) == 2 and pol.runs_today() == 1


def test_auto_declines_unlisted_buyers_fast_orders_and_other_tasks(fake_robot, robot_info, signer, tmp_path):
    a, sent, uploads = make_agent(fake_robot, robot_info, signer, tmp_path, policy=auto(tmp_path), buyer="0x" + "cd" * 20)
    a.run_job(job(order=ORDER_75))
    assert states(sent)[-1][0] == "declined" and "not in the robot's policy" in states(sent)[-1][1]
    a, sent, uploads = make_agent(fake_robot, robot_info, signer, tmp_path, policy=auto(tmp_path), buyer=BUYER)
    a.run_job(job(order=ORDER))                                          # speed_factor 100
    assert states(sent)[-1][0] == "declined" and "above the lab's limit for automatic runs (75)" in states(sent)[-1][1]
    a, sent, uploads = make_agent(fake_robot, robot_info, signer, tmp_path, policy=auto(tmp_path, tasks=["repeatability"]),
                                  buyer=BUYER)
    a.run_job(job(order=ORDER_75))
    assert states(sent)[-1][0] == "declined" and "not offered for automatic runs" in states(sent)[-1][1]
    assert uploads == [] and not (tmp_path / "state").exists()


def test_auto_refuses_at_quote_time(fake_robot, robot_info, signer, tmp_path):
    a, _, _ = make_agent(fake_robot, robot_info, signer, tmp_path, policy=auto(tmp_path))
    assert a.validate(ORDER_75.decode())["ok"] is True
    v = a.validate(ORDER.decode())
    assert v["ok"] is False and v["errors"] == ["speed_factor 100 is above the lab's limit for automatic runs (75)"]
    empty = approval.Automatic(counter_file=tmp_path / "x.json", show=lambda s: None)       # no signed policy yet
    a, _, _ = make_agent(fake_robot, robot_info, signer, tmp_path, policy=empty)
    v = a.validate(ORDER_75.decode())
    assert v["ok"] is False and "no signed policy" in v["errors"][0]


def test_auto_without_a_policy_holds_jobs(fake_robot, robot_info, signer, tmp_path):
    empty = approval.Automatic(counter_file=tmp_path / "x.json", show=lambda s: None)
    a, sent, uploads = make_agent(fake_robot, robot_info, signer, tmp_path, policy=empty, buyer=BUYER)
    j = job(order=ORDER_75)
    a.seen.add(j["id"])
    a.run_job(j)
    assert states(sent)[-1] == ("awaiting_approval", "on hold: no signed policy yet for automatic runs")
    assert j["id"] not in a.seen and uploads == []


def test_auto_daily_cap(fake_robot, robot_info, signer, tmp_path):
    pol = auto(tmp_path, jobs_per_day=1)
    pol.record_run()
    a, sent, uploads = make_agent(fake_robot, robot_info, signer, tmp_path / "ep", policy=pol, buyer=BUYER)
    a.run_job(job(order=ORDER_75))
    assert states(sent)[-1][0] == "failed" and "1 runs already today" in states(sent)[-1][1] and uploads == []


@pytest.mark.parametrize("state", [{"on_duty": True, "paused": True}, {"on_duty": False, "paused": False}, "error"])
def test_auto_holds_while_paused_or_off_duty(fake_robot, robot_info, signer, tmp_path, state):
    def op():
        if state == "error":
            raise OSError("no network")
        return state
    a, sent, uploads = make_agent(fake_robot, robot_info, signer, tmp_path, policy=auto(tmp_path), buyer=BUYER,
                                  operator_state=op)
    j = job(order=ORDER_75)
    a.seen.add(j["id"])
    a.run_job(j)
    last = states(sent)[-1]
    assert last[0] == "awaiting_approval" and last[1].startswith("on hold"), last
    assert j["id"] not in a.seen and uploads == []                        # sent again on resume, then runs


def test_auto_pause_during_the_warning_wins(fake_robot, robot_info, signer, tmp_path):
    answers = iter([{"on_duty": True, "paused": False}, {"on_duty": True, "paused": True}])
    pol = auto(tmp_path)
    a, sent, uploads = make_agent(fake_robot, robot_info, signer, tmp_path / "ep", policy=pol, buyer=BUYER,
                                  operator_state=lambda: next(answers))
    (tmp_path / "ep").mkdir()
    a.run_job(job(order=ORDER_75))
    last = states(sent)[-1]
    assert last[0] == "awaiting_approval" and "nothing moved" in last[1], last
    assert "running" not in [s for s, _ in states(sent)] and uploads == [] and pol.runs_today() == 0
    assert list((tmp_path / "ep").iterdir()) == []                       # the recorder never started


def test_agent_accepts_only_policies_signed_by_the_administrator(fake_robot, robot_info, signer, tmp_path):
    from roaas.core import policy as P
    admin = P.load_private(tmp_path / "admin.pem") if P.keygen(tmp_path / "admin.pem") else None
    intruder = P.load_private(tmp_path / "x.pem") if P.keygen(tmp_path / "x.pem") else None
    empty = approval.Automatic(counter_file=tmp_path / "ep" / "auto-runs.json", show=lambda s: None)
    a, sent, _ = make_agent(fake_robot, robot_info, signer, tmp_path / "ep", policy=empty, buyer=BUYER)
    a.policy_key = admin.public_key()
    a._handle({"type": "policy", "signed": P.sign(policy_dict(version=1), intruder)})
    assert empty.version == 0                                            # the cloud cannot write the rules
    a._handle({"type": "policy", "signed": P.sign(policy_dict(version=2), admin)})
    assert empty.version == 2 and (tmp_path / "ep" / "policy.json").exists()
    a._handle({"type": "policy", "signed": P.sign(policy_dict(version=1, max_speed=100), admin)})
    assert empty.version == 2                                            # an older policy cannot come back
    # a new agent process on the same lab PC starts from the saved policy, so the old one stays refused
    restarted = approval.Automatic(counter_file=tmp_path / "ep" / "auto-runs.json", show=lambda s: None)
    b = LabAgent(cloud="http://127.0.0.1:9", token="t", robot_info=robot_info, host="127.0.0.1", approval=restarted,
                 signer=signer, out_dir=tmp_path / "ep", log=lambda s: None, policy_key=admin.public_key(),
                 fetch_terms=lambda j: {}, operator_state=lambda: {}, **fake_robot.ports)
    assert restarted.version == 2 and b.status()["policy_version"] == 2


def test_auto_mode_needs_the_administrator_key(tmp_path):
    for extra, message in (([], "needs --policy-key"), (["--policy-key", "missing.pub"], "--policy-key:")):
        r = subprocess.run([sys.executable, "-m", "roaas.cli", "agent", "--cloud", "https://example.invalid",
                            "--robot-info", str(KIT / "lab_limits_cr3a.json"), "--approval", "auto", *extra],
                           cwd=tmp_path, capture_output=True, text=True, timeout=60,
                           env=dict(os.environ, ROAAS_LAB_TOKEN="x", PYTHONPATH=str(REPO / "provider")))
        assert r.returncode != 0 and message in r.stderr, r.stdout + r.stderr


# ------------------------------------------------------------------------------------------------ approval by email (D35)
def email_mode(**kw):
    return approval.EmailApproved(show=lambda s: None, sleep=lambda s: None, **kw)


def approved(j, via="by email"):
    return dict(j, approved={"by": "operator", "via": via, "at": 0})


def test_email_mode_runs_an_approved_job_without_enable(fake_robot, robot_info, signer, tmp_path):
    shown = []
    pol = approval.EmailApproved(show=shown.append, sleep=lambda s: None)
    a, sent, uploads = make_agent(fake_robot, robot_info, signer, tmp_path / "ep", policy=pol)
    (tmp_path / "ep").mkdir()
    a.run_job(approved(job(order=ORDER_75)))
    assert [s for s, _ in states(sent)] == ["claimed", "awaiting_approval", "running"], states(sent)
    assert len(uploads) == 2 and "RUN APPROVED BY EMAIL: the arm starts in 10 s" in shown[0]


def test_email_mode_holds_a_job_nobody_approved(fake_robot, robot_info, signer, tmp_path):
    a, sent, uploads = make_agent(fake_robot, robot_info, signer, tmp_path / "ep", policy=email_mode())
    (tmp_path / "ep").mkdir()
    for j in (job(order=ORDER_75), dict(job(order=ORDER_75), approved=None),
              dict(job(order=ORDER_75), approved={"by": "someone else"})):
        a.seen.add(j["id"])
        a.run_job(j)
        assert states(sent)[-1] == ("awaiting_approval", "waiting for the operator's approval by email")
        assert j["id"] not in a.seen                                     # sent again, approved, after the click
    assert uploads == [] and list((tmp_path / "ep").iterdir()) == []


def test_email_mode_speed_limit_at_quote_and_job_time(fake_robot, robot_info, signer, tmp_path):
    a, sent, uploads = make_agent(fake_robot, robot_info, signer, tmp_path, policy=email_mode())
    assert a.validate(ORDER_75.decode())["ok"] is True
    v = a.validate(ORDER.decode())                                       # speed_factor 100
    assert v["ok"] is False and v["errors"] == ["speed_factor 100 is above the lab's limit for runs approved by email (75)"]
    a.run_job(approved(job(order=ORDER)))
    assert states(sent)[-1][0] == "declined" and "above the lab's limit" in states(sent)[-1][1] and uploads == []


@pytest.mark.parametrize("answers", [[{"on_duty": True, "paused": True}],
                                     [{"on_duty": True, "paused": False}, {"on_duty": True, "paused": True}]])
def test_email_mode_pause_wins_before_and_after_the_warning(fake_robot, robot_info, signer, tmp_path, answers):
    it = iter(answers)
    a, sent, uploads = make_agent(fake_robot, robot_info, signer, tmp_path / "ep", policy=email_mode(),
                                  operator_state=lambda: next(it))
    (tmp_path / "ep").mkdir()
    j = approved(job(order=ORDER_75))
    a.seen.add(j["id"])
    a.run_job(j)
    last = states(sent)[-1]
    assert last[0] == "awaiting_approval" and "paused" in last[1], last
    assert j["id"] not in a.seen and uploads == [] and list((tmp_path / "ep").iterdir()) == []


def test_other_modes_ignore_the_cloud_s_approval_mark(fake_robot, robot_info, signer, tmp_path):
    asked = []
    pol = Recorder(tmp_path)
    pol.request = lambda text, host: asked.append(text) or False          # the operator does not type ENABLE
    a, sent, uploads = make_agent(fake_robot, robot_info, signer, tmp_path, policy=pol)
    a.run_job(approved(job(order=ORDER_75)))
    assert asked and "running" not in [s for s, _ in states(sent)] and uploads == []
