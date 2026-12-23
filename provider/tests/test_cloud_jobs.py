"""The job API when things go wrong around a job (bug hunt of 2026-12-09): a stand-in lab agent that this file drives
message by message, against the real Worker under `wrangler dev`.

Run with ROAAS_CLOUD_E2E=1 (needs `npm install` in cloud/).
"""
import hashlib
import json
import os
import signal
import subprocess
import threading
import time

import pytest

from conftest import REPO, free_port
from roaas.core.tasks import encode_task
from test_cloud_local import ADAPTER_KEY, ADMIN_TOKEN, LAB_TOKEN, PRICING, call, lab_call, scope_of

pytestmark = pytest.mark.skipif(os.environ.get("ROAAS_CLOUD_E2E") != "1", reason="set ROAAS_CLOUD_E2E=1")
GONE_S = 3
BASE = "https://roaas-dev.example.workers.dev"
IDLE = {"robot": "dobot_cr3a", "ready": True, "on_duty": True, "busy": False, "job_id": None, "held": []}


@pytest.fixture(scope="module")
def cloud(tmp_path_factory):
    port, log = free_port(), tmp_path_factory.mktemp("wrangler-log") / "wrangler.log"
    variables = {"ADAPTER_KEY": ADAPTER_KEY, "LAB_TOKEN": LAB_TOKEN, "ADMIN_TOKEN": ADMIN_TOKEN, "SKIP_HELD_CHECK": "1",
                 "LOG_NOTIFY_BODY": "1", "PUBLIC_BASE": BASE, "PRICING_JSON": json.dumps(PRICING),
                 "AGENT_GONE_SEC": str(GONE_S)}
    proc = subprocess.Popen(
        ["npx", "--no-install", "wrangler", "dev", "--port", str(port), "--ip", "127.0.0.1",
         "--inspector-port", str(free_port()),        # the default one is shared: two of these at once would clash
         "--persist-to", str(tmp_path_factory.mktemp("wrangler-state")),
         *[x for k, v in variables.items() for x in ("--var", f"{k}:{v}")]],
        cwd=REPO / "cloud", stdout=open(log, "w"), stderr=subprocess.STDOUT, start_new_session=True,
        env=dict(os.environ, WRANGLER_SEND_METRICS="false", CI="1"))
    base, t0 = f"http://127.0.0.1:{port}", time.time()
    try:
        while True:
            try:
                if call(base, "GET", "/api/status", key=None)[0] == 200:
                    break
            except OSError:
                pass
            if time.time() - t0 > 90:
                pytest.fail(f"wrangler dev did not start; see {log}")
            time.sleep(0.3)
        yield base, port, log
    finally:
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(10)


class Agent:
    """A lab agent that answers every order check with yes, keeps what it is sent, and says only what the test says."""

    def __init__(self, cloud, **status):
        from websockets.sync.client import connect
        self.got, self.status = [], {**IDLE, **status}
        self.ws = connect(cloud[0].replace("http://", "ws://") + "/api/lab/ws",
                          additional_headers={"Authorization": f"Bearer {LAB_TOKEN}"}, close_timeout=1)
        self.say(type="hello", status=self.status, fresh=True)
        threading.Thread(target=self._read, daemon=True).start()
        until(lambda: json.loads(call(cloud[0], "GET", "/api/status", key=None)[1])["online"], "the agent is not online")

    def _read(self):
        try:
            for raw in self.ws:
                m = json.loads(raw)
                self.got.append(m)
                if m["type"] == "validate":
                    self.say(type="validate_result", id=m["id"], ok=True, errors=[], warnings=[],
                             estimate={"motion_s": 2, "motion_upper_s": 4, "recording_upper_s": 20, "segments": 2})
        except Exception:
            pass

    def say(self, **m):
        self.ws.send(json.dumps(m))

    def event(self, jid, state, detail=""):
        self.say(type="job_event", job_id=jid, state=state, detail=detail)

    def report(self, **status):
        self.status.update(status)
        self.say(type="status", status=self.status)

    def jobs(self, jid):
        return [m for m in self.got if m["type"] == "job" and m["job"]["id"] == jid]

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.ws.close()


def until(ok, what, seconds=10):
    t0 = time.time()
    while time.time() - t0 < seconds:
        if ok():
            return
        time.sleep(0.05)
    pytest.fail(what)


COUNT = iter(range(1, 1000))


def an_order():
    n = next(COUNT)
    return scope_of(encode_task("dobot_cr3a", "joint_waypoints", f"jobs-{n:03d}", f"{n:032x}",
                                {"speed_factor": 50, "waypoints": [[5, -5, 10, 10, -10, 20]]},
                                issued_at_utc="2026-12-23T00:00:00Z")), "0x" + hashlib.sha256(b"%d" % n).hexdigest()


def funded(cloud):
    """A quote and its deal, funded: (the job's id, its scope, its commitment)."""
    scope, cid = an_order()
    code, body = call(cloud[0], "POST", "/api/crow/quote", {"scope": scope})
    assert code == 200, body
    code, body = call(cloud[0], "POST", "/api/crow/jobs", {"commitmentId": cid, "quoteId": json.loads(body)["quoteId"],
                                                          "scope": scope}, headers={"Idempotency-Key": cid})
    assert code == 200, body
    return json.loads(body)["jobId"], scope, cid


def state(cloud, jid):
    return json.loads(lab_call(cloud[0], "GET", f"/api/lab/jobs/{jid}")[1])["job"]["state"]


def reaches(cloud, jid, wanted):
    until(lambda: state(cloud, jid) == wanted, f"{jid} is not {wanted}")


def decline(cloud, jid):
    return lab_call(cloud[0], "POST", f"/api/lab/jobs/{jid}/decline", {"reason": "test"})


def test_failed_jobs_do_not_fill_the_queue(cloud):
    with Agent(cloud) as a:
        for _ in range(3):                                               # MAX_QUEUE is 3
            jid, _, _ = funded(cloud)
            a.event(jid, "failed", "robot not ready")
            reaches(cloud, jid, "failed")
        assert json.loads(call(cloud[0], "GET", "/api/status", key=None)[1])["queue"] == 0
        code, body = call(cloud[0], "POST", "/api/crow/quote", {"scope": an_order()[0]})
        assert code == 200, body


def test_a_retry_is_refused_while_the_agent_has_the_job(cloud):
    with Agent(cloud) as a:
        jid, _, _ = funded(cloud)
        a.event(jid, "awaiting_approval")
        a.report(held=[jid])
        reaches(cloud, jid, "awaiting_approval")
        code, body = lab_call(cloud[0], "POST", f"/api/lab/jobs/{jid}/retry", {})
        assert code == 409 and b"already has this job" in body, body
        a.report(held=[])
        a.event(jid, "failed", "left for later")
        reaches(cloud, jid, "failed")
        assert lab_call(cloud[0], "POST", f"/api/lab/jobs/{jid}/retry", {})[0] == 200
        until(lambda: any(m.get("retry") for m in a.jobs(jid)), "the retry was not sent")
        asked = a.jobs(jid)[-1]["job"]["retry_at"]
        assert asked > 1_700_000_000_000 and "retry" not in a.jobs(jid)[0]
    with Agent(cloud) as b:                                              # sent again, as the same request
        until(lambda: b.jobs(jid), "the job was not sent again")
        assert b.jobs(jid)[0]["retry"] is True and b.jobs(jid)[0]["job"]["retry_at"] == asked
    old = {k: v for k, v in IDLE.items() if k != "held"}
    with Agent(cloud) as c:                                              # an agent of before: it would run it twice
        c.status = old
        c.say(type="hello", status=old, fresh=False)
        until(lambda: len(c.jobs(jid)) == 2, "the job was not sent again")
        assert "retry" not in c.jobs(jid)[1]
        assert decline(cloud, jid)[0] == 200


def test_a_decline_reaches_the_agent_and_stays(cloud):
    with Agent(cloud) as a:
        jid, _, _ = funded(cloud)
        a.event(jid, "claimed")
        reaches(cloud, jid, "claimed")
        assert decline(cloud, jid)[0] == 200
        until(lambda: {"type": "cancel", "job_id": jid} in a.got, "the agent was not told")
        a.event(jid, "running")                                          # too late to change the operator's word
        a.event(jid, "failed", "x")
        a.event(marker := funded(cloud)[0], "claimed")
        reaches(cloud, marker, "claimed")
        assert state(cloud, jid) == "declined"
        a.event(marker, "running")
        a.report(held=[marker], job_id=marker, busy=True)
        reaches(cloud, marker, "running")
        until(lambda: decline(cloud, marker)[0] == 409, "a running job was declined")
        assert b"emergency stop" in decline(cloud, marker)[1] and state(cloud, marker) == "running"
        a.event(marker, "failed", "x")


def test_a_job_approved_while_the_agent_gives_it_back_is_sent_again(cloud):
    with Agent(cloud, approval="email") as a:
        jid, _, _ = funded(cloud)
        until(lambda: a.jobs(jid), "the job was not sent")
        assert lab_call(cloud[0], "POST", f"/api/lab/jobs/{jid}/approve", {})[0] == 200
        until(lambda: len(a.jobs(jid)) == 2, "the approval was not sent")
        a.event(jid, "awaiting_approval", "waiting for the operator's approval by email")     # it had missed it
        until(lambda: len(a.jobs(jid)) == 3, "the approved job was not sent again")
        assert a.jobs(jid)[2]["job"]["approved"]["by"] == "operator"
        assert decline(cloud, jid)[0] == 200


def test_a_delivery_is_taken_when_the_running_event_was_lost(cloud):
    with Agent(cloud) as a:
        jid, scope, cid = funded(cloud)
        a.event(jid, "awaiting_approval")
        reaches(cloud, jid, "awaiting_approval")
        auth = {"Authorization": f"Bearer {LAB_TOKEN}"}
        telemetry = {"some": "telemetry"}
        doc = {"format": "roaas-episode/1", "order_text": scope["orderText"], "manifest": {"deal": {"commitment_id": cid}},
               "full_telemetry": {"url": f"{BASE}/t/{jid}.enc",
                                  "ciphertext_sha256": hashlib.sha256(json.dumps(telemetry).encode()).hexdigest()}}

        def put(what, body):
            return call(cloud[0], "PUT", f"/api/lab/jobs/{jid}/{what}", body, key=None, headers=auth)
        assert put("episode", doc)[0] == 422                             # not before its telemetry
        assert put("telemetry", telemetry)[0] == 200
        assert put("episode", doc)[0] == 200 and state(cloud, jid) == "packaged"
        code, body = put("episode", doc)                                 # our answer was lost: the lab sends it again
        assert code == 200 and json.loads(body)["already"] is True
        assert put("episode", dict(doc, note="another"))[0] == 409
        a.event(jid, "running")                                          # the lost event, at last
        a.event(other := funded(cloud)[0], "failed", "x")
        reaches(cloud, other, "failed")
        assert state(cloud, jid) == "packaged"


@pytest.mark.parametrize("change, words", [
    (lambda o: dict(o, nonce=o["nonce"].upper().replace("0", "A", 1)), "nonce"),
    (lambda o: dict(o, nonce=o["nonce"] + "00"), "nonce"),
    (lambda o: dict(o, notes="n" * 3000), "22 to 3002 characters")])
def test_validate_applies_the_quote_s_own_rules(cloud, change, words):
    text = json.dumps(change(json.loads(an_order()[0]["orderText"])), separators=(",", ":"))
    code, body = call(cloud[0], "POST", "/api/validate", {"orderText": text}, key=None)
    assert code == 422 and json.loads(body)["ok"] is False and words in json.loads(body)["errors"][0], body


def test_the_agent_is_told_what_an_order_check_is_for(cloud):
    with Agent(cloud) as a:
        scope = an_order()[0]
        assert call(cloud[0], "POST", "/api/validate", {"orderText": scope["orderText"]}, key=None)[0] == 200
        assert call(cloud[0], "POST", "/api/crow/quote", {"scope": scope})[0] == 200
        assert [m["kind"] for m in a.got if m["type"] == "validate"] == ["validation", "quote"]


def test_one_email_when_the_agent_disappears(cloud):
    log = cloud[2]
    mails = lambda: log.read_text(errors="replace").count("): lab agent disconnected")   # noqa: E731
    with Agent(cloud):
        pass                                                             # closed on purpose (Ctrl+C)
    before = mails()
    time.sleep(GONE_S + 1.5)
    assert mails() == before
    a = Agent(cloud)                                                     # its network dies: no close, no more status
    until(lambda: mails() == before + 1, "no email", GONE_S + 5)
    time.sleep(GONE_S + 1)
    assert mails() == before + 1                                         # one, not one every few seconds
    a.ws.socket.close()
