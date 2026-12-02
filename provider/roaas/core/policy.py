"""Signed robot policies (decision D28).

A policy says what one robot may do on its own: which buyers may run it without ENABLE, the highest speed, how
many runs a day, which task types. It lives in the cloud (one per robot, in the robot's Durable Object), so it
can be managed from one place for many robots, but the cloud cannot write one: every policy is signed with the
administrator's Ed25519 key, which stays on the administrator's computer. The lab PC (mini PC, Raspberry Pi…)
keeps only the administrator's PUBLIC key and applies a policy only when:

- the signature verifies with that key;
- it names this robot;
- its version is higher than the last one this lab PC accepted (an old policy, for example one that still lists
  a removed buyer, cannot be served again).

Replacing the lab PC therefore needs the public key again, not a copy of the rules.

Signed form: {"policy": {...}, "key": "ed25519:<sha256 of the raw public key>", "signature": "<base64>"};
the signature covers the canonical JSON of "policy" (sorted keys, no spaces).
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import re
from pathlib import Path
from typing import Iterable, List, Optional

from .canonical import canonical

SCHEMA = "roaas-policy/1"
BOUNDS = {"max_speed": (1, 100), "jobs_per_day": (1, 1000), "warning_s": (0, 600)}
ADDRESS = re.compile(r"^0x[0-9a-fA-F]{40}$")


class PolicyError(ValueError):
    pass


# ------------------------------------------------------------------------------------------------ keys
def keygen(path: Path) -> str:
    """Create the administrator's private key at `path` (owner-only permissions) and return the public key line."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    path = Path(path)
    if path.exists():
        raise PolicyError(f"{path} exists: refusing to overwrite a key")
    key = Ed25519PrivateKey.generate()
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(mode=0o600)
    path.write_bytes(pem)
    return public_line(key.public_key())


def load_private_pem(pem: bytes, name: str = "the key"):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    try:
        key = serialization.load_pem_private_key(pem, password=None)
    except (ValueError, TypeError):
        raise PolicyError(f"{name} is not a PEM private key") from None
    if not isinstance(key, Ed25519PrivateKey):
        raise PolicyError(f"{name} is not an Ed25519 private key")
    return key


def load_private(path: Path):
    return load_private_pem(Path(path).read_bytes(), str(path))


def _raw(public_key) -> bytes:
    from cryptography.hazmat.primitives import serialization
    return public_key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def public_line(public_key) -> str:
    """The text a lab PC keeps: `ed25519:<base64 of the 32-byte public key>`."""
    return "ed25519:" + base64.b64encode(_raw(public_key)).decode()


def key_id(public_key) -> str:
    return "ed25519:" + hashlib.sha256(_raw(public_key)).hexdigest()


def load_public(text_or_path) -> object:
    """A public key from its `ed25519:<base64>` line, or from a file holding that line."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    text = str(text_or_path).strip()
    if not text.startswith("ed25519:"):
        text = Path(text_or_path).read_text(encoding="utf-8").strip()
    m = re.fullmatch(r"ed25519:([A-Za-z0-9+/]{43}=)", text)
    if not m:
        raise PolicyError("not an administrator public key (expected one line: ed25519:<base64>)")
    return Ed25519PublicKey.from_public_bytes(base64.b64decode(m.group(1)))


# ------------------------------------------------------------------------------------------------ policies
def make(robot: str, version: int, *, buyers: Iterable[str], max_speed: int, jobs_per_day: int, warning_s: int,
         tasks: Optional[Iterable[str]] = None, note: str = "") -> dict:
    p = {"schema": SCHEMA, "robot": robot, "version": int(version),
         "issued_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
         "auto": {"buyers": sorted({b.strip().lower() for b in buyers if b.strip()}), "max_speed": int(max_speed),
                  "jobs_per_day": int(jobs_per_day), "warning_s": int(warning_s)}}
    if tasks is not None:
        p["auto"]["tasks"] = sorted(set(tasks))
    if note:
        p["note"] = note[:200]
    check_shape(p)
    return p


def check_shape(p: dict) -> None:
    """Raise PolicyError unless `p` is a well-formed policy within the bounds the lab accepts."""
    if not isinstance(p, dict) or p.get("schema") != SCHEMA:
        raise PolicyError(f"not a {SCHEMA} policy")
    if not isinstance(p.get("robot"), str) or not p["robot"]:
        raise PolicyError("policy without a robot")
    if not isinstance(p.get("version"), int) or isinstance(p["version"], bool) or p["version"] < 1:
        raise PolicyError("policy version must be a positive integer")
    a = p.get("auto")
    if not isinstance(a, dict):
        raise PolicyError("policy without an `auto` section")
    buyers = a.get("buyers")
    if not isinstance(buyers, list) or not all(isinstance(b, str) and ADDRESS.match(b) for b in buyers):
        raise PolicyError("auto.buyers must be a list of 0x addresses")
    for k, (lo, hi) in BOUNDS.items():
        v = a.get(k)
        if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
            raise PolicyError(f"auto.{k} must be an integer from {lo} to {hi}")
    if "tasks" in a and not (isinstance(a["tasks"], list) and all(isinstance(t, str) for t in a["tasks"])):
        raise PolicyError("auto.tasks must be a list of task types")


def sign(policy: dict, private_key) -> dict:
    check_shape(policy)
    sig = private_key.sign(canonical(policy))
    return {"policy": policy, "key": key_id(private_key.public_key()), "signature": base64.b64encode(sig).decode()}


def verify(signed: dict, public_key, *, robot: str, newer_than: int = 0) -> dict:
    """The policy inside `signed`, once its signature, robot and version check out. Raises PolicyError."""
    from cryptography.exceptions import InvalidSignature
    if not isinstance(signed, dict) or set(signed) != {"policy", "key", "signature"}:
        raise PolicyError("not a signed policy")
    if signed["key"] != key_id(public_key):
        raise PolicyError("signed with another key than the administrator's")
    try:
        sig = base64.b64decode(signed["signature"], validate=True)
        public_key.verify(sig, canonical(signed["policy"]))
    except (InvalidSignature, ValueError, TypeError):
        raise PolicyError("the signature does not verify") from None
    p = signed["policy"]
    check_shape(p)
    if p["robot"] != robot:
        raise PolicyError(f"policy for {p['robot']}, not for this robot ({robot})")
    if p["version"] <= newer_than:
        raise PolicyError(f"policy version {p['version']} is not newer than the one in use ({newer_than})")
    return p


def describe(p: dict) -> str:
    a = p["auto"]
    tasks = ", ".join(a["tasks"]) if "tasks" in a else "all"
    return (f"policy v{p['version']} for {p['robot']} ({p['issued_at']}): {len(a['buyers'])} buyer(s), speed up to "
            f"{a['max_speed']}%, at most {a['jobs_per_day']} runs a day, {a['warning_s']} s warning, tasks: {tasks}")


def buyers_text(p: dict) -> List[str]:
    return list(p["auto"]["buyers"])


def dumps(signed: dict) -> str:
    return json.dumps(signed, indent=2, sort_keys=True) + "\n"
