#!/usr/bin/env python3
"""Exhibition demo for the DOBOT CR3A: moves the arm through a short show program, and nothing else.

No Crow, no cloud, no recording, no signing. Only the controller's dashboard (port 29999), with the same commands
and the same ending as the lab kit's episode.py (v0.4.5): EnableRobot, SpeedFactor, MovJ(joint=...), then Stop()
and DisableRobot().

Safety:
  - a robot that is not on localhost moves only with --live;
  - every point, home included, must lie inside the lab's envelope (public_limits.json by default): a point
    outside it is refused, never clamped; the speed is at most 50%;
  - the program and the speed are printed and the operator types ENABLE once, at the arm;
  - every cycle starts from a disabled robot and ends with Stop() and DisableRobot(): between cycles the arm rests
    disabled at home;
  - Ctrl+C at any moment sends Stop() and DisableRobot(). The emergency stop button stays the first way to stop.

The robot must be in TCP mode (DobotStudio Pro), with DobotStudio Pro disconnected, and the ROaaS agent closed.

Usage (on the lab PC through scripts/devices/dobot_cr3a/demo.ps1, which adds --host and --live):
  python scripts/devices/dobot_cr3a/cr3a_demo.py --host 192.168.5.1 --live                   # 30%, Enter before each cycle
  python scripts/devices/dobot_cr3a/cr3a_demo.py --host 192.168.5.1 --live --speed 10        # slow rehearsal
  python scripts/devices/dobot_cr3a/cr3a_demo.py --host 192.168.5.1 --live --loop --pause 5  # repeat until Ctrl+C
  python scripts/devices/dobot_cr3a/cr3a_demo.py --host 192.168.5.1 --live --order C:\\dobot_kit\\order_all_joints_30.json
  python scripts/devices/dobot_cr3a/cr3a_demo.py                                             # fake robot (kits/dobot_kit/fake_dobot.py)
"""
import argparse
import json
import math
import signal
import socket
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_LIMITS = HERE.parents[2] / "provider" / "roaas" / "robots" / "dobot_cr3a" / "public_limits.json"
DEMO_MAX_SPEED = 50
DEFAULT_SPEED = 30
MODE_DISABLED, MODE_IDLE, MODE_RUNNING, MODE_ERROR, MODE_PAUSED = 4, 5, 7, 9, 10
MODE_NAMES = {MODE_DISABLED: "disabled", MODE_IDLE: "enabled, idle", MODE_RUNNING: "running",
              MODE_ERROR: "error", MODE_PAUSED: "paused"}

# Waypoints in degrees, J1..J6. Each cycle runs home -> waypoints -> home.
PROGRAMS = {
    # The three waypoints of the first recordings on this arm (2026-11-25, 30%).
    "proven": [
        [12.5, -15, 25, 30, -40, 45],
        [-10, 18, -20, -50, 35, -90],
        [5, -22, 38, 70, 20, 120],
    ],
    # A wave of the wrist, then the proven waypoints. Every joint value stays within the range those runs covered.
    "show": [
        [0, -10, 30, 0, 35, 0],
        [0, -10, 30, 0, -35, 0],
        [0, -10, 30, 0, 35, 0],
        [12.5, -15, 25, 30, -40, 45],
        [-10, 18, -20, -50, 35, -90],
        [5, -22, 38, 70, 20, 120],
    ],
}


class Dashboard:
    """Port 29999, as in the kit's episode.py: one command, then wait for 'ErrorID,{...},Cmd();'."""

    def __init__(self, host, port):
        self.s = socket.create_connection((host, port), timeout=5)

    def cmd(self, text, ok_codes=(0,), quiet=False):
        self.s.sendall(text.encode())
        buf = b""
        while not buf.rstrip().endswith(b";"):
            chunk = self.s.recv(4096)
            if not chunk:
                raise ConnectionError("dashboard connection closed")
            buf += chunk
        reply = buf.decode().strip()
        code = int(reply.split(",", 1)[0])
        if not quiet:
            print(f"  > {text:<55} < {reply}")
        if ok_codes is not None and code not in ok_codes:
            raise RuntimeError(f"command rejected: {text} -> {reply}")
        return reply

    def robot_mode(self):
        reply = self.cmd("RobotMode()", ok_codes=None, quiet=True)
        try:
            return int(reply.split("{", 1)[1].split("}", 1)[0])
        except (IndexError, ValueError):
            return None

    def drain(self):
        """Discard a reply left unread by an interrupted command, so the next reply matches its command."""
        self.s.settimeout(0.3)
        try:
            while self.s.recv(4096):
                pass
        except OSError:
            pass
        self.s.settimeout(5)

    def close(self):
        try:
            self.s.close()
        except OSError:
            pass


def stop_and_disable(db, host, port):
    """Stop() and DisableRobot(), on the open connection or, if it broke, on a new one. Ctrl+C cannot cut it short."""
    previous = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        for attempt in range(2):
            try:
                if attempt:
                    db.close()
                    db = Dashboard(host, port)
                db.drain()
                db.cmd("Stop()", ok_codes=None)
                db.cmd("DisableRobot()", ok_codes=None)
                return db
            except Exception as e:  # noqa: BLE001
                print(f"  (stop/disable, attempt {attempt + 1}: {e})")
        print("  !! Could not confirm Stop()/DisableRobot(): use the emergency stop and check DobotStudio Pro.")
        return db
    finally:
        signal.signal(signal.SIGINT, previous)


def check_controller(db):
    """Read-only: refuse to start with an active alarm or in error mode."""
    reply = db.cmd("GetErrorID()", ok_codes=None, quiet=True)
    inner = reply.split("{", 1)[1].rsplit("}", 1)[0] if "{" in reply else ""
    if any(ch.isdigit() for ch in inner):
        raise RuntimeError(f"the controller reports active alarms: {inner}. Clear them in DobotStudio Pro.")
    mode = db.robot_mode()
    if mode == MODE_ERROR:
        raise RuntimeError("RobotMode = 9 (error). Clear the alarm in DobotStudio Pro.")
    return mode


def run_cycle(host, port, program, speed, timeout):
    """One cycle: enable, home -> waypoints -> home, wait until idle, Stop() and DisableRobot()."""
    db = Dashboard(host, port)
    enabled = False
    try:
        check_controller(db)
        db.cmd("RequestControl()", ok_codes=(0, -10000), quiet=True)   # -10000 on firmware 4.5.x: TCP mode instead
        enabled = True                     # set first: a Ctrl+C while EnableRobot() waits for its reply still disables
        db.cmd("EnableRobot()")
        time.sleep(1.0)
        db.cmd(f"SpeedFactor({speed})")
        for p in program:
            db.cmd("MovJ(joint={" + ",".join(f"{v:g}" for v in p) + "})")
        t0 = time.time()
        seen_running, last = False, None
        while True:
            elapsed = time.time() - t0
            if elapsed > timeout:
                raise RuntimeError(f"timeout: the motion did not finish within {timeout:.0f} s")
            m = db.robot_mode()
            if m != last:
                print(f"    t={elapsed:5.1f} s  RobotMode {m} ({MODE_NAMES.get(m, '?')})")
                last = m
            if m == MODE_RUNNING:
                seen_running = True
            elif m == MODE_IDLE:
                if seen_running or elapsed > 3:
                    break
            elif m in (MODE_ERROR, MODE_DISABLED, MODE_PAUSED):
                raise RuntimeError(f"the robot went to RobotMode {m} ({MODE_NAMES[m]}) during the motion "
                                   "(emergency stop, collision or alarm?)")
            time.sleep(0.2)
        time.sleep(0.5)
    finally:
        if enabled:
            db = stop_and_disable(db, host, port)
        db.close()


def load_limits(path):
    info = json.loads(Path(path).read_text(encoding="utf-8"))
    return info["home_deg"], info["allowed_envelope_deg"], int(info.get("max_speed_factor", 20))


def check_program(points, envelope):
    errors = []
    for i, p in enumerate(points):
        if (not isinstance(p, list) or len(p) != 6
                or not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in p)):
            errors.append(f"point {i}: must be a list of 6 numbers (J1..J6, degrees)")
            continue
        for j, v in enumerate(p):
            lo, hi = envelope[j]
            if not lo <= v <= hi:
                errors.append(f"point {i}, J{j + 1} = {v} outside the lab's envelope [{lo}, {hi}]")
    return errors


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--dashboard-port", type=int, default=29999)
    ap.add_argument("--live", action="store_true", help="required to move a real robot")
    ap.add_argument("--program", choices=sorted(PROGRAMS), default="show")
    ap.add_argument("--order", help="use the waypoints (and speed_factor) of a kit order file instead")
    ap.add_argument("--speed", type=int, help=f"global speed, %% (default: the order's, else {DEFAULT_SPEED})")
    ap.add_argument("--limits", default=str(DEFAULT_LIMITS), help="JSON with home_deg and allowed_envelope_deg")
    ap.add_argument("--loop", action="store_true", help="repeat until Ctrl+C instead of waiting for Enter")
    ap.add_argument("--pause", type=float, default=5, help="seconds at rest between cycles with --loop")
    ap.add_argument("--timeout", type=float, default=120, help="max seconds for one cycle's motion")
    args = ap.parse_args()

    if args.host not in ("127.0.0.1", "localhost") and not args.live:
        sys.exit("Non-local host: add --live to move a real robot (and stay next to the emergency stop).")

    home, envelope, max_speed = load_limits(args.limits)
    if args.order:
        order = json.loads(Path(args.order).read_text(encoding="utf-8"))
        waypoints, name = order.get("waypoints"), Path(args.order).name
        speed = args.speed if args.speed is not None else order.get("speed_factor", DEFAULT_SPEED)
    else:
        waypoints, name = PROGRAMS[args.program], args.program
        speed = args.speed if args.speed is not None else DEFAULT_SPEED
    if not isinstance(waypoints, list) or not waypoints:
        sys.exit("No waypoints to run.")
    program = [home] + waypoints + [home]
    errors = check_program(program, envelope)
    cap = min(max_speed, DEMO_MAX_SPEED)
    if not isinstance(speed, int) or isinstance(speed, bool) or not 1 <= speed <= cap:
        errors.append(f"speed: an integer from 1 to {cap}")
    if errors:
        sys.exit("Program REFUSED (nothing was sent to the robot):\n  " + "\n  ".join(errors))

    print(f"[1] Read-only check of the controller at {args.host}:{args.dashboard_port}")
    try:
        db = Dashboard(args.host, args.dashboard_port)
        try:
            mode = check_controller(db)
        finally:
            db.close()
    except socket.timeout:
        sys.exit("  No answer from the dashboard: select TCP mode in DobotStudio Pro, then disconnect DobotStudio Pro.")
    except (OSError, RuntimeError) as e:
        sys.exit(f"  {e}")
    print(f"    RobotMode {mode} ({MODE_NAMES.get(mode, '?')}), no alarms")

    print(f"\n[2] Program '{name}', global speed {speed}%, {len(program)} moves per cycle")
    for p in program:
        print(f"    MovJ joints {p}")
    print("    " + (f"Repeats every {args.pause:g} s until Ctrl+C." if args.loop else "Enter before each cycle."))
    print("    Ctrl+C stops and disables the robot. The emergency stop button is always the first choice.")
    if args.live:
        try:
            ans = input("\n  Emergency stop within reach and work area clear? Type ENABLE to proceed: ")
        except (KeyboardInterrupt, EOFError):
            ans = ""
        if ans.strip().upper() != "ENABLE":
            sys.exit("\nCancelled by the operator: no motion command sent.")

    cycle = 0
    try:
        while True:
            if cycle and args.loop:
                print(f"\n    next cycle in {args.pause:g} s (Ctrl+C to stop)")
                time.sleep(args.pause)
            elif cycle:
                try:
                    ans = input("\n  Enter = another cycle, q + Enter = quit: ")
                except EOFError:
                    ans = "q"
                if ans.strip().lower().startswith("q"):
                    break
            cycle += 1
            print(f"\n[3] Cycle {cycle}")
            run_cycle(args.host, args.dashboard_port, program, speed, args.timeout)
            print(f"    cycle {cycle} done: the robot is disabled at home")
    except KeyboardInterrupt:
        print("\nStopped by the operator (Ctrl+C): Stop() and DisableRobot() sent.")
        sys.exit(130)
    except (OSError, RuntimeError) as e:
        sys.exit(f"\n[!] Demo stopped: {e}")
    print(f"\nDemo finished after {cycle} cycle(s): the robot is disabled.")


if __name__ == "__main__":
    main()
