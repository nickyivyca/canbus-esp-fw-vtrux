#!/usr/bin/env python3
"""Tests of fw_harness/refusal_pairs.py's judging, on synthetic builds: no
ESP-IDF, no build folders.

    py -3.14 -B charge-interposer/refusal_pairs_test.py [--can-fail]

Tester, 2026-11-03 (port step 2a). The builds are made of the outputs
shared/tools' collect() reads ({"image", "elf_symbols", "project_name",
"image_hash"}), from the project's real table (firmware/vtrux_checks.json):
each ON label's image carries what its switch puts there (the table's own
strings and symbols, the variant's project name), the OFF image none of it.
The rules are judged by the pinned shared/tools' own judge_rule, as on real
builds.

The control (every build right) must PASS, and each of these must FAIL on
its own check: a label left out; an unknown label; truck's image as
witness's ON; bridge's image as OFF; an ON build or the OFF build that
cannot be read; OFF failing the whole R20 check; witness's image under the
truck's name (trace's until the charger port's adoption, 2026-12-02, which
retired the interposer's own trace switch); a bridge release that came out
truck; a new test-only switch no label expects; a rule EXPECT names that the
table does not have; a test-only entry with no rules. Since 2026-12-05 (spec
9 C2b, the measurement images s3probe and looptime): a looptime without its
marks, truck as looptime's ON, the looptime marks in OFF, s3probe under
bridge's name, an OFF named s3probe or looptime, and either token or the
INTP_LOOP_TIME row dropped from the table (test_looptime_rows,
test_table_vs_expect).

The --component form (2026-11-28) is tested the same way on twai_port's real
table, read from the shared-<tag> checkout the pins name: a bridge or truck
OFF and an s3probe with both switches' marks PASS, and each wrong build FAILs
on its own check (test_component_*). Since the charger port's adoption also
on mcp2515_port's real table: a bridge OFF, the witness with the witness's
symbols and a trace build with the trace's PASS, and each ON without its
marks FAILs (test_component_mcp).

--can-fail runs the tests on mutants of refusal_pairs.py's text, each of
which must make a test fail, and on the unmutated text, which must pass.
"""

import copy
import json
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "fw_harness", "refusal_pairs.py")


def load(text=None):
    if text is None:
        with open(SRC, encoding="utf-8") as f:
            text = f.read()
    m = types.ModuleType("refusal_pairs_under_test")
    m.__file__ = SRC
    exec(compile(text, SRC, "exec"), m.__dict__)
    return m


def table():
    with open(os.path.join(HERE, "firmware", "vtrux_checks.json"), encoding="utf-8") as f:
        return json.load(f)["build_switches"]


def _rule(t, sw, kind, value=None):
    for r in t[sw]["refusal"]:
        (k, v), = r.items()
        if k == kind and (value is None or v == value):
            return v
    raise KeyError((sw, kind, value))


def outputs(t, variant, serial=False, witness=False, looptime=False):
    img = b"\0app\0"
    syms = {"app_main", "setup", "loop"}
    if serial:
        img += b"\0".join(s.encode() for s in _rule(t, "INTP_NO_SERIAL", "bin_strings_absent")) + b"\0"
    if looptime:
        # the looptime image: INTP_LOOP_TIME's stall symbol and answers, and
        # twai_port's forced fallback, which main.cpp needs with it
        img += b"\0".join(s.encode() for s in _rule(t, "INTP_LOOP_TIME", "bin_strings_absent")) + b"\0"
        syms |= set(_rule(t, "INTP_LOOP_TIME", "elf_symbols_absent"))
        syms |= set(_rule(t, "TWAI_PORT_FORCE_FALLBACK", "elf_symbols_absent"))
    if witness:
        # the witness image has both switches (main.cpp stops the build
        # otherwise): each row's symbols
        syms |= set(_rule(t, "INTP_ORDER_WITNESS", "elf_symbols_absent"))
        syms |= set(_rule(t, "MCP2515_PORT_ORDER_WITNESS", "elf_symbols_absent"))
    return {"image": img, "elf_symbols": syms, "project_name": "interposer_" + variant,
            "image_hash": "0" * 64}


def builds(t):
    """(off, ons) of the right builds."""
    off = {"outputs": outputs(t, "truck"), "bad": []}
    ons = {
        "bridge": {"outputs": outputs(t, "bridge", serial=True)},
        "witness": {"outputs": outputs(t, "witness", serial=True, witness=True)},
        "selftest": {"outputs": outputs(t, "selftest")},
        "diag": {"outputs": outputs(t, "diag")},
        "bridge-release": {"outputs": outputs(t, "bridge", serial=True)},
        "s3probe": {"outputs": outputs(t, "s3probe")},
        "looptime": {"outputs": outputs(t, "looptime", serial=True, looptime=True)},
    }
    return off, ons


def failed(res):
    return [n for n, ok, _d in res if not ok]


def fails_on(res, *parts):
    """some failing check's name holds every part"""
    return any(all(p in n for p in parts) for n in failed(res))


# ---- the tests --------------------------------------------------------------
def test_control(M, SW):
    t = table()
    off, ons = builds(t)
    res = M.checks(t, off, ons, SW.judge_rule)
    assert failed(res) == [], failed(res)
    names = [n for n, _ok, _d in res]
    # every test-only rule judged on OFF, and each expected ON failure judged
    for s, rs in M.test_only_rules(t).items():
        for rid, _r in rs:
            assert "OFF: %s rule %s passes" % (s, rid) in names, (s, rid)
    assert "ON bridge-release: INTP_NO_SERIAL rule project_name_token_absent bridge fails" in names
    assert "ON witness: MCP2515_PORT_ORDER_WITNESS rule elf_symbols_absent fails" in names
    assert not any("INTP_TX_TRACE" in n for n in names), names
    # spec 9 C2b (2026-12-05): the measurement images' rows
    for n in ("ON s3probe: INTP_NO_SERIAL rule project_name_token_absent s3probe fails",
              "ON looptime: INTP_NO_SERIAL rule project_name_token_absent looptime fails",
              "ON looptime: INTP_NO_SERIAL rule bin_strings_absent fails",
              "ON looptime: INTP_LOOP_TIME rule elf_symbols_absent fails",
              "ON looptime: INTP_LOOP_TIME rule bin_strings_absent fails",
              "ON looptime: TWAI_PORT_FORCE_FALLBACK rule elf_symbols_absent fails",
              "OFF: INTP_LOOP_TIME rule elf_symbols_absent passes",
              "OFF: TWAI_PORT_FORCE_FALLBACK rule elf_symbols_absent passes"):
        assert n in names, n
    # 49 checks since the trace label retired (2026-12-02; 50-odd before);
    # 72 with the measurement images (2026-12-05)
    assert len(res) > 65, len(res)


def test_looptime_rows(M, SW):
    """spec 9 C2b (2026-12-05): a looptime build without its marks, the
    truck as looptime's ON, the marks in OFF, s3probe under another name:
    each FAILs on its own check"""
    t = table()
    off, ons = builds(t)
    ons["looptime"] = {"outputs": outputs(t, "looptime", serial=True)}
    res = M.checks(t, off, ons, SW.judge_rule)
    for rid in ("INTP_LOOP_TIME rule elf_symbols_absent", "INTP_LOOP_TIME rule bin_strings_absent",
                "TWAI_PORT_FORCE_FALLBACK rule elf_symbols_absent"):
        assert fails_on(res, "ON looptime: " + rid + " fails"), (rid, failed(res))
    assert len(failed(res)) == 3, failed(res)
    off, ons = builds(t)
    ons["looptime"] = {"outputs": outputs(t, "truck")}
    res = M.checks(t, off, ons, SW.judge_rule)
    assert fails_on(res, "ON looptime is interposer_looptime")
    assert fails_on(res, "ON looptime: INTP_NO_SERIAL rule project_name_token_absent looptime fails")
    off, ons = builds(t)
    off["outputs"] = outputs(t, "truck", looptime=True)
    res = M.checks(t, off, ons, SW.judge_rule)
    for rid in ("INTP_LOOP_TIME rule elf_symbols_absent", "INTP_LOOP_TIME rule bin_strings_absent",
                "TWAI_PORT_FORCE_FALLBACK rule elf_symbols_absent"):
        assert fails_on(res, "OFF: %s passes" % rid), (rid, failed(res))
    off, ons = builds(t)
    ons["s3probe"] = {"outputs": outputs(t, "bridge")}
    res = M.checks(t, off, ons, SW.judge_rule)
    assert fails_on(res, "ON s3probe is interposer_s3probe")
    assert fails_on(res, "ON s3probe: INTP_NO_SERIAL rule project_name_token_absent s3probe fails")
    # a release named for either measurement image is refused by its token
    for v in ("s3probe", "looptime"):
        off, ons = builds(t)
        off["outputs"] = outputs(t, "truck")
        off["outputs"]["project_name"] = "interposer_" + v
        assert fails_on(M.checks(t, off, ons, SW.judge_rule),
                        "OFF: INTP_NO_SERIAL rule project_name_token_absent %s passes" % v), v


def test_label_left_out(M, SW):
    t = table()
    for lb in sorted(M.EXPECT):
        off, ons = builds(t)
        del ons[lb]
        res = M.checks(t, off, ons, SW.judge_rule)
        assert fails_on(res, "ON build %s given" % lb), (lb, failed(res))


def test_unknown_label(M, SW):
    t = table()
    off, ons = builds(t)
    ons["truck"] = {"outputs": outputs(t, "truck")}
    assert fails_on(M.checks(t, off, ons, SW.judge_rule), "ON label truck is known")


def test_truck_as_witness(M, SW):
    t = table()
    off, ons = builds(t)
    ons["witness"] = {"outputs": outputs(t, "truck")}
    res = M.checks(t, off, ons, SW.judge_rule)
    for rid in ("INTP_ORDER_WITNESS rule elf_symbols_absent",
                "INTP_NO_SERIAL rule bin_strings_absent",
                "INTP_NO_SERIAL rule project_name_token_absent witness"):
        assert fails_on(res, "ON witness: " + rid + " fails"), (rid, failed(res))
    assert fails_on(res, "ON witness is interposer_witness")


def test_bridge_as_off(M, SW):
    t = table()
    off, ons = builds(t)
    off = {"outputs": outputs(t, "bridge", serial=True), "bad": []}
    res = M.checks(t, off, ons, SW.judge_rule)
    assert fails_on(res, "OFF is interposer_truck"), failed(res)
    assert fails_on(res, "OFF: INTP_NO_SERIAL rule bin_strings_absent passes"), failed(res)
    assert fails_on(res, "OFF: INTP_NO_SERIAL rule project_name_token_absent bridge passes")


def test_witness_symbols_in_off(M, SW):
    """the truck's name and no strings, but the witness's symbols"""
    t = table()
    off, ons = builds(t)
    off["outputs"] = outputs(t, "truck", witness=True)
    assert fails_on(M.checks(t, off, ons, SW.judge_rule),
                    "OFF: INTP_ORDER_WITNESS rule elf_symbols_absent passes")


def test_unreadable(M, SW):
    t = table()
    off, ons = builds(t)
    ons["witness"] = {"error": "no ELF"}
    assert fails_on(M.checks(t, off, ons, SW.judge_rule), "ON witness read")
    off, ons = builds(t)
    assert fails_on(M.checks(t, {"error": "no ELF"}, ons, SW.judge_rule), "OFF build read")


def test_off_whole_check(M, SW):
    t = table()
    off, ons = builds(t)
    off["bad"] = [("the project", "INTP_NEW", "unlisted", "main/main.cpp")]
    assert fails_on(M.checks(t, off, ons, SW.judge_rule), "OFF passes the whole R20 check")
    off, ons = builds(t)
    del off["bad"]
    assert fails_on(M.checks(t, off, ons, SW.judge_rule), "OFF passes the whole R20 check")


def test_witness_named_bridge(M, SW):
    """(test_trace_named_truck until the interposer's trace switch retired,
    2026-12-02)"""
    t = table()
    off, ons = builds(t)
    ons["witness"] = {"outputs": outputs(t, "bridge", serial=True, witness=True)}
    assert fails_on(M.checks(t, off, ons, SW.judge_rule), "ON witness is interposer_witness")


def test_release_came_out_truck(M, SW):
    """the guard (release route (B)): a bridge-configured release that came
    out interposer_truck, serial strings and all"""
    t = table()
    off, ons = builds(t)
    ons["bridge-release"] = {"outputs": outputs(t, "truck", serial=True)}
    res = M.checks(t, off, ons, SW.judge_rule)
    assert fails_on(res, "ON bridge-release: INTP_NO_SERIAL rule project_name_token_absent bridge fails")
    assert fails_on(res, "ON bridge-release is interposer_bridge")


def test_table_vs_expect(M, SW):
    t = table()
    off, ons = builds(t)
    t2 = copy.deepcopy(t)
    t2["INTP_NEW_PROBE"] = {"class": "test-only", "reason": "x",
                            "refusal": [{"elf_symbols_absent": ["probe_"]}]}
    assert fails_on(M.checks(t2, off, ons, SW.judge_rule),
                    "INTP_NEW_PROBE rule elf_symbols_absent is expected to fail")
    t3 = copy.deepcopy(t)
    t3["INTP_NO_SERIAL"]["refusal"] = [r for r in t3["INTP_NO_SERIAL"]["refusal"]
                                       if r != {"project_name_token_absent": "diag"}]
    assert fails_on(M.checks(t3, off, ons, SW.judge_rule),
                    "diag: INTP_NO_SERIAL rule project_name_token_absent diag is in the table")
    t4 = copy.deepcopy(t)
    t4["INTP_ORDER_WITNESS"]["refusal"] = []
    assert fails_on(M.checks(t4, off, ons, SW.judge_rule), "INTP_ORDER_WITNESS has refusal rules")
    for v in ("s3probe", "looptime"):
        t5 = copy.deepcopy(t)
        t5["INTP_NO_SERIAL"]["refusal"] = [r for r in t5["INTP_NO_SERIAL"]["refusal"]
                                           if r != {"project_name_token_absent": v}]
        assert fails_on(M.checks(t5, off, ons, SW.judge_rule),
                        "%s: INTP_NO_SERIAL rule project_name_token_absent %s is in the table"
                        % (v, v)), v
    t6 = copy.deepcopy(t)
    del t6["INTP_LOOP_TIME"]
    assert fails_on(M.checks(t6, off, ons, SW.judge_rule),
                    "looptime: INTP_LOOP_TIME rule elf_symbols_absent is in the table")


# ---- a shared component's table (--component) -------------------------------
SCOPE = "vtrux__twai_port"


def twai_table():
    """twai_port's real table, from the shared-<tag> checkout of the tag
    firmware/shared_pins.json pins (beside this worktree)."""
    with open(os.path.join(HERE, "firmware", "shared_pins.json"), encoding="utf-8") as f:
        tag = json.load(f)["shared/twai_port"]["tag"]
    top = os.path.dirname(HERE)
    p = os.path.join(os.path.dirname(top), "shared-" + tag, "shared", "twai_port", "vtrux_checks.json")
    with open(p, encoding="utf-8") as f:
        return json.load(f)["build_switches"]


def comp_build(variant, probe=False, txabort_strings=False, txabort_symbols=False, comp=None,
               force=False):
    """A build's facts as read_build() gives them: twai_port's table (comp,
    or the real one) and the project's, and outputs carrying what each
    switch puts there (force: TWAI_PORT_FORCE_FALLBACK's symbols)."""
    t = twai_table() if comp is None else comp
    img, syms = b"\0app\0", {"app_main", "twai_port_send"}
    if force:
        syms |= set(_rule(t, "TWAI_PORT_FORCE_FALLBACK", "elf_symbols_absent"))
    if probe:
        img += b"\0".join(s.encode() for s in _rule(t, "TWAI_PORT_S3_PROBE", "bin_strings_absent")) + b"\0"
        syms |= set(_rule(t, "TWAI_PORT_S3_PROBE", "elf_symbols_absent"))
    if txabort_strings:
        img += b"\0".join(s.encode() for s in _rule(t, "TWAI_PORT_TXABORT_PROBE", "bin_strings_absent")) + b"\0"
    if txabort_symbols:
        syms |= set(_rule(t, "TWAI_PORT_TXABORT_PROBE", "elf_symbols_absent"))
    return {"outputs": {"image": img, "elf_symbols": syms, "project_name": "interposer_" + variant,
                        "image_hash": "0" * 64},
            "tables": {SCOPE: t, "the project": table()}}


def comp_right():
    """(off, ons) of the right builds: a bridge without the switches, s3probe
    with S3_PROBE and TXABORT_PROBE, looptime with FORCE_FALLBACK"""
    off = dict(comp_build("bridge"), bad=[])
    return off, {"s3probe": comp_build("s3probe", probe=True, txabort_strings=True,
                                       txabort_symbols=True),
                 "looptime": comp_build("looptime", force=True)}


# the label each of twai_port's test-only switches is on (COMPONENT_EXPECT)
COMP_LABEL = {"TWAI_PORT_S3_PROBE": "s3probe", "TWAI_PORT_TXABORT_PROBE": "s3probe",
              "TWAI_PORT_FORCE_FALLBACK": "looptime"}


def test_component_control(M, SW):
    off, ons = comp_right()
    res = M.component_checks(SCOPE, off, ons, SW.judge_rule)
    assert failed(res) == [], failed(res)
    names = [n for n, _ok, _d in res]
    rules = M.test_only_rules(twai_table())
    assert set(rules) == set(COMP_LABEL), sorted(rules)
    for s, rs in rules.items():
        for rid, _r in rs:
            assert "OFF: %s rule %s passes" % (s, rid) in names, (s, rid)
            assert "ON %s: %s rule %s fails" % (COMP_LABEL[s], s, rid) in names, (s, rid)
    assert "ON s3probe carries OFF's %s table" % SCOPE in names
    assert "ON looptime carries OFF's %s table" % SCOPE in names
    # truck is an OFF too; other scopes' R20 failures are not this component's
    off = dict(comp_build("truck"), bad=[("the project", "INTP_NO_SERIAL", "refusal", "x")])
    assert failed(M.component_checks(SCOPE, off, ons, SW.judge_rule)) == []


def test_component_off_with_switch(M, SW):
    off, ons = comp_right()
    off = dict(comp_build("bridge", probe=True), bad=[])
    res = M.component_checks(SCOPE, off, ons, SW.judge_rule)
    assert fails_on(res, "OFF: TWAI_PORT_S3_PROBE rule elf_symbols_absent passes"), failed(res)
    assert fails_on(res, "OFF: TWAI_PORT_S3_PROBE rule bin_strings_absent passes"), failed(res)
    off = dict(comp_build("bridge", txabort_symbols=True), bad=[])
    assert fails_on(M.component_checks(SCOPE, off, ons, SW.judge_rule),
                    "OFF: TWAI_PORT_TXABORT_PROBE rule elf_symbols_absent passes")
    off = dict(comp_build("bridge", force=True), bad=[])
    assert fails_on(M.component_checks(SCOPE, off, ons, SW.judge_rule),
                    "OFF: TWAI_PORT_FORCE_FALLBACK rule elf_symbols_absent passes")


def test_component_on_without(M, SW):
    """an s3probe without one switch's marks, or a looptime without
    FORCE_FALLBACK's: each missing rule FAILs on its own check (the TXABORT
    symbols alone missing, too)"""
    off, ons = comp_right()
    res = M.component_checks(SCOPE, off, dict(ons, looptime=comp_build("looptime")),
                             SW.judge_rule)
    assert fails_on(res, "ON looptime: TWAI_PORT_FORCE_FALLBACK rule elf_symbols_absent fails")
    assert len(failed(res)) == 1, failed(res)
    res = M.component_checks(SCOPE, off, {"s3probe": ons["s3probe"]}, SW.judge_rule)
    assert fails_on(res, "ON build looptime given"), failed(res)
    for kw, want in ((dict(probe=False, txabort_strings=True, txabort_symbols=True),
                      "ON s3probe: TWAI_PORT_S3_PROBE rule elf_symbols_absent fails"),
                     (dict(probe=True, txabort_strings=False, txabort_symbols=True),
                      "ON s3probe: TWAI_PORT_TXABORT_PROBE rule bin_strings_absent fails"),
                     (dict(probe=True, txabort_strings=True, txabort_symbols=False),
                      "ON s3probe: TWAI_PORT_TXABORT_PROBE rule elf_symbols_absent fails")):
        res = M.component_checks(SCOPE, off, dict(ons, s3probe=comp_build("s3probe", **kw)),
                                 SW.judge_rule)
        assert fails_on(res, want), (kw, failed(res))
        assert len(failed(res)) in (1, 2), (kw, failed(res))


def test_component_off_whole_check(M, SW):
    off, ons = comp_right()
    off["bad"] = [(SCOPE, "TWAI_PORT_NEW", "unlisted", "twai_port.c")]
    assert fails_on(M.component_checks(SCOPE, off, ons, SW.judge_rule), "OFF passes the whole R20 check")
    off, ons = comp_right()
    del off["bad"]
    assert fails_on(M.component_checks(SCOPE, off, ons, SW.judge_rule), "OFF passes the whole R20 check")


def test_component_tables(M, SW):
    off, ons = comp_right()
    off["tables"] = {"the project": table()}
    res = M.component_checks(SCOPE, off, ons, SW.judge_rule)
    assert fails_on(res, "OFF build carries %s's table" % SCOPE), failed(res)
    off, ons = comp_right()
    t2 = copy.deepcopy(twai_table())
    t2["TWAI_PORT_S3_PROBE"]["reason"] += " (another commit)"
    ons["s3probe"]["tables"][SCOPE] = t2
    assert fails_on(M.component_checks(SCOPE, off, ons, SW.judge_rule),
                    "ON s3probe carries OFF's %s table" % SCOPE)
    off, ons = comp_right()
    del ons["s3probe"]["tables"][SCOPE]
    assert fails_on(M.component_checks(SCOPE, off, ons, SW.judge_rule),
                    "ON s3probe carries OFF's %s table" % SCOPE)
    off, ons = comp_right()
    assert fails_on(M.component_checks("vtrux__can_port", off, ons, SW.judge_rule),
                    "component vtrux__can_port has expectations")
    # a new test-only switch in the component no label expects
    t3 = copy.deepcopy(twai_table())
    t3["TWAI_PORT_NEW_PROBE"] = {"class": "test-only", "reason": "x",
                                 "refusal": [{"elf_symbols_absent": ["twai_new_probe"]}]}
    off = dict(comp_build("bridge", comp=t3), bad=[])
    ons = {"s3probe": comp_build("s3probe", probe=True, txabort_strings=True, txabort_symbols=True, comp=t3)}
    assert fails_on(M.component_checks(SCOPE, off, ons, SW.judge_rule),
                    "TWAI_PORT_NEW_PROBE rule elf_symbols_absent is expected to fail")


def test_component_names_and_labels(M, SW):
    off, ons = comp_right()
    off["outputs"]["project_name"] = "interposer_s3probe"
    assert fails_on(M.component_checks(SCOPE, off, ons, SW.judge_rule),
                    "OFF is interposer_bridge or interposer_truck")
    off, ons = comp_right()
    ons["s3probe"]["outputs"]["project_name"] = "interposer_bridge"
    assert fails_on(M.component_checks(SCOPE, off, ons, SW.judge_rule), "ON s3probe is interposer_s3probe")
    off, ons = comp_right()
    assert fails_on(M.component_checks(SCOPE, off, {}, SW.judge_rule), "ON build s3probe given")
    off, ons = comp_right()
    ons["s3probe"] = {"error": "no ELF"}
    assert fails_on(M.component_checks(SCOPE, off, ons, SW.judge_rule), "ON s3probe read")
    assert fails_on(M.component_checks(SCOPE, {"error": "no ELF"}, comp_right()[1], SW.judge_rule),
                    "OFF build read")


# ---- mcp2515_port's table (the charger port's adoption, 2026-12-02) --------
MCP_SCOPE = "vtrux__mcp2515_port"


def mcp_table():
    """mcp2515_port's real table, from the shared-<tag> checkout of the tag
    firmware/shared_pins.json pins for it."""
    with open(os.path.join(HERE, "firmware", "shared_pins.json"), encoding="utf-8") as f:
        tag = json.load(f)["shared/mcp2515_port"]["tag"]
    top = os.path.dirname(HERE)
    p = os.path.join(os.path.dirname(top), "shared-" + tag, "shared", "mcp2515_port",
                     "vtrux_checks.json")
    with open(p, encoding="utf-8") as f:
        return json.load(f)["build_switches"]


def mcp_build(variant, witness=False, trace=False):
    t = mcp_table()
    syms = {"app_main", "mcp2515_port_send"}
    if witness:
        syms |= set(_rule(t, "MCP2515_PORT_ORDER_WITNESS", "elf_symbols_absent"))
    if trace:
        syms |= set(_rule(t, "MCP2515_PORT_TX_TRACE", "elf_symbols_absent"))
    return {"outputs": {"image": b"\0app\0", "elf_symbols": syms,
                        "project_name": "interposer_" + variant, "image_hash": "0" * 64},
            "tables": {MCP_SCOPE: t, "the project": table()}}


def test_component_mcp(M, SW):
    """a bridge OFF, the witness image with the witness's symbols and a trace
    build with the trace's: every rule of both switches passes on OFF and
    fails on its ON; an ON without its marks fails on its own check"""
    off = dict(mcp_build("bridge"), bad=[])
    ons = {"witness": mcp_build("witness", witness=True),
           "trace": mcp_build("bridge", trace=True)}
    res = M.component_checks(MCP_SCOPE, off, ons, SW.judge_rule)
    assert failed(res) == [], failed(res)
    names = [n for n, _ok, _d in res]
    assert "ON witness: MCP2515_PORT_ORDER_WITNESS rule elf_symbols_absent fails" in names
    assert "ON trace: MCP2515_PORT_TX_TRACE rule elf_symbols_absent fails" in names
    for lb, kw in (("witness", {}), ("trace", {})):
        o2 = dict(ons, **{lb: mcp_build("witness" if lb == "witness" else "bridge", **kw)})
        assert fails_on(M.component_checks(MCP_SCOPE, off, o2, SW.judge_rule),
                        "ON %s: " % lb, "fails"), lb
    off2 = dict(mcp_build("bridge", trace=True), bad=[])
    assert fails_on(M.component_checks(MCP_SCOPE, off2, ons, SW.judge_rule),
                    "OFF: MCP2515_PORT_TX_TRACE rule elf_symbols_absent passes")


TESTS = [test_control, test_label_left_out, test_unknown_label, test_truck_as_witness,
         test_bridge_as_off, test_witness_symbols_in_off, test_unreadable,
         test_off_whole_check, test_witness_named_bridge, test_release_came_out_truck,
         test_table_vs_expect, test_looptime_rows, test_component_control, test_component_off_with_switch,
         test_component_on_without, test_component_off_whole_check, test_component_tables,
         test_component_names_and_labels, test_component_mcp]


# ---- the runner's fixture (refusal_pairs_runs.py) --------------------------
RUNS = os.path.join(HERE, "fw_harness", "refusal_pairs_runs.py")
CMAKE_REL = "charge-interposer/firmware/CMakeLists.txt"


def load_runs(text=None):
    if text is None:
        with open(RUNS, encoding="utf-8") as f:
            text = f.read()
    m = types.ModuleType("refusal_pairs_runs_under_test")
    m.__file__ = RUNS
    exec(compile(text, RUNS, "exec"), m.__dict__)
    return m


def git_diff(minus, plus, path=CMAKE_REL, extra=""):
    """`git diff --unified=0`'s shape for one hunk of one file"""
    return ("diff --git a/{p} b/{p}\nindex 1111111..2222222 100644\n--- a/{p}\n+++ b/{p}\n"
            "@@ -22 +22 @@ set(INTP_VARIANTS bridge witness truck selftest diag)\n"
            "{m}{pl}{x}").format(p=path, m="".join("-%s\n" % ln for ln in minus),
                                 pl="".join("+%s\n" % ln for ln in plus), x=extra)


def test_fixture_text(R):
    """the fixture changes the default line alone, and only if it is there
    once: on this tree's CMakeLists.txt, and on texts without it or with
    it twice"""
    with open(os.path.join(HERE, "firmware", "CMakeLists.txt"), encoding="utf-8", newline="") as f:
        text = f.read()
    new = R.fixture_text(text)
    a, b = text.splitlines(), new.splitlines()
    assert len(a) == len(b)
    changed = [(x, y) for x, y in zip(a, b) if x != y]
    assert changed == [('set(INTP_VARIANT "truck" CACHE STRING', 'set(INTP_VARIANT "bridge" CACHE STRING')], changed
    for bad in (text.replace(R.FIXTURE_OLD, 'set(INTP_VARIANT "bridge" CACHE STRING'),
                text + "\n" + R.FIXTURE_OLD + "\n"):
        try:
            R.fixture_text(bad)
        except ValueError:
            continue
        raise AssertionError("not refused")


def test_fixture_diff(R):
    """the one-line diff passes; anything more or else is a problem"""
    old, new = 'set(INTP_VARIANT "truck" CACHE STRING', 'set(INTP_VARIANT "bridge" CACHE STRING'
    assert R.fixture_diff_problems(git_diff([old], [new])) == []
    two = git_diff([old], [new]) + git_diff(["x"], ["y"], path="charge-interposer/firmware/main/main.cpp")
    for why, d in (
            ("another value", git_diff([old], ['set(INTP_VARIANT "witness" CACHE STRING'])),
            ("a second line", git_diff([old, "a"], [new, "b"])),
            ("a line added", git_diff([old], [new, "set(X 1)"])),
            ("another file too", two),
            ("another file only", git_diff([old], [new], path="charge-interposer/firmware/main/CMakeLists.txt")),
            ("nothing changed", ""),
            ("a mode change", git_diff([old], [new]).replace("index 1111111..2222222 100644",
                                                            "old mode 100644\nnew mode 100755\nindex 1111111..2222222"))):
        assert R.fixture_diff_problems(d), why


def test_worktree_layout(R):
    """the worktrees go beside this worktree, or in --scratch-from's folder;
    every build folder is checked against the 200-character limit, the
    three releases' and every dev and trace build's; one shared-<tag>
    checkout per distinct tag of the pins. The stand-in paths start at this
    system's own root (C:\\ on Windows, / on Linux), so they are absolute
    there and the length checks do not depend on the folder the test runs
    in (the reviewer's B2, 2026-11-12: with C:\\ on Linux they were
    relative, joined to the acceptance runner's deep tree by abspath, and
    record accept_3_20261111T234853_563d refused them as too deep)"""
    root = os.path.abspath(os.sep)
    top = os.path.join(root, "w", "esp", "interposer-tester")
    beside = R.worktree_paths(top)
    assert beside["standin"] == os.path.join(root, "w", "esp", "interposer-tester-standin"), beside
    work = os.path.join(root, "w", "esp", "interposer-tester", "scratch", "rp")
    inw = R.worktree_paths(top, work)
    assert inw == {k: os.path.join(work, k) for k in R.WORKTREES}, inw
    # absolute as given: abspath (which too_deep measures) leaves them alone
    assert all(os.path.abspath(p) == p for p in [top, work] + list(inw.values())), inw
    dirs = R.build_dirs(inw)
    assert len(dirs) == 3 + len(R.DEV) + 1, dirs
    want = [os.path.join(inw[k], "charge-interposer", "firmware", "build")
            for k in ("standin", "r19", "relbridge")] + \
        [os.path.join(inw["pairsdev"], "charge-interposer", "firmware", "build", v)
         for v in R.DEV + ("trace",)]
    assert dirs == want, dirs
    assert R.too_deep(inw) == [], R.too_deep(inw)
    # a base that puts the longest build folder at exactly the limit passes,
    # one character more is refused
    longest = max(len(os.path.abspath(p)) for p in dirs)
    edge = work + "x" * (R.MAX_BUILD_DIR - longest)
    assert R.too_deep(R.worktree_paths(top, edge)) == []
    deep = R.too_deep(R.worktree_paths(top, edge + "y"))
    # the longest variant names, selftest and looptime (2026-12-05), alone
    assert sorted(os.path.basename(d) for d in deep) == ["looptime", "selftest"], deep
    assert {"s3probe", "looptime"} <= set(R.DEV), R.DEV
    pins = {"shared/tools": {"tag": "2026.11.03"}, "shared/bench": {"tag": "2026.11.04.4"},
            "shared/twai_port": {"tag": "2026.11.03"}}
    assert R.shared_tags(json.dumps(pins)) == ["2026.11.03", "2026.11.04.4"]


def test_scratch_from_wiring(R):
    """main() with --scratch-from: the worktrees, and a shared-<tag> checkout
    of each tag the product commit pins, are added in the scratch folder of
    DIR's worktree, and removed with it at the end; a DIR too deep is
    refused before any worktree is added. git, vtrux_tools and scratch_dir
    are fakes: nothing is built."""
    sys.path.insert(0, HERE)
    import scratch_dir as real_scratch               # the test's own folder, in scratch/
    calls, made, removed = [], [], []
    pins = json.dumps({"shared/tools": {"tag": "2026.11.03"},
                       "shared/bench": {"tag": "2026.11.04.4"}})

    def fake_git(*args, cwd=None):
        calls.append(args)
        if args[:2] == ("rev-parse", "--show-toplevel"):
            return 0, "TOP"
        if args[:1] == ("show",):
            return 0, pins
        if args[:1] == ("status",):
            return 0, ""
        return 0, "c" * 40
    fake_tools = types.ModuleType("vtrux_tools")
    fake_tools.check_idf_env = lambda: None
    fake_scratch = types.ModuleType("scratch_dir")
    # the real module's names only (until 2026-12-02 it stubbed
    # wallclock_clear, gone from scratch_dir since 2026-11-12, so the
    # runner's call to it passed here and crashed on real builds)
    fake_scratch.current_slice = lambda: "build.slice"
    assert hasattr(real_scratch, "current_slice")

    def make(tool, start):
        p = os.path.join(start, "scratch", tool)
        made.append(p)
        return p
    fake_scratch.make = make
    fake_scratch.remove = removed.append
    saved = {k: sys.modules.get(k) for k in ("vtrux_tools", "scratch_dir")}
    R.git = fake_git
    with real_scratch.run("refusal-pairs-test") as tmp:
        sys.modules.update(vtrux_tools=fake_tools, scratch_dir=fake_scratch)
        try:
            # a short DIR (the fake make() creates nothing there), the --out real
            dir_ = os.path.abspath(os.sep + "c")
            try:
                rc = R.main(["--commit", "abc", "--out", os.path.join(tmp, "out"),
                             "--scratch-from", dir_])
            except SystemExit as e:
                raise AssertionError("refused: %s" % e)
            assert rc == 1, rc                      # stopped at the fixture: no CMakeLists
            work = os.path.join(dir_, "scratch", "refusal-pairs")
            adds = [c for c in calls if c[:2] == ("worktree", "add")]
            assert [(os.path.dirname(c[3]), os.path.basename(c[3]), c[4]) for c in adds] == \
                [(work, "shared-2026.11.03", "2026.11.03"),
                 (work, "shared-2026.11.04.4", "2026.11.04.4")] + \
                [(work, k, "c" * 40) for k in R.WORKTREES], adds
            assert removed == [work], removed
            calls.clear()
            removed.clear()
            deep = os.path.join(tmp, "d" * 150)
            try:
                R.main(["--commit", "abc", "--out", os.path.join(tmp, "out2"),
                        "--scratch-from", deep])
                raise AssertionError("a folder too deep was not refused")
            except SystemExit as e:
                assert "over 200" in str(e), e
            assert not [c for c in calls if c[:2] == ("worktree", "add")], calls
            assert removed == [os.path.join(deep, "scratch", "refusal-pairs")], removed
        finally:
            for k, v in saved.items():
                if v is None:
                    sys.modules.pop(k, None)
                else:
                    sys.modules[k] = v


def test_placement(R):
    """on Linux the builds run in build.slice only, and the refusal names
    the systemd-run command; elsewhere no slice is asked for (2026-12-02)"""
    assert R.placement("build.slice", "linux") == (True, "")
    for sl in ("app.slice", "bench.slice", None):
        ok, why = R.placement(sl, "linux")
        assert not ok and "--slice=build.slice" in why, (sl, why)
    assert R.placement(None, "win32") == (True, "")


RUNS_TESTS = [test_fixture_text, test_fixture_diff, test_worktree_layout,
              test_scratch_from_wiring, test_placement]


def run_all(SW, text=None, quiet=False, runs_text=None):
    failed_tests = []
    for t in RUNS_TESTS:
        try:
            t(load_runs(runs_text))
            if not quiet:
                print("ok    " + t.__name__)
        except Exception as e:                       # noqa: BLE001
            failed_tests.append(t.__name__)
            if not quiet:
                print("FAIL  %s  %s: %s" % (t.__name__, type(e).__name__, str(e)[:300]))
    for t in TESTS:
        M = load(text)
        try:
            t(M, SW)
            if not quiet:
                print("ok    " + t.__name__)
        except Exception as e:                       # noqa: BLE001
            failed_tests.append(t.__name__)
            if not quiet:
                print("FAIL  %s  %s: %s" % (t.__name__, type(e).__name__, str(e)[:300]))
    return failed_tests


MUTANTS = [
    ("an ON rule that passes accepted", "                add(\"ON %s: %s rule %s fails\" % (lb, s, rid), ok is False,",
     "                add(\"ON %s: %s rule %s fails\" % (lb, s, rid), True,"),
    ("an OFF rule that fails accepted", "                add(\"OFF: %s rule %s passes\" % (s, rid), ok is True, detail)",
     "                add(\"OFF: %s rule %s passes\" % (s, rid), True, detail)"),
    ("OFF's whole R20 result not read", "        add(\"OFF passes the whole R20 check\", bad == [],",
     "        add(\"OFF passes the whole R20 check\", True,"),
    ("a missing label not reported", "        add(\"ON build %s given\" % lb, lb in ons, \"no --on %s=...\" % lb)",
     "        pass"),
    ("an unreadable ON build skipped", "            add(\"ON %s read\" % lb, False, b.get(\"error\", \"no outputs\"))\n",
     ""),
    ("an unreadable OFF build passes", "        add(\"OFF build read\", False, off.get(\"error\", \"no outputs\"))",
     "        add(\"OFF build read\", True, off.get(\"error\", \"no outputs\"))"),
    ("ON project names not checked", "        add(\"ON %s is %s\" % (lb, name), o.get(\"project_name\") == name,",
     "        add(\"ON %s is %s\" % (lb, name), True,"),
    ("OFF's project name not checked",
     "        add(\"OFF is %s\" % \" or \".join(names), o.get(\"project_name\") in names,",
     "        add(\"OFF is %s\" % \" or \".join(names), True,"),
    ("OFF's project name only the first variant",
     "        add(\"OFF is %s\" % \" or \".join(names), o.get(\"project_name\") in names,",
     "        add(\"OFF is %s\" % \" or \".join(names), o.get(\"project_name\") == names[0],"),
    ("other scopes' R20 failures held against the component",
     "        offc[\"bad\"] = [b for b in off[\"bad\"] if b[0] == scope]",
     "        offc[\"bad\"] = list(off[\"bad\"])"),
    ("an ON build's component table not compared",
     "            table is not None and (b.get(\"tables\") or {}).get(scope) == table,",
     "            True,"),
    ("an OFF build without the component's table not reported",
     "        add(\"OFF build carries %s's table\" % scope, table is not None,",
     "        add(\"OFF build carries %s's table\" % scope, True,"),
    ("a component with no expectations passes",
     "    add(\"component %s has expectations\" % scope, expect, \"not in COMPONENT_EXPECT\")",
     "    add(\"component %s has expectations\" % scope, True, \"not in COMPONENT_EXPECT\")"),
    ("the component's OFF held to the project's truck",
     "    return out + checks(table or {}, offc, ons, judge_rule, expect, COMPONENT_OFF)",
     "    return out + checks(table or {}, offc, ons, judge_rule, expect)"),
    ("the TXABORT symbols not expected on s3probe",
     "                                \"TWAI_PORT_TXABORT_PROBE\": [STRINGS, SYMBOLS]}),",
     "                                \"TWAI_PORT_TXABORT_PROBE\": [STRINGS]}),"),
    ("twai_port's FORCE_FALLBACK not expected on looptime",
     '        "looptime": ("looptime", {"TWAI_PORT_FORCE_FALLBACK": [SYMBOLS]}),\n', ''),
    ("the S3_PROBE strings not expected on s3probe",
     "        \"s3probe\": (\"s3probe\", {\"TWAI_PORT_S3_PROBE\": [SYMBOLS, STRINGS],",
     "        \"s3probe\": (\"s3probe\", {\"TWAI_PORT_S3_PROBE\": [SYMBOLS],"),
    ("a rule no label expects passes", "            add(\"%s rule %s is expected to fail on an ON build\" % (s, rid),\n                where,",
     "            add(\"%s rule %s is expected to fail on an ON build\" % (s, rid),\n                True,"),
    ("an EXPECT rule not in the table passes", "                    rid in known, \"not a test-only rule of %s\" % s)",
     "                    True, \"not a test-only rule of %s\" % s)"),
    ("the bridge release's name-token rule not expected",
     '    "bridge-release": ("bridge", {"INTP_NO_SERIAL": [TOKEN + " bridge",\n                                                     STRINGS]}),',
     '    "bridge-release": ("bridge", {"INTP_NO_SERIAL": [STRINGS]}),'),
    ("the witness's symbols not expected on witness",
     '                            "INTP_ORDER_WITNESS": [SYMBOLS],\n',
     ''),
    ("the component witness's symbols not expected on witness",
     '                            "MCP2515_PORT_ORDER_WITNESS": [SYMBOLS]}),',
     '                            }),'),
    ("mcp2515_port's trace not expected",
     '        "trace": ("bridge", {"MCP2515_PORT_TX_TRACE": [SYMBOLS]}),\n', ''),
    ("tokens compared with their underscores", '    return "%s %s" % (k, v.strip("_")) if k == TOKEN else k',
     '    return "%s %s" % (k, "_" + v) if k == TOKEN else k'),
    # spec 9 C2b, the measurement images (2026-12-05)
    ("the s3probe label dropped",
     '    "s3probe": ("s3probe", {"INTP_NO_SERIAL": [TOKEN + " s3probe"]}),\n', ''),
    ("the s3probe token not expected on s3probe",
     '    "s3probe": ("s3probe", {"INTP_NO_SERIAL": [TOKEN + " s3probe"]}),',
     '    "s3probe": ("s3probe", {}),'),
    ("the looptime token not expected on looptime",
     '    "looptime": ("looptime", {"INTP_NO_SERIAL": [STRINGS, TOKEN + " looptime"],',
     '    "looptime": ("looptime", {"INTP_NO_SERIAL": [STRINGS],'),
    ("INTP_LOOP_TIME's symbol not expected on looptime",
     '                              "INTP_LOOP_TIME": [SYMBOLS, STRINGS],',
     '                              "INTP_LOOP_TIME": [STRINGS],'),
    ("INTP_LOOP_TIME's strings not expected on looptime",
     '                              "INTP_LOOP_TIME": [SYMBOLS, STRINGS],',
     '                              "INTP_LOOP_TIME": [SYMBOLS],'),
    ("the project's FORCE_FALLBACK row not expected on looptime",
     '                              "TWAI_PORT_FORCE_FALLBACK": [SYMBOLS]}),',
     '                              }),'),
    ("the looptime image held to the bridge's name",
     '    "looptime": ("looptime", {"INTP_NO_SERIAL"', '    "looptime": ("bridge", {"INTP_NO_SERIAL"'),
]


RUNS_MUTANTS = [
    ("the measurement images not built (spec 9 C2b)",
     'DEV = ("bridge", "witness", "selftest", "diag", "s3probe", "looptime")',
     'DEV = ("bridge", "witness", "selftest", "diag")'),
    ("the fixture's changed lines not checked",
     '    if body != ["-" + FIXTURE_OLD, "+" + FIXTURE_NEW]:\n', "    if False:\n"),
    ("the fixture's files not checked",
     "    if files != [(CMAKE_REL, CMAKE_REL)]:\n", "    if False:\n"),
    ("a mode change in the fixture passes",
     '    if "new file mode" in diff or "deleted file mode" in diff or \\\n',
     '    if False and "new file mode" in diff or "deleted file mode" in diff and \\\n'),
    ("the default line replaced however often it occurs", "    if n != 1:\n", "    if n < 1:\n"),
    ("the worktrees beside this one whatever the base", "    if base:\n        return {k: os.path.join(base, k)",
     "    if False:\n        return {k: os.path.join(base, k)"),
    ("the releases' build folders not checked",
     '           for k in ("standin", "r19", "relbridge")]\n', "           for k in ()]\n"),
    ("the trace build not checked", '            for v in DEV + ("trace",)]\n',
     "            for v in DEV]\n"),
    ("the limit loosened", "len(os.path.abspath(p)) > limit]", "len(os.path.abspath(p)) > limit + 1]"),
    ("one checkout per component, not per tag",
     '    return sorted({v["tag"] for v in json.loads(pins_text).values()})',
     '    return sorted([v["tag"] for v in json.loads(pins_text).values()])'),
    ("--scratch-from not used for the worktrees", "        paths = worktree_paths(top, work)\n",
     "        paths = worktree_paths(top)\n"),
    ("no shared checkouts made", "    for name, p in sorted(shared.items()):\n            tag",
     "    for name, p in sorted({}.items()):\n            tag"),
    ("the runner calls the retired scratch_dir.wallclock_clear again",
     "    ok, why = placement(scratch_dir.current_slice())\n",
     "    ok, why = scratch_dir.wallclock_clear()\n"),
    ("any slice taken on Linux",
     '    if not platform.startswith("linux") or slice_name == "build.slice":',
     '    if not platform.startswith("linux") or slice_name:'),
    ("a folder too deep not refused", "    if deep:\n        if work:", "    if False:\n        if work:"),
    ("the scratch folder not removed", "        if work:\n            try:\n                scratch_dir.remove(work)",
     "        if False:\n            try:\n                scratch_dir.remove(work)"),
]


def can_fail(SW):
    with open(SRC, encoding="utf-8") as f:
        text = f.read()
    with open(RUNS, encoding="utf-8") as f:
        runs_text = f.read()
    bad = 0
    f0 = run_all(SW, text, quiet=True)
    print(("ok    " if not f0 else "FAIL  ") + "control: the unmutated text passes" + ("" if not f0 else " (%s)" % f0))
    bad += bool(f0)
    caught = 0
    every = [(n, o, nw, "refusal_pairs.py") for n, o, nw in MUTANTS] + \
            [(n, o, nw, "refusal_pairs_runs.py") for n, o, nw in RUNS_MUTANTS]
    for name, old, new, where in every:
        src = text if where == "refusal_pairs.py" else runs_text
        if src.count(old) != 1:
            print("FAIL  %s: its text occurs %d times in %s, not once" % (name, src.count(old), where))
            bad += 1
            continue
        try:
            if where == "refusal_pairs.py":
                fl = run_all(SW, text.replace(old, new), quiet=True)
            else:
                fl = run_all(SW, text, quiet=True, runs_text=runs_text.replace(old, new))
        except SyntaxError as e:
            print("FAIL  %s: the mutant does not compile (%s)" % (name, e))
            bad += 1
            continue
        if fl:
            caught += 1
            print("ok    %s: fails %s" % (name, ", ".join(fl)))
        else:
            bad += 1
            print("FAIL  %s: no test failed" % name)
    print("\n%d of %d mutants caught" % (caught, len(every)))
    return 1 if bad else 0


def main():
    SW = load().load_switches()
    if "--can-fail" in sys.argv[1:]:
        return can_fail(SW)
    fl = run_all(SW)
    n = len(TESTS) + len(RUNS_TESTS)
    print("\n%d of %d passed" % (n - len(fl), n))
    return 1 if fl else 0


if __name__ == "__main__":
    sys.exit(main())
