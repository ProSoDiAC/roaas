"""Signed robot policies (D28): only the administrator's key can write the rules a lab PC applies."""
import json
import os
import subprocess
import sys

import pytest

from conftest import REPO
from roaas.core import policy as P

BUYER = "0x" + "ab" * 20


@pytest.fixture
def keys(tmp_path):
    line = P.keygen(tmp_path / "admin.pem")
    return P.load_private(tmp_path / "admin.pem"), P.load_public(line), line


def make(version=1, robot="dobot_cr3a", **kw):
    args = dict(buyers=[BUYER], max_speed=75, jobs_per_day=10, warning_s=10)
    args.update(kw)
    return P.make(robot, version, **args)


def test_sign_and_verify(keys):
    priv, pub, line = keys
    signed = P.sign(make(), priv)
    p = P.verify(signed, pub, robot="dobot_cr3a")
    assert p["auto"] == {"buyers": [BUYER], "max_speed": 75, "jobs_per_day": 10, "warning_s": 10}
    assert line.startswith("ed25519:") and P.key_id(pub) == signed["key"]
    assert json.loads(P.dumps(signed)) == signed                        # survives the trip through the cloud


def test_every_change_breaks_the_signature(keys):
    priv, pub, _ = keys
    signed = P.sign(make(), priv)
    for edit in (lambda p: p["auto"]["buyers"].append("0x" + "cd" * 20), lambda p: p["auto"].update(max_speed=100),
                 lambda p: p["auto"].update(jobs_per_day=1000), lambda p: p.update(robot="other_robot")):
        bad = json.loads(json.dumps(signed))
        edit(bad["policy"])
        with pytest.raises(P.PolicyError, match="signature|robot"):
            P.verify(bad, pub, robot="dobot_cr3a")


def test_another_key_is_refused(keys, tmp_path):
    priv, pub, _ = keys
    other = P.load_private(tmp_path / "o.pem") if P.keygen(tmp_path / "o.pem") else None
    with pytest.raises(P.PolicyError, match="another key"):
        P.verify(P.sign(make(), other), pub, robot="dobot_cr3a")


def test_robot_and_version_are_bound(keys):
    priv, pub, _ = keys
    with pytest.raises(P.PolicyError, match="not for this robot"):
        P.verify(P.sign(make(robot="other_robot"), priv), pub, robot="dobot_cr3a")
    with pytest.raises(P.PolicyError, match="not newer"):                 # an old policy cannot come back
        P.verify(P.sign(make(version=3), priv), pub, robot="dobot_cr3a", newer_than=3)


def test_bounds_and_shapes(keys):
    for kw in ({"max_speed": 101}, {"max_speed": 0}, {"jobs_per_day": 0}, {"warning_s": -1}, {"buyers": ["nope"]}):
        with pytest.raises(P.PolicyError):
            make(**kw)
    with pytest.raises(P.PolicyError):
        P.load_public("ed25519:short")


def test_keygen_never_overwrites(tmp_path):
    P.keygen(tmp_path / "k.pem")
    with pytest.raises(P.PolicyError, match="exists"):
        P.keygen(tmp_path / "k.pem")
    if os.name != "nt":
        assert (tmp_path / "k.pem").stat().st_mode & 0o077 == 0              # owner only


def test_cli_keygen_writes_the_public_file(tmp_path):
    r = subprocess.run([sys.executable, "-m", "roaas.cli", "policy", "keygen", "--key", str(tmp_path / "a.pem")],
                       capture_output=True, text=True, timeout=60, env=dict(os.environ, PYTHONPATH=str(REPO / "provider")))
    assert r.returncode == 0, r.stderr
    line = (tmp_path / "a.pem.pub").read_text().strip()
    assert line in r.stdout and P.load_public(tmp_path / "a.pem.pub")
