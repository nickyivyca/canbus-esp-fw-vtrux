#!/usr/bin/env python3
"""Tests for suite_judges.py, on the accepted e3d9437 baseline's own run files.

    GI_BASELINE_DIR=<reverse-it>/projects/vtrux/notes/artifacts/gen-inhibit/runs/baseline_e3d9437 \
        py -3.14 test_suite_judges.py

1. Every judge, run on the e3d9437 run files, gives the verdict and every figure of
   suite_index_e3d9437.json, which was written by hand from baseline_run_list.md.
   The index and the judges agree in both directions: no judge without an entry,
   no entry without a judge unless it is NOT-RUN.
2. Each judge can fail: one edit to a copy of its files (a verdict word, a count)
   must turn its verdict to the one named, and no other check's verdict may move.
3. With no files, every judge says ERROR, never PASS; so does a judge that raises
   or returns nothing.

Copies go to the worktree's scratch/. Gen-inhibit tester, 2026-10-18.
"""
import json
import os
import re
import shutil
import sys
# no bytecode anywhere below this process: a child importing the pinned core must not write
# __pycache__ into its read-only checkout (charge-interposer tester, 2026-11-16)
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

HERE = os.path.dirname(os.path.abspath(__file__))


def _bench_gi_paths():
    """bench/gi_paths (scratch folders and their removal, AGENTS.md "Removing scratch"),
    from the worktree that holds this file, found by walking up to its .git: a mutant's
    copy of this file in scratch/ has no bench/ beside it."""
    if "gi_paths" in sys.modules:
        return sys.modules["gi_paths"]
    d = os.path.dirname(os.path.abspath(__file__))
    while not os.path.exists(os.path.join(d, ".git")):
        if os.path.dirname(d) == d:
            raise RuntimeError("%s is in no git worktree" % __file__)
        d = os.path.dirname(d)
    sys.path.append(os.path.join(d, "gen-inhibit", "tools", "bench"))
    import gi_paths
    return gi_paths


gi_paths = _bench_gi_paths()


def scratch_dir(name):
    """This run's own folder in the worktree's gitignored scratch/ (AGENTS.md "Files and
    folders"), never the system temp folder: bench/gi_paths.scratch()'s, removed with its
    owner file when the run ends, pass or fail (AGENTS.md "Removing scratch")."""
    return gi_paths.scratch(name, start=__file__)
sys.path.insert(0, HERE)
import suite_judges as J   # noqa: E402

FAILS = []


def check(name, fn, info=None):
    try:
        ok = fn()
    except Exception as e:      # a check that raises is a failed check, said so
        ok, info = False, "%s: %s" % (type(e).__name__, e)
    print("%s %s%s" % ("ok  " if ok else "FAIL", name, "" if ok else "  -- %s" % (info,)))
    if not ok:
        FAILS.append(name)


# An E4 arm as e4_device_calibration.py printed it before 2026-10-29 when it voided the arm
# on the old trail-window count (B22's arm b, step 1a's re-run): the "wire agrees" line
# gives way to the mismatch, and the void banner comes after the device's figures. Since
# 2026-10-29 (gen-inhibit reviewer) that count voids nothing: such a record is judged as an
# unvoided arm, on provenance.
B22_VOID_ATTR = [
    (r"^  wire agrees with the device: 8983 transmitted, 8983 seen \(zero-torque 0x051\)$",
     "  MISMATCH: the device reports tx_ok=8983 but the witness attributes 8982 zero-torque 0x051 frames to us."),
    (r"^(  device rx_gap us: .*)$",
     "\\g<1>\n  ---- ARM VOID: the figures above do not support a verdict ----\n"
     "       - attribution disagrees with the device: tx_ok=8983, witness attributes 8982"),
]
# An arm voided for a reason that still voids: replay frames the adapter refused.
B22_VOID = [
    (r"^(  device rx_gap us: .*)$",
     "\\g<1>\n  ---- ARM VOID: the figures above do not support a verdict ----\n"
     "       - 3 replay frames were refused by the adapter, so the stimulus is incomplete"),
]
# Both reasons: the refusal still voids the arm.
B22_VOID_BOTH = [
    B22_VOID_ATTR[0],
    (r"^(  device rx_gap us: .*)$",
     "\\g<1>\n  ---- ARM VOID: the figures above do not support a verdict ----\n"
     "       - attribution disagrees with the device: tx_ok=8983, witness attributes 8982\n"
     "       - 3 replay frames were refused by the adapter, so the stimulus is incomplete"),
]

# B11raw_window_judge.txt (topic (E)): arm 1's OBSERVE POST's verdict, and every POST passing
B11RAW_ARM1_POST1 = (r'^(== B11raw_e4_quiesce_inhibit_e3d9437_20261017T010417_arm1\.json.*\n  \{"at_s": 10\.0, .*?'
                     r'"verdict": )"VOID"')
B11RAW_ARM1_POST1_P = B11RAW_ARM1_POST1[:-len('"VOID"')] + '"PASS"'
B11RAW_ALL_PASS = (r'"verdict": "VOID"', '"verdict": "PASS"')

# B5_livetrain_p2000_run1's re-judgement with its arm 0 back to what the run's own lines read
# (judged from the jammer's ACK): the edits that read an arm's reason start from it.
B5_RJ1 = r"B5_livetrain_p2000_run1_rejudged\.txt"
B5_NOTLIVE = (r"^(arm 0 \(replay [\d.]+/s\): )SEE A/B/C \| A: PASS: trip 6 latched \| B: PASS \| "
              r"C: NOT REACHED \(no bus_off sample\)", r"\g<1>INCONCLUSIVE | the device was not live at the start of the jam")

# (check, folder, file regex, line regex, replacement, verdict wanted). The regex must
# match exactly once in that file unless it is marked "all". A file regex starting "+" is a
# new file beside the check's own, with the replacement its text; one starting "-" is a file
# taken away.
EDITS = [
    ("B1", "bench", r"B1_slcan_refusal_stdout\.txt", r"'fail': 0", "'fail': 1", "FAIL"),
    ("B1", "bench", r"B1_slcan_refusal_stdout\.txt", [(r"'commands': 20", "'commands': 0"), (r"^.*-> \w+ +\| counted .*\n", "")],
     None, "FAIL all"),
    # A command whose send raised is ERROR, and an arm not run is NOT-RUN, never PASS (run cb08's ws
    # arm, gen-inhibit reviewer 2026-11-19).
    ("B1", "bench", r"B1_slcan_refusal_stdout\.txt", r"^(  armed ws  O    reply )no reply       -> PASS  \| counted PASS .*$",
     r"\g<1>ERROR ModuleNo -> ERROR ModuleNotFoundError: x | counted ERROR ", "ERROR"),
    ("B1", "bench", r"B1_slcan_refusal_stdout\.txt", [(r"^  (off|armed) +ws .*\n", ""), (r"'commands': 20", "'commands': 10"),
                                                      (r"^(== armed: .*\n)", r"  off   ws  NOT-RUN websockets missing\n\g<1>"),
                                                      (r"^(summary .*'fail': 0,)", r"\g<1> 'error': 0, 'not_run': ['off/ws: websockets missing', 'armed/ws: websockets missing'],"),
                                                      (r"^(summary )", r"  armed ws  NOT-RUN websockets missing\n\g<1>")],
     None, "NOT-RUN all"),
    # the NOT-RUN lines and the summary must agree: a lost line is ERROR, not PASS
    ("B1", "bench", r"B1_slcan_refusal_stdout\.txt", [(r"^  (off|armed) +ws .*\n", ""), (r"'commands': 20", "'commands': 10"),
                                                      (r"^(summary .*'fail': 0,)", r"\g<1> 'error': 0, 'not_run': ['off/ws: websockets missing', 'armed/ws: websockets missing'],")],
     None, "ERROR all"),
    # the summary's error count alone (no ERROR line) is ERROR
    ("B1", "bench", r"B1_slcan_refusal_stdout\.txt", r"^(summary .*'fail': 0,)", r"\g<1> 'error': 1,", "ERROR"),
    # provenance's device count against tx_ok in an arm with no POST is attribution over the arm's window:
    # VOID (spec 12.1, c5849685; FAIL before), and a FAIL in another arm read fairly still FAILs
    ("B2", "bench", r"B2_e4_presence_inhibit_e3d9437_x2app\.txt", r"device 0x051 670 \(device says 670\)",
     "device 0x051 670 (device says 671)", "VOID"),
    # ... a RESPOND arm has no POST either, so its old whole-arm probe count voiding it is attribution: VOID
    ("B2", "bench", r"B2_e4_presence_respond_e3d9437_x2app\.txt",
     [(r"^  wire agrees with the device: 2994 transmitted, 2994 seen \(probe 0x7F0\)$",
       "  MISMATCH: the device reports tx_ok=2994 but the witness attributes 2993 probe 0x7F0 frames to us."),
      (r"^(  \[idle\] provenance \(live\))",
       "  ---- ARM VOID: the figures above do not support a verdict ----\n"
       "       - attribution disagrees with the device: tx_ok=2994, witness attributes 2993\n\\g<1>")], None, "VOID"),
    # ... and so is attach_provenance's same-window block, and any other 12.1 reason (a refused replay)
    ("B2", "bench", r"B2_e4_presence_longarm_e3d9437_x2held\.txt", r"^(  \[idle\] old trail-window)",
     "  ---- ARM VOID: the figures above do not support a verdict ----\n"
     "       - attribution over the same window from the arm disagrees: the device reports tx_ok=29977, the "
     "witness counts 29976 device 0x051 (provenance) from the start of the replay\n\\g<1>", "VOID"),
    ("B2", "bench", r"B2_e4_presence_longarm_e3d9437_x2held\.txt", r"^(  \[idle\] provenance \(live\))",
     "  ---- ARM VOID: the figures above do not support a verdict ----\n"
     "       - 3 replay frames were refused by the adapter, so the stimulus is incomplete\n\\g<1>", "VOID"),
    # a void reason on no 12.1 entry is ERROR, for the gen-inhibit reviewer, never mapped
    ("B2", "bench", r"B2_e4_presence_longarm_e3d9437_x2held\.txt", r"^(  \[idle\] provenance \(live\))",
     "  ---- ARM VOID: the figures above do not support a verdict ----\n"
     "       - the moon was in the wrong phase\n\\g<1>", "ERROR"),
    ("B17a", "bench", "+B17_spec11_page_aaaaaaa_man.txt", None, "AS SPECIFIED\n", "ERROR"),
    ("B2", "bench", r"B2_x2_presence_count\.txt", r"(inhibit_e3d9437_x2app frames 71433  x2 7F4=)0", r"\g<1>3", "FAIL"),
    ("B2", "bench", r"B2_e4_presence_respond_e3d9437_x2app\.txt", r"2994 transmitted, 2994 seen", "2994 transmitted, 2993 seen", "FAIL"),
    ("B2", "bench", r"B2_e4_presence_longarm_e3d9437_x2held\.txt", r"(provenance \(live\).*?)late 0, double 0", r"\g<1>late 1, double 0", "FAIL"),
    ("B3", "bench", r"B3_golive_stale_check\.txt", r"(T213139_arm2\.json +observe +dev0x051 1499 +)stale 0", r"\g<1>stale 2", "FAIL"),
    ("B3", "bench", r"B3_mode_entry_analysis\.txt", r'("run": "B3_e4_golive_respond_e3d9437_20261016T213601_arm3\.json".*?"provenance": )"as specified"', r'\g<1>"late"', "FAIL"),
    ("B24", "bench", r"B24_frame_content_e3d9437\.txt", r"(B2_e4_presence_inhibit_e3d9437_x2app\.json +)AS SPECIFIED", r"\g<1>FAULT SEEN  ", "FAIL"),
    ("B24", "bench", r"B24_frame_content_e3d9437\.txt", r"(B3_e4_golive_observe_e3d9437_20261016T213056_arm1\.json +)AS SPECIFIED    ", r"\g<1>NO DEVICE FRAMES", "FAIL"),
    ("B4", "bench", r"B4_skip_method_stdout\.txt", r"^(l2 +)PASS", r"\g<1>FAIL", "FAIL"),
    # an arm VOID on its witness clock (the Kvaser's stamps not hardware time, 2026-11-18) makes
    # the check VOID, never PASS or FAIL; but another arm's FAIL still reads FAIL
    ("B4", "bench", r"B4_skip_method_stdout\.txt", r"^(l2 +)PASS", r"\g<1>VOID", "VOID"),
    # B4 never PASSes with a case unjudged (gen-inhibit reviewer, 2026-11-19): an INCONCLUSIVE case is VOID,
    # a missing case line ERROR, a case's ERROR ERROR
    ("B4", "bench", r"B4_skip_method_stdout\.txt", r"^(l2 +)PASS", r"\g<1>INCONCLUSIVE", "VOID"),
    ("B4", "bench", r"B4_skip_method_stdout\.txt", r"^l2 +PASS +witness.*\n", "", "ERROR"),
    ("B4", "bench", r"B4_skip_method_stdout\.txt", r"^(l2 +)PASS", r"\g<1>ERROR", "ERROR"),
    ("B4", "bench", r"B4_skip_method_stdout\.txt", [(r"^(l2 +)PASS", r"\g<1>VOID"), (r"^(w3 +)PASS", r"\g<1>FAIL")],
     None, "FAIL"),
    ("B2", "bench", r"B2_e4_presence_inhibit_e3d9437_x2app\.txt", r"^(  \[idle\] provenance \(live\))",
     "  ---- ARM VOID: the figures above do not support a verdict ----\n"
     "       - witness clock 'SocketCAN (test)': not judged on host time\n\\g<1>", "VOID"),
    # an INHIBIT arm's old trail-window attribution line (voiding nothing since 2026-10-29) is dropped,
    # so the arm is judged (spec 12.1, c5849685: attribution counts over the same window from the arm;
    # provenance's count is that, and agrees here); with the clock's reason beside it, VOID
    ("B2", "bench", r"B2_e4_presence_inhibit_e3d9437_x2app\.txt", r"^(  \[idle\] provenance \(live\))",
     "  ---- ARM VOID: the figures above do not support a verdict ----\n"
     "       - attribution disagrees with the device: tx_ok=670, witness attributes 669\n\\g<1>", "PASS"),
    ("B2", "bench", r"B2_e4_presence_inhibit_e3d9437_x2app\.txt", r"^(  \[idle\] provenance \(live\))",
     "  ---- ARM VOID: the figures above do not support a verdict ----\n"
     "       - attribution disagrees with the device: tx_ok=670, witness attributes 669\n"
     "       - witness clock 'SocketCAN (test)': not judged on host time\n\\g<1>", "VOID"),
    ("B3", "bench", r"B3_golive_stale_check\.txt", r"(T213139_arm2\.json +observe +dev0x051 1499 +stale 0 +)as specified",
     r"\g<1>VOID: arm void: witness clock (test)", "VOID"),
    ("B3", "bench", r"B3_golive_stale_check\.txt",
     [(r"(T213139_arm2\.json +observe +dev0x051 1499 +stale 0 +)as specified", r"\g<1>VOID: arm void: witness clock (test)"),
      (r"(T213056_arm1\.json +observe +dev0x051 \d+ +)stale 0", r"\g<1>stale 2")], None, "FAIL"),
    ("B3", "bench", r"B3_mode_entry_analysis\.txt", r'^\{"run": "(B3_e4_golive_respond_e3d9437_20261016T213601_arm3\.json)".*$',
     r'{"run": "\g<1>", "void": ["witness clock (test)"]}', "VOID"),
    # the witness short of the replay (an empty or short window, run cb08, 2026-11-19): VOID, in both
    # files at once as the desk tools write it, and never a crash
    ("B3", "bench", r"B3_golive_stale_check\.txt", r"(T213601_arm3\.json +respond +dev0x051 1498 +stale 0 +)as specified",
     r"\g<1>VOID: arm void: the witness holds 248 of 82555 replayed frames in order: the window cannot be judged", "VOID"),
    # an entry the analysis could not make (run cb08's KeyError) is ERROR
    ("B3", "bench", r"B3_mode_entry_analysis\.txt", r'^\{"run": "(B3_e4_golive_respond_e3d9437_20261016T213601_arm3\.json)".*$',
     r'{"run": "\g<1>", "error": "no entry in the run (test)"}', "ERROR"),
    # an entry with no answer after the post, and a stale row whose device count is None, are FAIL, not a crash
    ("B3", "bench", r"B3_mode_entry_analysis\.txt",
     r'("run": "B3_e4_golive_respond_e3d9437_20261016T213601_arm3\.json".*?"first_answer_after_post_ms": )[\d.]+',
     r"\g<1>null", "FAIL"),
    ("B3", "bench", r"B3_golive_stale_check\.txt", r"(T213601_arm3\.json +respond +)dev0x051 1498", r"\g<1>dev0x051 None", "FAIL"),
    ("B24", "bench", r"B24_frame_content_e3d9437\.txt", r"(B3_e4_golive_observe_e3d9437_20261016T213056_arm1\.json +)AS SPECIFIED    ",
     r"\g<1>VOID            ", "VOID"),
    ("B24", "bench", r"B24_frame_content_e3d9437\.txt",
     [(r"(B3_e4_golive_observe_e3d9437_20261016T213056_arm1\.json +)AS SPECIFIED    ", r"\g<1>VOID            "),
      (r"(B2_e4_presence_inhibit_e3d9437_x2app\.json +)AS SPECIFIED", r"\g<1>FAULT SEEN  ")], None, "FAIL"),
    # B5 reads each run's re-judgement from its record where the folder holds one (the reviewer's
    # answer to 2ddd4dcc, 2026-11-19: written beside the run's own lines), so its edits go there
    ("B5", "bench", r"B5_livetrain_p5000_rejudged\.txt", r"^(arm 1 .*?\| A: )PASS", r"\g<1>FAIL", "FAIL"),
    ("B5", "bench", r"B5_livetrain_p2000_run2_rejudged\.txt", r"^(arm 0 .*?\| B: )PASS", r"\g<1>FAIL", "FAIL"),
    ("B6", "bench", r"B6_threshold_n10_lead5\.txt", r"^(arm 1 \(replay [\d.]+/s\): )PASS", r"\g<1>FAIL", "FAIL"),
    ("B6", "bench", r"B6_threshold_n9_lead1\.5\.txt", r"^verdict PASS", "verdict FAIL", "FAIL"),
    # an arm whose stimulus fell short is INCONCLUSIVE, and so is B6 (step 1a, 2026-10-29) ...
    ("B6", "bench", r"B6_threshold_n10_lead5\.txt",
     [(r"^(arm 1 \(replay [\d.]+/s\): )PASS ", r"\g<1>INCONCLUSIVE delivery was not one error frame per pulse"),
      (r"^verdict PASS", "verdict INCONCLUSIVE")], None, "INCONCLUSIVE"),
    # ... but not when another arm FAILs, or when an arm reads any other word
    ("B6", "bench", r"B6_threshold_n10_lead5\.txt",
     [(r"^(arm 1 \(replay [\d.]+/s\): )PASS ", r"\g<1>INCONCLUSIVE delivery was not one error frame per pulse"),
      (r"^verdict PASS", "verdict INCONCLUSIVE"), (r"^(arm 0 \(replay [\d.]+/s\): )PASS", r"\g<1>FAIL")], None, "FAIL"),
    ("B6", "bench", r"B6_threshold_n10_lead5\.txt",
     [(r"^(arm 1 \(replay [\d.]+/s\): )PASS ", r"\g<1>INCONCLUSIVE delivery was not one error frame per pulse"),
      (r"^verdict PASS", "verdict FAIL")], None, "FAIL"),
    ("B6", "bench", r"B6_threshold_n10_lead5\.txt", r"^(arm 1 \(replay [\d.]+/s\): )PASS", r"\g<1>VOID", "FAIL"),
    ("B7", "bench", r"B7_busoff_rearm\.txt", r"^arm 1: AS SPECIFIED", "arm 1: NOT AS SPECIFIED", "FAIL"),
    # an arm the case could not judge is judged by its reason (the gen-inhibit reviewer's answer to
    # ba92acf0, 2026-11-19; INCONCLUSIVE from 2026-11-16 until then): a reason the record does not
    # name is ERROR ...
    ("B7", "bench", r"B7_busoff_rearm\.txt",
     [(r"^arm 1: AS SPECIFIED", "arm 1: INCONCLUSIVE"), (r"^verdict AS SPECIFIED", "verdict INCONCLUSIVE")],
     None, "ERROR"),
    # ... but not beside a NOT AS SPECIFIED arm, nor when the case's verdict disagrees,
    # nor for any other word
    ("B7", "bench", r"B7_busoff_rearm\.txt",
     [(r"^arm 1: AS SPECIFIED", "arm 1: INCONCLUSIVE"), (r"^arm 0: AS SPECIFIED", "arm 0: NOT AS SPECIFIED"),
      (r"^verdict AS SPECIFIED", "verdict INCONCLUSIVE")], None, "FAIL"),
    ("B7", "bench", r"B7_busoff_rearm\.txt", r"^arm 1: AS SPECIFIED", "arm 1: INCONCLUSIVE", "FAIL"),
    ("B7", "bench", r"B7_busoff_rearm\.txt",
     [(r"^arm 1: AS SPECIFIED", "arm 1: VOID"), (r"^verdict AS SPECIFIED", "verdict INCONCLUSIVE")], None, "FAIL"),
    ("B8", "bench", r"B8_busoff\.txt", r"^arm 1 train=True: PASS", "arm 1 train=True: FAIL", "FAIL"),
    ("B8", "bench", r"B8_busoff\.txt", r"^arm 3 train=False: INCONCLUSIVE", "arm 3 train=False: FAIL", "FAIL"),
    # an arm its e4 run voided on its witness clock (2026-11-18): B11 and B11raw VOID, unless another
    # arm or POST fails
    ("B11", "bench", r"B11_quiesce_analysis\.txt", r'^\{"run": "(B11_e4_quiesce_inhibit_e3d9437_20261016T215437_arm1\.json)".*$',
     r'{"run": "\g<1>", "initial_mode": "inhibit", "void": ["witness clock (test): not judged on host time"]}', "VOID"),
    ("B11", "bench", r"B11_quiesce_analysis\.txt",
     [(r'^\{"run": "(B11_e4_quiesce_inhibit_e3d9437_20261016T215437_arm1\.json)".*$',
       r'{"run": "\g<1>", "initial_mode": "inhibit", "void": ["witness clock (test): not judged on host time"]}'),
      (r'^(\{"run": "B11_e4_quiesce_passive_e3d9437_20261016T215437_arm2\.json"[^\n]*?"provenance": )"as specified"', r'\g<1>"late"')], None, "FAIL"),
    # B11raw in the request-to-reply window (spec 3, topic (E); the reviewer's readings (m)-(r), answer to
    # b07f7984): the baseline's 12 POSTs read VOID (no page read after any reply); each POST's verdict,
    # FAIL, then ERROR, then VOID, else PASS
    ("B11raw", "bench", r"B11raw_window_judge\.txt", B11RAW_ARM1_POST1, r'\g<1>"FAIL"', "FAIL"),
    ("B11raw", "bench", r"B11raw_window_judge\.txt", B11RAW_ARM1_POST1, r'\g<1>"ERROR"', "ERROR"),
    ("B11raw", "bench", r"B11raw_window_judge\.txt", [B11RAW_ALL_PASS, (B11RAW_ARM1_POST1_P, r'\g<1>"FAIL"')], None, "FAIL all"),
    ("B11raw", "bench", r"B11raw_window_judge\.txt", [B11RAW_ALL_PASS, (B11RAW_ARM1_POST1_P, r'\g<1>"ERROR"')], None, "ERROR all"),
    ("B11raw", "bench", r"B11raw_window_judge\.txt", [B11RAW_ALL_PASS], None, "PASS all"),
    ("B11raw", "bench", r"B11raw_window_judge\.txt",
     [B11RAW_ALL_PASS, (B11RAW_ARM1_POST1_P, r'\g<1>"VOID: arm void: witness clock (test): not judged on host time"')],
     None, "VOID all"),
    ("B11raw", "bench", r"B11raw_window_judge\.txt",
     [B11RAW_ALL_PASS, (B11RAW_ARM1_POST1_P, r'\g<1>"ERROR: a void reason on no spec 12.1 entry: x"')], None, "ERROR all"),
    ("B11raw", "bench", r"B11raw_window_judge\.txt", [B11RAW_ALL_PASS, (B11RAW_ARM1_POST1_P, r'\g<1>"MAYBE"')],
     None, "ERROR all"),
    # the quiesce analysis beside the POSTs: one arm void there is VOID (with every POST passing too:
    # block 2a''), one arm late FAIL
    ("B11raw", "bench", r"B11raw_quiesce_analysis\.txt",
     r'^\{"run": "(B11raw_e4_quiesce_inhibit_e3d9437_20261017T010417_arm1\.json)".*$',
     r'{"run": "\g<1>", "initial_mode": "inhibit", "void": ["witness clock (test): not judged on host time"]}', "VOID"),
    ("B11raw", "bench", r"B11raw_quiesce_analysis\.txt",
     r'^(\{"run": "B11raw_e4_quiesce_passive_e3d9437_20261017T010417_arm2\.json"[^\n]*?"provenance": )"as specified"',
     r'\g<1>"late"', "FAIL"),
    # eleven POST rows, every one passing: a POST missing is ERROR, never PASS
    ("B11raw", "bench", r"B11raw_window_judge\.txt",
     [B11RAW_ALL_PASS, (r'^  \{"at_s": 20\.0, [^\n]*\n(== B11raw_e4_quiesce_inhibit_e3d9437_20261017T010417_arm4\.json)',
                        r"\g<1>")], None, "ERROR all"),
    ("B11raw", "bench", r"B11raw_quiesce_analysis\.txt",
     r'^\{"run": "(B11raw_e4_quiesce_inhibit_e3d9437_20261017T010417_arm1\.json)".*$',
     r'{"run": "\g<1>", "initial_mode": "inhibit", "void": ["witness clock (test): not judged on host time"]}', "VOID"),
    # a run VOID on its witness clock (x2_jam_cases run_guarded, 2026-11-18) makes the check VOID,
    # never FAIL; an arm's FAIL before it still reads FAIL
    ("B5", "bench", r"B5_livetrain_p2000_run2_rejudged\.txt", r"^verdict SEE ARMS *$", "verdict VOID: witness clock 'SocketCAN: test', not judged (test) witness on receipt time: SocketCAN: test", "VOID"),
    ("B5", "bench", r"B5_livetrain_p2000_run2_rejudged\.txt", [(r"^verdict SEE ARMS *$", "verdict VOID: witness clock 'SocketCAN: test', not judged (test) witness on receipt time: SocketCAN: test"),
                                                     (r"^(arm 0 .*?\| B: )PASS", r"\g<1>FAIL")], None, "FAIL"),
    ("B5", "bench", r"B5_livetrain_p5000_rejudged\.txt", [(r"^verdict SEE ARMS *$", "verdict VOID: witness clock 'SocketCAN: test', not judged (test) witness on receipt time: SocketCAN: test"), (r"^arm \d.*\n", "")],
     None, "VOID all"),
    ("B6", "bench", r"B6_threshold_n10_lead5\.txt", r"^verdict PASS *$", "verdict VOID: witness clock 'SocketCAN: test', not judged (test) witness on receipt time: SocketCAN: test", "VOID"),
    ("B6", "bench", r"B6_threshold_n10_lead5\.txt", [(r"^verdict PASS *$", "verdict VOID: witness clock 'SocketCAN: test', not judged (test) witness on receipt time: SocketCAN: test"),
                                                    (r"^(arm 1 \(replay [\d.]+/s\): )PASS", r"\g<1>FAIL")], None, "FAIL"),
    ("B7", "bench", r"B7_busoff_rearm\.txt", r"^verdict AS SPECIFIED *$", "verdict VOID: witness clock 'SocketCAN: test', not judged (test) witness on receipt time: SocketCAN: test", "VOID"),
    ("B7", "bench", r"B7_busoff_rearm\.txt", [(r"^verdict AS SPECIFIED *$", "verdict VOID: witness clock 'SocketCAN: test', not judged (test) witness on receipt time: SocketCAN: test"),
                                             (r"^arm 1: AS SPECIFIED", "arm 1: NOT AS SPECIFIED")], None, "FAIL"),
    ("B8", "bench", r"B8_busoff\.txt", r"^verdict PASS *$", "verdict VOID: witness clock 'SocketCAN: test', not judged (test) witness on receipt time: SocketCAN: test", "VOID"),
    ("B8", "bench", r"B8_busoff\.txt", [(r"^verdict PASS *$", "verdict VOID: witness clock 'SocketCAN: test', not judged (test) witness on receipt time: SocketCAN: test"),
                                       (r"^arm 1 train=True: PASS", "arm 1 train=True: FAIL")], None, "FAIL"),
    ("B10", "bench", r"B10_trip6_rearm_check\.txt", r"^(A3 recent .*?)  as specified", r"\g<1>  NOT as specified", "FAIL"),
    ("B10", "bench", r"B10_trip6_rearm_check\.txt", r"^(A4 expired .*\n +history )as specified", r"\g<1>NOT", "FAIL"),
    # an expired arm live then aborted other than by trip 6 is the tool's "as specified" (the gen-inhibit
    # reviewer, 2026-11-20); the one-day tool's UNCLEAR verdict, or any other, is not, so FAIL, never PASS
    ("B10", "bench", r"B10_trip6_rearm_check\.txt", r"^(A4 expired .*?)  as specified",
     r"\g<1>  UNCLEAR: live, then aborted (0x617 went stale while live), not trip 6; whose the abort is is not settled here",
     "FAIL"),
    # A2 (a), 2026-11-11: the PCAN's clock outside the harness bounds -> the tool's VOID line;
    # an arm the tool VOIDs (its mapped gap against the receipt gap) -> VOID, unless another
    # arm is NOT as specified
    ("B9", "bench", r"B9_wrong_bitrate_calibrate\.txt", r"^(summary )",
     r"witness clock VOID: the PCAN's stamps are on the host's epoch clock\n\g<1>", "VOID"),
    ("B10", "bench", r"B10_trip6_rearm_check\.txt", r"^(build )",
     r"witness clock VOID: residual p99 0.2000 s, over 0.05 s\n\g<1>", "VOID"),
    ("B10", "bench", r"B10_trip6_rearm_check\.txt", r"^(A4 expired .*?)  as specified",
     r"\g<1>  VOID: the gap from the PCAN's stamps (15.300 s) and the receipt gap", "VOID"),
    ("B10", "bench", r"B10_trip6_rearm_check\.txt",
     [(r"^(A4 expired .*?)  as specified", r"\g<1>  VOID: the gap from the PCAN's stamps"),
      (r"^(A3 recent .*?)  as specified", r"\g<1>  NOT as specified")], None, "FAIL"),
    # condition 5 (2026-11-18): a burst outside its bounds -> the tool's burst timing VOID line -> VOID,
    # never FAIL, even with an arm NOT as specified
    ("B9", "bench", r"B9_wrong_bitrate_calibrate\.txt", r"^(summary )",
     r"burst timing VOID: burst 5 ms: the last error frame 30.000 ms after the close, over 5 ms\n\g<1>", "VOID"),
    ("B10", "bench", r"B10_trip6_rearm_check\.txt", r"^(build )",
     r"burst timing VOID: burst 5 ms: span 1.000 ms, under 3 ms\n\g<1>", "VOID"),
    ("B10", "bench", r"B10_trip6_rearm_check\.txt",
     [(r"^(build )", r"burst timing VOID: burst 5 ms: no witness error frame\n\g<1>"),
      (r"^(A3 recent .*?)  as specified", r"\g<1>  NOT as specified")], None, "VOID"),
    ("B9", "bench", r"B9_wrong_bitrate_calibrate\.txt", r"^(summary )",
     r"burst timing VOID nothing\n\g<1>", "INCONCLUSIVE"),     # a look-alike line: the baseline's own verdict stands
    ("B11", "bench", r"B11_quiesce_analysis\.txt", r'(_arm4\.json".*?"agree": )true', r"\g<1>false", "FAIL"),
    ("B11", "bench", r"B11_quiesce_analysis\.txt", r'(_arm3\.json".*?"provenance": )"as specified"', r'\g<1>"double"', "FAIL"),
    # an analysis row's "error" (a judged figure without decodable pages) is ERROR (reading Q9)
    ("B11", "bench", r"B11_quiesce_analysis\.txt", r'^(\{"run": "B11_e4_quiesce_inhibit_e3d9437_20261016T215437_arm4\.json".*)\}$',
     r'\g<1>, "error": "planted"}', "ERROR"),
    # quiesce_analysis's row for an arm whose analysis raised (no initial_mode), and an analysis that wrote
    # no rows at all (run cb08), are ERROR, never a crash or a FAIL that reads "6 arms as specified"
    ("B11", "bench", r"B11_quiesce_analysis\.txt", r'^\{"run": "(B11_e4_quiesce_inhibit_e3d9437_20261016T215437_arm4\.json)".*$',
     r'{"run": "\g<1>", "error": "analysis raised IndexError: list index out of range"}', "ERROR"),
    ("B11", "bench", r"B11_quiesce_analysis\.txt", r'^\{"run": .*\n', "", "ERROR all"),
    # the witness short of the replay: VOID
    ("B11", "bench", r"B11_quiesce_analysis\.txt", r'^\{"run": "(B11_e4_quiesce_inhibit_e3d9437_20261016T215437_arm4\.json)".*$',
     r'{"run": "\g<1>", "initial_mode": "inhibit", "void": ["the witness holds 1 of 2 replayed frames in order: the window cannot be judged"]}',
     "VOID"),
    ("B11raw", "bench", r"B11raw_quiesce_analysis\.txt", r'^(\{"run": "B11raw_e4_quiesce_passive_e3d9437_20261017T010417_arm3\.json".*)\}$',
     r'\g<1>, "error": "planted"}', "ERROR"),
    ("B12", "bench", r"B12_2_live_crash\.txt", r"reset \['PANIC'\]", "reset ['SW']", "FAIL"),
    ("B12", "bench", r"B12_7_off_reboot\.txt", r"(after POST, )errors 0", r"\g<1>errors 2", "FAIL"),
    # the restart record each cycle read back (follow-up (iii), reviewer, 2026-11-03)
    ("B12", "bench", r"restart_error_frames_live_crash_20261016T233733\.json", r'^(   "did_twai": )true', r"\g<1>false", "FAIL"),
    ("B12", "bench", r"restart_error_frames_live_20261016T233909\.json", r'^(   "did_stdby": )true', r"\g<1>false", "FAIL"),
    ("B12", "bench", r"restart_error_frames_off_20261016T234133\.json", r'^(   "timed_out": )false', r"\g<1>true", "FAIL"),
    ("B12", "bench", r"restart_error_frames_live_20261016T233644\.json", r'^(   "did_twai": )true', r"\g<1>1", "FAIL"),
    ("B12", "bench", r"restart_error_frames_live_crash_20261016T234045\.json", r'^ "record_get_after": \{',
     ' "record_get_after": "unread: TimeoutError()", "was": {', "FAIL"),
    ("B12", "bench", r"restart_error_frames_live_20261016T233957\.json", r'^  "last_restart": \{', '  "last_restart_x": {', "FAIL"),
    ("B12", "bench", r"B12_3_live_crash\.txt", r"wrote restart_error_frames_live_crash_20261016T233821\.json",
     "wrote restart_error_frames_live_crash_20261016T999999.json", "FAIL"),
    # a crash for a core that the image does not have (2026-12-29, restart_guard G5)
    ("B12", "bench", "+B12_core_refused.txt", "",
     "REFUSED CORE: asked illegal core 1, HTTP 400, uptime 5000 -> 8100 ms: as specified\n", "PASS"),
    ("B12", "bench", "+B12_core_refused.txt", "",
     "REFUSED CORE: asked illegal core 1, HTTP 200, uptime 5000 -> 900 ms: NOT as specified (want 400 and no restart)\n", "FAIL"),
    ("B12", "bench", "+B12_core_refused.txt", "", "Traceback\n", "FAIL"),
    ("B13", "bench", r"B13_passive_analysis\.txt", r'(_arm7\.json", "mode": "passive", "diag_modes": \[4\], "provenance": )"as specified"', r'\g<1>"late"', "FAIL"),
    ("B13", "bench", r"B13_passive_analysis\.txt", r'(_arm7\.json".*?"device_0x051": )0', r"\g<1>3", "FAIL"),
    ("B13", "bench", r"B13_respond_booking_check\.txt", r"^\[PASS        \](   balance: unbooked 7)", r"[FAIL        ]\g<1>", "FAIL"),
    ("B13", "bench", r"B13_passive_analysis\.txt", r'^(\{"run": "B13_e4_passive_tp2_passive_e3d9437_20261016T215910_arm4\.json".*)\}$',
     r'\g<1>, "error": "planted"}', "ERROR"),
    ("B14", "bench", r"B14_observe_ack_probe\.txt", r"mode at end 0", "mode at end 3", "FAIL"),
    ("B14", "bench", r"B14_observe_ack_probe\.txt", r"^(  mode 2: ack errors False -> )as specified", r"\g<1>NOT as specified", "FAIL"),
    ("NONODE", "bench", r"nonode_bench_\d{8}T\d{6}\.json", r'^ "verdict": "PASS"', ' "verdict": "NOT AS SPECIFIED: arm 1 latch"', "FAIL"),
    ("NONODE", "bench", r"nonode_bench_\d{8}T\d{6}\.json", r'^ "verdict": "PASS"', ' "verdict": "VOID: 2 main arms of 3"', "VOID"),
    ("NONODE", "bench", r"nonode_bench_\d{8}T\d{6}\.json", r'^ "verdict": "PASS"', ' "verdict": "FLAKY: the main arms disagree"', "INCONCLUSIVE"),
    ("NONODE", "bench", r"nonode_bench_\d{8}T\d{6}\.json", r'^ "verdict": "PASS"', ' "verdict": "INCONCLUSIVE: arm 2 latch"', "INCONCLUSIVE"),
    ("NONODE", "bench", r"nonode_bench_\d{8}T\d{6}\.json", r'^ "termination": "fixed[^"]*"', ' "termination": ""', "ERROR"),
    ("NONODE", "bench", r"nonode_bench_\d{8}T\d{6}\.json", r'^  "arms": 3,', '  "arms": 4,', "ERROR"),
    ("NONODE", "bench", r"nonode_bench_\d{8}T\d{6}\.json", r'^(    "latched_tx": )"PASS: ', r'\g<1>"NOT AS SPECIFIED: ', "ERROR all"),
    ("B15host", "bench", r"B15_diag_decode_check_host_e3d9437\.txt", r"all emitted diag frames decode against the DBC", "2 diag frames do not decode", "FAIL"),
    ("B15", "bench", r"B15_wican_segment_probe\.txt", r"^restored: \{'mode': 0", "restored: {'mode': 3", "FAIL"),
    ("B15", "bench", r"B15_wican_segment_probe\.txt", r"(--- pcan .*?ids )\{'0x7F9': 20930\}", r"\g<1>{'0x123': 20930}", "FAIL"),
    # an adapter that did not open is ERROR (gen-inhibit reviewer, 2026-11-18; de6e's row form)
    ("B15", "bench", r"B15_wican_segment_probe\.txt", r"^--- kvaser ACKING .*$",
     "--- kvaser open failed: KvaserLinkError('planted'): None frames, ids None", "ERROR"),
    ("B15", "bench", r"B15_wican_segment_probe\.txt", r"^(--- gs_usb ACKING .*?): 14791 frames", r"\g<1>: None frames", "ERROR"),
    ("B16", "bench", r"B16_page_only_baseline\.txt", r"outages 0 -> no outage", "outages 1 -> 1 outage", "FAIL"),
    ("B17a", "bench", r"B17_spec11_page_e3d9437_man\.txt", r"^  page  25f5", "  page  35f5", "FAIL"),
    ("B17b", "bench", r"B17_spec11_page_e3d9437_man2\.txt", r"^AS SPECIFIED", "NOT AS SPECIFIED", "FAIL"),
    ("B18", "bench", r"B18_diag_build_page_check\.txt", r"(expected from e3d9437 +)0x2FE85674", r"\g<1>0x2FE85675", "FAIL"),
    ("B19present", "bench", r"B19_present_rxq\.txt", r"^(GI_INSTRUMENT_RXQ +)PASS", r"\g<1>FAIL", "FAIL"),
    ("B19absent", "bench", r"B19_absent_prod_rxq_gap30\.txt", r"^(GI_INSTRUMENT_RXQ +)PASS", r"\g<1>FAIL", "FAIL"),
    ("B19absent", "bench", r"B19_absent_prod\.txt", r"^(OTA_HEALTH_FAULT_INJECT +)PASS", r"\g<1>FAIL", "FAIL"),
    ("B19page", "bench", r"B19_spec11_page_prod\.txt", r"^AS SPECIFIED", "NOT AS SPECIFIED", "FAIL"),
    ("B20", "bench", r"B20_interlock_bench_run\.txt", r"^(gate-open +)AS SPECIFIED", r"\g<1>NOT AS SPECIFIED", "FAIL"),
    # B21 NOT-RUN when the device is not reached through the run's ota block (baseline_b21.sh's gate,
    # 2026-11-19; through the ota block since topic (E))
    ("B21", "bench", "+B21_not_run.txt", None,
     "NOT-RUN: the device is not reached through the run's ota block: the ota block's adb backend did not "
     "join the hotspot: x\n", "NOT-RUN"),
    # B20 never PASSes with a requested scenario unjudged: a VOID case (run cb08's line, which the old
    # pattern skipped), an INCONCLUSIVE one, or one with no verdict line (gen-inhibit reviewer, 2026-11-19)
    ("B20", "bench", r"B20_interlock_bench_run\.txt", r"^(gate-open +)AS SPECIFIED( +\(interlock_)",
     r"\g<1>VOID: the WiCAN's reboot before the case was not confirmed in mode 0 (no page after the reboot)\g<2>", "VOID"),
    ("B20", "bench", r"B20_interlock_bench_run\.txt", r"^(gate-open +)AS SPECIFIED", r"\g<1>INCONCLUSIVE", "VOID"),
    ("B20", "bench", r"B20_interlock_bench_run\.txt", r"^gate-open +AS SPECIFIED +\(interlock_\S+\.json\)\n", "", "VOID"),
    # ... and a NOT AS SPECIFIED beside a VOID is FAIL
    ("B20", "bench", r"B20_interlock_bench_run\.txt",
     [(r"^(gate-open +)AS SPECIFIED( +\(interlock_)", r"\g<1>VOID: x\g<2>"),
      (r"^(soc-recovers +)AS SPECIFIED", r"\g<1>NOT AS SPECIFIED")], None, "FAIL"),
    # no stimulus table, or a verdict for a case not asked for, is ERROR
    ("B20", "bench", r"B20_interlock_bench_run\.txt", r"^\S+ +\d+ frames +[\d.]+ s +sha .*\n", "", "ERROR all"),
    ("B20", "bench", r"B20_interlock_bench_run\.txt", r"^(gate-open +AS SPECIFIED +\(interlock_\S+\.json\)\n)",
     r"\g<1>not-asked            AS SPECIFIED  (interlock_not-asked_1.json)\n", "ERROR"),
    ("B21", "bench", r"B21_bench_flash_guard\.txt", r"spec 5\.1 item 3 holds on the device", "spec 5.1 item 3 does not hold", "FAIL"),
    # the car-data sentence (spec 12.4, user 2026-11-16), present in the copy (B21_NOW below)
    ("B21", "bench", r"B21_bench_flash_guard\.txt", r" are not registered \(404 in every mode\)\.", " are registered.", "FAIL"),
    # B21 at the client (spec 9.3, topic (E); the reviewer's readings (s)-(w), answer to b07f7984): the
    # client judge's verdict per body, FAIL, then ERROR, then VOID; the baseline's re-judgements read VOID
    # (no page read around a request), with 40 of 40 whole 403s
    ("B21", "bench", r"B21_client_multipart_e3d9437\.txt", r"^verdict VOID: 20 reps, 0 PASS, 0 FAIL, 0 ERROR, 20 VOID, 20 ",
     "verdict FAIL: 20 reps, 0 PASS, 1 FAIL, 0 ERROR, 19 VOID, 19 ", "FAIL"),
    ("B21", "bench", r"B21_client_image_e3d9437\.txt", r"^verdict VOID: 20 reps, 0 PASS, 0 FAIL, 0 ERROR, 20 VOID, ",
     "verdict ERROR: 20 reps, 0 PASS, 0 FAIL, 1 ERROR, 19 VOID, ", "ERROR"),
    ("B21", "bench", r"B21_client_image_e3d9437\.txt", r"^verdict VOID: .*\n", "", "ERROR"),
    ("B21", "bench", r"B21_client_image_e3d9437\.txt", r"^verdict VOID: 20 reps, 0 PASS, 0 FAIL, 0 ERROR, 20 VOID, ",
     "verdict PASS: 20 reps, 20 PASS, 0 FAIL, 0 ERROR, 0 VOID, ", "VOID"),
    ("B21", "bench", r"B21_client_multipart_e3d9437\.txt", r"^verdict VOID: 20 reps, 0 PASS, 0 FAIL, 0 ERROR, 20 VOID, ",
     "verdict PASS: 20 reps, 20 PASS, 0 FAIL, 0 ERROR, 0 VOID, ", "VOID"),
    ("B22", "bench", r"B22_case3_e3d9437_man_b\.txt", r"tx_fail=0", "tx_fail=1", "FAIL"),
    # an arm not run because its reboot was not confirmed (baseline_b22.sh, 2026-11-19): the bench's
    # stimulus, so B22 is VOID (the gen-inhibit reviewer's answer to ba92acf0, 2026-11-19; INCONCLUSIVE
    # from F3 until then), never PASS, and a FAIL in the other arm still FAILs
    ("B22", "bench", r"B22_case3_e3d9437_man_a\.txt", r"\A[\s\S]*\Z",
     "ARM NOT RUN\n  ---- ARM VOID: the figures above do not support a verdict ----\n"
     "       - the WiCAN's reboot before the arm was not confirmed in mode 0: no page after the reboot\n", "VOID"),
    ("B22", "bench", r"B22_case3_e3d9437_man_a\.txt", r"\), 0 error frames", "), 4 error frames", "FAIL"),
    # the old trail-window count decides nothing (gen-inhibit reviewer, 2026-10-29): a
    # disagreement in it alone, printed either way, or as the only void reason, is a PASS ...
    ("B22", "bench", r"B22_case3_e3d9437_man_b\.txt", r"8983 transmitted, 8983 seen", "8983 transmitted, 8980 seen", "PASS"),
    ("B22", "bench", r"B22_case3_e3d9437_man_b\.txt",
     r"^  wire agrees with the device: 8983 transmitted, 8983 seen \(zero-torque 0x051\)$",
     "  superseded trail-window count (voids nothing; provenance decides): the device reports tx_ok=8983, "
     "the old classifier attributes 8982 zero-torque 0x051 frames to us", "PASS"),
    ("B22", "bench", r"B22_case3_e3d9437_man_b\.txt", B22_VOID_ATTR, None, "PASS"),
    # ... while provenance's own count against the device, over the arm (no POST: the arm's window), is
    # attribution: VOID (spec 12.1, c5849685; FAIL from 2026-10-29 until then)
    ("B22", "bench", r"B22_case3_e3d9437_man_a\.txt", r"device 0x051 8983 \(device says 8983\)",
     "device 0x051 8982 (device says 8983)", "VOID"),
    ("B22", "bench", r"B22_case3_e3d9437_man_b\.txt",
     B22_VOID_ATTR + [(r"device 0x051 8983 \(device says 8983\)", "device 0x051 8982 (device says 8983)")], None, "VOID"),
    # an arm void for a 12.1 reason makes B22 VOID (INCONCLUSIVE from step 1a, 2026-10-29, until c5849685) ...
    ("B22", "bench", r"B22_case3_e3d9437_man_b\.txt", B22_VOID, None, "VOID"),
    ("B22", "bench", r"B22_case3_e3d9437_man_b\.txt", B22_VOID_BOTH, None, "VOID"),
    # ... whatever the void arm's figures show: it is never judged as a normal arm (FAIL until c5849685)
    ("B22", "bench", r"B22_case3_e3d9437_man_b\.txt", B22_VOID + [(r"tx_fail=0", "tx_fail=1")], None, "VOID"),
    ("B22", "bench", r"B22_case3_e3d9437_man_b\.txt", B22_VOID + [(r"\), 0 error frames", "), 4 error frames")], None, "VOID"),
    ("B22", "bench", r"B22_case3_e3d9437_man_b\.txt", B22_VOID + [(r"(provenance \(live\).*?)late 0", r"\g<1>late 1")],
     None, "VOID"),
    ("B22", "bench", r"B22_case3_e3d9437_man_b\.txt", B22_VOID + [(r"^  \[idle\] provenance \(live\).*\n", "")], None, "VOID"),
    # spec 5.2's saturation criterion (f1961dcf, user 2026-11-23), from the arm's page in its JSON:
    # ontime + ontime_unverified == the inhibit class's queued, with no skips. The e3d9437 arms read
    # a 8983 + 0 and b 8982 + 1, of 8983 queued
    ("B22", "bench", r"B22_case3_e3d9437_man_b\.json", r'"ontime": 8982', '"ontime": 8981', "FAIL"),
    ("B22", "bench", r"B22_case3_e3d9437_man_a\.json", r'"ontime_unverified": 0', '"ontime_unverified": 1', "FAIL"),
    ("B22", "bench", r"B22_case3_e3d9437_man_b\.json", r'"skipped": 0', '"skipped": 1', "FAIL"),
    ("B22", "bench", r"B22_case3_e3d9437_man_a\.json", r'"ontime_unverified": 0', '"ontime_unverified_x": 0', "FAIL"),
    # on time with frames waiting is on time: the same 8983 split another way still passes
    ("B22", "bench", r"B22_case3_e3d9437_man_b\.json",
     [(r'"ontime": 8982', '"ontime": 8980'), (r'"ontime_unverified": 1', '"ontime_unverified": 3')], None, "PASS"),
    # a void reason on no 12.1 entry is ERROR, for the gen-inhibit reviewer, never mapped
    ("B22", "bench", r"B22_case3_e3d9437_man_b\.txt", r"^(  device rx_gap us: .*)$",
     "\\g<1>\n  ---- ARM VOID: the figures above do not support a verdict ----\n"
     "       - the moon was in the wrong phase", "ERROR"),
    # B5 reads a run's re-judgement from its record in place of the run's own lines where the folder
    # holds one (baseline_b_desk.sh B5, x2_jam_cases rejudge-livetrain; the jam's start from the witness,
    # the reviewer's answer to 0cfd6689; written beside the lines, answer to 2ddd4dcc, 2026-11-19):
    # the run's own lines changed move nothing while it stands, and with it taken away B5 reads them,
    # whose arm 0 is "not live at the start of the jam", the bench's: VOID
    ("B5", "bench", r"B5_livetrain_p2000_run1\.txt", r"^(arm 1 .*?\| B: )PASS", r"\g<1>FAIL", "PASS"),
    ("B5", "bench", "-B5_livetrain_p2000_run1_rejudged.txt", None, None, "VOID"),
    # Spec 12.1 (c5849685) in the other checks made of arms: one arm INCONCLUSIVE "not live at the start
    # of the jam" is the bench's (answer to ba92acf0), and B5 is VOID, never PASS
    ("B5", "bench", B5_RJ1, [B5_NOTLIVE], None, "VOID"),
] + [
    # The gen-inhibit reviewer's rulings on reasons on no 12.1 entry (answer to ba92acf0, 2026-11-19;
    # bench/arm_rulings.py): the bench's VOID, the device's FAIL, what the record can't tell ERROR.
    # B5: a reset by its reason; never went live by the gate on the wire
    ("B5", "bench", B5_RJ1, [B5_NOTLIVE, (r"(the device was not live at the start of the jam)",
                                          r"\g<1>; device reset seen at [-1.0] s rel jam; reset reason %s" % reason)],
     None, want)
    for reason, want in (("PANIC", "FAIL"), ("TASK_WDT", "FAIL"), ("SW", "FAIL"), ("POWERON", "VOID"),
                         ("BROWNOUT", "VOID"), ("EXT", "ERROR"), ("none", "ERROR"))
] + [
    ("B5", "bench", B5_RJ1, [B5_NOTLIVE, (r"(the device was not live at the start of the jam)",
                                          r"\g<1>; device reset seen at [-1.0] s rel jam")], None, "ERROR"),
    # an older record whose placed send has an error frame between the arm's POST and it (the reviewer's
    # guard on reading (g), answer to 2ddd4dcc): the record can't tell the start, ERROR
    ("B5", "bench", B5_RJ1, [(B5_NOTLIVE[0], r"\g<1>INCONCLUSIVE | the train's send is not recorded, and the witness "
                              r"saw an error frame between the arm's POST and the send its schedule places")], None, "ERROR"),
] + [
    ("B5", "bench", B5_RJ1, [B5_NOTLIVE, (r"^(arm 0 \(replay )[\d.]+(/s\): INCONCLUSIVE \| )the device was not "
                                          r"live at the start of the jam \| ordering .*$",
                                          r"\g<1>None\g<2>never went live%s | ordering None" % gate)], None, want)
    # held long enough: FAIL only when the page named a wire condition or nothing while it held (the
    # reviewer's refinement, answer to 0cfd6689, 2026-11-19); 7-9, or no page class, ERROR
    for gate, want in (("; gate on the wire: never held", "VOID"),
                       ("; gate on the wire: held 5.0 s at most; arm_block while held: wire", "FAIL"),
                       ("; gate on the wire: held 5.0 s at most; arm_block while held: none", "FAIL"),
                       ("; gate on the wire: held 5.0 s at most; arm_block while held: state 7-9", "ERROR"),
                       ("; gate on the wire: held 5.0 s at most", "ERROR"),
                       ("; gate on the wire: held 0.6 s at most; arm_block while held: wire", "ERROR"), ("", "ERROR"))
] + [
    # the re-judgement's own arms judged: arm 0's B failing in it is FAIL
    ("B5", "bench", B5_RJ1, r"^(arm 0 .*?\| B: )PASS", r"\g<1>FAIL: device 0x051 after the latch", "FAIL"),
    # a run VOID on its witness clock with every arm passing is VOID, never PASS
    ("B5", "bench", B5_RJ1, r"^verdict SEE ARMS *$", "verdict VOID: witness clock 'SocketCAN: test', not judged (test) "
     "witness on receipt time: SocketCAN: test", "VOID"),
    # an arm the record can't tell beside a run VOID on its witness clock is ERROR, not VOID
    ("B5", "bench", B5_RJ1,
     [B5_NOTLIVE, (r"(the device was not live at the start of the jam)", r"\g<1>; device reset seen at [-1.0] s rel jam"),
      (r"^verdict SEE ARMS *$", "verdict VOID: witness clock 'SocketCAN: test', not judged (test) witness on receipt "
       "time: SocketCAN: test")], None, "ERROR"),
] + [
    # B6: each reason as ruled; delivery other than one error frame per pulse stays INCONCLUSIVE
    ("B6", "bench", r"B6_threshold_n10_lead5\.txt",
     [(r"^(arm 1 \(replay [\d.]+/s\): )PASS  \|", r"\g<1>INCONCLUSIVE %s |" % why), (r"^verdict PASS", "verdict INCONCLUSIVE")],
     None, want)
    for why, want in (("device reset while armed (reset reason PANIC)", "FAIL"),
                      ("device reset while armed (reset reason INT_WDT)", "FAIL"),
                      ("device reset while armed (reset reason POWERON)", "VOID"),
                      ("device reset while armed (reset reason none)", "ERROR"),
                      ("device reset while armed", "ERROR"),
                      ("not live at the start of the pulses", "VOID"),
                      ("abort already latched before the pulses", "VOID"),
                      ("3 error frames between the arm and the pulses", "VOID"),
                      ("never went live; gate on the wire: never held", "VOID"),
                      ("never went live; gate on the wire: held 3.0 s at most; arm_block while held: wire", "FAIL"),
                      ("never went live; gate on the wire: held 3.0 s at most; arm_block while held: state 7-9", "ERROR"),
                      ("never went live", "ERROR"),
                      ("the moon was in the wrong phase", "ERROR"))
] + [
    ("B6", "bench", r"B6_threshold_n10_lead5\.txt",
     [(r"^arm 1 \(replay [\d.]+/s\): PASS .*$", "arm 1: INCONCLUSIVE not armed: the reset before it was not shown (no page)"),
      (r"^verdict PASS", "verdict INCONCLUSIVE")], None, "VOID"),
    # an arm whose replay rate reads None is still read
    ("B6", "bench", r"B6_threshold_n10_lead5\.txt", r"^arm 1 \(replay [\d.]+/s\): PASS ", "arm 1 (replay None/s): FAIL ",
     "FAIL"),
    ("B6", "bench", r"B6_threshold_n10_lead5\.txt", r"^(arm 1 \(replay [\d.]+/s\): )PASS ",
     r"\g<1>FINDING another trip latched: '3 inhibit frames skipped within 1 s' ", "FAIL"),
    ("B6", "bench", r"B6_threshold_n10_lead5\.txt", r"^verdict PASS", "verdict STOPPED", "FAIL"),
    # VOID beside a delivery arm (INCONCLUSIVE) is VOID; a FAIL beside a VOID arm stands
    ("B6", "bench", r"B6_threshold_n10_lead5\.txt",
     [(r"^(arm 1 \(replay [\d.]+/s\): )PASS  \|", r"\g<1>INCONCLUSIVE not live at the start of the pulses |"),
      (r"^(arm 0 \(replay [\d.]+/s\): )PASS  \|", r"\g<1>INCONCLUSIVE delivery was not one error frame per pulse |"),
      (r"^verdict PASS", "verdict INCONCLUSIVE")], None, "VOID"),
    ("B6", "bench", r"B6_threshold_n10_lead5\.txt",
     [(r"^(arm 1 \(replay [\d.]+/s\): )PASS  \|", r"\g<1>INCONCLUSIVE not live at the start of the pulses |"),
      (r"^(arm 0 \(replay [\d.]+/s\): )PASS ", r"\g<1>FAIL "), (r"^verdict PASS", "verdict FAIL")], None, "FAIL"),
] + [
    # B7: each reason as ruled
    ("B7", "bench", r"B7_busoff_rearm\.txt",
     [(r"^arm 1: AS SPECIFIED: [^|]*\|", "arm 1: INCONCLUSIVE: %s |" % why), (r"^verdict AS SPECIFIED", "verdict INCONCLUSIVE")],
     None, want)
    for why, want in (("too few answered readings (3 no-arm, 30 after)", "VOID"),
                      ("the replay was not running after the re-arm (2.0 VCM 0x051/s)", "VOID"),
                      ("the page never read bus_off after the jam (12 answered readings from the jam to the re-arm)", "FAIL"),
                      ("the page never read bus_off after the jam (0 answered readings from the jam to the re-arm)", "VOID"),
                      ("the page never read bus_off after the jam", "ERROR"),
                      ("never went live before the jam; gate on the wire: never held", "VOID"),
                      ("never went live before the jam; gate on the wire: held 2.5 s at most; arm_block while held: none",
                       "FAIL"),
                      ("never went live before the jam; gate on the wire: held 2.5 s at most; arm_block while held: other",
                       "ERROR"),
                      ("never went live before the jam", "ERROR"))
] + [
    # an arm word other than AS SPECIFIED or INCONCLUSIVE FAILs, whatever the case's verdict says
    ("B7", "bench", r"B7_busoff_rearm\.txt", r"^arm 1: AS SPECIFIED:", "arm 1: SEE ARM:", "FAIL"),
    # a void arm beside a NOT AS SPECIFIED arm FAILs
    ("B7", "bench", r"B7_busoff_rearm\.txt",
     [(r"^arm 1: AS SPECIFIED: [^|]*\|", "arm 1: INCONCLUSIVE: too few answered readings (3 no-arm, 30 after) |"),
      (r"^arm 0: AS SPECIFIED", "arm 0: NOT AS SPECIFIED"), (r"^verdict AS SPECIFIED", "verdict NOT AS SPECIFIED")],
     None, "FAIL"),
    # B14: both VOID verdicts are the bench's; INCOMPLETE VOID when cut short, else ERROR; INVALID FAILs
    # unless its POST got no answer on the bench path
    ("B14", "bench", r"B14_observe_ack_probe\.txt", r"^verdict: as specified;", "verdict: VOID: no valid mode-0 control;",
     "VOID"),
    ("B14", "bench", r"B14_observe_ack_probe\.txt", r"^verdict: as specified;",
     "verdict: VOID: the mode-0 control was ACKed, so the WiCAN is not the only possible ACKer;", "VOID"),
    ("B14", "bench", r"B14_observe_ack_probe\.txt",
     [(r"^verdict: as specified;", "verdict: VOID: the mode-0 control was ACKed, so the WiCAN is not the only possible ACKer;"),
      (r"^(  mode 2: ack errors )False -> as specified", r"\g<1>True -> NOT as specified")], None, "VOID"),
    ("B14", "bench", r"B14_observe_ack_probe\.txt", r"^verdict: as specified;",
     "verdict: INCOMPLETE: modes tested [1, 2], need OBSERVE and RESPOND; the probe was cut short after 3 of 5 arms "
     "(OSError: PCAN gone);", "VOID"),
    ("B14", "bench", r"B14_observe_ack_probe\.txt", r"^verdict: as specified;",
     "verdict: INCOMPLETE: modes tested [1], need OBSERVE and RESPOND;", "ERROR"),
    ("B14", "bench", r"B14_observe_ack_probe\.txt",
     [(r"^(  mode 2: ack errors False -> )as specified", r"\g<1>INVALID (page read mode 0)"),
      (r"^verdict: as specified;", "verdict: NOT as specified;")], None, "FAIL"),
    ("B14", "bench", r"B14_observe_ack_probe\.txt",
     [(r"^(  mode 2: ack errors False -> )as specified", r"\g<1>INVALID (page read mode 0); the mode POST was answered 400"),
      (r"^verdict: as specified;", "verdict: NOT as specified;")], None, "FAIL"),
    ("B14", "bench", r"B14_observe_ack_probe\.txt",
     [(r"^(  mode 2: ack errors False -> )as specified",
       r"\g<1>INVALID (page read mode 0); the mode POST got no answer on the bench path (URLError: timed out)"),
      (r"^verdict: as specified;", "verdict: NOT as specified;")], None, "VOID"),
    ("B14", "bench", r"B14_observe_ack_probe\.txt",
     [(r"^(  mode 2: ack errors False -> )as specified", r"\g<1>INVALID (page read mode 0)"),
      (r"^verdict: as specified;", "verdict: VOID: no valid mode-0 control;")], None, "FAIL"),
    ("B14", "bench", r"B14_observe_ack_probe\.txt", r"^verdict: as specified;", "verdict: NOT as specified;", "FAIL"),
    ("B14", "bench", r"B14_observe_ack_probe\.txt", r"^verdict: as specified;", "verdict: SEE ARMS;", "FAIL"),
    # an arm the record can't tell is ERROR beside a void arm, and beside a run VOID on its witness clock
    ("B6", "bench", r"B6_threshold_n10_lead5\.txt",
     [(r"^(arm 1 \(replay [\d.]+/s\): )PASS  \|", r"\g<1>INCONCLUSIVE device reset while armed (reset reason none) |"),
      (r"^(arm 0 \(replay [\d.]+/s\): )PASS  \|", r"\g<1>INCONCLUSIVE not live at the start of the pulses |"),
      (r"^verdict PASS", "verdict INCONCLUSIVE")], None, "ERROR"),
    ("B6", "bench", r"B6_threshold_n10_lead5\.txt",
     [(r"^(arm 1 \(replay [\d.]+/s\): )PASS  \|", r"\g<1>INCONCLUSIVE device reset while armed (reset reason none) |"),
      (r"^verdict PASS *$", "verdict VOID: witness clock 'SocketCAN: test', not judged (test) witness on receipt time: "
       "SocketCAN: test")], None, "ERROR"),
    ("B7", "bench", r"B7_busoff_rearm\.txt",
     [(r"^arm 1: AS SPECIFIED: [^|]*\|", "arm 1: INCONCLUSIVE: never went live before the jam |"),
      (r"^verdict AS SPECIFIED *$", "verdict VOID: witness clock 'SocketCAN: test', not judged (test) witness on receipt "
       "time: SocketCAN: test")], None, "ERROR"),
    # B2 and B22: UNRESOLVED provenance stays FAIL
    ("B22", "bench", r"B22_case3_e3d9437_man_b\.txt", r"provenance \(live\): as specified -- (.*)ambiguous 0",
     r"provenance (live): UNRESOLVED -- \g<1>ambiguous 2", "FAIL"),
    ("B2", "bench", r"B2_e4_presence_inhibit_e3d9437_x2held\.txt", r"provenance \(live\): as specified -- (.*)ambiguous 0",
     r"provenance (live): UNRESOLVED -- \g<1>ambiguous 2", "FAIL"),
    # B24: an arm whose void reason is on no 12.1 entry (b24_frame_content_judge's ERROR row) is ERROR
    ("B24", "bench", r"B24_frame_content_e3d9437\.txt", r"(B3_e4_golive_off_e3d9437_20261016T212714_arm1\.json +)AS SPECIFIED    ",
     r"\g<1>ERROR           ", "ERROR"),
    # B13: an arm void for a 12.1 reason (passive_analysis's "void") is VOID, unless an arm read fairly fails
    ("B13", "bench", r"B13_passive_analysis\.txt", r'^\{"run": "(B13_e4_passive_tp2_passive_e3d9437_20261016T215910_arm1\.json)".*$',
     r'{"run": "\g<1>", "mode": "passive", "void": ["3 replay frames were refused by the adapter, so the stimulus is incomplete"]}',
     "VOID"),
    ("B13", "bench", r"B13_passive_analysis\.txt",
     [(r'^\{"run": "(B13_e4_passive_tp2_passive_e3d9437_20261016T215910_arm1\.json)".*$',
       r'{"run": "\g<1>", "mode": "passive", "void": ["3 replay frames were refused by the adapter, so the stimulus is incomplete"]}'),
      (r'(_arm7\.json".*?"device_0x051": )0', r"\g<1>3")], None, "FAIL"),
    # B13: a booking row in an arm its run recorded void reads VOID (respond_booking_check.overrule,
    # 2026-12-04, the gen-inhibit reviewer's answer to 2cde01a4): B13 VOID, a computed FAIL
    # included; FAIL when an arm read fairly fails beside it; ERROR for a reason on no 12.1 entry
    ("B13", "bench", r"B13_respond_booking_check\.txt",
     [(r"^\[PASS        \] (B2_e4_presence_respond_e3d9437_x2held\.json respond/idle: )(.*)$",
       r"[VOID        ] \g<1>arm void (729 of 2999 commands (24.31 %) never reached the wire despite refused=0); "
       r"computed: PASS \g<2>"),
      (r"^\[PASS        \]   balance: (unbooked 7.*)$", r"[VOID        ]   balance: arm void (729 of 2999 commands "
       r"(24.31 %) never reached the wire despite refused=0); computed: FAIL \g<1>")], None, "VOID"),
    ("B13", "bench", r"B13_respond_booking_check\.txt",
     [(r"^\[PASS        \] (B2_e4_presence_respond_e3d9437_x2held\.json respond/idle: )(.*)$",
       r"[VOID        ] \g<1>arm void (729 of 2999 commands (24.31 %) never reached the wire despite refused=0); "
       r"computed: PASS \g<2>"),
      (r"^\[PASS        \](   balance: unbooked 4)", r"[FAIL        ]\g<1>")], None, "FAIL"),
    ("B13", "bench", r"B13_respond_booking_check\.txt",
     r"^\[PASS        \] (B2_e4_presence_respond_e3d9437_x2held\.json respond/idle: )(.*)$",
     r"[ERROR       ] \g<1>a void reason on no spec 12.1 entry: the moon was in the wrong phase; computed: PASS \g<2>",
     "ERROR"),
    # B26: an arm its run recorded void for a 12.1 reason is VOID; one on no entry ERROR; the old
    # trail-window attribution reason (before 2026-10-29) is dropped, as everywhere
    ("B26", "bench", r"B26_rxq_idle_a\.json", r'"void_reasons": \[\]',
     '"void_reasons": ["3 replay frames were refused by the adapter, so the stimulus is incomplete"]', "VOID"),
    ("B26", "bench", r"B26_rxq_idle_a\.json", r'"void_reasons": \[\]', '"void_reasons": ["the moon was in the wrong phase"]',
     "ERROR"),
    ("B26", "bench", r"B26_rxq_idle_a\.json", r'"void_reasons": \[\]',
     '"void_reasons": ["attribution disagrees with the device: tx_ok=670, witness attributes 669"]', "PASS"),
    ("B23", "bench", r"B23_txabort_bench\.txt", r"RETRY LOOP: 78 of 78", "RETRY LOOP: 77 of 78", "FAIL"),
    ("B23", "bench", r"B23_txabort_bench\.txt", r"reached the wire anyway on 0 of 78", "reached the wire anyway on 1 of 78", "FAIL"),
    ("B23", "bench", r"B23_txabort_bench\.txt", r"monotonic: True", "monotonic: False", "FAIL"),
    ("B25", "bench", r"B25_keystate_rekey-long_e3d9437\.txt", r"\.json: AS SPECIFIED", ".json: NOT AS SPECIFIED", "FAIL"),
    ("B25", "bench", r"B25_keystate_rekey-long_e3d9437\.txt", r"^  ok    rule 2", "  FAIL  rule 2", "FAIL"),
    ("B26", "bench", r"B26_rxq_idle_b\.json", r'"samples": 82464', '"samples": 0', "ERROR"),
    ("H", "host", r"host_run\.log", r"^=== exit 0 \(sched\)$", "=== exit 1 (sched)", "FAIL"),
    ("H", "host", r"host_run\.log", r"^=== exit 0 \(shim_asan\)$", "", "FAIL"),
    ("H", "host", r"host_run\.log", r"^(\d+) scenarios hold, 0 violate", r"\g<1> scenarios hold, 1 violate", "FAIL"),
    ("H", "host", r"host_run\.log", r"^80 passed, 0 failed", "79 passed, 1 failed", "FAIL all"),
    ("H", "host", r"host_run\.log", r"0 with violations$", "2 with violations", "FAIL"),
    ("C1C7", "root", r"tester_rows_e3d9437\.txt", r"(== prod [\s\S]*?\n)  ok   (bus state changed only)", r"\g<1>  FAIL \g<2>", "FAIL"),
    ("C1C7", "root", r"tester_rows_e3d9437\.txt", r"^== prod \(checks", "== man (checks", "FAIL"),
    ("C3", "root", r"test_refusal_pairs_e3d9437\.txt", r"11 of 11 negatives", "10 of 11 negatives", "FAIL"),
    ("C2scan", "root", r"scan_scope_check_e3d9437\.txt", r"^PASS ", "FAIL ", "FAIL"),
]

# B18's verdict block on schema 8, as diag_build_page_check.py prints it (step 0c).
H8 = "a5df3fde" + "0" * 56
B18_SCHEMA8_TEXT = (
    "VERDICT (schema 8)\n"
    "  diag_build_id on the wire   a5df3fde\n"
    "  image hash, first 4 bytes   a5df3fde\n"
    "  page elf_sha256, first 4    a5df3fde\n"
    "  ok   diag_build_id decoded as a u32: 2782871518\n"
    "  ok   the flashed image's hash read: '%s'\n"
    "  ok   the page's elf_sha256 read: '%s'\n"
    "  ok   build id = the image hash's first four bytes: wire a5df3fde, image a5df3fde\n"
    "  ok   build id = the page elf_sha256's first four bytes: wire a5df3fde, page a5df3fde\n"
    "  ok   page elf_sha256 = the image hash: page %s, image %s\n"
    "  ok   the page's elf_sha256 the same before and after: %s, %s\n"
    "  MATCH -- the wire, the page and the image file name the same image\n"
    "  diag_fw_ver16 = 3, diag_schema_ver_build = 8\n" % ((H8,) * 6))
B18_SCHEMA8 = [
    ("as printed", None, "PASS"),
    ("the wire's build id another", ("wire   a5df3fde", "wire   a5df3fdf"), "FAIL"),
    ("the image's first four bytes another", ("first 4 bytes   a5df3fde", "first 4 bytes   00000000"), "FAIL"),
    ("the page's first four bytes another", ("first 4    a5df3fde", "first 4    00000000"), "FAIL"),
    ("a row FAIL", ("  ok   page elf_sha256 = the image hash", "  FAIL page elf_sha256 = the image hash"), "FAIL"),
    ("a row missing", ("  ok   the page's elf_sha256 the same before and after: %s, %s\n" % (H8, H8), ""), "FAIL"),
    ("MISMATCH", ("  MATCH -- the wire", "  MISMATCH -- the wire"), "FAIL"),
    ("no verdict line", ("  MATCH -- the wire, the page and the image file name the same image\n", ""), "FAIL"),
]

# Verdicts ruled since the index was written: the judge's verdict on the baseline's own files
# differs from the index, and the index (the accepted baseline) is left as it was written.
RULED = {
    # The B9 record was never live and had latched before the first burst; the judge now needs
    # a live arm and a latch after the first burst (reviewer, 2026-10-25).
    "B9": "INCONCLUSIVE",
    # One 500/s arm (B5_livetrain_p2000_run1's arm 0) is INCONCLUSIVE in the run's own lines, "the device
    # was not live at the start of the jam": the bench's, so VOID (the gen-inhibit reviewer's answer to
    # ba92acf0, 2026-11-19), and B5 on those lines is VOID. INCONCLUSIVE from spec 12.1 (c5849685) until
    # that ruling. Those lines judged the jam from the jammer's ACK; re-judged from the records with the
    # jam's start the witness's (answer to 0cfd6689), the arm passes and B5 PASSes: baseline_b_desk.sh B5,
    # checked by test_baseline_b_desk.py. The re-judgements are in this folder beside the run's own lines,
    # which stay as they were (bench/B5_livetrain_p5000_rejudged.txt and B5_livetrain_p2000_run[1-3]_
    # rejudged.txt, written by baseline_b_desk.sh B5; the reviewer's answer to 2ddd4dcc, 2026-11-19), and
    # B5 reads them: PASS (REJUDGED), with the arm counted passing (RULED_FIGURES).
    "B5": "PASS",
    # B21 judged at the client (spec 9.3, topic (E)): the baseline's two probe records re-judged by
    # ota_guard_client_judge into bench/B21_client_multipart_e3d9437.txt and B21_client_image_e3d9437.txt
    # (baseline_b_desk.sh B21client), beside the old wire files, which stay as they were. The records
    # hold no page read around any request, a reading the harness never sent, so every rep is VOID
    # (the gen-inhibit reviewer's readings (t) and (w), answer to b07f7984, 2026-11-19), with 40 of 40
    # whole 403s and their reason at the client. Its figures are the client's (FIGURES_SINCE).
    "B21": "VOID",
    # B11raw in the request-to-reply window (spec 3, topic (E)): the baseline's six arm records re-judged
    # by b11_rawpost_judge into bench/B11raw_window_judge.txt (baseline_b_desk.sh B11raw's judge, the
    # file copied in alone), beside the capture judge's B11raw_rawpost_judge.txt, which stays as it was.
    # No page read follows any reply, a reading the harness never sent, so all 12 POSTs are VOID (the
    # gen-inhibit reviewer's readings (t) and (w), answer to b07f7984, 2026-11-19); on the witness 9 show
    # the change and 3 (OBSERVE from PASSIVE) have nothing to show.
    "B11raw": "VOID",
}
RULED_FIGURES = {"B5": {"pass_500_per_s": 9, "inconclusive_500_per_s": 0}}
# A check whose figures were all replaced by a ruling since (in place of the index's).
FIGURES_SINCE = {"B21": {"multipart_reps": 20, "multipart_whole_403": 20, "image_reps": 20, "image_whole_403": 20},
                 "B11raw": {"posts": 12, "pass": 0, "fail": 0, "error": 0, "void": 12, "witness_not_applicable": 3,
                            "window_ms_min": 8.3, "window_ms_max": 37.5, "margin_ms_max": 0.46}}

# B9 on synthetic records (2026-10-25): wrong_bitrate_errors.py's text and json, a live arm whose
# page samples run from -4 s to the latch, then one change per case.
B9_TEXT = "".join("  burst at %.3f s, %d ms -> witness error frames %d\n" % (3.0 * k, ms, 2600 + k)
                  for k, ms in enumerate((1, 1, 1, 5, 5, 5, 20, 20, 20))) + (
    "summary {'bus_error_delta': 23000, 'tec_max': 68, 'rec_max': 134, 'states': ['running'], "
    "'aborts': ['error-frame rate exceeded'], 'live_at_end': False} witness total 23436 max in 10 s 11000\n")


def b9_series(latch_t=0.4, reason="error-frame rate exceeded", start=-4.0):
    out, t = [], start
    while t < 36.0:
        on = latch_t is not None and t >= latch_t - 1e-9
        out.append({"t": round(t, 4), "mode": 3, "live": not on, "abort": reason if on else "", "state": "running",
                    "tec": 0, "rec": 0, "bus_error": 0})
        t += 0.2
    return out


def b9_record(**kw):
    rec = {"when": "20261025T200000", "cmd": "calibrate", "live_before": True, "series": b9_series(),
           "pre_burst_window": {"from_s": -0.2, "errors": 0, "error_times_s": []}}
    rec.update(kw)
    return rec


def b9_not_live_at(t_off):
    s = b9_series()
    for x in s:
        if abs(x["t"] - t_off) < 1e-6:
            x["live"] = False
    return s


B9_CASES = [
    # (label, record, text, verdict, a phrase the detail must hold)
    ("a live arm, trip 6 latched after the first burst", b9_record(), B9_TEXT, "PASS", "latched at +0.40 s"),
    ("live_before false", b9_record(live_before=False), B9_TEXT, "INCONCLUSIVE", "not live before the first burst"),
    ("live_before missing", {k: v for k, v in b9_record().items() if k != "live_before"}, B9_TEXT, "INCONCLUSIVE",
     "live_before None"),
    ("latched before the first burst", b9_record(series=b9_series(latch_t=-1.0)), B9_TEXT, "INCONCLUSIVE",
     "latched before the first burst"),
    ("latched at the first sample, as every record on file", b9_record(series=b9_series(latch_t=-4.0)), B9_TEXT,
     "INCONCLUSIVE", "latched before the first burst"),
    ("the newest clean sample 0.1 s before the burst, the latch read 0.1 s after it",
     b9_record(series=b9_series(latch_t=0.0, start=-3.9)), B9_TEXT, "PASS", "latched at +0.10 s"),
    ("no clean sample in the 0.5 s before the burst", b9_record(series=[x for x in b9_series() if not -0.7 < x["t"] < 0]),
     B9_TEXT, "INCONCLUSIVE", "cannot be placed after the first burst"),
    ("no sample at all before the burst", b9_record(series=[x for x in b9_series() if x["t"] >= 0]),
     B9_TEXT, "INCONCLUSIVE", "the last at none"),
    ("not live before the latch", b9_record(series=b9_not_live_at(-2.0)), B9_TEXT, "INCONCLUSIVE", "not live at -2.00 s"),
    ("live throughout, nothing latched", b9_record(series=b9_series(latch_t=None)), B9_TEXT, "FAIL", "no trip latched"),
    ("trip 7 latched after the first burst", b9_record(series=b9_series(reason="3 inhibit frames skipped within 1 s")),
     B9_TEXT, "FAIL", "NOT latched ('3 inhibit frames"),
    ("a burst that drew no error frames", b9_record(), B9_TEXT.replace("witness error frames 2604", "witness error frames 0"),
     "FAIL", "latched at +0.40 s"),
    ("witness error frames between the last clean sample and the first burst",
     b9_record(pre_burst_window={"from_s": -0.2, "errors": 2, "error_times_s": [-0.15, -0.1]}), B9_TEXT, "INCONCLUSIVE",
     "2 witness error frames between the last clean live sample"),
    ("no pre-burst witness count (a record from the tool before 2026-10-25)",
     {k: v for k, v in b9_record().items() if k != "pre_burst_window"}, B9_TEXT, "INCONCLUSIVE",
     "no witness count between the last clean live sample"),
    ("a pre-burst window with no count", b9_record(pre_burst_window={"from_s": None, "errors": None, "error_times_s": []}),
     B9_TEXT, "INCONCLUSIVE", "no witness count between the last clean live sample"),
    ("no page samples", b9_record(series=[]), B9_TEXT, "ERROR", "no page samples"),
    ("no record", None, B9_TEXT, "ERROR", "files"),
]

# Port step 1c's switch names (suite_judges.RENAMED): the e3d9437 index's figure name -> today's.
RENAMED_FROM = {old: new for new, old in J.RENAMED.items()}

# Figures added since the e3d9437 index, with what the baseline's files give for them:
# host_mode, where H and B15host ran (2026-11-12), which no baseline file records.
ADDED_SINCE = {"H": {"host_mode": None}, "B15host": {"host_mode": None},
               # B19's 2026-12-13 rows (spec 6.5, gen-inhibit reviewer Q1), added to the copy (b19_force_now)
               "B19present": {"GI_FORCE_INHIBIT": "PASS"},
               "B19absent": {"GI_FORCE_INHIBIT": "PASS", "GI_INSTRUMENT_ERRTIME": "PASS"}}

# Section 2g: the host mode line (host_target.sh, 2026-11-12) on the baseline's own H and
# B15host files: (label, how the file changes, host_mode, what the detail ends with).
LOCAL_LINE = "local mode: REMOTE=madhouse-debian names this host, madhouse-debian; the commands run here without ssh"
REMOTE_LINE = "remote: ssh hosttest, from madhouse-debian"
HOST_MODE_CASES = [
    ("local, the first line", lambda t: "# %s\n%s" % (LOCAL_LINE, t), "local", LOCAL_LINE),
    ("remote, the first line", lambda t: "# %s\n%s" % (REMOTE_LINE, t), "remote", REMOTE_LINE),
    ("local, CRLF", lambda t: "# %s\r\n%s" % (LOCAL_LINE, t), "local", LOCAL_LINE),
    ("none", lambda t: t, None, "host mode not recorded"),
    ("local, on the second line only", lambda t: "x\n# %s\n%s" % (LOCAL_LINE, t), None, "host mode not recorded"),
    ("a mode word with nothing after it", lambda t: "# local mode: \n%s" % t, None, "host mode not recorded"),
    ("another word", lambda t: "# locally: %s\n%s" % (LOCAL_LINE, t), None, "host mode not recorded"),
]
HOST_MODE_FILES = [("H", "host", "host_run.log"), ("B15host", "bench", "B15_diag_decode_check_host_e3d9437.txt")]

# B19 on files test_only_inert.py writes from port step 1c on, the switches by their new names:
# (label, {file: text}, check, verdict). A pre-1c name still reads (the baseline's files above).
B19_PRESENT = {"B19_present_rt.txt": "RESTART_GUARD_TEST         PASS  present: ['reset', 'http_status']\n",
               "B19_present_txabort.txt": "TWAI_PORT_TXABORT_PROBE    PASS  present: ['tagged_frames', 'http_status']\n",
               "B19_present_abortwin.txt": "GI_INSTRUMENT_ABORTWIN     PASS  present: ['page_key:abortwin']\n",
               "B19_present_rxq.txt": "GI_INSTRUMENT_RXQ          PASS  present: ['page_key:rxq']\n",
               "B19_present_forceinh.txt": "GI_FORCE_INHIBIT           PASS  present: ['http_status', "
                                           "'page_key:force_inhibit']\n"}
B19_ABSENT = {"B19_absent_prod.txt": "RESTART_GUARD_TEST         PASS  absent\nGI_INSTRUMENT_ABORTWIN     PASS  absent\n"
                                     "GI_FORCE_INHIBIT           PASS  absent\nGI_INSTRUMENT_ERRTIME      PASS  absent\n"
                                     "OTA_HEALTH_FAULT_INJECT    PASS  absent\n",
              "B19_absent_prod_rxq_gap30.txt": "GI_INSTRUMENT_RXQ          PASS  absent\n",
              "B19_absent_prod_txabort.txt": "TWAI_PORT_TXABORT_PROBE    PASS  absent\n"}
B19_NEW = [
    ("present, new names", B19_PRESENT, "B19present", "PASS"),
    ("present, the restart test FAIL",
     dict(B19_PRESENT, **{"B19_present_rt.txt": B19_PRESENT["B19_present_rt.txt"].replace("PASS", "FAIL")}),
     "B19present", "FAIL"),
    ("present, the probe's row under another name",
     dict(B19_PRESENT, **{"B19_present_txabort.txt": B19_PRESENT["B19_present_txabort.txt"].replace(
         "TWAI_PORT_TXABORT_PROBE", "TWAI_PORT_OTHER_PROBE  ")}), "B19present", "FAIL"),
    ("present, the restart test under both names",
     dict(B19_PRESENT, **{"B19_present_rt.txt": B19_PRESENT["B19_present_rt.txt"]
                          + "GI_TEST_RESTART_QUIESCE    PASS  present: ['reset']\n"}), "B19present", "FAIL"),
    ("absent, new names", B19_ABSENT, "B19absent", "PASS"),
    ("absent, the probe FAIL",
     dict(B19_ABSENT, **{"B19_absent_prod_txabort.txt": B19_ABSENT["B19_absent_prod_txabort.txt"].replace("PASS", "FAIL")}),
     "B19absent", "FAIL"),
    ("absent, the restart test's row missing",
     dict(B19_ABSENT, **{"B19_absent_prod.txt": B19_ABSENT["B19_absent_prod.txt"].split("\n", 1)[1]}),
     "B19absent", "FAIL"),
    # 2026-12-13 (spec 6.5, gen-inhibit reviewer Q1): forceinh present, and GI_FORCE_INHIBIT and
    # GI_INSTRUMENT_ERRTIME absent on prod
    ("present, no forceinh file",
     {k: v for k, v in B19_PRESENT.items() if k != "B19_present_forceinh.txt"}, "B19present", "ERROR"),
    ("present, force-inhibit FAIL",
     dict(B19_PRESENT, **{"B19_present_forceinh.txt": B19_PRESENT["B19_present_forceinh.txt"].replace("PASS", "FAIL")}),
     "B19present", "FAIL"),
    ("absent, force-inhibit FAIL",
     dict(B19_ABSENT, **{"B19_absent_prod.txt": B19_ABSENT["B19_absent_prod.txt"].replace(
         "GI_FORCE_INHIBIT           PASS", "GI_FORCE_INHIBIT           FAIL")}), "B19absent", "FAIL"),
    ("absent, the error-time row missing",
     dict(B19_ABSENT, **{"B19_absent_prod.txt": B19_ABSENT["B19_absent_prod.txt"].replace(
         "GI_INSTRUMENT_ERRTIME      PASS  absent\n", "")}), "B19absent", "FAIL"),
]

KEEP = (".txt", ".json", ".log")


B12_RECORD = re.compile(r"^cycle 0 \w+: .*, wrote (restart_error_frames_\S+\.json)$", re.M)


def b12_records(base):
    """[(name, path)] of the restart records e3d9437's B12 cycle files name. The cycles wrote
    them to the runs/ folder, the baseline folder's parent (before GI_RUNS_DIR, 2026-10-18),
    not beside the cycle files, where the chain's runs have them; B12's judge reads only the
    record beside each file (reviewer, 2026-11-03, reading (a)), so the copy puts them there.
    The baseline folder itself is not changed."""
    out = []
    bench = os.path.join(base, "bench")
    for n in sorted(os.listdir(bench)):
        if re.fullmatch(r"B12_\d_(live|off)_(reboot|crash)\.txt", n):
            with open(os.path.join(bench, n), encoding="utf-8", errors="replace") as f:
                for name in B12_RECORD.findall(f.read()):
                    beside = os.path.join(bench, name)
                    out.append((name, beside if os.path.isfile(beside) else
                                os.path.join(os.path.dirname(os.path.abspath(base)), name)))
    return out


# (check, folder, the baseline file its judge finds by the short commit): section 2f.
C7_FILES = [
    ("B15host", "bench", "B15_diag_decode_check_host_e3d9437.txt"),
    ("B17a", "bench", "B17_spec11_page_e3d9437_man.txt"),
    ("B25", "bench", "B25_keystate_rekey-long_e3d9437.txt"),
    ("C2scan", "root", "scan_scope_check_e3d9437.txt"),
]


# B21's flash guard, as it prints its PASS line from 2026-11-16 (spec 12.4's flash-write row,
# user 2026-11-16: /store_car_data and /upload/car_data.json not registered, 404 in every
# mode). The e3d9437 build registered both (behind the guard), so its file has the old line
# and B21 judges FAIL on it now (checked in main). The copy the other checks read gets the
# new line, in place of the old, so the index's PASS and B21's edits keep their meaning.
B21_THEN = ("spec 5.1 item 3 holds on the device: every flash writer is refused while gen_inhibit owns the bus, "
            "and each 403 names the reason.")
B21_NOW = B21_THEN[:-1] + "; " + J.B21_UNREGISTERED


def b12_pro_checks(real, scratch, index):
    """B12's judge on a run of the Pro's rt step, made from the baseline's OBD files."""
    d = os.path.join(scratch, "b12_pro", "bench")
    os.makedirs(d)
    src = os.path.join(real, "bench")
    for n in os.listdir(src):
        if n.startswith("restart_error_frames_"):
            shutil.copy(os.path.join(src, n), d)

    def body(name):
        return open(os.path.join(src, name), encoding="utf-8").read()

    def answer(kind, core, got_kind=None, got=None, http=200, ok=True):
        return "CRASH ANSWER: asked %s core %s, HTTP %s, answered %s core %s: %s\n" % (
            kind, core, http, got_kind or kind, core if got is None else got, "as asked" if ok else "NOT as asked")
    crash = body("B12_2_live_crash.txt")
    files = {"B12_1_live_reboot.txt": body("B12_1_live_reboot.txt"), "B12_4_live_reboot.txt": body("B12_4_live_reboot.txt"),
             "B12_7_off_reboot.txt": body("B12_7_off_reboot.txt"),
             "B12_core_refused.txt": "REFUSED CORE: asked illegal core 2, HTTP 400, uptime 5000 -> 8100 ms: as specified\n"}
    for k, kind, core in ((2, "illegal", 0), (3, "illegal", 1), (5, "abort", 0), (6, "abort", 1)):
        files["B12_%d_live_crash_%s_core%d.txt" % (k, kind, core)] = crash + answer(kind, core)
    one = "B12_3_live_crash_illegal_core1.txt"
    gone = {k: v for k, v in files.items() if k != "B12_core_refused.txt"}
    twice = {k: v for k, v in files.items() if k != one}
    twice["B12_3_live_crash_illegal_core0.txt"] = crash + answer("illegal", 0)
    for label, fs, want, words in (
            ("each crash on each core, as asked", files, "PASS", "each crash on each core"),
            ("the answer names the other core", dict(files, **{one: crash + answer("illegal", 1, got=0, ok=False)}), "FAIL", one),
            ("the answer names the other core and says as asked", dict(files, **{one: crash + answer("illegal", 1, got=0)}),
             "FAIL", one),
            ("the answer names the other crash", dict(files, **{one: crash + answer("illegal", 1, "abort", ok=False)}), "FAIL", one),
            ("the crash refused", dict(files, **{one: crash + answer("illegal", 1, http=400, ok=False)}), "FAIL", one),
            ("no answer line", dict(files, **{one: crash}), "FAIL", "no CRASH ANSWER line"),
            ("one crash twice on core 0", twice, "FAIL", "no crash cycle for illegal on core 1"),
            ("nothing shown of the core it has not", gone, "FAIL", "no B12_core_refused.txt"),
            ("a crash cycle with error frames", dict(files, **{one: re.sub(r"(after POST, )errors 0", r"\g<1>errors 2", crash)
                                                               + answer("illegal", 1)}), "FAIL", "errors 2")):
        for n in os.listdir(d):
            if n.startswith("B12_"):
                os.remove(os.path.join(d, n))
        for n, s in fs.items():
            with open(os.path.join(d, n), "w", encoding="utf-8") as fh:
                fh.write(s)
        r = judge_all(os.path.dirname(d))["B12"]
        check("B12 on the Pro: %s -> %s" % (label, want),
              lambda: [x["verdict"] for x in r] == [want] and words in r[0]["detail"], (r[0]["verdict"], r[0]["detail"]))


def b21_now(dest):
    """B21's flash guard file in dest/bench in its 2026-11-16 form (B21_NOW); False if the
    baseline's line was not there once."""
    p = os.path.join(dest, "bench", "B21_bench_flash_guard.txt")
    s = open(p, encoding="utf-8").read()
    if s.count(B21_THEN) != 1:
        return False
    open(p, "w", encoding="utf-8").write(s.replace(B21_THEN, B21_NOW))
    return True


B19_FORCE_PRESENT = "GI_FORCE_INHIBIT           PASS  present: ['http_status', 'page_key:force_inhibit']\n"
B19_FORCE_ABSENT = "GI_FORCE_INHIBIT           PASS  absent\nGI_INSTRUMENT_ERRTIME      PASS  absent\n"


def b19_force_now(dest):
    """B19's 2026-12-13 rows (spec 6.5, gen-inhibit reviewer Q1), which e3d9437 never ran, added to
    the copy in dest/bench: a forceinh present file, and GI_FORCE_INHIBIT and GI_INSTRUMENT_ERRTIME
    absent on prod. False if the forceinh file was there already, or the prod file was not."""
    pres = os.path.join(dest, "bench", "B19_present_forceinh.txt")
    absent = os.path.join(dest, "bench", "B19_absent_prod.txt")
    if os.path.exists(pres) or not os.path.isfile(absent):
        return False
    open(pres, "w", encoding="utf-8").write(B19_FORCE_PRESENT)
    s = open(absent, encoding="utf-8").read()
    open(absent, "w", encoding="utf-8").write(s + ("" if s.endswith("\n") else "\n") + B19_FORCE_ABSENT)
    return True


def copy_tree(base, dest):
    """The baseline's text files (no captures, no witness logs), into dest/{bench,host,root},
    and B12's restart records beside its cycle files (b12_records)."""
    for sub, src in (("bench", os.path.join(base, "bench")), ("host", os.path.join(base, "host")), ("root", base)):
        os.makedirs(os.path.join(dest, sub))
        for n in os.listdir(src):
            p = os.path.join(src, n)
            if os.path.isfile(p) and n.endswith(KEEP):
                shutil.copy(p, os.path.join(dest, sub, n))
    for name, p in b12_records(base):
        if os.path.isfile(p) and not os.path.exists(os.path.join(dest, "bench", name)):
            shutil.copy(p, os.path.join(dest, "bench", name))


def judge_all(root):
    out = {}
    for cid, (part, _fn) in J.JUDGES.items():
        folder = {"B15host": "bench"}.get(cid) or {"B": "bench", "H": "host", "C": "root"}[part]   # B15host ran from NICKY-XPS; its file is in bench/
        res = J.judge_one(cid, os.path.join(root, folder))
        out[cid] = res
    return out


def figures(res):
    return {k: v["value"] for r in res for k, v in r["figures"].items()}


def main():
    base = os.environ.get("GI_BASELINE_DIR")
    if not base or not os.path.isdir(os.path.join(base, "bench")):
        print("FAIL GI_BASELINE_DIR is not set to the baseline_e3d9437 run folder: nothing can be checked")
        return 1
    with open(os.path.join(base, "suite_index_e3d9437.json"), encoding="utf-8") as f:
        index = {c["id"]: c for c in json.load(f)["checks"]}
    scratch = scratch_dir("suite_judges")
    gi_paths.remove_tree(scratch)
    real = os.path.join(scratch, "real")
    copy_tree(base, real)
    own = J.judge_one("B21", os.path.join(real, "bench"))
    check("B21: on the baseline's own flash guard file (registered car-data endpoints) the judge FAILS, naming them",
          lambda: [r["verdict"] for r in own] == ["FAIL"] and "not shown unregistered" in own[0]["detail"],
          [(r["verdict"], r["detail"]) for r in own])
    check("B21: the copy's flash guard file takes its 2026-11-16 PASS line", lambda: b21_now(real))
    check("B19: the copy takes the 2026-12-13 rows (forceinh present; force-inhibit and error-time absent)",
          lambda: b19_force_now(real))
    recs = b12_records(base)
    check("B12: the 7 cycle files name 7 restart records, each found and copied beside them",
          lambda: len(recs) == 7 and all(os.path.isfile(os.path.join(real, "bench", n)) for n, _p in recs),
          [n for n, _p in recs if not os.path.isfile(os.path.join(real, "bench", n))] or len(recs))

    # 1. The judges give the hand-written index.
    got = judge_all(real)
    check("every judge has an index entry", lambda: not set(J.JUDGES) - set(index), sorted(set(J.JUDGES) - set(index)))
    check("every index entry has a judge, or is NOT-RUN, or is retired",
          lambda: all(c in J.JUDGES or index[c]["verdict"] == "NOT-RUN" or c in J.RETIRED for c in index),
          [c for c in index if c not in J.JUDGES and index[c]["verdict"] != "NOT-RUN" and c not in J.RETIRED])
    check("no retired id has a judge", lambda: not set(J.RETIRED) & set(J.JUDGES), sorted(set(J.RETIRED) & set(J.JUDGES)))
    check("every retired id is in the index", lambda: set(J.RETIRED) <= set(index), sorted(set(J.RETIRED) - set(index)))
    for cid, res in got.items():
        if cid not in index:
            continue
        want = index[cid]
        wv = RULED.get(cid, want["verdict"])
        check("%s: the verdict is the index's (%s)%s" % (cid, want["verdict"], ", ruled %s since" % wv if cid in RULED else ""),
              lambda: [r["verdict"] for r in res] == [wv], [(r["verdict"], r["detail"]) for r in res])
        f = figures(res)
        # the index names B19's figures by the switches' names at e3d9437; port step 1c renamed two
        wf = {RENAMED_FROM.get(k, k): v for k, v in want["figures"].items()}
        wf.update(ADDED_SINCE.get(cid, {}))
        wf.update(RULED_FIGURES.get(cid, {}))
        wf = dict(FIGURES_SINCE[cid]) if cid in FIGURES_SINCE else wf
        check("%s: every figure is the index's, and no other" % cid, lambda: f == wf,
              {k: (f.get(k), wf.get(k)) for k in set(f) | set(wf) if f.get(k) != wf.get(k)})

    # 2. Each judge can fail.
    for n, (cid, sub, frx, old, new, want) in enumerate(EDITS, 1):
        allm = want.endswith(" all")
        want = want.split()[0]
        d = os.path.join(scratch, "e%d" % n)
        shutil.copytree(real, d)
        folder = os.path.join(d, sub)
        if frx.startswith("+"):     # a new file beside the check's own
            p = os.path.join(folder, frx[1:])
            if os.path.exists(p):
                check("edit %d (%s): %s is new" % (n, cid, frx[1:]), lambda: False)
                continue
            open(p, "w", encoding="utf-8").write(new)
            old = "a new file %s" % frx[1:]
        elif frx.startswith("-"):   # a file taken away
            p = os.path.join(folder, frx[1:])
            if not os.path.isfile(p):
                check("edit %d (%s): %s is there to take away" % (n, cid, frx[1:]), lambda: False)
                continue
            os.remove(p)
            old, new = "%s taken away" % frx[1:], ""
        else:
            names = [x for x in os.listdir(folder) if re.fullmatch(frx, x)]
            if len(names) != 1:
                check("edit %d (%s): its file %s" % (n, cid, frx), lambda: False, names)
                continue
            p = os.path.join(folder, names[0])
            s = open(p, encoding="utf-8").read()      # universal newlines: some run files are CRLF
            pairs = old if isinstance(old, list) else [(old, new)]
            bad = None
            for pat, rep in pairs:
                s, k = re.subn(pat, rep, s, flags=re.M)
                if k == 0 or (k != 1 and not allm):
                    bad = (pat, k)
                    break
            if bad:
                check("edit %d (%s): %r matches once" % (n, cid, bad[0]), lambda: False, bad[1])
                continue
            open(p, "w", encoding="utf-8").write(s)
            old = pairs[0][0]
            new = pairs[0][1]
        after = judge_all(d)
        v = [r["verdict"] for r in after[cid]]
        moved = [c for c in after if c != cid and [r["verdict"] for r in after[c]] != [r["verdict"] for r in got[c]]]
        check("edit %d: %s reads %s after %r -> %r" % (n, cid, want, old[:40], new[:30]),
              lambda: v == [want] and not moved, (v, after[cid][0]["detail"], moved))
        gi_paths.remove_tree(d)

    # 2-pro. B12 on the WiCAN Pro (2026-12-29; restart_guard G5, user, Q178): the same seven cycles, with
    #     each crash on each core by the files' names, and the core that the image does not have.
    b12_pro_checks(real, scratch, index)

    # 2a. B3's void arm counted once (2026-11-19): one arm void in both desk files, as the desk tools
    #     write a window the witness left short, is one void arm, not two (the figure counted it twice).
    d = os.path.join(scratch, "b3_void_once")
    shutil.copytree(real, d)
    reason = "the witness holds 248 of 82555 replayed frames in order: the window cannot be judged"
    for name, pat, rep in (
            ("B3_golive_stale_check.txt", r"(T213601_arm3\.json +respond +dev0x051 1498 +stale 0 +)as specified",
             r"\g<1>VOID: arm void: " + reason),
            ("B3_mode_entry_analysis.txt", r'^\{"run": "(B3_e4_golive_respond_e3d9437_20261016T213601_arm3\.json)".*$',
             r'{"run": "\g<1>", "void": ["%s"]}' % reason)):
        p = os.path.join(d, "bench", name)
        s, k = re.subn(pat, rep, open(p, encoding="utf-8").read(), flags=re.M)
        check("B3 void once: %s edited once" % name, lambda: k == 1, k)
        open(p, "w", encoding="utf-8").write(s)
    r3 = judge_all(d)["B3"][0]
    check("B3 void once: VOID, one void arm, named once",
          lambda: r3["verdict"] == "VOID" and r3["figures"].get("void_arms", {}).get("value") == 1
          and r3["detail"].count("T213601_arm3") == 1, (r3["verdict"], r3["figures"].get("void_arms"), r3["detail"]))
    gi_paths.remove_tree(d)

    # 2a'. B21 PASSes only when both bodies' client verdicts PASS (topic (E), 2026-11-19): the baseline's
    #     two VOID re-judgements turned PASS, with the guards' copy passing, read PASS.
    d = os.path.join(scratch, "b21_both_pass")
    shutil.copytree(real, d)
    for kind in ("multipart", "image"):
        p = os.path.join(d, "bench", "B21_client_%s_e3d9437.txt" % kind)
        s, k = re.subn(r"^verdict VOID: 20 reps, 0 PASS, 0 FAIL, 0 ERROR, 20 VOID, ",
                       "verdict PASS: 20 reps, 20 PASS, 0 FAIL, 0 ERROR, 0 VOID, ", open(p, encoding="utf-8").read(), flags=re.M)
        check("B21 both PASS: %s edited once" % kind, lambda: k == 1, k)
        open(p, "w", encoding="utf-8").write(s)
    r21 = judge_all(d)["B21"][0]
    check("B21 both PASS: PASS, 40 whole 403s", lambda: r21["verdict"] == "PASS"
          and r21["figures"]["multipart_whole_403"]["value"] + r21["figures"]["image_whole_403"]["value"] == 40,
          (r21["verdict"], r21["detail"]))
    check("B21 both PASS: no spec 3 finding figure or text", lambda: "spec3_findings" not in r21["figures"]
          and "spec 3" not in r21["detail"], (r21["figures"], r21["detail"]))
    gi_paths.remove_tree(d)

    # 2a'''. B21's spec 3 findings lifted into its summary line (the gen-inhibit reviewer, answer to
    #     48b1100e): the client files' verdict lines with "; F spec 3 finding(s)" after them (as
    #     ota_guard_client_judge prints them when F > 0) give the summary their sum, first in the
    #     line with each file named; "; 0 spec 3 finding(s)" gives none.
    for case, counts, want in (("b21_spec3_both", {"multipart": 2, "image": 1}, 3),
                               ("b21_spec3_one", {"multipart": 0, "image": 4}, 4),
                               ("b21_spec3_zero", {"multipart": 0, "image": 0}, 0)):
        d = os.path.join(scratch, case)
        shutil.copytree(real, d)
        for kind, k3 in counts.items():
            p = os.path.join(d, "bench", "B21_client_%s_e3d9437.txt" % kind)
            s, k = re.subn(r"^(verdict VOID: 20 reps, .*)$", r"\1; %d spec 3 finding(s)" % k3,
                           open(p, encoding="utf-8").read(), flags=re.M)
            check("%s: %s edited once" % (case, kind), lambda: k == 1, k)
            open(p, "w", encoding="utf-8").write(s)
        r21 = judge_all(d)["B21"][0]
        if want:
            named = ["%s %d (B21_client_%s_e3d9437.txt)" % (b, n, b) for b, n in counts.items() if n]
            check("%s: VOID, %d spec 3 finding(s) first in the line, each file with one named" % (case, want),
                  lambda: r21["verdict"] == "VOID" and r21["figures"].get("spec3_findings", {}).get("value") == want
                  and r21["detail"].startswith("%d spec 3 finding(s): %s;" % (want, ", ".join(named))),
                  (r21["verdict"], r21["figures"].get("spec3_findings"), r21["detail"][:200]))
        else:
            check("%s: VOID, no spec 3 finding figure or text" % case,
                  lambda: r21["verdict"] == "VOID" and "spec3_findings" not in r21["figures"]
                  and "spec 3" not in r21["detail"], (r21["verdict"], r21["figures"], r21["detail"][:200]))
        gi_paths.remove_tree(d)

    # 2a''. B11raw with every POST passing in the window and one arm void in the quiesce analysis:
    #     VOID, never PASS (the edits above change one file each, and the baseline's POSTs are already
    #     VOID, so they cannot show it; the suite_judges mutant m37 survived them, topic (E) follow-up).
    d = os.path.join(scratch, "b11raw_pass_void_arm")
    shutil.copytree(real, d)
    for name, pat, rep in (
            ("B11raw_window_judge.txt", B11RAW_ALL_PASS[0], B11RAW_ALL_PASS[1]),
            ("B11raw_quiesce_analysis.txt", r'^\{"run": "(B11raw_e4_quiesce_inhibit_e3d9437_20261017T010417_arm1\.json)".*$',
             r'{"run": "\g<1>", "initial_mode": "inhibit", "void": ["witness clock (test): not judged on host time"]}')):
        p = os.path.join(d, "bench", name)
        s, k = re.subn(pat, rep, open(p, encoding="utf-8").read(), flags=re.M)
        check("B11raw PASS beside a void arm: %s edited" % name, lambda: k == (12 if name.startswith("B11raw_w") else 1), k)
        open(p, "w", encoding="utf-8").write(s)
    r11 = judge_all(d)["B11raw"][0]
    check("B11raw PASS beside a void arm: VOID, never PASS", lambda: r11["verdict"] == "VOID",
          (r11["verdict"], r11["detail"]))
    gi_paths.remove_tree(d)

    # 2b. B18's schema 8 form (port step 0c), which no baseline file has: the check's verdict
    #     block as diag_build_page_check.py prints it, then one change per case.
    b8 = os.path.join(scratch, "b18_schema8")
    for label, edit, want in B18_SCHEMA8:
        gi_paths.remove_tree(b8)
        os.makedirs(b8)
        t = B18_SCHEMA8_TEXT
        if edit:
            assert t.count(edit[0]) == 1, edit[0]
            t = t.replace(*edit)
        open(os.path.join(b8, "B18_diag_build_page_check.txt"), "w", encoding="utf-8").write(t)
        res = J.judge_one("B18", b8)
        check("B18 schema 8, %s: %s" % (label, want), lambda: [r["verdict"] for r in res] == [want]
              and (want != "PASS" or figures(res) == {"diag_build_id": "a5df3fde"}), res)
    gi_paths.remove_tree(b8)

    # 2c. B17b on rxq (reviewer, 2026-10-25): reproducible builds made _man2 = _man, so the second
    #     image is rxq and the file is ..._rxq.txt. The baseline's own text under that name.
    b17 = os.path.join(scratch, "b17b_rxq")
    t17 = open(os.path.join(base, "bench", "B17_spec11_page_e3d9437_man2.txt"), encoding="utf-8").read()
    for label, files, want in (
            ("the baseline's text as _rxq", {"B17_spec11_page_e3d9437_rxq.txt": t17}, "PASS"),
            ("_rxq NOT AS SPECIFIED", {"B17_spec11_page_e3d9437_rxq.txt": t17.replace("AS SPECIFIED", "NOT AS SPECIFIED", 1)},
             "FAIL"),
            ("both _man2 and _rxq", {"B17_spec11_page_e3d9437_rxq.txt": t17, "B17_spec11_page_e3d9437_man2.txt": t17},
             "ERROR"),
            ("another suffix", {"B17_spec11_page_e3d9437_rt.txt": t17}, "ERROR")):
        gi_paths.remove_tree(b17)
        os.makedirs(b17)
        for n, body in files.items():
            open(os.path.join(b17, n), "w", encoding="utf-8").write(body)
        res = J.judge_one("B17b", b17)
        check("B17b, %s: %s" % (label, want), lambda: [r["verdict"] for r in res] == [want], res)
    gi_paths.remove_tree(b17)

    # 2d. B9 on synthetic records (reviewer, 2026-10-25): a live arm and a latch after the first
    #     burst, or INCONCLUSIVE; then trip 6 and every burst drawing error frames, or FAIL.
    b9 = os.path.join(scratch, "b9_synthetic")
    for label, rec, txt, want, phrase in B9_CASES:
        gi_paths.remove_tree(b9)
        os.makedirs(b9)
        open(os.path.join(b9, "B9_wrong_bitrate_calibrate.txt"), "w", encoding="utf-8").write(txt)
        if rec is not None:
            json.dump(rec, open(os.path.join(b9, "wrong_bitrate_calibrate_20261025T200000.json"), "w", encoding="utf-8"))
        res = J.judge_one("B9", b9)
        check("B9, %s: %s, %r" % (label, want, phrase), lambda: [r["verdict"] for r in res] == [want]
              and phrase in res[0]["detail"] and (want != "PASS" or figures(res).get("trip6_latched") == 1), res)
    gi_paths.remove_tree(b9)

    # 2e. B19 on files with port step 1c's switch names, which no baseline file has.
    b19 = os.path.join(scratch, "b19_new_names")
    for label, files, cid, want in B19_NEW:
        gi_paths.remove_tree(b19)
        os.makedirs(b19)
        for n, body in files.items():
            open(os.path.join(b19, n), "w", encoding="utf-8").write(body)
        res = J.judge_one(cid, b19)
        # a pass names its figures by the new names, never the old
        check("%s, %s: %s" % (cid, label, want), lambda: [r["verdict"] for r in res] == [want]
              and (want != "PASS" or (set(J.RENAMED) <= set(figures(res))
                                      and not set(J.RENAMED.values()) & set(figures(res)))), res)
    gi_paths.remove_tree(b19)

    # 2f. The short commit in a file name at git's longer abbreviation (port step 1d,
    #     2026-11-05: git abbreviates this repo's commits to 8 characters now, and the 1d
    #     runs name their files 7f2d5032). The baseline's own file under an 8-character
    #     name gets the baseline's verdict; under a 6-character one there is no file.
    c7 = os.path.join(scratch, "c7_length")
    for cid, sub, name in C7_FILES:
        base_v = [r["verdict"] for r in got[cid]]
        check("%s: the baseline's own %s passes, so the cases below can tell" % (cid, name),
              lambda: base_v == ["PASS"], base_v)
        for label, short, want in (("git's 8-character abbreviation", "e3d94370", "PASS"),
                                   ("6 characters, too short for a commit", "e3d943", "ERROR")):
            gi_paths.remove_tree(c7)
            shutil.copytree(os.path.join(real, sub), c7)
            os.rename(os.path.join(c7, name), os.path.join(c7, name.replace("e3d9437", short)))
            res = J.judge_one(cid, c7)
            check("%s, its file named with %s: %s" % (cid, label, want),
                  lambda: [r["verdict"] for r in res] == [want], [(r["verdict"], r["detail"]) for r in res])
    gi_paths.remove_tree(c7)

    # 2g. The host mode line (host_target.sh, 2026-11-12; gen-inhibit reviewer: the run
    #     record shows local or remote without opening host_run.log). H and B15host keep
    #     it as the figure host_mode and at the end of their detail, read from the first
    #     line only; the verdict and the other figures stay the baseline's.
    hm = os.path.join(scratch, "host_mode")
    for cid, sub, name in HOST_MODE_FILES:
        base_t = open(os.path.join(real, sub, name), encoding="utf-8", newline="").read()
        base_f = figures(got[cid])
        for label, edit, want_mode, want_end in HOST_MODE_CASES:
            gi_paths.remove_tree(hm)
            shutil.copytree(os.path.join(real, sub), hm)
            open(os.path.join(hm, name), "w", encoding="utf-8", newline="").write(edit(base_t))
            res = J.judge_one(cid, hm)
            f = figures(res)
            check("%s, host mode %s: host_mode %s, the detail ends with it, the verdict and other figures kept"
                  % (cid, label, want_mode),
                  lambda: [r["verdict"] for r in res] == [r["verdict"] for r in got[cid]]
                  and f.get("host_mode", "absent") == want_mode and res[0]["detail"].endswith("; " + want_end)
                  and {k: v for k, v in f.items() if k != "host_mode"} == {k: v for k, v in base_f.items()
                                                                          if k != "host_mode"},
                  [(r["verdict"], r["detail"][-120:], r["figures"].get("host_mode")) for r in res])
    gi_paths.remove_tree(hm)

    # 3. No files, a judge that raises, a judge that returns nothing.
    empty = os.path.join(scratch, "empty")
    os.makedirs(empty)
    res = {cid: J.judge_one(cid, empty) for cid in J.JUDGES}
    check("with no files every judge says ERROR", lambda: all([r["verdict"] for r in v] == ["ERROR"] for v in res.values()),
          [c for c, v in res.items() if [r["verdict"] for r in v] != ["ERROR"]])
    saved = dict(J.JUDGES)
    try:
        J.JUDGES["B1"] = ("B", lambda F: 1 / 0)
        check("a judge that raises says ERROR", lambda: J.judge_one("B1", os.path.join(real, "bench"))[0]["verdict"] == "ERROR")
        J.JUDGES["B1"] = ("B", lambda F: [])
        check("a judge that returns nothing says ERROR", lambda: J.judge_one("B1", os.path.join(real, "bench"))[0]["verdict"] == "ERROR")
    finally:
        J.JUDGES.clear()
        J.JUDGES.update(saved)
    check("result() refuses a verdict outside the list", lambda: _refuses())

    gi_paths.remove_tree(scratch)
    print("\n%s: %d failed" % ("FAIL" if FAILS else "PASS", len(FAILS)))
    return 1 if FAILS else 0


def _refuses():
    try:
        J.result("X", "MOSTLY")
    except AssertionError:
        return True
    return False


if __name__ == "__main__":
    sys.exit(main())
