#!/usr/bin/env python3
"""The tests of diag_host.py and the misfit wrapper (spec 12.3 item 2), with their can-fails.

  1. diag_host.py: the pinned tag is vtrux/diag's in firmware/main/idf_component.yml, its
     checkout has the packer; a project folder holding shared/diag (gi_host_run.sh's
     copy) is taken first; otherwise the folder is gi_core_pin's checked "shared/diag" pin,
     and a pin gi_core_pin refuses is refused with its reason (batch 2026-12-03, group (b)
     item 6; gi_core_pin's own tests plant the faults).
  2. misfit_wrap.c, on misfit_wrap_test.c: a fit is not recorded; a misfit is, with its
     id, count, mask, name and value, the caller's mask set and the frame as the packer
     left it; a refused table entry is recorded as -1; a record nobody takes ends the
     process with exit 3 and the line on stderr.
  3. End to end, the can-fail: host_runner built on a copy of the core with one field
     planted out of range (0x7F3's diag_reserved16 set to 65536, past the static width
     check, written straight into the raw array) prints a "!! DIAG MISFIT" line naming
     it at each 0x7F3, and ../gen_inhibit_host/invariants.py fails that trace; the same
     copy unplanted prints none and passes.
  4. The wrap itself: host_runner linked with misfit_wrap.c but without
     --wrap=diag_pack_message (the core calls the packer directly) refuses its run with
     "DIAG PACKER NOT WRAPPED", exit 2, so a build that cannot see a misfit cannot pass.
  5. The core's files (2026-12-28, one file per layer): CORE_C and CORE_H name every gi_*
     and gen_inhibit_core file that the core's own #includes reach but the table's; `core`
     prints the sources; a folder with a layer's file gone, or with no core, is refused with
     its name; a core from before the split gives its one source and -DGI_FLAT_STATE.

Builds under scratch/diag-host-test/<pid>/, removed afterwards. Exit 0 all pass, 1 not.
Run in build.slice: python3.13 -B test_diag_host.py. Gen-inhibit tester, 2026-11-23.
"""

import glob
import importlib.util
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import diag_host as DH  # noqa: E402

HOST = os.path.join(DH.PROJECT, "test", "gen_inhibit_host")
sys.path.insert(0, os.path.join(DH.PROJECT, "tools", "bench"))
import gi_paths  # noqa: E402  remove_tree

TMP = os.path.join(DH.WORKTREE, "scratch", "diag-host-test", str(os.getpid()))
CC = os.environ.get("CC", "gcc")
FAILS = []

PLANT_FROM = "GI_PUT_CONST(v, WICAN_Diag_Build, diag_reserved16, 0);"
PLANT_TO = "v[gi_dbc_WICAN_Diag_Build__diag_reserved16] = 65536;   /* planted: a misfit */"


def check(label, ok, detail=""):
    print("  %-4s %s%s" % ("ok" if ok else "FAIL", label, "" if ok else "  -- " + str(detail)[:400]))
    if not ok:
        FAILS.append(label)


def cc(args, out):
    r = subprocess.run([CC, "-std=c11", "-O1", "-g", "-o", out] + args, capture_output=True, text=True)
    return r


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def part1():
    tag = DH.pinned_tag()
    d = DH.diag_dir()
    check("1 the pinned tag is read (%s) and its checkout has diag_pack.c" % tag,
          os.path.isfile(os.path.join(d, "diag_pack.c")) and ("shared-" + tag) in d, d)
    a = DH.args(wrap=True)
    check("1 args: the table, the packer, its include, the wrapper and the link flag",
          a[0] == DH.TABLE_C and a[1].endswith("diag_pack.c") and a[2] == "-I" + os.path.join(d, "include")
          and DH.WRAP_C in a and DH.WRAP_LD in a, a)
    fake = os.path.join(TMP, "proj")
    os.makedirs(os.path.join(fake, "test", "diag_host"))
    os.makedirs(os.path.join(fake, "shared", "diag"))
    open(os.path.join(fake, "shared", "diag", "diag_pack.c"), "w").write("/* the shipped copy */\n")
    saved = DH.PROJECT
    DH.PROJECT = fake
    try:
        check("1 a project folder with shared/diag (a gi_host_run.sh run copy) is taken first",
              DH.diag_dir() == os.path.join(fake, "shared", "diag"), DH.diag_dir())
    finally:
        DH.PROJECT = saved
    # through gi_core_pin (batch 2026-12-03 group (b) item 6): its checked folder, and its refusal
    CP = DH._board_ref().core_pin()
    c = CP.check(HERE, "shared/diag")
    check("1 the folder is gi_core_pin's checked shared/diag pin (%s)" % c["tag"],
          os.path.realpath(d) == os.path.realpath(c["folder"]) and c["tag"] == tag, (d, c))
    saved_rel, saved_done = CP.PIN_REL, dict(CP._DONE)
    CP.PIN_REL, CP._DONE = os.path.join("gen-inhibit", "firmware", "no_such_pins.json"), {}
    try:
        DH.diag_dir()
        check("1 a pin gi_core_pin refuses is refused", False, "not refused")
    except DH.DiagHostError as e:
        check("1 a pin gi_core_pin refuses is refused, with its reason",
              "pinned shared/diag cannot be used" in str(e) and "no pin file" in str(e), e)
    finally:
        CP.PIN_REL, CP._DONE = saved_rel, saved_done


def part2():
    d = DH.diag_dir()
    exe = os.path.join(TMP, "mwt")
    r = cc([os.path.join(HERE, "misfit_wrap_test.c")] + DH.args(wrap=True)[1:], exe)
    check("2 misfit_wrap_test builds", r.returncode == 0, r.stderr)
    if r.returncode:
        return
    for case in ("fit", "misfit", "bad"):
        p = subprocess.run([exe, case], capture_output=True, text=True)
        bad = [ln for ln in p.stdout.splitlines() if ln.startswith("FAIL")]
        # "bad" leaves nothing untaken; each case takes what it makes
        check("2 %s: every check holds, exit 0" % case, p.returncode == 0 and not bad, (p.returncode, bad, p.stderr))
    p = subprocess.run([exe, "untaken"], capture_output=True, text=True)
    check("2 a record nobody takes: exit 3, the line on stderr",
          p.returncode == 3 and "!! DIAG MISFIT id=7FA count=1" in p.stderr and "not taken" in p.stderr,
          (p.returncode, p.stderr))


def core_copy(name, plant=False):
    d = os.path.join(TMP, name)
    os.makedirs(d)
    for f in glob.glob(os.path.join(DH.MAIN, "*.h")) + DH.core_sources() + [DH.TABLE_C]:
        shutil.copy(f, d)
    if plant:
        found = [(p, t) for p in DH.core_sources(d) for t in [open(p, encoding="utf-8").read()] if PLANT_FROM in t]
        if len(found) != 1 or found[0][1].count(PLANT_FROM) != 1:
            raise SystemExit("the plant's anchor is not in the core once: %r" % PLANT_FROM)
        p, t = found[0]
        open(p, "w", encoding="utf-8").write(t.replace(PLANT_FROM, PLANT_TO))
    return d


def runner(coredir, out, wrap=True):
    args = [os.path.join(HOST, "host_runner.c")] + DH.core_args(coredir)
    if wrap:
        args += DH.args(wrap=True, table_c=os.path.join(coredir, "gi_diag_table.c"))
    else:
        # the wrapper linked, its __real_ bound to the packer, but no --wrap: the core
        # calls diag_pack_message() itself and the wrapper never sees a call
        d = DH.diag_dir()
        args += [os.path.join(coredir, "gi_diag_table.c"), os.path.join(d, "diag_pack.c"),
                 "-I" + os.path.join(d, "include"), DH.WRAP_C, "-I" + HERE,
                 "-Wl,--defsym=__real_diag_pack_message=diag_pack_message"]
    return cc(args, out)


SCENARIO = "mode 0 3 500\nend 2000000\n"


def walk(trace, scn):
    inv = load("gi_invariants", os.path.join(HOST, "invariants.py"))
    c = inv.Checker("diag-host-test", scn)
    inv.walk(c, trace)
    return c.problems


def part3_4():
    scn = os.path.join(TMP, "s.scn")
    open(scn, "w").write(SCENARIO)
    for name, plant in (("clean", False), ("planted", True)):
        d = core_copy(name, plant)
        exe = os.path.join(TMP, "hr_" + name)
        r = runner(d, exe)
        check("3 %s copy: host_runner builds" % name, r.returncode == 0, r.stderr)
        if r.returncode:
            continue
        p = subprocess.run([exe], input=SCENARIO, capture_output=True, text=True)
        mis = [ln for ln in p.stdout.splitlines() if " !! DIAG " in ln]
        n7f3 = sum(1 for ln in p.stdout.splitlines() if " TX DIAG id=7F3 " in ln)
        probs = walk(p.stdout, scn)
        if plant:
            check("3 planted: a MISFIT line per 0x7F3, naming diag_reserved16 = 65536 (%d of %d)" % (len(mis), n7f3),
                  n7f3 > 0 and len(mis) == n7f3 and all("DIAG MISFIT id=7F3 count=1" in m and
                                                        "first=diag_reserved16 raw=65536" in m for m in mis),
                  (mis[:2], n7f3))
            check("3 planted: invariants.py fails the trace on it",
                  any("12.3 item 2" in x for x in probs), probs[:3])
            check("3 planted: the runner's exit is 0 (the trace, not the exit, carries it)", p.returncode == 0,
                  p.returncode)
        else:
            check("3 clean copy: no MISFIT line, exit 0, %d 0x7F3 sent" % n7f3,
                  not mis and p.returncode == 0 and n7f3 > 0, (mis[:2], p.returncode, p.stderr[-200:]))
            check("3 clean copy: invariants.py passes it", not probs, probs[:3])
    d = os.path.join(TMP, "clean")
    exe = os.path.join(TMP, "hr_unwrapped")
    r = runner(d, exe, wrap=False)
    check("4 host_runner without --wrap builds", r.returncode == 0, r.stderr)
    if r.returncode == 0:
        p = subprocess.run([exe], input=SCENARIO, capture_output=True, text=True)
        check("4 without --wrap: DIAG PACKER NOT WRAPPED, exit 2",
              p.returncode == 2 and "DIAG PACKER NOT WRAPPED" in p.stdout, (p.returncode, p.stdout[-300:]))
        check("4 without --wrap: invariants.py fails the trace on it",
              any("PACKER NOT WRAPPED" in x for x in walk(p.stdout, scn)))


def part5():
    reached, todo = set(), ["gen_inhibit_core.c"]
    while todo:
        n = todo.pop()
        if n in reached or not os.path.isfile(os.path.join(DH.MAIN, n)):
            continue
        reached.add(n)
        with open(os.path.join(DH.MAIN, n), encoding="utf-8") as f:
            todo += re.findall(r'^\s*#include "([^"]+)"', f.read(), re.M)
        todo.append(os.path.splitext(n)[0] + ".c")       # a layer's header brings its source
    reached -= {"gi_diag_table.h", "gi_diag_table.c"}
    # the engine monitor module's, which the core's headers include only in its images (spec 1 goal 2)
    reached = {n for n in reached if not n.startswith("gi_engmon")}
    check("5 CORE_C and CORE_H are the files the core's #includes reach (%d)" % len(reached),
          len(reached) > 2 and reached == set(DH.CORE_C + DH.CORE_H), sorted(reached ^ set(DH.CORE_C + DH.CORE_H)))
    tool = [sys.executable, "-B", os.path.join(HERE, "diag_host.py"), "core"]
    r = subprocess.run(tool + ["firmware/main"], cwd=DH.PROJECT, capture_output=True, text=True)
    check("5 `core firmware/main` prints each source under that folder", r.returncode == 0
          and r.stdout.split() == ["firmware/main/" + f for f in DH.CORE_C], (r.returncode, r.stdout, r.stderr))
    a = DH.core_args()
    check("5 core_args(): every source, and no flag for this core", a == ["-I" + DH.MAIN] + DH.core_sources(), a)
    for gone in ("gi_intercept.c", "gi_types.h", "gen_inhibit_core.c", "gen_inhibit_core.h"):
        d = core_copy("no_" + gone)
        os.remove(os.path.join(d, gone))
        r = subprocess.run(tool + [d], capture_output=True, text=True)
        check("5 a core without %s: exit 2, naming it, nothing printed" % gone,
              r.returncode == 2 and not r.stdout.strip() and "no " + gone in r.stderr, (r.returncode, r.stdout, r.stderr))
        try:
            DH.core_text(d)
            check("5 ... and its text is refused", False, "not refused")
        except DH.DiagHostError:
            check("5 ... and its text is refused", True)
    # the last core before the split (53a40d85), from git
    d = os.path.join(TMP, "before")
    os.makedirs(d)
    for f in ("gen_inhibit_core.c", "gen_inhibit_core.h"):
        r = subprocess.run(["git", "-C", DH.WORKTREE, "show", "53a40d85:gen-inhibit/firmware/main/" + f], capture_output=True)
        open(os.path.join(d, f), "wb").write(r.stdout)
    a = DH.core_args(d)
    check("5 a core from before the split: its one source and -DGI_FLAT_STATE",
          a == ["-I" + d, os.path.join(d, "gen_inhibit_core.c"), "-DGI_FLAT_STATE"], a)


def main():
    gi_paths.remove_tree(TMP)
    os.makedirs(TMP)
    try:
        part1()
        part2()
        part3_4()
        part5()
    finally:
        gi_paths.remove_tree(TMP)
        parent = os.path.dirname(TMP)
        if os.path.isdir(parent) and not os.listdir(parent):
            os.rmdir(parent)
    print("\n=== %s ===" % ("PASS" if not FAILS else "FAIL: %d" % len(FAILS)))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
