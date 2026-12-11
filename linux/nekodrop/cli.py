# SPDX-License-Identifier: GPL-2.0-only
"""``nekodrop``: the command line, and the one entry point every install uses.

The same program is started by a bare checkout (``./nekodrop`` or
``python3 -m nekodrop``), by ``pipx``/pip, by a ``.deb``'s ``/usr/bin``
symlink, by the AppImage's ``AppRun`` and by the portable bundle. It decides
nothing about where it lives — :mod:`nekodrop.paths` does that — so adding an
install kind never means adding a code path here.

Commands, deliberately small:

    nekodrop doctor            what works on this machine, and why not
    nekodrop run               the receiver plus a tray icon (the normal mode)
    nekodrop receive           the receiver in the foreground, no tray
    nekodrop send FILE...      find an iPhone/Mac and send to it
    nekodrop settings          show or change settings
    nekodrop paths             every directory, for bug reports
    nekodrop version
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import sys
import threading
import time
from pathlib import Path

from . import __version__, awdl, config, engine, host, paths, privileges


# --------------------------------------------------------------------------
# Logging
# --------------------------------------------------------------------------

def setup_logging(verbose: bool, to_file: bool, layout: paths.Layout | None = None) -> Path | None:
    level = logging.DEBUG if verbose else logging.INFO
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stderr)]
    log_path = None
    if to_file:
        layout = layout or paths.resolve()
        layout.state.mkdir(parents=True, exist_ok=True, mode=0o700)
        log_path = layout.state / "nekodrop.log"
        # Keep one previous run: an engine restart appends, a new session rotates.
        try:
            if log_path.stat().st_size > 4 * 1024 * 1024:
                log_path.replace(log_path.with_suffix(".log.1"))
        except OSError:
            pass
        handlers.append(logging.FileHandler(log_path, encoding="utf-8"))
    logging.basicConfig(level=level, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    return log_path


# --------------------------------------------------------------------------
# doctor
# --------------------------------------------------------------------------

def _mark(ok: bool) -> str:
    return "ok  " if ok else "FAIL"


def doctor(args: argparse.Namespace) -> int:
    layout = paths.resolve()
    settings = config.Settings.load()
    environment = host.probe(settings.interface or None)
    engine_info = engine.describe(engine.Engine(layout), settings)
    owl = awdl.Awdl(settings.owl, settings.interface, settings.awdl_interface,
                    layout=layout)
    owl_state = owl.preflight()

    lines: list[str] = []
    add = lines.append
    add(f"nekodrop {__version__} on Linux ({environment.kernel})")
    add(f"install kind: {layout.kind}  ({layout.root})")
    add("")
    add("Python")
    add(f"  {_mark(bool(environment.python))} {environment.python} "
        f"({environment.python_version})")
    add("AirDrop engine")
    if engine_info["ok"]:
        add(f"  ok   {engine_info['entry']}")
        add(f"       runs with {engine_info['python']}")
    else:
        add(f"  FAIL {engine_info['detail']}")
    add("AWDL daemon (OWL)")
    binary = owl.resolve()
    add(f"  {_mark(binary is not None)} {binary or 'owl not found (scripts/build-owl.sh)'}")
    if environment.wifi:
        for interface in environment.wifi:
            monitor, why = host.monitor_capable(interface.name)
            add(f"  {_mark(monitor)} {interface.name}: {why}")
    else:
        add("  FAIL no wireless interface")
    add("  {0} {1}".format(_mark(bool(environment.tun[0])), environment.tun[1]))
    allowed, why = environment.privileges
    if not allowed and privileges.service_available():
        add(f"  ok   {why}; {privileges.SERVICE} will run OWL instead")
    else:
        add("  {0} {1}".format(_mark(bool(allowed)), why))
    if owl_state.detail and owl_state.detail != "ready":
        add(f"       {owl_state.detail}")
    add("Bluetooth beacon")
    blue = environment.bluetooth
    if blue is None or not blue.available:
        add(f"  warn {blue.detail if blue else 'not probed'}")
        add("       AirDrop still works while the iPhone's share sheet is open")
    else:
        add(f"  ok   {blue.detail}")
        add(f"  {'ok  ' if blue.advertising else 'warn'} "
            f"{'LE advertising works' if blue.advertising else 'LE advertising not confirmed'}")
    add("Desktop")
    add(f"  {'ok  ' if environment.notifications else 'warn'} notifications")
    add(f"  {'ok  ' if environment.tray else 'warn'} tray icon (AppIndicator)")
    add("")
    add(f"AirDrop ready: {'yes' if environment.can_airdrop else 'no — see the rows marked FAIL above'}")
    text = "\n".join(lines)
    if args.json:
        print(json.dumps({
            "version": __version__,
            "layout": layout.description(),
            "environment": {
                "python": environment.python,
                "python_version": environment.python_version,
                "kernel": environment.kernel,
                "can_airdrop": environment.can_airdrop,
                "monitor": environment.monitor,
                "tun": environment.tun,
                "privileges": environment.privileges,
                "bluetooth": (blue.__dict__ if blue else None),
                "notifications": environment.notifications,
                "tray": environment.tray,
                "wifi": [i.name for i in environment.wifi],
            },
            "engine": engine_info,
            "owl": owl_state.__dict__,
        }, indent=2, ensure_ascii=False))
    else:
        print(text)
    return 0 if environment.can_airdrop and engine_info["ok"] else 1


# --------------------------------------------------------------------------
# run / receive
# --------------------------------------------------------------------------

class Session:
    """The receiver: OWL, the engine, and the tray icon when there is one.

    Kept separate from the CLI so the tests and a future UI can drive it
    without a terminal. Engine events are turned into desktop notifications
    and tray state here, not in the engine wrapper.
    """

    def __init__(self, settings: config.Settings, layout: paths.Layout | None = None,
                 notify: bool = True):
        self.layout = layout or paths.resolve()
        self.settings = settings
        self.notify = notify and settings.notifications
        self.awdl = awdl.Awdl(settings.owl, settings.interface, settings.awdl_interface,
                              log_path=self.layout.state / "owl.log",
                              layout=self.layout)
        self.supervisor = awdl.AwdlSupervisor(self.awdl)
        self.engine = engine.Engine(self.layout, on_event=self._on_event)
        self.tray = None
        self.running = threading.Event()
        self.peers: dict[str, dict] = {}
        self.incoming: dict[str, dict] = {}
        self._stop = threading.Event()
        self.last_error = ""

    # -- lifecycle ---------------------------------------------------------
    def start(self) -> None:
        self.settings.folder.mkdir(parents=True, exist_ok=True)
        if not self.settings.service_id:
            # One mDNS instance across engine restarts, as on Windows.
            self.settings.service_id = os.urandom(6).hex()
            self.settings.save()
        state = self.awdl.start()
        if not state.running:
            raise SystemExit(f"AWDL did not start: {state.detail}")
        self.supervisor.start()
        self.engine.start(self.settings)
        self._start_tray()
        self.running.set()

    def _start_tray(self) -> None:
        from . import ui

        self.tray = ui.Tray(self)
        if not self.tray.start():
            logging.info("no tray icon; the receiver keeps running (Ctrl+C stops it)")
            self.tray = None

    def stop(self) -> None:
        self._stop.set()
        try:
            self.engine.stop()
        finally:
            self.supervisor.stop()
            if self.tray is not None:
                self.tray.stop()
                self.tray = None
        self.running.clear()

    def wait(self) -> None:
        """Block until SIGINT/SIGTERM (or a tray Quit)."""
        while not self._stop.wait(0.5):
            if not self.interactive and not self.engine.running():
                # A daemon that lost its engine would otherwise idle forever.
                self.last_error = self.engine.last_error or "the engine stopped"
                self._stop.set()

    interactive = True

    # -- user actions ------------------------------------------------------
    def look(self, on: bool) -> None:
        if on and not self.engine.running():
            self.engine.start(self.settings)
        self.engine.look(on)

    def answer(self, key: str, accept: bool) -> None:
        self.engine.answer(key, accept)

    # -- engine events -----------------------------------------------------
    def _on_event(self, event: dict) -> None:
        kind = event.get("event")
        logging.debug("event: %s", event)
        if kind == "peer":
            self.peers[str(event.get("id"))] = event
        elif kind == "peer_gone":
            self.peers.pop(str(event.get("id")), None)
        elif kind == "asked":
            self.incoming[str(event.get("id"))] = event
            files = event.get("files") or []
            names = ", ".join(str(f.get("name")) for f in files[:3])
            self._notify("Incoming AirDrop",
                         f"{event.get('sender') or 'A device'} wants to send "
                         f"{len(files)} file(s): {names}")
        elif kind == "stored":
            self.incoming.pop(str(event.get("id")), None)
            names = event.get("names") or []
            self._notify("AirDrop received",
                         f"{len(names)} file(s) in {event.get('folder')}")
        elif kind == "sent":
            self._notify("AirDrop sent", "The transfer finished")
        elif kind == "lost":
            self.incoming.pop(str(event.get("id")), None)
            self._notify("AirDrop failed", str(event.get("reason") or "transfer failed"))
        elif kind == "fatal":
            self.last_error = str(event.get("detail") or event.get("reason") or "")
            self._notify("nekodrop cannot receive", self.last_error)
        elif kind == "engine-exited":
            code = event.get("code")
            if not self._stop.is_set() and code not in (0, None):
                self.last_error = str(event.get("error") or f"engine exited ({code})")
                self._notify("nekodrop engine stopped", self.last_error)

    def _notify(self, title: str, body: str) -> None:
        if not self.notify:
            return
        from . import ui

        ui.notify(title, body)


def _session_from_args(args: argparse.Namespace) -> Session:
    settings = config.Settings.load()
    if getattr(args, "interface", None):
        settings.interface = args.interface
    if getattr(args, "folder", None):
        settings.save_folder = str(Path(args.folder).expanduser().resolve())
    if getattr(args, "name", None):
        settings.device_name = args.name
    return Session(settings)


def run(args: argparse.Namespace) -> int:
    session = _session_from_args(args)
    stop = threading.Event()

    def on_signal(signum, _frame):
        logging.info("signal %s: stopping", signum)
        session._stop.set()

    signal.signal(signal.SIGINT, on_signal)
    signal.signal(signal.SIGTERM, on_signal)
    try:
        session.start()
    except SystemExit as error:
        print(str(error), file=sys.stderr)
        return 1
    print(f"nekodrop {__version__}: receiving as {session.settings.name!r} "
          f"into {session.settings.folder}")
    print("press Ctrl+C to stop")
    try:
        session.wait()
    finally:
        session.stop()
    if session.last_error:
        print(f"nekodrop: {session.last_error}", file=sys.stderr)
        return 1
    return 0


def receive(args: argparse.Namespace) -> int:
    return run(args)


# --------------------------------------------------------------------------
# send
# --------------------------------------------------------------------------

def send(args: argparse.Namespace) -> int:
    from . import send as send_module

    files, missing = send_module.check_files(args.files)
    if missing:
        print("not a file: " + ", ".join(missing), file=sys.stderr)
        return 2
    settings = config.Settings.load()
    if getattr(args, "interface", None):
        settings.interface = args.interface
    layout = paths.resolve()
    session = Session(settings, layout, notify=False)
    try:
        session.awdl.start()
        session.supervisor.start()
        session.engine.start(settings)
        transfer = send_module.Sender(
            session.engine, files, wanted=args.to or "",
            look_seconds=args.search, finish_seconds=args.wait,
            on_peer=lambda event: print(f"found {event.get('name')}"),
            on_progress=lambda event: print(f"  {event.get('state')} "
                                            f"{event.get('done') or 0}/{event.get('total') or '?'}",
                                            flush=True),
        )
        original = session.engine.on_event

        def handler(event: dict) -> None:
            original(event)
            transfer.handle(event)

        session.engine.on_event = handler
        print(f"looking for a receiver for up to {args.search:g} s...")
        outcome = transfer.wait()
        if outcome.state == "no_receiver":
            print("no receiver found: set the phone's AirDrop to \"Everyone for 10 Minutes\" "
                  "and keep its screen on", file=sys.stderr)
        else:
            print(outcome.describe(), file=sys.stderr if not outcome.ok else sys.stdout)
        return 0 if outcome.ok else 1
    finally:
        session.stop()


# --------------------------------------------------------------------------
# settings / paths / version
# --------------------------------------------------------------------------

def settings_command(args: argparse.Namespace) -> int:
    settings = config.Settings.load()
    if args.set:
        changed = 0
        for assignment in args.set:
            key, _, value = assignment.partition("=")
            key = key.strip().replace("-", "_")
            if not hasattr(settings, key) or key == "extra":
                print(f"unknown setting: {key}", file=sys.stderr)
                return 2
            current = getattr(settings, key)
            if isinstance(current, bool):
                parsed: object = value.strip().lower() in ("1", "true", "yes", "on")
            elif isinstance(current, int):
                parsed = int(value)
            else:
                parsed = value
            setattr(settings, key, parsed)
            changed += 1
        path = settings.save()
        print(f"saved {changed} setting(s) to {path}")
    if args.json:
        from dataclasses import asdict

        print(json.dumps(asdict(settings), indent=2, ensure_ascii=False))
        return 0
    path = paths.user_config_path()
    print(f"# {path}")
    from dataclasses import asdict

    for key, value in asdict(settings).items():
        if key == "extra":
            continue
        print(f"{key} = {value!r}")
    return 0


def paths_command(_args: argparse.Namespace) -> int:
    layout = paths.resolve()
    for key, value in layout.description().items():
        print(f"{key:10} {value}")
    return 0


def version_command(_args: argparse.Namespace) -> int:
    print(f"nekodrop {__version__}")
    return 0


# --------------------------------------------------------------------------
# argument parsing
# --------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="nekodrop",
        description="AirDrop for Linux, through the built-in Wi-Fi card.",
    )
    parser.add_argument("--verbose", "-v", action="store_true", help="debug logging")
    parser.add_argument("--version", action="version", version=f"nekodrop {__version__}")
    sub = parser.add_subparsers(dest="command")

    p = sub.add_parser("doctor", help="check what this machine supports")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=doctor)

    for name, function, help_text in (
        ("run", run, "receiver plus tray icon"),
        ("receive", receive, "receiver in the foreground"),
    ):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("--interface", help="wireless interface to give to OWL")
        p.add_argument("--folder", help="where to store what arrives")
        p.add_argument("--name", help="the name Apple devices see")
        p.set_defaults(func=function)

    p = sub.add_parser("send", help="send files to a nearby iPhone or Mac")
    p.add_argument("files", nargs="+")
    p.add_argument("--to", help="part of the receiver's name, when several answer")
    p.add_argument("--search", type=float, default=30.0,
                   help="seconds to look for a receiver")
    p.add_argument("--wait", type=float, default=300.0,
                   help="seconds to wait for the whole transfer")
    p.add_argument("--interface", help="wireless interface to give to OWL")
    p.set_defaults(func=send)

    p = sub.add_parser("settings", help="show or change settings")
    p.add_argument("--set", action="append", metavar="KEY=VALUE")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=settings_command)

    p = sub.add_parser("paths", help="print every directory used")
    p.set_defaults(func=paths_command)

    p = sub.add_parser("version", help="print the version")
    p.set_defaults(func=version_command)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        # No subcommand: behave like `run`, the way a tray program would.
        args = parser.parse_args(["run", *(argv or [])])
    layout = paths.ensure_dirs(paths.resolve())
    log_path = setup_logging(args.verbose, config.Settings.load().log_to_file, layout)
    if log_path is not None:
        logging.debug("logging to %s", log_path)
    try:
        return int(args.func(args))
    except KeyboardInterrupt:
        return 130
    except engine.EngineError as error:
        print(f"nekodrop: {error}", file=sys.stderr)
        return 1
    except SystemExit as error:
        if isinstance(error.code, str):
            print(f"nekodrop: {error.code}", file=sys.stderr)
            return 1
        raise


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
