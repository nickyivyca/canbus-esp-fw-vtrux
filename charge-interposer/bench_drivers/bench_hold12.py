"""Spec 12 entry 2: the same-identifier hold on silicon (step 4 item 9).

The spec's run, as the reviewer ruled it (2026-10-15):
  - the IDENTIFIER: extended 0x18FFDEC0 (read by neither the core nor the
    Bel unit), DLC exactly 3, a 24-bit counter (big-endian) in every
    payload, offered steadily at a mean of 2,000 fps for >= 50,000 frames
    by the Kvaser on the vehicle segment (since 2026-11-13; the PCAN until
    then -- see THE ROLES below);
  - the FILLER: extended 0x0CFF01C0 (SA 0xC0, so the board's vehicle port
    goes normal and the filler is bridged onto the vehicle segment, spec
    2.3; higher priority than the identifier; read by nobody), DLC 8, in
    bursts of 8 at a mean of 1,000 fps, by the Innomaker on the charger
    segment, started FIRST and running throughout;
  - measured ON THE WIRE: the identifier's rate, gaps and DLC by the
    PCAN (normal mode, device stamps) on the vehicle segment; the
    filler's rate, burst shape and DLC by the Innomaker's own echoes
    (validated as a wire witness 2026-10-06: they plateau at the wire's
    ceiling); the vehicle segment's load recorded, not judged;
  - the vehicle port NORMAL before the identifier starts and throughout it:
    the board's 0x7F4 at its 1 Hz cadence on the PCAN, and no serial
    "vehicle port -> LISTEN-ONLY" line in the window. Otherwise VOID.

THE ROLES (the charge-interposer reviewer's D1, 2026-11-13, after the
kvaser_usb measurement). On the kernel's kvaser_usb the Kvaser's stamps are
software stamps, two per 1 ms USB frame, so the steadiness rule (median
gap 0.5 ms +/- 5 %, 99 % under 1.0 ms) FAILS on them for a steady offer
(68-69 % under 1 ms, run 3). So the roles swap, the thresholds unchanged:
the Kvaser SENDS the identifier, paced, in a process of its own
(proc_identifier_kvaser), and its SENT COUNT is its own echoes that came
back; the PCAN, in a reader process of its own (rx_proc), WITNESSES the
rate, gaps, DLC, drops and 0x7F4's cadence on its device clock. The basis
(M4, 2026-11-13 run 2): 60 s at 2,000 fps from the Kvaser on this host,
120,001 of 120,001 sent, echoed and witnessed by the PCAN, its gaps median
0.500 ms, p1 0.458, p99 0.542, max 1.651 ms. The Kvaser's link is brought
up and read back first (an ACK check; VOID with the kernel's lines if
not). A kvaser TX stall in the sender (ENOBUFS, or an echo later than
100 ms) is VOID with the kernel's lines, and the Kvaser is recovered
(sender_void). The sender takes no error frames and reads its socket after
every send, a refused one too (kvaser_send; the charge-interposer
reviewer's Q2, 2026-11-20), so its own echoes are not lost on a full
receive queue. A PCAN that lost frames (a queue overrun, kernel lost-frame
lines) voids the run whatever else it shows (judge's witness_void).
bench_switch_loss keeps the PCAN as its sender (proc_identifier, D4).

JUDGED (judge(), pure; --self-test drives it):
  VOID  (the stimulus is not the specified run): fewer than 50,000
        identifier frames on the vehicle wire; its mean not within 5 % of
        2,000 fps; not steady (median gap within 5 % of 0.5 ms and 99 % of
        gaps under 1.0 ms; the largest recorded); DLC not 3; the filler's
        mean not within 5 % of 1,000 fps in the identifier's window, or not
        in bursts of 8, or DLC not 8; the port not normal throughout. On
        the witness build, also: the board's record not covering the whole
        run on a fresh board ('W' not before the identifier's first frame,
        or the last status line before W not v2c=0), since RECONCILE's v2c
        counts since boot and its completions since W (reviewer,
        2026-10-16). And a late or failed send toward the charger
        (late_premise(): the dump's "OUTCOMES (whole run): late= failed=
        unexplained=" line with late or failed above 0, or no such line, or
        a stored witness entry L or F): a completion aborted and then sent
        late is booked after newer ones, so it can show a cross-pass
        inversion that is not on the wire (the charge-interposer reviewer's
        Q1 item 3, 2026-12-08). The status block's "charger tx:" line after
        the run is recorded only.
  FAIL  any identifier frame out of sequence on the charger side, any
        dropped IN THE RUN WINDOW (witnessed on the vehicle wire, never
        received on the charger side), any received twice; on the witness
        build: RECONCILE
        not BALANCED, or ORDER's crossInversions or crossPerIdInversions
        not 0 or absent: the completions out of load order across service
        passes, every identifier counted (spec 2, "the charger port keeps the
        order of every frame"; mcp2515_port M7; the charge-interposer
        reviewer's Q1 item 2, 2026-12-08). From 2026-12-07 to 2026-12-08 the
        judged figures were ORDER's inversions and perIdInversions, which
        count a pass's completions in buffer order, not wire order; they
        are recorded. Until the adoption of mcp2515_port 2026.12.07.3 this
        FAILed a HOLD
        deferrals(passes) of 0 or absent ("a run in which the hold never
        deferred a frame did not test it"). M7 deleted the hold, so a HOLD
        line is not judged; one that a board prints is recorded.
  PASS  otherwise. With --flight (the TRUCK image, spec 8.3's flight image -- not the bridge) the board's dump is not
        read: order and drops only, as the spec says.
  Drops outside the run window are recorded with their seq and time from
  the filler start, not judged (reviewer, 2026-10-16): within 5 ms of it,
  as the port's listen-only -> normal switch loss (the known 2.3 defect,
  spec 12 Specified 2026-10-15); anywhere else, as unexplained.

Processes: the two senders run in their own processes so neither paces the
other through the GIL, and so does the PCAN witness (since 2026-11-13, the
reviewer's M6: reader threads beside a busy sender lost frames); the
board's USB serial (bench_usb_host.HostPort: DTR/RTS low, so opening it
does not reset the board) lives in this one. 'W' resets the board's witness window before the
identifier starts (so before any traffic), 'w' dumps it after
(bench_l3_replay's protocol). Until 2026-10-16 W was sent at the run window's
open, mid-traffic, which made RECONCILE mismatch by construction.

FRESH-BOARD GATE (witness build; user ruling 2026-10-23, via the reviewer):
before anything is sent, the board's status line is read (fresh_gate(),
pure; --self-test drives it with a fake board). v2c=0: the run proceeds, no
reset. v2c above 0 (the baseline's hold12 VOID: earlier cases had left 160
forwarded frames counted since boot): one USB reset (RTS/DTR, no flash;
bench_usb_host.HostPort.hard_reset), the port reopened, and up to 10 s for a
status line reading v2c=0. No status line at all, or none reading 0 after
the reset: VOID, and no sender is started, so no identifier frame is sent.

    py -3.14 bench_hold12.py --self-test
    py -3.14 bench_hold12.py --can-fail
    py -3.14 bench_hold12.py --port COM3 --out <file.txt> [--flight]

Tester, 2026-10-15.
"""

import argparse
import datetime
import json
import multiprocessing as mp
import os
import re
import statistics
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
from bench_usb_host import unwrap_us32   # noqa: E402  (gs_usb's 32-bit us stamp)

BITRATE = 500000
ID = 0x18FFDEC0
FILLER = 0x0CFF01C0
ID_RATE = 2000.0
FILLER_RATE = 1000.0
FILLER_BURST = 8
MIN_FRAMES = 50000
ID_SECONDS = 26.0           # 52,000 at 2,000 fps
PRE_S = 6.0                 # the identifier alone, before the filler
PRE_MIN_S = 5.0             # the pre-phase judged must span at least this
LEAD_S = 3.0                # the filler on before the run window opens
BURSTS_OF_8_MIN = 0.99      # share of complete filler bursts exactly 8
TAIL_S = 2.0
RATE_TOL = 0.05
NOMINAL_GAP_MS = 0.5
BURST_SPLIT_MS = 1.5        # within a burst ~0.3 ms, between ~5.9 ms
DIAG_GAP_MAX_S = 1.5        # 0x7F4's 1 Hz cadence, with margin
# the board prints "... BALANCED" or "... *** MISMATCH -- entries below ...":
# the stars are skipped so a MISMATCH is read as one, not as no line at all
RECONCILE_RE = re.compile(r"RECONCILE: completions=(\d+) forwarded\(v2c\)=(\d+)[\s*]*(\w+)")
ORDER_RE = re.compile(r"perIdInversions=(\d+)")
# the whole-run line: "ORDER (whole run): inversions=N maxDisplacement=..."
LOAD_ORDER_RE = re.compile(r"ORDER \(whole run\): inversions=(\d+)")
# recorded only, from a board before mcp2515_port 2026.12.07.3 (M7)
HOLD_RE = re.compile(r"HOLD: deferrals\(passes\)=(\d+)")
# the cross-pass order figures, on the ORDER line from mcp2515_port
# 2026.12.08: a completion counted only against the highest load that
# completed in an earlier service pass (the firmware README, "The ORDER line
# has two sets of figures"; the charge-interposer reviewer's Q1 item 2,
# 2026-12-08). The judged figures; the in-pass ones above are recorded.
CROSS_RE = re.compile(r"crossInversions=(\d+) crossMaxDisplacement=(\d+) "
                      r"crossPerIdInversions=(\d+)")
# the dump's whole-run transmit outcomes, the order judge's premise: frames
# sent late after an abort, frames not sent, unexplained buffers (the
# charge-interposer reviewer's Q1 item 3, 2026-12-08: always printed on the
# witness build; the judge VOIDs on late or failed above 0, or no line)
OUTCOMES_RE = re.compile(r"OUTCOMES \(whole run\): late=(\d+) failed=(\d+) "
                         r"unexplained=(\d+)")
# the board's status block: a head line "t=<n>s state=..." every 5 s, then
# its indented lines. The LOSS block, with its "charger tx:" line, is
# printed only once a loss counts (the firmware README, "CLOSING THE USB
# SERIAL PORT RESETS THE BOARD"). Recorded only: whether a late send alone
# prints it is not documented, so it could fail open (the reviewer, Q1).
STATUS_HEAD_RE = re.compile(r"^t=\d+s state=")
CHG_TX_RE = re.compile(r"charger tx: abandoned=(\d+) aged=(\d+) queue-full=(\d+) "
                       r"delivered-late=(\d+)")
# a stored witness entry, "seq,buf,id,ext,pass,outcome": outcome C
# completed, L sent late after an abort, F not sent, U unexplained
# (mcp2515_port's witness header)
WIT_ENTRY_RE = re.compile(r"^\s*\d+,[0-2],[0-9A-Fa-f]+,[01],\d+,([CLUF])\s*$")
# from the last frame toward the charger to the status block recorded for
# it: the age bound (100 ms, mcp2515_port M8) and the abort's resolve wait,
# with margin
LATE_AFTER_S = 0.2
LISTEN_RE = re.compile(r"vehicle port -> LISTEN-ONLY")
V2C_RE = re.compile(r"\| v2c=(\d+) ")
W_MARK = "W SENT"
STATUS_WAIT_S = 6.0         # the board's status line comes every 5 s
RESET_WAIT_S = 10.0         # for a v2c=0 status line after the reset
SWITCH_S = 0.005            # the switch-loss window, as switch_diag used


def seq_of(data_hex):
    b = bytes.fromhex(data_hex)
    return (b[0] << 16) | (b[1] << 8) | b[2]


def frame_bits(ext, dlc):
    """Bits on the wire without stuffing: SOF..EOF + 3 IFS."""
    return (67 if ext else 47) + 8 * dlc


def pct(xs, q):
    s = sorted(xs)
    return s[min(len(s) - 1, int(q * len(s)))]


# --- the board's late and abandoned sends (the order judge's premise) ---------

def status_block_after(serial, t_after):
    """The board's first status block whose head line came after host
    t_after: (t_head, [its lines]), or None. A block is its head line and
    the indented lines after it."""
    for i, (h, s) in enumerate(serial):
        if h > t_after and STATUS_HEAD_RE.match(s):
            block = [s]
            for _h2, s2 in serial[i + 1:]:
                if not s2.strip() or s2[:1] not in (" ", "\t"):
                    break
                block.append(s2)
            return h, block
    return None


def late_premise(serial, t_last, dump):
    """The order judge's premise (the charge-interposer reviewer's Q1 item
    3, 2026-12-08): a completion aborted and then sent late (outcome L) is
    booked after newer ones, so it can show a cross-pass inversion that is
    not on the wire. Judged: the dump's OUTCOMES (whole run) line, late= or
    failed= above 0, or no such line, is VOID with the counts; a stored
    witness entry L or F is VOID too. The OUTCOMES counts run since boot and
    W does not reset them (firmware README); the fresh-board gate (v2c=0
    before W: nothing sent toward the charger before it) makes them the
    window's. failed includes unexplained; late plus failed is every
    abandoned frame. Recorded only: the "charger tx:" line
    of the board's first status block after t_last + LATE_AFTER_S (t_last:
    host time of the last frame toward the charger on the vehicle wire), if
    there is one. -> (void reason or None, record line)."""
    o = OUTCOMES_RE.search("\n".join(dump))
    wl = [m.group(1) for m in (WIT_ENTRY_RE.match(x) for x in dump) if m]
    n_l, n_f = wl.count("L"), wl.count("F")
    sb = status_block_after(serial, t_last + LATE_AFTER_S) if t_last is not None else None
    m = None
    for x in (sb[1] if sb else []):
        m = CHG_TX_RE.search(x)
        if m:
            break
    rec = ("board's charger transmit: %s; stored witness entries: %d late (L), %d "
           "not sent (F) of %d; recorded only: %s"
           % (o.group(0) if o else "NO OUTCOMES line", n_l, n_f, len(wl),
              ("the status block %.1f s after the last frame toward the charger: %s"
               % (sb[0] - t_last, m.group(0) if m else "no LOSS block")) if sb else
              "no status block after the last frame toward the charger"))
    void = []
    if o is None:
        void.append("no OUTCOMES (whole run) line in the dump: the board's late and "
                    "failed sends are not read")
    elif int(o.group(1)) or int(o.group(2)):
        void.append("the board sent %s frame(s) late and %s failed (OUTCOMES)"
                    % (o.group(1), o.group(2)))
    if n_l or n_f:
        void.append("%d stored witness entries late (L) and %d not sent (F)" % (n_l, n_f))
    if void:
        return ("; ".join(void) + ": a completion aborted and then sent late is "
                "booked after newer ones, so the order figures are not judged"), rec
    return None, rec


# --- the verdict, pure --------------------------------------------------------

def filler_echoes(chg, t_id0, t_id1):
    """The filler's echoes on the charger wire in the run window (host
    [t_id0, t_id1]): their device stamps in s, sorted. chg is in arrival
    order, so the Innomaker's 32-bit microsecond stamps are unwrapped first
    (they wrap every 71.6 min; the reviewer's E3, 2026-11-12): sorted
    wrapped, the frames after a wrap would come first."""
    dev = unwrap_us32([r[0] for r in chg])
    return sorted(d for d, r in zip(dev, chg) if r[2] == FILLER and r[3]
                  and not r[6] and t_id0 <= r[1] <= t_id1)


def judge(veh, chg, serial, dump, t_pre0, t_pre1, t_id0, t_id1,
          flight=False, t_fgo=None, witness_void=None):
    """veh: the vehicle wire witness's rows (t_dev, t_host, id, ext, dlc,
    hex): the PCAN since 2026-11-13 (D1), the Kvaser before; witness_void:
    the VOID line when that witness may have lost frames (rx_proc.
    witness_void: a PCAN queue overrun, kernel lost-frame lines), which
    voids the run whatever else it shows; chg: Innomaker
    rows (t_dev, t_host, id, ext, dlc, hex, is_rx); serial: (host, line);
    dump: the board's 'w' lines; [t_pre0, t_pre1]: host window of the
    filler-free pre-phase; [t_id0, t_id1]: host window of the run (the
    filler on, the port normal); t_fgo: host time the filler was started
    (default t_pre1 + 0.05, as run_bench sets t_pre1). -> (verdict, lines)."""
    void, fail, rec = [], [], []
    if witness_void:
        void.append(witness_void[len("VOID: "):] if witness_void.startswith("VOID: ")
                    else witness_void)
    if t_fgo is None:
        t_fgo = t_pre1 + 0.05
    vid = [r for r in veh if r[2] == ID and r[3]]
    vseq = [seq_of(r[5]) for r in vid]
    if len(vid) < 2:
        return ("VOID", ["the identifier was not seen on the vehicle wire"]
                + ["VOID: " + x for x in void])
    dlcs = sorted(set(r[4] for r in vid))
    if dlcs != [3]:
        void.append("identifier DLC %s, not 3" % dlcs)
    # "offered steadily": the pre-phase, the identifier alone on the wire
    pre = sorted(r[0] for r in vid if t_pre0 <= r[1] <= t_pre1)
    if len(pre) < 2:
        void.append("no identifier frames in the pre-phase")
    else:
        pg = [(y - x) * 1000.0 for x, y in zip(pre, pre[1:])]
        pspan = pre[-1] - pre[0]
        pmed = statistics.median(pg)
        punder = sum(1 for g in pg if g < 2 * NOMINAL_GAP_MS) / float(len(pg))
        rec.append("pre-phase, the identifier alone on the vehicle wire "
                   "(PCAN, device clock): %d frames over %.2f s, %.1f fps, "
                   "gaps median %.3f / p99 %.3f / max %.3f ms, %.2f %% under "
                   "%.1f ms" % (len(pre), pspan, (len(pre) - 1) / pspan, pmed,
                                pct(pg, 0.99), max(pg), punder * 100,
                                2 * NOMINAL_GAP_MS))
        if pspan < PRE_MIN_S:
            void.append("pre-phase %.2f s, under %.1f s" % (pspan, PRE_MIN_S))
        if (abs(pmed - NOMINAL_GAP_MS) > RATE_TOL * NOMINAL_GAP_MS
                or punder < 0.99):
            void.append("identifier not offered steadily (pre-phase): median "
                        "gap %.3f ms (want %.3f +/- 5 %%), %.2f %% of gaps "
                        "under %.1f ms (want >= 99 %%)"
                        % (pmed, NOMINAL_GAP_MS, punder * 100,
                           2 * NOMINAL_GAP_MS))
    # the run: mean and count judged on the wire, gaps recorded
    run = sorted(r[0] for r in vid if t_id0 <= r[1] <= t_id1)
    if len(run) < 2:
        void.append("no identifier frames in the run window")
    else:
        gaps = [(y - x) * 1000.0 for x, y in zip(run, run[1:])]
        rate = (len(run) - 1) / (run[-1] - run[0])
        fil = sorted(r[0] for r in veh if r[2] == FILLER and r[3])
        slow = [(x, y) for x, y in zip(run, run[1:])
                if (y - x) * 1000.0 >= 2 * NOMINAL_GAP_MS]
        with_f = 0
        import bisect
        for x, y in slow:
            if bisect.bisect_left(fil, y) - bisect.bisect_right(fil, x) > 0:
                with_f += 1
        rec.append("run, the identifier on the vehicle wire with the filler "
                   "bridged: %d frames, %.1f fps; gaps median %.3f / p99 %.3f "
                   "/ max %.3f ms, %d of %d gaps >= %.1f ms, %d of those with a "
                   "bridged filler frame inside (recorded, not judged)"
                   % (len(run), rate, statistics.median(gaps), pct(gaps, 0.99),
                      max(gaps), len(slow), len(gaps), 2 * NOMINAL_GAP_MS,
                      with_f))
        if len(run) < MIN_FRAMES:
            void.append("%d identifier frames in the run, under %d"
                        % (len(run), MIN_FRAMES))
        if abs(rate - ID_RATE) > RATE_TOL * ID_RATE:
            void.append("identifier mean %.1f fps in the run, not within 5 %% "
                        "of %.0f" % (rate, ID_RATE))
    # the filler on the charger wire (the Innomaker's echoes)
    fe = filler_echoes(chg, t_id0, t_id1)
    fdl = sorted(set(r[4] for r in chg if r[2] == FILLER and not r[6]))
    if len(fe) < 2:
        void.append("no filler echoes in the run window")
    else:
        frate = len(fe) / (t_id1 - t_id0)
        fg = [(y - x) * 1000.0 for x, y in zip(fe, fe[1:])]
        bursts, cur = [], 1
        for g in fg:
            if g > BURST_SPLIT_MS:
                bursts.append(cur)
                cur = 1
            else:
                cur += 1
        bursts.append(cur)
        inner = bursts[1:-1] or bursts
        within = [g for g in fg if g <= BURST_SPLIT_MS]
        between = [g for g in fg if g > BURST_SPLIT_MS]
        not8 = [x for x in inner if x != FILLER_BURST]
        share8 = 1.0 - len(not8) / float(len(inner))
        rec.append("filler on the charger wire (Innomaker echoes) in the run: "
                   "%d frames, %.1f fps, %d complete bursts, %.2f %% exactly "
                   "%d (the rest: %s), within-burst gap median %.3f ms, between "
                   "bursts median %.3f ms, DLC %s"
                   % (len(fe), frate, len(inner), share8 * 100, FILLER_BURST,
                      not8[:12] if not8 else "none",
                      statistics.median(within) if within else -1,
                      statistics.median(between) if between else -1, fdl))
        if abs(frate - FILLER_RATE) > RATE_TOL * FILLER_RATE:
            void.append("filler mean %.1f fps in the run, not within 5 %% of "
                        "%.0f" % (frate, FILLER_RATE))
        if share8 < BURSTS_OF_8_MIN:
            void.append("%.2f %% of complete filler bursts exactly %d, under "
                        "%.0f %%" % (share8 * 100, FILLER_BURST,
                                     BURSTS_OF_8_MIN * 100))
        if fdl != [8]:
            void.append("filler DLC %s, not 8" % fdl)
    # the vehicle port normal throughout
    d4 = sorted(r[1] for r in veh if r[2] == 0x7F4 and not r[3])
    win = [t for t in d4 if t_id0 - 2.0 <= t <= t_id1]
    pts = [t_id0 - 0.0] + [t for t in win if t >= t_id0] + [t_id1]
    before = [t for t in win if t < t_id0]
    longest = max((b - a for a, b in zip(pts, pts[1:])), default=99.0)
    lo = [(h, ln) for h, ln in serial if LISTEN_RE.search(ln)
          and t_id0 - 0.5 <= h <= t_id1]
    rec.append("vehicle port: %d 0x7F4 on the PCAN in the window (+ %d in "
               "the 2 s before), longest stretch without one %.2f s; serial "
               "LISTEN-ONLY lines in the window: %d"
               % (len([t for t in win if t >= t_id0]), len(before), longest,
                  len(lo)))
    if not before or longest > DIAG_GAP_MAX_S:
        void.append("the vehicle port not shown normal throughout: %s"
                    % ("no 0x7F4 in the 2 s before the identifier"
                       if not before else
                       "%.2f s without a 0x7F4 inside the window" % longest))
    if lo:
        void.append("the vehicle port went LISTEN-ONLY at host %.3f" % lo[0][0])
    # the vehicle segment's load, recorded only
    vw = [r for r in veh if t_id0 <= r[1] <= t_id1]
    bits = sum(frame_bits(r[3], r[4]) for r in vw)
    rec.append("vehicle segment load in the window: %.1f %% of %d bit/s (%d "
               "frames, stuffing excluded; recorded, not judged)"
               % (100.0 * bits / (BITRATE * (t_id1 - t_id0)), BITRATE, len(vw)))
    # the charger side: order, drops, duplicates
    cs = [seq_of(r[5]) for r in chg if r[2] == ID and r[3] and r[6]]
    inv = [(i, cs[i - 1], cs[i]) for i in range(1, len(cs)) if cs[i] < cs[i - 1]]
    dup = len(cs) - len(set(cs))
    missing = sorted(set(vseq) - set(cs))
    rec.append("identifier on the charger side: %d received, %d out of "
               "sequence, %d duplicate(s), %d witnessed on the vehicle wire "
               "but never received" % (len(cs), len(inv), dup, len(missing)))
    if inv:
        fail.append("%d identifier frame(s) out of sequence on the charger "
                    "side, first %d after %d" % (len(inv), inv[0][2], inv[0][1]))
    # drops are judged in the run window only (reviewer, 2026-10-16). A frame
    # lost within SWITCH_S of the filler start is the port's listen-only ->
    # normal switch, the known 2.3 defect (spec 12, Specified 2026-10-15):
    # recorded with its seq and time, not judged. Any other drop outside the
    # window is recorded as unexplained, not judged.
    vt = {}
    for r in vid:
        vt.setdefault(seq_of(r[5]), r[1])
    in_win = [s for s in missing if t_id0 <= vt[s] <= t_id1]
    at_sw = [s for s in missing if s not in in_win
             and abs(vt[s] - t_fgo) <= SWITCH_S]
    other = [s for s in missing if s not in in_win and s not in at_sw]
    for s in at_sw:
        rec.append("dropped at the port's listen-only -> normal switch (the "
                   "known 2.3 defect, spec 12 Specified 2026-10-15; outside "
                   "the run window, not judged): seq %d, %+.4f s from the "
                   "filler start" % (s, vt[s] - t_fgo))
    for s in other:
        rec.append("dropped OUTSIDE the run window and NOT at the switch "
                   "(unexplained; not judged): seq %d, %+.4f s from the "
                   "filler start" % (s, vt[s] - t_fgo))
    rec.append("drops: %d in the run window (judged), %d at the switch, %d "
               "elsewhere outside the window" % (len(in_win), len(at_sw),
                                                 len(other)))
    if in_win:
        fail.append("%d identifier frame(s) dropped in the run window, first "
                    "seq %d" % (len(in_win), in_win[0]))
    if dup:
        fail.append("%d identifier frame(s) received twice" % dup)
    if not cs:
        fail.append("no identifier frame received on the charger side")
    # the board's own record
    if not flight:
        # the board's record must cover the whole run on a fresh board
        # (reviewer, 2026-10-16): RECONCILE's v2c counts since boot and its
        # completions since 'W', so W goes before the identifier's first
        # frame, and the board's last status line before W reads v2c=0.
        # Otherwise RECONCILE mismatches by construction: VOID, not FAIL.
        t_first = min(r[1] for r in vid)
        w_at = [h for h, s in serial if W_MARK in s]
        if not w_at:
            void.append("no '%s' mark: the board's witness window was never "
                        "reset" % W_MARK)
        elif w_at[0] >= t_first:
            void.append("the board's witness window was reset %.3f s AFTER "
                        "the identifier's first frame, so its record does not "
                        "cover the run (RECONCILE mismatches by construction)"
                        % (w_at[0] - t_first))
        else:
            # fresh: RECONCILE's v2c counts since boot, so on a fresh board it
            # cannot exceed the identifier frames seen on the vehicle wire
            # (nothing else on that segment is forwarded toward the charger).
            # A status line before W, when there is one (they come every 5 s,
            # so there may be none), must also read v2c=0. Revised 2026-10-16:
            # requiring that status line voided a clean run whose port opened
            # late in the 5 s cycle.
            st = [(h, int(m.group(1))) for h, s in serial
                  for m in [V2C_RE.search(s)] if m and h < w_at[0]]
            mr = RECONCILE_RE.search("\n".join(dump))
            how = []
            if st and st[-1][1] != 0:
                void.append("the board had forwarded v2c=%d before the witness "
                            "reset (not fresh), so RECONCILE mismatches by "
                            "construction" % st[-1][1])
            elif mr and int(mr.group(2)) > len(vid):
                void.append("the board's RECONCILE v2c=%s (since boot) exceeds "
                            "the %d identifier frames on the vehicle wire: not "
                            "fresh, so RECONCILE mismatches by construction"
                            % (mr.group(2), len(vid)))
            elif not st and not mr:
                void.append("neither a status line before the witness reset "
                            "nor a RECONCILE line: the board is not shown fresh")
            else:
                if st:
                    how.append("last status before it v2c=0")
                if mr:
                    how.append("RECONCILE v2c=%s since boot <= %d identifier "
                               "frames on the vehicle wire"
                               % (mr.group(2), len(vid)))
                rec.append("board record: witness reset %.3f s before the "
                           "identifier's first frame; fresh board: %s"
                           % (t_first - w_at[0], "; ".join(how)))
        text = "\n".join(dump)
        m = RECONCILE_RE.search(text)
        o = ORDER_RE.search(text)
        lo = LOAD_ORDER_RE.search(text)
        cx = CROSS_RE.search(text)
        h = HOLD_RE.search(text)
        rec.append("board dump: %s; %s; %s; %s; %s"
                   % (m.group(0) if m else "NO RECONCILE line",
                      ("%s of %s completions out of load order across service "
                       "passes (crossMaxDisplacement %s), %s within one "
                       "identifier" % (cx.group(1), m.group(1) if m else "?",
                                       cx.group(2), cx.group(3)))
                      if cx else "NO cross-pass figures",
                      ("recorded, not judged: in-pass inversions=%s"
                       % lo.group(1)) if lo else "NO whole-run ORDER line",
                      ("perIdInversions=%s (recorded)" % o.group(1)) if o else
                      "NO perIdInversions",
                      ("%s (from before mcp2515_port M7; recorded, not "
                       "judged)" % h.group(0)) if h else "no HOLD line"))
        # the premise: no late or abandoned send toward the charger (the
        # charge-interposer reviewer's Q1 item 3, 2026-12-08)
        lv, lrec = late_premise(serial, max(r[1] for r in vid), dump)
        rec.append(lrec)
        if lv:
            void.append(lv)
        if not m or m.group(3) != "BALANCED":
            fail.append("RECONCILE not BALANCED (%s)"
                        % (m.group(0) if m else "absent"))
        # the judged figures: the cross-pass ones (the reviewer's Q1 item 2,
        # 2026-12-08); the in-pass ones count a pass's completions in buffer
        # order, which is not wire order, and are recorded above
        if not cx or int(cx.group(1)) != 0:
            fail.append("the board's ORDER record shows %s completions out of "
                        "load order across service passes (spec 2: the charger "
                        "port keeps the order of every frame)"
                        % (cx.group(1) if cx else "absent: no cross-pass figures "
                           "on the ORDER line, so"))
        if not cx or int(cx.group(3)) != 0:
            fail.append("the board's ORDER record shows crossPerIdInversions=%s"
                        % (cx.group(3) if cx else "absent"))
    if void:
        return ("VOID", rec + ["VOID: " + x for x in void]
                + ["(not judged: " + x + ")" for x in fail])
    if fail:
        return ("FAIL", rec + ["FAIL: " + x for x in fail])
    return ("PASS", rec)


# --- the fresh-board gate -----------------------------------------------------------

def fresh_gate(status_v2c, reset, now, status_s=STATUS_WAIT_S,
               reset_s=RESET_WAIT_S):
    """Before anything is sent: is the board fresh (v2c=0)? status_v2c(t)
    -> the v2c of the next status line within t s, or None; reset() sends
    the USB reset and reopens the port; now() -> s. -> (proceed, lines);
    a refusal's last line starts "VOID:"."""
    v = status_v2c(status_s)
    if v is None:
        return False, ["VOID: no status line from the board within %.0f s "
                       "before the run, so its v2c is unknown; no sender "
                       "started, no identifier frame sent" % status_s]
    if v == 0:
        return True, ["fresh board: status v2c=0 before the run; no reset"]
    lines = ["the board's status read v2c=%d before the run (not fresh): USB "
             "reset (RTS/DTR, no flash)" % v]
    t_r = now()
    reset()
    seen = []
    while True:
        left = t_r + reset_s - now()
        if left <= 0:
            break
        v2 = status_v2c(left)
        if v2 is None:
            break
        seen.append(v2)
        if v2 == 0:
            lines.append("after the reset: status v2c=0 at +%.1f s; the run "
                         "proceeds" % (now() - t_r))
            return True, lines
    lines.append("VOID: no status line reading v2c=0 within %.0f s of the "
                 "reset (read after it: %s); no sender started, no "
                 "identifier frame sent"
                 % (reset_s, ", ".join("v2c=%d" % x for x in seen)
                    or "no status line"))
    return False, lines


class _FakeBoard(object):
    """The gate's self-test board: a status line every period s from first
    s, reading before (None: no status line ever); after a reset, from
    reset + after_first s, reading the values of after in turn (the last
    one repeated), or none if after is empty."""

    def __init__(self, before, after, first=2.0, after_first=4.0,
                 period=5.0):
        self.t, self.before, self.after = 0.0, before, list(after)
        self.next_t = first if before is not None else None
        self.after_first, self.period = after_first, period
        self.resets, self.k = 0, 0

    def now(self):
        return self.t

    def reset(self):
        self.resets += 1
        self.t += 0.4                    # hard_reset's two 0.2 s sleeps
        self.next_t = (self.t + self.after_first) if self.after else None
        self.k = 0

    def status_v2c(self, timeout):
        if self.next_t is None or self.next_t > self.t + timeout:
            self.t += timeout
            return None
        self.t = self.next_t
        self.next_t += self.period
        if self.resets == 0:
            return self.before
        v = self.after[min(self.k, len(self.after) - 1)]
        self.k += 1
        return v


def gate_self_test(check):
    def run(before, after, **kw):
        b = _FakeBoard(before, after, **kw)
        ok, lines = fresh_gate(b.status_v2c, b.reset, b.now)
        return ok, lines, b.resets
    ok, lines, n = run(0, [])
    check(ok and n == 0, "gate: a fresh board (v2c=0) -> proceeds, no reset")
    ok, lines, n = run(160, [0])
    check(ok and n == 1, "gate: v2c=160, then 0 after one reset -> proceeds")
    ok, lines, n = run(160, [160])
    check(not ok and n == 1 and lines[-1].startswith("VOID:"),
          "gate: v2c=160 before and after the reset -> VOID")
    ok, lines, n = run(None, [])
    check(not ok and n == 0 and lines[-1].startswith("VOID:"),
          "gate: no status line at all -> VOID, no reset")
    ok, lines, n = run(160, [])
    check(not ok and n == 1 and lines[-1].startswith("VOID:"),
          "gate: no status line after the reset -> VOID")
    ok, lines, n = run(160, [0], after_first=10.5)
    check(not ok and n == 1,
          "gate: v2c=0 only 10.5 s after the reset -> VOID (the boundary)")
    ok, lines, n = run(160, [160, 0])
    check(ok and n == 1,
          "gate: v2c=160 once after the reset, then 0 -> proceeds")
    # the wiring: run_bench gates, and refuses, before any sender starts
    import inspect
    src = inspect.getsource(run_bench)
    i_gate, i_void = src.find("fresh_gate("), src.find("if not fresh:")
    i_send = src.find("pf.start()")
    check(0 <= i_gate < i_void < i_send,
          "gate: run_bench calls fresh_gate and refuses before pf.start()")


# --- self-test -------------------------------------------------------------------

def _synth(n_run=50400, pre_s=6.0, pre_jitter=None, run_gap=0.0005,
           run_jitter=None, filler_rate=1000.0, burst=8, split_every=None,
           swap=None, drop=None, dupe=None, listen_at=None, dump_hold=None,
           dump_rec="BALANCED", dump_inv=0, dump_load_inv=0, dlc=3, w_rel=-0.7, v2c_before=0,
           dump_v2c=None, dump_cross_inv=0, dump_cross_perid=0, dump_cross=True,
           status_after=1.0, chg_tx=None, wit=None, outcomes=(0, 0)):
    """A synthetic record: the identifier alone for pre_s, then the filler
    starts and runs LEAD_S before the run window, which holds n_run frames.
    A status block mid-run with no LOSS block, and one status_after s after
    the last identifier frame (None: none), with a LOSS block whose charger
    tx line reads chg_tx = (abandoned, delivered-late) when given; wit: the
    stored witness entries' outcomes; outcomes: the dump's OUTCOMES line's
    (late, failed), None for no line.
    -> veh, chg, serial, dump, t_pre0, t_pre1, t_id0, t_id1."""
    t_pre0 = 100.0
    t_pre1 = t_pre0 + pre_s
    t_id0 = t_pre1 + LEAD_S
    veh, chg, times = [], [], []
    t = t_pre0
    k = 0
    in_run = 0
    while True:
        if t < t_pre1:
            g = pre_jitter(k) if pre_jitter else 0.0005
        elif t < t_id0:
            g = 0.0005
        else:
            g = run_jitter(k) if run_jitter else run_gap
        times.append(t)
        if t >= t_id0:
            in_run += 1
            if in_run >= n_run:
                break
        t += g
        k += 1
    t_id1 = times[-1]
    for k, tt in enumerate(times):
        h = "%02x%02x%02x" % ((k >> 16) & 255, (k >> 8) & 255, k & 255)
        veh.append((tt, tt, ID, True, dlc,
                    h + ("00" * (dlc - 3) if dlc > 3 else "")))
    period = burst / filler_rate
    t = t_pre1
    nb = 0
    while t < t_id1 + 1.0:
        for j in range(burst):
            tt = t + j * 0.0003
            if split_every and nb % split_every == 0 and j >= 5:
                tt += 0.002                       # a burst split 5 + 3
            chg.append((tt, tt, FILLER, True, 8, "00" * 8, False))
            veh.append((tt + 0.0001, tt + 0.0001, FILLER, True, 8, "00" * 8))
        t += period
        nb += 1
    order = list(range(len(times)))
    if swap is not None:
        order[swap], order[swap + 1] = order[swap + 1], order[swap]
    if drop is not None:
        order.remove(drop)
    if dupe is not None:
        order.insert(dupe + 1, dupe)
    for k in order:
        h = "%02x%02x%02x" % ((k >> 16) & 255, (k >> 8) & 255, k & 255)
        chg.append((times[k] + 0.001, times[k] + 0.001, ID, True, 3, h, True))
    tt = t_pre1 + 0.2
    while tt < t_id1 + 1.0:
        veh.append((tt, tt, 0x7F4, False, 8, "04090100c0ff0000"))
        tt += 1.0
    serial = []
    if v2c_before is not None:
        serial.append((t_pre0 - 3.0, "t=15s state=PASSTHROUGH vmax=0mV "
                       "chgmax=0cA ibat=0cA soc=0.0%% chg=0 | v2c=%d c2v=0 "
                       "mod=0 synth=0" % v2c_before))
    if w_rel is not None:
        serial.append((t_pre0 + w_rel, "# W SENT at the start"))
    serial.append((t_pre1 + 0.01, "vehicle port -> normal (300 us)"))
    if listen_at is not None:
        serial.append((t_id0 + listen_at,
                       "vehicle port -> LISTEN-ONLY (300 us)"))
    serial.extend(_status_block(t_id0 + 5.0, 30, None))
    if status_after is not None:
        serial.extend(_status_block(t_id1 + status_after, 45, chg_tx))
    dump = ["RECONCILE: completions=%d forwarded(v2c)=%d %s"
            % (n_run, n_run if dump_v2c is None else dump_v2c, dump_rec),
            "ORDER (whole run): inversions=%d maxDisplacement=%d "
            "perIdInversions=%d idsTracked=2 idTableOverflow=0%s"
            % (dump_load_inv, min(dump_load_inv, 1), dump_inv,
               (" crossInversions=%d crossMaxDisplacement=%d "
                "crossPerIdInversions=%d" % (dump_cross_inv, min(dump_cross_inv, 1),
                                             dump_cross_perid))
               if dump_cross else "")]
    if dump_hold is not None:
        # a board from before mcp2515_port M7 (2026.12.07.3)
        dump.append("HOLD: deferrals(passes)=%d" % dump_hold)
    if outcomes is not None:
        dump.append("  OUTCOMES (whole run): late=%d failed=%d unexplained=0" % outcomes)
    dump.append("seq,buf,id,ext,pass,outcome")
    for k, o in enumerate(wit or "CCCC"):
        dump.append("%d,%d,18FFDEC0,1,%d,%s" % (k, 2 - k % 3, 100 + k, o))
    return veh, chg, serial, dump, t_pre0, t_pre1, t_id0, t_id1


def _status_block(t, t_s, chg_tx):
    """The board's status block at host t, as the witness build prints it
    (bench_m7_98ef6c4c), with a LOSS block when chg_tx = (abandoned,
    delivered-late) is given, then a diag line."""
    b = [(t, "t=%ds state=MONITOR     vmax=3325mV chgmax=27100cA ibat=-318cA "
             "soc=83.0%% chg=12 | v2c=4198 c2v=59 mod=0 synth=0" % t_s),
         (t, "  MODE veh=normal core wants normal | switches=2 refused=0 "
             "suppressed=0 | held bridged=0 own=0 fallbacks=0 | round=4/4 in 825us")]
    if chg_tx is not None:
        b += [(t, "  LOSS veh(rx=0 tx=0 err=0 off=0 peak=2) chg(rx=0 tx=0 err=0 "
                  "off=0 ring=0/0) bridge=0 emit=0"),
              (t, "       bridged frames that missed the vehicle: 0 (clears "
                  "bridge_ok for that interval)"),
              (t, "       charger tx: abandoned=%d aged=0 queue-full=0 "
                  "delivered-late=%d" % chg_tx)]
    b.append((t + 0.0001, "diag st=MONITOR trip=0 flags=0xcf ilim=- vmax=3325 "
                          "txf=0 silent=0 build=2881b1d6 schema=5"))
    return b


SPIN_FRAMES = 4000                   # 8 bytes each: 32,000 bytes, under a pipe's 64 KiB


def drain_spin_self_test(check, spin_s=1.0):
    """The PCAN sender's drain keeps reading while this process spins with
    the interpreter lock held, as bench_offer's wait does at 2,000 fps (the
    charge-interposer reviewer's item 2, 2026-12-02). The stand-in bus reads
    8-byte records from a pipe, pre-filled with SPIN_FRAMES; its recv waits
    in select and reads with os.read, both of which release the lock, as
    the PCAN's recv does. After spin_s of spinning, at most a tenth may be
    left unread. A drain thread in this process reads one record per
    switch interval or slower, so nearly all are left."""
    import fcntl
    import select
    import termios
    import can
    import reader_death
    r, w = os.pipe()
    try:
        os.write(w, bytes(8 * SPIN_FRAMES))

        class PipeBus(object):
            def recv(self, timeout=None):
                if not select.select([r], [], [], timeout or 0.0)[0]:
                    return None
                os.read(r, 8)
                return can.Message(arbitration_id=ID, is_extended_id=True, data=b"")
        rd = start_drain(PipeBus())
        t_end = time.perf_counter() + spin_s
        while time.perf_counter() < t_end:
            pass
        n = bytearray(4)
        fcntl.ioctl(r, termios.FIONREAD, n)
        left = int.from_bytes(n, sys.byteorder) // 8
        death = end_drain(rd)
        check(left <= SPIN_FRAMES // 10 and death.error is None,
              "the PCAN sender's drain beside a spinning offer: %d of %d records "
              "left unread after %.1f s, no error (%s)"
              % (left, SPIN_FRAMES, spin_s, death.error))
        RG = reader_death.rg()
        check(isinstance(rd, RG.ForkedReader),
              "the drain is a ForkedReader: %s" % type(rd).__name__)
        # a drain that does not start (no fork here): its VOID line, not a
        # silent drain
        saved = RG.ForkedReader.start

        def no_fork(self):
            raise RG.ReaderGuardError("ForkedReader needs fork (POSIX)")
        RG.ForkedReader.start = no_fork
        try:
            d0 = end_drain(start_drain(PipeBus()))
        finally:
            RG.ForkedReader.start = saved
        check(bool(d0.error) and "needs fork" in d0.error and d0.void_line()
              .startswith("VOID: the pcan sender's drain reader died"),
              "a drain that does not start gives its VOID line: %s"
              % (d0.void_line()[:80] if d0.error else None))
    finally:
        os.close(r)
        os.close(w)


def sender_drain_self_test(check):
    """proc_identifier in this process, its PCAN a stand-in for the bus
    opened with bus states reported (reader_death.report_bus): a drain that
    reads an overrun row puts its VOID line in the summary ("reader"), one
    that reads a state row and a frame does not (the reviewer's PCAN item 2,
    2026-11-20)."""
    import adapter_roles
    import reader_death
    import scratch_dir
    R = reader_death.report_rows()
    saved = adapter_roles.pcanfd_report
    d = scratch_dir.make("hold12-sender-drain")
    try:
        for lost in (True, False):
            src = [R["frame"], R["passive"]] + ([R["overrun"]] if lost else [])
            got = []
            buses = []

            def opener(*a, **k):
                got.append(k)
                buses.append(reader_death.report_bus(list(src)))
                return buses[-1]
            adapter_roles.pcanfd_report = opener

            class Go(object):
                """go: a short wait, so the drain's fork child has read the
                stand-in rows (it reads its own copy of them, so the
                parent's list never empties)."""

                def wait(self):
                    time.sleep(0.3)
            go, done = Go(), threading.Event()
            p = os.path.join(d, "sent_%s.json" % lost)
            proc_identifier(go, done, p, 0.3)
            s = json.load(open(p))
            if lost:
                check(done.is_set() and s.get("reader") and
                      s["reader"].startswith("VOID: the pcan sender's drain reader lost frames"),
                      "can-fail: the PCAN sender's drain reads an overrun row -> its VOID "
                      "line in the summary: %s" % s.get("reader"))
            else:
                check(s.get("reader") is None and s["sent"] > 0 and got == [{"auto_reset": True}],
                      "the PCAN sender (pcanfd_report, auto_reset) with a state row and a "
                      "frame: no VOID line, %d sent" % s["sent"])
                g = s["sender_gaps"]
                check(0.3 <= s["t1"] - s["t0"] < 0.31 and g.get("n") == s["sent"] - 1
                      and abs(g.get("median_ms", 0.0) - NOMINAL_GAP_MS) <= 0.05 * NOMINAL_GAP_MS
                      and s["errs"] == 0 and s["first_err"] is None,
                      "the PCAN sender on bench_offer for 0.3 s: its window %.4f s, "
                      "its sender gaps (%s, median %.3f ms) the offer's"
                      % (s["t1"] - s["t0"], g.get("n"), g.get("median_ms", 0.0)))
        # a sender running late (each send 2 ms, at 0.5 ms a frame): the
        # offer still ends at its time, so t1, the judged window's end,
        # does not move out to the schedule's last frame (the reviewer's
        # pace ruling, 2026-11-23)

        def late_opener(*a, **k):
            b = reader_death.report_bus([R["frame"]])

            def send(*a2, **k2):
                t = time.perf_counter() + 0.002
                while time.perf_counter() < t:
                    pass
            b.send = send
            buses.append(b)
            return b
        adapter_roles.pcanfd_report = late_opener
        go, done = Go(), threading.Event()
        p = os.path.join(d, "sent_late.json")
        proc_identifier(go, done, p, 0.3)
        s = json.load(open(p))
        check(s["t1"] - s["t0"] < 0.306 and s["sent"] < 200,
              "a PCAN sender running late (2 ms a send): its window ends at the "
              "offer's time, %.4f s, %d sent of the schedule's 600"
              % (s["t1"] - s["t0"], s["sent"]))
        import inspect
        for f in (proc_identifier, proc_identifier_kvaser):
            fs = inspect.getsource(f)
            check("off = bench_offer.offer(send, ID_RATE, seconds, seq_writer=seq_writer)"
                  "\n    t1 = time.perf_counter()" in fs
                  and "sender_gaps=gap_stats(off.sender_gaps_ms, NOMINAL_GAP_MS)" in fs
                  and 0 < fs.find("    bench_offer.rp()") < fs.find("    go.wait()"),
                  "%s: canbench loaded before go; the identifier offered by "
                  "bench_offer, t1 at its end, its sender gaps the offer's" % f.__name__)
        fs = inspect.getsource(proc_filler)
        check("bus = bcw.open_gs_usb()" in fs and
              "bench_offer.offer(send, FILLER_RATE, seconds, burst=FILLER_BURST)" in fs
              and 0 < fs.find("    bench_offer.rp()") < fs.find("    ready.set()"),
              "proc_filler: the Innomaker by bench_charger_witness's opener, canbench "
              "loaded before ready, the filler offered by bench_offer in bursts of %d"
              % FILLER_BURST)
    finally:
        adapter_roles.pcanfd_report = saved
        scratch_dir.remove(d)


def self_test():
    fails = []

    def check(cond, what):
        print("  %s  %s" % ("ok  " if cond else "FAIL", what))
        if not cond:
            fails.append(what)

    def run(flight=False, **kw):
        veh, chg, serial, dump, a0, a1, t0, t1 = _synth(**kw)
        return judge(veh, chg, serial, [] if flight else dump, a0, a1, t0, t1,
                     flight=flight, t_fgo=a1)

    def has(lines, text):
        return any(text in x for x in lines)
    v, lines = run()
    check(v == "PASS", "the specified run, clean -> PASS")
    # the run's wire gaps reshaped by the bridged filler, as on the bench
    # (median ~0.43 ms, ~7 %% over 1 ms), the pre-phase steady: recorded only
    v, lines = run(run_jitter=lambda k: 0.0026 if k % 14 == 0 else 0.00035)
    check(v == "PASS" and has(lines, "recorded, not judged"),
          "the run's gaps reshaped by the bridged filler (the mean kept) are "
          "recorded, not judged -> PASS")
    v, lines = run(swap=20000)
    check(v == "FAIL" and has(lines, "out of sequence"),
          "can-fail: one swapped pair on the charger side -> FAIL")
    v, lines = run(drop=21000)
    check(v == "FAIL" and has(lines, "dropped in the run window"),
          "can-fail: one frame dropped in the run window -> FAIL")
    # drops outside the window (reviewer, 2026-10-16): 12001 is 0.5 ms after
    # the filler start (the switch loss), 15000 is in the lead, 1.5 s on;
    # the window opens at frame 18000
    v, lines = run(drop=12001)
    check(v == "PASS" and has(lines, "known 2.3 defect")
          and has(lines, "seq 12001, +0.0005 s"),
          "a frame lost at the switch is recorded as the known 2.3 defect "
          "with its seq and time, not judged -> PASS")
    v, lines = run(drop=15000)
    check(v == "PASS" and has(lines, "NOT at the switch")
          and has(lines, "seq 15000"),
          "a drop in the lead away from the switch is recorded as "
          "unexplained, not judged -> PASS")
    v, lines = run(drop=18000)
    check(v == "FAIL" and has(lines, "dropped in the run window, first seq "
                                     "18000"),
          "can-fail: the window's first frame dropped -> FAIL")
    # the board's record must cover the run on a fresh board (reviewer,
    # 2026-10-16), else RECONCILE/ORDER are VOID, not FAIL
    v, lines = run(w_rel=9.0)
    check(v == "VOID" and has(lines, "AFTER the identifier's first frame"),
          "can-fail: W sent mid-traffic (at the window open, as the first "
          "evidence run did) -> VOID")
    v, lines = run(w_rel=None)
    check(v == "VOID" and has(lines, "never reset"),
          "can-fail: no W mark -> VOID")
    v, lines = run(v2c_before=3075)
    check(v == "VOID" and has(lines, "not fresh"),
          "can-fail: the board forwarded frames before W (v2c=3075) -> VOID")
    # no status line before W (the port opened late in the board's 5 s
    # cycle, as on the 02:33 re-run): freshness from RECONCILE's v2c
    v, lines = run(v2c_before=None)
    check(v == "PASS" and has(lines, "fresh board: RECONCILE v2c="),
          "no status line before W: freshness shown by RECONCILE's v2c "
          "against the wire -> PASS")
    v, lines = run(v2c_before=None, dump_v2c=200000)
    check(v == "VOID" and has(lines, "exceeds") and has(lines, "not fresh"),
          "can-fail: no status line before W and RECONCILE v2c=200000 (since "
          "boot) above the wire's identifier count -> VOID")
    v, lines = run(dump_v2c=200000)
    check(v == "VOID" and has(lines, "exceeds"),
          "can-fail: a status line v2c=0 before W but RECONCILE v2c above "
          "the wire's identifier count -> VOID")
    v, lines = run(w_rel=9.0, flight=True)
    check(v == "PASS",
          "the flight image has no witness record: W's placement not judged "
          "-> PASS")
    v, lines = run(dupe=22000)
    check(v == "FAIL" and has(lines, "received twice"),
          "can-fail: one frame received twice -> FAIL")
    # mcp2515_port M7 (the charge-interposer reviewer's M7 item 2,
    # 2026-12-07): no HOLD line is judged; the whole-run ORDER inversions,
    # every identifier, are "frames out of load order" and must be 0
    v, lines = run()
    check(v == "PASS" and has(lines, "0 of 50400 completions out of load "
                                     "order") and has(lines, "no HOLD line"),
          "M7: no HOLD line, 0 of N out of load order recorded -> PASS")
    v, lines = run(dump_hold=0)
    check(v == "PASS" and has(lines, "HOLD: deferrals(passes)=0 (from before")
          and not has(lines, "never deferred"),
          "M7: a HOLD line of 0 from an older board is recorded, not judged "
          "-> PASS")
    # the charge-interposer reviewer's Q1 item 2 (2026-12-08): the
    # cross-pass figures judged, the in-pass ones recorded
    v, lines = run(dump_load_inv=4, dump_inv=2)
    check(v == "PASS" and has(lines, "recorded, not judged: in-pass inversions=4")
          and has(lines, "perIdInversions=2 (recorded)"),
          "Q1: in-pass inversions=4 and perIdInversions=2 with the cross-pass "
          "figures 0 are recorded, not judged -> PASS")
    v, lines = run(dump_cross_inv=1)
    check(v == "FAIL" and has(lines, "FAIL: the board's ORDER record shows 1 "
                                     "completions out of load order across "
                                     "service passes"),
          "can-fail: crossInversions=1, crossPerIdInversions 0 -> FAIL")
    v, lines = run(dump_cross_perid=1)
    check(v == "FAIL" and has(lines, "FAIL: the board's ORDER record shows "
                                     "crossPerIdInversions=1"),
          "can-fail: crossPerIdInversions=1 -> FAIL")
    v, lines = run(dump_cross=False)
    check(v == "FAIL" and has(lines, "absent: no cross-pass figures")
          and has(lines, "crossPerIdInversions=absent"),
          "can-fail: an ORDER line without the cross-pass figures (a board "
          "before mcp2515_port 2026.12.08) -> FAIL, not a silent pass")
    veh, chg, serial, dump, a0, a1, t0, t1 = _synth()
    dump = [x for x in dump if not x.startswith("ORDER")]
    v, lines = judge(veh, chg, serial, dump, a0, a1, t0, t1, t_fgo=a1)
    check(v == "FAIL" and has(lines, "absent: no cross-pass figures"),
          "can-fail: no ORDER line in the dump -> FAIL, not a silent pass")
    # the premise (the reviewer's Q1 item 3, 2026-12-08): no late or failed
    # send toward the charger, read from the dump's OUTCOMES line
    v, lines = run()
    check(v == "PASS" and has(lines, "OUTCOMES (whole run): late=0 failed=0")
          and has(lines, "recorded only: the status block 1.0 s after the last "
                         "frame toward the charger: no LOSS block"),
          "OUTCOMES late=0 failed=0, no stored L or F -> PASS; the status block "
          "after the run recorded")
    v, lines = run(outcomes=(1, 0))
    check(v == "VOID" and has(lines, "VOID: the board sent 1 frame(s) late and 0 failed"),
          "can-fail: OUTCOMES late=1 -> VOID with the counts")
    v, lines = run(outcomes=(0, 2))
    check(v == "VOID" and has(lines, "late and 2 failed (OUTCOMES)"),
          "can-fail: OUTCOMES failed=2 -> VOID with the counts")
    v, lines = run(outcomes=None)
    check(v == "VOID" and has(lines, "no OUTCOMES (whole run) line"),
          "can-fail: no OUTCOMES line in the dump -> VOID (not read)")
    v, lines = run(wit="CCLC")
    check(v == "VOID" and has(lines, "1 stored witness entries late (L) and 0"),
          "can-fail: a stored witness entry L -> VOID")
    v, lines = run(wit="CFCC")
    check(v == "VOID" and has(lines, "late (L) and 1 not sent (F)"),
          "can-fail: a stored witness entry F -> VOID")
    v, lines = run(chg_tx=(2, 3))
    check(v == "PASS" and has(lines, "recorded only: the status block")
          and has(lines, "charger tx: abandoned=2 aged=0 queue-full=0 delivered-late=3"),
          "the status block's charger tx line is recorded only: abandoned=2 "
          "delivered-late=3 with OUTCOMES 0 -> PASS (the reviewer: the LOSS "
          "block can fail open)")
    v, lines = run(status_after=None)
    check(v == "PASS" and has(lines, "no status block after the last frame"),
          "no status block after the run: recorded, not a VOID")
    v, lines = run(outcomes=(1, 0), dump_cross_inv=2)
    check(v == "VOID" and has(lines, "(not judged: the board's ORDER record shows 2"),
          "a cross-pass FAIL with a late send is VOID, the FAIL kept as not judged")
    v, lines = run(flight=True, outcomes=(1, 0))
    check(v == "PASS", "--flight: no dump, so no premise on late sends -> PASS")
    sb = status_block_after(_status_block(10.0, 5, (1, 2)) + [(11.0, "  LOSS stray")], 9.0)
    check(sb is not None and len(sb[1]) == 5 and sb[1][-1].strip().startswith("charger tx"),
          "status_block_after: the head line and its indented lines, up to the "
          "next unindented line")
    v, lines = run(dump_rec="MISMATCH")
    check(v == "FAIL" and has(lines, "RECONCILE"),
          "can-fail: RECONCILE MISMATCH -> FAIL")
    # the board's own wording (witness c3ecabc2, 2026-10-16 02:18), which the
    # first parser read as "absent"
    v, lines = run(dump_rec="*** MISMATCH -- entries below are NOT a "
                            "complete record ***")
    check(v == "FAIL" and has(lines, "RECONCILE not BALANCED (RECONCILE:")
          and not has(lines, "absent") and not has(lines, "NO RECONCILE"),
          "can-fail: the board's '*** MISMATCH' line is read as a MISMATCH, "
          "not as an absent line -> FAIL")
    v, lines = run(dump_inv=1)
    check(v == "PASS" and has(lines, "perIdInversions=1 (recorded)"),
          "Q1: the board's in-pass perIdInversions=1 is recorded, not judged "
          "-> PASS")
    v, lines = run(pre_jitter=lambda k: 0.0012 if k % 50 == 0 else 0.00049)
    check(v == "VOID" and has(lines, "not offered steadily"),
          "can-fail: the pre-phase with 2 %% of gaps at 1.2 ms (the mean "
          "kept) -> VOID")
    v, lines = run(pre_s=4.0)
    check(v == "VOID" and has(lines, "pre-phase") and has(lines, "under 5.0 s"),
          "can-fail: a pre-phase of 4 s -> VOID")
    v, lines = run(run_gap=1 / 1800.0)
    check(v == "VOID" and has(lines, "in the run, not within 5 %"),
          "can-fail: the identifier at 1,800 fps in the run -> VOID")
    v, lines = run(n_run=40000)
    check(v == "VOID" and has(lines, "under 50000"),
          "can-fail: 40,000 frames in the run -> VOID")
    v, lines = run(dlc=4)
    check(v == "VOID" and has(lines, "DLC"),
          "can-fail: identifier DLC 4 -> VOID")
    v, lines = run(filler_rate=900.0)
    check(v == "VOID" and has(lines, "filler mean"),
          "can-fail: the filler at 900 fps -> VOID")
    v, lines = run(burst=6)
    check(v == "VOID" and has(lines, "exactly 8, under 99"),
          "can-fail: the filler in bursts of 6 -> VOID")
    v, lines = run(split_every=50)
    check(v == "VOID" and has(lines, "exactly 8, under 99"),
          "can-fail: 2 %% of filler bursts split 5 + 3 -> VOID")
    v, lines = run(split_every=400)
    check(v == "PASS" and has(lines, "% exactly 8"),
          "1 burst in 400 split 5 + 3 (99.5 %% exactly 8) -> PASS, the split "
          "ones recorded; 1 in 200 gives 98.99 %% and is VOID (the boundary)")
    v, lines = run(split_every=200)
    check(v == "VOID", "...and 1 in 200 (98.99 %%) -> VOID")
    v, lines = run(listen_at=10.0)
    check(v == "VOID" and has(lines, "LISTEN-ONLY"),
          "can-fail: the port listen-only mid-run -> VOID")
    v, lines = run(flight=True, dump_hold=0)
    check(v == "PASS", "--flight: no dump read, order and drops only -> PASS")
    v, lines = run(flight=True, swap=5)
    check(v == "FAIL", "--flight can-fail: a swapped pair still FAILS")
    # the reviewer's E3 (2026-11-12): the Innomaker's stamp wraps inside a
    # filler burst in the run window; rows in arrival order (host time)
    veh, chg, serial, dump, a0, a1, t0, t1 = _synth()
    chg = sorted(chg, key=lambda r: r[1])
    fil = [i for i, r in enumerate(chg) if r[2] == FILLER and t0 <= r[1] <= t1]
    i = fil[len(fil) // 2]
    while chg[i + 1][0] - chg[i][0] > 0.001 or chg[i + 1][2] != FILLER:
        i += 1                                    # two frames of one burst
    wrap = 2 ** 32 / 1e6
    off = wrap - (chg[i][0] + chg[i + 1][0]) / 2.0
    shifted = [(r[0] + off,) + tuple(r[1:]) for r in chg]
    wrapped = [((r[0] + off) % wrap,) + tuple(r[1:]) for r in chg]
    fe_s, fe_w = filler_echoes(shifted, t0, t1), filler_echoes(wrapped, t0, t1)
    span = fe_w[-1] - fe_w[0]
    check(len(fe_w) == len(fe_s) and all(abs(a - b) < 1e-6 for a, b in zip(fe_s, fe_w))
          and span < t1 - t0 + 0.01,
          "a planted wrap inside a filler burst: the echoes, unwrapped, are the "
          "unwrapped run's (%d frames over %.3f s)" % (len(fe_w), span))
    v, lines = judge(veh, wrapped, serial, dump, a0, a1, t0, t1, t_fgo=a1)
    check(v == "PASS", "... and the run across the wrap still judges PASS -> %s" % v)
    # 2026-11-13, the reviewer's D1: the Kvaser sends, the PCAN witnesses;
    # a PCAN that lost frames voids the run; a kvaser TX stall voids it
    planted = ("2026-11-13T12:00:01.0-08:00 madhouse-debian kernel: pcan32: PCAN-USB FD "
               "CAN1: msg[type=1 id=18ffdec0h l=3] lost: err -28 rxqsize=2000\n"
               "2026-11-13T12:00:01.5-08:00 madhouse-debian kernel: usb 1-3.2.1: error -71\n")
    import rx_proc
    wv = rx_proc.witness_void("pcan", {"opened": True, "rows": [], "recv_errors": []},
                              0, 1, lambda s, u: planted)
    veh, chg, serial, dump, a0, a1, t0, t1 = _synth()
    v, lines = judge(veh, chg, serial, dump, a0, a1, t0, t1, t_fgo=a1, witness_void=wv)
    check(v == "VOID" and has(lines, "lost-frame line") and has(lines, "error -71"),
          "can-fail: the PCAN witness lost frames (a planted kernel 'lost' line) -> VOID, "
          "the kernel's lines named, whatever else the run shows")
    v, lines = judge(veh, chg, serial, dump, a0, a1, t0, t1, t_fgo=a1,
                     witness_void="VOID: the pcan reader: 1 recv error(s), first QOVERRUN")
    check(v == "VOID" and has(lines, "QOVERRUN"), "can-fail: a PCAN queue overrun -> VOID")
    v, lines = judge(veh[:1], chg, serial, dump, a0, a1, t0, t1, t_fgo=a1, witness_void=wv)
    check(v == "VOID" and has(lines, "lost-frame line"),
          "...the witness's loss named even when the identifier was not seen")
    clean = dict(sent=52000, send_calls=52000, unechoed=0, stall=None)
    check(sender_void(clean, 0, 1, lambda s, u: "") is None,
          "sender: every send echoed, no stall -> judged")
    sv = sender_void(dict(clean, sent=31000, stall="kvaser TX stall: no own echo 101 ms "
                          "after send returned", stall_epoch=1794590000.25), 0, 1,
                     lambda s, u: planted)
    check(sv is not None and sv.startswith("VOID: kvaser TX stall: no own echo")
          and "error -71" in sv,
          "can-fail: a kvaser TX stall in the sender -> a VOID line with the kernel's lines")
    sv = sender_void(dict(clean, unechoed=2), 0, 1, lambda s, u: "")
    check(sv is not None and "no own echo" in sv, "sends never echoed -> VOID")
    import inspect
    src = inspect.getsource(run_bench)
    check("target=proc_identifier_kvaser" in src and "\"open_pcan\", {\"acks\": True}" in src
          and "witness_void=wv" in src and "sender_void(" in src,
          "run_bench: the Kvaser's process sends, the PCAN (normal) witnesses in its own "
          "process, and both voids reach the verdict")
    # 2026-11-23, the reviewer's sweep ruling on premise failures
    pl = premise_line("the X2's port COM9 did not open (OSError: no port)")
    check(pl.startswith("VOID: the X2's port COM9") and pl.endswith("not run"),
          "premise_line: a VOID line -> %s" % pl)
    i_hp = src.find("        hp = U.HostPort(a.port, base + \"_serial.txt\")\n"
                    "    except Exception as e:")
    i_fr = src.find("    if not fready.wait(30):")
    check(i_hp > 0 and i_fr > 0 and src.count("log(premise_line(") == 2
          and src.find("log(premise_line(", i_fr) > i_fr
          and src.find("return 1", i_fr) < src.find("time.sleep(1.0)", i_fr),
          "run_bench: the X2's port not opening, and the filler's process not ready "
          "(its Innomaker), each a VOID line and not run")

    # the charge-interposer reviewer's Q2 (2026-11-20): the Kvaser sender
    # reads its socket after every send, a refused one too, and takes no
    # error frames
    class _KW(object):
        def __init__(self, refuse=None, stall_poll=False):
            self.refuse, self.stall_poll, self.sends, self.polls = refuse, stall_poll, 0, 0

        def send(self, msg, timeout=None):
            self.sends += 1
            if self.refuse is not None:
                raise self.refuse

        def poll(self, timeout=0.0):
            self.polls += 1
            if self.stall_poll:
                raise kvaser_link.Stall("kvaser TX stall: no own echo 101 ms", 1.0)
    st_k = []
    kw = _KW()
    kvaser_send(kw, None, st_k)
    check((kw.sends, kw.polls, st_k) == (1, 1, []),
          "kvaser_send: a send, then the echoes read -> %s" % ((kw.sends, kw.polls),))
    kw = _KW(refuse=RuntimeError("Transmit buffer full"))
    try:
        kvaser_send(kw, None, st_k)
        raised = False
    except RuntimeError:
        raised = True
    check(raised and kw.polls == 1 and st_k == [],
          "kvaser_send: a refused send (buffer full) still reads the socket, then is "
          "raised to the pacer -> raised %s, polls %d" % (raised, kw.polls))
    kw = _KW(refuse=kvaser_link.Stall("kvaser TX stall: ENOBUFS", 1.0))
    kvaser_send(kw, None, st_k)
    kw2 = _KW()
    kvaser_send(kw2, None, st_k)
    check(len(st_k) == 1 and kw2.sends == 0,
          "kvaser_send: a stall kept, and no send after it -> %d stall(s), %d send(s)"
          % (len(st_k), kw2.sends))
    st_p = []
    kw = _KW(refuse=RuntimeError("Transmit buffer full"), stall_poll=True)
    try:
        kvaser_send(kw, None, st_p)
    except RuntimeError:
        pass
    check(len(st_p) == 1,
          "kvaser_send: the read after a refused send finds the bound passed -> the stall "
          "kept (%d)" % len(st_p))
    check("kvaser_link.open_bus(receive_own_messages=True, error_frames=False)"
          in inspect.getsource(proc_identifier_kvaser)
          and "kvaser_send(watch, msg, stall)" in inspect.getsource(proc_identifier_kvaser),
          "the Kvaser sender takes no error frames and sends through kvaser_send (Q2)")
    gate_self_test(check)
    sender_drain_self_test(check)
    drain_spin_self_test(check)
    # 2026-11-23, the reviewer's reader_guard ruling: drain=False, explicit
    import reader_death
    reader_death.drain_check(__file__, check)
    print("\nbench_hold12 self-test: %s"
          % ("all checks OK" if not fails else "%d FAILED" % len(fails)))
    return 1 if fails else 0


# --- the bench --------------------------------------------------------------------

def above_normal():
    """This process to ABOVE_NORMAL on Windows (as run_scenario's sims),
    read back; -> the class or None."""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.windll.kernel32
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    k32.SetPriorityClass.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    k32.GetPriorityClass.argtypes = (wintypes.HANDLE,)
    k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    h = k32.OpenProcess(0x0200 | 0x0400, False, os.getpid())
    if not h:
        return None
    try:
        k32.SetPriorityClass(h, 0x8000)
        return int(k32.GetPriorityClass(h))
    finally:
        k32.CloseHandle(h)


def gap_stats(gaps_ms, nominal_ms):
    """Sender-side gaps (pacer, ms) -> dict, for the record only."""
    g = list(gaps_ms[1:])
    if not g:
        return {}
    return dict(n=len(g), median_ms=statistics.median(g), p99_ms=pct(g, 0.99),
                max_ms=max(g), under_2x=sum(1 for x in g if x < 2 * nominal_ms)
                / float(len(g)))


DRAIN_NAME = "pcan sender's drain"


def start_drain(bus):
    """The PCAN sender's drain, started: can-tools'
    canbench.reader_guard.ForkedReader over `bus`, drain=False, its rows
    screened in the child and dropped. -> the reader. A reader that does
    not start has the exception in its record, so end_drain gives its VOID
    line. The child has its own interpreter lock (the charge-interposer
    reviewer's item 2, 2026-12-02). The drain was a thread of the sender's
    process, and at 2,000 fps bench_offer's wait always spins (each pass is
    0.5 ms apart, under its 2 ms spin), holding the lock: the thread then
    read about one frame per switch interval (5 ms). In bench_item3_66b97fdd
    and bench_item3b_66b97fdd the PCAN driver's receive queue (2,000 frames)
    overflowed 9-12 s into the run (kernel "lost: err -28"), the drain read
    the overrun row, and switch-loss was VOID both times with a clean
    resource record. The parent must not read `bus` while the child runs;
    it only sends."""
    import reader_death
    rd = reader_death.rg().ForkedReader(DRAIN_NAME, bus, on_row=lambda m: None,
                                        read_s=0.05, drain=False)
    try:
        rd.start()
    except Exception as exc:                               # noqa: BLE001
        rd.record.record(exc)
    return rd


def end_drain(rd, timeout=2.0):
    """Stop the drain and wait for its child's end message (up to timeout
    s; a child still running then is killed and recorded as hung). -> its
    record as a reader_death.Death, so .error and .void_line() give the
    summary's "reader"."""
    import reader_death
    rd.stop()
    rd.join(timeout)
    return reader_death.death_of(rd.record)


def proc_identifier(go, done, out_path, seconds):
    """The PCAN sends the identifier, paced, when `go` is set. Its drain
    reads under reader_death's guard, the PCAN opened with bus states
    reported (adapter_roles.pcanfd_report) and what it reads screened
    (reader_death.screen), the charge-interposer reviewer's PCAN item 2,
    2026-11-20: python-can's raise ("The CAN controller was read too late")
    ended this drain in run 40e6. A drain that died or read a row reporting
    frames lost is written to the summary as "reader", its VOID line, and
    the caller's run is VOID (bench_switch_loss). Since 2026-11-23 (the
    reviewer's reader_guard ruling) the drain is can-tools'
    canbench.reader_guard.read_loop (that guard and screen), drain=False:
    it stops at the first read after stop, as before. The offer is
    bench_offer's (can-tools' pace, ended by time at t0 + seconds, since
    2026-11-23: the reviewer's pace ruling), so t1, the judged run window's
    end, is where it was with bench_pacer however late the sends run.
    From 2026-12-02 the drain reads in a fork child (start_drain), not in a
    thread of this process."""
    import can
    import adapter_roles
    import bench_offer
    prio = above_normal()
    # role pcanfd (shared/bench SPEC section 8, 2026-11-18)
    bus = adapter_roles.pcanfd_report(BITRATE, auto_reset=True)
    buf = bytearray(3)
    msg = can.Message(arbitration_id=ID, is_extended_id=True, data=buf)

    def seq_writer(k):
        msg.data = bytearray(((k >> 16) & 255, (k >> 8) & 255, k & 255))

    def send():
        bus.send(msg, timeout=0.05)
    rd = start_drain(bus)            # forked before any thread of this process
    bench_offer.rp()                 # canbench loaded before go, not in the offer
    go.wait()
    t0 = time.perf_counter()
    off = bench_offer.offer(send, ID_RATE, seconds, seq_writer=seq_writer)
    t1 = time.perf_counter()
    death = end_drain(rd)
    json.dump(dict(sent=off.sent, errs=off.errs, first_err=off.first_err,
                   t0=t0, t1=t1, max_lag_ms=off.max_lag_ms, priority=prio,
                   sender_gaps=gap_stats(off.sender_gaps_ms, NOMINAL_GAP_MS),
                   reader=death.void_line() if death.error else None),
              open(out_path, "w"))
    bus.shutdown()
    done.set()


def kvaser_send(watch, msg, stall):
    """One identifier send on the Kvaser's EchoWatch (proc_identifier_kvaser),
    then a read of the echoes waiting. A refused send that is not a stall
    (python-can's "Transmit buffer full") is raised on to the pacer, which
    counts it, but the socket is read first: a sender that skips its reads
    while its sends are refused can find its receive queue full and lose its
    own echoes, as bench_vport's node did in run 40e6 (the charge-interposer
    reviewer's Q2, 2026-11-20). A kvaser TX stall is kept in `stall`, and no
    send is made after one: the pacer runs out its time."""
    if stall:
        return

    def read():
        try:
            watch.poll(0.0)
        except kvaser_link.Stall as st:
            stall.append(st)
    try:
        watch.send(msg, timeout=0.05)
    except kvaser_link.Stall as st:
        stall.append(st)
        return
    except Exception:                                      # noqa: BLE001
        read()                       # a refused send still reads the socket
        raise
    read()


def proc_identifier_kvaser(go, done, out_path, seconds):
    """The Kvaser sends the identifier, paced, when `go` is set (the
    reviewer's D1, 2026-11-13; bench_switch_loss keeps proc_identifier, the
    PCAN, under D4). netdev kvaser on kvaser_usb, its echoes kept: each send
    is followed by a read of the echoes waiting (kvaser_link.EchoWatch), so
    the SENT COUNT is the own echoes that arrived, and a kvaser TX stall
    (ENOBUFS, or an echo later than 100 ms) stops the offer and is written
    to the summary: the run is VOID. M4, the basis (2026-11-13 run 2): 60 s
    at 2,000 fps from this host, 120,001 of 120,001 echoed and witnessed,
    echo after the send call 0.865 ms median, 1.55 ms max. The offer is
    bench_offer's, ended by time (2026-11-23, the reviewer's pace ruling)."""
    import can
    import bench_offer
    prio = above_normal()
    # no error frames: nothing here reads them (the EchoWatch has no on_rx),
    # and with nothing acknowledging they fill the receive queue, where an
    # echo is then lost (the charge-interposer reviewer's Q2, 2026-11-20)
    bus = kvaser_link.open_bus(receive_own_messages=True, error_frames=False)
    watch = kvaser_link.EchoWatch(bus)
    stall = []
    msg = can.Message(arbitration_id=ID, is_extended_id=True, data=bytearray(3))

    def seq_writer(k):
        msg.data = bytearray(((k >> 16) & 255, (k >> 8) & 255, k & 255))

    def send():
        kvaser_send(watch, msg, stall)
    bench_offer.rp()                 # canbench loaded before go, not in the offer
    go.wait()
    t0 = time.perf_counter()
    off = bench_offer.offer(send, ID_RATE, seconds, seq_writer=seq_writer)
    t1 = time.perf_counter()
    if not stall:
        try:
            watch.finish()
        except kvaser_link.Stall as st:
            stall.append(st)
    st = stall[0] if stall else None
    json.dump(dict(sent=watch.echoed, send_calls=watch.calls, unechoed=len(watch.pending),
                   errs=off.errs, first_err=off.first_err, t0=t0, t1=t1,
                   max_lag_ms=off.max_lag_ms, priority=prio,
                   stall=str(st) if st else None,
                   stall_epoch=kvaser_link.epoch_of(st.t) if st else None,
                   sender_gaps=gap_stats(off.sender_gaps_ms, NOMINAL_GAP_MS)),
              open(out_path, "w"))
    bus.shutdown()
    done.set()


def premise_line(why):
    """A premise of the run not met (the X2's port, or the filler's process
    with its Innomaker, not ready) as a VOID line, which script_judge reads
    (2026-11-23, the reviewer's sweep ruling: a premise failure prints a
    VOID line rather than a bare non-zero exit; before, a traceback)."""
    return "VOID: %s: spec 12 entry 2 not run" % why


def sender_void(sent, t0, t1, journal=None):
    """The identifier sender's summary -> the VOID line for a kvaser TX
    stall, or for sends whose own echo never came (the sent count is the
    echoes), with the kernel's USB/CAN lines; else None."""
    if sent.get("stall"):
        why = "%s at %s" % (sent["stall"], kvaser_link.clock_text(sent["stall_epoch"])
                            if sent.get("stall_epoch") else "?")
    elif sent.get("unechoed"):
        why = ("kvaser TX stall: %d identifier send(s) with no own echo at the end"
               % sent["unechoed"])
    else:
        return None
    return kvaser_link.void_line(why, t0, t1, journal)


def proc_filler(fgo, ready, rows_path, seconds):
    """The Innomaker sends the filler and logs everything it receives on
    the same handle: its echoes (the filler's wire witness) and the
    forwarded identifier. The Innomaker is opened by bench_charger_witness's
    open_gs_usb (role canchg; bench_rate_feasibility's, the same opener,
    until 2026-11-23), and the offer is bench_offer's, ended by time."""
    import bench_charger_witness as bcw
    import bench_offer
    import can
    prio = above_normal()
    bus = bcw.open_gs_usb()
    rows = []
    lock = threading.Lock()
    halt = threading.Event()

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
    msg = can.Message(arbitration_id=FILLER, is_extended_id=True,
                      data=bytearray(8))

    def send():
        bus.send(msg, timeout=0.05)
    # canbench loaded before ready (its first load takes about 0.2 s), so the
    # filler starts at fgo, as with bench_pacer
    bench_offer.rp()
    ready.set()
    fgo.wait()
    off = bench_offer.offer(send, FILLER_RATE, seconds, burst=FILLER_BURST)
    time.sleep(0.5)
    halt.set()
    th.join(timeout=2.0)
    with open(rows_path, "w") as f:
        f.write("# t_dev\tt_host\tid\text\tdlc\thex\tis_rx; filler sent=%d "
                "errs=%d first_err=%s priority=%s max_lag_ms=%.2f\n"
                % (off.sent, off.errs, off.first_err, prio, off.max_lag_ms))
        for r in rows:
            f.write("%.6f\t%.6f\t%X\t%d\t%d\t%s\t%d\n"
                    % (r[0], r[1], r[2], r[3], r[4], r[5], r[6]))
    bus.shutdown()


def read_rows(path, chg=False):
    out = []
    for ln in open(path):
        if ln.startswith("#"):
            continue
        p = ln.rstrip("\n").split("\t")
        r = (float(p[0]), float(p[1]), int(p[2], 16), p[3] == "1", int(p[4]),
             p[5])
        out.append(r + ((p[6] == "1",) if chg else ()))
    return out


WINDOWS_RE = re.compile(r"windows \(host perf s\): pre-phase ([\d.]+)-([\d.]+), "
                        r"filler start ([\d.]+), run ([\d.]+)-([\d.]+)")


def rejudge(base, flight, out_path):
    """Judge a saved run again from its files (<base>_vehicle_rows.txt,
    _charger_rows.txt, _serial.txt and the windows line of <base>.txt), with
    the current judge. Agreement check: the charger-side counts line must be
    the same as the original run printed, else the files were not re-read
    as the run read them (exit 3)."""
    orig = open(base + ".txt", encoding="utf-8").read()
    m = WINDOWS_RE.search(orig)
    if not m:
        print("TEST FAULT: no windows line in %s.txt" % base)
        return 3
    t_pre0, t_pre1, t_fgo, t_id0, t_id1 = [float(x) for x in m.groups()]
    veh = read_rows(base + "_vehicle_rows.txt")
    chg = read_rows(base + "_charger_rows.txt", chg=True)
    serial = []
    for ln in open(base + "_serial.txt", encoding="utf-8", errors="replace"):
        h, _, s = ln.rstrip("\n").partition("\t")
        try:
            serial.append((float(h), s))
        except ValueError:
            continue
    dump = []
    if not flight:
        k = [i for i, (h, s) in enumerate(serial)
             if "completion-order dump" in s]
        dump = [s for h, s in serial[k[0]:]] if k else []
    v, lines = judge(veh, chg, serial, dump, t_pre0, t_pre1, t_id0, t_id1,
                     flight=flight, t_fgo=t_fgo)
    out = open(out_path, "w", encoding="utf-8")

    def log(s):
        print(s)
        out.write(s + "\n")
    log("RE-JUDGED %s from its saved files with the current judge "
        "(windows: pre-phase %.3f-%.3f, filler start %.3f, run %.3f-%.3f)"
        % (base.replace("\\", "/").split("/")[-1], t_pre0, t_pre1, t_fgo,
           t_id0, t_id1))
    cnt = [x for x in lines if x.startswith("identifier on the charger side")]
    same = bool(cnt) and ("  " + cnt[0]) in orig
    log("agreement with the original run's charger-side counts: %s"
        % ("SAME" if same else "DIFFERENT -- TEST FAULT"))
    for s in lines:
        log("  " + s)
    log("12 entry 2 (%s), re-judged: %s"
        % ("flight image" if flight else "witness build", v))
    out.close()
    if not same:
        return 3
    return 0 if v == "PASS" else 1


def run_bench(a):
    import can
    import bench_usb_host as U
    above_normal()
    base = os.path.splitext(a.out)[0]
    out = open(a.out, "w", encoding="utf-8")

    def log(s):
        print(s)
        out.write(s + "\n")
        out.flush()
    log("run at %s; %s image; identifier 0x%08X DLC 3 at %.0f fps: %.0f s "
        "alone (the pre-phase), then the filler 0x%08X DLC 8 in bursts of %d "
        "at %.0f fps, %.0f s lead, then a %.0f s run window"
        % (datetime.datetime.now().isoformat(),
           "FLIGHT (truck)" if a.flight else "WITNESS", ID, ID_RATE, PRE_S,
           FILLER, FILLER_BURST, FILLER_RATE, LEAD_S, ID_SECONDS))
    try:
        hp = U.HostPort(a.port, base + "_serial.txt")
    except Exception as e:                                 # noqa: BLE001
        log(premise_line("the X2's port %s did not open (%s: %s)"
                         % (a.port, type(e).__name__, e)))
        log("12 entry 2 (%s): VOID" % ("flight image" if a.flight else "witness build"))
        out.close()
        return 1
    if not a.flight:
        port = {"hp": hp, "i": 0}

        def status_v2c(timeout):
            end = time.perf_counter() + timeout
            while True:
                st = port["hp"].stamped
                while port["i"] < len(st):
                    m = V2C_RE.search(st[port["i"]][1])
                    port["i"] += 1
                    if m:
                        return int(m.group(1))
                if time.perf_counter() >= end:
                    return None
                time.sleep(0.05)

        def reset():
            # the chip resets and its USB-Serial-JTAG port re-enumerates:
            # closed, then reopened by name (lines low: no second reset)
            old = port["hp"]
            old.hard_reset()
            try:
                old.close()
            except Exception as exc:               # noqa: BLE001
                log("  (the old port's close: %s)" % exc)
            end = time.perf_counter() + RESET_WAIT_S
            while time.perf_counter() < end:
                try:
                    port["hp"], port["i"] = U.HostPort(
                        a.port, base + "_serial.txt"), 0
                    port["hp"].mark("PORT REOPENED after the reset")
                    return
                except Exception:                  # noqa: BLE001
                    time.sleep(0.1)
            log("  the port did not come back within %.0f s of the reset"
                % RESET_WAIT_S)
        fresh, glines = fresh_gate(status_v2c, reset, time.perf_counter)
        hp = port["hp"]
        for s in glines:
            log(s)
        if not fresh:
            try:
                hp.close()
            except Exception:                      # noqa: BLE001
                pass
            log("12 entry 2 (witness build): VOID")
            out.close()
            return 1
    # D1 (the reviewer, 2026-11-13): the Kvaser sends the identifier (its
    # link up and read back first, an ACK check), the PCAN witnesses the
    # vehicle wire in NORMAL mode (it acknowledges the identifier while the
    # port is listen-only) from a reader process of its own (M6)
    import rx_proc
    t_ep0 = time.time()
    try:
        log(kvaser_link.set_link(True))
    except kvaser_link.LinkError as e:
        log(kvaser_link.link_void(e, t_ep0, time.time()))
        hp.close()
        log("12 entry 2 (%s): VOID" % ("flight image" if a.flight else "witness build"))
        out.close()
        return 1
    pcr = rx_proc.ProcReader("bench_usb_host", "open_pcan", {"acks": True}, name="pcan")
    pcr.wait_ready()
    ctx = mp.get_context("spawn")
    go, done = ctx.Event(), ctx.Event()
    fgo, fready = ctx.Event(), ctx.Event()
    fstop = fgo
    pf = ctx.Process(target=proc_filler, args=(
        fgo, fready, base + "_charger_rows.txt",
        LEAD_S + ID_SECONDS + TAIL_S + 2.0))
    pv = ctx.Process(target=proc_identifier_kvaser, args=(
        go, done, base + "_identifier_sent.json",
        PRE_S + LEAD_S + ID_SECONDS))
    pf.start()
    pv.start()
    if not fready.wait(30):
        # the filler's process never reached its offer: its Innomaker did
        # not open, or it died starting (a premise, not a result)
        log(premise_line("the filler's process was not ready within 30 s (its "
                         "Innomaker, role canchg, did not open, or it died "
                         "starting; exit code %s)" % pf.exitcode))
        for p in (pf, pv):
            p.terminate()
            p.join(10)
        pcr.finish()
        hp.close()
        log("12 entry 2 (%s): VOID" % ("flight image" if a.flight else "witness build"))
        out.close()
        return 1
    time.sleep(1.0)
    if not a.flight:
        # W before the identifier (reviewer, 2026-10-16; diag1's placement):
        # the board's record covers the whole run, so RECONCILE's v2c (since
        # boot) and completions (since W) agree on a fresh board. Sent at the
        # window open, mid-traffic, they mismatch by construction.
        hp.ser.write(b"W")
        hp.ser.flush()
        hp.mark("W SENT at the start (witness window reset)")
        time.sleep(0.3)
    go.set()                         # the identifier, alone: the pre-phase
    time.sleep(PRE_S)
    t_fgo = time.perf_counter()
    hp.mark("FILLER START")
    fgo.set()                        # the filler; the port goes normal
    time.sleep(LEAD_S)
    t_id0 = time.perf_counter()
    done.wait(PRE_S + LEAD_S + ID_SECONDS + 30)
    try:
        sent = json.load(open(base + "_identifier_sent.json"))
    except (OSError, ValueError) as exc:
        log("TEST FAULT: the identifier process left no summary (%s); "
            "no verdict" % exc)
        fstop.set()
        pf.join(LEAD_S + ID_SECONDS + TAIL_S + 30)
        pv.join(10)
        pcr.finish()
        hp.close()
        out.close()
        return 3
    t_pre0, t_pre1, t_id1 = sent["t0"] + 0.2, t_fgo - 0.05, sent["t1"]
    time.sleep(1.0)
    dump = []
    if not a.flight:
        n0 = len(hp.stamped)
        hp.ser.write(b"w")
        hp.ser.flush()
        time.sleep(3.0)
        dump = [s for h, s in hp.stamped[n0:]]
    pf.join(LEAD_S + ID_SECONDS + TAIL_S + 30)
    pv.join(10)
    pres = pcr.finish()
    veh = [tuple(r[:6]) for r in pres["rows"] if not r[7]]
    serial = list(hp.stamped)
    hp.close()
    with open(base + "_vehicle_rows.txt", "w") as f:
        f.write("# t_dev\tt_host\tid\text\tdlc\thex (PCAN, normal mode)\n")
        for r in veh:
            f.write("%.6f\t%.6f\t%X\t%d\t%d\t%s\n" % r)
    chg = read_rows(base + "_charger_rows.txt", chg=True)
    log("identifier sender (the Kvaser; sent = its own echoes): %s" % json.dumps(sent))
    sv = sender_void(sent, t_ep0, time.time())
    if sv:
        # a kvaser TX stall: not judged; the sender's process has closed
        # its socket, so the Kvaser is recovered here
        log(sv)
        log(kvaser_link.recover()[1])
        log("12 entry 2 (%s): VOID" % ("flight image" if a.flight else "witness build"))
        out.close()
        return 1
    wv = rx_proc.witness_void("pcan", pres, t_ep0, time.time())
    log("board dump (%d lines):" % len(dump))
    for s in dump[:12]:
        log("    | %s" % s)
    log("windows (host perf s): pre-phase %.3f-%.3f, filler start %.3f, run "
        "%.3f-%.3f" % (t_pre0, t_pre1, t_fgo, t_id0, t_id1))
    v, lines = judge(veh, chg, serial, dump, t_pre0, t_pre1, t_id0, t_id1,
                     flight=a.flight, t_fgo=t_fgo, witness_void=wv)
    if not a.flight:
        m = RECONCILE_RE.search("\n".join(dump))
        nv = len([r for r in veh if r[2] == ID and r[3]])
        nc = len([r for r in chg if r[2] == ID and r[3] and r[6]])
        log("PLACEMENT (witness window from before the identifier to after "
            "it): identifier frames on the vehicle wire %d; board v2c %s; "
            "board completions %s; received on the charger side %d. v2c below "
            "the wire count = the board never received them; completions "
            "below v2c = lost in the board's transmit; both equal and the "
            "charger short = the adapter missed them."
            % (nv, m.group(2) if m else "?", m.group(1) if m else "?", nc))
    for s in lines:
        log("  " + s)
    log("12 entry 2 (%s): %s" % ("flight image" if a.flight else "witness build",
                                  v))
    out.close()
    return 0 if v == "PASS" else 1


# --can-fail (script_can_fail.py): each edit must make --self-test fail
MUTANTS = [
    ("gate: no pre-check (run_bench never calls it)",
     "fresh, glines = fresh_gate(status_v2c, reset, time.perf_counter)",
     "fresh, glines = True, []"),
    ("gate: no refusal without a status line",
     'return False, ["VOID: no status line from the board',
     'return True, ["VOID: no status line from the board'),
    ("gate: no refusal after the reset",
     '                    or "no status line"))\n    return False, lines',
     '                    or "no status line"))\n    return True, lines'),
    ("gate: the reset never sent",
     "    t_r = now()\n    reset()\n", "    t_r = now()\n"),
    ("filler echoes: the device stamps not unwrapped",
     "    dev = unwrap_us32([r[0] for r in chg])", "    dev = [r[0] for r in chg]"),
    # 2026-11-13, the reviewer's D1
    ("the PCAN's lost frames ignored", "    if witness_void:\n        void.append(",
     "    if False:\n        void.append("),
    ("a kvaser TX stall in the sender judged", "    if sent.get(\"stall\"):",
     "    if False:"),
    ("unechoed sends judged", "    elif sent.get(\"unechoed\"):", "    elif False:"),
    ("the PCAN sends again", "    pv = ctx.Process(target=proc_identifier_kvaser, args=(",
     "    pv = ctx.Process(target=proc_identifier, args=("),
    # 2026-11-20, the reviewer's PCAN item 2
    ("PCAN item 2: the sender's drain marks an overrun and reads on",
     "                                        read_s=0.05, drain=False)",
     "                                        read_s=0.05, drain=False, on_missed=\"mark\")"),
    # 2026-11-23, the reviewer's reader_guard ruling
    ("reader_guard: the sender's drain drains after stop",
     "                                        read_s=0.05, drain=False)",
     "                                        read_s=0.05, drain=True)"),
    # 2026-12-02, the reviewer's item 2: the drain in a fork child
    ("item 2: the sender's drain a thread of the sender's process again",
     "    rd = reader_death.rg().ForkedReader(DRAIN_NAME, bus, on_row=lambda m: None,",
     "    rd = reader_death.rg().GuardedReader(DRAIN_NAME, bus, on_row=lambda m: None,"),
    ("item 2: a drain that does not start leaves no record",
     "    except Exception as exc:                               # noqa: BLE001\n"
     "        rd.record.record(exc)\n    return rd",
     "    except Exception as exc:                               # noqa: BLE001\n"
     "        pass\n    return rd"),
    ("item 2: the drain never told to stop",
     "    rd.stop()\n    rd.join(timeout)", "    rd.join(timeout)"),
    ("item 2: the child's record not taken",
     "    return reader_death.death_of(rd.record)",
     "    return reader_death.Death(rd.record.name)"),
    ("PCAN item 2: the sender's drain death not in the summary",
     "                   reader=death.void_line() if death.error else None),",
     "                   reader=None),"),
    # the charge-interposer reviewer's Q2, 2026-11-20
    ("Q2: a refused send skips the Kvaser sender's socket read",
     "        read()                       # a refused send still reads the socket\n", ""),
    ("Q2: the Kvaser sender takes error frames",
     "    bus = kvaser_link.open_bus(receive_own_messages=True, error_frames=False)",
     "    bus = kvaser_link.open_bus(receive_own_messages=True)"),
    ("Q2: a stall in the read after a refused send lost",
     "        try:\n            watch.poll(0.0)\n        except kvaser_link.Stall as st:\n"
     "            stall.append(st)\n",
     "        try:\n            watch.poll(0.0)\n        except kvaser_link.Stall as st:\n"
     "            pass\n"),
    # 2026-11-23, the reviewer's pace ruling: bench_offer (can-tools' pace,
    # ended by time) in place of bench_pacer
    ("pace: the identifier's offer by schedule alone (until_s), not by time",
     "    go.wait()\n    t0 = time.perf_counter()\n"
     "    off = bench_offer.offer(send, ID_RATE, seconds, seq_writer=seq_writer)\n"
     "    t1 = time.perf_counter()\n    death = end_drain(rd)\n",
     "    go.wait()\n    t0 = time.perf_counter()\n"
     "    off = bench_offer.Offered(bench_offer.rp().pace(\n"
     "        ((k / ID_RATE, k) for k in range(int(ID_RATE * seconds))),\n"
     "        lambda k: (seq_writer(k), send()), until_s=seconds),\n"
     "        int(ID_RATE * seconds), 0, None, [], ID_RATE, 1, seconds)\n"
     "    t1 = time.perf_counter()\n    death = end_drain(rd)\n"),
    ("pace: the PCAN sender's gaps not the offer's",
     "                   sender_gaps=gap_stats(off.sender_gaps_ms, NOMINAL_GAP_MS),\n"
     "                   reader=",
     "                   sender_gaps={},\n                   reader="),
    ("pace: the Kvaser sender's gaps not recorded",
     "                   sender_gaps=gap_stats(off.sender_gaps_ms, NOMINAL_GAP_MS)),",
     "                   sender_gaps={}),"),
    ("pace: the filler offered one frame at a time",
     "    off = bench_offer.offer(send, FILLER_RATE, seconds, burst=FILLER_BURST)",
     "    off = bench_offer.offer(send, FILLER_RATE, seconds)"),
    ("pace: canbench loaded after fgo, the filler starting late",
     "    bench_offer.rp()\n    ready.set()\n    fgo.wait()\n",
     "    ready.set()\n    fgo.wait()\n    bench_offer.rp()\n"),
    ("pace: canbench loaded after go in the Kvaser sender",
     "        kvaser_send(watch, msg, stall)\n"
     "    bench_offer.rp()                 # canbench loaded before go, not in the offer\n"
     "    go.wait()\n",
     "        kvaser_send(watch, msg, stall)\n    go.wait()\n"),
    # 2026-11-23, the reviewer's sweep ruling on premise failures
    ("premise: the X2's port not opening a traceback again",
     "    try:\n        hp = U.HostPort(a.port, base + \"_serial.txt\")\n"
     "    except Exception as e:                                 # noqa: BLE001\n",
     "    hp = U.HostPort(a.port, base + \"_serial.txt\")\n    if False:\n"),
    # 2026-12-07, the charge-interposer reviewer's M7 item 2: "0 frames out
    # of load order" in place of the HOLD deferrals
    # 2026-12-08, the charge-interposer reviewer's Q1 item 2: the cross-pass
    # figures judged, the in-pass ones recorded
    ("Q1: frames out of load order across passes not judged",
     "        if not cx or int(cx.group(1)) != 0:", "        if False:"),
    ("Q1: absent cross-pass figures pass",
     "        if not cx or int(cx.group(1)) != 0:",
     "        if cx and int(cx.group(1)) != 0:"),
    ("Q1: crossPerIdInversions not judged",
     "        if not cx or int(cx.group(3)) != 0:", "        if False:"),
    ("Q1: crossPerIdInversions read from crossMaxDisplacement",
     "        if not cx or int(cx.group(3)) != 0:",
     "        if not cx or int(cx.group(2)) > 1:"),
    ("Q1: the in-pass inversions still judged",
     "        # the judged figures: the cross-pass ones",
     "        if not lo or int(lo.group(1)) != 0:\n"
     "            fail.append(\"in-pass inversions\")\n"
     "        # the judged figures: the cross-pass ones"),
    ("Q1: the in-pass perIdInversions still judged",
     "        # the judged figures: the cross-pass ones",
     "        if not o or int(o.group(1)) != 0:\n"
     "            fail.append(\"in-pass perIdInversions\")\n"
     "        # the judged figures: the cross-pass ones"),
    # 2026-12-08, the reviewer's Q1 item 3: late or abandoned sends VOID
    ("Q1 premise: OUTCOMES late= not judged",
     "    elif int(o.group(1)) or int(o.group(2)):",
     "    elif int(o.group(2)):"),
    ("Q1 premise: OUTCOMES failed= not judged",
     "    elif int(o.group(1)) or int(o.group(2)):",
     "    elif int(o.group(1)):"),
    ("Q1 premise: OUTCOMES failed= read from unexplained=",
     'OUTCOMES_RE = re.compile(r"OUTCOMES \\(whole run\\): late=(\\d+) failed=(\\d+) "\n'
     '                         r"unexplained=(\\d+)")',
     'OUTCOMES_RE = re.compile(r"OUTCOMES \\(whole run\\): late=(\\d+) failed=\\d+ "\n'
     '                         r"unexplained=(\\d+)()")'),
    ("Q1 premise: no OUTCOMES line passes",
     "    if o is None:\n        void.append(\"no OUTCOMES",
     "    if o is None:\n        pass\n    if False:\n        void.append(\"no OUTCOMES"),
    ("Q1 premise: stored L entries not counted",
     '    n_l, n_f = wl.count("L"), wl.count("F")',
     '    n_l, n_f = 0, wl.count("F")'),
    ("Q1 premise: stored F entries not counted",
     '    n_l, n_f = wl.count("L"), wl.count("F")',
     '    n_l, n_f = wl.count("L"), 0'),
    ("Q1 premise: the LOSS block's charger tx line judged",
     "    void = []\n    if o is None:",
     "    void = [\"charger tx\"] if m and (int(m.group(1)) or int(m.group(4))) else []\n"
     "    if o is None:"),
    ("Q1 premise: its VOID not applied",
     "        if lv:\n            void.append(lv)", "        if False:\n            void.append(lv)"),
    ("M7: the HOLD line still required",
     '        if not m or m.group(3) != "BALANCED":\n',
     '        if not h or int(h.group(1)) == 0:\n'
     '            fail.append("the hold never deferred")\n'
     '        if not m or m.group(3) != "BALANCED":\n'),
    ("premise: the filler's process not ready, the run goes on",
     "    if not fready.wait(30):\n        # the filler's process never reached its offer",
     "    if fready.wait(30) and False:\n        # the filler's process never reached its offer"),
]


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--can-fail", action="store_true",
                    help="run the self-test under each of MUTANTS")
    ap.add_argument("--port", default="COM3")
    ap.add_argument("--flight", action="store_true")
    ap.add_argument("--out", default=None)
    ap.add_argument("--rejudge", default=None, metavar="BASE",
                    help="judge a saved run (<BASE>.txt and its _rows/_serial "
                         "files) again with the current judge; --out names "
                         "the result file; --flight as the run was made")
    a = ap.parse_args()
    if a.self_test:
        return self_test()
    if a.can_fail:
        import script_can_fail
        return script_can_fail.run(__file__, MUTANTS)
    if a.rejudge:
        if not a.out:
            ap.error("--out is required")
        return rejudge(a.rejudge, a.flight, a.out)
    if not a.out:
        ap.error("--out is required")
    return run_bench(a)


if __name__ == "__main__":
    sys.exit(main())
