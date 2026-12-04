"""Harness test for respond_booking_check.judge (spec 11 (l)).

    py -3.14 gen-inhibit/tools/bench/test_respond_booking_check.py [--mutants]   (from the repo root)

Since 2026-12-04 it also tests the void-arm rule (spec 12.1; the gen-inhibit reviewer's
answer to report 2cde01a4): every row of a void arm reads VOID, a computed PASS included,
and a reason on no 12.1 entry ERROR, through main() on records written to scratch/.
--mutants applies each edit in MUTANTS to a copy of respond_booking_check.py in scratch/
and runs this test on it: each must fail a check (test_respond_booking_check_mutants.py
runs it so).
"""
import contextlib
import io
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.environ.get("BOOKING_CHECK_DIR") or HERE)   # a mutant's copy first, if any
import respond_booking_check as R                                  # noqa: E402

def raises(fn, cls):
    try:
        fn()
    except cls:
        return True
    except Exception:       # noqa: BLE001
        return False
    return False


# A 0x7F1 on HEAD's schema before each fixture's probes, as on the wire (gi_diag, 2026-10-24).
S7 = (-1.0, 0x7F1, bytes([R.gi_diag.schemas_for().head_version, 1, 2, 0x06, 0, 0, 0, 0]))


def sc(on, unv, mx, sent=2993):
    return {"ontime": on, "ontime_unverified": unv, "unverified_max_backlog": mx,
            "cls": {"probe": {"sent": sent}}}


SHORT = "729 of 2999 commands (24.31 %) never reached the wire despite refused=0"   # run 2a9f's x2held arm
MOON = "the moon was in the wrong phase"
OLD = R.AV.OLD_ATTRIBUTION + " 2990 probes on the wire, the device says 2994"

# Three commands and three probes; the first probe answers 0x0F after 0x00 is on the wire (late).
WIRE = ["(0.000000) can0 051#08000000000F", "(0.010000) can0 051#080000000000",
        "(0.011000) can0 7F0#0000000000000F5A", "(0.012000) can0 7F0#000000000000005A",
        "(0.020000) can0 051#080000000001", "(0.021000) can0 7F0#000000000000015A"]


def record(void_reasons):
    """An e4 RESPOND record of one arm: 3 probes sent, all booked on time (row PASS), one late on
    the wire (balance FAIL: unbooked 0 < 1 late)."""
    return {"mode": 2, "arms": {"idle": {"device": {"mode": 2, "sched": sc(3, 0, 0, sent=3)},
                                         "witness_raw": "wire.log", "void_reasons": void_reasons}}}


def run_main(paths):
    """(exit code, output) of respond_booking_check.main() over paths."""
    argv, out = sys.argv, io.StringIO()
    sys.argv = ["respond_booking_check.py"] + paths
    try:
        with contextlib.redirect_stdout(out):
            rc = R.main()
    finally:
        sys.argv = argv
    return rc, out.getvalue()


def main_checks():
    """main() on records in this run's scratch/ folder: an arm read fairly, a void one, one whose
    reason is on no 12.1 entry."""
    import gi_paths
    d = gi_paths.scratch("test-respond-booking-check")
    try:
        with open(os.path.join(d, "wire.log"), "w", encoding="ascii") as f:
            f.write("\n".join(WIRE) + "\n")
        paths = {}
        for name, reasons in (("fair", []), ("void", [SHORT]), ("moon", [MOON])):
            paths[name] = os.path.join(d, "%s.json" % name)
            with open(paths[name], "w", encoding="ascii") as f:
                json.dump(record(reasons), f)
        paths["nolog"] = os.path.join(d, "nolog.json")             # a void arm with no witness log: one row
        with open(paths["nolog"], "w", encoding="ascii") as f:
            r = record(["the witness process: died (exit code 1)"])
            del r["arms"]["idle"]["witness_raw"]
            json.dump(r, f)
        res = {k: run_main([p]) for k, p in paths.items()}
    finally:
        gi_paths.remove_tree(d)
    lines = {k: o.splitlines() for k, (_rc, o) in res.items()}
    tag = lambda k: [ln[:14] for ln in lines[k]]                   # noqa: E731
    return [
        ("main, an arm read fairly: row PASS, balance FAIL (1 late probe, 0 unbooked), exit 1",
         tag("fair") == ["[PASS        ]", "[FAIL        ]"] and res["fair"][0] == 1),
        ("main, a void arm: both rows VOID, the computed PASS and FAIL kept, the reason named",
         tag("void") == ["[VOID        ]", "[VOID        ]"]
         and "computed: PASS ontime 3" in lines["void"][0] and "computed: FAIL unbooked 0" in lines["void"][1]
         and all(SHORT in ln for ln in lines["void"])),
        ("main, a void arm is not a pass: exit 1", res["void"][0] == 1),
        ("main, a void arm with no witness log: its one row VOID, exit 1",
         tag("nolog") == ["[VOID        ]"] and res["nolog"][0] == 1),
        ("main, a reason on no 12.1 entry: both rows ERROR, exit 1",
         tag("moon") == ["[ERROR       ]", "[ERROR       ]"] and res["moon"][0] == 1),
    ]


def main():
    J = lambda m, s: R.judge(m, s)[0]                              # noqa: E731
    checks = [
        ("RESPOND: probes booked, some unverified with a backlog -> PASS", J("respond", sc(2900, 80, 3)) == "PASS"),
        ("RESPOND: all verified, no backlog -> PASS", J("respond", sc(2993, 0, 0)) == "PASS"),
        ("RESPOND: nothing booked with probes sent (the cc34c80 shape) -> FAIL", J("respond", sc(0, 0, 0)) == "FAIL"),
        ("RESPOND: only unverified booked still counts as booked -> PASS", J("respond", sc(0, 5, 2)) == "PASS"),
        ("RESPOND: booked more than sent -> FAIL", J("respond", sc(2993, 1, 1)) == "FAIL"),
        ("RESPOND: booked exactly sent -> PASS", J("respond", sc(2990, 3, 1)) == "PASS"),
        ("RESPOND: unverified without a max backlog -> FAIL", J("respond", sc(2900, 5, 0)) == "FAIL"),
        ("RESPOND: a max backlog with no unverified -> FAIL", J("respond", sc(2900, 0, 2)) == "FAIL"),
        ("RESPOND: no probes sent, nothing booked -> PASS", J("respond", sc(0, 0, 0, sent=0)) == "PASS"),
        ("RESPOND: unbooked is reported", "unbooked 13" in R.judge("respond", sc(2900, 80, 3))[1]),
        ("OBSERVE: all 0 -> PASS", J("observe", sc(0, 0, 0)) == "PASS"),
        ("OBSERVE: ontime 1 -> FAIL", J("observe", sc(1, 0, 0)) == "FAIL"),
        ("PASSIVE: unverified 1 -> FAIL", J("passive", sc(0, 1, 0)) == "FAIL"),
        ("PASSIVE: max backlog 1 -> FAIL", J("passive", sc(0, 0, 1)) == "FAIL"),
        ("INHIBIT is not judged here", J("inhibit", sc(2900, 80, 3)) == "NOT JUDGED"),
        ("no sched -> UNRESOLVED, never PASS", J("respond", None) == "UNRESOLVED"
         and J("observe", {"skipped": 0}) == "UNRESOLVED"),
        ("the arm's mode is the page's: a re-arm run named 'observe' with an INHIBIT page is inhibit",
         R.arm_mode("observe", {"mode": 3}) == "inhibit" and R.arm_mode("respond", {"mode": 2}) == "respond"),
        ("no mode on the page -> the run's mode", R.arm_mode("passive", {}) == "passive"),
        ("balance: unbooked 13 against 13 late probes on the wire -> balanced",
         R.balance(sc(2900, 80, 3), 13) == {"balanced": True, "holds": True, "unbooked": 13,
                                            "late_on_wire": 13, "booked_late_on_time": 0}),
        ("balance: against 12 -> not balanced, but holds, 1 booked late on time",
         (lambda r: r["balanced"] is False and r["holds"] is True and r["booked_late_on_time"] == 1)(
             R.balance(sc(2900, 80, 3), 12))),
        ("balance: against 14 -> does not hold",
         (lambda r: r["holds"] is False and r["booked_late_on_time"] == 0)(R.balance(sc(2900, 80, 3), 14))),
        ("balance: unverified probes count as booked (unbooked = sent - ontime - unverified)",
         R.balance(sc(2900, 93, 3), 0)["balanced"] is True),
        ("balance: a withdrawn probe -> None, with the numbers kept",
         (lambda r: r["balanced"] is None and r["unbooked"] == 13)(
             R.balance(dict(sc(2900, 80, 3), cls={"probe": {"sent": 2993, "withdrawn": 1}}), 13))),
        ("balance: no witness count -> None", R.balance(sc(2900, 80, 3), None)["balanced"] is None),
        ("late_probes: each probe right after its own command -> 0 late of 3",
         R.late_probes([S7, (0.0, 0x051, bytes([8, 0, 0, 0, 0, 0x0F])), (0.001, 0x7F0, bytes([0] * 6 + [0x0F, 0x5A])),
                        (0.010, 0x051, bytes([8, 0, 0, 0, 0, 0x00])), (0.011, 0x7F0, bytes([0] * 6 + [0x00, 0x5A])),
                        (0.020, 0x051, bytes([8, 0, 0, 0, 0, 0x01])), (0.021, 0x7F0, bytes([0] * 6 + [0x01, 0x5A]))])
         == (0, 3, 0)),
        ("late_probes: a probe after the next command (answers 0x0F with 0x00 already on the wire) is late",
         R.late_probes([S7, (0.0, 0x051, bytes([8, 0, 0, 0, 0, 0x0F])), (0.010, 0x051, bytes([8, 0, 0, 0, 0, 0x00])),
                        (0.011, 0x7F0, bytes([0] * 6 + [0x0F, 0x5A])), (0.012, 0x7F0, bytes([0] * 6 + [0x00, 0x5A]))])
         == (1, 2, 0)),
        ("late_probes: input out of time order is sorted first",
         R.late_probes([S7, (0.001, 0x7F0, bytes([0] * 6 + [0x0F, 0x5A])), (0.0, 0x051, bytes([8, 0, 0, 0, 0, 0x0F]))])
         == (0, 1, 0)),
        ("late_probes: a probe before any 0x051 is not judged; a short frame is skipped",
         R.late_probes([S7, (0.0, 0x7F0, bytes([0] * 6 + [0x0F, 0x5A])), (0.001, 0x051, bytes([8, 0, 0])),
                        (0.002, 0x7F0, bytes([0] * 6 + [0x01, 0x5A]))]) == (0, 0, 0)),
        ("late_probes: other ids are ignored",
         R.late_probes([S7, (0.0, 0x051, bytes([8, 0, 0, 0, 0, 0x03])), (0.001, 0x7F1, S7[2]),
                        (0.002, 0x7F0, bytes([0] * 6 + [0x03, 0x5A]))]) == (0, 1, 0)),
        ("late_probes: the 0x051 counter is B5's low nibble",
         R.late_probes([S7, (0.0, 0x051, bytes([8, 0, 0, 0, 0, 0x13])), (0.001, 0x7F0, bytes([0] * 6 + [0x03, 0x5A]))])
         == (0, 1, 0)),
        ("late_probes: B6 outside 0-15 is malformed, never judged (the published probe_vcm_ctr is 0-15)",
         R.late_probes([S7, (0.0, 0x051, bytes([8, 0, 0, 0, 0, 0x03])), (0.001, 0x7F0, bytes([0] * 6 + [0x23, 0x5A]))])
         == (0, 0, 1)),
        ("late_probes: a marker other than 0x5A is malformed, never judged",
         R.late_probes([S7, (0.0, 0x051, bytes([8, 0, 0, 0, 0, 0x03])), (0.001, 0x7F0, bytes([0] * 6 + [0x03, 0x5B]))])
         == (0, 0, 1)),
        ("late_probes: a 7-byte probe is malformed",
         R.late_probes([S7, (0.0, 0x051, bytes([8, 0, 0, 0, 0, 0x03])), (0.001, 0x7F0, bytes([0] * 6 + [0x03]))])
         == (0, 0, 1)),
        ("late_probes: B6 is read from the DBC's probe_vcm_ctr (bit 48, 8 bits)",
         (lambda m: m.get_signal_by_name("probe_vcm_ctr").start == 48
          and m.get_signal_by_name("probe_vcm_ctr").length == 8)(
             R.gi_diag.schemas_for().head().db.get_message_by_frame_id(0x7F0))),
        ("late_probes: a probe before the first schema page is judged (0x7F0 is outside the schema; reading Q8)",
         R.late_probes([(0.0, 0x051, bytes([8, 0, 0, 0, 0, 0x03])), (0.001, 0x7F0, bytes([0] * 6 + [0x03, 0x5A]))])
         == (0, 1, 0)),
        ("late_probes: ... and a late one there is counted late",
         R.late_probes([(0.0, 0x051, bytes([8, 0, 0, 0, 0, 0x03])), (0.010, 0x051, bytes([8, 0, 0, 0, 0, 0x04])),
                        (0.011, 0x7F0, bytes([0] * 6 + [0x03, 0x5A]))]) == (1, 1, 0)),
        ("late_probes: an unknown schema byte raises",
         raises(
             lambda: R.late_probes([(0.0, 0x7F1, bytes([0xEE] + [0] * 7))]), R.gi_diag.UnknownSchema)),
        ("judge_balance: balanced -> PASS", R.judge_balance(R.balance(sc(2900, 80, 3), 13))[0] == "PASS"),
        # spec 11 since 2026-11-23 (ab74c3da): the probe shares trip 7's decision, which can
        # book an on-time frame late but never a late one on time
        ("judge_balance: 13 unbooked against 12 late -> PASS (one booked late, on time on the wire)",
         R.judge_balance(R.balance(sc(2900, 80, 3), 12)) ==
         ("PASS", "unbooked 13, late on the wire 12, booked late but on time on the wire 1")),
        ("judge_balance: 13 unbooked against 14 late -> FAIL (a late probe booked on time)",
         R.judge_balance(R.balance(sc(2900, 80, 3), 14))[0] == "FAIL"),
        ("judge_balance: 0 unbooked against 1 late -> FAIL",
         R.judge_balance(R.balance(sc(2913, 80, 3), 1))[0] == "FAIL"),
        ("judge_balance: a withdrawn probe -> UNRESOLVED, never PASS",
         R.judge_balance(R.balance(dict(sc(2900, 80, 3), cls={"probe": {"sent": 2993, "withdrawn": 1}}), 13))[0]
         == "UNRESOLVED"),
        ("judge_balance: no witness count -> UNRESOLVED", R.judge_balance(R.balance(sc(2900, 80, 3), None))[0]
         == "UNRESOLVED"),
        ("RESPOND without cls.probe.sent -> UNRESOLVED", J("respond", {"ontime": 1, "ontime_unverified": 0,
                                                                      "unverified_max_backlog": 0}) == "UNRESOLVED"),
        # spec 12.1's void-arm rule (2026-12-04, the gen-inhibit reviewer's answer to 2cde01a4)
        ("arm_void: a reason on the 12.1 list is listed",
         R.arm_void({}, {"void_reasons": [SHORT]}) == ([SHORT], [])),
        ("arm_void: a reason on no entry is unlisted", R.arm_void({}, {"void_reasons": [MOON]}) == ([], [MOON])),
        ("arm_void: no void_reasons -> nothing", R.arm_void({}, {}) == ([], [])),
        ("arm_void: the old whole-arm attribution counts in an arm with no POST (B2's reading)",
         R.arm_void({}, {"void_reasons": [OLD]}) == ([OLD], [])),
        ("arm_void: ... and not in an arm with a POST",
         R.arm_void({}, {"void_reasons": [OLD], "post_index": 40}) == ([], [])),
        ("overrule: a PASS in a void arm reads VOID, the PASS kept after 'computed:'",
         R.overrule("PASS", "all 0", [SHORT], []) == ("VOID", "arm void (%s); computed: PASS all 0" % SHORT)),
        ("overrule: a FAIL in a void arm reads VOID", R.overrule("FAIL", "x", [SHORT], [])[0] == "VOID"),
        ("overrule: a reason on no entry reads ERROR, a void reason beside it too",
         R.overrule("PASS", "x", [SHORT], [MOON])[0] == "ERROR" and MOON in R.overrule("PASS", "x", [], [MOON])[1]),
        ("overrule: an arm not void keeps its row", R.overrule("FAIL", "x", [], []) == ("FAIL", "x")),
    ]
    checks += main_checks()
    fails = []
    for label, ok in checks:
        print("  %-4s %s" % ("ok" if ok else "FAIL", label))
        if not ok:
            fails.append(label)
    print("PASS" if not fails else "FAIL: %d" % len(fails))
    return 1 if fails else 0


MUTANTS = [
    ("a void arm's rows judged as a normal arm's", "    if listed:\n        return \"VOID\"",
     "    if False:\n        return \"VOID\""),
    ("a void arm's PASS kept", "    if listed:\n        return \"VOID\"", "    if listed and v != \"PASS\":\n        return \"VOID\""),
    ("a reason on no 12.1 entry ignored", "    if unlisted:\n        return \"ERROR\"", "    if False:\n        return \"ERROR\""),
    ("the balance row not overruled", "                    bv, bdet = overrule(bv, bdet, listed, unlisted)\n", ""),
    ("the old whole-arm attribution never counts", "    if AV.arm_post(d, arm)[1] is None:\n", "    if False:\n"),
    ("the old whole-arm attribution counts with a POST too", "    if AV.arm_post(d, arm)[1] is None:\n", "    if True:\n"),
    ("the computed verdict dropped from a void row",
     '"arm void (%s); computed: %s %s" % ("; ".join(listed), v, det)', '"arm void (%s)" % "; ".join(listed)'),
    ("a VOID row is a pass for the exit code", '    rc |= v not in ("PASS", "NOT JUDGED")',
     '    rc |= v not in ("PASS", "NOT JUDGED", "VOID")'),
]


def mutants():
    import gi_paths
    src = open(os.path.join(HERE, "respond_booking_check.py"), encoding="utf-8", newline="").read()
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    env.pop("BOOKING_CHECK_DIR", None)
    if subprocess.run([sys.executable, "-B", os.path.abspath(__file__)], capture_output=True, env=env).returncode != 0:
        print("ERROR    control: the unmutated tool fails this test")
        return 1
    print("PASS     control: the unmutated tool passes this test")
    base = gi_paths.scratch("mutants-respond_booking_check")
    killed = errors = 0
    try:
        for n, (name, old, new) in enumerate(MUTANTS, 1):
            if src.count(old) != 1:
                print("ERROR    m%d %s: edit matched %d times" % (n, name, src.count(old)))
                errors += 1
                continue
            d = os.path.join(base, "m%d" % n)
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, "respond_booking_check.py"), "w", encoding="utf-8", newline="") as f:
                f.write(src.replace(old, new))
            r = subprocess.run([sys.executable, "-B", os.path.abspath(__file__)], capture_output=True, text=True,
                               env=dict(env, BOOKING_CHECK_DIR=d))
            failed = [ln for ln in r.stdout.splitlines() if ln.startswith("  FAIL ")]
            dead = bool(failed) and "Traceback" not in r.stderr
            killed += dead
            print("%s m%d %s%s" % ("KILLED  " if dead else "SURVIVED", n, name,
                                   "  (%s)" % failed[0].strip() if failed else ""))
    finally:
        gi_paths.remove_tree(base)
    print("\n%d of %d killed by a check, %d errors; the control passes" % (killed, len(MUTANTS), errors))
    return 0 if killed == len(MUTANTS) and not errors else 1


if __name__ == "__main__":
    sys.exit(mutants() if sys.argv[1:] == ["--mutants"] else main())
