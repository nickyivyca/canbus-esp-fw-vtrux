#!/usr/bin/env python3
"""Tests canre_pin.py: the harness's canre is the commit pins.json pins, or it is refused.

Gen-inhibit tester, 2026-10-26 (the canre-pin step); 2026-12-04, canre_pin.py onto the
pinned shared/tools' vtrux_pins.canre (the gen-inhibit reviewer's batch of 2026-12-03,
group (b) item 3). R35's checks are now shared/tools' code, tested by shared/tools' own
tests. This test checks that the front end reaches them, at the pin, and passes their
refusals on. Stand-in installs are made in this run's scratch/ folder, laid out as pip
lays one out (canre/, a canre-<version>.dist-info with METADATA, direct_url.json and a
RECORD of sha256s), so no network is needed:

  1. pin(): the committed entry is the reviewer's (repo, 0.1.0, ffbe0291...); a pins file
     with no canre entry, or a commit that is short or not lower-case hex, is refused.
  2. verify(): a stand-in install of the pin passes; refused are a missing folder (the
     refusal names this file's install command, canre_pin.py), another commit, another
     repo, a vcs other than git, no direct_url.json, an editable install, another
     version, two dist-infos, a file changed after the install, a file added to canre/, a
     listed file removed, and no canre/__init__.py. A __pycache__ in canre/ is not refused.
  3. use(d), each in a fresh interpreter (d is taken as CANRE_DIR): canre and
     canre.parsers load from the install, which is first on sys.path; a canre folder
     earlier on sys.path but not imported does not win; a canre already imported from it
     is refused; an install that fails verify() is refused.
  4. install(pins), with a stand-in pip in vtrux_pins.canre.PIP and the pins file in a
     planted worktree: into <worktree>/scratch/canre/<commit> with --no-deps --target and
     the pinned git URL, no partial folder left; a second call installs nothing; a pip
     that installs another commit, or fails, leaves no folder and no partial; a folder
     there already that fails the checks is refused, not replaced, and pip is not run.
  5. home(): a worktree's .git (a file) is found by walking up; with no .git anywhere it
     is the project folder, two above this folder.
  6. Every .py in the project folder (firmware/ aside) that imports canre also calls
     canre_pin.use or gi_paths.use_canre, and there are at least the eight known ones.
     Control: a planted file importing canre without either is flagged; with one, not.
  7. The real install of the pin in this worktree passes verify() (canre_pin.py install
     makes it; the tools that parse captures need it).
  8. In this worktree, each in a fresh interpreter: vtrux_pins.canre is loaded from the
     shared/tools folder gi_core_pin checks, and sys.path is as it was; a vtrux_pins
     imported earlier from another folder is refused; one can_tools_pin.py loaded from the
     checked folder is kept.
  9. stage(): dest/vtrux_pins/ is the checked shared/tools' vtrux_pins, file for file, and
     its record names the pin (gi_core_pin's tag and commit) and every file's sha256;
     stage with --at HEAD gives the same; a dest that holds vtrux_pins already is refused.
     --at, in a planted repo: a pin whose tag marks another commit is refused; a commit
     with no shared_pins.json is refused; control: a tag that marks the pin's commit
     stages that commit's files.
 10. With no git (stood in for: IN_WORKTREE, HERE, and vtrux_pins' worktree lookup), each
     in a fresh interpreter: vtrux_pins is loaded from the staged copy; refused are a
     staged file changed, a file added, a file missing, and no record (naming canre_pin.py
     stage); a __pycache__ in it is not refused. use() takes canre from CANRE_DIR, and is
     refused naming CANRE_DIR when it is unset; install() is refused.

    python3.13 -B gen-inhibit/tools/bench/test_canre_pin.py
    python3.13 -B gen-inhibit/tools/bench/test_canre_pin.py --mutants

--mutants runs the test on copies of canre_pin.py with one edit each (CANRE_PIN_DIR
names the copy's folder, with pins.json beside it). The unmutated copy runs first, as the
control: if it fails a check, no kill counts.
"""
import ast
import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import gi_paths  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SRC_DIR = os.environ.get("CANRE_PIN_DIR") or HERE
sys.path.insert(0, SRC_DIR)
import canre_pin  # noqa: E402

REPO = "https://github.com/nickyivyca/canbus-reveng-vtrux-coda"
COMMIT = "ffbe0291f7b817360f03f1082e07240804cf6084"
OTHER = "0123456789abcdef0123456789abcdef01234567"
FAILS = []


def check(name, ok, detail=""):
    print("  %-4s %-72s %s" % ("ok" if ok else "FAIL", name, "" if ok else repr(detail)[:220]))
    if not ok:
        FAILS.append(name)


def refused(fn, *args, has="", **kw):
    """The refusal's text if fn raises CanrePinError (containing has), else None; any other
    exception is not a refusal either (it is None), so a mutant that crashes is a FAIL."""
    try:
        fn(*args, **kw)
    except canre_pin.CanrePinError as e:
        return str(e) if has in str(e) else None
    except Exception:       # noqa: BLE001
        return None
    return None


def attempt(fn, *args, **kw):
    """fn's result, or "refused: ..." / "error: ..." for what it raised."""
    try:
        return fn(*args, **kw)
    except canre_pin.CanrePinError as e:
        return "refused: %s" % e
    except Exception as e:  # noqa: BLE001
        return "error: %s: %s" % (type(e).__name__, e)


def b64(data):
    return base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()


def make_install(d, commit=COMMIT, repo=REPO, version="0.1.0", vcs="git", du="vcs", mark="pinned"):
    """A stand-in of what pip --target leaves: canre/ (whose MARK is mark) and its dist-info."""
    files = {"canre/__init__.py": "MARK = %r\n" % mark,
             "canre/parsers/__init__.py": "def parse_file(path):\n    return iter(())\n"}
    info = "canre-%s.dist-info" % version
    files[info + "/METADATA"] = "Metadata-Version: 2.1\nName: canre\nVersion: %s\n\nbody\n" % version
    files[info + "/INSTALLER"] = "pip\n"
    if du == "vcs":
        files[info + "/direct_url.json"] = json.dumps({"url": repo, "vcs_info": {"commit_id": commit, "vcs": vcs}})
    elif du == "editable":
        files[info + "/direct_url.json"] = json.dumps({"url": "file:///src/canre", "dir_info": {"editable": True}})
    rows = []
    for rel, text in files.items():
        p = os.path.join(d, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        rows.append("%s,sha256=%s,%d" % (rel, b64(text.encode()), len(text.encode())))
    rows.append(info + "/RECORD,,")
    with open(os.path.join(d, info, "RECORD"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(rows) + "\n")
    return d


FAKE_PIP = r'''
import json, os, sys
sys.path.insert(0, os.environ["TEST_DIR"])
import test_canre_pin as T
a = sys.argv[1:]
with open(os.environ["PIP_LOG"], "a") as fh:
    fh.write(json.dumps(a) + "\n")
if os.environ.get("PIP_EXIT"):
    os.makedirs(a[a.index("--target") + 1], exist_ok=True)
    sys.exit(int(os.environ["PIP_EXIT"]))
commit = os.environ.get("PIP_COMMIT") or a[-1].rsplit("@", 1)[1]
T.make_install(a[a.index("--target") + 1], commit=commit)
'''

# In a child: canre_pin with no git, stood in for. NOGIT_HERE is the folder taken as the
# copy's tools/bench (its staged vtrux_pins and record); vtrux_pins' own worktree lookup is
# made to find none, since this run's scratch/ is inside a worktree.
NOGIT = ("canre_pin.IN_WORKTREE = False; canre_pin.HERE = sys.argv[2]\n"
         "try:\n    cr = canre_pin.tools()\nexcept canre_pin.CanrePinError as e:\n"
         "    print('REFUSED', e); sys.exit(3)\n"
         "sys.modules['vtrux_pins.pinsfile'].worktree = lambda p, exists=None: None\n")


def child(code, *args, env=None):
    """Run code in a fresh interpreter with canre_pin importable; (exit, output)."""
    e = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "CANRE_DIR")}
    e.update(env or {})
    r = subprocess.run([sys.executable, "-B", "-c", "import os, sys; sys.path.insert(0, sys.argv[1]); import canre_pin\n"
                        + code, SRC_DIR] + list(args), capture_output=True, text=True, timeout=120, env=e)
    return r.returncode, (r.stdout + r.stderr).strip()


def importers(root):
    """[(path, uses the pin)] for each .py under root (firmware/ aside) that imports canre."""
    out = []
    for dp, dns, fns in os.walk(root):
        dns[:] = [x for x in dns if x not in ("firmware", "__pycache__")]
        for f in fns:
            if not f.endswith(".py"):
                continue
            p = os.path.join(dp, f)
            tree = ast.parse(open(p, "rb").read(), p)
            imp = any((isinstance(n, ast.Import) and any(a.name.split(".")[0] == "canre" for a in n.names))
                      or (isinstance(n, ast.ImportFrom) and not n.level and (n.module or "").split(".")[0] == "canre")
                      for n in ast.walk(tree))
            if not imp:
                continue
            calls = {ast.unparse(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
            out.append((p, bool(calls & {"canre_pin.use", "gi_paths.use_canre", "use_canre"})))
    return out


def git(repo, *args):
    return subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                           "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false"] + list(args),
                          capture_output=True, text=True, check=True).stdout.strip()


def tree_files(d):
    """{relative path with /: bytes} under d, __pycache__ aside."""
    out = {}
    for dp, dns, fns in os.walk(d):
        dns[:] = [x for x in dns if x != "__pycache__"]
        for f in fns:
            out[os.path.relpath(os.path.join(dp, f), d).replace(os.sep, "/")] = open(os.path.join(dp, f), "rb").read()
    return out


def stage_at_checks(base):
    """9, --at in a planted repo (canre_pin.HERE moved into it, then put back)."""
    repo = os.path.join(base, "atrepo")
    os.makedirs(os.path.join(repo, "shared", "tools", "vtrux_pins"))
    os.makedirs(os.path.join(repo, "gen-inhibit", "firmware"))
    os.makedirs(os.path.join(repo, "gen-inhibit", "tools", "bench"))
    git(repo, "init", "-q")
    with open(os.path.join(repo, "shared", "tools", "vtrux_pins", "canre.py"), "w", newline="\n") as fh:
        fh.write("MARK = 'at'\n")
    with open(os.path.join(repo, "shared", "tools", "vtrux_pins", "__init__.py"), "w", newline="\n") as fh:
        fh.write("")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "a")
    a = git(repo, "rev-parse", "HEAD")
    git(repo, "tag", "t-good", a)
    pins = os.path.join(repo, "gen-inhibit", "firmware", "shared_pins.json")

    def commit_pin(tag, msg):
        with open(pins, "w", newline="\n") as fh:
            json.dump({"shared/tools": {"tag": tag, "commit": a, "digest": "0" * 64}}, fh)
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", msg)
        return git(repo, "rev-parse", "HEAD")
    good = commit_pin("t-good", "good")
    bad = commit_pin("t-bad", "bad")
    git(repo, "tag", "t-bad", bad)          # the tag marks the pinning commit, not the pin's
    saved = canre_pin.HERE
    canre_pin.HERE = os.path.join(repo, "gen-inhibit", "tools", "bench")
    try:
        e = refused(canre_pin.stage, os.path.join(base, "at_bad"), bad, has="marks")
        check("9 stage --at: a pin whose tag marks another commit is refused, nothing staged",
              e is not None and not os.path.exists(os.path.join(base, "at_bad", "vtrux_pins")), e)
        e = refused(canre_pin.stage, os.path.join(base, "at_none"), a, has="no shared/tools pin")
        check("9 stage --at: a commit with no shared_pins.json is refused", e is not None, e)
        rec = attempt(canre_pin.stage, os.path.join(base, "at_good"), good)
        got = tree_files(os.path.join(base, "at_good", "vtrux_pins"))
        check("9 control: stage --at, the tag marking the pin's commit: that commit's files, its tag and commit",
              isinstance(rec, dict) and rec.get("tag") == "t-good" and rec.get("commit") == a
              and got == {"canre.py": b"MARK = 'at'\n", "__init__.py": b""}, (rec, sorted(got)))
    finally:
        canre_pin.HERE = saved


def checks():
    base = gi_paths.scratch("test_canre_pin")
    try:
        # 1. the pin
        p = attempt(canre_pin.pin)
        check("1 pins.json's canre entry is the reviewer's (repo, 0.1.0, ffbe0291...)",
              p == {"repo": REPO, "version": "0.1.0", "commit": COMMIT}, p)
        if not isinstance(p, dict):     # a refused pin() must fail checks, not crash the run
            p = {"repo": REPO, "version": "0.1.0", "commit": COMMIT}
        for name, entry in (("no canre entry", None), ("a short commit", dict(p, commit=COMMIT[:7])),
                            ("an upper-case commit", dict(p, commit=COMMIT.upper())),
                            ("no repo", {"version": "0.1.0", "commit": COMMIT})):
            f = os.path.join(base, "pins_%s.json" % name.replace(" ", "_"))
            with open(f, "w") as fh:
                json.dump({"files": {}} if entry is None else {"canre": entry}, fh)
            check("1 a pins file with %s is refused" % name, refused(canre_pin.pin, f) is not None)

        # 2. verify
        good = make_install(os.path.join(base, "good"))
        info = attempt(canre_pin.verify, good, p)
        check("2 a stand-in install of the pin passes", info == os.path.join(good, "canre-0.1.0.dist-info"), info)
        e = refused(canre_pin.verify, os.path.join(base, "absent"), p, has="install")
        check("2 a missing folder is refused, naming this file's install command",
              e is not None and "canre_pin.py install" in e, e)
        bad = {
            "another commit": dict(commit=OTHER), "another repo": dict(repo="https://example.org/fork"),
            "a vcs other than git": dict(vcs="hg"), "no direct_url.json": dict(du=None),
            "an editable install": dict(du="editable"), "another version": dict(version="0.2.0"),
        }
        for name, kw in bad.items():
            d = make_install(os.path.join(base, "bad_" + name.replace(" ", "_")), **kw)
            check("2 %s is refused" % name, refused(canre_pin.verify, d, p) is not None)
        d = make_install(os.path.join(base, "two_infos"))
        shutil.copytree(os.path.join(d, "canre-0.1.0.dist-info"), os.path.join(d, "canre-0.0.9.dist-info"))
        check("2 two dist-infos are refused", refused(canre_pin.verify, d, p) is not None)
        d = make_install(os.path.join(base, "changed"))
        with open(os.path.join(d, "canre", "parsers", "__init__.py"), "a") as fh:
            fh.write("# edited\n")
        e = refused(canre_pin.verify, d, p)
        check("2 a file changed after the install is refused, by name", e is not None and "parsers" in e, e)
        d = make_install(os.path.join(base, "added"))
        open(os.path.join(d, "canre", "parsers", "extra.py"), "w").close()
        e = refused(canre_pin.verify, d, p)
        check("2 a file added to canre/ is refused, by name", e is not None and "extra.py" in e, e)
        d = make_install(os.path.join(base, "removed"))
        os.remove(os.path.join(d, "canre", "parsers", "__init__.py"))
        check("2 a listed file removed is refused", refused(canre_pin.verify, d, p) is not None)
        d = make_install(os.path.join(base, "noinit"))
        shutil.rmtree(os.path.join(d, "canre"))
        check("2 no canre/__init__.py is refused", refused(canre_pin.verify, d, p) is not None)
        d = make_install(os.path.join(base, "pycache"))
        os.makedirs(os.path.join(d, "canre", "__pycache__"))
        open(os.path.join(d, "canre", "__pycache__", "x.cpython-314.pyc"), "wb").close()
        check("2 control: a __pycache__ in canre/ is not refused", refused(canre_pin.verify, d, p) is None)

        # 3. use, in fresh interpreters
        shadow = os.path.join(base, "seadrive")
        os.makedirs(os.path.join(shadow, "canre", "parsers"))
        with open(os.path.join(shadow, "canre", "__init__.py"), "w") as fh:
            fh.write("MARK = 'shadow'\n")
        open(os.path.join(shadow, "canre", "parsers", "__init__.py"), "w").close()
        show = ("import canre, canre.parsers\n"
                "print(canre.MARK, sys.path[0] == sys.argv[2], canre.parsers.__file__.startswith(sys.argv[2] + os.sep))\n")
        rc, out = child("canre_pin.use(sys.argv[2])\n" + show, good)
        check("3 use(d): canre and canre.parsers load from d, first on sys.path",
              rc == 0 and out == "pinned True True", (rc, out[-200:]))
        rc, out = child("sys.path.insert(0, sys.argv[3]); canre_pin.use(sys.argv[2])\n" + show, good, shadow)
        check("3 use: a canre folder earlier on sys.path, not yet imported, does not win",
              rc == 0 and out == "pinned True True", (rc, out[-200:]))
        rc, out = child("sys.path.insert(0, sys.argv[3]); import canre; canre_pin.use(sys.argv[2])", good, shadow)
        check("3 use: a canre already imported from elsewhere is refused",
              rc != 0 and "CanrePinError" in out and "already imported" in out, (rc, out[-200:]))
        rc, out = child("canre_pin.use(sys.argv[2])", os.path.join(base, "bad_another_commit"))
        check("3 use: an install that fails the checks is refused", rc != 0 and "CanrePinError" in out, (rc, out[-200:]))

        # 4. install, with a stand-in pip, the pins file in a planted worktree
        wt = os.path.join(base, "wt")
        start = os.path.join(wt, "gen-inhibit", "tools", "bench")
        os.makedirs(start)
        with open(os.path.join(wt, ".git"), "w") as fh:
            fh.write("gitdir: elsewhere\n")
        wt_pins = os.path.join(start, "pins.json")
        shutil.copy(canre_pin.PINS_FILE, wt_pins)
        fake = os.path.join(base, "fake_pip.py")
        with open(fake, "w") as fh:
            fh.write(FAKE_PIP)
        log = os.path.join(base, "pip_log.txt")
        cr = attempt(canre_pin.tools)
        check("4 tools() gives vtrux_pins.canre in this worktree", hasattr(cr, "PIP"), cr)
        if not hasattr(cr, "PIP"):
            cr = type("NoTools", (), {"PIP": None})
        saved_pip, saved_env = cr.PIP, dict(os.environ)
        cr.PIP = [sys.executable, "-B", fake]
        os.environ.update(TEST_DIR=HERE, PIP_LOG=log)
        os.environ.pop("CANRE_DIR", None)

        def calls():
            return [json.loads(l) for l in open(log)] if os.path.exists(log) else []

        def partials():
            par = os.path.join(wt, "scratch", "canre")
            return [x for x in os.listdir(par) if ".partial-" in x] if os.path.isdir(par) else []
        want = os.path.join(wt, "scratch", "canre", COMMIT)
        try:
            got = attempt(canre_pin.install, wt_pins)
            c = calls()
            check("4 install: into <worktree>/scratch/canre/<commit>, installed now, checked",
                  got == (want, True) and refused(canre_pin.verify, want, p) is None, got)
            check("4 install: pip is run once, --no-deps --target <partial> git+<repo>@<commit>",
                  len(c) == 1 and "--no-deps" in c[0] and c[0][-1] == "git+%s@%s" % (REPO, COMMIT)
                  and ".partial-" in c[0][c[0].index("--target") + 1], c)
            check("4 install: no partial folder is left", partials() == [], partials())
            got = attempt(canre_pin.install, wt_pins)
            check("4 install again: nothing installed, pip not run", got == (want, False) and len(calls()) == 1,
                  (got, len(calls())))
            gi_paths.remove_tree(want)
            for name, env in (("installs another commit", {"PIP_COMMIT": OTHER}), ("fails", {"PIP_EXIT": "1"})):
                os.environ.update(env)
                e = refused(canre_pin.install, wt_pins)
                for k in env:
                    del os.environ[k]
                check("4 a pip that %s: refused, no folder, no partial" % name,
                      e is not None and not os.path.exists(want) and partials() == [], (e, partials()))
            gi_paths.remove_tree(want)
            make_install(want, commit=OTHER)
            n = len(calls())
            e = refused(canre_pin.install, wt_pins, has="not replaced")
            check("4 a folder there already that fails the checks: refused, not replaced, pip not run",
                  e is not None and len(calls()) == n
                  and json.load(open(os.path.join(want, "canre-0.1.0.dist-info", "direct_url.json")))
                  ["vcs_info"]["commit_id"] == OTHER, e)
        finally:
            cr.PIP = saved_pip
            os.environ.clear()
            os.environ.update(saved_env)

        # 5. home
        check("5 home: a worktree's .git file is found by walking up",
              os.path.normcase(canre_pin.home(start)) == os.path.normcase(wt), canre_pin.home(start))
        check("5 home: with no .git anywhere, the project folder (two above this folder)",
              canre_pin.home(start, exists=lambda _p: False) == os.path.normpath(os.path.join(start, "..", "..")),
              canre_pin.home(start, exists=lambda _p: False))

        # 6. every importer goes through the pin
        found = importers(gi_paths.project_root())
        names = sorted(os.path.basename(f) for f, _ in found)
        check("6 the canre importers are found (at least the eight known)", len(found) >= 8 and {
            "from_capture.py", "replay_inhibit.py", "bench_link_check.py", "cut_replay_window.py",
            "keyon_replay_prep.py", "lowid_flood_skip_bench.py", "wican_crank_request_bench.py",
            "wican_trip_bench.py"} <= set(names), names)
        check("6 every one of them calls canre_pin.use or gi_paths.use_canre",
              all(ok for _, ok in found), [f for f, ok in found if not ok])
        pl = os.path.join(base, "planted")
        os.makedirs(pl)
        with open(os.path.join(pl, "a.py"), "w") as fh:
            fh.write("def f():\n    from canre.parsers import parse_file\n    return parse_file\n")
        with open(os.path.join(pl, "b.py"), "w") as fh:
            fh.write("import gi_paths\ngi_paths.use_canre()\nimport canre\n")
        got = sorted((os.path.basename(f), ok) for f, ok in importers(pl))
        check("6 control: an import without the pin is flagged, one with it is not",
              got == [("a.py", False), ("b.py", True)], got)

        # 7. the real install
        real = attempt(canre_pin.folder, p)
        info = attempt(canre_pin.verify, real, p)
        check("7 the real install of the pin in this worktree passes the checks",
              isinstance(info, str) and info.startswith(str(real)), (real, info))

        # 8. vtrux_pins in this worktree
        tools_pin = gi_paths.core_pin().check(component="shared/tools")
        rc, out = child("before = list(sys.path); cr = canre_pin.tools()\n"
                        "print(os.path.dirname(os.path.dirname(cr.__file__))); print(sys.path == before)")
        check("8 vtrux_pins.canre comes from the shared/tools folder gi_core_pin checks (%s); sys.path unchanged"
              % tools_pin["tag"], rc == 0 and out.splitlines() == [os.path.normpath(tools_pin["folder"]), "True"],
              (rc, out[-300:]))
        foreign = os.path.join(base, "foreign")
        os.makedirs(os.path.join(foreign, "vtrux_pins"))
        open(os.path.join(foreign, "vtrux_pins", "__init__.py"), "w").close()
        open(os.path.join(foreign, "vtrux_pins", "canre.py"), "w").close()
        rc, out = child("sys.path.insert(0, sys.argv[2]); import vtrux_pins; sys.path.pop(0)\n"
                        "try:\n    canre_pin.pin()\nexcept canre_pin.CanrePinError as e:\n    print('REFUSED', e)",
                        foreign)
        check("8 a vtrux_pins imported earlier from another folder is refused",
              rc == 0 and out.startswith("REFUSED") and "already imported" in out, (rc, out[-300:]))
        rc, out = child("sys.path.insert(0, os.path.dirname(sys.argv[2])); import can_tools_pin; sys.path.pop(0)\n"
                        "can_tools_pin.tools(); print(canre_pin.pin()['commit'])", HERE)
        check("8 control: a vtrux_pins can_tools_pin.py loaded from the checked folder is kept",
              rc == 0 and out == COMMIT, (rc, out[-300:]))

        # 9. stage
        st = os.path.join(base, "staged")
        rec = attempt(canre_pin.stage, st)
        want_files = {k: v for k, v in tree_files(os.path.join(tools_pin["folder"], "vtrux_pins")).items()
                      if not k.endswith(".pyc")}
        got_files = tree_files(os.path.join(st, "vtrux_pins"))
        check("9 stage: dest/vtrux_pins/ is the checked shared/tools' vtrux_pins, file for file",
              got_files == want_files and "canre.py" in got_files, sorted(set(got_files) ^ set(want_files)))
        try:
            on_disk = json.load(open(os.path.join(st, "vtrux_pins.json"), encoding="utf-8"))
        except (OSError, ValueError) as e:
            on_disk = repr(e)
        check("9 stage: its record names the pin (gi_core_pin's tag and commit) and every file's sha256",
              isinstance(rec, dict) and on_disk == rec and rec.get("tag") == tools_pin["tag"]
              and rec.get("commit") == tools_pin["commit"] and rec.get("component") == "shared/tools"
              and rec.get("sha256") == {k: hashlib.sha256(v).hexdigest() for k, v in want_files.items()}, rec)
        st_at = os.path.join(base, "staged_at")
        rec_at = attempt(canre_pin.stage, st_at, "HEAD")
        check("9 stage --at HEAD: the same files and record",
              rec_at == rec and tree_files(os.path.join(st_at, "vtrux_pins")) == got_files, rec_at)
        e = refused(canre_pin.stage, st, has="there already")
        check("9 stage into a dest that holds vtrux_pins already is refused", e is not None, e)
        stage_at_checks(base)

        # 10. no git
        if not os.path.isfile(os.path.join(st, "vtrux_pins.json")):
            check("10 no git: a staged copy to test with (case 9's stage)", False, st)
            return FAILS
        show = "print(os.path.dirname(cr.__file__))"
        rc, out = child(NOGIT + show, st)
        check("10 no git: vtrux_pins is loaded from the staged copy",
              rc == 0 and out == os.path.join(st, "vtrux_pins"), (rc, out[-300:]))
        for name, edit, has in (
                ("a staged file changed", lambda d: open(os.path.join(d, "pinsfile.py"), "a").write("# x\n"),
                 "pinsfile.py"),
                ("a file added to it", lambda d: open(os.path.join(d, "extra.py"), "w").close(), "extra.py"),
                ("a staged file missing", lambda d: os.remove(os.path.join(d, "cli.py")), "cli.py"),
                ("no record", None, "canre_pin.py stage")):
            d = os.path.join(base, "nogit_" + name.replace(" ", "_"))
            shutil.copytree(st, d)
            if edit is None:
                os.remove(os.path.join(d, "vtrux_pins.json"))
            else:
                edit(os.path.join(d, "vtrux_pins"))
            rc, out = child(NOGIT + show, d)
            check("10 no git: %s is refused, naming it" % name,
                  rc == 3 and out.startswith("REFUSED") and has in out, (rc, out[-300:]))
        d = os.path.join(base, "nogit_pycache")
        shutil.copytree(st, d)
        os.makedirs(os.path.join(d, "vtrux_pins", "__pycache__"))
        open(os.path.join(d, "vtrux_pins", "__pycache__", "x.cpython-313.pyc"), "wb").close()
        rc, out = child(NOGIT + show, d)
        check("10 control: a __pycache__ in the staged copy is not refused", rc == 0, (rc, out[-300:]))
        use = ("try:\n    print(canre_pin.use())\nexcept canre_pin.CanrePinError as e:\n    print('REFUSED', e)\n")
        rc, out = child(NOGIT + use, st, env={"CANRE_DIR": good})
        check("10 no git: use() takes canre from CANRE_DIR", rc == 0 and out == good, (rc, out[-300:]))
        rc, out = child(NOGIT + use, st)
        check("10 no git: use() with CANRE_DIR unset is refused, naming CANRE_DIR",
              rc == 0 and out.startswith("REFUSED") and "CANRE_DIR" in out, (rc, out[-300:]))
        rc, out = child(NOGIT + "try:\n    canre_pin.install()\nexcept canre_pin.CanrePinError as e:\n"
                        "    print('REFUSED', e)\n", st)
        check("10 no git: install() is refused", rc == 0 and out.startswith("REFUSED") and "worktree" in out,
              (rc, out[-300:]))
    finally:
        gi_paths.remove_tree(base)
    return FAILS


MUTANTS = [
    ("the staged files' hashes not compared",
     "    changed = sorted(f for f in set(want) & set(have) if _sha256(have[f]) != want[f])", "    changed = []"),
    ("a file added to the staged copy accepted", "    added = sorted(set(have) - set(want))", "    added = []"),
    ("a staged file missing accepted", "    missing = sorted(set(want) - set(have))", "    missing = []"),
    ("the staged copy used in a worktree too", '    if in_worktree():\n        return _load(', '    if False:\n        return _load('),
    ("a vtrux_pins imported from elsewhere kept",
     "        if got is None or not _same(got, folder):\n            raise CanrePinError(\"shared/tools' package",
     "        if False:\n            raise CanrePinError(\"shared/tools' package"),
    ("shared/tools not checked: its folder built from a tag",
     "        return gcp.check(start=HERE, component=TOOLS)\n",
     "        return {\"tag\": \"2026.12.03\", \"commit\": \"x\", \"folder\": os.path.join(\n"
     "            gcp.worktree_root(HERE), os.pardir, \"shared-2026.12.03\", \"shared\", \"tools\")}\n"),
    ("tools() puts shared/tools on sys.path", '    return importlib.import_module(PACKAGE + ".canre")',
     '    sys.path.insert(0, folder)\n    return importlib.import_module(PACKAGE + ".canre")'),
    ("refusals escape as vtrux_pins' PinsError", "    except cr.PinsError as e:", "    except ImportError as e:"),
    ("the install command not named", '        msg += "; in gen-inhibit: %s" % install_command()', "        pass"),
    ("use(d) ignores d", "        environ = dict(os.environ if environ is None else environ, **{ENV: d})",
     "        pass"),
    ("home ignores .git", '        if exists(os.path.join(d, ".git")):', "        if False:"),
    ("stage replaces a staged copy that is there", "    if os.path.lexists(pkg):", "    if False:"),
    ("stage --at does not check the tag", "        if tagged != pin_commit:", "        if False:"),
    ("stage writes no record of a file", '           "sha256": {rel: hashlib.sha256(b).hexdigest() for rel, b in data.items()}}',
     '           "sha256": {rel: hashlib.sha256(b).hexdigest() for rel, b in data.items() if rel != "cli.py"}}'),
    ("install ignores the pins file it is given", '    return _call("install", pins or PINS_FILE)',
     '    return _call("install", PINS_FILE)'),
]


def main():
    if "--mutants" not in sys.argv[1:]:
        got = checks()
        print("\n%s" % ("all ok" if not got else "%d FAIL: %s" % (len(got), "; ".join(got))))
        return 1 if got else 0
    base = gi_paths.scratch("test_canre_pin_mutants")
    src = open(os.path.join(HERE, "canre_pin.py"), encoding="utf-8", newline="").read()
    killed = errors = 0
    control_ok = False
    try:
        for n, (name, old, new) in enumerate([("the control: the unmutated copy", None, None)] + MUTANTS):
            if old is not None and src.count(old) != 1:
                print("ERROR    m%d %s: edit matched %d times" % (n, name, src.count(old)))
                errors += 1
                continue
            d = os.path.join(base, "m%d" % n)
            os.makedirs(d)
            shutil.copy(os.path.join(HERE, "pins.json"), d)
            open(os.path.join(d, "canre_pin.py"), "w", encoding="utf-8", newline="").write(
                src if old is None else src.replace(old, new))
            r = subprocess.run([sys.executable, "-B", os.path.abspath(__file__)], capture_output=True, text=True,
                               env=dict(os.environ, CANRE_PIN_DIR=d), timeout=900)
            fails = [l.strip() for l in r.stdout.splitlines() if l.strip().startswith("FAIL")]
            crash = "Traceback" in r.stderr
            if old is None:
                control_ok = r.returncode == 0 and not fails and not crash
                print("%s m0 %s  (exit %d, %d FAIL%s)" % ("PASS    " if control_ok else "FAILED  ", name,
                                                         r.returncode, len(fails), ", CRASHED" if crash else ""))
                if not control_ok:
                    print(r.stdout[-1500:] + r.stderr[-1500:])
                    break
                continue
            dead = bool(fails) and not crash
            killed += dead
            print("%s m%d %s%s" % ("KILLED  " if dead else "SURVIVED", n, name,
                                   "".join("\n           " + f[:130] for f in fails[:2])))
            sys.stdout.flush()
    finally:
        gi_paths.remove_tree(base)
    print("\n%d of %d killed by a check, %d errors; the control %s"
          % (killed, len(MUTANTS), errors, "passes" if control_ok else "DOES NOT PASS"))
    return 0 if control_ok and killed == len(MUTANTS) and not errors else 1


if __name__ == "__main__":
    sys.exit(main())
