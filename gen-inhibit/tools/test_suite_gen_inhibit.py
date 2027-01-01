#!/usr/bin/env python3
"""Tests for suite_gen_inhibit.py: both suites load and validate on the pinned core,
cover the baseline index once each, keep the SSID out of what the record keeps, and
their hooks say "could not look" (raise) rather than "not this image" (None) when a
tool fails, and a settings file naming bench_lock_log puts a run on that log while one
without keeps it on the Holder line. No hardware: every tool the hooks run is stood in
for.

    GI_BASELINE_DIR=<.../runs/baseline_e3d9437> python3.13 -B test_suite_gen_inhibit.py

The core is the checkout firmware/shared_pins.json pins, taken through bench/gi_core_pin.py
(port step 4 item 1, 2026-11-25; PYTHONPATH named it before).

The board steps run the real wican_reboot.py from this folder's bench/ (the suite's
HARNESS, 2026-10-22) against its test's fake WiCAN (no hardware either).

Prints "ok ..." or "FAIL ..." per check and PASS or FAIL at the end; exit 0 only on
PASS. Gen-inhibit tester, 2026-10-19.
"""
import contextlib
import hashlib
import io
import json
import os
import re
import shlex
import shutil
import sys
import threading
import types
# no bytecode anywhere below this process: a child that imports the pinned core must not write
# __pycache__ into its read-only checkout (charge-interposer tester, 2026-11-16)
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

HERE = os.path.dirname(os.path.abspath(__file__))


def _bench_gi_paths():
    """bench/gi_paths (scratch folders and their removal, AGENTS.md "Removing scratch"),
    from the worktree that holds this file, found by walking up to its .git: a mutant's
    copy of this file in scratch/ has no bench/ beside it."""
    if "gi_paths" in sys.modules:
        return sys.modules["gi_paths"]
    d = os.path.dirname(os.path.abspath(__file__))
    while not os.path.exists(os.path.join(d, ".git")):
        if os.path.dirname(d) == d:
            raise RuntimeError("%s is in no git worktree" % __file__)
        d = os.path.dirname(d)
    sys.path.append(os.path.join(d, "gen-inhibit", "tools", "bench"))
    import gi_paths
    return gi_paths


gi_paths = _bench_gi_paths()


def scratch_dir(name):
    """This run's own folder in the worktree's gitignored scratch/ (AGENTS.md "Files and
    folders"), never the system temp folder: bench/gi_paths.scratch()'s, removed with its
    owner file when the run ends, pass or fail (AGENTS.md "Removing scratch")."""
    return gi_paths.scratch(name, start=__file__)
sys.path.insert(0, HERE)

# the core: the checkout gen-inhibit pins, never PYTHONPATH (port step 4 item 1, 2026-11-25)
import gi_serial                                             # noqa: E402  bench/, on sys.path above
gi_serial.core_pin().use_bench()
from vtrux_bench.run import cli as CLI                       # noqa: E402
from vtrux_bench.run import engine as ENG                    # noqa: E402
from vtrux_bench.run.engine import Engine, fmt               # noqa: E402
from vtrux_bench.run.model import CheckRun, SuiteError, SupplyPlan, validate   # noqa: E402
from vtrux_bench.run import supply_run as SR                  # noqa: E402
import suite_gen_inhibit as SG                               # noqa: E402
JOIN_HOTSPOT = SG.join_hotspot      # the real one: the hooks' tests stand in for it
# the Kvaser's link down after the X2 identify (2026-11-18): stood in for everywhere, so no test
# runs the real canctl; the real one is tested on a stand-in harness kvaser_bus
KV_LINK_DOWN, KV_DOWNS, KV_DOWN_RAISE = SG.kvaser_link_down, [], []


def _kv_down_stub(settings, logdir_):
    KV_DOWNS.append(logdir_)
    if KV_DOWN_RAISE:
        raise SG.IdentifyError(KV_DOWN_RAISE[0])
    return {"up": False}


SG.kvaser_link_down = _kv_down_stub
# the pins check (gap 1, 2026-11-18): stood in for everywhere, so the suite loads in a worktree
# or mutant clone without the installs; the real one is tested on stand-in pin tools
PINS_INSTALLED, PINS_CALLS, PINS_RAISE = SG.pins_installed, [], []


def _pins_stand_in(settings_):
    PINS_CALLS.append(settings_.get("gi_tools"))
    if PINS_RAISE:
        raise ValueError(PINS_RAISE[0])


SG.pins_installed = _pins_stand_in
import _fake_serial as FS     # noqa: E402  bench/ (on sys.path above): the made-up serial devices

# esptool (gi_esptool.py, 2026-11-11): the settings' argv in its one form, and the version
# `<argv> version` reports, stood in for here (VERSION[0]) so no esptool runs
ESPTOOL_ARGV = [sys.executable, "-m", "esptool"]
VERSION = ["4.13.0"]
SG.GE.version = lambda argv, timeout=60: (VERSION[0], "esptool.py v%s\n%s\n" % (VERSION[0], VERSION[0]))

SSID ="WiCAN_" + "0f" * 6   # made up for the test, and built so this file has no SSID-form literal (test_publish_scan.py)
BASE = scratch_dir("suite_gen_inhibit")
# the fixture's board is the OBD: its variants, written out here, not read from the suite (2026-12-29)
OBD_BUILDS = {"wican_man": "man", "wican_rt": "rt", "wican_txabort": "txabort", "wican_abortwin": "abortwin",
              "wican_rxq": "rxq", "wican_forceinh": "forceinh", "wican_autoarm": "autoarm"}
# the core flasher's settings.ota block (vtrux_bench.run.ota; core 2026.11.16.5): the host's own
# Wi-Fi, no capture; its ssid_env a variable of this test's own, which the suite fills
OTA_BLOCK = {"iface": "wlan-test", "profile": "wican-test", "ssid_env": "GI_TEST_WICAN_SSID", "capture": False}
SER_PORTS = {}   # the made-up serial devices' by-id links, by board (filled with the settings)
fails = []
oks = 0


def rmtree(path):
    """Remove a tree, including git's read-only object files (Windows), or raise: through
    gi_paths.remove_tree, which prints what it can't remove and why. ignore_errors would
    leave the tree behind, and a later run with the same pid finds it."""
    if not gi_paths.remove_tree(path):
        raise RuntimeError("could not remove %s (above)" % path)


def check(name, cond, detail=""):
    global oks
    if cond:
        oks += 1
        print("ok   %s" % name)
    else:
        fails.append(name)
        print("FAIL %s  -- %s" % (name, detail))


def raises(fn, exc=Exception):
    try:
        fn()
    except exc as e:
        return e
    return None


def fake_bin(path, version, fill):
    b = bytearray(0x200)
    b[0] = 0xE9
    b[0x20:0x24] = b"\x32\x54\xcd\xab"
    b[0x30:0x30 + len(version)] = version.encode()
    b[0xB0:0xD0] = bytes([fill]) * 32
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(b)
    return bytes([fill]).hex() * 32


X2_APP_ELF = "756d6714" + "75" * 28   # made up, but 0x7F7 identity 756d6714, which the stand-ins below answer
X2_SLCAN_ELF = "e5" * 32


def _imagekit():
    """shared/tools' tests/imagekit.py from the pinned checkout (gi_core_pin.use_tools), loaded
    by file: synthetic ESP-IDF app images that vtrux_build.image.AppImage parses."""
    import importlib.util
    import gi_core_pin
    path = os.path.join(gi_core_pin.use_tools(), "tests", "imagekit.py")
    spec = importlib.util.spec_from_file_location("gi_test_imagekit", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def fake_pin(folder, app_elf=X2_APP_ELF):
    """A made-up X2 pin (x2_pin.json's form, shared/tools R36) with its files under
    folder/files/testpin/<image>/. Returns the pin file's path. The suite reads the pin from
    SG.X2_PIN_FILE, never from a setting."""
    import hashlib
    from vtrux_build.image import AppImage
    kit = _imagekit()
    images = {}
    for iname, elf, ident in (("x2_app", app_elf, app_elf[:8]), ("x2_slcan", X2_SLCAN_ELF, "slcan:V0101:NF001")):
        app, _ = kit.make_image(desc=kit.descriptor(version=iname, elf_sha256=bytes.fromhex(elf)))
        a = AppImage(app)
        files = []
        for off, name, data in (("0x0", "bootloader.bin", b"B" * 64), ("0x8000", "partitions.bin", b"P" * 32),
                                ("0xe000", "boot_app0.bin", b"\xff" * 32), ("0x10000", iname + ".bin", bytes(app))):
            p = os.path.join(folder, "files", "testpin", iname, name)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as f:
                f.write(data)
            e = {"offset": off, "name": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                 "md5": hashlib.md5(data).hexdigest()}
            if off == "0x10000":
                e["app"] = True
            files.append(e)
        images[iname] = {"env": iname, "identity": ident, "identity_read": "test", "image_hash": a.image_hash,
                         "code_hash": a.code_hash, "files": files}
    path = os.path.join(folder, "x2_pin.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"_comment": "test", "pin": "testpin", "source": {"project": "test", "commit": "1" * 40},
                   "images": images}, f)
    return path


def fixture():
    rmtree(BASE)
    os.makedirs(BASE)
    shas = {}
    for k, (name, d) in enumerate(sorted(OBD_BUILDS.items())):
        shas[name] = fake_bin(os.path.join(BASE, "images", "build", d, "wican-fw_obd_t.bin"),
                              "e3d9437", 0x10 + k)
    shas["wican_prod"] = fake_bin(os.path.join(BASE, "prod", "wican-fw_obd_p.bin"), "e3d9437", 0x70)
    bh = os.path.join(BASE, "bench-holder.md")
    with open(bh, "w", encoding="utf-8") as f:
        f.write("# Bench holder\n\n## WiCAN\nSoftAP `%s`, page at 192.168.80.1\n\n"
                "## Lock\n\n**Holder:** -- (free)\n" % SSID)
    # the test's pin, patched in here only (the bench plan below takes this SG by module name;
    # the emulated plan loads the file again, and needs no X2 pin)
    SG.X2_PIN_FILE = fake_pin(os.path.join(BASE, "x2pin"))
    # A made-up bench of serial devices (DEVICES-SPEC S1; bench/_fake_serial.py, the core's own
    # fixture), installed into the core's serial_dev for this process: the X2's port, for
    # x2_verify and bench_identify, is its by-id link there, never the host's devices.
    from vtrux_bench import serial_dev as SD
    env, ports = FS.fake_bench(os.path.join(BASE, "serial"))
    SER_PORTS.update(ports)
    SD.SYS_ROOT, SD.BY_ID = env["GI_SERIAL_SYS_ROOT"], env["GI_SERIAL_BY_ID"]
    ic = os.path.join(BASE, "ic")
    os.makedirs(ic)
    git(ic, "init", "-q")
    with open(os.path.join(ic, "README.md"), "w") as f:
        f.write("test\n")
    git(ic, "add", ".")
    git(ic, "commit", "-q", "-m", "ic")
    settings = {
        "reverse_it": BASE.replace("\\", "/"), "gi_tools": HERE.replace("\\", "/"), "gi_commit": "e3d9437",
        "gi_images": os.path.join(BASE, "images"), "gi_prod_dir": os.path.join(BASE, "prod"),
        "interposer_code": ic, "interposer_code_commit": git(ic, "rev-parse", "--short=8", "HEAD"),
        "x2_pin_dir": os.path.join(BASE, "x2pin", "files"),
        "ota": dict(OTA_BLOCK),
        "gi_fw": HERE, "gi_components": "x", "gi_checks_clone": HERE,
        "gi_host_ssh": "hosttest", "gi_host_root": "~/rt", "bash": shutil.which("bash"),
        "gi_can1_termination": "fixed passive resistors (test)",
        "gi_wican_power": "12 V on OBD pin 16, USB plugged (test)",
        "bench_holder": bh, "runs_root": os.path.join(BASE, "runs"),
        "hosts": {"local": {"python": [sys.executable, "-B"]}},
        "esptool": {"argv": [sys.executable, "-c", "pass"], "device": FS.device(FS.X2_SERIAL)},
        "wican": {"usb_device": FS.device(FS.WICAN_SERIAL), "board": "wican_v3"},
    }
    return settings, shas


def index_checks():
    d = os.environ.get("GI_BASELINE_DIR")
    if not d:
        return None
    with open(os.path.join(d, "suite_index_e3d9437.json"), encoding="utf-8") as f:
        return {c["id"]: c for c in json.load(f)["checks"]}


def covered(suite):
    """{index id: [where]}: judged ids of every check, and the ids of skipped checks."""
    out = {}
    for g in suite.groups:
        for c in g.checks:
            ids = list(getattr(c.judge, "ids", ())) or ([c.id] if c.skip else [])
            for i in ids:
                out.setdefault(i, []).append("%s/%s" % (g.name, c.id))
    return out


# ------------------------------------------------------------------ the suites

def test_suites(settings, shas):
    bench = SG.bench(settings)
    emu = SG.emulated(settings)
    eng = raises(lambda: Engine(bench, settings))
    check("bench: the core accepts it (validate)", eng is None, repr(eng))
    e2 = raises(lambda: Engine(emu, settings))
    check("emulated: the core accepts it (validate)", e2 is None, repr(e2))
    # the bench supply (DEVICES-SPEC K8, core 2026.11.30; gen-inhibit reviewer, 2026-11-30)
    sp = bench.supply
    check("bench: the supply plan is 12 V with a 0.2 A limit, output on (DEVICES-SPEC K8)",
          isinstance(sp, SupplyPlan) and not sp.off and abs(sp.volts - 12.0) < 1e-9
          and abs(sp.amps - 0.2) < 1e-9, repr(sp))
    # 2026-11-30 (core 2026.11.30.1, the auto-arm supply batch): the auto-arm power cases and C1 turn the
    # output off and on themselves ("cycles"); every other check keeps it, and none has an own setpoint
    check("bench: A1, A2, A3, B and C1 are supply cycles; every other check keeps the run's supply",
          sorted((g.name, c.id) for g in bench.groups for c in g.checks if getattr(c, "supply", "keep") != "keep")
          == [("autoarm", "A1"), ("autoarm", "A2"), ("autoarm", "A3"), ("autoarm", "B"), ("upload_cut", "C1")]
          and all(getattr(c, "supply", "keep") in ("keep", "cycles") for g in bench.groups for c in g.checks),
          [(g.name, c.id, c.supply) for g in bench.groups for c in g.checks
           if getattr(c, "supply", "keep") != "keep"])
    check("emulated: no supply plan (it needs no bench)", emu.supply is None, repr(emu.supply))
    check("bench: every group holds the lock", all(g.needs_lock for g in bench.groups),
          [g.name for g in bench.groups if not g.needs_lock])
    check("bench: every group puts a WiCAN and an X2 image on",
          all(sorted(bench.images[n].board for n in g.image_list) == ["wican", "x2"] for g in bench.groups))
    check("emulated: no group holds the lock or carries an image",
          not any(g.needs_lock or g.image_list for g in emu.groups) and not emu.images)
    # no restore at a run's end from core 2026.11.11 (user, 2026-11-11): marks instead
    check("bench: no standing image (retired 2026-11-11)",
          getattr(bench, "standing_image", None) is None and getattr(bench, "standing_images", None) is None,
          (getattr(bench, "standing_image", None), getattr(bench, "standing_images", None)))
    marked = sorted(n for n, im in bench.images.items() if not im.idle_safe)
    check("bench: wican_autoarm, x2_held and x2_jammer, and nothing else, are marked not safe to leave idle",
          marked == ["wican_autoarm", "x2_held", "x2_jammer"], marked)
    check("bench: the only WiCAN image marked is wican_autoarm (the others boot idle; 2026-11-30)",
          [n for n in marked if bench.images[n].board == "wican"] == ["wican_autoarm"], marked)
    check("bench: the idle-safe images are x2_app for the X2 and wican_man for the WiCAN",
          bench.idle_safe_images == {"x2": "x2_app", "wican": "wican_man"}, bench.idle_safe_images)
    check("bench: each mark's reason is in its image's note",
          all("not safe to leave idle: " in bench.images[n].note and len(bench.images[n].note) > 60
              for n in ("wican_autoarm", "x2_held", "x2_jammer")),
          [bench.images[n].note for n in ("wican_autoarm", "x2_held", "x2_jammer")])
    want = dict(shas)
    got = {n: im.expect for n, im in bench.images.items() if im.board == "wican"}
    check("bench: each WiCAN image expects its own bin's ELF sha", got == want, (got, want))
    check("bench: the X2 images expect what the pin names",
          bench.images["x2_app"].expect == "756d6714" and bench.images["x2_slcan"].expect == "slcan:V0101:NF001")
    pdir = os.path.join(settings["x2_pin_dir"], "testpin")
    xa = bench.images["x2_app"]
    check("bench: x2_app writes the pin's four files from x2_pin_dir, md5s from the pin, the app named",
          [o for o, _p in xa.params["files"]] == ["0x0", "0x8000", "0xe000", "0x10000"]
          and all(p.startswith(os.path.join(pdir, "x2_app")) for _o, p in xa.params["files"])
          and sorted(xa.params["md5"]) == sorted(p for _o, p in xa.params["files"])
          and xa.params.get("app") == xa.params["files"][3], xa.params)
    xsl = bench.images["x2_slcan"]
    check("bench: x2_slcan writes its own folder's files, the app named", all(
        p.startswith(os.path.join(pdir, "x2_slcan")) for _o, p in xsl.params["files"])
        and xsl.params.get("app") == xsl.params["files"][3], xsl.params)
    # the x2_pin move (gen-inhibit reviewer's order, 2026-11-16): the jammer's ESP-IDF port, its
    # pinnable archive row, written by the row route
    check("bench: the jammer is archive row ea762c62044cb5c6, variant jammer, and nothing else",
          bench.images["x2_jammer"].params == {"row": "ea762c62044cb5c6", "variant": "jammer"},
          bench.images["x2_jammer"].params)
    old = {"x2_app": {"files": [["0x0", "x.bin"]], "md5": {}, "expect": "deadbeef"}}
    e = raises(lambda: SG.bench(dict(settings, x2_images=old)))
    check("bench: the retired x2_images setting refuses the suite (no setting names an X2 identity)",
          e is not None and "x2_images" in str(e), e)
    s4 = {k: v for k, v in settings.items() if k != "x2_pin_dir"}
    check("bench: no x2_pin_dir refuses the suite", raises(lambda: SG.bench(s4)) is not None)
    # a second, well-formed pin with another identity, beside its own files: no setting reaches it
    other = fake_pin(os.path.join(BASE, "x2pin_other"), app_elf="deadbeef" + "dd" * 28)
    s5 = dict(settings, x2_pin_file=other, x2_pin=other, pin_file=other)
    b5 = raises(lambda: SG.bench(s5)) or SG.bench(s5)
    check("bench: a setting naming another pin file is not read (the X2's identity stays the committed pin's)",
          not isinstance(b5, Exception) and b5.images["x2_app"].expect == "756d6714", b5)
    victim = xa.params["files"][1][1]
    with open(victim, "rb") as f:
        keep = f.read()
    with open(victim, "wb") as f:
        f.write(b"Q" * len(keep))
    e = raises(lambda: SG.bench(settings))
    with open(victim, "wb") as f:
        f.write(keep)
    check("bench: a pinned file with other bytes refuses the suite",
          e is not None and "is not the pinned file" in str(e), e)
    check("emulated: loads without x2_pin_dir (no X2)", raises(lambda: SG.emulated(s4)) is None)
    for g in bench.groups:
        for c in g.checks:
            if not c.skip:
                check("bench: %s/%s declares check.log, so it is redacted" % (g.name, c.id), "check.log" in c.outputs)

    idx = index_checks()
    if idx is None:
        check("GI_BASELINE_DIR is set (the index is needed)", False, "not set")
        return bench, emu
    cb, ce = covered(bench), covered(emu)
    for cid, c in sorted(idx.items()):
        mine = cb if c["part"] == "B" else ce
        other = ce if c["part"] == "B" else cb
        if cid in SG.SJ.RETIRED:
            check("index %s (part %s) is retired, so no suite judges or skips it" % (cid, c["part"]),
                  cid not in mine and cid not in other, (mine.get(cid), other.get(cid)))
            continue
        check("index %s (part %s) is judged or skipped exactly once, in its own suite" % (cid, c["part"]),
              len(mine.get(cid, [])) == 1 and cid not in other, (mine.get(cid), other.get(cid)))
    extra = sorted(set(cb) | set(ce) - set(idx))
    check("no suite judges an id the index does not have", not (set(cb) | set(ce)) - set(idx), extra)
    for i, where in sorted(cb.items()):
        g = where[0].split("/")[0]
        check("bench: %s's B27-style skip only where the index says NOT-RUN" % i,
              not any(c.skip for gg in bench.groups if gg.name == g for c in gg.checks if c.id == i)
              or idx.get(i, {}).get("verdict") == "NOT-RUN")

    nn = [c for gg in bench.groups if gg.name == "man_held" for c in gg.checks if c.id == "NONODE"]
    check("bench: NONODE runs in man_held, with the X2 held", len(nn) == 1 and
          [gg.image_list for gg in bench.groups if gg.name == "man_held"] == [["wican_man", "x2_held"]])
    check("bench: NONODE takes the termination from the settings and _man's ELF sha", nn and
          nn[0].env.get("GI_TERMINATION") == "{gi_can1_termination}" and
          nn[0].env.get("GI_MAN_SHA") == bench.images["wican_man"].expect and nn[0].argv[-1] == "NONODE",
          nn and nn[0].env)
    # F5 (2026-11-27): the probe's no-acknowledge modes, on the _txabort image with the X2 held, right after txabort
    names = [gg.name for gg in bench.groups]
    f5 = [c for gg in bench.groups if gg.name == "txabort_held" for c in gg.checks]
    check("bench: txabort_held follows txabort, the _txabort image with the X2 held, F5unacked its only check",
          "txabort_held" in names and names.index("txabort_held") == names.index("txabort") + 1
          and [gg.image_list for gg in bench.groups if gg.name == "txabort_held"] == [["wican_txabort", "x2_held"]]
          and [c.id for c in f5] == ["F5unacked"], (names, [c.id for c in f5]))
    check("bench: F5unacked runs baseline_b_hand.sh F5, judged on its exit, its output declared, 1800 s, "
          "the power line naming _txabort",
          len(f5) == 1 and f5[0].argv[-2:] == [f5[0].argv[-2], "F5"] and f5[0].argv[-2].endswith("/baseline_b_hand.sh")
          and getattr(f5[0].judge, "__name__", "") == "exit_code_judge"
          and "F5_unacked_bench.txt" in f5[0].outputs and f5[0].timeout_s == 1800
          and "txabort" in f5[0].env.get("GI_PW_IMAGE", ""),
          f5 and (f5[0].argv, getattr(f5[0].judge, "__name__", None), f5[0].outputs, f5[0].env.get("GI_PW_IMAGE")))
    # F4 (2026-11-27): the RESPOND entry measurement in man_app, the X2 on its own image; the arms, then
    # the desk step over their folder; neither judged (a measurement)
    app = [g for g in bench.groups if g.name == "man_app"]
    ids = [c.id for c in app[0].checks] if app else []
    f4 = {c.id: c for c in (app[0].checks if app else []) if c.id in ("F4arms", "F4")}
    check("bench: F4arms then F4, last in man_app, with the X2 on its own image",
          ids[-2:] == ["F4arms", "F4"] and app[0].image_list == ["wican_man", "x2_app"], (ids, app and app[0].image_list))
    a4, d4 = f4.get("F4arms"), f4.get("F4")
    exit_judge = lambda c: getattr(c.judge, "__name__", None) == "exit_code_judge"   # the core's default
    check("bench: F4arms is baseline_b_hand.sh's F4 step, wall-clock, judged on its exit only",
          a4 is not None and a4.argv[1].endswith("/baseline_b_hand.sh") and a4.argv[2:] == ["F4"]
          and a4.cls == "wallclock" and exit_judge(a4), a4 and (a4.argv, a4.cls, a4.judge))
    check("bench: F4 is the desk step over man_app/F4arms, light, judged on its exit only, its two files declared",
          d4 is not None and d4.argv[1].endswith("/baseline_b_desk.sh")
          and d4.argv[2:] == ["F4", "{run_dir}/man_app/F4arms"] and d4.cls == "light" and exit_judge(d4)
          and {"F4_respond_entry_profile.txt", "F4_mode_entry_analysis.txt"} <= set(d4.outputs),
          d4 and (d4.argv, d4.cls, d4.judge, d4.outputs))
    # Reproducible builds (step 0b) make _man2 byte-identical to _man (reviewer, 2026-10-25): no
    # man2 image or group; B17b runs in rxq after B26, on the board already on rxq; the control
    # image (--other) of B17a and of the prod page is rxq.
    check("bench: no wican_man2 image and no man2 group",
          "wican_man2" not in bench.images and not any(g.name == "man2" for g in bench.groups),
          (sorted(bench.images), [g.name for g in bench.groups]))
    rxq = [[c.id for c in g.checks] for g in bench.groups if g.name == "rxq"]
    b17b = [(g.name, c) for g in bench.groups for c in g.checks if c.id == "B17b"]
    check("bench: B17b runs once, in rxq, right after B26", rxq and rxq[0][:2] == ["B26", "B17b"] and len(b17b) == 1,
          (rxq, [n for n, _ in b17b]))
    check("bench: B17b is the OTA group's rxq_page step, its file _rxq",
          b17b and b17b[0][1].argv[-1] == "rxq_page" and any("_rxq.txt" in o for o in b17b[0][1].outputs),
          b17b and (b17b[0][1].argv, b17b[0][1].outputs))
    # B19 for spec 6.5's force-inhibit (gen-inhibit reviewer, 2026-12-13, Q1): a forceinh group whose one
    # check is the OTA group's forceinh step, before rxq, and its file copied in by the desk B19present
    gnames = [g.name for g in bench.groups]
    fgrp = [g for g in bench.groups if g.name == "forceinh"]
    fchk = fgrp[0].checks if fgrp else []
    check("bench: a forceinh group on wican_forceinh, before rxq, its first check the OTA group's forceinh step",
          SG.wican_builds(settings).get("wican_forceinh") == "forceinh" and len(fgrp) == 1
          and fgrp[0].image[0] == "wican_forceinh" and "rxq" in gnames
          and gnames.index("forceinh") < gnames.index("rxq") and len(fchk) == 3
          and fchk[0].argv[-1] == "forceinh" and "B19_present_forceinh.txt" in fchk[0].outputs,
          (gnames, fgrp and (fgrp[0].image, [(c.id, c.argv, c.outputs) for c in fchk])))
    # FORCEreplay (spec 12.4 "force-inhibit", bench half; gen-inhibit/main 5943d7f6, 2026-12-13): the second
    # check, on the board the forceinh step left, judged on the judge file's verdict, not the exit alone
    fr = fchk[1] if len(fchk) == 3 else None
    # FCforce (spec 12.4 "failed-start count", its force-inhibit clause; Q96, 2026-12-15): the third check,
    # baseline_b_hand.sh's FCforce step on the forceinh image, judged as B20 is (interlock_judged)
    fc = fchk[2] if len(fchk) == 3 else None
    check("bench: FCforce is forceinh's third check, baseline_b_hand.sh FCforce on wican_forceinh, its run file "
          "declared, judged by interlock_judged",
          fc is not None and fc.id == "FCforce" and fc.argv[1].endswith("/baseline_b_hand.sh")
          and fc.argv[-1] == "FCforce" and "forceinh" in fc.env.get("GI_PW_IMAGE", "")
          and "FCforce_interlock_bench_run.txt" in fc.outputs and fc.cls == "wallclock"
          and getattr(fc.judge, "__qualname__", "").startswith("interlock_judged"),
          fc and (fc.id, fc.argv, fc.outputs, getattr(fc.judge, "__qualname__", None)))
    man = [g for g in bench.groups if g.name == "man_app"]
    fcm = [c for c in man[0].checks if c.id == "FC"] if man else []
    b20 = [c for c in man[0].checks if c.id == "B20"] if man else []
    check("bench: FC in man_app, baseline_b_hand.sh FC on B20's image, its run file declared, judged by interlock_judged",
          len(fcm) == 1 and len(b20) == 1 and fcm[0].argv[-1] == "FC" and "FC_interlock_bench_run.txt" in fcm[0].outputs
          and fcm[0].env.get("GI_PW_IMAGE") == b20[0].env.get("GI_PW_IMAGE")
          and getattr(fcm[0].judge, "__qualname__", "").startswith("interlock_judged"),
          fcm and (fcm[0].argv, fcm[0].outputs))
    # HOLD and HOLDflash (spec 12.4 "hold", bench half; Q99 to Q104, 2026-12-16): after FC in man_app
    ids = [c.id for c in man[0].checks] if man else []
    hd = [c for c in man[0].checks if c.id == "HOLD"] if man else []
    hf = [c for c in man[0].checks if c.id == "HOLDflash"] if man else []
    check("bench: HOLD in man_app after FC, baseline_b_hand.sh HOLD on B20's image, its run file declared, "
          "judged by interlock_judged, wall-clock",
          len(hd) == 1 and len(b20) == 1 and "FC" in ids and ids.index("HOLD") == ids.index("FC") + 1
          and hd[0].argv[1].endswith("/baseline_b_hand.sh") and hd[0].argv[-1] == "HOLD"
          and "HOLD_interlock_bench_run.txt" in hd[0].outputs and hd[0].cls == "wallclock"
          and hd[0].env.get("GI_PW_IMAGE") == b20[0].env.get("GI_PW_IMAGE")
          and getattr(hd[0].judge, "__qualname__", "").startswith("interlock_judged"),
          hd and (hd[0].argv, hd[0].outputs, getattr(hd[0].judge, "__qualname__", None)))
    check("bench: HOLDflash in man_app after HOLD, baseline_b_hand.sh HOLDflash, its output declared, judged on "
          "its exit (no judge), wall-clock, on B20's image",
          len(hf) == 1 and len(hd) == 1 and len(b20) == 1 and ids.index("HOLDflash") == ids.index("HOLD") + 1
          and hf[0].argv[-1] == "HOLDflash" and "HOLDflash_hold_flash.txt" in hf[0].outputs
          and getattr(hf[0].judge, "__name__", None) == "exit_code_judge"
          and hf[0].cls == "wallclock" and hf[0].env.get("GI_PW_IMAGE") == b20[0].env.get("GI_PW_IMAGE"),
          hf and (hf[0].argv, hf[0].outputs, hf[0].judge))
    hcf = [c for c in man[0].checks if c.id == "HOLDcanfail"] if man else []
    check("bench: HOLDcanfail in man_app after HOLDflash, baseline_b_hand.sh HOLDcanfail, its output declared, "
          "judged on its exit, wall-clock",
          len(hcf) == 1 and len(hf) == 1 and ids.index("HOLDcanfail") == ids.index("HOLDflash") + 1
          and hcf[0].argv[-1] == "HOLDcanfail" and "HOLDcanfail_hold_flash.txt" in hcf[0].outputs
          and getattr(hcf[0].judge, "__name__", None) == "exit_code_judge" and hcf[0].cls == "wallclock",
          hcf and (hcf[0].argv, hcf[0].outputs))
    # the step lines themselves (bench/ is this folder's): the nine hold cases, read from interlock_bench.py's
    # HOLD_CASES as text (importing it would load the DBCs), and hold_flash.py with its exit
    sh = open(os.path.join(HERE, "bench", "baseline_b_hand.sh"), encoding="utf-8").read()
    ib = open(os.path.join(HERE, "bench", "interlock_bench.py"), encoding="utf-8").read()
    hc = re.search(r"\nHOLD_CASES = \((.*?)\)\n", ib, re.S)
    hold_cases = sorted(re.findall(r'"([a-z0-9-]+)"', hc.group(1))) if hc else None
    hold_line = re.search(r"\n    HOLD\)[^\n]*\n(.*?);;", sh, re.S)
    check("bench: baseline_b_hand.sh HOLD runs exactly interlock_bench's HOLD_CASES (9); HOLDflash runs "
          "hold_flash.py and its exit fails the script",
          hold_line is not None and hold_cases and len(hold_cases) == 9
          and sorted(re.findall(r"\b(?:hold-[a-z0-9]+|gate-fc-high)\b", hold_line.group(1))) == hold_cases
          and "hold_flash.py --out" in sh and '[ "${HOLDFLASH_RC:-0}" -eq 0 ]' in sh
          and 'hold_flash.py --out "$D" --can-fail' in sh and '[ "${HOLDCANFAIL_RC:-0}" -eq 0 ]' in sh,
          (hold_cases, hold_line and hold_line.group(1)[:200]))
    check("bench: FORCEreplay is forceinh's second check, the OTA group's forcereplay step on wican_forceinh, "
          "judged by force_replay_judged, wall-clock, its two text files declared",
          fr is not None and fr.id == "FORCEreplay" and fr.argv[1].endswith("/baseline_b_otagroup.sh")
          and fr.argv[-1] == "forcereplay" and fr.judge is SG.force_replay_judged and fr.cls == "wallclock"
          and fr.env.get("GI_NO_OTA") == "1" and "forceinh" in fr.env.get("GI_PW_IMAGE", "")
          and {"FORCE_replay.txt", "FORCE_judge.txt"} <= set(fr.outputs),
          fr and (fr.id, fr.argv, fr.judge, fr.cls, fr.outputs, fr.env.get("GI_PW_IMAGE")))
    b19p = [c for g in bench.groups for c in g.checks if c.id == "B19present"]
    check("bench: the desk B19present copies five, forceinh's last",
          len(b19p) == 1 and len(b19p[0].argv) == 8 and b19p[0].argv[-1] == "{run_dir}/forceinh/forceinh",
          b19p and b19p[0].argv)
    otag_sh = open(os.path.join(HERE, "bench", "baseline_b_otagroup.sh"), encoding="utf-8").read()
    check("baseline_b_otagroup.sh: a forceinh step (present GI_FORCE_INHIBIT) in the default list; prod's absent "
          "run takes GI_FORCE_INHIBIT and GI_INSTRUMENT_ERRTIME before the rollback probe",
          "\n    forceinh)" in otag_sh and "inert forceinh present --switch GI_FORCE_INHIBIT\n" in otag_sh
          and "abortwin forceinh forcereplay rxq" in otag_sh
          and re.search(r"inert prod absent [^\n]*\\\n[^\n]*--switch GI_FORCE_INHIBIT --switch GI_INSTRUMENT_ERRTIME"
                        r" \\\n\s*--switch OTA_HEALTH_FAULT_INJECT\n", otag_sh) is not None, "")
    fstep = otag_sh.split("\n    forcereplay)", 1)[-1].split("\n      ;;", 1)[0] if "\n    forcereplay)" in otag_sh else ""
    check("baseline_b_otagroup.sh: forcereplay replays the night-1 slice from 0 for 23 s, one idle arm, force on "
          "by 10.73 s (before the first shift 4 at 10.7332 s), then judges it into FORCE_judge.json",
          '--capture "$(hpath "$PWD/$DATA/runs/night1_m_230017_23s.log")"' in fstep
          and "--window-start 0.0 --seconds 23 --arm idle --force-on-key 10.73" in fstep
          and '--out "$D/FORCE_replay.json"' in fstep
          and '$A/force_replay_judge.py "$D/FORCE_replay.json" --arm idle --out "$D/FORCE_judge.json"' in fstep,
          fstep[:400])
    check("baseline_b_otagroup.sh: the judge runs only after a replay that exited 0, and the script exits "
          "with the replay's exit",
          'FORCE_RC=$?' in fstep and 'if [ "$FORCE_RC" -eq 0 ]; then' in fstep
          and '[ "${FORCE_RC:-0}" -eq 0 ] || { echo "the force replay exited $FORCE_RC"; exit "$FORCE_RC"; }'
          in otag_sh and '"$D"/FORCE_*.txt' in otag_sh, "")
    hand_sh = open(os.path.join(HERE, "bench", "baseline_b_hand.sh"), encoding="utf-8").read()
    check("baseline_b_otagroup.sh: rxq_page checks rxq against man; the prod page's other is rxq; no man2 step",
          '--image "$(img rxq)" --other "$(img man)"' in otag_sh and '--other "$(img rxq)"' in otag_sh
          and "img man2" not in otag_sh and "\n    man2)" not in otag_sh, "")
    check("baseline_b_hand.sh: B17a's other image is rxq", 'M2=$(img_in "$(img_dir rxq)" "")' in hand_sh
          and "build/man2" not in hand_sh, "")
    # port stage (b), 2026-11-28: every image in build/<variant> (shared/tools R31), none in build-tester-*;
    # the variant is the board's from 2026-12-29 (bench_images.sh's img_dir)
    check("baseline_b_hand.sh and baseline_b_otagroup.sh: the images in the board's build/<variant>, none named by hand",
          hand_sh.count('img_in "$(img_dir man)" ""') == 3 and 'img() { img_in "$(img_dir "$1")"; }' in otag_sh
          and "$W/build/" not in hand_sh and "$W/build/" not in otag_sh
          and "build-tester" not in hand_sh.replace("build-tester-*", "") and "build-tester" not in otag_sh, "")
    # C1r (the auto-arm supply batch, 2026-11-30): upload_cut_probe.py's rehearsal, in its own group on
    # _man with the X2 on its app, _rt uploaded (ruling (a), 2026-12-01), the output kept on
    uc = [gg for gg in bench.groups if gg.name == "upload_cut"]
    c1r = [c for gg in uc for c in gg.checks if c.id == "C1r"]
    check("bench: upload_cut holds the lock on wican_man and x2_app; C1r is baseline_b_hand.sh's C1r step",
          uc and uc[0].needs_lock and uc[0].image_list == ["wican_man", "x2_app"] and len(c1r) == 1
          and c1r[0].argv[1].endswith("/baseline_b_hand.sh") and c1r[0].argv[2:] == ["C1r"],
          uc and (uc[0].image_list, c1r and c1r[0].argv))
    check("bench: C1r has no prod build folder, is judged on its exit, keeps the output on, declares its 4 records",
          c1r and "GI_PROD_DIR" not in c1r[0].env and c1r[0].judge.__name__ == "exit_code_judge"
          and c1r[0].supply == "keep"
          and sorted(o for o in c1r[0].outputs if o.startswith("C1r_")) == sorted(
              "C1r_upload_cut_kill_at0.5_run%d.%s" % (n, x) for n in (1, 2) for x in ("txt", "json")),
          c1r and (c1r[0].env.get("GI_PROD_DIR"), c1r[0].supply, c1r[0].outputs))
    # ruling (a), 2026-12-01: C1r and C1 upload _rt (build/rt/ of the commit) while _man runs, and the
    # suite refuses, before the take, an _rt with _man's ELF (run gen-inhibit-bench_20261201T131347_174a:
    # the prod stand-in was _man's ELF, and upload_cut_probe refused at the upload, the bench taken)
    step = hand_sh[hand_sh.index("    C1r|C1)"):]
    step = step[:step.index(";;")]
    check("baseline_b_hand.sh: C1r and C1 upload the board's _rt while its _man runs; no GI_PROD_DIR",
          'M=$(img_in "$(img_dir man)" "") && P=$(img_in "$(img_dir rt)" "_rt")' in step
          and '--image "$M" --other "$P"' in step and "GI_PROD_DIR" not in step, step[:300])
    rt_bin = bench.images["wican_rt"].params["bin"]
    with open(rt_bin, "rb") as f:
        rt_keep = f.read()
    try:
        with open(bench.images["wican_man"].params["bin"], "rb") as f:
            man_bytes = f.read()
        with open(rt_bin, "wb") as f:
            f.write(man_bytes)
        e = raises(lambda: SG.bench(settings), ValueError)
    finally:
        with open(rt_bin, "wb") as f:
            f.write(rt_keep)
    check("bench: a wican_rt with wican_man's elf_sha256 refuses the suite (before the take), naming C1r and C1",
          e is not None and "C1r and C1" in str(e) and shas["wican_man"][:8] in str(e), e)
    # the auto-arm supply batch, part 2 (2026-11-30): the auto-arm image, marked idle-unsafe with wican_man as
    # the WiCAN's idle-safe image; its power cases and C1 turn the output off and on themselves ("cycles")
    check("bench: wican_autoarm is the autoarm variant, marked not idle-safe; the WiCAN's idle-safe image is wican_man",
          SG.wican_builds(settings).get("wican_autoarm") == "autoarm" and "wican_autoarm" in bench.images
          and bench.images["wican_autoarm"].idle_safe is False and "INHIBIT" in bench.images["wican_autoarm"].note
          and bench.idle_safe_images == {"x2": "x2_app", "wican": "wican_man"},
          (SG.wican_builds(settings).get("wican_autoarm"), bench.idle_safe_images))
    aa = [gg for gg in bench.groups if gg.name == "autoarm"]
    aac = {c.id: c for gg in aa for c in gg.checks}
    check("bench: autoarm holds the lock on wican_autoarm and x2_app, with A1, A1r, A2, A3, B and A4 in that order",
          aa and aa[0].needs_lock and aa[0].image_list == ["wican_autoarm", "x2_app"]
          and [c.id for c in aa[0].checks] == ["A1", "A1r", "A2", "A3", "B", "A4"], aa and [c.id for c in aa[0].checks])
    # A1r (gen-inhibit reviewer, 2026-12-01): the restart beside A1 keeps the output on
    # A4 (2026-12-09): an OTA of the image and a reboot, so the output stays on as A1r's
    check("bench: each autoarm check is baseline_b_hand.sh's step of its name, supply cycles (A1r, A4 keep), "
          "judged on its exit, its two outputs declared, its power line naming the auto-arm image",
          len(aac) == 6 and all(c.argv[1].endswith("/baseline_b_hand.sh") and c.argv[2:] == [i]
                                and c.supply == ("keep" if i in ("A1r", "A4") else "cycles")
                                and c.judge.__name__ == "exit_code_judge"
                                and {"%s_autoarm_supply_cases.txt" % i, "%s_summary.json" % i} <= set(c.outputs)
                                and " autoarm " in c.env.get("GI_PW_IMAGE", "") for i, c in aac.items()),
          {i: (c.argv[2:], c.supply, c.env.get("GI_PW_IMAGE")) for i, c in aac.items()})
    c1 = [c for gg in uc for c in gg.checks if c.id == "C1"]
    check("bench: C1 follows C1r in upload_cut (then CEIL): the C1 step, no prod folder, supply cycles, its 4 records",
          uc and [c.id for c in uc[0].checks] == ["C1r", "C1", "CEIL"] and c1 and c1[0].argv[2:] == ["C1"]
          and "GI_PROD_DIR" not in c1[0].env and c1[0].supply == "cycles"
          and sorted(o for o in c1[0].outputs if o.startswith("C1_")) == sorted(
              "C1_upload_cut_powercut_at%s_run%d.%s" % (at, n, x) for at, n in (("0.25", 1), ("0.75", 2))
              for x in ("txt", "json")), c1 and (c1[0].argv, c1[0].supply, c1[0].outputs))
    names = [gg.name for gg in bench.groups]
    check("bench: autoarm, then upload_cut, are the last groups (wican_man back on after the auto-arm image)",
          names[-2:] == ["autoarm", "upload_cut"], names[-3:])
    check("bench: B27's skip names the user's ruling of 2026-11-30 (no WiCAN USB, option (a))",
          "2026-11-30" in SG.B27_SKIP and "option (a)" in SG.B27_SKIP, SG.B27_SKIP)
    b28 = [c for g in bench.groups for c in g.checks if c.id == "B28"]
    check("bench: B28 (F5's bench half, 2026-12-09) is in man_app: baseline_b_hand.sh B28, judged on its exit, "
          "its output declared",
          len(b28) == 1 and b28[0].argv[2:] == ["B28"] and b28[0].judge.__name__ == "exit_code_judge"
          and "B28_disarm_wire_bench.txt" in b28[0].outputs
          and any(c is b28[0] for g in bench.groups if g.name == "man_app" for c in g.checks), b28)
    b29 = [c for g in bench.groups for c in g.checks if c.id == "B29"]
    check("bench: B29 (F3/F6's bench half, 2026-12-09) is in man_app: baseline_b_hand.sh B29, judged on its exit",
          len(b29) == 1 and b29[0].argv[2:] == ["B29"] and b29[0].judge.__name__ == "exit_code_judge"
          and "B29_bus_settings_bench.txt" in b29[0].outputs
          and any(c is b29[0] for g in bench.groups if g.name == "man_app" for c in g.checks), b29)
    # DECIDE and CEIL (spec 12.4 "The decide histogram", bench half; 2026-12-12, the gen-inhibit reviewer's
    # ruling (c)): (a) a check in man_app; the ceiling, the last check of the run, over the whole run folder
    dec = [c for g in bench.groups for c in g.checks if c.id == "DECIDE"]
    check("bench: DECIDE is in man_app: baseline_b_hand.sh DECIDE, judged on its exit, its output declared",
          len(dec) == 1 and dec[0].argv[1].endswith("/baseline_b_hand.sh") and dec[0].argv[2:] == ["DECIDE"]
          and dec[0].judge.__name__ == "exit_code_judge" and "DECIDE_decide_ceiling.txt" in dec[0].outputs
          and any(c is dec[0] for g in bench.groups if g.name == "man_app" for c in g.checks), dec)
    ceil = [c for g in bench.groups for c in g.checks if c.id == "CEIL"]
    check("bench: CEIL is the run's last check: baseline_b_desk.sh DECIDEceil over {run_dir} itself, light, judged "
          "on its exit, decide_ceiling.json declared",
          len(ceil) == 1 and ceil[0] is bench.groups[-1].checks[-1] and ceil[0].argv[1].endswith("/baseline_b_desk.sh")
          and ceil[0].argv[2:] == ["DECIDEceil", "{run_dir}"] and ceil[0].cls == "light"
          and ceil[0].judge.__name__ == "exit_code_judge" and "decide_ceiling.json" in ceil[0].outputs,
          ceil and (ceil[0].argv, ceil[0].cls))
    b21 = [c for g in bench.groups for c in g.checks if c.id == "B21"]
    check("bench: B21's image is the man variant's, {gi_images}/build/man/<its file>",
          b21 and b21[0].argv[2] == "{gi_images}/build/man/wican-fw_obd_t.bin", b21 and b21[0].argv)
    s3 = {k: v for k, v in settings.items() if k != "gi_can1_termination"}
    check("bench: no gi_can1_termination refuses the suite", raises(lambda: SG.bench(s3)) is not None)
    # B5_B8 names what the X2 runs and how the WiCAN is powered (2026-11-16): baseline_b_jam.sh's
    # jam step refuses without them, and its records carry them as given
    jm = [c for gg in bench.groups if gg.name == "man_jammer" for c in gg.checks if c.id == "B5_B8"]
    jdesc = jm[0].env.get("GI_JAMMER", "") if jm else ""
    check("bench: B5_B8 takes the WiCAN's power from the settings", jm and
          jm[0].env.get("GI_WICAN_POWER") == "{gi_wican_power}", jm and jm[0].env)
    # every check that runs a baseline_b_*.sh with a power line gets it too (2026-11-16)
    pw_checks = [(gg.name, c.id) for gg in bench.groups for c in gg.checks
                 if any(("baseline_b_hand.sh" in a or "baseline_b_otagroup.sh" in a) for a in c.argv)]
    no_pw = [(g_, i) for g_, i in pw_checks
             for c in [next(c for gg in bench.groups if gg.name == g_ for c in gg.checks if c.id == i)]
             if c.env.get("GI_WICAN_POWER") != "{gi_wican_power}"]
    check("bench: every baseline_b_hand / baseline_b_otagroup check takes the WiCAN's power from the settings",
          len(pw_checks) >= 10 and any("otagroup" in a for gg in bench.groups for c in gg.checks for a in c.argv)
          and no_pw == [], (len(pw_checks), no_pw))
    check("bench: B5_B8's jammer is the row the x2-jammer flasher writes",
          "row ea762c62044cb5c6" in jdesc and "variant jammer" in jdesc and "flash-jammer" in jdesc
          and "a89ece8c" not in jdesc, jdesc)
    # B10's floods are the jammer's pulse train (gen-inhibit reviewer, 2026-12-17, after bench run 1fe2):
    # B10 in man_jammer after B5_B8, baseline_b_jam.sh's B10 step, the jammer and the power named as B5_B8's
    b10 = [(gg.name, c) for gg in bench.groups for c in gg.checks if c.id == "B10"]
    jids = [c.id for gg in bench.groups if gg.name == "man_jammer" for c in gg.checks]
    check("bench: B10 once, in man_jammer after B5_B8, baseline_b_jam.sh B10, its output declared",
          len(b10) == 1 and b10[0][0] == "man_jammer" and "B10" in jids and "B5_B8" in jids
          and jids.index("B10") > jids.index("B5_B8") and b10[0][1].argv[-1] == "B10"
          and any(a.endswith("/baseline_b_jam.sh") for a in b10[0][1].argv)
          and "B10_trip6_rearm_check.txt" in b10[0][1].outputs and b10[0][1].judge is not None,
          [(g_, c.argv) for g_, c in b10])
    check("bench: B10 names the jammer and the WiCAN's power as B5_B8 does",
          b10 and jm and b10[0][1].env.get("GI_JAMMER") == jdesc and jdesc
          and b10[0][1].env.get("GI_WICAN_POWER") == "{gi_wican_power}", b10 and b10[0][1].env)
    img = SG.Image("x2_jammer", "x2-jammer", {"row": "0123456789abcdef", "variant": "stop_a_only"},
                   "jammer:banner", board="x2")
    check("jammer_desc names the image's row and variant, not fixed ones",
          "row 0123456789abcdef" in SG.jammer_desc(img) and "variant stop_a_only" in SG.jammer_desc(img)
          and "ea762c62044cb5c6" not in SG.jammer_desc(img), SG.jammer_desc(img))
    s4 = {k: v for k, v in settings.items() if k != "gi_wican_power"}
    check("bench: no gi_wican_power refuses the suite", raises(lambda: SG.bench(s4)) is not None)

    rd = SG.reads(bench)
    check("reads: B13's desk step reads B13's arms and both B2 halves",
          rd.get("man_held/B13") == ["man_app/B13arms", "man_app/B2app", "man_held/B2held"], rd.get("man_held/B13"))
    check("reads: a check with no desk inputs reads nothing", rd.get("man_app/B1") == [], rd.get("man_app/B1"))
    check("reads: the nine desk checks (F4's since 2026-11-27), and only they, read folders",
          len([f for f, v in rd.items() if v]) == 9,
          sorted(f for f, v in rd.items() if v))
    # bench_compare chain's first run on this suite: run 092639_858a's selection (2026-11-01)
    # without man_app/B2app gave "B2: no input files"
    import bench_compare as BC
    sel = ["man_app/B16", "man_held/B2held", "man_held/B2", "man_held/B9", "man_held/NONODE", "man_slcan/B22"]
    g1, c1, add1 = BC.first_selection([], sel, ["%s/%s" % (g.name, c.id) for g in bench.groups for c in g.checks], rd)
    check("chain: 858a's --check selection on this suite gets man_app/B2app added, and only that",
          add1 == ["man_app/B2app"] and g1 == [] and c1 == ["man_app/B2app", "man_app/B16", "man_held/B2held",
                                                            "man_held/B2", "man_held/B9", "man_held/NONODE",
                                                            "man_slcan/B22"], (g1, c1, add1))

    # desk inputs: every {run_dir}/<group>/<check> names a check that runs before it
    order = []
    for g in bench.groups:
        for c in g.checks:
            fid = "%s/%s" % (g.name, c.id)
            for a in c.argv:
                if a.startswith("{run_dir}/"):
                    ref = a[len("{run_dir}/"):]
                    check("bench: %s reads %s, which runs before it" % (fid, ref), ref in order, order[-3:])
            order.append(fid)
    return bench, emu


def test_ssid(settings, bench, emu):
    ctx = {k: v for k, v in settings.items() if isinstance(v, str)}
    ctx.update(run_dir="R", run_id="I", suite="S", outdir="O", check_id="C", group="G", jobs="1")
    for s in (bench, emu):
        for g in s.groups:
            for c in g.checks:
                e = raises(lambda: [fmt(a, ctx) for a in c.argv] + [fmt(v, ctx) for v in c.env.values()]
                           + [fmt(c.cwd, ctx)])
                check("%s: %s/%s's argv, env and cwd format from the settings" % (s.name, g.name, c.id),
                      e is None, repr(e))
    raw = json.dumps([[c.argv, c.cwd] for s in (bench, emu) for g in s.groups for c in g.checks])
    home = os.path.expanduser("~").replace("\\", "/")
    check("no argv or cwd carries a local path (they come from the settings)",
          BASE.replace("\\", "/") not in raw.replace("\\\\", "/") and home not in raw.replace("\\\\", "/"))
    # a python check (C2scan since item 1, 2026-11-16) runs the host's python from the settings
    check("every check runs bash by the full path in the settings, or the host's python from the settings; "
          "none runs a bare bash or powershell",
          all(c.argv[0] == "{bash}" or (c.python and c.argv[0].endswith(".py"))
              for s in (bench, emu) for g in s.groups for c in g.checks if not c.skip),
          [(c.id, c.argv[0]) for s in (bench, emu) for g in s.groups for c in g.checks
           if not c.skip and c.argv[0] != "{bash}"])
    # since 2026-11-12 H and B15host both take it as REMOTE in their env (host_target.sh)
    raw_env = json.dumps([[c.argv, c.cwd, c.env] for s in (bench, emu) for g in s.groups for c in g.checks])
    check("no argv or env names the host H and B15host run on (gi_host_ssh does, as REMOTE in both)",
          "madhouse" not in raw_env and all(c.env.get("REMOTE") == "{gi_host_ssh}" for g in emu.groups
                                            for c in g.checks if c.id in ("H", "B15host")))
    blob = json.dumps(settings)
    check("the SSID is not in the settings (the record keeps them)", SSID not in blob)
    argvs = json.dumps([c.argv for s in (bench, emu) for g in s.groups for c in g.checks])
    check("the SSID is in no check's argv (plan prints them)", SSID not in argvs)
    ci = json.dumps(bench.code_info({}), default=str)
    check("the SSID is not in code_info", SSID not in ci)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        sp = os.path.join(BASE, "settings.json")
        with open(sp, "w", encoding="utf-8") as f:
            json.dump(settings, f)
        # by module name, so the runner takes the SG already loaded, with the pins stand-in:
        # by file it loads a fresh copy whose pins check reads this machine's installs
        # (a clean worktree has none). The emulated plan below keeps the file form.
        rc = CLI.main(["plan", "--suite", "suite_gen_inhibit:bench", "--settings", sp])
    text = out.getvalue()
    check("plan of the bench suite exits 0 and lists every group",
          rc == 0 and all("group %s " % g.name in text for g in bench.groups), (rc, text[-300:]))
    check("plan's output does not carry the SSID", SSID not in text)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = CLI.main(["plan", "--suite", os.path.join(HERE, "suite_gen_inhibit.py") + ":emulated",
                       "--settings", sp, "--group", "host"])
    check("plan of the emulated suite, one group, exits 0", rc == 0 and "group host " in out.getvalue()
          and "build_checks" not in out.getvalue(), out.getvalue()[-200:])
    bad = dict(settings, bench_holder=os.path.join(BASE, "nofile.md"))
    check("no bench-holder file: the bench suite does not load", raises(lambda: SG.bench(bad)) is not None)
    with open(os.path.join(BASE, "bh2.md"), "w", encoding="utf-8") as f:
        f.write("no SoftAP here\n")
    check("a bench-holder with no SSID: the bench suite does not load",
          raises(lambda: SG.bench(dict(settings, bench_holder=os.path.join(BASE, "bh2.md"))), ValueError) is not None)


def test_redact(settings):
    hooks = SG.make_hooks(settings, SSID)
    d = os.path.join(BASE, "redact")
    os.makedirs(d)
    paths = {}
    for n, body in (("a.txt", "join %s ok\n" % SSID), ("b.json", '{"ssid": "%s"}' % SSID),
                    ("check.log", "x %s y %s\n" % (SSID, SSID)), ("dump.bin", "bin %s\n" % SSID),
                    ("c.txt", "nothing\n")):
        paths[n] = os.path.join(d, n)
        with open(paths[n], "w", encoding="utf-8", newline="") as f:
            f.write(body)
    hooks["redact"](list(paths.values()) + [os.path.join(d, "missing.txt")])
    rd = {n: open(p, encoding="utf-8", newline="").read() for n, p in paths.items()}
    check("redact: the SSID is gone from .txt, .json and check.log",
          all(SSID not in rd[n] and "<GI_WICAN_SSID>" in rd[n] for n in ("a.txt", "b.json", "check.log")), rd)
    check("redact: every occurrence, not the first", rd["check.log"].count("<GI_WICAN_SSID>") == 2)
    check("redact: a binary (a flash dump) is left byte for byte", rd["dump.bin"] == "bin %s\n" % SSID)
    check("redact: a file without the SSID is unchanged", rd["c.txt"] == "nothing\n")


def test_bins():
    p = os.path.join(BASE, "bins", "x.bin")
    sha = fake_bin(p, "abc1234", 0x5A)
    check("elf_sha256_of_bin reads the descriptor's ELF sha", SG.elf_sha256_of_bin(p) == sha)
    check("app_version reads the descriptor's version", SG.app_version(p) == "abc1234")
    from vtrux_bench.run import ota as OTA
    check("elf_sha256_of_bin agrees with the core flasher's image_elf_sha256 (the OTA judge's own)",
          OTA.image_elf_sha256(p) == sha, OTA.image_elf_sha256(p))
    with open(p, "r+b") as f:
        f.seek(0x20)
        f.write(b"\0\0\0\0")
    check("a bin without the descriptor magic is refused", raises(lambda: SG.elf_sha256_of_bin(p), ValueError))
    os.makedirs(os.path.join(BASE, "bins", "two"))
    for n in ("wican-fw_obd_a.bin", "wican-fw_obd_b.bin"):
        open(os.path.join(BASE, "bins", "two", n), "wb").close()
    check("two images in one build folder are refused",
          raises(lambda: SG.image_bin(os.path.join(BASE, "bins", "two"), "wican_v3"), ValueError))
    check("no image in a build folder is refused",
          raises(lambda: SG.image_bin(os.path.join(BASE, "bins"), "wican_v3"), ValueError))
    os.makedirs(os.path.join(BASE, "bins", "obd"))
    open(os.path.join(BASE, "bins", "obd", "wican-fw_obd_man.bin"), "wb").close()
    check("the OBD's image in a build folder is no image of the Pro (2026-12-29)",
          raises(lambda: SG.image_bin(os.path.join(BASE, "bins", "obd"), "wican_pro"), ValueError)
          and SG.image_bin(os.path.join(BASE, "bins", "obd"), "wican_v3").endswith("wican-fw_obd_man.bin"))


# ------------------------------------------------------------------ the adapter

def test_adapter():
    idx_dir = os.environ.get("GI_BASELINE_DIR")
    empty = os.path.join(BASE, "empty")
    os.makedirs(empty)
    j = SG.judged("B1")

    def cr(outdir, rc):
        return CheckRun(check=None, full_id="g/B1", rc=rc, timed_out=False, log_path=os.path.join(outdir, "check.log"),
                        outdir=outdir, duration_s=0.0, ctx={})
    r = j(cr(empty, 0))
    check("adapter: no files is ERROR, named by the judge", [(x.verdict, x.sub) for x in r] == [("ERROR", "B1")],
          [(x.verdict, x.sub) for x in r])
    r = j(cr(empty, 3))
    check("adapter: a non-zero exit adds ERROR sub=rc",
          ("ERROR", "rc") in [(x.verdict, x.sub) for x in r], [(x.verdict, x.sub) for x in r])
    if idx_dir:
        bench_dir = os.path.join(idx_dir, "bench")
        r = j(cr(bench_dir, 0))
        check("adapter: B1 on the e3d9437 files is PASS with its figures",
              [x.verdict for x in r] == ["PASS"] and r[0].figures, [(x.verdict, x.detail[:80]) for x in r])
        r = j(cr(bench_dir, 1))
        check("adapter: the same files with exit 1 are not all PASS",
              any(x.verdict == "ERROR" and x.sub == "rc" for x in r))
        r = SG.judged("B5", "B6", "B7", "B8")(cr(bench_dir, 0))
        check("adapter: several judges give one result each, in order",
              [x.sub for x in r] == ["B5", "B6", "B7", "B8"], [x.sub for x in r])
    # FORCEreplay's judge (spec 12.4 "force-inhibit", bench half, 2026-12-13): force_replay_judge.py's verdict
    # from FORCE_judge.json, VOID kept VOID (the core's exit_code_judge would read its exit 2 as FAIL)
    fj = SG.force_replay_judged
    fdir = os.path.join(BASE, "force")
    os.makedirs(fdir)

    def fput(body):
        with open(os.path.join(fdir, "FORCE_judge.json"), "w", encoding="utf-8") as f:
            f.write(body if isinstance(body, str) else json.dumps(body))

    def vs(r):
        return [(x.verdict, x.sub) for x in r]
    r = fj(cr(fdir, 0))
    check("force judge: no FORCE_judge.json is ERROR", vs(r) == [("ERROR", "FORCEreplay")], vs(r))
    facts = {"first_unanswered": 20.5, "first_unanswered_place": 2}
    for v in ("PASS", "FAIL", "VOID"):
        fput({"verdict": v, "reasons": [] if v == "PASS" else ["reason %s" % v], "facts": facts})
        r = fj(cr(fdir, 0))
        check("force judge: a %s judge file is %s, its reasons and the first unanswered in the detail" % (v, v),
              vs(r) == [(v, "FORCEreplay")] and "20.5" in r[0].detail and "place 2" in r[0].detail
              and (v == "PASS" or "reason %s" % v in r[0].detail), [(x.verdict, x.detail) for x in r])
    for bad in ({"verdict": "OK", "reasons": []}, {"reasons": []}, "not json", "[1]"):
        fput(bad)
        r = fj(cr(fdir, 0))
        check("force judge: %r is ERROR" % (bad,), vs(r) == [("ERROR", "FORCEreplay")], vs(r))
    fput({"verdict": "PASS", "reasons": [], "facts": facts})
    r = fj(cr(fdir, 2))
    check("force judge: a PASS file with the step's exit 2 adds ERROR sub=rc",
          vs(r) == [("PASS", "FORCEreplay"), ("ERROR", "rc")], vs(r))
    check("force judge: not in the baseline index (no .ids)", not getattr(fj, "ids", ()), getattr(fj, "ids", None))
    # FC and FCforce's judge (spec 6.6's bench cases, Q96): the interlock_bench run file judged as B20 is,
    # under the check's own id; a non-zero exit of the step adds ERROR sub=rc (2026-12-16: m260 survived)
    ij = SG.interlock_judged("FCforce")
    idir = os.path.join(BASE, "interlock")
    os.makedirs(idir)
    r = ij(cr(idir, 0))
    check("interlock judge: no FCforce_interlock_bench_run.txt is ERROR", vs(r) == [("ERROR", "FCforce")], vs(r))
    with open(os.path.join(idir, "FCforce_interlock_bench_run.txt"), "w", encoding="utf-8") as f:
        f.write("failcount_force  40 frames  12.5 s  sha 0123abcd\n"
                "failcount_force AS SPECIFIED  (interlock_failcount_force_20261216.json)\n")
    r = ij(cr(idir, 0))
    check("interlock judge: one requested case AS SPECIFIED, exit 0, is PASS under the check's id",
          vs(r) == [("PASS", "FCforce")], [(x.verdict, x.sub, x.detail) for x in r])
    r = ij(cr(idir, 2))
    check("interlock judge: a PASS run file with the step's exit 2 adds ERROR sub=rc",
          vs(r) == [("PASS", "FCforce"), ("ERROR", "rc")], vs(r))


# ------------------------------------------------------------------ hooks with stand-in tools

class Tools:
    """Stands in for SG._run: each call looks up what the named tool 'does'."""

    def __init__(self):
        self.calls = []
        self.do = {}

    def __call__(self, argv, logpath, env_extra, cwd, timeout):
        # the tool, after the python: a script, or a module run with -m (esptool, 2026-11-11)
        k = next(i for i, a in enumerate(argv) if a.endswith(".py") or (i > 0 and argv[i - 1] == "-m"))
        tool = os.path.basename(argv[k])
        sub = argv[k + 1] if k + 1 < len(argv) else ""
        self.calls.append((tool, sub, list(argv)))
        fn = self.do.get((tool, sub)) or self.do.get(tool)
        out, rc, files = fn(argv, env_extra) if fn else ("", 1, {})
        with open(logpath, "w", encoding="utf-8") as f:
            f.write(out)
        for name, body in files.items():
            folder = env_extra.get("GI_RUNS_DIR") or os.path.dirname(logpath)
            with open(os.path.join(folder, name), "w", encoding="utf-8") as f:
                f.write(body if isinstance(body, str) else json.dumps(body))
        return rc

    def named(self, tool, sub=None):
        return [c for c in self.calls if c[0] == tool and (sub is None or c[1] == sub)]


def with_tools(fn):
    saved = SG._run, SG.wican_page, SG._sleep
    t = Tools()
    SG._run, SG._sleep = t, (lambda s: None)
    try:
        return fn(t)
    finally:
        SG._run, SG.wican_page, SG._sleep = saved


def fake_module(name, **attrs):
    m = types.ModuleType(name)
    m.__dict__.update(attrs)
    sys.modules[name] = m
    return m


N = [0]


def logdir():
    N[0] += 1
    d = os.path.join(BASE, "logs", "l%d" % N[0])
    os.makedirs(d)
    return d


def test_identify(settings, bench):
    hooks = SG.make_hooks(settings, SSID, bench.images)
    ident = hooks["identify"]
    wm, xa, xj, xh = (bench.images[n] for n in ("wican_man", "x2_app", "x2_jammer", "x2_held"))
    joined = []
    SG.join_hotspot = lambda settings_: joined.append(SSID) or (True, "joined (test)")

    def bi(result):
        calls = []

        def identify(image, ctx, logdir_, settings_):
            calls.append(image.name)
            if isinstance(result, Exception):
                raise result
            return result
        fake_module("bench_identify", identify=identify)
        return calls

    def pins(verdict_line, rec_extra="", rc=0):
        return lambda argv, env: ("pins: TX (GPIO7) %s\n" % verdict_line, rc,
                                  {"x2_hold_pins_T%d.json" % len(argv): '{"esptool": "%s"}' % rec_extra})

    # the WiCAN
    def t1(t):
        SG.wican_page = lambda: {"elf_sha256": "ab" * 32}
        return ident(wm, {}, logdir())
    check("identify WiCAN: the page's elf_sha256", with_tools(t1) == "ab" * 32)

    def t2(t):
        def down():
            raise OSError("no route")
        SG.wican_page = down
        joined.clear()
        return raises(lambda: ident(wm, {}, logdir()), SG.IdentifyError), list(joined)
    e, j = with_tools(t2)
    check("identify WiCAN: an unreadable page RAISES (could not look), after joining the AP",
          e is not None and j == [SSID], (e, j))

    def t3(t):
        SG.wican_page = lambda: {"mode": 0}
        return raises(lambda: ident(wm, {}, logdir()), SG.IdentifyError)
    check("identify WiCAN: a page without elf_sha256 RAISES, never None", with_tools(t3) is not None)

    def t3c(t):
        SG.wican_page = lambda: {"elf_sha256": "deadbeef"}
        return raises(lambda: ident(wm, {}, logdir()), SG.IdentifyError)
    check("identify WiCAN: an elf_sha256 that is not 64 hex RAISES", with_tools(t3c) is not None)

    def t3b(t):
        n = [0]

        def flaky():
            n[0] += 1
            if n[0] == 1:
                raise OSError("first")
            return {"elf_sha256": "cd" * 32}
        SG.wican_page = flaky
        return ident(wm, {}, logdir())
    check("identify WiCAN: read again after joining the AP", with_tools(t3b) == "cd" * 32)

    # the X2
    def t4(t):
        calls = bi("756d6714")
        t.do[("x2_hold.py", "pins")] = pins("not driven, level unreadable")
        return ident(xh, {}, logdir()), calls, t.named("x2_jammer.py")
    got, calls, jam = with_tools(t4)
    check("identify X2: held in ROM is read by the pins, and nothing resets it",
          got == "held:not driven" and calls == [] and jam == [], (got, calls, jam))

    def t5(t):
        calls = bi("756d6714")
        t.do[("x2_hold.py", "pins")] = pins("unknown -- a register was not read", rc=1)
        t.do[("x2_jammer.py", "id")] = lambda a, e: (
            "", 0, {"x2_jammer_id_T1.json": {"banner_ok": False, "reset_since_open": False}})
        return ident(xa, {}, logdir()), calls, t.named("x2_jammer.py")
    del KV_DOWNS[:]
    got, calls, jam = with_tools(t5)
    check("identify X2: a running image goes to bench_identify, and no ID is sent",
          got == "756d6714" and calls == ["x2_app"] and jam == [], (got, calls, jam))
    check("identify X2: after bench_identify the Kvaser's link is brought down, once", len(KV_DOWNS) == 1, KV_DOWNS)
    del KV_DOWNS[:]
    with_tools(t4)
    check("identify X2: held, read by the pins alone (no bench_identify): the Kvaser's link not touched",
          KV_DOWNS == [], KV_DOWNS)
    KV_DOWN_RAISE[:] = ["planted: still UP"]
    try:
        e = with_tools(lambda t: (bi("756d6714"), t.do.__setitem__(("x2_hold.py", "pins"), pins("unknown", rc=1)),
                                  raises(lambda: ident(xa, {}, logdir()), SG.IdentifyError))[2])
    finally:
        del KV_DOWN_RAISE[:]
    check("identify X2: the link not shown down after bench_identify RAISES (the core stops the bench)",
          e is not None and "still UP" in str(e), e)

    # x2_jammer id always writes reset_since_open (False when the uptime shows no reset), so the
    # fake records carry it too; without it suite mutant m12 crashed here instead of failing t7n.
    def t6(t):
        bi(None)
        t.do[("x2_hold.py", "pins")] = pins("unknown", rc=1)
        t.do[("x2_jammer.py", "id")] = lambda a, e: (
            "", 0, {"x2_jammer_id_T1.json": {"banner_ok": True, "reset_since_open": False}})
        return ident(xa, {}, logdir())
    check("identify X2: the jammer's banner when bench_identify knows nothing", with_tools(t6) == "jammer:banner")

    def t7(t):
        bi(None)
        t.do[("x2_hold.py", "pins")] = pins("unknown", rc=1)
        t.do[("x2_jammer.py", "id")] = lambda a, e: (
            "", 0, {"x2_jammer_id_T1.json": {"banner_ok": False, "reset_since_open": False}})
        return ident(xj, {}, logdir())
    check("identify X2: no banner either is None (on none of the images)", with_tools(t7) is None)

    # A reset during the jammer's ID read (gen-inhibit reviewer, 2026-11-11): x2_jammer id
    # writes banner_ok false with reset_since_open true; that stops the bench (RAISES), and
    # is not "on none of the images". With no uptime to judge by (None) it stays None.
    def t7r(t):
        bi(None)
        t.do[("x2_hold.py", "pins")] = pins("unknown", rc=1)
        t.do[("x2_jammer.py", "id")] = lambda a, e: (
            "", 0, {"x2_jammer_id_T1.json": {"banner_ok": False, "reset_since_open": True}})
        return raises(lambda: ident(xj, {}, logdir()), SG.IdentifyError)
    e = with_tools(t7r)
    check("identify X2: a reset during the jammer's ID read RAISES, naming reset_since_open",
          e is not None and "reset_since_open" in str(e), e)

    def t7n(t):
        bi(None)
        t.do[("x2_hold.py", "pins")] = pins("unknown", rc=1)
        t.do[("x2_jammer.py", "id")] = lambda a, e: (
            "", 0, {"x2_jammer_id_T1.json": {"banner_ok": False, "reset_since_open": None}})
        try:
            return ident(xj, {}, logdir())
        except SG.IdentifyError as e:   # a check, not a crash (suite mutant m12)
            return "RAISED: %s" % e
    got = with_tools(t7n)
    check("identify X2: a jammer ID with no uptime to judge a reset by is None, not a raise",
          got is None, got)

    def t8(t):
        bi(None)
        t.do[("x2_hold.py", "pins")] = pins("unknown", rc=1)
        t.do[("x2_jammer.py", "id")] = lambda a, e: ("Traceback\n", 1, {})
        return raises(lambda: ident(xj, {}, logdir()), SG.IdentifyError)
    check("identify X2: a jammer id that wrote no record RAISES", with_tools(t8) is not None)

    def t9(t):
        bi(None)
        t.do[("x2_hold.py", "pins")] = pins("unknown", rc=1)
        t.do[("x2_jammer.py", "id")] = lambda a, e: ("", 1, {})
        d = logdir()
        with open(os.path.join(d, "x2_jammer_id_OLD.json"), "w") as f:
            json.dump({"banner_ok": True}, f)
        return raises(lambda: ident(xj, {}, d), SG.IdentifyError)
    check("identify X2: an older jammer record does not stand in for this call's", with_tools(t9) is not None)

    def t10(t):
        calls = bi("756d6714")
        t.do[("x2_hold.py", "pins")] = pins("unknown", rec_extra="could not open port 'COM3': PermissionError", rc=1)
        return raises(lambda: ident(xa, {}, logdir()), SG.IdentifyError), calls
    e, calls = with_tools(t10)
    check("identify X2: a port that would not open RAISES, before anything resets the board",
          e is not None and calls == [], (e, calls))

    def t11(t):
        calls = bi("756d6714")
        t.do[("x2_hold.py", "pins")] = lambda a, e: ("Traceback\n", 1, {})
        d = logdir()
        with open(os.path.join(d, "x2_hold_pins_OLD.json"), "w") as f:
            f.write("{}")
        return raises(lambda: ident(xa, {}, d), SG.IdentifyError), calls
    e, calls = with_tools(t11)
    check("identify X2: pins that wrote no record of its own RAISES", e is not None and calls == [], (e, calls))

    def t12(t):
        bi(RuntimeError("boot capture failed"))
        t.do[("x2_hold.py", "pins")] = pins("unknown", rc=1)
        return raises(lambda: ident(xa, {}, logdir())), t.named("x2_jammer.py")
    del KV_DOWNS[:]
    e, jam = with_tools(t12)
    check("identify X2: bench_identify's own failure passes up (the core stops), no ID sent",
          e is not None and jam == [], (e, jam))
    check("identify X2: the Kvaser's link is brought down after bench_identify fails too", len(KV_DOWNS) == 1, KV_DOWNS)

    # a port that takes no input (gen-inhibit reviewer, ruling (b), 2026-11-30): the reason is
    # written, and step 2 reads the board; a step 2 that cannot read still stops
    def blocked_pins(a, e):
        return ("pins: esptool BLOCKED: GPIO_ENABLE timed out after 15 s\npins: TX (GPIO7) unknown\n", 1,
                {"x2_hold_pins_T1.json": {"blocked": "GPIO_ENABLE timed out after 15 s", "esptool": []}})

    def blocked_note(d):
        found = [n for n in os.listdir(d) if n.startswith("x2_identify_blocked_")]
        if len(found) != 1:
            return None
        with open(os.path.join(d, found[0]), encoding="utf-8") as f:
            return f.read()

    def t5b(t):
        calls = bi("756d6714")
        t.do[("x2_hold.py", "pins")] = blocked_pins
        d = logdir()
        try:
            got = ident(xa, {}, d)
        except SG.IdentifyError as e:  # a stop here is the failure this check is for
            got = e
        return got, calls, t.named("x2_jammer.py"), blocked_note(d)
    del KV_DOWNS[:]
    got, calls, jam, note = with_tools(t5b)
    check("identify X2: pins blocked on the port goes on to bench_identify, which decides; no ID sent",
          got == "756d6714" and calls == ["x2_app"] and jam == [] and len(KV_DOWNS) == 1,
          (got, calls, jam, KV_DOWNS))
    check("identify X2: pins blocked: the call and why written to the log folder",
          note is not None and "GPIO_ENABLE timed out after 15 s" in note, note)

    def t5c(t):
        bi(SG.IdentifyError("planted: bench_identify could not open the X2's port"))
        t.do[("x2_hold.py", "pins")] = blocked_pins
        return raises(lambda: ident(xa, {}, logdir())), t.named("x2_jammer.py")
    e, jam = with_tools(t5c)
    check("identify X2: pins blocked and a bench_identify that cannot read: still RAISES (the core stops)",
          e is not None and "planted" in str(e) and jam == [], (e, jam))

    def t13(t):
        bi("756d6714")
        t.do[("x2_hold.py", "pins")] = lambda a, e: ("pins: TX (GPIO7) not driven %s\n" % SSID, 0,
                                                     {"x2_hold_pins_T.json": '{"ssid": "%s"}' % SSID})
        d = logdir()
        ident(xh, {}, d)
        return all(SSID not in open(os.path.join(d, n), encoding="utf-8").read() for n in os.listdir(d))
    check("identify X2: the SSID is redacted from the tool's log and its new records", with_tools(t13))

    # SLCAN answers name the protocol, not the build: x2_slcan only with the pinned app on the flash
    sv = dict(settings, esptool={"argv": list(ESPTOOL_ARGV), "device": FS.device(FS.X2_SERIAL), "baud": 921600})
    hv = SG.make_hooks(sv, SSID, bench.images)
    xs = bench.images["x2_slcan"]
    # esptool 4.13.0's verify_flash line, written out here, not taken from the suite
    VER = "Verifying 0x... bytes at 0x00010000 in flash against 'x2_slcan.bin'...\n-- verify OK (digest matched)\n"
    V5 = "Verifying 0x... bytes at 0x00010000 in flash against 'x2_slcan.bin'...\nVerification successful (digest matched).\n"

    def slcan(out, rc, hooks_=None, version="4.13.0"):
        def t(tt):
            bi("slcan:V0101:NF001")
            tt.do[("x2_hold.py", "pins")] = pins("unknown", rc=1)
            tt.do[("esptool", "--port")] = lambda a, e: (out, rc, {})
            VERSION[0] = version
            d = logdir()
            try:
                got = (hooks_ or hv)["identify"](xs, {}, d)
            except Exception as e:
                got = e
            finally:
                VERSION[0] = "4.13.0"
            logs = [n for n in os.listdir(d) if n.startswith("x2_slcan_verify_")]
            first = open(os.path.join(d, logs[0]), encoding="utf-8").readline() if logs else ""
            return got, tt.named("esptool"), first
        return with_tools(t)
    got, ver, first = slcan(VER, 0)
    check("identify X2: SLCAN answers with the pinned slcan app verified on the flash is x2_slcan",
          got == "slcan:V0101:NF001" and len(ver) == 1, (got, ver))
    check("identify X2: the verify reads the pinned slcan app at its offset, and only it, by verify_flash",
          ver and ver[0][2][-3:] == ["verify_flash"] + list(xs.params.get("app") or ["<no app>"])
          and not [a for a in ver[0][2] if a.replace("_", "-") in ("write-flash", "verify-flash")
                   and a != "verify_flash"], ver and ver[0][2])
    check("identify X2: the verify runs settings.esptool.argv, and its log starts with the version read",
          ver and ver[0][2][:3] == ESPTOOL_ARGV and first.startswith("esptool version: 4.13.0"), (ver and ver[0][2], first))
    got, ver, _ = slcan(V5, 0)
    check("identify X2: esptool 5's verify line does not count under the 4.13.0 pin (not x2_slcan)",
          got == "slcan:V0101:NF001:unpinned" and len(ver) == 1, (got, ver))
    got, ver, _ = slcan(VER, 0, version="5.0.2")
    check("identify X2: an esptool of another version than the pin RAISES and runs no verify",
          isinstance(got, SG.IdentifyError) and "5.0.2" in str(got) and ver == [], (got, ver))
    for form in ([sys.executable, "esptool.py"], [sys.executable, "-m", "esptool.py"],
                 [sys.executable, "-m", "esptool", "--chip"]):
        hf = SG.make_hooks(dict(sv, esptool=dict(sv["esptool"], argv=form)), SSID, bench.images)
        got, ver, _ = slcan(VER, 0, hooks_=hf)
        check("identify X2: an esptool argv of another form (%s) RAISES and runs no verify" % form[1:],
              isinstance(got, SG.IdentifyError) and ver == [], (got, ver))
    got, _, _ = slcan("Verifying ...\n-- verify FAILED: digest mismatch\n", 2)
    check("identify X2: SLCAN answers from another build (verify mismatch) are not x2_slcan",
          got == "slcan:V0101:NF001:unpinned", got)
    got, _, _ = slcan(VER, 2)
    check("identify X2: a verify that exits non-zero is not x2_slcan", got == "slcan:V0101:NF001:unpinned", got)
    got, _, _ = slcan("Verifying ...\n", 0)
    check("identify X2: a verify that never says the digest matched is not x2_slcan",
          got == "slcan:V0101:NF001:unpinned", got)
    got, _, _ = slcan("A fatal error occurred: Failed to connect to ESP32-S3\n", 2)
    check("identify X2: a verify that could not reach the board RAISES (could not look)",
          isinstance(got, SG.IdentifyError), got)
    got, _, _ = slcan("could not open port 'COM3': PermissionError\n", 2)
    check("identify X2: a verify whose port would not open RAISES", isinstance(got, SG.IdentifyError), got)

    # The X2's port by its USB IDs (DEVICES-SPEC S1; gen-inhibit reviewer, 2026-11-12): the
    # tools get the IDs as GI_X2_DEVICE / GI_WICAN_DEVICE; x2_verify and bench_identify get
    # the by-id link the core's device_port resolves, each written down beside the run (S3).
    def t_port(settings_=sv):
        def t(tt):
            seen = {}

            def identify(image, ctx, logdir_, s):
                seen["serial_port"] = s.get("serial_port")
                return "slcan:V0101:NF001"
            fake_module("bench_identify", identify=identify)
            tt.do[("x2_hold.py", "pins")] = lambda a, e: (
                seen.update(env=dict(e)) or ("pins: TX (GPIO7) unknown\n", 1, {"x2_hold_pins_T.json": "{}"}))
            tt.do[("esptool", "--port")] = lambda a, e: (VER, 0, {})
            d = logdir()
            try:
                got = SG.make_hooks(settings_, SSID, bench.images)["identify"](xs, {}, d)
            except Exception as e:
                got = e
            files = {n: open(os.path.join(d, n), encoding="utf-8").read()
                     for n in os.listdir(d) if n.startswith("serial_device_")}
            return got, seen, tt.named("esptool"), files
        return with_tools(t)
    got, seen, ver, files = t_port()
    x2p = SER_PORTS.get("x2")
    check("identify X2: the tools get the X2's and the WiCAN's USB IDs as GI_X2_DEVICE and GI_WICAN_DEVICE",
          json.loads((seen.get("env") or {}).get("GI_X2_DEVICE", "null")) == FS.device(FS.X2_SERIAL)
          and json.loads((seen.get("env") or {}).get("GI_WICAN_DEVICE", "null")) == FS.device(FS.WICAN_SERIAL),
          {k: (seen.get("env") or {}).get(k) for k in ("GI_X2_DEVICE", "GI_WICAN_DEVICE")})
    check("identify X2: the tools get the WiCAN board the settings name as GI_WICAN_BOARD",
          (seen.get("env") or {}).get("GI_WICAN_BOARD") == "wican_v3", (seen.get("env") or {}).get("GI_WICAN_BOARD"))
    check("identify X2: the verify's esptool --port is the X2's by-id link, resolved from esptool.device",
          got == "slcan:V0101:NF001" and len(ver) == 1 and x2p and ver[0][2][3:5] == ["--port", x2p],
          (got, ver and ver[0][2][:6], x2p))
    check("identify X2: bench_identify is handed that link as serial_port, in a copy of the settings",
          seen.get("serial_port") == x2p and "serial_port" not in sv, (seen.get("serial_port"), x2p))
    check("identify X2: serial_device_x2_verify.txt and serial_device_bench_identify.txt keep the port, "
          "the IDs matched and what each was used for",
          sorted(files) == ["serial_device_bench_identify.txt", "serial_device_x2_verify.txt"]
          and all(("port: %s\n" % x2p) in t and ("serial: %s\n" % FS.X2_SERIAL) in t for t in files.values())
          and files["serial_device_bench_identify.txt"].startswith("used by: bench_identify")
          and files["serial_device_x2_verify.txt"].startswith("used by: x2_verify"), files)
    for label, et, want in (
            ("a port setting (a tty name)", {"argv": list(ESPTOOL_ARGV), "port": "/dev/ttyACM1"}, "refused"),
            ("no device setting", {"argv": list(ESPTOOL_ARGV)}, "no device setting"),
            ("IDs that match no device", {"argv": list(ESPTOOL_ARGV), "device": FS.device("NOSUCHSERIAL")},
             "no device matches")):
        got, seen, ver, files = t_port(dict(sv, esptool=et))
        check("identify X2: %s RAISES before bench_identify or esptool runs" % label,
              isinstance(got, SG.IdentifyError) and want in str(got) and "serial_port" not in seen and ver == [],
              (got, seen.get("serial_port"), ver))

    def t_bridge(t):
        bi("70df3a43")       # a foreign bridge's 0x7F7 build id: not verified, just read
        t.do[("x2_hold.py", "pins")] = pins("unknown", rc=1)
        return hv["identify"](xs, {}, logdir()), t.named("esptool")
    got, ver = with_tools(t_bridge)
    check("identify X2: a foreign bridge's build id is read as it is, with no verify",
          got == "70df3a43" and ver == [], (got, ver))


def x2_reads(tt, *reads):
    """Stands in for the X2 identify: the pins see no hold, and bench_identify answers each of
    reads in turn (the last one again after that)."""
    seq = list(reads)

    def identify(image, ctx, logdir_, settings_):
        r = seq.pop(0) if len(seq) > 1 else seq[0]
        if isinstance(r, Exception):
            raise r
        return r
    fake_module("bench_identify", identify=identify)
    tt.do[("x2_hold.py", "pins")] = lambda a, e: ("pins: TX (GPIO7) unknown\n", 1, {"x2_hold_pins_T%d.json" % len(a): "{}"})
    tt.do[("x2_jammer.py", "id")] = lambda a, e: ("", 0, {"x2_jammer_id_T%d.json" % len(a): {"banner_ok": False,
                                                                                         "reset_since_open": False}})
    # an SLCAN answer is verified against the pinned slcan app: here it is some other build
    tt.do[("esptool", "--port")] = lambda a, e: ("-- verify FAILED: digest mismatch\n", 2, {})


def x2_writes(result):
    """Stands in for SG._x2_write (the core's esptool flasher): records each write, returns result."""
    calls = []

    def write(image, params, settings_, logdir_):
        calls.append((image.name, [o for o, _p in params["files"]]))
        return dict(result)
    return calls, write


def test_flashers(settings, bench):
    settings = dict(settings, esptool={"argv": list(ESPTOOL_ARGV), "device": FS.device(FS.X2_SERIAL)})
    hooks = SG.make_hooks(settings, SSID, bench.images)
    wm, xh, xj = (bench.images[n] for n in ("wican_man", "x2_held", "x2_jammer"))

    m2 = bench.images["wican_rxq"]     # an image other than _man (wican_man2 until 2026-10-25)
    TOOK, A1 = "...\nVERDICT: (c) TOOK -- page reads the image\n", "VERDICT: (a1) did NOT take: reset at 131072\n"

    from vtrux_bench.run import ota as OTA
    holds = []

    def ota(outs, page=m2.expect, hold=None):
        """outs: each upload's (console, rc), in order, from the core's flash_once (stood in
        for); page: what the WiCAN reads after the first attempt fails (a sha, or an
        exception to raise). Returns (result, each upload's bin)."""
        def t(tt):
            seq, bins = list(outs), []

            def fo(args, hold_=None):
                bins.append(args.bin)
                holds.append(hold_)
                out, rc = seq.pop(0) if seq else ("", 1)
                return {"rc": rc, "console": out, "sent": True, "stop": None, "verdict": None}

            def pg():
                if isinstance(page, Exception):
                    raise page
                return {"elf_sha256": page}
            SG.wican_page = pg
            saved = OTA.flash_once
            OTA.flash_once = fo
            try:            # the core's flasher with the suite's identify and images; never raises
                r = bench.flashers["ota"](wm, wm.params, settings, logdir(), hold=hold)
            except Exception as e:
                r = {"ok": None, "recoverable": None, "detail": "RAISED %r" % e}
            finally:
                OTA.flash_once = saved
            return r, bins
        return with_tools(t)
    check("ota: the suite's flasher is the cycle wrapper on the core's (2026-12-01), taking the runner's hold",
          getattr(bench.flashers["ota"], "takes_hold", False) is True
          and "cycled_first" in bench.flashers["ota"].__qualname__, bench.flashers["ota"].__qualname__)
    check("ota: every WiCAN image names the dual-slot policy (FLASH-SPEC O11)",
          all(im.params.get("retry") == "dual-slot" for im in bench.images.values() if im.board == "wican"),
          {n: im.params.get("retry") for n, im in bench.images.items() if im.board == "wican"})
    target, cur = wm.params["bin"], m2.params["bin"]
    r, bins = ota([(TOOK, 0)], hold="HOLD")
    check("ota: (c) TOOK with exit 0 is ok, one upload", r["ok"] and bins == [target], (r, bins))
    check("ota: the runner's hold reaches the upload (an armed WiCAN disarmed under it, O7)",
          holds[-1:] == ["HOLD"], holds[-1:])
    r, bins = ota([(TOOK, 0)], hold=None)
    check("ota: a call without a hold uploads without one", holds[-1:] == [None], holds[-1:])
    r, bins = ota([(A1, 1), (TOOK, 0), (TOOK, 0)])
    check("ota: a failed upload, the running build restored over itself, then the image again",
          r["ok"] and bins == [target, cur, target], (r, bins))
    check("ota: the first attempt's failure line is kept", "attempt1 wican_man: VERDICT: (a1)" in r["detail"], r)
    r, bins = ota([(A1, 1), (TOOK, 0), (A1, 1)])
    check("ota: a second failure in a row is not ok (the core stops the run), the board restorable",
          not r["ok"] and r["recoverable"] is True and bins == [target, cur, target]
          and r["detail"].count("VERDICT: (a1)") == 2, (r, bins))
    r, bins = ota([(A1, 1), (A1, 1)])
    check("ota: a failed restore is not ok, no third upload, no more WiCAN flashes",
          not r["ok"] and r["recoverable"] is False and bins == [target, cur], (r, bins))
    r, bins = ota([(A1, 1)], page="ee" * 32)
    check("ota: the WiCAN on a build this suite does not have: no restore, no more flashes",
          not r["ok"] and r["recoverable"] is False and bins == [target], (r, bins))
    r, bins = ota([(A1, 1)], page=OSError("no route"))
    check("ota: the page unreadable after a failure: no restore on an unknown state",
          not r["ok"] and r["recoverable"] is False and bins == [target], (r, bins))
    r, bins = ota([("VERDICT: (c) TOOK\n", 2), (TOOK, 0), ("VERDICT: (c) TOOK\n", 2)])
    check("ota: TOOK with a non-zero exit is not ok", not r["ok"] and len(bins) == 3, (r, bins))
    r, bins = ota([("", 0), (TOOK, 0), ("", 0)])
    check("ota: no VERDICT line is not ok", not r["ok"] and "no VERDICT" in r["detail"], r)
    r, bins = ota([(A1, 1), (TOOK, 0), (TOOK, 0)], page=wm.expect)
    check("ota: the board already on the image after a failure: that image restored, then tried again",
          r["ok"] and bins == [target, target, target], (r, bins))

    xa = bench.images["x2_app"]
    saved_write = SG._x2_write
    WROTE = {"ok": True, "phase": "done", "detail": "4 writes verified", "recoverable": True}

    def on(tt, read):
        """identify reads the X2 as read first, as the core does just before it calls a flasher."""
        x2_reads(tt, read)
        hooks["identify"](xa, {}, logdir())

    envs = []

    def hold(out, rc, read="756d6714"):
        def t(tt):
            on(tt, read)

            def do(a, e):
                envs.append(dict(e))
                return out, rc, {}
            tt.do[("x2_hold.py", "hold")] = do
            return hooks["x2_hold"](xh, xh.params, settings, logdir())
        return with_tools(t)
    SG._x2_write = lambda *a: {"ok": False, "detail": "MUST NOT WRITE"}
    try:
        check("x2_hold: not driven, exit 0 is ok", hold("hold: TX (GPIO7) not driven, level unreadable\n", 0)["ok"])
        check("x2_hold: the tool gets settings.esptool.argv as GI_ESPTOOL_ARGV (gi_esptool.py)",
              envs and json.loads(envs[-1].get("GI_ESPTOOL_ARGV", "null")) == ESPTOOL_ARGV,
              envs and envs[-1].get("GI_ESPTOOL_ARGV"))
        check("x2_hold: driven is not ok", not hold("hold: TX (GPIO7) driven -- out_sel 1\n", 0)["ok"])
        check("x2_hold: unknown, exit 1 is not ok", not hold("hold: TX (GPIO7) unknown\n", 1)["ok"])
    finally:
        SG._x2_write = saved_write

    def jam(verdict="PASS", verify_rc=0, flash_rc=0, records=1, read="756d6714"):
        def t(tt):
            on(tt, read)
            files = {("x2_flash_custody_verify-row_T%d.json" % k): {"verdict": verdict} for k in range(records)}
            tt.do[("x2_flash_custody.py", "verify-row")] = lambda a, e: ("", verify_rc, files)
            tt.do[("x2_flash_custody.py", "flash-jammer")] = lambda a, e: ("", flash_rc, {})
            tt.do[("x2_flash_custody.py", "dump")] = lambda a, e: (
                "", 0, {"x2_flash_custody_dump_T.json": {"verdict": "PASS"}})
            r = hooks["x2_jammer"](xj, xj.params, settings, logdir())
            return (r, tt.named("x2_flash_custody.py", "flash-jammer"), tt.named("x2_flash_custody.py", "verify-row"),
                    tt.named("x2_flash_custody.py", "dump"))
        return with_tools(t)
    SG._x2_write = lambda *a: {"ok": False, "detail": "MUST NOT WRITE"}
    try:
        _jam_checks(jam)
    finally:
        SG._x2_write = saved_write

    # the X2 on another image (a charge-interposer run's, held, slcan): x2_app first
    def first(flasher, read, write_result=WROTE, after=("756d6714",)):
        calls, write = x2_writes(write_result)

        def t(tt):
            on(tt, read)
            x2_reads(tt, *after)
            tt.do[("x2_hold.py", "hold")] = lambda a, e: ("hold: TX (GPIO7) not driven\n", 0, {})
            tt.do[("x2_flash_custody.py", "verify-row")] = lambda a, e: (
                "", 0, {"x2_flash_custody_verify-row_T.json": {"verdict": "PASS"}})
            tt.do[("x2_flash_custody.py", "flash-jammer")] = lambda a, e: ("", 0, {})
            im = xh if flasher == "x2_hold" else xj
            r = hooks[flasher](im, im.params, settings, logdir())
            return r, tt.named("x2_hold.py", "hold"), tt.named("x2_flash_custody.py", "flash-jammer")
        SG._x2_write = write
        try:
            return with_tools(t) + (calls,)
        finally:
            SG._x2_write = saved_write
    for fl in ("x2_hold", "x2_jammer"):
        for read in ("70df3a43", "held:not driven", "slcan:V0101:NF001", None):
            r, holds, jams, calls = first(fl, read)
            step = holds if fl == "x2_hold" else jams
            check("%s: the X2 read %s, so x2_app is written first (all four pinned files), read back, then the %s"
                  % (fl, read, "hold" if fl == "x2_hold" else "jammer row"),
                  r["ok"] and calls == [("x2_app", ["0x0", "0x8000", "0xe000", "0x10000"])] and len(step) == 1
                  and "x2_app written first" in r["detail"], (r, calls, len(step)))
        r, holds, jams, calls = first(fl, "756d6714")
        check("%s: the X2 read on x2_app writes nothing first" % fl,
              r["ok"] and calls == [] and "on x2_app already" in r["detail"], (r, calls))
        r, holds, jams, calls = first(fl, "70df3a43", write_result={"ok": False, "phase": "autoreset-before",
                                                                      "detail": "rc 2", "recoverable": False})
        check("%s: a failed x2_app write goes no further, and passes the flash gate's recoverable on" % fl,
              not r["ok"] and r["recoverable"] is False and holds == [] and jams == [] and len(calls) == 1, r)
        r, holds, jams, calls = first(fl, "70df3a43", after=("70df3a43",))
        check("%s: x2_app written but read back as something else goes no further" % fl,
              not r["ok"] and holds == [] and jams == [] and "identify read 70df3a43" in r["detail"], r)
        r, holds, jams, calls = first(fl, "70df3a43", after=(SG.IdentifyError("port"),))
        check("%s: x2_app written but identify could not look goes no further" % fl,
              not r["ok"] and holds == [] and jams == [], r)

    # a failed identify leaves no read behind for the flashers to trust
    calls, write = x2_writes(WROTE)

    def t_cleared(tt):
        on(tt, "756d6714")
        x2_reads(tt, SG.IdentifyError("port"))
        raises(lambda: hooks["identify"](xa, {}, logdir()))
        x2_reads(tt, "756d6714")
        tt.do[("x2_hold.py", "hold")] = lambda a, e: ("hold: TX (GPIO7) not driven\n", 0, {})
        return hooks["x2_hold"](xh, xh.params, settings, logdir())
    SG._x2_write = write
    try:
        r = with_tools(t_cleared)
    finally:
        SG._x2_write = saved_write
    check("x2_hold: after a failed identify, x2_app is written first (the older read is not trusted)",
          r["ok"] and len(calls) == 1, (r, calls))



def _jam_checks(jam):
    """The x2-jammer flasher since the x2_pin move (2026-11-16): the archive row by the row route,
    no custody dump, then verify-row, whose PASS record is the only way to ok."""
    def after(argv, flag):
        return argv[argv.index(flag) + 1] if flag in argv else None
    r, fl, vr, dumps = jam()
    a = fl[0][2] if len(fl) == 1 else []
    check("x2_jammer: flash-jammer --no-dump --row ea762c62044cb5c6 --variant jammer, no dump, no --build",
          r["ok"] and len(fl) == 1 and "--no-dump" in a and after(a, "--row") == "ea762c62044cb5c6"
          and after(a, "--variant") == "jammer" and "--build" not in a and "--dump-record" not in a
          and dumps == [], (r, fl, dumps))
    v = vr[0][2] if len(vr) == 1 else []
    check("x2_jammer: then verify-row on the same row and variant, its PASS named",
          len(vr) == 1 and after(v, "--row") == "ea762c62044cb5c6" and after(v, "--variant") == "jammer"
          and "verify-row PASS" in r["detail"] and "ea762c62044cb5c6" in r["detail"], (r, vr))
    r, fl, vr, dumps = jam(flash_rc=1)
    check("x2_jammer: a failed jammer write stops further X2 flashes, verifies nothing",
          not r["ok"] and r["recoverable"] is False and vr == [], (r, vr))
    r, fl, vr, dumps = jam(verdict="FAIL")
    check("x2_jammer: a verify-row FAIL is not ok, and stops further X2 flashes",
          not r["ok"] and r["recoverable"] is False and r["phase"] == "verify-row", r)
    r, fl, vr, dumps = jam(verify_rc=1)
    check("x2_jammer: verify-row exiting non-zero is not ok", not r["ok"] and r["phase"] == "verify-row", r)
    r, fl, vr, dumps = jam(records=0)
    check("x2_jammer: no verify-row record is not ok", not r["ok"] and r["phase"] == "verify-row", r)
    r, fl, vr, dumps = jam(records=2)
    check("x2_jammer: two verify-row records (which one?) is not ok", not r["ok"] and r["phase"] == "verify-row", r)


def reboot_tool(verdict="PASS", rc=0, write=True, extra=None, seen=None, envs=None):
    """Stands in for wican_reboot.py: writes the record where --out says; envs gets the
    environment it was given."""
    def fn(argv, env):
        if envs is not None:
            envs.append(dict(env))
        if seen is not None:
            seen.append("wican_reboot")
        if write:
            rec = dict(verdict=verdict, detail="%s stand-in" % verdict, found_image="wican_man",
                       found_sha="ab" * 32, differs_from_first=False, came_up_armed=False, disarmed=None,
                       before={"mode": 3, "reasons": {"abort_latched": True}})
            rec.update(extra or {})
            with open(argv[argv.index("--out") + 1], "w", encoding="utf-8") as f:
                json.dump(rec, f)
        return "%s stand-in\n" % verdict, rc, {}
    return fn


def rom_tool(held=False, released=None, code=0, write=True, seen=None, calls=None):
    """Stands in for bench/wican_rom.py (2026-12-05): writes its record where --out says, with
    held, released and exit as given, and exits code; seen gets "wican_rom" in call order,
    calls each argv."""
    def fn(argv, env):
        if seen is not None:
            seen.append("wican_rom")
        if calls is not None:
            calls.append(list(argv))
        if write:
            rec = dict(tool="wican_rom.py", op=argv[argv.index("--out") - 1], held=held, released=released,
                       exit=code, detail="stand-in: held %s, released %s" % (held, released), calls=[])
            with open(argv[argv.index("--out") + 1], "w", encoding="utf-8") as f:
                json.dump(rec, f)
        return "stand-in\n", code, {}
    return fn


def boot_tool(code=0, before="match", write=True, seen=None, calls=None):
    """Stands in for bench/wican_boot.py (2026-12-12): writes its record where --out says, with
    exit and before as given, and exits code; seen gets "wican_boot" in call order, calls each argv."""
    def fn(argv, env):
        if seen is not None:
            seen.append("wican_boot")
        if calls is not None:
            calls.append(list(argv))
        if write:
            rec = dict(tool="wican_boot.py", op=argv[argv.index("--built") - 1], before=before, exit=code,
                       detail="stand-in: before %s, exit %s" % (before, code), calls=[])
            with open(argv[argv.index("--out") + 1], "w", encoding="utf-8") as f:
                json.dump(rec, f)
        return "stand-in\n", code, {}
    return fn


def opts(argv, flag):
    return [argv[i + 1] for i, a in enumerate(argv) if a == flag and i + 1 < len(argv)]


def test_board_hooks(settings, bench, emu):
    """The core's on_start / on_end (port plan step 4; user 2026-10-20): the WiCAN's
    run wican_reboot.py and pass only on its PASS; the X2's do nothing."""
    check("board hooks: the bench suite has on_start and on_end",
          callable(bench.on_start) and callable(bench.on_end))
    check("board hooks: the emulated suite has none (no hardware)", emu.on_start is None and emu.on_end is None)
    wm, rt, xa = bench.images["wican_man"], bench.images["wican_rt"], bench.images["x2_app"]
    wican = {n: im.expect for n, im in bench.images.items() if im.board == "wican"}
    order = []
    SG.join_hotspot = lambda settings_: order.append("join") or (True, "joined (test)")

    def page_up():
        order.append("page")
        return {"elf_sha256": "ab" * 32}

    def call(which, board, image, tool=None, page=page_up, rom=None, boot=None, suite=None):
        def t(tt):
            SG.wican_page = page
            if tool is not None:
                tt.do["wican_reboot.py"] = tool
            tt.do["wican_rom.py"] = rom or rom_tool()
            tt.do["wican_boot.py"] = boot or boot_tool()
            d = logdir()
            try:
                out = getattr(suite or bench, which)(board, image, {}, d)
            except Exception as e:          # a step that raises is a failed check here, not a crash
                out = dict(ok="raised", detail=repr(e), found={})
            return out, tt.named("wican_reboot.py"), d
        return with_tools(t)

    out, calls, _ = call("on_start", "x2", xa, reboot_tool())
    check("board hooks: the X2's start step does nothing and passes",
          out["ok"] is True and calls == [], (out, calls))
    out, calls, _ = call("on_end", "x2", None, reboot_tool())
    check("board hooks: the X2's end step does nothing and passes", out["ok"] is True and calls == [], (out, calls))

    envs = []
    out, calls, d = call("on_start", "wican", rt, reboot_tool(envs=envs))
    argv = calls[0][2] if calls else []
    known = dict(kv.split("=", 1) for kv in opts(argv, "--known"))
    # 2026-11-18: wican_reboot.py rejoins the hotspot through GI_OTA_SETTINGS after the
    # reboot (the phone never rejoins by itself); before, the suite dropped the value
    got = (envs[0] if envs else {}).get("GI_OTA_SETTINGS")
    check("board hooks: wican_reboot.py gets settings.ota as GI_OTA_SETTINGS (its rejoin after the reboot)",
          got is not None and json.loads(got) == settings["ota"], (got, settings.get("ota")))
    check("board hooks: the WiCAN's start runs wican_reboot.py once, from the harness folder",
          len(calls) == 1 and os.path.normpath(argv[len(SG._py(settings))]) ==
          os.path.normpath(os.path.join(SG.harness_dir(settings), "wican_reboot.py")), argv)
    check("board hooks: start names the run's first image (--first)",
          opts(argv, "--first") == ["wican_rt"] and not opts(argv, "--want") and "--want-unknown" not in argv, argv)
    check("board hooks: --known is every WiCAN image with its sha, and no X2 image",
          known == wican and len(known) >= 4, (sorted(known), sorted(wican)))
    check("board hooks: start passes on the tool's PASS, and keeps what it found",
          out["ok"] is True and out["found"]["before_mode"] == 3 and out["found"]["before_latched"] is True
          and out["found"]["found_image"] == "wican_man" and out["found"]["record"]
          and os.path.exists(os.path.join(d, out["found"]["record"])), out)
    check("board hooks: the record and the tool's log are in the hook's log folder",
          sorted(os.path.splitext(n)[1] for n in os.listdir(d) if n.startswith("wican_reboot_start_"))
          == [".json", ".txt"], os.listdir(d))

    out, calls, _ = call("on_end", "wican", wm, reboot_tool())
    argv = calls[0][2] if calls else []
    check("board hooks: the end names the image the core believes (--want)",
          opts(argv, "--want") == ["wican_man"] and not opts(argv, "--first") and out["ok"] is True, (argv, out))
    out, calls, _ = call("on_end", "wican", None, reboot_tool())
    argv = calls[0][2] if calls else []
    check("board hooks: an end where the core does not know the image says so (--want-unknown)",
          "--want-unknown" in argv and not opts(argv, "--want") and out["ok"] is True, (argv, out))

    out, _, _ = call("on_start", "wican", wm, reboot_tool("FAIL", 1, extra={"detail": "FAIL start wican, found X"}))
    check("board hooks: the tool's FAIL fails the step, with its detail",
          out["ok"] is False and out["detail"] == "FAIL start wican, found X", out)
    out, _, _ = call("on_start", "wican", wm, reboot_tool("FAIL", 0))
    check("board hooks: exit 0 with a FAIL record still fails", out["ok"] is False, out)
    out, _, _ = call("on_end", "wican", wm, reboot_tool("PASS", 1))
    check("board hooks: a PASS record with a non-zero exit fails", out["ok"] is False, out)
    out, _, _ = call("on_start", "wican", wm, reboot_tool(write=False, rc=1))
    check("board hooks: no record fails, saying so", out["ok"] is False and "no record" in out["detail"], out)

    out, _, d = call("on_start", "wican", wm, reboot_tool(extra={"note": "on " + SSID}))
    check("board hooks: the SSID is out of the step's record and log",
          out["ok"] and all(SSID not in open(os.path.join(d, n), encoding="utf-8").read() for n in os.listdir(d)),
          os.listdir(d))

    def down():
        order.append("page")
        raise OSError("no route")
    order.clear()
    out, calls, _ = call("on_start", "wican", wm, reboot_tool(seen=order), page=down)
    check("board hooks: an unreadable page joins the AP before the reboot tool runs",
          "join" in order and "wican_reboot" in order and order.index("join") < order.index("wican_reboot"), order)
    check("board hooks: a page still unreadable is left to the tool (it runs and decides)",
          len(calls) == 1 and out["ok"] is True, (calls, out))

    # The WiCAN's ROM download mode (the charge-interposer's hold; gen-inhibit reviewer, 2026-12-05,
    # item 2): an unread page at the start runs wican_rom.py release first; up, it does not run.
    order.clear()
    roms = []
    out, calls, d = call("on_start", "wican", wm, reboot_tool(seen=order), page=down,
                         rom=rom_tool(True, True, seen=order, calls=roms))
    argv = roms[0] if roms else []
    check("board hooks: an unread page at the start runs wican_rom.py release once, before the reboot tool",
          len(roms) == 1 and "release" in argv and order.index("wican_rom") < order.index("wican_reboot")
          and os.path.normpath(argv[len(SG._py(settings))])
          == os.path.normpath(os.path.join(SG.harness_dir(settings), "wican_rom.py")), (order, roms))
    check("board hooks: wican_rom.py's record is in the hook's log folder, named for the start",
          opts(argv, "--out") and os.path.dirname(opts(argv, "--out")[0]) == d
          and os.path.basename(opts(argv, "--out")[0]).startswith("wican_rom_start_")
          and os.path.exists(opts(argv, "--out")[0]), argv)
    check("board hooks: a release then the reboot tool's PASS passes, and found says it was released",
          out["ok"] is True and (out["found"].get("rom") or {}).get("released") is True
          and (out["found"].get("rom") or {}).get("held") is True, out)
    check("board hooks: after a release the page is read again before the reboot tool runs",
          order.count("page") >= 2 and order.index("wican_rom") < len(order) - 1 - order[::-1].index("page")
          < order.index("wican_reboot"), order)
    # Not held: after a charge-interposer run in wican_mode off the WiCAN was unpowered and off USB,
    # and the runner's supply step has just powered it on (user ruling, 2026-12-05). wican_rom.py
    # finds no ROM loader; the page is read until it answers, then the reboot tool runs.
    order.clear()
    n_reads = [0]

    def late():
        order.append("page")
        n_reads[0] += 1
        if n_reads[0] <= 4:         # the start's own read (3 tries), then one more
            raise OSError("booting")
        return {"elf_sha256": "ab" * 32}
    out, calls, _ = call("on_start", "wican", wm, reboot_tool(seen=order), page=late,
                         rom=rom_tool(False, None, seen=order))
    rom = out["found"].get("rom") or {}
    check("board hooks: not held (just powered on): the page is read until it answers, then the reboot tool runs",
          out["ok"] is True and rom.get("held") is False and rom.get("page") == "answered at read 1"
          and order.index("wican_rom") < len(order) - 1 - order[::-1].index("page") < order.index("wican_reboot"),
          (order, out))
    order.clear()
    roms = []
    out, calls, _ = call("on_start", "wican", wm, reboot_tool(seen=order), page=down,
                         rom=rom_tool(True, False, code=1, calls=roms))
    check("board hooks: held and not released fails the start, and the reboot tool does not run",
          out["ok"] is False and "not released" in out["detail"] and calls == [] and len(roms) == 1, (out, calls))
    out, calls, _ = call("on_start", "wican", wm, reboot_tool(), page=down, rom=rom_tool(code=2))
    check("board hooks: wican_rom.py refusing fails the start, saying so", out["ok"] is False
          and "refused" in out["detail"] and calls == [], (out, calls))
    out, calls, _ = call("on_start", "wican", wm, reboot_tool(), page=down, rom=rom_tool(write=False, code=1))
    check("board hooks: wican_rom.py leaving no record fails the start, saying so",
          out["ok"] is False and "no record" in out["detail"] and calls == [], (out, calls))
    roms = []
    out, calls, _ = call("on_start", "wican", wm, reboot_tool(), rom=rom_tool(True, True, calls=roms))
    check("board hooks: a page that answers at the start runs no wican_rom.py",
          roms == [] and out["ok"] is True and "rom" not in out["found"], (roms, out))
    roms = []
    out, calls, _ = call("on_end", "wican", wm, reboot_tool(), page=down, rom=rom_tool(True, True, calls=roms))
    check("board hooks: an unread page at the end runs no wican_rom.py (the end only reads)",
          roms == [] and len(calls) == 1, (roms, calls))

    # The bootloader at 0x0 (2026-12-12, the gen-inhibit reviewer's item (c) of the jammer
    # bootloader finding): the start runs wican_boot.py check first, against the prod build's
    # bootloader; anything but its exit 0 fails the start, and nothing else runs.
    order.clear()
    boots, roms = [], []
    out, calls, d = call("on_start", "wican", wm, reboot_tool(seen=order), page=down,
                         rom=rom_tool(True, True, seen=order, calls=roms), boot=boot_tool(seen=order, calls=boots))
    argv = boots[0] if boots else []
    check("board hooks: the start runs wican_boot.py check once, first, from the harness folder",
          len(boots) == 1 and order and order[0] == "wican_boot" and argv[len(SG._py(settings))
                                                                          + 1:][:1] == ["check"]
          and os.path.normpath(argv[len(SG._py(settings))])
          == os.path.normpath(os.path.join(SG.harness_dir(settings), "wican_boot.py")), (order, boots))
    check("board hooks: wican_boot.py checks against the prod build's bootloader (gi_prod_dir)",
          opts(argv, "--built") == [os.path.join(settings["gi_prod_dir"], "bootloader", "bootloader.bin")], argv)
    check("board hooks: wican_boot.py's record is in the hook's log folder, named for the start, and in found",
          opts(argv, "--out") and os.path.dirname(opts(argv, "--out")[0]) == d
          and os.path.basename(opts(argv, "--out")[0]).startswith("wican_boot_start_")
          and os.path.exists(opts(argv, "--out")[0]) and out["ok"] is True
          and (out["found"].get("boot") or {}).get("before") == "match", (argv, out))
    def rc0_record1(argv, env, _t=boot_tool(code=1, before="mismatch")):
        _t(argv, env)                   # the record says exit 1; the process exits 0
        return "stand-in\n", 0, {}
    for label, tool in (("a bootloader that is not the build's (exit 1)", boot_tool(code=1, before="mismatch")),
                        ("wican_boot.py refusing (exit 2)", boot_tool(code=2, before=None)),
                        ("a record saying exit 1 under rc 0", rc0_record1),
                        ("no record", boot_tool(code=1, write=False))):
        order.clear()
        out, calls, _ = call("on_start", "wican", wm, reboot_tool(seen=order), page=page_up,
                             rom=rom_tool(seen=order), boot=tool)
        check("board hooks: %s fails the start, and nothing else runs (no page, wican_rom.py or reboot tool)"
              % label, out["ok"] is False and "START" in out["detail"] and calls == [] and order == [], (out, order))
    order.clear()
    boots = []
    out, calls, _ = call("on_end", "wican", wm, reboot_tool(), boot=boot_tool(calls=boots))
    check("board hooks: the end runs no wican_boot.py", boots == [] and out["ok"] is True, (boots, out))
    boots = []
    out, calls, _ = call("on_start", "x2", xa, reboot_tool(), boot=boot_tool(calls=boots))
    check("board hooks: the X2's start runs no wican_boot.py", boots == [] and out["ok"] is True, (boots, out))

    # The boot check's reference (2026-12-16, user, through the gen-inhibit reviewer: no prod build for
    # individual bench tests). With a prod tree, the prod build's bootloader, recorded as such; without
    # one, the wican_man dev build's of the same gi_commit, recorded with its build, path and sha256.
    boots = []
    out, calls, _ = call("on_start", "wican", wm, reboot_tool(), boot=boot_tool(calls=boots))
    ref = (out["found"].get("boot") or {}).get("reference") or {}
    check("board hooks: with a prod tree the boot check's reference is recorded as the prod build of gi_commit",
          ref.get("build") == "prod build e3d9437" and ref.get("path")
          == os.path.join(settings["gi_prod_dir"], "bootloader", "bootloader.bin"), ref)
    boot_bin = os.path.join(SG.variant_dir(settings["gi_images"], OBD_BUILDS["wican_man"]),
                            "bootloader", "bootloader.bin")
    os.makedirs(os.path.dirname(boot_bin), exist_ok=True)
    with open(boot_bin, "wb") as f:
        f.write(b"\xe9 the man dev build's bootloader (test)")
    with open(boot_bin, "rb") as f:
        want_sha = hashlib.sha256(f.read()).hexdigest()
    for label, s in (("absent", {k: v for k, v in settings.items() if k != "gi_prod_dir"}),
                     ("null", dict(settings, gi_prod_dir=None)), ("empty", dict(settings, gi_prod_dir=""))):
        nb = SG.bench(s)
        boots = []
        out, calls, _ = call("on_start", "wican", nb.images["wican_man"], reboot_tool(), boot=boot_tool(calls=boots),
                             suite=nb)
        argv = boots[0] if boots else []
        check("board hooks: no prod tree (%s): wican_boot.py checks against the wican_man dev build's bootloader"
              % label, opts(argv, "--built") == [boot_bin], argv)
        ref = (out["found"].get("boot") or {}).get("reference") or {}
        check("board hooks: no prod tree (%s): the start records the reference: the dev build, its path, its sha256"
              % label, out["ok"] is True and ref.get("build", "").startswith("dev build man of e3d9437")
              and ref.get("path") == boot_bin and ref.get("sha256") == want_sha, (out.get("ok"), ref))
    os.remove(boot_bin)


def test_pro_board(settings, bench):
    """The WiCAN Pro in the settings (2026-12-29; spec 12.4 "Per board"): the same groups and checks,
    each WiCAN image the Pro's own variant and file, though the OBD's builds are in the same tree; the
    boot check's reference is the Pro's man build; settings with no board, or another name, are
    refused before the take."""
    pro = {"wican_man": "pro_engmon", "wican_rt": "pro_engmon_rt", "wican_txabort": "pro_engmon_uni_txabort",
           "wican_abortwin": "pro_engmon_abortwin", "wican_rxq": "pro_engmon_rxq", "wican_forceinh": "pro_engmon_forceinh",
           "wican_autoarm": "pro_engmon_autoarm"}
    ps = dict(settings, wican=dict(settings["wican"], board="wican_pro"), gi_prod_dir=None)
    check("Pro: the suite's images are the Pro's variants", SG.wican_builds(ps) == pro, SG.wican_builds(ps))
    e = raises(lambda: SG.bench(ps), ValueError)
    check("Pro: a tree with the OBD's builds only refuses the suite", e is not None, e)
    want = {}
    for k, (name, d) in enumerate(sorted(pro.items())):
        want[name] = fake_bin(os.path.join(settings["gi_images"], "build", d, "wican-fw_pro_t.bin"), "e3d9437", 0x40 + k)
    try:
        pb, ob = SG.bench(ps), SG.bench(dict(settings, gi_prod_dir=None))
        got = {n: (os.path.relpath(im.params["bin"], settings["gi_images"]), im.expect)
               for n, im in pb.images.items() if im.board == "wican"}
        check("Pro: every WiCAN image is the Pro's file, in its variant's folder, by its own ELF hash",
              got == {n: (os.path.join("build", d, "wican-fw_pro_t.bin"), want[n]) for n, d in pro.items()}, got)
        check("Pro: the same groups and checks as on the OBD",
              [(g.name, g.image, [c.id for c in g.checks]) for g in pb.groups]
              == [(g.name, g.image, [c.id for c in g.checks]) for g in ob.groups])
        cs = [c for g in pb.groups for c in g.checks if not c.skip]
        check("Pro: every check's tools get GI_WICAN_BOARD wican_pro",
              cs and all(c.env.get("GI_WICAN_BOARD") == "wican_pro" for c in cs),
              [c.id for c in cs if c.env.get("GI_WICAN_BOARD") != "wican_pro"])
        b12 = {n: [c.outputs for g in b.groups for c in g.checks if c.id == "B12"] for n, b in (("pro", pb), ("obd", ob))}
        cores = ["B12_%d_live_crash_%s_core%d.txt" % x for x in ((2, "illegal", 0), (3, "illegal", 1),
                                                                 (5, "abort", 0), (6, "abort", 1))]
        check("Pro: B12 wants a file of each crash on each core, the OBD's wants its three crashes; both the refused core",
              len(b12["pro"]) == len(b12["obd"]) == 1
              and [f for f in b12["pro"][0] if "crash" in f] == cores
              and [f for f in b12["obd"][0] if "crash" in f] == ["B12_%d_live_crash.txt" % k for k in (2, 3, 6)]
              and all("B12_core_refused.txt" in b12[n][0] and "B12_7_off_reboot.txt" in b12[n][0] for n in b12), b12)
        b21 = [c for c in cs if c.id == "B21"]
        check("Pro: B21's image is {gi_images}/build/pro_engmon/<its file>",
              b21 and b21[0].argv[2] == "{gi_images}/build/pro_engmon/wican-fw_pro_t.bin", b21 and b21[0].argv)
        path, rec = SG.boot_reference(ps)
        check("Pro: the boot check's reference is the pro_engmon dev build's bootloader",
              path == os.path.join(settings["gi_images"], "build", "pro_engmon", "bootloader", "bootloader.bin")
              and rec["build"].startswith("dev build pro_engmon of e3d9437"), (path, rec))
        e = raises(lambda: SG.bench(dict(ps, gi_prod_dir=settings["gi_prod_dir"])), ValueError)
        check("Pro: the OBD's prod image refuses the suite", e is not None and "wican_pro" in str(e), e)
    finally:
        for d in pro.values():
            rmtree(os.path.join(settings["gi_images"], "build", d))
    for label, wic in (("no board", {"usb_device": settings["wican"]["usb_device"]}),
                       ("another name", dict(settings["wican"], board="wican_obd"))):
        e = raises(lambda: SG.bench(dict(settings, wican=wic)), ValueError)
        check("board: settings with %s refuse the bench suite, naming the setting" % label,
              e is not None and "settings.wican.board" in str(e), e)
    check("board: the OBD's suite is as it was", [im.params.get("bin") for im in SG.bench(settings).images.values()]
          == [im.params.get("bin") for im in bench.images.values()])


def test_no_prod(settings, bench):
    """Settings with no prod tree (2026-12-16, user, through the gen-inhibit reviewer: no prod build for
    individual bench tests): no wican_prod image and no prod group, so no check of such a run can
    select a prod image; every other group and check as with one; the OTA group's argv names no prod
    folder. With a prod tree the suite is unchanged."""
    groups = {g.name: [c.id for c in g.checks] for g in bench.groups}
    check("no prod: with a prod tree the suite has wican_prod and the prod group",
          "wican_prod" in bench.images and "prod" in groups, sorted(groups))
    for label, s in (("absent", {k: v for k, v in settings.items() if k != "gi_prod_dir"}),
                     ("null", dict(settings, gi_prod_dir=None)), ("empty", dict(settings, gi_prod_dir=""))):
        nb = SG.bench(s)
        ng = {g.name: [c.id for c in g.checks] for g in nb.groups}
        check("no prod (%s): no wican_prod image, and no group puts one on a board" % label,
              "wican_prod" not in nb.images and not any("wican_prod" in g.image for g in nb.groups),
              (sorted(nb.images), [g.image for g in nb.groups]))
        check("no prod (%s): every group but prod, with the same checks" % label,
              ng == {k: v for k, v in groups.items() if k != "prod"}, (sorted(ng), sorted(groups)))
        argvs = [c.argv for g in nb.groups for c in g.checks if any("baseline_b_otagroup.sh" in a for a in c.argv)]
        check("no prod (%s): the OTA group's checks name no prod folder" % label,
              argvs and all(a[2:4] == ["{gi_images}", "none"] for a in argvs), argvs)
        check("no prod (%s): the images of the other WiCAN builds are the same" % label,
              {n: im.expect for n, im in nb.images.items()}
              == {n: im.expect for n, im in bench.images.items() if n != "wican_prod"})
    argvs = [c.argv for g in bench.groups for c in g.checks if any("baseline_b_otagroup.sh" in a for a in c.argv)]
    check("no prod: with a prod tree the OTA group's checks name {gi_prod_dir}",
          argvs and all(a[2:4] == ["{gi_images}", "{gi_prod_dir}"] for a in argvs), argvs)


def test_board_hooks_e2e(settings, bench):
    """Reviewer condition 5: a killed run leaves the WiCAN armed and latched; the next
    start's hook reboots it, disarms what comes up armed, passes, and says what it
    found. The real wican_reboot.py against test_wican_reboot.py's fake device."""
    # The harness is bench/ of the settings' gi_tools (this folder here, 2026-10-22), which
    # the hooks run in place: no copy into the fake reverse-it root, which held it before.
    src = SG.harness_dir(settings)
    if not os.path.exists(os.path.join(src, "test_wican_reboot.py")):
        check("board hooks e2e: the suite's harness folder holds test_wican_reboot.py", False, src)
        return
    sys.path.insert(0, src)
    try:
        import test_wican_reboot as TW
    finally:
        sys.path.remove(src)
    srv = TW.http.server.ThreadingHTTPServer(("127.0.0.1", 0), TW.Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    saved_host, saved_page, saved_run = os.environ.get("GI_WICAN_HOST"), SG.wican_page, SG._run
    os.environ["GI_WICAN_HOST"] = "127.0.0.1:%d" % srv.server_address[1]
    man, rt = bench.images["wican_man"], bench.images["wican_rt"]
    # wican_boot.py (2026-12-12) reads the WiCAN's flash over USB: a stand-in that passes here,
    # so no esptool runs; every other tool is the real one
    boot_pass = boot_tool()

    def run_e2e(argv, logpath, env_extra, cwd, timeout):
        if any(os.path.basename(a) == "wican_boot.py" for a in argv):
            out, rc, _ = boot_pass(argv, env_extra)
            with open(logpath, "w", encoding="utf-8") as f:
                f.write(out)
            return rc
        return saved_run(argv, logpath, env_extra, cwd, timeout)
    SG._run = run_e2e

    def case(which, image, dev):
        TW.Fake.dev = dev
        SG.wican_page = lambda: {"elf_sha256": dev.sha}
        d = logdir()
        try:
            out = getattr(bench, which)("wican", image, {}, d)
        except Exception as e:
            out = dict(ok="raised", detail=repr(e), found={})
        text = "".join(open(os.path.join(d, n), encoding="utf-8").read() for n in os.listdir(d))
        return out, list(dev.paths), text
    try:
        out, paths, text = case("on_start", man, TW.Dev(sha=man.expect, mode=3, latched=True))
        f = out.get("found") or {}
        check("board hooks e2e: armed and latched by a killed run, the start reboots and passes",
              out["ok"] is True and "POST /system_reboot" in paths, (out, paths))
        check("board hooks e2e: and says what it found (mode 3, latched, on wican_man, the first image)",
              f.get("before_mode") == 3 and f.get("before_latched") is True and f.get("found_image") == "wican_man"
              and f.get("differs_from_first") is False and "before: mode 3, latched True" in out["detail"], out)
        check("board hooks e2e: no other page field reaches the step's files",
              "FAKE_SSID_VALUE" not in text and "FAKE_PASS_VALUE" not in text)

        out, paths, _ = case("on_start", rt, TW.Dev(sha=man.expect, mode=2, boot_mode=2))
        f = out.get("found") or {}
        check("board hooks e2e: an image that comes up armed is disarmed, passes, and says so",
              out["ok"] is True and f.get("came_up_armed") is True and f.get("disarmed") is True
              and "POST /gen_inhibit_set?mode=0" in paths, (out, paths))
        check("board hooks e2e: a suite image other than the run's first is marked",
              f.get("differs_from_first") is True and "not the run's first image wican_rt" in out["detail"], out)

        odd = "cd" * 32
        out, _, _ = case("on_start", man, TW.Dev(sha=odd))
        f = out.get("found") or {}
        check("board hooks e2e: an unknown image passes the start, recorded as unknown with its hash, "
              "and as not the first (gen-inhibit reviewer, 2026-11-18)",
              out["ok"] is True and odd in out["detail"] and f.get("found_unknown") is True
              and f.get("found_sha") == odd and f.get("found_image") is None
              and f.get("differs_from_first") is True, out)
        out, _, _ = case("on_start", man, TW.Dev(sha=None))
        check("board hooks e2e: a page that names no image fails the start", out["ok"] is False, out)
        out, _, _ = case("on_start", man, TW.Dev(sha=man.expect, after_latched=True))
        check("board hooks e2e: a latch that survives the reboot fails the start", out["ok"] is False, out)

        out, _, _ = case("on_end", man, TW.Dev(sha=man.expect, mode=2, boot_mode=2))
        f = out.get("found") or {}
        check("board hooks e2e: the release reboots, disarms and confirms the image the core believes",
              out["ok"] is True and f.get("came_up_armed") is True and f.get("disarmed") is True, out)
        out, _, _ = case("on_end", man, TW.Dev(sha=rt.expect))
        check("board hooks e2e: a release on another image is not confirmed", out["ok"] is False, out)
        out, _, _ = case("on_end", None, TW.Dev(sha=man.expect))
        check("board hooks e2e: a release the core cannot name is not confirmed", out["ok"] is False, out)
    finally:
        srv.shutdown()
        srv.server_close()
        SG.wican_page, SG._run = saved_page, saved_run
        if saved_host is None:
            os.environ.pop("GI_WICAN_HOST", None)
        else:
            os.environ["GI_WICAN_HOST"] = saved_host


class LiveDev:
    """A WiCAN for test_end_after_live: its page, a disarm (mode 0; a latch stays, as on run
    gen-inhibit-bench_20261201T194024_f1cc), a power cycle (a new boot, armed, nothing
    latched, unless boots_latched), and an OTA that took."""

    def __init__(self, sha, mode=3, latched=False, reason="", uptime=60000, boots_latched=False):
        self.sha, self.mode, self.latched, self.reason, self.uptime = sha, mode, latched, reason, uptime
        self.boots_latched, self.boots, self.disarms = boots_latched, 0, 0

    def page(self):
        return {"elf_sha256": self.sha, "mode": self.mode, "uptime_ms": self.uptime,
                "abort_latched": self.latched, "abort_reason": self.reason, "disabled": False,
                "disable_reason": "", "self_off": "", "inhibit_live": self.mode != 0 and not self.latched,
                "reset_reason": "POWERON" if self.boots else "SW"}

    def disarm(self):
        self.disarms += 1
        self.mode = 0

    def power_cycle(self):
        self.boots += 1
        self.mode, self.latched, self.uptime = 3, self.boots_latched, 1500
        self.reason = "bus lost" if self.boots_latched else ""


class FakeSupply:
    """The bench supply's client for test_end_after_live: each call recorded; power_up boots
    the device, or raises `fail`."""

    def __init__(self, dev, fail=None):
        self.dev, self.fail, self.calls = dev, fail, []

    def output(self, on):
        self.calls.append(("output", on))
        return {"read_back": {"on": on}}

    def power_up(self, volts, amps):
        self.calls.append(("power_up", volts, amps))
        if self.fail:
            raise self.fail
        self.dev.power_cycle()
        return {"volts_out": volts}


def test_end_after_live(settings, bench):
    """An end after a case that ends live (gen-inhibit reviewer, 2026-12-01): run
    gen-inhibit-bench_20261201T194024_f1cc ended on A2; the board, on wican_autoarm, had
    latched "bus lost", and the end pass's load of wican_man stopped at the core's disarm
    check. Here the core's own end pass (Engine.end_pass) runs over the suite's identify and
    "ota" flasher, with the core's own disarm (ota.disarm_if_held, clean()) against a fake
    page; only the upload (flash_once's write) and the supply's client stand in."""
    from vtrux_bench.run import ota as OTA
    from vtrux_bench.run.record import Recorder
    man, aa = bench.images["wican_man"], bench.images["wican_autoarm"]
    s_sup = dict(settings, supply={"socket": os.path.join(BASE, "supply.sock")})
    c = raises(lambda: SG.supply_client(s_sup))
    sc = SG.supply_client(s_sup) if c is None else None
    check("end after live: the supply client is the runner's (this suite's role, the runner's pid, the "
          "settings' socket)", sc is not None and sc.role == SG.ROLE and sc.pid == os.getpid()
          and sc.socket_path == s_sup["supply"]["socket"], (c, sc and (sc.role, sc.pid, sc.socket_path)))
    check("end after live: settings with no supply give no client",
          isinstance(raises(lambda: SG.supply_client(settings)), ValueError))

    def end(dev, fail=None, last="wican_autoarm"):
        """The core's end pass with the board last on `last`: (end-pass status, supply calls,
        uploads, the cycle records, console text)."""
        sup = FakeSupply(dev, fail)
        uploads = []

        def fo(args, hold_=None):
            res = {"rc": 1, "console": "", "sent": False, "stop": None, "verdict": None}
            mode = dev.mode
            if mode != 0:       # as _flash_once: the core's disarm, under the hold
                mode = OTA.disarm_if_held(args, hold_, res, mode)
            if res.get("stop") or mode != 0:
                return res
            uploads.append(args.bin)
            dev.sha = man.expect
            dev.uptime = 900
            return dict(res, rc=0, sent=True, console="...\nVERDICT: (c) TOOK -- page reads the image\n")

        def t(tt):
            SG.wican_page = dev.page
            SG._sleep = lambda s: sup.calls.append(("sleep", s))    # with_tools puts it back
            saved = OTA.flash_once, OTA.set_mode, OTA.read_page, SG.supply_client
            OTA.flash_once = fo
            OTA.set_mode = lambda host, mode, offset=None, timeout=None: (dev.disarm(), (200, ""))[1]
            OTA.read_page = lambda host, timeout: dev.page()
            SG.supply_client = lambda settings_: sup
            out = io.StringIO()
            try:
                eng = Engine(bench, settings)
                eng.run_dir, eng.run_id = logdir(), "t"
                eng.rec = Recorder(eng.run_dir, "t")
                eng.board_image, eng.board_last = {"wican": last}, {"wican": last}
                eng.board_touched.add("wican")
                eng.lock_ours = lambda: (True, "held by the test")
                with contextlib.redirect_stdout(out):
                    eng.end_pass([])
                st = [g for g in eng.groups_out if g["name"] == "end-pass"]
                status = st[-1]["status"] if st else "no end-pass"
                status += "".join(" [identify-error %s]" % e.get("error") for e in eng.rec.events
                                  if e.get("kind") == "identify-error")
                cyc = []
                for root, _ds, fs in os.walk(eng.run_dir):
                    for n in sorted(fs):
                        if n.startswith("wican_cycle_"):
                            with open(os.path.join(root, n), encoding="utf-8") as f:
                                cyc.append(json.load(f))
            except Exception as e:
                status, cyc = "RAISED %r" % (e,), []
            finally:
                OTA.flash_once, OTA.set_mode, OTA.read_page, SG.supply_client = saved
            return status, sup.calls, uploads, cyc, out.getvalue()
        return with_tools(t)

    lost = "bus lost -- no 0x051 (latched; CAN link down)"
    dev = LiveDev(aa.expect, mode=3, latched=True, reason=lost)
    status, calls, ups, cyc, _ = end(dev)
    check("end after live: the end pass loads wican_man over a live, latched wican_autoarm (%s)" % status[:90],
          "wican: idle-safe load: flashed wican to wican_man" in status and dev.sha == man.expect
          and ups == [man.params["bin"]], (status, ups))
    check("end after live: the board power-cycled first (off, %s s, up at the run's setpoint), then disarmed "
          "by the core" % SG.CYCLE_OFF_S,
          calls == [("output", False), ("sleep", SG.CYCLE_OFF_S), ("power_up", SG.SUPPLY.volts, SG.SUPPLY.amps)]
          and SG.CYCLE_OFF_S >= 2.0 and dev.boots == 1 and dev.disarms == 1, (calls, dev.boots, dev.disarms))
    check("end after live: the cycle is recorded, the latch before it and the new boot after it",
          len(cyc) == 1 and cyc[0]["ok"] is True and cyc[0]["before"]["reasons"]["abort_latched"] is True
          and cyc[0]["after"]["reasons"]["abort_latched"] is False and cyc[0]["after"]["uptime_ms"] == 1500
          and cyc[0]["off_s"] == SG.CYCLE_OFF_S, cyc)

    dev = LiveDev(aa.expect, mode=3, latched=False)
    status, calls, ups, cyc, _ = end(dev)
    check("end after live: an armed wican_autoarm with nothing latched is power-cycled and loaded too",
          "idle-safe load: flashed wican to wican_man" in status and dev.boots == 1, (status, calls))

    dev = LiveDev(aa.expect, mode=3, latched=True, reason=lost, boots_latched=True)
    status, calls, ups, cyc, _ = end(dev)
    check("end after live: a latch that survives the cycle stops the load at the core's disarm check",
          "IDLE-SAFE LOAD FAILED" in status and "abort not latched" in status and ups == [], status)

    dev = LiveDev(aa.expect, mode=3, latched=True, reason=lost)
    status, calls, ups, cyc, _ = end(dev, fail=OSError("no supply service"))
    check("end after live: a failed power cycle sends nothing and fails the load, saying why",
          "IDLE-SAFE LOAD FAILED" in status and "power cycle failed: OSError: no supply service" in status
          and ups == [] and len(cyc) == 1 and cyc[0]["ok"] is False, (status, ups))

    dev = LiveDev(aa.expect, mode=3, latched=True, reason=lost)
    dev.power_cycle = lambda: None      # the output cycled, the board never rebooted
    status, calls, ups, cyc, _ = end(dev)
    check("end after live: no new boot on the page after the cycle sends nothing",
          "IDLE-SAFE LOAD FAILED" in status and "showed no new boot in %d reads" % SG.CYCLE_TRIES in status
          and ups == [], status)

    dev = LiveDev(man.expect, mode=0)
    status, calls, ups, cyc, _ = end(dev, last="wican_man")
    check("end after live: a board read on wican_man needs no load and no cycle",
          calls == [] and ups == [] and "(wican_man)" in status and "identify-error" not in status, (status, calls))

    # the cycle only under the runner's hold: the flasher called without one
    dev = LiveDev(aa.expect, mode=3, latched=True, reason=lost)
    sup = FakeSupply(dev)

    def nohold(tt):
        SG.wican_page = dev.page
        saved = SG.supply_client
        SG.supply_client = lambda settings_: sup
        try:
            return bench.flashers["ota"](man, man.params, settings, logdir(), hold=None)
        finally:
            SG.supply_client = saved
    r = with_tools(nohold)
    check("end after live: without the runner's hold, no power cycle and nothing sent",
          r["ok"] is False and sup.calls == [] and "not held by the runner" in r["detail"]
          and "nothing sent" in r["detail"], (r, sup.calls))


def git(repo, *a):
    import subprocess
    return subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid"] + list(a),
                          capture_output=True, text=True, check=True).stdout.strip()


def test_code_info(settings):
    """commit and dirty, read off the trees: what the core's Suite.requires compares."""
    from vtrux_bench.run.engine import _code_ident
    bench0 = SG.bench(settings)
    ci = bench0.code_info({})
    check("code: trees that are not git repos are dirty (no code identity)", ci["dirty"] is True, ci["trees"])
    check("code: the bench suite requires the emulated suite on the same code",
          bench0.requires == "gen-inhibit-emulated", bench0.requires)
    pin = SG.X2I.load(SG.X2_PIN_FILE, settings["x2_pin_dir"])
    xi = ci["images"]["x2_app"]
    check("code: x2_app records the pin, its sha256 and each pinned file's sha256",
          xi.get("pin") == "testpin" and xi.get("pin_sha256") == pin["pin_sha256"]
          and xi.get("sha256") == pin["images"]["x2_app"]["sha256"] and xi.get("expect") == "756d6714", xi)
    check("code: x2_slcan records its own files' sha256",
          ci["images"]["x2_slcan"].get("sha256") == pin["images"]["x2_slcan"]["sha256"], ci["images"]["x2_slcan"])
    check("code: the X2's pinned images do not make the code dirty or identify it (they are tools)",
          "x2_app" not in json.dumps(ci["trees"]), ci["trees"])

    repo = os.path.join(BASE, "repo")
    os.makedirs(repo)
    git(repo, "init", "-q")
    with open(os.path.join(repo, ".gitignore"), "w") as f:
        f.write("*.bin\n")
    with open(os.path.join(repo, "src.c"), "w") as f:
        f.write("int x;\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "c")
    h = git(repo, "rev-parse", "--short=7", "HEAD")

    def build(version_of=lambda n: h):
        for k, (name, d) in enumerate(sorted(OBD_BUILDS.items())):
            fake_bin(os.path.join(repo, "build", d, "wican-fw_obd_t.bin"), version_of(name), 0x10 + k)
        fake_bin(os.path.join(repo, "prod", "wican-fw_obd_p.bin"), version_of("wican_prod"), 0x70)
    build()
    s2 = dict(settings, gi_images=repo, gi_prod_dir=os.path.join(repo, "prod"), gi_fw=repo, gi_commit=h)
    ci = SG.bench(s2).code_info({})
    ce = SG.emulated(s2).code_info({})
    check("code: clean trees at gi_commit, every image naming it: not dirty",
          ci["dirty"] is False and ce["dirty"] is False, (ci["trees"], ce["gi_fw"]))
    check("code: each image records its commit and clean state",
          ci["images"]["wican_man"]["commit_clean"] == "%s clean=True" % h, ci["images"]["wican_man"])
    check("code: the core reads the same code for both suites",
          _code_ident(ci) == _code_ident(ce) == "commit:%s" % h, (_code_ident(ci), _code_ident(ce)))
    check("code: with a prod tree it is in the identity, and the record says so",
          "gi_prod_dir" in ci["trees"] and ci.get("prod_tree") is True, (ci["trees"], ci.get("prod_tree")))
    # No prod tree in the settings (2026-12-16, user, through the gen-inhibit reviewer): gi_images' alone
    s3 = {k: v for k, v in s2.items() if k != "gi_prod_dir"}
    ci3 = SG.bench(s3).code_info({})
    check("code: no prod tree: gi_images alone, clean at gi_commit, not dirty, and the record says so",
          ci3["dirty"] is False and sorted(ci3["trees"]) == ["gi_images"] and ci3.get("prod_tree") is False
          and "wican_prod" not in ci3["images"], (ci3["trees"], ci3.get("prod_tree"), sorted(ci3["images"])))
    check("code: no prod tree: the core reads the same code as the emulated suite's",
          _code_ident(ci3) == _code_ident(ce) == "commit:%s" % h, (_code_ident(ci3), _code_ident(ce)))
    check("code: no prod tree (null or empty) is the same rule",
          all(SG.bench(dict(s2, gi_prod_dir=v)).code_info({})["dirty"] is False
              and "gi_prod_dir" not in SG.bench(dict(s2, gi_prod_dir=v)).code_info({})["trees"] for v in (None, "")))
    check("code: no prod tree: gi_commit that is not HEAD is dirty",
          SG.bench(dict(s3, gi_commit="0000000")).code_info({})["dirty"] is True)
    build(lambda n: "abcdef0" if n == "wican_man" else h)
    check("code: no prod tree: one dev image built from another commit is dirty",
          SG.bench(s3).code_info({})["dirty"] is True)
    build(lambda n: "abcdef0" if n == "wican_prod" else h)
    check("code: a prod image from another commit is dirty with a prod tree (run B's rule kept), "
          "and not read without one",
          SG.bench(s2).code_info({})["dirty"] is True and SG.bench(s3).code_info({})["dirty"] is False)
    other = os.path.join(BASE, "prodother")
    os.makedirs(other)
    git(other, "init", "-q")
    with open(os.path.join(other, "x.c"), "w") as f:
        f.write("int z;\n")
    git(other, "add", ".")
    git(other, "commit", "-q", "-m", "o")
    fake_bin(os.path.join(other, "wican-fw_obd_p.bin"), h, 0x70)
    check("code: a prod tree at another commit is dirty (run B's rule kept)",
          SG.bench(dict(s2, gi_prod_dir=other)).code_info({})["dirty"] is True)
    build()
    # the core's pin in the record (port plan goal 20 item 8; port step 4 item 1, 2026-11-25)
    with open(os.path.join(gi_paths.worktree_of(HERE), "gen-inhibit", "firmware", "shared_pins.json"),
              encoding="utf-8") as f:
        want = json.load(f)["shared/bench"]
    import vtrux_bench
    folder = os.path.dirname(os.path.dirname(os.path.abspath(vtrux_bench.__file__)))
    check("code: both suites record the core's pin (tag, commit, digest) and the folder the core ran from",
          ci.get("core") == ce.get("core") == dict(want, folder=ci["core"]["folder"])
          and os.path.realpath(ci["core"]["folder"]) == os.path.realpath(folder), (ci.get("core"), want, folder))
    check("code: gi_commit that is not HEAD is dirty",
          SG.bench(dict(s2, gi_commit="0000000")).code_info({})["dirty"] is True
          and SG.emulated(dict(s2, gi_commit="0000000")).code_info({})["dirty"] is True)
    build(lambda n: "abcdef0" if n == "wican_rxq" else h)
    ci = SG.bench(s2).code_info({})
    check("code: one image built from another commit is dirty",
          ci["dirty"] is True and ci["images"]["wican_rxq"]["commit_clean"].endswith("clean=False"),
          ci["images"]["wican_rxq"])
    build()
    with open(os.path.join(repo, "src.c"), "a") as f:
        f.write("int y;\n")
    check("code: an uncommitted change is dirty, for both suites",
          SG.bench(s2).code_info({})["dirty"] is True and SG.emulated(s2).code_info({})["dirty"] is True)


def test_lock_source(settings):
    """The settings choose the bench lock (shared/bench/SPEC.md (shared/main), sections
    6 and 7): a settings file naming bench_lock_log puts the run on that log, under this
    suite's role and the runner's PID; one without keeps it on bench_holder's Holder
    line, and the log is never written. Whole runs on the core, of man_app/B1, from
    clean code with a passing emulated run (Suite.requires). Every tool the hooks run is
    stood in for, and the WiCAN's start step fails, which stops the bench before
    anything is identified or flashed (the core's start_hook_stops): no case runs, and
    bash is a path that does not exist in case one did. Then the settings example's
    placement (core 2026.11.12): a bench run refuses to start unless the runner is in
    bench.slice, before the take; in bench.slice it starts; with no placement it starts
    anywhere. The runner's cgroup is made up (engine.RUNNER_CGROUP)."""
    from vtrux_bench import bench_lock as BL
    from vtrux_bench.run.lock import LockError
    from vtrux_bench.run import canmain as CM
    d = os.path.join(BASE, "lock")
    repo = os.path.join(d, "repo")
    os.makedirs(repo)
    # From core 2026.11.11.2 a run that needs the bench refuses unless canmain_check
    # shows canmain down (shared/bench SPEC section 8). Here it runs for real, on a
    # made-up sysfs whose canmain exists with its link down, never the host's.
    cm_root = os.path.join(d, "sys")
    os.makedirs(os.path.join(cm_root, "class", "net", "canmain"))
    with open(os.path.join(cm_root, "class", "net", "canmain", "flags"), "w") as f:
        f.write("0x1002\n")
    CM.SYS_ROOT = cm_root
    cm_setting = {"probe": "link", "reason": "made-up sysfs, canmain down (test)", "iface": "canmain"}
    git(repo, "init", "-q")
    with open(os.path.join(repo, ".gitignore"), "w") as f:
        f.write("*.bin\n")
    with open(os.path.join(repo, "src.c"), "w") as f:
        f.write("int x;\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "c")
    h = git(repo, "rev-parse", "--short=7", "HEAD")
    for k, (name, b) in enumerate(sorted(OBD_BUILDS.items())):
        fake_bin(os.path.join(repo, "build", b, "wican-fw_obd_t.bin"), h, 0x10 + k)
    fake_bin(os.path.join(repo, "prod", "wican-fw_obd_p.bin"), h, 0x70)
    other = "tester (charge-interposer)"
    SG.join_hotspot = lambda settings_: (True, "joined (test)")
    fake_module("bench_identify", identify=lambda image, ctx, logdir_, settings_: None)
    n = [0]
    cg0, plat0 = ENG.RUNNER_CGROUP, ENG.PLATFORM

    def run(log, holder, log_taken_by=None, placement=None, cgroup=None, supply=False):
        """One run: (outcome, the log's lines before, after, the Holder file unchanged,
        record.json or None). log: name the scratch log in the settings, or not; it is
        made in both cases. placement: the settings' placement, or none. cgroup: the
        runner's /proc/self/cgroup text, made up in a file the core reads instead
        (engine.RUNNER_CGROUP), with the core told it is on Linux; None leaves both.
        supply: keep the bench suite's supply plan (SG.SUPPLY), with no supply named in
        the settings. Otherwise the plan is taken off the suite: these runs test the lock
        and the placement, with no supply service here (the core's supply calls are
        tested in shared/bench's tests/test_run_supply.py)."""
        n[0] += 1
        c = os.path.join(d, "c%d" % n[0])
        runs = os.path.join(c, "runs")
        emu = os.path.join(runs, "emu")
        os.makedirs(emu)
        with open(os.path.join(emu, "record.json"), "w", encoding="utf-8") as f:
            json.dump({"suite": "gen-inhibit-emulated", "run_id": "emu", "ended": "2026-10-24T00:00:00",
                       "code": {"commit": h, "dirty": False, "code_hash": None},
                       "selection": {"groups": [], "checks": []}, "subset": False, "results": []}, f)
        bh = os.path.join(c, "bench-holder.md")
        with open(bh, "w", encoding="utf-8", newline="\n") as f:
            f.write("# Bench holder\n\n## WiCAN\nSoftAP `%s`, page at 192.168.80.1\n\n"
                    "## Lock\n\n**Holder:** %s\n" % (SSID, holder))
        held = open(bh, "rb").read()
        lp = os.path.join(c, "bench-log.jsonl")
        BL.init(lp, "tester (gen-inhibit)")
        if log_taken_by:
            BL.take(lp, log_taken_by, os.getpid(), note="held by the other role")
        before = open(lp, encoding="ascii").read().splitlines()
        s = dict(settings, gi_images=repo, gi_prod_dir=os.path.join(repo, "prod"), gi_fw=repo, gi_commit=h,
                 runs_root=runs, bench_holder=bh, bash=os.path.join(c, "no-bash.exe"),
                 canmain_check=dict(cm_setting))
        if log:
            s["bench_lock_log"] = lp
        if placement is not None:
            s["placement"] = placement
        if cgroup is not None:
            cg = os.path.join(c, "cgroup")
            with open(cg, "w", encoding="ascii", newline="\n") as f:
                f.write(cgroup)
            ENG.RUNNER_CGROUP, ENG.PLATFORM = cg, "linux"
        sp = os.path.join(c, "settings.json")
        with open(sp, "w", encoding="utf-8") as f:
            json.dump(s, f)

        def go(t):
            t.do["wican_reboot.py"] = reboot_tool("FAIL", 1, extra={"detail": "FAIL stand-in start, test"})
            SG.wican_page = lambda: {"elf_sha256": "ab" * 32}
            s2 = CLI.load_settings(sp)
            b2 = SG.bench(s2)
            if not supply:
                b2.supply = None
            eng = Engine(b2, s2, checks=["man_app/B1"])
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                try:
                    eng.run()
                    res = "ran"
                except LockError as e:
                    res = "refused: %s" % e
                except SuiteError as e:
                    res = "refused (suite): %s" % e
                except Exception as e:
                    res = "error: %r" % (e,)
            rec = None
            if getattr(eng, "run_dir", None) and os.path.exists(os.path.join(eng.run_dir, "record.json")):
                with open(os.path.join(eng.run_dir, "record.json"), encoding="utf-8") as f:
                    rec = json.load(f)
            return res, rec, getattr(eng, "run_id", None)
        try:
            res, rec, rid = with_tools(go)
        finally:
            ENG.RUNNER_CGROUP, ENG.PLATFORM = cg0, plat0
        after = open(lp, encoding="ascii").read().splitlines()
        return res, before, after, open(bh, "rb").read() == held, rec, rid

    def ev(lines):
        return [json.loads(l) for l in lines]

    def results(rec):
        return [(r["id"], r["verdict"]) for r in (rec or {}).get("results", [])]

    # the log named, free, the Holder line free: the run goes on the log
    res, before, after, same, rec, rid = run(True, "-- (free)")
    new = ev(after[len(before):])
    check("lock: bench_lock_log named, log free, Holder line free: the run starts (%s)" % res[:80],
          res == "ran" and rec is not None, res)
    check("lock: it takes the log under this suite's role, the runner's PID and its run id, and releases",
          [(e["event"], e["who"]) for e in new] == [("take", SG.ROLE), ("release", SG.ROLE)]
          and new[0].get("pid") == os.getpid() and new[0].get("run") == rid and SG.ROLE == "tester (gen-inhibit)",
          new)
    check("lock: the record says the lock was the log, taken", rec and rec.get("lock", {}).get("source") == "log"
          and rec["lock"].get("took") is True, rec and rec.get("lock"))
    check("lock: nothing ran on the bench (the start step stood in and failed)",
          rec and results(rec) and all(v == "NOT-RUN" for _, v in results(rec)), results(rec))
    check("lock: the run on the log leaves the Holder line alone", same)
    check("lock: the record keeps the core's canmain check line",
          rec and "canmain exists and its link is down" in str(rec.get("canmain_check")), rec and rec.get("canmain_check"))

    # the log named, held by the other role, the Holder line ours: refused by the log
    res, before, after, same, rec, _ = run(True, "%s, 2026-10-24 00:00 (test)" % SG.ROLE, log_taken_by=other)
    check("lock: bench_lock_log named and held by the other role: refused by the log, though the Holder line is ours",
          res.startswith("refused: ") and "bench log refused the take" in res, res)
    check("lock: that refusal writes nothing to the log, and makes no run", after == before and rec is None,
          (after[len(before):], rec is None))

    # no bench_lock_log, the Holder line free: refused by the Holder line
    res, before, after, same, rec, _ = run(False, "-- (free)")
    check("lock: no bench_lock_log, the Holder line free: refused by the Holder line",
          res.startswith("refused: ") and "Holder: -- (free)" in res and "bench log" not in res, res)
    check("lock: that refusal writes nothing to the log", after == before, after[len(before):])

    # the bench suite's supply plan kept, no supply named in the settings: refused before
    # the take (DEVICES-SPEC K8, core 2026.11.30)
    res, before, after, same, rec, _ = run(True, "-- (free)", supply=True)
    check("supply: the bench suite with its plan and settings naming no supply is refused before the take",
          res.startswith("refused (suite): ") and "settings name no bench supply" in res
          and after == before and rec is None, (res, after[len(before):], rec is None))

    # no bench_lock_log, the Holder line ours, the log held by the other role: runs on the Holder line
    res, before, after, same, rec, _ = run(False, "%s, 2026-10-24 00:00 (test)" % SG.ROLE, log_taken_by=other)
    check("lock: no bench_lock_log, the Holder line ours: the run starts, whoever holds the log",
          res == "ran" and rec is not None, res)
    check("lock: the record says the lock was the Holder line, nothing taken",
          rec and rec.get("lock", {}).get("source") == "holder" and rec["lock"].get("took") is False,
          rec and rec.get("lock"))
    check("lock: the run on the Holder line writes nothing to the log, and leaves the Holder file alone",
          after == before and same, (after[len(before):], same))

    # Placement (core 2026.11.12; gen-inhibit reviewer, 2026-11-12): with the settings
    # example's placement, a bench run (man_app has images, so the runner flashes) refuses
    # to start unless the runner is in bench.slice. The cgroup texts are made up; the
    # probes the core would start per group are a command that fails, so no systemd-run
    # runs here, and nothing reaches a group anyway (the start step fails).
    with open(os.path.join(HERE, "suite_gen_inhibit.settings.example.json"), encoding="utf-8") as f:
        pl = dict(json.load(f).get("placement") or {})
    nope = [sys.executable, "-c", "raise SystemExit(1)"]
    pl.update(systemd_run=nope, systemctl=nope)
    app = "0::/user.slice/user-1000.slice/user@1000.service/app.slice/test.scope\n"
    bench_cg = "0::/user.slice/user-1000.slice/user@1000.service/bench.slice/run-test.scope\n"
    free = "-- (free)"

    def runner_ev(rec):
        evs = [e for e in (rec or {}).get("events", []) if e.get("kind") == "placement" and e.get("runner")]
        return evs[0] if evs else None

    res, before, after, same, rec, _ = run(True, free, placement=pl, cgroup=app)
    check("placement: with the example's placement, a bench run whose runner is in app.slice is refused (%s)"
          % res[:80], res.startswith("refused (suite): refusing to start") and "app.slice" in res
          and "bench.slice" in res, res)
    # the command is the settings' systemd_run (here the stand-in) with the scope's arguments
    check("placement: the refusal prints the command that starts it in bench.slice (a user scope)",
          "--user --scope" in res and "--slice=bench.slice" in res and "raise SystemExit(1)" in res, res)
    check("placement: that refusal takes nothing, writes nothing to the log and makes no run",
          after == before and rec is None and same, (after[len(before):], rec is None))
    # can-fail: the refusal is the core's rule runner_slice; with it off, the same run
    # starts, so the checks above are what catch a core or settings that stop refusing
    rule0 = ENG.RULES["runner_slice"]
    ENG.RULES["runner_slice"] = False
    try:
        res, before, after, same, rec, _ = run(True, free, placement=pl, cgroup=app)
    finally:
        ENG.RULES["runner_slice"] = rule0
    check("placement can-fail: with the core's runner_slice rule off, the same run in app.slice is not refused",
          res == "ran", res)
    res, before, after, same, rec, _ = run(True, free, placement=pl, cgroup=bench_cg)
    ev_ = runner_ev(rec)
    check("placement: the same run with the runner in bench.slice starts (%s)" % res[:80],
          res == "ran" and rec is not None, res)
    check("placement: its record names the runner's slice, bench.slice, and its board work",
          ev_ is not None and ev_.get("slice") == "bench.slice" and ev_.get("wallclock_slice") == "bench.slice"
          and "man_app" in str(ev_.get("board_work")), ev_)
    res, before, after, same, rec, _ = run(True, free, placement=None, cgroup=app)
    ev_ = runner_ev(rec)
    check("placement: with no placement setting the run in app.slice starts, its slice recorded (%s)" % res[:80],
          res == "ran" and ev_ is not None and ev_.get("slice") == "app.slice"
          and ev_.get("reason") == "no placement setting", (res, ev_))


# The host half's shell (host_target.sh's HOST_BASH; $1 is -c, $2 the command): logs the
# command and its folder, and keeps the host script ("bash -s") and the sha256 of every
# file in the copy's b15host/. The copy's tar runs for real, unless the mode file says
# "tarfail"; the host script is answered as a check that exits with the mode file's number.
# The paths are written in (@LOG@, @MODE@), since the shell gets only HOME, USER, LOGNAME,
# PATH, LANG and PYTHONUSERBASE.
FAKE_SHELL = r"""#!/usr/bin/env bash
log=@LOG@
mode=$(cat @MODE@)
printf 'LOCAL %s CMD %s\n' "$PWD" "$2" >> "$log"
case "$2" in
  *"tar xf"*) [ "$mode" != tarfail ] || { cat > /dev/null; exit 3; }; bash -c "$2" ;;
  "bash -s") cat > "$log.script"; (cd b15host && sha256sum *.py *.json && ls -d diag_schemas) > "$log.b15" 2>&1
             echo "pages seen: fake"; echo "all emitted diag frames decode against the DBC"; echo "exit $mode" ;;
  *) echo "unexpected command"; exit 9 ;;
esac
"""


def test_host_group(settings, emu):
    """H and B15host run this clone's harness (host-run commit, 2026-10-22): H the repo's
    baseline_host_run.sh with RROOT from gi_host_root, and since 2026-12-17 B15host the
    same script with --b15host, each with GI_OUT, FW, REMOTE and RROOT from the settings.
    B15host is run as the core fills it, with HOME a fresh empty folder and a fake shell
    as host_target.sh's HOST_BASH (the local mode; the remote mode is retired):
      - a pass: two commands, the copy's tar and the host script, both from the run's
        copy, which is <worktree>/scratch/gen-inhibit-host/b15host_<commit>_<pid>; the
        copy's b15host/ holds this clone's check, decoder and pins, byte for byte, and
        the export, which stays in the run folder; the host script builds the commit's
        host_runner and scenarios in the copy and runs the check from gi_host_root over
        them; the file's first line says local mode, and the judge passes and keeps it;
      - a check that fails (exit 1 in the file): the judge fails;
      - a copy that fails (its tar exits 3): the check exits non-zero and the host
        script never runs;
      - gi_host_ssh another host, or not a host name: refused (exit 2), nothing run.
    After each, the commit's copy and stage are gone, and HOME is still empty (no
    home-folder writes; user, 2026-12-17). Since 2026-12-18 each run's REVERSE_IT_DIR is an
    empty folder of its own, still empty after it, and the record folder GI_BASELINE_DIR is
    unchanged after all of them: a mutant with no GI_OUT wrote B15host's file and export
    into the real record (baseline_host_run.sh now refuses --b15host without GI_OUT)."""
    import site
    import subprocess
    host = {c.id: c for g in emu.groups if g.name == "host" for c in g.checks}
    h, b = host.get("H"), host.get("B15host")
    check("the host group has H and B15host", h is not None and b is not None, sorted(host))
    if h is None or b is None:
        return
    check("H runs the repo's baseline_host_run.sh (the suite's HARNESS)",
          h.argv[:2] == ["{bash}", SG.HARNESS + "/baseline_host_run.sh"], h.argv)
    check("H passes gi_host_root as RROOT", h.env.get("RROOT") == "{gi_host_root}", h.env)
    raw = json.dumps([c.argv for c in host.values()])
    check("no host check names the SeaDrive harness", "notes/artifacts/gen-inhibit" not in raw, raw[:300])
    C = settings["gi_commit"]
    check("B15host runs the repo's baseline_host_run.sh --b15host <commit> from the reverse-it root",
          b.argv == ["{bash}", SG.HARNESS + "/baseline_host_run.sh", "--b15host", C] and b.cwd == "{reverse_it}",
          (b.argv, b.cwd))
    check("B15host gets GI_OUT, FW, REMOTE and RROOT from the settings, as H does",
          b.env == {"GI_OUT": "{outdir}", "FW": "{gi_fw}", "REMOTE": "{gi_host_ssh}", "RROOT": "{gi_host_root}"},
          b.env)

    d = os.path.join(BASE, "hostgroup")
    os.makedirs(d)
    top = subprocess.run(["git", "-C", settings["gi_fw"], "rev-parse", "--show-toplevel"], capture_output=True,
                         text=True, check=True).stdout.strip()
    hosts_dir = os.path.join(top, "scratch", "gen-inhibit-host")
    stage_dir = os.path.join(top, "scratch", "baseline-host-stage")
    me = subprocess.run(["hostname"], capture_output=True, text=True).stdout.strip()

    def ours():
        """This commit's B15host copies and stages in the worktree's scratch/ now."""
        return sorted(os.path.join(p, n) for p in (hosts_dir, stage_dir) if os.path.isdir(p)
                      for n in os.listdir(p) if n.startswith(("b15host_%s_" % C, "%s_" % C)))

    def run_b15(tag, host, mode="0"):
        """B15host as the core fills it, gi_host_ssh host, HOME a fresh empty folder, the fake
        shell (mode: "tarfail", or the check's exit): (rc, [(folder, command)], output, home,
        run folder, log)."""
        t = os.path.join(d, tag)
        home, out = os.path.join(t, "home"), os.path.join(t, "out")
        for p in (home, out):
            os.makedirs(p)
        log, modef, shell = (os.path.join(t, x) for x in ("shell.log", "mode", "fakeshell"))
        with open(modef, "w") as f:
            f.write(mode)
        with open(shell, "w", newline="\n") as f:
            f.write(FAKE_SHELL.replace("@LOG@", shlex.quote(log)).replace("@MODE@", shlex.quote(modef)))
        os.chmod(shell, 0o755)
        ctx = {k: v for k, v in settings.items() if isinstance(v, str)}
        ctx.update(outdir=out, run_dir="R", run_id="I", suite="S", check_id="B15host", group="host", jobs="1",
                   gi_host_ssh=host)
        argv = [fmt(a, ctx) for a in b.argv]
        e = {k: v for k, v in os.environ.items() if k not in ("REMOTE", "HOST_BASH", "GI_HOST_COPY")}
        e.update({k: fmt(v, ctx) for k, v in b.env.items()})
        # the run folder's gi_diag export runs here too: keep this user's packages (cantools)
        e.update(HOME=home, HOST_BASH=shell, PYTHONUSERBASE=site.getuserbase())
        # REVERSE_IT_DIR an empty folder of this run (2026-12-18): a B15host that fell back
        # from GI_OUT to H's record folder wrote into the real record (mutant "B15host: GI_OUT
        # not given", 2026-12-18 02:04); now such a write lands here, and after() sees it.
        rit = os.path.join(t, "rit")
        os.makedirs(rit)
        e["REVERSE_IT_DIR"] = rit
        r = subprocess.run(argv, capture_output=True, text=True, env=e, stdin=subprocess.DEVNULL, timeout=300,
                           cwd=fmt(b.cwd, ctx) if os.path.isdir(fmt(b.cwd, ctx)) else None)
        lines = open(log, encoding="utf-8").read().splitlines() if os.path.exists(log) else []
        calls = [tuple(l[len("LOCAL "):].split(" CMD ", 1)) for l in lines if l.startswith("LOCAL ")]
        return r.returncode, calls, r.stdout + r.stderr, home, out, log

    def after(label, home):
        # this commit's only: other runs (a parallel test) may use the folders at the same time
        check("%s: afterwards this commit's copy and stage are gone" % label, ours() == [], ours())
        check("%s: HOME, a fresh empty folder, is still empty" % label,
              os.path.isdir(home) and os.listdir(home) == [], os.listdir(home) if os.path.isdir(home) else None)
        rit = os.path.join(os.path.dirname(home), "rit")
        check("%s: REVERSE_IT_DIR, an empty folder, is still empty (no write to a record folder)" % label,
              os.path.isdir(rit) and os.listdir(rit) == [], os.listdir(rit) if os.path.isdir(rit) else None)

    def record_tree():
        """GI_BASELINE_DIR's tree: (path, size, mtime) of each entry, or None if not set."""
        rec = os.environ.get("GI_BASELINE_DIR")
        if not rec or not os.path.isdir(rec):
            return None
        return sorted((os.path.relpath(os.path.join(p, n), rec), os.lstat(os.path.join(p, n)).st_size,
                       os.lstat(os.path.join(p, n)).st_mtime_ns) for p, ds, fs in os.walk(rec) for n in ds + fs)

    record_before = record_tree()
    before = ours()
    check("no B15host copy of this commit is in scratch/ before the runs", before == [], before)
    rc, calls, txt, home, out, log = run_b15("pass", me)
    res = os.path.join(out, "B15_diag_decode_check_host_%s.txt" % C)
    folders = sorted(set(f for f, _ in calls))
    copy = folders[0] if len(folders) == 1 else None
    check("B15host pass: exit 0, two commands, the copy's tar and the host script",
          rc == 0 and len(calls) == 2 and calls[0][1].startswith("tar xf - -C ") and calls[1][1] == "bash -s",
          (rc, calls, txt[-300:]))
    check("B15host pass: both run from the run's copy, <worktree>/scratch/gen-inhibit-host/b15host_<commit>_<pid>",
          copy is not None and os.path.dirname(copy) == hosts_dir
          and re.fullmatch(r"b15host_%s_\d+" % C, os.path.basename(copy)) is not None
          and calls[0][1] == "tar xf - -C " + shlex.quote(copy), (folders, calls[:1]))
    b15 = open(log + ".b15").read().splitlines() if os.path.exists(log + ".b15") else []
    shas = {l.split()[1]: l.split()[0] for l in b15 if len(l.split()) == 2}
    want = {f: hashlib.sha256(open(os.path.join(HERE, "bench", f), "rb").read()).hexdigest()
            for f in ("diag_decode_check.py", "gi_diag.py", "pins.json")}
    check("B15host pass: the copy's b15host/ holds this clone's check, decoder and pins, byte for byte, and the export",
          shas == want and b15[-1:] == ["diag_schemas"], b15)
    check("B15host pass: the export stays in the run folder (B15host_export/diag_schemas/manifest.json)",
          os.path.isfile(os.path.join(out, "B15host_export", "diag_schemas", "manifest.json")))
    script = open(log + ".script", encoding="utf-8").read() if os.path.exists(log + ".script") else ""
    cq = shlex.quote(copy or "?")
    check("B15host pass: the host script builds the commit's host_runner and scenarios in the copy",
          "cd %s/test/gen_inhibit_host" % cq in script and "make -s host_runner" in script
          and "make_scenarios.py" in script, script[:400])
    check("B15host pass: it runs the copy's check from gi_host_root, REVERSE_IT_DIR there, over the copy's host folder",
          'cd "$HOME"/rt && REVERSE_IT_DIR="$PWD" python3.13 -B %s/b15host/diag_decode_check.py %s/test/gen_inhibit_host'
          ' 2>&1; echo "exit $?"' % (cq, cq) in script, script[-400:])
    want_l = "# local mode: REMOTE=%s names this host, %s; the commands run here without ssh" % (me, me)
    first = open(res, encoding="utf-8").read().splitlines()[:1] if os.path.exists(res) else []
    check("B15host pass: its output file's first line says local mode and names this host", first == [want_l], first)
    jl = SG.SJ.judge_one("B15host", out)
    check("B15host pass: its judge passes and keeps host_mode local, the line at the end of its detail",
          [r["verdict"] for r in jl] == ["PASS"] and jl[0]["figures"].get("host_mode", {}).get("value") == "local"
          and jl[0]["detail"].endswith("; " + want_l[2:]), jl)
    after("B15host pass", home)

    rc, calls, txt, home, out, log = run_b15("checkfail", me, "1")
    jf = SG.SJ.judge_one("B15host", out)
    check("B15host, the check failing: exit 0, the file written, and its judge fails",
          rc == 0 and [r["verdict"] for r in jf] == ["FAIL"], (rc, jf, txt[-300:]))
    after("B15host, the check failing", home)

    rc, calls, txt, home, out, log = run_b15("tarfail", me, "tarfail")
    check("B15host, the copy failing: exit non-zero, and the host script never runs",
          rc != 0 and len(calls) == 1 and calls[0][1].startswith("tar xf - -C "), (rc, calls, txt[-300:]))
    after("B15host, the copy failing", home)

    for label, hostname in (("another host", "hosttest"), ("not a host name", "a;b")):
        rc, calls, txt, home, out, log = run_b15("refused_%s" % hostname.replace(";", "_"), hostname)
        check("B15host, gi_host_ssh %s: refused (exit 2) before anything runs" % label,
              rc == 2 and calls == [], (rc, calls, txt[-200:]))
        after("B15host, gi_host_ssh %s" % label, home)

    record_after = record_tree()
    check("the record folder GI_BASELINE_DIR is unchanged by the B15host runs (2026-12-18)",
          record_before is not None and record_after == record_before,
          None if record_before is None else sorted(set(record_after or []) ^ set(record_before))[:5])


def test_example(bench, emu, settings):
    """The settings example names every key the suites need and every placeholder, and
    its placement (core 2026.11.12; gen-inhibit reviewer, 2026-11-12) starts every bench
    check in bench.slice and every emulated check in build.slice, as the core reads it on
    Linux (Engine.placement_for). Its wallclock_patterns (gen-inhibit reviewer, 2026-11-23)
    make the core's scan name the charge-interposer's simulators, its acceptance runs, the
    CAN replay tooling and the Android emulator, and not desk, build or emulated-time work."""
    import re
    with open(os.path.join(HERE, "suite_gen_inhibit.settings.example.json"), encoding="utf-8") as f:
        ex = json.load(f)
    src = open(os.path.join(HERE, "suite_gen_inhibit.py"), encoding="utf-8").read()
    needed = set(re.findall(r'need\(settings, "(\w+)"\)', src))
    run_keys = {"run_dir", "run_id", "suite", "outdir", "check_id", "group", "jobs", "work"}
    for s in (bench, emu):
        for g in s.groups:
            for c in g.checks:
                for a in list(c.argv) + list(c.env.values()) + [c.cwd or ""]:
                    needed |= set(re.findall(r"\{(\w+)\}", a)) - run_keys
    needed |= {"hosts", "esptool", "runs_root", "bench_holder", "bench_lock_log"}
    check("the settings example has every key the suites need: %s" % ",".join(sorted(needed)),
          needed <= set(ex), sorted(needed - set(ex)))
    check("the settings example names x2_pin_dir and not the retired x2_images",
          "x2_pin_dir" in ex and "x2_images" not in ex, sorted(ex))
    check("the settings example has no WiCAN SSID", not re.search(r"WiCAN_[0-9a-fA-F]{4}", json.dumps(ex)))
    # the bench supply (core 2026.11.30): the example names the service, and the core
    # resolves the bench suite's plan against it before a take
    sup = raises(lambda: SR.resolve(bench, ex))
    got = None if sup is not None else SR.resolve(bench, ex)
    check("the settings example names the supply service, and the core resolves the bench "
          "suite's plan against it", ex.get("supply") == {"socket": "/run/vtrux-supply/supply.sock"}
          and got is not None and got[0] == ex["supply"] and got[1] is bench.supply,
          (ex.get("supply"), sup, got))
    o = ex.get("ota") or {}
    check("the settings example's ota block: the phone over adb, its serial and saved network as placeholders, "
          "ssid_env and never the SSID", o.get("wifi") == "adb" and str(o.get("adb_serial", "")).startswith("<")
          and str(o.get("profile", "")).startswith("<") and o.get("ssid_env") and "ssid" not in o
          and o.get("host") == SG.HOST, o)
    # The core is the checkout shared_pins.json pins (port step 4 item 1, 2026-11-25): the
    # example's host PYTHONPATH names no shared/bench, only the interposer checkout
    henv0 = ((ex.get("hosts") or {}).get("local") or {}).get("env") or {}
    hpp = str(henv0.get("PYTHONPATH", ""))
    check("the settings example's host PYTHONPATH names no core (no shared/bench, no <core ...>), only "
          "the interposer checkout", hpp == "<interposer checkout>/charge-interposer"
          and "shared/bench" not in json.dumps(henv0) and "<core" not in json.dumps(henv0), henv0)
    # C2scan (item 1, 2026-11-16): c_checks_run.py under the host's python, which exports
    # ESP-IDF from IDF_PATH and IDF_TOOLS_PATH, so the example's host env names both
    c2 = [c for g in emu.groups for c in g.checks if c.id == "C2scan"]
    c2 = c2[0] if c2 else None
    henv = ((ex.get("hosts") or {}).get("local") or {}).get("env") or {}
    check("C2scan runs bench/c_checks_run.py under the host's python (no powershell), --clone "
          "{gi_checks_clone} --components {gi_components} --outdir {outdir}, build class",
          c2 is not None and c2.python and not c2.skip and c2.cls == "build"
          and c2.argv[0] == SG.HARNESS + "/c_checks_run.py"
          and c2.argv[1:] == ["--clone", "{gi_checks_clone}", "--commit", settings["gi_commit"],
                              "--components", "{gi_components}", "--outdir", "{outdir}"]
          and not any("powershell" in a or a.endswith(".ps1") for a in c2.argv),
          c2 and (c2.argv, c2.python, c2.cls))
    check("the settings example's host env names IDF_PATH and IDF_TOOLS_PATH (C2scan exports ESP-IDF from them)",
          str(henv.get("IDF_PATH", "")).startswith("<") and str(henv.get("IDF_TOOLS_PATH", "")).startswith("<"),
          sorted(henv))
    pl = ex.get("placement") or {}
    check("the settings example's placement: bench.slice for lock and wallclock, build.slice for build and light",
          pl.get("slices") == {"lock": "bench.slice", "wallclock": "bench.slice",
                               "build": "build.slice", "light": "build.slice"}, pl)
    plat0 = ENG.PLATFORM
    ENG.PLATFORM = "linux"
    try:
        s = dict(settings, placement=pl)
        got = {}
        for suite, want in ((bench, "bench.slice"), (emu, "build.slice")):
            eng = Engine(suite, s)
            got[suite.name] = sorted({"%s/%s" % (g.name, c.id): eng.placement_for(g, c)
                                      for g in suite.groups for c in g.checks if not c.skip}.items())
            wrong = [(k, v) for k, v in got[suite.name] if v != want]
            check("with the example's placement, every %s check starts in %s (%d checks)"
                  % (suite.name, want, len(got[suite.name])), got[suite.name] and not wrong, wrong)
    finally:
        ENG.PLATFORM = plat0
    # wallclock_patterns (gen-inhibit reviewer, 2026-11-23): bench run 4b15 shared bench.slice
    # with the charge-interposer's simulator scenarios and the Android emulator, and its
    # wallclock-others events said "no other wall-clock test on local", the example's list
    # being empty. Since port step 4 item 1 (2026-11-25) the example gives no list, and the
    # core scans for its own procs.DEFAULT_WALLCLOCK_PATTERNS (core 2026.11.23). The core's
    # own scan (Engine.others_on, which writes that event) over a made-up process table,
    # none of it this process's tree; no lock is read.
    check("the settings example gives no wallclock_patterns (the core's default list is used)",
          "wallclock_patterns" not in ex, ex.get("wallclock_patterns"))
    pats = None
    wall = {
        "an interposer simulator scenario": "/usr/bin/python3.13 -B run_scenario.py evap-override-16a --time-scale 1",
        "its vehicle simulator": "/usr/bin/python3.13 /w/interposer-tester/charge-interposer/vehicle_sim.py --port 1",
        "its charger simulator": "/usr/bin/python3.13 /w/interposer-tester/charge-interposer/charger_sim.py --port 2",
        "its interposer simulator": "/usr/bin/python3.13 /w/interposer-tester/charge-interposer/interposer_sim.py",
        "an interposer acceptance run's bench suite":
            "python3.13 -B -m vtrux_bench.accept.nested --suite /w/interposer-tester/charge-interposer/bench_suite.py",
        "a CAN replay tooling replayer": "python3.13 /w/can-tools/can_replayer.py --role canchg",
        "the Android emulator": "/opt/Android/Sdk/emulator/qemu/linux-x86_64/qemu-system-x86_64-headless -avd Test_API_31",
    }
    quiet = {
        "a desk analysis": "python3.13 -B gen-inhibit/tools/bench/b6_class_count.py run/",
        "a build": "ninja -C build-tester-man",
        "an emulated-time suite's runner": "python3.13 -B -m vtrux_bench.run run --suite gen-inhibit-emulated",
        "Espressif's QEMU (emulated time)": "/x/.espressif/tools/qemu-riscv32/9.0.0/qemu/bin/qemu-system-riscv32 -M esp32c3",
        "the adb server": "adb -L tcp:5037 fork-server server --reply-fd 4",
        "the emulator's network daemon": "/opt/Android/Sdk/emulator/netsimd --no-cli-ui",
    }
    table = [(900001 + k, 1, a) for k, a in enumerate(list(wall.values()) + list(quiet.values()))]
    pt0 = ENG.procs.process_table

    def others(patterns):
        s = {k: v for k, v in settings.items() if k not in ("bench_holder", "bench_lock_log",
                                                            "wallclock_patterns")}
        if patterns is not None:
            s["wallclock_patterns"] = patterns
        ENG.procs.process_table = lambda ssh_host=None, **kw: table
        try:
            return Engine(bench, s).others_on("local")
        finally:
            ENG.procs.process_table = pt0
    got = others(pats)
    named = got.get("processes") or []
    for what, line in sorted(wall.items()):
        check("wallclock_patterns: with the example's list the core names %s as another wall-clock test" % what,
              line in named, named)
    for what, line in sorted(quiet.items()):
        check("wallclock_patterns: the example's list does not name %s" % what, line not in named, named)
    check("wallclock_patterns: the event says a wall-clock test may be running, naming a process",
          got.get("wallclock") is True and str(got.get("why", "")).startswith("process: "), got.get("why"))
    check("wallclock_patterns: the event says the patterns are the core's default",
          got.get("patterns") == "default", got.get("patterns"))
    # can-fail: the list as it was (empty) names none of them, as 4b15's events said
    got = others([])
    check("wallclock_patterns can-fail: with an empty list the same table names nothing, 'no other wall-clock test'",
          not got.get("processes") and got.get("why") == "no other wall-clock test on local", got)


def test_ota(settings, bench):
    """The WiCAN's hotspot through the core's Wi-Fi (core 2026.11.16.5; the gen-inhibit
    reviewer's job (1), 2026-11-16): identify's join goes through gi_wifi with the backend
    settings.ota chooses; the tools get the block as GI_OTA_SETTINGS, and the variable its
    ssid_env names holds bench-holder.md's SSID; the bench suite refuses settings without a
    usable block, another host, another SSID in that variable, and an interposer checkout not
    clean at interposer_code_commit, which the record names."""
    seen = []
    saved = SG.GW.join
    SG.GW.join = lambda cfg, **kw: seen.append(cfg) or (True, "joined (test)")
    try:
        r_none = JOIN_HOTSPOT(dict(settings, ota=None))
        r_bad = JOIN_HOTSPOT(dict(settings, ota=dict(OTA_BLOCK, ssid="x")))
        n_bad = len(seen)
        r = JOIN_HOTSPOT(settings)
    finally:
        SG.GW.join = saved
    check("join: no settings.ota joins nothing, saying why", r_none[0] is False and "no join" in r_none[1], r_none)
    check("join: a block the core refuses joins nothing", r_bad[0] is False and n_bad == 0, (r_bad, n_bad))
    check("join: through gi_wifi with the core's reading of settings.ota",
          r == (True, "joined (test)") and len(seen) == 1 and seen[0].get("iface") == OTA_BLOCK["iface"]
          and seen[0].get("profile") == OTA_BLOCK["profile"] and seen[0].get("ssid") == SSID, (r, seen))

    var = OTA_BLOCK["ssid_env"]
    os.environ.pop(var, None)
    env = SG.ota_tools_env(settings, SSID)
    check("tools: GI_OTA_SETTINGS is the settings.ota block", json.loads(env.get(SG.GW.ENV, "null")) == OTA_BLOCK, env)
    check("tools: the variable ssid_env names holds bench-holder.md's SSID", os.environ.get(var) == SSID)
    check("tools: no block gives no GI_OTA_SETTINGS", SG.ota_tools_env(dict(settings, ota=None), SSID) == {})
    os.environ[var] = "WiCAN_" + "0e" * 6
    check("tools: that variable already holding another SSID is refused",
          raises(lambda: SG.ota_tools_env(settings, SSID), ValueError))
    os.environ[var] = SSID
    check("tools: another host than the suite's is refused",
          raises(lambda: SG.ota_tools_env(dict(settings, ota=dict(OTA_BLOCK, host="192.168.80.2")), SSID), ValueError))
    c = next(c for g in bench.groups for c in g.checks if g.name == "man_app" and c.id == "B16")
    try:
        got = fmt(c.env.get(SG.GW.ENV, ""), dict(settings, outdir="o", run_dir="r"))
    except Exception as e:      # noqa: BLE001 -- a value the core cannot format fails the check
        got = "FORMAT FAILED %r" % e
    try:
        back = json.loads(got or "null")
    except ValueError:
        back = None
    check("tools: a check's GI_OTA_SETTINGS reads back as the block after the core's formatting",
          back == OTA_BLOCK, got)

    # Every check's tools get the esptool argv and both boards' USB IDs, as the hooks' tools do
    # (run cb08, 2026-11-19: the jammer's B5-B8 refused "GI_X2_DEVICE is not set" and NONODE's
    # `x2_hold.py pins` refused "GI_ESPTOOL_ARGV is not set"; gen-inhibit reviewer, 2026-11-19).
    want = dict(SG.esptool_env(settings), **SG.serial_env(settings))
    check("tools: the fixture names the esptool argv, both boards' IDs and the WiCAN board",
          sorted(want) == ["GI_ESPTOOL_ARGV", "GI_WICAN_BOARD", "GI_WICAN_DEVICE", "GI_X2_DEVICE"], sorted(want))
    wic = settings["wican"]
    check("tools: a WiCAN Pro in the settings is a WiCAN Pro to the tools (2026-12-29)",
          SG.serial_env(dict(settings, wican=dict(wic, board="wican_pro"))).get("GI_WICAN_BOARD") == "wican_pro")
    check("tools: settings that name no board give the tools none, so they refuse",
          "GI_WICAN_BOARD" not in SG.serial_env(dict(settings, wican={"usb_device": wic["usb_device"]})))
    check("tools: settings that name an unknown board are refused",
          raises(lambda: SG.serial_env(dict(settings, wican=dict(wic, board="wican_obd"))), SG.GB.Refused))
    short = []
    for g in bench.groups:
        for c in g.checks:
            if c.skip:
                continue
            for k, v in want.items():
                try:
                    have = fmt(c.env.get(k, ""), dict(settings, outdir="o", run_dir="r"))
                except Exception as e:      # noqa: BLE001 -- a value the core cannot format is short
                    have = "FORMAT FAILED %r" % e
                if have != v:
                    short.append((g.name, c.id, k, have))
    check("tools: every check gets GI_ESPTOOL_ARGV, GI_X2_DEVICE, GI_WICAN_DEVICE and GI_WICAN_BOARD, "
          "reading back as the settings' after the core's formatting", not short, short[:4])

    # No check captures since topic (E) (spec 3 and 9.3, user 2026-11-19): B11raw's arms and desk step
    # and B21 run with no capture interface, and B21 hands its judge the client's files, not a wire join
    # (the gen-inhibit reviewer, answer to b07f7984: the capture-skip path removed).
    saved_if = os.environ.pop("GI_CAPTURE_IFACE", None)
    try:
        b = SG.bench(settings)
        got = {c.id: c for g in b.groups for c in g.checks}
        skipped = sorted(k for k, c in got.items() if c.skip and k != "B27")
        check("capture: no check skipped but B27 with GI_CAPTURE_IFACE unset (B11rawarms, B11raw and B21 run)",
              skipped == [] and {"B11rawarms", "B11raw", "B21"} <= set(got), skipped)
        outs = list(got["B21"].outputs) if "B21" in got else []
        check("capture: B21's outputs are the client judge's files, and no wire join",
              any(o.startswith("B21_client_multipart_") for o in outs) and any(o.startswith("B21_client_image_")
                                                                                for o in outs)
              and not any(o.startswith("B21_wire_") for o in outs), outs)
    finally:
        if saved_if is not None:
            os.environ["GI_CAPTURE_IFACE"] = saved_if

    for name, bad in [("no settings.ota", dict(settings, ota=None)),
                      ("a block without its interface", dict(settings, ota=dict(OTA_BLOCK, iface=""))),
                      ("the SSID itself in the block", dict(settings, ota=dict(OTA_BLOCK, ssid="x"))),
                      ("the phone without its serial", dict(settings, ota=dict(OTA_BLOCK, wifi="adb", profile="7"))),
                      ("no interposer_code_commit", dict(settings, interposer_code_commit=None)),
                      ("an interposer checkout at another commit", dict(settings, interposer_code_commit="0123abcd"))]:
        check("bench suite: %s is refused" % name, raises(lambda: SG.bench(bad), ValueError))
    ic = settings["interposer_code"]
    with open(os.path.join(ic, "README.md"), "a") as f:
        f.write("dirty\n")
    try:
        check("bench suite: a dirty interposer checkout is refused", raises(lambda: SG.bench(settings), ValueError))
    finally:
        git(ic, "checkout", "-q", "--", "README.md")
    info = SG.code_info_for(settings, bench.images)({})
    ici = info.get("interposer_code") or {}
    check("record: the code info names the interposer checkout's commit, clean and at it",
          ici.get("commit") == settings["interposer_code_commit"] and ici.get("at") is True and ici.get("clean") is True,
          ici)


PIN_STAND_IN = '''import os, sys
name = os.path.basename(__file__)
bad = os.environ.get("PIN_TEST_FAIL", "")
if sys.argv[1:] != ["check"]:
    print("usage", file=sys.stderr); sys.exit(2)
if name in bad.split(","):
    print("%s: the pin is not installed at X: run install" % name, file=sys.stderr); sys.exit(1)
print("%s checked" % name)
'''


def test_pins(settings):
    """Gap 1 (gen-inhibit reviewer, 2026-11-18): the bench suite refuses to load unless gi_tools'
    canre and can-tools pin tools pass `check`; the real pins_installed, on stand-in pin tools
    in a stand-in gi_tools folder."""
    del PINS_CALLS[:]
    SG.bench(settings)
    check("pins: the bench suite asks the pins check, on settings.gi_tools",
          PINS_CALLS == [settings["gi_tools"]], PINS_CALLS)
    PINS_RAISE.append("planted: canre not installed")
    try:
        e = raises(lambda: SG.bench(settings), ValueError)
    finally:
        del PINS_RAISE[:]
    check("pins: a failed pins check refuses the bench suite", e is not None and "planted" in str(e), e)
    del PINS_CALLS[:]
    SG.emulated(settings)
    check("pins: the emulated suite does not ask (no bench tools)", PINS_CALLS == [], PINS_CALLS)

    tools = os.path.join(BASE, "pins_gi_tools")
    os.makedirs(os.path.join(tools, "bench"))
    for rel in (("bench", "canre_pin.py"), ("can_tools_pin.py",)):
        with open(os.path.join(tools, *rel), "w", encoding="utf-8", newline="\n") as f:
            f.write(PIN_STAND_IN)
    s = dict(settings, gi_tools=tools)
    saved = os.environ.get("PIN_TEST_FAIL")
    try:
        for fail, want in (("", None), ("canre_pin.py", ["canre"]), ("can_tools_pin.py", ["can-tools"]),
                           ("canre_pin.py,can_tools_pin.py", ["canre", "can-tools"])):
            os.environ["PIN_TEST_FAIL"] = fail
            e = raises(lambda: PINS_INSTALLED(s), ValueError)
            if want is None:
                check("pins (real): both pin tools pass check -> loads", e is None, e)
            else:
                msg = str(e or "")
                check("pins (real): %s failing check -> refused, naming %s and the tool's own line"
                      % (fail, " and ".join(want)),
                      e is not None and all("%s (rc 1)" % w in msg for w in want)
                      and ("can-tools (rc" in msg) == ("can-tools" in want)
                      and ("canre (rc" in msg) == ("canre" in want)
                      and "the pin is not installed" in msg and "install" in msg, msg)
        os.remove(os.path.join(tools, "can_tools_pin.py"))
        os.environ["PIN_TEST_FAIL"] = ""
        e = raises(lambda: PINS_INSTALLED(s), ValueError)
        check("pins (real): a pin tool missing from gi_tools -> refused", e is not None and "can-tools" in str(e), e)
        # the host's python itself will not start: no tool ran, so nothing is checked -> refused
        hosts = dict(s.get("hosts") or {})
        hosts["local"] = dict(hosts.get("local") or {}, python=[os.path.join(BASE, "no_such_python"), "-B"])
        e = raises(lambda: PINS_INSTALLED(dict(s, hosts=hosts)), ValueError)
        check("pins (real): a python that cannot run -> refused, both named as could not run",
              e is not None and str(e).count("could not run") == 2, e)
    finally:
        if saved is None:
            os.environ.pop("PIN_TEST_FAIL", None)
        else:
            os.environ["PIN_TEST_FAIL"] = saved


KV_FAKE = '''
class KvaserLinkError(RuntimeError):
    pass


def backend():
    return %(backend)r


def link_down():
    if %(fail)r:
        raise KvaserLinkError("after canctl down kvaser netdev kvaser still reads UP")
    return {"up": False, "state": "STOPPED"}
'''


def test_kvaser_link_down(settings):
    """The real kvaser_link_down on a stand-in harness kvaser_bus (2026-11-18): the read-back
    written beside the identify's files; a link still UP raises IdentifyError; on CANlib
    nothing is done."""
    tools = os.path.join(BASE, "kvdown_tools")
    os.makedirs(os.path.join(tools, "bench"), exist_ok=True)
    s = dict(settings, gi_tools=tools)
    for backend, fail in (("socketcan", False), ("socketcan", True), ("canlib", False)):
        with open(os.path.join(tools, "bench", "kvaser_bus.py"), "w", encoding="ascii") as f:
            f.write(KV_FAKE % {"backend": backend, "fail": fail})
        d = logdir()
        got, e = None, None
        try:
            got = KV_LINK_DOWN(s, d)
        except SG.IdentifyError as x:
            e = x
        files = sorted(os.listdir(d))
        if backend == "canlib":
            check("kvaser_link_down on CANlib: nothing done, nothing written", got is None and e is None and not files,
                  (got, e, files))
        elif fail:
            check("kvaser_link_down: a link still UP raises IdentifyError naming it",
                  e is not None and "still reads UP" in str(e) and not files, (e, files))
        else:
            rec = None
            if len(files) == 1:
                try:
                    with open(os.path.join(d, files[0]), encoding="ascii") as f:
                        rec = json.load(f)
                except ValueError:       # empty or not JSON: no read-back written
                    rec = None
            check("kvaser_link_down: the link down, its read-back in kvaser_link_after_identify_<stamp>.json",
                  e is None and got == {"up": False, "state": "STOPPED"} and len(files) == 1
                  and files[0].startswith("kvaser_link_after_identify_") and isinstance(rec, dict)
                  and isinstance(rec.get("link"), dict) and rec["link"].get("up") is False,
                  (got, e, files, rec))


def main():
    try:
        settings, shas = fixture()
        try:        # a suite that will not load on the fixture is a failed check, not a crash
            SG.bench(settings)
            SG.emulated(settings)
        except Exception as e:      # noqa: BLE001
            check("both suites load on the fixture's settings", False, "%s: %s" % (type(e).__name__, e))
            print("\nFAIL, %d ok, %d FAIL" % (oks, len(fails)))
            return 1
        check("both suites load on the fixture's settings", True)
        bench, emu = test_suites(settings, shas)
        # a test that raises is a failed check, and the tests after it still run (2026-12-16:
        # a harness that crashes on a setting is caught, not read as a pass by the mutant run)
        for fn, args in ((test_example, (bench, emu, settings)), (test_host_group, (settings, emu)),
                         (test_code_info, (settings,)), (test_lock_source, (settings,)),
                         (test_ssid, (settings, bench, emu)), (test_redact, (settings,)), (test_bins, ()),
                         (test_adapter, ()), (test_identify, (settings, bench)),
                         (test_kvaser_link_down, (settings,)), (test_flashers, (settings, bench)),
                         (test_ota, (settings, bench)), (test_board_hooks, (settings, bench, emu)),
                         (test_pro_board, (settings, bench)), (test_no_prod, (settings, bench)),
(test_board_hooks_e2e, (settings, bench)),
                         (test_end_after_live, (settings, bench)), (test_pins, (settings,))):
            try:
                fn(*args)
            except Exception as e:      # noqa: BLE001
                check("%s runs to its end" % fn.__name__, False, "%s: %s" % (type(e).__name__, e))
    finally:
        rmtree(BASE)
    print("\n%s, %d ok, %d FAIL" % ("PASS" if not fails else "FAIL", oks, len(fails)))
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
