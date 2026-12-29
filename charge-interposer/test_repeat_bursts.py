"""Offline test for the spec 4.1 repeat check: real logs, then mutations.

THE REPEAT IS 60 FRAMES since 2026-12-28 (user, option B); it was 20. The
saved logs below are from 2026-10-04, when the spec said 20, so they are
scored with frames=20 (REAL_FRAMES), and one case shows that today's 60
refuses them. Every synthetic case is at 60.

WHY THIS EXISTS. Rev 1 demanded that `synth` equal exactly 20 per REPEAT.
On `fault-during-override` that is unreachable on a CORRECT core, because
spec 4.1 says "A page-00 frame from the VCU during a repeat ends the
repeat; the VCU's frame is the truth" -- and in that scenario the VCU's
close-out lands inside the burst:

    burst_frames 20 x burst_period_ms 50          = exactly 1,000 ms
    REACT_HOLD_S (VCU flow drop from a mode-3 hold) = exactly 1.0 s

A dead heat by construction, so the achieved count is scheduling jitter.
Measured on the same code: 13 at 1x, 19 at 5x, 7 on the board -- and
`restart-after-standby`, which runs the identical race, won it and sent
all 20. Rev 1 was a check that could only fail there; any threshold
inside 7..20 would have been a coin toss dressed up as a limit.

WHAT IS PROVEN HERE. Passing the real logs mostly shows the check still
says yes to runs it already accepted. The mutations are the half that can
fail, and the two that matter are the ones that must STILL fail: a short
burst with no superseding frame, and a truncated burst in a scenario where
the VCU said nothing. Without those, "accept short bursts" would be
indistinguishable from not checking the count at all.

    py -3.14 projects/vtrux/tools/interposer/test_repeat_bursts.py
    python3.13 projects/vtrux/tools/interposer/test_repeat_bursts.py [run-dir]
"""

import sys
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import run_scenario as R                                    # noqa: E402

import paths                                                # noqa: E402

DEFAULT_RUN = Path(paths.runs_dir()) / "acceptance-1x-2026-10-04"

# Every scenario that declares repeat_bursts_of_20().
REAL = ["evap-override", "evap-override-above-ceiling",
        "evap-override-early-bms", "evap-override-imbalanced",
        "evap-override-16a", "fault-during-override",
        "hard-ceiling-failsafe"]

REAL_FRAMES = 20             # spec 4.1 when the saved logs were recorded

failures = 0


def check(cond, what):
    global failures
    print(("  ok  " if cond else "FAIL  ") + what)
    if not cond:
        failures += 1


def refuses(intp, veh, fragment, what, chg="", frames=None):
    ok, why = R._repeat_bursts(intp, veh, frames=frames, chg_text=chg)
    if ok:
        check(False, "%s -- but the check PASSED it: %s" % (what, why))
    else:
        check(fragment in why,
              "%s -> %s" % (what, why if fragment in why
                            else "WRONG REASON: " + why))


# Spec 8.3 fields (7078b5e / 817f7cf): the sims now write REPEAT as the
# board does, `REPEAT: <name> a=flow b=mode c=frames`, and the end as
# `REPEAT ended a=sent b=announced c=code`. The saved acceptance logs below
# predate that, so they are converted on read -- the start line only; they
# have no end lines -- and the unconverted text is itself a case: the
# harness must no longer read the old prose as a REPEAT.
OLD_REPEAT = re.compile(r"REPEAT: (the VCU's standing page-00 command to the "
                        r"charger), flow (\d+) mode (\d+), (\d+) frames")


def modernise(text):
    return OLD_REPEAT.sub(r"REPEAT: \1 a=\2 b=\3 c=\4", text)


# firmware/README.md "Why a repeat ended": the c codes, by the words the
# per-burst scorer reports
END_CODE = {"complete": 0, "superseded by the VCU's page 00": 1,
            "abandoned on session reset": 2, "replaced by a new repeat": 3}


def end(e):
    """'9 of 20, superseded by the VCU's page 00' -> 'a=9 b=20 c=1'; a
    string already in a=/b=/c= form passes through (unknown codes)."""
    if e.startswith("a="):
        return e
    counts, why = e.split(", ", 1)
    sent, ann = counts.split(" of ")
    return "a=%s b=%s c=%d" % (sent, ann, END_CODE[why])


def main():
    run = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_RUN
    print("--- spec 4.1 repeat check, burst = %d x %d ms = %d ms ---"
          % (R.BURST_FRAMES, R.BURST_MS // R.BURST_FRAMES, R.BURST_MS))
    print("run: %s\n" % run)

    missing = [n for n in REAL
               if not (run / ("%s.interposer.log" % n)).exists()]
    if missing:
        print("TEST FAULT: no saved logs for %s under %s. This test asserts "
              "nothing without them, so it reports a fault rather than a "
              "pass." % (", ".join(missing), run))
        return 2

    def logs(name, convert=True):
        intp = (run / ("%s.interposer.log" % name)).read_text(errors="replace")
        return ((modernise(intp) if convert else intp),
                (run / ("%s.vehicle.log" % name)).read_text(errors="replace"))

    print("real logs -- every scenario that declares the check:")
    for name in REAL:
        intp, veh = logs(name)
        ok, why = R._repeat_bursts(intp, veh, frames=REAL_FRAMES)
        check(ok, "%-30s %s" % (name, why))
    refuses(intp, veh, "not 60", "a real log of 20-frame repeats judged at "
            "today's spec")

    # The regression, stated as its own assertion.
    intp, veh = logs("fault-during-override")
    ok, why = R._repeat_bursts(intp, veh, frames=REAL_FRAMES)
    check(ok and "synth 13 of 20" in why,
          "fault-during-override passes AND the achieved count 13 is in the "
          "why-string, so a drift to 3 would still be visible")
    check(ok and "superseded at" in why,
          "and it names the superseding frame, so the excuse is evidenced "
          "rather than assumed")

    # A complete run must not be reported as superseded.
    intp2, veh2 = logs("restart-after-standby") if (
        run / "restart-after-standby.interposer.log").exists() else (None, None)
    if intp2 is not None:
        ok2, why2 = R._repeat_bursts(intp2, veh2, frames=REAL_FRAMES)
        check(ok2 and "every one complete" in why2,
              "restart-after-standby runs the same 1 s race, won it, and is "
              "reported as complete -- not as excused")

    print("\nmutations -- each must be rejected, for its own reason:")

    # THE ONE THAT MATTERS. Same short burst, no cause in the vehicle log.
    veh_nocause = "\n".join(
        l for l in veh.splitlines()
        if "VCU: commanding" not in l and "VCU: dropping energy flow" not in l)
    refuses(intp, veh_nocause, "superseded the repeat",
            "13 of 20 with the VCU's close-out removed, so nothing "
            "superseded it", frames=REAL_FRAMES)

    # A normal release burst, truncated, in a scenario the VCU was silent in.
    intp_ov, veh_ov = logs("evap-override")
    import re as _re
    intp_cut = _re.sub(r"synth=20\b", "synth=6", intp_ov)
    assert "synth=6" in intp_cut, "fixture did not mutate"
    refuses(intp_cut, veh_ov, "superseded the repeat",
            "a release burst cut to 6 of 20 with no VCU page 00 anywhere "
            "near it", frames=REAL_FRAMES)

    # More sent than announced.
    refuses(_re.sub(r"synth=20\b", "synth=33", intp_ov), veh_ov,
            "exceeds the", "synth 33 against one announced burst of 20",
            frames=REAL_FRAMES)

    # A REPEAT that announces the wrong shape.
    five = _re.sub(r"(REPEAT: [^\n]*? c=)20\b", r"\g<1>5", intp_ov)
    assert five != intp_ov, "fixture did not mutate"
    refuses(five, veh_ov, "not 20", "a REPEAT announcing 5 frames instead "
            "of 20 (c=5)", frames=REAL_FRAMES)
    # The frame count is c, not a or b: flow 1 / mode 1 must not be read as
    # the burst length (the field-order can-fail for REPEAT_EV_T).
    flowc = _re.sub(r"(REPEAT: [^\n]*?) a=(\d+) b=(\d+) c=20\b",
                    r"\1 a=20 b=\3 c=\2", intp_ov)
    assert flowc != intp_ov, "fixture did not mutate"
    refuses(flowc, veh_ov, "not 20", "a REPEAT whose 20 sits in a= (flow) "
            "and 1 in c=: c is the frame count", frames=REAL_FRAMES)
    # The OLD prose form is not read any more: the saved log unconverted.
    raw_ov, _v = logs("evap-override", convert=False)
    refuses(raw_ov, veh_ov, "nothing here to be right about",
            "the saved log in the old prose form (', 20 frames') is no "
            "longer read as a REPEAT", frames=REAL_FRAMES)

    # No tally at all is not a pass.
    refuses(_re.sub(r"final state=\w+.*", "final state=PASSTHROUGH", intp_ov),
            veh_ov, "no final synth counter",
            "the core printed no synth tally", frames=REAL_FRAMES)

    # No REPEAT at all is not a pass either.
    refuses("12:00:00 intp nothing here\n", veh_ov, "nothing here to be "
            "right about", "a log with no REPEAT event")

    # ---- per-burst scoring, on logs that CARRY the end lines -------------
    #
    # The saved acceptance logs predate machine.py's REPEAT-ended line, so
    # everything above exercises the AGGREGATE path. The aggregate cannot
    # attribute a shortfall: the review session passed a real two-burst log
    # with synth 21 of 40 (20-frame repeats) and one superseding frame inside burst 1's window,
    # which fits equally well with burst 2 sending 1 frame for no reason.
    # These cases are synthetic because no saved log has the end lines yet.
    print("\nper-burst scoring (logs that carry the end lines):")

    def log2(e1="60 of 60, complete", e2="60 of 60, complete", synth=120,
             drop_second_end=False):
        rows = [
            "14:18:27 intp [OVERRIDE] REPEAT: the VCU's standing page-00 "
            "command to the charger a=1 b=1 c=60",
            "14:18:28 intp [OVERRIDE] REPEAT ended " + end(e1),
            "15:12:47 intp [TERMINATED] REPEAT: the VCU's standing page-00 "
            "command to the charger a=1 b=3 c=60",
        ]
        if not drop_second_end:
            rows.append("15:12:48 intp [TERMINATED] REPEAT ended " + end(e2))
        rows.append("15:30:00 intp final state=PASSTHROUGH  fwd v->c=1 "
                    "c->v=1 modified=0 synth=%d" % synth)
        return "\n".join(rows) + "\n"

    # A vehicle log with a VCM page 00 inside BURST 1's window only. The
    # model's lines start "VCM: " (shared/models from 2026.12.28.12); the
    # saved run's above start "VCU: ", so both forms are read here.
    veh_b1 = ("14:18:27 veh VCM: commanding CHARGER (page 00)\n"
              "16:00:00 veh VCM: commanding STAND_BY (session over)\n")
    # ... and one inside BURST 2's window only.
    veh_b2 = ("15:12:47 veh VCM: dropping energy flow, mode left at "
              "CHARGER_LOW_POWER\n")

    ok, why = R._repeat_bursts(log2(), veh_b1, )
    check(ok and why.startswith("per-burst:"),
          "two complete bursts summing to synth 120 pass, and are scored "
          "per-burst rather than in aggregate -> %s" % why)

    ok, why = R._repeat_bursts(
        log2(e2="9 of 60, superseded by the VCU's page 00", synth=69), veh_b2)
    check(ok and "burst 2" in why and "superseded" in why,
          "burst 2 short WITH a VCU page 00 in ITS OWN window passes -> %s"
          % why)

    # THE EXACT HOLE. Burst 2 claims it was superseded, but the only VCU
    # frame is in burst 1's window. The aggregate passed this; per-burst
    # must not.
    refuses(log2(e2="1 of 60, superseded by the VCU's page 00", synth=61),
            veh_b1, "burst 2 at 15:12:47 reports SUPERSEDED",
            "burst 2 claims superseded but the VCU frame is in BURST 1's "
            "window (the aggregate hole)")

    refuses(log2(e2="1 of 60, superseded by the VCU's page 00", synth=61),
            "14:00:00 veh nothing relevant\n",
            "does not get to excuse it",
            "a SUPERSEDED end with no VCU page 00 anywhere")

    refuses(log2(synth=117), veh_b1, "sum to 120 but the core's final synth",
            "per-burst counts summing to 120 against a final synth of 117")

    refuses(log2(drop_second_end=True, synth=120), veh_b1,
            "never reported how it ended",
            "two REPEATs but only one end line")

    refuses(log2(e1="13 of 60, complete", synth=73), veh_b1,
            "reports COMPLETE but sent 13",
            "an end claiming COMPLETE while short")

    refuses(log2(e1="61 of 60, complete", synth=121), veh_b1,
            "more than it announced",
            "a burst sending 61 of an announced 60")

    # ABANDONED (spec 4.1, 2026-10-07): legal only when a spec 6.1 session
    # boundary is witnessed inside the burst's window -- the VCU's STAND_BY
    # or EXPORT, the pilot timer going back to 0 (charger_sim's HANDLE
    # PULLED / REPLUGGED), or the charger silent for 20 s. Until 2026-10-08
    # every ABANDONED end failed, pending that text (tracker F item 1).
    ab = log2(e2="3 of 60, abandoned on session reset", synth=63)
    board_ab = log2(e2="a=3 b=60 c=2", synth=63)
    veh_sb2 = veh_b1 + "15:12:48 veh VCM: commanding STAND_BY (session over)\n"
    chg_pull = ("15:12:48 chg charger: PILOT TIMER BACK TO 0 at t=900.6s, "
                "0.2 s after the VCM's STAND_BY\n")
    chg_pulled_only = ("15:12:48 chg charger: HANDLE PULLED at t=900s "
                       "(shutdownSource 11)\n")
    chg_silent = "15:12:27 chg charger: GOING SILENT at t=880s -- no further\n"

    refuses(ab, veh_b1, "neither log shows",
            "a burst ended 'abandoned on session reset' with no boundary "
            "anywhere near it (the only STAND_BY is at 16:00:00)")
    refuses(board_ab, veh_b1, "neither log shows",
            "the board's code 2 (abandoned) with no witness")
    for intp, form in ((ab, "prose"), (board_ab, "board code 2")):
        ok, why = R._repeat_bursts(intp, veh_sb2)
        check(ok and "abandoned, boundary VCU STAND_BY" in why,
              "%s: ABANDONED at 3 of 60 passes with the VCU's STAND_BY at "
              "15:12:48 inside the window -> %s" % (form, why))
    ok, why = R._repeat_bursts(ab, veh_b1, chg_text=chg_pull)
    check(ok and "pilot timer back to 0" in why,
          "ABANDONED passes with the pilot timer back to 0 in the charger "
          "log inside the window -> %s" % why)
    refuses(ab, veh_b1, "neither log shows",
            "a HANDLE PULLED line alone no longer witnesses a step-back: "
            "since spec 9 of 2026-10-08 the timer holds at the pull and "
            "returns to 0 after the STAND_BY", chg=chg_pulled_only)
    ok, why = R._repeat_bursts(ab, veh_b1, chg_text=(
        "15:12:48 chg charger: HANDLE REPLUGGED at t=900s, pilot timer back "
        "to 0 (new session)\n"))
    check(ok and "pilot timer back to 0" in why,
          "a replug (timer restarted from 0) witnesses it -> %s" % why)
    refuses(ab, veh_b1, "neither log shows",
            "the same log with the charger log withheld -- the witness has "
            "to come from the charger log, not appear by accident")
    ok, why = R._repeat_bursts(ab, veh_b1, chg_text=chg_silent)
    check(ok and "charger silent since 15:12:27" in why,
          "ABANDONED passes when the 20 s charger-silence boundary "
          "(GOING SILENT at 15:12:27) falls inside the window -> %s" % why)
    refuses(ab, veh_b1, "neither log shows",
            "charger silent from 15:12:00 -- its boundary at 15:12:20 is "
            "before the burst, so it cannot have cut it",
            chg="15:12:00 chg charger: GOING SILENT at t=850s\n")
    refuses(ab, veh_b1 + "15:12:48 veh VCM: commanding CHARGER_LOW_POWER "
            "(ceiling)\n", "neither log shows",
            "a VCU page 00 that is not STAND_BY or EXPORT is no session "
            "boundary, so it does not witness ABANDONED")
    refuses(log2(e2="60 of 60, abandoned on session reset", synth=120),
            veh_sb2, "nothing left to send",
            "ABANDONED claiming all 60 sent, witness or not")
    refuses(log2(e2="a=3 b=60 c=7", synth=63),
            veh_sb2, "does not account for",
            "an end code the harness does not know (c=7), even with a "
            "boundary in the window")
    import inspect
    src = inspect.getsource(R.evaluate)
    check("_repeat_bursts(intp_wall, veh, chg_text=chg)" in src,
          "evaluate() hands the charger log to the repeat scorer, so the "
          "pilot and silence witnesses can be found in a real run")
    # ...and on a board run the core's lines in HH:MM:SS form (2026-10-15:
    # the plain board log has no time of day, so no burst could be placed)
    check("board_text_wall(stamped)" in src
          and "_released_into_hold(chg, intp_wall)" in src
          and "intp_wall=intp_wall" in src,
          "evaluate() gives the repeat, the release-into-hold and the "
          "fault-or-flow checks the board's wall-stamped lines")

    # The board's own line form ("[t] STATE REPEAT ended a= b= c=", no host
    # clock) is read by the same key, so a hardware log is not demoted to
    # the aggregate.
    ends = R._burst_ends("[  12.345] OVERRIDE REPEAT ended a=9 b=60 c=1\n")
    check(ends == [(9, 60, "superseded by the VCU's page 00")],
          "the board's line form of the end is read: a=sent b=announced "
          "c=code -> %r" % (ends,))
    # Field order: a is what went, b what was announced. Swapped, 60 sent of
    # 9 announced must not pass as a complete burst.
    refuses(log2(e1="a=60 b=9 c=0", synth=69), veh_b1, "",
            "an end line with a and b swapped (60 sent of 9 announced)")
    # The old prose end line is not read any more.
    check(R._burst_ends("14:18:28 intp REPEAT ended: 9 of 20, superseded by "
                        "the VCU's page 00\n") is None,
          "the OLD prose end line ('REPEAT ended: 9 of 20, ...') is no "
          "longer read as an end")

    # And the saved logs must still take the aggregate path, labelled.
    intp_fd, veh_fd = logs("fault-during-override")
    ok, why = R._repeat_bursts(intp_fd, veh_fd, frames=REAL_FRAMES)
    check(ok and why.startswith("aggregate (no end lines)"),
          "a log recorded before the end lines existed is scored in "
          "aggregate AND says so, so nobody reads it as per-burst")

    # ------------------------------------------------------------------
    # SPEC 4.1, 2026-10-05: "A repeat that starts while another is still
    # being sent replaces it: the earlier one stops there, the frames it
    # already sent stand, and only the new command continues."
    #
    # The witness for a REPLACED end is the NEXT REPEAT, and it has to be
    # inside the replaced burst's own window -- the same shape as the
    # SUPERSEDED rule, where the witness is the vehicle log. Without the
    # window the label would excuse any short burst that happens to be
    # followed by another repeat later in the run, which is most of them.
    print("\nspec 4.1 replaced (a repeat starting over one in flight):")

    def log_repl(gap_s=0, sent=9, e2="60 of 60, complete", synth=None,
                 drop_next_repeat=False):
        """Burst 1 replaced `gap_s` seconds after it opened at 14:18:27."""
        if synth is None:
            synth = sent + 60
        t2 = "14:18:%02d" % (27 + gap_s)
        rows = [
            "14:18:27 intp [OVERRIDE] REPEAT: the VCU's standing page-00 "
            "command to the charger a=1 b=1 c=60",
            "%s intp [OVERRIDE] REPEAT ended a=%d b=60 c=3" % (t2, sent),
        ]
        if not drop_next_repeat:
            rows.append("%s intp [SAFE] REPEAT: the VCU's standing page-00 "
                        "command to the charger a=1 b=3 c=60" % t2)
            rows.append("%s intp [SAFE] REPEAT ended %s" % (t2, end(e2)))
        rows.append("15:30:00 intp final state=SAFE  fwd v->c=1 "
                    "c->v=1 modified=0 synth=%d" % synth)
        return "\n".join(rows) + "\n"

    # No vehicle page 00 anywhere: a REPLACED end must stand on the next
    # REPEAT alone, and must not be quietly rescued by the SUPERSEDED rule.
    veh_none = "14:00:00 veh nothing relevant\n"

    ok, why = R._repeat_bursts(log_repl(gap_s=0), veh_none)
    check(ok and "replaced" in why and "burst 1" in why,
          "burst 1 replaced in the same second, next REPEAT inside its "
          "window, passes with no VCU frame involved -> %s" % why)

    # Replacements at any point of the burst. Both logs are stamped to the
    # second, so an offset inside one second collapses onto it, and the
    # 3,000 ms boundary lands on gap 3. Such runs were CORRECT, and both the
    # old and the new scoring failed them before the end line existed -- two
    # REPEATs with one end between them.
    for sent, gap in ((2, 0), (9, 0), (19, 0), (21, 1), (59, 2)):
        ok, why = R._repeat_bursts(log_repl(gap_s=gap, sent=sent), veh_none)
        check(ok, "a replacement %d frames in is a PASS now that the end "
                  "line exists (was: 2 REPEATs, 1 end) -> %s" % (sent, why))
    ok, why = R._repeat_bursts(log_repl(gap_s=3), veh_none)
    check(ok, "and at the 3,000 ms boundary, three seconds later, still "
              "inside the window -> %s" % why)

    # MUST FAIL 1: nothing replaced it.
    refuses(log_repl(drop_next_repeat=True, synth=9), veh_none,
            "no later REPEAT exists",
            "a REPLACED end with no following REPEAT at all")

    # MUST FAIL 2: the next REPEAT is outside the replaced burst's window,
    # so burst 1 had already finished or been abandoned and REPLACED is
    # the wrong reason. gap 5 s against a 3,000 ms burst plus the one
    # second of log resolution.
    refuses(log_repl(gap_s=5), veh_none,
            "outside its window",
            "a REPLACED end whose next REPEAT starts after the window")

    # MUST FAIL 3: a burst with nothing left to send cannot be replaced --
    # the hook only fires with frames still owed, so this contradicts the
    # code that writes the line.
    refuses(log_repl(gap_s=0, sent=60), veh_none,
            "cannot be replaced",
            "a REPLACED end claiming it sent all 60 of 60")

    # MUST FAIL 4: the replaced frames count toward synth, so a final
    # synth that omits them is a run whose own numbers disagree.
    refuses(log_repl(gap_s=0, sent=9, synth=60), veh_none,
            "final synth",
            "a final synth of 60 that omits the 9 replaced frames")

    print("\nthe window:")
    check(R._burst_window("00:00:10") == (10, 14)
          and R._burst_window("00:00:10", REAL_FRAMES) == (10, 12),
          "60 frames x 50 ms and one second of log resolution: 4 s; the "
          "saved logs' 20 frames: 2 s")
    ok, _w = R._repeat_bursts(
        log2(e2="59 of 60, superseded by the VCU's page 00", synth=119),
        "15:12:50 veh VCM: dropping energy flow, mode left at "
        "CHARGER_LOW_POWER\n")
    check(ok, "a VCU page 00 in the burst's third second ends it: inside "
              "the window")
    refuses(log2(e2="59 of 60, superseded by the VCU's page 00", synth=119),
            "15:12:52 veh VCM: dropping energy flow, mode left at "
            "CHARGER_LOW_POWER\n", "does not get to excuse it",
            "a VCU page 00 5 s after the burst began cannot have ended it")
    hits = R._page00_in_burst(veh, "02:13:37", REAL_FRAMES)
    # Two page-00 changes share that second -- the flow drop and the
    # STAND_BY command -- so the window returns both. Asserting a
    # single-element list here failed on the real log, which was the
    # assertion being wrong rather than the window.
    check(set(hits) == {"02:13:38"} and len(hits) == 2,
          "both of the VCU's page-00 changes at 02:13:38 fall inside the "
          "burst opened at 02:13:37 (got %s)" % hits)
    check(R._page00_in_burst(veh, "02:10:00", REAL_FRAMES) == [],
          "and a burst three minutes earlier finds nothing, so the window "
          "is a window and not a whole-log search")

    # repeat_ended(): the coverage-gap scenarios' required end (tester,
    # 2026-10-16). It must find its own reason, short of 60, and nothing
    # else, so a run whose race went the other way FAILS rather than
    # passing on the other checks.
    print("\nrepeat_ended (the named end a scenario requires):")

    def matches(exp, line):
        kind, pat = exp
        return kind == "intp_event" and re.search(pat, line) is not None
    line = "[2505312] OVERRIDE     REPEAT ended a=%d b=60 c=%d"
    for sent in (0, 6, 12, 59):
        check(matches(R.repeat_ended(1), line % (sent, 1)),
              "repeat_ended(1) finds a SUPERSEDED end at %d of 60" % sent)
    check(matches(R.repeat_ended(0, short=False), line % (60, 0)),
          "repeat_ended(0, short=False) finds a COMPLETE end at 60 of 60")
    check(not matches(R.repeat_ended(0, short=False),
                      "[1] OVERRIDE     REPEAT ended a=20 b=20 c=0"),
          "can fail: a COMPLETE end of the 20-frame repeat (until "
          "2026-12-28) is not one")
    for exp, sent, code, what in (
            (R.repeat_ended(1), 60, 0, "a COMPLETE end (the race lost)"),
            (R.repeat_ended(1), 60, 1, "a SUPERSEDED end claiming 60 of 60"),
            (R.repeat_ended(1), 12, 3, "a REPLACED end"),
            (R.repeat_ended(1), 12, 10, "reason 10 (not 1)"),
            (R.repeat_ended(3), 12, 2, "a RESET end, for REPLACED"),
            (R.repeat_ended(2), 12, 1, "a SUPERSEDED end, for RESET"),
            (R.repeat_ended(0, short=False), 59, 0, "59 sent, for COMPLETE")):
        check(not matches(exp, line % (sent, code)),
              "can fail: it does not accept %s" % what)

    # release_repeat_complete(): spec 9, the termination scenarios. The
    # override's own repeat comes first and must not stand in for the
    # release's.
    print("\nrelease_repeat_complete (spec 9, the release's repeat):")

    def rel_log(ov="a=60 b=60 c=0", rel="a=60 b=60 c=0", release=True,
                repeat=True, ended=True):
        rows = ["10:00:00 intp [OVERRIDE] REPEAT: the VCU's standing page-00 "
                "command to the charger a=1 b=1 c=60",
                "10:00:03 intp [OVERRIDE] REPEAT ended " + ov]
        if release:
            rows.append("10:30:00 intp [HOLD] RELEASE: the VCU's Low Power "
                        "now reaches the charger; the setpoint is ours a=610 "
                        "b=0 c=0")
        if repeat:
            rows.append("10:30:00 intp [HOLD] REPEAT: the VCU's standing "
                        "page-00 command to the charger a=1 b=3 c=60")
        if ended:
            rows.append("10:30:03 intp [HOLD] REPEAT ended " + rel)
        return "\n".join(rows) + "\n"

    ok, why = R._release_repeat_complete(rel_log())
    check(ok, "the release's repeat COMPLETE at 60 of 60 passes -> %s" % why)
    ok, why = R._release_repeat_complete(rel_log(ov="a=9 b=60 c=3"))
    check(ok, "...whatever the override's own repeat did (4.1's judge has "
              "that one) -> %s" % why)
    for kw, frag, what in (
            (dict(rel="a=20 b=60 c=1"), "superseded",
             "a release repeat the VCU cut at 20 of 60, witness or not"),
            (dict(rel="a=20 b=20 c=0"), "20 of 20",
             "a COMPLETE repeat of 20 frames"),
            (dict(rel="a=59 b=60 c=0"), "59 of 60",
             "COMPLETE claimed at 59 of 60"),
            (dict(ended=False), "no end line",
             "no end line after the release: the override's end does not "
             "count"),
            (dict(repeat=False, ended=False), "no REPEAT after",
             "no repeat after the release"),
            (dict(release=False), "never logged a RELEASE", "no release")):
        ok, why = R._release_repeat_complete(rel_log(**kw))
        check(not ok and frag in why, "can fail: %s -> %s" % (what, why))

    if failures:
        print("\n%d failure(s)" % failures)
        return 1
    print("\ntest_repeat_bursts: all checks OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
