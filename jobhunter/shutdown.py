"""Quitting the app: one in-memory "stop now" flag, and a count of emails being sent.

When you quit, STOP is set. Everything that already checks the tray's Pause (between jobs, between fetched sources,
and every half second while a letter streams in from Ollama) checks STOP too, so background work stops within a
second or two and leaves each job in a state the next start picks up again. Nothing is written to disk: the next
start is not paused.

An email being sent is never cut off: the app waits for sending() blocks to finish before it force-closes, so a
message can't go out without the app recording that it went.
"""
from __future__ import annotations

import threading
import time
from contextlib import contextmanager

STOP = threading.Event()
_lock = threading.Lock()
_sending = 0


def stopping() -> bool:
    return STOP.is_set()


@contextmanager
def sending():
    """Wrap an email send (and recording it): quitting waits for this block instead of cutting it off."""
    global _sending
    with _lock:
        _sending += 1
    try:
        yield
    finally:
        with _lock:
            _sending -= 1


_running: dict[str, str] = {}


def task_started(key: str, name: str) -> None:
    with _lock:
        _running[key] = name


def task_ended(key: str) -> None:
    with _lock:
        _running.pop(key, None)


def running() -> list[str]:
    """Names of the background tasks running right now (fetch, letters, backup...)."""
    with _lock:
        return sorted(set(_running.values()))


def sends_in_progress() -> int:
    with _lock:
        return _sending


class Countdown:
    """How long quitting waits: `grace` seconds for background work to stop on its own, longer only while an email
    is being sent (at most `send_cap` seconds in all). quit_now() skips the rest of the grace, never a send."""

    def __init__(self, grace: float = 10.0, send_cap: float = 90.0, clock=time.monotonic):
        self.clock = clock
        self.start = clock()
        self.grace = float(grace)
        self.send_cap = float(send_cap)
        self.now_pressed = False

    def quit_now(self) -> None:
        self.now_pressed = True

    def remaining(self) -> int:
        """Whole seconds left of the grace period (what the Stopping window shows)."""
        if self.now_pressed:
            return 0
        return max(0, int(round(self.grace - (self.clock() - self.start) + 0.49)))

    def over(self, busy: bool, sends: int) -> bool:
        """True when quitting should go ahead: nothing is running, or the time is up (and no email is being sent)."""
        elapsed = self.clock() - self.start
        if sends and elapsed < self.send_cap:
            return False
        if not busy:
            return True
        return self.now_pressed or elapsed >= self.grace
