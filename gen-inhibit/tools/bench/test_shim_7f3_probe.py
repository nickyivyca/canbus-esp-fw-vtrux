#!/usr/bin/env python3
"""Test shim_7f3_probe.sh on a real copy, built and run on this host.

test_host_target.py part 6 checks the commands the probe sends, through fake shells; it
never runs the script the probe sends, which is how the probe went on looking for
fake_twai.c for two weeks after port step 1b removed it (found 2026-11-12, gen-inhibit
reviewer's tracker item; fixed 2026-11-17). This runs it on the project folder this test
is in, in local mode (REMOTE this host), RROOT the reverse-it root, and since 2026-12-17
(no home-folder writes; user) with HOME a fresh empty folder: the probe makes its own
copy of the folder through gi_host_run.sh --sync-only and removes it. Checks on the
probe's run:

  1. exit 0, and its first line is the local mode line naming this host;
  2. the print is in the copy's shim_harness.c (the shared fake's tx-accepted hook, the
     grep -n line the probe prints), and no "probe site found";
  3. shim_test ran to the end (no "shim_test exit");
  4. at least one 0x7F3 payload with its count, eight bytes each;
  5. each distinct payload decoded by name (a "7F3 <payload>  schema <n>  <name>=" line),
     and no DECODE REFUSED;
  6. the project folder's own shim folder unchanged (its files' hashes before and after);
  7. the copy was <worktree>/scratch/gen-inhibit-host/7f3probe_1_<pid> (the sync's line
     names it), and after the run it is gone;
  8. HOME is still empty;
  9. make got WICANDIR=<the copy>/shared/wican (the probe's "make: <command>" line). With the
     copy in the worktree, the shim's wican_ref.py would find the worktree's own pinned
     checkout without it, the same files, so only the printed command tells the two apart
     (the mutant "no WICANDIR" survived until this, 2026-12-18).
Then a run that fails (RROOT a folder with no captures, so the shim's long-arm stimulus is
not built): exit non-zero, and 7 and 8 hold for it too.

A tree from before port step 1b (the shim's own fake_twai.c) is not built here: that
branch of the probe is the record site it had before, unchanged but for the insertion
(awk in place of sed).

    python3.13 -B gen-inhibit/tools/bench/test_shim_7f3_probe.py
    python3.13 -B gen-inhibit/tools/bench/test_shim_7f3_probe.py --mutants [--only=N,M]

--mutants runs the probe beside this test first, as the control, then copies with one
edit each; no mutant is judged when the control fails. Each probe run copies the folder,
builds and runs the shim (about 70 s on madhouse-debian). Run it in build.slice.
--can-fail is retired (2026-12-17): it ran the probe at the fix's parent, 48725311, which
takes DEST trees under ~, an interface that is gone; the mutant "the old record site"
keeps that can-fail. So is the mutant "a leading ~/ in RROOT not expanded": with HOME an
empty folder, RROOT is given whole. Gen-inhibit tester, 2026-11-17.
"""
import hashlib
import os
import re
import shutil
import socket
import subprocess
import sys

import gi_paths  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
PROBE_FILES = ("shim_7f3_probe.sh", "host_target.sh", "host_identity.sh")
BASH = shutil.which("bash")
TOP = gi_paths.worktree_of(HERE)
HOSTS = os.path.join(TOP, "scratch", "gen-inhibit-host")

MUTANTS = [
    ("the print on another ID", "m->identifier == 0x7F3", "m->identifier == 0x7F2"),
    ("the old record site", "  line='    check_wire_accepted(m);'",
     "  line='    if (g_nsent < SENTMAX) g_sent[g_nsent++] = *f;'"),
    ("no WICANDIR", 'mk+=("WICANDIR=$dest/shared/wican")', "mk+=()"),
    ("REVERSE_IT_DIR not exported", 'export REVERSE_IT_DIR="$rroot"', 'REVERSE_IT_DIR="$rroot"'),
    ("the print not put in", 'mv "$site.probe" "$site"', 'rm "$site.probe"'),
    ("the synced tree probed in place", '  site="$probe/shim_harness.c"', '  site="$src/shim_harness.c"'),
    # 2026-12-17: the probe's own copy, removed when the run ends
    ("the copy not removed at the run's end", "trap 'rc=$?; host_copy_end; exit $rc' EXIT\n", ""),
    ("the copy in the home folder", 'host_copy "$TOP" "7f3probe_${n}_$$"', 'host_copy "$HOME" "7f3probe_${n}_$$"'),
]


def env_for(rroot, home):
    e = {k: v for k, v in os.environ.items()
         if k not in ("REMOTE", "FW", "DEST", "PY", "RROOT", "HOST_BASH", "GI_HOST_COPY", "GI_HOST_SYNC")}
    import site
    e.update(REMOTE=socket.gethostname(), RROOT=rroot, PYTHONDONTWRITEBYTECODE="1", HOME=home,
             PYTHONUSERBASE=site.getuserbase(), GI_HOST_SYNC=os.path.join(HERE, "gi_host_run.sh"))
    return e


def ours():
    """The probe copies in this worktree's scratch/gen-inhibit-host/ now."""
    return sorted(n for n in os.listdir(HOSTS) if n.startswith("7f3probe_")) if os.path.isdir(HOSTS) else []


def shim_hashes(tree):
    out = {}
    for root, _, files in os.walk(tree):
        for f in files:
            p = os.path.join(root, f)
            with open(p, "rb") as fh:
                out[os.path.relpath(p, tree)] = hashlib.sha256(fh.read()).hexdigest()
    return out


def copy_checks(check, out, home):
    """7 and 8: the copy under scratch/, gone afterwards; HOME still empty."""
    named = re.findall(r"^--- sync .* -> (.+)$", out, re.M)
    check("7. the copy was <worktree>/scratch/gen-inhibit-host/7f3probe_1_<pid>, and is gone afterwards",
          len(named) == 1 and os.path.dirname(named[0]) == HOSTS
          and re.fullmatch(r"7f3probe_1_\d+", os.path.basename(named[0])) is not None
          and not os.path.exists(named[0]) and ours() == [], (named, ours()))
    check("8. HOME, a fresh empty folder, is still empty", os.listdir(home) == [], os.listdir(home))


def judge(rc, out, before, after, me, home):
    """The failed checks of one probe run, as (name, detail)."""
    fails = []
    lines = out.splitlines()

    def check(name, ok, detail=""):
        if not ok:
            fails.append((name, detail))
    copy_checks(check, out, home)
    check("1. exit 0, first line the local mode line naming this host",
          rc == 0 and bool(lines) and lines[0].startswith("local mode: REMOTE=%s names this host" % me),
          (rc, lines[:1], out[-300:]))
    check("2. the print in the copy's shim_harness.c, no 'probe site found'",
          any(re.match(r"^\d+:    if \(m->identifier == 0x7F3\) fprintf\(stderr, \"PROBE7F3 ", ln) for ln in lines)
          and "probe site found" not in out, [ln for ln in lines if "PROBE7F3" in ln or "probe site" in ln][:3])
    check("3. shim_test ran to the end", "shim_test exit" not in out,
          [ln for ln in lines if "shim_test exit" in ln])
    named = re.findall(r"^--- sync .* -> (.+)$", out, re.M)
    check("9. make got WICANDIR=<the copy>/shared/wican",
          len(named) == 1 and ("make: make WICANDIR=%s/shared/wican" % named[0]) in lines,
          (named, [ln for ln in lines if ln.startswith("make:")]))
    pay = []
    if "0x7F3 payloads (count payload):" in lines:
        for ln in lines[lines.index("0x7F3 payloads (count payload):") + 1:]:
            m = re.match(r"^\s*(\d+) PROBE7F3 ([0-9a-f]{16})$", ln)
            if not m:
                break
            pay.append(m.group(2))
    check("4. at least one 0x7F3 payload, with its count", bool(pay), out[-400:])
    dec = [ln for ln in lines if re.match(r"^7F3 [0-9a-f]{16}\s+schema \d+\s+\w+=", ln)]
    check("5. each distinct payload decoded by name, no DECODE REFUSED",
          bool(pay) and sorted(ln.split()[1] for ln in dec) == sorted(set(pay)) and "DECODE REFUSED" not in out,
          (pay, dec, [ln for ln in lines if "REFUSED" in ln]))
    check("6. the project folder's shim folder unchanged", before == after and bool(before),
          sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))[:5])
    return fails


def run_probe(probe_dir, rroot, tree_shim, me, base, tag):
    """One run of the probe in probe_dir on this project folder, HOME a fresh empty folder:
    (its failed checks, its output, its exit, its HOME)."""
    home = os.path.join(base, "home_" + tag)
    os.makedirs(home)
    before = shim_hashes(tree_shim)
    r = subprocess.run(["systemd-run", "--user", "--scope", "--quiet", "--slice=build.slice", "--", BASH,
                        os.path.join(probe_dir, "shim_7f3_probe.sh"), gi_paths.project_root()],
                       capture_output=True, text=True, env=env_for(rroot, home), timeout=900,
                       stdin=subprocess.DEVNULL)
    out = r.stdout + r.stderr
    return judge(r.returncode, out, before, shim_hashes(tree_shim), me, home), out, r.returncode, home


def copy_probe(d, edit=None):
    os.makedirs(d)
    for f in PROBE_FILES:
        shutil.copy(os.path.join(HERE, f), d)
    if edit:
        old, new = edit
        p = os.path.join(d, "shim_7f3_probe.sh")
        src = open(p, encoding="utf-8", newline="").read()
        if src.count(old) != 1:
            return "edit matched %d times" % src.count(old)
        open(p, "w", encoding="utf-8", newline="").write(src.replace(old, new))
    return None


def show(label, fails, out, verbose):
    print("%-9s %s" % ("PASS" if not fails else "FAIL", label))
    for name, detail in fails:
        print("          %s: %s" % (name, repr(detail)[:300]))
    if verbose and fails:
        print("          --- output tail\n" + "\n".join("          " + x for x in out.splitlines()[-12:]))


def main():
    args = sys.argv[1:]
    if "--can-fail" in args:
        print("refused: --can-fail is retired (2026-12-17; this file's docstring)")
        return 2
    base = gi_paths.scratch("test_shim_7f3_probe")
    rroot = gi_paths.reverse_it_dir()
    me = socket.gethostname()
    tree_shim = os.path.join(gi_paths.project_root(), "test", "gen_inhibit_shim")
    if ours():
        print("refused: probe copies already in %s: %s" % (HOSTS, ours()))
        return 2
    print("probe %s (local mode), RROOT %s, HOME a fresh empty folder" % (gi_paths.project_root(), rroot))
    d0 = os.path.join(base, "probe")
    copy_probe(d0)
    fails, out, _, _ = run_probe(d0, rroot, tree_shim, me, base, "control")
    show("the probe beside this test" + (" (the control)" if "--mutants" in args else ""), fails, out, True)
    for ln in out.splitlines():
        if re.match(r"^\s*\d+ PROBE7F3 |^7F3 ", ln):
            print("          | " + ln.strip()[:160])
    bad = bool(fails)
    # a run that fails: RROOT a folder with no captures, so the long-arm stimulus is not built
    nor = os.path.join(base, "no-captures")
    os.makedirs(nor)
    ffails, fout, frc, fhome = run_probe(d0, nor, tree_shim, me, base, "fail")
    cf = []
    copy_checks(lambda name, ok, detail="": cf.append((name, detail)) if not ok else None, fout, fhome)
    if frc == 0:
        cf.append(("the run with no captures exits non-zero", frc))
    show("a run that fails (RROOT with no captures): exit %d, its copy gone, HOME empty" % frc, cf, fout, True)
    bad = bad or bool(cf)
    if "--mutants" in args:
        if fails:
            print("\nthe control FAILS: no mutant is judged")
            return 1
        killed = errors = 0
        # --only=N,M: those mutants only (a re-run after a fix); the control still runs first
        only = {int(x) for a in args if a.startswith("--only=") for x in a[7:].split(",") if x}
        for n, (name, old, new) in enumerate(MUTANTS, 1):
            if only and n not in only:
                continue
            d = os.path.join(base, "m%d" % n)
            err = copy_probe(d, (old, new))
            if err:
                print("ERROR     m%d %s: %s" % (n, name, err))
                errors += 1
                continue
            mfails, _, _, _ = run_probe(d, rroot, tree_shim, me, base, "m%d" % n)
            # and its run that fails, for the copy checks (the EXIT trap is what removes it there)
            _, mout, _, mhome = run_probe(d, nor, tree_shim, me, base, "m%d_fail" % n)
            copy_checks(lambda name, ok, detail="": mfails.append(("fail run: " + name, detail)) if not ok else None,
                        mout, mhome)
            if ours():                       # a mutant's copy left: gone before the next one
                for x in ours():
                    gi_paths.remove_tree(os.path.join(HOSTS, x))
            killed += bool(mfails)
            print("%s m%d %s%s" % ("KILLED   " if mfails else "SURVIVED ", n, name,
                                   "".join("\n          " + x for x, _ in mfails)))
        total = len(only) if only else len(MUTANTS)
        print("\n%d of %d killed by a check, %d errors; the control passes" % (killed, total, errors))
        bad = bad or killed != total or errors
    print("\n%s" % ("all ok" if not bad else "FAILED"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
