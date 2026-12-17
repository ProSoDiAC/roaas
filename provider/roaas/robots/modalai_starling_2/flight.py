"""The flight of `field_survey` (D44), over MAVLink from the lab PC to PX4 (`voxl-mavlink-server` on the drone, PX4's
simulator on a test computer).

What it does, and nothing else: it reads PX4's state; it streams position setpoints in OFFBOARD; it arms, flies the
plan's waypoints, and lands (AUTO.LAND), then waits for PX4's own disarm. It never changes a parameter, never sends a
motor or actuator test, and never fights the pilot: if the flight mode leaves OFFBOARD without the lab asking (the
pilot's transmitter, or a PX4 failsafe), the lab stops commanding and only records until the drone is on the ground
and disarmed.

Every fault ends the same way: hold, then land. The faults watched: the operator's Ctrl+C, the position lost or stale
(VIO), the battery under its floor, the pilot's transmitter lost (when the lab requires it), outside the flight space,
a waypoint not reached in time, the flight longer than planned.

Frames. The plan is in the pad's frame (field.PadFrame): x ahead of the drone as it was set down, y to its right, z
down, origin at the body on its pad. The flight takes the pad's frame from PX4's own position and heading just before
arming, and flies the plan there; the flight space is checked in the same frame.

The telemetry the lab records here (`mavlink.jsonl`, one JSON object per line, in order of arrival): HEARTBEAT,
SYS_STATUS, EXTENDED_SYS_STATE, LOCAL_POSITION_NED, ATTITUDE, BATTERY_STATUS, STATUSTEXT as {"msg": ...}, and the
lab's own commands as {"sent": ...}, with the lab PC's clock in `t_lab_ms`.

The lab PC is an onboard controller to PX4 (system 1, component 191) and says so with a heartbeat every second: that
is also what lets `voxl-mavlink-server` (UDP 14550 on the drone) know where to send PX4's messages.
"""
from __future__ import annotations

import json
import math
import threading
import time
from dataclasses import dataclass, field as dc_field
from typing import Callable, Optional, Sequence

from .field import PadFrame

# PX4's custom modes (px4_custom_mode.h): main mode in bits 16-23, sub mode in bits 24-31.
MAIN_AUTO, MAIN_OFFBOARD = 4, 6
SUB_AUTO_LOITER, SUB_AUTO_LAND = 3, 6
OFFBOARD = (MAIN_OFFBOARD, 0)
HOLD = (MAIN_AUTO, SUB_AUTO_LOITER)
LAND = (MAIN_AUTO, SUB_AUTO_LAND)

LANDED_ON_GROUND = 1
ARMED_FLAG = 128                                  # MAV_MODE_FLAG_SAFETY_ARMED
SENSOR_RC = 0x10000                               # MAV_SYS_STATUS_SENSOR_RC_RECEIVER
PREARM_OK = 0x10000000                            # MAV_SYS_STATUS_PREARM_CHECK
POSITION_ONLY_AND_YAW = 8 | 16 | 32 | 64 | 128 | 256 | 2048   # SET_POSITION_TARGET_LOCAL_NED type_mask
MAV_TYPE_ONBOARD_CONTROLLER, MAV_AUTOPILOT_INVALID = 18, 8

RECORDED = ("HEARTBEAT", "SYS_STATUS", "EXTENDED_SYS_STATE", "LOCAL_POSITION_NED", "ATTITUDE", "BATTERY_STATUS",
            "STATUSTEXT")
RATES_HZ = {"LOCAL_POSITION_NED": 30, "ATTITUDE": 30, "EXTENDED_SYS_STATE": 5, "SYS_STATUS": 2, "BATTERY_STATUS": 1}


def from_px4(msg) -> bool:
    """A message from PX4 itself (component 1, or 0 from an older link), and for a heartbeat, from the autopilot: not
    from a ground station, an onboard controller such as the lab PC or voxl-vision-hub, or our own heartbeat coming
    back (on Windows, pymavlink's udpout listens on the port it sends to)."""
    if msg.get_srcComponent() not in (1, 0):
        return False
    return not (msg.get_type() == "HEARTBEAT" and (msg.type in (6, 18) or msg.autopilot == MAV_AUTOPILOT_INVALID))


def mode_of(custom_mode: int) -> tuple[int, int]:
    return (custom_mode >> 16) & 0xFF, (custom_mode >> 24) & 0xFF


def mode_name(m: tuple[int, int]) -> str:
    names = {(1, 0): "MANUAL", (2, 0): "ALTCTL", (3, 0): "POSCTL", (5, 0): "ACRO", (6, 0): "OFFBOARD",
             (7, 0): "STABILIZED", (4, 1): "AUTO.READY", (4, 2): "AUTO.TAKEOFF", (4, 3): "AUTO.LOITER",
             (4, 4): "AUTO.MISSION", (4, 5): "AUTO.RTL", (4, 6): "AUTO.LAND", (4, 9): "AUTO.PRECLAND"}
    return names.get(m, f"{m[0]}.{m[1]}")


@dataclass
class State:
    """The latest of PX4's state, as the reader thread sees it."""
    heartbeat_s: float = 0.0
    armed: bool = False
    mode: tuple[int, int] = (0, 0)
    system_status: int = 0
    landed_state: int = 0
    position_s: float = 0.0
    x: float = math.nan            # mm, NED
    y: float = math.nan
    z: float = math.nan
    vx: float = 0.0                # mm/s
    vy: float = 0.0
    vz: float = 0.0
    roll: float = 0.0
    pitch: float = 0.0
    yaw: float = 0.0
    battery_percent: int = -1
    voltage_mv: int = 0
    rc_present: bool = False
    rc_ok: bool = False
    prearm_ok: bool = False
    texts: list = dc_field(default_factory=list)


class Fault(Exception):
    """A reason to stop: the flight holds, then lands."""


class Link:
    """One MAVLink connection to PX4, with a reader thread and, while flying, a setpoint thread."""

    def __init__(self, url: str, *, record_to=None, clock: Callable[[], float] = time.monotonic, say=print):
        from pymavlink import mavutil      # imported here: only the drone's lab PC needs pymavlink
        self.mavutil = mavutil
        self.m = mavutil.mavlink_connection(url, source_system=1, source_component=191, autoreconnect=True)
        self.clock, self.say = clock, say
        self.sleep = time.sleep
        self.state = State()
        self.lock = threading.Lock()
        self.record = record_to
        self.stop = threading.Event()
        self.target: Optional[tuple[float, float, float, float]] = None     # x, y, z (mm), yaw (rad)
        self.streaming = threading.Event()
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.writer = threading.Thread(target=self._write, daemon=True)

    # -- connection --------------------------------------------------------------------------------------------

    def open(self, timeout_s: float = 10.0, set_rates: bool = True, wait_state: bool = True) -> None:
        """Connects and waits for the drone's heartbeat, then for PX4's position and landed state. `set_rates`: ask
        PX4 for the recorded messages at RATES_HZ (a flight); without it, only listen (the probe). `wait_state`
        False: return after the heartbeat, and let the caller name what PX4 does not send (the probe)."""
        self.writer.start()                                    # our heartbeat first: udpout needs us to speak first
        end = time.monotonic() + timeout_s
        while True:                                            # PX4's heartbeat, not any heartbeat
            left = end - time.monotonic()
            if left <= 0:
                raise Fault(f"no heartbeat from PX4 in {timeout_s:g} s")
            try:
                hb = self.m.recv_match(type="HEARTBEAT", blocking=True, timeout=left)
            except OSError:                                    # Windows: a "port unreachable" comes back as an error
                time.sleep(0.05)                               # on the next read (WSAECONNRESET); keep waiting
                continue
            if hb is None:
                raise Fault(f"no heartbeat from PX4 in {timeout_s:g} s")
            if from_px4(hb):
                break
        self.reader.start()
        if set_rates:
            for name, hz in RATES_HZ.items():
                msg_id = getattr(self.mavutil.mavlink, f"MAVLINK_MSG_ID_{name}")
                self.command(511, msg_id, int(1e6 / hz))       # MAV_CMD_SET_MESSAGE_INTERVAL
        if not wait_state:
            return
        end = self.clock() + timeout_s
        while self.clock() < end:
            with self.lock:
                if self.state.position_s and self.state.landed_state and self.state.heartbeat_s:
                    return
            self.sleep(0.05)
        raise Fault("PX4 sends no local position or landed state")

    def close(self) -> None:
        self.stop.set()
        self.streaming.clear()
        try:
            self.m.close()
        except Exception:
            pass

    def command(self, cmd: int, *params: float) -> None:
        p = list(params) + [0.0] * (7 - len(params))
        self.m.mav.command_long_send(self.m.target_system or 1, self.m.target_component or 1, cmd, 0, *p)
        self._log_sent({"sent": "COMMAND_LONG", "command": cmd, "params": p})

    def _log_sent(self, d: dict) -> None:
        if self.record is not None:
            with self.lock:
                self.record.write(json.dumps({"t_lab_ms": int(self.clock() * 1000), **d}, sort_keys=True,
                                             separators=(",", ":")) + "\n")

    def set_mode(self, m: tuple[int, int]) -> None:
        self.command(176, 1, m[0], m[1])                       # MAV_CMD_DO_SET_MODE, custom mode enabled

    def arm(self) -> None:
        self.command(400, 1)                                   # MAV_CMD_COMPONENT_ARM_DISARM

    def disarm(self) -> None:
        """Only on the ground (the caller checks): PX4 refuses an in-air disarm without the force code anyway."""
        self.command(400, 0)

    def snapshot(self) -> State:
        with self.lock:
            s = State(**{k: getattr(self.state, k) for k in State.__dataclass_fields__ if k != "texts"})
            s.texts = list(self.state.texts)
            return s

    # -- threads -----------------------------------------------------------------------------------------------

    def _read(self) -> None:
        while not self.stop.is_set():
            try:
                msg = self.m.recv_match(blocking=True, timeout=0.2)
            except Exception:
                continue
            if msg is None:
                continue
            name = msg.get_type()
            if name not in RECORDED or not from_px4(msg):
                continue
            now = self.clock()
            with self.lock:
                s = self.state
                if name == "HEARTBEAT":
                    s.heartbeat_s = now
                    s.armed = bool(msg.base_mode & ARMED_FLAG)
                    s.mode = mode_of(msg.custom_mode)
                    s.system_status = msg.system_status
                elif name == "EXTENDED_SYS_STATE":
                    s.landed_state = msg.landed_state
                elif name == "LOCAL_POSITION_NED":
                    s.position_s = now
                    s.x, s.y, s.z = msg.x * 1000, msg.y * 1000, msg.z * 1000
                    s.vx, s.vy, s.vz = msg.vx * 1000, msg.vy * 1000, msg.vz * 1000
                elif name == "ATTITUDE":
                    s.roll, s.pitch, s.yaw = msg.roll, msg.pitch, msg.yaw
                elif name == "SYS_STATUS":
                    s.rc_present = bool(msg.onboard_control_sensors_present & SENSOR_RC)
                    s.rc_ok = bool(msg.onboard_control_sensors_health & SENSOR_RC) and s.rc_present
                    s.prearm_ok = bool(msg.onboard_control_sensors_health & PREARM_OK)
                    s.battery_percent = msg.battery_remaining
                    s.voltage_mv = msg.voltage_battery
                elif name == "STATUSTEXT":
                    s.texts.append((now, msg.severity, msg.text))
                if self.record is not None:
                    d = msg.to_dict()
                    d.pop("mavpackettype", None)
                    self.record.write(json.dumps({"t_lab_ms": int(now * 1000), "msg": name, **d}, sort_keys=True,
                                                 separators=(",", ":"), default=str) + "\n")

    def _write(self) -> None:
        last_hb = 0.0
        while not self.stop.is_set():
            if time.monotonic() - last_hb >= 1.0:
                last_hb = time.monotonic()
                self.m.mav.heartbeat_send(MAV_TYPE_ONBOARD_CONTROLLER, MAV_AUTOPILOT_INVALID, 0, 0, 0)
            if self.streaming.is_set() and self.target is not None:
                x, y, z, yaw = self.target
                self.m.mav.set_position_target_local_ned_send(
                    0, self.m.target_system or 1, self.m.target_component or 1, 1, POSITION_ONLY_AND_YAW,
                    x / 1000, y / 1000, z / 1000, 0, 0, 0, 0, 0, 0, yaw, 0)
            time.sleep(0.05)                                 # 20 Hz: PX4 wants more than 2 Hz in OFFBOARD


@dataclass
class Limits:
    space_mm: Sequence[Sequence[int]]              # [[x0, x1], [y0, y1], [h_min, h_max]], the pad's frame, height up
    min_battery_percent: int = 40                  # to take off
    land_battery_percent: int = 25                 # in flight: below it, land
    require_rc: bool = True                        # the pilot's transmitter (D44); False only for the simulator
    position_timeout_s: float = 0.5
    reach_mm: float = 200.0
    climb_mm_s: float = 400.0
    yaw_deg_s: float = 45.0


@dataclass
class Outcome:
    completed: bool = False
    reason: str = ""
    took_over: bool = False                        # the mode left OFFBOARD without the lab asking
    failsafe: bool = False
    landed: bool = False
    disarmed: bool = False
    armed_s: float = 0.0
    events: list = dc_field(default_factory=list)  # (t_ms from arming, what)

    def as_json(self) -> dict:
        return {"completed": self.completed, "reason": self.reason, "took_over": self.took_over,
                "failsafe": self.failsafe, "landed": self.landed, "disarmed": self.disarmed,
                "events": [{"t_ms": t, "what": w} for t, w in self.events]}


def ready(s: State, lim: Limits, now: float) -> list[str]:
    """Why the drone may not take off now (empty: it may)."""
    out = []
    if now - s.heartbeat_s > 2:
        out.append("no heartbeat from PX4")
    if s.armed:
        out.append("armed")
    if s.landed_state == 0:
        out.append("PX4 sends no landed state")
    elif s.landed_state != LANDED_ON_GROUND:
        out.append("not on the ground")
    if now - s.position_s > lim.position_timeout_s or math.isnan(s.x):
        out.append("no local position (VIO)")
    if 0 <= s.battery_percent < lim.min_battery_percent:
        out.append(f"battery {s.battery_percent} % < {lim.min_battery_percent} %")
    if lim.require_rc and not s.rc_ok:
        out.append("the pilot's transmitter is not connected")
    if not s.prearm_ok:
        out.append("PX4's pre-arm checks fail" + (f": {s.texts[-1][2]}" if s.texts else ""))
    return out


class Flight:
    """Flies a plan's waypoints. `abort` is set by Ctrl+C (the adapter's halt)."""

    def __init__(self, link: Link, waypoints, lim: Limits, *, speed_mm_s: float, max_flight_s: float,
                 abort: threading.Event, say=print):
        self.l, self.wps, self.lim, self.speed = link, list(waypoints), lim, float(speed_mm_s)
        self.max_flight_s, self.abort, self.say = max_flight_s, abort, say
        self.out = Outcome()
        self.commanded: tuple[int, int] = (0, 0)
        self._mode_set_s = 0.0
        self.pad: Optional[PadFrame] = None        # PX4's position and heading on the pad, just before arming

    def event(self, what: str) -> None:
        t = int(1000 * (self.l.clock() - self.out.armed_s)) if self.out.armed_s else 0
        self.out.events.append((t, what))
        self.say(f"[flight] {what}")

    # -- the watch -------------------------------------------------------------------------------------------

    def check(self) -> State:
        s, now = self.l.snapshot(), self.l.clock()
        if any("failsafe" in t[2].lower() for t in s.texts):
            self.out.failsafe = True
        if self.commanded == OFFBOARD and s.mode != OFFBOARD and now - self._mode_set_s > 1.0:
            self.out.took_over = True
            raise _TakenOver(f"the flight mode became {mode_name(s.mode)}")
        if self.abort.is_set():
            raise Fault("stopped by the operator (Ctrl+C)")
        if now - s.position_s > self.lim.position_timeout_s:
            raise Fault("local position lost (VIO)")
        if 0 <= s.battery_percent < self.lim.land_battery_percent:
            raise Fault(f"battery at {s.battery_percent} %")
        if self.lim.require_rc and not s.rc_ok:
            raise Fault("the pilot's transmitter was lost")
        (x0, x1), (y0, y1), (h0, h1) = self.lim.space_mm
        x, y, z = self.pad.to_pad(s.x, s.y, s.z) if self.pad else (s.x, s.y, s.z)
        if not (x0 <= x <= x1 and y0 <= y <= y1 and -z <= h1):
            raise Fault(f"outside the flight space at ({x / 1000:.2f}, {y / 1000:.2f}, {-z / 1000:.2f}) m")
        if self.out.armed_s and now - self.out.armed_s > self.max_flight_s:
            raise Fault(f"the flight passed {self.max_flight_s:.0f} s")
        return s

    def mode(self, m: tuple[int, int]) -> None:
        self.commanded, self._mode_set_s = m, self.l.clock()
        self.l.set_mode(m)

    # -- moving ------------------------------------------------------------------------------------------------

    def go(self, x: float, y: float, z: float, yaw: float, speed: float, what: str) -> None:
        """Moves the setpoint from where it is to (x, y, z) at `speed`, facing `yaw` (turning first, in place), then
        waits until the drone is within reach."""
        cx, cy, cz, cyaw = self.l.target
        dyaw = (yaw - cyaw + math.pi) % (2 * math.pi) - math.pi
        if abs(dyaw) > math.radians(1):
            steps = max(1, int(abs(math.degrees(dyaw)) / self.lim.yaw_deg_s / 0.05))
            for i in range(1, steps + 1):
                self.l.target = (cx, cy, cz, cyaw + dyaw * i / steps)
                self.check()
                self.l.sleep(0.05)
        dist = math.dist((cx, cy, cz), (x, y, z))
        steps = max(1, int(dist / speed / 0.05))
        for i in range(1, steps + 1):
            f = i / steps
            self.l.target = (cx + f * (x - cx), cy + f * (y - cy), cz + f * (z - cz), yaw)
            self.check()
            self.l.sleep(0.05)
        end = self.l.clock() + 10
        while True:
            s = self.check()
            if math.dist((s.x, s.y, s.z), (x, y, z)) <= self.lim.reach_mm:
                break
            if self.l.clock() > end:
                raise Fault(f"{what}: not reached in 10 s")
            self.l.sleep(0.05)
        self.event(f"reached {what}")

    def land_and_wait(self, timeout_s: float = 60.0) -> None:
        self.mode(LAND)
        self.l.streaming.clear()
        end = self.l.clock() + timeout_s
        landed_at = None
        while self.l.clock() < end:
            s = self.l.snapshot()
            if s.landed_state == LANDED_ON_GROUND and landed_at is None:
                landed_at = self.l.clock()
                self.out.landed = True
                self.event("on the ground")
            if landed_at is not None and not s.armed:
                self.out.disarmed = True
                self.event("disarmed")
                return
            if landed_at is not None and self.l.clock() - landed_at > 10:
                self.l.disarm()                                # on the ground: PX4 had not disarmed by itself
            self.l.sleep(0.1)
        raise Fault(f"not landed and disarmed {timeout_s:.0f} s after the landing command")

    def wait_for_pilot(self, timeout_s: float = 600.0) -> None:
        """The pilot (or PX4) has the drone: record until it is on the ground and disarmed."""
        self.l.streaming.clear()
        end = self.l.clock() + timeout_s
        while self.l.clock() < end:
            s = self.l.snapshot()
            if s.landed_state == LANDED_ON_GROUND and not s.armed:
                self.out.landed = self.out.disarmed = True
                self.event("on the ground and disarmed (pilot or PX4)")
                return
            self.l.sleep(0.2)

    # -- the whole flight --------------------------------------------------------------------------------------

    def run(self) -> Outcome:
        # Setpoints at the drone's own position first, disarmed and harmless: PX4 wants them before OFFBOARD, and
        # counts their absence as a pre-arm failure when the last mode was OFFBOARD.
        s = self.l.snapshot()
        self.l.target = (s.x, s.y, s.z, s.yaw)
        self.l.streaming.set()
        self.l.sleep(1.5)
        s = self.l.snapshot()
        why = ready(s, self.lim, self.l.clock())
        if why:
            self.l.streaming.clear()
            self.out.reason = "not ready: " + "; ".join(why)
            return self.out
        self.pad = PadFrame(s.x, s.y, s.z, s.yaw)
        self.event(f"pad at ({s.x / 1000:.2f}, {s.y / 1000:.2f}, {s.z / 1000:.2f}) m, heading "
                   f"{math.degrees(s.yaw):.1f} deg in PX4's local frame")
        self.l.target = (s.x, s.y, s.z, s.yaw)
        try:
            self.mode(OFFBOARD)
            self._wait(lambda st: st.mode == OFFBOARD, 3, "PX4 did not enter OFFBOARD")
            self.l.arm()
            self._wait(lambda st: st.armed, 3, "PX4 did not arm")
            self.out.armed_s = self.l.clock()
            self.event("armed in OFFBOARD")
            for w in self.wps:
                x, y, z = self.pad.to_local(w.x, w.y, w.z)    # w.z: down from the pad, negative aloft
                if w.what == "take-off":                      # straight up, facing as set down; turns come aloft
                    self.go(x, y, z, self.l.target[3], self.lim.climb_mm_s, w.what)
                else:
                    self.go(x, y, z, self.pad.yaw + math.radians(w.yaw_deg), self.speed, w.what)
            self.land_and_wait()
            self.out.completed = self.out.landed and self.out.disarmed
            self.out.reason = "flown" if self.out.completed else "landed but not disarmed"
        except _TakenOver as e:
            self.event(str(e) + ": the lab stops commanding")
            self.out.reason = f"taken over: {e}"
            self.wait_for_pilot()
        except Fault as e:
            self.event(f"fault: {e}: hold, then land")
            self.out.reason = str(e)
            try:
                if self.l.snapshot().armed:
                    self.mode(HOLD)
                    self.l.sleep(1.0)
                    self.land_and_wait()
            except Exception as e2:                            # noqa: BLE001: report, never raise from a landing
                self.event(f"landing after the fault: {e2}")
                self.wait_for_pilot()
        finally:
            self.l.streaming.clear()
        return self.out

    def _wait(self, cond, timeout_s: float, why: str) -> None:
        end = self.l.clock() + timeout_s
        while self.l.clock() < end:
            if cond(self.l.snapshot()):
                return
            self.l.sleep(0.05)
        raise Fault(why)


class _TakenOver(Exception):
    pass


def listen(url: str, timeout_s: float = 4.0) -> State:
    """PX4's state as it is now, from its own messages, sending nothing but the lab PC's heartbeat (the probe).
    Raises Fault only when the drone sends no heartbeat at all: what PX4 does not send (no position while VIO fails,
    no landed state) is left for ready() to name, beside the transmitter, the battery and the pre-arm checks."""
    link = Link(url, say=lambda *_: None)
    try:
        link.open(timeout_s, set_rates=False, wait_state=False)
        end = link.clock() + timeout_s
        while link.clock() < end:
            s = link.snapshot()
            if s.position_s and s.landed_state and s.heartbeat_s:
                break
            link.sleep(0.05)
        end = link.clock() + 1.5                              # one SYS_STATUS at least (PX4 sends it at 1 Hz or more)
        while link.clock() < end:
            link.sleep(0.1)
        return link.snapshot()
    finally:
        link.close()
