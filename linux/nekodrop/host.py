# SPDX-License-Identifier: GPL-2.0-only
"""What the operating system offers, in one place.

The Windows client talks to WinRT for Bluetooth, the WLAN API for Wi-Fi
profiles and Wintun for ``awdl0``. None of those exist on Linux, and none of
them need a substitute here: OWL already speaks nl80211 and TUN, and BlueZ
already speaks BLE. This module only answers "is the piece there, and which
one is it", so the rest of the program never imports a Linux-only library at
module import time.

Everything is probed with files, subprocesses and ``ctypes`` so the program
starts (and ``nekodrop doctor`` runs) on a machine with no Bluetooth, no
Wireless Extensions and no privileges.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path


def have(command: str) -> str | None:
    """The absolute path of a program, or None."""
    return shutil.which(command)


def run(argv: list[str], timeout: float = 5.0) -> tuple[int, str, str]:
    """Run a probe program; never raises for a missing program or a timeout."""
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout,
                              stdin=subprocess.DEVNULL, errors="replace")
        return done.returncode, done.stdout, done.stderr
    except FileNotFoundError:
        return 127, "", f"{argv[0]}: not found"
    except subprocess.TimeoutExpired:
        return 124, "", f"{argv[0]}: timed out after {timeout:g} s"
    except OSError as error:  # pragma: no cover - permission surprises only
        return 126, "", f"{argv[0]}: {error}"


@dataclass
class Interface:
    """One network interface, as far as AWDL cares."""

    name: str
    index: int
    kind: str = "unknown"          # "wifi", "ethernet", "loopback", "awdl", ...
    address: str | None = None     # MAC when readable
    wireless: bool = False
    monitor: bool = False


def list_interfaces() -> list[Interface]:
    """Interfaces without pyroute2: ``/sys/class/net`` is enough."""
    found: list[Interface] = []
    base = Path("/sys/class/net")
    if not base.is_dir():
        return found
    for entry in sorted(base.iterdir()):
        name = entry.name
        try:
            index = socket.if_nametoindex(name)
        except OSError:
            continue
        wireless = (entry / "wireless").exists() or (entry / "phy80211").exists()
        try:
            address = (entry / "address").read_text().strip()
        except OSError:
            address = None
        try:
            kind = (entry / "type").read_text().strip()
        except OSError:
            kind = "unknown"
        kind_name = {
            "1": "ethernet", "772": "loopback", "801": "wifi", "65534": "tun",
        }.get(kind, "unknown")
        if name == "lo":
            kind_name = "loopback"
        elif kind_name == "unknown" and wireless:
            kind_name = "wifi"
        if wireless and kind_name == "ethernet":
            # /sys/class/net/<if>/type is ARPHRD_ETHER for Wi-Fi too; the phy
            # directory is what tells them apart.
            kind_name = "wifi"
        found.append(Interface(name=name, index=index, kind=kind_name,
                               address=address, wireless=wireless))
    return found


def wifi_interfaces() -> list[Interface]:
    return [i for i in list_interfaces() if i.wireless]


def awdl_interface() -> Interface | None:
    """The interface OWL created, by its conventional name."""
    for candidate in ("awdl0", "awdl"):
        try:
            index = socket.if_nametoindex(candidate)
        except OSError:
            continue
        return Interface(name=candidate, index=index, kind="awdl")
    return None


def monitor_capable(interface: str) -> tuple[bool, str]:
    """Whether nl80211 lists ``monitor`` for the phy behind an interface."""
    iw = have("iw")
    if iw is None:
        return False, "iw(8) is not installed"
    code, out, err = run([iw, "dev", interface, "info"])
    if code != 0:
        return False, (err or out).strip() or f"iw dev {interface} info failed"
    phy = None
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("wiphy "):
            phy = line.split()[1]
    if phy is None:
        return False, f"{interface} has no wiphy"
    code, out, err = run([iw, "phy", f"phy{phy}", "info"])
    if code != 0:
        return False, (err or out).strip()
    modes: list[str] = []
    in_modes = False
    for line in out.splitlines():
        stripped = line.strip()
        if stripped.startswith("Supported interface modes"):
            in_modes = True
            continue
        if in_modes:
            if stripped.startswith("*"):
                modes.append(stripped.lstrip("* ").strip())
            elif stripped and not stripped.startswith("*"):
                break
    ok = "monitor" in modes
    return ok, ("monitor mode supported" if ok else
                f"monitor mode not in: {', '.join(modes) or 'none reported'}")


def tun_available() -> tuple[bool, str]:
    """``/dev/net/tun`` is what OWL creates awdl0 on."""
    path = Path("/dev/net/tun")
    if not path.exists():
        return False, "/dev/net/tun is missing (load the tun module)"
    if not os.access(path, os.R_OK | os.W_OK):
        return False, "/dev/net/tun is not writable by this user"
    return True, "/dev/net/tun present"


def capabilities() -> tuple[bool, str]:
    """Can this process take a Wi-Fi card (CAP_NET_ADMIN/CAP_NET_RAW)?"""
    try:
        with open("/proc/self/status", encoding="ascii", errors="replace") as status:
            for line in status:
                if line.startswith("CapEff:"):
                    mask = int(line.split()[1], 16)
                    # CAP_NET_RAW is 13, CAP_NET_ADMIN is 12.
                    missing = [name for bit, name in ((12, "CAP_NET_ADMIN"), (13, "CAP_NET_RAW"))
                               if not mask & (1 << bit)]
                    return (not missing,
                            "CAP_NET_ADMIN and CAP_NET_RAW" if not missing else
                            "missing " + ", ".join(missing))
    except OSError:
        pass
    return os.geteuid() == 0, ("root" if os.geteuid() == 0 else "not permitted to change interfaces")


@dataclass
class Bluetooth:
    """What BlueZ offers for the AirDrop Bluetooth beacon."""

    available: bool
    detail: str
    adapter: str | None = None
    advertising: bool = False


def bluetooth() -> Bluetooth:
    """Probe BlueZ without importing dbus.

    ``bluetoothctl`` is in bluez-utils and is present wherever a desktop can
    actually use Bluetooth; its output is stable enough to parse for a
    controller address. Advertising support (``advertise on``) depends on the
    kernel's LE advertising interface, not on BlueZ alone.
    """
    tool = have("bluetoothctl")
    if tool is None:
        return Bluetooth(False, "bluetoothctl not installed (bluez-utils)")
    # `bluetoothctl list` as a one-shot still waits for the daemon; driving it
    # with "quit" returns as soon as it has answered, which keeps `doctor`
    # quick on a machine where bluetoothd is slow or absent.
    try:
        done = subprocess.run([tool], input="list\nquit\n", capture_output=True,
                              text=True, timeout=8, errors="replace")
    except (OSError, subprocess.TimeoutExpired) as error:
        return Bluetooth(False, str(error))
    out = (done.stdout or "") + (done.stderr or "")
    adapters = [line.split()[1] for line in out.splitlines()
                if line.strip().startswith("Controller ")]
    if not adapters:
        return Bluetooth(False, "no Bluetooth controller")
    return Bluetooth(True, "BlueZ controller " + adapters[0], adapter=adapters[0],
                     advertising=_advertising_supported(tool, adapters[0]))


def _advertising_supported(tool: str, adapter: str) -> bool:
    script = "\n".join([
        f"select {adapter}",
        "menu advertise",
        "manufacturer 0x004C 05 12 00 00 00 00 00 00 00 00 01 00 00 00 00 00 00 00 00 00",
        "back",
        "advertise on",
        "advertise off",
        "quit",
    ]) + "\n"
    try:
        done = subprocess.run([tool], input=script, capture_output=True, text=True,
                              timeout=15, errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        return False
    output = (done.stdout or "") + (done.stderr or "")
    # BlueZ prints "Advertising object registered" once the kernel took it.
    return "Advertising object registered" in output


@dataclass
class WirelessExtensionsState:
    """``iwconfig``/``/proc/net/wireless``: only used to explain why not."""

    present: bool
    detail: str


def wireless_extensions() -> WirelessExtensionsState:
    present = Path("/proc/net/wireless").exists() and os.access("/proc/net/wireless", os.R_OK)
    return WirelessExtensionsState(present, "/proc/net/wireless" if present else "no wireless extensions")


def desktop_notifications() -> bool:
    return have("notify-send") is not None and bool(os.environ.get("DBUS_SESSION_BUS_ADDRESS")
                                                   or os.environ.get("XDG_RUNTIME_DIR"))


def appindicator_available() -> bool:
    """Whether a tray icon can be shown.

    ``gi`` with AppIndicator, or a StatusNotifier host on the session bus. The
    fallback is a window-only mode, which is why this is a probe and not a
    hard dependency.
    """
    try:
        import gi  # noqa: F401
    except ImportError:
        return False
    for namespace, version in (("AyatanaAppIndicator3", "0.1"), ("AppIndicator3", "0.1")):
        try:
            import gi

            gi.require_version(namespace, version)
            return True
        except (ImportError, ValueError):
            continue
    return False


@dataclass
class Environment:
    """The whole answer ``nekodrop doctor`` prints."""

    python: str = ""
    python_version: str = ""
    backend: str = ""
    interfaces: list[Interface] = field(default_factory=list)
    wifi: list[Interface] = field(default_factory=list)
    awdl: Interface | None = None
    monitor: tuple[bool, str] = (False, "")
    tun: tuple[bool, str] = (False, "")
    privileges: tuple[bool, str] = (False, "")
    bluetooth: Bluetooth | None = None
    notifications: bool = False
    tray: bool = False
    kernel: str = ""

    @property
    def can_airdrop(self) -> bool:
        return bool(self.wifi) and self.monitor[0] and self.tun[0] and self.privileges[0]


def probe(interface: str | None = None) -> Environment:
    env = Environment(
        python=sys.executable or "",
        python_version=sys.version.split()[0],
        kernel=os.uname().release if hasattr(os, "uname") else "",
        notifications=desktop_notifications(),
        tray=appindicator_available(),
    )
    env.interfaces = list_interfaces()
    env.wifi = [i for i in env.interfaces if i.wireless]
    env.awdl = awdl_interface()
    chosen = interface or (env.wifi[0].name if env.wifi else None)
    if chosen:
        env.monitor = monitor_capable(chosen)
    else:
        env.monitor = (False, "no wireless interface")
    env.tun = tun_available()
    env.privileges = capabilities()
    env.bluetooth = bluetooth()
    return env
