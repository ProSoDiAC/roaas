"""Approval policies: who allows a real robot to move for one job (decision D5).

- OnSiteConsole: prints the program; the operator at the robot types ENABLE (today's kit behaviour).
- SimulatorOnly: approves without asking, but only for a robot on this machine (the fake controller).
- Never: dry runs; always declines.
- Automatic (D27, D28): no ENABLE; the robot's signed policy decides which buyers run.
- EmailApproved (D35): no ENABLE; the operator approves each job from a one-time link in an email.
"""
from __future__ import annotations

import ipaddress
import os
import socket
import sys
from typing import Callable, Protocol


class Approval(Protocol):
    name: str

    def request(self, program_text: str, host: str) -> bool:
        """Block until the job is approved (True) or declined (False). Called before anything moves."""


def is_local_host(host: str) -> bool:
    try:
        return all(ipaddress.ip_address(a[4][0]).is_loopback for a in socket.getaddrinfo(host, None))
    except (socket.gaierror, ValueError):
        return False


def flush_typeahead(stream=None) -> None:
    """Throw away keys typed BEFORE the approval prompt appeared (as Crow's pilot bridge does), so that text typed
    earlier, or left in the buffer, can never answer it. Windows console: msvcrt; elsewhere: termios. Does nothing
    when the input is not a terminal (tests, pipes)."""
    stream = sys.stdin if stream is None else stream
    try:
        if stream is None or not stream.isatty():
            return
        if os.name == "nt":
            import msvcrt
            while msvcrt.kbhit():
                msvcrt.getwch()
        else:
            import termios
            termios.tcflush(stream.fileno(), termios.TCIFLUSH)
    except (OSError, ValueError, ImportError):
        pass


class OnSiteConsole:
    name = "on-site"

    def __init__(self, ask: Callable[[str], str] = input, show: Callable[[str], None] = print,
                 flush: Callable[[], None] = flush_typeahead):
        self._ask, self._show, self._flush = ask, show, flush

    def request(self, program_text: str, host: str) -> bool:
        self._show("\n  PROGRAM TO RUN ON THE ROBOT\n" + program_text)
        self._flush()
        ans = self._ask("\n  Emergency stop within reach and work area clear? Type ENABLE to proceed: ")
        return ans.strip().upper() == "ENABLE"


class OnSiteJobConsole:
    """On-site approval of ONE queued job. The operator must type ENABLE followed by the job's 4-character code
    (shown in the prompt), so that a prompt left on screen cannot approve another job by accident.
    DECLINE refuses the job for good; anything else leaves it waiting (`roaas ops retry` asks again)."""
    name = "on-site"

    def __init__(self, job_id: str, header: str = "", ask: Callable[[str], str] = input, show: Callable[[str], None] = print,
                 flush: Callable[[], None] = flush_typeahead):
        self.code = job_id[-4:].upper()
        self.header, self._ask, self._show, self._flush = header, ask, show, flush

    def request(self, program_text: str, host: str) -> bool:
        from .model import Declined
        self._show("\n  ======== JOB WAITING FOR APPROVAL ========\n" + self.header + "\n" + program_text)
        self._flush()                               # nothing typed before this point can answer the prompt
        ans = " ".join(self._ask(f"\n  Emergency stop within reach and work area clear?\n"
                                 f"  Type  ENABLE {self.code}  to run,  DECLINE  to refuse it,  or Enter to leave it: ").split()).upper()
        if ans == "DECLINE":
            raise Declined("declined by the operator at the robot")
        return ans == f"ENABLE {self.code}"


class SimulatorOnly:
    name = "simulator-only"

    def request(self, program_text: str, host: str) -> bool:
        if not is_local_host(host):
            raise PermissionError(f"policy '{self.name}' never approves a robot at {host}: use on-site approval")
        return True


class Never:
    name = "never"

    def request(self, program_text: str, host: str) -> bool:
        return False


def _speed(task):
    """(the order's speed parameter, its value in percent of the device's maximum), from the task's adapter."""
    from ..robots import get_adapter
    adapter = get_adapter(task.robot)
    return adapter.speed_name, adapter.speed_percent(task)


class OnHold(RuntimeError):
    """The operator is off duty or has paused the lab: the job waits, nothing was started."""


class Automatic:
    """Automatic approval (decisions D27, D28): no ENABLE at the arm. The operator's per-job check is replaced by the
    robot's signed policy (roaas.core.policy), which the lab agent receives from the cloud and verifies with the
    administrator's public key, and by the operator's on-duty and pause switches:

    - the buyer (read from the deal's terms on Crow) must be listed in the policy;
    - the task type must be allowed by the policy (all types when it names none);
    - the order's speed (a percentage of the device's maximum) may not exceed the policy's (refused at quote time
      too, never clamped);
    - at most the policy's runs per local day, counted in `counter_file` on the lab PC;
    - the operator must be on duty and not paused (checked by the agent before the warning and after it);
    - a warning of the policy's length is shown on the lab PC before the arm is enabled.

    Without a verified policy nothing runs automatically and automatic quotes are refused.
    """
    name = "auto"

    def __init__(self, *, counter_file, show: Callable[[str], None] = print, sleep: Callable[[float], None] = None):
        import time as _time
        self.counter_file, self._show, self._sleep = counter_file, show, sleep or _time.sleep
        self.policy: dict = None

    def apply(self, policy: dict) -> None:
        """Use a policy the agent has already verified (roaas.core.policy.verify)."""
        self.policy = policy

    @property
    def version(self) -> int:
        return int(self.policy["version"]) if self.policy else 0

    def _auto(self) -> dict:
        return self.policy["auto"]

    def quote_error(self, task) -> str:
        """Why a quote for this task is refused in automatic mode ('' when it may be quoted)."""
        if not self.policy:
            return "automatic runs are off: this robot has no signed policy yet"
        a = self._auto()
        if "tasks" in a and task.task not in a["tasks"]:
            return f"task {task.task} is not offered for automatic runs on this robot"
        name, speed = _speed(task)
        if speed > a["max_speed"]:
            return f"{name} {speed} is above the lab's limit for automatic runs ({a['max_speed']})"
        return ""

    def _counts(self) -> dict:
        import json
        try:
            return json.loads(self.counter_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _today(self) -> str:
        import datetime as dt
        return dt.date.today().isoformat()

    def runs_today(self) -> int:
        return int(self._counts().get(self._today(), 0))

    def record_run(self) -> None:
        import json
        c = {k: v for k, v in self._counts().items() if k >= self._today()}     # keep today only
        c[self._today()] = int(c.get(self._today(), 0)) + 1
        self.counter_file.parent.mkdir(parents=True, exist_ok=True)
        self.counter_file.write_text(json.dumps(c), encoding="utf-8")

    def refuse(self, task, buyer: str):
        """(state, detail) when this job may not run automatically now, or None. State "hold" means: wait."""
        if not self.policy:
            return "hold", "no signed policy yet for automatic runs"
        if not buyer or buyer.lower() not in self._auto()["buyers"]:
            return "declined", f"automatic mode: buyer {buyer or '?'} is not in the robot's policy"
        err = self.quote_error(task)
        if err:
            return "declined", "automatic mode: " + err
        if self.runs_today() >= self._auto()["jobs_per_day"]:
            return "failed", (f"automatic mode: {self._auto()['jobs_per_day']} runs already today; "
                              "`roaas ops retry` tomorrow, or raise the limit in the policy")
        return None

    def request(self, program_text: str, host: str) -> bool:
        w = self._auto()["warning_s"]
        self._show("\n  ######## AUTOMATIC RUN: the arm starts in %d s ########\n%s\n"
                   "  To stop it: emergency stop, or `roaas ops pause` now." % (w, program_text))
        self._sleep(w)
        return True


class EmailApproved:
    """Approval by email (decision D35): no ENABLE at the arm. The operator approves each job from a one-time link
    in an email: the proposal's (before the offer, through Crow's request inbox) or the funded job's. The cloud then
    sends the job marked `approved: {"by": "operator", "via": ...}`; a job without that mark waits, and the link
    releases it. The mark comes from the cloud: these guards are what the lab PC keeps in its own hands.

    The arm may move with nobody at it, so the guards of automatic mode that need no policy apply:

    - the order's speed (a percentage of the device's maximum) may not exceed `max_speed` (refused at quote time
      too, never clamped);
    - the operator must be on duty and not paused (checked by the agent before the warning and after it);
    - a warning of `warning_s` is shown on the lab PC before the arm is enabled.

    The lab's own limits, the deal's terms read from Crow and the deadline checks apply as in every mode.
    """
    name = "email"
    MAX_SPEED = 75              # as automatic mode (D27)
    WARNING_S = 10

    def __init__(self, *, max_speed: int = MAX_SPEED, warning_s: float = WARNING_S, show: Callable[[str], None] = print,
                 sleep: Callable[[float], None] = None):
        import time as _time
        self.max_speed, self.warning_s, self._show, self._sleep = max_speed, warning_s, show, sleep or _time.sleep

    def quote_error(self, task) -> str:
        """Why a quote for this task is refused in this mode ('' when it may be quoted)."""
        name, speed = _speed(task)
        if speed > self.max_speed:
            return f"{name} {speed} is above the lab's limit for runs approved by email ({self.max_speed})"
        return ""

    @staticmethod
    def approved(job: dict) -> bool:
        a = job.get("approved")
        return isinstance(a, dict) and a.get("by") == "operator"

    def request(self, program_text: str, host: str) -> bool:
        self._show("\n  ######## RUN APPROVED BY EMAIL: the arm starts in %g s ########\n%s\n"
                   "  To stop it: emergency stop, or `roaas ops pause` now." % (self.warning_s, program_text))
        self._sleep(self.warning_s)
        return True
