"""The board reset for boot-mid-session on hardware: its own test, no
hardware (tester, 2026-10-13; reviewer's conditions the same day).

run_scenario's SerialTap sends esptool's USB-Serial-JTAG hard reset at the
scenario's time, survives the port re-enumerating, and board_reset_proof()
accepts the reset only with a boot line on serial after it AND 0x7F7's
uptime dropping to 0 from >= 2 min. Driven here against a fake pyserial:

  - a board that honours the reset (the port drops, re-enumerates, and
    the boot lines arrive) passes;
  - a board whose port IGNORES the reset fails (the reviewer's can-fail);
  - the line sequence is esptool's, and the reconnect does not reset the
    board a second time (DTR and RTS low before open);
  - a port that never comes back, uptime that cannot discriminate, uptime
    that does not drop, and no reset sent each fail.

Also the two other things run_scenario does differently for a real board
(tester, 2026-10-14, step 4 item 2):

  - the start order and the vehicle segment's acknowledger: charger_sim
    first, then vehicle_sim, with the PCAN witness opened ACTIVE (it
    acknowledges) before either; passive only on request. (vehicle_sim
    first, tried in 9aaf1e2, is refused: it left CAN1 and then CAN2 with
    nothing to acknowledge.)
  - a board run's fault-vs-flow-drop order from the PCAN witness (device
    clock), resolved only past the margin (witness_order_cases);
  - SerialTap holds a line that readline() returned without its newline
    (its whole-call timeout ended mid-line) until the rest arrives, so a
    line is never written as two (partial_line_case, which fails on the
    SerialTap before this change).

And the board's start (the charge-interposer reviewer's ruling (1),
2026-11-20, after run 40e6, where the Linux open of the port left each
board scenario on the scenario before's state): on Linux esptool's hard
reset right after the first open, before boot-mid-session's own reset, and
the premise board_start_premise, with a can-fail on run_scenario's real
source with the start reset taken out (start_reset_cases).

Run: python board_reset_test.py   (exit 0 = all checks passed)
"""

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import scratch_dir                                        # noqa: E402

import run_scenario as R                                    # noqa: E402

FAILS = []


def check(cond, what):
    print("  %s  %s" % ("ok  " if cond else "FAIL", what))
    if not cond:
        FAILS.append(what)


class Board(object):
    """What the fake ports share: the line sequence seen, whether a reset
    has been seen, and how this board reacts to one."""

    def __init__(self, honours=True, comes_back=True, down_s=0.4):
        self.honours, self.comes_back, self.down_s = honours, comes_back, down_s
        self.lines_log = []          # (what, value, t)
        self.reset_at = None
        self.uptime = 300            # seconds before the reset
        self.opens = []              # (dtr, rts, lines_log index) at each open after the first
        self.booted = False

    def saw(self, what, value):
        self.lines_log.append((what, value, time.perf_counter()))
        rts = [v for w, v, _t in self.lines_log if w == "rts"]
        # RTS high then low with DTR low = reset (USB-Serial-JTAG)
        if self.honours and rts[-2:] == [True, False] and \
                self.reset_at is None:
            self.reset_at = time.perf_counter()


class FakePort(object):
    def __init__(self, board, port=None, baud=None, timeout=None):
        self.b = board
        self.port, self.baudrate, self.timeout = port, baud, timeout
        self._dtr, self._rts = True, True
        self.n = 0
        if port is not None:
            self.open(first=True)

    @property
    def dtr(self):
        return self._dtr

    @dtr.setter
    def dtr(self, v):
        self._dtr = v
        self.b.saw("dtr", v)

    @property
    def rts(self):
        return self._rts

    @rts.setter
    def rts(self, v):
        self._rts = v
        self.b.saw("rts", v)

    def open(self, first=False):
        b = self.b
        if not first:
            if b.reset_at is not None and (
                    not b.comes_back or
                    time.perf_counter() - b.reset_at < b.down_s):
                raise OSError("could not open port (re-enumerating)")
            b.opens.append((self._dtr, self._rts, len(b.lines_log)))
            self.after_reset = b.reset_at is not None
            self.n = 0

    def readline(self):
        b = self.b
        time.sleep(0.01)
        if b.reset_at is not None and not getattr(self, "after_reset", False):
            raise OSError("ClearCommError failed (the device went away)")
        self.n += 1
        if getattr(self, "after_reset", False):
            boot = [b"ESP-ROM:esp32s3-20210327\r\n",
                    b"rst:0x15 (USB_UART_CHIP_RESET),boot:0x29\r\n",
                    b"Vtrux charge interposer\r\n",
                    b"t=5s state=PASSTHROUGH vmax=0mV\r\n"]
            return boot[self.n - 1] if self.n <= len(boot) else b""
        return ("t=%ds state=MONITOR vmax=3400mV\r\n"
                % (b.uptime + self.n)).encode()

    def close(self):
        pass


class FakeSerialModule(object):
    def __init__(self, board):
        self.board = board

    def Serial(self, port=None, baud=None, timeout=None):
        return FakePort(self.board, port, baud, timeout)


def run_tap(board, reset_after=0.3, run_s=1.6):
    tmp = Path(scratch_dir.make("board-reset-test"))
    try:
        tap = R.SerialTap("FAKE", 115200, tmp / "i.log")
        tap._serial_mod = FakeSerialModule(board)
        tap.start()
        threading.Timer(reset_after, tap.reset_board).start()
        time.sleep(run_s)
        tap.stop()
        rows = R.diag_cadence_rows(tap.stamped_path)
        return tap, rows, (tmp / "i.log").read_text()
    finally:
        scratch_dir.remove(str(tmp))


class FakeDb(object):
    def decode_message(self, fid, body):
        return {"intp_uptime_min": body[7]}


def veh(pre_min, post_min, reset_rel):
    """vehicle_sim diagframe lines: 0x7F7 every 5 s, uptime byte 7."""
    out = []
    for t in range(0, 60, 5):
        u = pre_min if t < reset_rel else post_min
        out.append("diagframe t=%.1f id=0x7F7 data=%s"
                   % (t, bytes([0xfd, 0x7b, 0x19, 0x7f, 7, 0, 4, u]).hex()))
    return "\n".join(out)


class PiecesPort(FakePort):
    """A board whose lines readline() returns in pieces: the first comes
    back WITHOUT its newline, as pyserial's readline does when its
    whole-call timeout ends mid-line."""

    PIECES = [b"t=10s state=MON", b"ITOR vmax=3400mV\r\n",
              b"[10001] MONITOR      charge established a=-78 b=0 c=0\r\n",
              b"diag st=MONITOR trip=0 fla",
              b"gs=0xdf txf=0 silent=0 build=7f19",
              b"7bfd schema=5\r\n"]

    def readline(self):
        time.sleep(0.01)
        self.n += 1
        return self.PIECES[self.n - 1] if self.n <= len(self.PIECES) else b""


class PiecesModule(object):
    def __init__(self, board):
        self.board = board

    def Serial(self, port=None, baud=None, timeout=None):
        return PiecesPort(self.board, port, baud, timeout)


def partial_line_case(R):
    """Takes the module, so the same case can be run against a SerialTap
    from before the change to show it fails there."""
    tmp = Path(scratch_dir.make("board-reset-test"))
    try:
        tap = R.SerialTap("FAKE", 115200, tmp / "i.log")
        tap._serial_mod = PiecesModule(Board())
        tap.start()
        time.sleep(0.4)
        tap.stop()
        lines = [x for x in (tmp / "i.log").read_text().splitlines()
                 if not x.startswith("final state")]
        stamped = [x.split("\t", 1)[1] for x in
                   Path(tap.stamped_path).read_text().splitlines()
                   if not x.split("\t", 1)[1].startswith("# wall=")]
    finally:
        scratch_dir.remove(str(tmp))
    want = ["t=10s state=MONITOR vmax=3400mV",
            "[10001] MONITOR      charge established a=-78 b=0 c=0",
            "diag st=MONITOR trip=0 flags=0xdf txf=0 silent=0 build=7f197bfd "
            "schema=5"]
    check(lines == want and stamped == want,
          "a line returned in pieces is written whole, once, in both copies "
          "-> %s" % lines)
    return lines == want


# The board's lines in the sims' HH:MM:SS form (step 4 item 6, 2026-10-15):
# released_into_hold() and the 4.1 repeat check read the core's lines against
# the charger's log by time of day, and a board log has none, no exit line,
# and its own event form -- so on evap-override-high-cell-far both reported
# "never logged a RELEASE" / "no final synth counter" over a board log that
# had a RELEASE, "REPEAT ended a=20 b=20" and synth=20. (The lines below
# carry the 60-frame repeat of 2026-12-28.)
BOARD_RELEASE = ("[2394385] HOLD         RELEASE: the VCU's Low Power now "
                 "reaches the charger; the setpoint is ours a=1600 b=0 c=0")
BOARD_REPEAT = ("[2394385] HOLD         REPEAT: the VCU's standing page-00 "
                "command to the charger a=1 b=3 c=60")
BOARD_ENDED = "[2397335] HOLD         REPEAT ended a=60 b=60 c=0"


def diag_line(synth):
    return ("diag st=HOLD trip=0 flags=0xc9 ilim=- vmax=3596 chgmax=11075 "
            "soc=96.5 evap=1 chg=33 mod=24519 synth=%d ovf=2 txf=0 silent=0 "
            "build=7f197bfd schema=5" % synth)


def wall_cases(R):
    # the tap writes its wall mark first, in the stamped copy only
    tmp = Path(scratch_dir.make("board-reset-test"))
    try:
        tap = R.SerialTap("FAKE", 115200, tmp / "i.log")
        tap._serial_mod = PiecesModule(Board())
        t0 = time.time()
        tap.start()
        time.sleep(0.3)
        tap.stop()
        st = Path(tap.stamped_path).read_text().splitlines()
        plain = (tmp / "i.log").read_text()
        m = R.WALL_MARK.match(st[0]) if st else None
        check(m is not None and abs(float(m.group(2)) - t0) < 1.0,
              "the stamped copy opens with the tap's wall mark -> %r"
              % (st[:1],))
        check("wall=" not in plain, "...and the plain copy has none")
        text = R.board_text_wall(tap.stamped_path)
        check(text is not None and R.LOG_TS.match(text.splitlines()[0])
              is not None and "charge established" in text,
              "board_text_wall gives the board's lines in HH:MM:SS form")
    finally:
        scratch_dir.remove(str(tmp))
    # the offset: mark at perf 999 = wall W, a line at perf 1001.5 -> W+2.5
    w = time.mktime((2026, 10, 15, 1, 0, 0, 0, 0, -1))
    tmp = Path(scratch_dir.make("board-reset-test"))
    try:
        p = tmp / "s.stamped"
        p.write_text("999.000000\t# wall=%.6f\n1001.500000\t%s\n"
                     % (w, BOARD_RELEASE))
        text = R.board_text_wall(p)
        check(text.startswith("01:00:02 [2394385] HOLD"),
              "a line 2.5 s after the mark is stamped 2.5 s after its wall "
              "time -> %r" % text[:24])
        p.write_text("1001.500000\t%s\n" % BOARD_RELEASE)
        check(R.board_text_wall(p) is None,
              "no mark and no offset given: None, not a guess")
        check(R.board_text_wall(p, w - 999.0).startswith("01:00:02 "),
              "...and an offset given for an older log is used")
    finally:
        scratch_dir.remove(str(tmp))
    # the board's RELEASE form
    t, state = R._release_event("01:00:02 " + BOARD_RELEASE + "\n")
    check(t == 3602 and state == "HOLD",
          "the board's RELEASE line is the release, in HOLD -> %s %s"
          % (t, state))
    check(R.RELEASE_LINE.search(BOARD_RELEASE) is None,
          "can-fail: the sims' RELEASE_LINE alone does not match it (the "
          "defect)")
    check(R._release_event("01:00:03 " + BOARD_ENDED + "\n") == (None, None),
          "...and a board line without RELEASE is not one")

    # the 4.1 repeat on a board log: the last diag line is the counter
    def board_log(final_synth, with_diag=True):
        rows = ["01:00:01 " + diag_line(0), "01:00:02 " + BOARD_REPEAT,
                "01:00:05 " + BOARD_ENDED]
        if with_diag:
            rows.append("01:00:06 " + diag_line(final_synth))
        else:
            rows = rows[1:]
        return "\n".join(rows) + "\n"
    ok, why = R._repeat_bursts(board_log(60), "")
    check(ok, "a board burst of 60, ended a=60 b=60, synth 60: PASS -> %s"
          % why)
    ok, why = R._repeat_bursts(board_log(5), "")
    check(not ok, "can-fail: the same burst with the board's synth at 5 "
          "FAILS -> %s" % why)
    ok, why = R._repeat_bursts(board_log(60, with_diag=False), "")
    check(not ok and "no final synth counter" in why,
          "can-fail: no diag line and no final line: still no counter")


def stimulus_cases(R):
    """The charger stimulus premise (reviewer, 2026-10-14): a gap over
    400 ms in the forwarded 0x18FFD4C0 inside a session is the bench's
    (VOID) only if charger_sim's stalls cover it AND nothing was lost."""
    def rows(gap_at=None, gap_s=0.55, state=1, drop=0):
        """Charger status every 100 ms from device 10 s to 30 s, host =
        device + 100; 0x7F4 every 1 s in `state`; a gap of gap_s at
        gap_at; `drop` frames removed elsewhere (a board loss)."""
        out, d = [], 10.0
        while d <= 30.0:
            if gap_at is not None and gap_at < d < gap_at + gap_s:
                d = round(d + 0.1, 4)
                continue
            out.append((d + 100.0, d, 0x18FFD4C0, bytes(8)))
            d = round(d + 0.1, 4)
        for k in range(10, 31):
            out.append((k + 100.0, float(k), 0x7F4,
                        bytes([4, 9, state, 0, 0, 0, 0, 0])))
        chg = [r for r in out if r[2] == 0x18FFD4C0]
        for r in chg[5:5 + drop]:
            out.remove(r)
        return out, len(chg)

    def log(sent, stalls=()):
        lines = ["12:00:00 chg STALL %d ms wall at sim t=1s host=%.6f  gc "
                 "collections during it gen0/1/2=(0, 0, 0)" % (ms, h)
                 for ms, h in stalls]
        if sent is not None:
            lines.append("12:00:30 chg status frames sent: %d (0x18FFD4C0)"
                         % sent)
        return "\n".join(lines) + "\n"
    # a 0.55 s gap from device 20.0 (host 120.0): stalls covering it
    cover = [(90, 120.09), (90, 120.18), (90, 120.27), (90, 120.36),
             (90, 120.45), (90, 120.54)]
    w, n = rows(gap_at=20.0)
    v, why = R.charger_stimulus(w, log(n, cover))
    check(v == "VOID" and "covered by charger_sim's own stalls" in why,
          "a stall-covered gap with nothing lost is the bench's: VOID -> %s"
          % why)
    v, why = R.charger_stimulus(w, log(n))
    check(v == "FAIL" and "not the bench's" in why,
          "the same gap with no stall to explain it: FAIL -> %s" % why)
    w2, n2 = rows()
    v, why = R.charger_stimulus(w2, log(n2))
    check(v == "OK" and "largest gap in the forwarded 0x18FFD4C0 100 ms"
          in why, "no gap over 400 ms: the premise holds -> %s" % why)
    w3, n3 = rows(gap_at=20.0, drop=1)
    v, why = R.charger_stimulus(w3, log(n3, cover))
    check(v == "FAIL" and "1 lost" in why,
          "a stall-covered gap with ONE frame missing: FAIL against the "
          "board -> %s" % why)
    w4, n4 = rows(gap_at=20.0, state=4)
    v, why = R.charger_stimulus(w4, log(n4))
    check(v == "OK", "a gap while TERMINATED is outside a session: not "
          "judged -> %s" % why)
    v, why = R.charger_stimulus(w, log(None, cover))
    check(v == "FAIL" and "no loss can be ruled out" in why,
          "no sent count in charger_sim's log: FAIL -> %s" % why)


def witness_order_cases(R):
    """A board run's fault-vs-flow-drop order (reviewer, 2026-10-14): from
    the PCAN witness, resolved only when the two events are further apart
    than the margin (20 ms, or a larger measured latency)."""
    import protocol as P
    fault = bytes(P.encode(P.BEL, 0x18FFD4C0, {
        "BELINV_inverterFault": 1}, "BELINV_statusMultiplexer", 3))
    clean = bytes(P.encode(P.BEL, 0x18FFD4C0, {}, "BELINV_statusMultiplexer",
                           3))
    flow1, flow0 = P.enc_master(1, P.MODE_CHARGER), P.enc_master(
        0, P.MODE_CHARGER)

    def rows(t_fault, t_drop):
        out = [(0.0, 99.0, 0x18EFC000, flow1), (0.0, 99.1, 0x18FFD4C0, clean)]
        if t_fault is not None:
            out.append((0.0, t_fault, 0x18FFD4C0, fault))
        if t_drop is not None:
            out.append((0.0, t_drop, 0x18EFC000, flow0))
        return out
    o = R.witness_fault_flow_order(rows(100.000, 100.450))
    check(o["resolved"] and o["t_flag"] < o["t_drop"]
          and abs(o["gap_ms"] - 450.0) < 0.01,
          "fault first, 450 ms apart: resolved, fault first -> %s" % o)
    o = R.witness_fault_flow_order(rows(100.500, 100.000))
    check(o["resolved"] and o["t_drop"] < o["t_flag"],
          "flow drop first, 500 ms apart: resolved, flow first")
    o = R.witness_fault_flow_order(rows(None, None))
    check(o["resolved"] is None and o["t_flag"] is None and
          o["t_drop"] is None, "neither event: nothing resolved")
    o = R.witness_fault_flow_order(rows(100.000, 100.010))
    check(o["resolved"] is False and o["margin_ms"] == 20.0,
          "10 ms apart, inside the 20 ms margin: UNRESOLVED -> %s" % o)
    o = R.witness_fault_flow_order(rows(100.000, 100.030),
                                   latency_max_s=0.050)
    check(o["resolved"] is False and o["margin_ms"] == 50.0,
          "30 ms apart with a 50 ms measured latency: UNRESOLVED")
    # through the check itself
    intp = "[949252] SAFE         TRIP a=8 b=0 c=0\n"
    diag = [(10.0, 0x7F4, bytes([4, 9, 5, 8, 0, 0, 0, 0])),
            (11.0, 0x7F6, bytes(8)), (12.0, 0x7F6, bytes(8))]
    ok, why = R._fault_or_flow_first(intp, "", "", diag, False,
                                     R.witness_fault_flow_order(
                                         rows(100.000, 100.010)))
    check(not ok and "order UNRESOLVED" in why and "gap 10.0 ms" in why,
          "the check FAILS an unresolved pair with its reason, never "
          "picking -> %s" % why)
    ok, why = R._fault_or_flow_first(intp, "", "", diag, False,
                                     R.witness_fault_flow_order(
                                         rows(100.000, 100.450)))
    check(ok and "gap 450.0 ms" in why and "witness" in why,
          "a resolved trip-first pair passes, printing the gap -> %s" % why)
    ok, why = R._fault_or_flow_first(intp, "", "", diag, False,
                                     R.witness_fault_flow_order(
                                         rows(100.500, 100.000)))
    check(not ok and "flow drop reached it first" in why,
          "a trip when the witness saw the flow drop first FAILS -> %s" % why)
    ok, why = R._fault_or_flow_first(intp, "", "", diag, False,
                                     (100000.0, 100450.0))
    check(ok and "gap 450.0 ms" in why,
          "the trace's order prints its gap too -> %s" % why)
    import diag_cadence as DC
    check(DC.VCU_PAGE00_ID == P.CMD_ID == 0x18EFC000,
          "the witness logs the VCU's page 00 under protocol's own id")


def teardown_cases(R):
    """The teardown (reviewer, 2026-10-15, item 6 R2 / R4): the sims stop
    before the serial port closes (which resets the board), and the next
    witness waits."""
    import inspect
    td = R.teardown_order(True, True)
    check(td == ["settle", "sims", "witness", "tap", "rest"],
          "teardown: settle, the sims, the witness, the serial port, a rest "
          "-> %s" % td)
    check("sims" in td and "tap" in td and td.index("sims") < td.index("tap"),
          "can-fail against the old order (tap before the charger): "
          "charger_sim stops BEFORE the serial port closes and resets the "
          "board, so no tail of it reaches the rebooted board")
    check(td.index("settle") < td.index("sims") < td.index("witness")
          and R.END_SETTLE_S > 0.5,
          "...and the settle comes first, with the witness open, so the "
          "board's end-of-run trip (500 ms after vehicle_sim exits) is on it")
    check(td[-1] == "rest" and R.NEXT_SETTLE_S >= 3.0,
          "a rest of %.1f s after the serial port closes, before the next "
          "scenario can open its witness" % R.NEXT_SETTLE_S)
    check(R.teardown_order(False, False) == ["sims"],
          "an emulated run just stops its sims")
    src = inspect.getsource(R.run_one)
    check('write_last_charger(outdir, time.perf_counter())' in src
          and "prev_stop = read_last_charger(outdir)" in src
          and "pre_charger_premise(prev_stop, open_t)" in src
          and "prechg_unjudged=prechg" in src,
          "run_one records charger_sim's stop, and the next run reads it as "
          "its witness opens and hands the premise to 8.2's score")
    tmp = Path(scratch_dir.make("board-reset-test"))
    try:
        check(R.read_last_charger(tmp) is None,
              "no file: no previous charger stop")
        R.write_last_charger(tmp, 1234.5)
        check(R.read_last_charger(tmp) == 1234.5,
              "the stop round-trips through %s" % R.LAST_CHARGER_FILE)
    finally:
        scratch_dir.remove(str(tmp))
    check(R.pre_charger_premise(100.0, 101.9) is not None
          and R.pre_charger_premise(100.0, 102.6) is None,
          "the premise: 1.9 s -> NOT JUDGED, 2.6 s -> judged")


def no_trip_cases(R):
    """no-TRIP ends at the earliest sim stop; a trip after it is judged
    against spec 6 (reviewer, 2026-10-15, R4)."""
    import inspect
    rows = []
    t = 0.0
    while t <= 100.0 + 1e-9:
        for fid in R.VEH_BMS_IDS:
            rows.append((round(t, 3), round(t, 3), fid, bytes(8)))
        t += 0.1
    t = 0.05
    while t <= 102.0 + 1e-9:
        rows.append((round(t, 3), round(t, 3), 0x18FFD4C0, bytes(8)))
        t += 0.1
    stop = R.earliest_sim_stop(rows)
    check(stop is not None and stop[1] == "vehicle_sim"
          and abs(stop[0] - 100.0) < 1e-6 and stop[2] == 10,
          "the earliest stop: vehicle_sim's last 0x410-0x440 -> %s"
          % (stop,))

    def judge(*trips):
        st = [(50.0, "[50000] MONITOR      charge established a=1 b=0 c=0")]
        st += [(h, "[%d] SAFE         TRIP a=%d b=1040 c=0" % (h * 1000, a))
               for h, a in trips]
        return R.no_trip_to_first_stop(r"TRIP", st, rows)
    ok, why = judge()
    check(ok and "up to the earliest sim stop" in why,
          "no TRIP at all -> PASS -> %s" % why[:110])
    ok, why = judge((100.510, 10))
    check(ok and "510 ms after vehicle_sim" in why and "PASS" in why,
          "a TRIP a=10 510 ms after vehicle_sim's last frame is judged "
          "against spec 6 and PASSES -> %s" % why[why.find("after it"):][:90])
    ok, why = judge((100.300, 10))
    check(not ok and "300 ms" in why,
          "can-fail: a TRIP a=10 300 ms after the last frame -> FAIL -> %s"
          % why[why.find("after it"):][:90])
    ok, why = judge((99.0, 10))
    check(not ok and "before it" in why,
          "can-fail: a TRIP before the earliest stop still FAILS no-TRIP "
          "-> %s" % why[:110])
    ok, why = judge((100.510, 11))
    check(not ok and "not its stale code" in why,
          "can-fail: a=11 after vehicle_sim stopped is not that sim's code "
          "-> FAIL")
    ok, why = judge((100.900, 10))
    check(not ok and "900 ms" in why, "can-fail: 900 ms after, too late -> "
          "FAIL")
    check("no_trip_to_first_stop(" in inspect.getsource(R.evaluate),
          "evaluate() judges a board run's no-TRIP this way")


def priority_cases(R):
    """The sims and run_scenario at ABOVE_NORMAL, read back (Windows); on
    Linux each one's slice is read and recorded, never refused."""
    if os.name != "nt":
        line = [ln for ln in open("/proc/self/cgroup").read().splitlines()
                if ln.startswith("0::")] or [""]
        own = [p for p in line[0].split("/")
               if p.endswith(".slice")][-1:] or ["unreadable"]
        ok, why = R.priority_premise([("x", os.getpid())])
        check(ok and ("x in %s" % own[0]) in why,
              "not Windows: the slice is read and recorded, no refusal -> %s"
              % why)
        return
    child = subprocess.Popen([sys.executable, "-c",
                              "import time; time.sleep(20)"])
    try:
        ok, why = R.priority_premise([("child", child.pid)])
        check(not ok and "NOT at ABOVE_NORMAL" in why,
              "can-fail: a process left at NORMAL fails the premise -> %s"
              % why)
        check(R.set_above_normal(child.pid),
              "set_above_normal() sets the class")
        ok, why = R.priority_premise([("child", child.pid)])
        check(ok and "read back" in why,
              "...and it reads back ABOVE_NORMAL -> %s" % why)
    finally:
        child.kill()
        child.wait()


class CarriedBoard(object):
    """The X2 as run 40e6 showed it on Linux: opening the port does not
    reset it, so it goes on printing the scenario before's uptime and
    counters (override-ended-by-vcu's first status line, t=8115s synth=104)
    until an esptool hard reset (RTS high then low, DTR low); each reset
    makes it boot on the same port (40e6's boot-mid-session: no
    re-enumeration), print its boot lines and count again from 0."""

    def __init__(self):
        self.lines = []              # (what, value)
        self.resets = []             # perf_counter of each reset seen
        self.n = 0                   # lines since the last boot

    def saw(self, what, value):
        self.lines.append((what, value))
        if what != "rts":
            return
        rts = [v for w, v in self.lines if w == "rts"]
        dtr = [v for w, v in self.lines if w == "dtr"]
        if rts[-2:] == [True, False] and dtr and dtr[-1] is False:
            self.resets.append(time.perf_counter())
            self.n = 0

    def line(self):
        self.n += 1
        if not self.resets:
            return ("t=%ds state=PASSTHROUGH vmax=3430mV chgmax=9275cA ibat=0cA soc=97.0%% "
                    "chg=11 | v2c=645508 c2v=260580 mod=57291 synth=104\r\n"
                    % (8115 + self.n)).encode()
        boot = [b"ESP-ROM:esp32s3-20210327\r\n",
                b"rst:0x15 (USB_UART_CHIP_RESET),boot:0x28 (SPI_FAST_FLASH_BOOT)\r\n",
                b"Vtrux charge interposer\r\n"]
        if self.n <= len(boot):
            return boot[self.n - 1]
        return ("t=%ds state=PASSTHROUGH vmax=3366mV chgmax=30000cA ibat=1550cA soc=79.0%% "
                "chg=12 | v2c=%d c2v=165 mod=0 synth=0\r\n"
                % (5 * (self.n - len(boot)), 400 * (self.n - len(boot)))).encode()


class CarriedPort(object):
    def __init__(self, board, port=None, baud=None, timeout=None):
        self.b, self._dtr, self._rts = board, True, True

    @property
    def dtr(self):
        return self._dtr

    @dtr.setter
    def dtr(self, v):
        self._dtr = v
        self.b.saw("dtr", v)

    @property
    def rts(self):
        return self._rts

    @rts.setter
    def rts(self, v):
        self._rts = v
        self.b.saw("rts", v)

    def readline(self):
        time.sleep(0.01)
        return self.b.line()

    def close(self):
        pass


class CarriedModule(object):
    def __init__(self, board):
        self.board = board

    def Serial(self, port=None, baud=None, timeout=None):
        return CarriedPort(self.board, port, baud, timeout)


def start_tap(mod, board, args_platform, mid_reset_after=None, run_s=0.8):
    """mod.board_tap's SerialTap for a host (args_platform) on a
    CarriedBoard, started and waited on as run_one does, with an optional
    mid-run reset_board() (boot-mid-session's) after mid_reset_after s.
    -> (tap, stamped rows, wait_started's answer)."""
    import types
    tmp = Path(scratch_dir.make("board-start-test"))
    try:
        a = types.SimpleNamespace(serial_port="FAKE", serial_baud=115200)
        tap = mod.board_tap(a, tmp / "i.log", platform=args_platform)
        tap._serial_mod = CarriedModule(board)
        tap.start()
        started = tap.wait_started(2.0)
        if mid_reset_after is not None:
            time.sleep(mid_reset_after)
            tap.reset_board()
        time.sleep(run_s)
        tap.stop()
        return tap, R.diag_cadence_rows(tap.stamped_path), started
    finally:
        scratch_dir.remove(str(tmp))


def without_start_reset():
    """run_scenario as it was before the reviewer's ruling (1): a copy of its
    real source with the start reset taken out of board_tap, loaded from a
    scratch folder (the can-fail)."""
    import importlib.util
    src = (HERE / "run_scenario.py").read_text(encoding="utf-8")
    old = ("    return SerialTap(args.serial_port, args.serial_baud, int_log,\n"
           "                     start_reset=start_reset_path(platform) == \"hard-reset\")")
    assert src.count(old) == 1, "board_tap's start reset not found once in run_scenario.py"
    tmp = Path(scratch_dir.make("board-start-cf"))
    try:
        p = tmp / "run_scenario_no_start_reset.py"
        p.write_text(src.replace(old, "    return SerialTap(args.serial_port, "
                                      "args.serial_baud, int_log)"), encoding="utf-8")
        spec = importlib.util.spec_from_file_location("run_scenario_no_start_reset", str(p))
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        return m
    finally:
        scratch_dir.remove(str(tmp))


def start_reset_cases(R):
    """The board scenario's start reset and its premise (the charge-interposer
    reviewer's ruling (1), 2026-11-20)."""
    print("a board scenario's start: esptool's hard reset on Linux, and the "
          "premise (2026-11-20)")
    check(R.start_reset_path("linux") == "hard-reset" and R.start_reset_path("win32") == "open",
          "the start reset on Linux, the open alone elsewhere")
    # Linux: the reset right after the first open, the banner waited for,
    # then boot-mid-session's own reset after it
    b = CarriedBoard()
    tap, rows, started = start_tap(R, b, "linux", mid_reset_after=0.3)
    marks = [ln for _h, ln in rows if ln.startswith("# ")]
    order = [m.split(" host=")[0] for m in marks if "RESET SENT" in m]
    check(tap.start_reset and started is True and len(b.resets) == 2,
          "Linux: the start reset sent, the banner waited for and read, then the "
          "scenario's own reset: %s resets, wait_started %r" % (len(b.resets), started))
    check(order == ["# START RESET SENT", "# RESET SENT"]
          and tap.start_reset_host_t is not None and tap.reset_host_t is not None
          and tap.start_reset_host_t < tap.reset_host_t,
          "boot-mid-session's own reset comes after the start reset: %s" % order)
    seq = [(w, v) for w, v in b.lines[:5]]
    check(seq == [("dtr", False), ("rts", True), ("dtr", False), ("rts", False),
                  ("dtr", False)],
          "the start reset is esptool's sequence, before anything else on the port: %s"
          % seq)
    ok, why = R.board_start_premise(rows, tap.start_reset_host_t, tap.reset_host_t)
    check(ok and "mod=0 synth=0" in why and "t=5s" in why,
          "the premise holds: a boot line after the start reset, the first status "
          "line after it at 0 -> %s" % why)
    ok, why = R.board_reset_proof(rows, veh(4, 0, 20.0), tap.reset_host_t,
                                  tap.reset_host_t - 20.0, db=FakeDb())
    check(ok, "the scenario's own reset is still proven after the start reset -> %s" % why)
    # elsewhere: no start reset, nothing waited for (Windows as before)
    b2 = CarriedBoard()
    tap2, rows2, started2 = start_tap(R, b2, "win32")
    check(not tap2.start_reset and started2 is None and not b2.resets
          and tap2.start_reset_host_t is None,
          "off Linux: no start reset, wait_started returns at once")

    # the can-fail: the start reset taken out of run_scenario's real source.
    # The Linux open leaves the board as the scenario before left it, and
    # what the scenario would judge is that carried-over state: here the
    # repeat check's FAIL (40e6's "per-burst sum 20 but final synth 124").
    # The premise makes it NOT EXERCISED (VOID), never FAIL.
    m = without_start_reset()
    b3 = CarriedBoard()
    tap3, rows3, started3 = start_tap(m, b3, "linux")
    check(not b3.resets and tap3.start_reset_host_t is None,
          "can-fail copy: without the start reset the board is never reset")
    ok3, why3 = R.board_start_premise(rows3, tap3.start_reset_host_t, tap3.reset_host_t)
    check(not ok3 and "no boot line" in why3 and "synth=104" in why3,
          "can-fail: without the start reset the premise does not hold -> %s" % why3)
    carried = {"results": [(False, "spec 4.1 repeats: per-burst sum 20 but final synth 124")]}
    check(R.verdict_of(carried)[0] == "FAIL",
          "can-fail: with no premise the carried-over state is judged: FAIL")
    carried["premises"] = [(ok3, "bench premise, the board's start: %s" % why3)]
    v, vwhy = R.verdict_of(carried)
    check(v == "NOT EXERCISED" and "the board's start" in vwhy,
          "can-fail: with the premise it is NOT EXERCISED (VOID), not judged -> %s" % v)

    print("the start premise, on its own")
    h = 1000.0
    fresh = [(h - 3, "t=8116s state=PASSTHROUGH | v2c=1 c2v=1 mod=57291 synth=104"),
             (h, "# START RESET SENT host=1000"),
             (h + 0.4, "ESP-ROM:esp32s3-20210327"),
             (h + 0.5, "Vtrux charge interposer"),
             (h + 5.5, "t=5s state=PASSTHROUGH | v2c=400 c2v=165 mod=0 synth=0")]
    ok, why = R.board_start_premise(fresh, h)
    check(ok and "t=5s mod=0 synth=0" in why, "a fresh boot holds -> %s" % why)
    ok, why = R.board_start_premise(fresh[:1] + [fresh[1], fresh[4]], h)
    check(not ok and "no boot line" in why, "no boot line after the start reset -> %s" % why)
    ok, why = R.board_start_premise([(h - 1, "Vtrux charge interposer")] + fresh[:2]
                                    + [(h + 5, "t=8121s state=P | mod=57291 synth=104")], h)
    check(not ok and "no boot line" in why,
          "a boot line from before the start reset does not count -> %s" % why)
    for bad, want in (("mod=0 synth=104", "synth=104"), ("mod=3 synth=0", "mod=3")):
        rows_b = fresh[:4] + [(h + 5.5, "t=5s state=PASSTHROUGH | v2c=400 c2v=165 %s" % bad)]
        ok, why = R.board_start_premise(rows_b, h)
        check(not ok and want in why and "not 0" in why,
              "a first status line with %s fails -> %s" % (want, why))
    ok, why = R.board_start_premise(fresh[:4], h)
    check(not ok and "no status line" in why, "a boot with no status line after it -> %s" % why)
    ok, why = R.board_start_premise(fresh[:4] + [(h + 5.5, "t=5s state=PASSTHROUGH vmax=0mV")], h)
    check(not ok and "carries no mod=/synth=" in why,
          "a status line without the counters fails -> %s" % why)
    # boot-mid-session: only the boot before its own reset counts
    mid = fresh[:3] + [(h + 20, "# RESET SENT host=1020"), (h + 20.4, "Vtrux charge interposer"),
                       (h + 25, "t=5s state=PASSTHROUGH | mod=0 synth=0")]
    ok, why = R.board_start_premise(mid, h, h + 20)
    check(not ok and "no status line" in why,
          "the boot after the scenario's own reset does not stand in for the start -> %s" % why)
    ok, why = R.board_start_premise(fresh, h + 10, h + 5)
    check(not ok and "came before its start reset" in why,
          "the scenario's own reset before the start reset fails -> %s" % why)
    # 40e6's boot-mid-session, as its serial log has it: the reset, a panic
    # on chip reset 0x15, the reboot, the banner, the first status line
    panic = [(h, "# START RESET SENT host=1000"), (h + .4, "ESP-ROM:esp32s3-20210327"),
             (h + .4, "rst:0x15 (USB_UART_CHIP_RESET),boot:0x28 (SPI_FAST_FLASH_BOOT)"),
             (h + .4, "Guru Meditation Error: Core  1 panic'ed"), (h + .4, "Rebooting..."),
             (h + .4, "ESP-ROM:esp32s3-20210327"), (h + .5, "Vtrux charge interposer"),
             (h + .5, "diag st=PASSTHROUGH trip=0 flags=0xc0 mod=0 synth=0"),
             (h + 5.5, "t=5s state=PASSTHROUGH | v2c=400 c2v=165 mod=0 synth=0")]
    ok, why = R.board_start_premise(panic, h)
    check(ok, "a reboot after the reset still holds, on its first status line -> %s" % why)

    print("the premise in evaluate")
    import types
    tmp = Path(scratch_dir.make("board-start-eval"))
    try:
        for n in ("v", "c", "i"):
            (tmp / n).write_text("")
        sc = types.SimpleNamespace(name="x", expect=[("intp_event", "nothing")])
        res = R.evaluate(sc, tmp / "v", tmp / "c", tmp / "i", False, l1=(True, "-"),
                         board_start=(False, "no boot line"))
        v, vwhy = R.verdict_of(res)
        check(v == "NOT EXERCISED" and "bench premise, the board's start: no boot line" in vwhy,
              "evaluate: a start premise that does not hold -> NOT EXERCISED: %s" % vwhy)
        res = R.evaluate(sc, tmp / "v", tmp / "c", tmp / "i", False, l1=(True, "-"),
                         board_start=(True, "boot line"))
        check(R.verdict_of(res)[0] == "FAIL" and
              (True, "bench premise, the board's start: boot line") in res["premises"],
              "evaluate: one that holds is shown and the results are judged")
    finally:
        scratch_dir.remove(str(tmp))


def main():
    print("a board that honours the reset")
    b = Board()
    tap, rows, plain = run_tap(b)
    seq = [(w, v) for w, v, _t in b.lines_log]
    check(seq[:5] == [("dtr", False), ("rts", True), ("dtr", False),
                      ("rts", False), ("dtr", False)],
          "esptool's sequence: DTR low, RTS high (+ dummy DTR), RTS low "
          "(+ dummy DTR) -> %s" % seq[:5])
    t_rts = [t for w, v, t in b.lines_log if w == "rts"]
    check(len(t_rts) >= 2 and 0.18 <= t_rts[1] - t_rts[0] <= 0.35,
          "RTS held 0.2 s -> %.3f s" % (t_rts[1] - t_rts[0]))
    marks = [ln for _h, ln in rows if ln.startswith("#")]
    check(any(m.startswith("# RESET SENT") for m in marks)
          and any(m.startswith("# SERIAL LOST") for m in marks)
          and any(m.startswith("# SERIAL BACK gap=") for m in marks),
          "the stamped copy marks the reset, the loss and the return -> %s"
          % [m[:30] for m in marks])
    # serial_open's order for this host (2026-11-11, adapter characterisation
    # step 7): Windows holds both low before open(); Linux opens with the
    # defaults, then RTS low, then DTR low (the low-before-open order resets
    # the X2 under cdc_acm)
    def quiet(o):
        if os.name == "nt":
            return o[:2] == (False, False)
        after = [(w, v) for w, v, _t in b.lines_log[o[2]:o[2] + 2]]
        return o[:2] == (True, True) and after == [("rts", False), ("dtr", False)]
    check(b.opens and all(quiet(o) for o in b.opens),
          "every reconnect opens in serial_open's no-reset order for this "
          "host, ending with DTR and RTS low (no second reset) -> %s" % b.opens)
    check("Vtrux charge interposer" in plain and "# RESET SENT" in plain,
          "the plain log carries the boot lines and the marker")
    rel = 20.0
    ok, why = R.board_reset_proof(rows, veh(4, 0, rel), tap.reset_host_t,
                                  tap.reset_host_t - rel, db=FakeDb())
    check(ok and "boot line" in why and "4 min before, 0 after" in why,
          "a boot line after the reset and uptime 4 -> 0 prove it -> %s"
          % why)

    print("a board whose port ignores the reset (the can-fail)")
    b2 = Board(honours=False)
    tap2, rows2, _p = run_tap(b2)
    ok, why = R.board_reset_proof(rows2, veh(4, 4, rel), tap2.reset_host_t,
                                  tap2.reset_host_t - rel, db=FakeDb())
    check(not ok and "no boot line" in why and "not 0" in why,
          "no boot line and uptime still 4 min: FAILS -> %s" % why)

    print("a port that never comes back")
    b3 = Board(comes_back=False)
    t0 = time.perf_counter()
    tap3, rows3, _p = run_tap(b3, run_s=1.0)
    check(time.perf_counter() - t0 < 6.0,
          "stop() does not hang while the tap is still reconnecting")
    ok, why = R.board_reset_proof(rows3, veh(4, 0, rel), tap3.reset_host_t,
                                  tap3.reset_host_t - rel, db=FakeDb())
    check(not ok and "no boot line" in why,
          "no serial after the reset fails -> %s" % why)

    print("the proof, on its own")
    h = 1000.0
    good = [(h - 5, "t=290s state=MONITOR"), (h, "# RESET SENT host=1000"),
            (h + 0.6, "# SERIAL BACK gap=0.500 s"),
            (h + 0.7, "Vtrux charge interposer"),
            (h + 5.0, "t=5s state=PASSTHROUGH")]
    ok, why = R.board_reset_proof(good, veh(4, 0, rel), h, h - rel,
                                  db=FakeDb())
    check(ok and "gap=0.500 s" in why and "t=5s" in why,
          "the reconnect gap and the first status line are reported -> %s"
          % why)
    ok, why = R.board_reset_proof(good, veh(1, 0, rel), h, h - rel,
                                  db=FakeDb())
    check(not ok and "cannot show a reset" in why,
          "uptime 1 min before the reset cannot discriminate: FAILS -> %s"
          % why)
    ok, why = R.board_reset_proof(good, veh(4, 0, rel), None, h - rel,
                                  db=FakeDb())
    check(not ok and "no reset was sent" in why, "no reset sent fails")
    pre_banner = [(h - 1, "Vtrux charge interposer")] + good[1:3]
    ok, why = R.board_reset_proof(pre_banner, veh(4, 0, rel), h, h - rel,
                                  db=FakeDb())
    check(not ok and "no boot line" in why,
          "a boot line from BEFORE the reset does not count -> %s" % why)
    check(R.BY_NAME["boot-mid-session"].board_reset_at_s == 20.0 and
          all(s.board_reset_at_s is None for s in R.SCENARIOS
              if s.name != "boot-mid-session"),
          "only boot-mid-session asks for a board reset")

    print("the start order, the acknowledger and the serial lines "
          "(2026-10-14)")
    order = R.start_order(True)
    check(order == ["charger", "vehicle"],
          "a real board: charger_sim first, then vehicle_sim, no "
          "interposer_sim -> %s" % order)
    check(order.index("charger") < order.index("vehicle"),
          "...the charger before the vehicle side (9aaf1e2's vehicle-first "
          "order is refused)")
    check(R.start_order(False) == ["charger", "interposer", "vehicle"],
          "simulated runs keep their order")
    import can
    import diag_cadence as DC
    check(DC.witness_bus_state(True) == can.BusState.ACTIVE,
          "the witness that acknowledges opens ACTIVE")
    check(DC.witness_bus_state(False) == can.BusState.PASSIVE,
          "...and the passive one PASSIVE")
    w = DC.DiagWitness("unused")
    check(w.acks is True,
          "a DiagWitness acknowledges unless asked not to")
    check(w.role == "pcanfd", "a DiagWitness is the PCAN by its bench role pcanfd")
    # by its role, never a channel number or another role (shared/bench SPEC
    # section 8, 2026-11-18): refused before anything opens
    for bad in ("PCAN_USBBUS1", "kvaser", None):
        try:
            DC.DiagWitness("unused", role=bad)
            check(False, "a DiagWitness on %r refused" % (bad,))
        except ValueError:
            check(True, "a DiagWitness on %r refused" % (bad,))
        try:
            R.build_parser().parse_args(
                ["charger-fault-stop", "--external-interposer", "--diag-witness", str(bad)])
            check(False, "--diag-witness %r refused" % (bad,))
        except SystemExit:
            check(True, "--diag-witness %r refused" % (bad,))
    a = R.build_parser().parse_args(
        ["charger-fault-stop", "--external-interposer", "--diag-witness",
         "pcanfd"])
    check(a.diag_witness_mode == "acks" and a.diag_witness == "pcanfd",
          "a board run's witness acknowledges by default")
    a = R.build_parser().parse_args(
        ["charger-fault-stop", "--external-interposer", "--diag-witness",
         "pcanfd", "--diag-witness-mode", "passive"])
    check(a.diag_witness_mode == "passive", "...passive only on request")
    partial_line_case(R)
    wall_cases(R)
    witness_order_cases(R)
    stimulus_cases(R)
    teardown_cases(R)
    no_trip_cases(R)
    priority_cases(R)
    start_reset_cases(R)

    print("\nboard_reset_test: %s" % ("all checks OK" if not FAILS else
                                     "%d FAILED" % len(FAILS)))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
