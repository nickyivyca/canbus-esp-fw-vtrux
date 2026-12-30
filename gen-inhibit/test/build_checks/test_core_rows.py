#!/usr/bin/env python3
"""Harness test for the two rows of build_output.py that read the core's source text, since the
core is one file per layer (the intercept-layer split, cc27655b, 2026-12-28):

  "lateness has a detector"            gen_inhibit.c reports a skip, or the core raises
                                       GI_ABORT_TX_LATE itself (spec 7 trip 7)
  "abort reasons are all in the DBC"   the gi_abort_t enum against the DBC's VAL_ table

Each case runs on a copy of firmware/main's core files and gen_inhibit.c in scratch/, with one
change. For the first row: as shipped; no report of a skip; then, with no report, the core's
abort raised with GI_ABORT_TX_LATE in each of the core's sources in turn, over two lines, by
the name it had before the split, and in a comment only. For the second: as shipped; one
reason more than the DBC has; the enum gone. For both: a layer's file gone, which is NO REF,
never a pass. Exit 0 all as expected, 1 not. Gen-inhibit tester, 2026-12-28.

    python3.13 -B gen-inhibit/test/build_checks/test_core_rows.py
"""
import os
import re
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import build_output as BO  # noqa: E402
sys.path.append(os.path.join(BO.PROJECT, "tools", "bench"))
import gi_diag  # noqa: E402
import gi_paths  # noqa: E402

DH = BO._diag_host()
MAIN = os.path.join(BO.REPO, "main")
DBC = None      # main() writes HEAD's copy to scratch/, as build_output.py reads it: from git
LATE = "lateness has a detector"
PARITY = "abort reasons are all in the DBC"
FAILS = []


def check(name, ok, detail=""):
    print("  %-4s %s%s" % ("ok" if ok else "FAIL", name, "" if ok else "  -- %r" % (detail,)))
    if not ok:
        FAILS.append(name)


def rows_of(base, name, edits=(), drop=()):
    """{row name: (ok, detail, no reference)} on a copy with edits [(file, function)] made."""
    fw = os.path.join(base, name)
    os.makedirs(os.path.join(fw, "main"))
    for f in DH.CORE_C + DH.CORE_H + ("gen_inhibit.c",):
        if f not in drop:
            shutil.copy(os.path.join(MAIN, f), os.path.join(fw, "main"))
    for f, edit in edits:
        p = os.path.join(fw, "main", f)
        with open(p, encoding="utf-8", newline="") as fh:
            old = fh.read()
        new = edit(old)
        if new == old:
            raise SystemExit("%s: the change of %s changed nothing" % (name, f))
        with open(p, "w", encoding="utf-8", newline="") as fh:
            fh.write(new)
    saved = BO.REPO, list(BO.rows)
    BO.REPO = fw
    del BO.rows[:]
    try:
        BO.check_lateness_has_a_detector()
        BO.check_abort_reason_parity(DBC)
        return {r[0]: r[1:] for r in BO.rows}
    finally:
        BO.REPO, BO.rows[:] = saved


def silent(text):
    """gen_inhibit.c with every call of gi_on_inhibit_skip() renamed; its comments stay."""
    return re.sub(r"(?m)^(\s*)gi_on_inhibit_skip\(", r"\1gi_no_such_report(", text)


def plus(code):
    return lambda text: text + "\n" + code + "\n"


CALL = "void planted(void)\n{\n    gi_inh_abort(&inh, GI_ABORT_TX_LATE, now, ev);\n}"


def cases(base):
    r = rows_of(base, "shipped")
    check("as shipped: a skip is reported", r[LATE][0] is True and "gen_inhibit.c calls" in r[LATE][1], r[LATE])
    check("as shipped: every reason is in the DBC", r[PARITY][0] is True, r[PARITY])
    quiet = ("gen_inhibit.c", silent)
    r = rows_of(base, "quiet", [quiet])
    check("no report of a skip: the row fails", r[LATE][0] is False, r[LATE])
    for f in DH.CORE_C:
        r = rows_of(base, "raises_" + f, [quiet, (f, plus(CALL))])
        check("... but %s raises it: passes, saying so" % f, r[LATE][0] is True and "core still raises" in r[LATE][1],
              r[LATE])
    for name, code, want in (
            ("over two lines", CALL.replace("GI_ABORT", "\n                 GI_ABORT"), True),
            ("by the name before the split", CALL.replace("gi_inh_abort", "inhibit_abort"), True),
            ("in a comment only", "/*\n" + CALL + "\n*/", False),
            ("in a line comment only","// gi_inh_abort(&inh, GI_ABORT_TX_LATE, now, ev);", False),
            ("another reason raised, TX_LATE named after it",
             CALL.replace("TX_LATE, now, ev);", "TX_FAILED, now, ev);\n    x = GI_ABORT_TX_LATE;"), False)):
        r = rows_of(base, "form_" + re.sub(r"\W+", "_", name), [quiet, ("gi_inhibit.c", plus(code))])
        check("... raised %s: %s" % (name, "passes" if want else "fails"), r[LATE][0] is want, r[LATE])

    enum = next(f for f in DH.CORE_H if "} gi_abort_t;" in open(os.path.join(MAIN, f), encoding="utf-8").read())
    r = rows_of(base, "one_more", [(enum, lambda t: t.replace("} gi_abort_t;", "    GI_ABORT_NEW_ONE,\n} gi_abort_t;"))])
    check("a reason the DBC does not have: the row fails and names it",
          r[PARITY][0] is False and "GI_ABORT_NEW_ONE" in r[PARITY][1], r[PARITY])
    r = rows_of(base, "no_enum", [(enum, lambda t: t.replace("} gi_abort_t;", "} gi_other_t;"))])
    check("no gi_abort_t: no reference", r[PARITY][0] is None and r[PARITY][2] is True, r[PARITY])
    for f in ("gi_inhibit.c", "gi_types.h", "gen_inhibit_core.c"):
        r = rows_of(base, "without_" + f, drop=(f,))
        check("%s gone: no reference for either row, and it is named" % f,
              all(r[k][0] is None and r[k][2] is True and f in r[k][1] for k in (LATE, PARITY)), r)
    r = rows_of(base, "without_shim", drop=("gen_inhibit.c",))
    check("gen_inhibit.c gone: no reference for the lateness row", r[LATE][0] is None and r[LATE][2] is True, r[LATE])


def main():
    global DBC
    base = gi_paths.scratch("build-checks-core_rows", start=__file__)
    try:
        DBC = os.path.join(base, "head.dbc")
        with open(DBC, "wb") as fh:
            fh.write(gi_diag.git(BO.WORKTREE, "show", "HEAD:" + gi_diag.DBC_PATH))
        cases(base)
    finally:
        gi_paths.remove_tree(base)
    print("%s" % ("all ok" if not FAILS else "%d FAIL" % len(FAILS)))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
