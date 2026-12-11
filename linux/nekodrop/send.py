# SPDX-License-Identifier: GPL-2.0-only
"""Find a receiver and send to it.

The engine already knows how: it browses mDNS, asks each receiver for its
name and uploads once the owner accepts. What the CLI adds is the order of
operations and a readable outcome:

    look -> wait for a "peer" event -> send to that peer id -> report the
    terminal "send" state (sent / declined / refused / failed)

Keeping it in its own module (rather than inline in the CLI) means the same
code serves `nekodrop send` and, later, the tray's "send these files"
action.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import engine

#: A send that has not even found a device this long after the user asked is
#: reported as "no receiver"; the engine's own search window is separate.
LOOK_SECONDS = 30.0
#: Waiting for the owner to accept counts against this, like the engine's 90 s.
FINISH_SECONDS = 300.0

TERMINAL = {"sent", "declined", "refused", "failed", "cancelled"}


@dataclass
class Outcome:
    state: str
    detail: str = ""
    peer: str = ""

    @property
    def ok(self) -> bool:
        return self.state == "sent"

    def describe(self) -> str:
        text = self.state
        if self.detail:
            text += f" — {self.detail}"
        return text


class Sender:
    """One send request, from "look" to a terminal state."""

    def __init__(self, engine_: engine.Engine, files: list[str],
                 wanted: str = "", look_seconds: float = LOOK_SECONDS,
                 finish_seconds: float = FINISH_SECONDS,
                 on_peer: Callable[[dict], None] | None = None,
                 on_progress: Callable[[dict], None] | None = None):
        self.engine = engine_
        self.files = files
        self.wanted = wanted
        self.look_seconds = look_seconds
        self.finish_seconds = finish_seconds
        self.on_peer = on_peer
        self.on_progress = on_progress
        self.done = threading.Event()
        self.outcome = Outcome("looking")
        self._peer: str | None = None
        self._key = f"send-{int(time.time() * 1000)}"
        self._started = time.monotonic()
        self._seen = False

    def handle(self, event: dict) -> None:
        kind = event.get("event")
        if kind == "peer" and self._peer is None:
            name = str(event.get("name") or "")
            if self.wanted and self.wanted.lower() not in name.lower():
                return
            self._seen = True
            self._peer = str(event.get("id"))
            if self.on_peer is not None:
                self.on_peer(event)
            logging.info("sending to %s", name)
            self.engine.transfer(self._key, self._peer, self.files)
        elif kind == "send" and event.get("id") == self._key:
            state = str(event.get("state"))
            if self.on_progress is not None:
                self.on_progress(event)
            if state in TERMINAL:
                self.outcome = Outcome(state, str(event.get("reason") or
                                                 event.get("detail") or ""),
                                       self._peer or "")
                self.done.set()
        elif kind == "engine-exited" and not self.done.is_set():
            self.outcome = Outcome("failed", self.engine.last_error or "the engine exited")
            self.done.set()

    def wait(self) -> Outcome:
        """Run the search and block until there is an outcome."""
        self.engine.look(True)
        look_deadline = self._started + self.look_seconds
        while not self.done.is_set():
            now = time.monotonic()
            if not self._seen and now >= look_deadline:
                self.outcome = Outcome("no_receiver")
                self.engine.look(False)
                break
            if now - self._started >= self.finish_seconds:
                self.outcome = Outcome("timeout", "the transfer did not finish")
                break
            self.done.wait(0.2)
        return self.outcome


def check_files(names: list[str]) -> tuple[list[str], list[str]]:
    """Split names into existing files and the ones that do not exist."""
    existing, missing = [], []
    for name in names:
        path = Path(name).expanduser()
        try:
            path = path.resolve()
        except OSError:
            # A broken symlink or an unreadable parent: report the name the
            # user typed, not a half-resolved path.
            missing.append(name)
            continue
        if path.is_file():
            existing.append(str(path))
        else:
            missing.append(name)
    return existing, missing
