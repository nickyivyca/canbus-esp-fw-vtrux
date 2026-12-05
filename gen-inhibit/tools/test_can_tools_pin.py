"""Implementor self-test of can_tools_pin.py: gen-inhibit's canbench is the
can-tools commit can_tools_pin.json pins, or it is refused. Not evidence.

    python3.13 -B gen-inhibit/tools/test_can_tools_pin.py
    python3.13 -B gen-inhibit/tools/test_can_tools_pin.py --mutants

A stand-in can-tools clone is a real git repo made in this run's own folder,
gi_paths.scratch("can-tools-pin-test") under the worktree's scratch/, removed
when the run ends, pass or fail (AGENTS.md "Removing scratch"), with three
commits: one with no canbench/, the pinned one, and a later one checked out
as HEAD with an edit left in its working tree, so a canbench taken from the
clone's HEAD or working tree instead of the pin shows. The pinned commit
carries a `* text eol=crlf` .gitattributes, so a checkout-style export
(which converts) is told apart from the raw blobs. Beside it, a planted
worktree (a folder with a .git file) holds the pins file, since R35 puts
scratch/can-tools/ in the pins file's worktree. No network is needed. The
real pin is checked against $CAN_TOOLS_DIR when it is set, and reported as
skipped when not. fixture() and pointed() are also used by
test_vehicle_runner_root.py.

From 2026-12-04 can_tools_pin.py is a wrapper over the pinned shared/tools'
vtrux_pins.cantools (R35), so these cases run the shared code. The real
shared/tools pin and its checkout ../shared-<tag>/ must pass gi_core_pin's
check. The vtrux_pins path has its own cases: vtrux_pins.cantools is the
checked shared/tools folder's, with sys.path unchanged; a vtrux_pins from
elsewhere is refused, and one use_tools() loaded is kept; a "gi_core_pin"
another tool planted is not used; and a stand-in for can_tools_pin's own
gi_core_pin shows that its refusal refuses and its folder is where vtrux_pins
is taken from. --mutants is their can-fail: each edit of can_tools_pin.py in
MUTANTS, in a copy under scratch/, must fail this file's run there, and the
unmutated copy must pass.

Threads (2026-12-04, the gen-inhibit reviewer's batch): two threads load at
once, in a fresh interpreter. The module being loaded is a stand-in that
holds until the test releases it, so the second thread starts while the
first is inside the load. Each thread records whether the module it got had
finished running when it got it. Cases: the core pin, vtrux_pins and use(),
each with two threads on one copy of can_tools_pin.py (the module runs once,
and both threads get it whole); and the core pin and vtrux_pins with each
thread on its own copy (both get it whole). On the code before this change
the second thread got the module half loaded; MUTANTS has that code back.
"""

import contextlib
import json
import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "bench"))
import gi_paths  # noqa: E402
import can_tools_pin as ctp  # noqa: E402

PINNED_FILES = {
    "canbench/__init__.py": "MARK = 'pinned'\n",
    "canbench/live/__init__.py": "",
    "canbench/live/receiver.py":
        "def detect_all_can_interfaces(bitrate):\n"
        "    print('PINNED canbench %d' % bitrate)\n"
        "    return []\n",
    "canbench/live/note.md": "line one\nline two\n",
    ".gitattributes": "* text eol=crlf\n",
}
LATER_FILES = {
    "canbench/live/receiver.py":
        "def detect_all_can_interfaces(bitrate):\n"
        "    print('HEAD canbench %d' % bitrate)\n"
        "    return []\n",
}
GIT = ["git", "-c", "core.autocrlf=false", "-c", "user.name=stand-in",
       "-c", "user.email=stand-in@example.invalid", "-c", "commit.gpgsign=false"]


_RUN = {}


def run_folder(name="can-tools-pin-test"):
    """This run's own scratch folder for name, made at first use (so importing
    the fixture makes none) and removed when the run ends, pass or fail."""
    if name not in _RUN:
        _RUN[name] = gi_paths.scratch(name)
    return _RUN[name]


def rmtree(path):
    """Remove path through gi_paths.remove_tree() (read-only files, git's
    objects on Windows, cleared and retried); what it can't remove fails the
    caller rather than leaving a folder in silence."""
    if not gi_paths.remove_tree(path):
        raise RuntimeError("could not remove %s (above)" % path)


def write(base, files):
    for rel, text in files.items():
        p = os.path.join(base, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)


def git(c, *args):
    r = subprocess.run(GIT + ["-C", c] + list(args), capture_output=True,
                       text=True, stdin=subprocess.DEVNULL)
    if r.returncode:
        raise RuntimeError("git %s: %s" % (" ".join(args), r.stderr))
    return r.stdout.strip()


def fixture(base, files=None):
    """A stand-in clone, a planted worktree and a pins file under base.
    Returns a dict: clone, worktree, pins, commit (the pinned one), later,
    first (the commit with no canbench/)."""
    rmtree(base)
    c = os.path.join(base, "can-tools")
    os.makedirs(c)
    git(c, "init", "-q")
    write(c, {"README.md": "can-tools stand-in\n"})
    git(c, "add", "-A")
    git(c, "commit", "-q", "-m", "first, no canbench")
    first = git(c, "rev-parse", "HEAD")
    write(c, files or PINNED_FILES)
    git(c, "add", "-A")
    git(c, "commit", "-q", "-m", "pinned")
    commit = git(c, "rev-parse", "HEAD")
    write(c, LATER_FILES)
    git(c, "add", "-A")
    git(c, "commit", "-q", "-m", "later")
    later = git(c, "rev-parse", "HEAD")
    # Check HEAD out again under the .gitattributes: CRLF in the working tree.
    for rel in (files or PINNED_FILES):
        if rel.startswith("canbench/"):
            os.remove(os.path.join(c, *rel.split("/")))
    git(c, "checkout", "-q", "--", ".")
    with open(os.path.join(c, "canbench", "__init__.py"), "a") as fh:
        fh.write("WORKING_TREE_EDIT = True\n")
    wt = os.path.join(base, "worktree")
    os.makedirs(wt)
    with open(os.path.join(wt, ".git"), "w") as fh:
        fh.write("gitdir: nowhere\n")
    # In the planted worktree: R35 puts scratch/can-tools/ in the worktree
    # that holds the pins file.
    pins = os.path.join(wt, "can_tools_pin.json")
    with open(pins, "w") as fh:
        json.dump({"can-tools": {"repo": "https://example.invalid/can-tools",
                                 "commit": commit}}, fh)
    return {"clone": c, "worktree": wt, "pins": pins, "commit": commit,
            "later": later, "first": first}


@contextlib.contextmanager
def pointed(fx, clone=True):
    """can_tools_pin pointed at the fixture: its pins file (in its planted
    worktree) and (clone=True) CAN_TOOLS_DIR set to its clone."""
    old = (ctp.PINS_FILE, os.environ.get(ctp.ENV))
    ctp.PINS_FILE = fx["pins"]
    if clone:
        os.environ[ctp.ENV] = fx["clone"]
    else:
        os.environ.pop(ctp.ENV, None)
    try:
        yield
    finally:
        ctp.PINS_FILE = old[0]
        if old[1] is None:
            os.environ.pop(ctp.ENV, None)
        else:
            os.environ[ctp.ENV] = old[1]


def child_env(fx=None):
    env = dict(os.environ)
    for k in (ctp.ENV, "REVERSE_IT_DIR", "PYTHONPATH"):
        env.pop(k, None)
    if fx is not None:
        env[ctp.ENV] = fx["clone"]
    return env


def files_under(d):
    out = {}
    for dp, _, fns in os.walk(d):
        for f in fns:
            full = os.path.join(dp, f)
            with open(full, "rb") as fh:
                out[os.path.relpath(full, d).replace(os.sep, "/")] = fh.read()
    return out


class PinTool(unittest.TestCase):

    def setUp(self):
        self.fx = fixture(os.path.join(run_folder(), self.id().rsplit(".", 1)[-1]))

    def refused(self, fn, *words, **kw):
        with self.assertRaises(ctp.CanToolsPinError) as cm:
            fn(**kw)
        for w in words:
            self.assertIn(w, str(cm.exception))
        return str(cm.exception)

    # pin()
    def test_the_committed_pin_is_a_full_commit(self):
        p = ctp.pin()
        self.assertEqual(p["commit"], "400eaaa797eac7a1eeab98e547e91ef9665c5150")
        self.assertEqual(p["repo"], "https://github.com/nickyivyca/can-tools")

    def test_an_incomplete_or_short_pin_is_refused(self):
        bad = os.path.join(self.fx["worktree"], "bad.json")
        for entry in ({}, {"repo": "r"}, {"commit": "a" * 40},
                      {"repo": "r", "commit": "14f8ee6"},
                      {"repo": "r", "commit": "A" * 40},
                      {"repo": "", "commit": "a" * 40}):
            with open(bad, "w") as fh:
                json.dump({"can-tools": entry} if entry else {}, fh)
            self.refused(ctp.pin, "bad.json", "can-tools", path=bad)

    # clone()
    def test_clone_unset_blank_or_without_canbench_is_refused(self):
        for env in ({}, {ctp.ENV: ""}, {ctp.ENV: "  "}):
            self.refused(ctp.clone, "CAN_TOOLS_DIR is not set", environ=env)
        self.refused(ctp.clone, "holds no canbench/",
                     environ={ctp.ENV: self.fx["worktree"]})
        self.assertEqual(ctp.clone({ctp.ENV: " %s " % self.fx["clone"]}),
                         os.path.normpath(self.fx["clone"]))

    # install()
    def test_install_writes_the_pinned_raw_blobs(self):
        with pointed(self.fx):
            d, now = ctp.install()
        self.assertTrue(now)
        self.assertEqual(d, os.path.join(self.fx["worktree"], "scratch",
                                         "can-tools", self.fx["commit"]))
        want = {k[len("canbench/"):]: v.encode()
                for k, v in PINNED_FILES.items() if k.startswith("canbench/")}
        self.assertEqual(files_under(os.path.join(d, "canbench")), want)
        self.assertEqual(os.listdir(os.path.dirname(d)), [self.fx["commit"]])

    def test_a_second_install_writes_nothing(self):
        with pointed(self.fx):
            d, _ = ctp.install()
            before = files_under(d)
            d2, now = ctp.install()
        self.assertEqual((d2, now), (d, False))
        self.assertEqual(files_under(d), before)

    def test_install_refuses_without_the_clone_or_the_commit(self):
        with pointed(self.fx, clone=False):
            self.refused(ctp.install, "CAN_TOOLS_DIR is not set")
        with open(self.fx["pins"], "w") as fh:
            json.dump({"can-tools": {"repo": "r", "commit": "0123456789abcdef"
                                     "0123456789abcdef01234567"}}, fh)
        with pointed(self.fx):
            self.refused(ctp.install, "has no commit 0123456789abcdef")
        self.assertFalse(os.path.exists(os.path.join(
            self.fx["worktree"], "scratch", "can-tools",
            "0123456789abcdef0123456789abcdef01234567")))
        left = os.listdir(os.path.join(self.fx["worktree"], "scratch",
                                       "can-tools")) if os.path.isdir(
            os.path.join(self.fx["worktree"], "scratch", "can-tools")) else []
        self.assertEqual(left, [])

    def test_a_pinned_commit_without_canbench_is_refused(self):
        with open(self.fx["pins"], "w") as fh:
            json.dump({"can-tools": {"repo": "r", "commit": self.fx["first"]}}, fh)
        with pointed(self.fx):
            self.refused(ctp.install, "has no canbench/__init__.py")

    def test_a_bad_folder_already_there_is_refused_not_replaced(self):
        with pointed(self.fx):
            d, _ = ctp.install()
            p = os.path.join(d, "canbench", "live", "receiver.py")
            with open(p, "a") as fh:
                fh.write("# edited\n")
            msg = self.refused(ctp.install, "changed ['live/receiver.py']",
                               "not replaced")
        with open(p) as fh:
            self.assertIn("# edited", fh.read(), msg)

    # verify()
    def test_verify_refuses_missing_changed_added_and_another_commit(self):
        with pointed(self.fx):
            d, _ = ctp.install()
            ctp.verify(d)
            os.makedirs(os.path.join(d, "canbench", "__pycache__"))
            open(os.path.join(d, "canbench", "__pycache__", "x.pyc"), "w").close()
            ctp.verify(d)
            missing = os.path.join(self.fx["worktree"], "nowhere")
            self.refused(ctp.verify, "is not installed", "install", d=missing)
            extra = os.path.join(d, "canbench", "extra.py")
            open(extra, "w").close()
            self.refused(ctp.verify, "not in it ['extra.py']", d=d)
            os.remove(extra)
            note = os.path.join(d, "canbench", "live", "note.md")
            with open(note, "rb") as fh:
                keep = fh.read()
            os.remove(note)
            self.refused(ctp.verify, "missing ['live/note.md']", d=d)
            with open(note, "wb") as fh:
                fh.write(keep.replace(b"\n", b"\r\n"))
            self.refused(ctp.verify, "changed ['live/note.md']", d=d)
            with open(note, "wb") as fh:
                fh.write(keep)
            ctp.verify(d)
        # The clone's working tree (HEAD past the pin, CRLF, an edit) is not
        # the pin.
        with pointed(self.fx):
            msg = self.refused(ctp.verify, "is not can-tools", d=self.fx["clone"])
        self.assertIn("live/receiver.py", msg)
        self.assertIn("__init__.py", msg)

    # folder()
    def test_folder_is_in_the_pins_files_worktree(self):
        deep = os.path.join(self.fx["worktree"], "a", "b")
        os.makedirs(deep)
        moved = os.path.join(deep, "can_tools_pin.json")
        os.rename(self.fx["pins"], moved)
        self.fx["pins"] = moved
        with pointed(self.fx):
            self.assertEqual(ctp.folder(), os.path.join(
                self.fx["worktree"], "scratch", "can-tools", self.fx["commit"]))

    # use(), in a fresh interpreter
    USE = ("import sys, os, json\n"
           "sys.path.insert(0, %r)\n"
           "%s\n"
           "import can_tools_pin as ctp\n"
           "ctp.PINS_FILE = %r\n"
           "before = list(sys.path)\n"
           "try:\n"
           "    m = ctp.use()\n"
           "    import canbench.live.receiver as r\n"
           "    print('LOADED ' + json.dumps([m.__file__, r.__file__, m.MARK]))\n"
           "    print('SAME ' + str(ctp.use() is m))\n"
           "    print('PINS ' + json.dumps([sys.modules['vtrux_pins.cantools'].__file__,\n"
           "          ctp.core_pin().check(component='shared/tools')['folder']]))\n"
           "except ctp.CanToolsPinError as e:\n"
           "    print('REFUSED ' + str(e))\n"
           "print('PATH ' + str(sys.path == before))\n")

    def use(self, preamble="", pythonpath=None, fx=True):
        env = child_env(self.fx if fx else None)
        if pythonpath:
            env["PYTHONPATH"] = pythonpath
        p = subprocess.run(
            [sys.executable, "-B", "-c", self.USE % (
                HERE, preamble, self.fx["pins"])],
            env=env, capture_output=True, text=True)
        return p.stdout + p.stderr

    def test_use_loads_the_install_with_sys_path_unchanged(self):
        with pointed(self.fx):
            d, _ = ctp.install()
        # The clone earlier on the path, not imported, does not win.
        out = self.use(pythonpath=self.fx["clone"])
        pkg = os.path.join(d, "canbench")
        line = [ln for ln in out.splitlines() if ln.startswith("LOADED ")]
        self.assertEqual(len(line), 1, out)
        init, rec, mark = json.loads(line[0][7:])
        self.assertEqual(os.path.normcase(init),
                         os.path.normcase(os.path.join(pkg, "__init__.py")))
        self.assertEqual(os.path.normcase(rec), os.path.normcase(
            os.path.join(pkg, "live", "receiver.py")))
        self.assertEqual(mark, "pinned")
        self.assertIn("SAME True", out)
        self.assertIn("PATH True", out)

    # The new path (R35, 2026-12-04): the pinned shared/tools' vtrux_pins.
    def test_use_goes_through_the_checked_shared_tools(self):
        with pointed(self.fx):
            ctp.install()
        out = self.use()
        line = [ln for ln in out.splitlines() if ln.startswith("PINS ")]
        self.assertEqual(len(line), 1, out)
        cantools, folder = json.loads(line[0][5:])
        self.assertEqual(os.path.normcase(cantools), os.path.normcase(
            os.path.join(folder, "vtrux_pins", "cantools.py")))
        self.assertIn("PATH True", out)

    def test_a_vtrux_pins_from_elsewhere_is_refused(self):
        with pointed(self.fx):
            ctp.install()
        decoy = os.path.join(os.path.dirname(self.fx["worktree"]), "decoy")
        write(decoy, {"vtrux_pins/__init__.py": "", "vtrux_pins/cantools.py": ""})
        out = self.use(preamble="sys.path.insert(0, %r); import vtrux_pins; "
                                "sys.path.pop(0)" % decoy)
        self.assertIn("REFUSED shared/tools' package vtrux_pins is already "
                      "imported from %s" % decoy, out)

    def test_a_vtrux_pins_from_use_tools_is_kept(self):
        with pointed(self.fx):
            d, _ = ctp.install()
        out = self.use(preamble="import importlib.util as u; "
                                "s = u.spec_from_file_location('gi_core_pin', %r); "
                                "g = u.module_from_spec(s); sys.modules['gi_core_pin'] = g; "
                                "s.loader.exec_module(g); g.use_tools(); import vtrux_pins"
                       % os.path.join(HERE, "bench", "gi_core_pin.py"))
        self.assertIn("LOADED ", out)
        self.assertIn(os.path.join(d, "canbench"), out)

    def test_a_gi_core_pin_another_tool_imported_is_not_used(self):
        # test_kvaser_bus's guard cases plant a "gi_core_pin" with use_bench only.
        with pointed(self.fx):
            ctp.install()
        out = self.use(preamble="import types; sys.modules['gi_core_pin'] = "
                                "types.SimpleNamespace(use_bench=None)")
        self.assertIn("LOADED ", out)
        self.assertIn("PATH True", out)

    # A stand-in for can_tools_pin's own gi_core_pin (CORE_NAME): what its
    # check says decides.
    STANDIN = ("import sys, types\n"
               "sys.path.insert(0, %r)\n"
               "import can_tools_pin as ctp\n"
               "g = types.ModuleType(ctp.CORE_NAME)\n"
               "class Refused(Exception): pass\n"
               "g.Refused = Refused\n"
               "FOLDER = %r\n"
               "def check(start=None, component=None):\n"
               "    if FOLDER is None: raise Refused('stand-in refusal of ' + component)\n"
               "    return {'folder': FOLDER}\n"
               "g.check = check\n"
               "sys.modules[ctp.CORE_NAME] = g\n"
               "ctp.PINS_FILE = %r\n"
               "try:\n"
               "    print('USED ' + str(ctp.use()))\n"
               "except ctp.CanToolsPinError as e:\n"
               "    print('REFUSED ' + str(e))\n")

    def standin(self, folder):
        p = subprocess.run(
            [sys.executable, "-B", "-c", self.STANDIN % (
                HERE, folder, self.fx["pins"])],
            env=child_env(self.fx), capture_output=True, text=True)
        return p.stdout + p.stderr

    def test_a_refused_shared_tools_pin_refuses(self):
        with pointed(self.fx):
            ctp.install()
        out = self.standin(None)
        self.assertIn("REFUSED the pinned shared/tools is refused (gi_core_pin): "
                      "stand-in refusal of shared/tools", out)

    def test_vtrux_pins_is_taken_from_the_checked_folder(self):
        tools = os.path.join(os.path.dirname(self.fx["worktree"]), "tools")
        write(tools, {"vtrux_pins/__init__.py": "",
                      "vtrux_pins/cantools.py":
                          "class PinsError(RuntimeError): pass\n"
                          "def folder(pins_path, p=None): return %r\n"
                          "def use(pins_path, environ=None): return 'STAND-IN ' + pins_path\n"
                          % self.fx["worktree"]})
        out = self.standin(tools)
        self.assertIn("USED STAND-IN %s" % self.fx["pins"], out)
        out = self.standin(os.path.join(os.path.dirname(self.fx["worktree"]), "nowhere"))
        self.assertIn("REFUSED the pinned shared/tools", out)
        self.assertIn("has no vtrux_pins/cantools.py", out)

    def test_use_refuses_a_canbench_imported_from_elsewhere(self):
        with pointed(self.fx):
            ctp.install()
        out = self.use(preamble="import canbench", pythonpath=self.fx["clone"])
        self.assertIn("REFUSED canbench is already imported from", out)
        self.assertIn(os.path.join(self.fx["clone"], "canbench"), out)

    def test_use_refuses_without_an_install_naming_the_command(self):
        out = self.use()
        self.assertIn("REFUSED", out)
        self.assertIn("is not installed", out)
        self.assertIn("can_tools_pin.py install", out)

    def test_use_refuses_an_install_that_fails_the_checks(self):
        with pointed(self.fx):
            d, _ = ctp.install()
        with open(os.path.join(d, "canbench", "__init__.py"), "a") as fh:
            fh.write("EDITED = 1\n")
        out = self.use()
        self.assertIn("REFUSED", out)
        self.assertIn("changed ['__init__.py']", out)

    def test_main_check_and_where(self):
        def run(*a):
            p = subprocess.run(
                [sys.executable, "-B", "-c",
                 "import sys; sys.path.insert(0, %r); import can_tools_pin as c; "
                 "c.PINS_FILE = %r; sys.exit(c.main(%r))"
                 % (HERE, self.fx["pins"], list(a))],
                env=child_env(self.fx), capture_output=True, text=True)
            return p.returncode, p.stdout + p.stderr
        rc, out = run("check")
        self.assertEqual(rc, 1, out)
        self.assertIn("is not installed", out)
        rc, out = run("install")
        self.assertEqual(rc, 0, out)
        self.assertIn("written and checked", out)
        rc, out = run("install")
        self.assertIn("already there, checked", out)
        rc, out = run("check")
        self.assertEqual(rc, 0, out)
        rc, out = run("where")
        self.assertEqual(out.strip(), os.path.join(
            self.fx["worktree"], "scratch", "can-tools", self.fx["commit"]))
        self.assertEqual(run("bogus")[0], 2)


GATE_STANDIN = ("import sys\n"
                "_g = sys.modules['_ctp_race_gate']\n"
                "_g.runs += 1\n"
                "_g.entered.set()\n"
                "_g.release.wait(20)\n"
                "READY = True\n")


class Threads(unittest.TestCase):
    """Two threads load at once (the module docstring's "Threads")."""

    # The child: thread a starts the load and holds inside it until released;
    # thread b starts then. b is given 1 s alone, then a is released.
    RACE = ("import sys, json, threading, types, importlib.util\n"
            "sys.path.insert(0, %(here)r)\n"
            "import can_tools_pin as ctp\n"
            "gate = types.ModuleType('_ctp_race_gate')\n"
            "gate.entered, gate.release, gate.runs = threading.Event(), threading.Event(), 0\n"
            "sys.modules[gate.__name__] = gate\n"
            "copies = [ctp, ctp]\n"
            "if %(two)r:\n"
            "    s = importlib.util.spec_from_file_location('can_tools_pin_copy', ctp.__file__)\n"
            "    copies[1] = importlib.util.module_from_spec(s)\n"
            "    s.loader.exec_module(copies[1])\n"
            "for c in copies:\n"
            "    c.HERE, c.PINS_FILE = %(at)r, %(pins)r\n"
            "if %(tools)r is not None:\n"
            "    g = types.ModuleType(ctp.CORE_NAME)\n"
            "    g.Refused = type('Refused', (Exception,), {})\n"
            "    g.check = lambda start=None, component=None: {'folder': %(tools)r}\n"
            "    sys.modules[ctp.CORE_NAME] = g\n"
            "seen = {}\n"
            "def run(k, c):\n"
            "    try:\n"
            "        m = getattr(c, %(call)r)()\n"
            "        seen[k] = [getattr(m, 'READY', False), id(m)]\n"
            "    except Exception as e:\n"
            "        seen[k] = ['%%s: %%s' %% (type(e).__name__, e), 0]\n"
            "started = threading.Event()\n"
            "def b():\n"
            "    started.set()\n"
            "    run('b', copies[1])\n"
            "ta = threading.Thread(target=run, args=('a', copies[0]), daemon=True)\n"
            "ta.start()\n"
            "if not gate.entered.wait(20): print('NEVER ENTERED')\n"
            "tb = threading.Thread(target=b, daemon=True)\n"
            "tb.start()\n"
            "started.wait(20)\n"
            "tb.join(1.0)\n"
            "gate.release.set()\n"
            "ta.join(30)\n"
            "tb.join(30)\n"
            "print('RACE ' + json.dumps({'a': seen.get('a'), 'b': seen.get('b'), "
            "'runs': gate.runs}))\n")

    def setUp(self):
        self.base = os.path.join(run_folder(), "threads-" + self.id().rsplit(".", 1)[-1])
        rmtree(self.base)
        self.wt = os.path.join(self.base, "worktree")
        os.makedirs(self.wt)
        with open(os.path.join(self.wt, ".git"), "w") as fh:
            fh.write("gitdir: nowhere\n")

    def race(self, call, two=False, tools=None):
        """{a, b, runs}: each thread's [module whole when it got it, its id]."""
        script = self.RACE % {
            "here": HERE, "two": two, "call": call, "tools": tools,
            "at": os.path.join(self.wt, "gen-inhibit", "tools"),
            "pins": os.path.join(self.wt, "can_tools_pin.json")}
        p = subprocess.run([sys.executable, "-B", "-c", script], env=child_env(),
                           capture_output=True, text=True, timeout=120)
        out = p.stdout + p.stderr
        line = [ln for ln in out.splitlines() if ln.startswith("RACE ")]
        self.assertEqual(len(line), 1, out)
        self.assertNotIn("NEVER ENTERED", out)
        return json.loads(line[0][5:]), out

    def whole(self, got, out, runs=None):
        for k in ("a", "b"):
            self.assertEqual(got[k][0], True, "thread %s: %s\n%s" % (k, got, out))
        self.assertEqual(got["a"][1], got["b"][1], "not the same module: %s" % got)
        if runs is not None:
            self.assertEqual(got["runs"], runs, "the module ran %s times: %s" % (got["runs"], got))

    def core_standin(self):
        write(self.wt, {"gen-inhibit/tools/bench/gi_core_pin.py": GATE_STANDIN})

    def tools_standin(self, init, cantools):
        tools = os.path.join(self.base, "tools")
        write(tools, {"vtrux_pins/__init__.py": init, "vtrux_pins/cantools.py": cantools})
        return tools

    def vtrux_pins_standin(self):
        return self.tools_standin(
            GATE_STANDIN,
            "import sys\n"
            "READY = getattr(sys.modules['vtrux_pins'], 'READY', False)\n"
            "class PinsError(RuntimeError): pass\n")

    def test_two_threads_get_the_core_pin_whole_and_it_runs_once(self):
        self.core_standin()
        self.whole(*self.race("core_pin"), runs=1)

    def test_two_copies_both_get_the_core_pin_whole(self):
        self.core_standin()
        self.whole(*self.race("core_pin", two=True))

    def test_two_threads_get_vtrux_pins_whole_and_it_runs_once(self):
        self.whole(*self.race("tools", tools=self.vtrux_pins_standin()), runs=1)

    def test_two_copies_both_get_vtrux_pins_whole(self):
        self.whole(*self.race("tools", two=True, tools=self.vtrux_pins_standin()))

    def test_two_threads_calling_use_take_turns(self):
        # A stand-in use() that publishes its module before it has run, as
        # vtrux_pins.cantools.use() does with canbench.
        tools = self.tools_standin(
            "",
            "import sys, types\n"
            "class PinsError(RuntimeError): pass\n"
            "def use(pins_path, environ=None):\n"
            "    have = sys.modules.get('_ctp_race_canbench')\n"
            "    if have is not None:\n"
            "        return have\n"
            "    m = types.ModuleType('_ctp_race_canbench')\n"
            "    sys.modules[m.__name__] = m\n"
            "    g = sys.modules['_ctp_race_gate']\n"
            "    g.runs += 1\n"
            "    g.entered.set()\n"
            "    g.release.wait(20)\n"
            "    m.READY = True\n"
            "    return m\n")
        self.whole(*self.race("use", tools=tools), runs=1)


class RealPin(unittest.TestCase):

    def test_the_real_clone_has_the_pinned_commit(self):
        if not os.environ.get(ctp.ENV, "").strip():
            self.skipTest("CAN_TOOLS_DIR is not set: the real pin is not checked")
        files = ctp.tree(ctp.clone(), ctp.pin())
        self.assertIn("live/receiver.py", files)
        # the reason for the fa6c0ae pin: the Linux openers' fixes
        self.assertIn("live/linux_fixes.py", files)
        # the reason for the 5e30066 pin: the PCAN's bus-off recovery under install()
        self.assertIn("live/pcan_bus.py", files)
        self.assertIn("live/backends.py", files)
        # the reason for the 5952c0c pin: the Kvaser on Linux with its hardware stamps
        self.assertIn("live/socketcan_hw.py", files)
        # the reason for the 5220d37 pin: open a bench adapter by its canctl role
        self.assertIn("bench_roles.py", files)
        # the reason for the ec7cefe pin: the bench-role layer and the adapter-open scan
        self.assertIn("bench_layer.py", files)
        self.assertIn("bench_scan.py", files)


# core_pin()'s load now, and as it was at bd3249bf: in sys.modules before it
# ran, with no lock (the tester's two witness threads, 2026-12-04).
CORE_NOW = (
    "    with _LOAD_LOCK:\n"
    "        mod = sys.modules.get(CORE_NAME)\n"
    "        if mod is not None:\n"
    "            return mod\n"
    "        wt = _worktree(HERE)\n"
    "        if wt is None:\n"
    "            raise CanToolsPinError(\"%s is in no git worktree, so the pinned \"\n"
    "                                   \"shared/tools cannot be found\" % HERE)\n"
    "        path = os.path.join(wt, *CORE_PIN)\n"
    "        if not os.path.isfile(path):\n"
    "            raise CanToolsPinError(\"the worktree %s has no %s, which checks the \"\n"
    "                                   \"pinned shared/tools\" % (wt, \"/\".join(CORE_PIN)))\n"
    "        spec = importlib.util.spec_from_file_location(CORE_NAME, path)\n"
    "        mod = importlib.util.module_from_spec(spec)\n"
    "        spec.loader.exec_module(mod)\n"
    "        return sys.modules.setdefault(CORE_NAME, mod)\n")
CORE_BEFORE = (
    "    mod = sys.modules.get(CORE_NAME)\n"
    "    if mod is not None:\n"
    "        return mod\n"
    "    wt = _worktree(HERE)\n"
    "    if wt is None:\n"
    "        raise CanToolsPinError(\"%s is in no git worktree, so the pinned \"\n"
    "                               \"shared/tools cannot be found\" % HERE)\n"
    "    path = os.path.join(wt, *CORE_PIN)\n"
    "    if not os.path.isfile(path):\n"
    "        raise CanToolsPinError(\"the worktree %s has no %s, which checks the \"\n"
    "                               \"pinned shared/tools\" % (wt, \"/\".join(CORE_PIN)))\n"
    "    spec = importlib.util.spec_from_file_location(CORE_NAME, path)\n"
    "    mod = importlib.util.module_from_spec(spec)\n"
    "    sys.modules[CORE_NAME] = mod\n"
    "    try:\n"
    "        spec.loader.exec_module(mod)\n"
    "    except BaseException:\n"
    "        sys.modules.pop(CORE_NAME, None)\n"
    "        raise\n"
    "    return mod\n")


# The can-fail of the vtrux_pins path (2026-12-04): each mutant of
# can_tools_pin.py, in a copy under the worktree's scratch/, must make this
# file's run in that copy fail; the unmutated copy must pass.
MUTANTS = [
    ("the shared/tools pin is not checked",
     '            folder = gcp.check(start=HERE, component=TOOLS)["folder"]\n',
     '            folder = os.path.join(os.path.dirname(_worktree(HERE)), "shared-2026.12.03",'
     ' "shared", "tools")\n'),
    ("a refused shared/tools pin is not a CanToolsPinError",
     "        except gcp.Refused as e:\n", "        except CanToolsPinError as e:\n"),
    ("a vtrux_pins from elsewhere is kept",
     "        if got is None or not _same(got, folder):\n", "        if False:\n"),
    ("vtrux_pins goes on sys.path",
     "            mod = importlib.util.module_from_spec(spec)\n"
     "            spec.loader.exec_module(mod)\n",
     "            sys.path.insert(0, folder)\n"
     "            mod = importlib.util.module_from_spec(spec)\n"
     "            spec.loader.exec_module(mod)\n"),
    ("a refusal of R35's checks is not a CanToolsPinError",
     "        except ct.PinsError as e:\n            msg = str(e)\n",
     "        except CanToolsPinError as e:\n            msg = str(e)\n"),
    ("a missing install does not name this file's command",
     '                msg += "; in gen-inhibit: %s" % install_command()\n',
     "                pass\n"),
    # Threads (2026-12-04): core_pin() as it was at bd3249bf, and each part
    # of the fix taken out alone.
    ("core_pin() as at bd3249bf", CORE_NOW, CORE_BEFORE),
    ("core_pin() does not hold the lock",
     "    with _LOAD_LOCK:\n        mod = sys.modules.get(CORE_NAME)\n",
     "    if True:\n        mod = sys.modules.get(CORE_NAME)\n"),
    ("core_pin() puts the module in sys.modules before it runs",
     "        mod = importlib.util.module_from_spec(spec)\n"
     "        spec.loader.exec_module(mod)\n"
     "        return sys.modules.setdefault(CORE_NAME, mod)\n",
     "        mod = importlib.util.module_from_spec(spec)\n"
     "        sys.modules[CORE_NAME] = mod\n"
     "        spec.loader.exec_module(mod)\n"
     "        return mod\n"),
    ("tools() puts vtrux_pins in sys.modules before it runs",
     "            spec.loader.exec_module(mod)\n"
     "            # Another loader",
     "            sys.modules[PACKAGE] = mod\n"
     "            spec.loader.exec_module(mod)\n"
     "            # Another loader"),
    ("tools() does not hold the lock",
     "    with _LOAD_LOCK:\n        gcp = core_pin()\n",
     "    if True:\n        gcp = core_pin()\n"),
    ("a call into vtrux_pins.cantools does not hold the lock",
     "    with _LOAD_LOCK:\n        ct = tools()\n",
     "    if True:\n        ct = tools()\n"),
    ("no lock at all",
     "_LOAD_LOCK = threading.RLock()\n",
     "_LOAD_LOCK = __import__('contextlib').nullcontext()\n"),
    ("use() ignores the pins file it is pointed at",
     '    return _call("use", PINS_FILE, environ)\n',
     '    return _call("use", os.path.join(HERE, "can_tools_pin.json"), environ)\n'),
    ("the shared gi_core_pin slot is taken",
     'CORE_NAME = "_can_tools_pin_gi_core_pin"', 'CORE_NAME = "gi_core_pin"'),
]


def can_fail():
    base = run_folder("can-tools-pin-mutants")
    with open(os.path.join(HERE, "can_tools_pin.py"), encoding="utf-8", newline="") as fh:
        src = fh.read()
    bad = killed = 0
    for n, (name, old, new) in enumerate([("control", None, None)] + MUTANTS):
        if old is not None and src.count(old) != 1:
            print("ERROR    m%d %s: edit matched %d times" % (n, name, src.count(old)))
            bad += 1
            continue
        d = os.path.join(base, "m%d" % n)
        os.makedirs(os.path.join(d, "bench"))
        for f in ("can_tools_pin.json", "test_can_tools_pin.py"):
            with open(os.path.join(HERE, f), "rb") as a, open(os.path.join(d, f), "wb") as b:
                b.write(a.read())
        # gi_paths, which this file imports, and gi_core_pin, which gi_paths
        # loads by file from beside it for the shared scratch helper
        for f in ("gi_paths.py", "gi_core_pin.py"):
            with open(os.path.join(HERE, "bench", f), "rb") as a, \
                    open(os.path.join(d, "bench", f), "wb") as b:
                b.write(a.read())
        with open(os.path.join(d, "can_tools_pin.py"), "w", encoding="utf-8", newline="") as fh:
            fh.write(src if old is None else src.replace(old, new))
        r = subprocess.run([sys.executable, "-B", os.path.join(d, "test_can_tools_pin.py")],
                           env=child_env(), capture_output=True, text=True, timeout=600)
        passed = r.returncode == 0
        want = old is None
        print("%s m%d %s (exit %d)" % ("ok      " if passed == want else "WRONG   ", n, name,
                                       r.returncode))
        if passed != want:
            bad += 1
            print(r.stderr[-1500:])
        elif old is not None:
            killed += 1
        rmtree(d)
    print("can-fail: %d of %d mutants killed; %s" % (
        killed, len(MUTANTS), "FAIL" if bad else "PASS"))
    return 1 if bad else 0


if __name__ == "__main__":
    if sys.argv[1:] == ["--mutants"]:
        sys.exit(can_fail())
    unittest.main()
