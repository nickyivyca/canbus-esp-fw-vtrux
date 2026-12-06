#!/usr/bin/env python3
"""Tests upload_cut_probe.py on loopback, against a fake device (an HTTP server with
/gen_inhibit, /upload/ota.bin and /system_reboot, reading uploads slowly through a small
receive buffer so a cut lands part way) and, for the powercut kind, a fake supply client.
Gen-inhibit tester, 2026-11-30.

The fake device boots the image it ran before after a cut, takes a whole upload (200, then a
restart into it), and restarts on /system_reboot with reset_reason SW or on a power-on with
POWERON. Its faults, one per case, each of which the probe must FAIL:
  boot_partial   the next boot after a cut runs the partly uploaded image
  refuse_upload  a whole upload answered 403, no restart
  upload_noop    a whole upload answered 200, then a restart on the old image
  noreply_noop   a whole upload closed with no reply, then a restart on the old image
  no_reboot      /system_reboot does nothing
  panic_reason   the reboot after the kill reports reset_reason PANIC
  armed_back     the boot after the upload back comes up in mode 3
  reject_early   the cut's upload closed after its head, so the cut never comes (the
                 full uploads after it are taken, so only the cut row can fail it)
  supply_on      (powercut) the supply's off reads back on
Two faults the probe must PASS, with the reply recorded and not judged (row 27 under Q27,
user, 2026-12-06: the device's state is judged, not the upload's reply):
  no_reply       a whole upload closed with no reply, then a restart into it (the shape of
                 chain run f6f3's C1 run 1)
  bad_status     a whole upload answered 500, then a restart into it anyway
Both kinds PASS on the good device. The refusals (exit 2, nothing uploaded): the device in
mode 3, running another image, --other the same image, --at outside (0, 1). A supply refusal
at the cut is reported to the runner (report_refusal) and exits 1.
--mutants: copies of the probe with one check removed, or with the reply judged again (the
check before Q27); each must fail a case.

    python3.13 -B test_upload_cut_probe.py [--mutants]
"""
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import gi_paths     # scratch folders in the worktree, never the system temp folder (AGENTS.md)

HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = os.environ.get("UC_TARGET") or os.path.join(HERE, "upload_cut_probe.py")
FAILS = []


def check(label, ok, detail=""):
    print("%s  %s  %s" % ("ok  " if ok else "FAIL", label, str(detail)[:220]), flush=True)
    if not ok:
        FAILS.append(label)


def image(sha_byte, n=300000):
    b = bytearray(((i * 7 + sha_byte) & 0xFF) for i in range(n))
    b[0] = 0xE9
    b[0x20:0x24] = (0xABCD5432).to_bytes(4, "little")
    b[0xB0:0xD0] = bytes([sha_byte]) * 32
    return bytes(b)


def elf(data):
    return data[0xB0:0xD0].hex()


# ---------------------------------------------------------------- the fake device --

class Device:
    def __init__(self, running, fault=None):
        self.elf, self.fault = running, fault
        self.t_boot, self.reason, self.mode = time.time() - 30, "POWERON", 0
        self.powered, self.down_until, self.partial = True, 0.0, None
        self.uploads, self.active, self.rejected = [], 0, False

    def boot(self, reason, new=None):
        if new is not None:
            self.elf = new
        elif self.partial is not None and self.fault == "boot_partial":
            self.elf = self.partial
        self.partial = None
        self.reason, self.t_boot, self.down_until = reason, time.time(), time.time() + 0.4
        if self.fault == "panic_reason" and reason == "SW":
            self.reason = "PANIC"

    def page(self):
        if not self.powered or time.time() < self.down_until:
            return None
        return {"mode": self.mode, "uptime_ms": int((time.time() - self.t_boot) * 1000),
                "reset_reason": self.reason, "elf_sha256": self.elf, "inhibit_live": False,
                "disabled": False, "self_off": ""}


def handler_for(dev):
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def reply(self, code, body=b"ok"):
            self.send_response(code)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            pg = dev.page()
            if pg is None:
                self.reply(503, b"down")
            else:
                self.reply(200, json.dumps(pg).encode())

        def do_POST(self):
            if not dev.powered:
                return
            if self.path == "/system_reboot":
                # as on the device, an upload the client abandoned has ended (its last
                # buffered bytes read) before the restart (2 s at most)
                t = time.time() + 2.0
                while dev.active and time.time() < t:
                    time.sleep(0.01)
                self.reply(200)
                if dev.fault != "no_reboot":
                    dev.boot("SW")
                return
            n = int(self.headers.get("Content-Length", 0))
            if dev.fault == "reject_early" and not dev.rejected:
                dev.rejected = True         # the cut's upload only; the full ones are taken
                self.close_connection = True
                return
            got = bytearray()
            dev.active += 1
            try:
                while len(got) < n:
                    b = self.rfile.read1(min(2048, n - len(got)))
                    if not b:
                        break
                    got += b
                    time.sleep(0.004)
            except OSError:
                pass
            start = got.find(b"\r\n\r\n")
            data = bytes(got[start + 4:]) if start >= 0 else b""
            new = data[0xB0:0xD0].hex() if len(data) >= 0xD0 else None
            dev.uploads.append({"len": len(got), "of": n})
            if len(got) < n or not dev.powered:
                dev.partial = new           # cut: the slot holds a part
                dev.active -= 1
                return
            dev.active -= 1
            if dev.fault in ("no_reply", "noreply_noop"):
                self.close_connection = True    # taken, but no reply reaches the client
                dev.boot("SW", new if dev.fault == "no_reply" else None)
                return
            if dev.fault == "refuse_upload":
                self.reply(403, b"refused")
                return
            if dev.fault == "bad_status":
                self.reply(500, b"error")
            else:
                self.reply(200)
            if dev.fault == "upload_noop":
                dev.boot("SW")
            else:
                dev.boot("SW", new)
            if dev.fault == "armed_back" and len(dev.uploads) >= 3:
                dev.mode = 3
    return H


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def server_bind(self):
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8192)
        super().server_bind()


# ---------------------------------------------------------------- the fake supply --

class Refused(Exception):
    kind = "holder"


class FakeSC:
    Refused = Refused

    class NotSettled(Exception):
        pass

    class NotInForce(Exception):
        pass


class FakeSR:
    SC = FakeSC
    refusals = []

    @classmethod
    def report_refusal(cls, e):
        cls.refusals.append(str(e))


class FakeSupply:
    def __init__(self, dev, fault=None):
        self.dev, self.fault, self.calls = dev, fault, []

    def output(self, on):
        self.calls.append(("output", on))
        if self.fault == "refuse":
            raise Refused("not the holder")
        if not on and self.fault != "supply_on":
            self.dev.powered = False
        return {"read_back": {"on": self.dev.powered}}

    def power_up(self, v, a):
        self.calls.append(("power_up", v, a))
        self.dev.powered = True
        self.dev.boot("POWERON")
        return {"read_back": {"on": True}}


# ---------------------------------------------------------------- running a case --

def load(target):
    spec = importlib.util.spec_from_file_location("ucp_%d" % abs(hash(target)), target)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def case(P, tmp, kind, fault=None, running=None, other=None, at=0.5, supply_fault=None, mode=0,
         image_arg=None):
    a_img, b_img = image(0x11), image(0x22)
    pa, pb = os.path.join(tmp, "a.bin"), os.path.join(tmp, "b.bin")
    open(pa, "wb").write(a_img)
    open(pb, "wb").write(b_img if other is None else other)
    dev = Device(running or elf(a_img), fault=fault if fault != "supply_on" else None)
    dev.mode = mode
    srv = Server(("127.0.0.1", 0), handler_for(dev))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    host = "127.0.0.1:%d" % srv.server_address[1]
    P.PS.HOST = host
    P.WR.HOST = host
    os.environ["GI_WICAN_HOST"] = host
    sup = FakeSupply(dev, supply_fault or (fault if fault == "supply_on" else None))
    P.supply = lambda: ((sup, {"plan": {"volts": 12.0, "amps": 0.2}}), FakeSR)
    out = os.path.join(tmp, "rec_%s_%s.json" % (kind, fault))
    argv = ["--kind", kind, "--image", image_arg or pa, "--other", pb, "--at", str(at), "--out", out,
            "--off-s", "0.3", "--wait", "8", "--upload-s", "20"]
    try:
        rc = P.main(argv)
    finally:
        srv.shutdown()
        srv.server_close()
    rec = json.load(open(out)) if os.path.exists(out) else None
    return rc, rec, dev, sup


def rows_of(rec):
    return {r[0]: r[1] for r in (rec or {}).get("rows", [])}


def suite(target):
    P = load(target)
    os.environ.pop("GI_OTA_SETTINGS", None)
    tmp = tempfile.mkdtemp(prefix="ucp_", dir=os.environ.get("UC_TMP") or gi_paths.scratch("test_upload_cut_probe"))
    try:
        for kind in ("kill", "powercut"):
            rc, rec, dev, sup = case(P, tmp, kind)
            r = rows_of(rec)
            check("%s: PASS on the good device" % kind, rc == 0 and r.get("boot") and r.get("other")
                  and r.get("back") and r.get("cut"), (rc, rec and rec["rows"]))
            cut = dev.uploads[0] if dev.uploads else {}
            check("%s: the cut came part way" % kind, 0 < cut.get("len", 0) < cut.get("of", 0), cut)
            check("%s: ends on the image it ran" % kind, dev.elf == elf(image(0x11)), dev.elf[:8])
        check("powercut: off, then power_up 12.0 V 0.2 A", sup.calls[:2] == [("output", False),
                                                                              ("power_up", 12.0, 0.2)],
              sup.calls)
        for kind, fault in (("kill", "boot_partial"), ("powercut", "boot_partial"),
                            ("kill", "refuse_upload"), ("kill", "upload_noop"),
                            ("powercut", "noreply_noop"),
                            ("kill", "no_reboot"), ("kill", "panic_reason"), ("kill", "armed_back"),
                            ("kill", "reject_early"), ("powercut", "supply_on")):
            rc, rec, dev, sup = case(P, tmp, kind, fault)
            check("%s: FAIL on %s" % (kind, fault), rc == 1, (rc, rec and rec["rows"]))
        # the reply is recorded, not judged (Q27): an upload installed and booted passes
        for kind, fault, want in (("powercut", "no_reply", "fin"), ("kill", "bad_status", " 500")):
            rc, rec, dev, sup = case(P, tmp, kind, fault)
            r = rows_of(rec)
            replies = [x[2] for x in (rec or {}).get("rows", []) if x[0] == "reply"]
            check("%s: PASS on %s (installed and booted)" % (kind, fault),
                  rc == 0 and r.get("other") and r.get("back"), (rc, rec and rec["rows"]))
            check("%s: %s's reply recorded, not judged" % (kind, fault),
                  len(replies) == 2 and all(want in x for x in replies) and r.get("reply") is None,
                  replies)
        # refusals: nothing uploaded
        for label, kw in (("mode 3", {"mode": 3}), ("another image", {"running": "ab" * 32}),
                          ("--other the same", {"other": image(0x11)}), ("--at 1.5", {"at": 1.5})):
            rc, rec, dev, sup = case(P, tmp, "kill", **kw)
            check("refused: %s" % label, rc == 2 and not dev.uploads, (rc, dev.uploads))
        FakeSR.refusals[:] = []
        rc, rec, dev, sup = case(P, tmp, "powercut", supply_fault="refuse")
        check("powercut: a supply refusal reported, exit 1", rc == 1 and FakeSR.refusals,
              (rc, FakeSR.refusals))
    finally:
        gi_paths.remove_tree(tmp)


MUTANTS = [
    ("boot elf", 'ok = pg.get("elf_sha256") == dimg["elf_sha256"] and pg.get("mode") == 0',
     'ok = pg.get("mode") == 0'),
    ("kill reason", 'ok = ok and pg.get("reset_reason") == "SW"', 'ok = ok'),
    ("kill child", 'ok = bool(st.get("reached")) and rc == -signal.SIGKILL', 'ok = True'),
    ("reply judged", 'ok = after is not None and pg.get("elf_sha256") == want',
     'ok = (up.get("status") or "").split(" ")[1:2] in (["200"], ["303"]) and after is not None '
     'and pg.get("elf_sha256") == want'),
    ("upload elf", 'ok = after is not None and pg.get("elf_sha256") == want',
     'ok = after is not None'),
    ("back mode", 'ok = ok and pg.get("mode") == 0\n', 'ok = ok\n'),
    ("off read back", 'off_ok = (rec["off"]["read_back"] or {}).get("on") is False', 'off_ok = True'),
]


def mutants():
    src = open(TARGET).read()
    d = tempfile.mkdtemp(prefix="ucp_mut_", dir=os.environ.get("UC_TMP") or gi_paths.scratch("test_upload_cut_probe"))
    caught = 0
    try:
        for name, old, new in MUTANTS:
            if src.count(old) < 1:
                print("NOT APPLIED  %s" % name)
                continue
            p = os.path.join(d, "upload_cut_probe.py")
            open(p, "w").write(src.replace(old, new, 1))
            for f in ("image_elf_sha.py", "ota_failpaths_bench.py", "page_state.py", "wican_reboot.py"):
                shutil.copy(os.path.join(HERE, f), d)
            r = subprocess.run([sys.executable, "-B", os.path.abspath(__file__)],
                               env=dict(os.environ, UC_TARGET=p), capture_output=True, text=True,
                               timeout=900)
            ok = r.returncode != 0
            caught += ok
            print("%s  mutant %-14s %s" % ("ok  " if ok else "FAIL", name,
                                          "caught" if ok else "NOT CAUGHT"), flush=True)
    finally:
        gi_paths.remove_tree(d)
    print("\n%d of %d mutants caught" % (caught, len(MUTANTS)))
    return 0 if caught == len(MUTANTS) else 1


if __name__ == "__main__":
    if "--mutants" in sys.argv:
        sys.exit(mutants())
    suite(TARGET)
    print("\n%s" % ("all ok" if not FAILS else "%d FAILED: %s" % (len(FAILS), ", ".join(FAILS))))
    sys.exit(1 if FAILS else 0)
