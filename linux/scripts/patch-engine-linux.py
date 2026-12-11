#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Apply the Linux-only changes to a staged copy of winawdl's AirDrop engine.

Usage: patch-engine-linux.py <staged airdrop folder>

Run this *after* ``scripts/patch-engine.py`` (which applies nekodrop's shared
changes: stable service id, spare ports, sender certificate, peer events).
Everything here is a replacement of a Windows API call with the Linux one,
kept in one file so the upstream engine stays untouched in ``third_party/``
and a rebase of the pinned commit shows exactly what the port depends on:

* ``netif.py`` — find ``awdl0`` with ``socket.if_nametoindex`` and read its
  link-local IPv6 address with ``getifaddrs`` instead of ``iphlpapi``.
* ``sender.py`` — the Bluetooth beacon is BlueZ through our
  ``nekodrop-beacon`` program instead of PowerShell through WinRT. The
  environment/file protocol is the same one the PowerShell script documents,
  so the engine's Beacon class keeps working unchanged.
* ``identity.py`` — keys live in the XDG state directory, and OpenSSL is the
  system one (no Git for Windows fallback).

Each replacement checks that its anchor text exists; when upstream moves a
line, this fails loudly instead of silently producing a Windows-only engine.
"""

from __future__ import annotations

import pathlib
import sys

NL = "\n"


def fail(filename: str, what: str) -> None:
    sys.exit(f"{filename}: {what} moved; update linux/scripts/patch-engine-linux.py")


def replace_once(path: pathlib.Path, old: str, new: str, what: str) -> None:
    text = path.read_text(encoding="utf-8")
    if new in text:
        return
    if old not in text:
        fail(path.name, what)
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    print(f"{path.name}: {what}")


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    root = pathlib.Path(argv[1])
    netif = root / "netif.py"
    if not netif.is_file():
        sys.exit(f"{root}: not a staged airdrop folder")

    netif.write_text(NETIF, encoding="utf-8")
    print("netif.py: Linux interface lookup")

    sender = root / "sender.py"
    replace_once(sender, BEACON_SCRIPT_OLD, BEACON_SCRIPT_NEW, "beacon lookup")
    replace_once(sender, BEACON_DEFAULT_OLD, BEACON_DEFAULT_NEW, "beacon default")
    replace_once(sender, BEACON_OLD, BEACON_NEW, "BlueZ beacon program")
    replace_once(sender, BEACON_ATTRIBUTES_OLD, BEACON_ATTRIBUTES_NEW,
                 "beacon environment for the Linux program")

    identity = root / "identity.py"
    replace_once(identity, IDENTITY_DIR_OLD, IDENTITY_DIR_NEW, "XDG key directory")
    replace_once(identity, OPENSSL_OLD, OPENSSL_NEW, "system OpenSSL")
    return 0


NETIF = '''# SPDX-License-Identifier: MIT
"""Finds the AWDL adapter OWL creates on Linux.

Linux names it directly, so this is much smaller than the Windows version:
`if_nametoindex` takes the name shown by `ip link`, and `getifaddrs` carries
the link-local IPv6 address OWL assigns a moment after the TAP appears.
"""
import socket
import time

POLL_SECONDS = 0.5
DEFAULT_INTERFACE = 'awdl0'


def interface_index(alias):
    """The kernel index of the interface, or None when it does not exist."""
    try:
        return socket.if_nametoindex(alias)
    except OSError:
        return None


def wait_for_interface(alias, seconds):
    """Index and address of the adapter once it has both, or None if that
    takes longer than `seconds`. It gets its address a moment after it appears."""
    deadline = time.monotonic() + seconds
    while True:
        index = interface_index(alias)
        address = link_local_address(index) if index else None
        if address:
            return index, address
        if time.monotonic() >= deadline:
            return None
        time.sleep(POLL_SECONDS)


def link_local_address(index):
    """The link-local IPv6 address of this interface, or None if it has none.

    Connect a datagram socket to the all-nodes multicast address with the
    interface's scope: the kernel picks the source address and sends nothing.
    """
    for group in ('ff02::1', 'ff02::fb'):
        with socket.socket(socket.AF_INET6, socket.SOCK_DGRAM) as probe:
            try:
                probe.connect((group, 5353, 0, index))
            except OSError:
                continue
            bound = probe.getsockname()[0]
            if bound and not bound.startswith('::'):
                return bound.split('%')[0]
    # A fallback for a kernel that will not source a multicast route: read
    # the address out of procfs, which always has the scope id stripped.
    try:
        with open('/proc/net/if_inet6', encoding='ascii') as table:
            for line in table:
                fields = line.split()
                if len(fields) >= 6 and int(fields[5], 16) == index:
                    packed = bytes.fromhex(fields[0])
                    address = socket.inet_ntop(socket.AF_INET6, packed)
                    if address.startswith('fe80:'):
                        return address
    except (OSError, ValueError):
        pass
    return None
'''

BEACON_SCRIPT_OLD = """BEACON_SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                             'scripts', 'airdrop-beacon.ps1')
BEACON_READY = 'advertising'
"""

BEACON_SCRIPT_NEW = '''BEACON_READY = 'advertising'


def find_beacon():
    # The program that sends the Bluetooth advertisement.
    #
    # nekodrop's Linux client puts nekodrop-beacon beside the engine, or on
    # PATH; NEKODROP_BEACON names it outright. Without it the engine still
    # works for receivers whose share sheet is open, which is what the
    # caller's "no Bluetooth beacon" warning says.
    override = os.environ.get('NEKODROP_BEACON')
    if override:
        return override
    here = os.path.dirname(os.path.abspath(__file__))
    for candidate in (os.path.join(os.path.dirname(here), 'nekodrop-beacon'),
                      os.path.join(here, 'nekodrop-beacon')):
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return 'nekodrop-beacon'
'''

BEACON_DEFAULT_OLD = "    def __init__(self, script=BEACON_SCRIPT, standby_pulse=0, role='looking'):"
BEACON_DEFAULT_NEW = "    def __init__(self, script=None, standby_pulse=0, role='looking'):\n        script = script or find_beacon()"

BEACON_OLD = """        shell = os.path.join(os.environ.get('SYSTEMROOT', r'C:\\Windows'), 'System32',
                             'WindowsPowerShell', 'v1.0', 'powershell.exe')
        try:
            # A PC that never ran a script of its own refuses script files; this
            # one is the project's, and the setting holds for this process only.
"""

BEACON_NEW = """        # Linux: the same advertisement through BlueZ, sent by nekodrop's
        # beacon program. It prints 'advertising' once the kernel took it and
        # watches the same pulse/mode/hold files the PowerShell script does.
        beacon = find_beacon()
        try:
"""

BEACON_ATTRIBUTES_OLD = """            self.process = subprocess.Popen(
                [shell, '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                 '-File', self.script],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, env=env)
"""

BEACON_ATTRIBUTES_NEW = """            self.process = subprocess.Popen(
                beacon,
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, env=env)
"""

IDENTITY_DIR_OLD = """def default_keys_dir():
    base = os.environ.get('LOCALAPPDATA') or os.path.expanduser('~')
    return os.path.join(base, 'winawdl', 'keys')
"""

IDENTITY_DIR_NEW = """def default_keys_dir():
    # Linux: XDG state directory, with the same layout as the Windows build
    # so a copied profile still finds its certificate.
    base = (os.environ.get('XDG_STATE_HOME')
            or os.path.join(os.path.expanduser('~'), '.local', 'state'))
    return os.path.join(base, 'nekodrop', 'keys')
"""

OPENSSL_OLD = """    git = shutil.which('git')
    if git:
        root = os.path.dirname(os.path.dirname(os.path.realpath(git)))
        for parts in GIT_OPENSSL:
            candidate = os.path.join(root, *parts)
            if os.path.isfile(candidate):
                return candidate
    raise IdentityError('OpenSSL not found: put openssl on PATH or install Git for Windows')
"""

OPENSSL_NEW = """    raise IdentityError('OpenSSL not found: install openssl (normally part of the '
                        'base system) or put it on PATH')
"""

if __name__ == '__main__':
    sys.exit(main(sys.argv))
