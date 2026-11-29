#!/usr/bin/env python3
"""Tests for baseline_builds.ps1's check-env step (port step 1d), with real child processes:
Windows PowerShell runs the script against a fake ESP-IDF (an export.ps1 that marks the
shell exported) and a fake launcher at gen-inhibit/vtrux_tools.py beside the tree, whose
`build <name>` makes <tree>/build/<name> (shared/tools R31; port stage (b), 2026-11-28),
all written in scratch/. Each fake appends what it was run with (its arguments, folder and
the variables it watches) to one log, in the order they ran. No ESP-IDF, no build. Windows
only.

    py -3.14 -B gen-inhibit/tools/bench/test_baseline_builds.py

The can-fail is the point of the step: a launcher that refuses (exit 1), crashes (a
traceback), does not know check-env (exit 2) or is not there stops that build: no build
folder, idf.py never run, the script exits 3, and a later build's failure does not hide it.
When check-env passes, each build runs it first, after the export, through the tree's own
launcher, from its worktree's root, with the shell's environment as it is (a planted
variable, and IDF_TOOLS_PATH as set); then the same launcher's `build <name>`, from the
same root, builds into build\\<name>. A name the tree's vtrux_build.json does not list,
and an existing build\\<name>, each exit 2, the other builds going on.

Gen-inhibit tester, 2026-11-04 (port step 1d); the build command, 2026-11-28.
"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gi_paths  # noqa: E402

SCRIPT = os.path.join(HERE, "baseline_builds.ps1")
WATCH = ("BLB_EXPORTED", "IDF_TOOLS_PATH", "BLB_PLANT")
fails = []
oks = 0

FAKE = r'''
import json, os, sys
WATCH = %r
WHO = "build" if sys.argv[1:2] == ["build"] else "launcher"
log = os.environ["BLB_LOG"]
with open(log, "a", encoding="utf-8") as f:
    f.write(json.dumps({"who": WHO, "file": os.path.abspath(__file__), "argv": sys.argv[1:],
                        "cwd": os.getcwd(), "env": {k: os.environ.get(k) for k in WATCH}}) + "\n")
if WHO == "build":
    os.makedirs(os.path.join(os.path.dirname(os.path.abspath(__file__)), "firmware", "build", sys.argv[2]))
    print("fake build: built")
    sys.exit(int(os.environ.get("BLB_BUILD_RC", "0")))
mode = os.environ.get("BLB_CHECK", "ok")
if mode == "refuse_first":
    n = sum(1 for line in open(log, encoding="utf-8") if '"who": "launcher"' in line)
    mode = "refuse" if n == 1 else "ok"
if sys.argv[1:] != ["check-env"] or mode == "unknown":
    print("unknown command %%r" %% sys.argv[1:])
    sys.exit(2)
if mode == "crash":
    raise KeyError("IDF_TOOLS_PATH")
if mode == "refuse":
    print("refused: IDF_TOOLS_PATH")
    sys.exit(1)
print("check-env: ok")
'''

EXPORT = ('$env:BLB_EXPORTED = "1"\n'
          "Add-Content -Encoding ascii -Path $env:BLB_LOG -Value '{\"who\": \"export\"}'\n")


def check(name, cond, detail=""):
    global oks
    if cond:
        oks += 1
        print("ok   %s" % name)
    else:
        fails.append(name)
        print("FAIL %s  -- %s" % (name, detail))


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return path


def layout(d, launcher=True):
    """A worktree root d/repo with gen-inhibit/firmware (the tree, with its variants file)
    and, unless not launcher, the fake gen-inhibit/vtrux_tools.py; and a fake ESP-IDF in
    d/idf (its export.ps1 only: since port stage (b) no build calls idf.py itself)."""
    root = os.path.join(d, "repo")
    tree = os.path.join(root, "gen-inhibit", "firmware")
    write(os.path.join(tree, "CMakeLists.txt"), "# fake\n")
    write(os.path.join(tree, "vtrux_build.json"),
          json.dumps({"project": "fake", "variants": {"man": {}, "rt": {"RESTART_GUARD_TEST": "1"}}}))
    if launcher:
        write(os.path.join(root, "gen-inhibit", "vtrux_tools.py"), FAKE % (WATCH,))
    write(os.path.join(d, "idf", "export.ps1"), EXPORT)
    for args in (["init", "-q"], ["add", "-A"],
                 ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "fake"]):
        subprocess.run(["git", "-C", root] + args, check=True)
    return root, tree


def run(d, builds, check_mode="ok", build_rc=0, launcher=True, pre=()):
    root, tree = layout(d, launcher)
    for n in pre:
        write(os.path.join(tree, "build", n, "keep.txt"), "made before\n")
    out = os.path.join(d, "out")
    log = os.path.join(d, "ran.jsonl")
    open(log, "w").close()
    env = dict(os.environ, BLB_LOG=log, BLB_PLANT="planted", BLB_CHECK=check_mode,
               BLB_BUILD_RC=str(build_rc), IDF_PATH=os.path.join(d, "idf"),
               IDF_TOOLS_PATH=os.path.join(d, "tools-5.4.2"),
               GI_IDF_PYTHON=os.path.dirname(sys.executable))
    env.pop("BLB_EXPORTED", None)
    cmd = "& '%s' -Tree '%s' -Out '%s' -Builds %s; exit $LASTEXITCODE" % (SCRIPT, tree, out, builds)
    p = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd],
                       env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
    with open(log, encoding="utf-8") as f:
        ran = [json.loads(line) for line in f if line.strip()]
    logs = {}
    for name in builds.split(","):
        p_ = os.path.join(out, "build_%s.txt" % name)
        if os.path.exists(p_):
            with open(p_, encoding="utf-8-sig", errors="replace") as f:
                logs[name] = f.read()
    return {"rc": p.returncode, "out": p.stdout + p.stderr, "ran": ran, "logs": logs,
            "root": root, "tree": tree}


def who(r):
    return [x["who"] for x in r["ran"]]


def built(r, name):
    return os.path.isdir(os.path.join(r["tree"], "build", name))


def refused(label, r, names, launcher_calls):
    check("%s: exit 3" % label, r["rc"] == 3, "exit %s; %s" % (r["rc"], r["out"][-600:]))
    check("%s: no build command ran" % label, "build" not in who(r), who(r))
    check("%s: no build folder" % label, not any(built(r, n) for n in names))
    check("%s: the launcher was asked %d time(s)" % (label, launcher_calls),
          who(r).count("launcher") == launcher_calls, who(r))
    for n in names:
        lg = r["logs"].get(n, "")
        check("%s: build_%s.txt says refused and names no build command" % (label, n),
              "refused" in lg and "command: " not in lg, lg[-400:])


def main():
    if os.name != "nt":
        print("SKIP: Windows PowerShell only")
        return 0
    d = gi_paths.scratch("baseline-builds-test")

    r = run(os.path.join(d, "ok"), "man,rt")
    check("ok: exit 0", r["rc"] == 0, "exit %s; %s" % (r["rc"], r["out"][-600:]))
    check("ok: export, then check-env before each build",
          who(r) == ["export", "launcher", "build", "launcher", "build"], who(r))
    calls = [x for x in r["ran"] if x["who"] != "export"]
    want_file = os.path.normcase(os.path.join(r["root"], "gen-inhibit", "vtrux_tools.py"))
    for i, x in enumerate(calls):
        check("ok: call %d is the tree's own launcher" % i, os.path.normcase(x["file"]) == want_file, x["file"])
        check("ok: call %d ran from the worktree's root" % i,
              os.path.normcase(x["cwd"]) == os.path.normcase(r["root"]), x["cwd"])
        check("ok: call %d ran in the exported shell" % i, x["env"]["BLB_EXPORTED"] == "1", x["env"])
        check("ok: call %d saw IDF_TOOLS_PATH as set" % i,
              x["env"]["IDF_TOOLS_PATH"] == os.path.join(d, "ok", "tools-5.4.2"), x["env"])
        check("ok: call %d saw the planted variable" % i, x["env"]["BLB_PLANT"] == "planted", x["env"])
    check("ok: check-env asked alone, each time",
          [x["argv"] for x in calls if x["who"] == "launcher"] == [["check-env"]] * 2, calls)
    check("ok: the launcher's build of man, then of rt, each into build\\<name>",
          [x["argv"] for x in calls if x["who"] == "build"] == [["build", "man"], ["build", "rt"]]
          and built(r, "man") and built(r, "rt"), calls)
    for n in ("man", "rt"):
        lg = r["logs"].get(n, "")
        check("ok: build_%s.txt has check-env's output and exit 0 before the build command" % n,
              "check-env: ok" in lg and "check-env exit: 0" in lg
              and 0 <= lg.find("check-env exit: 0") < lg.find("command: py -3.14 -B ")
              and ("build %s (in " % n) in lg and "build exit: 0" in lg, lg[-500:])

    r = run(os.path.join(d, "unknown_name"), "man,fslcan")
    check("a name the tree's vtrux_build.json does not list: exit 2, the others built",
          r["rc"] == 2 and [x["argv"] for x in r["ran"] if x["who"] == "build"] == [["build", "man"]],
          (r["rc"], r["ran"], r["out"][-400:]))
    r = run(os.path.join(d, "exists"), "man,rt", pre=("man",))
    check("an existing build\\man: exit 2, left as it was, nothing run for it, rt built",
          r["rc"] == 2 and os.listdir(os.path.join(r["tree"], "build", "man")) == ["keep.txt"]
          and [x["argv"] for x in r["ran"] if x["who"] == "build"] == [["build", "rt"]],
          (r["rc"], r["ran"]))

    for mode, label in (("refuse", "check-env refuses"), ("crash", "check-env crashes"),
                        ("unknown", "the launcher has no check-env")):
        refused(label, run(os.path.join(d, mode), "man,rt", check_mode=mode), ("man", "rt"), 2)

    r = run(os.path.join(d, "nolauncher"), "man", launcher=False)
    refused("no launcher", r, ("man",), 0)
    check("no launcher: build_man.txt names the missing launcher",
          "no launcher at" in r["logs"].get("man", ""), r["logs"].get("man", "")[-300:])

    r = run(os.path.join(d, "mixed"), "man,rt", check_mode="refuse_first", build_rc=1)
    check("refused then failed: exit 3, the refusal not hidden by the later build's exit 1",
          r["rc"] == 3, "exit %s" % r["rc"])
    check("refused then failed: man not built, rt built after its own check-env",
          who(r) == ["export", "launcher", "launcher", "build"] and not built(r, "man") and built(r, "rt"), who(r))

    r = run(os.path.join(d, "buildfail"), "man", build_rc=1)
    check("check-env passes, the build fails: exit 1", r["rc"] == 1, "exit %s" % r["rc"])

    print("%d ok, %d failed%s" % (oks, len(fails), (": " + ", ".join(fails)) if fails else ""))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
