#!/usr/bin/env python3
"""Harness test for build_output.py's row "the hold URI is in the image" (spec 6.7, the URI
in every build, prod included; the 12.4 row "hold": "the URI is in the prod build"; user,
2026-12-16, Q99 to Q104). Gen-inhibit tester, 2026-12-16.

The row is judged from the image's bytes by hold_uri_row(), a pure function, so it is tested
on made-up images: the URI as a C string passes; no URI, the URI cut short, the URI only as
the start of a longer one, and the URI with no NUL at the image's end each fail; an image
that cannot be read is no reference, not a pass. Can-fail: --can-fail runs the same cases
against two broken copies of the judge (one that finds the bare text, one that always
passes) and needs each to fail at least one case.

    python3.13 -B gen-inhibit/test/build_checks/test_hold_uri_row.py [--can-fail]
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import build_output as BO  # noqa: E402

PAD = bytes(range(256)) * 4
CASES = (
    ("the URI as a C string", PAD + b"/gen_inhibit_hold\x00" + PAD, True),
    ("beside the other project URIs", PAD + b"/gen_inhibit\x00/gen_inhibit_set\x00/gen_inhibit_hold\x00" + PAD, True),
    ("no URI", PAD + b"/gen_inhibit\x00/gen_inhibit_set\x00" + PAD, False),
    ("the URI cut short", PAD + b"/gen_inhibit_hol\x00" + PAD, False),
    ("only the start of a longer URI", PAD + b"/gen_inhibit_holdx\x00" + PAD, False),
    ("no NUL at the image's end", PAD + b"/gen_inhibit_hold", False),
)


def run(judge):
    bad = []
    for name, img, want in CASES:
        n, ok, detail = judge(img)
        good = n == BO.HOLD_URI_ROW and ok is want
        print("  %s %s: %s (want %s) -- %s" % ("ok  " if good else "FAIL", name, ok, want, detail))
        if not good:
            bad.append(name)
    return bad


def unreadable():
    rows = []
    saved = BO.row
    BO.row = lambda n, ok, detail, **kw: rows.append((n, ok, kw.get("ref_missing", False)))
    try:
        BO.check_hold_uri(os.path.join(HERE, "no-such-image.bin"))
    finally:
        BO.row = saved
    good = rows == [(BO.HOLD_URI_ROW, None, True)]
    print("  %s an unreadable image is no reference: %s" % ("ok  " if good else "FAIL", rows))
    return [] if good else ["unreadable"]


def main(argv):
    if "--can-fail" in argv:
        broken = (
            ("bare text", lambda img: (BO.HOLD_URI_ROW, BO.HOLD_URI in img, "")),
            ("always passes", lambda img: (BO.HOLD_URI_ROW, True, "")),
        )
        missed = []
        for name, judge in broken:
            print("broken judge: %s" % name)
            if not run(judge):
                missed.append(name)
        print("can-fail: %d of %d broken judges caught" % (len(broken) - len(missed), len(broken)))
        return 1 if missed else 0
    bad = run(BO.hold_uri_row) + unreadable()
    print("%d checks, %d failed" % (len(CASES) + 1, len(bad)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
