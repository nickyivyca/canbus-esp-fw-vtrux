#!/usr/bin/env python3
"""Test of snapshot_time.py (no bench): its verdicts on pages made by hand, and a whole run against
page_state.read_page() stood in for. Gen-inhibit tester, 2026-12-30.

    python3.13 -B test_snapshot_time.py [--mutants]
--mutants: edits of a copy of snapshot_time.py; each must make a check fail, and the unedited copy passes.
"""
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gi_paths  # noqa: E402
sys.path.insert(0, os.environ.get("SNAPSHOT_DIR") or HERE)
import snapshot_time as S  # noqa: E402

FAILS = []


def check(name, ok, detail=""):
    print("  %s %s%s" % ("ok  " if ok else "FAIL", name, "" if ok else "  -- %r" % (detail,)))
    if not ok:
        FAILS.append(name)


def pages(*us, most=300, n=100, **kw):
    return [dict({"mode": 0, "snapshot_us": us[i % len(us)], "snapshot_us_max": most}, **kw) for i in range(n)]


def main():
    v = lambda p, b="wican_pro": S.judge(p, b)[0]     # noqa: E731
    check("the Pro at 200 us: PASS", v(pages(200)) == "PASS")
    check("the Pro at 201 us: FAIL", v(pages(201)) == "FAIL")
    check("the OBD at 100 us: PASS, at 101 us: FAIL", (v(pages(100), "wican_v3"), v(pages(101), "wican_v3")) == ("PASS", "FAIL"))
    check("150 us is over the OBD's limit and not over the Pro's", (v(pages(150), "wican_v3"), v(pages(150))) == ("FAIL", "PASS"))
    got = S.judge(pages(190, 260, 900, n=300), "wican_pro")
    check("the median is judged, not the shortest: 190, 260 and 900 us on the Pro FAIL, and all are recorded",
          got[0] == "FAIL" and (got[2]["shortest_us"], got[2]["median_us"], got[2]["longest_us"], got[2]["snapshot_us_max"]) == (190, 260, 900, 300), got)
    check("one long copy in three does not fail the board", v(pages(40, 45, 900, n=300)) == "PASS")
    mixed = pages(40, n=100) + pages(40, n=100, mode=3)
    check("two modes in one run: VOID", v(mixed) == "VOID", S.judge(mixed, "wican_pro"))
    check("99 copies: VOID", v(pages(40, n=99)) == "VOID")
    late = pages(40, n=99) + [{"mode": 0, "worker_answered": False, "snapshot_us": 40, "snapshot_us_max": 60}]
    check("a page that the worker did not answer is no copy", v(late) == "VOID", S.judge(late, "wican_pro"))
    check("a page with no snapshot_us is no copy", v(pages(40, n=99) + [{"mode": 0}]) == "VOID")
    check("every copy 0 us: VOID", v(pages(0)) == "VOID")
    d = gi_paths.scratch("test_snapshot_time")
    import page_state
    real, env = page_state.read_page, os.environ.get("GI_WICAN_BOARD")
    try:
        os.environ["GI_WICAN_BOARD"] = "wican_pro"
        n = [0]

        def read(_t):
            n[0] += 1
            if n[0] == 5:
                raise OSError("no route")
            return {"mode": 3, "elf_sha256": "ab" * 32, "snapshot_us": 120 + n[0] % 3, "snapshot_us_max": 170, "uptime_ms": n[0]}
        page_state.read_page = read
        f = os.path.join(d, "r.json")
        rc = S.main(["--out", f, "--pages", "101"])
        rec = json.load(open(f))
        check("a run: 100 copies, one failed read recorded, PASS, exit 0",
              rc == 0 and len(rec["pages"]) == 100 and len(rec["errors"]) == 1 and rec["verdict"] == "PASS" and rec["figures"]["shortest_us"] == 120, rec["why"])
        check("--judge a saved run: the same verdict", S.main(["--judge", f]) == 0)
        os.environ["GI_WICAN_BOARD"] = "wican_v3"
        check("--judge a record of the other board is refused", S.main(["--judge", f]) == 2)
        n[0] = 0
        check("the same copies on the OBD: exit 1", S.main(["--out", f + "2", "--pages", "101"]) == 1)
        del os.environ["GI_WICAN_BOARD"]
        check("no board is refused", S.main(["--judge", f]) == 2)
    finally:
        page_state.read_page = real
        if env is not None:
            os.environ["GI_WICAN_BOARD"] = env
        gi_paths.remove_tree(d)
    print("PASS" if not FAILS else "FAIL: %d" % len(FAILS))
    return 1 if FAILS else 0


MUTANTS = [
    ("the OBD's limit for both", '"wican_pro": 200}', '"wican_pro": 100}'),
    ("the Pro's limit for both", '"wican_v3": 100,', '"wican_v3": 200,'),
    ("the OBD's old limit", '"wican_v3": 100,', '"wican_v3": 50,'),
    ("the shortest judged", 'if fig["median_us"] <= limit', 'if min(got) <= limit'),
    ("the longest judged", 'if fig["median_us"] <= limit', 'if max(got) <= limit'),
    ("under the limit only", 'if fig["median_us"] <= limit', 'if fig["median_us"] < limit'),
    ("two modes taken as one", 'if len(fig["modes"]) != 1:', 'if False:'),
    ("any number of copies", "MIN_COPIES = 100", "MIN_COPIES = 1"),
    ("a page with no answer counted", 'if p.get("worker_answered") is not False and', "if"),
    ("copies of 0 us taken", "    if max(got) == 0:", "    if False:"),
    ("another board's record judged", '        if rec["board"] != board:', "        if False:"),
    ("FAIL exits 0", '"FAIL": 1}', '"FAIL": 0}'),
]


def mutants():
    base = gi_paths.scratch("snapshot_time-mutants")
    src, killed = open(os.path.join(HERE, "snapshot_time.py"), encoding="utf-8").read(), 0
    try:
        for name, old, new in [("the unedited copy", "", "")] + MUTANTS:
            if old and src.count(old) != 1:
                print("ERROR    %s: the edit matched %d times" % (name, src.count(old)))
                continue
            d = os.path.join(base, "m")
            shutil.rmtree(d, ignore_errors=False) if os.path.isdir(d) else None
            os.makedirs(d)
            open(os.path.join(d, "snapshot_time.py"), "w", encoding="utf-8").write(
                (src.replace(old, new) if old else src).replace("HERE = os.path.dirname(os.path.abspath(__file__))", "HERE = %r" % HERE))
            r = subprocess.run([sys.executable, "-B", os.path.abspath(__file__)], capture_output=True, text=True, env=dict(os.environ, SNAPSHOT_DIR=d))
            if not old:
                if r.returncode:
                    print("the unedited copy FAILS: nothing judged\n" + r.stdout[-400:] + r.stderr[-400:])
                    return 1
                continue
            k = r.returncode == 1 and "  FAIL " in r.stdout and "Traceback" not in r.stderr
            killed += k
            print("%s %s" % ("killed  " if k else "SURVIVED", name))
    finally:
        gi_paths.remove_tree(base)
    print("%d of %d killed" % (killed, len(MUTANTS)))
    return 0 if killed == len(MUTANTS) else 1


if __name__ == "__main__":
    sys.exit(mutants() if "--mutants" in sys.argv else main())
