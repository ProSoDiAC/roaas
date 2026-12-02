"""The lab PC's windows (scripts/windows, D31) set ROAAS_CLOUD, so `roaas agent` and `roaas ops` need no --cloud."""
import os
import subprocess
import sys

from conftest import REPO


def _ops_status(extra_env):
    env = {k: v for k, v in os.environ.items() if k != "ROAAS_CLOUD"}
    env.update(PYTHONPATH=str(REPO / "provider"), ROAAS_LAB_TOKEN="x", **extra_env)
    return subprocess.run([sys.executable, "-m", "roaas.cli", "ops", "status"], env=env, capture_output=True,
                          text=True, timeout=60)


def test_ops_takes_the_cloud_from_roaas_cloud():
    r = _ops_status({"ROAAS_CLOUD": "http://127.0.0.1:9"})        # nothing listens there: it tried that address
    assert r.returncode != 0 and "the following arguments are required" not in r.stderr
    assert "127.0.0.1" in r.stderr or "refused" in r.stderr.lower(), r.stderr[-500:]


def test_without_roaas_cloud_the_flag_is_required():
    r = _ops_status({})
    assert r.returncode == 2 and "--cloud" in r.stderr
