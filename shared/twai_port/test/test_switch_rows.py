#!/usr/bin/env python3
"""twai_port's build-switch table (shared/tools R20; SPEC T20), on the host.

    python3.13 -B shared/twai_port/test/test_switch_rows.py [--cc gcc] [--can-fail]
        [--image-on ELF --image-off ELF]

Checks, each as R20's release check would judge the table:

  1. names: the names R20's scanner (this checkout's shared/tools
     vtrux_checks.switches) finds in the component's release-build files (its
     C files and CMakeLists.txt; test/, test_app/, unit/ and probe_analysis/
     left out) are the table's names: none unlisted, none stale;
  2. form: the table reads with the scanner's own reader;
  3. refusals, for the test-only rows HOST names: every name in the row's
     elf_symbols_absent rules is defined in the row's sources compiled for the
     host with the switch set to 1, and in none compiled without it. The other
     test-only rows are printed as not judged here;
  4. with --image-on and --image-off, TWAI_PORT_FORCE_FALLBACK's refusal on
     two linked images, one built with the switch and one without: the row
     must refuse the first (a listed name defined) and pass the second (none
     defined). The linker may drop a name from an image, so the first needs
     only one.

--can-fail runs checks 1 and 3 on broken tables (the row removed, a stale row
added, a refusal name that is not the switch's, a refusal name defined
nowhere) and passes only if each is refused.

Objects go to a folder of this run's own under the worktree's scratch/,
removed when it ends.
"""
import argparse
import copy
import json
import os
import shutil
import stat
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
COMP = os.path.dirname(HERE)
SHARED = os.path.dirname(COMP)
ROOT = os.path.dirname(SHARED)
RUNS = os.path.join(ROOT, "scratch", "twai_port_switch_rows")
sys.path.insert(0, os.path.join(SHARED, "tools"))
from vtrux_checks import switches as S  # noqa: E402

SKIP = ("unit", "test", "test_app", "probe_analysis")
INC = [os.path.join(HERE, "include"), os.path.join(HERE, "host"), HERE, os.path.join(COMP, "include"),
       os.path.join(SHARED, "can_port", "include")]
# The test-only rows judged on the host, and the sources that define their names.
HOST = {"TWAI_PORT_FORCE_FALLBACK": ["twai_port.c"]}
IMAGE_ROW = "TWAI_PORT_FORCE_FALLBACK"


def remove_tree(path):
    def again(func, p, exc):
        os.chmod(p, stat.S_IWRITE)
        func(p)
    try:
        shutil.rmtree(path, onerror=again)
    except OSError as e:
        print("could not remove %s: %s" % (path, e))


def release_files():
    c, cm = {}, {}
    for root, dirs, files in os.walk(COMP):
        if os.path.relpath(root, COMP).split(os.sep)[0] in SKIP:
            continue
        for f in files:
            p = os.path.join(root, f)
            r = os.path.relpath(p, COMP)
            if f.endswith((".c", ".h")):
                c[r] = open(p, encoding="utf-8").read()
            elif f == "CMakeLists.txt" or f.endswith(".cmake"):
                cm[r] = open(p, encoding="utf-8").read()
    return c, cm


def scanned():
    c, cm = release_files()
    pats = subprocess.run(["cmake", "--help-variable-list"], capture_output=True, text=True).stdout.splitlines()
    if not pats:
        raise SystemExit("cmake --help-variable-list gave nothing")
    return set(S.found_symbols(c, cm, S.builtin_matcher(pats, S.project_names(cm.values()))))


def check_names(table, found):
    errs = []
    names = set(table["build_switches"])
    for n in sorted(found - names):
        errs.append("%s tested and not in the table" % n)
    for n in sorted(names - found):
        errs.append("%s in the table and tested nowhere (stale)" % n)
    return errs


def defined_in(path):
    nm = subprocess.run(["nm", "--defined-only", path], capture_output=True, text=True)
    if nm.returncode:
        raise SystemExit("nm failed on %s: %s" % (path, nm.stderr.strip()))
    return {line.split()[-1] for line in nm.stdout.splitlines() if line.strip()}


def compiled(cc, out, sources, defines, tag):
    syms = set()
    for src in sources:
        obj = os.path.join(out, "%s_%s.o" % (os.path.splitext(src)[0], tag))
        cmd = [cc, "-std=c11", "-O1", "-w", "-c", "-o", obj] + ["-I" + i for i in INC] + \
              ["-D%s=1" % d for d in defines] + [os.path.join(COMP, src)]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode:
            raise SystemExit("compile failed: %s\n%s" % (" ".join(cmd), r.stderr))
        syms |= defined_in(obj)
    return syms


def listed(row):
    return [s for rule in row.get("refusal", []) for s in rule.get("elf_symbols_absent", [])]


def check_refusals(table, syms):
    errs = []
    for name in sorted(HOST):
        row = table["build_switches"].get(name)
        if row is None or row.get("class") != "test-only":
            errs.append("%s: no test-only row" % name)
            continue
        names = listed(row)
        if not names:
            errs.append("%s: no elf_symbols_absent rule" % name)
        for s in names:
            if s not in syms[name]["on"]:
                errs.append("%s: %s not defined with the switch on" % (name, s))
            if s in syms[name]["off"]:
                errs.append("%s: %s defined with the switch off" % (name, s))
    return errs


def judge(table, found, syms):
    return check_names(table, found) + check_refusals(table, syms)


def check_images(table, on_elf, off_elf):
    errs = []
    names = listed(table["build_switches"].get(IMAGE_ROW, {}))
    on, off = defined_in(on_elf), defined_in(off_elf)
    hit_on = sorted(set(names) & on)
    hit_off = sorted(set(names) & off)
    print("image with the switch: %s defined (%s)" % (len(hit_on), ", ".join(hit_on) or "none"))
    print("image without it: %s defined (%s)" % (len(hit_off), ", ".join(hit_off) or "none"))
    if not hit_on:
        errs.append("%s: the image built with the switch passes the refusal (no listed name defined)" % IMAGE_ROW)
    if hit_off:
        errs.append("%s: the image built without the switch fails the refusal (%s)" % (IMAGE_ROW, ", ".join(hit_off)))
    return errs


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--cc", default=os.environ.get("CC", "gcc"))
    ap.add_argument("--can-fail", action="store_true")
    ap.add_argument("--image-on", help="an ELF built with TWAI_PORT_FORCE_FALLBACK")
    ap.add_argument("--image-off", help="an ELF built without it")
    a = ap.parse_args(argv)
    if bool(a.image_on) != bool(a.image_off):
        ap.error("--image-on and --image-off go together")
    out = os.path.join(RUNS, "%s_%d" % (time.strftime("%Y%m%dT%H%M%S"), os.getpid()))
    os.makedirs(out)
    try:
        S.read_table(COMP, "twai_port", shared=True)
        with open(os.path.join(COMP, "vtrux_checks.json"), encoding="utf-8") as f:
            table = json.load(f)
        found = scanned()
        syms = {n: {"off": compiled(a.cc, out, src, [], "off"), "on": compiled(a.cc, out, src, [n], "on")}
                for n, src in HOST.items()}
        errs = judge(table, found, syms)
        if a.image_on:
            errs += check_images(table, a.image_on, a.image_off)
        others = sorted(n for n, r in table["build_switches"].items()
                        if r.get("class") == "test-only" and n not in HOST)
        for n in others:
            print("not judged on the host: %s" % n)
        for e in errs:
            print("FAIL " + e)
        print("switch rows: %d names in twai_port, %d test-only rows judged on the host%s: %s" % (
            len(found), len(HOST), ", images judged" if a.image_on else "", "FAIL" if errs else "ok"))
        if errs or not a.can_fail:
            return 1 if errs else 0
        return can_fail(table, found, syms)
    finally:
        remove_tree(out)


def can_fail(table, found, syms):
    ok = True
    cases = []
    other = sorted(syms[IMAGE_ROW]["off"] & {"twai_port_setup", "twai_port_status", "twai_port_send"})
    if not other:
        print("can-fail: no function of the port found defined with the switch off")
        return 1

    def broken(label, edit):
        t = copy.deepcopy(table)
        edit(t)
        cases.append((label, t))

    def rule(t):
        return t["build_switches"][IMAGE_ROW]["refusal"][0]["elf_symbols_absent"]

    broken("the row removed", lambda t: t["build_switches"].pop(IMAGE_ROW))
    broken("a stale row", lambda t: t["build_switches"].update(
        {"TWAI_PORT_FORCE_NOTHING": {"class": "not a switch", "reason": "x", "kind": "computed value"}}))
    broken("a refusal name not the switch's", lambda t: rule(t).append(other[0]))
    broken("a refusal name defined nowhere", lambda t: rule(t).append("twai_port_force_fallbacks"))
    for label, t in cases:
        caught = bool(judge(t, found, syms))
        print("can-fail %-34s %s" % (label, "refused" if caught else "NOT REFUSED"))
        ok = ok and caught
    print("can-fail: %s" % ("every broken table refused" if ok else "NOT ALL REFUSED"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
