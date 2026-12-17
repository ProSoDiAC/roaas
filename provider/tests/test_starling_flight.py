"""field_survey (D44): the field's geometry, the camera model, the plan, the coverage, the pad's frame, the drone's
calibration files, and the flight's logic (against the fake PX4 here, in virtual time).

The flight against PX4's own simulator runs only when ROAAS_PX4_SITL names its MAVLink address (for example
udpin:127.0.0.1:14540, with scripts/devices/modalai_starling_2/sitl.sh running): never against a real drone.
"""
import math
import os
import threading

import pytest

from roaas.robots.modalai_starling_2 import field as F
from roaas.robots.modalai_starling_2 import flight as FL

CAM = F.starling2_tracking()
FIELD = F.Field((500, 4500), (-1000, 1000))


def test_camera_axes_from_the_drones_extrinsics():
    # [0, 40, 90], intrinsic X-Y-Z: image right = the body's right, optical axis forward and 50 deg down
    r = CAM.r_body_cam
    right = (r[0][0], r[1][0], r[2][0])
    axis = (r[0][2], r[1][2], r[2][2])
    assert right == pytest.approx((0.0, 1.0, 0.0), abs=1e-9)
    assert math.degrees(math.atan2(axis[2], axis[0])) == pytest.approx(50.0, abs=1e-6)
    assert axis[1] == pytest.approx(0.0, abs=1e-9)


def test_projection_centre_and_edges():
    assert CAM.project((0.0, 0.0, 1000.0)) == pytest.approx((CAM.cx, CAM.cy))
    assert CAM.project((0.0, 0.0, -1000.0)) is None          # behind the camera
    assert CAM.project((1000.0, 0.0, 10.0)) is None          # beyond the calibrated angle


def test_what_a_level_drone_sees():
    hover = F.Pose(0, 0.0, 0.0, -1250.0)
    assert not F.sees(CAM, hover, (0.0, 0.0, 0.0), 9999)      # straight below: just outside the image
    assert F.sees(CAM, hover, (1000.0, 0.0, 0.0), 9999)        # ahead
    assert not F.sees(CAM, hover, (-1000.0, 0.0, 0.0), 9999)   # behind
    assert not F.sees(CAM, hover, (4000.0, 0.0, 0.0), 2500)    # too far for the resolution asked
    turned = F.Pose(0, 0.0, 0.0, -1250.0, yaw=math.pi)
    assert F.sees(CAM, turned, (-1000.0, 0.0, 0.0), 9999)      # facing back, it sees behind


def test_field_cells():
    assert (FIELD.nx, FIELD.ny, FIELD.cells) == (40, 20, 800)
    c = FIELD.centres()
    assert c[0] == (550.0, -950.0) and c[39] == (4450.0, -950.0) and c[40] == (550.0, -850.0)


def test_plan_is_deterministic_and_covers_every_cell():
    a, b = F.plan_for(FIELD, 1250, 60, CAM), F._plan_for.__wrapped__(FIELD, 1250, 60, CAM, 500, 150, 2.0, 2500.0, 2, 4)
    assert a == b
    assert a.predicted_min_views >= 2
    assert a.waypoints[0].what == "take-off" and a.waypoints[-1].what == "above the pad"
    poses = F.sample_poses(a.waypoints, a.speed_mm_s, 2.0)
    assert min(F.coverage(CAM, FIELD, poses, 2500)) >= 2


@pytest.mark.parametrize("height", [1000, 1250, 1500])
def test_every_order_has_a_plan_that_fills_its_time(height):
    """Every published order (40 to 90 s, every 10 s here) flies about the bought time, within the speed bounds, and
    a longer flight never has fewer passes."""
    passes = 0
    for d in range(40, 91, 10):
        p = F.plan_for(FIELD, height, d, CAM)
        assert 150 <= p.speed_mm_s <= 500
        assert d <= p.predicted_flight_s <= d + 2
        assert p.passes >= passes
        passes = p.passes
    with pytest.raises(F.PlanError, match="no path fits"):
        F.plan_for(FIELD, height, 20, CAM)
    with pytest.raises(F.PlanError, match="too long"):
        F.plan_for(FIELD, height, 400, CAM)


def test_the_pad_frame():
    pad = F.PadFrame(320.0, -150.0, -5.0, math.radians(90))
    assert pad.to_pad(320.0, 850.0, -1005.0) == pytest.approx((1000.0, 0.0, -1000.0))   # 1 m ahead, 1 m up
    assert pad.to_local(*pad.to_pad(1.0, 2.0, 3.0)) == pytest.approx((1.0, 2.0, 3.0))
    q = pad.pose(F.Pose(0, 320.0, 850.0, -1005.0, yaw=math.radians(100)))
    assert math.degrees(q.yaw) == pytest.approx(10.0)
    m = F.PadFrame.mean_of([F.Pose(0, 0, 0, 0, yaw=math.radians(179)), F.Pose(0, 2, 0, 0, yaw=math.radians(-179))])
    assert (m.x, abs(math.degrees(m.yaw))) == pytest.approx((1.0, 180.0))          # the yaw's mean on the circle


def test_the_drones_own_calibration_files(tmp_path):
    from roaas.robots.modalai_starling_2 import fake
    (tmp_path / "etc/modalai").mkdir(parents=True)
    (tmp_path / "data/modalai").mkdir(parents=True)
    (tmp_path / "etc/modalai/extrinsics.conf").write_text(fake.EXTRINSICS)
    (tmp_path / "data/modalai/opencv_tracking_intrinsics.yml").write_text(fake.INTRINSICS)
    cam, ground, src = F.camera_from_files(tmp_path)
    assert cam == CAM and ground == pytest.approx(30.9) and src == "intrinsics from the drone, extrinsics from the drone"
    # the drone's own file names two children in one entry: the first counts, as in VOXL's reader
    doubled = fake.EXTRINSICS.replace('"child":  "tracking",', '"child":  "tracking",\n"child": "tracking_down",')
    assert F.parse_extrinsics(doubled)[("imu_apps", "tracking")]["RPY"] == [0, 40, 90]
    cam2, _, src2 = F.camera_from_files(tmp_path / "nothing")
    assert cam2 == CAM and src2 == "the defaults of 2026-12-15"


def test_coverage_ignores_frames_on_the_ground():
    ground = [F.Pose(0, 1000.0, 0.0, -50.0)]
    assert set(F.coverage(CAM, FIELD, ground, 9999)) == {0}


def test_modes():
    assert FL.mode_of((6 << 16)) == FL.OFFBOARD
    assert FL.mode_of((4 << 16) | (6 << 24)) == FL.LAND
    assert FL.mode_name(FL.HOLD) == "AUTO.LOITER"


def _ok_state(now=100.0, **kw):
    s = FL.State(heartbeat_s=now, armed=False, landed_state=FL.LANDED_ON_GROUND, position_s=now, x=10.0, y=-20.0,
                 z=5.0, battery_percent=80, rc_present=True, rc_ok=True, prearm_ok=True)
    for k, v in kw.items():
        setattr(s, k, v)
    return s


def test_ready_needs_the_pilot():
    lim = FL.Limits(space_mm=[[0, 5000], [-1500, 1500], [0, 2000]])
    assert FL.ready(_ok_state(), lim, 100.0) == []
    assert "the pilot's transmitter is not connected" in FL.ready(_ok_state(rc_ok=False), lim, 100.0)
    assert any("battery" in w for w in FL.ready(_ok_state(battery_percent=39), lim, 100.0))
    assert "not on the ground" in FL.ready(_ok_state(landed_state=2), lim, 100.0)
    assert "PX4 sends no landed state" in FL.ready(_ok_state(landed_state=0), lim, 100.0)
    assert "no local position (VIO)" in FL.ready(_ok_state(), lim, 101.0)
    assert "armed" in FL.ready(_ok_state(armed=True), lim, 100.0)
    # the simulator has no transmitter: only there may the lab not require it
    sim = FL.Limits(space_mm=lim.space_mm, require_rc=False)
    assert FL.ready(_ok_state(rc_ok=False), sim, 100.0) == []


# --- the probe's MAVLink half against a PX4 that answers on this computer -----------------------------------------

def _free_udp_port() -> int:
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _px4_without_position(port: int, stop: threading.Event, heartbeat=(2, 12)) -> None:
    """A PX4 whose VIO fails: heartbeat, SYS_STATUS (transmitter linked, battery 34 %) and the landed state, but no
    LOCAL_POSITION_NED, sent every 0.1 s to a link listening on `port`. A plain socket on a port of its own: on Windows
    pymavlink's udpout listens on the port it sends to, so a fake and a link on one loopback port would hear
    themselves. `heartbeat`: (type, autopilot) of its heartbeat; (18, 8) is an onboard controller, not PX4."""
    import socket
    from pymavlink import mavutil
    mav = mavutil.mavlink.MAVLink(None, srcSystem=1, srcComponent=1)
    rc = FL.SENSOR_RC | FL.PREARM_OK
    msgs = [mav.heartbeat_encode(*heartbeat, 0, 0, 3), mav.sys_status_encode(rc, rc, rc, 0, 6690, 56, 34, 0, 0, 0, 0, 0, 0),
            mav.extended_sys_state_encode(0, FL.LANDED_ON_GROUND)]
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as out:
        out.bind(("127.0.0.1", 0))
        while not stop.is_set():
            for m in msgs:
                out.sendto(m.pack(mav), ("127.0.0.1", port))
            stop.wait(0.1)


def _listen_to(heartbeat=(2, 12), timeout_s=1.0):
    port, stop = _free_udp_port(), threading.Event()
    px4 = threading.Thread(target=_px4_without_position, args=(port, stop, heartbeat), daemon=True)
    px4.start()
    try:
        return FL.listen(f"udpin:127.0.0.1:{port}", timeout_s=timeout_s)
    finally:
        stop.set()
        px4.join(2)


def test_the_probe_names_what_px4_does_not_send():
    pytest.importorskip("pymavlink")
    s = _listen_to()
    lim = FL.Limits(space_mm=[[0, 5000], [-1500, 1500], [0, 2000]])
    why = FL.ready(s, lim, s.heartbeat_s)
    # MAVLink works: the probe names the missing position, and still reads the transmitter and the battery
    assert "no local position (VIO)" in why and "battery 34 % < 40 %" in why, why
    assert "the pilot's transmitter is not connected" not in why and "no heartbeat from PX4" not in why, why


def test_the_probe_without_a_drone():
    pytest.importorskip("pymavlink")
    # nobody on the port; on Windows the link hears its own heartbeat there, which is not PX4's
    with pytest.raises(FL.Fault, match="no heartbeat from PX4"):
        FL.listen(f"udpout:127.0.0.1:{_free_udp_port()}", timeout_s=0.5)


def test_a_heartbeat_that_is_not_px4s_is_no_drone():
    pytest.importorskip("pymavlink")
    # an onboard controller (voxl-vision-hub, another lab PC) answers, PX4 does not
    with pytest.raises(FL.Fault, match="no heartbeat from PX4"):
        _listen_to(heartbeat=(18, 8), timeout_s=0.5)


def test_the_link_waits_through_a_windows_udp_reset():
    pytest.importorskip("pymavlink")
    from pymavlink import mavutil
    mav = mavutil.mavlink.MAVLink(None, srcSystem=1, srcComponent=1)
    hb = mav.heartbeat_encode(2, 12, 0, 0, 3)
    hb.pack(mav)                                       # gives it its header: system 1, component 1
    link = FL.Link(f"udpin:127.0.0.1:{_free_udp_port()}", say=lambda *_: None)
    calls = []

    def recv_match(**kw):
        calls.append(kw)
        if len(calls) == 1:
            raise ConnectionResetError(10054, "WSAECONNRESET")   # Windows, after an ICMP "port unreachable"
        return hb

    link.m.recv_match = recv_match
    try:
        link.open(1.0, set_rates=False, wait_state=False)
    finally:
        link.close()
    assert len(calls) >= 2 and calls[1]["type"] == "HEARTBEAT"


# --- the flight against the fake PX4 (virtual time: instant, the same every time) --------------------------------

def _fake_flight(**kw):
    from roaas.robots.modalai_starling_2.fake import FakePX4
    px4 = FakePX4(say=lambda *_: None, **kw)
    plan = F.plan_for(FIELD, 1250, 60, CAM)
    lim = FL.Limits(space_mm=[[-500, 5000], [-1500, 1500], [-300, 2000]])
    abort = threading.Event()
    out = FL.Flight(px4, plan.waypoints, lim, speed_mm_s=plan.speed_mm_s, max_flight_s=plan.predicted_flight_s * 1.5 + 20,
                    abort=abort, say=lambda *_: None).run()
    return px4, out


def test_the_flight_flies_the_plan_from_the_pad():
    px4, out = _fake_flight(pad=(320.0, -150.0, 90.0))
    assert out.completed and out.landed and out.disarmed and not out.took_over, out
    assert [e[1] for e in out.events][-2:] == ["on the ground", "disarmed"]
    pad = F.PadFrame(320.0, -150.0, 0.0, math.radians(90))
    far = max((pad.to_pad(x, y, z)[0] for _, x, y, z, *_ in px4.samples))
    assert 4400 <= far <= 4600                         # the field's far end, ahead of the pad turned 90 degrees
    assert max(-z for _, x, y, z, *_ in px4.samples) == pytest.approx(1250, abs=30)


@pytest.mark.parametrize("kw,why", [({"takeover_s": 10}, "taken over"), ({"vio_lost_s": 10}, "local position lost"),
                                    ({"wind_mm": 450}, "not reached"), ({"rc": False}, "not ready")])
def test_every_fault_ends_on_the_ground(kw, why):
    px4, out = _fake_flight(**kw)
    assert why in out.reason and not out.completed
    assert not px4.armed and px4.landed == FL.LANDED_ON_GROUND           # nothing left in the air
    assert out.took_over == ("takeover_s" in kw)


def test_ctrl_c_holds_then_lands():
    from roaas.robots.modalai_starling_2.fake import FakePX4
    px4 = FakePX4(say=lambda *_: None)
    plan = F.plan_for(FIELD, 1250, 60, CAM)
    abort = threading.Event()
    fl = FL.Flight(px4, plan.waypoints, FL.Limits(space_mm=[[-500, 5000], [-1500, 1500], [-300, 2000]]),
                   speed_mm_s=plan.speed_mm_s, max_flight_s=200, abort=abort, say=lambda *_: None)
    real_sleep = px4.sleep

    def sleep(s):                                       # "Ctrl+C" 15 virtual seconds after arming
        real_sleep(s)
        if px4.armed_at is not None and px4.t - px4.armed_at > 15:
            abort.set()
    px4.sleep = sleep
    out = fl.run()
    assert "Ctrl+C" in out.reason and out.landed and out.disarmed
    assert "fault: stopped by the operator (Ctrl+C): hold, then land" in [e[1] for e in out.events]


SITL = os.environ.get("ROAAS_PX4_SITL")


@pytest.mark.skipif(not SITL, reason="PX4's simulator not running (set ROAAS_PX4_SITL)")
@pytest.mark.parametrize("case", ["flown", "ctrl-c"])
def test_flight_in_px4_simulator(case, tmp_path):
    assert SITL.startswith("udpin:127.0.0.1:"), "the flight test talks only to a simulator on this computer"
    rec = open(tmp_path / "mavlink.jsonl", "w")
    link = FL.Link(SITL, record_to=rec, say=lambda *_: None)
    try:
        link.open()
        pl = F.plan_for(FIELD, 1250, 40, CAM)               # the flight takes the pad's frame where the drone stands
        lim = FL.Limits(space_mm=[[-1000, 5500], [-2000, 2000], [-300, 2000]], require_rc=False,
                        reach_mm=700)                     # SIH's GPS wanders ±0.5 m; VIO does not
        abort = threading.Event()
        if case == "ctrl-c":
            threading.Timer(12, abort.set).start()
        out = FL.Flight(link, pl.waypoints, lim, speed_mm_s=pl.speed_mm_s, max_flight_s=pl.predicted_flight_s * 1.5 + 30,
                        abort=abort, say=lambda *_: None).run()
    finally:
        link.close()
        rec.close()
    assert out.landed and out.disarmed and not out.took_over
    if case == "flown":
        assert out.completed and out.reason == "flown"
    else:
        assert not out.completed and "Ctrl+C" in out.reason
