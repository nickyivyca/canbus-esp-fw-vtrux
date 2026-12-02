#!/usr/bin/env python3
"""The build-switch tables of mcp2515_port and can_port (shared/tools R20; SPEC M14), on the host.

    python3.13 -B shared/mcp2515_port/test/test_switch_rows.py [--cc gcc] [--can-fail]

Three checks, each as R20's release check would judge the table:

  1. names: the names R20's scanner (this checkout's shared/tools
     vtrux_checks.switches) finds in each component's release-build files
     (its C files and CMakeLists.txt, test/, test_app/ and unit/ left out) are
     the table's names: none unlisted, none stale;
  2. form: the table reads with the scanner's own reader;
  3. refusals: every name in an elf_symbols_absent row of a test-only switch
     is defined in mcp2515_port.c's object compiled for the host with the
     switch set to 1, and in none compiled without it. The release check
     judges a linked image; this shows the names are the switch's own and
     can fail, not that an image keeps them (an image's check is a bench
     build's, once a project adopts the port).

--can-fail runs the same checks on broken tables (a row removed, a stale row
added, a refusal name that is not the switch's, a refusal name defined with
the switch off) and passes only if each is refused.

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
RUNS = os.path.join(ROOT, "scratch", "mcp2515_switch_rows")
sys.path.insert(0, os.path.join(SHARED, "tools"))
from vtrux_checks import switches as S  # noqa: E402

SKIP = ("unit", "test", "test_app", "probe_analysis")
INC = [os.path.join(HERE, "host"), HERE, os.path.join(SHARED, "twai_port", "test", "include"),
       os.path.join(COMP, "include"), COMP, os.path.join(SHARED, "can_port", "include")]


def remove_tree(path):
    def again(func, p, exc):
        os.chmod(p, stat.S_IWRITE)
        func(p)
    try:
        shutil.rmtree(path, onerror=again)
    except OSError as e:
        print("could not remove %s: %s" % (path, e))


def release_files(comp):
    c, cm = {}, {}
    d = os.path.join(SHARED, comp)
    for root, dirs, files in os.walk(d):
        if os.path.relpath(root, d).split(os.sep)[0] in SKIP:
            continue
        for f in files:
            p = os.path.join(root, f)
            r = os.path.relpath(p, d)
            if f.endswith((".c", ".h")):
                c[r] = open(p, encoding="utf-8").read()
            elif f == "CMakeLists.txt" or f.endswith(".cmake"):
                cm[r] = open(p, encoding="utf-8").read()
    return c, cm


def scanned(comp):
    c, cm = release_files(comp)
    pats = subprocess.run(["cmake", "--help-variable-list"], capture_output=True, text=True).stdout.splitlines()
    if not pats:
        raise SystemExit("cmake --help-variable-list gave nothing")
    return set(S.found_symbols(c, cm, S.builtin_matcher(pats, S.project_names(cm.values()))))


def check_names(comp, table, found):
    errs = []
    names = set(table["build_switches"])
    for n in sorted(found - names):
        errs.append("%s: %s tested and not in the table" % (comp, n))
    for n in sorted(names - found):
        errs.append("%s: %s in the table and tested nowhere (stale)" % (comp, n))
    return errs


def defined(cc, out, defines, tag):
    obj = os.path.join(out, "port_%s.o" % tag)
    cmd = [cc, "-std=c11", "-O1", "-w", "-c", "-o", obj] + ["-I" + i for i in INC] + \
          ["-D%s=1" % d for d in defines] + [os.path.join(COMP, "mcp2515_port.c")]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        raise SystemExit("compile failed: %s\n%s" % (" ".join(cmd), r.stderr))
    nm = subprocess.run(["nm", "--defined-only", obj], capture_output=True, text=True, check=True).stdout
    return {line.split()[-1] for line in nm.splitlines() if line.strip()}


def check_refusals(table, syms):
    errs = []
    for name, row in sorted(table["build_switches"].items()):
        if row["class"] != "test-only":
            continue
        for rule in row["refusal"]:
            for s in rule.get("elf_symbols_absent", []):
                if s not in syms[name]:
                    errs.append("%s: %s not defined with the switch on" % (name, s))
                if s in syms[None]:
                    errs.append("%s: %s defined with the switch off" % (name, s))
    return errs


def judge(tables, found, syms):
    errs = []
    for comp, table in tables.items():
        errs += check_names(comp, table, found[comp])
    errs += check_refusals(tables["mcp2515_port"], syms)
    return errs


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--cc", default=os.environ.get("CC", "gcc"))
    ap.add_argument("--can-fail", action="store_true")
    a = ap.parse_args(argv)
    out = os.path.join(RUNS, "%s_%d" % (time.strftime("%Y%m%dT%H%M%S"), os.getpid()))
    os.makedirs(out)
    try:
        tables, found = {}, {}
        for comp in ("mcp2515_port", "can_port"):
            S.read_table(os.path.join(SHARED, comp), comp)
            with open(os.path.join(SHARED, comp, "vtrux_checks.json"), encoding="utf-8") as f:
                tables[comp] = json.load(f)
            found[comp] = scanned(comp)
        switches = [n for n, r in tables["mcp2515_port"]["build_switches"].items() if r["class"] == "test-only"]
        syms = {None: defined(a.cc, out, [], "off")}
        for n in switches:
            syms[n] = defined(a.cc, out, [n], n)
        errs = judge(tables, found, syms)
        for e in errs:
            print("FAIL " + e)
        print("switch rows: %d names in mcp2515_port, %d in can_port, %d test-only rows: %s" % (
            len(found["mcp2515_port"]), len(found["can_port"]), len(switches), "FAIL" if errs else "ok"))
        if errs or not a.can_fail:
            return 1 if errs else 0
        return can_fail(tables, found, syms, switches)
    finally:
        remove_tree(out)


def can_fail(tables, found, syms, switches):
    ok = True
    cases = []

    def broken(label, edit):
        t = copy.deepcopy(tables)
        edit(t)
        cases.append((label, t, syms))

    broken("a row removed (mcp2515_port)", lambda t: t["mcp2515_port"]["build_switches"].pop("SOC_GPIO_PIN_COUNT"))
    broken("a row removed (can_port)", lambda t: t["can_port"]["build_switches"].pop("CAN_PORT_HAVE_MCP2515_PORT"))
    broken("a stale row", lambda t: t["mcp2515_port"]["build_switches"].update(
        {"STOP_SUPPORTED": {"class": "not a switch", "reason": "x", "kind": "computed value"}}))
    broken("a refusal name not the switch's", lambda t: t["mcp2515_port"]["build_switches"][switches[0]][
        "refusal"][0]["elf_symbols_absent"].append("mcp2515_port_status"))
    broken("the other switch's name", lambda t: t["mcp2515_port"]["build_switches"][switches[0]][
        "refusal"][0]["elf_symbols_absent"].append(
            t["mcp2515_port"]["build_switches"][switches[1]]["refusal"][0]["elf_symbols_absent"][0]))
    for label, t, sy in cases:
        caught = bool(judge(t, found, sy))
        print("can-fail %-36s %s" % (label, "refused" if caught else "NOT REFUSED"))
        ok = ok and caught
    print("can-fail: %s" % ("every broken table refused" if ok else "NOT ALL REFUSED"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
