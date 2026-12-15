"""How the lab PC talks to the drone: SSH with a key, never MAVLink (D41). Nothing here can arm the drone or turn a
motor: the only commands are read-only status reads, `voxl-logger`, stopping our own `voxl-logger`, and `tar` to
copy a log back.

`SshDrone` is the real drone. `FakeDrone` (fake.py) stands in for it when the host is this machine (tests, staging).
"""
from __future__ import annotations

import re
import shlex
import subprocess
import tarfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from . import logdata

SERVICES = ["voxl-camera-server", "voxl-imu-server", "voxl-qvio-server", "voxl-vision-hub"]
REMOTE_ROOT = "/data/roaas"            # one folder per job: /data/roaas/<order_id>_<stamp>/logNNNN/
_ANSI = re.compile(r"\x1b(\[[0-9;?]*[A-Za-z]|c)")
_BATTERY = re.compile(r"([0-9.]+)V\s*\|\s*([0-9]+)%")
_VIO = re.compile(r"\|\s*([0-9]+)\s*\|\s*([0-9]+)%\s*\|\s*([A-Z]+)\s*\|")


@dataclass
class DroneState:
    """What the probe read. `None`: could not be read."""
    services: Dict[str, str] = field(default_factory=dict)
    logger_running: Optional[bool] = None
    free_kb: Optional[int] = None
    battery_v: Optional[float] = None
    battery_percent: Optional[int] = None
    vio_state: Optional[str] = None
    vio_features: Optional[int] = None

    def problems(self, limits: dict) -> List[str]:
        """Why a capture may not start now (empty: ready)."""
        out = [f"service {s} is {self.services.get(s, 'unknown')}" for s in SERVICES if self.services.get(s) != "active"]
        if self.logger_running is not False:
            out.append("voxl-logger is already running on the drone" if self.logger_running else "cannot tell whether voxl-logger runs")
        if self.free_kb is None or self.free_kb < int(limits["min_free_mb"]) * 1024:
            out.append(f"not enough free space in /data ({self.free_kb} kB)")
        if self.battery_percent is None:
            out.append("battery not readable (is voxl-px4 running?)")
        elif self.battery_percent < int(limits["min_battery_percent"]):
            out.append(f"battery at {self.battery_percent}%, below {limits['min_battery_percent']}%: charge or swap it")
        if self.vio_state != "OKAY":
            out.append(f"VIO is {self.vio_state or 'not readable'}: remove the lens caps, light the room, point the "
                       "tracking camera at a textured scene")
        return out


PROBE_SCRIPT = "; ".join(
    [f"echo svc {s} $(systemctl is-active {s})" for s in SERVICES]
    + ["if pgrep -x voxl-logger >/dev/null; then echo logger running; else echo logger idle; fi",
       f"echo free_kb $(df -Pk /data | awk 'NR==2{{print $4}}')",
       # the inspectors stream until stopped; timeout ends them. Both at once: the probe takes about 2 s.
       "(timeout 2 voxl-inspect-battery -n 2>/dev/null | sed 's/^/bat /') & "
       "(timeout 2 voxl-inspect-qvio -n 2>/dev/null | sed 's/^/vio /') & wait"])


def parse_probe(text: str) -> DroneState:
    st = DroneState()
    for line in _ANSI.sub("", text).splitlines():
        parts = line.split()
        if not parts:
            continue
        if parts[0] == "svc" and len(parts) >= 3:
            st.services[parts[1]] = parts[2]
        elif parts[0] == "logger" and len(parts) >= 2:
            st.logger_running = parts[1] == "running"
        elif parts[0] == "free_kb" and len(parts) >= 2 and parts[1].isdigit():
            st.free_kb = int(parts[1])
        elif parts[0] == "bat":
            m = _BATTERY.search(line)
            if m:
                st.battery_v, st.battery_percent = float(m.group(1)), int(m.group(2))
        elif parts[0] == "vio":
            m = _VIO.search(line)
            if m:
                st.vio_features, st.vio_state = int(m.group(1)), m.group(3)
    return st


def logger_args(duration_s: int, remote_dir: str) -> List[str]:
    """voxl-logger's arguments for a sensor_capture (flags read from `voxl-logger -h`, voxl-suite 1.6, 2026-12-15).
    `-k` applies to the channel named just before it."""
    args = ["voxl-logger", "-t", str(int(duration_s)), "-d", remote_dir, "-n", "roaas"]
    for ch in logdata.CHANNELS:
        args += [ch["flag"], ch["pipe"]] + (["-k", str(ch["skip"])] if ch["skip"] else [])
    return args


class SshDrone:
    def __init__(self, host: str, ssh_user: str = "root", ssh_key: str = "", ssh_port: int = 22,
                 ssh_known_hosts: str = "", connect_timeout_s: int = 8, ssh: str = "ssh", **_):
        self.host, self.user, self.key, self.port = host, ssh_user, ssh_key, int(ssh_port)
        self.known_hosts, self.timeout, self.ssh = ssh_known_hosts, int(connect_timeout_s), ssh
        self.simulator = False
        self._proc: Optional[subprocess.Popen] = None
        self._lock = threading.Lock()

    def _cmd(self, remote: str) -> List[str]:
        c = [self.ssh, "-o", "BatchMode=yes", "-o", f"ConnectTimeout={self.timeout}", "-o", "StrictHostKeyChecking=yes",
             "-o", "LogLevel=ERROR", "-p", str(self.port)]
        if self.key:
            c += ["-i", str(self.key), "-o", "IdentitiesOnly=yes"]
        if self.known_hosts:
            c += ["-o", f"UserKnownHostsFile={self.known_hosts}"]
        return c + [f"{self.user}@{self.host}", remote]

    def run(self, remote: str, timeout: float = 20) -> str:
        r = subprocess.run(self._cmd(remote), capture_output=True, timeout=timeout)
        if r.returncode == 255:
            raise ConnectionError((r.stderr.decode(errors="replace").strip() or "ssh failed")[-300:])
        return r.stdout.decode(errors="replace")

    def probe(self) -> DroneState:
        return parse_probe(self.run(PROBE_SCRIPT, timeout=self.timeout + 10))

    def capture(self, duration_s: int, remote_dir: str, abort: threading.Event, **_) -> None:
        """Run voxl-logger for duration_s on the drone and wait for it. On `abort`, stop it (SIGINT, as Ctrl+C)."""
        remote = f"mkdir -p {shlex.quote(remote_dir)} && exec " + " ".join(map(shlex.quote, logger_args(duration_s, remote_dir)))
        with self._lock:
            self._proc = subprocess.Popen(self._cmd(remote), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        deadline = time.time() + duration_s + 30
        try:
            while self._proc.poll() is None:
                if abort.is_set():
                    self.stop_logger()
                    self._proc.wait(15)
                    raise RuntimeError("stopped by the operator (Ctrl+C in the agent window)")
                if time.time() > deadline:
                    self.stop_logger()
                    raise RuntimeError(f"voxl-logger did not finish within {duration_s + 30} s")
                time.sleep(0.2)
            if self._proc.returncode != 0:
                err = self._proc.stderr.read().decode(errors="replace").strip()[-300:] if self._proc.stderr else ""
                raise RuntimeError(f"voxl-logger ended with code {self._proc.returncode}: {err}")
        finally:
            with self._lock:
                if self._proc and self._proc.poll() is None:
                    self._proc.kill()
                self._proc = None

    def stop_logger(self) -> None:
        """SIGINT to voxl-logger (it closes its files as on Ctrl+C). Never raises."""
        try:
            self.run("pkill -INT -x voxl-logger; true", timeout=self.timeout + 5)
        except Exception:  # noqa: BLE001
            pass

    def fetch(self, remote_dir: str, local_dir: Path) -> Path:
        """Copy the job's folder back with `tar` over SSH (no rsync or scp needed on the lab PC), regular files only."""
        local_dir = Path(local_dir)
        local_dir.mkdir(parents=True, exist_ok=True)
        parent, name = remote_dir.rstrip("/").rsplit("/", 1)
        proc = subprocess.Popen(self._cmd(f"tar -C {shlex.quote(parent)} -cf - {shlex.quote(name)}"),
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            extract_stream(proc.stdout, local_dir, name)
        finally:
            proc.stdout.close()
            rc = proc.wait(60)
        if rc != 0:
            raise RuntimeError(f"copying the log from the drone failed (tar/ssh code {rc}): "
                               + proc.stderr.read().decode(errors="replace").strip()[-300:])
        return logdata.find_log(local_dir / name)


def extract_stream(stream, dest: Path, top: str) -> None:
    """Extract a tar stream into dest: regular files and folders under `top/` only, nothing outside dest."""
    dest = Path(dest).resolve()
    with tarfile.open(fileobj=stream, mode="r|") as tar:
        for m in tar:
            parts = Path(m.name).parts
            if not parts or parts[0] != top or ".." in parts or Path(m.name).is_absolute():
                raise RuntimeError(f"unexpected entry in the drone's log: {m.name}")
            target = dest.joinpath(*parts)
            if m.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif m.isfile():
                target.parent.mkdir(parents=True, exist_ok=True)
                with tar.extractfile(m) as src, open(target, "wb") as out:
                    while True:
                        b = src.read(1 << 20)
                        if not b:
                            break
                        out.write(b)
            # links, devices and the like are skipped
