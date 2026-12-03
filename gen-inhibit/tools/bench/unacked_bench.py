#!/usr/bin/env python3
"""F5 on the bench: the C3's TS bit between unacknowledged resends, and what the abort does during
an attempt and in the idle (shared/twai_port T13, the 2026-11-27 addition; gen-inhibit tracker F5;
the gen-inhibit reviewer's request and answer (b), 2026-11-27). A measurement: it gives figures,
not a verdict, apart from the positive control. Gen-inhibit tester, 2026-11-27.

    GI_RUNS_DIR=<dir> python3.13 -B unacked_bench.py [--plan full|smoke] [--seed N]
    python3.13 -B unacked_bench.py --rejudge <record.json>

Needs the TWAI_PORT_TXABORT_PROBE measurement build (`_txabort`) with the no-acknowledge modes
and `hold_ms` (shared/twai_port test_app/README.md, "The no-acknowledge modes"), the X2 held in
ROM download mode, and the bench lock (the chain runner's).

THE ANALYSIS IS SHARED (the gen-inhibit reviewer's batch of 2026-12-02, item 1). The plan of calls,
each call's arguments and their echo check, each answer processed into its summary and hold
check, the tables, the positive control, the rejudge of a saved record, the restart and stop rules
and the hold's timing constants are shared/twai_port's probe_analysis/unacked_judge.py (with
unacked_analysis.py), moved there unchanged from this file and gen-inhibit's unacked_analysis.py
at gen-inhibit/main 74555175 by the charge-interposer tester, 2026-11-28 (its README has the
function map). They are loaded from the checkout of the tag the "shared/twai_port" entry of
firmware/shared_pins.json pins, checked through git (gi_core_pin.use_probe_analysis: shared/tools
R23), when first needed (analysis()); a refused pin refuses the run (exit 2). What stays here is
the transport and the bench: the HTTP POST and its timeout, the hotspot rejoin and the status page,
the acknowledging node's open and close (Node, run_call), the start refusals, the record's file
and the console line. The record names the probe_analysis folder it was judged with.

THE BUS (as nonode_bench.py; bench-holder.md, canctl roles). On CAN1: the WiCAN, the X2's CAN1,
the Kvaser, the PCAN and canmain. canchg is on the X2's CAN2 and is never opened.
  Kvaser   link DOWN, read back at the start: an up kvaser link ACKs with no socket open
  canmain  held for libusb for the run (kvaser_bus.innomaker_held). Closed, it is silent; opened
           (gs_usb has no listen-only), it ACKs: it is the acknowledging node of the hold. Each
           frame it receives while open is recorded: a frame it received went out
  PCAN     PASSIVE (listen-only), the witness for the whole run; it never ACKs
  X2       held in ROM download mode, CAN1 TX not driven (x2_hold.py pins, start and end)
START REFUSALS (exit 2, nothing sent): the X2 not shown held; the Kvaser's link not down; any frame
on the witness in QUIET_S of quiet before the first call (another node is sending).

THE CALLS, THE STACK AND THE TIMING: unacked_judge.py's docstring (the plan's kinds M1, control,
M2 and M3, its minimums and its order; stack_free_min and each row's timing).

THE HOTSPOT (bench run 797b, 2026-11-27: the first call's trial went on the wire, its answer never
came, and the host had no route to the hotspot for the rest of the run, so 236 calls failed). The
run joins the hotspot at its start through gi_wifi (GI_OTA_SETTINGS, the core's Wi-Fi backend that
settings.ota chooses) and reads the status page. After a call with no HTTP answer (CALL_TIMEOUT_S),
it joins again and reads the page: the row's `recovery` gives the join, the page's uptime_ms,
reset_reason and mode, and whether the device restarted (unacked_judge.restart_seen). The plan
stops after unacked_judge.MAX_FAILED_CALLS calls with no answer (`stopped`, exit 1).

THE HOLD (README step 9; the reviewer's answer (b)). hold_ms=HOLD_MS. The POST is sent from a
thread; canmain's open is called NODE_UP_S after the POST's send. The open takes up to NODE_OPEN_S
(0.73-1.20 s in bench run f8d5, where the node was planned up at 0.5 s and was up only from about
1.36 s), so canmain closes NODE_MIN_UP_S after its open returns, and not before NODE_DOWN_S after the
send (unacked_judge.node_down_at). The constants are unacked_judge's. The open's call time and the
close's return time bound the node's window, which unacked_judge.process_call checks. Until
canbench gives a gs_usb START/RESET on an open bus (batch item 2, sent to the CAN replay tooling
session 2026-12-02), canmain is opened and closed inside each hold.

OUTPUT: unacked_bench_<stamp>.json in GI_RUNS_DIR (every answer, every copy, the node's windows
and frames, the summaries and the tables) and a text summary on stdout. Exit 0 when the plan ran
and every control trial that is not void went out; 1 when a control trial did not, or a call
failed; 2 refused.
"""
import argparse
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

HOST = "192.168.80.1"
QUIET_S = 1.0
CALL_TIMEOUT_S = 10.0       # a call answers in about 2 s with the hold
_J = []                     # unacked_judge, once loaded (analysis())


def analysis():
    """shared/twai_port's probe_analysis/unacked_judge.py from the pinned checkout, checked through git
    (gi_core_pin.use_probe_analysis) before the import. gi_core_pin.Refused if the pin is refused."""
    if not _J:
        import gi_core_pin
        gi_core_pin.use_probe_analysis()
        import unacked_judge
        _J.append(unacked_judge)
    return _J[0]


def page_brief(p):
    return None if not p else {k: p.get(k) for k in ("uptime_ms", "reset_reason", "mode", "elf_sha256")}


def query(call):
    """The POST's path: unacked_judge.call_args (phase first, each argument the call gives in ECHO's order,
    then the label) joined with "&" after "/gi_txabort?"."""
    return "/gi_txabort?" + "&".join(analysis().call_args(call))


def start_refusal(rec):
    """Nothing is sent when the X2 is not shown held, the Kvaser's link is not down, or the quiet heard a frame."""
    import nonode_bench as NB
    if not NB.x2_held(rec.get("x2_pins_start") or ""):
        return "the X2 is not shown held (x2_hold.py pins: %s)" % rec.get("x2_pins_start")
    kl = rec.get("kvaser_link_start") or {}
    if kl.get("down") is not True:
        return "the Kvaser's link is not shown down (%s)" % kl.get("error", kl)
    if rec.get("quiet_frames"):
        return "%d frame(s) on the witness in %.1f s of quiet: another node is sending" % (rec["quiet_frames"], QUIET_S)
    return None


def http_post(path, timeout=CALL_TIMEOUT_S):
    req = urllib.request.Request("http://%s%s" % (HOST, path), data=b"", method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except (urllib.error.URLError, OSError) as e:     # no route, refused, timed out: recorded, no status
        return None, ("%s: %s" % (type(e).__name__, getattr(e, "reason", e))).encode()


class Node(threading.Thread):
    """canmain open for the hold: reads every trial frame it receives (host perf, hex)."""

    def __init__(self, inno):
        super().__init__(daemon=True)
        self.inno, self.bus, self.rx = inno, None, []
        self.trial_id = analysis().TRIAL_ID
        self.stop = threading.Event()
        self.open_called = self.opened = self.closed = None
        self.error = None

    def run(self):
        while not self.stop.is_set():
            try:
                m = self.bus.recv(timeout=0.01)
            except Exception as e:      # noqa: BLE001  recorded; the hold's check then has no frames from it
                self.error = "%s: %s" % (type(e).__name__, e)
                return
            if m is not None and not m.is_error_frame and m.arbitration_id == self.trial_id:
                self.rx.append((time.perf_counter(), bytes(m.data).hex()))

    def up(self):
        self.open_called = time.perf_counter()
        self.bus = self.inno.open(bitrate=500000)
        self.opened = time.perf_counter()
        self.start()

    def down(self):
        self.stop.set()
        self.join(1.0)
        self.bus.shutdown()
        self.closed = time.perf_counter()
        return {"open_called": self.open_called, "opened": self.opened, "closed": self.closed, "rx": self.rx,
                "error": self.error}


def run_call(call, wit, inno):
    """One POST; for a call with a hold, canmain up and down inside it. Returns (answer or None, status,
    body head, the witness's messages for the call, the node record or None, the send's time, the answer's
    arrival time or None; host perf s)."""
    J = analysis()
    mark = wit.mark()
    box = {}
    t_send = time.perf_counter()

    def post():
        box["r"] = http_post(query(call))
        box["t"] = time.perf_counter()     # the answer's arrival (bench run 403a: none recorded, 9 holds void)
    th = threading.Thread(target=post, daemon=True)
    th.start()
    node = None
    if call.get("hold_ms"):
        time.sleep(max(0.0, t_send + J.NODE_UP_S - time.perf_counter()))
        n = Node(inno)
        n.up()
        time.sleep(max(0.0, J.node_down_at(t_send, n.opened) - time.perf_counter()))
        node = n.down()
    th.join(CALL_TIMEOUT_S + 5)
    time.sleep(0.05)                     # the witness's last frames
    msgs = wit.since(mark)
    st, body = box.get("r", (None, b""))
    ans = None
    if st == 200:
        try:
            ans = json.loads(body)
        except ValueError:
            ans = None
    return ans, st, body[:300].decode("utf-8", "replace"), msgs, node, t_send, box.get("t")


def rejudge(path):
    """--rejudge <record>: writes <record>_rejudged.json beside it and prints the tables
    (unacked_judge.rejudge_record)."""
    rec = json.load(open(path, encoding="utf-8"))
    J = analysis()
    new = J.rejudge_record(rec)
    new["rejudged_from"] = os.path.basename(path)
    new["probe_analysis"] = os.path.dirname(os.path.abspath(J.__file__))
    dst = path[:-5] + "_rejudged.json" if path.endswith(".json") else path + "_rejudged.json"
    with open(dst, "w", encoding="utf-8") as fh:
        json.dump(new, fh, indent=1, default=str)
    print(json.dumps(new["tables"], indent=1, default=str))
    print("control: %s; wrote %s" % (new["control"], dst))
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        J = analysis()
    except Exception as e:      # noqa: BLE001  gi_core_pin.Refused, or the module not loading: nothing sent
        print("REFUSED: the pinned shared/twai_port probe_analysis did not load: %s: %s" % (type(e).__name__, e))
        return 2
    if argv[:1] == ["--rejudge"] and len(argv) == 2:
        return rejudge(argv[1])
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", choices=sorted(J.PLANS), default="full")
    ap.add_argument("--seed", type=int, default=20261127)
    a = ap.parse_args(argv)
    import can
    import kvaser_bus as KB
    import nonode_bench as NB
    runs = os.environ.get("GI_RUNS_DIR") or "."
    os.makedirs(runs, exist_ok=True)
    stamp = time.strftime("%Y%m%dT%H%M%S")
    calls = J.plan(a.plan, a.seed)
    rec = {"when": stamp, "plan": a.plan, "seed": a.seed, "calls": len(calls),
           "probe_analysis": os.path.dirname(os.path.abspath(J.__file__)),
           "nodes": {"WiCAN": "on CAN1 (the device, the _txabort measurement build)",
                     "canmain": "CAN1's Innomaker, held for libusb; opened only inside each hold (the ACKing node)",
                     "Kvaser": "CAN1, link down (kvaser_link_start)", "PCAN": "CAN1, PASSIVE, the witness",
                     "X2": "CAN1, held in ROM (x2_pins_start, x2_pins_end)", "canchg": "the X2's CAN2; never opened"},
           "hold": {"hold_ms": J.HOLD_MS, "node_up_s": J.NODE_UP_S, "node_open_s": J.NODE_OPEN_S,
                    "node_min_up_s": J.NODE_MIN_UP_S, "node_down_s": J.NODE_DOWN_S},
           "x2_pins_start": NB.x2_pins(runs), "rows": []}
    try:    # canctl down, read back not up; it raises otherwise
        rec["kvaser_link_start"] = {"down": True, "readback": str(KB.link_down())}
    except KB.KvaserLinkError as e:
        rec["kvaser_link_start"] = {"down": False, "error": str(e)}
    held = KB.innomaker_held("canmain")
    inno = held.__enter__()
    pc = None
    rc = 0
    try:
        pc = KB.pcan_bus(bitrate=500000, state=can.BusState.PASSIVE)
        wit = NB.Witness(pc)
        wit.start()
        m0 = wit.mark()
        time.sleep(QUIET_S)
        rec["quiet_frames"] = len(wit.since(m0))
        refused = start_refusal(rec)
        if refused:
            print("REFUSED: %s" % refused)
            rec["verdict"] = "REFUSED: %s" % refused
            rc = 2
        else:
            import gi_wifi as GW                 # the hotspot through the core's Wi-Fi, as settings.ota chooses
            import lowid_flood_skip_bench as LF  # the status page (uptime_ms, reset_reason)
            try:
                wcfg = GW.from_env()
                wbe = GW.backend(wcfg)
            except GW.Refused as e:
                wcfg = wbe = None
                rec["wifi"] = "no rejoin: %s" % e
            if wcfg is not None:
                ok, why = GW.join(wcfg, be=wbe)
                rec["wifi"] = "join at the start: %s, %s" % ("ok" if ok else "FAILED", why)
            last_page, t_page = LF.page(), time.perf_counter()
            rec["page_start"] = page_brief(last_page)
            failed_calls = 0
            for i, call in enumerate(calls):
                ans, st, head, msgs, node, t_send, t_recv = run_call(call, wit, inno)
                if ans is None:
                    row = {"label": call["label"], "kind": call["kind"], "call": call,
                           "error": "HTTP %s: %s" % (st, head)}
                    if st is None:
                        # no answer at all (bench run 797b: the answer never came and the hotspot link was gone):
                        # rejoin, then read the page to see whether the device restarted
                        failed_calls += 1
                        rv = {}
                        if wcfg is not None:
                            ok, why = GW.join(wcfg, be=wbe)
                            rv["join"] = "%s, %s" % ("ok" if ok else "FAILED", why)
                        p, tp = LF.page(), time.perf_counter()
                        rv["page"] = page_brief(p)
                        rv["restart"] = J.restart_seen(last_page, t_page, p, tp)
                        row["recovery"] = rv
                        if p:
                            last_page, t_page = p, tp
                else:
                    row = J.process_call(call, ans, msgs, node, t_send, t_recv)
                    bad = J.echo_mismatch(call, ans)
                    if bad:
                        row["error"] = "echo: " + "; ".join(bad)
                    row["answer"] = ans
                row["t_send"] = t_send
                row["t_recv"] = t_recv
                row["witness"] = [(round(p, 6), round(hw, 1), i_, d, h, e) for p, hw, i_, d, h, e, _ep in msgs]
                row["node"] = node
                rec["rows"].append(row)
                print("%3d/%d %-12s %s%s" % (i + 1, len(calls), call["label"], row.get("error") or _line(row),
                                             ("; recovery %s" % row["recovery"]) if "recovery" in row else ""))
                sys.stdout.flush()
                if J.stop_now(failed_calls):
                    rec["stopped"] = "after %d calls with no answer, at call %d of %d" % (failed_calls, i + 1, len(calls))
                    print("STOPPED: %s" % rec["stopped"])
                    break
                time.sleep(0.05)
            wit.stop.set()
            wit.join(3)
            rec["witness_states"] = [(round(t, 6), s) for t, s in wit.states]
            rec["tables"] = J.tables(rec["rows"])
            failed = J.control_failed(rec["tables"])
            rec["control"] = "FAILED" if failed else "passed"
            rec["page_end"] = page_brief(LF.page())
            rc = 1 if failed or rec["tables"]["errors"] or rec.get("stopped") else 0
    finally:
        if pc is not None:
            try:
                rec["pcan_status_end"] = pc.status_string()
            except Exception:
                pass
            pc.shutdown()
        held.__exit__(*sys.exc_info())
    rec["x2_pins_end"] = NB.x2_pins(runs)
    path = os.path.join(runs, "unacked_bench_%s.json" % stamp)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(rec, fh, indent=1, default=str)
    if "tables" in rec:
        print(json.dumps(rec["tables"], indent=1, default=str))
        print("control: %s" % rec["control"])
    print("wrote %s; exit %d" % (path, rc))
    return rc


def _line(row):
    s = row.get("summary") or {}
    ab = s.get("abort")
    h = row.get("hold")
    bits = ["attempts %s (device %s), copies %s, stack %s%s" % (
        len(s.get("attempts") or []), s.get("device_attempts"), s.get("copies_in_trace"), row.get("stack_free_min"),
        " LOW" if row.get("stack_low") else "")]
    if ab:
        bits.append("abort %s TEC %s freed %s after %s" % (ab["state"], ab["tec"], ab["freed"], ab["copies_after"]))
    if h:
        bits.append("hold %s" % ("VOID " + h["void"] if h.get("void") else
                                 "%s out %s" % (h.get("expect"), h.get("out"))))
    return "; ".join(bits)


if __name__ == "__main__":
    sys.exit(main())
