#!/usr/bin/env python3
"""Part C3 on real images: the firmware repo's test/build_checks/test_refusal_pairs.py
run once on the right images (must PASS), then once per negative control, each of
which must FAIL on the check it targets (a FAIL elsewhere does not count).
Gen-inhibit tester, 2026-10-16 (adds the stock features and the AutoPID control).

    GI_FW=<project folder> py -3.14 refusal_pairs_runs.py --board wican_v3 --tree <WiCAN tree with build/<variant>/> \\
        --sha e3d9437 --out <file>

--board (2026-12-29) is the WiCAN board whose rows are proved (spec 12.4 "Per board"), by its
shared/boards name. The run is made in that board's own configuration: right after a build of
one of its variants, since both boards' builds share the tree's managed_components/. For
wican_pro every image that has a pro_* variant is that one (PRO), the product image among them.
The Pro has no variants with a stock feature, s3probe or forcefb on: those ON images stay the
OBD's, and the report says so.

Images are <tree>/build/<name>/wican-fw_<obd|pro>_man[_rt|_flt].bin, the variants
baseline_builds.py and .ps1 build through `vtrux_tools.py build <name>` since port stage
(b) (2026-11-28; build-tester-<name>/ before). The no-ELF control copies the product
image alone into the worktree's scratch/.

Since 2026-10-30 (known anomaly 8) the run also proves test_refusal_pairs.py's
table-rule stage, each switch's own table rules, with five more negatives: the product
image as SLCAN's ON and the SLCAN image as OFF (vtrux/wican's table's rule), the
product image as RXQ's ON (a project-table rule), the product image as RealDash's ON
(a project_row rule) and AutoPID's own image as its control.

Since 2026-12-04 (twai_port pinned at 2026.12.04.4) vtrux/twai_port's TWAI_PORT_S3_PROBE
and TWAI_PORT_FORCE_FALLBACK have C3 ON images, s3probe and forcefb, and four more
negatives, one per table rule: the product image as each switch's ON, and each
switch's image as OFF.

Since 2026-12-09 (shared/wican pinned at 2026.12.08.2, W19) vtrux/wican's
WICAN_FEATURE_STATION has its ON image, fstation, and two more negatives: the product
image as its ON (its project_row rule, the station row) and the fstation image as OFF.

Since 2026-12-30 (twai_port pinned at 2026.12.30.3, T23) TWAI_PORT_ABORT_IN_ARBITRATION has
its ON images, abortarb and pro_abortarb, and three more negatives, one per table rule: the
product image as its ON (twai_port's symbols), and its image as OFF (the project's page string
and name token).
"""
import argparse
import functools
import os
import shutil
import subprocess
import sys
import gi_board  # noqa: E402  the boards and their image names (2026-12-29)
import gi_paths  # noqa: E402  SeaDrive paths (goal-20 move, 2026-10-22)

FW = os.environ.get("GI_FW") or gi_paths.project_root()   # a project folder (gen-inhibit/ since port step 0d)
PAIRS = os.path.join(FW, "test", "build_checks", "test_refusal_pairs.py")
ON = {"RESTART_GUARD_TEST": "rt", "GI_INSTRUMENT_RXQ": "rxq", "TWAI_PORT_TXABORT_PROBE": "txabort",
      "GI_INSTRUMENT_ABORTWIN": "abortwin", "OTA_HEALTH_FAULT_INJECT": "flt", "WICAN_FEATURE_MQTT": "fmqtt",
      "WICAN_FEATURE_ELM327": "felm", "WICAN_FEATURE_AUTOPID": "fautopid", "WICAN_FEATURE_REALDASH": "frealdash",
      "WICAN_SLCAN_COMMANDS": "fslcan",     # vtrux/wican's table's (known anomaly 8, 2026-10-30)
      # vtrux/twai_port's table's T19 and T20 switches, C3 variants since its pin moved to
      # 2026.12.04.4 (gen-inhibit tester, 2026-12-04)
      "TWAI_PORT_S3_PROBE": "s3probe", "TWAI_PORT_FORCE_FALLBACK": "forcefb",
      # vtrux/wican's W19 switch (shared tag 2026.12.08.2), ON image fstation (gen-inhibit/main
      # b25fe99a; gen-inhibit tester, 2026-12-09)
      "WICAN_FEATURE_STATION": "fstation",
      # trip 6's W measurement (Q58), variant errtime (gen-inhibit/main b5917a46; gen-inhibit
      # tester, 2026-12-10)
      "GI_INSTRUMENT_ERRTIME": "errtime",
      # spec 6.5 force-inhibit (Q91), variant forceinh (gen-inhibit/main 155d6986; gen-inhibit tester,
      # 2026-12-13)
      "GI_FORCE_INHIBIT": "forceinh",
      # the bench measurements of the WiCAN Pro's port (gen-inhibit/implementor 7efe7e02; gen-inhibit tester,
      # 2026-12-29): the Pro's variant is the only one with it on, so it is both boards' ON image
      "GI_INSTRUMENT_BENCH": "pro_meas",
      # spec 12.4's abort in the arbitration field (Q199; twai_port T23), variant abortarb
      # (gen-inhibit/implementor 3afc2dd7; gen-inhibit tester, 2026-12-30)
      "TWAI_PORT_ABORT_IN_ARBITRATION": "abortarb"}
CONTROL = {"WICAN_FEATURE_AUTOPID": "fmqttelm"}
AP = "WICAN_FEATURE_AUTOPID"
# the Pro's own variant of an image named here by the OBD's (2026-12-29); one not in it is the OBD's
PRO = {"man": "pro_man", "rt": "pro_rt", "rxq": "pro_rxq", "txabort": "pro_uni_txabort", "abortwin": "pro_abortwin",
       "flt": "pro_flt", "errtime": "pro_errtime", "forceinh": "pro_forceinh", "abortarb": "pro_abortarb"}


def own(board, name):
    """The variant that stands for name in board's run."""
    return PRO.get(name, name) if board == "wican_pro" else name


def image(tree, name):
    """The one image of variant name: <tree>/build/<name>/ (shared/tools R31's dev build;
    port stage (b), 2026-11-28)."""
    hits = gi_board.image_files(os.path.join(tree, "build", name))
    if len(hits) != 1:
        raise SystemExit("build/%s: %d images" % (name, len(hits)))
    return hits[0]


def pair_args(tree, off="man", on=None, control=None, drop=(), board="wican_v3"):
    """test_refusal_pairs.py's arguments for board, the images named as the OBD's variants."""
    on = {sw: own(board, n) for sw, n in dict(ON, **(on or {})).items()}
    control = {sw: own(board, n) for sw, n in dict(CONTROL, **(control or {})).items()}
    a = ["--off", off if os.path.isabs(off) else image(tree, own(board, off))]
    for sw, n in sorted(on.items()):
        if sw not in drop:
            a += ["--on", "%s=%s" % (sw, image(tree, n))]
    for sw, n in sorted(control.items()):
        if ("control:" + sw) not in drop:
            a += ["--control", "%s=%s" % (sw, image(tree, n))]
    return a


def run(a):
    r = subprocess.run([sys.executable, "-B", PAIRS] + a, capture_output=True, text=True, timeout=1800)
    return r.returncode, r.stdout + r.stderr


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--board", required=True, choices=sorted(gi_board.BOARDS))
    ap.add_argument("--tree", required=True)
    ap.add_argument("--sha", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    t = args.tree
    argv = functools.partial(pair_args, board=args.board)
    noelf = os.path.join(gi_paths.scratch("refusal_pairs"), "noelf")
    os.makedirs(noelf)
    man = image(t, own(args.board, "man"))
    noelf_bin = os.path.join(noelf, os.path.basename(man))
    shutil.copy(man, noelf_bin)
    negatives = [
        ("wrong ON image: ELM327's image as MQTT's", argv(t, on={"WICAN_FEATURE_MQTT": "felm"}),
         "WICAN_FEATURE_MQTT ON: 'no MQTT feature in the image' fails naming it"),
        ("the product image as AutoPID's ON", argv(t, on={AP: "man"}),
         "WICAN_FEATURE_AUTOPID ON: 'no AutoPID feature in the image' fails"),
        ("the product image as RealDash's ON", argv(t, on={"WICAN_FEATURE_REALDASH": "man"}),
         "WICAN_FEATURE_REALDASH ON: 'no boot-time bus enable at start-up' fails"),
        ("a stock-feature image (MQTT) as OFF", argv(t, off="fmqtt"), "OFF: 'no MQTT feature in the ELF' passes"),
        ("an instrument image (rxq) as OFF", argv(t, off="rxq"), "OFF: 'no instrument symbols in the ELF' passes"),
        ("the fault-injection image as OFF", argv(t, off="flt"), "OFF: 'no OTA fault injection in the image' passes"),
        ("AutoPID's own ON image as its control", argv(t, control={AP: "fautopid"}),
         "WICAN_FEATURE_AUTOPID CONTROL: 'no AutoPID feature in the ELF' passes"),
        ("the product image as AutoPID's control", argv(t, control={AP: "man"}),
         "WICAN_FEATURE_AUTOPID CONTROL carries WICAN_FEATURE_MQTT"),
        ("no control for AutoPID", argv(t, drop=("control:" + AP,)),
         "every switch that cannot be built alone has a CONTROL image"),
        ("a stock feature left out (RealDash)", argv(t, drop=("WICAN_FEATURE_REALDASH",)),
         "every test-only switch and stock feature has an ON image"),
        ("an image without its ELF as OFF", argv(t, off=noelf_bin), "OFF: 'no MQTT feature in the ELF' passes"),
        # the tables' own rules (known anomaly 8, 2026-10-30)
        ("the product image as SLCAN's ON", argv(t, on={"WICAN_SLCAN_COMMANDS": "man"}),
         "WICAN_SLCAN_COMMANDS ON: vtrux/wican table rule elf_symbols_absent slcan_parse_str fails"),
        ("the SLCAN image as OFF", argv(t, off="fslcan"),
         "OFF: WICAN_SLCAN_COMMANDS vtrux/wican table rule elf_symbols_absent slcan_parse_str passes"),
        ("the product image as RXQ's ON (a project-table rule)", argv(t, on={"GI_INSTRUMENT_RXQ": "man"}),
         "GI_INSTRUMENT_RXQ ON: project table rule elf_symbols_absent"),
        ("the product image as RealDash's ON (a project_row rule)", argv(t, on={"WICAN_FEATURE_REALDASH": "man"}),
         "WICAN_FEATURE_REALDASH ON: vtrux/wican table rule project_row no boot-time bus enable at start-up fails"),
        ("AutoPID's own ON image as its control (its table rules)", argv(t, control={AP: "fautopid"}),
         "WICAN_FEATURE_AUTOPID CONTROL: vtrux/wican table rule"),
        # vtrux/twai_port's two C3 switches, one negative per table rule (2026-12-04)
        ("the product image as S3 probe's ON (its strings rule)", argv(t, on={"TWAI_PORT_S3_PROBE": "man"}),
         "TWAI_PORT_S3_PROBE ON: vtrux/twai_port table rule bin_strings_absent vtrux/twai_port S3 probe build"),
        ("the S3 probe image as OFF (its symbols rule)", argv(t, off="s3probe"),
         "OFF: TWAI_PORT_S3_PROBE vtrux/twai_port table rule elf_symbols_absent twai_port_s3_probe_build"),
        ("the product image as forced fallback's ON", argv(t, on={"TWAI_PORT_FORCE_FALLBACK": "man"}),
         "TWAI_PORT_FORCE_FALLBACK ON: vtrux/twai_port table rule elf_symbols_absent twai_port_force_fallback"),
        ("the forced-fallback image as OFF", argv(t, off="forcefb"),
         "OFF: TWAI_PORT_FORCE_FALLBACK vtrux/twai_port table rule elf_symbols_absent twai_port_force_fallback"),
        # vtrux/wican's W19 switch, its project_row rule (2026-12-09)
        ("the product image as STATION's ON (a project_row rule)", argv(t, on={"WICAN_FEATURE_STATION": "man"}),
         "WICAN_FEATURE_STATION ON: 'the Wi-Fi start reads no stored wifi_mode' fails"),
        ("the station image as OFF", argv(t, off="fstation"),
         "OFF: 'the Wi-Fi start reads no stored wifi_mode' passes"),
        # twai_port's T23 switch, one negative per table rule: twai_port's one, the project's two (2026-12-30)
        ("the product image as abort-in-arbitration's ON (its symbols rule)",
         argv(t, on={"TWAI_PORT_ABORT_IN_ARBITRATION": "man"}),
         "TWAI_PORT_ABORT_IN_ARBITRATION ON: vtrux/twai_port table rule elf_symbols_absent twai_port_abort_arb_build"),
        ("the abort-in-arbitration image as OFF (the page's string)", argv(t, off="abortarb"),
         "OFF: TWAI_PORT_ABORT_IN_ARBITRATION project table rule bin_strings_absent \"aborts_in_arbitration\""),
        ("the abort-in-arbitration image as OFF (the image's name)", argv(t, off="abortarb"),
         "OFF: TWAI_PORT_ABORT_IN_ARBITRATION project table rule project_name_token_absent _arb passes"),
    ]
    out = ["test_refusal_pairs.py on %s, tree %s (names relative to it), board %s"
           % (args.sha, os.path.basename(t), args.board)]
    other = sorted(sw for sw, n in ON.items() if own(args.board, n).startswith("pro_") != (args.board == "wican_pro"))
    out += ["ON images that are the other board's (this one has no such variant): %s" % (", ".join(other) or "none"), ""]
    code, text = run(argv(t))
    ok_pos = code == 0 and text.rstrip().endswith("PASS")
    out += ["## positive: every image right (must PASS) -> %s" % ("PASS" if ok_pos else "FAIL"),
            text.replace(t, "<tree>").rstrip(), ""]
    bad = 0 if ok_pos else 1
    for name, a, want in negatives:
        code, text = run(a)
        hit = [l for l in text.splitlines() if l.strip().startswith("FAIL") and want in l]
        caught = code != 0 and bool(hit)
        bad += 0 if caught else 1
        out += ["## negative: %s -> %s (expects a FAIL on %r)" % (name, "CAUGHT" if caught else "NOT CAUGHT", want)]
        out += [l.replace(t, "<tree>").replace(noelf, "<temp>") for l in text.splitlines()
                if l.strip().startswith("FAIL") or "Traceback" in l or "Error" in l]
        out.append("")
    gi_paths.remove_tree(os.path.dirname(noelf))
    out.append("SUMMARY: positive %s; %d of %d negatives caught on their own check"
               % ("PASS" if ok_pos else "FAIL", len(negatives) - (bad - (0 if ok_pos else 1)), len(negatives)))
    open(args.out, "w", encoding="utf-8").write("\n".join(out) + "\n")
    print(out[-1])
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
