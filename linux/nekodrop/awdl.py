# SPDX-License-Identifier: GPL-2.0-only
"""The AWDL link: OWL running as its own process.

On Windows nekodrop ships its own AWDL daemon (``awdld``, OWL behind a Windows
I/O layer) because no Linux-like monitor-mode/injection stack exists there.
On Linux that layer already exists, and OWL's own daemon is the same code the
Windows daemon was derived from:

    owl -i wlan0 -c 44 -h awdl0

It takes the wireless interface into active monitor mode, joins an AWDL
channel, synchronises with nearby Apple devices and creates a TAP interface
(``awdl0``) carrying IPv6 between them. The AirDrop engine then binds to that
interface, exactly as it does with ``awdld`` on Windows, so nothing above this
module knows which daemon is running.

This module owns exactly that process: find the binary, refuse to start with a
useful reason, start it, watch it, stop it. It never re-implements nl80211.
"""

from __future__ import annotations

import logging
import os
import shutil
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from . import host, paths, privileges

PROGRAM = "nekodrop"

# OWL's three AWDL channels, in the order the project recommends them: 6 is
# the social channel, 44/149 the 5 GHz ones. A card that cannot do one may do
# another, so the daemon is restarted on the next when bring-up fails.
CHANNELS = (6, 44, 149)
START_GRACE_SECONDS = 6.0


@dataclass
class AwdlState:
    running: bool = False
    channel: int | None = None
    interface: str = ""
    detail: str = ""
    pid: int | None = None
    #: "direct" (OWL is our child) or "service" (systemd runs it for us).
    owner: str = ""


class Awdl:
    """One OWL process, plus the bookkeeping to restart it."""

    def __init__(self, command: str = "", interface: str = "", awdl_name: str = "awdl0",
                 channels: tuple[int, ...] = CHANNELS, log_path: Path | None = None,
                 layout: paths.Layout | None = None):
        self.command = command or "owl"
        self.layout = layout
        self.interface = interface
        self.awdl_name = awdl_name
        self.channels = channels
        self.log_path = log_path
        self.process: subprocess.Popen[bytes] | None = None
        self.channel: int | None = None
        self.detail = ""
        self._lock = threading.Lock()
        self._log = None
        self.access: privileges.CardAccess | None = None
        self.owner = ""

    # -- discovery ---------------------------------------------------------
    def resolve(self) -> str | None:
        """The daemon binary: the setting, a copy beside the program, then $PATH.

        A git checkout keeps it in ``build/owl/``; a distribution package in
        ``libexec/nekodrop``; an AppImage beside ``nekodrop``. Checking all
        three here is what lets one client binary work with every install.
        """
        if self.command:
            path = Path(self.command).expanduser()
            if path.is_file():
                return str(path)
        layout = self.layout or paths.resolve()
        candidates = [
            layout.root / "build" / "owl" / "owl",
            # A packaged tree (deb, AppImage, portable bundle) keeps OWL in
            # libexec; the AppImage mounts its root at $APPDIR/usr.
            layout.libexec / "owl",
            layout.root / "usr" / "libexec" / PROGRAM / "owl",
            layout.root / "libexec" / PROGRAM / "owl",
            layout.root / "build" / "owl" / "awdld",
            layout.libexec / "owl",
            layout.libexec / "awdld",
            layout.libexec / "bin" / "owl",
            layout.root / "owl",
            layout.root / "awdld",
        ]
        for candidate in candidates:
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate)
        for name in ("owl", "awdld"):
            found = shutil.which(name)
            if found:
                return found
        return None

    def command_line(self, channel: int) -> list[str]:
        binary = self.resolve()
        if binary is None:
            raise FileNotFoundError("owl is not installed (build it with scripts/build-owl.sh)")
        interface = self.interface or (host.wifi_interfaces()[0].name
                                       if host.wifi_interfaces() else "")
        if not interface:
            raise FileNotFoundError("no wireless interface to give to OWL")
        return [binary, "-i", interface, "-c", str(channel), "-h", self.awdl_name]

    # -- lifecycle ---------------------------------------------------------
    def preflight(self) -> AwdlState:
        """Everything that must be true before the first start, as text."""
        binary = self.resolve()
        if binary is None:
            return AwdlState(False, detail="owl not found: run scripts/build-owl.sh "
                                           "or install the owl package")
        interfaces = host.wifi_interfaces()
        if not interfaces:
            return AwdlState(False, detail="no wireless interface")
        interface = self.interface or interfaces[0].name
        ok, why = host.monitor_capable(interface)
        if not ok:
            return AwdlState(False, interface=interface, detail=why)
        ok, why = host.tun_available()
        if not ok:
            return AwdlState(False, interface=interface, detail=why)
        allowed, why = host.capabilities()
        if not allowed and not privileges.service_available():
            return AwdlState(False, interface=interface,
                             detail=f"{why}: run `sudo nekodrop run`, or install the package "
                                    f"(it provides {privileges.SERVICE})")
        return AwdlState(False, interface=interface, detail="ready")

    def start(self) -> AwdlState:
        """Start OWL, trying each channel until one comes up.

        The lock guards the fields, not the wait: a failed channel calls
        stop(), which takes the same lock, so holding it across the bring-up
        check would deadlock the first time a card refused a channel.
        """
        with self._lock:
            if self.process is not None and self.process.poll() is None:
                return AwdlState(True, self.channel, self.interface, self.detail,
                                 self.process.pid)
            if self.owner == "service" and privileges.service_active():
                return AwdlState(True, self.channel, self.interface, self.detail,
                                 None, "service")
            access = privileges.acquire()
            self.access = access
            if not access.ok:
                return AwdlState(False, detail=access.detail)
            if access.kind == "service":
                self.owner = "service"
                self.detail = f"awdl0 from {privileges.SERVICE}"
                return AwdlState(True, None, self.interface, self.detail, None, "service")
            self.owner = "direct"
        last = ""
        for channel in self.channels:
            state = self._start_one(channel)
            if state.running:
                return state
            last = state.detail
        with self._lock:
            self._release_access()
        return AwdlState(False, None, self.interface, last)

    def _start_one(self, channel: int) -> AwdlState:
        try:
            argv = self.command_line(channel)
        except FileNotFoundError as error:
            return AwdlState(False, detail=str(error))
        self._open_log()
        logging.info("starting AWDL: %s", " ".join(argv))
        try:
            # stderr carries OWL's log and is the only way to tell a failed
            # bring-up from a slow one; stdout has the banner and nothing else.
            self.process = subprocess.Popen(
                argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=self._log or subprocess.PIPE,
                start_new_session=True,
            )
        except OSError as error:
            return AwdlState(False, detail=f"could not start {argv[0]}: {error}")
        self.channel = channel
        deadline = time.monotonic() + START_GRACE_SECONDS
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                break
            if host.awdl_interface() is not None:
                self.detail = f"awdl up on channel {channel}"
                return AwdlState(True, channel, self.interface, self.detail,
                                 self.process.pid, "direct")
            time.sleep(0.2)
        # It either died (no monitor mode, card busy) or never made the TAP.
        text = self._recent_log()
        self.stop()
        self.detail = (f"channel {channel}: " +
                       (text.strip().splitlines()[-1] if text.strip() else
                        "awdl0 did not appear"))
        return AwdlState(False, channel, self.interface, self.detail)

    def stop(self) -> None:
        """Stop OWL and give the card back.

        Only the field swap happens under the lock: waiting for a process and
        talking to systemd are slow, and a caller that asks for the state
        meanwhile must not block behind them.
        """
        with self._lock:
            process, self.process = self.process, None
            was_direct = self.owner == "direct"
            self.channel = None
        if process is not None and process.poll() is None:
            try:
                os.killpg(os.getpgid(process.pid), signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(os.getpgid(process.pid), signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    process.kill()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    logging.error("owl (pid %s) did not exit", process.pid)
        self._close_log()
        if was_direct:
            with self._lock:
                self._release_access()

    def _release_access(self) -> None:
        access, self.access = self.access, None
        self.owner = ""
        if access is not None:
            access.release()

    def restart(self) -> AwdlState:
        self.stop()
        return self.start()

    # -- health ------------------------------------------------------------
    def alive(self) -> bool:
        """Whether the AWDL link is up.

        For a service-owned link the unit is the authority: systemd restarts
        nothing here (the unit is Restart=no), so a running unit with a live
        process is exactly what `start()` promised. For a child process,
        waiting for it to exit is enough. Checking awdl0 on top of either
        would let a slow TAP creation look like a dead daemon and restart a
        healthy one.
        """
        if self.owner == "service":
            return privileges.service_active()
        return self.process is not None and self.process.poll() is None

    def status(self) -> AwdlState:
        return AwdlState(self.alive(), self.channel, self.interface, self.detail,
                         self.process.pid if self.process else None, self.owner)

    def recent_output(self) -> str:
        return self._recent_log()

    def _open_log(self) -> None:
        if self._log is not None or self.log_path is None:
            return
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log = open(self.log_path, "ab", buffering=0)

    def _close_log(self) -> None:
        if self._log is not None:
            try:
                self._log.close()
            finally:
                self._log = None

    def _recent_log(self, limit: int = 4096) -> str:
        if self.log_path is None:
            return ""
        try:
            with open(self.log_path, "rb") as handle:
                handle.seek(0, os.SEEK_END)
                size = handle.tell()
                handle.seek(max(0, size - limit))
                return handle.read().decode("utf-8", "replace")
        except OSError:
            return ""


class AwdlSupervisor:
    """Keeps OWL up while the AirDrop engine wants the link.

    OWL can die for reasons outside this process (the card is reset, the
    user's Wi-Fi tool takes the interface back, the kernel reasserts the
    regulatory domain). The Windows service has a watchdog for the same
    reasons; this is the Linux equivalent, kept small enough to read.
    """

    def __init__(self, awdl: Awdl, interval: float = 5.0):
        self.awdl = awdl
        self.interval = interval
        self._wanted = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._wanted.set()
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._run, name="awdl-watchdog",
                                            daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._wanted.clear()
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=8)
            self._thread = None
        self.awdl.stop()

    def _run(self) -> None:
        while not self._stop.is_set():
            if self._wanted.is_set() and not self.awdl.alive():
                state = self.awdl.start()
                if not state.running:
                    logging.error("AWDL is not up: %s", state.detail)
            self._stop.wait(self.interval)
