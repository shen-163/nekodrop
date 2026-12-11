# SPDX-License-Identifier: GPL-2.0-only
"""The AirDrop engine as a child process, driven by one JSON object a line.

This is the same contract the Windows client uses (``app/client/Engine.cs``):
winawdl's ``airdrop/engine.py`` reads commands on stdin and writes events on
stdout, and its Python is started with ``-u`` so nothing is buffered. Keeping
the contract identical is deliberate — the engine, and the patch that adapts
it, are shared with the Windows build, so a protocol fix lands on both.

What differs on Linux is only where things are: the Python is the system's,
the engine comes from the staged tree OWL's build produces, and stopping the
process means ending a process group (the engine starts the BlueZ beacon and
sender threads; a stray process would keep advertising).
"""

from __future__ import annotations

import json
import logging
import os
import signal
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import paths

#: How long a graceful stop waits before the process group is killed.
STOP_GRACE_SECONDS = 8.0
#: The engine's own protocol version; a mismatch means the staged tree is old.
ENGINE_PROTOCOL = 1


class EngineError(RuntimeError):
    pass


@dataclass
class EngineState:
    running: bool = False
    detail: str = ""
    pid: int | None = None


class Engine:
    """Start, talk to, and stop one engine process."""

    def __init__(self, layout: paths.Layout | None = None,
                 python: str | None = None,
                 on_event: Callable[[dict], None] | None = None,
                 on_log: Callable[[str], None] | None = None,
                 extra_arguments: list[str] | None = None):
        self.layout = layout or paths.resolve()
        self.python = python
        #: Only for tests and `nekodrop selftest`: ``--loopback --peer ...``
        #: exercises the whole engine contract without a radio.
        self.extra_arguments = list(extra_arguments or [])
        self.on_event = on_event
        self.on_log = on_log
        self.process: subprocess.Popen[str] | None = None
        self._lock = threading.Lock()
        self._reader: threading.Thread | None = None
        self._stderr_reader: threading.Thread | None = None
        self._write_lock = threading.Lock()
        self._retiring = False
        self.last_error = ""

    # -- discovery ---------------------------------------------------------
    def entry(self) -> Path:
        entry = self.layout.engine()
        if entry is None:
            searched = ", ".join(str(d) for d in self.layout.engine_dirs())
            raise EngineError(f"airdrop/engine.py not found; looked in: {searched}. "
                              "Run scripts/fetch-deps.sh and scripts/build-owl.sh, or "
                              "set NEKODROP_ENGINE_DIR")
        return entry

    def interpreter(self) -> str:
        if self.python:
            return self.python
        try:
            return paths.find_python()
        except RuntimeError as error:
            raise EngineError(str(error)) from None

    def environment(self, settings) -> dict[str, str]:
        env = dict(os.environ)
        env.update(settings.engine_environment())
        env.setdefault("PYTHONUNBUFFERED", "1")
        # OpenSSL ships with every distribution; the engine only needs it on
        # PATH. A bundled one next to the engine wins, as on Windows.
        bundled = self.entry().parent.parent / "openssl"
        if bundled.is_dir():
            env["PATH"] = str(bundled) + os.pathsep + env.get("PATH", "")
        return env

    def command_line(self, settings) -> list[str]:
        return [self.interpreter(), "-u", str(self.entry()),
                *settings.engine_arguments(), *self.extra_arguments]

    # -- lifecycle ---------------------------------------------------------
    def running(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def start(self, settings) -> EngineState:
        with self._lock:
            if self.running():
                return EngineState(True, "running", self.process.pid)
            entry = self.entry()
            argv = self.command_line(settings)
            settings.folder.mkdir(parents=True, exist_ok=True)
            logging.info("starting engine: %s", " ".join(argv))
            try:
                self.process = subprocess.Popen(
                    argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, text=True, encoding="utf-8",
                    errors="replace", bufsize=1, cwd=str(entry.parent),
                    env=self.environment(settings), start_new_session=True,
                )
            except OSError as error:
                raise EngineError(f"could not start the engine: {error}") from None
            self._retiring = False
            self.last_error = ""
            process = self.process
            self._reader = threading.Thread(target=self._read_events, args=(process,),
                                            name="engine-events", daemon=True)
            self._stderr_reader = threading.Thread(target=self._read_log, args=(process,),
                                                   name="engine-log", daemon=True)
            self._reader.start()
            self._stderr_reader.start()
            return EngineState(True, "starting", process.pid)

    def stop(self) -> bool:
        """Stop the engine and everything it started. False if it was not up."""
        with self._lock:
            process, self.process = self.process, None
            if process is None:
                return False
            self._retiring = True
            if process.stdin:
                try:
                    process.stdin.write('{"do":"quit"}\n')
                    process.stdin.flush()
                except (BrokenPipeError, ValueError, OSError):
                    pass
            try:
                process.wait(timeout=STOP_GRACE_SECONDS)
            except subprocess.TimeoutExpired:
                self._signal_group(process, signal.SIGTERM)
                try:
                    process.wait(timeout=STOP_GRACE_SECONDS)
                except subprocess.TimeoutExpired:
                    self._signal_group(process, signal.SIGKILL)
                    try:
                        process.wait(timeout=STOP_GRACE_SECONDS)
                    except subprocess.TimeoutExpired:
                        logging.error("engine %s did not exit", process.pid)
            # The reader threads own stdout/stderr and end when the pipes close.
            for stream in (process.stdin,):
                try:
                    if stream is not None:
                        stream.close()
                except OSError:
                    pass
            if self._reader is not None:
                self._reader.join(timeout=2)
            if self._stderr_reader is not None:
                self._stderr_reader.join(timeout=2)
            for stream in (process.stdout, process.stderr):
                try:
                    if stream is not None:
                        stream.close()
                except OSError:
                    pass
            self._reader = None
            self._stderr_reader = None
            self._retiring = False
            return True

    def restart(self, settings) -> EngineState:
        self.stop()
        return self.start(settings)

    @staticmethod
    def _signal_group(process: subprocess.Popen[str], signum: int) -> None:
        try:
            os.killpg(os.getpgid(process.pid), signum)
        except (ProcessLookupError, PermissionError):
            try:
                process.send_signal(signum)
            except (ProcessLookupError, OSError):
                pass

    # -- commands ----------------------------------------------------------
    def send(self, command: dict) -> bool:
        process = self.process
        if process is None or process.stdin is None or process.poll() is not None:
            return False
        line = json.dumps(command, ensure_ascii=False)
        with self._write_lock:
            try:
                process.stdin.write(line + "\n")
                process.stdin.flush()
                return True
            except (BrokenPipeError, ValueError, OSError):
                return False

    def look(self, on: bool) -> bool:
        return self.send({"do": "look", "on": bool(on)})

    def answer(self, key: str, accept: bool) -> bool:
        return self.send({"do": "answer", "id": key, "accept": bool(accept)})

    def cancel(self, key: str) -> bool:
        return self.send({"do": "cancel", "id": key})

    def transfer(self, key: str, peer: str, files: list[str]) -> bool:
        return self.send({"do": "send", "id": key, "peer": peer, "files": files})

    def apply(self, settings) -> bool:
        return self.send({
            "do": "set",
            "name": settings.name,
            "folder": str(settings.folder),
            "ask": bool(settings.ask),
        })

    # -- output ------------------------------------------------------------
    def _read_events(self, process: subprocess.Popen[str]) -> None:
        assert process.stdout is not None
        for line in process.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except ValueError:
                self._log_line(line)
                continue
            if not isinstance(event, dict):
                self._log_line(line)
                continue
            if self.on_event is not None:
                try:
                    self.on_event(event)
                except Exception:  # noqa: BLE001 - a UI callback must not kill the reader
                    logging.exception("an engine event handler failed")
            if event.get("event") == "fatal":
                self.last_error = str(event.get("detail") or event.get("reason") or "")
        code = process.poll()
        if code not in (None, 0) and not self._retiring:
            self.last_error = self.last_error or f"the engine exited with status {code}"
        if self.on_event is not None:
            self.on_event({"event": "engine-exited", "code": code,
                           "error": self.last_error})

    def _read_log(self, process: subprocess.Popen[str]) -> None:
        assert process.stderr is not None
        for line in process.stderr:
            self._log_line(line.rstrip())

    def _log_line(self, line: str) -> None:
        if not line:
            return
        logging.debug("engine: %s", line)
        if self.on_log is not None:
            try:
                self.on_log(line)
            except Exception:  # noqa: BLE001
                logging.exception("an engine log handler failed")


def describe(engine: Engine, settings) -> dict:
    """The answer of ``nekodrop doctor``'s engine section."""
    try:
        entry = engine.entry()
        interpreter = engine.interpreter()
    except EngineError as error:
        return {"ok": False, "detail": str(error)}
    return {
        "ok": True,
        "entry": str(entry),
        "python": interpreter,
        "command": engine.command_line(settings),
    }
