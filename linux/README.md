# nekodrop on Linux — source layout

Start with **[docs/LINUX.md](../docs/LINUX.md)** (简体中文: [LINUX.zh-CN.md](../docs/LINUX.zh-CN.md)).
This file is the map for someone changing the code.

```
linux/
├── bin/
│   ├── nekodrop          launcher: finds the package, sets NEKODROP_PREFIX
│   └── nekodrop-beacon   the BLE advertisement program the engine spawns
├── nekodrop/
│   ├── paths.py          every directory, for every install kind  ← start here
│   ├── host.py           probes: interfaces, monitor mode, TUN, caps, BlueZ
│   ├── config.py         settings.json (same field names as Settings.cs)
│   ├── engine.py         the AirDrop engine as a child process (JSON lines)
│   ├── awdl.py           OWL: command line, start/stop, channel retry, watchdog
│   ├── beacon.py         BlueZ LE advertisement (hold / re-pulse / standby)
│   ├── beacon_main.py    the `nekodrop-beacon` entry point
│   ├── privileges.py     direct (sudo/caps) vs systemd unit, chosen at runtime
│   ├── send.py           look → peer → transfer → terminal state
│   ├── ui.py             AppIndicator tray + notify-send
│   └── cli.py            doctor / run / receive / send / settings / paths
├── scripts/
│   ├── fetch-deps-linux.sh   pinned winawdl + OWL into third_party/
│   ├── build-owl.sh          compile OWL without its test tree
│   ├── stage-engine.sh       copy the engine, apply both patches
│   ├── patch-engine-linux.py the Linux-only engine changes
│   └── build-linux.sh        all of the above, in order
├── packaging/
│   ├── build-deb.sh          .deb (works without dpkg-deb)
│   ├── deb.py                ar+tar.gz writer used by the above
│   ├── build-appimage.sh     AppImage, or a self-extracting .run
│   ├── systemd/              nekodrop-owl.service + owl.conf template
│   ├── polkit/               who may start the unit
│   ├── libexec/              owl.sh (reads the config) + owl-restore.sh
│   └── desktop/              .desktop entries
└── tests/                    unittest; no radio, no root, no Bluetooth
```

## The three rules this port follows

1. **One place decides where things are.** `paths.resolve()` is the only code
   that knows about install kinds. If you find yourself writing
   `sys.prefix` or `/usr/share` anywhere else, it belongs in `paths.py`.
2. **The engine is shared, not forked.** `stage-engine.sh` copies the pinned
   winawdl tree and applies `scripts/patch-engine.py` (the same one the
   Windows installer runs) and then `linux/scripts/patch-engine-linux.py`.
   A Linux-only engine change must go in that second file, with a loud
   failure when its anchor line moves.
3. **Degrade, do not crash.** No Bluetooth, no tray, no notification daemon,
   no polkit: each one is a warning and a fallback, never a traceback. The
   `doctor` command is where those warnings get names.

## Adding a command

`cli.py` builds an `argparse` tree; every subcommand is a function taking the
parsed namespace and returning an exit code. Keep the work in a module
(`send.py`, `awdl.py`) so it can be tested without a terminal, and add it to
the parser at the bottom of the file.

## Tests

```sh
python3 -m unittest discover -s tests -v
```

`test_engine.py` needs a staged engine (`linux/scripts/stage-engine.sh`);
the rest run anywhere. When adding behaviour, prefer a test against a
scripted fake (as `test_beacon.py` does) over one that needs hardware.
