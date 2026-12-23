"""The email that announces a sealed message (D49), with stand-ins for Crow's seller Worker and for Resend.

Run with ROAAS_CLOUD_E2E=1 (needs `npm install` in cloud/).
"""
import json
import os
import signal
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from test_cloud_inbox_page import SENDER, Seller, a_note, start_worker
from test_cloud_local import call

pytestmark = pytest.mark.skipif(os.environ.get("ROAAS_CLOUD_E2E") != "1", reason="set ROAAS_CLOUD_E2E=1")


def note_id(n):
    return "0x" + f"{n:064x}"


class Resend:
    def __init__(self):
        self.emails, self.refused, self.refuse = [], 0, False
        resend = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if resend.refuse:
                    resend.refused += 1
                else:
                    resend.emails.append(body)
                self.send_response(429 if resend.refuse else 200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/emails"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def lab(tmp_path):
    """Starts the job API on the messages already waiting; no lab agent ever connects to it."""
    seller, resend, started = Seller(), Resend(), []

    def start(**extra):
        stop()
        proc, base = start_worker(seller, tmp_path, NOTES_EVERY_SEC="1", RESEND_API_KEY="re_test", RESEND_URL=resend.url,
                                  NOTIFY_TO="operator@example.org", PUBLIC_BASE="https://lab.example", **extra)
        started.append(proc)
        return base

    def stop():
        while started:
            proc = started.pop()
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(10)
    yield start, seller, resend
    stop()
    seller.server.shutdown()
    resend.server.shutdown()


def wait_for(what, seconds=20):
    t0 = time.time()
    while not what():
        assert time.time() - t0 < seconds, "nothing came"
        time.sleep(0.1)


def test_a_new_message_is_announced_once_and_without_its_text(lab):
    start, seller, resend = lab
    seller.notes[note_id(1)] = a_note(note_id(1), "an old secret", age_h=72)     # there before this feature: no news
    seller.notes[note_id(2)] = a_note(note_id(2), "a fresh secret", age_h=1)
    start()
    wait_for(lambda: resend.emails)
    mail = resend.emails[0]
    assert mail["to"] == ["operator@example.org"] and mail["subject"] == f"[ROaaS] new message from {SENDER[:10]}…"
    assert mail["text"].count(SENDER) == 1 and "https://lab.example/inbox" in mail["text"] and "dobot_cr3a" in mail["text"]
    assert "secret" not in json.dumps(mail)

    resend.refuse = True                                                          # Resend's limit reached: told later
    for n in (3, 4):
        seller.notes[note_id(n)] = a_note(note_id(n), "another secret", age_h=0)
    wait_for(lambda: resend.refused >= 2)
    assert len(resend.emails) == 1
    resend.refuse = False
    wait_for(lambda: len(resend.emails) == 2)
    assert resend.emails[1]["subject"] == "[ROaaS] 2 new messages" and resend.emails[1]["text"].count(SENDER) == 2

    seller.down = True                                                            # an unreadable inbox forgets nothing
    time.sleep(2.5)
    seller.down = False
    time.sleep(2.5)
    assert len(resend.emails) == 2


def test_the_looks_start_even_with_a_later_alarm_already_set(lab):
    """Found on staging: the daily clean-up's alarm was already there, a day ahead, and no look came before it."""
    from websockets.sync.client import connect
    start, seller, resend = lab
    base = start(INBOX_APPROVER="", AGENT_GONE_SEC="3600")                        # an agent on duty: an alarm in an hour
    ws = connect(f"ws{base[4:]}/api/lab/ws", additional_headers={"Authorization": "Bearer " + "t" * 40})
    ws.send(json.dumps({"type": "hello", "fresh": True, "status": {"ready": True, "on_duty": True}}))
    wait_for(lambda: json.loads(call(base, "GET", "/api/status", key=None)[1]).get("online"))
    seller.notes[note_id(1)] = a_note(note_id(1), "hi", age_h=0)
    start(AGENT_GONE_SEC="3600")
    wait_for(lambda: resend.emails)
    ws.close()


def test_a_flood_of_messages_stops_at_ten_emails_a_day(lab):
    start, seller, resend = lab
    start()
    for n in range(1, 11):
        seller.notes[note_id(n)] = a_note(note_id(n), "hi", age_h=0)
        wait_for(lambda: len(resend.emails) == n)
    seller.notes[note_id(11)] = a_note(note_id(11), "hi", age_h=0)
    time.sleep(3)
    assert len(resend.emails) == 10
