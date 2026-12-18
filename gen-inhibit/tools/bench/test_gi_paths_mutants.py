#!/usr/bin/env python3
"""Mutants of gi_paths.py; test_gi_paths.py must fail on each BY A CHECK. A crash is
not a kill (a FAIL whose detail starts CRASH does not count), and an edit that does
not apply is an error. Each mutant is a copy of gi_paths.py in the worktree's
scratch/ with one edit, run through GI_PATHS_DIR. Gen-inhibit tester, 2026-10-22.

    py -3.14 -B test_gi_paths_mutants.py
"""
import os
import shutil
import subprocess
import sys
import gi_paths  # noqa: E402  scratch/ folders (harness-defects row, 2026-10-24)

HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = "gi_paths.py"
MUTANTS = [
    ("unset REVERSE_IT_DIR falls back to the cwd",
     '    if not v:\n        raise PathsError("REVERSE_IT_DIR is not set',
     '    if not v:\n        v = os.getcwd()\n    if False:\n        raise PathsError("REVERSE_IT_DIR is not set'),
    ("a root without canre/ and projects/ accepted",
     '    if not (os.path.isdir(os.path.join(v, "canre")) and os.path.isdir(os.path.join(v, "projects"))):',
     '    if False:'),
    ("GI_FW_TOOLS no longer retired", '    "GI_FW_TOOLS": "the bench tools find gen-inhibit/tools/ as their parent folder",\n', ""),
    ("the retired check not run on import", "\ncheck_retired()\n", "\n"),
    ("runs() inside the repo", '    return data_dir("runs", *parts)', '    return os.path.join(repo_root(), "runs", *parts)'),
    # pins: the checks are shared/bench's vtrux_bench/pins.py since tag 2026.12.04.2 (group
    # (b) item 11), with its own mutants there (tests/test_pins.py); these are gen-inhibit's
    # wrappers around it
    ("verify never asks the shared check", "        P.verify(rel, load_pins(), reverse_it_dir())\n",
     "        pass\n"),
    ("verify lets the shared PinError through",
     '        P.verify(rel, load_pins(), reverse_it_dir())\n    except P.PinError as e:',
     '        P.verify(rel, load_pins(), reverse_it_dir())\n    except ImportError as e:'),
    ("verify loads the shared module with REVERSE_IT_DIR unset",
     '    if not os.environ.get("REVERSE_IT_DIR", "").strip():\n        return path\n    rel = _rel(path)\n',
     '    pins_core()\n    if not os.environ.get("REVERSE_IT_DIR", "").strip():\n        return path\n    rel = _rel(path)\n'),
    # the CAN logs in ../../CANLogs/VtruxLogs/ under their old pin keys (2026-12-18)
    ("capture reads projects/vtrux/logs/ again", "    return verify(os.path.join(can_logs_dir(), name))",
     '    return verify(project("projects", "vtrux", "logs", name))'),
    ("the CAN logs one folder up, not two", 'CAN_LOGS = ("..", "..", "CANLogs", "VtruxLogs")',
     'CAN_LOGS = ("..", "CANLogs", "VtruxLogs")'),
    ("capture takes a name with a folder",
     '    if not name or name in (".", "..") or os.path.basename(name) != name or "/" in name:',
     "    if not name:"),
    ("a CAN log outside the root passes verify unchecked", "        return path if old is None else _verify_as(path, old)",
     "        return path"),
    ("a CAN log looked up under its new place, which has no pin", 'OLD_LOGS_KEY = "projects/vtrux/logs/"',
     'OLD_LOGS_KEY = "CANLogs/VtruxLogs/"'),
    ("a CAN log's pin check lets the shared PinError through",
     "        P.verify(name, {os.path.normcase(name): want}, os.path.dirname(os.path.abspath(path)))\n"
     "    except P.PinError as e:",
     "        P.verify(name, {os.path.normcase(name): want}, os.path.dirname(os.path.abspath(path)))\n"
     "    except ImportError as e:"),
    ("--pin reads a CAN log from projects/vtrux/logs/",
     "    p = os.path.join(can_logs_dir(), r[len(OLD_LOGS_KEY):]) if r.startswith(OLD_LOGS_KEY) else project(r)",
     "    p = project(r)"),
    ("pinned_tree never asks the shared check", "        P.verify_tree(rel, load_pins(), reverse_it_dir())\n",
     "        pass\n"),
    ("a folder with no pin passes",
     "        P.verify_tree(rel, load_pins(), reverse_it_dir())\n    except P.PinError as e:\n",
     "        P.verify_tree(rel, load_pins(), reverse_it_dir())\n    except P.PinError as e:\n"
     "        if 'no tree pin' in str(e):\n            return path\n"),
    ("pinned_tree lets the shared PinError through",
     "        P.verify_tree(rel, load_pins(), reverse_it_dir())\n    except P.PinError as e:\n",
     "        P.verify_tree(rel, load_pins(), reverse_it_dir())\n    except ImportError as e:\n"),
    ("a folder outside the root passes", '    if rel is None:\n        raise PathsError("no tree pin',
     '    if rel is None:\n        return path\n        raise PathsError("no tree pin'),
    ("load_pins reads the shared module's folder, not PINS_FILE", "    return pins_core().load(PINS_FILE)",
     '    return pins_core().load(os.path.join(HERE, "pins.json"))'),
    ("tree_digest drops its exclude list", "    return pins_core().tree_digest(path, exclude)",
     "    return pins_core().tree_digest(path)"),
    ("sha256_file hashes the path, not the bytes", "    return pins_core().sha256_file(path)",
     "    return hashlib.sha256(path.encode()).hexdigest()"),
    ("the pin checks taken outside a git worktree from any vtrux_bench",
     "    if not in_worktree():\n        raise PathsError(\"%s is in no git worktree, and the pin checks",
     "    if False:\n        raise PathsError(\"%s is in no git worktree, and the pin checks"),
    ("the pin checks not from the pinned checkout",
     "        core_pin().use_bench()\n        from vtrux_bench import pins as P\n",
     "        import types\n        P = types.ModuleType('pins')\n        P.__file__ = os.path.join(HERE, 'pins_copy.py')\n"
     "        exec(open(P.__file__).read(), P.__dict__)\n"),
    # scratch folders (harness-defects row, 2026-10-24)
    # since port step 4 item 3 the per-run part is shared/bench scratch.make's
    ("scratch has no per-run part", '    d = scratch_core().make(d, time.strftime("%Y%m%dT%H%M%S"), out=_say(None))\n',
     '    os.makedirs(d, exist_ok=True)\n'),
    ("scratch in the system temp folder",
     '    d = os.path.join(worktree_of(start or HERE), "scratch", "gen-inhibit-tests", name)',
     '    d = os.path.join(os.environ.get("TEMP") or "/tmp", "gen-inhibit-tests", name)'),
    ("worktree_of counts up instead of finding .git",
     '        if os.path.exists(os.path.join(d, ".git")):\n            return d\n',
     '        return os.path.normpath(os.path.join(d, "..", "..", ".."))\n'),
    # the project layout (port step 0d, 2026-10-26)
    ("project_root three up, as tools/gen_inhibit/bench/ was",
     '    return os.path.normpath(os.path.join(HERE, "..", ".."))',
     '    return os.path.normpath(os.path.join(HERE, "..", "..", ".."))'),
    ("repo_root is the project folder", "    return os.path.dirname(project_root())", "    return project_root()"),
    ("firmware_root is the project folder", '    return os.path.join(project_root(), "firmware")',
     "    return project_root()"),
    ("old_path keeps firmware/", '(("firmware/", ""),', '(("firmware/", "firmware/"),'),
    ("old_path keeps the tools folder flat", '("tools/", "tools/gen_inhibit/")', '("tools/", "tools/")'),
    ("path_at never maps into gen-inhibit/", "    if has(moved):\n        return moved\n", ""),
    ("path_at always maps into gen-inhibit/", "    return old if old is not None and has(old) else moved",
     "    return moved"),
    ("path_at takes the old place without asking git",
     "    return old if old is not None and has(old) else moved", "    return old if old is not None else moved"),
    # canre from the pin (the canre-pin step, 2026-10-26)
    ("use_canre takes canre from the reverse-it root again",
     "    import canre_pin\n    try:\n        return canre_pin.use()\n",
     "    import canre_pin\n    root = reverse_it_dir()\n    sys.path.insert(0, root)\n    return root\n    try:\n"
     "        return canre_pin.use()\n"),
    ("use_canre also puts the reverse-it root on sys.path",
     "    import canre_pin\n    try:\n        return canre_pin.use()\n",
     "    import canre_pin\n    sys.path.append(reverse_it_dir())\n    try:\n        return canre_pin.use()\n"),
    # the host's tshark (2026-11-12)
    ("tshark: GI_TSHARK ignored", '    if environ.get("GI_TSHARK"):\n        return environ["GI_TSHARK"]\n', ""),
    ("tshark: Windows' folder everywhere", '    if platform == "win32":\n        return TSHARK_WINDOWS\n',
     "    return TSHARK_WINDOWS\n"),
    ("tshark: PATH not searched", '    return which("tshark") or "tshark"', '    return "tshark"'),
    ("tshark: None when not on PATH", '    return which("tshark") or "tshark"', '    return which("tshark")'),
]
# Mutants that change nothing off Windows, so no check can kill them there. They run on
# Windows and are named, not counted, elsewhere (2026-11-12: the bench host is Linux).
# "pins looked up case-sensitively" was one until the pins moved to shared/bench (tag
# 2026.12.04.2); the case folding is the shared load()'s now, tested there.
WINDOWS_ONLY = {}


def run_test(d):
    r = subprocess.run([sys.executable, "-B", os.path.join(HERE, "test_gi_paths.py")], capture_output=True, text=True,
                       env=dict(os.environ, GI_PATHS_DIR=d), cwd=d)
    fails = [l.strip() for l in r.stdout.splitlines() if l.startswith("FAIL  ")]
    crashed = "Traceback" in r.stderr
    dead = bool(fails) and not crashed and not all(" CRASH " in f for f in fails)
    return dead, crashed, fails, r.returncode


def copy_tree(base, name, text):
    """A copy laid out as the repo is (gen-inhibit/tools/bench/), so project_root,
    repo_root and fw_tools resolve as they do in place; the folder of the copied gi_paths.py."""
    d = os.path.join(base, name, "gen-inhibit", "tools", "bench")
    gi_paths.remove_tree(os.path.join(base, name))
    os.makedirs(d)
    open(os.path.join(d, TARGET), "w", encoding="utf-8", newline="").write(text)
    shutil.copy(os.path.join(HERE, "pins.json"), d)
    # in a worktree gi_paths takes the shared scratch helper through gi_core_pin.py beside it
    # (port step 4 item 3)
    shutil.copy(os.path.join(HERE, "gi_core_pin.py"), d)
    # a copy of the pinned vtrux_bench/pins.py, unused unless a mutant loads it in place of
    # the pinned checkout's (group (b) item 11)
    import gi_core_pin
    shutil.copy(os.path.join(gi_core_pin.check()["folder"], "vtrux_bench", "pins.py"), os.path.join(d, "pins_copy.py"))
    open(os.path.join(os.path.dirname(d), "suite_gen_inhibit.py"), "w").close()
    return d


def main():
    base = gi_paths.scratch("mutants-gi_paths")
    src = open(os.path.join(HERE, TARGET), encoding="utf-8", newline="").read()
    killed = errors = 0
    dead, crashed, fails, rc = run_test(copy_tree(base, "control", src))
    control_ok = rc == 0 and not fails
    print("%s control: the unmutated copy, laid out as the repo  (exit %d, %d FAIL)%s"
          % ("PASS    " if control_ok else "FAILED  ", rc, len(fails), "".join("\n           " + f[:130] for f in fails[:3])))
    skipped = 0
    for n, (name, old, new) in enumerate(MUTANTS, 1):
        if name in WINDOWS_ONLY and os.name != "nt":
            print("SKIPPED  m%d %s: %s" % (n, name, WINDOWS_ONLY[name]))
            skipped += 1
            continue
        if src.count(old) != 1:
            print("ERROR    m%d %s: edit matched %d times" % (n, name, src.count(old)))
            errors += 1
            continue
        d = copy_tree(base, "m%d" % n, src.replace(old, new))
        dead, crashed, fails, rc = run_test(d)
        killed += dead
        print("%s m%d %s  (exit %d, %d FAIL%s)%s" % ("KILLED  " if dead else "SURVIVED", n, name, rc, len(fails),
                                                 ", CRASHED" if crashed else "",
                                                 "".join("\n           " + f[:130] for f in fails[:3])))
    gi_paths.remove_tree(base)
    print("\n%d of %d killed by a check (%d skipped off Windows, named above), %d errors; the control %s"
          % (killed, len(MUTANTS) - skipped, skipped, errors, "passes" if control_ok else "DOES NOT PASS"))
    return 0 if killed == len(MUTANTS) - skipped and not errors and control_ok else 1


if __name__ == "__main__":
    sys.exit(main())
