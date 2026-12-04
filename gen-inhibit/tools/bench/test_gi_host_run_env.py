#!/usr/bin/env python3
"""Test that gi_host_run.sh's --shim and --signals give the remote its REVERSE_IT_DIR.

The shim's Makefile (build_longarm.py) and test_signals.py (project_dir.py) take the
reverse-it folder from $REVERSE_IT_DIR with no default, and the shell an ssh command runs
in on madhouse-debian does not have it, so both modes stopped there unless it was set by
hand (port step 0d finding 5, 2026-10-26). RROOT names the folder on the remote.

gi_host_run.sh is run in a real bash with a fake ssh first on PATH, which keeps each
command it is given and runs nothing; LOCAL_PY is a fake that makes the export folder.
Then the mode's remote command is run in a bash with REVERSE_IT_DIR removed, HOME a
folder of this run, a fake make, and a shim_test or $PY that write down the
REVERSE_IT_DIR they see:

  1. --shim and --signals, RROOT with a space in it: the remote command sees exactly it.
  2. The same with RROOT ~/<folder with a space>: it sees the remote's $HOME/<folder>.
  3. --shim and --signals with RROOT unset: exit non-zero naming RROOT, before the sync
     (the fake ssh never called).
  4. Control: --sched with RROOT unset still runs (only the two modes need it), and a
     remote command without the export sees no REVERSE_IT_DIR (the check can fail).
  5. canre at the pinned commit (the canre-pin step, 2026-10-26; shipped from here since
     2026-12-04): --shim's remote command runs $PY -B ~/gi_host/tools/bench/canre_pin.py
     check, with CANRE_DIR=$HOME/gi_host/canre/<the pin's commit>, before make, and when
     that check fails, nothing after it runs.
  6. --canre, RROOT unset: exit 0, and its remote command runs that check and nothing
     else.
  7. The shared components (port steps 1a and 1b, 2026-10-31): the sync's remote command
     replaces ~/gi_host/shared/ before unpacking, and --shim gives the shim's make
     WICANDIR=$HOME/gi_host/shared/wican (the pinned vtrux/wican, with can_port and
     twai_port beside it). LOCAL_PY's fake answers wican_ref.py with a fake checkout of
     this run holding the three folders.
  8. The sync replaces what it ships (the step 1b acceptance, 2026-10-31): its remote
     command is run with the real archive on stdin, HOME a folder of this run whose
     ~/gi_host holds a file the repo no longer has in each place the sync ships, and files
     the remote generates. The stale files are gone, the generated ones stay, the shipped
     ones are there; and into an empty HOME, as a first sync, the shipped ones are there.
  9. Stage (b) batch 2 (2026-11-23): the sync ships the pinned shared/diag (its fake here
     read-only, as a checkout is), the generated table and test/diag_host/; a second
     sync over the first exits 0 with the shipped files there, which it did not while
     tar carried the checkout's read-only mode across.
 10. The shared scratch helper (port step 4 item 3; the gen-inhibit reviewer's ruling,
     2026-11-26): the sync ships tools/bench/gi_scratch_core.py, byte for byte the
     pinned checkout's vtrux_bench/scratch.py (staged by the real gi_paths
     --stage-scratch), and its record gi_scratch_core.json naming the pin and the
     file's sha256; the copy's gi_paths, with no git (stood in for), removes a folder
     through it.
 11. canre installed here and shipped (the gen-inhibit reviewer's batch of 2026-12-03,
     group (b) item 3, 2026-12-04): the real canre_pin.py installs (this worktree's
     install, so no network), says where, and stages vtrux_pins. The sync ships
     tools/bench/vtrux_pins/, file for file the pinned shared/tools' vtrux_pins, its
     record vtrux_pins.json naming the pin and every file's sha256, and the pin's folder
     at ~/gi_host/canre/<commit>/ with no __pycache__; a stale canre/ folder is gone
     (item 8). The copy's canre_pin, with no git (stood in for), takes vtrux_pins from the
     staged copy and canre from the shipped folder when CANRE_DIR names it, and is
     refused, naming CANRE_DIR, when it is unset. A CANRE_DIR set on this side does not
     change what ships or what the remote checks.

The sync is the real one, from this project folder, into the fake ssh; the export goes
to the worktree's scratch/gi-host-export, which every gi_host_run.sh run replaces.

    py -3.14 -B gen-inhibit/tools/bench/test_gi_host_run_env.py
    py -3.14 -B gen-inhibit/tools/bench/test_gi_host_run_env.py --mutants

--mutants runs the test on copies of gi_host_run.sh with one edit (GI_HOST_RUN_SH names
the copy, with host_identity.sh beside it). Gen-inhibit tester, 2026-10-26.
"""
import json
import os
import shutil
import subprocess
import sys
import gi_paths  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.environ.get("GI_HOST_RUN_SH") or os.path.join(HERE, "gi_host_run.sh")
GIT_BASH = r"C:/Program Files/Git/usr/bin/bash.exe"
BASH = GIT_BASH if os.name == "nt" and os.path.exists(GIT_BASH) else shutil.which("bash")
FAILS = []
RUNS = []


def check(name, ok, detail=""):
    print("  %-4s %-70s %s" % ("ok" if ok else "FAIL", name, "" if ok else repr(detail)[:200]))
    if not ok:
        FAILS.append(name)


def fwd(p):
    return p.replace("\\", "/")


def script(path, body):
    with open(path, "w", newline="\n") as fh:
        fh.write("#!/usr/bin/env bash\n" + body)
    os.chmod(path, 0o755)


def setup(base):
    """The fakes, and a remote home with the two folders the modes cd into."""
    b = os.path.join(base, "bin")
    os.makedirs(b)
    # ssh: keep the last argument (the remote command) of each call in calls/<n>, drop stdin
    # and its stdin (the sync's archive) in <calls>.in/<n>
    script(os.path.join(b, "ssh"), 'd="$FAKE_CALLS"; n=$(ls "$d" | wc -l); printf %s "${@: -1}" > "$d/$n"; '
                                   'mkdir -p "$d.in"; cat > "$d.in/$n"; exit 0\n')
    # LOCAL_PY: wican_ref.py answers the fake shared checkout; gi_paths' --stage-scratch is the real
    # one, run by this test's Python (item 10); anything else is the gi_diag export
    # canre_pin.py's install, where and stage are the real ones too (item 11; this worktree's install)
    script(os.path.join(b, "fakepy"), 'case "$*" in *--stage-scratch*|*canre_pin.py*) exec "$REAL_PY" "$@" ;; esac\n'
                                      'case "${@: -1}" in wican_ref.py) printf "%s\\n" "$FAKE_WICAN" ;; '
                                      'dir) printf "%s\\n" "$FAKE_DIAG" ;; *) mkdir -p "${@: -1}" ;; esac\n')
    script(os.path.join(b, "make"), 'echo "make $*" >> "$FAKE_LOG"\n')
    for comp in ("wican", "can_port", "twai_port", "diag"):
        os.makedirs(os.path.join(base, "sharedco", "shared", comp))
        open(os.path.join(base, "sharedco", "shared", comp, "README.md"), "w").close()
    # shared/diag read-only, as a pinned checkout is (AGENTS.md): item 9 (stage (b) batch 2)
    os.chmod(os.path.join(base, "sharedco", "shared", "diag", "README.md"), 0o444)
    os.chmod(os.path.join(base, "sharedco", "shared", "diag"), 0o555)
    # $PY: write down REVERSE_IT_DIR and its first argument, log its command line and the
    # CANRE_DIR it sees, and fail when FAKE_PY_FAIL is set
    script(os.path.join(b, "sigpy"), 'printf "%s|%s" "${REVERSE_IT_DIR-UNSET}" "$1" > "$FAKE_SEEN"\n'
                                     'echo "py $* [CANRE_DIR=${CANRE_DIR-UNSET}]" >> "$FAKE_LOG"\n'
                                     '[ -z "${FAKE_PY_FAIL:-}" ]\n')
    home = os.path.join(base, "home")
    os.makedirs(os.path.join(home, "gi_host", "test", "gen_inhibit_host"))
    os.makedirs(os.path.join(home, "gi_host", "test", "gen_inhibit_shim"))
    script(os.path.join(home, "gi_host", "test", "gen_inhibit_shim", "shim_test"),
           'printf "%s|shim" "${REVERSE_IT_DIR-UNSET}" > "$FAKE_SEEN"\necho shim_test >> "$FAKE_LOG"\n')
    return b, home


def env_for(base, bindir, extra):
    e = {k: v for k, v in os.environ.items()
         if k not in ("REVERSE_IT_DIR", "RROOT", "FW", "REMOTE", "DEST", "PY", "CANRE_DIR")}
    # REMOTE another host, so the fake ssh gets the commands: unset, it is madhouse-debian, which
    # on madhouse-debian is the local mode (host_target.sh, 2026-11-12) and would write the real ~/gi_host
    e.update(PATH=fwd(bindir) + os.pathsep + os.environ.get("PATH", ""), MSYS_NO_PATHCONV="1",
             REMOTE="nowhere.invalid", LOCAL_PY="fakepy", PY="sigpy", FW=fwd(gi_paths.project_root()),
             REAL_PY=sys.executable, PYTHONDONTWRITEBYTECODE="1",
             FAKE_WICAN=fwd(os.path.join(base, "sharedco", "shared", "wican")),
             FAKE_DIAG=fwd(os.path.join(base, "sharedco", "shared", "diag")))
    e.update(extra)
    return e


def run_mode(base, bindir, mode, rroot, more=None):
    """(exit, stderr, [remote commands]) of gi_host_run.sh <mode>, RROOT unset if rroot is None;
    more: more environment for it."""
    RUNS.append(mode)
    calls = os.path.join(base, "calls_%d_%s" % (len(RUNS), mode.strip("-")))
    os.makedirs(calls)
    extra = dict(more or {}, FAKE_CALLS=fwd(calls))
    if rroot is not None:
        extra["RROOT"] = rroot
    r = subprocess.run([BASH, fwd(SCRIPT), mode], capture_output=True, text=True, stdin=subprocess.DEVNULL,
                       env=env_for(base, bindir, extra), timeout=300)
    cmds = [open(os.path.join(calls, n), encoding="utf-8").read() for n in sorted(os.listdir(calls), key=int)]
    return r.returncode, r.stderr, cmds


def remote(base, bindir, home, cmd, py_fails=False, log=None):
    """What the remote command's shim_test or $PY saw as REVERSE_IT_DIR, and the remote's $HOME;
    with log a list, the lines $PY, make and shim_test logged, in order, are put in it."""
    seen, logf = os.path.join(base, "seen.txt"), os.path.join(base, "log.txt")
    for f in (seen, logf):
        if os.path.exists(f):
            os.remove(f)
    extra = {"HOME": fwd(home), "FAKE_SEEN": fwd(seen), "FAKE_LOG": fwd(logf)}
    if py_fails:
        extra["FAKE_PY_FAIL"] = "1"
    e = env_for(base, bindir, extra)
    rhome = subprocess.run([BASH, "-c", 'printf %s "$HOME"'], capture_output=True, text=True, env=e).stdout
    subprocess.run([BASH, "-c", cmd], capture_output=True, text=True, stdin=subprocess.DEVNULL, env=e, timeout=60)
    got = open(seen, encoding="utf-8").read() if os.path.exists(seen) else None
    if log is not None:
        log[:] = open(logf, encoding="utf-8").read().splitlines() if os.path.exists(logf) else []
    return got, rhome


# Item 8, under ~/gi_host: files the repo no longer has, one in each place the sync ships
# (the first four as the first sync after 1b found them), files the remote generates, and
# files the sync ships.
STALE = ["test/gen_inhibit_shim/mock/driver/twai.h", "test/gen_inhibit_shim/fake_twai.c",
         "firmware/main/can.h", "firmware/main/can.c",
         "test/gen_inhibit_host/stale_check.py", "test/gen_inhibit_host/golden/stale.golden",
         "test/gen_inhibit_sched/stale.c", "test/build_checks/stale_check.py", "tools/bench/stale.py",
         "shared/wican/stale.h", "diag_schemas/stale.dbc",
         "shared/diag/stale.h", "test/diag_host/stale.py",
         # batch 2026-12-03 group (b) item 3: canre/ is replaced like shared/
         "canre/%s/stale.py" % ("0" * 40)]
CANRE_COMMIT = json.load(open(os.path.join(HERE, "pins.json"), encoding="utf-8"))["canre"]["commit"]
# The shim's kept file has a name only the remote has (2026-12-04): the sync ships the whole shim
# folder, so where this worktree has its own generated replay-longarm-300s-all.scn (gitignored),
# a dropped scenarios/ came back with that name and the mutant "dropped too" survived.
KEPT = ["test/gen_inhibit_shim/scenarios/remote-only-keep.scn", "test/gen_inhibit_host/scenarios/keep.scn",
        "test/gen_inhibit_host/host_runner", "scratch/canre/keep"]
SHIPPED = ["test/gen_inhibit_shim/Makefile", "test/gen_inhibit_shim/mock/freertos/FreeRTOS.h",
           "firmware/main/gen_inhibit.c", "firmware/main/gi_sched.h", "tools/bench/gi_paths.py",
           "test/gen_inhibit_host/run_tests.py", "test/gen_inhibit_sched/Makefile", "test/build_checks/config_vs_spec.py",
           "shared/twai_port/README.md",
           # stage (b) batch 2: the pinned shared/diag, the generated table, the host helper
           "shared/diag/README.md", "firmware/main/gi_diag_table.c", "test/diag_host/diag_host.py",
           # port step 4 item 3: the staged shared scratch helper and its record
           "tools/bench/gi_scratch_core.py", "tools/bench/gi_scratch_core.json",
           # batch 2026-12-03 group (b) item 3: the staged vtrux_pins, its record, the pin's canre
           "tools/bench/vtrux_pins/canre.py", "tools/bench/vtrux_pins/pinsfile.py", "tools/bench/vtrux_pins.json",
           "canre/%s/canre/__init__.py" % CANRE_COMMIT]


def msys(p):
    """C:/x as /c/x, so that tar -C ~/... is not read as host:path under Git Bash."""
    p = fwd(p)
    return "/" + p[0].lower() + p[2:] if os.name == "nt" and p[1:2] == ":" else p


def unpack(base, name, cmd, archive, seed):
    """Run the sync's remote command, HOME a fresh folder holding ~/gi_host/<seed>, with the archive
    on stdin and Git's own tar and find first on PATH: (exit, every file under ~/gi_host)."""
    home = os.path.join(base, name)
    os.makedirs(home)
    for p in seed:
        os.makedirs(os.path.dirname(os.path.join(home, "gi_host", p)), exist_ok=True)
        open(os.path.join(home, "gi_host", p), "w").close()
    e = {k: v for k, v in os.environ.items() if k != "HOME"}
    e.update(HOME=msys(home), MSYS_NO_PATHCONV="1",
             PATH=fwd(os.path.dirname(BASH)) + os.pathsep + os.environ.get("PATH", ""))
    with open(archive, "rb") as fh:
        r = subprocess.run([BASH, "-c", cmd], stdin=fh, capture_output=True, env=e, timeout=120)
    root = os.path.join(home, "gi_host")
    got = {fwd(os.path.relpath(os.path.join(d, f), root)) for d, _, fs in os.walk(root) for f in fs}
    return r.returncode, got


def staged_checks(base, bench):
    """10. The shared scratch helper (port step 4 item 3; gen-inhibit reviewer's ruling,
    2026-11-26), in the remote copy after the first sync (bench: its tools/bench/)."""
    import hashlib
    import json
    pin = gi_paths.core_pin().check()
    with open(os.path.join(pin["folder"], "vtrux_bench", "scratch.py"), "rb") as fh:
        want = fh.read()
    p_core, p_rec = os.path.join(bench, "gi_scratch_core.py"), os.path.join(bench, "gi_scratch_core.json")
    got = open(p_core, "rb").read() if os.path.isfile(p_core) else None
    check("10 the copy's tools/bench/gi_scratch_core.py is the pinned checkout's vtrux_bench/scratch.py (%s), "
          "byte for byte" % pin["tag"], got == want, got is None)
    try:
        rec = json.load(open(p_rec, encoding="utf-8"))
    except (OSError, ValueError) as e:
        rec = repr(e)
    check("10 ... and its record names the pin and the file's sha256",
          isinstance(rec, dict) and rec.get("tag") == pin["tag"] and rec.get("commit") == pin["commit"]
          and rec.get("sha256") == hashlib.sha256(want).hexdigest(), rec)
    gone = os.path.join(base, "rm-through-staged")
    os.makedirs(os.path.join(gone, "sub"))
    code = ("import os, sys, gi_paths; gi_paths.IN_WORKTREE = False; S = gi_paths.scratch_core(); "
            "print(os.path.basename(S.__file__)); print(gi_paths.remove_tree(sys.argv[1]))")
    e = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH",)}
    r = subprocess.run([sys.executable, "-B", "-c", code, gone], cwd=bench, capture_output=True, text=True,
                       env=dict(e, PYTHONDONTWRITEBYTECODE="1", REVERSE_IT_DIR=""), timeout=60) \
        if os.path.isdir(bench) else None
    check("10 ... and the copy's gi_paths, with no git (stood in for), removes a folder through it",
          r is not None and r.returncode == 0 and r.stdout.split() == ["gi_scratch_core.py", "True"]
          and not os.path.lexists(gone), r and (r.returncode, r.stdout[-200:], r.stderr[-300:]))


def canre_checks(root):
    """11. canre, installed here and shipped (batch 2026-12-03 group (b) item 3, 2026-12-04),
    in the remote copy after the first sync (root: its ~/gi_host)."""
    import hashlib
    import canre_pin
    pin = gi_paths.core_pin().check(component="shared/tools")
    src = os.path.join(pin["folder"], "vtrux_pins")
    want = {f: open(os.path.join(src, f), "rb").read() for f in sorted(os.listdir(src)) if f.endswith(".py")}
    staged = os.path.join(root, "tools", "bench", "vtrux_pins")
    got = {f: open(os.path.join(staged, f), "rb").read() for f in sorted(os.listdir(staged))} \
        if os.path.isdir(staged) else {}
    check("11 the copy's tools/bench/vtrux_pins/ is the pinned shared/tools' vtrux_pins (%s), file for file"
          % pin["tag"], got == want and "canre.py" in got, sorted(set(got) ^ set(want)))
    try:
        rec = json.load(open(os.path.join(root, "tools", "bench", "vtrux_pins.json"), encoding="utf-8"))
    except (OSError, ValueError) as e:
        rec = repr(e)
    check("11 ... and its record names the pin and every file's sha256",
          isinstance(rec, dict) and rec.get("tag") == pin["tag"] and rec.get("commit") == pin["commit"]
          and rec.get("sha256") == {f: hashlib.sha256(b).hexdigest() for f, b in want.items()}, rec)
    shipped = os.path.join(root, "canre", CANRE_COMMIT)
    check("11 the shipped canre folder is this worktree's install of the pin, with no __pycache__",
          os.path.isdir(shipped) and not any("__pycache__" in d for d, _, _ in os.walk(shipped))
          and os.path.isdir(canre_pin.folder()), shipped)
    # the copy's canre_pin, with no git (stood in for: IN_WORKTREE, and vtrux_pins' worktree lookup)
    code = ("import os, sys, canre_pin; canre_pin.IN_WORKTREE = False; cr = canre_pin.tools(); "
            "sys.modules['vtrux_pins.pinsfile'].worktree = lambda p, exists=None: None\n"
            "try:\n    d = canre_pin.use()\nexcept canre_pin.CanrePinError as e:\n    print('REFUSED', e); sys.exit(3)\n"
            "import canre; print(os.path.dirname(cr.__file__)); print(d); print(os.path.dirname(canre.__file__))")
    bench = os.path.join(root, "tools", "bench")
    e = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "CANRE_DIR")}
    e.update(PYTHONDONTWRITEBYTECODE="1", REVERSE_IT_DIR="")
    r = subprocess.run([sys.executable, "-B", "-c", code], cwd=bench, capture_output=True, text=True,
                       env=dict(e, CANRE_DIR=shipped), timeout=60) if os.path.isdir(bench) else None
    check("11 ... the copy's canre_pin, with no git and CANRE_DIR at it, takes vtrux_pins from the staged copy "
          "and canre from the shipped folder",
          r is not None and r.returncode == 0 and [os.path.normpath(x) for x in r.stdout.split()]
          == [os.path.normpath(staged), os.path.normpath(shipped), os.path.normpath(os.path.join(shipped, "canre"))],
          r and (r.returncode, r.stdout[-300:], r.stderr[-300:]))
    r = subprocess.run([sys.executable, "-B", "-c", code], cwd=bench, capture_output=True, text=True,
                       env=e, timeout=60) if os.path.isdir(bench) else None
    check("11 control: ... and with CANRE_DIR unset it is refused, naming CANRE_DIR",
          r is not None and r.returncode == 3 and "CANRE_DIR" in r.stdout, r and (r.returncode, r.stdout[-300:]))


def checks():
    base = gi_paths.scratch("test_gi_host_run_env")
    try:
        bindir, home = setup(base)
        tag = {"--shim": "shim", "--signals": "test_signals.py"}
        for mode in ("--shim", "--signals"):
            rc, err, cmds = run_mode(base, bindir, mode, "/srv/rev it/root")
            check("1 %s with RROOT: exit 0, the mode's command sent last" % mode, rc == 0 and len(cmds) >= 2,
                  (rc, err[-300:], len(cmds)))
            got, _ = remote(base, bindir, home, cmds[-1]) if cmds else (None, None)
            check("1 %s: the remote command sees REVERSE_IT_DIR = RROOT (with a space)" % mode,
                  got == "/srv/rev it/root|" + tag[mode], got)
            rc, err, cmds = run_mode(base, bindir, mode, "~/rev it")
            got, rhome = remote(base, bindir, home, cmds[-1]) if cmds else (None, "")
            check("2 %s with RROOT ~/rev it: the remote sees its $HOME/rev it" % mode,
                  rc == 0 and got == rhome + "/rev it|" + tag[mode], (rc, got, rhome))
            rc, err, cmds = run_mode(base, bindir, mode, None)
            check("3 %s with RROOT unset: exit non-zero naming RROOT, nothing sent" % mode,
                  rc != 0 and "RROOT" in err and cmds == [], (rc, err[-200:], len(cmds)))
        rc, err, cmds = run_mode(base, bindir, "--sched", None)
        check("4 control: --sched with RROOT unset runs (exit 0, its command sent)",
              rc == 0 and cmds and "gen_inhibit_sched" in cmds[-1], (rc, err[-200:], cmds[-1:]))
        got, _ = remote(base, bindir, home, "cd ~/gi_host/test/gen_inhibit_shim && ./shim_test")
        check("4 control: a remote command without the export sees no REVERSE_IT_DIR", got == "UNSET|shim", got)

        rc, err, cmds = run_mode(base, bindir, "--shim", "/srv/rit")
        log = []
        _, rhome = remote(base, bindir, home, cmds[-1] if cmds else "", log=log)
        # 2026-12-04 (batch 2026-12-03 group (b) item 3): the remote checks the shipped canre,
        # named by CANRE_DIR, and installs nothing
        canre_check = "py -B %s/gi_host/tools/bench/canre_pin.py check [CANRE_DIR=%s/gi_host/canre/%s]" % (
            rhome, rhome, CANRE_COMMIT)
        check("5 --shim: the shipped canre is checked, with CANRE_DIR at it, before make, then the shim runs",
              rc == 0 and log[:1] == [canre_check]
              and [l.split()[0] for l in log[1:]] == ["make", "make", "shim_test"], (rc, log))
        check("7 --shim: make is given WICANDIR, the synced pinned vtrux/wican",
              log[1:3] == ["make -s clean", "make -s WICANDIR=%s/gi_host/shared/wican" % rhome], log)
        check("7 the sync replaces ~/gi_host/shared/ and ~/gi_host/canre/ before unpacking",
              bool(cmds) and "rm -rf ~/gi_host/diag_schemas ~/gi_host/shared ~/gi_host/canre && tar xzf" in cmds[0],
              cmds[:1])
        remote(base, bindir, home, cmds[-1] if cmds else "", py_fails=True, log=log)
        check("5 --shim: when the canre check fails, nothing after it runs", log == [canre_check], log)
        rc, err, cmds = run_mode(base, bindir, "--canre", None)
        check("6 --canre with RROOT unset: exit 0, its command sent", rc == 0 and len(cmds) >= 2, (rc, err[-200:], len(cmds)))
        remote(base, bindir, home, cmds[-1] if cmds else "", log=log)
        check("6 --canre: the remote command checks the shipped canre, with CANRE_DIR at it, and does nothing else",
              log == [canre_check], log)
        # 11 (item 3): a CANRE_DIR in the caller's environment does not move what is shipped
        rc, err, cmds = run_mode(base, bindir, "--canre", None, {"CANRE_DIR": "/nowhere/canre-elsewhere"})
        remote(base, bindir, home, cmds[-1] if cmds else "", log=log)
        check("11 --canre with CANRE_DIR set here to another folder: exit 0, the remote still checks the pin's "
              "shipped folder", rc == 0 and log == [canre_check], (rc, err[-300:], log))

        rc, err, cmds = run_mode(base, bindir, "--sync-only", None)
        archive = os.path.join(base, "calls_%d_sync-only.in" % len(RUNS), "0")
        check("8 --sync-only: exit 0, the archive sent", rc == 0 and os.path.isfile(archive), (rc, err[-200:]))
        rc, got = unpack(base, "rhome8", cmds[0] if cmds else "false", archive, STALE + KEPT)
        check("8 the sync over a remote with stale files: exit 0", rc == 0, rc)
        check("8 every file the repo dropped is gone", [p for p in STALE if p in got] == [],
              [p for p in STALE if p in got])
        check("8 the generated files stay (scenarios/, scratch/, the host build outputs)",
              [p for p in KEPT if p not in got] == [], [p for p in KEPT if p not in got])
        check("8 the shipped files are there", [p for p in SHIPPED if p not in got] == [],
              [p for p in SHIPPED if p not in got])
        rc, got = unpack(base, "rhome8b", cmds[0] if cmds else "false", archive, [])
        # 9. A second sync over the first (2026-11-23): shared/diag comes from a read-only
        # checkout, and with its mode carried across the second sync's rm -rf of
        # ~/gi_host/shared failed halfway, after its STALE step had removed firmware/.
        if cmds:
            home9 = os.path.join(base, "rhome8b")
            e = {k: v for k, v in os.environ.items() if k != "HOME"}
            e.update(HOME=msys(home9), MSYS_NO_PATHCONV="1",
                     PATH=fwd(os.path.dirname(BASH)) + os.pathsep + os.environ.get("PATH", ""))
            with open(archive, "rb") as fh:
                r9 = subprocess.run([BASH, "-c", cmds[0]], stdin=fh, capture_output=True, env=e, timeout=120)
            root9 = os.path.join(home9, "gi_host")
            got9 = {fwd(os.path.relpath(os.path.join(d, f), root9)) for d, _, fs in os.walk(root9) for f in fs}
            check("9 a second sync over the first (shared/diag from a read-only checkout): exit 0, the shipped "
                  "files there", r9.returncode == 0 and [p for p in SHIPPED if p not in got9] == [],
                  (r9.returncode, r9.stderr[-200:], [p for p in SHIPPED if p not in got9]))
        check("8 the first sync, into an empty remote: exit 0, the shipped files there",
              rc == 0 and [p for p in SHIPPED if p not in got] == [], (rc, [p for p in SHIPPED if p not in got]))
        staged_checks(base, os.path.join(base, "rhome8b", "gi_host", "tools", "bench"))
        canre_checks(os.path.join(base, "rhome8b", "gi_host"))
    finally:
        for p in (os.path.join(base, "sharedco", "shared", "diag"),
                  os.path.join(base, "sharedco", "shared", "diag", "README.md")):
            if os.path.exists(p):
                os.chmod(p, 0o755 if os.path.isdir(p) else 0o644)
        for d, _sub, fs in os.walk(base):       # a copy a mutant shipped read-only
            os.chmod(d, 0o755)
        gi_paths.remove_tree(base)
    return FAILS


MUTANTS = [
    ("--shim sends no export", '"${RX}${CX}$PY -B ~/$DEST/tools/bench/canre_pin.py check && cd ~/$DEST/test/gen_inhibit_shim',
     '"${CX}$PY -B ~/$DEST/tools/bench/canre_pin.py check && cd ~/$DEST/test/gen_inhibit_shim'),
    ("--signals sends no export", '"${RX}cd ~/$DEST/test/gen_inhibit_host', '"cd ~/$DEST/test/gen_inhibit_host'),
    ("RROOT not quoted", '      *)     RQ=$(printf %q "$RROOT") ;;\n    esac\n    RX=',
     '      *)     RQ=$RROOT ;;\n    esac\n    RX='),
    ("a leading ~/ quoted with the rest", '      "~/"*) RQ=\'"$HOME"/\'$(printf %q "${RROOT#"~/"}") ;;',
     '      "~/"*) RQ=$(printf %q "$RROOT") ;;'),
    ("RROOT given a default", 'RROOT="${RROOT:?set RROOT', 'RROOT="${RROOT:-/srv/default}"; : "${RROOT:?set RROOT'),
    ("the export only for --shim", "  shim|signals)\n    RROOT=", "  shim)\n    RROOT="),
    ("--shim without the canre check", '"${RX}${CX}$PY -B ~/$DEST/tools/bench/canre_pin.py check && cd ~/$DEST/test/gen_inhibit_shim',
     '"${RX}${CX}cd ~/$DEST/test/gen_inhibit_shim'),
    ("--shim builds even when the canre check fails", "canre_pin.py check && cd ~/$DEST/test/gen_inhibit_shim",
     "canre_pin.py check; cd ~/$DEST/test/gen_inhibit_shim"),
    ("--canre not a mode", "  --canre)         mode=canre;     shift ;;\n", ""),
    ("--shim make without WICANDIR", "make -s WICANDIR=\\$HOME/$DEST/shared/wican && ./shim_test", "make -s && ./shim_test"),
    ("the last shared export not replaced", "rm -rf ~/$DEST/diag_schemas ~/$DEST/shared ~/$DEST/canre && tar",
     "rm -rf ~/$DEST/diag_schemas ~/$DEST/canre && tar"),
    # 2026-12-04 (batch 2026-12-03 group (b) item 3): canre installed here and shipped. The
    # mutant "--canre checks instead of installing" went: checking is now right.
    ("--canre installs on the remote again", '    on_host "${CX}$PY -B ~/$DEST/tools/bench/canre_pin.py check"\n',
     '    on_host "${CX}$PY -B ~/$DEST/tools/bench/canre_pin.py install"\n'),
    ("--canre sets no CANRE_DIR", '    on_host "${CX}$PY -B ~/$DEST/tools/bench/canre_pin.py check"\n',
     '    on_host "$PY -B ~/$DEST/tools/bench/canre_pin.py check"\n'),
    ("--shim sets no CANRE_DIR", '"${RX}${CX}$PY -B', '"${RX}$PY -B'),
    ("CANRE_DIR names the remote's old install", 'CX="export CANRE_DIR=\\$HOME/$DEST/canre/$CANRE_COMMIT && "',
     'CX="export CANRE_DIR=\\$HOME/$DEST/scratch/canre/$CANRE_COMMIT && "'),
    ("CANRE_DIR from the caller's environment", 'CANRE_LOCAL="$(env -u CANRE_DIR $LOCAL_PY', 'CANRE_LOCAL="$($LOCAL_PY'),
    ("canre not shipped", '    -C "$CANRE_SCRATCH" --exclude=__pycache__ "canre/$CANRE_COMMIT" \\\n', ""),
    ("canre shipped with its __pycache__", ' --exclude=__pycache__ "canre/', ' "canre/'),
    ("the last canre not replaced", " ~/$DEST/shared ~/$DEST/canre && tar", " ~/$DEST/shared && tar"),
    ("vtrux_pins not staged", '$LOCAL_PY -B "$CANRE_PY" stage "$EXPORT_PARENT/core/tools/bench" >/dev/null\n', ""),
    ("vtrux_pins not shipped", "      tools/bench/vtrux_pins tools/bench/vtrux_pins.json \\\n", ""),
    ("vtrux_pins shipped without its record", " tools/bench/vtrux_pins tools/bench/vtrux_pins.json \\",
     " tools/bench/vtrux_pins \\"),
    ("the sync keeps what the repo dropped", "mkdir -p ~/$DEST && $STALE && rm -rf", "mkdir -p ~/$DEST && rm -rf"),
    ("the goldens not replaced", " ~/$DEST/test/diag_host ~/$DEST/test/gen_inhibit_host/golden\"", " ~/$DEST/test/diag_host\""),
    ("the host helper not replaced", " ~/$DEST/test/build_checks ~/$DEST/test/diag_host ", " ~/$DEST/test/build_checks "),
    ("shared/diag not shipped", '    -C "$DIAG_ROOT" shared/diag \\\n', ""),
    ("the checkout's read-only mode carried across", "tar --mode=u+w -C", "tar -C"),
    ("the shim's scenarios/ dropped too", "-maxdepth 1 ! -name scenarios -exec rm -rf", "-maxdepth 1 -exec rm -rf"),
    ("the host folder's sources kept", 'STALE="$STALE && find ~/$DEST/test/gen_inhibit_host',
     ': "$STALE && find ~/$DEST/test/gen_inhibit_host'),
    ("the host folder's build outputs dropped too", "-maxdepth 1 -type f \\( -name '*.py'", "-maxdepth 1 -type f \\( -name '*'"),
    ("no folders made for a first sync", 'STALE="mkdir -p ~/$DEST/test/gen_inhibit_shim ~/$DEST/test/gen_inhibit_host"',
     'STALE="true"'),
    # port step 4 item 3: the staged shared scratch helper
    ("the shared scratch helper not shipped",
     '    -C "$EXPORT_PARENT/core" tools/bench/gi_scratch_core.py tools/bench/gi_scratch_core.json \\\n', ""),
    ("the shared scratch helper shipped without its record",
     " tools/bench/gi_scratch_core.py tools/bench/gi_scratch_core.json \\", " tools/bench/gi_scratch_core.py \\"),
]


def main():
    if "--mutants" not in sys.argv[1:]:
        got = checks()
        print("\n%s" % ("all ok" if not got else "%d FAIL: %s" % (len(got), "; ".join(got))))
        return 1 if got else 0
    base = gi_paths.scratch("test_gi_host_run_env_mutants")
    src = open(SCRIPT, encoding="utf-8", newline="").read()
    killed = errors = 0
    try:
        for n, (name, old, new) in enumerate(MUTANTS, 1):
            if src.count(old) != 1:
                print("ERROR    m%d %s: edit matched %d times" % (n, name, src.count(old)))
                errors += 1
                continue
            d = os.path.join(base, "m%d" % n)
            os.makedirs(d)
            shutil.copy(os.path.join(HERE, "host_identity.sh"), d)
            shutil.copy(os.path.join(HERE, "host_target.sh"), d)     # sourced since the local mode (2026-11-12)
            p = os.path.join(d, "gi_host_run.sh")
            open(p, "w", encoding="utf-8", newline="").write(src.replace(old, new))
            r = subprocess.run([sys.executable, "-B", os.path.abspath(__file__)], capture_output=True, text=True,
                               env=dict(os.environ, GI_HOST_RUN_SH=p))
            fails = [l.strip() for l in r.stdout.splitlines() if l.strip().startswith("FAIL")]
            dead = bool(fails) and "Traceback" not in r.stderr
            killed += dead
            print("%s m%d %s%s" % ("KILLED  " if dead else "SURVIVED", n, name,
                                   "".join("\n           " + f[:130] for f in fails[:2])))
    finally:
        gi_paths.remove_tree(base)
    print("\n%d of %d killed by a check, %d errors" % (killed, len(MUTANTS), errors))
    return 0 if killed == len(MUTANTS) and not errors else 1


if __name__ == "__main__":
    sys.exit(main())
