r"""shared/twai_port T19 on the X2's S3: T13's probe through the T19 app's
serial command `txabort <key>=<value> ...` (shared/twai_port
test_app/README.md, "The T19 app on the S3: serial commands"), judged and
measured by the pinned shared/twai_port probe_analysis/ (the shared
probe-analysis move, first in tag 2026.11.28.2; loaded from the checkout of
the tag firmware/shared_pins.json names, the firmware's own pin: 2026.11.29.4
from charge-interposer 5c3fad5c, whose probe_analysis/ is byte for byte
2026.11.28.3's; this caller: the charge-interposer
reviewer's order of 2026-11-28, the S3 txabort and m1-m3 runs on the re-pin
commit). The command's "answer" field is the probe's answer, as
POST /gi_txabort gives it on gen-inhibit. What is here is the transport
and the bench: the serial command, the rigs, the witness's capture, the
flood, the acknowledging node's up and down, and the record's file. The
calls and their arguments are gen-inhibit's (wican_txabort_bench.py's
main() and unacked_bench.py's plan, at gen-inhibit/main 74555175), so the
two chips are measured alike.

THE RIGS. The vehicle segment holds the X2's TWAI port (CAN1), the Kvaser,
the PCAN and canmain (CAN1's Innomaker), as in bench_t19.py.
  ack    the older phases: the Kvaser up at 500k, the witness (it
         acknowledges too), and the PCAN open in normal mode, the flood's
         sender (it acknowledges too). gen-inhibit's "at least one node must
         ACK": with none, free_us, mtx0_us and the alerts would describe
         resends, not the abort
  noack  m1-m3: the Kvaser's link down (an up link acknowledges with no
         socket open), the PCAN PASSIVE (listen-only), the witness for the
         whole plan; it never acknowledges. The hold's acknowledging node is
         canmain, as in gen-inhibit's unacked_bench.py: held in libusb mode
         for the arm (bench_layer.to_libusb at its start, to_socketcan at
         its end, even after a failure), opened once for the arm
         (open_bench, restore=False) and put in gs_usb's RESET mode at once.
         Inside each call with a hold it goes to START (it acknowledges:
         gs_usb has no listen-only) and back to RESET (the controller off:
         silent), one control transfer each (canbench's
         bench_layer.gs_mode, through adapter_roles.layer(); can-tools
         185b9aa, pinned from 400eaaa). Not opened in each call: an open
         in each call (open_bench with linux_fixes, no USB reset) took
         1.28-1.61 s (median about 1.47 s; runs bench_probe_35b59913,
         bench_probe_deaf269f and bench_wicanoff_ef134d45; the cause is not
         known), so the node closed at the hold's end and 112-177 of 226
         holds were void, and in bench_wicanoff_ef134d45 all 6 control
         holds. Not the Kvaser's link: through canctl it came up 1.2 to
         2.6 s after the call (median 2.16 s, run bench_probe_eee1d24c_5,
         2026-11-28), so every hold was void. The node's reader reads on
         after an exception from recv() (once a struct.error from
         GsUsbBus.recv); the call's node record counts them (rx_errors,
         rx_error_first) and its log line names them

THE ARMS, in this order (ARMS):
  quiet       ack, nothing sent: every ID on the segment for QUIET_S
  control     phase=control reps=5 settle=20: the abort on an empty buffer
  noabort     phase=noabort reps=10 settle=20: a completion's signature
  idle        phase=abort gate=off reps=3 d0=0 d1=400 step=20 settle=5
  held        phase=abort gate=rs reps=20 d0=15 d1=15 settle=10, the flood
  contend     phase=abort gate=off reps=6 d0=0 d1=60 step=5 settle=5, the
              flood
  retry       contend's arguments with retry=1
  unacked     noack: unacked_judge.plan(--plan, --seed), one call per trial,
              the hold's node up and down inside each call with a hold
Each older phase: the witness and the flood start, then the command; its
answer is checked against what was sent (txabort_analysis.answer_record,
verify_echo), joined to the witness by trial number (join_phase) and printed
(summarise). Each m1-m3 call: unacked_judge.call_args, echo_mismatch and
process_call, then the tables and the positive control (control_failed).

THE FINDINGS ON txabort_analysis.py (the charge-interposer reviewer,
2026-11-28: fix or justify at the caller; the gen-inhibit tester reviews):
  F1  summarise() reads rec["flood"]. This driver writes it, as
      wican_txabort_bench.py's phase() does, for every phase with the flood
      (held, contend, retry) and for no other: sent, refused, seconds,
      frames_per_s, witnessed_fps (flood_record()). No change in shared code.
  F2  a trial with both cleanups keeps only the second one's cleanup_us and
      cleanup_mtx (test_app/README.md). No verdict here or in the analysis
      reads the first one's: the analysis gives no verdict for the older
      phases, and summarise() counts a row with pre_cleanup as "on entry"
      and judges worked or failed by the cleanup_us the answer gives. A
      first cleanup that fails is seen anyway: the trial is skipped,
      "driver busy (msgs_to_tx != 0)", in the skips line. No change.
  F3  summarise()'s act-req includes the control rows, where act is 0 and
      req is d0 + ..., so it goes negative when d0 > 0. This driver sends
      control no d0, d1 or step, so every control row has req 0 and act 0,
      and the error is 0 (CONTROL_ARGS; plan_args() refuses a control call
      with any of them). A fix in shared code would need a new tag, and
      every pin would move again (option 2); the print defect never shows
      with these calls. No change.
  F4  on noabort the probe sets mtx_b and mtx_a to 1, not read
      (test_app/README.md). classify() returns at the noabort branch before
      it reads mtx_a, so they only reach the printed table ("1->1"). No
      verdict depends on them. No change.
  LABEL  the older phases do not escape the label, so a `"`, a `\` or a
      control character would make the answer invalid JSON. safe_label()
      refuses any label but 1-31 of [A-Za-z0-9_.-] before anything is sent,
      for every phase (m1-m3 refuse such a label themselves).

THE SERIAL LOG (the charge-interposer reviewer's order, 2026-11-28, after
run bench_probe_35b59913: M3p20_17 had no answer as call 35 in two runs).
Every byte read from and written to the X2's port goes to <out>.serial.txt,
one line for each chunk as the port gives it, written and flushed at once:
    <epoch s> <perf s> <rx|tx> <bytes> <hex> <text>
The perf stamp is time.perf_counter(), the clock of each m1-m3 row's t_send
and t_recv, so a call is found in the log by its stamps and by its command
line (tx). A call with no answer then shows whether any byte came from the
board after its command. The reader takes what is waiting as it comes
(read(in_waiting), at least 1 byte), so a chunk's stamp is within one USB
transfer of its arrival; readline() still returns one line up to its
newline, or the part before the port's timeout, as pyserial's does. text is
the bytes 0x21-0x7E but `\`, and every other byte as \xNN.

VERDICT. The older phases are MEASURED: figures and summarise()'s flagged
lines, no verdict. unacked: PASS when the plan ran and every control trial
that is not void went out; FAIL when a control trial did not, a call had no
answer or a bad echo, or the plan stopped (unacked_judge.stop_now). VOID
(exit 3) on an unmet premise: the image, a rig step, an older phase with no
answer, a refusal, an echo that differs, or a restart seen during it;
unacked's start refusals (the Kvaser's link not down, canmain not in
libusb mode, a frame on the witness in QUIET_S). canmain not back on gs_usb
at the end is a line in the record; it changes no verdict. The arms after a VOID are not run. Exit 0 PASS (every
arm ran, unacked passed or not asked), 1 FAIL, 3 VOID.

    python3.13 -B bench_t19_probe.py --self-test
    python3.13 -B bench_t19_probe.py --can-fail
    python3.13 -B bench_t19_probe.py --port /dev/<X2> --elf-sha256 <hex> \
        --out <file.txt> [--arms quiet,control,...] [--plan full|smoke] [--seed N]
The record, every answer and witness row, goes to <file>.json beside --out,
and every byte on the X2's port to <file>.serial.txt.

Charge-interposer tester, 2026-11-28 (PST).
"""

import argparse
import contextlib
import datetime
import io
import json
import os
import re
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

BITRATE = 500000
RESTART_MS = 100
QUIET_S = 3.0               # the older phases' census (wican_txabort_bench.py: 3 s)
UNACKED_QUIET_S = 1.0       # unacked's start refusal (unacked_bench.py QUIET_S)
SETTLE_S = 0.5              # witness and flood running before and after each command
OLD_TIMEOUT_S = 60.0        # an older phase: at most 128 trials of about 45 ms, and the answer
CALL_TIMEOUT_S = 15.0       # an m1-m3 call: about 2 s with the hold, and the answer
FLOOD_IDS = (0x300, 0x301, 0x302)   # wican_txabort_bench.py: far below 0x7FE
NODE_ROLE = "canmain"       # the hold's acknowledging node (unacked_bench.py)
NODE_BIND_WAIT_S = 10.0     # to_socketcan's wait for gs_usb's bind (canchg_mode.BIND_WAIT_S)
LABEL_OK = re.compile(r"^[A-Za-z0-9_.-]{1,31}$")
CONTROL_ARGS = {"reps": 5, "settle": 20}
# (arm, the phase sent, flood, the arguments after the phase and the label),
# wican_txabort_bench.py main() at gen-inhibit/main 74555175, its defaults
OLD_PHASES = [
    ("control", "control", False, CONTROL_ARGS),
    ("noabort", "noabort", False, {"reps": 10, "settle": 20}),
    ("idle", "abort", False, {"gate": "off", "reps": 3, "d0": 0, "d1": 400, "step": 20,
                              "settle": 5}),
    ("held", "abort", True, {"gate": "rs", "reps": 20, "d0": 15, "d1": 15, "settle": 10}),
    ("contend", "abort", True, {"gate": "off", "reps": 6, "d0": 0, "d1": 60, "step": 5,
                                "settle": 5}),
    ("retry", "abort", True, {"gate": "off", "retry": 1, "reps": 6, "d0": 0, "d1": 60,
                              "step": 5, "settle": 5}),
]
ARM_NAMES = ["quiet"] + [p[0] for p in OLD_PHASES] + ["unacked"]

PASS, FAIL, VOID, MEASURED = "PASS", "FAIL", "VOID", "MEASURED"

_ANALYSIS = {}


def analysis():
    """(txabort_analysis, unacked_judge) from the pinned shared/twai_port
    (shared_pin.folder: the checkout of the pinned tag, checked through git)."""
    if not _ANALYSIS:
        import shared_pin
        d = os.path.join(shared_pin.folder("shared/twai_port"), "probe_analysis")
        if d not in sys.path:
            sys.path.insert(0, d)
        import txabort_analysis
        import unacked_judge
        _ANALYSIS.update(T=txabort_analysis, J=unacked_judge)
    return _ANALYSIS["T"], _ANALYSIS["J"]


# ---- pure parts -------------------------------------------------------------

def safe_label(label):
    """The label, or ValueError: the older phases echo it unescaped."""
    if not isinstance(label, str) or not LABEL_OK.match(label):
        raise ValueError("label %r: only 1-31 of [A-Za-z0-9_.-] is sent (the probe does not "
                         "escape it)" % (label,))
    return label


def plan_args(arm, phase, kw):
    """An older phase's (sent, command line). ValueError for a control call
    given d0, d1 or step (F3) or a label that is not safe."""
    T, _J = analysis()
    if phase == "control" and any(k in kw for k in ("d0", "d1", "step")):
        raise ValueError("control is sent no d0, d1 or step (F3: act-req would count it)")
    sent, args = T.probe_args(phase, label=safe_label(arm), **kw)
    return sent, "txabort " + " ".join(args)


def call_line(call):
    """An m1-m3 call's command line, its label checked."""
    _T, J = analysis()
    safe_label(call["label"])
    return "txabort " + " ".join(J.call_args(call))


def probe_answer(a):
    """The probe's answer inside the T19 app's answer, or None."""
    if not isinstance(a, dict) or a.get("status") != 200:
        return None
    p = a.get("answer")
    if isinstance(p, str):
        try:
            p = json.loads(p)
        except ValueError:
            return None
    return p if isinstance(p, dict) else None


def flood_record(fl, wits):
    """F1: what summarise() reads as rec["flood"], as wican_txabort_bench.py's
    phase() writes it."""
    rate = fl.sent / fl.seconds if fl.seconds > 0 else 0.0
    return {"sent": fl.sent, "refused": fl.refused, "seconds": round(fl.seconds, 3),
            "frames_per_s": round(rate, 1),
            "witnessed_fps": [round(w.fps(), 1) for w in wits if w.fps() > 0]}


def captured(fn, *args):
    """fn's printed lines, and its return."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        r = fn(*args)
    return buf.getvalue().splitlines(), r


def verdict(results, wanted):
    """results [(name, outcome, lines)] -> (rc, lines)."""
    for name, out, lines in results:
        if out == VOID:
            return 3, ["VOID: %s: %s" % (name, "; ".join(lines[:3]))]
    fails = ["FAIL: %s: %s" % (n, ln) for n, out, lines in results if out == FAIL
             for ln in lines]
    if fails:
        return 1, fails
    missing = [n for n in wanted if n not in [r[0] for r in results]]
    if missing:
        return 3, ["VOID: %s not run" % ", ".join(missing)]
    return 0, ["PASS: %d phase(s) measured%s"
               % (sum(1 for _n, o, _l in results if o == MEASURED),
                  "; unacked: the positive control passed"
                  if any(n == "unacked" for n, _o, _l in results) else "")]


# ---- the arms ---------------------------------------------------------------

def run_old(board, rig, log, arm, phase, flood, kw, rec, sleep=time.sleep):
    """One older phase. -> (outcome, [lines])."""
    T, _J = analysis()
    try:
        sent, line = plan_args(arm, phase, kw)
    except ValueError as e:
        return VOID, [str(e)]
    rig.witness_start()
    if flood:
        rig.flood_start(FLOOD_IDS)
    sleep(SETTLE_S)
    n_hello = len(board.hellos)
    a = board.ask(line, timeout=OLD_TIMEOUT_S)
    fl = rig.flood_stop() if flood else None
    sleep(SETTLE_S)
    wits = [T.WitnessRows("kvaser", rig.witness_stop())]
    if len(board.hellos) > n_hello:
        return VOID, ["the board restarted during %s (a @HELLO line came)" % arm]
    if a is None:
        return VOID, ["no answer to %s" % line]
    p = probe_answer(a)
    if p is None:
        return VOID, ["%s did not answer 200 with the probe's answer: status %r, %s"
                      % (arm, a.get("status"), str(a.get("error") or a.get("answer"))[:200])]
    try:
        T.answer_record(sent, p)
    except SystemExit as e:
        return VOID, ["%s: %s" % (arm, str(e).replace("\n", " "))]
    T.join_phase(p, wits)
    p["witness_errors"] = {w.name: w.errors() for w in wits}
    p["witness_rows"] = [(r[0], r[1], r[2].hex(), r[3], r[4]) for r in wits[0].rows]
    if fl is not None:
        p["flood"] = flood_record(fl, wits)
    lines, _r = captured(T.summarise, p, wits)
    if fl is not None:
        lines.insert(0, "flood: %d accepted by the PCAN in %.2f s, %d refused; witnessed %s/s"
                     % (fl.sent, fl.seconds, fl.refused, p["flood"]["witnessed_fps"]))
    rec["phases"][arm] = p
    return MEASURED, lines


def run_unacked(board, rig, log, plan_name, seed, rec, clock=time.perf_counter,
                sleep=time.sleep):
    """m1-m3 on the noack rig. -> (outcome, [lines])."""
    _T, J = analysis()
    calls = J.plan(plan_name, seed)
    for c in calls:
        safe_label(c["label"])
    u = rec["unacked"] = {"plan": plan_name, "seed": seed, "calls": len(calls), "rows": [],
                          "hold": {"hold_ms": J.HOLD_MS, "node_up_s": J.NODE_UP_S,
                                   "node_min_up_s": J.NODE_MIN_UP_S,
                                   "node_down_s": J.NODE_DOWN_S}}
    u["kvaser_link_start"] = rig.kvaser_down()
    if not u["kvaser_link_start"].get("down"):
        return VOID, ["the Kvaser's link is not down: %s" % u["kvaser_link_start"]]
    u["node_hold"] = rig.node_hold_start()
    try:
        if not u["node_hold"].get("ok"):
            return VOID, ["%s is not in libusb mode for the holds: %s"
                          % (NODE_ROLE, u["node_hold"].get("detail"))]
        out, lines = _unacked_calls(board, rig, log, calls, u, J, clock, sleep)
    finally:
        u["node_hold_end"] = rig.node_hold_end()
    if not u["node_hold_end"].get("ok"):
        lines = lines + ["%s not back on gs_usb at the end: %s"
                         % (NODE_ROLE, u["node_hold_end"].get("detail"))]
    return out, lines


def _unacked_calls(board, rig, log, calls, u, J, clock, sleep):
    """The quiet check and the plan's calls, canmain held in libusb mode."""
    rig.witness_start()
    m0 = rig.mark()
    sleep(UNACKED_QUIET_S)
    u["quiet_frames"] = len(rig.since(m0))
    if u["quiet_frames"]:
        return VOID, ["%d frame(s) on the witness in %.1f s of quiet before the first call: "
                      "another node is sending" % (u["quiet_frames"], UNACKED_QUIET_S)]
    failed_calls = 0
    for i, call in enumerate(calls):
        line = call_line(call)
        mark = rig.mark()
        box = {}
        n_hello = len(board.hellos)
        t_send = clock()

        def ask():
            box["a"] = board.ask(line, timeout=CALL_TIMEOUT_S)
            box["t"] = clock()
        th = threading.Thread(target=ask, daemon=True)
        th.start()
        node = None
        if call.get("hold_ms"):
            sleep(max(0.0, t_send + J.NODE_UP_S - clock()))
            node = rig.node_up()
            sleep(max(0.0, J.node_down_at(t_send, node["opened"]) - clock()))
            node = rig.node_down(node)
        th.join(CALL_TIMEOUT_S + 5)
        sleep(0.05)
        msgs = rig.since(mark)
        a = box.get("a")
        p = probe_answer(a)
        if p is None:
            row = {"label": call["label"], "kind": call["kind"], "call": call,
                   "error": "no answer" if a is None else
                   "status %r: %s" % (a.get("status"), str(a.get("error"))[:200])}
            if a is None:
                failed_calls += 1
                row["restart"] = len(board.hellos) > n_hello
        else:
            row = J.process_call(call, p, msgs, node, t_send, box.get("t"))
            bad = J.echo_mismatch(call, p)
            if bad:
                row["error"] = "echo: " + "; ".join(bad)
            row["answer"] = p
        row["t_send"], row["t_recv"], row["node"] = t_send, box.get("t"), node
        row["witness"] = [m[:6] for m in msgs]
        u["rows"].append(row)
        log("    %3d/%d %-12s %s" % (i + 1, len(calls), call["label"],
                                     row.get("error") or "stack_free_min %s"
                                     % row.get("stack_free_min")))
        if node is not None and (node.get("error") or node.get("rx_errors")):
            u["node_trouble"] = u.get("node_trouble", 0) + 1
            log("        node: error %s; reader: %d exception(s) from recv(), read on: %s"
                % (node.get("error"), node.get("rx_errors", 0),
                   "; ".join(node.get("rx_error_first") or [])))
        if J.stop_now(failed_calls):
            u["stopped"] = "after %d calls with no answer, at call %d of %d" % (
                failed_calls, i + 1, len(calls))
            break
    rig.witness_stop()
    t = u["tables"] = J.tables(u["rows"])
    u["control"] = "FAILED" if J.control_failed(t) else "passed"
    lines = ["%d calls, %d with an error, stack_free_min %s, stack_low %d, aim_missed %d"
             % (len(u["rows"]), len(t["errors"]), t["stack_free_min"], len(t["stack_low"]),
                len(t["aim_missed"]))]
    if u.get("node_trouble"):
        lines.append("%d call(s) whose node had a mode error or a reader exception "
                     "(each call's log line and its row's node record)" % u["node_trouble"])
    bad = []
    if u["control"] == "FAILED":
        bad.append("the positive control: a control trial that is not void did not go out "
                   "(%s)" % t["control_hold"]["held: must go out"])
    for lab, err in t["errors"][:10]:
        bad.append("call %s: %s" % (lab, err))
    if u.get("stopped"):
        bad.append("the plan stopped " + u["stopped"])
    if bad:
        return FAIL, bad + lines
    return PASS, lines


def run_arms(board, rig, log, wanted, plan_name="full", seed=20261127, rec=None,
             sleep=time.sleep, clock=time.perf_counter):
    """Each wanted arm in ARMS order, stopping at the first VOID."""
    results = []
    rec = rec if rec is not None else {}
    rec.setdefault("phases", {})

    def done(name, out, lines):
        for ln in lines:
            log("    %s: %s" % (out, ln))
        results.append((name, out, lines))
        return out != VOID

    def rig_set(kind):
        try:
            rig.set(kind)
            return True
        except Exception as e:                            # noqa: BLE001
            done("rig", VOID, ["the rig did not go to %s: %s: %s" % (kind, type(e).__name__, e)])
            return False
    for name in [n for n in ARM_NAMES if n in wanted]:
        log("  arm %s" % name)
        if name == "unacked":
            if not rig_set("noack"):
                return results
            if not done(name, *run_unacked(board, rig, log, plan_name, seed, rec,
                                           clock=clock, sleep=sleep)):
                return results
            continue
        if not rig_set("ack"):
            return results
        if name == "quiet":
            T, _J = analysis()
            rig.witness_start()
            sleep(QUIET_S)
            w = T.WitnessRows("kvaser", rig.witness_stop())
            rec["phases"]["quiet"] = {"frames": len(w.rows), "errors": w.errors(),
                                      "ids": w.id_census()}
            done(name, MEASURED, ["kvaser: %d frames, %d error frames, ids %s"
                                  % (len(w.rows), w.errors(), w.id_census() or "{}")])
            continue
        _a, phase, flood, kw = [p for p in OLD_PHASES if p[0] == name][0]
        if not done(name, *run_old(board, rig, log, name, phase, flood, kw, rec, sleep=sleep)):
            return results
    return results


# ---- the bench --------------------------------------------------------------

class _Flood(object):
    """The PCAN sending FLOOD_IDS back to back (wican_txabort_bench.Flood)."""

    def __init__(self, bus, ids):
        self.bus, self.ids = bus, ids
        self.sent = self.refused = 0
        self.seconds = 0.0
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._loop, daemon=True)
        self._t.start()

    def _loop(self):
        import can
        msgs = [can.Message(arbitration_id=i, is_extended_id=False, data=bytes(8))
                for i in self.ids]
        t0 = time.perf_counter()
        k = 0
        while not self._stop.is_set():
            try:
                self.bus.send(msgs[k % len(msgs)], timeout=0.5)
                self.sent += 1
            except Exception:                             # noqa: BLE001
                self.refused += 1
            k += 1
        self.seconds = time.perf_counter() - t0

    def stop(self):
        self._stop.set()
        self._t.join(5.0)
        return self


RX_ERRORS_KEPT = 5          # node reader: the first exceptions' texts kept in the record
RX_ERROR_PAUSE_S = 0.01     # node reader: the pause after an exception, so a dead bus does not spin


class ProbeRig(object):
    """ack: the Kvaser up (the witness) and the PCAN active (the flood).
    noack: the Kvaser's link down, the PCAN PASSIVE (the witness); canmain
    is the hold's node, opened once for the arm and switched by canbench's
    bench_layer.gs_mode (one MODE control transfer; _gs_mode())."""

    def __init__(self, log, link=None, roles=None):
        if link is None:
            import kvaser_link as link
        if roles is None:
            import adapter_roles as roles
        self.link, self.roles, self.log = link, roles, log
        self.node_bus = None
        self.kind = self.wbus = self.pc = None
        self.rows = []      # (perf s, stamp s, id, dlc, data, is_error, is_ext, epoch)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._reader = None
        self._flood = None
        self._from = 0

    def set(self, kind):
        self.close_buses()
        if kind == "ack":
            self.log("    rig ack: " + self.link.set_link(True, restart_ms=RESTART_MS,
                                                          bitrate=BITRATE))
            self.wbus = self.link.open_bus(receive_own_messages=False, error_frames=True)
            self.pc = self.roles.pcanfd(BITRATE)
        else:
            import can
            self.log("    rig noack: " + self.link.set_link(False))
            self.pc = self.roles.pcanfd(BITRATE, state=can.BusState.PASSIVE)
            self.wbus = self.pc
            self.log("    rig noack: the PCAN PASSIVE (listen-only), the witness")
        self.kind = kind
        self._stop.clear()
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()

    def _read(self):
        while not self._stop.is_set():
            try:
                m = self.wbus.recv(0.1)
            except Exception:                             # noqa: BLE001
                return
            if m is not None:
                with self._lock:
                    self.rows.append((time.perf_counter(), m.timestamp, m.arbitration_id, m.dlc,
                                      bytes(m.data), bool(m.is_error_frame),
                                      bool(m.is_extended_id), time.time()))

    def mark(self):
        with self._lock:
            return len(self.rows)

    def since(self, mark):
        """unacked_judge's witness messages: (perf, stamp us, ID, DLC, hex, is_error, epoch)."""
        with self._lock:
            rows = self.rows[mark:]
        return [(r[0], r[1] * 1e6, r[2], r[3], r[4].hex(), r[5], r[7]) for r in rows]

    def witness_start(self):
        self._from = self.mark()

    def witness_stop(self):
        """WitnessRows' rows since witness_start: (stamp s, ID, data, is_error, is_ext)."""
        with self._lock:
            rows = self.rows[self._from:]
        return [(r[1], r[2], r[4], r[5], r[6]) for r in rows]

    def flood_start(self, ids):
        self._flood = _Flood(self.pc, ids)

    def flood_stop(self):
        f, self._flood = self._flood, None
        return f.stop() if f is not None else None

    def kvaser_down(self):
        try:
            return {"down": True, "readback": self.link.set_link(False)}
        except Exception as e:                            # noqa: BLE001
            return {"down": False, "error": "%s: %s" % (type(e).__name__, e)}

    @staticmethod
    def _found(res):
        r = getattr(res, "role", None)
        return {"mode": getattr(res, "mode", None), "driver": getattr(r, "driver", None),
                "netdev": getattr(res, "netdev", None)}

    def node_hold_start(self):
        """canmain into libusb mode for the arm (bench_layer.to_libusb), read
        back, then opened once (open_bench, restore=False: the arm holds the
        mode) and put in RESET at once (gs_mode): silent until a call's
        node_up(). -> {"ok", "detail", "found"}."""
        try:
            f = self._found(self.roles.layer().to_libusb(NODE_ROLE))
        except Exception as e:                            # noqa: BLE001
            return {"ok": False, "detail": "bench_layer.to_libusb %s failed: %s: %s"
                    % (NODE_ROLE, type(e).__name__, e)}
        ok = f["mode"] == "libusb"
        detail = "%s: mode %s (bench_layer.to_libusb)" % (NODE_ROLE, f["mode"])
        if not ok:
            return {"ok": False, "found": f, "detail": detail}
        try:
            self.node_bus = self.roles.open_bench(NODE_ROLE, BITRATE, restore=False)
            self._gs_mode(self.node_bus, False)
        except Exception as e:                            # noqa: BLE001
            self._node_shut()
            return {"ok": False, "found": f, "detail": "%s; the open or the RESET failed: %s: %s"
                    % (detail, type(e).__name__, e)}
        return {"ok": True, "found": f, "detail": detail + "; opened for the arm, in RESET"}

    def _node_shut(self):
        """The arm's canmain bus shut down. -> None, or the error's text."""
        b, self.node_bus = self.node_bus, None
        if b is None:
            return None
        try:
            b.shutdown()
        except Exception as e:                            # noqa: BLE001
            return "%s: %s" % (type(e).__name__, e)
        return None

    def node_hold_end(self):
        """The arm's canmain bus shut down, then canmain back on the kernel's
        gs_usb with a netdev (bench_layer.to_socketcan), read back.
        -> {"ok", "detail", "found"}."""
        shut = self._node_shut()
        if shut is not None:
            self.log("    %s: the arm's bus did not shut down: %s" % (NODE_ROLE, shut))
        try:
            f = self._found(self.roles.layer().to_socketcan(NODE_ROLE, wait_s=NODE_BIND_WAIT_S))
        except Exception as e:                            # noqa: BLE001
            return {"ok": False, "detail": "bench_layer.to_socketcan %s failed: %s: %s"
                    % (NODE_ROLE, type(e).__name__, e)}
        ok = f["mode"] == "socketcan" and f["driver"] == "gs_usb" and bool(f["netdev"])
        return {"ok": ok, "found": f, "detail": "%s: mode %s, driver %s, netdev %s "
                "(bench_layer.to_socketcan)" % (NODE_ROLE, f["mode"], f["driver"], f["netdev"])}

    def _gs_mode(self, bus, start):
        """The hold node's mode: canbench's bench_layer.gs_mode (one MODE
        control transfer on the open bus: START with its open's flags, or
        RESET; never GsUsb.start()), through adapter_roles.layer(), which
        sets the bench guard."""
        return self.roles.layer().gs_mode(bus, start)

    def node_up(self):
        """The hold's node up: the arm's canmain bus to START (_gs_mode; it
        acknowledges), reading the frames it receives. open_called and
        opened bound the START's control transfer. The reader reads on
        after an exception from recv(), counted in rx_errors."""
        n = {"open_called": time.perf_counter(), "rx": [], "error": None,
             "rx_errors": 0, "rx_error_first": []}
        try:
            if self.node_bus is None:
                raise RuntimeError("%s was not opened for the arm" % NODE_ROLE)
            self._gs_mode(self.node_bus, True)
            n["bus"] = self.node_bus
        except Exception as e:                            # noqa: BLE001
            n["error"] = "%s: %s" % (type(e).__name__, e)
        n["opened"] = time.perf_counter()
        stop = threading.Event()

        def rx():
            while not stop.is_set() and n.get("bus") is not None:
                try:
                    m = n["bus"].recv(0.01)
                except Exception as e:                    # noqa: BLE001
                    n["rx_errors"] += 1
                    if len(n["rx_error_first"]) < RX_ERRORS_KEPT:
                        n["rx_error_first"].append("%s: %s" % (type(e).__name__, e))
                    stop.wait(RX_ERROR_PAUSE_S)
                    continue
                if m is not None and not m.is_error_frame and m.arbitration_id == 0x7FE:
                    n["rx"].append((time.perf_counter(), bytes(m.data).hex()))
        n["_stop"], n["_t"] = stop, threading.Thread(target=rx, daemon=True)
        n["_t"].start()
        return n

    def node_down(self, n):
        """The hold's node down: the bus to RESET (_gs_mode; silent), closed
        stamped when the transfer returns, then its reader stopped."""
        if n.get("bus") is not None:
            try:
                self._gs_mode(n["bus"], False)
            except Exception as e:                        # noqa: BLE001
                n["error"] = "%s: %s" % (type(e).__name__, e)
        n["closed"] = time.perf_counter()
        n["_stop"].set()
        n["_t"].join(1.0)
        return {k: n[k] for k in ("open_called", "opened", "closed", "rx", "error",
                                  "rx_errors", "rx_error_first")}

    def close_buses(self):
        self.flood_stop()
        self._stop.set()
        if self._reader is not None:
            self._reader.join(2.0)
            self._reader = None
        for b in {id(x): x for x in (self.wbus, self.pc) if x is not None}.values():
            try:
                b.shutdown()
            except Exception:                             # noqa: BLE001
                pass
        self.wbus = self.pc = None

    def close(self):
        self.close_buses()
        self._node_shut()
        try:
            self.log("    rig closed: " + self.link.set_link(False))
        except Exception as e:                            # noqa: BLE001
            self.log("    rig: the Kvaser's link not taken down: %s" % e)


def serial_text(b):
    """The log's text column: 0x21-0x7E but a backslash as they are, every
    other byte as \\xNN, so the column is one token of ASCII."""
    return "".join(chr(c) if 0x21 <= c <= 0x7E and c != 0x5C else "\\x%02x" % c for c in b)


class SerialTap(object):
    """The X2's port with every byte read and written logged to `f`, a text
    stream (THE SERIAL LOG in the docstring)."""

    def __init__(self, ser, f, clock=time.perf_counter, wall=time.time):
        self.ser, self.f, self.clock, self.wall = ser, f, clock, wall
        self.timeout = ser.timeout
        self.pending = b""
        self.n = {"rx": 0, "tx": 0}
        self._lock = threading.Lock()
        self.f.write("# raw serial log: epoch_s perf_s dir bytes hex text\n")
        self.f.flush()

    def _note(self, d, b):
        perf, wall = self.clock(), self.wall()
        with self._lock:
            self.n[d] += len(b)
            self.f.write("%.6f %.6f %s %d %s %s\n" % (wall, perf, d, len(b), b.hex(),
                                                     serial_text(b)))
            self.f.flush()

    def readline(self):
        """One line up to its newline, or what came before the port's
        timeout; each chunk logged as it is read."""
        end = time.monotonic() + (self.timeout or 0.0)
        while b"\n" not in self.pending:
            b = self.ser.read(max(1, self.ser.in_waiting))
            if b:
                self._note("rx", b)
                self.pending += b
            if not b or time.monotonic() >= end:
                break
        if b"\n" in self.pending:
            line, self.pending = self.pending.split(b"\n", 1)
            return line + b"\n"
        line, self.pending = self.pending, b""
        return line

    def write(self, b):
        self._note("tx", bytes(b))
        return self.ser.write(b)

    def flush(self):
        self.ser.flush()

    def close(self):
        try:
            self.ser.close()
        finally:
            with self._lock:
                self.f.write("# closed: rx %d bytes, tx %d bytes\n" % (self.n["rx"], self.n["tx"]))
                self.f.close()


def open_tapped(port, path, opener=None):
    """The X2's port (serial_open.open_quiet, 115200, 0.2 s) behind a
    SerialTap logging to `path`. If the log does not open, the port is
    closed again and the error raised."""
    if opener is None:
        import serial_open
        opener = serial_open.open_quiet
    ser = opener(port, 115200, 0.2)
    try:
        f = open(path, "w", encoding="ascii")
    except Exception:
        ser.close()
        raise
    return SerialTap(ser, f)


def run_bench(a):
    import bench_t19 as B
    out = open(a.out, "w", encoding="utf-8")

    def log(s):
        print(s)
        out.write(s + "\n")
        out.flush()
    wanted = a.arms.split(",") if a.arms else list(ARM_NAMES)
    rec = {"when": datetime.datetime.now().isoformat(), "arms": wanted, "plan": a.plan,
           "seed": a.seed, "phases": {}}
    rc = 3
    try:
        log("run at %s; bench_t19_probe arms %s" % (rec["when"], ",".join(wanted)))
        unknown = [n for n in wanted if n not in ARM_NAMES]
        if unknown:
            log("VOID: unknown arm(s) %s" % ",".join(unknown))
            return 3
        try:
            T, _J = analysis()
            rec["probe_analysis"] = os.path.dirname(os.path.abspath(T.__file__))
        except Exception as e:                            # noqa: BLE001
            log("VOID: the pinned probe_analysis did not load: %s: %s" % (type(e).__name__, e))
            return 3
        rec["serial_log"] = os.path.splitext(a.out)[0] + ".serial.txt"
        try:
            ser = open_tapped(a.port, rec["serial_log"])
        except Exception as e:                            # noqa: BLE001
            log("VOID: the X2's port %s or its raw log %s did not open (%s: %s): no arm run"
                % (a.port, rec["serial_log"], type(e).__name__, e))
            return 3
        rig = None
        try:
            board = B.Board(ser, log)
            h = board.hello()
            if (h or {}).get("elf_sha256") != a.elf_sha256:
                log("VOID: the board is not running the image whose ELF sha256 is %s "
                    "(HELLO %s): no arm run" % (a.elf_sha256, h))
                return 3
            rec["hello"] = h
            rig = ProbeRig(log)
            rc, lines = verdict(run_arms(board, rig, log, wanted, a.plan, a.seed, rec), wanted)
        finally:
            if rig is not None:
                rig.close()
            ser.close()
            rec["serial_bytes"] = dict(ser.n)
            log("serial log: %s (rx %d bytes, tx %d bytes)"
                % (rec["serial_log"], ser.n["rx"], ser.n["tx"]))
        for ln in lines:
            log(ln)
        log("RESULT: %s" % {0: "PASS", 1: "FAIL", 3: "VOID"}[rc])
        return rc
    finally:
        rec["rc"] = rc
        path = os.path.splitext(a.out)[0] + ".json"
        with open(path, "w", encoding="utf-8") as f:
            json.dump(rec, f, indent=1, default=str)
        log("record: %s" % path)
        out.close()


# ---- self-test --------------------------------------------------------------

def _old_answer(kv, bad):
    """The probe's older-phase answer (test_app/README.md, "The answer") for
    the arguments kv, every trial live, its frame seen by the witness."""
    reps, d0 = int(kv.get("reps", 3)), int(kv.get("d0", 0))
    d1, step = int(kv.get("d1", 0)), int(kv.get("step", 20))
    steps = (d1 - d0) // step + 1
    ph = kv.get("phase", "abort")
    head = {"probe": "gi_txabort", "git": "x", "phase": ph, "gate": kv.get("gate", "off"),
            "label": kv.get("label", ""), "retry": str(kv.get("retry", "0")),
            "reps": reps + (1 if "clamp" in bad else 0), "d0": d0, "d1": d1, "step": step,
            "steps": steps, "settle_ms": int(kv.get("settle", 2)), "query_given": True,
            "n": steps * reps, "run_us": 1000, "uptime_us": 5, "silent": False,
            "filter_narrowed": False}
    if "clamp" in bad:
        head["n"] = steps * head["reps"]
    trials = []
    for i in range(steps * reps):
        req = d0 + (i // reps) * step
        trials.append({"t": i, "req": req, "act": 0 if ph == "control" else
                       (-1 if ph == "noabort" else req), "gate_us": -1, "edge_us": -1,
                       "tbs_b": 0, "ts_b": 0, "rs_b": 0, "tcs_b": 0, "mtx_b": 1, "mtx_a": 0,
                       "free_us": 5, "mtx0_us": 5, "txalert_us": 6, "alerts": 2, "txalerts": 2,
                       "d_tx_failed": 0, "d_bus_err": 0, "d_arb_lost": 0, "next_tx_err": 0,
                       "cleanup": 0, "cleanup_us": -1, "cleanup_mtx": 0, "pre_cleanup": 0,
                       "att": 1, "ts1": 0, "tbs_us": -1, "retry_bound_hit": 0, "skip": ""})
    head["trials"] = trials
    return head


def _unacked_answer(kv, bad):
    ph = kv["phase"]
    hold = int(kv.get("hold_ms", 0))
    tr = {"t": 0, "skip": "", "reinstalled": True, "st_pre": 12, "tec_pre": 0, "tx_call_ns": 1000,
          "samples": 100, "max_gap_ns": 900, "gaps": 0, "ev_lost": 0, "attempts": 3,
          "end_ns": 1000000, "cleared": "hold" if hold else "never", "clear_ns": -1,
          "wait_timeout": False, "freed_before": False, "met_ns": -1, "anchor_ns": -1,
          "abort_ns": -1, "ab_issued": False, "ab_st_before": 0, "ab_st_after": 0,
          "ab_tec": 0, "ab_attempt": 0, "free_after_abort_ns": -1,
          "hold_ns": hold * 1000000 if hold else -1, "hold_tbs": 1 if hold else -1,
          "hold_tcs": 1 if hold else -1, "alerts_hold": 2 if hold else 0,
          "cleanup": False, "cleanup_ns": -1, "cleanup_aborts": 0, "clk_cyc": 1, "clk_us": 1,
          "events": [[0, 36, 8, 0], [300000, 4, 24, 0], [600000, 36, 24, 0]]}
    head = {"probe": "gi_txabort", "git": "x", "phase": ph, "label": kv.get("label"),
            "reps": int(kv.get("reps", 1)), "settle_ms": int(kv.get("settle", 20)),
            "fresh": int(kv.get("fresh", 1)), "irq": kv.get("irq", "on"),
            "window_us": int(kv.get("window_us", 10000)), "wait_att": int(kv.get("wait_att", -1)),
            "delay_us": int(kv.get("delay_us", -1)), "hold_ms": hold if hold else 0,
            "cpu_hz": 240000000, "cpu_hz_end": 240000000, "n": 1, "trials": [tr],
            "stack_free_min": 3000}
    if "echo" in bad:
        head["irq"] = "on" if head["irq"] == "off" else "off"
    return head


class _FakeApp(object):
    """The T19 app's txabort answers; `bad` breaks one thing by name."""

    def __init__(self, bad=None):
        self.bad = set(bad or [])
        self.calls = []

    def answer(self, line):
        w = line.split()
        kv = dict(x.split("=", 1) for x in w[1:])
        self.calls.append(kv)
        a = {"cmd": line, "core": 1, "t0_us": 1, "status": 200, "t1_us": 2}
        if "refuse" in self.bad:
            a.update(status=400, error="phase", answer={"error": "phase"})
            return a
        p = (_unacked_answer if kv.get("phase") in ("m1", "m2", "m3") else _old_answer)(kv, self.bad)
        a["answer"] = json.dumps(p) if "as-string" in self.bad else p
        return a


class _FakeSer(object):
    """The port as pyserial gives it: read(n), in_waiting, timeout. Every
    byte it took (got) and gave (gave) is kept, for the serial log's checks."""
    timeout = 0.2

    def __init__(self, app):
        self.app, self.buf, self.got, self.gave = app, b"", b"", b""
        self.closed = False

    def _out(self, s):
        self.buf += (s + "\r\n").encode("ascii")

    def write(self, b):
        self.got += b
        line = b.decode("ascii").strip()
        if line == "HELLO?":
            self._out("@HELLO s3probe version=x elf_sha256=%s idf=v5.4.2" % ("ab" * 32))
            return
        if "silent" in self.app.bad:
            return
        if "reboot" in self.app.bad:
            self._out("@HELLO s3probe version=x elf_sha256=%s idf=v5.4.2" % ("ab" * 32))
        self._out(json.dumps(self.app.answer(line)))

    def flush(self):
        pass

    @property
    def in_waiting(self):
        return len(self.buf)

    def read(self, n):
        b, self.buf = self.buf[:n], self.buf[n:]
        self.gave += b
        return b

    def close(self):
        self.closed = True


class _ChunkSer(object):
    """A port that gives scripted chunks: in_waiting is the next chunk's
    size, and read(n) gives at most n of its bytes."""
    timeout = 0.2

    def __init__(self, chunks):
        self.chunks, self.got, self.closed = list(chunks), b"", False

    @property
    def in_waiting(self):
        return len(self.chunks[0]) if self.chunks else 0

    def read(self, n):
        if not self.chunks:
            return b""
        b, rest = self.chunks[0][:n], self.chunks[0][n:]
        if rest:
            self.chunks[0] = rest
        else:
            self.chunks.pop(0)
        return b

    def write(self, b):
        self.got += b

    def flush(self):
        pass

    def close(self):
        self.closed = True


class _CountStream(io.StringIO):
    """A text stream that counts its writes and flushes."""

    def __init__(self):
        io.StringIO.__init__(self)
        self.writes = self.flushes = 0

    def write(self, s):
        self.writes += 1
        return io.StringIO.write(self, s)

    def flush(self):
        self.flushes += 1


def _log_rows(text):
    """The serial log's chunk lines -> [(epoch, perf, dir, n, bytes, text)]."""
    rows = []
    for ln in text.splitlines():
        if ln.startswith("#"):
            continue
        w = ln.split(" ")
        rows.append((float(w[0]), float(w[1]), w[2], int(w[3]), bytes.fromhex(w[4]), w[5]))
    return rows


class _FakeFlood(object):
    sent, refused, seconds = 4000, 0, 2.0


class _FakeRig(object):
    """The rig's calls logged; the witness sees each trial frame once."""

    def __init__(self, app, fail=None, quiet_frames=0, kv_down=True, node_sends=True,
                 hold_ok=True, hold_end_ok=True, node_rx_errors=0):
        self.app, self.fail, self.calls = app, fail, []
        self.quiet_frames, self.kv_down, self.node_sends = quiet_frames, kv_down, node_sends
        self.hold_ok, self.hold_end_ok = hold_ok, hold_end_ok
        self.node_rx_errors = node_rx_errors
        self.kind = None
        self.n = 0
        self.flooding = False

    def set(self, kind):
        self.calls.append(("set", kind))
        if self.fail == kind:
            raise RuntimeError("canctl refused")
        self.kind = kind

    def witness_start(self):
        self.calls.append(("witness",))

    def witness_stop(self):
        kv = self.app.calls[-1] if self.app.calls else {}
        reps, d0 = int(kv.get("reps", 0)), int(kv.get("d0", 0))
        d1, step = int(kv.get("d1", 0)), int(kv.get("step", 20))
        n = 0 if not kv or kv.get("phase") == "control" else ((d1 - d0) // step + 1) * reps
        return [(0.001 * i, 0x7FE, bytes([i & 0xFF, i >> 8, 0xAB, 0x7E, 0, 0, 0, 0]), False, False)
                for i in range(n)] + [(1.0, 0x300, bytes(8), False, False)] * (1 if self.flooding else 0)

    def flood_start(self, ids):
        self.calls.append(("flood", tuple(ids)))
        self.flooding = True

    def flood_stop(self):
        self.calls.append(("flood-stop",))
        self.flooding = False
        return _FakeFlood()

    def kvaser_down(self):
        self.calls.append(("kvaser-down",))
        return {"down": self.kv_down}

    def node_hold_start(self):
        self.calls.append(("hold-start",))
        return {"ok": self.hold_ok, "detail": "canmain: mode %s"
                % ("libusb" if self.hold_ok else "socketcan")}

    def node_hold_end(self):
        self.calls.append(("hold-end",))
        return {"ok": self.hold_end_ok, "detail": "canmain: mode %s"
                % ("socketcan" if self.hold_end_ok else "libusb")}

    def mark(self):
        self.n += 1
        return self.n

    def since(self, mark):
        if mark == 1:
            return [(0.0, 0.0, 0x100, 8, "00" * 8, False, 0.0)] * self.quiet_frames
        return []

    def node_up(self):
        self.calls.append(("node-up",))
        return {"open_called": 0.30, "opened": 0.40, "rx": [], "error": None}

    def node_down(self, n):
        self.calls.append(("node-down",))
        n = dict(n, closed=1.70, rx_errors=self.node_rx_errors,
                 rx_error_first=["error: unpack requires a buffer of 24 bytes"]
                 if self.node_rx_errors else [])
        if self.node_sends:
            n["rx"] = [(1.0, "0000ab7e00000000")]
        return n


def self_test():
    fails = []

    def check(ok, what):
        print("%s  %s" % ("ok  " if ok else "FAIL", what))
        if not ok:
            fails.append(what)

    import bench_t19 as B
    global OLD_TIMEOUT_S, CALL_TIMEOUT_S
    OLD_TIMEOUT_S = CALL_TIMEOUT_S = 0.05       # the fakes answer at once or never

    def run(bad=None, wanted=None, rig_kw=None, plan_name="smoke"):
        app = _FakeApp(bad)
        app.ser, app.log = _FakeSer(app), io.StringIO()
        app.tap = SerialTap(app.ser, app.log)
        b = B.Board(app.tap, lambda s: None)
        r = _FakeRig(app, **(rig_kw or {}))
        rec = {"phases": {}}
        t = [0.0]

        def clock():
            t[0] += 0.01
            return t[0]
        r.logs = []
        res = run_arms(b, r, r.logs.append, wanted or list(ARM_NAMES), plan_name, 1, rec,
                       sleep=lambda s: None, clock=clock)
        return verdict(res, wanted or list(ARM_NAMES)), res, r, app, rec

    T, J = analysis()
    (rc, lines), res, r, app, rec = run()
    check(rc == 0 and lines[0].startswith("PASS"), "a board that answers as the README says -> "
          "PASS: %s" % lines)
    check([n for n, _o, _l in res] == ARM_NAMES, "every arm ran, in order")
    check(sum(1 for _n, o, _l in res if o == MEASURED) == len(OLD_PHASES) + 1,
          "quiet and every older phase MEASURED, none judged")
    sets = [c[1] for c in r.calls if c[0] == "set"]
    check(sets == ["ack"] * (len(OLD_PHASES) + 1) + ["noack"],
          "rigs: ack for quiet and the older phases, noack for m1-m3: %s" % sets)
    floods = [c for c in r.calls if c[0] == "flood"]
    check(len(floods) == 3 and floods[0][1] == FLOOD_IDS, "the flood runs for held, contend and "
          "retry only, on FLOOD_IDS: %s" % floods)
    # F1: rec["flood"] written for every phase with the flood, and for no other
    fl = {k: "flood" in v for k, v in rec["phases"].items() if k != "quiet"}
    check(fl == {"control": False, "noabort": False, "idle": False, "held": True,
                 "contend": True, "retry": True}, "F1: rec['flood'] in held, contend and retry "
          "only: %s" % fl)
    check(set(rec["phases"]["held"]["flood"]) == {"sent", "refused", "seconds", "frames_per_s",
                                                  "witnessed_fps"},
          "F1: the flood record has what summarise() and wican_txabort_bench.py give it")
    old = [c for c in app.calls if c.get("phase") in ("control", "noabort", "abort")]
    check([c["label"] for c in old] == [p[0] for p in OLD_PHASES],
          "each older phase labelled with its arm: %s" % [c.get("label") for c in old])
    check(old[2] == {"phase": "abort", "label": "idle", "gate": "off", "reps": "3", "d0": "0",
                     "d1": "400", "step": "20", "settle": "5"},
          "idle's arguments are wican_txabort_bench.py's: %s" % old[2])
    # F3: control is sent no d0, d1 or step, so act-req is 0 on its rows
    check(not any(k in old[0] for k in ("d0", "d1", "step")),
          "F3: control sent no d0, d1 or step: %s" % old[0])
    try:
        plan_args("control", "control", {"reps": 5, "d0": 20})
        check(False, "F3: a control call with d0 refused")
    except ValueError:
        check(True, "F3: a control call with d0 refused")
    # the label guard
    for lab in ('a"b', "a\\b", "a\tb", "x" * 32, "", "a b"):
        try:
            safe_label(lab)
            check(False, "label %r refused" % lab)
        except ValueError:
            check(True, "label %r refused" % lab)
    check(safe_label("M3p100_07") == "M3p100_07", "a plain label passes")
    try:
        plan_args('a"b', "abort", {"reps": 1})
        check(False, "a label with a quote is never sent")
    except ValueError:
        check(True, "a label with a quote is never sent")
    try:
        call_line(dict(J.plan("smoke", 1)[0], label='M1"x'))
        check(False, "an m1-m3 call with a quote in its label is never sent")
    except ValueError:
        check(True, "an m1-m3 call with a quote in its label is never sent")
    # the witness join: every trial of idle seen once on the wire
    idle = rec["phases"]["idle"]["trials"]
    check(all(t["wire"] == {"kvaser": 1} for t in idle) and len(idle) == 63,
          "idle: each of 63 trials joined to its witness frame by number")
    # m1-m3
    m = [c for c in app.calls if c.get("phase") in ("m1", "m2", "m3")]
    want = [J.call_args(c) for c in J.plan("smoke", 1)]
    check([["%s=%s" % kv for kv in c.items()] for c in m] == want,
          "m1-m3: each call's arguments are call_args(), in the plan's order")
    ups = sum(1 for c in r.calls if c[0] == "node-up")
    check(ups == sum(1 for c in J.plan("smoke", 1) if c.get("hold_ms")) and ups > 0,
          "the node up and down once in each call with a hold (%d)" % ups)
    rows = rec["unacked"]["rows"]
    check(all(rw.get("stack_free_min") == 3000 for rw in rows),
          "stack_free_min recorded on every row")
    check(rec["unacked"]["control"] == "passed", "the positive control passed")
    check(r.calls.index(("kvaser-down",)) < r.calls.index(("node-up",)),
          "the Kvaser's link taken down before the first m1-m3 call")
    last_down = len(r.calls) - 1 - r.calls[::-1].index(("node-down",))
    check(r.calls.count(("hold-start",)) == 1 and r.calls.count(("hold-end",)) == 1
          and r.calls.index(("kvaser-down",)) < r.calls.index(("hold-start",))
          < r.calls.index(("node-up",)) and last_down < r.calls.index(("hold-end",)),
          "canmain held in libusb once, from before the first hold to after the last")
    # the serial log: every byte, each chunk stamped as it is read
    rows = _log_rows(app.log.getvalue())
    rx = b"".join(rw[4] for rw in rows if rw[2] == "rx")
    tx = b"".join(rw[4] for rw in rows if rw[2] == "tx")
    check(rx and rx == app.ser.gave and tx and tx == app.ser.got
          and app.tap.n == {"rx": len(rx), "tx": len(tx)},
          "serial log: every byte read (%d) and written (%d), in order" % (len(rx), len(tx)))
    dirs = [rw[2] for rw in rows]
    check(dirs.count("tx") == len(app.calls) and dirs[0] == "tx" and dirs[-1] == "rx"
          and all(dirs[i + 1] == "rx" for i, d in enumerate(dirs) if d == "tx"),
          "serial log: one tx chunk for each command, each followed by its answer's rx")
    (rc, lines), _res, _r, a5, _rec = run(["silent"], wanted=["unacked"])
    d5 = [rw[2] for rw in _log_rows(a5.log.getvalue())]
    check(rc == 1 and d5 and set(d5) == {"tx"},
          "serial log: a silent board -> the commands logged and no rx byte after them")
    t = [0, 100]

    def clk():
        t[0] += 1
        return float(t[0])

    def wall():
        t[1] += 1
        return float(t[1])
    cs, st = _ChunkSer([b"ab", b"c\r\nde", b"f\n", b"gh"]), _CountStream()
    tap = SerialTap(cs, st, clock=clk, wall=wall)
    got = [tap.readline() for _i in range(4)]
    check(got == [b"abc\r\n", b"def\n", b"gh", b""],
          "the tap's readline: one line up to its newline, the rest kept, a part line at the "
          "timeout: %s" % got)
    rows = _log_rows(st.getvalue())
    check([(rw[1], rw[0], rw[2], rw[3], rw[4]) for rw in rows]
          == [(1.0, 101.0, "rx", 2, b"ab"), (2.0, 102.0, "rx", 5, b"c\r\nde"),
              (3.0, 103.0, "rx", 2, b"f\n"), (4.0, 104.0, "rx", 2, b"gh")],
          "the tap: each chunk logged as read, with its own perf and epoch stamps: %s"
          % [(rw[1], rw[0], rw[4]) for rw in rows])
    tap.write(b"x\n")
    check(st.writes >= 6 and st.flushes == st.writes,
          "the tap: every log line flushed at once (%d writes, %d flushes)"
          % (st.writes, st.flushes))
    check(serial_text(b"a b\\\r\n~") == "a\\x20b\\x5c\\x0d\\x0a~",
          "the log's text column: one ASCII token, other bytes as \\xNN: %s"
          % serial_text(b"a b\\\r\n~"))
    import scratch_dir
    sd = scratch_dir.make("t19-probe-selftest")
    try:
        opened = []

        def opener(port, baud, timeout):
            opened.append((port, baud, timeout))
            return _ChunkSer([b"hi\n"])
        p = os.path.join(sd, "x.serial.txt")
        tp = open_tapped("PORT", p, opener=opener)
        tp.write(b"q\n")
        line = tp.readline()
        tp.close()
        with open(p, encoding="ascii") as f:
            on_disk = [(rw[2], rw[4]) for rw in _log_rows(f.read())]
        check(opened == [("PORT", 115200, 0.2)] and line == b"hi\n"
              and on_disk == [("tx", b"q\n"), ("rx", b"hi\n")] and tp.ser.closed,
              "open_tapped: the port behind the tap, its bytes in the file: %s" % on_disk)
        held = []

        def opener2(port, baud, timeout):
            held.append(_ChunkSer([]))
            return held[-1]
        try:
            open_tapped("PORT", os.path.join(sd, "no", "such", "x.txt"), opener=opener2)
            check(False, "open_tapped: a log that does not open raises")
        except OSError:
            check(held and held[0].closed, "open_tapped: a log that does not open raises, "
                  "and the port is closed again")
    finally:
        scratch_dir.remove(sd)
    (rc, lines), _res, r2, a2, _rec = run(rig_kw={"hold_ok": False}, wanted=["unacked"])
    check(rc == 3 and "not in libusb mode" in lines[0] and ("hold-end",) in r2.calls
          and not any(c.get("phase") in ("m1", "m2", "m3") for c in a2.calls),
          "canmain not in libusb -> VOID, no call sent, canmain still handed back: %s" % lines[:1])
    (rc, lines), res4, _r, _a, _rec = run(rig_kw={"hold_end_ok": False}, wanted=["unacked"])
    arm_lines = [ln for _n, _o, ls in res4 for ln in ls]
    check(rc == 0 and any("not back on gs_usb" in ln for ln in arm_lines),
          "canmain not back on gs_usb -> a line in the arm, the verdict unchanged: %s"
          % arm_lines[-1:])
    (rc, lines), _res, r3, a3, _rec = run(rig_kw={"kv_down": False}, wanted=["unacked"])
    check(rc == 3 and "not down" in lines[0] and ("hold-start",) not in r3.calls
          and not any(c.get("phase") in ("m1", "m2", "m3") for c in a3.calls),
          "the Kvaser's link not down -> VOID, no call sent: %s" % lines[:1])
    # the real rig's node: canmain opened with restore=False, no link touched
    seen = []

    class _Res(object):
        def __init__(self, mode, driver, netdev):
            self.mode, self.netdev = mode, netdev
            self.role = type("R", (), {"driver": driver})()

    # the pinned canbench's own bench_layer.gs_mode (can_tools_pin.use), run
    # on the fake bus below with a guard that lets it through
    import adapter_roles
    real_layer = adapter_roles._pinned_layer()

    class _Layer(object):
        def to_libusb(self, role):
            seen.append(("to_libusb", role))
            return _Res("libusb", None, None)

        def to_socketcan(self, role, wait_s=None):
            seen.append(("to_socketcan", role))
            return _Res("socketcan", "gs_usb", "canmain")

        def gs_mode(self, bus, start):
            old = real_layer.set_guard(lambda: None)
            try:
                return real_layer.gs_mode(bus, start)
            finally:
                real_layer.set_guard(old)

    import struct
    from gs_usb import gs_usb as G
    stamps = {}

    class _Dev(object):
        """pyusb's device: each control transfer logged by the mode it sets."""
        def ctrl_transfer(self, rt, req, val, idx, data):
            mode, flags = struct.unpack("<II", bytes(data))
            ok = (rt, req, val, idx) == (0x41, G._GS_USB_BREQ_MODE, 0, 0)
            name = {G.GS_CAN_MODE_START: "START", G.GS_CAN_MODE_RESET: "RESET"}.get(mode, mode)
            time.sleep(0.02)
            stamps.setdefault(name, []).append(time.perf_counter())
            seen.append(("mode", name, flags) if ok else ("ctrl", rt, req, val, idx))

    class _Gs(object):
        device_flags = 0x10
        device_info = type("I", (), {"icount": 0})()      # one channel

        def __init__(self):
            self.gs_usb = _Dev()

        def start(self, flags=0):
            seen.append(("usb-reset-start",))

        def stop(self):
            seen.append(("mode", "RESET", 0))

    class _BusRole(object):
        """canbench's Resolved on a bus open_bench opened: a libusb gs_usb role."""
        interface = "gs_usb"
        role = type("R", (), {"role": "canmain"})()

    class _Bus(object):
        bench_role = _BusRole()

        def __init__(self, recv_raises=0):
            self.gs_usb = _Gs()
            self._is_shutdown = False
            self.recv_raises = recv_raises

        def recv(self, t):
            if self.recv_raises:
                self.recv_raises -= 1
                raise struct.error("unpack requires a buffer of 24 bytes")
            time.sleep(t)
            import can
            return can.Message(arbitration_id=0x7FE, is_extended_id=False,
                               data=bytes([0, 0, 0xAB, 0x7E, 0, 0, 0, 0]))

        def shutdown(self):
            self._is_shutdown = True
            seen.append(("shutdown",))

    class _Roles(object):
        def layer(self):
            return _Layer()

        def open_bench(self, role, bitrate, **kw):
            seen.append(("open", role, bitrate, kw.get("restore", True)))
            return _Bus()

    class _Link(object):
        def set_link(self, up, **kw):
            seen.append(("set_link", up))
            return "kvaser link"
    pr = ProbeRig(lambda s: None, link=_Link(), roles=_Roles())
    h0 = pr.node_hold_start()
    nds = [pr.node_down(pr.node_up()) for _k in range(2)]
    h1 = pr.node_hold_end()
    want = [("to_libusb", "canmain"), ("open", "canmain", BITRATE, False), ("mode", "RESET", 0),
            ("mode", "START", 0x10), ("mode", "RESET", 0), ("mode", "START", 0x10),
            ("mode", "RESET", 0), ("shutdown",), ("to_socketcan", "canmain")]
    check(h0["ok"] and h1["ok"] and seen == want
          and all(nd["error"] is None and nd["opened"] <= nd["closed"] for nd in nds),
          "the rig's node: canmain held in libusb, opened once for the arm with restore=False "
          "and put in RESET, each call START then RESET (the open's flags, no USB reset), "
          "shut down at the end, no Kvaser link step: %s" % seen)
    check(all(nds[k]["open_called"] < stamps["START"][k] <= nds[k]["opened"]
              and stamps["RESET"][k + 1] <= nds[k]["closed"] for k in range(2)),
          "the node record bounds the mode transfers: open_called before START, opened after "
          "it, closed after the RESET: %s %s" % (stamps, [(n["open_called"], n["opened"],
                                                          n["closed"]) for n in nds]))
    seen[:] = []
    pn = ProbeRig(lambda s: None, link=_Link(), roles=_Roles())
    nn = pn.node_down(pn.node_up())
    check(nn["error"] and "not opened" in nn["error"] and not any(s[0] == "mode" for s in seen),
          "a call's node with no arm open: an error in the node record, no mode sent: %s"
          % nn["error"])

    class _RaisingRoles(_Roles):
        def open_bench(self, role, bitrate, **kw):
            seen.append(("open", role, bitrate, kw.get("restore", True)))
            return _Bus(recv_raises=2)
    seen[:] = []
    px = ProbeRig(lambda s: None, link=_Link(), roles=_RaisingRoles())
    px.node_hold_start()
    nu = px.node_up()
    time.sleep(0.2)
    nx = px.node_down(nu)
    px.node_hold_end()
    check(nx["rx_errors"] == 2 and len(nx["rx_error_first"]) == 2
          and all("unpack requires" in e for e in nx["rx_error_first"]) and len(nx["rx"]) > 0
          and nx["error"] is None,
          "the node's reader reads on after recv() raises: both exceptions counted and kept, "
          "the frames after them read: errors %s %s, %d frame(s)"
          % (nx["rx_errors"], nx["rx_error_first"], len(nx["rx"])))
    _v, res3, rx_rig, _a, rec3 = run(rig_kw={"node_rx_errors": 1}, wanted=["unacked"])
    trouble = [ln for ln in rx_rig.logs if "exception(s) from recv(), read on" in ln]
    arm_lines = [ln for _n, _o, ls in res3 for ln in ls if "whose node" in ln]
    check(rec3["unacked"].get("node_trouble") and trouble and "unpack requires" in trouble[0]
          and any("whose node had a mode error or a reader exception" in ln for ln in arm_lines),
          "a call whose node reader raised: its log line names it, and the arm's lines count "
          "it: %s / %s" % (trouble[:1], arm_lines))

    class _BadRoles(_Roles):
        def open_bench(self, role, bitrate, **kw):
            raise RuntimeError("no device")
    seen[:] = []
    pb = ProbeRig(lambda s: None, link=_Link(), roles=_BadRoles())
    hb = pb.node_hold_start()
    check(not hb["ok"] and "no device" in hb["detail"] and pb.node_bus is None,
          "the rig: canmain's open failing at the arm's start is not ok: %s" % hb["detail"])

    class _Gs2(_Gs):
        def __init__(self):
            self.gs_usb = type("D", (), {"ctrl_transfer": lambda *a: (_ for _ in ()).throw(
                OSError("pipe"))})()

    class _ResetFails(_Roles):
        def open_bench(self, role, bitrate, **kw):
            b = _Bus()
            b.gs_usb = _Gs2()
            return b
    seen[:] = []
    pr2 = ProbeRig(lambda s: None, link=_Link(), roles=_ResetFails())
    hr = pr2.node_hold_start()
    check(not hr["ok"] and "RESET failed" in hr["detail"] and ("shutdown",) in seen
          and pr2.node_bus is None,
          "the rig: a RESET that fails after the arm's open is not ok, and the bus is shut: %s"
          % hr["detail"])

    class _WrongLayer(_Layer):
        """Read-backs in the wrong mode; gs_mode as _Layer's, so only the
        read-back can refuse."""
        def to_libusb(self, role):
            return _Res("socketcan", "gs_usb", "canmain")

        def to_socketcan(self, role, wait_s=None):
            return _Res("libusb", None, None)

    class _WrongRoles(_Roles):
        def layer(self):
            return _WrongLayer()
    pw = ProbeRig(lambda s: None, link=_Link(), roles=_WrongRoles())
    check(not pw.node_hold_start()["ok"] and not pw.node_hold_end()["ok"],
          "the rig: a read-back not in libusb, or not on gs_usb, is not ok")

    (rc, lines), _res, _r, _a, _rec = run(rig_kw={"node_sends": False}, wanted=["unacked"])
    check(rc == 1 and any("positive control" in ln for ln in lines),
          "a control frame that never went out in the hold -> FAIL: %s" % lines[:1])
    (rc, lines), _res, _r, _a, _rec = run(["echo"], wanted=["unacked"])
    check(rc == 1 and any("echo" in ln for ln in lines), "an m1-m3 echo that differs -> FAIL: %s"
          % lines[:1])
    (rc, lines), _res, _r, _a, rec2 = run(["silent"], wanted=["unacked"], plan_name="full")
    check(rc == 1 and rec2["unacked"].get("stopped") and len(rec2["unacked"]["rows"])
          == J.MAX_FAILED_CALLS, "calls with no answer: the plan stops after %d -> FAIL: %s"
          % (J.MAX_FAILED_CALLS, lines[:1]))
    (rc, lines), _res, _r, _a, _rec = run(rig_kw={"quiet_frames": 2}, wanted=["unacked"])
    check(rc == 3 and "another node is sending" in lines[0], "a frame on the witness before "
          "the first call -> VOID: %s" % lines)
    for bad, arm, want in (("clamp", "idle", "THE DEVICE DID NOT RUN WHAT IT WAS ASKED FOR"),
                           ("refuse", "control", "did not answer 200"),
                           ("silent", "control", "no answer"),
                           ("reboot", "control", "the board restarted")):
        (rc, lines), res, _r, _a, _rec = run([bad], wanted=[arm])
        check(rc == 3 and want in lines[0], "%s -> VOID: %s" % (bad, lines[0][:120]))
    (rc, lines), res, _r, _a, _rec = run(["as-string"], wanted=["control", "noabort"])
    check(rc == 0, "an answer given as a JSON string is read: %s" % lines)
    (rc, lines), res, _r, _a, _rec = run(["silent"], wanted=["control", "noabort"])
    check(rc == 3 and len(res) == 1, "a VOID stops the arms after it")
    (rc, lines), res, _r, _a, _rec = run(rig_kw={"fail": "ack"}, wanted=["control"])
    check(rc == 3 and "rig did not go to ack" in lines[0], "a rig failure -> VOID: %s" % lines)
    check(verdict([("control", MEASURED, ["x"])], ["control", "idle"])[0] == 3,
          "an arm asked for and not run -> VOID")
    check(probe_answer({"status": 200, "answer": "not json"}) is None,
          "an answer that is not JSON is no answer")
    print("\n%d check(s) failed" % len(fails) if fails else "\nbench_t19_probe self-test: all OK")
    return 1 if fails else 0


# --can-fail (script_can_fail.py): each edit must make --self-test fail
MUTANTS = [
    ("label: the guard off", "    if not isinstance(label, str) or not LABEL_OK.match(label):",
     "    if not isinstance(label, str):"),
    ("label: m1-m3 labels not checked", "    safe_label(call[\"label\"])\n    return",
     "    return"),
    ("F3: control sent d0", "CONTROL_ARGS = {\"reps\": 5, \"settle\": 20}",
     "CONTROL_ARGS = {\"reps\": 5, \"settle\": 20, \"d0\": 0}"),
    ("F3: the control guard off",
     "    if phase == \"control\" and any(k in kw for k in (\"d0\", \"d1\", \"step\")):",
     "    if False:"),
    ("F1: the flood record dropped", "        p[\"flood\"] = flood_record(fl, wits)\n",
     "        pass\n"),
    ("F1: the flood record a key short",
     "            \"frames_per_s\": round(rate, 1),\n", ""),
    ("flood: never started", "    if flood:\n        rig.flood_start(FLOOD_IDS)\n", ""),
    ("echo: not checked", "        T.answer_record(sent, p)\n", "        p[\"sent\"] = sent\n"),
    ("answer: a refusal read", "    if not isinstance(a, dict) or a.get(\"status\") != 200:",
     "    if not isinstance(a, dict):"),
    ("answer: a JSON string not read", "    if isinstance(p, str):", "    if False:"),
    ("restart: not seen", "    if len(board.hellos) > n_hello:\n        return VOID",
     "    if False:\n        return VOID"),
    ("witness: not joined", "    T.join_phase(p, wits)\n",
     "    T.join_phase(p, [T.WitnessRows(\"kvaser\", [])])\n"),
    ("unacked: the quiet not checked", "    if u[\"quiet_frames\"]:", "    if False:"),
    ("unacked: the node never up", "        if call.get(\"hold_ms\"):\n            sleep(",
     "        if False:\n            sleep("),
    ("unacked: the echo not checked", "            if bad:\n                row[\"error\"] = \"echo: \"",
     "            if False:\n                row[\"error\"] = \"echo: \""),
    ("unacked: the control not judged", "    if u[\"control\"] == \"FAILED\":", "    if False:"),
    ("unacked: the stop rule off", "        if J.stop_now(failed_calls):", "        if False:"),
    ("unacked: no-answer calls not counted", "                failed_calls += 1\n", ""),
    ("unacked: the Kvaser not taken down", "    u[\"kvaser_link_start\"] = rig.kvaser_down()\n",
     "    u[\"kvaser_link_start\"] = {\"down\": True}\n"),
    ("unacked: the Kvaser's link not checked",
     "    if not u[\"kvaser_link_start\"].get(\"down\"):", "    if False:"),
    ("node: canmain never held", "    u[\"node_hold\"] = rig.node_hold_start()\n",
     "    u[\"node_hold\"] = {\"ok\": True}\n"),
    ("node: canmain never handed back", "        u[\"node_hold_end\"] = rig.node_hold_end()\n",
     "        u[\"node_hold_end\"] = {\"ok\": True}\n"),
    ("node: a failed hold runs the calls", "        if not u[\"node_hold\"].get(\"ok\"):",
     "        if False:"),
    ("node: the hand-back not reported", "    if not u[\"node_hold_end\"].get(\"ok\"):",
     "    if False:"),
    ("node: opened with restore", "self.roles.open_bench(NODE_ROLE, BITRATE, restore=False)",
     "self.roles.open_bench(NODE_ROLE, BITRATE)"),
    ("node: the Kvaser's link as the node",
     "            self._gs_mode(self.node_bus, True)\n",
     "            self.link.set_link(True)\n            self._gs_mode(self.node_bus, True)\n"),
    ("node: opened in each call", "            self._gs_mode(self.node_bus, True)\n",
     "            self.node_bus = self.roles.open_bench(NODE_ROLE, BITRATE, restore=False)\n"),
    ("node: up by GsUsb.start() (a USB reset)", "            self._gs_mode(self.node_bus, True)\n",
     "            self.node_bus.gs_usb.start()\n"),
    ("node: the mode sent upside down",
     "        return self.roles.layer().gs_mode(bus, start)\n",
     "        return self.roles.layer().gs_mode(bus, not start)\n"),
    ("node: not silenced after the arm's open",
     "            self.node_bus = self.roles.open_bench(NODE_ROLE, BITRATE, restore=False)\n"
     "            self._gs_mode(self.node_bus, False)\n",
     "            self.node_bus = self.roles.open_bench(NODE_ROLE, BITRATE, restore=False)\n"),
    ("node: never down", "                self._gs_mode(n[\"bus\"], False)\n", "                pass\n"),
    ("node: closed stamped before the RESET",
     "        if n.get(\"bus\") is not None:\n            try:\n                self._gs_mode(n[\"bus\"], False)\n"
     "            except Exception as e:                        # noqa: BLE001\n"
     "                n[\"error\"] = \"%s: %s\" % (type(e).__name__, e)\n"
     "        n[\"closed\"] = time.perf_counter()\n",
     "        n[\"closed\"] = time.perf_counter()\n"
     "        if n.get(\"bus\") is not None:\n            try:\n                self._gs_mode(n[\"bus\"], False)\n"
     "            except Exception as e:                        # noqa: BLE001\n"
     "                n[\"error\"] = \"%s: %s\" % (type(e).__name__, e)\n"),
    ("node: open_called stamped after the START",
     "            self._gs_mode(self.node_bus, True)\n            n[\"bus\"] = self.node_bus\n",
     "            self._gs_mode(self.node_bus, True)\n            n[\"bus\"] = self.node_bus\n"
     "            n[\"open_called\"] = time.perf_counter()\n"),
    ("node reader: stops at the first exception",
     "                    stop.wait(RX_ERROR_PAUSE_S)\n                    continue\n",
     "                    return\n"),
    ("node reader: exceptions not counted", "                    n[\"rx_errors\"] += 1\n",
     "                    pass\n"),
    ("node reader: the exceptions' texts not kept",
     "                    if len(n[\"rx_error_first\"]) < RX_ERRORS_KEPT:\n",
     "                    if False:\n"),
    ("node reader: the count left out of the node record",
     "        return {k: n[k] for k in (\"open_called\", \"opened\", \"closed\", \"rx\", \"error\",\n"
     "                                  \"rx_errors\", \"rx_error_first\")}",
     "        return {k: n[k] for k in (\"open_called\", \"opened\", \"closed\", \"rx\", \"error\",\n"
     "                                  \"rx_error_first\")}"),
    ("node reader: a call's exceptions not logged",
     "        if node is not None and (node.get(\"error\") or node.get(\"rx_errors\")):\n",
     "        if node is not None and node.get(\"error\"):\n"),
    ("node reader: the arm's lines do not count them",
     "    if u.get(\"node_trouble\"):\n        lines.append(", "    if False:\n        lines.append("),
    ("node: no arm open goes unseen",
     "            if self.node_bus is None:\n                raise", "            if False:\n                raise"),
    ("node: the arm's bus not shut at the end", "        shut = self._node_shut()\n",
     "        shut = None\n"),
    ("node: a failed open or RESET is ok",
     "            return {\"ok\": False, \"found\": f, \"detail\": \"%s; the open or the RESET failed",
     "            return {\"ok\": True, \"found\": f, \"detail\": \"%s; the open or the RESET failed"),
    ("node: the bus kept after a failed RESET", "        except Exception as e:                            # noqa: BLE001\n            self._node_shut()\n",
     "        except Exception as e:                            # noqa: BLE001\n            pass\n"),
    ("node: the libusb read-back not checked", "        ok = f[\"mode\"] == \"libusb\"",
     "        ok = True"),
    ("rig: m1-m3 on the ack rig", "            if not rig_set(\"noack\"):\n                return results\n            if not done(name, *run_unacked(",
     "            if not rig_set(\"ack\"):\n                return results\n            if not done(name, *run_unacked("),
    ("serial: rx not logged", "                self._note(\"rx\", b)\n", ""),
    ("serial: tx not logged", "        self._note(\"tx\", bytes(b))\n", ""),
    ("serial: the bytes after a newline dropped",
     "            line, self.pending = self.pending.split(b\"\\n\", 1)\n",
     "            line, self.pending = self.pending.split(b\"\\n\", 1)[0], b\"\"\n"),
    ("serial: a part line held back", "        line, self.pending = self.pending, b\"\"\n"
     "        return line\n", "        return b\"\"\n"),
    ("serial: whole reads, not what is waiting",
     "            b = self.ser.read(max(1, self.ser.in_waiting))",
     "            b = self.ser.read(1)"),
    ("serial: one stamp for every chunk", "        perf, wall = self.clock(), self.wall()",
     "        perf, wall = 0.0, 0.0"),
    ("serial: a line not flushed", "                                                     "
     "serial_text(b)))\n            self.f.flush()\n",
     "                                                     serial_text(b)))\n"),
    ("serial: the text column not escaped", "chr(c) if 0x21 <= c <= 0x7E and c != 0x5C else",
     "chr(c) if True else"),
    ("serial: the port not tapped", "    return SerialTap(ser, f)\n", "    return ser\n"),
    ("serial: the port left open when the log fails",
     "    except Exception:\n        ser.close()\n        raise\n",
     "    except Exception:\n        raise\n"),
    ("verdict: VOID passes", "        if out == VOID:\n", "        if False:\n"),
    ("verdict: a missing arm passes", "    if missing:\n", "    if False:\n"),
    ("run: the arms go on after a VOID", "        return out != VOID", "        return True"),
]


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--can-fail", action="store_true",
                    help="run the self-test under each of MUTANTS")
    ap.add_argument("--port", help="the X2's USB serial port")
    ap.add_argument("--elf-sha256", help="the s3probe ELF's sha256 the board must report")
    ap.add_argument("--arms", help="comma-separated arm names (default: all, in order)")
    ap.add_argument("--plan", default="full", help="unacked_judge's plan: full or smoke")
    ap.add_argument("--seed", type=int, default=20261127)
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    if a.self_test:
        return self_test()
    if a.can_fail:
        import script_can_fail
        return script_can_fail.run(__file__, MUTANTS)
    if not (a.out and a.port and a.elf_sha256):
        ap.error("--port, --elf-sha256 and --out are required")
    return run_bench(a)


if __name__ == "__main__":
    sys.exit(main())
