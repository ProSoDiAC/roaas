"""The operator's inbox page (D48): /inbox and the routes behind it, /api/inbox, with a stand-in for Crow's seller
Worker (its /requests and /notes, as `examples/seller-adapter-core.ts` answers at 527059fc).

Run with ROAAS_CLOUD_E2E=1 (needs `npm install` in cloud/).
"""
import json
import os
import re
import signal
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from conftest import REPO, free_port
from roaas.core.tasks import encode_task
from test_cloud_local import call, scope_of

pytestmark = pytest.mark.skipif(os.environ.get("ROAAS_CLOUD_E2E") != "1", reason="set ROAAS_CLOUD_E2E=1")
CREDENTIAL = "operator-credential-for-tests-0123456789"
BUYER, SENDER = "0x" + "b" * 40, "0x" + "5" * 40
NOTE, OTHER_NOTE = "0x" + "a1" * 32, "0x" + "a2" * 32
TOKEN = "eip155:11155111/erc20:0x" + "c" * 40


def soon(seconds):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + seconds))


def a_request(n, proposed="199000000", hours=4):
    scope = scope_of(encode_task("dobot_cr3a", "joint_waypoints", f"inbox-{n:03d}", f"{n:032x}",
                                 {"speed_factor": 30, "waypoints": [[5, -5, 10, 10, -10, 20], [8, -5, 10, 10, -10, 20]]},
                                 issued_at_utc="2026-12-23T00:00:00Z"))
    return {"requestId": "0x" + f"{n:064x}", "status": "pending", "from": BUYER, "buyer": BUYER, "scope": scope,
            "proposed": {"token": TOKEN, "amount": proposed}, "catalogue": {"token": TOKEN, "amount": "200000000"},
            "receivedAt": soon(-60), "expiresAt": soon(hours * 3600)}


def a_note(note_id, text, days=3, age_h=24):
    return {"noteId": note_id, "from": SENDER, "receivedAt": soon(-3600 * age_h), "expiresAt": soon(days * 86400), "text": text,
            "replyKey": "k" * 43}


class Seller:
    """Crow's seller Worker, as far as the page needs it."""

    def __init__(self):
        self.requests, self.notes, self.sent, self.down = {}, {}, [], False
        seller = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def answer(self, status, body):
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def handle_one(self, body):
                if self.headers.get("Authorization") != f"Bearer {CREDENTIAL}":
                    return self.answer(401, {"type": "unauthorized"})
                if seller.down:
                    return self.answer(500, {"detail": "down"})
                if self.command == "GET":
                    return self.answer(200, {"items": list((seller.requests if self.path == "/requests" else seller.notes).values())})
                m = re.match(r"^/(requests|notes)(?:/(0x[0-9a-f]{64})/(\w+))?$", self.path)
                if self.path == "/notes":
                    if "forbidden" in body["text"]:
                        return self.answer(429, {"type": "rate_limited", "detail": "this seller sends at most 20 notes in 24 hours"})
                    seller.sent.append(body)
                    return self.answer(200, {"noteId": "0x" + "f" * 64, "accepted": 2, "expiresAt": soon(7 * 86400)})
                if m[3] == "dismiss":
                    return self.answer(200, {"status": "dismissed"}) if seller.notes.pop(m[2], None) else self.answer(404, {"detail": "no note"})
                r = seller.requests[m[2]]
                seller.sent.append({"path": self.path, **body})
                if m[3] == "decline":
                    r["status"] = "declined"
                    return self.answer(200, {"requestId": m[2], "status": "declined"})
                r.update(status="offered", commitmentId="0x" + "d" * 64, price={"token": TOKEN, "amount": body.get("price", r["proposed"]["amount"])})
                return self.answer(200, {"requestId": m[2], "status": "offered", "commitmentId": r["commitmentId"], "price": r["price"]})

            def do_GET(self):
                self.handle_one(None)

            def do_POST(self):
                self.handle_one(json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}"))

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


def start_worker(seller, folder, robot="dobot_cr3a", **extra):
    port = free_port()
    log = folder / "wrangler.log"
    variables = {"INBOX_APPROVER": CREDENTIAL, "SELLER_URL": seller.url, "LAB_TOKEN": "t" * 40, "ADAPTER_KEY": "a" * 40, "ROBOT_ID": robot, **extra}
    proc = subprocess.Popen(
        ["npx", "--no-install", "wrangler", "dev", "--port", str(port), "--ip", "127.0.0.1", "--inspector-port", str(free_port()),
         "--persist-to", str(folder / "state"), *[x for k, v in variables.items() for x in ("--var", f"{k}:{v}")]],
        cwd=REPO / "cloud", stdout=open(log, "w"), stderr=subprocess.STDOUT, start_new_session=True,
        env=dict(os.environ, WRANGLER_SEND_METRICS="false", CI="1"))
    base, t0 = f"http://127.0.0.1:{port}", time.time()
    while True:
        try:
            if call(base, "GET", "/api/status", key=None)[0] == 200:
                return proc, base
        except OSError:
            pass
        if time.time() - t0 > 90 or proc.poll() is not None:
            os.killpg(proc.pid, signal.SIGTERM)
            pytest.fail(f"wrangler dev did not start; see {log}")
        time.sleep(0.3)


@pytest.fixture(scope="module")
def page(tmp_path_factory):
    seller = Seller()
    proc, base = start_worker(seller, tmp_path_factory.mktemp("inbox"))
    yield base, seller
    os.killpg(proc.pid, signal.SIGTERM)
    proc.wait(10)
    seller.server.shutdown()


@pytest.fixture
def inbox(page):
    base, seller = page
    seller.requests.clear()
    seller.notes.clear()
    seller.sent.clear()
    seller.down = False

    def ask(method="GET", path="", body=None, credential=CREDENTIAL):
        code, raw = call(base, method, f"/api/inbox{path}", body, key=None,
                         headers={"Authorization": f"Bearer {credential}"} if credential else {})
        return code, json.loads(raw)
    return ask, seller


def test_the_page_is_served_and_the_data_needs_the_credential(page, inbox):
    code, html = call(page[0], "GET", "/inbox/", key=None)
    assert code == 200 and b"Approval credential" in html
    ask, _ = inbox
    for wrong in (None, "", "x", "t" * 40, "a" * 40):                    # not the lab's token, nor the adapter's key
        assert ask(credential=wrong)[0] == 401
        assert ask("POST", f"/notes/{NOTE}/reply", {"text": "hi"}, credential=wrong)[0] == 401


def test_it_lists_requests_and_messages(inbox):
    ask, seller = inbox
    seller.requests["1"] = a_request(1)
    seller.notes[NOTE] = a_note(NOTE, "Hello")
    code, d = ask()
    assert code == 200 and d["robot"] == "dobot_cr3a"
    assert d["requests"][0]["summary"] == "joint_waypoints, 2 waypoints, speed 30%"
    assert d["notes"][0]["text"] == "Hello" and d["notes"][0]["replies"] == []


def test_a_request_is_approved_at_another_price_or_declined_with_a_reason(inbox):
    ask, seller = inbox
    for n in (11, 12, 13):
        r = a_request(n)
        seller.requests[r["requestId"]] = r
    ids = list(seller.requests)
    code, d = ask("POST", f"/requests/{ids[0]}/approve", {"price": "205500000"})
    assert code == 200 and d["state"] == "approved" and d["price"] == "205500000" and d["via"] == "on the inbox page", d
    assert seller.sent[-1]["price"] == "205500000"
    assert ask("POST", f"/requests/{ids[1]}/approve", {})[1]["price"] == "199000000" and "price" not in seller.sent[-1]
    code, d = ask("POST", f"/requests/{ids[2]}/decline", {"reason": " the arm is in maintenance "})
    assert code == 200 and d["state"] == "declined" and seller.sent[-1]["reason"] == "the arm is in maintenance"
    assert ask("POST", f"/requests/{ids[2]}/approve", {})[0] == 409      # answered once
    before = len(seller.sent)
    for bad in ("0", "-1", "1.5", "abc", ""):
        assert ask("POST", f"/requests/{ids[0]}/approve", {"price": bad})[0] == 400
    assert len(seller.sent) == before


def test_a_reply_goes_to_the_sender_and_a_copy_stays_while_the_note_does(inbox):
    ask, seller = inbox
    seller.notes[NOTE] = a_note(NOTE, "Shall we?")
    seller.notes[OTHER_NOTE] = a_note(OTHER_NOTE, "Another")
    assert ask("POST", f"/notes/{NOTE}/reply", {"text": "   "})[0] == 400 and seller.sent == []
    assert ask("POST", f"/notes/{NOTE}/reply", {"text": " Yes, à bientôt \n", "to": "0x" + "9" * 40})[0] == 200
    assert seller.sent == [{"to": SENDER, "toKey": "k" * 43, "text": "Yes, à bientôt", "about": NOTE}]    # never where the page says
    code, d = ask("POST", f"/notes/{NOTE}/reply", {"text": "forbidden"})
    assert code == 429 and "at most 20 notes" in d["error"]
    replies = {n["noteId"]: [r["text"] for r in n["replies"]] for n in ask()[1]["notes"]}
    assert replies == {NOTE: ["Yes, à bientôt"], OTHER_NOTE: []}
    assert ask("POST", f"/notes/{NOTE}/dismiss")[0] == 200
    assert [n["noteId"] for n in ask()[1]["notes"]] == [OTHER_NOTE]
    seller.notes[NOTE] = a_note(NOTE, "Shall we?")                       # were it back, the copy is gone with it
    assert all(n["replies"] == [] for n in ask()[1]["notes"])
    assert ask("POST", "/notes/0x" + "0" * 64 + "/reply", {"text": "hi"})[0] == 404


def test_problems_are_said_and_other_paths_refused(inbox):
    ask, seller = inbox
    seller.down = True
    code, d = ask()
    assert code == 502 and "answered 500: down" in d["error"]
    seller.down = False
    for method, path in (("GET", f"/notes/{NOTE}/reply"), ("POST", f"/notes/{NOTE}/approve"), ("POST", f"/requests/{NOTE}/reply"),
                         ("POST", "/notes"), ("GET", "/health")):
        assert ask(method, path, None if method == "GET" else {})[0] in (404, 405), path
