"""Spec 9, "Bridge watchdog" (2.3; user, 2026-12-04), on the board: the
looptime image's serial command S<ms> stalls one loop pass for <ms> ms with
interrupts on and the task watchdog not reset. A stall longer than T (2 s)
restarts the board, with a task watchdog reset reason and through the
restart guard. A stall shorter than T does not.

The check's form is the charge-interposer reviewer's ruling of 2026-12-05
(item B; the spec text unchanged):
  - the reason: between the stall command and the restart's boot, the USB
    panic report holds ESP-IDF's task watchdog lines ("Task watchdog got
    triggered") and names the bridge task among the tasks that did not
    reset the watchdog; the next ROM line is rst:0xc, with no other reset
    between the command and that boot. Any other panic cause in the same
    window ("Interrupt wdt timeout", "abort() was called", a Guru
    Meditation line, ...) is a FAIL, not a pass;
  - through the restart guard: judged as bench_restart_stop.py judges a
    software restart, on every stall's restart, whatever the reason's
    verdict (the reviewer, 2026-12-05, item B Q2): phase NOACK, the
    charger-side retries stop well before the bring-up; phase ACK, the
    MCP2515 keeps acknowledging from the panic report to the boot. The
    panic report's time is its "Backtrace:" line (ESP-IDF's panic printer,
    which the build keeps when its logs are compiled out); with none, the
    ACK guard is VOID. The can-fail is the same USB chip-reset window (no
    guard runs), which must be SHOWN;
  - the arms: S2500 and S1500, at least 5 cycles each. S1500 shows no
    reset, no boot, no panic report and no task watchdog line.

The bridge task is Arduino's loop task, "loopTask" (spec 12, "9 (no
Arduino)": the bridge runs in Arduino's loop task; arduino-esp32 3.2.1
names it so). The line forms are ESP-IDF v5.4.2's: task_wdt prints
"Task watchdog got triggered. The following tasks/users did not reset the
watchdog in time:", then " - <task> (CPU <n>)" per task. The looptime
image answers "looptime stall: ms=<ms>" before the stall (firmware/README.md,
"looptime") and prints "looptime t=..." once a second.

Each cycle, in each phase (NOACK, then ACK, as bench_restart_stop.py sets
up the Innomaker, the PCAN and the vehicle stream):
  0 s          a USB-Serial-JTAG chip reset (run_scenario's reset_board()),
               boot B1: the hard window (reset -> B1), the can-fail;
  LONG_AT      "S2500": the long window (the command -> boot B2);
  SHORT_AT     "S1500": the short window (WATCH_S from the command).
Boots are bench_restart_stop's: a 0x7F4 whose seconds in state fall back.

    python3.13 -B bench_watchdog.py --self-test
    python3.13 -B bench_watchdog.py --can-fail
    python3.13 -B bench_watchdog.py run --image DIR --restore DIR \
        --port P --out DIR [--cycles N]

PASS only if every hard window of phase NOACK is SHOWN and every long
window (reason, guard) and short window PASSES; a FAIL of the reason or of
a short window FAILS it; a guard FAIL FAILS it with the can-fail shown;
anything else is VOID (exit 3). The X2 gets --restore at the end (the
group's bridge, the coredump partition erased first).

On Linux only in bench.slice; the bench lock is the caller's (the runner's).
Writes DIR/record.txt, the judgement, and DIR/rows.txt.

Tester, 2026-12-05.
"""

import argparse
import os
import sys
import time

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import bench_restart_stop as RS                            # noqa: E402

T_S = 2.0
LONG_MS = 2500
SHORT_MS = 1500
MIN_CYCLES = 5
LONG_AT = 5.0              # after the reset: B1 and its settle
SHORT_AT = 16.0            # after the reset: the long stall's restart done
CYCLE_S = 26.0
WATCH_S = 6.0              # the short window, from its command
ANSWER_S = 1.0             # the answer comes within this of the command
SERIAL_LAG_S = 1.0         # a rst: line may follow its boot's 0x7F4 by this
BRIDGE_TASK = "loopTask"
WDT_CAPTION = "Task watchdog got triggered"
OTHER_CAUSES = ("Interrupt wdt timeout", "abort() was called", "Guru Meditation Error",
                "assert failed", "Stack canary watchpoint", "Brownout detector")
PANIC_MARK = "Backtrace:"
ANY_RESET = "rst:0x"
SW_RESET = "rst:0xc"
LT_LINE = "looptime t="


def answer(ms):
    return "looptime stall: ms=%d" % ms


# ---- judging (pure) ---------------------------------------------------------
def lines_in(stamped, t0, t1, needle):
    return [(h, ln) for h, ln in stamped if t0 <= h <= t1 and needle in ln]


def first_line(stamped, t0, t1, needle):
    got = lines_in(stamped, t0, t1, needle)
    return got[0] if got else None


def long_window(m, can1, stamped):
    """One long window: the stall command at m["long"] to boot B2 before
    m["short"]. -> dict with verdict "PASS" / "FAIL" / "VOID" for the
    reason, its line, and boot / start for the guard judges."""
    w = {"name": m["name"] + " S%d" % LONG_MS, "kind": "crash", "boot": None,
         "start": None, "faults": []}
    t0, t1 = m["long"], m["short"]
    ans = first_line(stamped, t0, t0 + ANSWER_S, answer(LONG_MS))
    if ans is None:
        w["faults"].append("no \"%s\" answer within %.0f s" % (answer(LONG_MS), ANSWER_S))
        w["verdict"], w["line"] = "VOID", "; ".join(w["faults"])
        return w
    bs = RS.boots(can1, t0, t1)
    if not bs:
        w["verdict"] = "FAIL"
        w["line"] = "no boot within %.1f s of S%d: the stall did not restart the board" % (
            t1 - t0, LONG_MS)
        return w
    if len(bs) > 1:
        w["faults"].append("%d boots after S%d, not 1" % (len(bs), LONG_MS))
        w["verdict"], w["line"] = "VOID", "; ".join(w["faults"])
        return w
    w["boot"] = bs[0]
    rsts = lines_in(stamped, t0, bs[0] + SERIAL_LAG_S, ANY_RESET)
    p = first_line(stamped, ans[0], rsts[0][0] if rsts else bs[0] + SERIAL_LAG_S, PANIC_MARK)
    w["start"] = p[0] if p else None
    if not rsts:
        w["faults"].append("no rst: line for the boot")
        w["verdict"], w["line"] = "VOID", "; ".join(w["faults"])
        return w
    r_t, r_ln = rsts[0]
    cap = first_line(stamped, t0, r_t, WDT_CAPTION)
    others = [ln.strip() for c in OTHER_CAUSES for _h, ln in lines_in(stamped, t0, r_t, c)]
    named = cap is not None and any(
        ln.split("task_wdt:", 1)[-1].strip().startswith("- %s " % BRIDGE_TASK)
        for _h, ln in stamped if cap[0] <= _h <= r_t)
    fails = []
    if others:
        fails.append("another panic cause: %s" % others[0])
    if cap is None:
        fails.append("no task watchdog line (\"%s\") before the reset" % WDT_CAPTION)
    elif not named:
        fails.append("the task watchdog lines do not name the bridge task %s" % BRIDGE_TASK)
    if SW_RESET not in r_ln:
        fails.append("the reset is not a software one (%s)" % r_ln.strip())
    if len(rsts) > 1:
        fails.append("%d resets between S%d and the boot" % (len(rsts), LONG_MS))
    txt = "answer %.0f ms after the command; boot %.2f s after it; %s; %s" % (
        (ans[0] - t0) * 1000, bs[0] - t0,
        ("task watchdog %.2f s after the answer" % (cap[0] - ans[0])) if cap else "no task watchdog",
        r_ln.strip())
    w["verdict"] = "FAIL" if fails else "PASS"
    w["line"] = txt + ("" if not fails else ": " + "; ".join(fails))
    return w


def short_window(m, can1, stamped):
    """One short window, WATCH_S from the command at m["short"] ->
    (verdict, line)."""
    t0 = m["short"]
    t1 = t0 + WATCH_S
    ans = first_line(stamped, t0, t0 + ANSWER_S, answer(SHORT_MS))
    if ans is None:
        return "VOID", "no \"%s\" answer within %.0f s" % (answer(SHORT_MS), ANSWER_S)
    fails = []
    bs = RS.boots(can1, t0, t1)
    if bs:
        fails.append("%d boot(s)" % len(bs))
    rs = lines_in(stamped, t0, t1 + SERIAL_LAG_S, ANY_RESET)
    if rs:
        fails.append("a reset (%s)" % rs[0][1].strip())
    cap = lines_in(stamped, t0, t1, WDT_CAPTION)
    if cap:
        fails.append("a task watchdog line")
    others = [ln.strip() for c in OTHER_CAUSES for _h, ln in lines_in(stamped, t0, t1, c)]
    if others:
        fails.append("a panic report (%s)" % others[0])
    if fails:
        return "FAIL", "S%d: %s" % (SHORT_MS, "; ".join(fails))
    after = lines_in(stamped, ans[0] + SHORT_MS / 1000.0, t1, LT_LINE)
    if not after:
        return "VOID", "S%d: no \"%s\" line after the stall: the board did not go on" % (
            SHORT_MS, LT_LINE)
    return "PASS", "S%d: no boot, reset, panic report or task watchdog line in %.0f s; " \
                   "looptime line %.2f s after the answer" % (SHORT_MS, WATCH_S,
                                                              after[0][0] - ans[0])


def hard_window(m, can1):
    bs = RS.boots(can1, m["reset"], m["long"])
    w = {"name": m["name"] + " hard", "kind": "hard", "start": m["reset"],
         "boot": bs[0] if bs else None, "faults": []}
    if not bs:
        w["faults"].append("no power-up round after the reset")
    elif len(bs) > 1:
        w["faults"].append("%d boots after one reset, not 1" % len(bs))
    return w


def judge_phase(marks, can1, stamped, chg=None, sends=None, echoes=None):
    """-> {"hard": [...], "reason": [...], "guard": [...], "short": [...]},
    each [(name, verdict, line)]. chg given: phase NOACK (hard windows and
    the retries judged); else phase ACK (sends, echoes)."""
    out = {"hard": [], "reason": [], "guard": [], "short": []}
    for m in marks:
        lw = long_window(m, can1, stamped)
        out["reason"].append((lw["name"], lw["verdict"], lw["line"]))
        if lw["boot"] is not None:
            gw = {"name": lw["name"], "kind": "crash", "boot": lw["boot"],
                  "start": lw["start"], "faults": []}
            if chg is not None:
                v, ln = RS.judge_noack(gw, chg)
            else:
                v, ln = RS.judge_ack(gw, sends, echoes)
            out["guard"].append((lw["name"], v, ln))
        if chg is not None:
            hw = hard_window(m, can1)
            v, ln = RS.judge_noack(hw, chg)
            out["hard"].append((hw["name"], v, ln))
        v, ln = short_window(m, can1, stamped)
        out["short"].append((m["name"] + " S%d" % SHORT_MS, v, ln))
    return out


def overall(noack, ack):
    """Both phases' judge_phase -> PASS / FAIL / VOID."""
    hard = [v for _n, v, _l in noack["hard"]]
    shown = bool(hard) and all(v == "SHOWN" for v in hard)
    reason = [v for p in (noack, ack) for _n, v, _l in p["reason"]]
    short = [v for p in (noack, ack) for _n, v, _l in p["short"]]
    guard = [v for p in (noack, ack) for _n, v, _l in p["guard"]]
    if "FAIL" in reason or "FAIL" in short:
        return "FAIL"
    if shown and "FAIL" in guard:
        return "FAIL"
    n = len(noack["reason"]) + len(ack["reason"])
    if (shown and reason and short and len(guard) == n
            and all(v == "PASS" for v in reason + short + guard)):
        return "PASS"
    return "VOID"


# ---- the bench --------------------------------------------------------------
def make_tap(R, port, path):
    """run_scenario's SerialTap that also sends a command line (send_cmd,
    with a "STALL SENT" mark)."""
    class CmdTap(R.SerialTap):
        ser = None

        def _open(self, first):
            s = R.SerialTap._open(self, first)
            self.ser = s
            return s

        def send_cmd(self, data):
            if self.ser is None:
                return None
            h = self._mark("STALL SENT %s" % data.decode("ascii").strip())
            self.ser.write(data)
            self.ser.flush()
            return h
    return CmdTap(port, 115200, path)


def cycles(name, tap, n, faults):
    """n cycles of reset, S2500, S1500. -> marks [{name, reset, long, short}]."""
    out = []
    for i in range(n):
        prev = tap.reset_host_t
        tap.reset_board()
        end = time.perf_counter() + 5.0
        while tap.reset_host_t == prev and time.perf_counter() < end:
            time.sleep(0.01)
        if tap.reset_host_t == prev:
            faults.append("%s %d: the reset was not sent" % (name, i + 1))
            time.sleep(CYCLE_S)
            continue
        m = {"name": "%s %d" % (name, i + 1), "reset": tap.reset_host_t}
        time.sleep(max(0.0, m["reset"] + LONG_AT - time.perf_counter()))
        m["long"] = tap.send_cmd(b"S%d\n" % LONG_MS)
        time.sleep(max(0.0, m["reset"] + SHORT_AT - time.perf_counter()))
        m["short"] = tap.send_cmd(b"S%d\n" % SHORT_MS)
        time.sleep(max(0.0, m["reset"] + CYCLE_S - time.perf_counter()))
        if m["long"] is None or m["short"] is None:
            faults.append("%s: a stall command was not sent (port not open)" % m["name"])
            continue
        out.append(m)
    return out


def bench(a):
    import bench_boot_reset_fixture as brf
    import bench_loop_pass as LP
    import bench_mcp_reset as MR
    import bench_usb_host as U
    import diag_cadence
    import run_scenario as R
    brf.need_slice("bench.slice")
    esp = brf.esptool_base(a)
    run = brf.Run(a.out)
    run.note("bench_watchdog run %s; %d cycles a phase" % (
        time.strftime("%Y-%m-%d %H:%M:%S %z"), a.cycles))
    for d in (a.image, a.restore):
        p = os.path.join(os.path.abspath(d), "flasher_args.json")
        run.note("%s sha256 %s" % (p, brf.sha256(p)))
    want = LP.build_id(os.path.abspath(a.image))
    run.note("looptime image build id %s" % want)
    faults, result, tap = [], "VOID", None
    try:
        if not RS.flash(run, esp, a.port, a.baud, os.path.abspath(a.image), erase=False):
            faults.append("the looptime image was not flashed")
            raise RuntimeError("flash")
        bus = MR.open_innomaker(500000)[0]
        gs = bus.gs_usb
        pc = U.Rx(U.open_pcan(True), "pcan")
        tap = make_tap(R, a.port, os.path.join(a.out, "serial.txt"))
        tap.start()
        veh = RS.VehSender(pc.bus)
        time.sleep(RS.SETTLE_S)
        try:
            RS.set_mode(gs, True)
            rx = RS.ChgRx(bus)
            marks_n = cycles("noack", tap, a.cycles, faults)
            rx.stop()
            RS.set_mode(gs, False)
            ech = MR.Echoes(bus)
            snd = MR.Sender(bus, MR.RATE)
            marks_a = cycles("ack", tap, a.cycles, faults)
            snd.stop()
            time.sleep(1.0)
            ech.stop()
        finally:
            veh.stop()
            tap.stop()
            rows = pc.take() if hasattr(pc, "take") else list(pc.rows)
            pc.stop_ev.set()
            pc.t.join(2.0)
            for b in (pc.bus, bus):
                try:
                    b.shutdown()
                except Exception:                          # noqa: BLE001
                    pass
        void = MR.pcan_void(pc)
        if void:
            faults.append(void)
            raise RuntimeError("pcan")
        can1 = [(r[1], r[2], bool(r[3]), bytes(r[4])) for r in rows]
        stamped = diag_cadence.read_stamped(tap.stamped_path)
        f = LP.image_fault(LP.parse(stamped), want)
        if f:
            faults.append(f)
        chg = RS.mapped(rx.rows)
        if chg is None:
            faults.append("too few charger-segment frames to map the Innomaker's clock "
                          "(%d)" % len(rx.rows))
            raise RuntimeError("map")
        ech_t = RS.mapped([(r[0], r[1]) for r in ech.rows]) or []
        sends = [(t, ok) for t, _s, ok in snd.log]
        with open(os.path.join(a.out, "rows.txt"), "w", encoding="utf-8") as fh:
            fh.write("# marks noack %s\n# marks ack %s\n" % (marks_n, marks_a))
            for h, cid, err, data in can1:
                fh.write("pcan %.6f %X %d%s\n" % (h, cid, err, (" " + data.hex())
                                                  if 0x7F4 <= cid <= 0x7F7 else ""))
            for t in chg:
                fh.write("chg %.6f\n" % t)
            for t in ech_t:
                fh.write("echo %.6f\n" % t)
            for t, ok in sends:
                fh.write("send %.6f %d\n" % (t, ok))
        run.note("vehicle stream: %d sent, %d failed; Innomaker error frames %d (noack), "
                 "%d (ack)" % (veh.sent, veh.failed, rx.err, ech.err))
        if len(marks_n) < MIN_CYCLES or len(marks_a) < MIN_CYCLES:
            faults.append("cycles run: noack %d, ack %d; at least %d each" % (
                len(marks_n), len(marks_a), MIN_CYCLES))
        noack = judge_phase(marks_n, can1, stamped, chg=chg)
        ack = judge_phase(marks_a, can1, stamped, sends=sends, echoes=ech_t)
        for title, ph in (("NOACK", noack), ("ACK", ack)):
            for part in ("hard", "reason", "guard", "short"):
                if ph[part]:
                    run.note("== %s %s" % (title, part))
                for n, v, ln in ph[part]:
                    run.note("%-14s %-9s %s" % (n, v, ln))
        result = overall(noack, ack)
    except RuntimeError:
        pass
    except Exception as e:                                 # noqa: BLE001
        faults.append("stopped: %s: %s" % (type(e).__name__, e))
    finally:
        if not RS.flash(run, esp, a.port, a.baud, os.path.abspath(a.restore), erase=True):
            faults.append("the restore image was not flashed")
        time.sleep(RS.SETTLE_S)
        for f in faults:
            run.note("VOID  %s" % f)
        if faults:
            result = "VOID"
        run.note("RESULT: %s" % result)
        run.write()
    return {"PASS": 0, "FAIL": 1}.get(result, 3)


# ---- self-test ----------------------------------------------------------------
def self_test():
    bad = 0

    def check(c, what):
        nonlocal bad
        bad += not c
        print("%s %s" % ("ok   " if c else "FAIL ", what))

    def st(secs):
        return bytes([5, 0, 1, 0, 0xD2, 0, secs & 0xFF, secs >> 8])

    def rnd(t):
        return [(t + k * 0.001, 0x7F4 + k, False, st(0)) for k in range(4)]

    def retries(t0, t1, fps=3000.0):
        return [t0 + i / fps for i in range(int((t1 - t0) * fps))]

    # one cycle: reset 100, B1 100.5, S2500 at 105 (answer 105.01), task
    # watchdog at 107.0, rst:0xc at 107.6, B2 107.4 (the 0x7F4 before the
    # late rst: line), S1500 at 116 (answer 116.01), looptime lines on
    m = {"name": "noack 1", "reset": 100.0, "long": 105.0, "short": 116.0}
    can1 = rnd(100.5) + rnd(107.4)
    wdt = [(107.00, "E (5000) task_wdt: Task watchdog got triggered. The following "
                    "tasks/users did not reset the watchdog in time:"),
           (107.01, "E (5000) task_wdt:  - loopTask (CPU 1)"),
           (107.02, "E (5000) task_wdt: Tasks currently running:"),
           (107.03, "E (5000) task_wdt: CPU 1: loopTask"),
           (107.04, "E (5000) task_wdt: Aborting."),
           (107.05, "Backtrace: 0x4200c11d:0x3fca0ad0 0x4200c872:0x3fca0af0")]
    good = ([(100.3, "ESP-ROM:esp32s3 rst:0x15 (USB_UART_CHIP_RESET)"),
             (105.0, "# STALL SENT S2500"), (105.01, answer(2500))] + wdt
            + [(107.6, "ESP-ROM:esp32s3 rst:0xc (RTC_SW_CPU_RST)"),
               (116.0, "# STALL SENT S1500"), (116.01, answer(1500))]
            + [(110.0 + k, "looptime t=%d n=1000 pass_us=900" % k) for k in range(12)])
    lw = long_window(m, can1, good)
    check(lw["verdict"] == "PASS" and lw["boot"] == 107.4 and lw["start"] == 107.05,
          "long: task watchdog naming loopTask, then rst:0xc, one boot PASS -> %s %s"
          % (lw["verdict"], lw["line"]))
    check(short_window(m, can1, good)[0] == "PASS", "short: no reset and the board goes on PASS")

    def without(lines, needle):
        return [(h, ln) for h, ln in lines if needle not in ln]

    def lv(lines, c1=can1):
        return long_window(m, c1, lines)["verdict"]

    def lw_line(lines):
        return long_window(m, can1, lines)["line"]
    check(lv(without(good, "Task watchdog")) == "FAIL"
          and "no task watchdog line" in lw_line(without(good, "Task watchdog")),
          "long: no task watchdog line FAILS, saying so")
    check(lv(without(good, "- loopTask")) == "FAIL",
          "long: the bridge task not named FAILS")
    check(lv([(h, ln.replace("- loopTask", "- IDLE0")) for h, ln in good]) == "FAIL",
          "long: another task named FAILS")
    check(lv([(h, ln) for h, ln in good if "- loopTask" not in ln]) == "FAIL",
          "long: 'CPU 1: loopTask' (tasks running) alone does not name it")
    for other in ("Guru Meditation Error: Core  1 panic'ed (Interrupt wdt timeout on CPU1).",
                  "abort() was called at PC 0x42001234 on core 1",
                  "assert failed: x.c:12 (0)"):
        check(lv(sorted(good + [(107.3, other)])) == "FAIL",
              "long: another cause in the window FAILS (%s)" % other[:30])
    check(lv([(h, ln.replace("rst:0xc (RTC_SW_CPU_RST)", "rst:0x7 (TG0WDT_SYS_RST)"))
              for h, ln in good]) == "FAIL", "long: a reset not rst:0xc FAILS")
    check(lv(sorted(good + [(106.0, "ESP-ROM:esp32s3 rst:0xc (RTC_SW_CPU_RST)")])) == "FAIL",
          "long: another reset between the command and the boot FAILS")
    two = sorted(good + [(107.5, "ESP-ROM:esp32s3 rst:0xc (RTC_SW_CPU_RST)")])
    check(lv(two) == "FAIL" and "2 resets" in lw_line(two),
          "long: two rst:0xc lines after the task watchdog FAIL as 2 resets")
    check(lv(without(good, "rst:0xc")) == "VOID", "long: no rst: line is VOID")
    check(lv(without(good, answer(2500))) == "VOID", "long: no answer is VOID")
    check(lv(good, rnd(100.5)) == "FAIL", "long: no restart FAILS")
    check(lv(good, rnd(100.5) + rnd(107.4) + rnd(110.0)) == "VOID", "long: two boots VOID")
    # the task watchdog only after the rst: line does not count
    late = [(h + 1.0 if "task_wdt" in ln else h, ln) for h, ln in good]
    check(lv(sorted(late)) == "FAIL" and "no task watchdog line" in lw_line(sorted(late)),
          "long: task watchdog lines after the reset FAIL as none")
    # short
    sv = [short_window(m, c, s)[0] for c, s in (
        (can1 + rnd(118.0), good),
        (can1, sorted(good + [(118.2, "ESP-ROM:esp32s3 rst:0xc (RTC_SW_CPU_RST)")])),
        (can1, sorted(good + [(117.6, wdt[0][1])])),
        (can1, sorted(good + [(117.6, "Guru Meditation Error: Core 1 panic'ed")])),
        (can1, without(good, answer(1500))),
        (can1, without(good, "looptime t=")))]
    check(sv == ["FAIL", "FAIL", "FAIL", "FAIL", "VOID", "VOID"],
          "short: boot, reset, task watchdog, panic FAIL; no answer, silent VOID -> %s" % sv)
    check(short_window(m, can1, sorted(good + [(122.5, "rst:0xc")]))[0] == "FAIL",
          "short: a reset just after the watch, as its rst: line lags, FAILS")
    # hard window, phases, overall
    chg = retries(98.0, 100.495) + retries(100.6, 106.9)
    ph_n = judge_phase([m], can1, good, chg=chg)
    check([v for _n, v, _l in ph_n["hard"]] == ["SHOWN"]
          and [v for _n, v, _l in ph_n["guard"]] == ["PASS"],
          "phase noack: hard SHOWN, guard PASS -> %s" % ph_n)
    nostop = retries(98.0, 100.495) + retries(100.6, 107.39)
    ph_bad = judge_phase([m], can1, good, chg=nostop)
    check([v for _n, v, _l in ph_bad["guard"]] == ["FAIL"],
          "phase noack: retries to the boot FAIL the guard")
    sends = [(107.0 + i * 0.002, True) for i in range(200)]
    echoes = [t for t, _ok in sends]
    ph_a = judge_phase([dict(m, name="ack 1")], can1, good, sends=sends, echoes=echoes)
    check([v for _n, v, _l in ph_a["guard"]] == ["PASS"] and not ph_a["hard"],
          "phase ack: guard PASS from the Backtrace line to the boot, no hard window")
    # sends from the reset to the Backtrace line not echoed: the window starts at it
    early_sends = [(101.0 + i * 0.01, True) for i in range(600)]
    ph_a3 = judge_phase([dict(m, name="ack 1")], can1, good, sends=early_sends + sends,
                        echoes=echoes)
    check([v for _n, v, _l in ph_a3["guard"]] == ["PASS"],
          "phase ack: the window starts at the Backtrace line, not the reset or the answer")
    nobt = without(good, "Backtrace:")
    check([v for _n, v, _l in judge_phase([dict(m, name="ack 1")], can1, nobt, sends=sends,
                                          echoes=echoes)["guard"]] == ["VOID"]
          and [v for _n, v, _l in judge_phase([m], can1, nobt, chg=chg)["guard"]] == ["PASS"],
          "guard: no Backtrace line VOIDS the ack guard only")
    # Q2: the guard is judged on every restart, whatever the reason's verdict
    nowdt = without(good, "Task watchdog")
    norst = without(good, "rst:0xc")
    gv = [[v for _n, v, _l in judge_phase([m], can1, s, chg=c)["guard"]]
          for s, c in ((nowdt, chg), (nowdt, nostop), (norst, nostop))]
    check(gv == [["PASS"], ["FAIL"], ["FAIL"]],
          "guard: judged after a reason FAIL (PASS, FAIL) and a reason VOID with a boot -> %s"
          % gv)
    check(judge_phase([m], rnd(100.5), good, chg=chg)["guard"] == [],
          "guard: not judged when the stall did not restart the board")
    ph_a2 = judge_phase([dict(m, name="ack 1")], can1, good, sends=sends, echoes=echoes[:20])
    check([v for _n, v, _l in ph_a2["guard"]] == ["FAIL"], "phase ack: echoes stop FAIL")
    check(overall(ph_n, ph_a) == "PASS", "overall: all met PASS")
    check(overall(ph_bad, ph_a) == "FAIL", "overall: a guard FAIL with the can-fail shown FAILS")
    early = retries(98.0, 99.0) + retries(100.6, 106.9)
    ph_ns = judge_phase([m], can1, good, chg=early)
    check(overall(ph_ns, ph_a) == "VOID", "overall: the can-fail not shown is VOID")
    check(overall(judge_phase([m], can1, nowdt, chg=early), ph_a) == "FAIL",
          "overall: a reason FAIL FAILS even with the can-fail not shown")
    ph_sf = judge_phase([m], can1 + rnd(118.0), good, chg=chg)
    check(overall(ph_sf, ph_a) == "FAIL", "overall: a short FAIL FAILS")
    ph_v = judge_phase([m], can1, without(good, answer(2500)), chg=chg)
    check(overall(ph_v, ph_a) == "VOID", "overall: a VOID long window is VOID")
    ph_sv = judge_phase([m], can1, without(good, answer(1500)), chg=chg)
    check(overall(ph_sv, ph_a) == "VOID", "overall: a VOID short window among passes is VOID")
    empty = {"hard": [], "reason": [], "guard": [], "short": []}
    check(overall(empty, empty) == "VOID", "overall: nothing measured is VOID")
    check(overall(ph_n, judge_phase([dict(m, name="ack 1")], can1, good, sends=sends,
                                    echoes=echoes[:20])) == "FAIL",
          "overall: an ACK-phase guard FAIL FAILS")
    print("\nbench_watchdog --self-test: %s" % ("all checks OK" if not bad
                                               else "%d FAILED" % bad))
    return 1 if bad else 0


# --can-fail (script_can_fail.py): each edit must make --self-test fail
MUTANTS = [
    ("long: no task watchdog line accepted", "    if cap is None:\n        fails.append",
     "    if False:\n        fails.append"),
    ("long: the bridge task not required", "    elif not named:", "    elif False:"),
    ("long: any task named will do",
     ".strip().startswith(\"- %s \" % BRIDGE_TASK)", ".strip().startswith(\"- \")"),
    ("long: other causes ignored", "    if others:\n        fails.append(\"another panic cause",
     "    if False:\n        fails.append(\"another panic cause"),
    ("long: any reset a software one", "    if SW_RESET not in r_ln:", "    if False:"),
    ("long: a second reset accepted", "    if len(rsts) > 1:", "    if False:"),
    ("long: no restart a pass", "        w[\"verdict\"] = \"FAIL\"\n        w[\"line\"] = \"no boot",
     "        w[\"verdict\"] = \"PASS\"\n        w[\"line\"] = \"no boot"),
    ("long: the panic lines looked for past the reset",
     "    cap = first_line(stamped, t0, r_t, WDT_CAPTION)",
     "    cap = first_line(stamped, t0, r_t + 5.0, WDT_CAPTION)"),
    ("long: no answer accepted", "    if ans is None:\n        w[\"faults\"]",
     "    if False:\n        w[\"faults\"]"),
    ("short: a boot accepted", "    if bs:\n        fails.append", "    if False:\n        fails.append"),
    ("short: a reset accepted", "    if rs:\n        fails.append", "    if False:\n        fails.append"),
    ("short: the rst: lag not allowed for", "    rs = lines_in(stamped, t0, t1 + SERIAL_LAG_S, ANY_RESET)",
     "    rs = lines_in(stamped, t0, t1, ANY_RESET)"),
    ("short: a task watchdog line accepted", "    if cap:\n        fails.append",
     "    if False:\n        fails.append"),
    ("short: a panic report accepted", "    if others:\n        fails.append(\"a panic report",
     "    if False:\n        fails.append(\"a panic report"),
    ("short: a silent board passes", "    if not after:", "    if False:"),
    ("overall: the can-fail not needed",
     "    shown = bool(hard) and all(v == \"SHOWN\" for v in hard)", "    shown = True"),
    ("overall: a reason FAIL needs the can-fail",
     "    if \"FAIL\" in reason or \"FAIL\" in short:", "    if shown and \"FAIL\" in short:"),
    ("overall: a VOID passes", "all(v == \"PASS\" for v in reason + short + guard)",
     "all(v in (\"PASS\", \"VOID\") for v in reason + short + guard)"),
    ("phase: the ack guard from the reset, not the panic",
     "                v, ln = RS.judge_ack(gw, sends, echoes)",
     "                v, ln = RS.judge_ack(dict(gw, start=m[\"reset\"]), sends, echoes)"),
    ("phase: the guard not judged", "        if lw[\"boot\"] is not None:", "        if False:"),
    ("phase: the guard judged only after a reason PASS (Q2)",
     "        if lw[\"boot\"] is not None:", "        if lw[\"verdict\"] == \"PASS\":"),
    ("long: the ack window from the answer, not the Backtrace line",
     "    w[\"start\"] = p[0] if p else None", "    w[\"start\"] = ans[0]"),
]


def main(argv=None):
    ap = argparse.ArgumentParser(prog="bench_watchdog.py")
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--can-fail", action="store_true",
                    help="run the self-test under each of MUTANTS")
    sub = ap.add_subparsers(dest="cmd")
    r = sub.add_parser("run")
    r.add_argument("--image", required=True, help="the looptime build folder")
    r.add_argument("--restore", required=True, help="the bridge build folder flashed at the end")
    r.add_argument("--port", required=True)
    r.add_argument("--out", required=True)
    r.add_argument("--cycles", type=int, default=MIN_CYCLES)
    r.add_argument("--baud", type=int, default=460800)
    r.add_argument("--esptool-argv")
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    if a.can_fail:
        import script_can_fail
        return script_can_fail.run(__file__, MUTANTS)
    if a.cmd == "run":
        if a.cycles < MIN_CYCLES:
            ap.error("--cycles must be at least %d (the reviewer, 2026-12-05)" % MIN_CYCLES)
        return bench(a)
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
