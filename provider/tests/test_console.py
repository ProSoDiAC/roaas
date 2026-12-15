"""The agent's window on the lab PC: Windows' QuickEdit mode is off while the agent runs (2026-12-09: a click in the
window paused the agent at its next line of output, and an approved job waited until the operator pressed Enter)."""
import json
import os

import pytest

from roaas import cli
from roaas.core import console

QUICK_EDIT, EXTENDED = console.ENABLE_QUICK_EDIT_MODE, console.ENABLE_EXTENDED_FLAGS
KEYBOARD = 0x0001 | 0x0002 | 0x0004          # processed input (Ctrl+C), line input, echo: ENABLE <code> needs them
WINDOWS_DEFAULT = 0x01F7                      # Windows 10's default input mode: QuickEdit on


class FakeConsole:
    def __init__(self, mode, accept=True, fail_read=False):
        self.mode, self.accept, self.fail_read, self.sets = mode, accept, fail_read, []

    def get_mode(self):
        if self.fail_read:
            raise OSError("no console")
        return self.mode

    def set_mode(self, mode):
        self.sets.append(mode)
        if self.accept:
            self.mode = mode
        return self.accept


def test_quick_edit_goes_off_and_comes_back():
    c = FakeConsole(WINDOWS_DEFAULT)
    previous, note = console.disable_quick_edit(c)
    assert previous == WINDOWS_DEFAULT and "QuickEdit" in note
    assert not c.mode & QUICK_EDIT and c.mode & EXTENDED
    assert c.mode & KEYBOARD == KEYBOARD                  # typing still works
    console.restore_mode(previous, c)
    assert c.mode == WINDOWS_DEFAULT


def test_nothing_changes_when_quick_edit_is_already_off():
    c = FakeConsole(WINDOWS_DEFAULT & ~QUICK_EDIT)
    assert console.disable_quick_edit(c) == (None, "")
    console.restore_mode(None, c)
    assert c.sets == []


def test_stdin_not_a_console_is_left_alone():
    c = FakeConsole(None)
    assert console.disable_quick_edit(c) == (None, "")
    assert c.sets == []


@pytest.mark.parametrize("c", [FakeConsole(WINDOWS_DEFAULT, accept=False), FakeConsole(0, fail_read=True)])
def test_a_failure_warns_and_never_raises(c):
    previous, note = console.disable_quick_edit(c)
    assert previous is None and note == console.WARNING and "Esc" in note
    console.restore_mode(previous, c)
    assert all(m != WINDOWS_DEFAULT for m in c.sets)       # nothing to restore


@pytest.mark.skipif(os.name == "nt", reason="off Windows there is no QuickEdit")
def test_off_windows_it_does_nothing():
    assert console.disable_quick_edit() == (None, "")
    console.restore_mode(WINDOWS_DEFAULT)                  # no console to give it to: no error


@pytest.mark.parametrize("stop", [None, KeyboardInterrupt])
def test_the_agent_turns_quick_edit_off_while_it_runs(stop, monkeypatch, tmp_path):
    from roaas.agent import agent as agent_mod
    from roaas.robots.dobot_cr3a.kit import signers
    c, seen = FakeConsole(WINDOWS_DEFAULT), {}

    class Agent:
        def __init__(self, **kw):
            import threading
            self.stop = threading.Event()

        def run(self):
            seen["mode while running"] = c.mode
            if stop:
                raise stop

    monkeypatch.setattr(agent_mod, "LabAgent", Agent)
    monkeypatch.setattr(signers, "make_signer", lambda *a: None)
    monkeypatch.setattr(console, "_console", lambda _=None: c)
    monkeypatch.setattr(cli, "halt_robot", lambda *_: True)   # the real one sets episode.ABORT for the whole process
    monkeypatch.setenv("ROAAS_LAB_TOKEN", "x")
    info = tmp_path / "robot_info.json"
    info.write_text(json.dumps({}))
    cli.main(["agent", "--cloud", "http://127.0.0.1:9", "--robot-info", str(info), "--out", str(tmp_path)])
    assert not seen["mode while running"] & QUICK_EDIT
    assert c.mode == WINDOWS_DEFAULT                       # given back when the agent stops
