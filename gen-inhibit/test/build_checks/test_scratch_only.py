#!/usr/bin/env python3
"""Test that the tests in this folder write only under the worktree's scratch/.

Five of them made their throwaway trees beside themselves (_test_*_tmp/), in the source
tree, where a crash left them behind: a _test_sources_row_tmp holding a .git was found
there (port step 0d finding 6, 2026-10-26). AGENTS.md "Files and folders" puts such work
in the worktree's gitignored scratch/.

Each test here is run in its own interpreter with an audit hook (sys.addaudithook) that
records every path it opens for writing, makes, removes, renames, copies to or rmtree's.
Then:

  1. Every test exits 0 under the hook.
  2. Every path it wrote is under <worktree>/scratch/ (the worktree of the folder under
     test: the folder's parent's parent's parent), or the null device.
  3. Each test that makes a folder (the five moved, test_image_rows, test_prod_record)
     has at least one write seen under scratch/, so the hook saw it at all.
  4. The folder's tree (every file and folder in it, __pycache__ aside) is the same
     after the runs as before, which also covers what child processes leave behind.
  5. Controls, planted scripts against a planted scratch/: a file written, a folder
     made and an rmtree outside it are each flagged; writes inside it are seen and not
     flagged; a script's exit 1 is reported.

Not run: test_refusal_pairs.py (a command line over real image pairs, exit 1 without
them) and test_reference_paths_mutants.py (a mutant runner whose test runs in child
processes; its folder is under scratch/ already). Child processes are not audited:
check 4 is what covers them.

    py -3.14 -B gen-inhibit/test/build_checks/test_scratch_only.py
    py -3.14 -B gen-inhibit/test/build_checks/test_scratch_only.py --mutants

--mutants copies this folder (with firmware/vtrux_checks.json and
firmware/main/idf_component.yml) into a scratch tree once per moved test, puts that
test's folder back beside it, and runs this test on the copy (BUILD_CHECKS_DIR, --only,
and WICANDIR at the pinned vtrux/wican, which a copy cannot find itself). First, as the
control, an unmutated copy must pass for all five; if it does not, no mutant is judged.
Gen-inhibit tester, 2026-10-26; the control and the copy's pins, 2026-11-01. From
2026-12-04 the copy also links the project's tools/ and test/diag_host/ and copies the
committed diag tables, and test_diag_table_row reads HEAD's DBC from this worktree
(BUILD_CHECKS_REF_REPO): its control had failed since 27fa69a0 (2026-11-23), so no
mutant was judged.
"""
import os
import shutil
import subprocess
import sys
import time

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
import gi_paths  # noqa: E402  remove_tree (AGENTS.md "Removing scratch")

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from build_output import WORKTREE                                   # noqa: E402

BC = os.path.abspath(os.environ.get("BUILD_CHECKS_DIR") or HERE)    # the folder under test
ALLOWED = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(BC))), "scratch")
SKIP = {"test_scratch_only.py", "test_refusal_pairs.py", "test_reference_paths_mutants.py"}
MUST_WRITE = {"test_build_switches.py", "test_flt_row.py", "test_diag_table_row.py", "test_partition_row.py",
              "test_switch_rows.py", "test_image_rows.py", "test_prod_record.py", "test_source_rows.py",
              "test_refusal_tables.py"}
FAILS = []

# Run in the child: install the hook, run the target as __main__, write what was seen.
BOOT = r'''
import os, runpy, sys
target, log = sys.argv[1], sys.argv[2]
seen, busy = [], [False]
W = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC
def hook(ev, args):
    if busy[0]:
        return
    p = None
    if ev == "open":
        path, mode, flags = args
        if (mode and any(c in mode for c in "wax+")) or (mode is None and flags & W):
            p = path
    elif ev in ("os.mkdir", "os.remove", "os.rmdir", "shutil.rmtree"):
        p = args[0]
    elif ev in ("os.rename", "shutil.copyfile", "shutil.copytree", "shutil.move"):
        p = args[1]
    if p is None or isinstance(p, int):
        return
    p = os.fsdecode(p)
    # A name relative to a dir_fd (rmtree on Linux removes by fd) is resolved against
    # that folder, not the working directory (2026-11-23: on madhouse every rmtree
    # under scratch/ read as a write beside the test).
    fd = args[-1] if ev in ("os.mkdir", "os.remove", "os.rmdir") else None
    if isinstance(fd, int) and fd >= 0 and not os.path.isabs(p):
        busy[0] = True
        try:
            p = os.path.join(os.readlink("/proc/self/fd/%d" % fd), p)
        except OSError:
            pass
        finally:
            busy[0] = False
    seen.append((ev, os.path.abspath(p)))
sys.addaudithook(hook)
sys.argv = [target]
sys.path.insert(0, os.path.dirname(target))
code = 0
try:
    runpy.run_path(target, run_name="__main__")
except SystemExit as e:
    code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
busy[0] = True
with open(log, "w", encoding="utf-8") as fh:
    fh.writelines("%s\t%s\n" % s for s in seen)
sys.exit(code)
'''


def check(name, ok, detail=""):
    print("  %-4s %-72s %s" % ("ok" if ok else "FAIL", name, "" if ok else repr(detail)[:240]))
    if not ok:
        FAILS.append(name)


def run_audited(target, log, env=None):
    """(exit, [(event, absolute path)]) of target run as __main__ under the hook."""
    r = subprocess.run([sys.executable, "-B", "-c", BOOT, target, log], capture_output=True, text=True,
                       stdin=subprocess.DEVNULL, cwd=os.path.dirname(target), env=env, timeout=600)
    seen = []
    if os.path.exists(log):
        seen = [tuple(l.rstrip("\n").split("\t", 1)) for l in open(log, encoding="utf-8") if "\t" in l]
    return r.returncode, seen


def plain(p):
    """p without a Windows long-path prefix: \\\\?\\C:\\x is C:\\x, \\\\?\\UNC\\s\\x is \\\\s\\x
    (gi_paths.remove_tree removes by long-path-safe names, AGENTS.md "Removing scratch")."""
    if p.startswith("\\\\?\\UNC\\"):
        return "\\\\" + p[8:]
    return p[4:] if p.startswith("\\\\?\\") else p


def under(p, root):
    p, root = os.path.normcase(os.path.abspath(plain(p))), os.path.normcase(os.path.abspath(root))
    return p.startswith(root + os.sep)


def outside(seen, root):
    null = os.path.normcase(os.path.abspath(os.devnull))
    return [(e, p) for e, p in seen if not under(p, root) and os.path.normcase(p) != null]


def tree(d):
    """Every file and folder under d, relative, __pycache__ left out."""
    out = set()
    for dp, dns, fns in os.walk(d):
        dns[:] = [x for x in dns if x != "__pycache__"]
        out |= {os.path.relpath(os.path.join(dp, x), d) for x in dns + fns}
    return out


def own_scratch():
    d = os.path.join(WORKTREE, "scratch", "build-checks", "test_scratch_only",
                     "%s_%d" % (time.strftime("%Y%m%dT%H%M%S"), os.getpid()))
    os.makedirs(d)
    return d


PLANTED = {
    "file": 'open(os.path.join(OUT, "f.txt"), "w").close()',
    "folder": 'os.makedirs(os.path.join(OUT, "d"), exist_ok=True)',
    "rmtree": 'shutil.rmtree(os.path.join(OUT, "gone"), ignore_errors=True)',
    "long-path file": 'open(LONG(os.path.join(OUT, "g.txt")), "w").close()',
}
LONG = "LONG = lambda p: '\\\\\\\\?\\\\' + os.path.abspath(p) if os.name == 'nt' else p\n"   # a planted script's long-path form


def controls(base):
    inside, out = os.path.join(base, "planted", "scratch"), os.path.join(base, "planted", "outside")
    os.makedirs(inside)
    os.makedirs(out)
    env = dict(os.environ, OUT=out, IN=inside)
    head = "import os, shutil, subprocess, sys\nOUT, IN = os.environ['OUT'], os.environ['IN']\n" + LONG
    for name, line in sorted(PLANTED.items()):
        p = os.path.join(base, "planted", "p_%s.py" % name)
        open(p, "w").write(head + line + "\n")
        rc, seen = run_audited(p, os.path.join(base, "planted_%s.log" % name), env)
        check("5 control: %s outside the planted scratch/ is flagged" % name, rc == 0 and outside(seen, inside),
              (rc, seen))
    p = os.path.join(base, "planted", "p_inside.py")
    open(p, "w").write(head + 'os.makedirs(os.path.join(IN, "d"))\nopen(os.path.join(IN, "d", "f"), "w").close()\n'
                              'shutil.rmtree(os.path.join(IN, "d"))\n'
                              'open(LONG(os.path.join(IN, "long.txt")), "w").close()\n')
    rc, seen = run_audited(p, os.path.join(base, "planted_inside.log"), env)
    check("5 control: writes inside the planted scratch/ are seen and not flagged, a long-path name too",
          rc == 0 and len(seen) >= 4 and not outside(seen, inside), (rc, seen))
    p = os.path.join(base, "planted", "p_exit1.py")
    open(p, "w").write("import sys\nsys.exit(1)\n")
    rc, _ = run_audited(p, os.path.join(base, "planted_exit1.log"))
    check("5 control: a script's exit 1 is reported", rc == 1, rc)


def checks(only):
    targets = sorted(f for f in os.listdir(BC) if f.startswith("test_") and f.endswith(".py") and f not in SKIP)
    if only:
        targets = [t for t in targets if t in only]
    check("the folder's tests are found (%d)" % len(targets), len(targets) >= (len(only) if only else 9), targets)
    base = own_scratch()
    try:
        before = tree(BC)
        for t in targets:
            rc, seen = run_audited(os.path.join(BC, t), os.path.join(base, t + ".log"))
            check("1 %s exits 0 under the hook" % t, rc == 0, rc)
            check("2 %s writes only under scratch/" % t, not outside(seen, ALLOWED), outside(seen, ALLOWED)[:3])
            if t in MUST_WRITE:
                n = sum(1 for _, p in seen if under(p, ALLOWED))
                check("3 %s: its writes under scratch/ are seen (%d)" % (t, n), n >= 1, n)
        after = tree(BC)
        check("4 the folder's tree is the same after the runs", after == before,
              (sorted(after - before)[:5], sorted(before - after)[:5]))
        if not only:
            controls(base)
    finally:
        gi_paths.remove_tree(base)
    return FAILS


MOVED = [
    ("test_build_switches.py", 'TMP = os.path.join(WORKTREE, "scratch", "build-checks", "test_build_switches")',
     'TMP = os.path.join(HERE, "_test_build_switches_tmp")'),
    ("test_flt_row.py", 'TMP = os.path.join(B.WORKTREE, "scratch", "build-checks", "test_flt_row")',
     'TMP = os.path.join(HERE, "_test_flt_row_tmp")'),
    ("test_diag_table_row.py",
     'TMP = os.path.join(B.WORKTREE, "scratch", "build-checks", "test_diag_table_row-%d" % os.getpid())',
     'TMP = os.path.join(HERE, "_test_diag_table_tmp")'),
    ("test_partition_row.py", 'TMP = os.path.join(B.WORKTREE, "scratch", "build-checks", "test_partition_row")',
     'TMP = os.path.join(HERE, "_test_partition_tmp")'),
    ("test_switch_rows.py", 'TMP = os.path.join(BO.WORKTREE, "scratch", "build-checks", "test_switch_rows")',
     'TMP = os.path.join(HERE, "_test_switch_rows_tmp")'),
]


def wican_dir():
    """vtrux/wican's folder in the read-only checkout of the version gen-inhibit pins, as
    test_build_switches finds it from the real tree (WICANDIR, if set, wins). A copy has no
    gen_inhibit_shim/ and no ../shared-<tag>/ beside it, so its run is given this."""
    if os.environ.get("WICANDIR"):
        return os.environ["WICANDIR"]
    import board_ref        # the "shared/wican" pin, checked by gi_core_pin (batch 2026-12-03, group (b) item 6)
    return board_ref.core_pin().check(HERE, "shared/wican")["folder"]


def copy_folder(base, name):
    """This folder copied to <base>/<name>/gen-inhibit/test/build_checks, with the files its
    tests read from the project: firmware/vtrux_checks.json and firmware/main/idf_component.yml,
    and the copy's own scratch/, as a worktree has. Since batch 2026-12-03 group (b) item 6
    board_ref takes the board through gi_core_pin, which reads the pin file and the manifest
    of the git worktree a copy under scratch/ shares, and finds ../shared-<tag>/ from it."""
    os.makedirs(os.path.join(base, name, "scratch"))
    proj = os.path.join(base, name, "gen-inhibit")
    d = os.path.join(proj, "test", "build_checks")
    shutil.copytree(BC, d, ignore=shutil.ignore_patterns("__pycache__"))
    fw = os.path.join(os.path.dirname(os.path.dirname(BC)), "firmware")
    os.makedirs(os.path.join(proj, "firmware", "main"))
    shutil.copy(os.path.join(fw, "vtrux_checks.json"), os.path.join(proj, "firmware"))
    shutil.copy(os.path.join(fw, "main", "idf_component.yml"), os.path.join(proj, "firmware", "main"))
    # test_diag_table_row (2026-12-04; the control had failed since 27fa69a0, 2026-11-23, when
    # that test began reading gi_diag from tools/bench and the generator through test/diag_host):
    # tools/ and test/diag_host/ linked from the project, read only, and the committed tables
    # copied. Its reference repo is this worktree (BUILD_CHECKS_REF_REPO, run_copy).
    src_proj = os.path.dirname(os.path.dirname(BC))
    for sub in (("tools",), ("test", "diag_host")):
        os.symlink(os.path.join(src_proj, *sub), os.path.join(proj, *sub), target_is_directory=True)
    for n in ("gi_diag_table.h", "gi_diag_table.c"):
        shutil.copy(os.path.join(fw, "main", n), os.path.join(proj, "firmware", "main"))
    return d


def run_copy(d, names, wican):
    r = subprocess.run([sys.executable, "-B", os.path.abspath(__file__), "--only", ",".join(names)],
                       capture_output=True, text=True,
                       env=dict(os.environ, BUILD_CHECKS_DIR=d, WICANDIR=wican, BUILD_CHECKS_REF_REPO=WORKTREE))
    return r, [l.strip() for l in r.stdout.splitlines() if l.strip().startswith("FAIL")]


def mutants():
    base = own_scratch()
    killed = errors = 0
    try:
        wican = wican_dir()
        # the control: the unmutated copy passes every check for the moved tests, so a mutant
        # that is not killed survived the checks, not a copy its test cannot run in
        r, fails = run_copy(copy_folder(base, "control"), [f for f, _, _ in MOVED], wican)
        control = r.returncode == 0 and not fails and "Traceback" not in r.stderr
        print("%s the unmutated copy%s" % ("PASS    " if control else "FAIL    ",
                                          "".join("\n           " + f[:150] for f in fails[:5])))
        if not control:
            print("\ncontrol failed: no mutant judged")
            return 1
        for n, (fname, old, new) in enumerate(MOVED, 1):
            src = open(os.path.join(BC, fname), encoding="utf-8", newline="").read()
            if src.count(old) != 1:
                print("ERROR    m%d %s: edit matched %d times" % (n, fname, src.count(old)))
                errors += 1
                continue
            d = copy_folder(base, "m%d" % n)
            open(os.path.join(d, fname), "w", encoding="utf-8", newline="").write(src.replace(old, new))
            r, fails = run_copy(d, [fname], wican)
            dead = any("2 %s writes only under scratch/" % fname in f for f in fails) and "Traceback" not in r.stderr
            killed += dead
            print("%s m%d %s's folder beside it again%s" % ("KILLED  " if dead else "SURVIVED", n, fname,
                                                            "".join("\n           " + f[:150] for f in fails[:2])))
    finally:
        gi_paths.remove_tree(base)
    print("\n%d of %d killed by a check, %d errors" % (killed, len(MOVED), errors))
    return 0 if killed == len(MOVED) and not errors else 1


def main():
    args = sys.argv[1:]
    if "--mutants" in args:
        return mutants()
    only = set(args[args.index("--only") + 1].split(",")) if "--only" in args else set()
    got = checks(only)
    print("\n%s" % ("all ok" if not got else "%d FAIL: %s" % (len(got), "; ".join(got))))
    return 1 if got else 0


if __name__ == "__main__":
    sys.exit(main())
