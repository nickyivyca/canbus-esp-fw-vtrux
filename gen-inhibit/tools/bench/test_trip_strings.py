#!/usr/bin/env python3
"""Test of wican_trip_bench.check_reason_strings(): the firmware's reason texts are found in the file that defines the two lookups, wherever
that is. Gen-inhibit tester, 2026-12-31: the split of SPEC 3.4 moved them, and the check read only the old file.

    python3.13 -B test_trip_strings.py      (no bench, no device)
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gi_paths  # noqa: E402
import wican_trip_bench as T  # noqa: E402

FAILS = []


def check(what, ok, detail=""):
    print("%-4s  %s%s" % ("ok" if ok else "FAIL", what, "" if ok else "  -- %s" % (str(detail)[:300],)))
    if not ok:
        FAILS.append(what)


def tree(files):
    d = os.path.join(gi_paths.scratch("trip-strings"), "fw")
    os.makedirs(os.path.join(d, "main"), exist_ok=True)
    for f in os.listdir(os.path.join(d, "main")):
        os.remove(os.path.join(d, "main", f))
    for name, text in files.items():
        with open(os.path.join(d, "main", name), "w", encoding="utf-8") as fh:
            fh.write(text)
    return d


def main():
    every = sorted(set(T.EXPECT_BLOCK.values()) | set(T.EXPECT_ABORT.values()))
    table = "const char *gi_abort_name(gi_abort_t a)\n{\n" + "".join('    /* */ "%s"\n' % x for x in every) + "}\n"
    call = "void page(void)\n{\n    put(gi_abort_name(x));\n}\n" + "".join('/* "%s" */\n' % x for x in every)
    real = os.path.normpath(os.path.join(HERE, "..", "..", "firmware"))
    ok, notes = T.check_reason_strings(real)
    check("this tree: every text is in the firmware's table", ok is True and len(notes) == len(T.EXPECT_BLOCK) + len(T.EXPECT_ABORT), [n for n in notes if "FAIL" in n])
    check("a table in any file of main/ is found", T.check_reason_strings(tree({"some_module.c": table}))[0] is True)
    ok, notes = T.check_reason_strings(tree({"some_module.c": table.replace(every[0], "another text")}))
    check("a text that changed fails, and the file is named", ok is False and any("NOT FOUND in some_module.c" in n for n in notes), notes[:3])
    check("a file that only calls the lookup is not the table: NOT VERIFIED", T.check_reason_strings(tree({"page.c": call}))[0] is None)
    check("no source: NOT VERIFIED, no pass", T.check_reason_strings(tree({}))[0] is None)
    gi_paths.remove_tree(os.path.dirname(tree({})))
    print("%d FAIL" % len(FAILS) if FAILS else "all checks pass")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
