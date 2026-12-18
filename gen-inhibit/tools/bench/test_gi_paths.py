#!/usr/bin/env python3
"""Tests gi_paths.py, where the bench tools find what is not in this repo.

Gen-inhibit tester, 2026-10-22 (the goal-20 move). On a fake reverse-it root in this
run's scratch/ folder (the machine's temp folder until 2026-10-24), with a fake pins file:

  1. REVERSE_IT_DIR: unset, empty, or a folder without canre/ and projects/ is refused;
     a real root resolves, and every data path (runs, captures, DBCs, the bench lock,
     the jammer builds) lands under it, never under the repo.
  2. The retired settings (GI_FW_TOOLS, GEN_INHIBIT_REPO, VTRUX_DATA, REVERSE_IT_ROOT)
     are each refused, by check_retired and on import. No file under gen-inhibit/tools
     sets one in a usage line, or names the retired tester clone as a default
     (home-paths ruling B, 2026-10-24); autoarm_boot_to_live's OTA is this repo's gi_ota.py
     (bench_flash.py until port step 4 item 2, 2026-11-25), and it runs bench_flash.py no more.
  3. Pins: a pinned file that matches passes, one changed is refused, one spelt in
     another case is still checked, an unpinned file passes. A pinned folder that
     matches passes; a changed, renamed, added or removed file is refused; a change to an
     excluded file is not, and an excluded file is never opened; a folder with no pin
     is refused. Each refusal is a PathsError. The checks are the pinned shared/bench's
     vtrux_bench/pins.py (group (b) item 11, tag 2026.12.04.2): with REVERSE_IT_DIR unset
     verify() does not load it, and outside a git worktree any pin check is refused.
  4. project_root, firmware_root, repo_root and fw_tools name this repo's folders (the
     layout of port step 0d); old_path and path_at give a project path's place in a
     commit before the move and after; use_canre loads the pinned canre (canre_pin.py,
     the canre-pin step, 2026-10-26), not the reverse-it root's: it needs that install
     in this worktree (canre_pin.py install).

    py -3.14 -B test_gi_paths.py           # exit 0 only if every check passes
    py -3.14 -B test_gi_paths.py --real    # also: every entry of the real pins.json
                                           # holds today (reads ~2.3 GB; REVERSE_IT_DIR set)

Its mutants: test_gi_paths_mutants.py. GI_PATHS_DIR runs another copy of gi_paths.py.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import gi_paths  # noqa: E402  scratch/ folders (harness-defects row, 2026-10-24)

HERE = os.path.dirname(os.path.abspath(__file__))
SRC_DIR = os.environ.get("GI_PATHS_DIR") or HERE
FAILS = []


def check(label, fn, detail=""):
    try:
        ok = bool(fn())
    except Exception as e:      # noqa: BLE001  a crash is this check's FAIL
        ok, detail = False, "CRASH %s: %s" % (type(e).__name__, e)
    print("%s  %s  %s" % ("ok  " if ok else "FAIL", label, str(detail)[:150]))
    if not ok:
        FAILS.append(label)


def raises(fn, text=""):
    """True if fn raises an error whose message holds text."""
    try:
        fn()
    except BaseException as e:      # noqa: BLE001  SystemExit included
        return text in str(e)
    return False


def _error(fn):
    """The exception fn raises, or None."""
    try:
        fn()
    except BaseException as e:      # noqa: BLE001
        return e
    return None


def load(env):
    """A fresh import of gi_paths (SRC_DIR's) under env; (module, None) or (None, error)."""
    saved = dict(os.environ)
    os.environ.clear()
    os.environ.update(env)
    try:
        sys.modules.pop("gi_paths", None)
        sys.path.insert(0, SRC_DIR)
        try:
            import gi_paths
        finally:
            sys.path.remove(SRC_DIR)
        return gi_paths, None
    except BaseException as e:      # noqa: BLE001
        return None, e
    finally:
        os.environ.clear()
        os.environ.update(saved)


LOGS_REL = "../../CANLogs/VtruxLogs"          # the CAN logs, from the root (2026-12-18)


def fake_root(base):
    """The fake reverse-it root, base/sync/lib/"reverse it" (a space, as SeaDrive's
    has), two folders down so that its ../../CANLogs/VtruxLogs, where the CAN logs are since
    2026-12-18, is inside base. projects/vtrux/logs/ holds an old copy of cap.log with other
    bytes, which capture() must not read."""
    root = os.path.join(base, "sync", "lib", "reverse it")
    for d in ("canre", "projects/vtrux/logs", "projects/vtrux/notes/artifacts/gen-inhibit/runs/fix",
              "projects/vtrux/notes/artifacts/gen-inhibit/x2_jammer/builds/abc", "firmware", LOGS_REL):
        os.makedirs(os.path.normpath(os.path.join(root, d)))
    files = {LOGS_REL + "/cap.log": b"capture\n",
             "projects/vtrux/logs/cap.log": b"an old copy\n",
             "projects/vtrux/epri-pt-bus.dbc": b"VERSION \"\"\n",
             "projects/vtrux/vtrux-powertrain-experimental.dbc": b"VERSION \"diag\"\n",
             "projects/vtrux/notes/artifacts/gen-inhibit/runs/fix/a.json": b"{}\n",
             "projects/vtrux/notes/artifacts/gen-inhibit/runs/fix/b.txt": b"b\n",
             "projects/vtrux/notes/artifacts/gen-inhibit/runs/fix/secret.pcapng": b"NOT-TO-BE-READ\n",
             "projects/vtrux/notes/artifacts/gen-inhibit/x2_jammer/builds/abc/app.bin": b"\x00jam",
             LOGS_REL + "/unpinned.log": b"x\n",
             "firmware/bench-holder.md": b"lock\n"}
    for rel, b in files.items():
        with open(os.path.normpath(os.path.join(root, rel)), "wb") as fh:
            fh.write(b)
    return root


def write_pins(gp, root):
    sha = lambda rel: hashlib.sha256(open(os.path.join(root, rel), "rb").read()).hexdigest()   # noqa: E731
    G = "projects/vtrux/notes/artifacts/gen-inhibit"
    tree = G + "/runs/fix/"
    pins = {"projects/vtrux/logs/cap.log": sha(LOGS_REL + "/cap.log"),     # the old key (2026-12-18)
            "projects/vtrux/epri-pt-bus.dbc": sha("projects/vtrux/epri-pt-bus.dbc"),
            "projects/vtrux/vtrux-powertrain-experimental.dbc": sha("projects/vtrux/vtrux-powertrain-experimental.dbc"),
            G + "/x2_jammer/builds/abc/app.bin": sha(G + "/x2_jammer/builds/abc/app.bin"),
            tree: {"sha256": gp.tree_digest(os.path.join(root, tree), {"secret.pcapng"}), "exclude": ["secret.pcapng"]}}
    p = os.path.join(os.path.dirname(root), "pins.json")
    with open(p, "w", encoding="utf-8") as fh:
        json.dump({"files": pins}, fh)
    return p


def retired_usage(top, retired):
    """[(file name, line number, setting)]: lines under top, test_gi_paths*.py aside (they
    plant them), that assign a retired setting (NAME=...), as a usage line would."""
    rx = re.compile(r"\b(%s)=" % "|".join(sorted(retired)))
    out = []
    for d, dirs, files in os.walk(top):
        dirs[:] = [x for x in dirs if x not in ("__pycache__", ".pio")]
        for n in sorted(files):
            if not n.endswith((".py", ".sh", ".ps1", ".md", ".ini", ".json")) or n.startswith("test_gi_paths"):
                continue
            with open(os.path.join(d, n), encoding="utf-8", errors="replace") as fh:
                for k, ln in enumerate(fh, 1):
                    for m in rx.finditer(ln):
                        out.append((n, k, m.group(1)))
    return out


OLD_CLONE = "wican-fw-vtrux" + "-tester"    # built from parts, so this file does not name it


def old_clone_names(top):
    """[(file name, line number)]: lines under top, test_gi_paths*.py aside, naming the retired
    tester clone, in a path string or as a path part."""
    out = []
    for d, dirs, files in os.walk(top):
        dirs[:] = [x for x in dirs if x not in ("__pycache__", ".pio")]
        for n in sorted(files):
            if not n.endswith((".py", ".sh", ".ps1", ".md", ".ini", ".json")) or n.startswith("test_gi_paths"):
                continue
            with open(os.path.join(d, n), encoding="utf-8", errors="replace") as fh:
                out += [(n, k) for k, ln in enumerate(fh, 1) if OLD_CLONE in ln]
    return out


def autoarm_ota(path=None):
    """GI_OTA as autoarm_boot_to_live.py computes it, read from its source (importing it
    would need the bench), with HERE as this folder (bench_flash.py's BENCH_FLASH until port
    step 4 item 2, 2026-11-25: the OTA is gi_ota.py's, the pinned core's flasher). path: another
    source to read, for the control."""
    here = os.path.dirname(os.path.abspath(__file__))
    with open(path or os.path.join(here, "autoarm_boot_to_live.py"), encoding="utf-8") as fh:
        src = fh.read()
    m = re.search(r"^GI_OTA = (.+)$", src, re.M)
    try:
        return eval(m.group(1), {"os": os, "gi_paths": gi_paths, "HERE": here}) if m else None
    except SyntaxError:         # an expression over more than one line: not this repo's form
        return None


def autoarm_names_bench_flash(path=None):
    """Whether autoarm_boot_to_live.py's code still names bench_flash.py (comments aside).
    path: another source to read, for the control."""
    with open(path or os.path.join(os.path.dirname(os.path.abspath(__file__)), "autoarm_boot_to_live.py"),
              encoding="utf-8") as fh:
        code = [ln.split("#")[0] for ln in fh if not ln.lstrip().startswith("#")]
    return any("bench_flash.py\"" in ln or "bench_flash.py'" in ln or "BENCH_FLASH" in ln for ln in code)


def main():
    work = gi_paths.scratch("gi-paths")
    gi_paths.remove_tree(work)
    os.makedirs(work)
    base_env = {k: v for k, v in os.environ.items()
                if k not in ("REVERSE_IT_DIR", "GI_FW_TOOLS", "GEN_INHIBIT_REPO", "VTRUX_DATA", "REVERSE_IT_ROOT")}
    root = fake_root(work)

    print("=== REVERSE_IT_DIR ===")
    gp, err = load(base_env)
    check("imports with no setting (every function resolves when called)", lambda: gp is not None, err)
    os.environ.pop("REVERSE_IT_DIR", None)
    check("unset is refused, naming it", lambda: raises(gp.reverse_it_dir, "REVERSE_IT_DIR is not set"))
    os.environ["REVERSE_IT_DIR"] = "  "
    check("empty is refused", lambda: raises(gp.reverse_it_dir, "REVERSE_IT_DIR is not set"))
    os.environ["REVERSE_IT_DIR"] = work
    check("a folder without canre/ and projects/ is refused", lambda: raises(gp.reverse_it_dir, "does not hold"))
    os.environ["REVERSE_IT_DIR"] = root
    check("a real root resolves", lambda: os.path.samefile(gp.reverse_it_dir(), root), gp.reverse_it_dir())
    G = os.path.join(root, "projects", "vtrux", "notes", "artifacts", "gen-inhibit")
    check("runs() is SeaDrive's runs/", lambda: os.path.normcase(gp.runs()) == os.path.normcase(os.path.join(G, "runs")),
          gp.runs())
    check("runs(x) joins under it", lambda: os.path.normcase(gp.runs("a", "b")) ==
          os.path.normcase(os.path.join(G, "runs", "a", "b")))
    check("data_dir() is the SeaDrive half", lambda: os.path.normcase(gp.data_dir()) == os.path.normcase(G))
    check("bench_holder() is firmware/bench-holder.md",
          lambda: os.path.normcase(gp.bench_holder()) == os.path.normcase(os.path.join(root, "firmware", "bench-holder.md")))
    check("bench_log() is firmware/bench-log.jsonl",
          lambda: os.path.normcase(gp.bench_log()) == os.path.normcase(os.path.join(root, "firmware", "bench-log.jsonl")))
    # Each data path is under the reverse-it root, so none lands elsewhere in the repo.
    # (The fake root is in the worktree's scratch/ since 2026-10-24, not the temp folder,
    # so "not under the repo" no longer says it.)
    check("x2_test_images() is projects/vtrux/notes/artifacts/x2_test_images (2026-11-13)",
          lambda: os.path.normcase(gp.x2_test_images("jammer")) == os.path.normcase(os.path.join(
              root, "projects", "vtrux", "notes", "artifacts", "x2_test_images", "jammer")), gp.x2_test_images())
    data = [gp.runs(), gp.data_dir(), gp.bench_holder(), gp.bench_log(), gp.jammer_builds(), gp.project("projects"),
            gp.x2_test_images()]
    check("no data path lands in the repo: each is under the reverse-it root",
          lambda: all(os.path.normcase(p).startswith(os.path.normcase(root) + os.sep) for p in data), data)
    check("project_root holds tools/bench/gi_paths.py",
          lambda: os.path.isfile(os.path.join(gp.project_root(), "tools", "bench", "gi_paths.py")))
    check("project_root is the folder named gen-inhibit (port step 0d)",
          lambda: os.path.basename(gp.project_root()) == "gen-inhibit", gp.project_root())
    check("firmware_root is the project folder's firmware/",
          lambda: gp.firmware_root() == os.path.join(gp.project_root(), "firmware"), gp.firmware_root())
    check("repo_root is the project folder's parent",
          lambda: os.path.normcase(gp.repo_root()) == os.path.normcase(os.path.dirname(gp.project_root())),
          gp.repo_root())
    # old_path: a project path as it was before port step 0d (repo-relative)
    for new, old in (("firmware/main/gen_inhibit.c", "main/gen_inhibit.c"), ("firmware", ""),
                     ("firmware/vtrux_checks.json", "vtrux_checks.json"), ("vtrux_tools.py", "tools/vtrux_tools.py"),
                     ("tools/bench/gi_diag.py", "tools/gen_inhibit/bench/gi_diag.py"), ("tools", "tools/gen_inhibit"),
                     ("test/gen_inhibit_host/golden", "test/gen_inhibit_host/golden"), ("README.md", None),
                     ("toolsx/a.py", None)):
        check("old_path(%r) is %r" % (new, old), lambda new=new, old=old: gp.old_path(new) == old, gp.old_path(new))
    # path_at, in this repo's git: e7263bb is before the move; HEAD has at least the tester's
    # half of it (tools/, test/ and vtrux_checks.json under gen-inhibit/), and the merge all of it
    for rev, rel, want in (("e7263bb", "test/gen_inhibit_host/golden", "test/gen_inhibit_host/golden"),
                           ("e7263bb", "tools/bench/gi_diag.py", "tools/gen_inhibit/bench/gi_diag.py"),
                           ("e7263bb", "firmware/main/gen_inhibit.c", "main/gen_inhibit.c"),
                           ("e7263bb", "firmware/vtrux_checks.json", "vtrux_checks.json"),
                           ("HEAD", "test/gen_inhibit_host/golden", "gen-inhibit/test/gen_inhibit_host/golden"),
                           ("HEAD", "tools/bench/gi_diag.py", "gen-inhibit/tools/bench/gi_diag.py"),
                           ("HEAD", "firmware/vtrux_checks.json", "gen-inhibit/firmware/vtrux_checks.json"),
                           ("HEAD", "no/such/path", "gen-inhibit/no/such/path"),
                           ("HEAD", "test/no_such_file", "gen-inhibit/test/no_such_file")):
        check("path_at(%s, %r) is %r" % (rev, rel, want),
              lambda rev=rev, rel=rel, want=want: gp.path_at(rev, rel) == want, gp.path_at(rev, rel))
    # a planted repo whose one commit has a path in both places: the moved one wins
    pr = os.path.join(work, "both")
    for f in ("gen-inhibit/test/x.txt", "test/x.txt", "main/m.c"):
        os.makedirs(os.path.dirname(os.path.join(pr, f)), exist_ok=True)
        open(os.path.join(pr, f), "w").write(f)
    for args in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "x"]):
        subprocess.run(["git", "-C", pr] + args, check=True, capture_output=True)
    check("path_at: a path in both places is the moved one",
          lambda: gp.path_at("HEAD", "test/x.txt", pr) == "gen-inhibit/test/x.txt", gp.path_at("HEAD", "test/x.txt", pr))
    check("path_at: a path only in its old place is the old one",
          lambda: gp.path_at("HEAD", "firmware/main/m.c", pr) == "main/m.c", gp.path_at("HEAD", "firmware/main/m.c", pr))
    check("fw_tools holds suite_gen_inhibit.py",
          lambda: os.path.isfile(os.path.join(gp.fw_tools(), "suite_gen_inhibit.py")))
    sys.path[:] = [p for p in sys.path if os.path.normcase(p) != os.path.normcase(root)]
    sys.path.insert(0, root)            # the old way's root first: the pin must still win
    import canre_pin
    got = gp.use_canre()
    mod = sys.modules.get("canre")
    check("use_canre loads the pinned canre: canre_pin's folder, first on sys.path",
          lambda: got == canre_pin.folder() and sys.path[0] == got and mod is not None
          and os.path.normcase(mod.__file__).startswith(os.path.normcase(got) + os.sep),
          (got, getattr(mod, "__file__", None)))
    sys.path[:] = [p for p in sys.path if os.path.normcase(p) != os.path.normcase(root)]
    gp.use_canre()
    check("use_canre does not put the reverse-it root on sys.path", lambda: root not in sys.path)

    print("\n=== scratch folders (harness-defects row, 2026-10-24) ===")
    wt = os.path.join(work, "wt")
    tool = os.path.join(wt, "a", "b", "tool.py")
    os.makedirs(os.path.dirname(tool))
    with open(os.path.join(wt, ".git"), "w") as fh:
        fh.write("gitdir: elsewhere\n")      # a worktree's .git is a file
    check("worktree_of walks up to the nearest .git", lambda: os.path.samefile(gp.worktree_of(tool), wt))
    check("a path with no .git above it is refused",
          lambda: raises(lambda: gp.worktree_of(os.path.abspath(os.sep)), "no git worktree"))
    s1 = gp.scratch("t", start=tool)
    # The folder name is shared/bench scratch.make's <name>-<pid>-<hex6> since port step 4 item 3.
    check("scratch is <worktree>/scratch/gen-inhibit-tests/<name>/<time>-<pid>-<hex6>, and made",
          lambda: os.path.isdir(s1) and os.path.normcase(os.path.dirname(s1)) == os.path.normcase(
              os.path.join(wt, "scratch", "gen-inhibit-tests", "t"))
          and re.fullmatch(r"\d{8}T\d{6}-%d-[0-9a-f]{6}" % os.getpid(), os.path.basename(s1)), s1)
    check("scratch without run is the name's own folder",
          lambda: os.path.normcase(gp.scratch("t", run=False, start=tool))
          == os.path.normcase(os.path.join(wt, "scratch", "gen-inhibit-tests", "t")))
    child = subprocess.run([sys.executable, "-B", "-c", "import os, sys; sys.path.insert(0, sys.argv[1]); import gi_paths; "
                            "d = gi_paths.scratch('t', start=sys.argv[2]); print(d, os.path.isdir(d))", SRC_DIR, tool],
                           capture_output=True, text=True, env=base_env)
    cd, _, made = child.stdout.strip().rpartition(" ")
    check("another run (process) gets another folder (made while it runs; removed when it ends, test_gi_scratch.py)",
          lambda: child.returncode == 0 and made == "True"
          and os.path.normcase(cd) != os.path.normcase(s1), (child.stdout, child.stderr[-200:]))
    own = gp.scratch("t", run=False)
    check("by default, the worktree that holds gi_paths.py itself, never the system temp folder",
          lambda: os.path.normcase(own) == os.path.normcase(os.path.join(gp.worktree_of(gp.HERE), "scratch",
                                                                         "gen-inhibit-tests", "t"))
          and not os.path.normcase(own).startswith(os.path.normcase(os.environ.get("TEMP") or "/tmp")), own)

    print("\n=== tshark (2026-11-12) ===")
    on_path = lambda name: "/usr/bin/" + name
    nowhere = lambda name: None
    check("tshark: GI_TSHARK first, on Linux", lambda: gp.tshark({"GI_TSHARK": "/x/tshark"}, "linux", on_path) == "/x/tshark")
    check("tshark: GI_TSHARK first, on Windows", lambda: gp.tshark({"GI_TSHARK": "/x/tshark"}, "win32", on_path) == "/x/tshark")
    check("tshark: Wireshark's folder on Windows", lambda: gp.tshark({}, "win32", on_path) == gp.TSHARK_WINDOWS)
    check("tshark: PATH's on Linux", lambda: gp.tshark({}, "linux", on_path) == "/usr/bin/tshark")
    check("tshark: the bare name on Linux with none on PATH (its run then fails)",
          lambda: gp.tshark({}, "linux", nowhere) == "tshark")
    check("tshark: an empty GI_TSHARK is not set", lambda: gp.tshark({"GI_TSHARK": ""}, "linux", on_path) == "/usr/bin/tshark")

    print("\n=== retired settings ===")
    for k in ("GI_FW_TOOLS", "GEN_INHIBIT_REPO", "VTRUX_DATA", "REVERSE_IT_ROOT"):
        check("check_retired refuses %s" % k, lambda: raises(lambda: gp.check_retired({k: "x"}), k))
        m, e = load(dict(base_env, **{k: "somewhere"}))
        check("import refuses %s" % k, lambda: m is None and k in str(e), e)
    check("check_retired passes with none set", lambda: gp.check_retired({"PATH": "x"}) is None)
    check("an empty retired value is not 'set'", lambda: gp.check_retired({"GI_FW_TOOLS": ""}) is None)
    # No usage line or docstring tells a reader to set a retired setting, which the tool
    # would then refuse (harness-defects row, 2026-10-24). baseline_host_run.sh exports
    # GEN_INHIBIT_REPO on the host, for the host suite there, not for these tools.
    tools = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    allowed = {("baseline_host_run.sh", "GEN_INHIBIT_REPO"), ("test_baseline_host_run.py", "GEN_INHIBIT_REPO")}
    hits = [h for h in retired_usage(tools, gp.RETIRED) if (h[0], h[2]) not in allowed]
    check("no file under gen-inhibit/tools sets a retired setting in a usage line", lambda: not hits, hits[:5])
    with open(os.path.join(root, "usage.py"), "w", encoding="utf-8") as fh:
        fh.write('"""\n    GI_FW_TOOLS=<firmware repo>/gen-inhibit/tools py -3.14 x.py\n"""\n')
    check("control: such a usage line is found",
          lambda: [h[0] for h in retired_usage(root, gp.RETIRED)] == ["usage.py"])
    os.remove(os.path.join(root, "usage.py"))
    # Nor names the retired tester clone as a default (home-paths ruling B; gen-inhibit
    # reviewer, 2026-10-24): every tool's default is this repo (gi_paths' roots).
    hits = old_clone_names(tools)
    check("no file under gen-inhibit/tools names the retired tester clone", lambda: not hits, hits[:5])
    with open(os.path.join(root, "flash.py"), "w", encoding="utf-8") as fh:
        fh.write('X = os.path.join(os.path.expanduser("~"), "Git", "%s", "tools")\n' % OLD_CLONE)
    check("control: such a default is found", lambda: [h[0] for h in old_clone_names(root)] == ["flash.py"])
    os.remove(os.path.join(root, "flash.py"))
    here = os.path.dirname(os.path.abspath(__file__))
    check("autoarm_boot_to_live's OTA is this repo's gi_ota.py, and exists",
          lambda: autoarm_ota() == os.path.join(here, "gi_ota.py")
          and os.path.isfile(autoarm_ota()), autoarm_ota())
    check("autoarm_boot_to_live no longer runs bench_flash.py", lambda: not autoarm_names_bench_flash())
    old_src = os.path.join(root, "autoarm_old.py")
    with open(old_src, "w", encoding="utf-8") as fh:
        fh.write('BENCH_FLASH = os.path.join(gi_paths.fw_tools(), "bench_flash.py")\n'
                 '        r = subprocess.run([sys.executable, BENCH_FLASH, "--bin", a.bin, "--flash"],\n')
    check("control: the old autoarm source (bench_flash.py) fails both checks",
          lambda: autoarm_ota(old_src) is None and autoarm_names_bench_flash(old_src))
    os.remove(old_src)

    print("\n=== pins ===")
    # The checks are shared/bench's vtrux_bench/pins.py since tag 2026.12.04.2 (group (b)
    # item 11), taken from the pinned checkout gi_core_pin checks; with REVERSE_IT_DIR unset
    # it is not loaded at all, and outside a git worktree it is refused.
    saved_in_wt, saved_pins = gp.IN_WORKTREE, list(gp._PINS)
    del gp._PINS[:]
    gp.IN_WORKTREE = False
    os.environ.pop("REVERSE_IT_DIR", None)
    check("REVERSE_IT_DIR unset: verify passes a path without loading the shared module (a copy with no git)",
          lambda: _error(lambda: gp.verify(__file__)) is None and gp.verify(__file__) == __file__ and not gp._PINS,
          _error(lambda: gp.verify(__file__)))
    os.environ["REVERSE_IT_DIR"] = root
    check("outside a git worktree a pin check is refused, as a PathsError",
          lambda: raises(lambda: gp.load_pins(), "no git worktree")
          and raises(lambda: gp.pinned_tree(os.path.join(G, "runs", "fix")), "no git worktree")
          and isinstance(_error(lambda: gp.load_pins()), gp.PathsError))
    gp.IN_WORKTREE = saved_in_wt
    gp._PINS[:] = saved_pins
    import gi_core_pin
    P = gp.pins_core()
    check("the pin checks are the pinned checkout's vtrux_bench/pins.py",
          lambda: os.path.normcase(os.path.abspath(P.__file__)) == os.path.normcase(os.path.join(
              gi_core_pin.check()["folder"], "vtrux_bench", "pins.py")), P.__file__)
    pins = write_pins(gp, root)
    gp.PINS_FILE = pins
    P._checked.clear()
    logs = os.path.normpath(os.path.join(root, LOGS_REL))
    cap = os.path.join(logs, "cap.log")
    check("sha256_file is the sha256 of the file's bytes",
          lambda: gp.sha256_file(cap) == hashlib.sha256(open(cap, "rb").read()).hexdigest())
    check("load_pins reads PINS_FILE", lambda: "projects/vtrux/logs/cap.log" in gp.load_pins(), sorted(gp.load_pins())[:3])
    # the CAN logs (reverse-it's log move, group B2; the gen-inhibit reviewer, 2026-12-18)
    check("can_logs_dir is $REVERSE_IT_DIR/../../CANLogs/VtruxLogs", lambda: gp.can_logs_dir() == logs,
          _error(lambda: gp.can_logs_dir()) or gp.can_logs_dir())
    check("a pinned capture that matches passes, from ../../CANLogs/VtruxLogs/ only (not the old copy in "
          "projects/vtrux/logs/)", lambda: _error(lambda: gp.capture("cap.log")) is None and gp.capture("cap.log") == cap,
          _error(lambda: gp.capture("cap.log")))
    check("a capture named with a folder is refused, as a PathsError naming the base name",
          lambda: all(raises(lambda n=n: gp.capture(n), "base name") for n in ("sub/cap.log", "../cap.log", "..", ""))
          and isinstance(_error(lambda: gp.capture("sub/cap.log")), gp.PathsError))
    pin_out = subprocess.run([sys.executable, "-B", os.path.join(SRC_DIR, "gi_paths.py"), "--pin",
                              "projects/vtrux/logs/cap.log"], capture_output=True, text=True,
                             env=dict(os.environ, REVERSE_IT_DIR=root))
    want_sha = hashlib.sha256(open(cap, "rb").read()).hexdigest()
    check("--pin projects/vtrux/logs/cap.log hashes the file in ../../CANLogs/VtruxLogs/, under the old key",
          lambda: pin_out.returncode == 0 and json.loads(pin_out.stdout) == {"projects/vtrux/logs/cap.log": want_sha},
          (pin_out.returncode, (pin_out.stdout + pin_out.stderr)[-300:]))
    check("a pinned DBC that matches passes", lambda: gp.vehicle_dbc("epri-pt-bus.dbc") and gp.vehicle_dbc("vtrux-powertrain-experimental.dbc"))
    check("a pinned jammer build that matches passes", lambda: gp.jammer_builds("abc", "app.bin"))
    check("an unpinned file passes unchanged", lambda: gp.verify(os.path.join(logs, "unpinned.log")))
    check("a path outside the root passes unchanged", lambda: gp.verify(__file__) == __file__)
    with open(cap, "ab") as fh:
        fh.write(b"one more line\n")
    check("a changed pinned capture is refused, naming it", lambda: raises(lambda: gp.capture("cap.log"),
                                                                           "projects/vtrux/logs/cap.log"))
    check("... and so is the same file given to verify() by its path (the CAN logs are outside the root)",
          lambda: raises(lambda: gp.verify(cap), "pinned as projects/vtrux/logs/cap.log")
          and isinstance(_error(lambda: gp.verify(cap)), gp.PathsError))
    # under the root (a capture was the root's own case until the log move, 2026-12-18)
    dbc = os.path.join(root, "projects", "vtrux", "epri-pt-bus.dbc")
    dbc_bytes = open(dbc, "rb").read()
    with open(dbc, "ab") as fh:
        fh.write(b"one more line\n")
    check("a changed pinned file under the root (a vehicle DBC) is refused, as a PathsError naming it and the pins file",
          lambda: raises(lambda: gp.vehicle_dbc("epri-pt-bus.dbc"), "projects/vtrux/epri-pt-bus.dbc")
          and isinstance(_error(lambda: gp.vehicle_dbc("epri-pt-bus.dbc")), gp.PathsError)
          and "(pins.json)" in str(_error(lambda: gp.vehicle_dbc("epri-pt-bus.dbc"))),
          _error(lambda: gp.vehicle_dbc("epri-pt-bus.dbc")))
    with open(dbc, "wb") as fh:
        fh.write(dbc_bytes)
    check("... as a PathsError naming the pins file", lambda: isinstance(_error(lambda: gp.capture("cap.log")), gp.PathsError)
          and "(pins.json)" in str(_error(lambda: gp.capture("cap.log"))), _error(lambda: gp.capture("cap.log")))
    other_case = os.path.join(root, "projects", "VTRUX", "logs", "Cap.log")
    if os.path.normcase("A") == os.path.normcase("a"):
        check("... and spelt in another case, still refused", lambda: raises(lambda: gp.verify(other_case), "pinned"))
    tree = os.path.join(G, "runs", "fix")
    opened = []
    real_sha = P.sha256_file        # the shared tree_digest's, which pinned_tree runs

    def spy(p):
        opened.append(os.path.basename(p))
        return real_sha(p)
    P.sha256_file = spy
    check("a pinned folder that matches passes",
          lambda: _error(lambda: gp.pinned_tree(tree)) is None and gp.pinned_tree(tree) == tree,
          _error(lambda: gp.pinned_tree(tree)))
    check("... and its excluded file was never opened", lambda: "secret.pcapng" not in opened and opened, opened)
    with open(os.path.join(tree, "secret.pcapng"), "ab") as fh:
        fh.write(b"changed")
    check("a change to an excluded file is not refused", lambda: gp.pinned_tree(tree) == tree)
    with open(os.path.join(tree, "b.txt"), "ab") as fh:
        fh.write(b"changed")
    check("a changed file in a pinned folder is refused", lambda: raises(lambda: gp.pinned_tree(tree), "changed"))
    check("... as a PathsError", lambda: isinstance(_error(lambda: gp.pinned_tree(tree)), gp.PathsError),
          _error(lambda: gp.pinned_tree(tree)))
    with open(os.path.join(tree, "b.txt"), "wb") as fh:
        fh.write(b"b\n")
    check("... restored, it passes again", lambda: gp.pinned_tree(tree) == tree)
    os.rename(os.path.join(tree, "b.txt"), os.path.join(tree, "c.txt"))
    check("a renamed file in a pinned folder is refused", lambda: raises(lambda: gp.pinned_tree(tree), "changed"))
    os.rename(os.path.join(tree, "c.txt"), os.path.join(tree, "b.txt"))
    with open(os.path.join(tree, "added.json"), "wb") as fh:
        fh.write(b"{}")
    check("an added file in a pinned folder is refused", lambda: raises(lambda: gp.pinned_tree(tree), "changed"))
    os.remove(os.path.join(tree, "added.json"))
    os.remove(os.path.join(tree, "a.json"))
    check("a removed file in a pinned folder is refused", lambda: raises(lambda: gp.pinned_tree(tree), "changed"))
    P.sha256_file = real_sha
    check("a folder with no pin is refused", lambda: raises(lambda: gp.pinned_tree(os.path.join(G, "runs")), "no tree pin"))
    check("a folder outside the root has no pin: refused", lambda: raises(lambda: gp.pinned_tree(work), "no tree pin"))

    if "--real" in sys.argv:
        print("\n=== the real pins.json holds today ===")
        gp2, err = load(dict(base_env, REVERSE_IT_DIR=os.environ.get("REAL_REVERSE_IT_DIR", "")))
        os.environ["REVERSE_IT_DIR"] = os.environ.get("REAL_REVERSE_IT_DIR", "")
        real = json.load(open(os.path.join(SRC_DIR, "pins.json"), encoding="utf-8"))["files"]
        for rel, pin in sorted(real.items()):
            p = gp2.project(rel)
            if rel.endswith("/"):
                check("pin holds: %s" % rel, lambda: gp2.pinned_tree(p) == p)
            else:
                check("pin holds: %s" % rel, lambda: gp2.verify(p) == p)

    gi_paths.remove_tree(work)
    print("\nFAIL: %d check(s) failed" % len(FAILS) if FAILS else "\nPASS")
    return 1 if FAILS else 0


if __name__ == "__main__":
    if "--real" in sys.argv and not os.environ.get("REAL_REVERSE_IT_DIR"):
        os.environ["REAL_REVERSE_IT_DIR"] = os.environ.get("REVERSE_IT_DIR", "")
    sys.exit(main())
