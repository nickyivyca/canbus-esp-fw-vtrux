#!/usr/bin/env python3
"""Tests that refusal_pairs_runs.py and the bench builds' variants (firmware/vtrux_build.json
since port stage (b), 2026-11-28; baseline_builds.ps1's table before) have an image for
every switch the 12.3 refusal proof needs one for (known anomaly 8, gen-inhibit tester,
2026-10-30).

    py -3.14 gen-inhibit/tools/bench/test_refusal_pairs_runs.py

The switches are the test-only and stock-feature entries of the project's table
(firmware/vtrux_checks.json) and of each pinned shared component's, read from the
read-only checkout of the version firmware/main/idf_component.yml pins it at
(../shared-<version>/<path>/ beside the worktree). Every one needs an entry in
refusal_pairs_runs.ON, and every name in ON and CONTROL a variant in vtrux_build.json
that sets its switch (a CONTROL build must leave it off). Until this test, the pinned
vtrux/wican table's WICAN_SLCAN_COMMANDS had neither, and nothing said so until a
post-port refusal-pair run failed on it.

Since 2026-12-04 (twai_port pinned at 2026.12.04.4, its C3 variants s3probe and
forcefb) it also checks that every switch to prove has an entry in
test/build_checks/test_refusal_pairs.py's ROWS, which that proof otherwise refuses
only on real images.

Each check is also run on a broken input, which it must fail: a check that cannot
fail is not a check.
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import refusal_pairs_runs as RP                                   # noqa: E402

PROJECT = os.path.dirname(os.path.dirname(HERE))                  # gen-inhibit/
WORKTREE = os.path.dirname(PROJECT)
MANIFEST = os.path.join(PROJECT, "firmware", "main", "idf_component.yml")
VARIANTS = os.path.join(PROJECT, "firmware", "vtrux_build.json")
REFUSED = ("test-only", "stock feature off in this product")


def pins(text):
    """{component: (path, version)} from an idf_component.yml's vtrux/* dependencies."""
    out, name = {}, None
    for ln in text.splitlines():
        m = re.match(r"^  (vtrux/[\w.-]+):\s*$", ln)
        if m:
            name = m.group(1)
            out[name] = [None, None]
            continue
        if re.match(r"^  \S", ln):
            name = None
        m = re.match(r"""^\s{4}(path|version):\s*["']?([^"'\s#]+)""", ln)
        if name and m:
            out[name][0 if m.group(1) == "path" else 1] = m.group(2)
    return {n: tuple(v) for n, v in out.items()}


def refused(path):
    """The test-only and stock-feature switches of the table at path."""
    with open(path, encoding="utf-8") as fh:
        sw = json.load(fh).get("build_switches", {})
    return {s for s, e in sw.items() if e.get("class") in REFUSED}


def tables():
    """([(label, table path)], [problems]): the project's table, then each pinned
    component's that has one."""
    out = [("the project's table", os.path.join(PROJECT, "firmware", "vtrux_checks.json"))]
    problems = []
    for name, (path, version) in sorted(pins(open(MANIFEST, encoding="utf-8").read()).items()):
        if not path or not version:
            problems.append("%s: no path or version in %s" % (name, MANIFEST))
            continue
        folder = os.path.join(os.path.dirname(WORKTREE), "shared-%s" % version, path)
        if not os.path.isdir(folder):
            problems.append("%s: no checkout at %s" % (name, folder))
            continue
        t = os.path.join(folder, "vtrux_checks.json")
        if os.path.isfile(t):
            out.append(("%s's table" % name, t))
    return out, problems


def builds(text):
    """{name: [flags]} from firmware/vtrux_build.json's variants, each flag -D<name>=<value>
    (the bench builds' list since port stage (b), 2026-11-28; baseline_builds.ps1's $defs
    before)."""
    return {n: ["-D%s=%s" % kv for kv in opts.items()] for n, opts in json.loads(text)["variants"].items()}


def sets(flags, sw):
    return any(re.fullmatch(r"-D%s=(ON|1)" % re.escape(sw), f) for f in flags)


def missing_on(switches, on):
    return sorted(s for s in switches if s not in on)


def pairs_rows():
    """A copy of this worktree's test/build_checks/test_refusal_pairs.py ROWS (switch ->
    row function, rows, named)."""
    sys.path.insert(0, os.path.join(PROJECT, "test", "build_checks"))
    import test_refusal_pairs as TP
    return dict(TP.ROWS)


def bad_pro(pro, on, defs):
    """What is wrong with PRO, the Pro's own variants of the images ON names: each must be the
    named build for the Pro (GI_ONE_CORE beside it is allowed: twai_port T22's probe), and every
    pro_ build that sets a switch of ON's, and not one core, must be used. The proof compares images
    without the engine monitor, so a build with it (pro_engmon_*, the bench's, 2026-12-31) need not be
    used, but only if the same build without it is."""
    bad, board, module = [], "-DGI_BOARD=wican_pro", "-DGI_ENGINE_MONITOR=1"
    for n, p in sorted(pro.items()):
        want = set(defs.get(n, ["no build %r" % n])) | {board}
        got = set(defs.get(p, [])) - {"-DGI_ONE_CORE=1"}
        if got != want:
            bad.append("PRO %s: build %r has %s, not %s" % (n, p, sorted(got), sorted(want)))
    used = set(pro.values()) | set(on.values())
    proven = [set(defs[n]) for n in used if n in defs]
    for n, flags in sorted(defs.items()):
        if module in flags and set(flags) - {module} in proven:
            continue
        if n.startswith("pro_") and "-DGI_ONE_CORE=1" not in flags and n not in used and any(sets(flags, s) for s in on):
            bad.append("build %r sets a switch to prove and PRO does not name it" % n)
    return bad


def bad_builds(on, control, defs):
    """What is wrong with ON and CONTROL against baseline_builds.ps1's builds."""
    bad = []
    for sw, n in sorted(on.items()):
        if n not in defs:
            bad.append("ON %s: no build %r" % (sw, n))
        elif not sets(defs[n], sw):
            bad.append("ON %s: build %r does not set it" % (sw, n))
    for sw, n in sorted(control.items()):
        if n not in defs:
            bad.append("CONTROL %s: no build %r" % (sw, n))
        elif sets(defs[n], sw):
            bad.append("CONTROL %s: build %r sets it" % (sw, n))
    if "man" not in defs or defs["man"]:
        bad.append("no plain 'man' build (the OFF image)")
    return bad


def main():
    checks = []
    tabs, problems = tables()
    checks.append(("every pinned shared component has a checkout", not problems, problems))
    checks.append(("vtrux/wican's table is among them", any("vtrux/wican's" in l for l, _p in tabs),
                   [l for l, _p in tabs]))
    switches = set()
    for label, t in tabs:
        switches |= refused(t)
    checks.append(("WICAN_SLCAN_COMMANDS is a switch to prove", "WICAN_SLCAN_COMMANDS" in switches,
                   sorted(switches)))
    gone = missing_on(switches, RP.ON)
    checks.append(("every test-only switch and stock feature has an ON image name", not gone, gone))
    stale = sorted(set(RP.ON) - switches)
    checks.append(("no ON entry for a switch no table lists", not stale, stale))
    defs = builds(open(VARIANTS, encoding="utf-8").read())
    checks.append(("the variants file was read (fslcan sets -DWICAN_SLCAN_COMMANDS=ON)",
                   defs.get("fslcan") == ["-DWICAN_SLCAN_COMMANDS=ON"], defs.get("fslcan")))
    bad = bad_builds(RP.ON, RP.CONTROL, defs)
    checks.append(("every ON and CONTROL name is a firmware/vtrux_build.json variant that sets (or leaves "
                   "off) its switch", not bad, bad))
    # the same checks on broken inputs, each of which must fail
    on = dict(RP.ON)
    on.pop("WICAN_SLCAN_COMMANDS", None)
    checks.append(("broken: ON without SLCAN is caught", missing_on(switches, on) == ["WICAN_SLCAN_COMMANDS"],
                   missing_on(switches, on)))
    d2 = dict(defs)
    d2.pop(RP.ON.get("WICAN_SLCAN_COMMANDS", "fslcan"), None)
    checks.append(("broken: no SLCAN build is caught", any("WICAN_SLCAN_COMMANDS" in b for b in
                                                           bad_builds(RP.ON, RP.CONTROL, d2)), ""))
    d3 = dict(defs, fslcan=["-DWICAN_FEATURE_MQTT=ON"])
    checks.append(("broken: an SLCAN build that sets another switch is caught",
                   any("does not set it" in b for b in bad_builds(RP.ON, RP.CONTROL, d3)), ""))
    d4 = dict(defs, fmqttelm=defs.get("fmqttelm", []) + ["-DWICAN_FEATURE_AUTOPID=ON"])
    checks.append(("broken: a CONTROL build that sets its switch is caught",
                   any("CONTROL" in b for b in bad_builds(RP.ON, RP.CONTROL, d4)), ""))
    # twai_port's two C3 switches (pin 2026.12.04.4, 2026-12-04), and test_refusal_pairs.py's
    # ROWS: a switch missing there fails the 12.3 proof on real images only
    checks.append(("TWAI_PORT_S3_PROBE and TWAI_PORT_FORCE_FALLBACK are switches to prove",
                   {"TWAI_PORT_S3_PROBE", "TWAI_PORT_FORCE_FALLBACK"} <= switches, sorted(switches)))
    on = dict(RP.ON)
    on.pop("TWAI_PORT_FORCE_FALLBACK", None)
    checks.append(("broken: ON without TWAI_PORT_FORCE_FALLBACK is caught",
                   missing_on(switches, on) == ["TWAI_PORT_FORCE_FALLBACK"], missing_on(switches, on)))
    rows = pairs_rows()
    checks.append(("every switch to prove is in test_refusal_pairs.py's ROWS", not missing_on(switches, rows),
                   missing_on(switches, rows)))
    rows.pop("TWAI_PORT_S3_PROBE", None)
    checks.append(("broken: ROWS without TWAI_PORT_S3_PROBE is caught",
                   missing_on(switches, rows) == ["TWAI_PORT_S3_PROBE"], missing_on(switches, rows)))
    # where refusal_pairs_runs looks for a variant's image: build/<name>/ (port stage (b), 2026-11-28)
    import gi_paths
    t = gi_paths.scratch("test-refusal_pairs_runs", start=__file__)
    for rel in (("build", "man", "wican-fw_obd_man.bin"), ("build-tester-rt", "wican-fw_obd_man_rt.bin")):
        os.makedirs(os.path.join(t, *rel[:-1]), exist_ok=True)
        open(os.path.join(t, *rel), "wb").close()

    def found(name):
        try:
            return RP.image(t, name)
        except SystemExit as e:
            return "refused: %s" % e

    checks.append(("image(): the man variant's image in build/man/",
                   found("man") == os.path.join(t, "build", "man", "wican-fw_obd_man.bin"), found("man")))
    checks.append(("broken: an image only in the old build-tester-rt/ is not found",
                   str(found("rt")).startswith("refused: build/rt: 0 images"), found("rt")))
    # the WiCAN Pro (2026-12-29): its own variants in its run, and both boards' image names
    bad = bad_pro(RP.PRO, RP.ON, defs)
    checks.append(("PRO names the Pro's build of each image, and every Pro build that sets a switch to prove",
                   not bad, bad))
    for label, pro in (("the Pro's rt is its rxq", dict(RP.PRO, rt="pro_rxq")),
                       ("the Pro's rt is the OBD's", dict(RP.PRO, rt="rt")),
                       ("PRO without flt", {k: v for k, v in RP.PRO.items() if k != "flt"})):
        checks.append(("broken: %s is caught" % label, bool(bad_pro(pro, RP.ON, defs)), ""))
    with_module = ["-DGI_BOARD=wican_pro", "-DGI_ENGINE_MONITOR=1"]
    more = bad_pro(RP.PRO, RP.ON, dict(defs, pro_engmon_x=with_module + ["-DRESTART_GUARD_TEST=1"]))
    checks.append(("a build with the engine monitor whose twin without it is proven needs no proof of its own", more == bad, more))
    more = bad_pro(RP.PRO, RP.ON, dict(defs, pro_engmon_x=with_module + ["-DRESTART_GUARD_TEST=1", "-DGI_INSTRUMENT_RXQ=1"]))
    checks.append(("broken: one with no such twin is caught", len(more) == len(bad) + 1 and "pro_engmon_x" in str(more), more))
    t2 =gi_paths.scratch("test-refusal_pairs_runs-pro", start=__file__)
    for n in set(RP.ON.values()) | set(RP.CONTROL.values()) | set(RP.PRO.values()) | {"man"}:
        os.makedirs(os.path.join(t2, "build", n))
        open(os.path.join(t2, "build", n, "wican-fw_%s_x.bin" % ("pro" if n.startswith("pro_") else "obd")), "wb").close()

    def variants_of(a):
        """{"off": variant, switch: variant, "control:<switch>": variant} from pair_args' list."""
        got = {}
        for k, v in zip(a[::2], a[1::2]):
            sw, _, path = v.rpartition("=")
            got[{"--off": "off", "--on": sw, "--control": "control:" + sw}[k]] = os.path.basename(os.path.dirname(path))
        return got

    v3, pro = variants_of(RP.pair_args(t2)), variants_of(RP.pair_args(t2, board="wican_pro"))
    checks.append(("the OBD's run: the product image is man, each switch's is ON's",
                   v3 == dict(RP.ON, off="man", **{"control:" + k: v for k, v in RP.CONTROL.items()}), v3))
    checks.append(("the Pro's run: the product image is pro_man, and each image the Pro has is its own",
                   pro["off"] == "pro_man" and pro["RESTART_GUARD_TEST"] == "pro_rt"
                   and pro["TWAI_PORT_TXABORT_PROBE"] == "pro_uni_txabort" and pro["WICAN_FEATURE_MQTT"] == "fmqtt"
                   and pro["GI_INSTRUMENT_BENCH"] == "pro_meas"
                   and all(pro[s] == RP.PRO.get(n, n) for s, n in RP.ON.items()), pro))
    neg = variants_of(RP.pair_args(t2, off="rxq", on={"WICAN_FEATURE_REALDASH": "man"}, board="wican_pro"))
    checks.append(("the Pro's negatives: a replaced image is the Pro's too",
                   (neg["off"], neg["WICAN_FEATURE_REALDASH"]) == ("pro_rxq", "pro_man"), neg))
    p = pins('dependencies:\n  vtrux/x:\n    git: g\n    path: shared/x\n    version: "1.2"\n  idf:\n'
             '    version: ">=4.1.0"\n')
    checks.append(("pins() reads a component's path and version and stops at the next entry",
                   p == {"vtrux/x": ("shared/x", "1.2")}, p))
    fails = 0
    for label, ok, detail in checks:
        print("  %-4s %s%s" % ("ok" if ok else "FAIL", label, "" if ok else "  -- " + str(detail)[:160]))
        fails += not ok
    print("PASS" if not fails else "FAIL: %d" % fails)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
