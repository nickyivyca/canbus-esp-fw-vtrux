#!/usr/bin/env python3
"""Tests gi_bench_probe.py on loopback, against a fake measurement build (an HTTP server with
/gen_inhibit, /gi_bench and /gi_bench_erase, in the form agreed on 2026-12-29) and a fake supply.
Gen-inhibit tester, 2026-12-29. No hardware.

Each step passes on a good device, on two cores and on one. Then one fault at a time, and the row
that must fail is named: another row failing in its place is a failure of this test. The faults are
planted in the fake device's answers, so the whole path is tested: the request, the form, the judge,
the exit code and the record. The refusals exit 2, with nothing erased and no supply call.

--mutants runs the test on copies of the probe with one check changed. Each must make a check fail (a
crash of this test is not a kill), and the unmutated copy runs first as the control. If the probe itself
crashes in a case, that is the case's result: it gives no exit code, so the case's check fails.

    python3.13 -B gen-inhibit/tools/bench/test_gi_bench_probe.py [--mutants]
"""
import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gi_paths  # noqa: E402  scratch/ folders (AGENTS.md "Files and folders")

TARGET = os.environ.get("GBP_TARGET") or os.path.join(HERE, "gi_bench_probe.py")
FAILS = []
RATIO = {"wican_pro": 11.0, "wican_v3": 7.25}
LAST_SECTOR = {"wican_pro": {"ota_0": 0x4FD000, "ota_1": 0x9ED000}, "wican_v3": {"ota_0": 0x1C2000, "ota_1": 0x382000}}
TWO = [("wifi", 23, 0), ("tiT", 18, 0), ("httpd", 5, 0), ("Tmr Svc", 1, 0), ("esp_timer", 22, 0),
       ("IDLE0", 0, 0), ("ipc0", 24, 0), ("IDLE1", 0, 1), ("ipc1", 24, 1), ("the worker", 21, 1)]
ONE = [("wifi", 23, 0), ("tiT", 18, None), ("httpd", 5, 0), ("Tmr Svc", 1, 0), ("IDLE", 0, 0), ("the worker", 21, 0)]


def check(label, ok, detail=""):
    print("%s  %s%s" % ("ok  " if ok else "FAIL", label, "" if ok else "  -- %r" % (str(detail)[:500],)), flush=True)
    if not ok:
        FAILS.append(label)


def image(byte):
    b = bytearray(4096)
    b[0] = 0xE9
    b[0x20:0x24] = (0xABCD5432).to_bytes(4, "little")
    b[0xB0:0xD0] = bytes([byte]) * 32
    return bytes(b)


# ---------------------------------------------------------------- the fake device and supply --

class Device:
    """A good device. A case changes its fields, or gives `page` or `erased` to change an answer."""

    def __init__(self, board="wican_pro", tasks=TWO, cores=2, isr=1):
        self.board, self.cores, self.isr = board, cores, isr
        self.tasks = [{"name": n, "prio": p, "core": c} for n, p, c in tasks]
        self.elf, self.mode, self.t0 = "11" * 32, 0, time.time() - 100
        self.volts, self.erase, self.seq0 = 12.0, None, 0
        self.normal = self.dead = False
        self.page = self.erased = None      # callable(object) -> object or (status, object)
        self.gets = self.posts = 0

    def bench(self):
        self.gets += 1
        pin = round(self.volts * 1000 / RATIO[self.board])
        mv = pin * RATIO[self.board]
        d = {"elf_sha256": self.elf, "cores": self.cores, "uptime_ms": int((time.time() - self.t0) * 1000),
             "supply": {"pin_mv": pin, "mv": mv, "stock_mv": round(mv / 100) * 100 + 200},
             "tasks": self.tasks, "tasks_total": len(self.tasks), "twai_isr_core": self.isr, "erase": self.erase}
        return self.page(d) if self.page else d

    def do_erase(self):
        self.posts += 1
        seq = (self.erase or {}).get("seq", 0) + 1
        self.erase = {"seq": seq, "state": "done", "err": 0, "slot": "ota_1",
                      "offset": LAST_SECTOR[self.board]["ota_1"], "size": 4096, "mode": self.mode,
                      "erase_us": 30000 + 1000 * seq, "worker_gap_us": 31000 + 1000 * seq}
        r = self.erased(dict(self.erase)) if self.erased else (200, self.erase)
        code, obj = (200, r) if isinstance(r, dict) else r
        if code != 409:                     # the device keeps the erase that it answers with
            self.erase = obj
        return code, obj


def handler_for(dev):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def answer(self, code, obj):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if dev.dead:
                self.close_connection = True
            elif self.path == "/gen_inhibit":
                self.answer(200, {"mode": dev.mode, "uptime_ms": 5, "elf_sha256": dev.elf})
            elif self.path == "/gi_bench" and not dev.normal:
                r = dev.bench()
                self.answer(*(r if isinstance(r, tuple) else (200, r)))
            else:
                self.answer(404, {})

        def do_POST(self):
            if self.path == "/gi_bench_erase" and not dev.normal:
                self.answer(*dev.do_erase())
            else:
                dev.posts += 1
                self.answer(404, {})
    return H


class Supply:
    """The supply client's step, settle and live_read; the output's voltage is the device's."""

    def __init__(self, dev, SC, refuse_at=None, stuck=False, broken_at=None):
        self.dev, self.SC, self.refuse_at, self.stuck, self.broken_at = dev, SC, refuse_at, stuck, broken_at
        self.steps = []

    def step(self, v):
        self.steps.append(v)
        if v == self.refuse_at:
            raise self.SC.Refused("limit", "refused (K3)")
        if v == self.broken_at:
            raise OSError("the socket went away")
        if self.stuck and len(self.steps) > 2:
            raise self.SC.NotInForce("a step needs the output on")
        self.dev.volts = v

    def settle(self, v):
        return {"volts_out": self.dev.volts}

    def live_read(self):
        return {"volts_out": self.dev.volts, "amps_out": 0.08}


# ---------------------------------------------------------------- running a case --

class Bench:
    def __init__(self, P, tmp):
        self.P, self.tmp, self.n = P, tmp, 0
        self.image = os.path.join(tmp, "a.bin")
        with open(self.image, "wb") as f:
            f.write(image(0x11))
        self.other = os.path.join(tmp, "b.bin")
        with open(self.other, "wb") as f:
            f.write(image(0x22))
        P.GS.core()                         # the pinned core on sys.path, for its supply classes
        from vtrux_bench.run import supply_run
        self.SR = supply_run

    def run(self, dev, step, *args, image=None, supply=None):
        """(exit code, {row: ok}, the record or None, what was printed)"""
        P = self.P
        srv = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(dev))
        srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True).start()
        P.PS.HOST = "127.0.0.1:%d" % srv.server_address[1]
        os.environ["GI_WICAN_BOARD"] = dev.board
        if supply is not None:
            self.refusals = []

            class SR:
                SC = self.SR.SC
                report_refusal = staticmethod(self.refusals.append)
            P.GS.client = lambda: (supply, {"plan": {"volts": 12.0, "amps": 0.2}}, SR)
        self.n += 1
        out = os.path.join(self.tmp, "%d.json" % self.n)
        argv = [step, "--out", out, *args] + ([] if step == "absent" else ["--image", image or self.image])
        said = io.StringIO()
        try:
            with contextlib.redirect_stdout(said):
                rc = P.main(argv)
        except Exception as e:      # noqa: BLE001  the probe crashed: no exit code, so the case's check fails
            rc = "the probe crashed: %s: %s" % (type(e).__name__, e)
        finally:
            srv.shutdown()
            srv.server_close()
        rec = None
        if os.path.exists(out):
            with open(out, encoding="utf-8") as f:
                rec = json.load(f)
        rows = {}
        for r in (rec or {}).get("rows", []):
            rows[r[0]] = r[1] if rows.get(r[0], True) is not False else False
        return rc, rows, rec, said.getvalue()

    def good(self, label, dev, step, *args, **kw):
        rc, rows, rec, said = self.run(dev, step, *args, **kw)
        check(label, rc == 0 and rows and False not in rows.values(), (rc, said))
        return rows, rec, said

    def fault(self, label, row, dev, step, *args, also=(), **kw):
        """Exit 1, `row` fails, and no other row but those in `also`"""
        rc, rows, rec, said = self.run(dev, step, *args, **kw)
        bad = {r for r, ok in rows.items() if ok is False}
        check("%s: %s fails" % (label, row), rc == 1 and row in bad and bad <= {row, *also}, (rc, sorted(bad), said))
        return rec, said

    def refused(self, label, word, dev, step, *args, **kw):
        rc, rows, rec, said = self.run(dev, step, *args, **kw)
        check("refused: %s" % label, rc == 2 and "REFUSED" in said and word in said and rec is None and not dev.posts,
              (rc, said, dev.posts))


def changed(dev, **kw):
    for k, v in kw.items():
        setattr(dev, k, v)
    return dev


def tasks_with(change):
    """TWO with one task's core or priority changed, a task added (3 fields) or taken out (None)"""
    out = [t for t in TWO if t[0] not in change] + [(n, *v) for n, v in change.items() if v]
    return Device(tasks=out)


# ---------------------------------------------------------------- the cases --

def case_tasks(B):
    rows, rec, said = B.good("tasks: two cores pass", Device(), "tasks", "--wait", "1")
    check("tasks: every task is in the record and printed", len(rec["bench"]["tasks"]) == len(TWO)
          and all(t[0] in said for t in TWO), said)
    B.good("tasks: one core passes, with a task of no affinity", Device(tasks=ONE, cores=1, isr=0), "tasks",
           "--one-core", "--wait", "1")
    B.good("tasks: the OBD has one core", Device("wican_v3", tasks=ONE, cores=1, isr=0), "tasks", "--wait", "1")
    B.fault("a one-core image called two-core", "cores", Device(tasks=ONE, cores=1, isr=0), "tasks", "--wait", "1",
            also=("network", "can", "free", "isr"))
    B.fault("a two-core image called one-core", "cores", Device(), "tasks", "--one-core", "--wait", "1", also=("isr",))
    B.fault("a list cut short", "whole", changed(Device(), page=lambda d: dict(d, tasks_total=len(TWO) + 1)), "tasks")
    for name, prio in (("wifi", 23), ("tiT", 18), ("httpd", 5), ("Tmr Svc", 1)):
        B.fault("%s with no core" % name, "network", tasks_with({name: (prio, None)}), "tasks", also=("free",))
        B.fault("no %s task" % name, "network", tasks_with({name: None}), "tasks")
    B.fault("the HTTP server on the CAN core", "network", tasks_with({"httpd": (5, 1)}), "tasks", also=("can",))
    B.fault("another task on the CAN core", "can", tasks_with({"stock's": (5, 1)}), "tasks")
    B.fault("the worker on core 0", "can", tasks_with({"the worker": (21, 0)}), "tasks")
    B.fault("the worker at lwIP's priority, 18", "can", tasks_with({"the worker": (18, 1)}), "tasks")
    B.fault("the CAN core's task at another priority", "can", tasks_with({"the worker": (17, 1)}), "tasks")
    B.fault("one core, no worker", "can", Device(tasks=ONE[:-1], cores=1, isr=0), "tasks", "--one-core")
    B.fault("a task without a core", "free", tasks_with({"loose": (3, None)}), "tasks")
    B.fault("a task without a core, another named", "free", tasks_with({"loose": (3, None)}), "tasks", "--free", "other=IDF")
    _, rec, said = B.good("tasks: a named task without a core passes", tasks_with({"loose": (3, None)}), "tasks",
                          "--free", "loose=ESP-IDF makes it so")
    check("tasks: its reason is in the record and printed", rec["free"] == {"loose": "ESP-IDF makes it so"}
          and "ESP-IDF makes it so" in said, said)
    B.refused("--free with no reason", "NAME=WHY", Device(), "tasks", "--free", "loose=")
    B.fault("the interrupt on core 0", "isr", Device(isr=0), "tasks")
    _, said = B.fault("no interrupt seen", "isr", Device(isr=None), "tasks", "--wait", "0.6")
    check("tasks: no interrupt says that it needs traffic", "traffic" in said, said)
    dev = Device(isr=None)
    dev.page = lambda d: dict(d, twai_isr_core=1 if dev.gets > 3 else None)
    B.good("tasks: an interrupt that comes later is waited for", dev, "tasks", "--wait", "5")


FAST = ("--dwell", "0", "--every", "0", "--reads", "2")


def supply_case(B, dev, volts="9,12,15", **kw):
    return dict(supply=Supply(dev, B.SR.SC, **kw)), ("supply", "--volts", volts) + FAST


def case_supply(B):
    for board in ("wican_pro", "wican_v3"):
        dev = Device(board, *((ONE, 1, 0) if board == "wican_v3" else ()))
        kw, args = supply_case(B, dev)
        rows, rec, said = B.good("supply, %s: passes" % board, dev, *args, **kw)
        check("supply, %s: the steps, then the run's setpoint" % board, kw["supply"].steps == [9.0, 12.0, 15.0, 12.0],
              kw["supply"].steps)
        fig = rec["figures"]
        check("supply, %s: the ratio is measured at each step and by the line" % board, len(fig["at"]) == 3
              and all(abs(x["ratio"] - RATIO[board]) < 0.02 for x in fig["at"])
              and abs(fig["line"]["ratio"] - RATIO[board]) < 0.02 and abs(fig["line"]["offset_mv"]) < 30, fig)

    def volts_off(d):       # the divider is 2 % off, with 100 mV of a diode: the reading is still the ratio's
        pin = round((dev.volts * 1000 - 100) / (11 * 1.02))
        return dict(d, supply={"pin_mv": pin, "mv": pin * 11, "stock_mv": round(pin * 11 / 100) * 100 + 200})
    dev = changed(Device(), page=volts_off)
    kw, args = supply_case(B, dev, "9,10,11,12,13,14,15")
    rows, rec, said = B.good("supply: another ratio is a figure, not a FAIL", dev, *args, **kw)
    check("supply: the line finds that ratio and the 100 mV", abs(rec["figures"]["line"]["ratio"] - 11.22) < 0.02
          and abs(rec["figures"]["line"]["offset_mv"] - 100) < 25, rec["figures"])

    def fault(label, row, page, also=()):
        dev = Device()
        dev.page = lambda d: page(dev, d)
        kw, args = supply_case(B, dev)
        rec, said = B.fault("supply, " + label, row, dev, *args, also=also, **kw)
        check("supply, %s: the run's setpoint at the end" % label, dev.volts == 12.0, dev.volts)

    def with_supply(d, **kw):
        return dict(d, supply=dict(d["supply"], **kw))
    fault("one null reading", "read", lambda dev, d: with_supply(d, mv=None) if dev.volts == 15 else d)
    fault("no answer at 9 V", "read", lambda dev, d: (503, {}) if dev.volts == 9 else d)
    fault("the ratio not the board's", "own", lambda dev, d: with_supply(d, mv=d["supply"]["pin_mv"] * 11.2,
                                                                         stock_mv=d["supply"]["pin_mv"] * 11.2 + 200))
    fault("stock without its 0.2 V", "stock", lambda dev, d: with_supply(d, stock_mv=d["supply"]["stock_mv"] - 200))
    fault("a restart at 9 V", "boot", lambda dev, d: dict(d, uptime_ms=d["uptime_ms"] - (90000 if dev.volts >= 12 and dev.gets > 3 else 0)))
    fault("another image after a step", "boot", lambda dev, d: dict(d, elf_sha256="22" * 32) if dev.volts == 15 else d)

    dev = Device()
    kw, args = supply_case(B, dev, refuse_at=15.0)
    rec, said = B.fault("supply, a refused step", "supply", dev, *args, also=("read",), **kw)
    check("supply, a refused step: told to the runner, and the setpoint at the end", len(B.refusals) == 1
          and dev.volts == 12.0, (B.refusals, dev.volts))
    dev = Device()
    kw, args = supply_case(B, dev, broken_at=15.0)
    B.fault("supply, a fault that is no refusal", "supply", dev, *args, also=("read",), **kw)
    check("supply, a fault that is no refusal: not told as one", not B.refusals and dev.volts == 12.0, B.refusals)
    dev = Device()
    kw, args = supply_case(B, dev, stuck=True)
    B.fault("supply, not restored", "restored", dev, *args, also=("supply", "read"), **kw)
    dev, sup = Device(), None
    sup = Supply(dev, B.SR.SC)
    B.refused("supply, another image", "--image is", dev, "supply", *FAST, image=B.other, supply=sup)
    check("refused: no supply call", not sup.steps, sup.steps)


QUICK = ("--count", "3", "--gap", "0", "--bus", "replay")


def case_erase(B):
    rows, rec, said = B.good("erase: passes in mode 3", changed(Device(), mode=3), "erase", "--mode", "3", *QUICK)
    check("erase: the figures", rec["figures"]["erase_us"] == {"n": 3, "min": 31000, "median": 32000, "max": 33000}
          and rec["figures"]["worker_gap_us"]["max"] == 34000, rec["figures"])
    check("erase: each POST's times are kept", len(rec["posts"]) == 3
          and all(p["epoch_answered"] >= p["epoch_sent"] > 1e9 for p in rec["posts"]), rec["posts"])
    check("erase: under replay the gap is a measure", "no measure" not in said, said)
    dev = Device("wican_v3", tasks=ONE, cores=1, isr=0)
    dev.erase = {"seq": 7, "state": "done"}
    _, _, said = B.good("erase: passes on the OBD, after seven earlier erases", dev, "erase", "--mode", "0", "--count", "2",
                        "--gap", "0", "--bus", "quiet")
    check("erase: on a quiet bus the gap is said to be no measure", "no measure" in said, said)

    def fault(label, row, erased, also=(), **kw):
        return B.fault("erase, " + label, row, changed(Device(), erased=erased, **kw), "erase", "--mode", "0", *QUICK, also=also)
    fault("a 500 with the object", "reply", lambda e: (500, dict(e, state="failed", err=0x107, worker_gap_us=None)))
    fault("a 500 with an object that says done", "reply", lambda e: (500, e))
    rec, said = fault("a 409", "reply", lambda e: (409, {"error": "firmware update"}), also=("kept",))
    check("erase, a 409: its reason is printed", "firmware update" in said, said)
    fault("a 200 not done", "reply", lambda e: dict(e, state="failed"))
    fault("a 200 with an error", "reply", lambda e: dict(e, err=1))
    fault("no gap", "reply", lambda e: dict(e, worker_gap_us=None))
    fault("the last one fails", "reply", lambda e: (500, dict(e, state="failed")) if e["seq"] == 3 else e, also=("seq",))
    fault("a seq left out", "seq", lambda e: dict(e, seq=e["seq"] + 1))
    fault("the first sector", "sector", lambda e: dict(e, offset=0x500000))
    fault("an offset in the slot", "sector", lambda e: dict(e, offset=0x4ED000))
    fault("two sectors", "sector", lambda e: dict(e, size=8192))
    fault("the other slot's address", "sector", lambda e: dict(e, slot="ota_0"))
    fault("no slot of the board", "sector", lambda e: dict(e, slot="factory"))
    fault("both slots", "sector", lambda e: dict(e, slot="ota_0", offset=0x4FD000) if e["seq"] == 2 else e)
    fault("made in another mode", "mode", lambda e: dict(e, mode=2))
    dev = Device()

    def drops(e):
        dev.mode = 1 if e["seq"] == 3 else 0
        return e
    B.fault("erase, the device left the mode", "mode", changed(dev, erased=drops), "erase", "--mode", "0", *QUICK)
    dev = Device()

    def restarts(e):
        dev.t0 = time.time()
        return e
    B.fault("erase, a restart", "boot", changed(dev, erased=restarts), "erase", "--mode", "0", *QUICK)
    dev = Device()

    def dies(e):
        dev.dead = True
        return 200, e
    B.fault("erase, no answer after", "boot", changed(dev, erased=dies), "erase", "--mode", "0", "--count", "1", "--bus", "replay")
    dev = Device()
    dev.page = lambda d: dict(d, erase=None)
    B.fault("erase, not on the page after", "kept", dev, "erase", "--mode", "0", *QUICK)
    B.refused("another mode than --mode", "in mode 3", changed(Device(), mode=3), "erase", "--mode", "0", *QUICK)
    B.refused("an erase runs", "the erase before", changed(Device(), erase={"seq": 1, "state": "running"}), "erase", "--mode", "0", *QUICK)


def case_form(B):
    B.refused("a normal build", "not a measurement build", changed(Device(), normal=True), "tasks")
    B.refused("another image", "--image is", Device(), "erase", "--mode", "0", *QUICK, image=B.other)
    B.refused("no image file", "--image:", Device(), "tasks", image=os.path.join(B.tmp, "none.bin"))
    for label, word, page in (
            ("no elf_sha256", "elf_sha256", lambda d: dict(d, elf_sha256=None)),
            ("cores a string", "cores", lambda d: dict(d, cores="2")),
            ("no tasks_total", "tasks_total", lambda d: {k: v for k, v in d.items() if k != "tasks_total"}),
            ("a supply field left out", "supply", lambda d: dict(d, supply={"pin_mv": 1, "mv": 2})),
            ("no task", "tasks", lambda d: dict(d, tasks=[], tasks_total=0)),
            ("a task with no core field", "tasks", lambda d: dict(d, tasks=[{"name": "a", "prio": 1}])),
            ("a core that is not there", "tasks", lambda d: dict(d, tasks=[{"name": "a", "prio": 1, "core": 2147483647}])),
            ("an interrupt core that is not there", "twai_isr_core", lambda d: dict(d, twai_isr_core=2)),
            ("no erase field", "erase", lambda d: {k: v for k, v in d.items() if k != "erase"})):
        B.refused("the form: %s" % label, "agreed form: %s" % word, changed(Device(), page=page), "tasks")
    dev = Device()
    dev.board = "x2"
    B.refused("no WiCAN board", "GI_WICAN_BOARD", dev, "tasks")


def case_absent(B):
    dev = changed(Device(), normal=True)
    B.good("absent: a normal build passes", dev, "absent")
    check("absent: both addresses were asked", dev.posts == 1, dev.posts)
    dev = Device()
    B.fault("absent, a measurement build", "get", dev, "absent", also=("post",))
    check("absent: a measurement build is not made to erase", dev.posts == 0, dev.posts)
    dev = Device()
    dev.page = lambda d: (404, {})
    B.fault("absent, only the erase is there", "post", dev, "absent")


def main():
    spec = importlib.util.spec_from_file_location("gbp_target", TARGET)
    P = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(P)
    tmp = gi_paths.scratch("test_gi_bench_probe")
    B = Bench(P, tmp)
    for case in (case_tasks, case_supply, case_erase, case_form, case_absent):
        case(B)
    print("\n%d failed" % len(FAILS))
    return 1 if FAILS else 0


MUTANTS = [
    ("the image's cores are not looked at", '("cores", d["cores"] == want,', '("cores", True,'),
    ("a list cut short passes", 'len(tasks) == d["tasks_total"],', "True,"),
    ("a missing network task passes", 'rows.append(("network", not missing and not off,', 'rows.append(("network", not off,'),
    ("a network task may have no core", "any(c != NET_CORE for c in by[n])", "any(c == 1 for c in by[n])"),
    ("any task may be on the CAN core", 'ok = len(own) == 1 and own[0]["prio"] == WORKER_PRIO',
     'ok = any(t["prio"] == WORKER_PRIO for t in own)'),
    ("the CAN core's task may have any priority", 'ok = len(own) == 1 and own[0]["prio"] == WORKER_PRIO', "ok = len(own) == 1"),
    ("one core: the worker is not looked for", "        ok = len(own) == 1\n", "        ok = True\n"),
    ("one core: lwIP's task is the worker", ' and t["name"] != "tiT"]', "]"),
    ("a task without a core passes", 'rows.append(("free", not bad,', 'rows.append(("free", True,'),
    ("a --free with no reason is taken", "or not why.strip()", ""),
    ("the interrupt's core is not judged", 'rows.append(("isr", isr == can,', 'rows.append(("isr", True,'),
    ("no interrupt passes", 'rows.append(("isr", isr == can,', 'rows.append(("isr", isr in (None, can),'),
    ("no wait for an interrupt", 'while d["twai_isr_core"] is None and', "while False and"),
    ("a one-core image is judged as two", "in TWO_CORES and not a.one_core", "in TWO_CORES"),
    ("a null reading passes", 'rows = [("read", bool(steps) and not holes,', 'rows = [("read", True,'),
    ("the ratio is not the board's", 'judge_supply(rec["steps"], board["supply_ratio"])', 'judge_supply(rec["steps"], (11, 1))'),
    ("mv is not compared with the pin", '("own", bool(good) and not own,', '("own", True,'),
    ("stock's 0.2 V is not looked at", '("stock", bool(good) and not stock,', '("stock", True,'),
    ("a restart passes", "        if b[1] < a[1]:\n", "        if False:\n"),
    ("another image after passes", "    if len(elfs) != 1:\n", "    if False:\n"),
    ("the setpoint is not put back", '        client.step(plan["volts"])\n', "        pass\n"),
    ("a supply not restored passes", 'rows + [("restored",) + restored]', "rows"),
    ("a refusal is not told to the runner", "            SR.report_refusal(refusal)", "            pass"),
    ("every fault is told as a refusal", "        if GS.is_refusal(refusal, SR):\n", "        if True:\n"),
    ("a supply fault passes", 'rows.insert(0, ("supply", False,', 'rows.insert(0, ("supply", None,'),
    ("the line has no offset", "return slope, my - slope * mx", "return slope, 0.0"),
    ("a POST's status is not looked at", 'if p["status"] != 200 else []', "if False else []"),
    ("a failed erase passes", '    if e.get("state") != "done":\n', "    if False:\n"),
    ("an erase's error passes", '    if e.get("err") != 0:\n', "    if False:\n"),
    ("a gap left out passes", '"erase_us", "worker_gap_us") if not is_int', '"erase_us") if not is_int'),
    ("the seq is not judged", 'rows.append(("seq", seqs == want,', 'rows.append(("seq", True,'),
    ("the earlier erases are forgotten", '(last or {}).get("seq", 0), a.mode', "0, a.mode"),
    ("any address passes", '             or e["offset"] != board["slots"][e["slot"]] + board["slot_size"] - SECTOR]', "             ]"),
    ("any size passes", 'or e["size"] != SECTOR\n', "\n"),
    ("both slots pass", "not wrong and len(slots) == 1", "not wrong"),
    ("the erase's mode is not judged", 'modes == [mode] and page_after', "page_after"),
    ("the mode after is not judged", 'modes == [mode] and page_after.get("mode") == mode', "modes == [mode]"),
    ("the page after is not compared", 'same = after["erase"] == rec["posts"][-1]["erase"]', "same = True"),
    ("a quiet bus's gap is a measure", '"" if bus == "replay" else', '"" if True else'),
    ("another mode is erased in", '    if before.get("mode") != a.mode:\n', "    if False:\n"),
    ("a running erase is not looked at", 'last.get("state") == "running" or ', ""),
    ("another image is measured", "            if got != want:\n", "            if False:\n"),
    ("the form is not looked at", "    if bad:\n        raise Refused(\"GET %s: not the agreed form", "    if False:\n        raise Refused(\"GET %s: not the agreed form"),
    ("absent: the GET is not judged", '[("get", st == 404,', '[("get", True,'),
    ("absent: a measurement build is made to erase", "    if st != 404:\n        return rows", "    if False:\n        return rows"),
    ("absent: the POST is not judged", '[("post", st == 404,', '[("post", True,'),
    ("a FAIL exits 0", "return 0 if rows and all(ok is not False for _, ok, _ in rows) else 1", "return 0"),
]


def mutants():
    base = gi_paths.scratch("mutants-test_gi_bench_probe")
    with open(os.path.join(HERE, "gi_bench_probe.py"), encoding="utf-8") as f:
        src = f.read().replace("HERE = os.path.dirname(os.path.abspath(__file__))", "HERE = %r" % HERE)
    killed = errors = 0

    def run(text, n):
        path = os.path.join(base, "m%d.py" % n)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        r = subprocess.run([sys.executable, "-B", os.path.abspath(__file__)], capture_output=True, text=True,
                           timeout=600, env=dict(os.environ, GBP_TARGET=path))
        return r, [ln for ln in r.stdout.splitlines() if ln.startswith("FAIL")], "Traceback" in r.stderr

    r, fails, crash = run(src, 0)
    control = r.returncode == 0 and not fails and not crash
    print("%s control: the unmutated copy (exit %d, %d FAIL)" % ("PASS    " if control else "FAILED  ",
                                                                 r.returncode, len(fails)), flush=True)
    for n, (name, old, new) in enumerate(MUTANTS, 1):
        if src.count(old) != 1:
            print("ERROR    m%d %s: edit matched %d times" % (n, name, src.count(old)), flush=True)
            errors += 1
            continue
        r, fails, crash = run(src.replace(old, new), n)
        killed += bool(fails)
        print("%s m%d %s%s" % ("KILLED  " if fails else "SURVIVED", n, name,
                               ("; " + fails[0][:100]) if fails else (", CRASHED" if crash else "")), flush=True)
    print("\n%d of %d killed by a check, %d errors; the control %s"
          % (killed, len(MUTANTS), errors, "passes" if control else "DOES NOT PASS"))
    return 0 if killed == len(MUTANTS) and not errors and control else 1


if __name__ == "__main__":
    sys.exit(mutants() if "--mutants" in sys.argv else main())
