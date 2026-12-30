#!/usr/bin/env python3
"""Tests for gi_core_pin.py: gen-inhibit's shared/bench from the checkout it pins (port
step 4 item 1, the gen-inhibit reviewer's batch of 2026-11-25). No hardware.

    python3.13 -B gen-inhibit/tools/bench/test_gi_core_pin.py

What it checks:
  - the real pin: firmware/shared_pins.json's "shared/bench" entry passes against
    ../shared-<tag>/, and its digest is the one `entry` computes there;
  - on a made-up project (a git repository in scratch/ with only a pin file) beside a
    shared clone of this repository detached at the pinned tag: the control passes, and
    each planted fault is refused: every malformed pin, a missing checkout (the refusal
    names the commands that create it read-only), HEAD at another commit, a tag the
    repository lacks, a wrong digest, a changed tracked file, a stray file and a staged
    one; bytecode, which the committed .gitignore lists, passes;
  - the checker is shared/tools' code from git at the pin's commit, not the disk's: a
    disk pin.py whose git_digest agrees with any digest does not pass a wrong digest;
  - use_bench(): the pinned folder goes first on sys.path, ahead of a PYTHONPATH copy;
    a vtrux_bench imported earlier from elsewhere is refused;
  - shared/twai_port (2026-12-02, batch items 1 and 4): the same checks on its own entry
    and digest (shared/bench's digest refused; a changed or stray probe_analysis file
    refused while shared/bench still passes; no entry refused; a component this file does
    not check refused), and use_probe_analysis() puts the checked probe_analysis/ first
    on sys.path and refuses an analysis module imported from elsewhere; the real entry
    passes once the re-pin writes it;
  - shared/tools (2026-12-03, group (b) item 4): the real entry passes; on the made-up
    project its own digest, no entry refused, a changed vtrux_pins file refused (by
    use_tools too) while shared/bench passes; use_tools() puts the checked shared/tools
    first on sys.path, vtrux_pins imports from it, a second call passes, and a vtrux_pins
    imported from elsewhere is refused;
  - every pin but shared/tools through the pinned shared/tools' check_component (2026-12-04,
    group (b) item 6): the made-up project pins shared/tools at the same checkout and has a
    manifest; shared/bench is refused when shared/tools' checkout is changed or its entry is
    missing; the real entries of both boards, the stock code, diag and state_copy pass, and
    the pairs are vtrux_tools.py's; on the made-up project each
    of them and twai_port passes, a manifest that names a PAIRED dependency at another tag,
    without it, or no manifest is refused for that component only, the inline form passes,
    a changed shared/diag file is refused while shared/wican passes, and the board's entry
    with another component's digest is refused;
  - shared/models (2026-12-28, item 2a): the real entry passes and pairs with no manifest
    dependency; on the made-up project, at a second clone at its tag, the control passes, a
    wrong digest, no entry, a changed gene.py (by use_models too, while shared/bench passes)
    and a stray file in the package are refused; use_models() puts the checked
    shared/models/python first on sys.path, vtrux_models.gene imports from the checkout, a
    second call passes, a vtrux_models imported from elsewhere is refused, and a pinned
    shared/models without the package is refused;
  - the command line: `module` runs a core module with no PYTHONPATH, and refuses
    anything but vtrux_bench;
  - the suite and the tools take the core from the pin: with no PYTHONPATH,
    gi_serial.serial_dev(), gi_wifi.core() and kvaser_bus's lock read get the pinned
    folder's vtrux_bench, and the suite refuses a vtrux_bench imported from elsewhere.

GI_CORE_PIN_UNDER_TEST names another gi_core_pin.py to test (the mutant runner's copy).
Prints "ok ..." or "FAIL ..." per check, then PASS or FAIL; exit 0 only on PASS.
Gen-inhibit tester, 2026-11-25.
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys

os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.dont_write_bytecode = True

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gi_paths  # noqa: E402

UNDER = os.path.abspath(os.environ.get("GI_CORE_PIN_UNDER_TEST") or os.path.join(HERE, "gi_core_pin.py"))
_spec = importlib.util.spec_from_file_location("gi_core_pin", UNDER)
CP = importlib.util.module_from_spec(_spec)
sys.modules["gi_core_pin"] = CP
_spec.loader.exec_module(CP)

fails = []
oks = 0


def check(name, cond, detail=""):
    global oks
    if cond:
        oks += 1
        print("ok   %s" % name)
    else:
        fails.append(name)
        print("FAIL %s  -- %s" % (name, str(detail)[:300]))


def fresh():
    """Forget passed checks and loaded checkers, so the next check reads everything again."""
    CP._DONE.clear()
    for k in [k for k in sys.modules if k.startswith("gi_core_pin_vtrux_build_")]:
        del sys.modules[k]


def refused(fn, *a):
    """str of the Refused fn raised, or None if it returned."""
    fresh()
    try:
        fn(*a)
    except CP.Refused as e:
        return str(e)
    return None


def git(*args, **kw):
    return subprocess.run(["git"] + list(args), check=True, capture_output=True, text=True, **kw).stdout


def no_pp():
    return {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}


def py(code, cwd, env):
    return subprocess.run([sys.executable, "-B", "-c", code], cwd=cwd, env=env, capture_output=True, text=True)


def main():
    wt = gi_paths.worktree_of(HERE)
    with open(os.path.join(wt, CP.PIN_REL), encoding="utf-8") as f:
        real = json.load(f)[CP.COMPONENT]
    tag = real["tag"]

    # 1. The real pin
    fresh()
    try:
        c = CP.check()
    except CP.Refused as e:
        c = {"error": str(e)}
    want = os.path.join(os.path.dirname(wt), "shared-" + tag, "shared", "bench")
    check("the real pin passes: shared/bench %s at %s" % (tag, real["commit"][:10]),
          c.get("folder") and os.path.realpath(c["folder"]) == os.path.realpath(want), c)
    fresh()
    e = CP.entry(tag)
    check("entry %s gives the pin's commit and digest" % tag,
          e == {"tag": tag, "commit": real["commit"], "digest": real["digest"]}, e)
    # the real "shared/twai_port" entry, once the implementor's re-pin writes it (2026-12-02)
    with open(os.path.join(wt, CP.PIN_REL), encoding="utf-8") as f:
        real_tw = json.load(f).get("shared/twai_port")
    r = refused(CP.check, None, "shared/twai_port")
    if real_tw is None:
        check("the real pin file has no shared/twai_port entry yet: refused, naming it",
              r is not None and "has no 'shared/twai_port' entry" in r, r)
    else:
        fresh()
        e = CP.entry(real_tw["tag"], None, component="shared/twai_port")
        check("the real shared/twai_port pin passes, and entry %s gives its commit and digest" % real_tw["tag"],
              r is None and e == dict(real_tw, tag=real_tw["tag"]), (r, e))
    # the real "shared/tools" entry (the implementor's; 2026-12-03, group (b) item 4)
    with open(os.path.join(wt, CP.PIN_REL), encoding="utf-8") as f:
        real_tl = json.load(f)["shared/tools"]
    r = refused(CP.check, None, CP.TOOLS)
    fresh()
    e = CP.entry(real_tl["tag"], None, component=CP.TOOLS)
    check("the real shared/tools pin passes, and entry %s gives its commit and digest" % real_tl["tag"],
          r is None and e == real_tl, (r, e))
    # the real board, stock code and diag entries (the implementor's; item 6)
    with open(os.path.join(wt, CP.PIN_REL), encoding="utf-8") as f:
        real_all = json.load(f)
    # and, from the port to the WiCAN Pro (2026-12-29), that board and shared/state_copy
    for comp in ("shared/boards/wican_v3", "shared/wican", "shared/diag", "shared/can_port",
                 "shared/boards/wican_pro", "shared/state_copy"):
        r = refused(CP.check, None, comp)
        fresh()
        try:
            e = CP.entry(real_all[comp]["tag"], None, component=comp)
        except CP.Refused as x:
            e = {"error": str(x)}
        check("item 6: the real %s pin passes, and entry %s gives its commit and digest" % (comp, real_all[comp]["tag"]),
              r is None and e == real_all[comp], (r, e))
    # The same pairs as vtrux_tools.py's, which refuses a build while one differs: a pair in one
    # list only would be checked by one of the two
    vt = importlib.util.spec_from_file_location("vtrux_tools_pairs", os.path.join(wt, "gen-inhibit", "vtrux_tools.py"))
    VT = importlib.util.module_from_spec(vt)
    vt.loader.exec_module(VT)
    check("the PAIRED components are vtrux_tools.py's, each with the same dependency",
          CP.PAIRED == dict(VT.PAIRED) and len(VT.PAIRED) == len(CP.PAIRED),
          sorted(set(CP.PAIRED.items()) ^ set(VT.PAIRED)))
    # shared/web_ota (2026-12-04, the web_ota move): refused, naming the missing entry, until
    # the implementor's pin move writes it; then it passes like the others
    WO = "shared/web_ota"
    # Its manifest pairing is read here too: until a pinned tag has shared/web_ota, the
    # made-up project's case below that shows it acting cannot run
    check("web_ota: shared/web_ota is paired with the manifest's vtrux/web_ota",
          CP.PAIRED.get(WO) == "vtrux/web_ota", CP.PAIRED.get(WO))
    r = refused(CP.check, None, WO)
    if WO in real_all:
        fresh()
        try:
            e = CP.entry(real_all[WO]["tag"], None, component=WO)
        except CP.Refused as x:
            e = {"error": str(x)}
        check("web_ota: the real shared/web_ota pin passes, and entry %s gives its commit and digest"
              % real_all[WO]["tag"], r is None and e == real_all[WO], (r, e))
    else:
        check("web_ota: no shared/web_ota entry yet: refused, naming it (not 'not a component')",
              r is not None and "has no 'shared/web_ota' entry" in r, r)
    # shared/models (2026-12-28, item 2a): the tester's entry passes, and entry gives it
    MO = CP.MODELS
    r = refused(CP.check, None, MO)
    fresh()
    try:
        e = CP.entry(real_all[MO]["tag"], None, component=MO)
    except (CP.Refused, KeyError) as x:
        e = {"error": str(x)}
    check("models: the real shared/models pin passes, and entry %s gives its commit and digest"
          % real_all.get(MO, {}).get("tag"), r is None and e == real_all.get(MO), (r, e))
    check("models: shared/models pairs with no manifest dependency", MO not in CP.PAIRED, CP.PAIRED)

    # 2. A made-up project beside a shared clone at the tag
    base = gi_paths.scratch("test_gi_core_pin")
    proj = os.path.join(base, "proj")
    start = os.path.join(proj, "gen-inhibit", "tools", "bench")
    os.makedirs(start)
    git("init", "-q", proj)
    co = os.path.join(base, "shared-" + tag)
    git("clone", "-q", "--shared", "--no-checkout", wt, co)
    git("-C", co, "-c", "advice.detachedHead=false", "checkout", "-q", "--detach", tag)
    pinf = os.path.join(proj, CP.PIN_REL)
    os.makedirs(os.path.dirname(pinf))
    # every pin but shared/tools is checked by the pinned shared/tools (item 6), so the made-up
    # project pins shared/tools at the same checkout, and its manifest names each PAIRED
    # dependency at the tag
    tl0 = CP.entry(tag, start, component=CP.TOOLS)
    manf = os.path.join(proj, CP.MANIFEST_REL)
    os.makedirs(os.path.dirname(manf))

    def write_manifest(versions):
        with open(manf, "w", encoding="utf-8") as f:
            f.write("dependencies:\n")
            for dep, v in versions.items():
                f.write("  # %s\n  %s:\n    git: https://example.invalid/x.git\n    path: x\n"
                        "    version: \"%s\"\n" % (dep, dep, v) if v is not None else "")
    deps = {d: tag for d in CP.PAIRED.values()}
    write_manifest(deps)

    def write_pin(entry, raw=None):
        with open(pinf, "w", encoding="utf-8") as f:
            f.write(raw if raw is not None else json.dumps({"shared/tools": tl0, CP.COMPONENT: entry}))

    write_pin(real)
    CP.START = start
    r = refused(CP.check)
    check("made-up project: the control passes", r is None, r)

    # each refused for its own reason, before any checkout is looked for
    bad = [("no entry", None, '{"shared/tools": {}}', "has no 'shared/bench' entry"),
           ("not JSON", None, "{", "not valid JSON"),
           ("no tag", dict(real, tag=""), None, "names no tag"),
           ("a commit id as the tag", dict(real, tag=real["commit"][:12]), None, "which is a commit id"),
           ("a tag with a slash", dict(real, tag="a/b"), None, "cannot be a checkout"),
           ("a short commit", dict(real, commit=real["commit"][:12]), None, "40 lower-case hex"),
           ("an upper-case digest", dict(real, digest=real["digest"].upper()), None, "64 lower-case hex")]
    for what, entry, raw, why in bad:
        write_pin(entry, raw)
        r = refused(CP.check)
        check("pin refused: %s (%s)" % (what, why), r is not None and why in r, r)
    os.remove(pinf)
    r = refused(CP.check)
    check("pin refused: no pin file", r is not None and "no pin file" in r, r)

    other = "2026.11.23.3"
    write_pin(dict(real, tag=other))
    r = refused(CP.check)
    check("a missing checkout is refused, naming the commands that create it read-only",
          r is not None and "worktree add --detach ../shared-%s %s" % (other, other) in r and "chmod -R a-w" in r, r)

    write_pin(real)
    git("-C", co, "-c", "advice.detachedHead=false", "checkout", "-q", "--detach", other)
    r = refused(CP.check)
    check("HEAD at another commit is refused", r is not None and "is at" in r, r)
    git("-C", co, "-c", "advice.detachedHead=false", "checkout", "-q", "--detach", tag)

    os.symlink(co, os.path.join(base, "shared-nosuchtag"))
    write_pin(dict(real, tag="nosuchtag"))
    r = refused(CP.check)
    check("a tag the repository lacks is refused", r is not None and "no tag of that name" in r, r)
    os.remove(os.path.join(base, "shared-nosuchtag"))

    wrong = "0" * 64
    write_pin(dict(real, digest=wrong))
    r = refused(CP.check)
    check("a wrong digest is refused", r is not None and "has the digest" in r, r)

    write_pin(real)
    init = os.path.join(co, "shared", "bench", "vtrux_bench", "__init__.py")
    with open(init, "ab") as f:
        f.write(b"\n# planted\n")
    r = refused(CP.check)
    check("a changed tracked file is refused", r is not None and "differ on disk" in r, r)
    git("-C", co, "checkout", "--", "shared/bench/vtrux_bench/__init__.py")
    r = refused(CP.check)
    check("restored: passes again", r is None, r)

    stray = os.path.join(co, "shared", "bench", "stray.py")
    open(stray, "w").close()
    r = refused(CP.check)
    check("a stray file is refused", r is not None and "stray.py" in r, r)
    os.remove(stray)

    pyc = os.path.join(co, "shared", "bench", "vtrux_bench", "__pycache__")
    os.makedirs(pyc)
    open(os.path.join(pyc, "x.cpython-313.pyc"), "wb").close()
    r = refused(CP.check)
    check("bytecode, which the committed .gitignore lists, passes", r is None, r)
    shutil.rmtree(pyc)

    staged = os.path.join(co, "shared", "bench", "staged.txt")
    open(staged, "w").close()
    git("-C", co, "add", "-f", "shared/bench/staged.txt")
    r = refused(CP.check)
    check("a staged file is refused", r is not None and "staged.txt" in r, r)
    git("-C", co, "rm", "-q", "--cached", "shared/bench/staged.txt")
    os.remove(staged)
    r = refused(CP.check)
    check("unstaged and removed: passes again", r is None, r)

    # 3. The checker comes from git at the shared/tools pin's commit, not from the disk; the
    #    other pins are checked only by shared/tools that passed (item 6)
    disk_pin = os.path.join(co, "shared", "tools", "vtrux_build", "pin.py")
    with open(disk_pin, "a", encoding="utf-8") as f:
        f.write("\n\ndef git_digest(*a, **k):\n    return %r\n" % wrong)
    with open(pinf, "w", encoding="utf-8") as f:
        f.write(json.dumps({"shared/tools": dict(tl0, digest=wrong), CP.COMPONENT: real}))
    r = refused(CP.check, start, CP.TOOLS)
    check("a disk pin.py that agrees with any digest does not pass a wrong shared/tools one (the checker is git's)",
          r is not None and "has the digest" in r, r)
    write_pin(real)
    r = refused(CP.check)
    check("item 6: with shared/tools' checkout changed, shared/bench is refused (checked only by tooling that passed)",
          r is not None and "differ on disk" in r and "shared/tools" in r, r)
    git("-C", co, "checkout", "--", "shared/tools/vtrux_build/pin.py")
    with open(pinf, "w", encoding="utf-8") as f:
        f.write(json.dumps({CP.COMPONENT: real}))
    r = refused(CP.check)
    check("item 6: with no shared/tools entry, shared/bench is refused, naming it",
          r is not None and "has no 'shared/tools' entry" in r, r)
    write_pin(real)
    r = refused(CP.check)
    check("item 6: restored, shared/bench passes again", r is None, r)
    # shared/tools' own six checks, on its own entry: the bench cases above go through
    # check_component since item 6, so these cover the shared/tools-only path
    with open(pinf, "w", encoding="utf-8") as f:
        f.write(json.dumps({"shared/tools": dict(tl0, digest=tl0["digest"].upper()), CP.COMPONENT: real}))
    r = refused(CP.check, start, CP.TOOLS)
    check("shared/tools: an upper-case digest is refused (64 lower-case hex)", r is not None and "64 lower-case hex" in r, r)
    write_pin(real)
    stray = os.path.join(co, "shared", "tools", "stray_tools.py")
    open(stray, "w").close()
    r = refused(CP.check, start, CP.TOOLS)
    check("shared/tools: a stray file is refused", r is not None and "stray_tools.py" in r, r)
    os.remove(stray)
    staged = os.path.join(co, "shared", "tools", "staged_tools.txt")
    open(staged, "w").close()
    git("-C", co, "add", "-f", "shared/tools/staged_tools.txt")
    r = refused(CP.check, start, CP.TOOLS)
    check("shared/tools: a staged file is refused", r is not None and "staged_tools.txt" in r, r)
    git("-C", co, "rm", "-q", "--cached", "shared/tools/staged_tools.txt")
    os.remove(staged)
    os.symlink(co, os.path.join(base, "shared-nosuchtag"))
    with open(pinf, "w", encoding="utf-8") as f:
        f.write(json.dumps({"shared/tools": dict(tl0, tag="nosuchtag"), CP.COMPONENT: real}))
    r = refused(CP.check, start, CP.TOOLS)
    check("shared/tools: a tag the repository lacks is refused", r is not None and "no tag of that name" in r, r)
    os.remove(os.path.join(base, "shared-nosuchtag"))
    write_pin(real)
    r = refused(CP.check, start, CP.TOOLS)
    check("shared/tools: restored, passes again", r is None, r)

    # 3b. shared/twai_port's entry and its probe analysis (batch of 2026-12-02, items 1 and 4)
    TW = "shared/twai_port"
    fresh()
    tw = CP.entry(tag, start, component=TW)
    bench_e = CP.entry(tag, start)

    def write_pins(d, tools=True):
        """d, with the made-up shared/tools entry added unless tools is False or d has one."""
        if tools and CP.TOOLS not in d:
            d = dict(d, **{CP.TOOLS: tl0})
        with open(pinf, "w", encoding="utf-8") as f:
            f.write(json.dumps(d))

    write_pins({CP.COMPONENT: real, TW: tw})
    fresh()
    try:
        ct = CP.check(start, TW)
    except CP.Refused as e:
        ct = {"error": str(e)}
    check("twai_port: entry gives its own digest, not shared/bench's", tw["digest"] != bench_e["digest"]
          and tw["commit"] == bench_e["commit"], (tw, bench_e))
    check("twai_port: the control passes, the folder is the checkout's shared/twai_port",
          ct.get("folder") and os.path.realpath(ct["folder"]) == os.path.realpath(os.path.join(co, "shared", "twai_port")),
          ct)
    write_pins({CP.COMPONENT: real, TW: dict(tw, digest=real["digest"])})
    r = refused(CP.check, start, TW)
    check("twai_port: an entry carrying shared/bench's digest is refused", r is not None and "has the digest" in r, r)
    write_pins({CP.COMPONENT: real})
    r = refused(CP.check, start, TW)
    check("twai_port: no entry is refused, naming it", r is not None and "has no 'shared/twai_port' entry" in r, r)
    r = refused(CP.check, start, "shared/x2_test_images")
    check("a component this file does not check is refused", r is not None and "not a component" in r, r)
    write_pins({CP.COMPONENT: real, TW: tw})
    judge = os.path.join(co, "shared", "twai_port", "probe_analysis", "unacked_judge.py")
    with open(judge, "ab") as f:
        f.write(b"\n# planted\n")
    r = refused(CP.check, start, TW)
    r_bench = refused(CP.check, start)
    check("twai_port: a changed probe_analysis file is refused; shared/bench still passes",
          r is not None and "differ on disk" in r and r_bench is None, (r, r_bench))
    git("-C", co, "checkout", "--", "shared/twai_port/probe_analysis/unacked_judge.py")
    stray = os.path.join(co, "shared", "twai_port", "probe_analysis", "stray.py")
    open(stray, "w").close()
    r = refused(CP.check, start, TW)
    check("twai_port: a stray file in probe_analysis is refused", r is not None and "stray.py" in r, r)
    os.remove(stray)
    fresh()
    saved_path, saved_mods = list(sys.path), {k: sys.modules.get(k) for k in CP.PROBE_MODULES}
    try:
        pf = CP.use_probe_analysis(start)
        first = sys.path[0]          # read before the import: unacked_judge puts its own folder first
        import unacked_judge as UJ   # noqa: E402
        check("use_probe_analysis: the checked probe_analysis first on sys.path, its modules imported from it",
              os.path.realpath(pf) == os.path.realpath(os.path.join(co, "shared", "twai_port", "probe_analysis"))
              and os.path.realpath(first) == os.path.realpath(pf)
              and os.path.realpath(os.path.dirname(UJ.__file__)) == os.path.realpath(pf), (pf, sys.path[:2]))
        for k in CP.PROBE_MODULES:
            sys.modules.pop(k, None)
        import types
        fake = types.ModuleType("unacked_analysis")
        fake.__file__ = os.path.join(HERE, "unacked_analysis.py")
        sys.modules["unacked_analysis"] = fake
        r = refused(CP.use_probe_analysis, start)
        check("use_probe_analysis: an analysis module imported from elsewhere is refused",
              r is not None and "already imported from" in r, r)
    finally:
        sys.path[:] = saved_path
        for k, v in saved_mods.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v

    # 3c. shared/tools for the harness (batch of 2026-12-03, group (b) item 4)
    TL = CP.TOOLS
    fresh()
    tl = CP.entry(tag, start, component=TL)
    write_pins({CP.COMPONENT: real, TL: tl})
    fresh()
    try:
        ct = CP.check(start, TL)
    except CP.Refused as e:
        ct = {"error": str(e)}
    tools_dir = os.path.join(co, "shared", "tools")
    check("tools: entry gives its own digest; the control passes, the folder is the checkout's shared/tools",
          tl["digest"] != bench_e["digest"] and ct.get("folder")
          and os.path.realpath(ct["folder"]) == os.path.realpath(tools_dir), (tl, ct))
    write_pins({CP.COMPONENT: real}, tools=False)
    r = refused(CP.check, start, TL)
    check("tools: no entry is refused, naming it", r is not None and "has no 'shared/tools' entry" in r, r)
    write_pins({CP.COMPONENT: real, TL: tl})
    images_py = os.path.join(tools_dir, "vtrux_pins", "images.py")
    with open(images_py, "ab") as f:
        f.write(b"\n# planted\n")
    r = refused(CP.check, start, TL)
    r_bench = refused(CP.check, start)
    check("tools: a changed vtrux_pins file is refused; so is shared/bench, which that tooling checks (item 6)",
          r is not None and "differ on disk" in r and r_bench is not None and "vtrux_pins" in r_bench, (r, r_bench))
    r = refused(CP.use_tools, start)
    check("tools: use_tools refuses the changed checkout", r is not None and "differ on disk" in r, r)
    git("-C", co, "checkout", "--", "shared/tools/vtrux_pins/images.py")
    fresh()
    saved_path = list(sys.path)
    saved_mods = {k: v for k, v in sys.modules.items() if k.split(".")[0] in CP.TOOLS_PACKAGES}
    for k in saved_mods:
        del sys.modules[k]
    try:
        tf = CP.use_tools(start)
        first = sys.path[0]
        try:
            from vtrux_pins import images as VI  # noqa: E402
            vi = VI.__file__
        except ImportError as x:
            vi = "ImportError: %s" % x
        check("use_tools: the checked shared/tools first on sys.path, vtrux_pins imported from it",
              os.path.realpath(tf) == os.path.realpath(tools_dir) and os.path.realpath(first) == os.path.realpath(tf)
              and os.path.realpath(vi).startswith(os.path.realpath(tools_dir) + os.sep), (tf, sys.path[:2], vi))
        r = refused(CP.use_tools, start)
        check("use_tools: called again with its own packages imported, it passes", r is None, r)
        for k in [k for k in sys.modules if k.split(".")[0] in CP.TOOLS_PACKAGES]:
            del sys.modules[k]
        import types
        fake = types.ModuleType("vtrux_pins")
        fake.__file__ = os.path.join(base, "foreign", "vtrux_pins", "__init__.py")
        sys.modules["vtrux_pins"] = fake
        r = refused(CP.use_tools, start)
        check("use_tools: a vtrux_pins imported from elsewhere is refused", r is not None and "already imported from" in r, r)
    finally:
        sys.path[:] = saved_path
        for k in [k for k in sys.modules if k.split(".")[0] in CP.TOOLS_PACKAGES]:
            del sys.modules[k]
        sys.modules.update(saved_mods)

    # 3d. the board, the stock code and diag through the pinned shared/tools, with the
    #     manifest at the pin's tag (batch of 2026-12-03, group (b) item 6)
    SH = ("shared/boards/wican_v3", "shared/wican", "shared/diag", "shared/can_port")   # can_port from 06fb3c7c
    fresh()
    sh = {c: CP.entry(tag, start, component=c) for c in SH}
    write_pins(dict({CP.COMPONENT: real, TW: tw}, **sh))
    for c in SH + (TW,):
        r = refused(CP.check, start, c)
        try:
            got = CP.check(start, c)["folder"]
        except CP.Refused as e:
            got = str(e)
        check("item 6: %s: the control passes, the folder is the checkout's" % c,
              r is None and os.path.realpath(got) == os.path.realpath(os.path.join(co, *c.split("/"))), (r, got))
    write_manifest(dict(deps, **{"vtrux/diag": "2026.11.23.3"}))
    r = refused(CP.check, start, "shared/diag")
    r_w, r_bench = refused(CP.check, start, "shared/wican"), refused(CP.check, start)
    check("item 6: the manifest's vtrux/diag at another tag: shared/diag refused; shared/wican and "
          "shared/bench (not paired) pass", r is not None and "must be one tag" in r and "2026.11.23.3" in r
          and r_w is None and r_bench is None, (r, r_w, r_bench))
    write_manifest(dict(deps, **{"vtrux/can_port": "2026.11.23.3"}))
    r = refused(CP.check, start, "shared/can_port")
    r_w = refused(CP.check, start, "shared/wican")
    check("shared/can_port (06fb3c7c): the manifest's vtrux/can_port at another tag: shared/can_port "
          "refused; shared/wican passes", r is not None and "must be one tag" in r and "2026.11.23.3" in r
          and r_w is None, (r, r_w))
    # shared/web_ota (2026-12-04): its control and a manifest at another tag, on the tag the
    # real shared/web_ota entry names (a second clone beside the first if it is another tag),
    # or on this clone's tag if it has the component; else not run until the pin move
    wotag = real_all.get(WO, {}).get("tag") or (
        tag if os.path.isdir(os.path.join(co, "shared", "web_ota")) else None)
    if wotag:
        wco = os.path.join(base, "shared-" + wotag)
        if not os.path.isdir(wco):
            git("clone", "-q", "--shared", "--no-checkout", wt, wco)
            git("-C", wco, "-c", "advice.detachedHead=false", "checkout", "-q", "--detach", wotag)
        write_manifest(dict(deps, **{"vtrux/web_ota": wotag}))
        write_pins(dict({CP.COMPONENT: real, TW: tw, WO: CP.entry(wotag, start, component=WO)}, **sh))
        r = refused(CP.check, start, WO)
        try:
            got = CP.check(start, WO)["folder"]
        except CP.Refused as e:
            got = str(e)
        check("web_ota: shared/web_ota at %s: the control passes, the folder is the checkout's" % wotag,
              r is None and os.path.realpath(got) == os.path.realpath(os.path.join(wco, "shared", "web_ota")),
              (r, got))
        write_manifest(dict(deps, **{"vtrux/web_ota": "2026.11.23.3"}))
        r, r_w = refused(CP.check, start, WO), refused(CP.check, start, "shared/wican")
        check("web_ota: the manifest's vtrux/web_ota at another tag: shared/web_ota refused; "
              "shared/wican passes", r is not None and "must be one tag" in r and "2026.11.23.3" in r
              and r_w is None, (r, r_w))
        write_pins(dict({CP.COMPONENT: real, TW: tw}, **sh))
    else:
        print("NOT RUN  web_ota: no shared/web_ota entry, and the tag %s has no shared/web_ota; "
              "its made-up project cases run once gen-inhibit pins it" % tag)
    write_manifest(dict(deps, **{"vtrux/wican": None}))
    r = refused(CP.check, start, "shared/wican")
    check("item 6: a manifest without vtrux/wican: shared/wican refused", r is not None
          and "gives vtrux/wican no version" in r, r)
    with open(manf, "w", encoding="utf-8") as f:
        f.write("dependencies:\n  vtrux/wican_v3: \"%s\"   # inline\n" % tag)
    r = refused(CP.check, start, "shared/boards/wican_v3")
    check("item 6: the manifest's inline form names the board's tag: passes", r is None, r)
    os.remove(manf)
    r = refused(CP.check, start, TW)
    check("item 6: no manifest: shared/twai_port refused", r is not None and "cannot read the manifest" in r, r)
    write_manifest(deps)
    pack = os.path.join(co, "shared", "diag", "diag_pack.c")
    with open(pack, "ab") as f:
        f.write(b"\n/* planted */\n")
    r, r_w = refused(CP.check, start, "shared/diag"), refused(CP.check, start, "shared/wican")
    check("item 6: a changed shared/diag file: shared/diag refused, shared/wican passes",
          r is not None and "differ on disk" in r and "diag_pack.c" in r and r_w is None, (r, r_w))
    git("-C", co, "checkout", "--", "shared/diag/diag_pack.c")
    write_pins(dict({CP.COMPONENT: real}, **dict(sh, **{"shared/boards/wican_v3": dict(sh["shared/wican"])})))
    r = refused(CP.check, start, "shared/boards/wican_v3")
    check("item 6: the board's entry carrying shared/wican's digest is refused",
          r is not None and "has the digest" in r, r)
    # 3e. shared/models for the harness (batch of 2026-12-28, item 2a), on a second clone at
    #     the tag the real entry names, beside the first, through the pinned shared/tools
    motag = real_all[MO]["tag"]
    mco = os.path.join(base, "shared-" + motag)
    if not os.path.isdir(mco):
        git("clone", "-q", "--shared", "--no-checkout", wt, mco)
        git("-C", mco, "-c", "advice.detachedHead=false", "checkout", "-q", "--detach", motag)
    fresh()
    mo = CP.entry(motag, start, component=MO)
    write_pins(dict({CP.COMPONENT: real, TW: tw, MO: mo}, **sh))
    models_dir = os.path.join(mco, "shared", "models")
    r = refused(CP.check, start, MO)
    try:
        got = CP.check(start, MO)["folder"]
    except CP.Refused as x:
        got = str(x)
    check("models: the control passes, the folder is the checkout's shared/models",
          r is None and os.path.realpath(got) == os.path.realpath(models_dir) and mo == real_all[MO], (r, got, mo))
    write_pins(dict({CP.COMPONENT: real, TW: tw, MO: dict(mo, digest=real["digest"])}, **sh))
    r = refused(CP.check, start, MO)
    check("models: an entry carrying shared/bench's digest is refused", r is not None and "digest" in r, r)
    write_pins(dict({CP.COMPONENT: real, TW: tw}, **sh))
    r = refused(CP.check, start, MO)
    check("models: no entry is refused, naming it", r is not None and "has no 'shared/models' entry" in r, r)
    r = refused(CP.use_models, start)
    check("models: use_models refuses with no entry", r is not None and "has no 'shared/models' entry" in r, r)
    write_pins(dict({CP.COMPONENT: real, TW: tw, MO: mo}, **sh))
    gene_py = os.path.join(models_dir, "gene", "gene.py")
    with open(gene_py, "ab") as f:
        f.write(b"\n# planted\n")
    r, r_bench = refused(CP.check, start, MO), refused(CP.check, start)
    r_use = refused(CP.use_models, start)
    check("models: a changed gene.py is refused (by use_models too); shared/bench passes",
          r is not None and "gene.py" in r and r_use is not None and "gene.py" in r_use and r_bench is None,
          (r, r_use, r_bench))
    git("-C", mco, "checkout", "--", "shared/models/gene/gene.py")
    stray = os.path.join(models_dir, "python", "vtrux_models", "stray.py")
    open(stray, "w").close()
    r = refused(CP.use_models, start)
    check("models: a stray file in the package is refused", r is not None and "stray.py" in r, r)
    os.remove(stray)
    fresh()
    saved_path = list(sys.path)
    saved_mods = {k: v for k, v in sys.modules.items() if k.split(".")[0] == CP.MODELS_PACKAGE}
    for k in saved_mods:
        del sys.modules[k]
    try:
        try:
            mf = CP.use_models(start)
        except CP.Refused as x:
            mf = "Refused: %s" % x
        first = sys.path[0]
        try:
            from vtrux_models.gene import receivers as RV  # noqa: E402
            from vtrux_models.vcm import GenCommand  # noqa: E402,F401
            rv = RV.__file__
        except ImportError as x:
            rv = "ImportError: %s" % x
        pkg_dir = os.path.join(models_dir, "python")
        check("use_models: the checked shared/models/python first on sys.path, vtrux_models.gene imported "
              "from the checkout", os.path.realpath(mf) == os.path.realpath(pkg_dir)
              and os.path.realpath(first) == os.path.realpath(mf)
              and os.path.realpath(rv) == os.path.realpath(os.path.join(models_dir, "gene", "receivers.py")),
              (mf, sys.path[:2], rv))
        r = refused(CP.use_models, start)
        check("use_models: called again with vtrux_models imported from it, it passes", r is None, r)
        for k in [k for k in sys.modules if k.split(".")[0] == CP.MODELS_PACKAGE]:
            del sys.modules[k]
        import types
        fake = types.ModuleType("vtrux_models")
        fake.__file__ = os.path.join(base, "foreign", "vtrux_models", "__init__.py")
        sys.modules["vtrux_models"] = fake
        r = refused(CP.use_models, start)
        check("use_models: a vtrux_models imported from elsewhere is refused",
              r is not None and "already imported from" in r, r)
    finally:
        sys.path[:] = saved_path
        for k in [k for k in sys.modules if k.split(".")[0] == CP.MODELS_PACKAGE]:
            del sys.modules[k]
        sys.modules.update(saved_mods)
    # a pinned shared/models without the package: asked for a package name the tag lacks
    saved_pkg = CP.MODELS_PACKAGE
    CP.MODELS_PACKAGE = "no_such_models_pkg"
    try:
        r = refused(CP.use_models, start)
    finally:
        CP.MODELS_PACKAGE = saved_pkg
    check("use_models: a pinned shared/models without the package is refused, naming it",
          r is not None and "no python/no_such_models_pkg/ package" in r, r)
    write_pins(dict({CP.COMPONENT: real, TW: tw}, **sh))

    write_pin(real)
    CP.START = HERE
    fresh()

    # 4. use_bench(): first on sys.path; a foreign vtrux_bench is refused
    foreign = os.path.join(base, "foreign")
    os.makedirs(os.path.join(foreign, "vtrux_bench"))
    open(os.path.join(foreign, "vtrux_bench", "__init__.py"), "w").close()
    env = dict(no_pp(), PYTHONPATH=foreign)
    cwd = os.path.dirname(UNDER)
    r = py("import gi_core_pin as C; f = C.use_bench(); import vtrux_bench, os; "
           "print(os.path.dirname(os.path.dirname(vtrux_bench.__file__)) == f)", cwd, env)
    check("use_bench puts the pinned folder ahead of a PYTHONPATH copy",
          r.returncode == 0 and r.stdout.strip() == "True", r.stdout + r.stderr)
    r = py("import vtrux_bench, gi_core_pin as C; C.use_bench()", cwd, env)
    check("use_bench refuses a vtrux_bench imported from elsewhere",
          r.returncode != 0 and "already imported from" in r.stderr, r.stdout + r.stderr[-300:])

    # 5. The command line
    r = subprocess.run([sys.executable, "-B", UNDER, "module", "vtrux_bench.bench_lock", "--help"],
                       env=no_pp(), capture_output=True, text=True)
    check("module vtrux_bench.bench_lock --help runs with no PYTHONPATH",
          r.returncode == 0 and "usage:" in r.stdout and "status" in r.stdout, r.stdout[-200:] + r.stderr[-200:])
    r = subprocess.run([sys.executable, "-B", UNDER, "module", "json.tool"], env=no_pp(),
                       capture_output=True, text=True, input="{}")
    check("module refuses a module that is not vtrux_bench's",
          r.returncode == 2 and "only vtrux_bench modules" in r.stderr, r.stdout + r.stderr)
    r = subprocess.run([sys.executable, "-B", UNDER, "check"], env=no_pp(), capture_output=True, text=True)
    check("check prints the pin, exit 0", r.returncode == 0 and real["digest"] in r.stdout, r.stdout + r.stderr)

    # 6. The suite and the tools take the core from the pin
    tools_env = no_pp()
    probe = ("import os, types\n"
             "pinned = os.path.realpath(%r)\n"
             "def under(m): return os.path.realpath(m.__file__).startswith(pinned + os.sep)\n"
             "import gi_serial, gi_wifi, kvaser_bus\n"
             "print('serial', under(gi_serial.serial_dev()))\n"
             "print('wifi', all(under(m) for m in gi_wifi.core()))\n"
             "kvaser_bus._gi_paths = lambda: types.SimpleNamespace(bench_log=lambda: %r)\n"
             "try:\n    kvaser_bus._lock_holder()\nexcept kvaser_bus.BenchNotHeld as e:\n"
             "    print('kvaser', 'bench log could not be read' in str(e))\n"
             % (want, os.path.join(base, "no-such-log.jsonl")))
    r = py(probe, HERE, tools_env)
    got = dict(l.split(" ", 1) for l in r.stdout.splitlines() if " " in l)
    for tool in ("serial", "wifi", "kvaser"):
        check("with no PYTHONPATH, %s takes the pinned core" % tool, got.get(tool) == "True",
              r.stdout + r.stderr[-300:])
    suite = os.path.join(os.path.dirname(HERE), "suite_gen_inhibit.py")
    r = py("import vtrux_bench, importlib.util\n"
           "s = importlib.util.spec_from_file_location('suite_gen_inhibit', %r)\n"
           "m = importlib.util.module_from_spec(s)\ns.loader.exec_module(m)\n" % suite,
           HERE, dict(no_pp(), PYTHONPATH=foreign))
    check("the suite refuses a vtrux_bench imported from elsewhere",
          r.returncode != 0 and "already imported from" in r.stderr, r.stdout + r.stderr[-300:])

    gi_paths.remove_tree(base)
    print("\n%s, %d ok, %d FAIL" % ("PASS" if not fails else "FAIL", oks, len(fails)))
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
