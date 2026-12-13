#!/usr/bin/env python3
"""gen-inhibit's X2 images on the X2 board's bootloader: a bench check, made before the shared
flasher writes that bootloader under them in every run.

The gen-inhibit reviewer's bootloader item 4 (batch of 2026-12-12, order of 2026-12-13):
shared/boards SPEC B8 ("Every image for that board runs on it") and x2_test_images SPEC T11 ("A
load writes the X2's bootloader at 0x0 ... Each image runs on it", user, 2026-12-12), with T10's
identity. gen-inhibit's pinned core (shared/bench 2026.12.04.2) still writes x2_app and x2_slcan
with their own build's bootloader (sha256 e9d6ccf4...); the jammer row has been written on the
X2's bootloader since x2_flash_custody's item 2 change.

For each image named, in the order given (default x2_jammer, x2_slcan, x2_app, so the X2 ends
on x2_app, its idle-safe image in the suite):
  1. load      x2_app, x2_slcan: x2_flash_custody.py flash-pin --no-dump (the X2's bootloader
               X2_BOOT at 0x0, the pin's other files, KEEP). x2_jammer: flash-jammer --no-dump
               --row <the suite's JAMMER_ROW> --variant <JAMMER_VARIANT> (the same bootloader).
               Its record must say FLASHED.
  2. verify    verify-pin, or verify-row for the jammer: T10's identity with X2_BOOT at 0x0,
               then esptool run. Its record must say PASS.
  3. identify  the suite's own identify (suite_gen_inhibit.make_hooks' identify: the pins
               without a reset, then the charge-interposer's bench_identify, which resets the
               board, then the jammer's ID), which must read the image's expected identity:
               x2_app's 0x7F7 build id, x2_slcan's SLCAN answers with its app on the flash,
               the jammer's banner. An answer read after the board resets is the image running
               on the bootloader under it.
Each image is PASS when all three pass; FAIL when verify FAILs or identify reads another image
(or none); ERROR when a step could not tell (a load not FLASHED, a verify ERROR or REFUSED, an
identify that raised). A step after one that did not pass is not run. The run is PASS only
when every image is PASS, FAIL when any is FAIL, else ERROR.

REFUSED before any board command (exit 2), with the reason:
  - the process is not in bench.slice (AGENTS.md "Parallel work", point 1): the refusal prints
    the systemd-run command;
  - the bench log's holder is not the gen-inhibit tester (bench_held.held_by_us): take the
    lock by hand first;
  - an image name that is not one of IMAGES, or one given twice;
  - the settings' harness (settings.gi_tools/bench) is not this file's folder: identify runs
    the tools from there, and the custody subcommands must be this file's;
  - settings.interposer_code is not a clean checkout at interposer_code_commit (the suite's
    own check), or the charge-interposer's bench_identify, which identify uses, does not
    import from it (2026-12-13; the suite's runner has the folder on PYTHONPATH, and this
    driver puts it on sys.path itself);
  - the settings or the X2's pin do not load (suite_gen_inhibit.x2_pinned).

The record is x2_boot_check_<stamp>/x2_boot_check_<stamp>.json under GI_RUNS_DIR (or
gi_paths.runs()), with one folder per image beside it holding the custody records, their logs
and identify's files. It keeps the settings file's name (never its contents), the harness
folder, the pin, the jammer row, and per image each step's verdict, record and detail. The
custody records name the bootloader written and verified (X2_BOOT: board, tag, commit, sha256).

    systemd-run --user --scope --quiet --slice=bench.slice -- python3.13 -B \\
        gen-inhibit/tools/bench/x2_boot_check.py --settings <chain settings> [--image <name> ...]

Gen-inhibit tester, 2026-12-13. Tests: test_x2_boot_check.py (with its mutants).
"""
import argparse
import glob
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import gi_paths  # noqa: E402  SeaDrive paths

IMAGES = ("x2_jammer", "x2_slcan", "x2_app")
PINNED = ("x2_app", "x2_slcan")
SLICE = "bench.slice"
CUSTODY = os.path.join(HERE, "x2_flash_custody.py")
TOOL_TIMEOUT_S = 900


def read_cgroup():
    with open("/proc/self/cgroup", encoding="ascii") as fh:
        return fh.read()


def slice_why(cgroup_text):
    """None when /proc/self/cgroup's text puts this process in bench.slice, else why not."""
    if "/%s/" % SLICE in cgroup_text or cgroup_text.rstrip().endswith("/" + SLICE):
        return None
    return ("not in %s (cgroup %s): start it as systemd-run --user --scope --quiet --slice=%s -- "
            "python3.13 -B %s ..." % (SLICE, cgroup_text.strip()[-120:], SLICE, os.path.relpath(__file__)))


def images_why(names):
    """None when names are known images, each once, else why not."""
    bad = [n for n in names if n not in IMAGES]
    if bad:
        return "--image %s is not one of %s" % (", ".join(bad), ", ".join(IMAGES))
    if len(set(names)) != len(names):
        return "an image is named twice: %s" % ", ".join(names)
    return None


def harness_why(harness):
    """None when the settings' harness folder is this file's, else why not."""
    if os.path.realpath(harness) != os.path.realpath(HERE):
        return ("settings.gi_tools/bench is %s, not this file's folder %s: identify runs the tools from "
                "there, so the check runs from the same checkout" % (harness, HERE))
    return None


def interposer_why(settings, code_at):
    """None when settings.interposer_code passes code_at (the suite's interposer_code_at: a clean
    checkout at interposer_code_commit) and the charge-interposer's bench_identify imports from
    it, else why not. The suite's runner is started with that folder on PYTHONPATH; this check
    puts it first on sys.path (run x2_boot_check_20261213T043616: without it, identify raised
    ModuleNotFoundError after each image's load and verify)."""
    try:
        code_at(settings)
        ic = os.path.realpath(settings["interposer_code"])
    except Exception as e:  # noqa: BLE001  the suite's own check, any failure refuses
        return "settings.interposer_code: %s: %s" % (type(e).__name__, e)
    sys.path.insert(0, ic)
    try:
        import bench_identify
    except ImportError as e:
        return "bench_identify does not import from settings.interposer_code %s: %s" % (ic, e)
    got = os.path.realpath(os.path.dirname(os.path.abspath(bench_identify.__file__)))
    if got != ic:
        return "bench_identify is imported from %s, not settings.interposer_code %s" % (got, ic)
    return None


def custody_record(folder, sub, before):
    """(verdict, record name) of the one x2_flash_custody_<sub>_*.json written in folder since
    before, or (None, why) when there is not exactly one."""
    recs = sorted(set(glob.glob(os.path.join(folder, "x2_flash_custody_%s_*.json" % sub))) - before)
    if len(recs) != 1:
        return None, "%s wrote %d records, want 1" % (sub, len(recs))
    with open(recs[0], encoding="utf-8") as fh:
        return json.load(fh).get("verdict"), os.path.basename(recs[0])


def step(run_custody, folder, sub, args, want):
    """One custody subcommand; -> {sub, rc, verdict, record, ok}: ok when its record says want."""
    before = set(glob.glob(os.path.join(folder, "x2_flash_custody_%s_*.json" % sub)))
    rc = run_custody(folder, [sub] + args)
    verdict, rec = custody_record(folder, sub, before)
    return {"sub": sub, "rc": rc, "verdict": verdict, "record": rec, "ok": verdict == want and rc == 0}


def check_image(name, image, ctx, run_custody, identify, folder):
    """The three steps for one image (module docstring). -> its result dict."""
    if name == "x2_jammer":
        row = ["--row", ctx["jammer_row"], "--variant", ctx["jammer_variant"]]
        load = ("flash-jammer", ["--no-dump"] + row)
        verify = ("verify-row", row)
    else:
        pin = ["--image", name, "--pin-dir", ctx["pin_dir"]]
        load = ("flash-pin", ["--no-dump"] + pin)
        verify = ("verify-pin", pin)
    res = {"image": name, "expect": image.expect, "folder": os.path.basename(folder)}
    res["load"] = step(run_custody, folder, load[0], load[1], "FLASHED")
    if not res["load"]["ok"]:
        res.update(verdict="ERROR", why="%s did not flash: rc %s, verdict %s (%s)" % (
            load[0], res["load"]["rc"], res["load"]["verdict"], res["load"]["record"]))
        return res
    res["verify"] = step(run_custody, folder, verify[0], verify[1], "PASS")
    if not res["verify"]["ok"]:
        v = res["verify"]["verdict"]
        res.update(verdict="FAIL" if v == "FAIL" else "ERROR",
                   why="%s: rc %s, verdict %s (%s)" % (verify[0], res["verify"]["rc"], v, res["verify"]["record"]))
        return res
    try:
        got = identify(image, None, folder)
    except Exception as e:  # noqa: BLE001  identify could not look: not a reading
        res["identify"] = {"error": "%s: %s" % (type(e).__name__, e)}
        res.update(verdict="ERROR", why="identify could not look: %s: %s" % (type(e).__name__, e))
        return res
    res["identify"] = {"read": got}
    if got != image.expect:
        res.update(verdict="FAIL", why="identify read %r, not %r" % (got, image.expect))
        return res
    res.update(verdict="PASS", why="%s FLASHED; %s PASS; identify read %r after the board's reset"
               % (load[0], verify[0], got))
    return res


def overall(results):
    """PASS when every image is PASS, FAIL when any is FAIL, else ERROR."""
    vs = [r.get("verdict") for r in results]
    if vs and all(v == "PASS" for v in vs):
        return "PASS"
    return "FAIL" if "FAIL" in vs else "ERROR"


def run_all(names, images, ctx, run_custody, identify, outdir, say=print):
    """check_image for each name in order, each in its own folder under outdir."""
    results = []
    for name in names:
        folder = os.path.join(outdir, name)
        os.makedirs(folder, exist_ok=True)
        r = check_image(name, images[name], ctx, run_custody, identify, folder)
        say("%s: %s: %s" % (name, r["verdict"], r["why"]))
        results.append(r)
    return results


def write_record(path, rec):
    with open(path, "w", encoding="ascii", newline="\n") as fh:
        json.dump(rec, fh, indent=1, sort_keys=True)
        fh.write("\n")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--settings", required=True, help="the chain settings file (read, never written)")
    ap.add_argument("--image", action="append", help="an image to check, repeated (default %s)" % ", ".join(IMAGES))
    a = ap.parse_args(argv)
    names = a.image or list(IMAGES)
    stamp = time.strftime("%Y%m%dT%H%M%S")
    outdir = os.path.join(os.environ.get("GI_RUNS_DIR") or gi_paths.runs(), "x2_boot_check_%s" % stamp)
    n = 1
    while os.path.exists(outdir):      # a second run in the same second never shares a folder
        n += 1
        outdir = os.path.join(os.path.dirname(outdir), "x2_boot_check_%s_%d" % (stamp, n))
    os.makedirs(outdir)
    rec_path = os.path.join(outdir, "x2_boot_check_%s.json" % stamp)
    rec = {"when": stamp, "settings_file": os.path.basename(a.settings), "images": names, "harness": HERE}

    def refuse(why):
        rec.update(verdict="REFUSED", why=why)
        write_record(rec_path, rec)
        print("REFUSED: %s (nothing run)" % why)
        return 2

    why = images_why(names)
    if why:
        return refuse(why)
    try:
        cg = read_cgroup()
    except OSError as e:
        return refuse("/proc/self/cgroup cannot be read: %s" % e)
    why = slice_why(cg)
    if why:
        return refuse(why)
    import bench_held
    held, who = bench_held.held_by_us()
    if not held:
        return refuse("the bench lock is not the gen-inhibit tester's (holder: %s): take it by hand first" % who)
    rec["lock_holder"] = who
    try:
        with open(a.settings, encoding="utf-8") as fh:
            settings = json.load(fh)
        sys.path.insert(0, TOOLS)
        import suite_gen_inhibit as SG
        why = harness_why(SG.harness_dir(settings))
        if why:
            return refuse(why)
        why = interposer_why(settings, SG.interposer_code_at)
        if why:
            return refuse(why)
        pin = SG.x2_pinned(settings)
        from vtrux_bench.run.model import Image
        ssid = SG.wican_ssid(SG.need(settings, "bench_holder"))
    except (OSError, ValueError, KeyError) as e:
        return refuse("the settings or the X2's pin: %s: %s" % (type(e).__name__, e))
    images = {}
    for name in PINNED:
        p = pin["images"][name]
        images[name] = Image(name, "esptool", {"files": p["files"], "md5": p["md5"], "app": p["app"]},
                             p["identity"], board="x2", note="pin %s (x2_pin.json)" % pin["pin"])
    images["x2_jammer"] = Image("x2_jammer", "x2-jammer", {"row": SG.JAMMER_ROW, "variant": SG.JAMMER_VARIANT},
                                "jammer:banner", board="x2")
    hooks = SG.make_hooks(settings, ssid, images)
    ctx = {"pin_dir": SG.need(settings, "x2_pin_dir"), "jammer_row": SG.JAMMER_ROW,
           "jammer_variant": SG.JAMMER_VARIANT}
    root = SG.need(settings, "reverse_it")
    env = {"REVERSE_IT_DIR": root, "INTERPOSER_CODE": settings.get("interposer_code") or ""}
    env.update(SG.esptool_env(settings))
    env.update(SG.serial_env(settings))

    def run_custody(folder, args):
        log = os.path.join(folder, "custody_%s.txt" % args[0])
        return SG._run(SG._py(settings) + [CUSTODY] + args, log, dict(env, GI_RUNS_DIR=folder), root,
                       TOOL_TIMEOUT_S)

    rec.update(pin=pin["pin"], pin_sha256=pin["pin_sha256"],
               jammer={"row": SG.JAMMER_ROW, "variant": SG.JAMMER_VARIANT},
               expect={n: images[n].expect for n in names})
    try:
        rec["results"] = run_all(names, images, ctx, run_custody, hooks["identify"], outdir)
        rec["verdict"] = overall(rec["results"])
    finally:
        rec.setdefault("verdict", "ERROR")
        write_record(rec_path, rec)
    print("x2_boot_check: %s (%s)" % (rec["verdict"], os.path.relpath(rec_path, os.path.dirname(outdir))))
    return 0 if rec["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
