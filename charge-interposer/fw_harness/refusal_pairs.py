#!/usr/bin/env python3
"""shared/tools R20 for the interposer: each test-only switch's refusal rules
shown failing on builds with the switch on and passing on the release build
without it.

    py -3.14 -B charge-interposer/fw_harness/refusal_pairs.py \
        --off <truck release build folder> --on <label>=<build folder> [--on ...]

Tester, 2026-11-03 (port step 2a; the charge-interposer reviewer's
acceptance of the plan that day). A build folder is an ESP-IDF build folder
(the one holding project_description.json). The rules are the project's
table's, firmware/vtrux_checks.json, and they are judged by the pinned
shared/tools' own R20 code (vtrux_checks.switches: collect() reads the
build's image, ELF and project name, judge_rule() judges one rule, judge()
the whole check), from the checkout firmware/shared_pins.json pins, after
that pin's own check (vtrux_build.pin.check). Nothing here re-implements a
rule.

OFF is the release stand-in: interposer_truck, built by the release tooling
(charge-interposer/vtrux_tools.py release). On it the whole R20 check must
pass, and so must every refusal rule of every test-only switch, each listed.
The table is the OFF build's own project's (its project_path), so the rules
judged are the product commit's, not this harness tree's.

Each ON label is a build with a switch on, and EXPECT says which rules must
FAIL on it:
  bridge          the bench image: serial on, so INTP_NO_SERIAL's strings
                  and its "bridge" name token
  witness         bridge + INTP_ORDER_WITNESS (and, since the charger
                  port's adoption, shared/mcp2515_port's
                  MCP2515_PORT_ORDER_WITNESS with it): the strings, the
                  "witness" token, and the witness's ELF symbols, for both
                  switches' rows
  selftest, diag  the other bench images: each its own name token
  bridge-release  the release tooling's build of a commit whose CMake
                  default variant is bridge (user, 2026-11-03, release route
                  (B)): the "bridge" name token, the guard against a release
                  that comes out as another variant, and the strings
  s3probe         the T19 measurement image: its "s3probe" name token
                  (spec 9 C2b; 2026-12-05)
  looptime        bridge + INTP_LOOP_TIME + twai_port's
                  TWAI_PORT_FORCE_FALLBACK: the strings, the "looptime"
                  token, INTP_LOOP_TIME's stall symbol and answers, and the
                  forced fallback's symbols (spec 9 C2b; 2026-12-05)
(Until the charger port's adoption, 2026-12-02, a "trace" label, bridge +
INTP_TX_TRACE, held the interposer's own trace switch; the trace is now
shared/mcp2515_port's, MCP2515_PORT_TX_TRACE, judged in the component form
below.)
Every rule of every test-only switch must be expected to fail on at least
one label, every label must be given, and each ON build's project name must
be the variant its label says. A build that cannot be read (no ELF, no
image) is a failure of the proof, never a pass.

A shared component's own table (tester, 2026-11-28, the charge-interposer
reviewer's stage (b) batch 1: the TWAI_PORT_S3_PROBE row on the s3probe
image against a bridge image; since 2026-12-05 also the
TWAI_PORT_FORCE_FALLBACK row on the looptime image):

    python3.13 -B charge-interposer/fw_harness/refusal_pairs.py \
        --component vtrux__twai_port --off <build folder> \
        --on <label>=<build folder> [--on ...]

The scope is the component's managed_components/ folder name, as shared/tools'
collect() names it, and the table is the one collect() read from the OFF
build's copy of the component. OFF is any interposer build without the
component's test-only switches (COMPONENT_OFF: bridge or truck; a dev build
counts, since the component's rules judge only the image and the ELF). On it
the component's scope must pass the whole R20 check, and every refusal rule of
every test-only switch of the component must pass. COMPONENT_EXPECT says, per
ON label, the variant and which of the component's rules must FAIL; each ON
build must carry the same component table as OFF (both builds of the same
pinned component). The other checks are the project form's.

Exit 0 only if every check holds; the last line is PASS or FAIL: <count>.
refusal_pairs_test.py tests the judging on synthetic builds (--can-fail).
"""

import os
import sys

# No bytecode in a pinned checkout: the harness's pins are checked through
# git (shared/tools R23), but shared/tools at the tag the product pins may
# still hash its files on disk (2026.11.08 does), where a __pycache__ would
# change its R7 digest.
sys.dont_write_bytecode = True

HERE = os.path.dirname(os.path.abspath(__file__))
CODE = os.path.dirname(HERE)
FW = os.path.join(CODE, "firmware")
TABLE = os.path.join(FW, "vtrux_checks.json")

TEST_ONLY = "test-only"
STRINGS = "bin_strings_absent"
TOKEN = "project_name_token_absent"
SYMBOLS = "elf_symbols_absent"

# label -> (the variant its project name must say, {switch: [rule id]})
EXPECT = {
    "bridge": ("bridge", {"INTP_NO_SERIAL": [STRINGS, TOKEN + " bridge"]}),
    "witness": ("witness", {"INTP_NO_SERIAL": [STRINGS, TOKEN + " witness"],
                            "INTP_ORDER_WITNESS": [SYMBOLS],
                            "MCP2515_PORT_ORDER_WITNESS": [SYMBOLS]}),
    "selftest": ("selftest", {"INTP_NO_SERIAL": [TOKEN + " selftest"]}),
    "diag": ("diag", {"INTP_NO_SERIAL": [TOKEN + " diag"]}),
    "bridge-release": ("bridge", {"INTP_NO_SERIAL": [TOKEN + " bridge",
                                                     STRINGS]}),
    # spec 9 C2b, each measurement image's test-only code refused in a
    # release image (user, 2026-12-04; tester, 2026-12-05): s3probe runs no
    # bridge and prints none of the bridge's strings, so only its name token
    # (twai_port's own rows refuse its code, in the component form);
    # looptime is the bridge with INTP_LOOP_TIME and twai_port's
    # TWAI_PORT_FORCE_FALLBACK, which main.cpp tests, so the project's rows
    # for both, with the bridge's strings and its own token
    "s3probe": ("s3probe", {"INTP_NO_SERIAL": [TOKEN + " s3probe"]}),
    "looptime": ("looptime", {"INTP_NO_SERIAL": [STRINGS, TOKEN + " looptime"],
                              "INTP_LOOP_TIME": [SYMBOLS, STRINGS],
                              "TWAI_PORT_FORCE_FALLBACK": [SYMBOLS]}),
}
OFF_VARIANT = "truck"

# shared components' tables: scope -> {label: (variant, {switch: [rule id]})}.
# s3probe has both of twai_port's test-only switches on, by the table's own
# TWAI_PORT_S3_PROBE reason ("with TWAI_PORT_TXABORT_PROBE on the S3 it also
# compiles the T19 serial app"), so every rule of both is expected to fail there.
# looptime sets twai_port's TWAI_PORT_FORCE_FALLBACK (T20; firmware/
# CMakeLists.txt), and the table's own reason says all four of the row's
# symbols are defined in the looptime image (tester, 2026-12-05: the row came
# with the re-pin to shared/main 2026.12.05, and no label expected it).
COMPONENT_EXPECT = {
    "vtrux__twai_port": {
        "s3probe": ("s3probe", {"TWAI_PORT_S3_PROBE": [SYMBOLS, STRINGS],
                                "TWAI_PORT_TXABORT_PROBE": [STRINGS, SYMBOLS]}),
        "looptime": ("looptime", {"TWAI_PORT_FORCE_FALLBACK": [SYMBOLS]}),
    },
    # the charger port's adoption (2026-12-02): the witness image sets the
    # component's witness switch (firmware/CMakeLists.txt), and a bridge
    # build with the component's trace switch (-D MCP2515_PORT_TX_TRACE=1,
    # refusal_pairs_runs.py's trace build) its trace
    "vtrux__mcp2515_port": {
        "witness": ("witness", {"MCP2515_PORT_ORDER_WITNESS": [SYMBOLS]}),
        "trace": ("bridge", {"MCP2515_PORT_TX_TRACE": [SYMBOLS]}),
    },
}
COMPONENT_OFF = ("bridge", "truck")


def rule_id(rule):
    """A rule's id in EXPECT: its kind, and for a name token its token."""
    if not (isinstance(rule, dict) and len(rule) == 1):
        return "malformed %r" % (rule,)
    (k, v), = rule.items()
    return "%s %s" % (k, v.strip("_")) if k == TOKEN else k


def test_only_rules(table):
    """{switch: [(rule id, rule)]} of every test-only entry of a table
    ({switch: entry}); a test-only entry with no rules gets []."""
    out = {}
    for s, e in sorted(table.items()):
        if isinstance(e, dict) and e.get("class") == TEST_ONLY:
            out[s] = [(rule_id(r), r) for r in (e.get("refusal") or [])]
    return out


def checks(table, off, ons, judge_rule, expect=None, off_variants=(OFF_VARIANT,)):
    """The checks, [(name, ok, detail)]. Pure: no files.

    table        the project's (or one component's) {switch: entry}
    off          {"outputs": ..., "bad": [R20 failures]} or {"error": text}
    ons          {label: {"outputs": ...} or {"error": text}}
    judge_rule   shared/tools' (rule, outputs) -> (ok, detail)
    expect       EXPECT's form; EXPECT when None
    off_variants the variants the OFF build's project name may say
    """
    expect = EXPECT if expect is None else expect
    out = []
    rules = test_only_rules(table)

    def add(name, ok, detail=""):
        out.append((name, bool(ok), str(detail)[:160]))

    # the table and EXPECT agree
    for s, rs in sorted(rules.items()):
        add("%s has refusal rules" % s, rs, "a test-only entry with none")
        for rid, _r in rs:
            where = [lb for lb, (_v, e) in sorted(expect.items())
                     if rid in e.get(s, [])]
            add("%s rule %s is expected to fail on an ON build" % (s, rid),
                where, "no label expects it")
    for lb, (_v, e) in sorted(expect.items()):
        for s, rids in sorted(e.items()):
            known = [rid for rid, _r in rules.get(s, [])]
            for rid in rids:
                add("%s: %s rule %s is in the table" % (lb, s, rid),
                    rid in known, "not a test-only rule of %s" % s)
    # every label given, no other
    for lb in sorted(expect):
        add("ON build %s given" % lb, lb in ons, "no --on %s=..." % lb)
    for lb in sorted(set(ons) - set(expect)):
        add("ON label %s is known" % lb, False, "not in EXPECT")
    # OFF
    if "error" in off or "outputs" not in off:
        add("OFF build read", False, off.get("error", "no outputs"))
    else:
        o = off["outputs"]
        names = ["interposer_%s" % v for v in off_variants]
        add("OFF is %s" % " or ".join(names), o.get("project_name") in names,
            "its project name is %r" % o.get("project_name"))
        bad = off.get("bad")
        add("OFF passes the whole R20 check", bad == [],
            "; ".join("%s %s %s: %s" % b for b in (bad or [])[:3]) if bad
            else "no R20 result")
        for s, rs in sorted(rules.items()):
            for rid, r in rs:
                ok, detail = judge_rule(r, o)
                add("OFF: %s rule %s passes" % (s, rid), ok is True, detail)
    # each ON
    for lb in sorted(set(ons) & set(expect)):
        variant, e = expect[lb]
        b = ons[lb]
        if "error" in b or "outputs" not in b:
            add("ON %s read" % lb, False, b.get("error", "no outputs"))
            continue
        o = b["outputs"]
        name = "interposer_%s" % variant
        add("ON %s is %s" % (lb, name), o.get("project_name") == name,
            "its project name is %r" % o.get("project_name"))
        for s, rids in sorted(e.items()):
            byid = dict(rules.get(s, []))
            for rid in rids:
                if rid not in byid:
                    continue                  # reported above
                ok, detail = judge_rule(byid[rid], o)
                add("ON %s: %s rule %s fails" % (lb, s, rid), ok is False,
                    detail)
    return out


def component_checks(scope, off, ons, judge_rule, expect=None):
    """The checks of one shared component's table, [(name, ok, detail)].
    Pure: no files.

    scope  the component's managed_components/ folder name
    off    {"tables": {scope: table or None}, "outputs": ..., "bad": [the
           whole R20 check's failures, every scope]} or {"error": text}
    ons    {label: {"tables": ..., "outputs": ...} or {"error": text}}
    expect COMPONENT_EXPECT[scope]'s form; COMPONENT_EXPECT's when None
    """
    expect = COMPONENT_EXPECT.get(scope, {}) if expect is None else expect
    out = []

    def add(name, ok, detail=""):
        out.append((name, bool(ok), str(detail)[:160]))

    add("component %s has expectations" % scope, expect, "not in COMPONENT_EXPECT")
    table = (off.get("tables") or {}).get(scope)
    if "error" not in off and "outputs" in off:
        add("OFF build carries %s's table" % scope, table is not None,
            "no %s scope with a table in the OFF build" % scope)
    offc = dict(off)
    if "bad" in off:
        offc["bad"] = [b for b in off["bad"] if b[0] == scope]
    for lb, b in sorted(ons.items()):
        if "error" in b or "outputs" not in b:
            continue                              # checks() reports it
        add("ON %s carries OFF's %s table" % (lb, scope),
            table is not None and (b.get("tables") or {}).get(scope) == table,
            "its %s table differs from OFF's, or is absent" % scope)
    return out + checks(table or {}, offc, ons, judge_rule, expect, COMPONENT_OFF)


# ---- reading real builds through the pinned shared/tools ------------------
def load_switches():
    """vtrux_checks.switches from the pinned shared/tools, after the pin's
    own check. SystemExit naming what does not hold."""
    if CODE not in sys.path:
        sys.path.insert(0, CODE)
    import vtrux_tools
    tools = vtrux_tools.tools_dir()
    if tools not in sys.path:
        sys.path.insert(0, tools)
    from vtrux_build import pin
    try:
        pin.check(FW, tools)
    except pin.PinError as e:
        raise SystemExit("refusal_pairs: the shared/tools pin: %s" % e)
    from vtrux_checks import switches
    return switches


def read_build(SW, build, whole=False):
    """{"outputs": ..., ["bad": R20 failures]} or {"error": text}."""
    try:
        facts = SW.collect(build)
    except Exception as e:                       # noqa: BLE001
        return {"error": "%s: %s: %s" % (build, type(e).__name__, e)}
    r = {"outputs": facts["outputs"], "root": facts["root"],
         "tables": {s: sc["table"] for s, sc in facts["scopes"].items()}}
    if whole:
        r["bad"] = SW.judge(facts)
    return r


def project_table(SW, root):
    """The table of the project the OFF build was made from (the product
    commit's own firmware/vtrux_checks.json, which its R20 check reads),
    not this harness tree's."""
    return SW.read_table(root, SW.PROJECT)


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    off, ons, scope = None, {}, None
    while args:
        a = args.pop(0)
        if a == "--off" and args:
            off = args.pop(0)
        elif a == "--component" and args:
            scope = args.pop(0)
        elif a == "--on" and args and "=" in args[0]:
            lb, path = args.pop(0).split("=", 1)
            if lb in ons:
                raise SystemExit("refusal_pairs: --on %s given twice" % lb)
            ons[lb] = path
        else:
            raise SystemExit(__doc__.split("\n\n")[1])
    if off is None:
        raise SystemExit("refusal_pairs: no --off build")
    SW = load_switches()
    offb = read_build(SW, off, whole=True)
    if "root" not in offb:
        print("  FAIL OFF build read  -- %s" % offb.get("error"))
        print("FAIL: 1")
        return 1
    onb = {lb: read_build(SW, p) for lb, p in ons.items()}
    for what, path, b in [("OFF", off, offb)] + [
            ("ON " + lb, ons[lb], onb[lb]) for lb in sorted(onb)]:
        o = b.get("outputs") or {}
        print("%s: %s  project %s, image %s" % (
            what, os.path.abspath(path), o.get("project_name", "(not read)"),
            o.get("image_hash", "(not read)")))
    if scope is not None:
        print("component table: %s" % os.path.join(
            offb["root"], "managed_components", scope, SW.DATA_FILE))
        return report(component_checks(scope, offb, onb, SW.judge_rule))
    try:
        table = project_table(SW, offb["root"])
    except SW.SwitchesError as e:
        print("  FAIL the OFF build's project table read  -- %s" % e)
        print("FAIL: 1")
        return 1
    print("table: %s" % os.path.join(offb["root"], SW.DATA_FILE))
    return report(checks(table, offb, onb, SW.judge_rule))


def report(res):
    """Print each check and the verdict line; the exit code."""
    fails = 0
    for name, ok, detail in res:
        print("  %-4s %s%s" % ("ok" if ok else "FAIL", name,
                               "" if ok else "  -- " + detail))
        fails += 0 if ok else 1
    print("PASS" if not fails else "FAIL: %d" % fails)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
