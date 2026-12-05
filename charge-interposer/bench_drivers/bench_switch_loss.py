"""Spec 2 / 2.3 diagnostic: does the board lose frames when the vehicle port
switches between listen-only and normal? (reviewer, 2026-10-15, after
bench_hold12's stimulus check lost one identifier frame ~1 ms after the
first charger frame on 756d6714.)

Stimulus, all on the wire:
  - the identifier (bench_hold12.ID, DLC 3, 24-bit counter) offered steadily
    at 2,000 fps by the PCAN on the vehicle segment, throughout;
  - the filler (bench_hold12.FILLER, extended SA 0xC0, DLC 8, bursts of 8 at
    1,000 fps, a 32-bit counter in bytes 0-3) from the Innomaker on the
    charger segment:
      SWITCH phase: CYCLES times on for ON_S, off for OFF_S (> 2 s, so the
        port goes back to listen-only each time): each start switches the
        port to normal, each stop switches it back 2 s later;
      CONTROL phase: on throughout for the same length: no switch.
  - the Kvaser (normal mode) witnesses the vehicle wire, the Innomaker's
    echoes the filler on the charger wire, and the Innomaker receives the
    forwarded identifier.
  - since 2026-11-13 (the reviewer's A, D4, M6): the Kvaser is netdev
    kvaser on kvaser_usb, its link brought up and read back first (VOID
    with the kernel's lines if not), and read in a process of its own
    (rx_proc); a witness that may have missed frames (rx_proc.witness_void)
    makes the run VOID. The windows stay on host read time (WIN_S); every
    verdict records QUANT_LINE, the Kvaser's ~1.4 ms stamp quantisation,
    not judged and not diagnosed.

Reported per switch (analyse(), pure; --self-test):
  - vehicle -> charger: identifier frames on the vehicle wire within +/-5 ms
    of the switch, and how many of them never reached the charger side;
  - charger -> vehicle: whether each start's FIRST filler frame reached the
    vehicle wire (2.3: the port switches first, then forwards that frame);
  - the switch time the board printed.
  Loss counts per direction; frames lost away from any switch, and in the
  CONTROL phase, as the background.
Placement, per phase: 'W' at its start and 'w' at its end, so RECONCILE's
v2c and completions can be set against the frames on the vehicle wire in
the same window: v2c short = the board never received them; completions
short of v2c = lost in its transmit; both equal and the charger short = the
adapter missed them.

    py -3.14 bench_switch_loss.py --self-test
    py -3.14 bench_switch_loss.py --port COM3 --out <file.txt>

Tester, 2026-10-15. A diagnostic of 2.3's switch, not 12 entry 2's run.
"""

import argparse
import bisect
import datetime
import json
import multiprocessing as mp
import os
import re
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
# bench_drivers/ (the sibling drivers) first, then charge-interposer/
# (paths, protocol, run_scenario): both found from this file, never
# from the working folder (port step 0, 2026-10-26).
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
import kvaser_link                 # noqa: E402  (the Kvaser on kvaser_usb)

import bench_hold12 as H                                     # noqa: E402

CYCLES = 20
ON_S = 1.5
OFF_S = 2.8
REVERT_S = 2.0              # spec 2.3: listen-only 2 s after the last frame
WIN_S = 0.005
LEAD_S = 2.0
# the reviewer's D4 (2026-11-13): recorded on every run, not judged and not
# diagnosed. The kvaser_usb measurement the same day (run 3): the Kvaser's
# software stamps come two per 1 ms USB frame, 0.32-1.39 ms after the send
# call, so a frame is placed against a switch to about 1.4 ms.
# spec 12 "2.3" (user, 2026-12-03): a switch may lose 1 vehicle frame; how
# many switches used that allowance, recorded on every verdict
ALLOW_FIG = ("FIGURE switches that lost 1 identifier frame (spec 12 \"2.3\" "
             "allows 1 a switch): %d of %d listen-only -> normal, %d of %d "
             "normal -> listen-only")
QUANT_LINE = ("FIGURE (recorded, not judged): the Kvaser's stamps on kvaser_usb "
              "are software stamps quantised by its 1 ms USB frames, so a frame's "
              "place against a switch is known to about 1.4 ms, about 3 identifier "
              "frames at 2,000 fps; which side of a +/-5 ms window edge such a "
              "frame falls is not diagnosed")
MODE_RE = re.compile(r"^\[(\d+)\] \w+\s+vehicle port mode .* a=([01]) ")
SWITCH_US_RE = re.compile(r"vehicle port -> (normal|LISTEN-ONLY) \((\d+) us\)")


def fseq(data_hex):
    b = bytes.fromhex(data_hex)
    return (b[0] << 24) | (b[1] << 16) | (b[2] << 8) | b[3]


# --- analysis, pure ---------------------------------------------------------

def analyse(veh, chg, serial, starts, stops, phases, dumps, more_starts=()):
    """veh: Kvaser rows (t_dev, t_host, id, ext, dlc, hex); chg: Innomaker
    rows (+ is_rx); serial: (host, line); starts/stops: host times of each
    filler start / stop; phases: {name: (t0, t1)} host windows; dumps:
    {name: [lines]}. -> list of report lines and a summary dict."""
    out, summ = [], {}
    vid = [(r[1], H.seq_of(r[5])) for r in veh if r[2] == H.ID and r[3]]
    vid.sort()
    vt = [t for t, _s in vid]
    got = set(H.seq_of(r[5]) for r in chg if r[2] == H.ID and r[3] and r[6])
    # switch times: the normal switch at each start's first filler echo; the
    # listen-only switch from the board's own event line, placed on the host
    # clock by the offset its normal-switch lines give against those echoes
    echo = sorted((r[1], fseq(r[5])) for r in chg
                  if r[2] == H.FILLER and r[3] and not r[6])
    et = [t for t, _q in echo]
    ev = []
    for h, ln in serial:
        m = MODE_RE.match(ln)
        if m:
            ev.append((int(m.group(1)) / 1000.0, int(m.group(2)), h))
    first_echo = []
    for s0 in list(starts) + list(more_starts):
        k = bisect.bisect_left(et, s0)
        first_echo.append(echo[k] if k < len(echo) else (None, None))
    offs = []
    norm_ev = [e for e in ev if e[1] == 1]
    for (tfe, _q) in first_echo:
        if tfe is None:
            continue
        near = [e for e in norm_ev if 0 <= e[2] - tfe < 0.5]
        if near:
            offs.append(tfe - near[0][0])
    off = sorted(offs)[len(offs) // 2] if offs else None
    sw_us = [(m.group(1), int(m.group(2))) for _h, ln in serial
             for m in [SWITCH_US_RE.search(ln)] if m]
    normals = [t for t, _q in first_echo if t is not None]
    listens = ([b + off for b, a, _h in ev if a == 0 and off is not None]
               if off is not None else [])
    s0, s1 = phases["switch"]
    listens = [t for t in listens if s0 <= t <= s1 + REVERT_S + 1.0]

    def window_loss(t):
        i, j = bisect.bisect_left(vt, t - WIN_S), bisect.bisect_right(vt, t + WIN_S)
        seqs = [vid[k][1] for k in range(i, j)]
        return len(seqs), [q for q in seqs if q not in got]
    rows_n, rows_l = [], []
    for kind, ts in (("listen-only -> normal", normals),
                     ("normal -> listen-only", listens)):
        lost_total, frames_total = 0, 0
        per = []
        for i, t in enumerate(ts):
            n, lost = window_loss(t)
            frames_total += n
            lost_total += len(lost)
            per.append(len(lost))
            (rows_n if kind.endswith("normal") else rows_l).append(
                "  %-22s #%2d host %.4f: %d identifier frame(s) within +/-5 ms, "
                "%d never received%s" % (kind, i + 1, t, n, len(lost),
                                         (" (seq %s)" % lost[:4]) if lost else ""))
        summ[kind] = (len(ts), frames_total, lost_total)
        summ["per_switch " + kind] = per
    out.append("switches: %d listen-only -> normal (at each start's first "
               "filler echo), %d normal -> listen-only (the board's event "
               "line, host offset %s s from %d start pairs); switch times "
               "printed: %s"
               % (len(normals), len(listens),
                  "%.4f" % off if off is not None else "unknown", len(offs),
                  ", ".join("%s %d us" % x for x in sw_us[:6]) +
                  (" ..." if len(sw_us) > 6 else "")))
    out += rows_n + rows_l
    for kind in ("listen-only -> normal", "normal -> listen-only"):
        n_sw, n_fr, n_lo = summ.get(kind, (0, 0, 0))
        out.append("LOSS at %s switches: %d frame(s) lost of %d within +/-5 ms "
                   "of %d switch(es)" % (kind, n_lo, n_fr, n_sw))
    # charger -> vehicle: each start's first filler frame on the vehicle wire
    bridged = set(fseq(r[5]) for r in veh if r[2] == H.FILLER and r[3])
    fwd_first = sum(1 for _t, q in first_echo if q is not None and q in bridged)
    out.append("charger -> vehicle: the first filler frame of %d of %d starts "
               "reached the vehicle wire" % (fwd_first, len(first_echo)))
    summ["first_forwarded"] = (fwd_first, len(first_echo))
    summ["first_missing_t"] = [t for t, q in first_echo
                               if q is not None and q not in bridged]
    # background: losses away from every switch window, per phase
    sw = sorted(normals + listens)
    for name, (a, b) in sorted(phases.items()):
        lost = [(t, q) for t, q in vid if a <= t <= b and q not in got]
        away = [(t, q) for t, q in lost
                if not any(abs(t - x) <= WIN_S for x in sw)]
        nv = sum(1 for t, _q in vid if a <= t <= b)
        fe = [q for t, q in echo if a <= t <= b]
        fl = [q for q in fe if q not in bridged]
        out.append("phase %s (%.1f s): identifier %d on the vehicle wire, %d "
                   "never received (%d away from any switch); filler %d echoed, "
                   "%d never bridged onto the vehicle wire"
                   % (name, b - a, nv, len(lost), len(away), len(fe), len(fl)))
        summ["phase_" + name] = (nv, len(lost), len(away), len(fe), len(fl))
        m = H.RECONCILE_RE.search("\n".join(dumps.get(name, [])))
        if m:
            out.append("  placement (%s): board v2c %s, completions %s, %s; "
                       "vehicle wire %d, charger side %d"
                       % (name, m.group(2), m.group(1), m.group(3), nv,
                          nv - len(lost)))
        else:
            out.append("  placement (%s): NO RECONCILE line in the dump" % name)
    return out, summ


KINDS = ("listen-only -> normal", "normal -> listen-only")


def judge(summ, phases):
    """Spec 2.3, "A switch loses no frame" (reviewer, 2026-10-22), with spec
    12 "2.3"'s allowance (user, 2026-12-03): a switch of the vehicle port, in
    either direction, may lose 1 vehicle frame. -> (rc, lines): 0 PASS, 1
    FAIL, 3 VOID.
      VOID, decided first, when there is nothing to judge: a switch direction
        never placed or with no identifier frame in its windows, the
        identifier absent in either phase, no filler start, or the no-switch
        control losing any IDENTIFIER frame (the control shows the method
        invents no loss; the filler is not part of it).
      FAIL on more than 1 identifier frame lost within +/-5 ms of any one
        switch (the charger-side loss count per switch window; since
        2026-12-05, the reviewer's item 2: until then any loss at a switch
        failed), on any identifier frame lost in the switch phase away from
        every switch window, or on a start whose first filler frame never
        reached the vehicle wire (charger -> vehicle: not in the allowance).
      Recorded, not judged: which side lost each frame. Spec 12 names a
        frame the board never receives; the board's RECONCILE counts since
        boot (MISMATCH on every run), so the placement lines cannot show it.
      Figures, not judged here: filler never bridged in the control, and in
        the switch phase apart from the starts' first frames."""
    figs = []
    ps = summ.get("phase_switch", (0, 0, 0, 0, 0))
    pc = summ.get("phase_control", (0, 0, 0, 0, 0))
    inside = sum(summ.get(k, (0, 0, 0))[2] for k in KINDS)
    s0, s1 = phases["switch"]
    miss_sw = sum(1 for t in summ.get("first_missing_t", ()) if s0 <= t <= s1)
    figs.append("FIGURE identifier lost: %d within +/-5 ms of a switch (every "
                "switch, the control's start included), %d in the switch phase "
                "away from any switch" % (inside, ps[2]))
    figs.append("FIGURE filler never bridged (not judged by this case): "
                "control %d of %d; switch phase %d of %d apart from the "
                "starts' first frames" % (pc[4], pc[3], ps[4] - miss_sw, ps[3]))
    figs.append(ALLOW_FIG % tuple(
        x for k in KINDS for x in (
            sum(1 for n in summ.get("per_switch " + k, ()) if n == 1),
            len(summ.get("per_switch " + k, ())))))
    figs.append(QUANT_LINE)
    void = []
    for kind in KINDS:
        n_sw, n_fr, _n_lo = summ.get(kind, (0, 0, 0))
        if n_sw == 0 or n_fr == 0:
            void.append("VOID: %d %s switch(es) placed, %d identifier frame(s) "
                        "within +/-5 ms of them" % (n_sw, kind, n_fr))
    for ph in ("switch", "control"):
        if summ.get("phase_" + ph, (0,))[0] == 0:
            void.append("VOID: no identifier on the vehicle wire in the %s "
                        "phase" % ph)
    lost_ctl = summ.get("phase_control", (0, 0))[1]
    if lost_ctl:
        void.append("VOID: the no-switch control lost %d identifier frame(s)"
                    % lost_ctl)
    fwd, starts = summ.get("first_forwarded", (0, 0))
    if starts == 0:
        void.append("VOID: no filler start to switch the port")
    if void:
        return 3, figs + void
    fails = []
    for kind in KINDS:
        n_sw, n_fr, n_lo = summ[kind]
        over = [n for n in summ.get("per_switch " + kind, ()) if n > 1]
        if over:
            fails.append("FAIL: %d of %d %s switch(es) lost more than 1 "
                         "identifier frame each (%s; spec 12 \"2.3\": a switch "
                         "may lose 1 vehicle frame)"
                         % (len(over), n_sw, kind, ", ".join(map(str, over))))
    # away from every switch window, counted by analyse() per phase (the
    # in-window counts also cover the control start's switch, which lies
    # outside both phase windows, so a difference of the two would not do)
    if ps[2]:
        fails.append("FAIL: %d identifier frame(s) lost in the switch phase "
                     "away from every switch window (spec 2: no loss)" % ps[2])
    if fwd < starts:
        fails.append("FAIL: the first filler frame of %d of %d start(s) never "
                     "reached the vehicle wire (spec 2.3: a switch loses no "
                     "frame)" % (starts - fwd, starts))
    if fails:
        return 1, figs + fails
    inside_sw = sum(summ[k][2] for k in KINDS)
    return 0, figs + ["PASS: at most 1 identifier frame lost per switch (%d + %d "
                      "switches, %d lost in all; spec 12 \"2.3\"), none away "
                      "from the switches; every start's first filler frame "
                      "reached the vehicle wire%s"
                      % (summ[KINDS[0]][0], summ[KINDS[1]][0], inside_sw,
                         "" if inside_sw else "; no frame lost: spec 2.3's "
                         "\"a switch loses no frame\" held on this run")]


def _synth(lost_at_normal=(), lost_at_listen=(), lost_bg=(), first_not=(),
           two_at_normal=(), two_at_listen=()):
    """Synthetic: the identifier every 0.5 ms; CYCLES filler starts; losses
    planted near given switches (lost_at_*: 1 frame; two_at_*: the 2 frames
    in the 1 ms after the switch); returns analyse() inputs."""
    veh, chg, serial = [], [], []
    t0 = 100.0
    starts, stops = [], []
    t = t0 + LEAD_S
    q = 0
    board0 = 50.0          # board seconds at host t0
    for c in range(CYCLES):
        starts.append(t)
        tt = t
        nb = 0
        while tt < t + ON_S:
            for j in range(8):
                ts = tt + j * 0.0003
                chg.append((ts, ts, H.FILLER, True, 8, "%08x" % q + "00" * 4,
                            False))
                if not (nb == 0 and j == 0 and c in first_not):
                    veh.append((ts + 0.0002, ts + 0.0002, H.FILLER, True, 8,
                                "%08x" % q + "00" * 4))
                q += 1
            tt += 0.008
            nb += 1
        stops.append(t + ON_S)
        serial.append((t + 0.05, "[%d] PASSTHROUGH  vehicle port mode (a=1 "
                       "normal, a=0 listen-only) a=1 b=1 c=0"
                       % ((t - t0 + board0) * 1000)))
        serial.append((t + 0.05, "vehicle port -> normal (290 us)"))
        tl = t + ON_S + REVERT_S
        serial.append((tl + 0.05, "[%d] PASSTHROUGH  vehicle port mode (a=1 "
                       "normal, a=0 listen-only) a=0 b=2000 c=0"
                       % ((tl - t0 + board0) * 1000)))
        t += ON_S + OFF_S
    s1 = t
    c0 = t + 1.0
    c1 = c0 + CYCLES * (ON_S + OFF_S)
    tt = c0
    while tt < c1:
        for j in range(8):
            ts = tt + j * 0.0003
            chg.append((ts, ts, H.FILLER, True, 8, "%08x" % q + "00" * 4, False))
            veh.append((ts + 0.0002, ts + 0.0002, H.FILLER, True, 8,
                        "%08x" % q + "00" * 4))
            q += 1
        tt += 0.008
    lost = set()
    ts = t0
    k = 0
    while ts < c1 + 0.5:
        h = "%02x%02x%02x" % ((k >> 16) & 255, (k >> 8) & 255, k & 255)
        veh.append((ts, ts, H.ID, True, 3, h))
        drop = False
        for i in lost_at_normal:
            if abs(ts - starts[i]) < 0.00025:
                drop = True
        for i in lost_at_listen:
            if abs(ts - (stops[i] + REVERT_S)) < 0.00025:
                drop = True
        for b in lost_bg:
            if abs(ts - b) < 0.00025:
                drop = True
        for i in two_at_normal:
            if 0 <= ts - starts[i] < 0.001:
                drop = True
        for i in two_at_listen:
            if 0 <= ts - (stops[i] + REVERT_S) < 0.001:
                drop = True
        if not drop:
            chg.append((ts + 0.001, ts + 0.001, H.ID, True, 3, h, True))
        ts += 0.0005
        k += 1
    phases = {"switch": (t0 + LEAD_S - 0.5, s1), "control": (c0, c1)}
    dumps = {"switch": ["RECONCILE: completions=1 forwarded(v2c)=1 BALANCED"],
             "control": ["RECONCILE: completions=1 forwarded(v2c)=1 BALANCED"]}
    return veh, chg, serial, starts, stops, phases, dumps


def premise_line(why):
    """A premise of the run not met (the X2's port, or the filler's process
    with its Innomaker, not ready) as a VOID line, exit 3 (2026-11-23, the
    reviewer's sweep ruling: a premise failure prints a VOID line rather
    than a bare non-zero exit; before, a traceback)."""
    return "VOID: %s: the switch-loss run not run" % why


def sender_void(sent):
    """The PCAN sender's summary (bench_hold12.proc_identifier) -> the VOID
    line of its drain when that died or read a row reporting frames lost
    ("reader"; the reviewer's PCAN item 2, 2026-11-20), else None."""
    return sent.get("reader") or None


def self_test():
    fails = []

    def check(cond, what):
        print("  %s  %s" % ("ok  " if cond else "FAIL", what))
        if not cond:
            fails.append(what)
    out, s = analyse(*_synth())
    check(s["listen-only -> normal"][2] == 0 and s["normal -> listen-only"][2] == 0
          and s["listen-only -> normal"][0] == CYCLES
          and s["normal -> listen-only"][0] == CYCLES
          and s["first_forwarded"] == (CYCLES, CYCLES),
          "clean: %d switches each way, no loss, every first filler frame "
          "forwarded" % CYCLES)
    out, s = analyse(*_synth(lost_at_normal=(3, 7)))
    check(s["listen-only -> normal"][2] == 2 and s["normal -> listen-only"][2] == 0,
          "can-fail: two frames lost at listen-only -> normal switches are "
          "counted there -> %s" % (s["listen-only -> normal"],))
    out, s = analyse(*_synth(lost_at_listen=(5,)))
    check(s["normal -> listen-only"][2] == 1 and s["listen-only -> normal"][2] == 0,
          "can-fail: a frame lost at a normal -> listen-only switch is counted "
          "there -> %s" % (s["normal -> listen-only"],))
    veh, chg, serial, starts, stops, phases, dumps = _synth()
    bg = phases["control"][0] + 10.0
    out, s = analyse(*_synth(lost_bg=(bg,)))
    check(s["phase_control"][1] == 1 and s["phase_control"][2] == 1
          and s["listen-only -> normal"][2] == 0,
          "can-fail: a frame lost in the control phase is background, not a "
          "switch loss -> %s" % (s["phase_control"],))
    out, s = analyse(*_synth(first_not=(4,)))
    check(s["first_forwarded"] == (CYCLES - 1, CYCLES),
          "can-fail: a start whose first filler frame never reached the "
          "vehicle wire is counted -> %s" % (s["first_forwarded"],))

    # judge() -- spec 2.3 "A switch loses no frame" (reviewer, 2026-10-22)
    def verdict(*a, **k):
        args = _synth(**k) if not a else a
        _o, sm = analyse(*args)
        return judge(sm, args[5])[0], sm, args
    rc, sm, args = verdict()
    check(rc == 0, "judge: clean -> PASS (rc %d)" % rc)
    rc, ln = judge(sm, args[5])
    check(any("spec 2.3's \"a switch loses no frame\" held" in x for x in ln),
          "judge: clean -> the PASS line says 2.3's no-loss rule held")
    # spec 12 "2.3" (user, 2026-12-03; the reviewer's item 2, 2026-12-05):
    # 1 frame a switch is allowed, 2 at one switch is not
    _o, s1 = analyse(*_synth(two_at_normal=(3,)))
    check(s1["per_switch listen-only -> normal"][3] == 2
          and s1["listen-only -> normal"][2] == 2,
          "two_at_normal: 2 frames lost at one switch, counted at that switch "
          "-> %s" % (s1["per_switch listen-only -> normal"][:5],))
    for kw, what, n1 in ((dict(lost_at_normal=(3, 7)), "one lost at each of two "
                          "listen-only -> normal switches", (2, 0)),
                         (dict(lost_at_listen=(5,)), "one lost at a normal -> "
                          "listen-only switch", (0, 1)),
                         (dict(lost_at_normal=tuple(range(CYCLES)),
                               lost_at_listen=tuple(range(CYCLES))),
                          "one lost at every switch, both directions",
                          (CYCLES, CYCLES))):
        rc, sm1, a1 = verdict(**kw)
        rc, ln = judge(sm1, a1[5])
        fig = ALLOW_FIG % (n1[0], CYCLES, n1[1], CYCLES)
        check(rc == 0 and fig in ln
              and not any("no-loss rule" in x or "held on this run" in x
                          for x in ln),
              "judge: %s -> PASS, allowance figure %s (rc %d)"
              % (what, n1, rc))
    rc, sm2, a2 = verdict(two_at_normal=(3,), lost_at_normal=(5,))
    rc, ln = judge(sm2, a2[5])
    check(rc == 1 and ALLOW_FIG % (1, CYCLES, 0, CYCLES) in ln,
          "judge: 2 lost at one switch and 1 at another -> FAIL, and the "
          "allowance figure counts only the switch that lost 1 (rc %d)" % rc)
    for kw, what in ((dict(two_at_normal=(3,)), "two lost at one listen-only "
                      "-> normal switch"),
                     (dict(two_at_listen=(5,)), "two lost at one normal -> "
                      "listen-only switch"),
                     (dict(two_at_normal=(3,), lost_at_listen=(5,)), "two at one "
                      "switch beside one at another"),
                     (dict(first_not=(4,)), "a start's first filler frame not "
                      "forwarded"),
                     (dict(lost_bg=(args[3][2] + 0.7,)), "one lost in the switch "
                      "phase, away from every switch")):
        rc = verdict(**kw)[0]
        check(rc == 1, "judge can-fail: %s -> FAIL (rc %d)" % (what, rc))
    rc = verdict(lost_bg=(bg,))[0]
    check(rc == 3, "judge: the control loses an identifier frame -> VOID "
          "(rc %d)" % rc)
    rc = verdict(lost_bg=(bg,), two_at_normal=(3,))[0]
    check(rc == 3, "judge: a control loss VOIDs a switch loss too (rc %d)" % rc)
    a2 = list(_synth())
    a2[2] = [x for x in a2[2] if "a=0" not in x[1]]
    rc = verdict(*a2)[0]
    check(rc == 3, "judge: no normal -> listen-only switch placed -> VOID "
          "(rc %d)" % rc)
    for key, val, what in (
            ("phase_control", (0, 0, 0, sm["phase_control"][3], 0),
             "no identifier in the control phase"),
            ("first_forwarded", (0, 0), "no filler start")):
        s2 = dict(sm)
        s2[key] = val
        rc = judge(s2, args[5])[0]
        check(rc == 3, "judge: %s -> VOID (rc %d)" % (what, rc))
    s2 = dict(sm)
    pc = sm["phase_control"]
    s2["phase_control"] = pc[:4] + (29,)
    rc, ln = judge(s2, args[5])
    check(rc == 0 and any("control 29 of" in x for x in ln),
          "judge: filler lost in the control is a figure, not a verdict "
          "(rc %d)" % rc)
    # 2026-11-13, the reviewer's D4 and M6
    rc, ln = judge(sm, args[5])
    check(QUANT_LINE in ln and QUANT_LINE.startswith("FIGURE (recorded, not judged)")
          and "1.4 ms" in QUANT_LINE and "3 identifier frames" in QUANT_LINE,
          "judge: the Kvaser stamp quantisation line on every verdict, recorded only")
    _rc, s_void, a_void = verdict(lost_bg=(bg,), two_at_normal=(3,))
    rcv, lnv = judge(s_void, a_void[5])
    check(rcv == 3 and QUANT_LINE in lnv, "...on a VOID verdict too")
    rows = veh_rows({"rows": [(1.0, 2.0, H.ID, True, 3, "000001", True, False),
                              (1.1, 2.1, 0x001, False, 8, "00" * 8, True, True)]})
    check(rows == [(1.0, 2.0, H.ID, True, 3, "000001")],
          "veh_rows: a reader process's rows as analyse() reads them, error frames out")
    # the PCAN item 2: the sender's drain VOID line reaches the verdict
    import inspect
    check(sender_void({"sent": 5, "reader": "VOID: x"}) == "VOID: x"
          and sender_void({"sent": 5, "reader": None}) is None
          and sender_void({"sent": 5}) is None,
          "sender_void: the PCAN sender's drain VOID line, or None")
    src = inspect.getsource(run_bench)
    check("    sv = sender_void(sent)\n    if sv:\n        rc, verdict = 3, verdict + [sv]\n"
          in src,
          "the run: a sender drain VOID line makes the run VOID (rc 3)")
    # 2026-11-23, the reviewer's pace ruling: each on window ended by time
    # (bench_offer over can-tools' pace), so a cycle's stop stays at its
    # start + on_s when the sends run late
    for cost, what in ((0.0, "on time"), (0.002, "late, 2 ms a send")):
        sent, seqs = [0], []

        def send():
            t = time.perf_counter() + cost
            while time.perf_counter() < t:
                pass
            sent[0] += 1
        starts, stops, c0, c1 = filler_cycles(send, seqs.append, 2, 0.1, 0.05, 0.1)
        spans = [b - a for a, b in zip(starts, stops)] + [c1 - c0]
        check(len(starts) == len(stops) == 2 and all(0.1 <= x < 0.13 for x in spans)
              and all(starts[i + 1] - stops[i] >= 0.05 for i in range(1))
              and stops[-1] + 0.05 <= c0,
              "filler_cycles, %s: each on window and the control end at their "
              "time (%s s), the off gaps kept" % (what, ["%.3f" % x for x in spans]))
        check(sent[0] % H.FILLER_BURST == 0 and len(seqs) == sent[0]
              and seqs.count(0) == 3 and (cost or sent[0] == 3 * 104),
              "... in whole bursts of %d, seq_writer called before each send (%d "
              "frames)" % (H.FILLER_BURST, sent[0]))
    fs = inspect.getsource(proc_filler_sched)
    check("bus = bcw.open_gs_usb()" in fs
          and "filler_cycles(send, seq_writer, cycles, on_s, off_s," in fs
          and 0 < fs.find("    bench_offer.rp()") < fs.find("    ready.set()"),
          "proc_filler_sched: the Innomaker by bench_charger_witness's opener, "
          "canbench loaded before ready, the schedule filler_cycles'")
    # 2026-11-23, the reviewer's sweep ruling on premise failures
    pl = premise_line("the X2's port COM9 did not open (OSError: no port)")
    check(pl.startswith("VOID: the X2's port COM9"), "premise_line: a VOID line -> %s" % pl)
    i_hp = src.find("        hp = U.HostPort(a.port, base + \"_serial.txt\")\n"
                    "    except Exception as e:")
    i_fr = src.find("    if not fready.wait(30):")
    check(i_hp > 0 and i_fr > 0 and src.count("log(premise_line(") == 2
          and src.find("log(premise_line(", i_fr) > i_fr
          and src.find("return 3", i_fr) < src.find("time.sleep(1.0)", i_fr),
          "run_bench: the X2's port not opening, and the filler's process not ready "
          "(its Innomaker), each a VOID line, exit 3, not run")
    print("\nbench_switch_loss self-test: %s"
          % ("all checks OK" if not fails else "%d FAILED" % len(fails)))
    return 1 if fails else 0


# --- the bench ------------------------------------------------------------------

def filler_cycles(send, seq_writer, cycles, on_s, off_s, control_s):
    """The filler's schedule: `cycles` times on for on_s (bursts of 8 at
    1,000 fps), off for off_s, then on for control_s -> (starts, stops, c0,
    c1), host perf times, which analyse() takes as each switch's start and
    stop. Each on window is bench_offer's (can-tools' pace, since
    2026-11-23: the reviewer's pace ruling), ended by time, so a cycle's
    stop is at its start + on_s however late the sends run, as with
    bench_pacer, never after every frame of its schedule. canbench is
    loaded first: its first load in a process takes about 0.2 s, which
    between a start and its offer would move the first switch's frames 0.2 s
    after the start recorded for them."""
    import bench_offer
    bench_offer.rp()
    starts, stops = [], []
    for _c in range(cycles):
        starts.append(time.perf_counter())
        bench_offer.offer(send, H.FILLER_RATE, on_s, burst=H.FILLER_BURST,
                          seq_writer=seq_writer)
        stops.append(time.perf_counter())
        time.sleep(off_s)
    c0 = time.perf_counter()
    bench_offer.offer(send, H.FILLER_RATE, control_s, burst=H.FILLER_BURST,
                      seq_writer=seq_writer)
    c1 = time.perf_counter()
    return starts, stops, c0, c1


def proc_filler_sched(fgo, ready, rows_path, cycles, on_s, off_s, control_s,
                      fstop=None):
    """The Innomaker (bench_charger_witness's open_gs_usb, role canchg;
    bench_rate_feasibility's, the same opener, until 2026-11-23) sends the
    filler on filler_cycles' schedule and logs what it receives."""
    import bench_charger_witness as bcw
    import bench_offer
    import can
    prio = H.above_normal()
    bus = bcw.open_gs_usb()
    rows, lock, halt = [], threading.Lock(), threading.Event()

    def rx():
        while not halt.is_set():
            m = bus.recv(timeout=0.05)
            if m is None:
                continue
            h = time.perf_counter()
            with lock:
                rows.append((m.timestamp, h, m.arbitration_id,
                             bool(m.is_extended_id), m.dlc, bytes(m.data).hex(),
                             bool(getattr(m, "is_rx", True))))
    th = threading.Thread(target=rx, daemon=True)
    th.start()
    msg = can.Message(arbitration_id=H.FILLER, is_extended_id=True,
                      data=bytearray(8))
    cnt = [0]

    def seq_writer(_k):
        q = cnt[0]
        msg.data = bytearray(((q >> 24) & 255, (q >> 16) & 255,
                              (q >> 8) & 255, q & 255, 0, 0, 0, 0))

    def send():
        bus.send(msg, timeout=0.05)
        cnt[0] += 1
    bench_offer.rp()                 # canbench loaded before ready: starts at fgo
    ready.set()
    fgo.wait()
    starts, stops, c0, c1 = filler_cycles(send, seq_writer, cycles, on_s, off_s,
                                          control_s)
    # keep receiving the forwarded identifier until it has ended (the first
    # bench run stopped here and lost the charger side of its last ~1.4 s)
    if fstop is not None:
        fstop.wait(120)
    time.sleep(0.5)
    halt.set()
    th.join(timeout=2.0)
    with open(rows_path, "w") as f:
        f.write("# t_dev\tt_host\tid\text\tdlc\thex\tis_rx; priority=%s; "
                "SCHEDULE %s\n" % (prio, json.dumps(dict(
                    starts=starts, stops=stops, control=[c0, c1]))))
        for r in rows:
            f.write("%.6f\t%.6f\t%X\t%d\t%d\t%s\t%d\n"
                    % (r[0], r[1], r[2], r[3], r[4], r[5], r[6]))
    bus.shutdown()


def run_bench(a):
    import can
    import bench_usb_host as U
    H.above_normal()
    base = os.path.splitext(a.out)[0]
    out = open(a.out, "w", encoding="utf-8")

    def log(s):
        print(s)
        out.write(s + "\n")
        out.flush()
    switch_s = CYCLES * (ON_S + OFF_S)
    total = LEAD_S + switch_s + 1.0 + switch_s + 1.0
    log("run at %s; identifier 0x%08X at %.0f fps throughout (%.0f s); filler "
        "0x%08X: %d x (on %.1f s, off %.1f s), then on %.0f s (control)"
        % (datetime.datetime.now().isoformat(), H.ID, H.ID_RATE, total,
           H.FILLER, CYCLES, ON_S, OFF_S, switch_s))
    import rx_proc
    t_ep0 = time.time()
    # the Kvaser witnesses and acknowledges (an ACK check; the reviewer's A):
    # its link up and read back, then read in a process of its own (rx_proc)
    try:
        log(kvaser_link.set_link(True))
    except kvaser_link.LinkError as e:
        log(kvaser_link.link_void(e, t_ep0, time.time()))
        out.close()
        return 3
    try:
        hp = U.HostPort(a.port, base + "_serial.txt")
    except Exception as e:                                 # noqa: BLE001
        log(premise_line("the X2's port %s did not open (%s: %s)"
                         % (a.port, type(e).__name__, e)))
        out.close()
        return 3
    kv = rx_proc.ProcReader("bench_switch_loss", "open_kvaser_rx", {}, name="kvaser")
    kv.wait_ready()
    ctx = mp.get_context("spawn")
    go, done = ctx.Event(), ctx.Event()
    fgo, fready, fstop = ctx.Event(), ctx.Event(), ctx.Event()
    pf = ctx.Process(target=proc_filler_sched, args=(
        fgo, fready, base + "_charger_rows.txt", CYCLES, ON_S, OFF_S,
        switch_s, fstop))
    pv = ctx.Process(target=H.proc_identifier, args=(
        go, done, base + "_identifier_sent.json", total))
    pf.start()
    pv.start()
    if not fready.wait(30):
        # the filler's process never reached its schedule: its Innomaker did
        # not open, or it died starting (a premise, not a result)
        log(premise_line("the filler's process was not ready within 30 s (its "
                         "Innomaker, role canchg, did not open, or it died "
                         "starting; exit code %s)" % pf.exitcode))
        for p in (pf, pv):
            p.terminate()
            p.join(10)
        kv.finish()
        hp.close()
        out.close()
        return 3
    time.sleep(1.0)
    dumps = {}

    def dump_now():
        n0 = len(hp.stamped)
        hp.ser.write(b"w")
        hp.ser.flush()
        time.sleep(1.5)
        return [s for _h, s in hp.stamped[n0:]]

    def reset_w(label):
        hp.ser.write(b"W")
        hp.ser.flush()
        return hp.mark("W SENT (%s)" % label)
    go.set()
    time.sleep(LEAD_S - 0.5)
    w_sw = reset_w("switch phase")
    time.sleep(0.5)
    fgo.set()
    time.sleep(switch_s + 0.5)
    dumps["switch"] = dump_now()
    w_ct = reset_w("control phase")
    done.wait(total + 60)
    time.sleep(0.5)
    fstop.set()
    dumps["control"] = dump_now()
    pf.join(60)
    pv.join(10)
    kres = kv.finish()
    veh = veh_rows(kres)
    serial = list(hp.stamped)
    hp.close()
    with open(base + "_vehicle_rows.txt", "w") as f:
        f.write("# t_dev\tt_host\tid\text\tdlc\thex (Kvaser, normal mode)\n")
        for r in veh:
            f.write("%.6f\t%.6f\t%X\t%d\t%d\t%s\n" % r)
    head = open(base + "_charger_rows.txt").readline()
    sched = json.loads(head.split("SCHEDULE ", 1)[1])
    chg = H.read_rows(base + "_charger_rows.txt", chg=True)
    sent = json.load(open(base + "_identifier_sent.json"))
    log("identifier sender: %s" % json.dumps(sent))
    phases = {"switch": (w_sw, sched["control"][0] - 0.2),
              "control": (sched["control"][0] + 0.1, sched["control"][1])}
    for k in ("switch", "control"):
        log("dump (%s), first lines:" % k)
        for s in dumps[k][:5]:
            log("    | %s" % s)
    lines, summ = analyse(veh, chg, serial, sched["starts"], sched["stops"],
                          phases, dumps, more_starts=[sched["control"][0]])
    for s in lines:
        log(s)
    rc, verdict = judge(summ, phases)
    wv = rx_proc.witness_void("kvaser", kres, t_ep0, time.time())
    if wv:
        # the witness may have missed frames: a frame it missed would read
        # as a frame the board lost
        rc, verdict = 3, verdict + [wv]
    sv = sender_void(sent)
    if sv:
        rc, verdict = 3, verdict + [sv]
    for s in verdict:
        log(s)
    out.close()
    return rc


def open_kvaser_rx():
    """The vehicle witness, opened in its reader process: the Kvaser on
    kvaser_usb, netdev kvaser (kvaser_link; run_bench has brought the link
    up), its socket's receive buffer enlarged for 3,000 frames a second."""
    import socket
    b = kvaser_link.open_bus(receive_own_messages=False)
    try:
        b.socket.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8 * 1024 * 1024)
    except (AttributeError, OSError):
        pass
    return b


def veh_rows(res):
    """rx_proc rows -> the vehicle rows analyse() reads, (t_dev, t_host, id,
    ext, dlc, hex), error frames left out (as the reader thread did)."""
    return [tuple(r[:6]) for r in res["rows"] if not r[7]]


def reanalyse(base):
    """Re-run analyse() on a saved run's files (base = --out without .txt)."""
    import bench_hold12 as HH
    veh = HH.read_rows(base + "_vehicle_rows.txt")
    chg = HH.read_rows(base + "_charger_rows.txt", chg=True)
    head = open(base + "_charger_rows.txt").readline()
    sched = json.loads(head.split("SCHEDULE ", 1)[1])
    serial = []
    for ln in open(base + "_serial.txt", encoding="utf-8", errors="replace"):
        h, _, t = ln.rstrip("\n").partition("\t")
        try:
            serial.append((float(h), t))
        except ValueError:
            pass
    w = [h for h, t in serial if t.startswith("# W SENT (switch")]
    phases = {"switch": (w[0], sched["control"][0] - 0.2),
              "control": (sched["control"][0] + 0.1, sched["control"][1])}
    lines, summ = analyse(veh, chg, serial, sched["starts"], sched["stops"],
                          phases, {}, more_starts=[sched["control"][0]])
    lines += judge(summ, phases)[1]
    cs = set(H.seq_of(r[5]) for r in chg if r[2] == H.ID and r[3] and r[6])
    last = max(cs) if cs else -1
    vs = [H.seq_of(r[5]) for r in veh if r[2] == H.ID and r[3]]
    lost = sorted(q for q in set(vs) if q <= last and q not in cs)
    lines.append("over the whole charger-side record (seq 0..%d): %d lost, seq %s"
                 % (last, len(lost), lost))
    return lines


# --can-fail: each edit must make --self-test fail (script_can_fail.py)
MUTANTS = [
    ("PCAN item 2: the sender's drain VOID not taken",
     "    return sent.get(\"reader\") or None", "    return None"),
    ("PCAN item 2: the run ignores the sender's VOID",
     "    if sv:\n        rc, verdict = 3, verdict + [sv]",
     "    if False:\n        rc, verdict = 3, verdict + [sv]"),
    ("in-window loss not judged",
     "        if over:\n", "        if False:\n"),
    # 2026-12-05, the reviewer's item 2 (spec 12 "2.3", user 2026-12-03)
    ("item 2: 2 lost at a switch allowed",
     "if n > 1]\n", "if n > 2]\n"),
    ("item 2: any loss at a switch fails again (the old rule)",
     "if n > 1]\n", "if n > 0]\n"),
    ("item 2: judged on the direction's total, not per switch",
     "        over = [n for n in summ.get(\"per_switch \" + kind, ()) if n > 1]\n",
     "        over = [n_lo] if n_lo > 1 else []\n"),
    ("item 2: the allowance figure counts every loss",
     "            sum(1 for n in summ.get(\"per_switch \" + k, ()) if n == 1),",
     "            sum(summ.get(\"per_switch \" + k, ())),"),
    ("item 2: the PASS line claims 2.3 held whatever was lost",
     "                         \"\" if inside_sw else", "                         \"\" if False else"),
    ("loss away from the switches not judged",
     "    if ps[2]:\n", "    if False:\n"),
    ("first filler frame not judged",
     "    if fwd < starts:\n", "    if False:\n"),
    ("a control loss is not VOID",
     "    if lost_ctl:\n", "    if False:\n"),
    ("VOID only without a switch loss",
     "    if void:\n        return 3", "    if void and not inside:\n        return 3"),
    ("an empty switch direction is not VOID",
     "        if n_sw == 0 or n_fr == 0:\n", "        if False:\n"),
    ("an identifier-less phase is not VOID",
     "        if summ.get(\"phase_\" + ph, (0,))[0] == 0:\n", "        if False:\n"),
    ("no filler start is not VOID",
     "    if starts == 0:\n", "    if False:\n"),
    ("the control's filler loss judged",
     "    if ps[2]:\n", "    if ps[2] or pc[4]:\n"),
    ("the control's filler figure lost",
     "% (pc[4], pc[3], ps[4] - miss_sw, ps[3])",
     "% (0, pc[3], ps[4] - miss_sw, ps[3])"),
    # 2026-11-13, the reviewer's D4
    ("the quantisation line not recorded", "    figs.append(QUANT_LINE)\n", ""),
    ("veh_rows: error frames kept", "    return [tuple(r[:6]) for r in res[\"rows\"] if not r[7]]",
     "    return [tuple(r[:6]) for r in res[\"rows\"]]"),
    # 2026-11-23, the reviewer's pace ruling
    ("pace: an on window by schedule alone (until_s), not by time",
     "        bench_offer.offer(send, H.FILLER_RATE, on_s, burst=H.FILLER_BURST,\n"
     "                          seq_writer=seq_writer)\n",
     "        bench_offer.rp().pace(((k // H.FILLER_BURST * H.FILLER_BURST / H.FILLER_RATE, k)\n"
     "                               for k in range(int(H.FILLER_RATE * on_s))),\n"
     "                              lambda k: (seq_writer(k), send()), until_s=on_s)\n"),
    ("pace: the control by schedule alone (until_s), not by time",
     "    bench_offer.offer(send, H.FILLER_RATE, control_s, burst=H.FILLER_BURST,\n"
     "                      seq_writer=seq_writer)\n",
     "    bench_offer.rp().pace(((k // H.FILLER_BURST * H.FILLER_BURST / H.FILLER_RATE, k)\n"
     "                           for k in range(int(H.FILLER_RATE * control_s))),\n"
     "                          lambda k: (seq_writer(k), send()), until_s=control_s)\n"),
    ("pace: the filler one frame at a time",
     "        bench_offer.offer(send, H.FILLER_RATE, on_s, burst=H.FILLER_BURST,",
     "        bench_offer.offer(send, H.FILLER_RATE, on_s,"),
    ("pace: the stop taken before the offer",
     "        stops.append(time.perf_counter())\n        time.sleep(off_s)",
     "        stops.append(starts[-1])\n        time.sleep(off_s)"),
    # 2026-11-23, the reviewer's sweep ruling on premise failures
    ("premise: the X2's port not opening a traceback again",
     "    try:\n        hp = U.HostPort(a.port, base + \"_serial.txt\")\n"
     "    except Exception as e:                                 # noqa: BLE001\n",
     "    hp = U.HostPort(a.port, base + \"_serial.txt\")\n    if False:\n"),
    ("premise: the filler's process not ready, the run goes on",
     "    if not fready.wait(30):\n        # the filler's process never reached its schedule",
     "    if fready.wait(30) and False:\n        # the filler's process never reached its schedule"),
    ("pace: canbench loaded inside the first cycle",
     "    import bench_offer\n    bench_offer.rp()\n    starts, stops = [], []\n",
     "    import bench_offer\n    starts, stops = [], []\n"),
    ("pace: canbench loaded after fgo",
     "    bench_offer.rp()                 # canbench loaded before ready: starts at fgo\n", ""),
]


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--can-fail", action="store_true",
                    help="run --self-test against each MUTANTS edit")
    ap.add_argument("--reanalyse", metavar="BASE", default=None)
    ap.add_argument("--port", default="COM3")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    if a.self_test:
        return self_test()
    if a.can_fail:
        import script_can_fail
        return script_can_fail.run(__file__, MUTANTS)
    if a.reanalyse:
        for ln in reanalyse(a.reanalyse):
            print(ln)
        return 0
    if not a.out:
        ap.error("--out is required")
    return run_bench(a)


if __name__ == "__main__":
    sys.exit(main())
