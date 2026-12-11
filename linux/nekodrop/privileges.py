# SPDX-License-Identifier: GPL-2.0-only
"""Who is allowed to take the Wi-Fi card, and how the client asks.

Windows solves this with a SYSTEM service: the tray app never needs UAC. Linux
has two equivalent answers, and the port uses whichever the install provides:

``direct``
    The process already may change interfaces (started with ``sudo``, or given
    CAP_NET_ADMIN/CAP_NET_RAW). OWL is a child process. This is what a git
    checkout needs and what a developer runs.

``service``
    A systemd unit ``nekodrop-owl.service`` runs OWL as root. An active local
    user may start and stop it through polkit (the rule the package installs),
    so the tray app stays unprivileged. This is what a ``.deb``/``.rpm``
    install uses, and it is the closest thing to the Windows service model.

Neither answer changes the code above this module: both end with a live
``awdl0`` and an OWL process someone else owns.
"""

from __future__ import annotations

import os
import shutil
import time
from dataclasses import dataclass

from . import host

SERVICE = "nekodrop-owl.service"


def can_take_card() -> tuple[bool, str]:
    return host.capabilities()


def systemctl() -> str | None:
    return shutil.which("systemctl")


def service_available() -> bool:
    """Whether the packaged service exists and this user may control it."""
    tool = systemctl()
    if tool is None:
        return False
    code, out, _ = host.run([tool, "list-unit-files", SERVICE], timeout=5)
    if code != 0 or SERVICE not in out:
        return False
    # Asking for a property is the cheapest way to find out whether polkit
    # would let us start it; `show` itself is unprivileged.
    code, _, _ = host.run([tool, "show", "--property=LoadState", SERVICE], timeout=5)
    return code == 0


def service_active() -> bool:
    tool = systemctl()
    if tool is None:
        return False
    code, out, _ = host.run([tool, "is-active", SERVICE], timeout=5)
    return code == 0 and out.strip() == "active"


def start_service() -> tuple[bool, str]:
    tool = systemctl()
    if tool is None:
        return False, "systemctl not found"
    code, out, err = host.run([tool, "start", SERVICE], timeout=30)
    if code != 0:
        return False, (err or out).strip() or f"systemctl start {SERVICE} failed"
    return True, ""


def stop_service() -> tuple[bool, str]:
    tool = systemctl()
    if tool is None:
        return False, "systemctl not found"
    code, out, err = host.run([tool, "stop", SERVICE], timeout=30)
    if code != 0:
        return False, (err or out).strip()
    return True, ""


def wait_for_awdl(seconds: float = 15.0) -> bool:
    """OWL creates awdl0 a moment after it starts; wait for it."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if host.awdl_interface() is not None:
            return True
        time.sleep(0.2)
    return False


@dataclass
class CardAccess:
    """The chosen strategy and how to undo it."""

    kind: str                     # "direct", "service" or "none"
    detail: str = ""
    started_here: bool = False    # the service was not running before we asked

    @property
    def ok(self) -> bool:
        return self.kind != "none"

    def release(self) -> None:
        """Give the card back, if this session is the one that took it."""
        if self.kind == "service" and self.started_here:
            stop_service()


def acquire() -> CardAccess:
    """Decide how this process may run OWL, and take the card if needed."""
    allowed, why = can_take_card()
    if allowed:
        return CardAccess("direct", why)
    if service_available():
        already = service_active()
        ok, error = start_service()
        if not ok:
            return CardAccess("none", error)
        if not wait_for_awdl():
            # The unit returned success but made no awdl0. Leaving it running
            # would keep the card away from Wi-Fi, so take it back before
            # reporting the failure.
            if not already:
                stop_service()
            return CardAccess("none", f"{SERVICE} started but created no awdl0 "
                                      f"(see journalctl -u {SERVICE})")
        return CardAccess("service", SERVICE, started_here=not already)
    return CardAccess("none",
                      f"{why}. Run `sudo nekodrop run`, or install the package "
                      f"(which provides {SERVICE} and lets your session start it).")
