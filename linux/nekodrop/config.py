# SPDX-License-Identifier: GPL-2.0-only
"""Settings, stored one JSON object per user, in the XDG config directory.

The field names are the Windows client's (``Settings.cs``) so a settings file
carried over from a Windows install still means the same thing, and so a later
shared UI can read both. Unknown keys are kept: an older Linux build must not
delete a newer one's choices.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from . import paths


@dataclass
class Settings:
    """Everything the Linux client remembers between runs."""

    # The name Apple devices see. Empty means the host name without a domain.
    device_name: str = ""
    # Where received files go; empty means the XDG download directory.
    save_folder: str = ""
    # Ask before storing an incoming transfer.
    ask: bool = True
    # "everyone" or "off" (off keeps the receiver quiet until asked to look).
    discoverable: bool = True
    # Media format the sender is asked to produce: "compatible" or "original".
    media_format: str = "compatible"
    # Preserve the sender's timestamps on received files.
    preserve_timestamps: bool = False
    # The mDNS instance id, kept so restarts look like one device to an iPhone.
    service_id: str = ""
    # Interface names to use; empty means "pick the first wireless one".
    interface: str = ""
    awdl_interface: str = "awdl0"
    # "auto", "bluez" or "off" (no Bluetooth beacon).
    beacon: str = "auto"
    # The OWL binary; empty means $PATH.
    owl: str = ""
    # Ask the desktop for a notification on completion.
    notifications: bool = True
    # Start the receiver when the user session starts (installed systems only).
    autostart: bool = False
    # Keep a log of the engine's stderr in the state directory.
    log_to_file: bool = True
    # Unknown keys from a newer version, written back untouched.
    extra: dict = field(default_factory=dict)

    @property
    def name(self) -> str:
        if self.device_name.strip():
            return self.device_name.strip()
        return os.uname().nodename.split(".")[0] if hasattr(os, "uname") else "nekodrop"

    @property
    def folder(self) -> Path:
        return Path(self.save_folder).expanduser() if self.save_folder.strip() \
            else paths.resolve().downloads

    @classmethod
    def load(cls, path: Path | None = None) -> "Settings":
        path = path or paths.user_config_path()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return cls()
        except (OSError, ValueError):
            # A truncated file must not stop AirDrop from starting: keep a copy
            # for the user to look at and begin from defaults.
            try:
                path.replace(path.with_suffix(".json.broken"))
            except OSError:
                pass
            return cls()
        if not isinstance(raw, dict):
            return cls()
        known = {f.name for f in fields(cls)} - {"extra"}
        values = {key: value for key, value in raw.items() if key in known}
        values["extra"] = {key: value for key, value in raw.items() if key not in known}
        return cls(**values)

    def save(self, path: Path | None = None) -> Path:
        path = path or paths.user_config_path()
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        data = asdict(self)
        extra = data.pop("extra", {}) or {}
        payload = {**extra, **{key: value for key, value in data.items()}}
        temporary = path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                             encoding="utf-8")
        os.chmod(temporary, 0o600)
        temporary.replace(path)
        return path

    def engine_arguments(self) -> list[str]:
        """The engine's command line; the environment carries the rest."""
        arguments = [
            "--name", self.name,
            "--outdir", str(self.folder),
            "--iface", self.awdl_interface,
        ]
        if not self.ask:
            arguments.append("--take-all")
        # The media format is not a flag: like the Windows client, it goes in
        # NEKODROP_MEDIA_MODE (see engine_environment).
        return arguments

    def engine_environment(self) -> dict[str, str]:
        env = {
            "PYTHONIOENCODING": "utf-8",
            "NEKODROP_PRESERVE_TIMESTAMPS": "1" if self.preserve_timestamps else "0",
        }
        if self.media_format == "original":
            env["NEKODROP_MEDIA_MODE"] = "original"
        if self.service_id:
            env["NEKODROP_SERVICE_ID"] = self.service_id
        # The engine keeps a standby advertisement while it receives, so the
        # computer stays in the iPhone's AirDrop list even when nobody is
        # sending (winawdl only advertises while *looking*). That is the same
        # behaviour the Windows client gets from its own tray beacon.
        if self.beacon == "off":
            env["NEKODROP_BLE_STANDBY"] = "0"
            # Nothing is advertised, and find_beacon() is told so by pointing
            # it at a program that only exits.
            env["NEKODROP_BEACON"] = "/bin/false"
        else:
            env["NEKODROP_BLE_STANDBY"] = "1"
            command = paths.resolve().libexec / "bin" / "nekodrop-beacon"
            if command.is_file():
                env["NEKODROP_BEACON"] = str(command)
        return env
