#!/usr/bin/env python3
"""twai_port's build-switch table (shared/tools R20; SPEC T20), on the host.

    python3.13 -B shared/twai_port/test/test_switch_rows.py [--cc gcc] [--can-fail]
        [--image-on ELF --image-off ELF [--bin-on BIN --bin-off BIN] [--row NAME]]

Checks, each as R20's release check would judge the table:

  1. names: the names R20's scanner (this checkout's shared/tools
     vtrux_checks.switches) finds in the component's release-build files (its
     C files and CMakeLists.txt; test/, test_app/, unit/ and probe_analysis/
     left out) are the table's names: none unlisted, none stale;
  2. form: the table reads with the scanner's own reader;
  3. refusals, for the test-only rows HOST names: every name in the row's
     elf_symbols_absent rules is defined in the row's sources compiled for the
     host with the switch set to 1, and in none compiled without it. A row with
     a build for each chip (T23's) is judged on each one. The other test-only
     rows are printed as not judged here;
  4. with --image-on and --image-off, one test-only row's refusal on two
     linked images, one built with the switch and one without: --row names
     the row (default TWAI_PORT_FORCE_FALLBACK). Each of the row's rules,
     judged by the scanner's own judge_rule() (symbols from the scanner's ELF
     reader), must refuse the first image and pass the second (R20: each row
     shown failing with the switch and passing without it). The linker may
     drop a name from an image, so a symbols rule fails on one listed name
     defined. A bin_strings_absent rule reads the images' .bin files,
     --bin-on and --bin-off (since 2026-12-04, gen-inhibit tester: the C3
     images of both rows).

--can-fail runs checks 1 and 3 on broken tables (a stale row added; and, for
each row HOST names, the row removed, a refusal name that is not the switch's, a
refusal name defined nowhere) and on objects of one build that lack a name, and
passes only if each is refused. With images, it also runs check
4 on the images swapped and on the image without the switch given for both,
and passes only if every rule is refused.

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
# The test-only rows judged on the host, and the builds that define their names:
# each entry is one build's sources, and every build is judged on its own.
HOST = {"TWAI_PORT_FORCE_FALLBACK": [["twai_port.c"]],
        "TWAI_PORT_ABORT_IN_ARBITRATION": [["twai_port_ll_esp32c3.c", "twai_port.c"],
                                           ["twai_port_ll_esp32s3.c", "twai_port.c"]]}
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
        for build in syms[name]:
            for s in names:
                if s not in build["on"]:
                    errs.append("%s: %s not defined with the switch on (%s)" % (name, s, build["sources"]))
                if s in build["off"]:
                    errs.append("%s: %s defined with the switch off (%s)" % (name, s, build["sources"]))
    return errs


def judge(table, found, syms):
    return check_names(table, found) + check_refusals(table, syms)


def image_outputs(elf, binf):
    """What the scanner's judge_rule() reads from one linked image: the ELF's defined
    symbols (the scanner's own ELF reader) and, when given, the .bin's bytes."""
    with open(elf, "rb") as f:
        out = {"elf_symbols": S.elf_defined_symbols(f.read())}
    if binf:
        with open(binf, "rb") as f:
            out["image"] = f.read()
    return out


def check_images(table, row_name, on, off, quiet=False):
    """Each refusal rule of row_name, judged as R20's release check judges it, must fail
    on the image built with the switch (on) and pass on the one built without it (off).
    on and off are image_outputs(). A bin_strings_absent rule needs both .bin files."""
    errs = []
    row = table["build_switches"].get(row_name)
    if row is None or row.get("class") != "test-only" or not row.get("refusal"):
        return ["%s: no test-only row with a refusal" % row_name]
    for i, rule in enumerate(row["refusal"]):
        (key, _v), = rule.items()
        if key == "bin_strings_absent" and ("image" not in on or "image" not in off):
            errs.append("%s rule %d (%s): needs --bin-on and --bin-off" % (row_name, i, key))
            continue
        ok_on, detail_on = S.judge_rule(rule, on)
        ok_off, detail_off = S.judge_rule(rule, off)
        if not quiet:
            print("%s rule %d (%s): with the switch %s (%s); without it %s (%s)" % (
                row_name, i, key, "passes" if ok_on else "refuses", detail_on,
                "passes" if ok_off else "refuses", detail_off))
        if ok_on:
            errs.append("%s rule %d (%s): the image built with the switch passes it" % (row_name, i, key))
        if not ok_off:
            errs.append("%s rule %d (%s): the image built without the switch fails it (%s)" % (
                row_name, i, key, detail_off))
    return errs


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--cc", default=os.environ.get("CC", "gcc"))
    ap.add_argument("--can-fail", action="store_true")
    ap.add_argument("--image-on", help="an ELF built with the --row switch")
    ap.add_argument("--image-off", help="an ELF built without it")
    ap.add_argument("--bin-on", help="the .bin of --image-on (for a bin_strings_absent rule)")
    ap.add_argument("--bin-off", help="the .bin of --image-off")
    ap.add_argument("--row", default=IMAGE_ROW, help="the test-only row the images judge (default %s)" % IMAGE_ROW)
    a = ap.parse_args(argv)
    if bool(a.image_on) != bool(a.image_off):
        ap.error("--image-on and --image-off go together")
    if bool(a.bin_on) != bool(a.bin_off) or (a.bin_on and not a.image_on):
        ap.error("--bin-on and --bin-off go together, with --image-on and --image-off")
    out = os.path.join(RUNS, "%s_%d" % (time.strftime("%Y%m%dT%H%M%S"), os.getpid()))
    os.makedirs(out)
    try:
        S.read_table(COMP, "twai_port", shared=True)
        with open(os.path.join(COMP, "vtrux_checks.json"), encoding="utf-8") as f:
            table = json.load(f)
        found = scanned()
        syms = {n: [{"sources": " ".join(src), "off": compiled(a.cc, out, src, [], "off"),
                     "on": compiled(a.cc, out, src, [n], "on")} for src in builds]
                for n, builds in HOST.items()}
        errs = judge(table, found, syms)
        images = None
        if a.image_on:
            images = (image_outputs(a.image_on, a.bin_on), image_outputs(a.image_off, a.bin_off))
            errs += check_images(table, a.row, *images)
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
        rc = can_fail(table, found, syms)
        if images:
            rc = max(rc, can_fail_images(table, a.row, *images))
        return rc
    finally:
        remove_tree(out)


def can_fail(table, found, syms):
    ok = True
    cases = []
    port = {"twai_port_setup", "twai_port_status", "twai_port_send"}

    def broken(label, edit):
        t = copy.deepcopy(table)
        edit(t)
        cases.append((label, t, syms))

    def rule(t, row):
        return t["build_switches"][row]["refusal"][0]["elf_symbols_absent"]

    broken("a stale row", lambda t: t["build_switches"].update(
        {"TWAI_PORT_FORCE_NOTHING": {"class": "not a switch", "reason": "x", "kind": "computed value"}}))
    for row in sorted(HOST):
        other = sorted(port.intersection(*(b["off"] for b in syms[row])))
        if not other:
            print("can-fail: no function of the port found defined with %s off" % row)
            return 1
        broken("%s: the row removed" % row, lambda t: t["build_switches"].pop(row))
        broken("%s: a refusal name not the switch's" % row, lambda t: rule(t, row).append(other[0]))
        broken("%s: a refusal name defined nowhere" % row, lambda t: rule(t, row).append("twai_port_no_such_name"))
        # one build alone without a name: the other builds must not hide it
        for i in range(len(syms[row])):
            s = copy.deepcopy(syms)
            s[row][i]["on"].discard(rule(table, row)[-1])
            cases.append(("%s: a name missing from %s" % (row, s[row][i]["sources"]), table, s))
    for label, t, s in cases:
        caught = bool(judge(t, found, s))
        print("can-fail %s: %s" % (label, "refused" if caught else "NOT REFUSED"))
        ok = ok and caught
    print("can-fail: %s" % ("every broken table refused" if ok else "NOT ALL REFUSED"))
    return 0 if ok else 1


def can_fail_images(table, row_name, on, off):
    """The image check on two broken inputs, each of which it must refuse: the images
    swapped (every rule then passes with the switch and fails without it), and the
    image built without the switch given for both."""
    rules = len(table["build_switches"][row_name]["refusal"])
    swapped = check_images(table, row_name, off, on, quiet=True)
    same = check_images(table, row_name, off, off, quiet=True)
    ok_swapped = len(swapped) == 2 * rules
    ok_same = len(same) == rules
    print("can-fail images swapped: %d of %d rule judgements refused -> %s" % (
        len(swapped), 2 * rules, "refused" if ok_swapped else "NOT REFUSED"))
    print("can-fail the off image for both: %d of %d rules refused -> %s" % (
        len(same), rules, "refused" if ok_same else "NOT REFUSED"))
    return 0 if ok_swapped and ok_same else 1


if __name__ == "__main__":
    sys.exit(main())
