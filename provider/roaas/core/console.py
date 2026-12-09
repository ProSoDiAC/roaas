"""The agent's console window on the lab PC (Windows).

The Windows 10 console starts with QuickEdit mode on: a mouse click in the window starts a text selection, and while
a selection is active every line a program writes to the window blocks that program until Enter, Esc or a right click
ends the selection (the window's title then begins with "Select", or "Seleziona"). In the agent that stops whichever
thread prints next:

- the connection's thread, at "[agent] new job ...": on 2026-12-09 a job approved by email waited until the operator
  pressed Enter in the agent window;
- the job's thread in the middle of a run, in the motion loop: no check for a robot error, the timeout or Ctrl+C,
  and the arm stays enabled after its motion until the selection ends.

`disable_quick_edit` turns QuickEdit off in the agent's window while the agent runs; `restore_mode` turns it back on
when it stops. Typing is unaffected (ENABLE <code>, Ctrl+C). A selection started on purpose (window menu, Edit, Mark)
still pauses the window: press Esc.
"""
from __future__ import annotations

import os
from typing import Optional, Tuple

STD_INPUT_HANDLE = -10
ENABLE_QUICK_EDIT_MODE = 0x0040
ENABLE_EXTENDED_FLAGS = 0x0080      # must be set for a change to QuickEdit to take effect

WARNING = ("WARNING: could not turn off mouse selection (QuickEdit) in this window: do not click in it. If its title "
           "begins with \"Select\" (or \"Seleziona\"), press Esc: until then the agent is paused.")


class Win32Console:
    """The console input buffer of this process, through kernel32 (Windows only)."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self._ctypes, self._wintypes = ctypes, wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)      # our own handle: no change to ctypes.windll's
        k.GetStdHandle.restype = wintypes.HANDLE
        k.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k.GetConsoleMode.restype = wintypes.BOOL
        k.SetConsoleMode.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        k.SetConsoleMode.restype = wintypes.BOOL
        self._k = k
        self._handle = k.GetStdHandle(STD_INPUT_HANDLE)

    def get_mode(self) -> Optional[int]:
        """The input mode, or None when stdin is not a console (redirected, or no console)."""
        mode = self._wintypes.DWORD()
        if not self._k.GetConsoleMode(self._handle, self._ctypes.byref(mode)):
            return None
        return mode.value

    def set_mode(self, mode: int) -> bool:
        return bool(self._k.SetConsoleMode(self._handle, mode))


def _console(console):
    if console is not None:
        return console
    if os.name != "nt":
        return None
    try:
        return Win32Console()
    except (OSError, AttributeError, ValueError):
        return None


def disable_quick_edit(console=None) -> Tuple[Optional[int], str]:
    """Turn QuickEdit off in this process's console. Returns (previous_mode, message):

    - previous_mode: the mode to give back to `restore_mode`, or None when nothing was changed;
    - message: one line for the window, or '' when there is nothing to say (not Windows, stdin not a console,
      QuickEdit already off).

    Never raises: the agent must start even where this cannot be done."""
    try:
        c = _console(console)
        if c is None:
            return None, ""
        old = c.get_mode()
        if old is None or not old & ENABLE_QUICK_EDIT_MODE:
            return None, ""
        if not c.set_mode((old | ENABLE_EXTENDED_FLAGS) & ~ENABLE_QUICK_EDIT_MODE):
            return None, WARNING
        return old, "Mouse selection (QuickEdit) is off in this window while the agent runs: a click cannot pause it."
    except Exception:  # noqa: BLE001
        return None, WARNING


def restore_mode(previous: Optional[int], console=None) -> None:
    """Give the console back the mode `disable_quick_edit` found (nothing when it changed nothing). Never raises."""
    if previous is None:
        return
    try:
        c = _console(console)
        if c is not None:
            c.set_mode(previous)
    except Exception:  # noqa: BLE001
        pass
