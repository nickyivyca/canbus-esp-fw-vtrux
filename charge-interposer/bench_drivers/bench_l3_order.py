"""Spec 2 on the bench: the charger port keeps the order of every frame
(mcp2515_port M7's load rule, user 2026-12-05), under the truck's own
traffic. The bench order check, b-witness/l3-order, and its pre-rule
record, b-prerule/l3-order-prerule (the charge-interposer reviewer's
design acceptance, 2026-12-07, M7 part (3)).

WHY THIS STIMULUS. hold12's stimulus (one identifier toward the charger,
DLC 3) never showed the old port's transposition: the firmware README's
"Uniform DLC: never reproduced; frame-length variation is required". The
truck's own traffic did: 5 of 22,316 frames out of load order in one
replay on 2026-10-05 (bench_l3_replay.py --witness, before M7). So this
check replays the pinned l3_stimulus.txt, the file test_l2_bridge
replays: 22,626 frames in 9.999 s, 22,316 of them on the vehicle segment
(73 identifiers, DLC 0-8, mean 2,263 fps) and 310 on the charger segment.

THE JUDGE IS THE BOARD'S OWN WITNESS (the witness image's completion-order
record, mcp2515_port M14), read from its dump after each replay. The
Innomaker's capture of the charger wire is only a record (its count). The
reason (the 2026-10-05 finding, accepted by the reviewer 2026-12-07): on
the first witness run the charger-side capture of the same replay showed
3,498 of 14,293 frames out of order and a displacement of 6,085 ms on a
10 s capture, while the board's witness recorded its completions in load
order. A six-second displacement is not CAN behaviour: the capture
reorders, so it cannot judge order.

ROLES (as in bench_hold12, the reviewer's D1 2026-11-13): the Kvaser
sends the vehicle rows from a process of its own, paced by can-tools'
pace on the rows' own times, reading its own echoes after each send (a
kvaser TX stall is VOID); the PCAN, in normal mode in a reader process of
its own, witnesses the vehicle wire on its device clock; the Innomaker
(canchg) sends the charger rows at their times, so the vehicle port goes
normal as on the truck (spec 2.3), and records what it receives; the
board's USB serial carries W (reset the witness window) and w (dump).

ONE REPLAY: the fresh-board gate (bench_hold12.fresh_gate: v2c=0, or one
USB reset and then v2c=0), W, the replay, 1 s, w. REPLAYS replays, each
with its own gate, W and w, because RECONCILE's v2c counts from boot.

JUDGED PER REPLAY (judge_replay(), pure; --self-test drives it):
  VOID  the premise is not met: the stimulus is not the pinned file; a
        kvaser TX stall or unechoed sends; the PCAN lost frames; under
        WIRE_MIN of the stimulus's vehicle rows on the vehicle wire, or
        their span more than SPAN_TOL from the stimulus's; W not before
        the replay's first frame, or the board not shown fresh (hold12's
        rule); BUSY-AT-LOAD "2 others" 0 or absent (no load was made while
        two other buffers were requested, so the order was never at
        risk); no dump; a late or failed send toward the charger
        (bench_hold12.late_premise: the dump's "OUTCOMES (whole run):
        late= failed= unexplained=" line with late or failed above 0, or no
        such line, or a stored witness entry L or F), since a completion
        aborted and then sent late is booked after newer ones and can show
        a cross-pass inversion that is not on the wire (the
        charge-interposer reviewer's Q1 item 3, 2026-12-08). The status
        block's "charger tx:" line after the replay is recorded only.
  FAIL  RECONCILE not BALANCED; ORDER's crossInversions not 0 or absent
        ("N of M completions out of load order across service passes");
        crossPerIdInversions not 0 or absent (the reviewer's Q1 item 2,
        2026-12-08). From 2026-12-07 to 2026-12-08 the judged figures were
        ORDER's inversions and perIdInversions, which count a pass's
        completions in buffer order, not wire order.
  Recorded: ORDER's in-pass inversions, maxDisplacement and
  perIdInversions, crossMaxDisplacement, BUSY-AT-LOAD's counts,
  loadsWithOlderPending, any HOLD line, the board's charger transmit
  counts, the vehicle wire's rate, the Kvaser's lag, and the Innomaker's
  capture (count only).
The check FAILs if any replay FAILs; VOID if any is VOID and none FAILs.

--record-only (b-prerule/l3-order-prerule, the pre-rule witness build,
product digest a270f284): the same replays and premise; the FAIL lines are
recorded, not judged, and the exit is 0 unless a replay is VOID. Its
inversion count is the hardware record that the order check can see a
transposition; a 0 there is not a FAIL (the reviewer, 2026-12-07).

    python3.13 -B bench_l3_order.py --self-test
    python3.13 -B bench_l3_order.py --can-fail
    python3.13 -B bench_l3_order.py run --port <tty> --out <file.txt>
        [--stimulus <l3_stimulus.txt>] [--replays 3] [--record-only]

Exit: 0 PASS (or recorded), 1 FAIL, 3 VOID, 2 refused.
Tester, 2026-12-07.
"""

import argparse
import datetime
import json
import multiprocessing as mp
import os
import re
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
import bench_hold12 as H           # noqa: E402  (regexes, the gate, the senders)
import kvaser_link                 # noqa: E402

REPLAYS = 3
WIRE_MIN = 0.99                    # of the stimulus's vehicle rows on the wire
SPAN_TOL = 0.05                    # their span against the stimulus's
LEAD_S = 1.0                       # W to the first row
TAIL_S = 1.0                       # the last row to w
DUMP_S = 3.0                       # for the dump's lines
STATUS_IDS = (0x7F4, 0x7F5, 0x7F6, 0x7F7)
BUSY_RE = re.compile(r"BUSY-AT-LOAD: 0 others=(\d+)\s+1 other=(\d+)\s+"
                     r"2 others=(\d+)\s+loadsWithOlderPending=(\d+)")
MAXDISP_RE = re.compile(r"ORDER \(whole run\): inversions=\d+ maxDisplacement=(\d+)")
STIMULUS_REL = "projects/vtrux/notes/artifacts/interposer-firmware/l3_stimulus.txt"


# --- the stimulus -------------------------------------------------------------

def parse_stimulus(text):
    """The L3 stimulus's body (fields: t_us segment id_hex ext dlc
    data_hex) -> rows (t_s, seg 'V'|'C', id, ext, dlc, data bytes)."""
    rows = []
    for ln in text.splitlines():
        if not ln.strip() or ln.startswith("#"):
            continue
        p = ln.split()
        dlc = int(p[4])
        data = bytes.fromhex(p[5]) if len(p) > 5 else b""
        rows.append((int(p[0]) / 1e6, p[1], int(p[2], 16), p[3] == "1",
                     dlc, data[:dlc]))
    return rows


def stimulus_facts(rows):
    """-> dict: the vehicle rows' count, identifiers (id, ext) and span."""
    v = [r for r in rows if r[1] == "V"]
    c = [r for r in rows if r[1] == "C"]
    return dict(n_v=len(v), n_c=len(c), ids_v=set((r[2], r[3]) for r in v),
                ids_c=set((r[2], r[3]) for r in c),
                span_v=(v[-1][0] - v[0][0]) if v else 0.0)


def pin_problems(path):
    """The stimulus against the repo's pin (capture_pins.check_one)."""
    import capture_pins
    return capture_pins.check_one(path)


# --- the dump -----------------------------------------------------------------

def parse_dump(lines):
    text = "\n".join(lines)
    m = H.RECONCILE_RE.search(text)
    lo = H.LOAD_ORDER_RE.search(text)
    o = H.ORDER_RE.search(text)
    md = MAXDISP_RE.search(text)
    b = BUSY_RE.search(text)
    h = H.HOLD_RE.search(text)
    cx = H.CROSS_RE.search(text)
    return dict(
        reconcile=(int(m.group(1)), int(m.group(2)), m.group(3)) if m else None,
        reconcile_text=m.group(0) if m else None,
        inv=int(lo.group(1)) if lo else None,
        perid=int(o.group(1)) if o else None,
        maxdisp=int(md.group(1)) if md else None,
        cross=int(cx.group(1)) if cx else None,
        cross_maxdisp=int(cx.group(2)) if cx else None,
        cross_perid=int(cx.group(3)) if cx else None,
        busy=tuple(int(b.group(k)) for k in (1, 2, 3)) if b else None,
        older=int(b.group(4)) if b else None,
        hold=h.group(0) if h else None)


# --- the judge ----------------------------------------------------------------

def judge_replay(r, facts):
    """One replay's record -> (verdict, lines). r: dict with
      gate      (proceeded, lines) of the fresh-board gate
      sent_void the Kvaser sender's VOID line, or None
      wit_void  the PCAN's VOID line, or None
      veh       PCAN rows (t_dev, t_host, id, ext, dlc, hex) in the replay
      serial    (t_host, line) of the whole run
      w_at      the host time of this replay's W mark, or None
      dump      the board's dump lines
      chg_n     frames the Innomaker received (recorded)
      lag_ms    the Kvaser's max lag (recorded)
    facts: stimulus_facts()."""
    rec, void, fail = [], [], []
    ok_gate, glines = r["gate"]
    rec.extend(glines)
    if not ok_gate:
        void.append("the fresh-board gate refused (above)")
    if r.get("sent_void"):
        void.append(r["sent_void"].replace("VOID: ", "", 1))
    if r.get("wit_void"):
        void.append(r["wit_void"].replace("VOID: ", "", 1))
    stim = [x for x in r["veh"] if (x[2], x[3]) in facts["ids_v"]]
    n = len(stim)
    span = (stim[-1][0] - stim[0][0]) if n > 1 else 0.0
    rec.append("vehicle wire: %d of the stimulus's %d vehicle rows (%.1f %%), "
               "span %.3f s against %.3f s, %.0f fps"
               % (n, facts["n_v"], 100.0 * n / max(facts["n_v"], 1), span,
                  facts["span_v"], n / span if span else 0.0))
    if n < WIRE_MIN * facts["n_v"]:
        void.append("%d of the stimulus's %d vehicle rows on the vehicle wire, "
                    "under %.0f %%" % (n, facts["n_v"], 100 * WIRE_MIN))
    elif abs(span - facts["span_v"]) > SPAN_TOL * facts["span_v"]:
        void.append("the vehicle rows' span on the wire %.3f s is not within "
                    "%.0f %% of the stimulus's %.3f s"
                    % (span, 100 * SPAN_TOL, facts["span_v"]))
    d = parse_dump(r["dump"])
    if d["reconcile"] is None and d["inv"] is None:
        void.append("no dump: neither a RECONCILE nor an ORDER line after w")
    # the board's record covers the replay on a fresh board (hold12's rule)
    if r.get("w_at") is None:
        void.append("no W mark: the board's witness window was never reset")
    elif stim and r["w_at"] >= stim[0][1]:
        void.append("the witness window was reset %.3f s AFTER the replay's "
                    "first frame" % (r["w_at"] - stim[0][1]))
    elif r.get("w_at") is not None:
        st = [int(m.group(1)) for h, s in r["serial"]
              for m in [H.V2C_RE.search(s)] if m and h < r["w_at"]]
        if st and st[-1] != 0:
            void.append("the board had forwarded v2c=%d before the witness "
                        "reset (not fresh)" % st[-1])
        elif d["reconcile"] and d["reconcile"][1] > n:
            void.append("RECONCILE v2c=%d (since boot) exceeds the %d stimulus "
                        "frames on the vehicle wire: not fresh"
                        % (d["reconcile"][1], n))
        elif not st and not d["reconcile"]:
            void.append("neither a status line before W nor a RECONCILE line: "
                        "the board is not shown fresh")
    if d["busy"] is None:
        void.append("no BUSY-AT-LOAD line: the premise (three frames in the "
                    "chip at once) is not shown")
    elif d["busy"][2] == 0:
        void.append("BUSY-AT-LOAD 2 others=0: no load was made while two other "
                    "buffers were requested, so the order was never at risk")
    rec.append("board dump: %s; %s of %s completions out of load order across "
               "service passes (crossMaxDisplacement %s), crossPerIdInversions "
               "%s; recorded, not judged: in-pass inversions %s (maxDisplacement "
               "%s), perIdInversions %s; BUSY-AT-LOAD %s, loadsWithOlderPending "
               "%s; %s"
               % (d["reconcile_text"] or "NO RECONCILE line",
                  "?" if d["cross"] is None else d["cross"],
                  d["reconcile"][0] if d["reconcile"] else "?",
                  d["cross_maxdisp"], d["cross_perid"], d["inv"], d["maxdisp"],
                  d["perid"],
                  "0/1/2 others=%d/%d/%d" % d["busy"] if d["busy"] else "absent",
                  d["older"], d["hold"] + " (recorded)" if d["hold"]
                  else "no HOLD line"))
    # the premise: no late or abandoned send toward the charger (the
    # charge-interposer reviewer's Q1 item 3, 2026-12-08)
    lv, lrec = H.late_premise(r["serial"], stim[-1][1] if stim else None, r["dump"])
    rec.append(lrec)
    if lv:
        void.append(lv)
    rec.append("recorded: the Innomaker received %s frames on the charger wire "
               "(a record only: a capture reorders, 2026-10-05); the Kvaser's "
               "max lag %s ms" % (r.get("chg_n"), r.get("lag_ms")))
    if d["reconcile"] is None or d["reconcile"][2] != "BALANCED":
        fail.append("RECONCILE not BALANCED (%s)" % (d["reconcile_text"] or "absent"))
    # the judged figures: the cross-pass ones (the reviewer's Q1 item 2,
    # 2026-12-08); the in-pass ones count a pass's completions in buffer
    # order, which is not wire order, and are recorded above
    if d["cross"] is None or d["cross"] != 0:
        fail.append("%s completions out of load order across service passes "
                    "(spec 2: the charger port keeps the order of every frame)"
                    % ("absent: no cross-pass figures on the ORDER line, so unknown"
                       if d["cross"] is None else d["cross"]))
    if d["cross_perid"] is None or d["cross_perid"] != 0:
        fail.append("crossPerIdInversions=%s" % ("absent" if d["cross_perid"] is None
                                                 else d["cross_perid"]))
    if void:
        return "VOID", (rec + ["VOID: " + x for x in void]
                        + ["(not judged: %s)" % x for x in fail])
    if fail:
        return "FAIL", rec + ["FAIL: " + x for x in fail]
    return "PASS", rec


def combine(verdicts, record_only=False):
    """Each replay's verdict -> the check's (verdict, exit code)."""
    if "VOID" in verdicts and "FAIL" not in verdicts:
        return "VOID", 3
    if "FAIL" in verdicts:
        if record_only:
            if "VOID" in verdicts:
                return "VOID", 3
            return "RECORDED", 0
        return "FAIL", 1
    if not verdicts:
        return "VOID", 3
    return ("RECORDED" if record_only else "PASS"), 0


def judge_run(replays, facts, record_only=False):
    """All replays -> (verdict, rc, lines)."""
    lines, vs = [], []
    for i, r in enumerate(replays):
        v, ls = judge_replay(r, facts)
        if record_only:
            ls = [("recorded (pre-rule build, not judged): " + x[6:])
                  if x.startswith("FAIL: ") else x for x in ls]
        lines.append("replay %d of %d: %s" % (i + 1, len(replays), v))
        lines.extend("  " + x for x in ls)
        vs.append(v)
    v, rc = combine(vs, record_only)
    return v, rc, lines


# --- the self-test ------------------------------------------------------------

def _facts():
    return dict(n_v=1000, n_c=10, ids_v={(0x308, False), (0x18E8FFC0, True)},
                ids_c={(0x18FFD4C0, True)}, span_v=9.99)


def _replay(n=1000, span=9.99, w_rel=-1.0, v2c_status=0, inv=0, perid=0,
            rec="BALANCED", busy2=40, dump=True, order_line=True,
            stall=None, wit=None, gate=True, comp=None, cross=0, cross_perid=0,
            cross_fields=True, status_after=1.5, chg_tx=None, outcomes="CCCC",
            late_failed=(0, 0)):
    t0 = 100.0
    veh = []
    for k in range(n):
        t = t0 + span * k / max(n - 1, 1)
        idx = (0x308, False) if k % 2 else (0x18E8FFC0, True)
        veh.append((t, t, idx[0], idx[1], 8, "00" * 8))
    veh.append((t0 + 0.5, t0 + 0.5, 0x7F4, False, 8, "00" * 8))
    serial = [(t0 - 3.0, "t=9s state=PASSTHROUGH | v2c=%d c2v=0 mod=0" % v2c_status)]
    w_at = None if w_rel is None else t0 + w_rel
    if w_at is not None:
        serial.append((w_at, "# W SENT (replay 1)"))
    # a status block mid-replay with no LOSS block, and one status_after s
    # after the last vehicle row (None: none), its charger tx line chg_tx
    serial.extend(H._status_block(t0 + 4.0, 15, None))
    if status_after is not None:
        serial.extend(H._status_block(t0 + span + status_after, 20, chg_tx))
    lines = []
    if dump:
        lines.append("RECONCILE: completions=%d forwarded(v2c)=%d %s"
                     % (n if comp is None else comp, n, rec))
        if order_line:
            lines.append("ORDER (whole run): inversions=%d maxDisplacement=%d "
                         "perIdInversions=%d idsTracked=73 idTableOverflow=0%s"
                         % (inv, min(inv, 4), perid,
                            (" crossInversions=%d crossMaxDisplacement=%d "
                             "crossPerIdInversions=%d" % (cross, min(cross, 3),
                                                          cross_perid))
                            if cross_fields else ""))
        lines.append("BUSY-AT-LOAD: 0 others=%d  1 other=50  2 others=%d  "
                     "loadsWithOlderPending=3" % (n - 50 - busy2, busy2))
        if late_failed is not None:
            lines.append("OUTCOMES (whole run): late=%d failed=%d unexplained=0"
                         % late_failed)
        lines.append("seq,buf,id,ext,pass,outcome")
        for k, o in enumerate(outcomes):
            lines.append("%d,%d,308,0,%d,%s" % (k, 2 - k % 3, 14536 + k, o))
    return dict(gate=(gate, ["fresh board: status v2c=0 before the run; no reset"]
                      if gate else ["VOID: no status line"]),
                sent_void=("VOID: kvaser TX stall: %s" % stall) if stall else None,
                wit_void=("VOID: the pcan witness lost frames: %s" % wit) if wit else None,
                veh=veh, serial=serial, w_at=w_at, dump=lines, chg_n=1200, lag_ms=0.4)


def self_test():
    fails = []

    def check(cond, what):
        print("  %s  %s" % ("ok  " if cond else "FAIL", what))
        if not cond:
            fails.append(what)

    def has(lines, text):
        return any(text in x for x in lines)
    f = _facts()
    v, ls = judge_replay(_replay(), f)
    check(v == "PASS" and has(ls, "0 of 1000 completions out of load order")
          and has(ls, "0/1/2 others=910/50/40"),
          "a clean replay, 0 of N out of load order, the premise shown -> PASS")
    # the charge-interposer reviewer's Q1 item 2 (2026-12-08): the
    # cross-pass figures judged, the in-pass ones recorded
    v, ls = judge_replay(_replay(cross=1), f)
    check(v == "FAIL" and has(ls, "FAIL: 1 completions out of load order across "
                                  "service passes"),
          "can-fail: crossInversions=1 -> FAIL")
    v, ls = judge_replay(_replay(cross_perid=1), f)
    check(v == "FAIL" and has(ls, "FAIL: crossPerIdInversions=1"),
          "can-fail: crossPerIdInversions=1 -> FAIL")
    v, ls = judge_replay(_replay(inv=4, perid=2), f)
    check(v == "PASS" and has(ls, "recorded, not judged: in-pass inversions 4 "
                                  "(maxDisplacement 4), perIdInversions 2"),
          "Q1: in-pass inversions=4 and perIdInversions=2 with the cross-pass "
          "figures 0 are recorded, not judged -> PASS")
    v, ls = judge_replay(_replay(cross_fields=False), f)
    check(v == "FAIL" and has(ls, "absent: no cross-pass figures")
          and has(ls, "FAIL: crossPerIdInversions=absent"),
          "can-fail: an ORDER line without the cross-pass figures (a board "
          "before mcp2515_port 2026.12.08) -> FAIL, not a silent pass")
    # the premise (the reviewer's Q1 item 3, 2026-12-08): no late or failed
    # send toward the charger, read from the dump's OUTCOMES line
    v, ls = judge_replay(_replay(), f)
    check(v == "PASS" and has(ls, "OUTCOMES (whole run): late=0 failed=0")
          and has(ls, "recorded only: the status block 1.5 s after the last "
                      "frame toward the charger: no LOSS block"),
          "OUTCOMES late=0 failed=0, no stored L or F -> PASS; the status block "
          "after the replay recorded")
    v, ls = judge_replay(_replay(late_failed=(3, 0)), f)
    check(v == "VOID" and has(ls, "VOID: the board sent 3 frame(s) late and 0 failed"),
          "can-fail: OUTCOMES late=3 -> VOID with the counts")
    v, ls = judge_replay(_replay(late_failed=(0, 1)), f)
    check(v == "VOID" and has(ls, "late and 1 failed (OUTCOMES)"),
          "can-fail: OUTCOMES failed=1 -> VOID with the counts")
    v, ls = judge_replay(_replay(late_failed=None), f)
    check(v == "VOID" and has(ls, "no OUTCOMES (whole run) line"),
          "can-fail: no OUTCOMES line in the dump -> VOID (not read)")
    v, ls = judge_replay(_replay(outcomes="CLCC"), f)
    check(v == "VOID" and has(ls, "1 stored witness entries late (L) and 0"),
          "can-fail: a stored witness entry L -> VOID")
    v, ls = judge_replay(_replay(outcomes="CCCF"), f)
    check(v == "VOID" and has(ls, "late (L) and 1 not sent (F)"),
          "can-fail: a stored witness entry F -> VOID")
    v, ls = judge_replay(_replay(chg_tx=(1, 3)), f)
    check(v == "PASS" and has(ls, "charger tx: abandoned=1 aged=0 queue-full=0 "
                                  "delivered-late=3"),
          "the status block's charger tx line is recorded only -> PASS")
    v, ls = judge_replay(_replay(late_failed=(1, 0), cross=2), f)
    check(v == "VOID" and has(ls, "(not judged: 2 completions out of load order "
                                  "across"),
          "a cross-pass FAIL with a late send is VOID, the FAIL kept as not judged")
    v, ls = judge_replay(_replay(rec="*** MISMATCH -- entries below are NOT a "
                                     "complete record ***", comp=990), f)
    check(v == "FAIL" and has(ls, "FAIL: RECONCILE not BALANCED"),
          "can-fail: a RECONCILE MISMATCH -> FAIL")
    v, ls = judge_replay(_replay(order_line=False), f)
    check(v == "FAIL" and has(ls, "absent: no cross-pass figures"),
          "can-fail: no ORDER line -> FAIL, not a silent pass")
    v, ls = judge_replay(_replay(busy2=0), f)
    check(v == "VOID" and has(ls, "BUSY-AT-LOAD 2 others=0"),
          "can-fail: BUSY-AT-LOAD 2 others=0 -> VOID (the order never at risk)")
    r = _replay()
    r["dump"] = [x for x in r["dump"] if not x.startswith("BUSY")]
    v, ls = judge_replay(r, f)
    check(v == "VOID" and has(ls, "no BUSY-AT-LOAD line"),
          "can-fail: no BUSY-AT-LOAD line -> VOID")
    v, ls = judge_replay(_replay(n=980), f)
    check(v == "VOID" and has(ls, "under 99 %"),
          "can-fail: 98 % of the vehicle rows on the wire -> VOID")
    v, ls = judge_replay(_replay(n=990), f)
    check(v == "PASS", "99 % of the vehicle rows on the wire -> PASS (the bound)")
    v, ls = judge_replay(_replay(span=10.6), f)
    check(v == "VOID" and has(ls, "span on the wire"),
          "can-fail: the rows' span 6 % long -> VOID")
    v, ls = judge_replay(_replay(w_rel=0.5), f)
    check(v == "VOID" and has(ls, "AFTER the replay's first frame"),
          "can-fail: W after the first frame -> VOID")
    v, ls = judge_replay(_replay(w_rel=None), f)
    check(v == "VOID" and has(ls, "no W mark"), "can-fail: no W mark -> VOID")
    v, ls = judge_replay(_replay(v2c_status=160), f)
    check(v == "VOID" and has(ls, "not fresh"),
          "can-fail: the board forwarded v2c=160 before W -> VOID")
    v, ls = judge_replay(_replay(stall="ENOBUFS"), f)
    check(v == "VOID" and has(ls, "kvaser TX stall"), "can-fail: a stall -> VOID")
    v, ls = judge_replay(_replay(wit="err -28"), f)
    check(v == "VOID" and has(ls, "lost frames"),
          "can-fail: the PCAN lost frames -> VOID")
    v, ls = judge_replay(_replay(gate=False), f)
    check(v == "VOID" and has(ls, "gate refused"), "can-fail: the gate refused -> VOID")
    v, ls = judge_replay(_replay(dump=False), f)
    check(v == "VOID" and has(ls, "no dump"), "can-fail: no dump -> VOID")
    v, ls = judge_replay(_replay(busy2=0, cross=3), f)
    check(v == "VOID" and has(ls, "(not judged: 3 completions"),
          "a FAIL on a failed premise is VOID, the FAIL kept as not judged")
    # the run: three replays
    ok, bad = _replay(), _replay(cross=2)
    v, rc, ls = judge_run([ok, bad, ok], f)
    check(v == "FAIL" and rc == 1 and has(ls, "replay 2 of 3: FAIL"),
          "can-fail: a FAIL in replay 2 of 3 -> the check FAILs (rc 1)")
    v, rc, ls = judge_run([ok, _replay(busy2=0), ok], f)
    check(v == "VOID" and rc == 3, "a VOID replay and no FAIL -> VOID (rc 3)")
    v, rc, ls = judge_run([ok, ok, ok], f)
    check(v == "PASS" and rc == 0, "three clean replays -> PASS (rc 0)")
    v, rc, ls = judge_run([], f)
    check(v == "VOID" and rc == 3, "no replay at all -> VOID")
    # --record-only, the pre-rule build
    v, rc, ls = judge_run([ok, bad, ok], f, record_only=True)
    check(v == "RECORDED" and rc == 0
          and has(ls, "recorded (pre-rule build, not judged): 2 completions")
          and not any(x.strip().startswith("FAIL") for x in ls),
          "--record-only: inversions recorded, not judged, rc 0")
    v, rc, ls = judge_run([ok, ok, ok], f, record_only=True)
    check(v == "RECORDED" and rc == 0,
          "--record-only: 0 inversions on the pre-rule build is not a FAIL")
    v, rc, ls = judge_run([ok, _replay(busy2=0, cross=1), ok], f, record_only=True)
    check(v == "VOID" and rc == 3, "--record-only: a replay's premise not met -> VOID")
    # the stimulus parser and the dump parser
    rows = parse_stimulus("# head\n400 V 18E8FFC0 1 8 0000FFFF0000EF00\n"
                          "1400 V 391 0 8 2D2D161600000000\n"
                          "2400 C 18FFD4C0 1 8 0102030405060708\n"
                          "9999400 V 308 0 5 20807D0000\n")
    fa = stimulus_facts(rows)
    check(len(rows) == 4 and rows[0] == (0.0004, "V", 0x18E8FFC0, True, 8,
                                         bytes.fromhex("0000FFFF0000EF00"))
          and fa["n_v"] == 3 and fa["n_c"] == 1
          and abs(fa["span_v"] - 9.999) < 1e-9 and (0x308, False) in fa["ids_v"],
          "the stimulus parser: rows, segments, counts and the vehicle span")
    d = parse_dump(["  RECONCILE: completions=22316 forwarded(v2c)=22316 BALANCED",
                    "  ORDER (whole run): inversions=5 maxDisplacement=4 "
                    "perIdInversions=1 idsTracked=73 idTableOverflow=0 "
                    "crossInversions=2 crossMaxDisplacement=3 crossPerIdInversions=0",
                    "  HOLD: deferrals(passes)=10",
                    "  BUSY-AT-LOAD: 0 others=21000  1 other=1171  2 others=145  "
                    "loadsWithOlderPending=12"])
    check(d["reconcile"] == (22316, 22316, "BALANCED") and d["inv"] == 5
          and d["perid"] == 1 and d["maxdisp"] == 4 and d["busy"] == (21000, 1171, 145)
          and d["older"] == 12 and d["hold"] == "HOLD: deferrals(passes)=10"
          and d["cross"] == 2 and d["cross_maxdisp"] == 3 and d["cross_perid"] == 0,
          "the dump parser, on the board's own wording (the ORDER line with "
          "the cross-pass figures, from mcp2515_port 2026.12.08)")
    # the stimulus file and its pin, when it is here
    path = default_stimulus()
    if path and os.path.isfile(path):
        probs = pin_problems(path)
        fa = stimulus_facts(parse_stimulus(open(path).read()))
        check(not probs and fa["n_v"] == 22316 and fa["n_c"] == 310
              and not (fa["ids_v"] & fa["ids_c"])
              and not any(i in STATUS_IDS for i, _e in fa["ids_v"]),
              "the pinned stimulus: pin %s, %d vehicle and %d charger rows, no "
              "identifier on both segments, no 0x7F4-0x7F7"
              % ("OK" if not probs else probs, fa["n_v"], fa["n_c"]))
    else:
        print("  --  the stimulus file is not here (REVERSE_IT_DIR): its pin "
              "check is not run")
    print("\nbench_l3_order self-test: %s" % ("all checks OK" if not fails else
                                              "%d FAILED" % len(fails)))
    return 1 if fails else 0


def default_stimulus():
    r = os.environ.get("REVERSE_IT_DIR")
    return os.path.join(r, STIMULUS_REL) if r else None


# --- the hardware -------------------------------------------------------------

def proc_vehicle(go, t0v, rows, out_path):
    """The Kvaser sends the vehicle rows at t0 + their times, when `go` is
    set (bench_hold12.proc_identifier_kvaser's form: echoes read after each
    send, a stall stops the sends and is written to the summary)."""
    import can
    import bench_offer
    bus = kvaser_link.open_bus(receive_own_messages=True, error_frames=False)
    watch = kvaser_link.EchoWatch(bus)
    stall = []
    msgs = [(t, can.Message(arbitration_id=i, is_extended_id=e,
                            data=bytearray(dat), dlc=dlc))
            for t, _s, i, e, dlc, dat in rows]

    def send(m):
        H.kvaser_send(watch, m, stall)
    rp = bench_offer.rp()
    go.wait()
    t0 = t0v.value
    res = rp.pace(msgs, send, t0=t0)
    t1 = time.perf_counter()
    if not stall:
        try:
            watch.finish()
        except kvaser_link.Stall as st:
            stall.append(st)
    st = stall[0] if stall else None
    json.dump(dict(sent=watch.echoed, send_calls=watch.calls,
                   unechoed=len(watch.pending), failed=res.failed,
                   first_error=res.first_error, t0=t0, t1=t1,
                   max_lag_ms=(res.max_lag_s or 0.0) * 1000.0,
                   stall=str(st) if st else None,
                   stall_epoch=kvaser_link.epoch_of(st.t) if st else None),
              open(out_path, "w"))
    bus.shutdown()


def proc_charger(go, ready, t0v, rows, rows_path, seconds):
    """The Innomaker sends the charger rows at t0 + their times and records
    what it receives on the same handle (a record only)."""
    import bench_charger_witness as bcw
    import bench_offer
    import can
    bus = bcw.open_gs_usb()
    got = []
    halt = threading.Event()

    def rx():
        while not halt.is_set():
            m = bus.recv(timeout=0.05)
            if m is not None:
                got.append((m.timestamp, time.perf_counter(), m.arbitration_id,
                            bool(m.is_extended_id), m.dlc, bytes(m.data).hex(),
                            bool(getattr(m, "is_rx", True))))
    th = threading.Thread(target=rx, daemon=True)
    th.start()
    msgs = [(t, can.Message(arbitration_id=i, is_extended_id=e,
                            data=bytearray(dat), dlc=dlc))
            for t, _s, i, e, dlc, dat in rows]

    def send(m):
        bus.send(m, timeout=0.05)
    rp = bench_offer.rp()
    ready.set()
    go.wait()
    res = rp.pace(msgs, send, t0=t0v.value, wait="yield")
    end = t0v.value + seconds
    while time.perf_counter() < end:
        time.sleep(0.05)
    halt.set()
    th.join(timeout=2.0)
    with open(rows_path, "w") as f:
        f.write("# t_dev\tt_host\tid\text\tdlc\thex\tis_rx; charger rows sent=%d "
                "failed=%d\n" % (res.sent, res.failed))
        for r in got:
            f.write("%.6f\t%.6f\t%X\t%d\t%d\t%s\t%d\n" % r)
    bus.shutdown()


def run_bench(a):
    import bench_usb_host as U
    import rx_proc
    base = os.path.splitext(a.out)[0]
    out = open(a.out, "w", encoding="utf-8")

    def log(s):
        print(s)
        out.write(s + "\n")
        out.flush()

    def finish(v, rc, lines=()):
        for s in lines:
            log(s)
        log("RESULT: spec 2 order on the charger port (%s): %s"
            % ("pre-rule build, recorded" if a.record_only else "witness build", v))
        out.close()
        return rc
    log("run at %s; the pinned L3 stimulus %s, %d replay(s)%s"
        % (datetime.datetime.now().isoformat(), a.stimulus, a.replays,
           "; --record-only (pre-rule build)" if a.record_only else ""))
    if not a.stimulus or not os.path.isfile(a.stimulus):
        return finish("VOID", 3, ["VOID: no stimulus file at %s" % a.stimulus])
    probs = pin_problems(a.stimulus)
    if probs:
        return finish("VOID", 3, ["VOID: the stimulus is not the pinned file: %s"
                                  % "; ".join(probs)])
    rows = parse_stimulus(open(a.stimulus).read())
    facts = stimulus_facts(rows)
    vrows = [r for r in rows if r[1] == "V"]
    crows = [r for r in rows if r[1] == "C"]
    t_first = rows[0][0]
    vrows = [(r[0] - t_first,) + r[1:] for r in vrows]
    crows = [(r[0] - t_first,) + r[1:] for r in crows]
    seconds = rows[-1][0] - t_first
    log("stimulus: %d vehicle rows (%d identifiers, span %.3f s), %d charger rows"
        % (facts["n_v"], len(facts["ids_v"]), facts["span_v"], facts["n_c"]))
    try:
        hp = U.HostPort(a.port, base + "_serial.txt")
    except Exception as e:                                 # noqa: BLE001
        return finish("VOID", 3, ["VOID: the X2's port %s did not open (%s: %s)"
                                  % (a.port, type(e).__name__, e)])
    t_ep0 = time.time()
    try:
        log(kvaser_link.set_link(True))
    except kvaser_link.LinkError as e:
        hp.close()
        return finish("VOID", 3, [kvaser_link.link_void(e, t_ep0, time.time())])
    pcr = rx_proc.ProcReader("bench_usb_host", "open_pcan", {"acks": True}, name="pcan")
    pcr.wait_ready()
    ctx = mp.get_context("spawn")
    port = {"hp": hp, "i": 0}

    def status_v2c(timeout):
        end = time.perf_counter() + timeout
        while True:
            st = port["hp"].stamped
            while port["i"] < len(st):
                m = H.V2C_RE.search(st[port["i"]][1])
                port["i"] += 1
                if m:
                    return int(m.group(1))
            if time.perf_counter() >= end:
                return None
            time.sleep(0.05)

    def reset():
        old = port["hp"]
        old.hard_reset()
        try:
            old.close()
        except Exception as exc:                           # noqa: BLE001
            log("  (the old port's close: %s)" % exc)
        end = time.perf_counter() + H.RESET_WAIT_S
        while time.perf_counter() < end:
            try:
                port["hp"], port["i"] = U.HostPort(a.port, base + "_serial.txt"), 0
                port["hp"].mark("PORT REOPENED after the reset")
                return
            except Exception:                              # noqa: BLE001
                time.sleep(0.1)
        log("  the port did not come back within %.0f s of the reset" % H.RESET_WAIT_S)
    replays = []
    for i in range(a.replays):
        log("--- replay %d of %d ---" % (i + 1, a.replays))
        ok_gate, glines = H.fresh_gate(status_v2c, reset, time.perf_counter)
        hp = port["hp"]
        rec = dict(gate=(ok_gate, glines), sent_void=None, wit_void=None, veh=[],
                   serial=[], w_at=None, dump=[], chg_n=None, lag_ms=None)
        if not ok_gate:
            replays.append(rec)
            continue
        go, ready = ctx.Event(), ctx.Event()
        t0v = ctx.Value("d", 0.0)
        sp = "%s_r%d" % (base, i + 1)
        pc = ctx.Process(target=proc_charger, args=(
            go, ready, t0v, crows, sp + "_charger_rows.txt", seconds + TAIL_S))
        pv = ctx.Process(target=proc_vehicle, args=(go, t0v, vrows, sp + "_sent.json"))
        pc.start()
        pv.start()
        if not ready.wait(30):
            for p in (pc, pv):
                p.terminate()
                p.join(10)
            rec["sent_void"] = ("VOID: the charger rows' process was not ready "
                                "within 30 s (its Innomaker, role canchg, did not "
                                "open; exit code %s)" % pc.exitcode)
            replays.append(rec)
            continue
        time.sleep(1.0)                  # the Kvaser process loads canbench too
        hp.ser.write(b"W")
        hp.ser.flush()
        rec["w_at"] = hp.mark("W SENT (replay %d)" % (i + 1))
        t_ep = time.time()
        t0v.value = time.perf_counter() + LEAD_S
        go.set()
        pv.join(seconds + LEAD_S + 60)
        pc.join(seconds + LEAD_S + TAIL_S + 60)
        time.sleep(TAIL_S)
        n0 = len(hp.stamped)
        hp.ser.write(b"w")
        hp.ser.flush()
        time.sleep(DUMP_S)
        rec["dump"] = [s for _h, s in hp.stamped[n0:]]
        t_end = time.perf_counter()
        try:
            sent = json.load(open(sp + "_sent.json"))
        except (OSError, ValueError) as exc:
            sent = {"stall": None, "unechoed": None}
            rec["sent_void"] = ("VOID: the Kvaser sender left no summary (%s)" % exc)
        log("vehicle sender (the Kvaser; sent = its own echoes): %s" % json.dumps(sent))
        sv = rec["sent_void"] or H.sender_void(sent, t_ep, time.time())
        if sv:
            rec["sent_void"] = sv
            log(kvaser_link.recover()[1])
        rec["lag_ms"] = sent.get("max_lag_ms")
        try:
            chg = H.read_rows(sp + "_charger_rows.txt", chg=True)
            rec["chg_n"] = sum(1 for r in chg if r[6])
        except OSError:
            rec["chg_n"] = None
        rec["t_span"] = (rec["w_at"], t_end)
        log("board dump (%d lines):" % len(rec["dump"]))
        for s in rec["dump"][:8]:
            log("    | %s" % s)
        # this replay's serial: a reset before the next one opens a new port
        rec["serial"] = list(hp.stamped)
        replays.append(rec)
    pres = pcr.finish()
    t_ep1 = time.time()
    wv = rx_proc.witness_void("pcan", pres, t_ep0, t_ep1)
    veh_all = [tuple(r[:6]) for r in pres["rows"] if not r[7]]
    with open(base + "_vehicle_rows.txt", "w") as f:
        f.write("# t_dev\tt_host\tid\text\tdlc\thex (PCAN, normal mode)\n")
        for r in veh_all:
            f.write("%.6f\t%.6f\t%X\t%d\t%d\t%s\n" % r)
    for rec in replays:
        rec["wit_void"] = wv
        sp = rec.get("t_span")
        if sp:
            rec["veh"] = [r for r in veh_all if sp[0] <= r[1] <= sp[1]]
    try:
        port["hp"].close()
    except Exception:                                      # noqa: BLE001
        pass
    v, rc, lines = judge_run(replays, facts, record_only=a.record_only)
    return finish(v, rc, lines)


# --can-fail (script_can_fail.py): each edit must make --self-test fail
MUTANTS = [
    # the charge-interposer reviewer's Q1 item 2, 2026-12-08
    ("Q1: load order across passes not judged",
     '    if d["cross"] is None or d["cross"] != 0:', '    if False:'),
    ("Q1: absent cross-pass figures pass",
     '    if d["cross"] is None or d["cross"] != 0:',
     '    if d["cross"] is not None and d["cross"] != 0:'),
    ("Q1: crossPerIdInversions not judged",
     '    if d["cross_perid"] is None or d["cross_perid"] != 0:', '    if False:'),
    ("Q1: absent crossPerIdInversions passes",
     '    if d["cross_perid"] is None or d["cross_perid"] != 0:',
     '    if d["cross_perid"] is not None and d["cross_perid"] != 0:'),
    ("Q1: crossPerIdInversions read from crossMaxDisplacement",
     '        cross_perid=int(cx.group(3)) if cx else None,',
     '        cross_perid=int(cx.group(2)) if cx else None,'),
    ("Q1: the in-pass inversions still judged",
     '    # the judged figures: the cross-pass ones',
     '    if d["inv"] is None or d["inv"] != 0:\n'
     '        fail.append("in-pass inversions")\n'
     '    # the judged figures: the cross-pass ones'),
    ("Q1: the in-pass perIdInversions still judged",
     '    # the judged figures: the cross-pass ones',
     '    if d["perid"] is None or d["perid"] != 0:\n'
     '        fail.append("in-pass perIdInversions")\n'
     '    # the judged figures: the cross-pass ones'),
    # the reviewer's Q1 item 3, 2026-12-08 (bench_hold12.late_premise has its
    # own mutants there)
    ("Q1 premise: its VOID not applied",
     '    if lv:\n        void.append(lv)', '    if False:\n        void.append(lv)'),
    ("Q1 premise: read from the serial, not the dump",
     '    lv, lrec = H.late_premise(r["serial"], stim[-1][1] if stim else None, r["dump"])',
     '    lv, lrec = H.late_premise(r["serial"], stim[-1][1] if stim else None, [])'),
    ("RECONCILE not judged",
     '    if d["reconcile"] is None or d["reconcile"][2] != "BALANCED":',
     '    if False:'),
    ("the premise BUSY-AT-LOAD 2 others not judged",
     '    elif d["busy"][2] == 0:', '    elif False:'),
    ("an absent BUSY-AT-LOAD line passes",
     '    if d["busy"] is None:\n        void.append(',
     '    if False:\n        void.append('),
    ("the wire count not judged",
     '    if n < WIRE_MIN * facts["n_v"]:', '    if False:'),
    ("the span not judged",
     '    elif abs(span - facts["span_v"]) > SPAN_TOL * facts["span_v"]:',
     '    elif False:'),
    ("W after the first frame passes",
     '    elif stim and r["w_at"] >= stim[0][1]:', '    elif False:'),
    ("no W passes",
     '    if r.get("w_at") is None:\n        void.append(',
     '    if False:\n        void.append('),
    ("a board not fresh passes",
     '        if st and st[-1] != 0:', '        if False:'),
    ("a stall passes", '    if r.get("sent_void"):', '    if False:'),
    ("the PCAN's lost frames pass", '    if r.get("wit_void"):', '    if False:'),
    ("the gate's refusal passes",
     '    if not ok_gate:\n        void.append(', '    if False:\n        void.append('),
    ("no dump passes",
     '    if d["reconcile"] is None and d["inv"] is None:', '    if False:'),
    ("a FAIL replay hidden by the others",
     '    if "FAIL" in verdicts:\n        if record_only:',
     '    if verdicts and all(x == "FAIL" for x in verdicts):\n        if record_only:'),
    ("a VOID replay hidden by the others",
     '    if "VOID" in verdicts and "FAIL" not in verdicts:',
     '    if verdicts and all(x == "VOID" for x in verdicts):'),
    ("--record-only judges the inversions",
     '            return "RECORDED", 0\n', '            return "FAIL", 1\n'),
    ("the board's own frames counted as stimulus rows",
     '    stim = [x for x in r["veh"] if (x[2], x[3]) in facts["ids_v"]]',
     '    stim = list(r["veh"])'),
]


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--can-fail", action="store_true",
                    help="run the self-test under each of MUTANTS")
    sub = ap.add_subparsers(dest="cmd")
    r = sub.add_parser("run")
    r.add_argument("--port", required=True)
    r.add_argument("--out", required=True)
    r.add_argument("--stimulus", default=default_stimulus())
    r.add_argument("--replays", type=int, default=REPLAYS)
    r.add_argument("--record-only", action="store_true")
    a = ap.parse_args()
    if a.self_test:
        return self_test()
    if a.can_fail:
        import script_can_fail
        return script_can_fail.run(__file__, MUTANTS)
    if a.cmd != "run":
        ap.error("run, --self-test or --can-fail")
    if a.replays < 1:
        ap.error("--replays must be 1 or more")
    return run_bench(a)


if __name__ == "__main__":
    sys.exit(main())
