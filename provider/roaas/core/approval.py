"""Approval policies: who allows a real robot to move for one job (decision D5).

- OnSiteConsole: prints the program; the operator at the robot types ENABLE (today's kit behaviour).
- SimulatorOnly: approves without asking, but only for a robot on this machine (the fake controller).
- Never: dry runs; always declines.
An `auto` policy for real robots comes later (it needs the cell's interlocks and the camera check).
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


class OnHold(RuntimeError):
    """The operator is off duty or has paused the lab: the job waits, nothing was started."""


class Automatic:
    """Automatic approval (decision D27): no ENABLE at the arm. The operator's per-job check is replaced by rules the
    lab agent applies to every job before anything starts, plus the operator's on-duty and pause switches:

    - the buyer (read from the deal's terms on Crow) must be on the lab's list;
    - the order's speed_factor may not exceed `max_speed` (refused at quote time too, never clamped);
    - at most `jobs_per_day` automatic runs per local day, counted in `counter_file`;
    - the operator must be on duty and not paused, checked before the warning and again after it;
    - a warning of `warning_s` seconds is shown on the lab PC before the arm is enabled.
    """
    name = "auto"

    def __init__(self, *, buyers, counter_file, max_speed: int = 75, jobs_per_day: int = 10, warning_s: float = 10,
                 show: Callable[[str], None] = print, sleep: Callable[[float], None] = None):
        import time as _time
        self.buyers = {b.strip().lower() for b in buyers if b.strip()}
        self.counter_file, self.max_speed, self.jobs_per_day = counter_file, int(max_speed), int(jobs_per_day)
        self.warning_s, self._show, self._sleep = float(warning_s), show, sleep or _time.sleep

    @staticmethod
    def load_buyers(path) -> list:
        """One 0x address per line; blank lines and # comments are ignored. Raises on anything else."""
        import re
        from pathlib import Path
        out = []
        for n, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
            line = line.split("#", 1)[0].strip()
            if not line:
                continue
            if not re.fullmatch(r"0x[0-9a-fA-F]{40}", line):
                raise ValueError(f"{path}, line {n}: not an address (0x and 40 hex characters)")
            out.append(line)
        return out

    def speed_error(self, task) -> str:
        speed = int(task.params.get("speed_factor", 100))
        return (f"speed_factor {speed} is above the lab's limit for automatic runs ({self.max_speed})"
                if speed > self.max_speed else "")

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
        """(state, detail) when this job may not run automatically, or None."""
        if not buyer or buyer.lower() not in self.buyers:
            return "declined", f"automatic mode: buyer {buyer or '?'} is not on the lab's list"
        if self.speed_error(task):
            return "declined", "automatic mode: " + self.speed_error(task)
        if self.runs_today() >= self.jobs_per_day:
            return "failed", (f"automatic mode: {self.jobs_per_day} runs already today; "
                              "`roaas ops retry` tomorrow, or raise --auto-jobs-per-day")
        return None

    def request(self, program_text: str, host: str) -> bool:
        self._show("\n  ######## AUTOMATIC RUN: the arm starts in %d s ########\n%s\n"
                   "  To stop it: emergency stop, or `roaas ops pause` now." % (self.warning_s, program_text))
        self._sleep(self.warning_s)
        return True
