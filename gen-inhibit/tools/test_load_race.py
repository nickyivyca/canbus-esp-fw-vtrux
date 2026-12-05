#!/usr/bin/env python3
"""Proof by running that the harness's by-file loaders are safe from several
threads.

Gen-inhibit tester, 2026-12-04 (the gen-inhibit reviewer's queue, after the
implementor's fix of can_tools_pin.py in 23b12ffa). Two witness threads once
loaded the core pin at once, and one got it half loaded: the loader put the
module in sys.modules before it had run. The same loader was in each file
below. Each now holds a lock of its own across the load, and publishes the
module in sys.modules only once it has run (setdefault, so the first one
published is kept).

    python3.13 -B gen-inhibit/tools/test_load_race.py            # the cases
    python3.13 -B gen-inhibit/tools/test_load_race.py --mutants  # the can-fail

THE RACE. Each case runs in a fresh interpreter. The module being loaded is a
stand-in that holds inside its own body until the test releases it. Thread a
starts the load and holds inside it; thread b then starts, is given 1 s alone,
and a is released. Each thread records whether the module it got had finished
running when it got it (its READY), and which module it got. Per loader:
  - "one copy": both threads call the loader of one copy of the file. Both get
    the module whole, the same module, and it ran once (the lock).
  - "two copies": thread b calls the loader of a second copy of the file,
    loaded under another name, with a lock of its own. Both get the module
    whole and the same module (the module is published only once it has run).
    This is also the case of two different files that load the same name.

THE LOADERS (LOADERS below):
  - gi_core_pin by file, as "gi_core_pin": bench/bench_held.py,
    bench/gi_diag.py, bench/gi_paths.py, bench/gi_serial.py, bench/gi_wifi.py,
    bench/kvaser_bus.py, bench_ota_guard.py, ../test/build_checks/board_ref.py;
  - gi_core_pin by file under a name of the file's own: gi_vbus.py,
    bench/canre_pin.py's core_pin(), ../test/wican_ota_host/run_ota_host.py's
    _core_pin() (2026-12-05, the gen-inhibit reviewer's item 3);
  - vtrux_pins by file: bench/canre_pin.py's _load();
  - gi_core_pin.checker(), which runs shared/tools' vtrux_build pin.py and
    digest.py from git as a private package: here the git read is a stand-in
    that hands over a held pin.py.
The loaders are the real files, run from where they are. Only the path each
one loads from is moved, to a stand-in under scratch/gen-inhibit-load-race/,
which is removed at the end, pass or fail.

THE CAN-FAIL (--mutants). Each mutant is a source edit of one loader, applied
in memory in the child before the file runs, so the edited code is what races.
Per loader: the lock taken out; the module published before it runs, lock
kept; and both, which is the code before this change. Each mutant must fail at
least one of its loader's cases, and the unedited run must pass. An edit whose
text is not found exactly once is an error, not a kill.
"""

import json
import os
import stat
import subprocess
import sys

sys.dont_write_bytecode = True

HERE = os.path.dirname(os.path.abspath(__file__))
BENCH = os.path.join(HERE, "bench")


def worktree():
    d = HERE
    while not os.path.exists(os.path.join(d, ".git")):
        up = os.path.dirname(d)
        if up == d:
            raise SystemExit("test_load_race: %s is in no git worktree" % HERE)
        d = up
    return d


SCRATCH = os.path.join(worktree(), "scratch", "gen-inhibit-load-race", "run-%d" % os.getpid())

# The stand-in's body: counts its runs, says it is inside, holds until released.
GATE = ("import sys\n"
        "_g = sys.modules['_load_race_gate']\n"
        "_g.runs += 1\n"
        "_g.entered.set()\n"
        "_g.release.wait(20)\n")
STANDIN = GATE + "READY = True\n"
COMMIT = "c0ffee" * 6 + "c0ff"          # 40 hex digits, the checker's stand-in commit

# The child. argv[1] is the case as JSON:
#   target, fn, args, name (the sys.modules key the loader publishes), drop (more
#   keys to clear), patch ({attr: value} set on each copy), fake_git (the checker's
#   stand-in git), edits ([[old, new]] applied to the source), two (b on a 2nd copy).
CHILD = r'''
import importlib.util, json, sys, threading, types
case = json.loads(sys.argv[1])
sys.path[:0] = case["path"]
gate = types.ModuleType("_load_race_gate")
gate.entered, gate.release, gate.runs = threading.Event(), threading.Event(), 0
sys.modules[gate.__name__] = gate
with open(case["target"], encoding="utf-8") as fh:
    src = fh.read()
for old, new in case["edits"]:
    if src.count(old) != 1:
        print("EDIT NOT FOUND ONCE: %r (%d)" % (old[:80], src.count(old)))
        sys.exit(3)
    src = src.replace(old, new)
PIN_SRC = ("from .digest import excluded\n" + case["gate"] +
           "def git_digest(*a, **k): pass\n"
           "def tracked_differences(*a, **k): pass\n"
           "def untracked_files(*a, **k): pass\n"
           "READY = True\n")
def fake_git(root, *args):
    what = args[-1]
    if what.endswith("/digest.py"):
        return 0, b"def excluded(p):\n    return False\n", ""
    if what.endswith("/pin.py"):
        return 0, PIN_SRC.encode(), ""
    return 1, b"", "no such file"
def load(n):
    name = "_load_race_target_%d" % n
    spec = importlib.util.spec_from_file_location(name, case["target"])
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    exec(compile(src, case["target"], "exec"), mod.__dict__)
    for k, v in case["patch"].items():
        setattr(mod, k, v)
    if case["fake_git"]:
        mod._git = fake_git
    return mod
copies = [load(1)]
copies.append(load(2) if case["two"] else copies[0])
for k in [case["name"]] + case["drop"]:
    sys.modules.pop(k, None)
seen = {}
def run(k, c):
    try:
        m = getattr(c, case["fn"])(*case["args"])
        seen[k] = [getattr(m, "READY", False), id(m)]
    except Exception as e:
        seen[k] = ["%s: %s" % (type(e).__name__, e), 0]
started = threading.Event()
def b():
    started.set()
    run("b", copies[1])
ta = threading.Thread(target=run, args=("a", copies[0]), daemon=True)
ta.start()
if not gate.entered.wait(20):
    print("NEVER ENTERED " + json.dumps(seen))
tb = threading.Thread(target=b, daemon=True)
tb.start()
started.wait(20)
tb.join(1.0)
gate.release.set()
ta.join(30)
tb.join(30)
print("RACE " + json.dumps({"a": seen.get("a"), "b": seen.get("b"), "runs": gate.runs}))
'''


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def standin_dir(key, rel):
    """A folder with the held stand-in at rel in it, and a .git, so a loader that
    looks for its worktree finds it."""
    d = os.path.join(SCRATCH, key)
    write(os.path.join(d, rel), STANDIN)
    write(os.path.join(d, ".git"), "gitdir: nowhere\n")
    return d


def vtrux_pins_dir():
    d = os.path.join(SCRATCH, "vtrux_pins_standin")
    write(os.path.join(d, "vtrux_pins", "__init__.py"), STANDIN)
    write(os.path.join(d, "vtrux_pins", "canre.py"),
          "import sys\nREADY = getattr(sys.modules['vtrux_pins'], 'READY', False)\n"
          "class PinsError(RuntimeError):\n    pass\n")
    return d


def core_by(file_attr=None, here=None, rel="gi_core_pin.py"):
    """The patch for a gi_core_pin loader: __file__ or HERE moved to a stand-in folder."""
    def make(key):
        d = standin_dir(key, rel)
        if file_attr:
            return {"__file__": os.path.join(d, "moved.py")}
        return {"HERE": d}
    return make


# The edits a mutant makes (old, new): the lock out, the module published first.
GCP_NOLOCK = ("    with _LOAD_LOCK:\n        mod = sys.modules.get(\"gi_core_pin\")\n",
              "    if True:\n        mod = sys.modules.get(\"gi_core_pin\")\n")
GCP_FIRST = ("            spec.loader.exec_module(mod)\n"
             "            mod = sys.modules.setdefault(\"gi_core_pin\", mod)\n",
             "            sys.modules[\"gi_core_pin\"] = mod\n"
             "            spec.loader.exec_module(mod)\n")
OWN_NOLOCK = ("    with _LOAD_LOCK:\n        mod = sys.modules.get(CORE_NAME)\n",
              "    if True:\n        mod = sys.modules.get(CORE_NAME)\n")
OWN_FIRST = ("        spec.loader.exec_module(mod)\n"
             "        return sys.modules.setdefault(CORE_NAME, mod)\n",
             "        sys.modules[CORE_NAME] = mod\n"
             "        spec.loader.exec_module(mod)\n"
             "        return mod\n")
LOAD_NOLOCK = ("    with _LOAD_LOCK:\n        have = sys.modules.get(PACKAGE)\n",
               "    if True:\n        have = sys.modules.get(PACKAGE)\n")
LOAD_FIRST = ("            spec.loader.exec_module(mod)\n            # Another loader",
              "            sys.modules[PACKAGE] = mod\n"
              "            spec.loader.exec_module(mod)\n            # Another loader")
CHK_NOLOCK = ("    with _LOAD_LOCK:\n        have = sys.modules.get(name + \".pin\")\n",
              "    if True:\n        have = sys.modules.get(name + \".pin\")\n")
CHK_FIRST = ("        build = \"%s_b%x_%x\" % (name, id(_LOAD_LOCK), threading.get_ident())\n",
             "        build = name\n")


def gcp_loader(key, rel_file, fn, make):
    return {"key": key, "target": os.path.join(HERE, rel_file), "fn": fn, "args": [],
            "name": "gi_core_pin", "drop": [], "make": make, "fake_git": False,
            "edits": (GCP_NOLOCK, GCP_FIRST)}


def canre_core(key):
    d = standin_dir(key, os.path.join("gen-inhibit", "tools", "bench", "gi_core_pin.py"))
    return {"HERE": os.path.join(d, "gen-inhibit", "tools", "bench")}


LOADERS = [
    gcp_loader("bench_held", "bench/bench_held.py", "core_pin", core_by(file_attr=True)),
    gcp_loader("gi_diag", "bench/gi_diag.py", "core_pin", core_by()),
    gcp_loader("gi_paths", "bench/gi_paths.py", "core_pin", core_by()),
    gcp_loader("gi_serial", "bench/gi_serial.py", "core_pin", core_by(file_attr=True)),
    gcp_loader("gi_wifi", "bench/gi_wifi.py", "core_pin", core_by(file_attr=True)),
    gcp_loader("kvaser_bus", "bench/kvaser_bus.py", "_core_pin", core_by()),
    gcp_loader("bench_ota_guard", "bench_ota_guard.py", "core_pin",
               core_by(rel=os.path.join("bench", "gi_core_pin.py"))),
    gcp_loader("board_ref", os.path.join("..", "test", "build_checks", "board_ref.py"), "core_pin",
               lambda key: {"CORE_PIN": os.path.join(standin_dir(key, "gi_core_pin.py"),
                                                     "gi_core_pin.py")}),
    {"key": "gi_vbus", "target": os.path.join(HERE, "gi_vbus.py"), "fn": "_core_pin",
     "args": [], "name": "_gi_vbus_gi_core_pin", "drop": [], "fake_git": False,
     "make": lambda key: {"CORE_PIN": os.path.join(standin_dir(key, "gi_core_pin.py"),
                                                   "gi_core_pin.py")},
     "edits": (OWN_NOLOCK, OWN_FIRST)},
    {"key": "canre_core_pin", "target": os.path.join(BENCH, "canre_pin.py"), "fn": "core_pin",
     "args": [], "name": "_canre_pin_gi_core_pin", "drop": [], "fake_git": False,
     "make": canre_core, "edits": (OWN_NOLOCK, OWN_FIRST)},
    {"key": "run_ota_host", "fn": "_core_pin", "args": [],
     "target": os.path.join(HERE, "..", "test", "wican_ota_host", "run_ota_host.py"),
     "name": "_run_ota_host_gi_core_pin", "drop": [], "fake_git": False,
     "make": lambda key: {"CORE_PIN": os.path.join(standin_dir(key, "gi_core_pin.py"),
                                                   "gi_core_pin.py")},
     "edits": (OWN_NOLOCK, OWN_FIRST)},
    {"key": "canre_load", "target": os.path.join(BENCH, "canre_pin.py"), "fn": "_load",
     "args": None, "name": "vtrux_pins", "drop": ["vtrux_pins.canre"], "fake_git": False,
     "make": lambda key: {}, "edits": (LOAD_NOLOCK, LOAD_FIRST)},
    {"key": "gi_core_pin_checker", "target": os.path.join(BENCH, "gi_core_pin.py"),
     "fn": "checker", "args": ["/nowhere", COMMIT],
     "name": "gi_core_pin_vtrux_build_%s.pin" % COMMIT[:12], "drop": [], "fake_git": True,
     "make": lambda key: {}, "edits": (CHK_NOLOCK, CHK_FIRST)},
]


def race(loader, two, edits):
    """(result dict or None, output)."""
    key = "%s-%s" % (loader["key"], "two" if two else "one")
    args = loader["args"]
    if args is None:                       # canre_pin._load(folder, what)
        args = [vtrux_pins_dir(), "stand-in"]
    case = {"path": [os.path.dirname(loader["target"]), BENCH],
            "target": loader["target"], "fn": loader["fn"], "args": args,
            "name": loader["name"], "drop": loader["drop"], "patch": loader["make"](key),
            "fake_git": loader["fake_git"], "gate": GATE, "edits": [list(e) for e in edits],
            "two": two}
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    p = subprocess.run([sys.executable, "-B", "-c", CHILD, json.dumps(case)], env=env,
                       capture_output=True, text=True, timeout=120)
    out = p.stdout + p.stderr
    lines = [ln for ln in out.splitlines() if ln.startswith("RACE ")]
    if p.returncode != 0 or len(lines) != 1 or "NEVER ENTERED" in out:
        return None, out
    return json.loads(lines[0][5:]), out


def judge(got, two):
    """The reasons the case failed; [] when it passed."""
    bad = []
    for k in ("a", "b"):
        if got[k] is None or got[k][0] is not True:
            bad.append("thread %s got %s" % (k, "nothing" if got[k] is None else
                                              "a half-loaded module" if got[k][0] is False
                                              else got[k][0]))
    if not bad and got["a"][1] != got["b"][1]:
        bad.append("the threads got different modules")
    if not two and got["runs"] != 1:
        bad.append("the module ran %d times" % got["runs"])
    return bad


def run_cases(loader, edits=(), say=print):
    """(failures, errors) over the loader's two cases."""
    fails = errors = 0
    for two in (False, True):
        name = "%s, %s" % (loader["key"], "two copies" if two else "one copy")
        got, out = race(loader, two, edits)
        if got is None:
            errors += 1
            say("  ERROR %s: no race result\n%s" % (name, out.strip()[-1500:]))
            continue
        bad = judge(got, two)
        if bad:
            fails += 1
        say("  %s %s%s" % ("FAIL" if bad else "ok  ", name, (": " + "; ".join(bad)) if bad else ""))
    return fails, errors


def rmtree(path):
    """Remove path; a read-only entry is made writable and tried again. A path that
    cannot be removed is printed with the reason."""
    import shutil

    def again(fn, p, exc):
        try:
            os.chmod(p, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
            fn(p)
        except OSError as e:
            print("test_load_race: cannot remove %s: %s" % (p, e))
    if os.path.lexists(path):
        if sys.version_info >= (3, 12):
            shutil.rmtree(path, onexc=again)
        else:
            shutil.rmtree(path, onerror=lambda fn, p, ei: again(fn, p, ei[1]))
    parent = os.path.dirname(path)
    try:
        os.rmdir(parent)                    # only if no other run's folder is in it
    except OSError:
        pass


def main(argv):
    mutants = "--mutants" in argv
    try:
        if not mutants:
            fails = errors = 0
            for ld in LOADERS:
                f, e = run_cases(ld)
                fails, errors = fails + f, errors + e
            n = 2 * len(LOADERS)
            print("test_load_race: %d of %d cases ok, %d failed, %d errors"
                  % (n - fails - errors, n, fails, errors))
            return 0 if fails == errors == 0 else 1
        print("control (no edit):")
        cf = ce = 0
        for ld in LOADERS:
            f, e = run_cases(ld)
            cf, ce = cf + f, ce + e
        killed = total = errs = 0
        for ld in LOADERS:
            nolock, first = ld["edits"]
            for label, edits in (("the lock out", [nolock]),
                                 ("published before it runs, lock kept", [first]),
                                 ("as before this change", [nolock, first])):
                total += 1
                log = []
                f, e = run_cases(ld, edits, say=log.append)
                if e:
                    errs += 1
                    print("ERROR   %s: %s\n%s" % (ld["key"], label, "\n".join(log)))
                elif f:
                    killed += 1
                    print("killed  %s: %s" % (ld["key"], label))
                else:
                    print("SURVIVED %s: %s\n%s" % (ld["key"], label, "\n".join(log)))
        print("test_load_race --mutants: control %s; %d of %d killed, %d errors"
              % ("PASS" if cf == ce == 0 else "FAIL", killed, total, errs))
        return 0 if cf == ce == 0 and killed == total and errs == 0 else 1
    finally:
        rmtree(SCRATCH)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
