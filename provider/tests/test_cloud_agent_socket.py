"""The job API after the lab agent reconnects while its old connection is dead (2026-12-09).

The Durable Object closes the old socket when a new agent connects, but a socket whose peer never answers the close
stays listed in a CLOSING state, and send() on it throws. Production picked that socket: the status said "online"
while /api/validate (and so every quote) failed with Cloudflare's error 1101. Here a silent socket plays the dead
connection, then a second agent connects: validation must reach the second one.

Run with ROAAS_CLOUD_E2E=1 (needs `npm install` in cloud/).
"""
import base64
import json
import os
import signal
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request

import pytest

from conftest import REPO, free_port

pytestmark = pytest.mark.skipif(os.environ.get("ROAAS_CLOUD_E2E") != "1", reason="set ROAAS_CLOUD_E2E=1")
LAB_TOKEN = "test-lab-token"


def call(base, method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


@pytest.fixture(scope="module")
def cloud(tmp_path_factory):
    port = free_port()
    log = open(tmp_path_factory.mktemp("wrangler-log") / "wrangler.log", "w")
    env = dict(os.environ, WRANGLER_SEND_METRICS="false", CI="1")
    proc = subprocess.Popen(
        ["npx", "--no-install", "wrangler", "dev", "--port", str(port), "--ip", "127.0.0.1",
         "--inspector-port", str(free_port()),        # the default one is shared: two of these at once would clash
         "--persist-to", str(tmp_path_factory.mktemp("wrangler-state")),
         "--var", f"LAB_TOKEN:{LAB_TOKEN}", "--var", "ADAPTER_KEY:test-adapter-key", "--var", "ADMIN_TOKEN:test-admin"],
        cwd=REPO / "cloud", stdout=log, stderr=subprocess.STDOUT, env=env, start_new_session=True)
    base = f"http://127.0.0.1:{port}"
    t0 = time.time()
    while time.time() - t0 < 90:
        try:
            if call(base, "GET", "/api/status")[0] == 200:
                break
        except OSError:
            pass
        time.sleep(0.5)
    else:
        os.killpg(proc.pid, signal.SIGTERM)
        pytest.fail("wrangler dev did not start; see " + log.name)
    yield base, port
    os.killpg(proc.pid, signal.SIGTERM)
    proc.wait(10)


# As much of an order as the job API itself asks for: the stand-in agent below says yes to it.
ORDER = json.dumps({"order_id": "socket-001", "nonce": "0" * 32})


def silent_socket(port):
    """A WebSocket handshake, then silence: like an agent whose network died without closing."""
    s = socket.create_connection(("127.0.0.1", port))
    key = base64.b64encode(os.urandom(16)).decode()
    s.sendall((f"GET /api/lab/ws HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\nAuthorization: Bearer {LAB_TOKEN}\r\n\r\n")
              .encode())
    assert s.recv(4096).startswith(b"HTTP/1.1 101")
    return s


def test_validation_reaches_the_new_agent_after_a_dead_connection(cloud):
    from websockets.sync.client import connect
    base, port = cloud
    dead = silent_socket(port)
    asked = []
    ws = connect(f"ws://127.0.0.1:{port}/api/lab/ws", additional_headers={"Authorization": f"Bearer {LAB_TOKEN}"})
    ws.send(json.dumps({"type": "hello", "fresh": True, "status": {"ready": True, "on_duty": True}}))

    def answer():
        try:
            for raw in ws:
                m = json.loads(raw)
                if m.get("type") == "validate":
                    asked.append(m["order_text"])
                    ws.send(json.dumps({"type": "validate_result", "id": m["id"], "ok": True, "errors": []}))
        except Exception:
            pass
    threading.Thread(target=answer, daemon=True).start()
    try:
        t0 = time.time()
        while time.time() - t0 < 10 and not json.loads(call(base, "GET", "/api/status")[1]).get("online"):
            time.sleep(0.2)
        st, body = call(base, "POST", "/api/validate", {"orderText": ORDER})
        assert st == 200, body
        assert json.loads(body)["ok"] is True
        assert asked == [ORDER]
    finally:
        ws.close()
        dead.close()


def test_validation_without_an_agent_says_so(cloud):
    base, _ = cloud
    t0 = time.time()
    while time.time() - t0 < 10 and json.loads(call(base, "GET", "/api/status")[1]).get("online"):
        time.sleep(0.2)
    st, body = call(base, "POST", "/api/validate", {"orderText": ORDER})
    assert st == 422, body
    assert json.loads(body)["errors"] == ["lab agent not connected"]
