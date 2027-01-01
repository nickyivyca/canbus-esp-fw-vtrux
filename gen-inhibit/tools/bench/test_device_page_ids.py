#!/usr/bin/env python3
"""The bench tools that tell the board's own frames from the others by a list of IDs: each list has every diag frame
that the board can send, by the two DBCs in git (the inhibit's, and the engine monitor's, M8.3). No bench.
Gen-inhibit tester, 2026-12-31.

    python3.13 -B test_device_page_ids.py

Only the lists that decide a verdict, and that a run on an image with the engine monitor uses. Not here, on purpose:
interlock_judge's cadence and the auto-arm tools judge the inhibit's own five pages. Each list is also tried with one
ID taken out: the check must then fail.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gi_diag                          # noqa: E402

LISTS = (("abort_arb_bench", "PAGES"), ("bus_settings_bench", "DIAG_IDS"), ("nonode_bench", "DEVICE_IDS"), ("nonode_bench", "DIAG_IDS"),
         ("quiesce_analysis", "WICAN_IDS"), ("slcan_refusal_probe", "WICAN_IDS"), ("x2_jam_cases", "KEEP_IDS"), ("e4_rig_calibration", "FOREIGN_IDS"))
PROBE = 0x7F0           # RESPOND's probe: in the inhibit's DBC, and no diag page
OTHERS = {0x7F4, 0x7F5, 0x7F6, 0x7F7}   # the charge interposer's


def dbc_ids():
    """The diag frames of the two DBCs at HEAD."""
    out = set()
    for path in (gi_diag.DBC_PATH, gi_diag.ENGMON_DBC_PATH):
        text = gi_diag.git(gi_diag.repo_root(), "show", "HEAD:" + path).decode("utf-8")
        out |= {m.frame_id for m in gi_diag.core().load(text=text).messages}
    return out - {PROBE}


def missing(ids, have):
    return sorted("0x%03X" % i for i in ids - set(have))


def main():
    fails = 0
    ids = dbc_ids()

    def check(name, ok, detail=""):
        nonlocal fails
        fails += not ok
        print("%-4s %s%s" % ("ok" if ok else "FAIL", name, "" if ok else ": %s" % (detail,)))
    check("the DBCs give the seven pages", ids == {0x7F1, 0x7F2, 0x7F3, 0x7F8, 0x7F9, 0x7FA, 0x7FB}, sorted(map(hex, ids)))
    for module, name in LISTS:
        have = set(getattr(__import__(module), name))
        check("%s.%s has every page" % (module, name), not missing(ids, have), missing(ids, have))
        check("%s.%s: each page taken out is missed" % (module, name), all(missing(ids, have - {i}) for i in ids))
        if module != "e4_rig_calibration":
            check("%s.%s has none of the interposer's" % (module, name), not have & OTHERS, sorted(map(hex, have & OTHERS)))
    print("%d FAIL" % fails if fails else "all checks pass")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
