#!/usr/bin/env python3
"""Tests scan_scope_check.py's judgements (no configure, no ESP-IDF).

    python3 test_scan_scope_check.py

The real-configure half is the run itself: the planted option must fail the
scan, and the same name set first must pass it.

check-env first (port step 1d, 2026-11-03): steps() runs against fake worktrees in
scratch/, each with a fake gen-inhibit/vtrux_tools.py (a child process that records what
it was run with), and the configure replaced by one that records its calls. A launcher
that refuses (exit 1), crashes or is missing stops the run before any configure, and the
verdict is REFUSED; one that passes runs before the first configure, given check-env
and the caller's environment.

The throwaway worktree (2026-12-18): scan_scope_check.py runs for real on HEAD, with
IDF_PATH a folder of this test, twice: once with a components folder that does not exist
(the copy fails), once through a wrapper whose copytree waits after it copies, with a
SIGTERM sent while it waits. The worktree must be in <repo>/scratch/gen-inhibit-scanscope/, and after each run
the record says it was removed and git lists no worktree of it.

The pinned tooling (2026-12-31): while the second run waits, the worktree's own launcher
is run with --help. It must find its pinned checkout, or every real run is REFUSED.
"""

import contextlib
import io
import json
import os
import sys


def _bench_dir():
    """gen-inhibit/tools/bench in this file's worktree, found by walking up to its .git (a
    copy in scratch/ finds the same one); in a copy with no git, two folders up."""
    d = here = os.path.dirname(os.path.abspath(__file__))
    while not os.path.exists(os.path.join(d, ".git")):
        if os.path.dirname(d) == d:
            return os.path.normpath(os.path.join(here, "..", "..", "tools", "bench"))
        d = os.path.dirname(d)
    return os.path.join(d, "gen-inhibit", "tools", "bench")


sys.path.append(_bench_dir())
import gi_paths  # noqa: E402  scratch and remove_tree (AGENTS.md "Removing scratch")

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import scan_scope_check as S                                       # noqa: E402
import build_switches as BS                                        # noqa: E402
REPO = S.git(["rev-parse", "--show-toplevel"], HERE).stdout.strip()

FAKE_LAUNCHER = r'''
import json, os, sys
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "ran.json"), "w") as f:
    json.dump({"argv": sys.argv[1:], "plant": os.environ.get("SSC_PLANT")}, f)
MODE = %r
if MODE == "crash":
    raise KeyError("IDF_TOOLS_PATH")
sys.exit(1 if MODE == "refuse" else 0)
'''


class Stop(Exception):
    pass


# Runs scan_scope_check.py (argv[2], its arguments after) with shutil.copytree replaced by
# one that copies, writes the mark file (argv[1]) and then waits, so a SIGTERM lands inside
# the components copy.
SLOW_COPY = r'''
import runpy, shutil, sys, time
mark, script = sys.argv[1], sys.argv[2]
orig = shutil.copytree
def slow(*a, **k):
    r = orig(*a, **k)
    open(mark, "w").close()
    time.sleep(600)
    return r
shutil.copytree = slow
sys.argv = [script] + sys.argv[3:]
runpy.run_path(script, run_name="__main__")
'''


def scanscope_trees():
    """The wican-scanscope-* worktrees git lists for REPO now."""
    r = S.git(["worktree", "list", "--porcelain"], REPO)
    return {l[len("worktree "):] for l in r.stdout.splitlines()
            if l.startswith("worktree ") and os.path.basename(l).startswith("wican-scanscope-")}


def drop_tree(path):
    """Remove a worktree a mutant left behind, so the next run starts clean."""
    S.git(["worktree", "remove", "--force", path], REPO)
    S.git(["worktree", "prune"], REPO)


def removal_checks():
    """[(label, ok)]: the throwaway worktree is in <repo>/scratch/gen-inhibit-scanscope/ and is
    removed however the run ends (2026-12-18): when the components copy fails (a folder that
    does not exist), and on SIGTERM while the copy runs (SLOW_COPY's copytree waits after
    it copies). Both run scan_scope_check.py for real on HEAD, with
    IDF_PATH a folder of this test; neither gets to a configure."""
    import signal
    import subprocess
    import time
    d = gi_paths.scratch("test-scan-scope-removal")
    base = os.path.join(REPO, "scratch", "gen-inhibit-scanscope")
    env = dict(os.environ, IDF_PATH=os.path.join(d, "idf"))
    script = os.path.join(HERE, "scan_scope_check.py")
    out = []

    def base_state():
        return sorted(os.listdir(base)) if os.path.isdir(base) else None

    def base_as_before(pre):
        """The folder removed if it was absent or empty before the run, else as it was."""
        return base_state() is None if not pre else base_state() == pre

    try:
        # 1. the components copy fails
        pre = base_state()
        before = scanscope_trees()
        rec = os.path.join(d, "copyfail.json")
        r = subprocess.run([sys.executable, "-B", script, "--commit", "HEAD", "--components",
                            os.path.join(d, "no-such-folder"), "--out", rec],
                           capture_output=True, text=True, env=env, timeout=300)
        try:
            j = json.load(open(rec, encoding="utf-8"))
        except (OSError, ValueError):
            j = {}
        left = scanscope_trees() - before
        out.append(("the components copy failing: the run ends non-zero, its record says the worktree was "
                    "removed, and git lists no worktree of it", r.returncode != 0 and j.get("removed") is True
                    and left == set() and not os.path.exists(os.path.join(base, j.get("tree", "?")))))
        out.append(("the components copy failing: scratch/gen-inhibit-scanscope/ is removed if it was absent "
                    "or empty before (pre-run %s), else left as it was" % ("absent" if pre is None else len(pre)),
                    base_as_before(pre) and j.get("base_removed") is (not pre)))
        for p in left:
            drop_tree(p)

        # 2. SIGTERM during the copy: the wrapper's copytree copies, writes the mark, then waits
        comp = os.path.join(d, "components")
        os.makedirs(os.path.join(comp, "c"))
        with open(os.path.join(comp, "c", "f.txt"), "w") as f:
            f.write("x\n")
        mark, wrap = os.path.join(d, "copied"), os.path.join(d, "slow_copy.py")
        with open(wrap, "w", encoding="utf-8", newline="\n") as f:
            f.write(SLOW_COPY)
        pre = base_state()
        before = scanscope_trees()
        rec = os.path.join(d, "sigterm.json")
        p = subprocess.Popen([sys.executable, "-B", wrap, mark, script, "--commit", "HEAD", "--components", comp,
                              "--out", rec], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
        t0 = time.time()
        while time.time() - t0 < 120 and p.poll() is None and not os.path.exists(mark):
            time.sleep(0.2)
        new = scanscope_trees() - before
        helps = [subprocess.run([sys.executable, "-B", os.path.join(t, "gen-inhibit", "vtrux_tools.py"), "--help"],
                                capture_output=True, text=True, timeout=60) for t in new]
        out.append(("the worktree's own launcher finds its pinned tooling (--help, exit 0)",
                    len(helps) == 1 and helps[0].returncode == 0 and "check-env" in helps[0].stdout))
        p.send_signal(signal.SIGTERM)
        try:
            p.communicate(timeout=120)
        except subprocess.TimeoutExpired:
            p.kill()
            p.communicate()
        try:
            j = json.load(open(rec, encoding="utf-8"))
        except (OSError, ValueError):
            j = {}
        left = scanscope_trees() - before
        out.append(("the worktree is made in <repo>/scratch/gen-inhibit-scanscope/",
                    len(new) == 1 and all(os.path.dirname(t) == base for t in new)))
        out.append(("SIGTERM during the components copy: exit 143, the record says the worktree was removed, and "
                    "git lists no worktree of it", p.returncode == 143 and j.get("removed") is True and left == set()
                    and all(not os.path.exists(t) for t in new)))
        out.append(("SIGTERM during the components copy: scratch/gen-inhibit-scanscope/ is removed if it was "
                    "absent or empty before (pre-run %s), else left as it was"
                    % ("absent" if pre is None else len(pre)),
                    base_as_before(pre) and j.get("base_removed") is (not pre)))
        for t in left:
            drop_tree(t)

        # 3. remove_base_if_empty itself: absent, empty, and holding another run's worktree
        fb = os.path.join(d, "base")
        absent = S.remove_base_if_empty(fb)
        os.makedirs(fb)
        empty = S.remove_base_if_empty(fb) and not os.path.exists(fb)
        target, link, lb = os.path.join(d, "checkout"), os.path.join(fb, "shared-tag"), os.path.join(d, "linkbase")
        os.makedirs(os.path.join(target, "shared"))
        os.makedirs(lb)
        os.symlink(target, os.path.join(lb, "shared-tag"), target_is_directory=True)
        with contextlib.redirect_stdout(io.StringIO()):
            linked = S.remove_base_if_empty(lb)
        out.append(("remove_base_if_empty: a folder with only a link to a checkout is removed, the checkout is not",
                    linked is True and not os.path.lexists(lb) and os.path.isdir(os.path.join(target, "shared"))))
        os.makedirs(os.path.join(fb, "wican-scanscope-other", "x"))
        os.symlink(target, link, target_is_directory=True)
        with contextlib.redirect_stdout(io.StringIO()) as said:
            kept = S.remove_base_if_empty(fb)
        out.append(("remove_base_if_empty: another run's worktree keeps its link", os.path.islink(link)))
        out.append(("remove_base_if_empty: an absent folder reads removed", absent is True))
        out.append(("remove_base_if_empty: an empty folder is removed", empty is True))
        out.append(("remove_base_if_empty: a folder holding another run's worktree is kept, whole, and printed",
                    kept is False and os.path.isdir(os.path.join(fb, "wican-scanscope-other", "x"))
                    and fb in said.getvalue()))
    finally:
        gi_paths.remove_tree(d)
    return out


def check_env_checks():
    """[(label, ok)] for the check-env step, on fake worktrees in scratch/."""
    d = gi_paths.scratch("test-scan-scope-check")
    out = []
    saved = S.configure
    os.environ["SSC_PLANT"] = "planted"
    try:
        for mode in ("refuse", "crash", "missing", "pass"):
            wt = os.path.join(d, mode)
            os.makedirs(os.path.join(wt, "gen-inhibit"))
            ran = os.path.join(wt, "gen-inhibit", "ran.json")
            if mode != "missing":
                with open(os.path.join(wt, "gen-inhibit", "vtrux_tools.py"), "w", encoding="utf-8", newline="\n") as f:
                    f.write(FAKE_LAUNCHER % mode)
            calls = []

            def fake_configure(tree, log, defines=(), _ran=ran, _calls=calls):
                _calls.append(os.path.exists(_ran))    # did check-env run before it?
                raise Stop()

            S.configure = fake_configure
            log = os.path.join(wt, "run.log")
            record = {"steps": []}
            try:
                with contextlib.redirect_stdout(io.StringIO()):   # its own "FAIL check-env" lines
                    S.steps(os.path.join(wt, "gen-inhibit", "firmware"), wt, log, record)
            except Stop:
                pass
            seen = json.load(open(ran)) if os.path.exists(ran) else None
            logged = open(log, encoding="utf-8").read() if os.path.exists(log) else ""
            if mode == "pass":
                out += [("check-env passes: the configure runs once, after it", calls == [True]),
                        ("check-env passes: recorded ok", record.get("check_env") == {"rc": 0, "ok": True}),
                        ("check-env passes: the launcher was given check-env and nothing else",
                         seen is not None and seen["argv"] == ["check-env"]),
                        ("check-env passes: the launcher saw the caller's environment",
                         seen is not None and seen["plant"] == "planted"),
                        ("check-env passes: its rc is in the log", "===== check-env (rc 0)" in logged)]
            else:
                rc = (record.get("check_env") or {}).get("rc")
                out += [("check-env %s: no configure" % mode, calls == []),
                        ("check-env %s: recorded not ok, non-zero rc" % mode,
                         (record.get("check_env") or {}).get("ok") is False and rc not in (0, None)),
                        ("check-env %s: verdict REFUSED, no step" % mode,
                         S.verdict(record) == "REFUSED" and record["steps"] == []),
                        ("check-env %s: its rc is in the log" % mode, "===== check-env (rc %s)" % rc in logged)]
    finally:
        S.configure = saved
        os.environ.pop("SSC_PLANT", None)
        gi_paths.remove_tree(d)
    wt = os.path.join("W")
    out.append(("the launcher is the worktree's gen-inhibit/vtrux_tools.py, run by this Python with check-env",
                S.launcher_cmd(wt) == [sys.executable, "-B", os.path.join(wt, "gen-inhibit", "vtrux_tools.py"),
                                       "check-env"]))
    ok3 = [{"ok": True}] * 3
    for label, rec, want in (("check-env ok, three steps ok", {"check_env": {"ok": True}, "steps": ok3}, "PASS"),
                             ("check-env ok, two steps", {"check_env": {"ok": True}, "steps": ok3[:2]}, "FAIL"),
                             ("check-env ok, a step not ok",
                              {"check_env": {"ok": True}, "steps": ok3[:2] + [{"ok": False}]}, "FAIL"),
                             ("check-env refused, three steps ok", {"check_env": {"ok": False}, "steps": ok3}, "REFUSED"),
                             ("no check-env, three steps ok", {"steps": ok3}, "REFUSED")):
        out.append(("verdict: %s -> %s" % (label, want), S.verdict(rec) == want))
    return out

REC = ["CMakeLists.txt", S.PLANTED, "main/CMakeLists.txt"]
ON = "-- " + S.SAYS_ON + "\n"
HIT = {S.NAME: [S.PLANTED + ":2"]}


def planted(rc=0, log=ON, scanned=REC, found=HIT, unlisted=(S.NAME,)):
    return S.judge_planted(rc, log, scanned, found, list(unlisted))[0]


def set_first(rc=0, log="", scanned=REC, found=None, unlisted=(), stale=(), bad=()):
    return S.judge_set_first(rc, log, scanned, found or {}, list(unlisted), list(stale), list(bad))[0]


def main():
    checks = [
        ("planted: the -D reached the test, the record names the file, the scan reports it there",
         planted() is True),
        ("planted: a failed configure fails", planted(rc=1) is False),
        ("planted: no record fails", planted(scanned=None) is False),
        ("planted: the planted file missing from the record fails", planted(scanned=REC[:1]) is False),
        ("planted: the -D not reaching the test fails (it would not be shown to be an option)",
         planted(log="") is False),
        ("planted: the scan not reporting it fails", planted(found={}, unlisted=()) is False),
        ("planted: reported as unlisted, but only from another file, fails",
         planted(found={S.NAME: ["main/CMakeLists.txt:9"]}) is False),
        ("planted: found but listed (not unlisted) fails", planted(unlisted=()) is False),
        ("set-first: the -D ignored, the file in the record, the name not reported, the scan clean",
         set_first() is True),
        ("set-first: a failed configure fails", set_first(rc=2) is False),
        ("set-first: no record fails", set_first(scanned=None) is False),
        ("set-first: the planted file missing from the record fails (the scan never read it)",
         set_first(scanned=REC[:1]) is False),
        ("set-first: the test still true fails", set_first(log=ON) is False),
        ("set-first: the name still reported fails", set_first(found=HIT) is False),
        ("set-first: any other finding fails the passing half",
         set_first(unlisted=["X"]) is False and set_first(stale=["Y"]) is False
         and set_first(bad=["Z: no reason"]) is False),
        ("the planted file, scanned for real, reports the name at line 2",
         [s for s, _ in BS.cmake_symbols(S.PLANTED_TEXT)] == [S.NAME]
         and BS.cmake_symbols(S.PLANTED_TEXT)[0][1] == 2),
        ("the set-first file, scanned for real, reports nothing",
         BS.cmake_symbols(S.SET_FIRST_TEXT) == []),
        ("the planted file's message is the marker the judgements look for",
         S.SAYS_ON in S.PLANTED_TEXT and S.SAYS_ON in S.SET_FIRST_TEXT),
        ("the include names the planted file", S.PLANTED in S.INCLUDE),
        # the WiCAN tree per commit (port step 0d, 2026-10-26): e7263bb is before the move,
        # 43f0ae2 (the implementor's half of it) has gen-inhibit/firmware/CMakeLists.txt
        ("a commit before the move configures in the worktree itself",
         S.wican_tree("W", "e7263bb", REPO) == "W"),
        ("a commit from the move on configures in gen-inhibit/firmware/",
         S.wican_tree("W", "43f0ae2", REPO) == os.path.join("W", "gen-inhibit", "firmware")),
    ] + check_env_checks() + removal_checks()
    fails = 0
    for label, ok in checks:
        print("  %-4s %s" % ("ok" if ok else "FAIL", label))
        fails += 0 if ok else 1
    print("PASS" if not fails else "FAIL: %d" % fails)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
