#!/usr/bin/env python3
"""Implementor self-test of wican_ref.py: the shim's stock code, CAN port and
diag come from the checkout gi_core_pin checked, or nothing is printed. Not
evidence.

    python3.13 -B gen-inhibit/test/gen_inhibit_shim/test_wican_ref.py
    python3.13 -B gen-inhibit/test/gen_inhibit_shim/test_wican_ref.py --mutants

From the gen-inhibit reviewer's batch of 2026-12-03, group (b) item 6,
wican_ref.py checks each component through gi_core_pin.check(start,
component). Each case runs wican_ref.py's main() in a child Python:
  - for real: it prints the shared/wican folder gi_core_pin checks, and every
    component in its CHECKED passes the real check;
  - on a stand-in for its own gi_core_pin (its CORE_NAME), with folders in a
    stand-in checkout in this run's scratch folder: it checks shared/wican,
    shared/twai_port and shared/diag, from its own folder, and shared/can_port
    only where the stand-in's COMPONENTS has it, and prints the checked
    folder, not a path of its own; a refusal of any of them exits 2, naming
    the component and the reason, with nothing on stdout; components in two
    checkouts, or a missing file the shim compiles, are refused;
  - a "gi_core_pin" another tool put in sys.modules is not used;
  - in a planted git worktree with no ../shared-<tag>/ beside it, the real
    gi_core_pin refuses, naming the checkout and the command that creates
    it, and no bytecode is written though the child runs without -B (the
    shim's Makefile runs it so);
  - importing it loads no gi_core_pin, and pinned_tag() still reads the
    manifest's tag (run_spec_shim.py and baseline_host_run.sh import it);
  - core_pin() raced from two threads (the gen-inhibit reviewer's batch of
    2026-12-04): the tester's gen-inhibit/tools/test_load_race.py, loaded by
    file from this worktree and not changed, runs its two cases (one copy,
    two copies) on wican_ref.py with a held stand-in gi_core_pin; both
    threads get it whole, the same module, run once.

--mutants is the can-fail: each edit of wican_ref.py in MUTANTS, in a copy
under the worktree's scratch/, must fail this file's run there, and the
unmutated copy must pass. The run's folders are gi_paths.scratch()'s,
removed when the run ends, pass or fail (AGENTS.md "Removing scratch").
"""

import json
import os
import shutil
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = os.path.join(HERE, "wican_ref.py")


def _worktree(start):
    d = os.path.abspath(start)
    while True:
        if os.path.exists(os.path.join(d, ".git")):
            return d
        up = os.path.dirname(d)
        if up == d:
            raise SystemExit("%s is in no git worktree" % start)
        d = up


WT = _worktree(HERE)
BENCH = os.path.join(WT, "gen-inhibit", "tools", "bench")
PINS = os.path.join(WT, "gen-inhibit", "firmware", "shared_pins.json")
MANIFEST = os.path.join(WT, "gen-inhibit", "firmware", "main", "idf_component.yml")
sys.path.insert(0, BENCH)
import gi_paths  # noqa: E402

COMPS = ("shared/wican", "shared/twai_port", "shared/diag")
CAN = "shared/can_port"
# The files wican_ref.py names (its NEEDS), in a stand-in checkout.
FILES = {"shared/wican": ["comm_server.h"], "shared/can_port": ["include/can.h"],
         "shared/twai_port": ["twai_port.c", "test/twai_fake.c"],
         "shared/diag": ["diag_pack.c"],
         "shared/state_copy": ["state_copy.c", "include/state_copy.h"]}

_RUN = {}


def run_folder(name="wican-ref-test"):
    if name not in _RUN:
        _RUN[name] = gi_paths.scratch(name)
    return _RUN[name]


def rmtree(path):
    if os.path.exists(path) and not gi_paths.remove_tree(path):
        raise RuntimeError("could not remove %s (above)" % path)


def checkout(name, drop=()):
    """A stand-in checkout <run>/<name>/shared/ with FILES, less drop; returns
    its shared/ folder."""
    shared = os.path.join(run_folder(), name, "shared")
    rmtree(os.path.dirname(shared))
    for comp, files in FILES.items():
        for f in files:
            p = os.path.join(shared, comp.split("/", 1)[1], *f.split("/"))
            if p.endswith(tuple(drop)):
                continue
            os.makedirs(os.path.dirname(p), exist_ok=True)
            open(p, "w").close()
    return shared


def child_env(bytecode=False):
    env = dict(os.environ)
    if bytecode:
        env.pop("PYTHONDONTWRITEBYTECODE", None)
    else:
        env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def run_ref(preamble="", target=TARGET, bytecode=False):
    """wican_ref.py at target, loaded by file in a child Python with -B,
    preamble run with it as w, then its main(); with bytecode, run as the
    Makefile runs it, as a script with no -B and no preamble. Returns (exit,
    stdout, stderr)."""
    code = ("import importlib.util, sys\n"
            "s = importlib.util.spec_from_file_location('wican_ref', %r)\n"
            "w = importlib.util.module_from_spec(s)\n"
            "sys.modules['wican_ref'] = w\n"
            "s.loader.exec_module(w)\n"
            "%s\n"
            "sys.exit(w.main())\n" % (target, preamble))
    args = [sys.executable, target] if bytecode else [sys.executable, "-B", "-c", code]
    r = subprocess.run(args, capture_output=True, text=True, env=child_env(bytecode),
                       timeout=300, cwd=os.path.dirname(target))
    return r.returncode, r.stdout, r.stderr


def standin(folders, components=COMPS, refuse=()):
    """A preamble planting a stand-in for wican_ref's own gi_core_pin: check()
    prints CHECK <component> <start> to stderr, refuses those in refuse, and
    gives the folder folders names."""
    return ("import types\n"
            "g = types.ModuleType(w.CORE_NAME)\n"
            "class Refused(Exception): pass\n"
            "g.Refused = Refused\n"
            "g.COMPONENTS = %r\n"
            "def check(start=None, component=None):\n"
            "    print('CHECK %%s %%s' %% (component, start), file=sys.stderr)\n"
            "    if component in %r: raise Refused('stand-in refusal of ' + component)\n"
            "    return {'folder': %r[component]}\n"
            "g.check = check\n"
            "sys.modules[w.CORE_NAME] = g\n"
            % (tuple(components) + ("shared/bench", "shared/tools"), tuple(refuse),
               dict(folders)))


def folders_in(shared, comps=COMPS + (CAN,)):
    return {c: os.path.join(shared, c.split("/", 1)[1]) for c in comps}


def checks_seen(err):
    return [ln.split()[1] for ln in err.splitlines() if ln.startswith("CHECK ")]


def real_core():
    import importlib.util
    s = importlib.util.spec_from_file_location("_test_wican_ref_gcp",
                                               os.path.join(BENCH, "gi_core_pin.py"))
    m = importlib.util.module_from_spec(s)
    s.loader.exec_module(m)
    return m


def load_race():
    """The tester's gen-inhibit/tools/test_load_race.py of this worktree,
    loaded by file under a name of its own."""
    import importlib.util
    s = importlib.util.spec_from_file_location(
        "_test_wican_ref_load_race", os.path.join(WT, "gen-inhibit", "tools", "test_load_race.py"))
    m = importlib.util.module_from_spec(s)
    s.loader.exec_module(m)
    return m


class WicanRef(unittest.TestCase):

    def test_real_prints_the_checked_stock_folder(self):
        rc, out, err = run_ref()
        self.assertEqual(rc, 0, err)
        gcp = real_core()
        want = gcp.check(HERE, "shared/wican")["folder"]
        self.assertEqual(out.strip(), want.replace("\\", "/"))
        for comp in COMPS:
            self.assertEqual(os.path.dirname(gcp.check(HERE, comp)["folder"]),
                             os.path.dirname(want), comp)

    def test_each_component_is_checked_and_its_folder_printed(self):
        shared = checkout("shared-a")
        rc, out, err = run_ref(standin(folders_in(shared)))
        self.assertEqual(rc, 0, err)
        self.assertEqual(out.strip(), os.path.join(shared, "wican").replace("\\", "/"))
        self.assertEqual(checks_seen(err), list(COMPS))
        for ln in err.splitlines():
            if ln.startswith("CHECK "):
                self.assertEqual(os.path.realpath(ln.split(" ", 2)[2]),
                                 os.path.realpath(os.path.dirname(TARGET)), ln)

    def test_can_port_is_checked_where_gi_core_pin_takes_it(self):
        shared = checkout("shared-a")
        rc, out, err = run_ref(standin(folders_in(shared), COMPS + (CAN,)))
        self.assertEqual(rc, 0, err)
        self.assertEqual(checks_seen(err), list(COMPS) + [CAN])
        rc, out, err = run_ref(standin(folders_in(shared), COMPS + (CAN,), refuse=(CAN,)))
        self.assertEqual(rc, 2, err)
        self.assertEqual(out, "")
        self.assertIn("the %s pin is refused (gi_core_pin): stand-in refusal of %s"
                      % (CAN, CAN), err)

    def test_a_refused_pin_refuses(self):
        shared = checkout("shared-a")
        for comp in COMPS:
            rc, out, err = run_ref(standin(folders_in(shared), refuse=(comp,)))
            self.assertEqual(rc, 2, err)
            self.assertEqual(out, "", comp)
            self.assertIn("wican_ref: the %s pin is refused (gi_core_pin): stand-in "
                          "refusal of %s" % (comp, comp), err)
            self.assertIn("WICANDIR", err)

    def test_components_in_two_checkouts_are_refused(self):
        a = checkout("shared-a")
        b = checkout("shared-b")
        for comp in COMPS[1:]:
            f = folders_in(a)
            f[comp] = os.path.join(b, comp.split("/", 1)[1])
            rc, out, err = run_ref(standin(f))
            self.assertEqual(rc, 2, err)
            self.assertEqual(out, "", comp)
            self.assertIn("the %s pin's folder is %s" % (comp, f[comp]), err)
            self.assertIn("one tag", err)

    def test_a_missing_file_the_shim_compiles_is_refused(self):
        for comp, files in FILES.items():
            for f in files:
                shared = checkout("shared-c", drop=(f.replace("/", os.sep),))
                rc, out, err = run_ref(standin(folders_in(shared)))
                self.assertEqual(rc, 2, (comp, f, err))
                self.assertEqual(out, "")
                self.assertIn(os.path.join(shared, comp.split("/", 1)[1], *f.split("/")), err)

    def test_a_gi_core_pin_another_tool_imported_is_not_used(self):
        rc, out, err = run_ref("import types; sys.modules['gi_core_pin'] = "
                               "types.SimpleNamespace(use_bench=lambda *a: None)")
        self.assertEqual(rc, 0, err)
        self.assertEqual(out.strip(), real_core().check(HERE, "shared/wican")["folder"])

    def test_a_real_refusal_names_the_checkout_and_writes_no_bytecode(self):
        wt = os.path.join(run_folder(), "planted", "wt")
        rmtree(os.path.dirname(wt))
        files = {os.path.join(BENCH, "gi_core_pin.py"): ("gen-inhibit", "tools", "bench"),
                 PINS: ("gen-inhibit", "firmware"),
                 MANIFEST: ("gen-inhibit", "firmware", "main"),
                 TARGET: ("gen-inhibit", "test", "gen_inhibit_shim")}
        for src, rel in files.items():
            os.makedirs(os.path.join(wt, *rel), exist_ok=True)
            shutil.copyfile(src, os.path.join(wt, *(rel + (os.path.basename(src),))))
        subprocess.run(["git", "init", "-q", wt], check=True)
        with open(PINS, encoding="utf-8") as f:
            tag = json.load(f)["shared/wican"]["tag"]
        target = os.path.join(wt, "gen-inhibit", "test", "gen_inhibit_shim", "wican_ref.py")
        rc, out, err = run_ref(target=target, bytecode=True)
        self.assertEqual(rc, 2, err)
        self.assertEqual(out, "")
        self.assertIn("wican_ref: the shared/wican pin is refused (gi_core_pin): ", err)
        self.assertIn(os.path.normpath(os.path.join(wt, os.pardir, "shared-" + tag)), err)
        self.assertIn("worktree add --detach ../shared-%s %s" % (tag, tag), err)
        caches = [os.path.join(d, n) for d, ds, _f in os.walk(wt) for n in ds
                  if n == "__pycache__"]
        self.assertEqual(caches, [])

    def test_importing_loads_no_gi_core_pin_and_reads_the_tag(self):
        code = ("import importlib.util, json, sys\n"
                "s = importlib.util.spec_from_file_location('wican_ref', %r)\n"
                "w = importlib.util.module_from_spec(s); s.loader.exec_module(w)\n"
                "print(json.dumps([w.CORE_NAME in sys.modules, 'gi_core_pin' in sys.modules,"
                " w.pinned_tag(open(w.MANIFEST, encoding='utf-8').read())]))\n" % TARGET)
        r = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True,
                           text=True, env=child_env())
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(PINS, encoding="utf-8") as f:
            tag = json.load(f)["shared/wican"]["tag"]
        self.assertEqual(json.loads(r.stdout), [False, False, tag])

    def test_core_pin_raced_from_two_threads(self):
        # TARGET is this folder's wican_ref.py, so in a --mutants copy the
        # mutated file is what races. HERE is moved to a stand-in worktree
        # whose gen-inhibit/tools/bench/gi_core_pin.py holds until released.
        tlr = load_race()
        loader = {"key": "wican_ref", "target": TARGET, "fn": "core_pin", "args": [],
                  "name": "_wican_ref_gi_core_pin", "drop": [], "fake_git": False,
                  "make": tlr.canre_core}
        log = []
        try:
            got = tlr.run_cases(loader, say=log.append)
        finally:
            tlr.rmtree(tlr.SCRATCH)
        self.assertEqual(got, (0, 0), "\n".join(log))


# The can-fail (2026-12-04): each mutant of wican_ref.py, in a copy under the
# worktree's scratch/, must make this file's run in that copy fail; the
# unmutated copy must pass.
MUTANTS = [
    ("diag not checked",
     'CHECKED = (STOCK, "shared/twai_port", "shared/diag")',
     'CHECKED = (STOCK, "shared/twai_port")'),
    ("twai_port not checked",
     'CHECKED = (STOCK, "shared/twai_port", "shared/diag")',
     'CHECKED = (STOCK, "shared/diag")'),
    ("can_port never checked",
     '    return CHECKED + tuple(c for c in LATER if c in getattr(gcp, "COMPONENTS", ()))\n',
     "    return CHECKED\n"),
    ("a refusal is not a WicanRefError",
     "        except gcp.Refused as e:\n", "        except WicanRefError as e:\n"),
    ("two checkouts taken",
     "        if os.path.normcase(os.path.realpath(folder)) != "
     "os.path.normcase(os.path.realpath(want)):\n",
     "        if False:\n"),
    ("a missing file not refused",
     "            if not os.path.isfile(p):\n", "            if False:\n"),
    ("the path built by hand again",
     "    return checked(start)[STOCK]\n",
     '    return os.path.join(os.path.dirname(WORKTREE), "shared-%s" % pinned_tag(open('
     'MANIFEST, encoding="utf-8").read()), "shared", "wican")\n'),
    ("the shared gi_core_pin slot is taken",
     'CORE_NAME = "_wican_ref_gi_core_pin"', 'CORE_NAME = "gi_core_pin"'),
    ("bytecode written",
     "sys.dont_write_bytecode = True      # gi_core_pin is loaded by file below\n", ""),
    ("a refusal exits 0",
     '        print("wican_ref: %s\\nor pass WICANDIR=<folder> to make" % e, file=sys.stderr)\n'
     "        return 2\n",
     '        print("wican_ref: %s\\nor pass WICANDIR=<folder> to make" % e, file=sys.stderr)\n'
     "        return 0\n"),
    # core_pin()'s load (2026-12-04): test_load_race.py's OWN_NOLOCK and
    # OWN_FIRST edits, the lock out and published before it runs; and both,
    # the loader as it was before the fix, word for word.
    ("the load lock out",
     "    with _LOAD_LOCK:\n        mod = sys.modules.get(CORE_NAME)\n",
     "    if True:\n        mod = sys.modules.get(CORE_NAME)\n"),
    ("published before it runs",
     "        spec.loader.exec_module(mod)\n"
     "        return sys.modules.setdefault(CORE_NAME, mod)\n",
     "        sys.modules[CORE_NAME] = mod\n"
     "        spec.loader.exec_module(mod)\n"
     "        return mod\n"),
    ("the loader before the fix",
     "    with _LOAD_LOCK:\n"
     "        mod = sys.modules.get(CORE_NAME)\n"
     "        if mod is not None:\n"
     "            return mod\n"
     "        wt = _worktree(HERE)\n"
     "        if wt is None:\n"
     '            raise WicanRefError("%s is in no git worktree, so the pinned checkout "\n'
     '                                "cannot be found" % HERE)\n'
     "        path = os.path.join(wt, *CORE_PIN)\n"
     "        if not os.path.isfile(path):\n"
     '            raise WicanRefError("the worktree %s has no %s, which checks the pins"\n'
     '                                % (wt, "/".join(CORE_PIN)))\n'
     "        spec = importlib.util.spec_from_file_location(CORE_NAME, path)\n"
     "        mod = importlib.util.module_from_spec(spec)\n"
     "        spec.loader.exec_module(mod)\n"
     "        return sys.modules.setdefault(CORE_NAME, mod)\n",
     "    mod = sys.modules.get(CORE_NAME)\n"
     "    if mod is not None:\n"
     "        return mod\n"
     "    wt = _worktree(HERE)\n"
     "    if wt is None:\n"
     '        raise WicanRefError("%s is in no git worktree, so the pinned checkout "\n'
     '                            "cannot be found" % HERE)\n'
     "    path = os.path.join(wt, *CORE_PIN)\n"
     "    if not os.path.isfile(path):\n"
     '        raise WicanRefError("the worktree %s has no %s, which checks the pins"\n'
     '                            % (wt, "/".join(CORE_PIN)))\n'
     "    spec = importlib.util.spec_from_file_location(CORE_NAME, path)\n"
     "    mod = importlib.util.module_from_spec(spec)\n"
     "    sys.modules[CORE_NAME] = mod\n"
     "    try:\n"
     "        spec.loader.exec_module(mod)\n"
     "    except BaseException:\n"
     "        sys.modules.pop(CORE_NAME, None)\n"
     "        raise\n"
     "    return mod\n"),
]


def can_fail():
    base = run_folder("wican-ref-mutants")
    with open(TARGET, encoding="utf-8", newline="") as fh:
        src = fh.read()
    bad = killed = 0
    for n, (name, old, new) in enumerate([("control", None, None)] + MUTANTS):
        if old is not None and src.count(old) != 1:
            print("ERROR    m%d %s: edit matched %d times" % (n, name, src.count(old)))
            bad += 1
            continue
        # laid out as the project folder, so the copy's MANIFEST is there
        m = os.path.join(base, "m%d" % n)
        d = os.path.join(m, "gen-inhibit", "test", "gen_inhibit_shim")
        os.makedirs(d)
        os.makedirs(os.path.join(m, "gen-inhibit", "firmware", "main"))
        shutil.copyfile(MANIFEST, os.path.join(m, "gen-inhibit", "firmware", "main",
                                               "idf_component.yml"))
        shutil.copyfile(os.path.abspath(__file__), os.path.join(d, "test_wican_ref.py"))
        with open(os.path.join(d, "wican_ref.py"), "w", encoding="utf-8", newline="") as fh:
            fh.write(src if old is None else src.replace(old, new))
        r = subprocess.run([sys.executable, "-B", os.path.join(d, "test_wican_ref.py")],
                           env=child_env(), capture_output=True, text=True, timeout=900)
        passed = r.returncode == 0
        want = old is None
        print("%s m%d %s (exit %d)" % ("ok      " if passed == want else "WRONG   ", n, name,
                                       r.returncode))
        if passed != want:
            bad += 1
            print(r.stderr[-1500:])
        elif old is not None:
            killed += 1
            fails = [ln for ln in r.stderr.splitlines() if ln.startswith(("FAIL:", "ERROR:"))]
            for ln in fails:
                print("         " + ln)
        rmtree(m)
    print("can-fail: %d of %d mutants killed; %s" % (
        killed, len(MUTANTS), "FAIL" if bad else "PASS"))
    return 1 if bad else 0


if __name__ == "__main__":
    if sys.argv[1:] == ["--mutants"]:
        sys.exit(can_fail())
    unittest.main()
