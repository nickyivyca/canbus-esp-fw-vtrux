#!/usr/bin/env python3
"""Test of where two tools read the Vtrux CAN logs from after reverse-it's log move
(group B2; the gen-inhibit reviewer, 2026-12-18): interlock_bench.py's replay_log(), where
its replay cases read their logs, and replay_inhibit.py's DEFAULT_LOG.

    python3.13 -B gen-inhibit/tools/bench/test_can_logs_paths.py [--mutants]

Both tools need more to import than this test has (python-can and the host goldens; canre
and the models), so each piece is taken out of its file with ast: replay_log runs against
this folder's gi_paths, with REVERSE_IT_DIR a fake root in the worktree's scratch/ and a
pins file of the test's own; DEFAULT_LOG's expression is evaluated with REVERSE_IT_ROOT
that root. The fake root is <base>/sync/lib/reverse-it, so its
../../CANLogs/VtruxLogs is in <base>. Checks:
  1. every log replay_stimulus_delta.REPLAYS names: a base name is the file in
     ../../CANLogs/VtruxLogs/; a name with a "/" is that path from the root;
  2. a log whose bytes match its pin (old key projects/vtrux/logs/<name>) is read from
     ../../CANLogs/VtruxLogs/; the old folder's copy, with other bytes, is not;
  3. a log whose bytes differ from its pin is refused, as gi_paths.PathsError;
  4. replay_inhibit's DEFAULT_LOG is ../../CANLogs/VtruxLogs/generator-on-then-off.log
     from the root.

--mutants: each edit must fail a check; the unmutated copies, first, must pass.
"""
import ast
import hashlib
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gi_paths  # noqa: E402

FILES = {"interlock_bench.py": os.path.join(HERE, "interlock_bench.py"),
         "replay_inhibit.py": os.path.normpath(os.path.join(HERE, "..", "replay_inhibit.py"))}
RSD_DIR = os.path.normpath(os.path.join(HERE, "..", "..", "test", "gen_inhibit_host"))
FAILS = []

RL = 'gi_paths.project(*log.split("/")) if "/" in log else gi_paths.capture(log)'
DL = 'os.path.normpath(os.path.join(REVERSE_IT_ROOT, "..", "..", "CANLogs", "VtruxLogs",'
MUTANTS = [
    ("replay_log: every log from projects/vtrux/logs/ again", "interlock_bench.py", RL,
     'gi_paths.project("projects", "vtrux", "logs", *log.split("/"))'),
    ("replay_log: a base name not checked against its pin", "interlock_bench.py", RL,
     'gi_paths.project(*log.split("/")) if "/" in log else os.path.join(gi_paths.can_logs_dir(), log)'),
    ("replay_log: a path name read as a base name", "interlock_bench.py", RL,
     'gi_paths.capture(os.path.basename(log))'),
    ("DEFAULT_LOG in projects/vtrux/logs/ again", "replay_inhibit.py", DL,
     'os.path.normpath(os.path.join(REVERSE_IT_ROOT, "projects", "vtrux", "logs",'),
    ("DEFAULT_LOG one folder up, not two", "replay_inhibit.py", DL,
     'os.path.normpath(os.path.join(REVERSE_IT_ROOT, "..", "CANLogs", "VtruxLogs",'),
]


def check(label, ok, detail=""):
    print("%s %s%s" % ("ok  " if ok else "FAIL", label, "" if ok else "  -- %s" % (detail,)))
    if not ok:
        FAILS.append(label)


def replay_log_from(text):
    """replay_log, compiled from interlock_bench.py's text, with this folder's gi_paths."""
    fn = [n for n in ast.parse(text).body if isinstance(n, ast.FunctionDef) and n.name == "replay_log"]
    if len(fn) != 1:
        raise SystemExit("interlock_bench.py has %d replay_log functions" % len(fn))
    ns = {"gi_paths": gi_paths, "os": os}
    exec(compile(ast.Module(body=fn, type_ignores=[]), "interlock_bench.py", "exec"), ns)
    return ns["replay_log"]


def default_log_from(text, root):
    """replay_inhibit.py's DEFAULT_LOG, its expression evaluated with REVERSE_IT_ROOT root."""
    a = [n for n in ast.parse(text).body if isinstance(n, ast.Assign)
         and any(isinstance(t, ast.Name) and t.id == "DEFAULT_LOG" for t in n.targets)]
    if len(a) != 1:
        raise SystemExit("replay_inhibit.py has %d DEFAULT_LOG assignments" % len(a))
    return eval(compile(ast.Expression(a[0].value), "replay_inhibit.py", "eval"),
                {"os": os, "REVERSE_IT_ROOT": root})


def checks(texts):
    sys.path.insert(0, RSD_DIR)
    import replay_stimulus_delta as RSD
    base = gi_paths.scratch("test-can-logs-paths")
    root = os.path.join(base, "sync", "lib", "reverse-it")
    logs = os.path.normpath(os.path.join(root, "..", "..", "CANLogs", "VtruxLogs"))
    for d in (os.path.join(root, "canre"), os.path.join(root, "projects", "vtrux", "logs"), logs):
        os.makedirs(d)
    with open(os.path.join(logs, "a.log"), "wb") as f:
        f.write(b"the log\n")
    with open(os.path.join(root, "projects", "vtrux", "logs", "a.log"), "wb") as f:
        f.write(b"an old copy\n")
    pins = os.path.join(base, "pins.json")
    with open(pins, "w", encoding="utf-8") as f:
        json.dump({"files": {"projects/vtrux/logs/a.log": hashlib.sha256(b"the log\n").hexdigest()}}, f)
    saved = os.environ.get("REVERSE_IT_DIR"), gi_paths.PINS_FILE
    os.environ["REVERSE_IT_DIR"] = root
    gi_paths.PINS_FILE = pins
    try:
        replay_log = replay_log_from(texts["interlock_bench.py"])
        got = {}
        for _n, log, *_ in RSD.REPLAYS:
            try:
                got[log] = replay_log(log)
            except Exception as e:      # noqa: BLE001
                got[log] = "%s: %s" % (type(e).__name__, e)
        want = {log: (os.path.join(root, *log.split("/")) if "/" in log else os.path.join(logs, log))
                for _n, log, *_ in RSD.REPLAYS}
        check("replay_log: every REPLAYS log, a base name in ../../CANLogs/VtruxLogs/, a path from the reverse-it root",
              got == want and any("/" in k for k in want) and any("/" not in k for k in want),
              sorted((k, got[k]) for k in want if got.get(k) != want[k])[:3])
        check("replay_log: a log matching its pin (old key projects/vtrux/logs/a.log) is read from "
              "../../CANLogs/VtruxLogs/", replay_log("a.log") == os.path.join(logs, "a.log"), replay_log("a.log"))
        with open(os.path.join(logs, "a.log"), "ab") as f:
            f.write(b"changed\n")
        try:
            replay_log("a.log")
            e = None
        except Exception as x:          # noqa: BLE001
            e = x
        check("replay_log: a log whose bytes differ from its pin is refused, as gi_paths.PathsError naming the old key",
              isinstance(e, gi_paths.PathsError) and "projects/vtrux/logs/a.log" in str(e), repr(e))
        dl = default_log_from(texts["replay_inhibit.py"], root)
        check("replay_inhibit: DEFAULT_LOG is ../../CANLogs/VtruxLogs/generator-on-then-off.log from the root",
              dl == os.path.join(logs, "generator-on-then-off.log"), dl)
    finally:
        if saved[0] is None:
            os.environ.pop("REVERSE_IT_DIR", None)
        else:
            os.environ["REVERSE_IT_DIR"] = saved[0]
        gi_paths.PINS_FILE = saved[1]
        gi_paths.remove_tree(base)


def main():
    texts = {f: open(p, encoding="utf-8").read() for f, p in FILES.items()}
    if "--in-dir" in sys.argv[1:]:
        d = sys.argv[sys.argv.index("--in-dir") + 1]
        texts = {f: open(os.path.join(d, f), encoding="utf-8").read() for f in FILES}
    if "--mutants" not in sys.argv[1:]:
        checks(texts)
        print("%d FAIL" % len(FAILS) if FAILS else "all ok")
        return 1 if FAILS else 0
    killed, errors = 0, 0
    d = gi_paths.scratch("mutants-can-logs-paths")
    try:
        for i, (name, f, old, new) in enumerate([("the control: the unmutated copies", None, None, None)] + MUTANTS):
            if old is not None and texts[f].count(old) != 1:
                print("ERROR    m%d %s: the edit matches %d times in %s" % (i, name, texts[f].count(old), f))
                errors += 1
                continue
            md = os.path.join(d, "m%d" % i)
            os.makedirs(md)
            for g, t in texts.items():
                with open(os.path.join(md, g), "w", encoding="utf-8") as fh:
                    fh.write(t.replace(old, new) if g == f else t)
            r = subprocess.run([sys.executable, "-B", os.path.abspath(__file__), "--in-dir", md],
                               capture_output=True, text=True, timeout=300)
            fails = [ln for ln in r.stdout.splitlines() if ln.startswith("FAIL")]
            crashed = "Traceback" in r.stderr
            if old is None:
                ok = r.returncode == 0 and not fails and not crashed
                print("%s m0 %s" % ("PASS    " if ok else "FAILED  ", name))
                if not ok:
                    print(r.stdout[-1500:] + r.stderr[-1500:])
                    return 1
                continue
            dead = bool(fails) and not crashed
            killed += dead
            print("%s m%d %s%s" % ("KILLED  " if dead else "SURVIVED", i, name,
                                   ("  (%s)" % fails[0][5:100]) if fails else (", CRASHED" if crashed else "")))
    finally:
        gi_paths.remove_tree(d)
    print("\n%d of %d killed by a check, %d errors; the control passes" % (killed, len(MUTANTS), errors))
    return 0 if killed == len(MUTANTS) and not errors else 1


if __name__ == "__main__":
    sys.exit(main())
