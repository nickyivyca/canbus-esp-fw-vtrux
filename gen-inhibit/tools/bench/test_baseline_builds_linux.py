#!/usr/bin/env python3
"""Harness test for baseline_builds.py, the Linux port of baseline_builds.ps1 (gen-inhibit
tester, 2026-11-16, the gen-inhibit reviewer's item 2), with real child processes: the
script runs against a fake launcher at gen-inhibit/vtrux_tools.py beside a fake tree (a git
repo), all in this run's scratch folder. The fake appends what it was run with (its
arguments, folder and a planted variable) to one log, in order; asked for `build <name>` it
makes <tree>/build/<name>, as the shared tooling's dev build does (shared/tools R31). No
ESP-IDF, no build.

Since port stage (b) (2026-11-28) each build is `vtrux_tools.py build <name>`, and the names
are the tree's own firmware/vtrux_build.json variants.

Checks:
  - the names are the tree's vtrux_build.json variants: a name only in the fake tree's file
    builds, a real variant missing from it is refused; a tree with no variants file is
    refused;
  - --bench <board> is exactly that WiCAN board's bench images, written out here, built in the
    suite's order (test_suite_gen_inhibit.py holds the suite to the same lists), each a variant
    of the real firmware/vtrux_build.json; no board, or another name, is refused; the suite's
    settings example names each one's build/<variant>/ in its gi_images text, for both boards
    (since 2026-12-04, with autoarm; the WiCAN Pro since 2026-12-29);
  - the .ps1 reads the same file and calls the launcher's build, with no defines table of
    its own (read from its text; its own test runs on Windows only), and each edit of its
    Windows mutant runner (test_baseline_builds_mutants.py) matches it exactly once;
  - each build runs check-env first, through the tree's own launcher, asked for check-env
    alone, from the worktree's root, with the shell's environment; then the same launcher's
    `build <name>`, from the worktree's root, with the shell's environment;
  - each build's log: git status and HEAD before, check-env's command, output and exit
    before the build command, start, end and seconds, the build's output and exit, and git
    status after;
  - a launcher that refuses, crashes, does not know check-env or is missing stops that build
    (exit 3, no build command for it, no build folder, the log says refused); a refusal then
    a failed build is still exit 3;
  - an existing build folder <tree>/build/<name> is refused (exit 2) and left as it was, the
    other builds go on; a failed build is exit 1, and an existing folder's 2 is not hidden
    by it;
  - an unknown name, no name, IDF_PATH unset, a tree that is not gen-inhibit/firmware, or a
    tree with no variants: exit 2, nothing run at all.

    python3.13 -B gen-inhibit/tools/bench/test_baseline_builds_linux.py [--mutants]

--mutants: each mutant of baseline_builds.py is a copy in this run's scratch folder with one
edit, run through GI_BLB_DIR; a check must fail on each, and the unmutated copy, the control,
must pass. A crash is not a kill.
"""
import json
import os
import re
import shutil
import subprocess
import sys

# no bytecode anywhere below this process: a child importing the pinned core must not write __pycache__
# into its read-only checkout (charge-interposer tester, 2026-11-16)
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.environ.get("GI_BLB_DIR") or HERE
sys.path.insert(0, HERE)
import gi_paths  # noqa: E402

SCRIPT = os.path.join(SRC, "baseline_builds.py")
REAL_VARIANTS = os.path.join(os.path.dirname(os.path.dirname(HERE)), "firmware", "vtrux_build.json")
SETTINGS_EXAMPLE = os.path.join(os.path.dirname(HERE), "suite_gen_inhibit.settings.example.json")
RESULTS = []
# each board's bench images' variants, in the suite's order
BENCH = {"wican_v3": ["man", "rt", "txabort", "abortwin", "rxq", "forceinh", "autoarm"],
         "wican_pro": ["pro_engmon", "pro_engmon_rt", "pro_engmon_uni_txabort", "pro_engmon_abortwin", "pro_engmon_rxq",
                       "pro_engmon_forceinh", "pro_engmon_autoarm"]}
# the fake tree's variants: the bench images' of both boards, fall, and one name no real file has
FAKE_VARIANTS = {**{n: {"GI_BOARD": "wican_pro"} for n in BENCH["wican_pro"]},
                 "man": {}, "rt": {"RESTART_GUARD_TEST": "1"}, "txabort": {"TWAI_PORT_TXABORT_PROBE": "1"},
                 "abortwin": {"GI_INSTRUMENT_ABORTWIN": "1"}, "rxq": {"GI_INSTRUMENT_RXQ": "1"},
                 "forceinh": {"GI_FORCE_INHIBIT": "1"},
                 "autoarm": {"GEN_INHIBIT_AUTOARM": "GEN_INHIBIT_INHIBIT"},
                 "fall": {"WICAN_FEATURE_MQTT": "ON"}, "onlyhere": {}}

FAKE = r'''#!%s -B
import json, os, sys
log = os.environ["BLB_LOG"]
WHO = "build" if sys.argv[1:2] == ["build"] else "launcher"
with open(log, "a", encoding="utf-8") as f:
    f.write(json.dumps({"who": WHO, "file": os.path.abspath(__file__), "argv": sys.argv[1:],
                        "cwd": os.getcwd(), "plant": os.environ.get("BLB_PLANT")}) + "\n")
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


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok)))
    print("  %-4s %s%s" % ("ok" if ok else "FAIL", name, "" if ok else "  [%s]" % (str(detail)[-400:],)))


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return path


def layout(d, launcher=True, variants=True):
    """d/repo, a git repo with gen-inhibit/firmware (the tree, with FAKE_VARIANTS in its
    vtrux_build.json unless not variants) and, unless not launcher, the fake
    gen-inhibit/vtrux_tools.py."""
    root = os.path.join(d, "repo")
    tree = os.path.join(root, "gen-inhibit", "firmware")
    write(os.path.join(tree, "CMakeLists.txt"), "# fake\n")
    if variants:
        write(os.path.join(tree, "vtrux_build.json"), json.dumps({"project": "fake", "variants": FAKE_VARIANTS}))
    write(os.path.join(root, ".gitignore"), "build/\n")
    if launcher:
        write(os.path.join(root, "gen-inhibit", "vtrux_tools.py"), FAKE % sys.executable)
    for args in (["init", "-q"], ["add", "-A"],
                 ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "fake"]):
        subprocess.run(["git", "-C", root] + args, check=True)
    return root, tree


def run(d, args, check_mode="ok", build_rc=0, launcher=True, idf_path=True, pre=(), tree_arg=None,
        variants=True):
    """baseline_builds.py with args after --tree/--out; pre: build folders made first."""
    root, tree = layout(d, launcher, variants)
    if tree_arg:    # a wrong tree that has everything else a tree has, so only its place refuses it
        write(os.path.join(tree_arg, "CMakeLists.txt"), "# fake\n")
        write(os.path.join(tree_arg, "vtrux_build.json"), json.dumps({"variants": FAKE_VARIANTS}))
    for n in pre:
        write(os.path.join(tree, "build", n, "keep.txt"), "made before\n")
    out = os.path.join(d, "out")
    log = os.path.join(d, "ran.jsonl")
    open(log, "w").close()
    env = dict(os.environ, BLB_LOG=log, BLB_PLANT="planted", BLB_CHECK=check_mode, BLB_BUILD_RC=str(build_rc))
    if idf_path:
        env["IDF_PATH"] = os.path.join(d, "idf")
    else:
        env.pop("IDF_PATH", None)
    p = subprocess.run([sys.executable, "-B", SCRIPT, "--tree", tree_arg or tree, "--out", out] + list(args),
                       env=env, capture_output=True, text=True, timeout=120)
    with open(log, encoding="utf-8") as f:
        ran = [json.loads(line) for line in f if line.strip()]
    logs = {}
    if os.path.isdir(out):
        for n in os.listdir(out):
            with open(os.path.join(out, n), encoding="utf-8", errors="replace") as f:
                logs[n[len("build_"):-len(".txt")]] = f.read()
    return {"rc": p.returncode, "out": p.stdout + p.stderr, "ran": ran, "logs": logs, "root": root, "tree": tree}


def who(r):
    return [x["who"] for x in r["ran"]]


def built(r, name):
    return os.path.isdir(os.path.join(r["tree"], "build", name))


def unnamed_builds(text, names):
    """The names whose build/<name>/ the settings example's gi_images text does not name."""
    return [n for n in names if "build/%s/" % n not in text]


def refused(label, r, names, launcher_calls):
    check("%s: exit 3" % label, r["rc"] == 3, "exit %s; %s" % (r["rc"], r["out"]))
    check("%s: no build command ran" % label, "build" not in who(r), who(r))
    check("%s: no build folder" % label, not any(built(r, n) for n in names))
    check("%s: the launcher was asked %d time(s)" % (label, launcher_calls),
          who(r).count("launcher") == launcher_calls, who(r))
    for n in names:
        lg = r["logs"].get(n, "")
        check("%s: build_%s.txt says refused and names no build command" % (label, n),
              "refused" in lg and "command: " not in lg, lg)


def cases(d):
    with open(REAL_VARIANTS, encoding="utf-8") as f:
        real = list(json.load(f)["variants"])
    # 17 since the implementor's s3probe and forcefb (twai_port pin 2026.12.04.4, 2026-12-04);
    # 18 since fstation (shared/wican W19's ON image, gen-inhibit/main b25fe99a, 2026-12-09);
    # 19 since autopassive (the parked truck steps, user Q53; gen-inhibit/main 7c593a3b, 2026-12-10);
    # 21 since errtime and errtimeap (trip 6's W measurement, Q58; gen-inhibit/main b5917a46 and c5203a16,
    # 2026-12-10); 22 since forceinh (spec 6.5 force-inhibit, Q91; gen-inhibit/implementor ac625397, 2026-12-13:
    # this branch merges with or after it); 35 since the WiCAN Pro's 13 pro_* variants (gen-inhibit/implementor
    # 7efe7e02 and b6a2dbac, 2026-12-29); 37 since abortarb and pro_abortarb (spec 12.4's abort in the arbitration
    # field, Q199; gen-inhibit/implementor 3afc2dd7, 2026-12-30); 38 since pro_engmon (the engine monitor
    # module, Q188; gen-inhibit/implementor fbf35787, 2026-12-30); 39 since pro_engmon23 (the module with the
    # other zero point of its cap, engine-monitor SPEC M6.3; gen-inhibit/implementor d7310aa1, 2026-12-31);
    # 50 since the eleven pro_engmon_* (the Pro's test images with both modules, spec 12.4 "Per board";
    # gen-inhibit/implementor 091494db, 2026-12-31)
    check("names: the real vtrux_build.json was read (23 variants of the OBD, 27 of the Pro)",
          (len([n for n in real if not n.startswith("pro_")]), len([n for n in real if n.startswith("pro_")])) == (23, 27),
          real)
    with open(SETTINGS_EXAMPLE, encoding="utf-8") as f:
        gi_images = json.load(f).get("gi_images", "")
    for board, names in BENCH.items():
        check("--bench %s: each one a variant of the real vtrux_build.json" % board, set(names) <= set(real),
              sorted(set(names) - set(real)))
        check("settings example: gi_images names build/<variant>/ for each --bench %s variant" % board,
              not unnamed_builds(gi_images, names), unnamed_builds(gi_images, names))
    # the same check on the text as it was before 2026-12-04, which it must fail
    without = gi_images.replace("build/autoarm/", "")
    check("broken: a gi_images text without build/autoarm/ is caught",
          unnamed_builds(without, BENCH["wican_v3"]) == ["autoarm"], unnamed_builds(without, BENCH["wican_v3"]))
    ps1 =open(os.path.join(HERE, "baseline_builds.ps1"), encoding="utf-8").read()
    check(".ps1: reads the tree's vtrux_build.json and has no defines table of its own",
          "vtrux_build.json" in ps1 and "$defs" not in ps1 and re.search(r"-D[A-Z_]+=", ps1) is None, "")
    check(".ps1: builds through the launcher's build, in build\\<name>, never idf.py",
          re.search(r"\$Launcher build \$b\b", ps1) is not None and 'Join-Path $Tree "build"' in ps1
          and "idf.py" not in ps1.split("param(")[1], "")
    import test_baseline_builds_mutants as WM
    counts = {name: ps1.count(old) for name, old, _new in WM.MUTANTS}
    check(".ps1: each of its Windows mutants' edits matches the .ps1 exactly once (%d)" % len(counts),
          len(counts) == len(WM.MUTANTS) and all(c == 1 for c in counts.values()),
          {k: v for k, v in counts.items() if v != 1})

    r = run(os.path.join(d, "ok"), ["--builds", "man,rt"])
    check("ok: exit 0", r["rc"] == 0, "exit %s; %s" % (r["rc"], r["out"]))
    check("ok: check-env before each build", who(r) == ["launcher", "build", "launcher", "build"], who(r))
    for i, x in enumerate(r["ran"]):
        check("ok: call %d is the tree's own launcher" % i,
              x["file"] == os.path.join(r["root"], "gen-inhibit", "vtrux_tools.py"), x["file"])
        check("ok: call %d ran from the worktree's root" % i, x["cwd"] == r["root"], x["cwd"])
        check("ok: call %d saw the shell's environment" % i, x["plant"] == "planted", x)
    check("ok: check-env asked alone, each time",
          [x["argv"] for x in r["ran"] if x["who"] == "launcher"] == [["check-env"]] * 2, r["ran"])
    check("ok: the launcher's build of man, then of rt, nothing else on the line",
          [x["argv"] for x in r["ran"] if x["who"] == "build"] == [["build", "man"], ["build", "rt"]], r["ran"])
    check("ok: each landed in build/<name>", built(r, "man") and built(r, "rt"), "")
    head = subprocess.run(["git", "-C", r["root"], "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    for n in ("man", "rt"):
        lg = r["logs"].get(n, "")
        check("ok: build_%s.txt has git status and HEAD before" % n, "git status before: [] HEAD %s" % head in lg, lg)
        check("ok: build_%s.txt has check-env's command, output and exit 0 before the build command" % n,
              "check-env: %s -B " % sys.executable in lg and "check-env: ok" in lg and "check-env exit: 0" in lg
              and 0 <= lg.find("check-env exit: 0") < lg.find("command: %s -B " % sys.executable), lg)
        check("ok: build_%s.txt names the build command" % n,
              "command: %s -B %s build %s (in %s)" % (sys.executable, os.path.join(r["root"], "gen-inhibit",
                                                                                   "vtrux_tools.py"), n, r["root"])
              in lg, lg)
        check("ok: build_%s.txt has the build's output, times and exit 0, then git status after" % n,
              "fake build: built" in lg and "start: " in lg and "seconds " in lg and "build exit: 0" in lg
              and "git status after: []" in lg, lg)

    for board, names in BENCH.items():
        r = run(os.path.join(d, "bench_" + board), ["--bench", board])
        check("--bench %s: builds that board's bench set in order, nothing else" % board,
              [x["argv"][1] for x in r["ran"] if x["who"] == "build"] == names and r["rc"] == 0,
              (r["rc"], [x["argv"] for x in r["ran"]], r["out"]))
    for label, args in (("no board", ["--bench"]), ("another name", ["--bench", "wican_obd"])):
        r = run(os.path.join(d, "bench_" + label.replace(" ", "_")), args)
        check("--bench with %s: exit 2, nothing run at all" % label, r["rc"] == 2 and r["ran"] == [] and not r["logs"],
              (r["rc"], who(r), r["out"]))
    r = run(os.path.join(d, "onlyhere"), ["--builds", "onlyhere"])
    check("names: a variant only in the tree's file builds (the file is read, not a table)",
          r["rc"] == 0 and [x["argv"] for x in r["ran"] if x["who"] == "build"] == [["build", "onlyhere"]],
          (r["rc"], r["out"]))
    r = run(os.path.join(d, "notintree"), ["--builds", "man,fslcan"])
    check("names: a real variant the tree's file does not list is refused, nothing run",
          r["rc"] == 2 and r["ran"] == [] and "fslcan" in r["out"], (r["rc"], who(r), r["out"]))
    check("names: the refusal names the tree's variants", "onlyhere" in r["out"], r["out"])

    for mode, label in (("refuse", "check-env refuses"), ("crash", "check-env crashes"),
                        ("unknown", "the launcher has no check-env")):
        refused(label, run(os.path.join(d, mode), ["--builds", "man,rt"], check_mode=mode), ("man", "rt"), 2)
    r = run(os.path.join(d, "nolauncher"), ["--builds", "man"], launcher=False)
    refused("no launcher", r, ("man",), 0)
    check("no launcher: build_man.txt names the missing launcher", "no launcher at" in r["logs"].get("man", ""))

    r = run(os.path.join(d, "mixed"), ["--builds", "man,rt"], check_mode="refuse_first", build_rc=1)
    check("refused then failed: exit 3, not hidden by the later failure", r["rc"] == 3, r["rc"])
    check("refused then failed: man not built, rt built after its own check-env",
          who(r) == ["launcher", "launcher", "build"] and not built(r, "man") and built(r, "rt"), who(r))
    r = run(os.path.join(d, "buildfail"), ["--builds", "man"], build_rc=1)
    check("the build fails: exit 1", r["rc"] == 1, r["rc"])
    check("the build fails: its exit logged", "build exit: 1" in r["logs"].get("man", ""), r["logs"])

    r = run(os.path.join(d, "exists"), ["--builds", "man,rt"], pre=("man",))
    check("an existing build folder: exit 2", r["rc"] == 2, (r["rc"], r["out"]))
    check("an existing build folder: left as it was, nothing run for it, rt built",
          os.listdir(os.path.join(r["tree"], "build", "man")) == ["keep.txt"]
          and who(r) == ["launcher", "build"] and built(r, "rt") and "man" not in r["logs"], (who(r), r["logs"].keys()))
    r = run(os.path.join(d, "exists_fail"), ["--builds", "man,rt"], pre=("man",), build_rc=1)
    check("an existing folder, then a failed build: exit 2, not hidden by the 1", r["rc"] == 2, r["rc"])

    for label, kw in (("an unknown name", dict(args=["--builds", "man,nosuch"])),
                      ("no name", dict(args=["--builds", ","])),
                      ("IDF_PATH unset", dict(args=["--builds", "man"], idf_path=False)),
                      ("a tree that is not gen-inhibit/firmware", dict(args=["--builds", "man"], tree_arg="REPO")),
                      ("a tree with no variants file", dict(args=["--builds", "man"], variants=False))):
        dd = os.path.join(d, "pre_" + re.sub(r"\W+", "_", label))
        if kw.get("tree_arg") == "REPO":
            kw["tree_arg"] = os.path.join(dd, "repo")
        r = run(dd, **kw)
        check("%s: exit 2, nothing run at all" % label, r["rc"] == 2 and r["ran"] == [] and not r["logs"],
              (r["rc"], who(r), r["out"]))


MUTANTS = [
    ("check-env not run", "        envrc = run_logged(env_cmd, root, log)\n", "        envrc = 0\n"),
    ("a refusal is ignored", "        if envrc != 0:\n", "        if False:\n"),
    ("only exit 1 is a refusal", "        if envrc != 0:\n", "        if envrc == 1:\n"),
    ("a refusal still builds", "            say(\"%s : check-env refused (exit %s), nothing built\" % (name, envrc))\n"
     "            return REFUSED_ENV\n", "            say(\"%s : check-env refused (exit %s), nothing built\" % (name, envrc))\n"),
    ("a missing launcher is not looked for", "        if not os.path.isfile(launcher):\n", "        if False:\n"),
    ("check-env from the tree, not the root", "        envrc = run_logged(env_cmd, root, log)\n",
     "        envrc = run_logged(env_cmd, tree, log)\n"),
    ("check-env asked with another command", '        env_cmd = [sys.executable, "-B", launcher, "check-env"]\n',
     '        env_cmd = [sys.executable, "-B", launcher, "check-env", "--quiet"]\n'),
    ("the launcher not the tree's own", '    launcher = os.path.join(os.path.dirname(tree), "vtrux_tools.py")\n',
     '    launcher = os.path.join(tree, "vtrux_tools.py")\n'),
    ("an existing folder is reused", "    if os.path.exists(d):\n", "    if False:\n"),
    ("the old build-tester folder looked at", '    return os.path.join(tree, "build", name)\n',
     '    return os.path.join(tree, "build-tester-" + name)\n'),
    ("the build command with --jobs", '        cmd = [sys.executable, "-B", launcher, "build", name]\n',
     '        cmd = [sys.executable, "-B", launcher, "build", name, "--jobs", "1"]\n'),
    ("the build command names another variant", '        cmd = [sys.executable, "-B", launcher, "build", name]\n',
     '        cmd = [sys.executable, "-B", launcher, "build", "man"]\n'),
    ("the build from the tree, not the root", "        code = run_logged(cmd, root, log)\n",
     "        code = run_logged(cmd, tree, log)\n"),
    ("names from a fixed table", "        known = variants(tree)\n",
     '        known = ["man", "man2", "rt", "rxq", "txabort", "abortwin", "flt", "autoarm", "fmqtt", "felm",'
     ' "fmqttelm", "fautopid", "frealdash", "fall", "fslcan"]\n'),
    ("a tree without variants accepted", '        raise ValueError("no variants in %s (%s: %s)" % (path, type(e).__name__, e))\n',
     "        v = {'man': {}}\n"),
    # the list itself is gi_board.py's since 2026-12-29: its mutants are test_gi_board.py's
    ("--bench misses the last one", 'list(gi_board.named(a.bench)["builds"].values()) if a.bench',
     'list(gi_board.named(a.bench)["builds"].values())[:-1] if a.bench'),
    ("--bench is always the OBD's", 'gi_board.named(a.bench)["builds"]', 'gi_board.named("wican_v3")["builds"]'),
    ("--bench builds by the images' names, not the variants'", '["builds"].values()) if a.bench', '["builds"]) if a.bench'),
    ("--bench with no board is the OBD's", 'metavar="BOARD", help=', 'metavar="BOARD", nargs="?", const="wican_v3", help='),
    ("a failed build exits 0", "    return 0 if code == 0 else FAILED\n", "    return 0\n"),
    ("a failure hides a refusal", "    for rc in (REFUSED_ENV, REFUSED, FAILED):\n", "    for rc in (FAILED, REFUSED_ENV, REFUSED):\n"),
    ("a failure hides an existing folder", "    for rc in (REFUSED_ENV, REFUSED, FAILED):\n",
     "    for rc in (REFUSED_ENV, FAILED, REFUSED):\n"),
    ("an unknown name goes on", "    if not names or bad:\n", "    if not names:\n"),
    ("IDF_PATH not looked at", '    if not os.environ.get("IDF_PATH"):\n', "    if False:\n"),
    ("any tree accepted", "        say(\"refused: %s is not a worktree's gen-inhibit/firmware; nothing built\" % tree)\n        return REFUSED\n",
     "        say(\"refused: %s is not a worktree's gen-inhibit/firmware; nothing built\" % tree)\n"),
    ("no git status before", '        log.write("git status before: [%s] HEAD %s\\n" % (st, git(tree, "rev-parse", "HEAD")))\n', ""),
    ("no git status after", '        log.write("git status after: [%s]\\n" % st)\n', ""),
    ("check-env's exit not logged", '        log.write("check-env exit: %s\\n" % envrc)\n', ""),
    ("the build's exit not logged", '        log.write("build exit: %s\\n" % code)\n', ""),
]


def mutants():
    base = gi_paths.scratch("mutants-baseline_builds_linux", start=__file__)
    src = open(os.path.join(HERE, "baseline_builds.py"), encoding="utf-8").read()
    killed = errors = 0
    for n, (name, old, new) in enumerate([("the control: the unmutated copy", None, None)] + MUTANTS):
        if old is not None and src.count(old) != 1:
            print("ERROR    m%d %s: edit matched %d times" % (n, name, src.count(old)))
            errors += 1
            continue
        d = os.path.join(base, "m%d" % n)
        os.makedirs(d)
        with open(os.path.join(d, "baseline_builds.py"), "w", encoding="utf-8", newline="\n") as f:
            f.write(src if old is None else src.replace(old, new))
        shutil.copy(os.path.join(HERE, "gi_board.py"), d)       # the script reads the one beside it
        r = subprocess.run([sys.executable, "-B", os.path.abspath(__file__)], capture_output=True, text=True,
                           env=dict(os.environ, GI_BLB_DIR=d), timeout=600)
        fails = [ln.strip() for ln in r.stdout.splitlines() if ln.strip().startswith("FAIL")]
        crashed = "Traceback" in r.stderr
        if old is None:
            ok = r.returncode == 0 and not fails and not crashed
            print("%s m0 %s  (exit %d)" % ("PASS    " if ok else "FAILED  ", name, r.returncode))
            if not ok:
                print(r.stdout[-1500:], r.stderr[-1500:])
                print("\nthe control FAILS: no mutant is judged")
                return 1
            continue
        dead = bool(fails) and not crashed
        killed += dead
        print("%s m%d %s  (%d FAIL%s)%s" % ("KILLED  " if dead else "SURVIVED", n, name, len(fails),
                                           ", CRASHED" if crashed else "", ("; " + fails[0][:90]) if fails else ""))
    print("\n%d of %d killed by a check, %d errors; the control passes" % (killed, len(MUTANTS), errors))
    return 0 if killed == len(MUTANTS) and not errors else 1


def main():
    d = gi_paths.scratch("test-baseline_builds_linux", start=__file__)
    try:
        cases(d)
    except Exception as e:      # noqa: BLE001 -- a crash is a failed check, never a pass
        check("the cases ran to their end", False, repr(e))
    fails = [n for n, ok in RESULTS if not ok]
    print("PASS, %d ok" % len(RESULTS) if not fails else "FAIL: %d of %d" % (len(fails), len(RESULTS)))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(mutants() if "--mutants" in sys.argv[1:] else main())
