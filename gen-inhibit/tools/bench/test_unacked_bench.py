#!/usr/bin/env python3
"""Test of what stays in unacked_bench.py (F5 on the bench) after the shared probe-analysis move (the
gen-inhibit reviewer's batch of 2026-12-02, item 1), with no bench. The plan, the echo check, the
processing of each answer, the tables, the control, the rejudge and the restart and stop rules are
shared/twai_port's probe_analysis/unacked_judge.py now, tested there (test_unacked_judge.py, 51
checks and 35 mutants). Here:
  - the analysis is loaded through gi_core_pin.use_probe_analysis, called before the import, and
    once; a refused pin refuses the run (exit 2) before anything else;
  - the query is unacked_judge.call_args joined with "&" after "/gi_txabort?";
  - the node reads only the trial ID unacked_judge names;
  - the hold node (HoldNode): START and RESET per hold, the window, the reader rule's voids, and the
    drain (the reviewer's answer (A), 2026-12-02): the window ends at the first empty read that started
    at or after the RESET's return (a read begun before it does not count), a trial frame read before it
    goes in rx at closed with its read time in rx_late,
    and no empty read within DRAIN_WAIT_S voids the hold (also with a live reader thread);
  - the rejudge writes <record>_rejudged.json from unacked_judge.rejudge_record and names the
    probe_analysis folder;
  - a call that cannot connect gives no status and its reason, no exception;
  - the start refusals: all shown, the X2 not held, the Kvaser not down, a frame in the quiet.
The analysis is a stand-in module here, so this test runs before and after the re-pin writes the
"shared/twai_port" entry; test_gi_core_pin.py tests the pin itself.

    python3.13 -B test_unacked_bench.py [--mutants]
--mutants applies each edit in MUTANTS to a copy in scratch/ and runs this test on it: each must
fail a check (test_unacked_bench_mutants.py runs it so). Gen-inhibit tester, 2026-11-27; cut to
the transport 2026-12-02.
"""
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.environ.get("UNACKED_BENCH_DIR") or HERE)
sys.path.insert(1, HERE)
import unacked_bench as B  # noqa: E402

fails = []
oks = 0


def check(name, cond, detail=""):
    global oks
    if cond:
        oks += 1
        print("ok   %s" % name)
    else:
        fails.append(name)
        print("FAIL %s  -- %s" % (name, str(detail)[-300:]))


def stand_in_judge(folder):
    """A stand-in unacked_judge.py in folder: call_args, TRIAL_ID, PLANS and rejudge_record."""
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "unacked_judge.py"), "w", encoding="utf-8") as f:
        f.write("TRIAL_ID = 0x7FE\nPLANS = {'smoke': {}}\n"
                "def call_args(call):\n    return ['phase=%s' % call['phase'], 'x=1', 'label=%s' % call['label']]\n"
                "def rejudge_record(rec):\n"
                "    rows = [dict(r, hold=dict(r['hold'])) if 'hold' in r else dict(r) for r in rec['rows']]\n"
                "    return dict(rec, rows=rows, tables={'t': 1}, control='passed', rejudged=True)\n"
                "def tables(rows):\n"
                "    return {'void_holds': sum(1 for r in rows if (r.get('hold') or {}).get('void'))}\n"
                "def control_failed(t):\n    return t['void_holds'] > 1\n")


def main():
    import gi_paths
    base = gi_paths.scratch("test_unacked_bench")
    real_core_pin = sys.modules.get("gi_core_pin")
    saved_path = list(sys.path)
    try:
        # 1. the loader: the pin checked, then the import, once
        probe = os.path.join(base, "probe_analysis")
        stand_in_judge(probe)
        seen = []

        class Refused(Exception):
            pass

        def use_ok():
            seen.append(("use", "unacked_judge" in sys.modules))
            sys.path.insert(0, probe)
            return probe

        sys.modules.pop("unacked_judge", None)
        sys.modules["gi_core_pin"] = types.SimpleNamespace(use_probe_analysis=use_ok, Refused=Refused)
        B._J[:] = []
        try:
            J = B.analysis()
            J2 = B.analysis()
        except Exception as e:      # noqa: BLE001  the checks below fail on it, not the test
            J = J2 = types.SimpleNamespace(__file__="raised %s: %s" % (type(e).__name__, e))
        check("analysis: gi_core_pin.use_probe_analysis is called before the import, and the module is the pinned folder's",
              seen == [("use", False)] and os.path.realpath(os.path.dirname(J.__file__)) == os.path.realpath(probe),
              (seen, getattr(J, "__file__", None)))
        check("analysis: loaded once", J2 is J and len(seen) == 1, seen)

        # 2. the query, the node's ID, the rejudge
        call = {"phase": "m2", "label": "M2a00", "hold_ms": 2000}
        check("the query: unacked_judge.call_args joined with & after /gi_txabort?",
              B.query(call) == "/gi_txabort?phase=m2&x=1&label=M2a00", B.query(call))
        class Msg(object):
            def __init__(self, i, data, err=False):
                self.arbitration_id, self.data, self.is_error_frame = i, data, err

        class ScriptBus(object):
            """recv gives each item in turn: a message, or an exception to raise; then stops the reader."""

            def __init__(self, items):
                self.items, self.node, self.shut = list(items), None, False

            def recv(self, timeout=None):
                if not self.items:
                    self.node._stop.set()
                    return None
                it = self.items.pop(0)
                if isinstance(it, BaseException):
                    raise it
                return it

            def shutdown(self):
                self.shut = True

        # 2a. the whole-run reader (the reviewer's reader rule, 2026-12-02)
        sb = ScriptBus([B.struct.error("unpack requires a buffer of 24 bytes"), Msg(0x7FE, b"\x00\x01\xab\x7e"),
                        Msg(0x123, b"\x00\x01\xab\x7e"), Msg(0x7FE, b"\x00\x00\x00\x00", err=True),
                        Msg(0x7FE, b"\x00\x02\xab\x7e"), RuntimeError("device gone"), Msg(0x7FE, b"\x00\x03\xab\x7e")])
        hn = B.HoldNode(sb, None, 0x7FE)
        sb.node = hn
        hn._read()
        check("reader: a struct.error is recorded and the reader goes on; only the trial ID, no error frame",
              len(hn.unpack_errors) == 1 and "24 bytes" in hn.unpack_errors[0][1]
              and [h for _t, h in hn.frames] == ["0001ab7e", "0002ab7e"], (hn.unpack_errors, hn.frames))
        check("reader: any other exception stops it, recorded with its time",
              hn.reader_error == "RuntimeError: device gone" and hn.reader_error_at is not None
              and len(sb.items) == 1, (hn.reader_error, sb.items))

        # 2b. the holds: START and RESET through gs_mode, the window, the reader rule's voids
        clock = []

        def gs(bus, start):
            seen_modes.append(start)
            return clock.pop(0)

        seen_modes = []
        hn = B.HoldNode(object(), gs, 0x7FE)
        hn.frames[:] = [(10.5, "0001ab7e"), (13.0, "0002ab7e"), (20.5, "0003ab7e")]
        hn.unpack_errors[:] = [(11.0, "unpack requires a buffer of 24 bytes"), (15.0, "unpack requires a buffer")]
        clock[:] = [(10.0, 10.001), (11.999, 12.0), (20.0, 20.001), (21.999, 22.0)]
        hn.empties.extend([9.0, 12.004, 12.014, 22.006])
        h1 = hn.down(hn.up())
        h2 = hn.down(hn.up())
        sm = hn.summary()
        check("hold: START then RESET through gs_mode; up from the START's call, down at the RESET's return",
              seen_modes == [True, False, True, False] and h1["open_called"] == 10.0 and h1["opened"] == 10.001
              and h1["closed"] == 12.0, (seen_modes, h1))
        check("hold: the trial frames read inside its window only",
              [x for _t, x in h1["rx"]] == ["0001ab7e"] and [x for _t, x in h2["rx"]] == ["0003ab7e"], (h1["rx"], h2["rx"]))
        check("reader rule: a struct.error inside the hold's window voids that hold",
              "struct.error inside the hold" in str(h1["void"]), h1["void"])
        check("reader rule: one outside every window is recorded only (the next hold not void)",
              h2["void"] is None and [e[0] for e in sm["unpack_errors_outside_holds"]] == [15.0]
              and [e[0] for e in sm["unpack_errors_inside_holds"]] == [11.0], (h2["void"], sm))
        hn = B.HoldNode(object(), gs, 0x7FE)
        clock[:] = [(30.0, 30.001), (31.999, 32.0), (40.0, 40.001), (41.999, 42.0)]
        n3 = hn.up()
        hn.reader_error, hn.reader_error_at = "OSError: gone", 31.0     # the reader stops during the hold
        h3 = hn.down(n3)
        h4 = hn.down(hn.up())
        check("reader rule: a reader that stopped inside a hold voids it, and every later hold",
              "stopped at 31.000 s, inside the hold" in str(h3["void"]) and "before this hold" in str(h4["void"]),
              (h3["void"], h4["void"]))

        def gs_fail(which):
            def g(bus, start):
                if start == which:
                    raise RuntimeError("MODE transfer failed")
                return (1.0, 1.001) if start else (2.999, 3.0)
            return g

        hs = B.HoldNode(object(), gs_fail(True), 0x7FE)
        h5 = hs.down(hs.up())
        hr = B.HoldNode(object(), gs_fail(False), 0x7FE)
        h6 = hr.down(hr.up())
        check("a START that fails: that hold void, with the error", "START failed" in str(h5["void"])
              and "START: RuntimeError" in str(h5["error"]) and hs.reset_failed is None, h5)
        check("a RESET that fails: that hold void, and reset_failed set (the plan stops)",
              "RESET failed" in str(h6["void"]) and hr.reset_failed and "RESET: RuntimeError" in hr.reset_failed, h6)

        # 2b'. THE DRAIN (the reviewer's answer (A), 2026-12-02): the window ends at the first empty read after
        # the RESET's return; a trial frame read in (closed, drained] goes in rx at closed, its read time in rx_late
        hd = B.HoldNode(object(), gs, 0x7FE)
        clock[:] = [(50.0, 50.001), (51.999, 52.0)]
        hd.frames[:] = [(51.0, "0004ab7e"), (52.003, "0005ab7e"), (52.009, "0006ab7e")]
        hd.empties.extend([51.5, 52.001, 52.008, 52.02])
        h7 = hd.down(hd.up())
        check("drain: the window ends at the first empty read after the RESET's return; both times recorded",
              h7["closed"] == 52.0 and h7["drained"] == 52.001 and hd.windows == [(50.0, 52.001)], (h7, hd.windows))
        hd2 = B.HoldNode(object(), gs, 0x7FE)
        clock[:] = [(60.0, 60.001), (61.999, 62.0)]
        hd2.frames[:] = [(61.0, "0007ab7e"), (62.003, "0008ab7e"), (62.03, "0009ab7e")]
        hd2.empties.extend([62.005, 62.04])
        h8 = hd2.down(hd2.up())
        check("drain: a trial frame read after closed and before that empty read goes in rx at closed",
              h8["rx"] == [(61.0, "0007ab7e"), (62.0, "0008ab7e")] and h8["void"] is None, h8)
        check("drain: its real read time kept in rx_late; a frame after the empty read is not the hold's",
              h8["rx_late"] == [(62.003, "0008ab7e")], h8["rx_late"])
        hd3 = B.HoldNode(object(), gs, 0x7FE)
        clock[:] = [(70.0, 70.001), (71.999, 72.0)]
        hd3.empties.extend([71.5])                 # an empty read before the RESET only
        t_w = time.perf_counter()
        h9 = hd3.down(hd3.up())
        check("drain: no empty read within DRAIN_WAIT_S of the RESET's return voids the hold",
              h9["drained"] is None and "no empty read after RESET" in str(h9["void"])
              and B.DRAIN_WAIT_S == 1.0, h9)
        check("drain: the wait does not outlast DRAIN_WAIT_S past the RESET's return", time.perf_counter() - t_w < 0.5,
              time.perf_counter() - t_w)

        # 2b''. the drain with a live reader: a frame acknowledged before the RESET reaches the reader after it
        class LateBus(object):
            def __init__(self):
                self.late, self.lock = [], threading.Lock()

            def recv(self, timeout=None):     # a frame that comes during the read is returned by it
                time.sleep(0.002)
                with self.lock:
                    if self.late:
                        return self.late.pop(0)
                return None

        lb = LateBus()

        def gs_live(bus, start):
            t = time.perf_counter()
            if not start:
                with lb.lock:
                    lb.late[:] = [Msg(0x7FE, b"\x00\x0a\xab\x7e")]
            return t, time.perf_counter()

        hl = B.HoldNode(lb, gs_live, 0x7FE).start()
        try:
            time.sleep(0.01)
            n10 = hl.up()
            time.sleep(0.01)
            h10 = hl.down(n10)
        finally:
            hl.stop()
        check("drain, live reader: the late frame is the hold's (rx at closed, rx_late after it), not void",
              h10["void"] is None and h10["rx"] == [(h10["closed"], "000aab7e")] and len(h10["rx_late"]) == 1
              and h10["closed"] < h10["rx_late"][0][0] < h10["drained"], h10)

        # 2b'''. only an empty read that STARTED at or after closed ends the drain (the reviewer, 2026-12-02):
        # a read begun before the RESET comes back empty just after closed while the frame is still on its way
        class UsbBus(object):
            """A read returns the late frame only if it began after the frame was ready (closed)."""

            def __init__(self):
                self.late, self.ready_at, self.lock = [], None, threading.Lock()
                self.inside = threading.Event()

            def recv(self, timeout=None):
                start = time.perf_counter()
                self.inside.set()
                time.sleep(0.005)
                with self.lock:
                    if self.late and self.ready_at is not None and start >= self.ready_at:
                        return self.late.pop(0)
                return None

        ub = UsbBus()

        def gs_usb_delay(bus, start):
            t = time.perf_counter()
            if not start:
                ub.inside.clear()
                ub.inside.wait(1.0)               # a read is under way: it began before the RESET's return
                with ub.lock:
                    ub.late[:] = [Msg(0x7FE, b"\x00\x0b\xab\x7e")]
                    ub.ready_at = time.perf_counter()
                return t, ub.ready_at
            return t, time.perf_counter()

        hu = B.HoldNode(ub, gs_usb_delay, 0x7FE).start()
        try:
            time.sleep(0.01)
            n11 = hu.up()
            time.sleep(0.01)
            h11 = hu.down(n11)
        finally:
            hu.stop()
        check("drain: an empty read begun before the RESET does not end the drain; the frame after it is the hold's",
              h11["void"] is None and h11["rx"] == [(h11["closed"], "000bab7e")] and h11["drained"] >= h11["closed"]
              and h11["rx_late"] and h11["rx_late"][0][0] < h11["drained"], h11)
        hq = B.HoldNode(object(), gs, 0x7FE)
        clock[:] = [(80.0, 80.001), (81.999, 82.0)]
        hq.empties.extend([81.9, 82.0, 82.01])
        h12 = hq.down(hq.up())
        check("drain: an empty read that started at closed itself counts (at or after)", h12["drained"] == 82.0, h12)

        # 2c. open_node: once, RESET at once; refused otherwise
        class Inno(object):
            def __init__(self, bus=None, err=None):
                self.bus, self.err, self.opens = bus, err, 0

            def open(self, bitrate=500000):
                self.opens += 1
                if self.err:
                    raise self.err
                return self.bus

        modes = []
        ob = ScriptBus([])
        inn = Inno(ob)
        nd, why = B.open_node(inn, lambda b, s: modes.append((b, s)) or (0.0, 0.0), 0x7FE)
        if nd is not None:
            ob.node = nd
            nd.stop()
        check("open_node: canmain opened once and put in RESET at once, the reader started",
              nd is not None and why is None and inn.opens == 1 and modes == [(ob, False)]
              and nd._t.ident is not None, (why, inn.opens, modes))
        nd2, why2 = B.open_node(Inno(err=OSError("no device")), lambda b, s: (0.0, 0.0), 0x7FE)
        ob3 = ScriptBus([])
        nd3, why3 = B.open_node(Inno(ob3), gs_fail(False), 0x7FE)
        check("open_node: an open that fails refuses the run", nd2 is None and "did not open" in str(why2), why2)
        check("open_node: a RESET that fails refuses the run, and the bus is shut",
              nd3 is None and "RESET failed" in str(why3) and ob3.shut, (why3, ob3.shut))

        # 2d. a node void on the row's hold, and in the rejudge
        rows = [{"node": {"void": "the node's reader caught 1 struct.error"}, "hold": {"void": None, "held": True}},
                {"node": {"void": "x"}, "hold": {"void": "the node came up early"}},
                {"node": {"void": None}, "hold": {"void": None}}, {"node": {"void": "y"}}]
        B.apply_node_voids(rows)
        check("apply_node_voids: a node void voids the row's hold; a hold already void keeps its reason",
              rows[0]["hold"]["void"].startswith("the node's reader") and rows[0]["hold"]["void_by"] == "node"
              and rows[1]["hold"]["void"] == "the node came up early" and rows[2]["hold"]["void"] is None
              and "hold" not in rows[3], rows)
        rec_path = os.path.join(base, "unacked_bench_x.json")
        with open(rec_path, "w", encoding="utf-8") as f:
            json.dump({"rows": [{"label": "a", "node": {"void": "reader"}, "hold": {"void": None}}]}, f)
        rc = B.rejudge(rec_path)
        with open(os.path.join(base, "unacked_bench_x_rejudged.json"), encoding="utf-8") as f:
            nr = json.load(f)
        check("the rejudge: unacked_judge.rejudge_record's record beside the old one, naming probe_analysis",
              rc == 0 and nr.get("rejudged") is True
              and nr.get("rejudged_from") == "unacked_bench_x.json"
              and os.path.realpath(nr.get("probe_analysis", "")) == os.path.realpath(probe), nr)
        check("the rejudge: the node's voids put back, the tables made again from them",
              nr["rows"][0]["hold"]["void"] == "reader" and nr["tables"] == {"void_holds": 1}, nr)

        # 3. a refused pin refuses the run before anything else
        def use_refused():
            raise Refused("the checkout ../shared-x/ is missing")

        sys.modules["gi_core_pin"] = types.SimpleNamespace(use_probe_analysis=use_refused, Refused=Refused)
        B._J[:] = []
        try:
            rc = B.main(["--plan", "smoke"])
        except BaseException as e:      # noqa: BLE001  the check below fails on it, not the test
            rc = "raised %s: %s" % (type(e).__name__, e)
        check("a refused pin: exit 2, nothing sent", rc == 2, rc)
        B._J[:] = []
    except Exception as e:      # noqa: BLE001  a failure, not a crash
        check("the loader, the query, the node and the rejudge ran without an exception", False,
              "%s: %s" % (type(e).__name__, e))
    finally:
        if real_core_pin is None:
            sys.modules.pop("gi_core_pin", None)
        else:
            sys.modules["gi_core_pin"] = real_core_pin
        sys.modules.pop("unacked_judge", None)
        sys.path[:] = saved_path
        gi_paths.remove_tree(base)

    # 4. a call that cannot connect
    host = B.HOST
    try:
        B.HOST = "127.0.0.1:9"       # nothing listens: refused, as a missing route is
        st, body = B.http_post("/gi_txabort?phase=m1", timeout=2.0)
    except Exception as e:          # noqa: BLE001  the check below fails on it, not the test
        st, body = "raised", str(e)
    finally:
        B.HOST = host
    check("a call that cannot connect gives no status and its reason, no exception", st is None and body, (st, body))

    # 5. start refusals
    good = {"x2_pins_start": "pins: TX (GPIO7) recessive -- read", "kvaser_link_start": {"down": True},
            "quiet_frames": 0}
    check("all shown: no refusal", B.start_refusal(good) is None, B.start_refusal(good))
    check("the X2 not held: refused", B.start_refusal(dict(good, x2_pins_start="pins: TX (GPIO7) driven -- x"))
          is not None, "x2")
    check("the Kvaser not down: refused",
          B.start_refusal(dict(good, kvaser_link_start={"down": False, "error": "up"})) is not None, "kvaser")
    check("a frame in the quiet: refused", B.start_refusal(dict(good, quiet_frames=3)) is not None, "quiet")

    print("\n%d ok, %d FAIL" % (oks, len(fails)))
    return 1 if fails else 0


MUTANTS = [
    ("a frame in the quiet not refused", "    if rec.get(\"quiet_frames\"):\n", "    if False:\n"),
    ("the Kvaser not checked", "    if kl.get(\"down\") is not True:\n", "    if False:\n"),
    ("a refused call raises", "    except (urllib.error.URLError, OSError) as e:", "    except urllib.error.HTTPError as e:"),
    # 2026-12-02: the shared analysis
    ("the analysis imported without the pin check", "        gi_core_pin.use_probe_analysis()\n", ""),
    ("the analysis loaded on every call", "    if not _J:\n", "    if True:\n        _J[:] = []\n"),
    ("the query not from call_args", '    return "/gi_txabort?" + "&".join(analysis().call_args(call))',
     '    return "/gi_txabort?phase=%s&label=%s" % (call["phase"], call["label"])'),
    ("the node reads every ID", "m.arbitration_id == self.trial_id:", "True:"),
    ("the rejudge without the probe_analysis folder",
     '    new["probe_analysis"] = os.path.dirname(os.path.abspath(J.__file__))\n', ""),
    ("a refused pin runs on", "        print(\"REFUSED: the pinned shared/twai_port probe_analysis did not load: %s: %s\" % (type(e).__name__, e))\n        return 2\n",
     "        J = None\n"),
    # 2026-12-02 (batch item 2): one open per run, START/RESET per hold, the reader rule
    ("struct.error stops the reader", "            except struct.error as e:   # the reviewer's rule: recorded, the reader goes on\n"
     "                self.unpack_errors.append((time.perf_counter(), str(e)))\n                continue\n", ""),
    ("the reader goes on after any exception", "                    self._cv.notify_all()\n                return\n",
     "                    self._cv.notify_all()\n                continue\n"),
    ("a struct.error inside a hold not voiding it", "        if bad and n[\"void\"] is None:\n", "        if False:\n"),
    ("a struct.error anywhere voids the hold", "        bad = [e for e in list(self.unpack_errors) if a <= e[0] <= b]\n",
     "        bad = list(self.unpack_errors)\n"),
    ("a reader stopped inside a hold not voiding it",
     "        if self.reader_error_at is not None and self.reader_error_at <= b and n[\"void\"] is None:\n",
     "        if False:\n"),
    ("later holds not voided after the reader stopped", "        if self.reader_error is not None:\n            n[\"void\"] = \"the node's reader stopped",
     "        if False:\n            n[\"void\"] = \"the node's reader stopped"),
    ("the frames not windowed", "        win = [f for f in list(self.frames) if a <= f[0] <= b]\n",
     "        win = list(self.frames)\n"),
    # 2026-12-02 (the reviewer's answer (A)): the drain
    ("no empty read not voiding the hold", "        if reset_ok and n[\"drained\"] is None and n[\"void\"] is None:\n",
     "        if False:\n"),
    ("the window ends at closed", "        b = n[\"drained\"] if n[\"drained\"] is not None else c\n", "        b = c\n"),
    ("a late frame at its read time", "+ [(c, h) for t, h in win if t > c]", "+ [(t, h) for t, h in win if t > c]"),
    ("rx_late not kept", "        n[\"rx_late\"] = [f for f in win if f[0] > c]\n", "        n[\"rx_late\"] = []\n"),
    ("the window to the last empty read", "                    return min(later)\n", "                    return max(later)\n"),
    ("empty reads not recorded", "                    self.empties.append(t_read)\n", "                    pass\n"),
    ("an empty read kept by its end", "                    self.empties.append(t_read)\n",
     "                    self.empties.append(time.perf_counter())\n"),
    ("only an empty read after closed counts", "                later = [t for t in self.empties if t >= after]\n",
     "                later = [t for t in self.empties if t > after]\n"),
    ("the drain waits longer", "DRAIN_WAIT_S = 1.0 ", "DRAIN_WAIT_S = 3.0 "),
    ("the node down at the RESET's call", "            _b, n[\"closed\"] = self.gs_mode(self.bus, False)\n",
     "            n[\"closed\"], _b = self.gs_mode(self.bus, False)\n"),
    ("a failed RESET not stopping the plan", "            self.reset_failed = n[\"error\"]\n", ""),
    ("open_node without the RESET", "        gs_mode(bus, False)\n    except Exception as e:      # noqa: BLE001  the run is refused; the open bus would acknowledge\n",
     "        pass\n    except Exception as e:      # noqa: BLE001  the run is refused; the open bus would acknowledge\n"),
    ("a node void not put on the hold", "        if nv and isinstance(h, dict) and not h.get(\"void\"):\n", "        if False:\n"),
    ("the rejudge without the node's voids",
     "    apply_node_voids(new[\"rows\"])           # the node's own voids, which the shared rejudge does not know\n", ""),
]


def mutants():
    import gi_paths
    src = open(os.path.join(HERE, "unacked_bench.py"), encoding="utf-8", newline="").read()
    if subprocess.run([sys.executable, "-B", os.path.abspath(__file__)], capture_output=True).returncode != 0:
        print("ERROR    control: the unmutated tool fails this test")
        return 1
    print("PASS     control: the unmutated tool passes this test")
    base = gi_paths.scratch("mutants-unacked_bench")
    killed = errors = 0
    try:
        for n, (name, old, new) in enumerate(MUTANTS, 1):
            if src.count(old) != 1:
                print("ERROR    m%d %s: edit matched %d times" % (n, name, src.count(old)))
                errors += 1
                continue
            d = os.path.join(base, "m%d" % n)
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, "unacked_bench.py"), "w", encoding="utf-8", newline="") as f:
                f.write(src.replace(old, new))
            r = subprocess.run([sys.executable, "-B", os.path.abspath(__file__)], capture_output=True, text=True,
                               env=dict(os.environ, UNACKED_BENCH_DIR=d, PYTHONDONTWRITEBYTECODE="1"))
            failed = [l for l in r.stdout.splitlines() if l.startswith("FAIL ")]
            dead = bool(failed) and "Traceback" not in r.stderr
            killed += dead
            print("%s m%d %s%s" % ("KILLED  " if dead else "SURVIVED", n, name,
                                   "  (%s)" % failed[0][:150] if failed else ""))
    finally:
        gi_paths.remove_tree(base)
    print("\n%d of %d killed by a check, %d errors" % (killed, len(MUTANTS), errors))
    return 0 if killed == len(MUTANTS) and not errors else 1


if __name__ == "__main__":
    sys.exit(mutants() if sys.argv[1:] == ["--mutants"] else main())
