#!/usr/bin/env python3
"""Tests build_output.py's switch rows (spec 12.3 item 3) without a build.

    python3 test_switch_rows.py

- "no restart test feature in the image": each marker alone fails it, a clean
  image passes it (the real switch-on/switch-off pair is the bench-side proof,
  recorded in the evidence doc);
- "every build-time switch classified" / "no stale switch entries" / "switch
  table well-formed": driven through a substituted scan and table, so each
  finding is shown to reach its own row and only that row;
- "every test-only switch has a refusal row": each entry's table rules
  (vtrux_checks.json since 2026-10-24) evaluated on the image: a project_row
  naming a row this run did not produce fails it, a string rule fails on an image
  carrying the string, and a rule with nothing to judge is NO REF; the same for
  "every stock feature off in this product has a refusal row" (2026-10-16);
- vtrux_project_rows.json, the rows file the shared R20 check reads: written
  beside the image with its embedded ELF hash, a NO REF row as FAIL;
- the stock-feature rows (spec 3.2, 12.3 item 3; 2026-10-16): call_sites on
  synthetic objdump text in both line shapes, and stock_rows on synthetic symbol
  sets and call sites, each feature and each bus-state breach reaching its own
  row. The real switch-on/switch-off builds are test_refusal_pairs.py's. Since the
  web server's move to vtrux/web_ota (2026-12-05) the OTA handler's can_disable
  is in vtrux/wican's begin hook, wican_gate_begin, not in upload_post_handler.
"""

import os
import shutil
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
import gi_paths  # noqa: E402  remove_tree (AGENTS.md "Removing scratch")

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import build_output as BO                                          # noqa: E402
import build_switches as BS                                        # noqa: E402

TMP = os.path.join(BO.WORKTREE, "scratch", "build-checks", "test_switch_rows")   # not beside this file (0d finding 6)


def rows_of(fn, *a):
    BO.rows.clear()
    fn(*a)
    return {name: ok for name, ok, _d, _r in BO.rows}


def image(name, payload):
    p = os.path.join(TMP, name)
    with open(p, "wb") as fh:
        fh.write(b"\x00" * 64 + payload + b"\x00" * 64)
    return p


def rule_checks():
    """The table's declarative rules, through check_test_only_refused and judge_rule."""
    TR = "every test-only switch has a refusal row"
    out = []
    os.makedirs(TMP, exist_ok=True)
    try:
        BS.SWITCHES = {"B": (BS.TEST, None, "why", [{"bin_strings_absent": ["/gi_marker"]}])}
        for label, payload, want in (("a clean image passes", b"nothing here", True),
                                     ("an image carrying the string fails", b"x /gi_marker x", False)):
            BO.rows.clear()
            BO.check_test_only_refused(image("r.bin", payload))
            got = {n: ok for n, ok, _d, _r in BO.rows}
            out.append(("rules: string absent, %s" % label, got.get(TR) is want))
        BO.rows.clear()
        BO.check_test_only_refused(None)
        out.append(("rules: no image is NO REF, not a pass", {n: ok for n, ok, _d, _r in BO.rows}.get(TR) is None))
        BS.SWITCHES = {"B": (BS.TEST, None, "why", [{"elf_symbols_absent": ["x_init"]}])}
        BO.rows.clear()
        BO.check_test_only_refused(image("noelf.bin", b"clean"))
        out.append(("rules: an ELF rule with no ELF beside the image is NO REF",
                    {n: ok for n, ok, _d, _r in BO.rows}.get(TR) is None))
        BS.SWITCHES = {"B": (BS.TEST, None, "why", [])}
        BO.rows.clear()
        BO.check_test_only_refused(image("r.bin", b"clean"))
        out.append(("rules: an entry with no rules fails", {n: ok for n, ok, _d, _r in BO.rows}.get(TR) is False))
        j = BO.judge_rule
        out.append(("judge_rule: whole ELF names, and prefixes",
                    [j({"elf_symbols_absent": ["mqtt_init"]}, b"", s, "p", {})[0] for s in
                     ({"mqtt_init"}, {"mqtt_init_x"}, set())] == [False, True, True]
                    and j({"elf_symbol_prefixes_absent": ["esp_mqtt_"]}, b"", {"esp_mqtt_client_init"}, "p", {})[0]
                    is False))
        out.append(("judge_rule: the project-name token is a whole '_' token",
                    [j({"project_name_token_absent": "_rt"}, b"", set(), n, {})[0] for n in
                     ("wican-fw_obd_x_man_rt", "x_rt_DIAG", "x_rtc", "x_art")] == [False, False, True, True]))
        out.append(("judge_rule: a project row counts only if this run produced it",
                    [j({"project_row": "r"}, b"", set(), "p", prod)[0] for prod in ({"r": True}, {"q": True})]
                    == [True, False]))
        # the rows file: an image with a descriptor and an embedded ELF hash
        desc = bytearray(0x120)
        desc[0x20:0x24] = BO.struct.pack("<I", BO.APP_DESC_MAGIC)
        desc[0x50:0x55] = b"proj\0"
        desc[0xB0:0xD0] = bytes(range(32))           # esp_app_desc_t.app_elf_sha256, image offset 0x20 + 0x90
        p = os.path.join(TMP, "img.bin")
        with open(p, "wb") as fh:
            fh.write(bytes(desc))
        BO.rows.clear()
        BO.row("good row", True, "")
        BO.row("bad row", False, "")
        BO.row("noref row", None, "", ref_missing=True)
        BO.row("twice", False, "")
        BO.row("twice", True, "")
        f = BO.write_project_rows(p)
        import json
        d = json.load(open(f)) if f else {}
        out.append(("rows file: beside the image, with its embedded ELF hash",
                    f == os.path.join(TMP, BO.ROWS_FILE) and d.get("image_hash") == bytes(range(32)).hex()))
        out.append(("rows file: PASS, FAIL, NO REF as FAIL, a repeated name FAIL if any failed",
                    d.get("rows") == {"good row": "PASS", "bad row": "FAIL", "noref row": "FAIL", "twice": "FAIL"}))
        out.append(("rows file: not written for an image with no descriptor",
                    BO.write_project_rows(image("nodesc.bin", b"" * 0x120)) is None))
    finally:
        gi_paths.remove_tree(TMP)
    return out


def main():
    gi_paths.remove_tree(TMP)
    os.makedirs(TMP)
    checks = []
    try:
        clean = rows_of(BO.check_no_restart_test, image("clean.bin", b"some ordinary image text"))
        checks.append(("restart test: a clean image passes the image row",
                       clean.get("no restart test feature in the image") is True))
        checks.append(("restart test: no ELF beside the image is NO REF, not a pass",
                       clean.get("no restart test symbols in the ELF") is None))
        for k, m in enumerate(BO.RESTART_TEST_MARKERS):
            r = rows_of(BO.check_no_restart_test, image("m%d.bin" % k, b"text " + m + b" text"))
            checks.append(("restart test: marker %r alone fails the image row" % m.decode(),
                           r.get("no restart test feature in the image") is False))
        checks.append(("restart test: _rt is a whole token, not a substring",
                       [bool(BO.RT_TOKEN.search(n)) for n in ("wican-fw_obd_a3394ca_man_rt", "x_rt_DIAG", "x_rtc",
                                                              "x_art", "wican-fw_obd_a3394ca_man")]
                       == [True, True, False, False, False]))
        missing = rows_of(BO.check_no_restart_test, os.path.join(TMP, "absent.bin"))
        checks.append(("restart test: an unreadable image is NO REF",
                       missing.get("no restart test feature in the image") is None))
    finally:
        gi_paths.remove_tree(TMP)

    real_scan, real_table, real_triggers, real_record = BS.scan, BS.SWITCHES, BS.TRIGGERS, BS.read_record
    ok_t = {"A": (BS.SHIP, None, "why", None), "B": (BS.TEST, None, "why", [{"project_row": "row b"}])}
    try:
        def drive(found, table):
            # classify() reads TRIGGERS too, so a substituted table needs triggers
            # that match it: one per test-only entry, as the real tables have
            BS.read_record = lambda repo, build_dir, run=None: None
            BS.scan = lambda repo=None, record=None: found
            BS.SWITCHES = table
            BS.TRIGGERS = {s: {"probes": (("GET", "/x"),)} for s, e in table.items() if e[0] == BS.TEST}
            return rows_of(BO.check_switches_classified)
        r = drive({"A": ["x:1"], "B": ["y:2"]}, ok_t)
        checks.append(("classified: a full, clean table passes all three rows",
                       [r.get(n) for n in ("every build-time switch classified", "no stale switch entries",
                                           "switch table well-formed")] == [True, True, True]))
        r = drive({"A": ["x:1"], "B": ["y:2"], "C": ["z:3"]}, ok_t)
        checks.append(("classified: an unlisted symbol fails 'classified' and only that",
                       [r.get(n) for n in ("every build-time switch classified", "no stale switch entries",
                                           "switch table well-formed")] == [False, True, True]))
        r = drive({"A": ["x:1"]}, ok_t)
        checks.append(("classified: a stale entry fails 'no stale' and only that",
                       [r.get(n) for n in ("every build-time switch classified", "no stale switch entries",
                                           "switch table well-formed")] == [True, False, True]))
        r = drive({"A": ["x:1"]}, {"A": (BS.TEST, None, "why", None)})
        checks.append(("classified: a test-only entry with no refusal fails 'well-formed'",
                       r.get("switch table well-formed") is False))
        def no_record(repo, build_dir, run=None):
            raise BS.RecordError("no build.ninja")
        BS.read_record = no_record
        BO.rows.clear()
        BO.check_switches_classified()
        got = {n: ok for n, ok, _d, _r in BO.rows}
        checks.append(("classified: an unusable build record FAILS the row, never a fallback",
                       got.get("every build-time switch classified") is False))

        BS.SWITCHES = ok_t
        BO.rows.clear()
        BO.row("row b", True, "")
        BO.check_test_only_refused()
        got = {n: ok for n, ok, _d, _r in BO.rows}
        checks.append(("refused: a test-only switch whose row ran passes",
                       got.get("every test-only switch has a refusal row") is True))
        BO.rows.clear()
        BO.row("some other row", True, "")
        BO.check_test_only_refused()
        got = {n: ok for n, ok, _d, _r in BO.rows}
        checks.append(("refused: a test-only switch whose row did not run fails",
                       got.get("every test-only switch has a refusal row") is False))
        BS.SWITCHES = {"A": (BS.SHIP, None, "why", None)}
        BO.rows.clear()
        BO.check_test_only_refused()
        got = {n: ok for n, ok, _d, _r in BO.rows}
        checks.append(("refused: a shipping variant needs no refusal row",
                       got.get("every test-only switch has a refusal row") is True))
        SR = "every stock feature off in this product has a refusal row"
        BS.SWITCHES = {"S": (BS.STOCK, None, "why", [{"project_row": "row s"}])}
        BO.rows.clear()
        BO.row("row s", True, "")
        BO.check_test_only_refused()
        got = {n: ok for n, ok, _d, _r in BO.rows}
        checks.append(("refused: a stock feature whose row ran passes", got.get(SR) is True))
        BO.rows.clear()
        BO.row("some other row", True, "")
        BO.check_test_only_refused()
        got = {n: ok for n, ok, _d, _r in BO.rows}
        checks.append(("refused: a stock feature whose row did not run fails", got.get(SR) is False))
        checks.extend(rule_checks())
    finally:
        BS.scan, BS.SWITCHES, BS.TRIGGERS, BS.read_record = real_scan, real_table, real_triggers, real_record
        BO.rows.clear()

    checks.extend(stock_checks())

    # The real pair: images of one commit built with and without the switch, each
    # with its ELF beside it. Only this exercises the ELF half of the row.
    if "--pair" in sys.argv:
        on, off = sys.argv[sys.argv.index("--pair") + 1:sys.argv.index("--pair") + 3]
        r_on, r_off = rows_of(BO.check_no_restart_test, on), rows_of(BO.check_no_restart_test, off)
        names = ["no restart test feature in the image", "no restart test symbols in the ELF"]
        if "--with-name" in sys.argv:
            names.append("project name is not a restart test build")
        for n in names:
            checks.append(("pair: %r fails on the switch-on image" % n, r_on.get(n) is False))
            checks.append(("pair: %r passes on the switch-off image" % n, r_off.get(n) is True))
        BO.rows.clear()

    fails = 0
    for name, ok in checks:
        print("  %-4s %s" % ("ok" if ok else "FAIL", name))
        fails += 0 if ok else 1
    print("PASS" if not fails else "FAIL: %d" % fails)
    return 1 if fails else 0


DISASM = """
42000100 <apply_mode>:
42000104:\tjal\tra,42000900 <can_enable>
42000108:\t0e2080ef          \tjal\tra,42000980 <can_disable>
42000200 <gen_inhibit_task>:
42000204:\tj\t42000980 <can_disable>
42000300 <wican_gate_begin>:
42000304:\tjalr\tra,-12(ra) # 42000980 <can_disable>
42000308:\taddi\ta0,a0,256 # 42000900 <can_enable>
42000900 <can_enable>:
42000904:\tbeqz\ta0,42000910 <can_enable+0x10>
42000908:\tj\t42000900 <can_enable>
42000980 <can_disable>:
42000984:\tret
"""
# Xtensa's shapes (the WiCAN Pro, 2026-12-29), as the S3's objdump prints them: a near call8, a
# far one through a literal, in both line shapes; a literal of another function, an address
# inside the target, and data.
DISASM_XTENSA = """
4200bb68 <apply_mode>:
4200bc2c:\tcall8\t42017d38 <can_disable>
4200bc30:\t0c2181        \tcall8\t42017d38 <can_disable>
42002f54 <esp_restart>:
42002f72:\tl32r\ta8, 4200008c <_stext+0x6c> (40376ad8 <__wrap_esp_restart_noos>)
42002f75:\tcallx8\ta8
42003bec <panic_restart>:
42003bef:\tffd581        \tl32r\ta8, 4200008c <_stext+0x6c> (40376ad8 <__wrap_esp_restart_noos>)
42003bf2:\t0008e0        \tcallx8\ta8
42003c00 <other>:
42003c02:\tl32r\ta8, 42000090 <can_disable> (40376ae0 <__wrap_esp_restart_noos+0x8>)
42003c05:\tl32r\ta9, 42000094 <can_disable> (50000000 <s_rec>)
42003c08:\tbeqz\ta9, 42017d38 <can_disable>
42003c0b:\tl32r\ta9, 42000098 <can_disable>
"""
PRODUCT_SITES = {"can_enable": {"apply_mode": 1},
                 "can_disable": {"apply_mode": 1, "gen_inhibit_task": 1, "wican_gate_begin": 1},
                 "can_port_stock_enable": {"apply_mode": 1}, "can_port_up": {"can_port_stock_enable": 1},
                 "can_port_down": {"can_disable": 1}, "can_port_configure": {"can_port_stock_enable": 1},
                 "can_port_flush_rx": {"can_port_stock_enable": 1},
                 "can_flush_rx": {}, "can_send": {}}


def stock_checks():
    out = []
    s = BO.call_sites(DISASM, ("can_enable", "can_disable", "can_send"))
    out.append(("call_sites: jal, j and a commented jalr counted, by caller, in both line shapes",
                s["can_disable"] == {"apply_mode": 1, "gen_inhibit_task": 1, "wican_gate_begin": 1}))
    out.append(("call_sites: a branch to <can_enable+0x10>, its own self-jump and an address taken (addi) are not call sites",
                s["can_enable"] == {"apply_mode": 1}))
    out.append(("call_sites: a target never called is empty", s["can_send"] == {}))
    s = BO.call_sites(DISASM_XTENSA, ("can_disable", BO.RESTART_WRAP))
    out.append(("call_sites, Xtensa: call8 counted in both line shapes; a branch to the target, or a literal "
                "whose own place has its name, is not a call site", s["can_disable"] == {"apply_mode": 2}))
    out.append(("call_sites, Xtensa: a far call, its target loaded from a literal, counted in both line "
                "shapes; an address inside the target is not",
                s[BO.RESTART_WRAP] == {"esp_restart": 1, "panic_restart": 1}))
    nm = "42000100 T apply_mode\n42000200 t gen_inhibit_task\n         U printf\n"
    out.append(("defined_symbols: defined names only", BO.defined_symbols(nm) == {"apply_mode", "gen_inhibit_task"}))

    base = {"apply_mode", "gen_inhibit_task", "wican_gate_begin", "can_enable", "can_disable", "app_main",
            "wican_init", "wican_start"}

    def rows(defined=(), sites=None):
        return {n: (ok, det) for n, ok, det in BO.stock_rows(base | set(defined), sites or PRODUCT_SITES)}

    r = rows()
    out.append(("stock_rows: the product shape passes every row", all(ok for ok, _ in r.values())
                and len(r) == len(BO.STOCK_FEATURES) + 3))
    for flag, name, syms, prefixes in BO.STOCK_FEATURES:
        for sym in syms:
            r = rows({sym})
            out.append(("stock_rows: %s alone fails %r, naming %s" % (sym, name, flag),
                        r[name][0] is False and flag in r[name][1]
                        and sum(1 for ok, _ in r.values() if not ok) == 1))
        for p in prefixes:
            r = rows({p + "init"})
            out.append(("stock_rows: a %s* name fails %r" % (p, name), r[name][0] is False))
    # the start-up's functions (spec 3.3): app_main, and since port step 1a the stock
    # boot branches in vtrux/wican's wican_init()/wican_start()
    for fn in ("app_main", "wican_init", "wican_start"):
        sites = dict(PRODUCT_SITES, can_enable={"apply_mode": 1, fn: 1})
        r = rows(sites=sites)
        out.append(("stock_rows: %s calling can_enable fails the boot-enable row, naming it" % fn,
                    r[BO.REALDASH_ROW][0] is False and fn in r[BO.REALDASH_ROW][1]))
        out.append(("stock_rows: ... and the bus-state row", r[BO.BUS_STATE_ROW][0] is False))
        # the port's own functions (2026-12-29): the product's apply_mode() calls the
        # reporting form, can_port_stock_enable(), and no image has a can_enable()
        for e in ("can_port_stock_enable", "can_port_up"):
            r = rows(sites=dict(PRODUCT_SITES, **{e: dict(PRODUCT_SITES[e], **{fn: 1})}))
            out.append(("stock_rows: %s calling %s fails the boot-enable and the bus-state row" % (fn, e),
                        r[BO.REALDASH_ROW][0] is False and fn in r[BO.REALDASH_ROW][1]
                        and r[BO.BUS_STATE_ROW][0] is False))
    out.append(("stock_rows: the boot-enable row is the name vtrux/wican's table gives RealDash",
                BO.REALDASH_ROW == "no boot-time bus enable at start-up"))
    # shared/wican W19 (2026-12-09): every caller of the stored wifi_mode's getter fails the
    # station row, naming the caller and the switch; the static Wi-Fi start inlined into
    # wican_start counts as much as the Wi-Fi start itself
    for caller in ("wican_wifi_start", "wican_start", "app_main"):
        sites = dict(PRODUCT_SITES, **{BO.WIFI_MODE_GETTER: {caller: 1}})
        r = rows(sites=sites)
        out.append(("stock_rows: %s calling %s fails the station row, naming it and the switch"
                    % (caller, BO.WIFI_MODE_GETTER),
                    r[BO.STATION_ROW][0] is False and caller in r[BO.STATION_ROW][1]
                    and "WICAN_FEATURE_STATION" in r[BO.STATION_ROW][1]
                    and sum(1 for ok, _ in r.values() if not ok) == 1))
    out.append(("stock_rows: the station row passes with the getter defined but never called",
                rows({BO.WIFI_MODE_GETTER}, dict(PRODUCT_SITES, **{BO.WIFI_MODE_GETTER: {}}))[BO.STATION_ROW][0]
                is True))
    out.append(("stock_rows: the station row is the name vtrux/wican's table gives WICAN_FEATURE_STATION",
                BO.STATION_ROW == "the Wi-Fi start reads no stored wifi_mode"))
    s = BO.call_sites("42000100 <wican_start>:\n42000104:\tjal\tra,42000500 <config_server_get_wifi_mode>\n"
                      "42000500 <config_server_get_wifi_mode>:\n42000504:\tret\n", (BO.WIFI_MODE_GETTER,))
    out.append(("call_sites: the getter's call from wican_start is found", s[BO.WIFI_MODE_GETTER] == {"wican_start": 1}))

    # spec 12.4 "The restart guard is linked" (2026-12-09): the shape of b4700450's man ELF passes
    guard_sites = {BO.RESTART_REAL: {BO.RESTART_WRAP: 1},
                   BO.RESTART_WRAP: {"call_start_cpu0": 1, "esp_restart": 1, "panic_restart": 1}}
    guard_def = {BO.RESTART_WRAP, BO.RESTART_REAL, "esp_restart", "panic_restart"}
    n, ok, det = BO.restart_guard_row(guard_def, guard_sites)
    out.append(("restart guard: the linked shape passes, and the row has the spec row's name",
                ok is True and n == "the restart guard is linked"))
    n, ok, det = BO.restart_guard_row(guard_def - {BO.RESTART_WRAP}, guard_sites)
    out.append(("restart guard: no wrapper defined fails", ok is False and BO.RESTART_WRAP in det))
    unwrapped = {BO.RESTART_REAL: {"call_start_cpu0": 1, "esp_restart": 1, "panic_restart": 1}, BO.RESTART_WRAP: {}}
    n, ok, det = BO.restart_guard_row({BO.RESTART_REAL, "esp_restart", "panic_restart"}, unwrapped)
    out.append(("restart guard: an image without the wrap (the real function called directly) fails",
                ok is False and "esp_restart" in det))
    for extra in ("esp_restart", "panic_restart", "my_reset"):
        s2 = {BO.RESTART_REAL: {BO.RESTART_WRAP: 1, extra: 1}, BO.RESTART_WRAP: guard_sites[BO.RESTART_WRAP]}
        n, ok, det = BO.restart_guard_row(guard_def, s2)
        out.append(("restart guard: %s calling the real function too fails, naming it" % extra,
                    ok is False and extra in det))
    for gone in BO.RESTART_PATHS:
        s2 = {BO.RESTART_REAL: {BO.RESTART_WRAP: 1},
              BO.RESTART_WRAP: {k: 1 for k in guard_sites[BO.RESTART_WRAP] if k != gone}}
        n, ok, det = BO.restart_guard_row(guard_def, s2)
        out.append(("restart guard: %s not calling the wrapper fails, naming it" % gone, ok is False and gone in det))
    n, ok, det = BO.restart_guard_row(guard_def, {BO.RESTART_REAL: {}, BO.RESTART_WRAP: guard_sites[BO.RESTART_WRAP]})
    out.append(("restart guard: a wrapper that never calls the real function fails", ok is False))
    # the OTA handler's begin hook may tear the bus down, never bring it up; and since the
    # web server's move to vtrux/web_ota (2026-12-05) the upload handler itself is no
    # longer an allowed caller: its teardown goes through the hook
    for fn, caller in (("can_disable", "elm327_set_protocol"), ("can_enable", "mqtt_parse_data"),
                       ("can_enable", "wican_gate_begin"), ("can_disable", "upload_post_handler"),
                       ("can_port_stock_enable", "wican_gate_begin"), ("can_port_up", "gen_inhibit_task"),
                       ("can_port_down", "upload_post_handler"), ("can_port_configure", "config_server_init"),
                       ("can_port_flush_rx", "gen_inhibit_task")):
        sites = dict(PRODUCT_SITES, **{fn: dict(PRODUCT_SITES[fn], **{caller: 1})})
        r = rows(sites=sites)
        out.append(("stock_rows: %s from %s fails the bus-state row, naming it" % (fn, caller),
                    r[BO.BUS_STATE_ROW][0] is False and caller in r[BO.BUS_STATE_ROW][1]))
    # an image with the engine monitor module (2026-12-30, spec 8.1, engine-monitor SPEC M8.4): the worker's
    # function for it installs and releases the driver, in such an image only, and nothing more is allowed
    em = dict(PRODUCT_SITES, can_disable=dict(PRODUCT_SITES["can_disable"], gen_inhibit_apply_engmon=1),
              can_port_stock_enable=dict(PRODUCT_SITES["can_port_stock_enable"], gen_inhibit_apply_engmon=1))
    judged = lambda sites, engmon: {n: ok for n, ok, _d in BO.stock_rows(base, sites, engmon)}[BO.BUS_STATE_ROW]     # noqa: E731
    out.append(("stock_rows: the module's image may install and release the driver for it", judged(em, True) is True))
    out.append(("stock_rows: ... and an image without the module may not", judged(em, False) is False))
    for fn, caller in (("can_port_up", "gen_inhibit_apply_engmon"), ("can_disable", "em_web_arm"), ("can_port_stock_enable", "em_tick"),
                       ("can_port_flush_rx", "gen_inhibit_apply_engmon")):
        out.append(("stock_rows: in the module's image too, %s from %s fails the bus-state row" % (fn, caller),
                    judged(dict(em, **{fn: dict(em[fn], **{caller: 1})}), True) is False))
    for absent in BO.BUS_STATE_ABSENT:
        r = rows({absent})
        out.append(("stock_rows: %s in the image fails the bus-state row" % absent,
                        r[BO.BUS_STATE_ROW][0] is False and absent in r[BO.BUS_STATE_ROW][1]))

    img = bytes(1) + b"product image" + bytes(1) + b"gen_inhibit" + bytes(1)
    r = {n: ok for n, ok, _d in BO.stock_image_rows(img)}
    out.append(("stock_image_rows: an image with no marker passes every row",
                all(r.values()) and len(r) == len(BO.STOCK_IMAGE_MARKERS)))
    for flag, name, markers in BO.STOCK_IMAGE_MARKERS:
        for m in markers:
            r = {n: (ok, d) for n, ok, d in BO.stock_image_rows(img + m + bytes(1))}
            out.append(("stock_image_rows: %r alone fails %r, naming %s" % (m.decode(), name, flag),
                        r[name][0] is False and flag in r[name][1]
                        and sum(1 for ok, _ in r.values() if not ok) == 1))
    return out


if __name__ == "__main__":
    sys.exit(main())
