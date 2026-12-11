# nekodrop on Linux

[简体中文](LINUX.zh-CN.md) · [Back to README](../README.md)

nekodrop speaks Apple's AWDL protocol and runs AirDrop on the Wi-Fi card a
laptop already has. This port brings that to Linux. It is **not** a
translation of the Windows client: the Windows client is C#/WPF over WinRT,
Win32 and a UMDF driver, none of which exist here. What the port keeps is
everything below the UI:

| Piece | On Windows | On Linux |
|---|---|---|
| AWDL link | `awdld` (winawdl's Windows I/O layer over OWL) | **OWL's own daemon** (`owl -i wlan0 -c 44 -h awdl0`) |
| AirDrop protocol | winawdl's Python engine, patched | **the same engine, the same patches** (+ a Linux netif/beacon patch) |
| Bluetooth wake-up | WinRT `BluetoothLEAdvertisementPublisher` | **BlueZ** through `bluetoothctl` |
| Privilege for the card | SYSTEM service + UMDF proxy driver | **systemd unit + polkit** (or plain `sudo`) |
| UI | WPF tray app | Python CLI + AppIndicator tray |
| Wi-Fi during AirDrop | concurrent mode on one card | **OWL takes the card; NetworkManager gets it back on stop** |

So a fix to the AirDrop engine reaches both platforms, which is the point of
doing it this way.

## Status

| Part | State |
|---|---|
| Engine staging + patching | ✅ the Windows patch and a Linux-only patch, both tested |
| OWL build and supervision | ✅ built from the pinned commit, restarted when it dies |
| Receiver (iPhone → PC) | ✅ engine side works in the loopback test; needs a card to try for real |
| Sender (PC → Mac/iPhone) | ✅ same engine path; the peer list is the engine's mDNS browser |
| Bluetooth beacon | ✅ BlueZ LE advertisement, with hold/re-pulse/standby |
| Tray icon + notifications | ✅ AppIndicator when present, notifications via `notify-send` |
| Install kinds | ✅ checkout, `pip`, `.deb`, portable bundle, AppImage, frozen |
| **Android 互传 / MTA** | ❌ **not ported** — see below |
| Quick Share, Huawei Share, Xiaomi | ❌ not ported (the Windows versions are C#/WinRT or PowerShell) |
| Concurrent Wi-Fi while receiving | ❌ OWL takes the interface; Wi-Fi is down during a transfer |

## Try it without installing anything

```sh
git clone https://github.com/zheznanohana/nekodrop.git
cd nekodrop
linux/scripts/build-linux.sh          # fetches winawdl + OWL, builds, patches
linux/bin/nekodrop doctor             # what this machine can and cannot do
sudo linux/bin/nekodrop run           # receive (AirDrop needs the card)
```

`doctor` is the first thing to run. It prints one line per requirement with
either `ok` or `FAIL` and a reason, so a bug report can start with its output:

```
AWDL daemon (OWL)
  ok   /home/you/nekodrop/build/owl/owl
  ok   wlp194s0: monitor mode supported
  ok   /dev/net/tun present
  ok   CAP_NET_ADMIN and CAP_NET_RAW
Bluetooth beacon
  ok   BlueZ controller 14:5A:41:53:5C:0A
  ok   LE advertising works
```

### Sending

```sh
nekodrop send photo.jpg --to iPhone     # --to matches part of the name
nekodrop send *.pdf --search 60         # look for a minute
```

The engine browses mDNS for `_airdrop._tcp`, asks each receiver for its name,
and uploads after the owner accepts on the phone. `send` exits non-zero when
nothing was found or the transfer failed, so it can be used from a script.

## The install kinds, and why the code has to care

The request was "runs without installing, and a PR that keeps working however
it is installed", so every path is resolved in **one** module
(`linux/nekodrop/paths.py`) and nothing else in the program looks at
`sys.prefix` or hard-codes `/usr`:

| How it runs | Where the tool is | Where the engine is |
|---|---|---|
| git checkout | `linux/bin/nekodrop` | `linux/airdrop/` |
| `NEKODROP_HOME=...` | that directory | `<home>/airdrop/` |
| `pip`/`pipx` | `<venv>/bin/nekodrop` | `<venv>/share/nekodrop/airdrop/` |
| `.deb` / `.rpm` | `/usr/bin/nekodrop` | `/usr/share/nekodrop/airdrop/` |
| AppImage | `$APPDIR/usr/bin/nekodrop` | `$APPDIR/usr/share/nekodrop/airdrop/` |
| PyInstaller | the bundle directory | beside the executable |

Every directory also has an override (`NEKODROP_ENGINE_DIR`, `NEKODROP_CONFIG`,
`NEKODROP_STATE`, …), which is what the tests and the portable bundle use.
`nekodrop paths` prints the answer for the copy that is running.

### Package a `.deb`

```sh
linux/packaging/build-deb.sh            # build/packages/nekodrop_<ver>_amd64.deb
sudo apt install ./build/packages/nekodrop_*.deb
```

The package installs a `nekodrop-owl.service` unit and a polkit rule that lets
an **active local user** start and stop it. That is the Linux equivalent of the
Windows SYSTEM service: the tray client stays unprivileged, and AirDrop takes
the card only while it is on. Stopping the unit runs `owl-restore.sh`, which
puts the interface back into managed mode and reconnects NetworkManager.

### Package a portable bundle

```sh
linux/packaging/build-appimage.sh       # needs appimagetool for a real AppImage
./build/packages/nekodrop-*.AppImage doctor
```

Without `appimagetool` the script still writes a self-extracting `.run` file,
so a machine with only `/bin/sh` can run the build.

## Android 互传 (MTA) is not ported yet

`app/client/MtaEngine.cs` is 2,389 lines of C# on `Windows.Devices.Bluetooth`
(WinRT): a BLE watcher, a GATT **peripheral** (0x9999 with five
characteristics), an ECDH handshake, then WSS/HTTPS on the LAN. WinRT has no
Linux equivalent, so this cannot be compiled here — it has to be rewritten
against BlueZ.

What the port needs, in order:

1. **BLE central**: scan for `0x3333`/`0x3334` service data and GATT-read
   `0x9897` from the phone. This is the discovery half.
2. **BLE peripheral**: export `0x9999`/`0x9898` and advertise `0x8881`, so the
   phone can see the computer. BlueZ can do this through
   `GattManager1.RegisterApplication` + `LEAdvertisingManager1`, but it needs a
   D-Bus service implementation (there is no `Bleak`-style peripheral helper),
   and this port will need `python3-dbus`/`jeepney` as a dependency.
3. **Handshake + transfer**: ECDH-P256 key exchange, then the peer's WSS
   control channel and HTTPS download on the LAN. This part is plain Python
   (`cryptography` and `aiohttp`) and is the same shape as the existing AirDrop
   sender.

Measured while writing this port, on a OnePlus 15T with 互传 open: the phone
advertises
`0x3333` = `F94B7F2068EC-r--0-11-9` (→ `mta11:f94b7f2068ec`, OPPO, phone) and
`0x3334` = `Shen163`. Both parse with `MtaEngine.Parse3333` unchanged, which is
the useful part: the protocol is understood, only the transport is missing.

A detail worth keeping: BlueZ reports `SupportedInstances: 0` and
`ActiveInstances: 16` once an advertisement is leaked (an unread
`bluetoothctl` stdout pipe is one way), and a Bluetooth power cycle does **not**
release them — only restarting `bluetoothd` does. The beacon code in this port
therefore drains the command's output in a thread and always sends
`advertise off` before quitting.

## What is not the same as Windows

- **The card is taken, not shared.** OWL puts the interface into monitor mode,
  so Wi-Fi is down for the length of a transfer. Windows has a concurrent mode
  that keeps Wi-Fi up; that is per-chip driver work in `iwxradio` and is not
  part of this port.
- **No Explorer context menu.** There is a `nekodrop-send.desktop` entry so
  file managers that show "Open with" can send files; a per-file-manager
  extension is not included.
- **No Apple ID / Contacts Only.** The Windows build signs in with an Apple ID
  to appear to contacts; the Linux port is "Everyone" only.
- **Notifications are best-effort.** `notify-send` is used when it exists.

## Tests

```sh
cd linux && python3 -m unittest discover -s tests -v
```

The suite covers the install matrix, settings round-trips, the beacon's
BlueZ conversation (against a scripted process), the CLI, and an **end-to-end
send between two engine instances over loopback** — no radio, no root, no
Bluetooth. That last one is the same contract test the Windows CI runs, so a
regression in the shared engine shows up on both.
