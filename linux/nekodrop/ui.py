# SPDX-License-Identifier: GPL-2.0-only
"""The desktop side: a tray icon, a menu and notifications.

Linux desktops disagree about trays (GNOME needs an extension, KDE and Xfce
have one built in), so everything here is optional and every failure falls
back to the terminal: the receiver keeps running without a tray or a
notification daemon. That is the difference between a port that only works on
one distribution and one that works on a machine with nothing installed.

The tray uses AppIndicator through PyGObject when it is present. The menu is
built from the same `Session` object the CLI owns, so a click and a keypress
take the same path.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
import threading
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .cli import Session


def notify(title: str, body: str, timeout_ms: int = 8000) -> bool:
    """A desktop notification, through notify-send when it exists.

    notify-send is part of libnotify and speaks the same D-Bus interface the
    original Windows toast did; it also works from inside a Flatpak or an
    AppImage when the session bus is reachable.
    """
    if shutil.which("notify-send") is None:
        return False
    try:
        done = subprocess.run(
            ["notify-send", "--app-name=nekodrop", "--icon=nekodrop",
             f"--expire-time={timeout_ms}", title, body],
            capture_output=True, text=True, timeout=5,
        )
        return done.returncode == 0
    except (OSError, subprocess.TimeoutExpired) as error:
        logging.debug("notify-send failed: %s", error)
        return False


def _icon_path() -> str:
    """An icon name, not a file: every theme has one, and a bundled AppImage
    carries its own copy under a name the theme lookup finds."""
    return "nekodrop"


class Tray:
    """A status icon with the receiver's menu.

    ``start()`` returns False when this desktop has no tray: no PyGObject, no
    AppIndicator typelib, or no D-Bus session. The caller then keeps running
    headless; nothing else changes.
    """

    def __init__(self, session: "Session"):
        self.session = session
        self._indicator = None
        self._mainloop = None
        self._thread: threading.Thread | None = None

    def start(self) -> bool:
        try:
            import gi

            gi.require_version("Gtk", "3.0")
        except (ImportError, ValueError):
            logging.info("PyGObject/GTK 3 not available: no tray icon")
            return False
        namespace = None
        for candidate, version in (("AyatanaAppIndicator3", "0.1"), ("AppIndicator3", "0.1")):
            try:
                gi.require_version(candidate, version)
                namespace = candidate
                break
            except ValueError:
                continue
        if namespace is None:
            logging.info("no AppIndicator typelib: no tray icon")
            return False
        try:
            from gi.repository import GLib, Gtk

            indicator_module = __import__("gi.repository", fromlist=[namespace])
            Indicator = getattr(indicator_module, namespace).Indicator
            IndicatorCategory = getattr(indicator_module, namespace).IndicatorCategory
            indicator = Indicator.new(
                "nekodrop", _icon_path(), IndicatorCategory.APPLICATION_STATUS)
            indicator.set_status(Indicator.APPLICATION_STATUS_ACTIVE)
            indicator.set_menu(self._menu(Gtk))
            self._indicator = indicator
            self._mainloop = GLib.MainLoop()
        except Exception as error:  # noqa: BLE001 - any typelib problem means "no tray"
            logging.info("tray icon could not start: %s", error)
            return False
        self._thread = threading.Thread(target=self._mainloop.run, name="tray", daemon=True)
        self._thread.start()
        return True

    def _menu(self, Gtk):
        session = self.session
        menu = Gtk.Menu()

        def item(label: str, callback) -> None:
            entry = Gtk.MenuItem.new_with_label(label)
            entry.connect("activate", lambda _widget: callback())
            entry.show()
            menu.append(entry)

        def separator() -> None:
            entry = Gtk.SeparatorMenuItem()
            entry.show()
            menu.append(entry)

        item(f"nekodrop — receiving as {session.settings.name}", lambda: None)
        separator()
        state = {"looking": False}

        def look_toggle() -> None:
            state["looking"] = not state["looking"]
            session.look(state["looking"])

        item("Look for devices", look_toggle)
        item("Open the receive folder", lambda: open_folder(session.settings.folder))
        item("Settings…", lambda: open_terminal_settings())
        separator()
        item("Quit", lambda: self._quit())
        return menu

    def _quit(self) -> None:
        if self._mainloop is not None:
            self._mainloop.quit()
        self.session._stop.set()

    def stop(self) -> None:
        if self._mainloop is not None:
            self._mainloop.quit()
        if self._indicator is not None:
            try:
                self._indicator.set_status(0)  # PASSIVE
            except Exception:  # noqa: BLE001
                pass
        self._indicator = None
        self._mainloop = None


def open_folder(path) -> bool:
    """Open a folder in the desktop's file manager."""
    opener = shutil.which("xdg-open")
    if opener is None:
        return False
    try:
        subprocess.Popen([opener, str(path)], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
        return True
    except OSError:
        return False


def open_terminal_settings() -> bool:
    """Settings are edited with `nekodrop settings --set key=value`.

    A GUI settings window is deliberately not part of this first port: it
    would be the one large piece of duplicated UI, and the values it edits
    are the same nine the CLI already takes.
    """
    terminal = next((shutil.which(name) for name in
                     ("x-terminal-emulator", "gnome-terminal", "konsole", "xterm")
                     if shutil.which(name)), None)
    if terminal is None:
        return False
    command = [terminal, "-e", "sh", "-c",
               "nekodrop settings; echo; read -r -p 'press Enter to close' _"]
    try:
        subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except OSError:
        return False
