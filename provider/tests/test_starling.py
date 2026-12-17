"""The ModalAI Starling 2's field_survey (D44): validation, the SSH probe's parsing, a survey flown by the fake drone,
its signed episode, its Crow terms and checks (compared with Crow's own code when CROW_REPO is set), and a full job
through the real Worker under `wrangler dev` with ROBOT_ID=modalai_starling_2 (ROAAS_CLOUD_E2E=1).
"""
import base64
import json
import os
import re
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
from roaas.robots.modalai_starling_2 import field as F
from roaas.robots.modalai_starling_2 import link, logdata, mosaic, survey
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


def order(height=125, duration=60, order_id="survey-0001", nonce=NONCE, **extra):
    raw = encode_task("modalai_starling_2", "field_survey", order_id, nonce,
                      {"height_cm": height, "duration_s": duration, **extra}, issued_at_utc="2026-12-15T00:00:00Z")
    return parse_task(raw)[0]


def test_validation_is_strict():
    assert DRONE.validate(order()).ok
    assert DRONE.validate(order(100, 40)).ok and DRONE.validate(order(150, 90)).ok
    for t, word in ((order(99), "height_cm"), (order(151), "height_cm"), (order(duration=39), "duration_s"),
                    (order(duration=91), "duration_s"), (order(height="125"), "height_cm"),
                    (order(speed_percent=50), "unknown field")):
        v = DRONE.validate(t)
        assert not v.ok and word in " ".join(v.errors), v.errors
    assert not DRONE.validate(order(), {"max_height_cm": 120}).ok           # the lab's own, tighter limits
    v = DRONE.validate(order(duration=40), {"max_speed_mm_s": 200})          # no path flies 40 s at 200 mm/s
    assert not v.ok and "no path over the field" in v.errors[0]
    assert DRONE.telemetry_upper_bytes(order(150, 90)) < 80_000_000 < DRONE.max_telemetry_bytes
    assert DRONE.speed_percent(order()) <= 50 and DRONE.speed_percent(order(duration=20)) == 100   # no plan: the most


def test_the_probe_reads_the_drones_own_output():
    st = link.parse_probe(PROBE_TEXT)
    assert (st.battery_v, st.battery_percent, st.vio_state, st.vio_features) == (7.17, 55, "OKAY", 11)
    assert st.logger_running is False and st.free_kb == 62914320 and st.problems(LIMITS) == []
    caps_on = link.parse_probe(PROBE_TEXT.replace("OKAY", "FAILED").replace("55%", "32%"))
    p = " ".join(caps_on.problems(LIMITS))
    assert "battery at 32%, below 40%" in p and "VIO is FAILED: remove the lens caps" in p
    assert "voxl-px4" in " ".join(link.parse_probe("svc x active\n").problems(LIMITS))


def test_the_probe_reads_a_failing_vio():
    # voxl-inspect-qvio's own line on 2026-12-17, lens caps on: 0 features, quality -1%, FAIL
    text = PROBE_TEXT.replace(
        "vio    30.3 |    0.00    0.00    0.00|  -0.0    0.0    0.0|    11  |    5% | OKAY | \n",
        "vio    33.6 |    0.00    0.00    0.00|   0.0   -0.0    0.0|     0  |   -1% | FAIL | LOW_FEATURES \n")
    st = link.parse_probe(text)
    assert (st.vio_state, st.vio_features) == ("FAIL", 0)
    assert "VIO is FAIL: remove the lens caps" in " ".join(st.problems(LIMITS))


def test_the_logger_command():
    assert link.logger_args(150, "/data/roaas/x") == [
        "voxl-logger", "-t", "150", "-d", "/data/roaas/x", "-n", "roaas", "-c", "hires_small_color", "-k", "149",
        "-c", "tracking", "-k", "59", "-i", "imu_apps", "-v", "qvio", "-f", "vvhub_body_wrt_local"]


def test_any_approval_mode_but_never_without_the_transmitter():
    assert DRONE.unattended is True
    from roaas.agent.agent import LabAgent
    LabAgent(cloud="http://127.0.0.1:9", token="t", robot_info={}, host="127.0.0.1", approval=approval.EmailApproved(),
             signer=None, out_dir=Path("."), robot_id="modalai_starling_2")
    assert DRONE.probe("127.0.0.1").ready
    st = DRONE.probe("127.0.0.1", fake_rc=0)
    assert not st.ready and "the pilot's transmitter is not connected" in st.reason
    assert "battery" in DRONE.probe("127.0.0.1", fake_battery=30).reason


def test_the_real_drone_needs_the_drone_extra_on_the_lab_pc(monkeypatch):
    from roaas.robots.modalai_starling_2 import capture

    class Real:
        simulator = False

        def px4_state(self):
            raise AssertionError("not reached: the lab PC is checked first")

    monkeypatch.setattr(capture, "_importable", lambda m: m != "numpy")
    assert capture.px4_problems(Real(), LIMITS) == [
        "the lab PC lacks numpy: pip install -e \".[agent,drone]\" in C:\\roaas\\provider"]
    assert DRONE.probe("127.0.0.1").ready           # the fake drone needs none of them


def fly(tmp, signer, task, **conn):
    return DRONE.execute(task, host="127.0.0.1", robot_info=INFO, approval=approval.SimulatorOnly(), signer=signer,
                         out_dir=tmp, deal=Deal(settlement="manual"), **conn)


@pytest.fixture(scope="module")
def made(signer, tmp_path_factory):
    task = order(125, 60)
    ep = fly(tmp_path_factory.mktemp("episodes"), signer, task)
    doc, ciphertext = build_delivery(ep.path, telemetry_url=URL, telemetry_file=DRONE.telemetry_file)
    return task, ep, doc, ciphertext


def test_a_survey_is_signed_and_verifies(made):
    task, ep, doc, ciphertext = made
    assert ep.status == "completed"
    res = DRONE.verify_episode_dir(ep.path, task.raw)
    assert all(r.ok for r in res), [r.line() for r in res if not r.ok]
    m = json.loads((ep.path / "manifest.json").read_text())
    assert m["schema"] == "starling-survey/1" and m["recorder"]["simulator"] is True and m["summary"]["all_ok"]
    assert m["flight"]["completed"] and m["stats"]["flight"]["modes"] == ["AUTO.LOITER", "OFFBOARD", "AUTO.LAND"]
    assert m["program"]["plan"] == DRONE.plan(task).as_json() and m["program"]["plan"]["passes"] == 2
    cov = m["coverage"]
    assert (cov["nx"], cov["ny"], len(cov["counts"]), cov["unseen"]) == (40, 20, 800, 0) and cov["min"] >= 2
    pad = m["stats"]["pad"]                                    # the fake's pad; its log keeps yaw to 1 mrad
    assert (pad["x_mm"], pad["y_mm"], pad["z_mm"]) == (320, -150, 0) and abs(pad["yaw_mdeg"] - 17000) < 60
    assert m["stats"]["path"]["median_height_aloft_mm"] == pytest.approx(1250, abs=20)
    assert m["stats"]["channels"]["qvio"]["repeated_timestamps"] == 1          # kept the update, not a gap
    assert len(json.dumps(m)) < 400_000                                        # the delivery holds it twice
    names = tarfile.open(ep.path / "telemetry.tar.gz").getnames()
    assert {"capture/info.json", "capture/etc/modalai/extrinsics.conf", "survey/mavlink.jsonl", "survey/plan.json",
            "survey/flight.json"} <= set(names)
    assert not any("modem" in n for n in names)                       # network settings never travel
    fp = m["signer"]["pubkey_sha256"]
    r = verify_delivery(doc, expected_order=task.raw, fingerprint=fp, telemetry_ciphertext=ciphertext)
    assert all(x.ok for x in r), [x.line() for x in r if not x.ok]


@pytest.mark.skipif(not mosaic.available(), reason="numpy and Pillow not installed")
def test_the_field_seen_from_above(made):
    """field.png, made from the fake drone's frames, shows the fake floor where it is: the camera model one way (the
    fake's frames) and the other (the image) agree."""
    import io
    import numpy as np
    from PIL import Image
    _, ep, _, _ = made
    m = json.loads((ep.path / "manifest.json").read_text())
    assert m["field_image"]["seen_permille"] == 1000 and m["field_image"]["frames_unreadable"] == 0
    with tarfile.open(ep.path / "telemetry.tar.gz") as tar:
        img = np.asarray(Image.open(io.BytesIO(tar.extractfile("survey/field.png").read())))
    assert img.shape == (400, 800)
    gx, gy = np.meshgrid(500 + (np.arange(800) + 0.5) * 5, -1000 + (np.arange(400) + 0.5) * 5)
    truth = mosaic.lab_floor()(gx, gy).astype(int)
    assert (np.abs(img.astype(int) - truth) <= 10).mean() > 0.85


def test_the_archive_is_reproducible(made, tmp_path):
    _, ep, _, _ = made
    log = logdata.find_log(next((ep.path / "raw").iterdir()))
    logdata.pack(log, ep.path / "survey", tmp_path / "again.tar.gz")
    assert (tmp_path / "again.tar.gz").read_bytes() == (ep.path / "telemetry.tar.gz").read_bytes()


def test_a_tampered_archive_or_manifest_is_caught(made, tmp_path, signer):
    task, ep, _, _ = made
    import shutil
    from roaas.core.canonical import canonical
    for what, change, caught in (
            ("preview", lambda m: m["preview"]["x_mm"].__setitem__(5, m["preview"]["x_mm"][5] + 1), "preview-matches-data"),
            ("coverage", lambda m: m["coverage"]["counts"].__setitem__(0, 99), "coverage-matches-data"),
            ("flight", lambda m: m["flight"].__setitem__("reason", "fine"), "flight-is-signed")):
        bad = tmp_path / what
        shutil.copytree(ep.path, bad)
        m = json.loads((bad / "manifest.json").read_text())
        change(m)
        body = canonical(m)
        (bad / "manifest.json").write_bytes(body)
        (bad / "manifest.sig").write_text(base64.b64encode(signer.sign(body)).decode())
        assert {r.id for r in DRONE.verify_episode_dir(bad, task.raw) if not r.ok} == {caught}, what


def test_the_lab_signs_nothing_it_did_not_fly(signer, tmp_path):
    ep = fly(tmp_path, signer, order(), fake_vio_ok_permille=500)
    m = json.loads((ep.path / "manifest.json").read_text())
    assert m["summary"]["vio_ok_permille"] == 500 and not m["summary"]["all_ok"]
    assert [c["id"] for c in m["summary"]["checks"] if not c["ok"]] == ["vio-ok"]
    assert not all(r.ok for r in DRONE.verify_episode_dir(ep.path))
    for conn, why in (({"fake_takeover_s": 8}, "taken over"), ({"fake_vio_lost_s": 8}, "local position lost")):
        ep = fly(tmp_path, signer, order(), **conn)
        assert ep.status == "aborted" and why in ep.abort_reason and not (ep.path / "manifest.json").exists()
        assert json.loads((ep.path / "survey" / "flight.json").read_text())["landed"]
    with pytest.raises(NotReady, match="battery at 10%"):
        fly(tmp_path, signer, order(), fake_battery=10)
    with pytest.raises(NotReady, match="transmitter"):
        fly(tmp_path, signer, order(), fake_rc=0)


def test_halt_lands_a_flight():
    from roaas.robots.modalai_starling_2 import capture
    assert DRONE.halt() is True and capture.ABORT.is_set()           # nothing flying: at once
    capture.ABORT.clear()


def test_the_terms(made):
    task, _, doc, _ = made
    fp = json.loads(doc)["manifest"]["signer"]["pubkey_sha256"]
    t = ct.template(DRONE, fp, rehearsal=True)
    assert ct.floats_in(t) == []
    assert [c["id"] for c in t["checks"]] == ["format", "order-text", "manifest-signature", "order", "run", "channels",
                                              "vio-ok", "flight", "landed", "coverage", "preview-bounds",
                                              "preview-lengths", "preview-time", "hidden"]
    text = json.dumps(t)
    assert "telemetry.tar.gz" in text and "joint" not in text and "125 Hz" not in text
    scope = ct.scope_for_order(task.raw)
    rehearsal = cc.deal_checks(ct.terms_for(t, scope))
    production = cc.deal_checks(ct.terms_for(ct.template(DRONE, fp), scope))
    assert {r.id for r in cc.blocking(rehearsal, cc.evaluate(rehearsal, doc))} == set()
    assert {r.id for r in cc.blocking(production, cc.evaluate(production, doc))} == {"run"}   # a fake drone
    from roaas.cli import default_pricing
    assert default_pricing(DRONE)["field_survey"]["formula"] == "base + per_second x duration_s"
    assert list(default_pricing(DRONE)) == ["token", "deliver_within_sec", "field_survey"]   # sensor_capture: not sold


def test_the_drones_catalogue_is_generated():
    cat = json.loads((Path(__file__).resolve().parents[2] / "crow" / "devices" / "modalai_starling_2" /
                      "offers.json").read_text())
    pricing = json.loads((Path(__file__).resolve().parents[2] / "crow" / "devices" / "modalai_starling_2" /
                          "pricing.json").read_text())
    again = ct.offers_catalog(DRONE, pricing, "https://roaas-starling.roaas-cloud.workers.dev",
                              card_url="https://roaas-seller-starling.roaas-cloud.workers.dev/agent.json")
    assert cat == again, "rebuild crow/devices/modalai_starling_2/offers.json with `roaas offers build`"


def test_the_drones_production_pair():
    """roaas-starling + roaas-seller-starling (D45): the Worker's configuration, the catalogue and the terms agree, and
    the terms are production terms built by `roaas offers build`, pinned to a key that is not staging's test key."""
    root = Path(__file__).resolve().parents[2]
    dev = root / "crow" / "devices" / "modalai_starling_2"
    text = (root / "cloud" / "wrangler.starling.jsonc").read_text()
    worker = json.loads("\n".join(line for line in text.splitlines() if not line.lstrip().startswith("//")))
    assert worker["name"] == "roaas-starling" and worker["vars"]["ROBOT_ID"] == "modalai_starling_2"
    api, seller_url = "https://roaas-starling.roaas-cloud.workers.dev", worker["vars"]["SELLER_URL"]
    assert seller_url == "https://roaas-seller-starling.roaas-cloud.workers.dev"
    assert {o["how_to_order"]["card"] for o in json.loads((dev / "offers.json").read_text())["offers"]} == {
        seller_url + "/agent.json"}
    if not (dev / "seller.json").exists():
        pytest.skip("the drone's production terms wait for its signing key on the lab PC (D45)")
    tmpl = json.loads((dev / "template.json").read_text())
    fps = set(re.findall(r"[0-9a-f]{64}", json.dumps(tmpl)))
    staging = set(re.findall(r"[0-9a-f]{64}", (root / "staging" / "starling" / "crow" / "template.json").read_text()))
    assert len(fps) == 1 and not fps & staging, "the production terms pin the drone's own key, not staging's"
    assert tmpl == json.loads(ct.dumps(ct.template(DRONE, fps.pop()))), "rebuild with `roaas offers build`, no --rehearsal"
    pricing = json.loads((dev / "pricing.json").read_text())
    cfg = ct.adapter_config(DRONE, api, "PLACEHOLDER", {"deliverWithinSec": int(pricing["deliver_within_sec"])})
    assert json.loads((dev / "seller.json").read_text()) == json.loads(ct.dumps(cfg))


def variants(made, signer):
    _, _, doc, _ = made
    out = {"good": doc}
    for name, change in (
            ("vio-low", lambda m: m["summary"].__setitem__("vio_ok_permille", 899)),
            ("too-few-frames", lambda m: m["stats"]["channels"]["tracking"].__setitem__("samples", 3)),
            ("outside-the-space", lambda m: m["preview"]["h_mm"].__setitem__(3, 2500)),
            ("channel-missing", lambda m: m["stats"]["channels"].pop("imu_apps")),
            ("taken-over", lambda m: m["flight"].__setitem__("took_over", True)),
            ("still-armed", lambda m: m["stats"]["flight"].__setitem__("disarmed_at_end", False)),
            ("too-short", lambda m: m["stats"]["flight"].__setitem__("armed_ms", 9000)),
            ("a-cell-unseen", lambda m: m["coverage"]["counts"].__setitem__(417, 0)),
            ("half-the-field", lambda m: m["coverage"].__setitem__("counts", m["coverage"]["counts"][:400]))):
        d = json.loads(doc)
        change(d["manifest"])
        out[name] = _resign(d, signer)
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
            "outside-the-space": {"preview-bounds"}, "channel-missing": {"channels"}, "taken-over": {"flight"},
            "still-armed": {"landed"}, "too-short": {"landed"}, "a-cell-unseen": {"coverage"},
            "half-the-field": {"coverage"}}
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
           "field_survey": {"formula": "base + per_second x duration_s", "base": "100000000", "per_second": "2000000"}}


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
                 fetch_terms=fetch, robot_id="modalai_starling_2")
    threading.Thread(target=a.run, daemon=True).start()
    try:
        t0 = time.time()
        while time.time() - t0 < 30 and not json.loads(call(drone_cloud, "GET", "/api/status", key=None)[1]).get("accepting"):
            time.sleep(0.5)
        st = json.loads(call(drone_cloud, "GET", "/api/status", key=None)[1])
        assert st["robot"] == "modalai_starling_2" and st["accepting"], st
        offers = json.loads(call(drone_cloud, "GET", "/api/offers", key=None)[1])
        assert [o["id"] for o in offers["offers"]] == ["modalai_starling_2/field_survey"]

        raw = encode_task("modalai_starling_2", "field_survey", "drone-e2e-001", "fedcba9876543210fedcba9876543210",
                          {"height_cm": 125, "duration_s": 60}, issued_at_utc="2026-12-15T00:00:00Z")
        scope = ct.scope_for_order(raw)
        code, body = call(drone_cloud, "POST", "/api/crow/quote", {"buyer": "0x" + "b" * 40, "scope": scope})
        assert code == 200, body
        q = json.loads(body)
        assert q["price"]["amount"] == "220000000"                    # 100 + 2 x 60 tUSDC
        bad = ct.scope_for_order(encode_task("modalai_starling_2", "field_survey", "drone-e2e-002", "ab" * 16,
                                             {"height_cm": 125, "duration_s": 120}))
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
