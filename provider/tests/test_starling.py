"""The ModalAI Starling 2's sensor_capture (D41): validation, the SSH probe's parsing, a capture on the fake drone, its
signed episode, its Crow terms and checks (compared with Crow's own code when CROW_REPO is set), and a full job
through the real Worker under `wrangler dev` with ROBOT_ID=modalai_starling_2 (ROAAS_CLOUD_E2E=1).
"""
import base64
import json
import os
import subprocess
import tarfile
import threading
import time
from pathlib import Path

import pytest

from roaas.core import approval
from roaas.core.model import Deal, NotReady
from roaas.core.packaging import build_delivery
from roaas.core.tasks import encode_task, parse_task
from roaas.core.verify import verify_delivery
from roaas.robots import get_adapter
from roaas.robots.modalai_starling_2 import fake, link, logdata
from roaas.settlement import crow_checks as cc
from roaas.settlement import crow_terms as ct

DRONE = get_adapter("modalai_starling_2")
URL = "https://roaas-starling-dev.example.workers.dev/t/job-000000000000000000000000.enc"
NONCE = "0123456789abcdef0123456789abcdef"
INFO = {"model": "ModalAI Starling 2 (fake)", "controller_firmware": "fake"}

# What `voxl-inspect-battery -n` and `voxl-inspect-qvio -n` printed on the real drone (2026-12-15), cut by timeout.
PROBE_TEXT = (
    "svc voxl-camera-server active\nsvc voxl-imu-server active\nsvc voxl-qvio-server active\n"
    "svc voxl-vision-hub active\nlogger idle\nfree_kb 62914320\n"
    "bat \x1bcwaiting for Autopilot /run/mpa/mavlink_sys_status/\n"
    "bat \x1bc\x1b[?7l\x1b[1m Voltage |  Charge | Current |  Power  |\n"
    "bat \x1b[0m   7.20V |    56%  |   0.52A |   3.74W |\n"
    "bat    7.17V |    55%  |   0.51A |   3.67W |\nbat received SIGTERM\n"
    "vio \x1b[?7lwaiting for server\nvio \x1b[1m\n"
    "vio  dt(ms) |    T_imu_wrt_vio (m)   |Roll Pitch Yaw (deg)|features|quality| state| error_codes |\n"
    "vio \x1b[0m    0.0 |    0.00    0.00    0.00|  -0.0    0.0    0.0|    10  |    5% | OKAY | \n"
    "vio    30.3 |    0.00    0.00    0.00|  -0.0    0.0    0.0|    11  |    5% | OKAY | \n")
LIMITS = DRONE.public_limits()


def order(duration=20, motion="still", order_id="cap-0001", nonce=NONCE, **extra):
    raw = encode_task("modalai_starling_2", "sensor_capture", order_id, nonce,
                      {"duration_s": duration, "motion": motion, **extra}, issued_at_utc="2026-12-15T00:00:00Z")
    return parse_task(raw)[0]


def test_validation_is_strict():
    assert DRONE.validate(order()).ok
    assert DRONE.validate(order(60, "handheld")).ok
    for t, word in ((order(9), "duration_s"), (order(61), "duration_s"), (order(motion="flying"), "motion"),
                    (order(speed_percent=50), "unknown field")):
        v = DRONE.validate(t)
        assert not v.ok and word in " ".join(v.errors), v.errors
    assert not DRONE.validate(order(), {"max_duration_s": 15}).ok          # the lab's own, tighter limits
    assert DRONE.telemetry_upper_bytes(order(60)) < 80_000_000 < DRONE.max_telemetry_bytes


def test_the_probe_reads_the_drones_own_output():
    st = link.parse_probe(PROBE_TEXT)
    assert (st.battery_v, st.battery_percent, st.vio_state, st.vio_features) == (7.17, 55, "OKAY", 11)
    assert st.logger_running is False and st.free_kb == 62914320 and st.problems(LIMITS) == []
    caps_on = link.parse_probe(PROBE_TEXT.replace("OKAY", "FAILED").replace("55%", "12%"))
    p = " ".join(caps_on.problems(LIMITS))
    assert "battery at 12%" in p and "VIO is FAILED: remove the lens caps" in p
    assert "voxl-px4" in " ".join(link.parse_probe("svc x active\n").problems(LIMITS))


def test_the_logger_command():
    assert link.logger_args(30, "/data/roaas/x") == [
        "voxl-logger", "-t", "30", "-d", "/data/roaas/x", "-n", "roaas", "-c", "hires_small_color", "-k", "29",
        "-c", "tracking", "-k", "59", "-i", "imu_apps", "-v", "qvio", "-f", "vvhub_body_wrt_local"]


def test_only_on_site_approval():
    assert DRONE.unattended is False
    from roaas.agent.agent import LabAgent
    with pytest.raises(ValueError, match="on-site only"):
        LabAgent(cloud="http://127.0.0.1:9", token="t", robot_info={}, host="127.0.0.1",
                 approval=approval.EmailApproved(), signer=None, out_dir=Path("."), robot_id="modalai_starling_2")


def capture(tmp, signer, task, **conn):
    return DRONE.execute(task, host="127.0.0.1", robot_info=INFO, approval=approval.SimulatorOnly(), signer=signer,
                         out_dir=tmp, deal=Deal(settlement="manual"), fake_sleep_s=0.05, **conn)


@pytest.fixture(scope="module")
def made(signer, tmp_path_factory):
    task = order(20, "handheld")
    ep = capture(tmp_path_factory.mktemp("episodes"), signer, task)
    doc, ciphertext = build_delivery(ep.path, telemetry_url=URL, telemetry_file=DRONE.telemetry_file)
    return task, ep, doc, ciphertext


def test_a_capture_is_signed_and_verifies(made):
    task, ep, doc, ciphertext = made
    assert ep.status == "completed"
    res = DRONE.verify_episode_dir(ep.path, task.raw)
    assert all(r.ok for r in res), [r.line() for r in res if not r.ok]
    m = json.loads((ep.path / "manifest.json").read_text())
    assert m["recorder"]["simulator"] is True and m["summary"]["all_ok"] and m["summary"]["vio_ok_permille"] == 1000
    assert m["program"]["thresholds"] == {"min_vio_ok_permille": 900, "still_max_displacement_mm": 150,
                                          "handheld_min_path_mm": 2000}
    assert m["stats"]["channels"]["imu_apps"]["samples"] > 15_000 and m["preview"]["samples"] == 600
    assert m["stats"]["channels"]["qvio"]["repeated_timestamps"] == 1          # kept the update, not a gap
    assert m["stats"]["channels"]["qvio"]["samples"] == 601
    names = tarfile.open(ep.path / "telemetry.tar.gz").getnames()
    assert "capture/info.json" in names and "capture/etc/modalai/extrinsics.conf" in names
    assert not any("modem" in n for n in names)                       # network settings never travel
    fp = m["signer"]["pubkey_sha256"]
    r = verify_delivery(doc, expected_order=task.raw, fingerprint=fp, telemetry_ciphertext=ciphertext)
    assert all(x.ok for x in r), [x.line() for x in r if not x.ok]


def test_the_archive_is_reproducible(made, tmp_path):
    _, ep, _, _ = made
    log = logdata.find_log(next((ep.path / "raw").iterdir()))
    logdata.pack(log, tmp_path / "again.tar.gz")
    assert (tmp_path / "again.tar.gz").read_bytes() == (ep.path / "telemetry.tar.gz").read_bytes()


def test_a_tampered_archive_or_preview_is_caught(made, tmp_path, signer):
    task, ep, _, _ = made
    import shutil
    bad = tmp_path / "bad"
    shutil.copytree(ep.path, bad)
    m = json.loads((bad / "manifest.json").read_text())
    m["preview"]["x_mm"][5] += 1
    from roaas.core.canonical import canonical
    body = canonical(m)
    (bad / "manifest.json").write_bytes(body)
    (bad / "manifest.sig").write_text(base64.b64encode(signer.sign(body)).decode())
    assert {r.id for r in DRONE.verify_episode_dir(bad, task.raw) if not r.ok} == {"preview-matches-data"}


def test_the_lab_refuses_what_the_order_did_not_get(signer, tmp_path):
    ep = capture(tmp_path, signer, order(20, "still"), fake_vio_ok_permille=500)
    m = json.loads((ep.path / "manifest.json").read_text())
    assert m["summary"]["vio_ok_permille"] == 500 and not m["summary"]["all_ok"]
    assert [c["id"] for c in m["summary"]["checks"] if not c["ok"]] == ["vio-ok"]
    assert not all(r.ok for r in DRONE.verify_episode_dir(ep.path))
    with pytest.raises(NotReady, match="battery at 10%"):
        capture(tmp_path, signer, order(20), fake_battery=10)


def test_the_terms(made):
    task, _, doc, _ = made
    fp = json.loads(doc)["manifest"]["signer"]["pubkey_sha256"]
    t = ct.template(DRONE, fp, rehearsal=True)
    assert ct.floats_in(t) == []
    assert [c["id"] for c in t["checks"]] == ["format", "order-text", "manifest-signature", "order", "run", "channels",
                                              "vio-ok", "duration", "preview-bounds", "preview-lengths",
                                              "preview-time", "hidden"]
    text = json.dumps(t)
    assert "telemetry.tar.gz" in text and "joint" not in text and "125 Hz" not in text
    scope = ct.scope_for_order(task.raw)
    rehearsal = cc.deal_checks(ct.terms_for(t, scope))
    production = cc.deal_checks(ct.terms_for(ct.template(DRONE, fp), scope))
    assert {r.id for r in cc.blocking(rehearsal, cc.evaluate(rehearsal, doc))} == set()
    assert {r.id for r in cc.blocking(production, cc.evaluate(production, doc))} == {"run"}   # a fake drone
    from roaas.cli import default_pricing
    assert default_pricing(DRONE)["sensor_capture"]["formula"] == "base + per_second x duration_s"


def test_the_drones_catalogue_is_generated():
    cat = json.loads((Path(__file__).resolve().parents[2] / "crow" / "devices" / "modalai_starling_2" /
                      "offers.json").read_text())
    pricing = json.loads((Path(__file__).resolve().parents[2] / "crow" / "devices" / "modalai_starling_2" /
                          "pricing.json").read_text())
    again = ct.offers_catalog(DRONE, pricing, "https://roaas-starling.roaas-cloud.workers.dev",
                              card_url="https://roaas-seller-starling.roaas-cloud.workers.dev/agent.json")
    assert cat == again, "rebuild crow/devices/modalai_starling_2/offers.json with `roaas offers build`"


def variants(made, signer):
    _, _, doc, _ = made
    out = {"good": doc}
    d = json.loads(doc)
    d["manifest"]["summary"]["vio_ok_permille"] = 899
    out["vio-low"] = _resign(d, signer)
    d = json.loads(doc)
    d["manifest"]["stats"]["channels"]["tracking"]["samples"] = 3
    out["too-few-frames"] = _resign(d, signer)
    d = json.loads(doc)
    d["manifest"]["preview"]["z_mm"][3] = 9000
    out["outside-the-space"] = _resign(d, signer)
    d = json.loads(doc)
    del d["manifest"]["stats"]["channels"]["imu_apps"]
    out["channel-missing"] = _resign(d, signer)
    return out


def _resign(d, signer):
    text = json.dumps(d["manifest"], sort_keys=True)
    d["manifest_text"] = text
    d["manifest_sig"] = base64.b64encode(signer.sign(text.encode())).decode()
    return json.dumps(d).encode()


def test_each_drone_check_catches_its_fault(made, signer):
    task, _, doc, _ = made
    fp = json.loads(doc)["manifest"]["signer"]["pubkey_sha256"]
    checks = cc.deal_checks(ct.terms_for(ct.template(DRONE, fp, rehearsal=True), ct.scope_for_order(task.raw)))
    want = {"good": set(), "vio-low": {"vio-ok"}, "too-few-frames": {"channels"},
            "outside-the-space": {"preview-bounds"}, "channel-missing": {"channels"}}
    for name, d in variants(made, signer).items():
        assert {r.id for r in cc.blocking(checks, cc.evaluate(checks, d))} == want[name], name


@pytest.mark.skipif(not os.environ.get("CROW_REPO"), reason="set CROW_REPO to a built clone of Crow")
def test_same_verdicts_as_crows_adjudicator_code(made, signer, tmp_path):
    task, _, doc, _ = made
    fp = json.loads(doc)["manifest"]["signer"]["pubkey_sha256"]
    terms = ct.terms_for(ct.template(DRONE, fp, rehearsal=True), ct.scope_for_order(task.raw))
    (tmp_path / "terms.json").write_text(json.dumps(terms))
    checks = cc.deal_checks(terms)
    for name, d in variants(made, signer).items():
        (tmp_path / "delivery.json").write_bytes(d)
        r = subprocess.run(["node", "examples/check-delivery.ts", "--json", str(tmp_path / "terms.json"),
                            str(tmp_path / "delivery.json")], cwd=os.environ["CROW_REPO"], capture_output=True,
                           text=True, timeout=180)
        crow = json.loads(r.stdout)
        crow_failing = {o["checkId"] for o in crow["deterministic"] if not o["passed"] and o["required"]}
        assert {x.id for x in cc.blocking(checks, cc.evaluate(checks, d))} == crow_failing, (name, crow)


# ---------------------------------------------------------------------- the Worker, as the drone's job API
PRICING = {"token": "0x00000000000000000000000000000000000000aa", "deliver_within_sec": 86400,
           "sensor_capture": {"formula": "base + per_second x duration_s", "base": "50000000", "per_second": "2000000"}}


@pytest.fixture(scope="module")
def drone_cloud(tmp_path_factory):
    if os.environ.get("ROAAS_CLOUD_E2E") != "1":
        pytest.skip("set ROAAS_CLOUD_E2E=1")
    from conftest import REPO, free_port
    from test_cloud_local import ADAPTER_KEY, LAB_TOKEN, call
    port = free_port()
    log = open(tmp_path_factory.mktemp("wrangler-log") / "wrangler.log", "w")
    proc = subprocess.Popen(
        ["npx", "--no-install", "wrangler", "dev", "--port", str(port), "--ip", "127.0.0.1",
         "--persist-to", str(tmp_path_factory.mktemp("wrangler-state")),
         "--var", f"ADAPTER_KEY:{ADAPTER_KEY}", "--var", f"LAB_TOKEN:{LAB_TOKEN}", "--var", "SKIP_HELD_CHECK:1",
         "--var", "ROBOT_ID:modalai_starling_2", "--var", "PUBLIC_BASE:https://roaas-starling-dev.example.workers.dev",
         "--var", f"PRICING_JSON:{json.dumps(PRICING)}", "--var", "SELLER_URL:", "--var", "OPERATORS:http://127.0.0.1:9"],
        cwd=REPO / "cloud", stdout=log, stderr=subprocess.STDOUT,
        env=dict(os.environ, WRANGLER_SEND_METRICS="false", CI="1"), start_new_session=True)
    base = f"http://127.0.0.1:{port}"
    t0 = time.time()
    while time.time() - t0 < 90:
        try:
            if call(base, "GET", "/api/status", key=None)[0] == 200:
                break
        except OSError:
            pass
        time.sleep(0.5)
    else:
        import signal
        os.killpg(proc.pid, signal.SIGTERM)
        pytest.fail("wrangler dev did not start; see " + log.name)
    yield base
    import signal
    os.killpg(proc.pid, signal.SIGTERM)
    proc.wait(10)


def test_a_full_job_through_the_drones_job_api(drone_cloud, signer, tmp_path):
    from roaas.agent.agent import LabAgent
    from test_cloud_local import LAB_TOKEN, call
    lines = []
    fetch = lambda job: ct.terms_for(ct.template(DRONE, _fp(signer), rehearsal=True), job["scope"])  # noqa: E731
    a = LabAgent(cloud=drone_cloud, token=LAB_TOKEN, robot_info=INFO, host="127.0.0.1",
                 approval=approval.SimulatorOnly(), signer=signer, out_dir=tmp_path, log=lines.append,
                 fetch_terms=fetch, robot_id="modalai_starling_2", fake_sleep_s=0.05)
    threading.Thread(target=a.run, daemon=True).start()
    try:
        t0 = time.time()
        while time.time() - t0 < 30 and not json.loads(call(drone_cloud, "GET", "/api/status", key=None)[1]).get("accepting"):
            time.sleep(0.5)
        st = json.loads(call(drone_cloud, "GET", "/api/status", key=None)[1])
        assert st["robot"] == "modalai_starling_2" and st["accepting"], st
        offers = json.loads(call(drone_cloud, "GET", "/api/offers", key=None)[1])
        assert [o["id"] for o in offers["offers"]] == ["modalai_starling_2/sensor_capture"]

        raw = encode_task("modalai_starling_2", "sensor_capture", "drone-e2e-001", "fedcba9876543210fedcba9876543210",
                          {"duration_s": 30, "motion": "handheld"}, issued_at_utc="2026-12-15T00:00:00Z")
        scope = ct.scope_for_order(raw)
        code, body = call(drone_cloud, "POST", "/api/crow/quote", {"buyer": "0x" + "b" * 40, "scope": scope})
        assert code == 200, body
        q = json.loads(body)
        assert q["price"]["amount"] == "110000000"                    # 50 + 2 x 30 tUSDC
        bad = ct.scope_for_order(encode_task("modalai_starling_2", "sensor_capture", "drone-e2e-002", "ab" * 16,
                                             {"duration_s": 90, "motion": "still"}))
        code, body = call(drone_cloud, "POST", "/api/crow/quote", {"buyer": "0xb", "scope": bad})
        assert code == 422 and b"duration_s" in body                  # refused by the lab's own rules

        cid = "0x" + "d1" * 32
        code, body = call(drone_cloud, "POST", "/api/crow/jobs", {"commitmentId": cid, "quoteId": q["quoteId"],
                                                                  "scope": scope}, headers={"Idempotency-Key": cid})
        assert code == 200, body
        job_id = json.loads(body)["jobId"]
        t0 = time.time()
        while time.time() - t0 < 90:
            code, body = call(drone_cloud, "GET", f"/api/crow/jobs/{job_id}/result")
            if code == 200:
                break
            assert code == 202, body
            time.sleep(1)
        else:
            pytest.fail("no result; agent log:\n" + "\n".join(lines))
        doc = json.loads(body)
        assert doc["full_telemetry"]["plaintext"] == "telemetry.tar.gz"
        code, ciphertext = call(drone_cloud, "GET", f"/t/{job_id}.enc", key=None)
        assert code == 200 and len(ciphertext) == doc["full_telemetry"]["bytes"]
        r = verify_delivery(body, expected_order=raw, fingerprint=_fp(signer), telemetry_ciphertext=ciphertext)
        assert all(x.ok for x in r), [x.line() for x in r if not x.ok]
    finally:
        a.stop.set()


def _fp(signer):
    from roaas.core import signing
    return signing.fingerprint(signer.public_key())
