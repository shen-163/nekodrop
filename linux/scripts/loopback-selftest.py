#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Two engine instances, a real file, no radio: prove the ported path works.

    linux/scripts/loopback-selftest.py [staged airdrop directory]

This starts the staged engine twice in its ``--loopback`` mode (the same mode
winawdl's own tests use), sends a 200 KB file from one to the other, and
checks that the bytes arrived unchanged. It needs no Wi-Fi card, no root, no
Bluetooth and no network: if it fails, the engine staging or the Linux patch
is broken, not the user's machine.

Exit status 0 means the transfer completed and the received file is identical.
"""
import json, os, queue, subprocess, sys, tempfile, threading, time
from pathlib import Path

engine_dir = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else \
    Path(__file__).resolve().parents[1] / "airdrop"
if not (engine_dir / "engine.py").is_file():
    print(f"no staged engine at {engine_dir}; run linux/scripts/stage-engine.sh",
          file=sys.stderr)
    raise SystemExit(2)
tmp = Path(tempfile.mkdtemp())
out = tmp / "received"; out.mkdir(parents=True)
keys = tmp / "keys"; keys.mkdir()
sent = tmp / "report.pdf"; sent.write_bytes(b"%PDF-1.4\n" + b"x" * 200000)
env = dict(os.environ, HOME=str(tmp), XDG_STATE_HOME=str(tmp / "state"))

class Engine:
    def __init__(self, name, extra=()):
        self.q = queue.Queue()
        self.p = subprocess.Popen(
            [sys.executable, "-u", str(engine_dir / "engine.py"), "--loopback",
             "--keys", str(keys), "--name", name, "--outdir", str(out),
             "--take-all", *extra],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, env=env, cwd=str(engine_dir))
        threading.Thread(target=self._read, daemon=True).start()
    def _read(self):
        for line in self.p.stdout:
            line = line.strip()
            if line:
                try: self.q.put(json.loads(line))
                except ValueError: pass
    def wait(self, pred, timeout=30):
        end = time.time() + timeout
        while time.time() < end:
            try: e = self.q.get(timeout=max(0.05, end - time.time()))
            except queue.Empty: break
            if pred(e): return e
        return None
    def send(self, obj):
        self.p.stdin.write(json.dumps(obj) + "\n"); self.p.stdin.flush()
    def quit(self):
        try:
            self.send({"do": "quit"}); self.p.wait(8)
        except Exception: self.p.kill()

recv = Engine("Linux Receiver", ("--peer", "[::1]:0"))
receiving = recv.wait(lambda e: e.get("event") == "receiving" and e.get("on"))
assert receiving, "receiver did not come up"
port = receiving["port"]
print(f"receiver up on port {port}")

send = Engine("Linux Sender", ("--peer", f"[::1]:{port}"))
send.wait(lambda e: e.get("event") == "ready")
send.send({"do": "look", "on": True})
peer = send.wait(lambda e: e.get("event") == "peer")
assert peer, "no peer found"
print(f"found peer {peer['name']} ({peer['id']})")
send.send({"do": "send", "id": "e2e", "peer": peer["id"], "files": [str(sent)]})
final = send.wait(lambda e: e.get("event") == "send" and
                  e.get("state") in ("sent", "failed", "declined", "refused"), timeout=60)
assert final, "transfer produced no terminal state"
print(f"final state: {final['state']}")
recv.wait(lambda e: e.get("event") == "stored", timeout=20)
recv.quit(); send.quit()

got = out / sent.name
same = got.is_file() and got.read_bytes() == sent.read_bytes()
print(f"received:  {got.is_file()} ({got.stat().st_size if got.is_file() else 0} bytes, "
      f"sent {sent.stat().st_size})")
print(f"identical: {same}")
sys.exit(0 if final["state"] == "sent" and same else 1)
