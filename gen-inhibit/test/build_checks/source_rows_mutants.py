"""Mutants of the build checks' port step 1a changes (the stock code in vtrux/wican,
2026-10-29) and step 1b's (the CAN port in vtrux/can_port and vtrux/twai_port, can.c gone,
2026-10-31; m13-m20) and the web server's move to vtrux/web_ota (shared tag 2026.12.04.5,
2026-12-05; m21-m24): each must make its test fail -- test_source_rows.py, test_switch_rows.py,
test_build_switches.py or test_refusal_tables.py. m00 is build_output.py and t01 the
project's vtrux_checks.json as they were before the change (gen-inhibit/main a287e1c).
Controls first: each test passes on an unmutated copy. The copies go under the worktree's
scratch/build-checks/source_rows_mutants/ and are removed at the end.

    py -3.14 -B gen-inhibit/test/build_checks/source_rows_mutants.py"""

import os
import shutil
import subprocess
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
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))   # the worktree root
BEFORE = "a287e1c"                                            # gen-inhibit/main before the change
PROJECT_REL = "gen-inhibit"
SRC = os.path.join(ROOT, PROJECT_REL)
BC = os.path.join("test", "build_checks")

SR = "test_source_rows.py"
SW = "test_switch_rows.py"
BS = "test_build_switches.py"
MUTANTS = [
    # (name, file under build_checks, old, new, test)
    ("m01_shared_files_not_scanned", "build_output.py",
     "                if BS._inside(a, comp) and a.endswith((\".c\", \".h\")):",
     "                if False:", SR),
    ("m02_missing_component_accepted", "build_output.py",
     "    if missing:\n        return None, \"the build's record names no file compiled from",
     "    if False:\n        return None, \"the build's record names no file compiled from", SR),
    ("m03_headers_not_scanned", "build_output.py",
     "                if BS._inside(a, comp) and a.endswith((\".c\", \".h\")):",
     "                if BS._inside(a, comp) and a.endswith(\".c\"):", SR),
    ("m04_main_only_compiled", "build_output.py",
     "        if f.endswith((\".c\", \".h\")):\n            out[\"main/\" + f]",
     "        if f in (\"gen_inhibit.c\", \"main.c\") and f.endswith((\".c\", \".h\")):\n            out[\"main/\" + f]", SR),
    ("m05_probe_not_exempt", "build_output.py",
     "        if rel in allowed or rel == PROBE:", "        if rel in allowed:", SR),
    ("m06_wifi_from_main", "build_output.py",
     "    wifi_c = os.path.join(wifi_dir, \"wifi_network.c\") if wifi_dir else None",
     "    wifi_c = os.path.join(project_path(build_dir or os.path.join(REPO, \"build\")), \"main\", \"wifi_network.c\")", SR),
    ("m07_every_managed_component", "build_output.py",
     "            for n in names if isinstance(n, str)}",
     "            for n in list(names) + [\"espressif/mdns\"] if isinstance(n, str)}", SR),
    ("m08_stale_records_counted", "build_output.py",
     "        for p in BS.parse_deps(d.stdout):",
     "        for p in [l.strip() for l in d.stdout.splitlines() if l.startswith(\"    \")]:", SR),
    ("m09_record_failure_skipped", "build_output.py",
     "        if d.returncode != 0:\n            return None, \"ninja -t deps in %s failed\" % folder",
     "        if d.returncode != 0:\n            continue", SR),
    ("m10_startup_is_app_main_only", "build_output.py",
     "STARTUP = (\"app_main\", \"wican_init\", \"wican_start\")", "STARTUP = (\"app_main\",)", SW),
    ("m11_old_row_name", "build_output.py",
     "REALDASH_ROW = \"no boot-time bus enable at start-up\"",
     "REALDASH_ROW = \"no boot-time bus enable in app_main\"", SW),
    ("m12_wired_check_on_repo", "build_output.py",
     "    gi = files.get(\"main/gen_inhibit.c\", \"\")",
     "    gi = os.path.join(REPO, \"main\", \"gen_inhibit_none.c\")", SR),
    # port step 1b
    ("m13_gen_inhibit_may_transmit", "build_output.py",
     "    allowed = {TWAI_PORT_C: 1}", "    allowed = {TWAI_PORT_C: 1, \"main/gen_inhibit.c\": 1}", SR),
    ("m14_owner_limit_dropped", "build_output.py",
     "        if n > limit:", "        if False:", SR),
    ("m15_abort_site_anywhere", "build_output.py",
     "    in_ll = dict(hits).get(ll, [])\n", "    in_ll = hits[0][1] if hits else []\n", SR),
    ("m15b_a_second_file_too", "build_output.py",
     "    if not (len(hits) == 1 and in_ll.count(t8) == 1\n", "    if not (in_ll.count(t8) == 1\n", SR),
    ("m16_port_abort_call_not_required", "build_output.py",
     "    if wired and not port_calls:", "    if False:", SR),
    ("m17_rx_from_repo", "build_output.py",
     "    gi_c = os.path.join(project, \"main\", \"gen_inhibit.c\")",
     "    gi_c = os.path.join(REPO, \"main\", \"gen_inhibit.c\")", SR),
    ("m18_rx_any_assignment", "build_output.py",
     r'            if re.search(r"rx_queue_len\s*=\s*%s\b" % RXQ, s):',
     r'            if re.search(r"rx_queue_len\s*=", s):', SR),
    ("m19_rx_depth_32", "build_output.py",
     "        row(RXQ_ROW, fw_depth >= 64,", "        row(RXQ_ROW, fw_depth >= 32,", SR),
    ("m20_rx_comments_count", "build_output.py",
     # the RX loop's comment skip dropped (the WiFi loop's, with the same lines, is not)
     "                continue\n            if re.search(r\"rx_queue_len",
     "                pass\n            if re.search(r\"rx_queue_len", SR),
    # the web server's move to vtrux/web_ota (shared tag 2026.12.04.5, 2026-12-05)
    ("m21_wifi_from_wican_only", "build_output.py",
     "    wifi_home = WEB_OTA if WEB_OTA in folders else WICAN", "    wifi_home = WICAN", SR),
    ("m22_wifi_wican_rescues", "build_output.py",
     "    wifi_home = WEB_OTA if WEB_OTA in folders else WICAN",
     "    wifi_home = WEB_OTA if WEB_OTA in folders and os.path.exists(os.path.join(folders[WEB_OTA], "
     "\"wifi_network.c\")) else WICAN", SR),
    ("m23_bus_old_ota_caller", "build_output.py",
     "    \"can_disable\": (\"apply_mode\", \"gen_inhibit_task\", \"wican_gate_begin\"),",
     "    \"can_disable\": (\"apply_mode\", \"gen_inhibit_task\", \"upload_post_handler\"),", SW),
    ("m24_bus_both_ota_callers", "build_output.py",
     "    \"can_disable\": (\"apply_mode\", \"gen_inhibit_task\", \"wican_gate_begin\"),",
     "    \"can_disable\": (\"apply_mode\", \"gen_inhibit_task\", \"wican_gate_begin\", \"upload_post_handler\"),", SW),
    # the two boards (the port to the WiCAN Pro, 2026-12-29)
    ("m25_board_from_the_list", "build_output.py",
     "    for b in board_ref.BOARDS:\n        shared.pop(board_ref.component(b), None)\n"
     "    shared[board_ref.component(board)] = board_ref.managed_folder(project, board)\n", "", SR),
    ("m26_other_board_kept", "build_output.py",
     "    for b in board_ref.BOARDS:\n        shared.pop(board_ref.component(b), None)\n", "", SR),
    ("m27_file_gone_passes", "build_output.py", "    if gone:\n", "    if False:\n", SR),
    ("m28_abort_in_the_c3_file", "build_output.py",
     "    ll = TWAI_PORT_LL % chip\n", "    ll = TWAI_PORT_LL % \"esp32c3\"\n", SR),
    ("m29_unknown_chip_is_the_obd", "build_output.py",
     "    board = board_of_build(build_dir)\n    if board is None:\n        return None,",
     "    board = board_of_build(build_dir) or \"wican_v3\"\n    if board is None:\n        return None,", SR),
    ("m30_far_calls_not_seen", "build_output.py",
     "        if mnem == \"l32r\":", "        if False:", SW),
    ("m31_near_xtensa_calls_not_seen", "build_output.py",
     "                   \"call0\", \"call4\", \"call8\", \"call12\")", "                   )", SW),
    ("m32_literals_own_place_counted", "build_output.py",
     "            tgt = m.group(1) if m else None", "            tgt = re.findall(r\"<([^>]+)>\", ln)[0]", SW),
    ("m33_port_enable_not_held", "build_output.py",
     "    \"can_port_stock_enable\": (\"port_to\", \"can_enable\"),\n", "", SW),
    ("m34_port_enable_at_boot_not_seen", "build_output.py",
     "BUS_ENABLES = (\"can_enable\", \"can_port_stock_enable\", \"can_port_up\")", "BUS_ENABLES = (\"can_enable\",)", SW),
    # one way to the port, for every module (spec 3.4, 2026-12-31)
    ("m42_the_old_way_to_the_port_still_let_through", "build_output.py", "    \"can_disable\": (\"port_to\", ", "    \"can_disable\": (\"port_to\", \"apply_mode\", ", SW),
    ("m43_a_modules_own_way_to_the_port", "build_output.py", "    \"can_port_stock_enable\": (\"port_to\", ", "    \"can_port_stock_enable\": (\"port_to\", \"inh_apply\", ", SW),
    # the S3's two more abort sites (spec 12.4, user, 2026-12-29, Q179)
    ("m35_kept_switch_not_looked_for", "build_output.py", "    if extra and keeps:\n", "    if False:\n", SR),
    ("m36_kept_switch_in_a_comment_counts", "build_output.py",
     "% KEPT_SWITCH, _code_of(files[rel])))", "% KEPT_SWITCH, open(files[rel]).read()))", SR),
    ("m37_any_function_of_the_s3_file", "build_output.py", "and set(extra) <= set(t17)):", "and t17):", SR),
    ("m38_a_t17_site_twice", "build_output.py", "            and len(set(extra)) == len(extra) and", "            and", SR),
    ("m39_t8_site_may_be_missing", "build_output.py", "in_ll.count(t8) == 1\n", "in_ll.count(t8) <= 1\n", SR),
    ("m40_t17_on_the_obd", "build_output.py", "T17_ABORTS = {\"esp32c3\": (),",
     "T17_ABORTS = {\"esp32c3\": (\"twai_port_ll_abort\", \"twai_port_ll_reabort\"),", SR),
    ("m41_twai_ports_own_name_counts", "build_output.py", "if not rel.startswith(TWAI_PORT_DIR)\n", "if True\n", SR),
]
RT = "test_refusal_tables.py"
MUTANTS += [
    ("r01_component_tables_not_read", "test_refusal_pairs.py",
     "    for name, folder in sorted(shared.items()):", "    for name, folder in []:", RT),
    ("r02_missing_copy_accepted", "test_refusal_pairs.py",
     "            problems.append(\"no copy of %s at %s\" % (name, folder))\n", "", RT),
    ("r03_not_a_switch_proved", "test_refusal_pairs.py",
     "        out.update({s: e[0] for s, e in sw.items() if e[0] in (BS.TEST, BS.STOCK)})",
     "        out.update({s: e[0] for s, e in sw.items()})", RT),
    ("r04_bad_table_ignored", "test_refusal_pairs.py",
     "            problems.append(\"%s: %s\" % (p, e))\n", "", RT),
    ("r05_no_build_file_accepted", "test_refusal_pairs.py",
     "    if not shared:\n        problems.append(", "    if False:\n        problems.append(", RT),
    ("r06_project_table_dropped", "test_refusal_pairs.py",
     # the project's table left out of tables(), which table_switches() and the table-rule
     # stage both read (re-pointed 2026-10-31: e99236e moved the line from table_switches())
     "    out = [(\"project table\", BS.SWITCHES)]",
     "    out = []", RT),
    # the two boards (2026-12-29)
    ("r07_other_board_kept", "test_refusal_pairs.py",
     "            shared.pop(BO.board_ref.component(b), None)\n", "            pass\n", RT),
    ("r08_own_board_not_asked_for", "test_refusal_pairs.py",
     "        shared[BO.board_ref.component(board)] = BO.board_ref.managed_folder(project, board)\n", "", RT),
    ("r09_no_board_accepted", "test_refusal_pairs.py",
     "        problems.append(\"the build's record names no WiCAN board's chip\")\n", "        pass\n", RT),
]
TABLE_MUTANTS = [
    # the project's table as before the change: the stock switches are back in it
    ("t01_stock_switches_in_project_table", BS),
]


def copy(dst):
    gi_paths.remove_tree(dst)
    shutil.copytree(SRC, dst, ignore=shutil.ignore_patterns("__pycache__", "build", "build-*", "managed_components",
                                                            "runs", "scratch"))


def run(name, test, dst):
    env = dict(os.environ)
    # the copy is not beside the worktree root: point the wican lookup at the pinned checkout
    env["WICANDIR"] = WICANDIR
    r = subprocess.run([sys.executable, "-B", os.path.join(dst, BC, test)], capture_output=True, text=True,
                       env=env, cwd=ROOT)
    out = r.stdout + r.stderr
    bad = [ln for ln in out.splitlines() if ln.lstrip().startswith(("FAIL", "Traceback"))]
    if name == "control":
        verdict = "FAILS" if r.returncode else "passes"
    else:
        verdict = "killed" if r.returncode else "SURVIVED"
    print("== %s (%s): exit %d: %s" % (name, test, r.returncode, verdict))
    for ln in bad[:3]:
        print("   " + ln.strip()[:130])
    return r.returncode != 0


survivors = []
base = os.path.join(ROOT, "scratch", "build-checks", "source_rows_mutants")
WICANDIR = os.environ.get("WICANDIR") or subprocess.run(
    [sys.executable, os.path.join(SRC, "test", "gen_inhibit_shim", "wican_ref.py")],
    capture_output=True, text=True, check=True).stdout.strip()
# controls: each test passes on an unmutated copy, or its kills mean nothing
dst = os.path.join(base, "control")
copy(dst)
for test in (SR, SW, BS, RT):
    if run("control", test, dst):
        sys.exit("control: %s fails on an unmutated copy" % test)
# m00: build_output.py before the change
dst = os.path.join(base, "m00")
copy(dst)
old = subprocess.run(["git", "-C", ROOT, "show", "%s:%s/%s/build_output.py" % (BEFORE, PROJECT_REL, BC.replace(os.sep, "/"))],
                     capture_output=True, text=True, check=True).stdout
open(os.path.join(dst, BC, "build_output.py"), "w", newline="").write(old)
if not run("m00_before_the_change", SR, dst):
    survivors.append("m00")
for name, f, a, b, test in MUTANTS:
    dst = os.path.join(base, name)
    copy(dst)
    p = os.path.join(dst, BC, f)
    s = open(p, newline="").read()
    if s.count(a) != 1:
        sys.exit("%s: edit matches %d times" % (name, s.count(a)))
    open(p, "w", newline="").write(s.replace(a, b))
    if not run(name, test, dst):
        survivors.append(name)
for name, test in TABLE_MUTANTS:
    dst = os.path.join(base, name)
    copy(dst)
    old = subprocess.run(["git", "-C", ROOT, "show", "%s:%s/firmware/vtrux_checks.json" % (BEFORE, PROJECT_REL)],
                         capture_output=True, text=True, check=True).stdout
    open(os.path.join(dst, "firmware", "vtrux_checks.json"), "w", newline="").write(old)
    if not run(name, test, dst):
        survivors.append(name)
gi_paths.remove_tree(base)
print("survivors: %s" % (", ".join(survivors) or "none"))
sys.exit(1 if survivors else 0)
