#!/usr/bin/env python3
"""Test gi_host_run.sh's host commands: what each mode runs, in which copy, with which
REVERSE_IT_DIR, CANRE_DIR and WICANDIR, and that the copy is the run's own.

The shim's Makefile (build_longarm.py), test_signals.py (project_dir.py) and, since
2026-12-17, the replay scenarios each run makes take the reverse-it folder from
$REVERSE_IT_DIR with no default, and the host command's shell does not have it (port step
0d finding 5, 2026-10-26). RROOT names the folder. Since 2026-12-17 (gen-inhibit reviewer,
on the user's order that no harness or tool writes the home folder) the copy is made fresh
for each run in the worktree's scratch/gen-inhibit-host/ and removed when the run ends, and
the remote mode is retired.

gi_host_run.sh is run in a real bash with HOST_BASH a fake shell, which keeps each command
it is given and its stdin and runs nothing, and LOCAL_PY a fake that makes the export
folder. Most runs get GI_HOST_COPY, an empty folder of this test's, so the copy is there
afterwards; then a mode's host command is run in a bash with REVERSE_IT_DIR removed, HOME a
folder of this run, a fake make, and a shim_test or $PY that write down what they see:

  1. --shim, --signals, the suite (--only keyon), --asan, --checks and --margin, RROOT with
     a space in it: exit 0, and the host command sees exactly it.
  2. --shim and the suite with RROOT ~/<folder with a space>: it sees $HOME/<folder>.
  3. Those modes with RROOT unset: exit non-zero naming RROOT, nothing sent, the copy
     not touched.
  4. Control: --sched, --canre and --sync-only with RROOT unset still run, and a host
     command without the export sees no REVERSE_IT_DIR (the check can fail).
  5. canre at the pinned commit (shipped from here since 2026-12-04): --shim's host
     command runs $PY -B <copy>/tools/bench/canre_pin.py check, with
     CANRE_DIR=<copy>/canre/<the pin's commit>, before make, and when that check fails,
     nothing after it runs.
  6. --canre, RROOT unset: exit 0, and its host command runs that check and nothing else.
  7. --shim gives the shim's make WICANDIR=<copy>/shared/wican (the pinned vtrux/wican,
     with can_port and twai_port beside it). LOCAL_PY's fake answers wican_ref.py with a
     fake checkout of this run holding the shared folders. Then it runs shim_test and, when
     that passes, shim_test_pro, the WiCAN Pro's configuration (2026-12-29).
  8. The sync (2026-12-17: into an empty copy, so nothing stale can be there): its host
     command only unpacks into the copy; run for real with the real archive on stdin into
     an empty folder, the shipped files are there, and every file and folder is writable
     by its owner (the pinned checkouts are read-only; tar carried that across until
     2026-11-23), so the copy's removal works.
  9. The scenarios (2026-12-17): the suite's host command builds the runner, runs
     make_scenarios.py, then replay_stimulus_delta.py --regen with CANRE_DIR at the copy's
     canre, then run_tests.py with its arguments; when a step fails nothing after it runs.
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
     at <copy>/canre/<commit>/ with no __pycache__, though the test plants one in the
     install while the sync runs. The copy's canre_pin, with no git
     (stood in for), takes vtrux_pins from the staged copy and canre from the shipped
     folder when CANRE_DIR names it, and is refused, naming CANRE_DIR, when it is unset.
     A CANRE_DIR set on this side does not change what the host command checks.
 12. The run's own copy (2026-12-17): with no GI_HOST_COPY, HOME a fresh empty folder and
     another run's export folder in scratch/gi-host-export/, --canre exits 0, runs every
     command from <worktree>/scratch/gen-inhibit-host/gi_host_<pid>, and exports gi_diag's
     schemas to scratch/gi-host-export/<pid>; afterwards that copy and that export folder
     are gone, the other run's is kept, and HOME is empty; the same with the fake shell
     failing the check: exit non-zero, the rest the same.
 13. --bless (2026-12-17): after run_tests.py, the blessed goldens come back from the
     copy (a tar of its test/gen_inhibit_host/golden, unpacked into FW); without --bless
     they do not.
 14. Retired (2026-12-17): --pull-goldens, --scenarios and DEST are refused (exit 2),
     nothing sent.

    python3.13 -B gen-inhibit/tools/bench/test_gi_host_run_env.py
    python3.13 -B gen-inhibit/tools/bench/test_gi_host_run_env.py --mutants [--only=N,M]

--mutants runs the test on copies of gi_host_run.sh with one edit (GI_HOST_RUN_SH names
the copy, with host_identity.sh and host_target.sh beside it). Gen-inhibit tester,
2026-10-26; rewritten 2026-12-17 for the run's own copy.
"""
import contextlib
import json
import os
import re
import shlex
import shutil
import site
import subprocess
import sys
import gi_paths  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.environ.get("GI_HOST_RUN_SH") or os.path.join(HERE, "gi_host_run.sh")
BASH = shutil.which("bash")
TOP = gi_paths.worktree_of(HERE)
HOSTS = os.path.join(TOP, "scratch", "gen-inhibit-host")
EXPORTS = os.path.join(TOP, "scratch", "gi-host-export")
FAILS = []
RUNS = []


def check(name, ok, detail=""):
    print("  %-4s %-70s %s" % ("ok" if ok else "FAIL", name, "" if ok else repr(detail)[:200]))
    if not ok:
        FAILS.append(name)


def script(path, body):
    with open(path, "w", newline="\n") as fh:
        fh.write("#!/usr/bin/env bash\n" + body)
    os.chmod(path, 0o755)


def setup(base):
    """The fakes."""
    b = os.path.join(base, "bin")
    os.makedirs(b)
    # LOCAL_PY: wican_ref.py answers the fake shared checkout; gi_paths' --stage-scratch is the real
    # one, run by this test's Python (item 10); anything else is the gi_diag export
    # canre_pin.py's install, where and stage are the real ones too (item 11; this worktree's install)
    # FAKE_PYLOG, when set, gets each command line (item 12: the run's own export folder)
    script(os.path.join(b, "fakepy"), '[ -z "${FAKE_PYLOG:-}" ] || printf "%s\\n" "$*" >> "$FAKE_PYLOG"\n'
                                      'case "$*" in *--stage-scratch*|*canre_pin.py*) exec "$REAL_PY" "$@" ;; esac\n'
                                      'case "${@: -1}" in wican_ref.py) printf "%s\\n" "$FAKE_WICAN" ;; '
                                      'dir) printf "%s\\n" "$FAKE_DIAG" ;; *) mkdir -p "${@: -1}" ;; esac\n')
    script(os.path.join(b, "make"), 'echo "make $*" >> "$FAKE_LOG"\n[ "$*" != "${FAKE_MAKE_FAIL-}" ]\n')
    for comp in ("wican", "can_port", "twai_port", "state_copy", "diag"):
        os.makedirs(os.path.join(base, "sharedco", "shared", comp))
        open(os.path.join(base, "sharedco", "shared", comp, "README.md"), "w").close()
    # shared/diag read-only, as a pinned checkout is (AGENTS.md): item 8 (stage (b) batch 2)
    os.chmod(os.path.join(base, "sharedco", "shared", "diag", "README.md"), 0o444)
    os.chmod(os.path.join(base, "sharedco", "shared", "diag"), 0o555)
    # $PY: write down REVERSE_IT_DIR and its first argument, log its command line and the
    # CANRE_DIR it sees, and fail when FAKE_PY_FAIL is set
    script(os.path.join(b, "sigpy"), 'printf "%s|%s" "${REVERSE_IT_DIR-UNSET}" "$1" > "$FAKE_SEEN"\n'
                                     'echo "py $* [CANRE_DIR=${CANRE_DIR-UNSET}]" >> "$FAKE_LOG"\n'
                                     '[ -z "${FAKE_PY_FAIL:-}" ]\n')
    return b


def fake_shell(path, calls):
    """HOST_BASH: keeps each command in <calls>/<n>, its stdin in <calls>.in/<n> and its folder
    in <calls>.cwd/<n>; answers a tar that writes to stdout with an empty archive, and fails a
    command holding the text in <calls>.fail_on. Paths written in: on_host's env -i drops ours."""
    q = shlex.quote(calls)
    script(path, 'd=%s; n=$(ls "$d" | wc -l); printf %%s "$2" > "$d/$n"\n'
                 'mkdir -p "$d.in" "$d.cwd"; cat > "$d.in/$n"; pwd > "$d.cwd/$n"\n'
                 'if [ -s "$d.fail_on" ] && grep -qF -- "$(cat "$d.fail_on")" "$d/$n"; then exit 7; fi\n'
                 'case "$2" in "tar -C "*"-czf -"*) tar -czf - -T /dev/null ;; esac\n'
                 'exit 0\n' % (q,))


def env_for(base, bindir, extra):
    e = {k: v for k, v in os.environ.items()
         if k not in ("REVERSE_IT_DIR", "RROOT", "FW", "REMOTE", "DEST", "PY", "CANRE_DIR", "GI_HOST_COPY",
                      "HOST_BASH")}
    e.update(PATH=bindir + os.pathsep + os.environ.get("PATH", ""), LOCAL_PY="fakepy", PY="sigpy",
             FW=gi_paths.project_root(), REAL_PY=sys.executable, PYTHONDONTWRITEBYTECODE="1",
             PYTHONUSERBASE=site.getuserbase(),
             FAKE_WICAN=os.path.join(base, "sharedco", "shared", "wican"),
             FAKE_DIAG=os.path.join(base, "sharedco", "shared", "diag"))
    e.update(extra)
    return e


def run_mode(base, bindir, mode, rroot, more=None, copy=True, fail_on=None):
    """gi_host_run.sh <mode...>, RROOT unset if rroot is None, more: more environment; with copy
    true, GI_HOST_COPY a fresh empty folder of this test's. (exit, output, [host commands],
    [their folders], the copy or None, HOME)."""
    RUNS.append(mode)
    tag = "%d_%s" % (len(RUNS), re.sub(r"\W+", "", mode))
    calls = os.path.join(base, "calls_" + tag)
    os.makedirs(calls)
    if fail_on:
        with open(calls + ".fail_on", "w") as fh:
            fh.write(fail_on)
    fake_shell(os.path.join(base, "shell_" + tag), calls)
    home = os.path.join(base, "home_" + tag)
    os.makedirs(home)
    extra = dict(more or {}, HOST_BASH=os.path.join(base, "shell_" + tag), HOME=home, FAKE_PYLOG=calls + ".pylog")
    cp = None
    if copy:
        cp = os.path.join(base, "copy_" + tag)
        os.makedirs(cp)
        extra["GI_HOST_COPY"] = cp
    if rroot is not None:
        extra["RROOT"] = rroot
    r = subprocess.run([BASH, SCRIPT] + mode.split(), capture_output=True, text=True, stdin=subprocess.DEVNULL,
                       env=env_for(base, bindir, extra), timeout=300)
    names = sorted(os.listdir(calls), key=int)
    cmds = [open(os.path.join(calls, n), encoding="utf-8").read() for n in names]
    cwds = [open(os.path.join(calls + ".cwd", n), encoding="utf-8").read().strip() for n in names]
    return r.returncode, r.stdout + r.stderr, cmds, cwds, cp, home


def seed(cp):
    """The folders and the shim_test a mode's host command cds into, in the copy."""
    os.makedirs(os.path.join(cp, "test", "gen_inhibit_host"), exist_ok=True)
    os.makedirs(os.path.join(cp, "test", "gen_inhibit_shim"), exist_ok=True)
    os.makedirs(os.path.join(cp, "test", "gen_inhibit_sched"), exist_ok=True)
    for exe in ("shim_test", "shim_test_pro"):
        script(os.path.join(cp, "test", "gen_inhibit_shim", exe),
               'printf "%%s|shim" "${REVERSE_IT_DIR-UNSET}" > "$FAKE_SEEN"\necho %s >> "$FAKE_LOG"\n'
               '[ "${FAKE_SHIM_FAIL-}" != %s ]\n' % (exe, exe))


def host(base, bindir, cmd, home, py_fails=False, make_fails=None, log=None, shim_fails=None):
    """What the host command's shim_test or $PY saw as REVERSE_IT_DIR (the last one), and
    that shell's $HOME; with log a list, the lines $PY, make and shim_test logged, in order,
    are put in it."""
    seen, logf = os.path.join(base, "seen.txt"), os.path.join(base, "log.txt")
    for f in (seen, logf):
        if os.path.exists(f):
            os.remove(f)
    extra = {"HOME": home, "FAKE_SEEN": seen, "FAKE_LOG": logf}
    if py_fails:
        extra["FAKE_PY_FAIL"] = "1"
    if make_fails:
        extra["FAKE_MAKE_FAIL"] = make_fails
    if shim_fails:
        extra["FAKE_SHIM_FAIL"] = shim_fails
    e = env_for(base, bindir, extra)
    # bytes, not text: a command whose output is an archive must not crash the test
    host.rc = subprocess.run([BASH, "-c", cmd], capture_output=True, stdin=subprocess.DEVNULL, env=e, timeout=60).returncode
    got = open(seen, encoding="utf-8").read() if os.path.exists(seen) else None
    if log is not None:
        log[:] = open(logf, encoding="utf-8").read().splitlines() if os.path.exists(logf) else []
    return got


CANRE_COMMIT = json.load(open(os.path.join(HERE, "pins.json"), encoding="utf-8"))["canre"]["commit"]
SHIPPED = ["test/gen_inhibit_shim/Makefile", "test/gen_inhibit_shim/mock/freertos/FreeRTOS.h",
           "firmware/main/gen_inhibit.c", "firmware/main/gi_sched.h", "tools/bench/gi_paths.py",
           "test/gen_inhibit_host/run_tests.py", "test/gen_inhibit_sched/Makefile", "test/build_checks/config_vs_spec.py",
           "shared/twai_port/README.md", "shared/state_copy/README.md",
           # stage (b) batch 2: the pinned shared/diag, the generated table, the host helper
           "shared/diag/README.md", "firmware/main/gi_diag_table.c", "test/diag_host/diag_host.py",
           # port step 4 item 3: the staged shared scratch helper and its record
           "tools/bench/gi_scratch_core.py", "tools/bench/gi_scratch_core.json",
           # batch 2026-12-03 group (b) item 3: the staged vtrux_pins, its record, the pin's canre
           "tools/bench/vtrux_pins/canre.py", "tools/bench/vtrux_pins/pinsfile.py", "tools/bench/vtrux_pins.json",
           "canre/%s/canre/__init__.py" % CANRE_COMMIT]


def staged_checks(base, bench):
    """10. The shared scratch helper (port step 4 item 3; gen-inhibit reviewer's ruling,
    2026-11-26), in the unpacked copy (bench: its tools/bench/)."""
    import hashlib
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


@contextlib.contextmanager
def planted_pycache():
    """A bytecode file in this worktree's canre install, while the script runs; True when it is
    there. In a worktree where Python always ran with -B, the script has nothing to leave
    out, and the mutant that ships __pycache__ survived (2026-12-29). As in
    test_baseline_host_run.py. The runs before it have installed canre."""
    pkg = os.path.join(TOP, "scratch", "canre", CANRE_COMMIT, "canre")
    if not os.path.isdir(pkg):
        yield False
        return
    d = os.path.join(pkg, "__pycache__")
    f = os.path.join(d, "planted_%d.pyc" % os.getpid())
    os.makedirs(d, exist_ok=True)
    try:
        with open(f, "wb") as fh:
            fh.write(b"planted by test_gi_host_run_env.py\n")
        yield True
    finally:
        os.remove(f)
        if not os.listdir(d):
            os.rmdir(d)


def canre_checks(root):
    """11. canre, installed here and shipped (batch 2026-12-03 group (b) item 3, 2026-12-04),
    in the unpacked copy (root)."""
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


RX_MODES = (("--shim", "shim"), ("--signals", "test_signals.py"), ("--only keyon", "run_tests.py"),
            ("--asan", "run_tests.py"), ("--checks", "test_cfg_build_id.py"), ("--margin", "load_margin.py"))


def checks():
    base = gi_paths.scratch("test_gi_host_run_env")
    try:
        bindir = setup(base)
        for mode, last in RX_MODES:
            rc, out, cmds, cwds, cp, home = run_mode(base, bindir, mode, "/srv/rev it/root")
            check("1 %s with RROOT: exit 0, every command from the copy" % mode,
                  rc == 0 and len(cmds) >= 2 and set(cwds) == {cp}, (rc, out[-300:], len(cmds), set(cwds)))
            seed(cp)
            got = host(base, bindir, cmds[-1], home) if cmds else None
            check("1 %s: the host command sees REVERSE_IT_DIR = RROOT (with a space)" % mode,
                  got == "/srv/rev it/root|" + last, got)
            rc, out, cmds, cwds, cp, home = run_mode(base, bindir, mode, None)
            check("3 %s with RROOT unset: exit non-zero naming RROOT, nothing sent, the copy untouched" % mode,
                  rc != 0 and "RROOT" in out and cmds == [] and os.listdir(cp) == [], (rc, out[-200:], len(cmds)))
        for mode, last in (("--shim", "shim"), ("--only keyon", "run_tests.py")):
            rc, out, cmds, cwds, cp, home = run_mode(base, bindir, mode, "~/rev it")
            seed(cp)
            got = host(base, bindir, cmds[-1], home) if cmds else None
            check("2 %s with RROOT ~/rev it: the host command sees its $HOME/rev it" % mode,
                  rc == 0 and got == home + "/rev it|" + last, (rc, got, home))
        for mode in ("--sched", "--canre", "--sync-only"):
            rc, out, cmds, cwds, cp, home = run_mode(base, bindir, mode, None)
            check("4 control: %s with RROOT unset runs (exit 0, its command sent)" % mode,
                  rc == 0 and len(cmds) >= 2, (rc, out[-200:], cmds[-1:]))
        cp0 = os.path.join(base, "copy_seeded")
        seed(cp0)
        got = host(base, bindir, "cd %s/test/gen_inhibit_shim && ./shim_test" % shlex.quote(cp0), base)
        check("4 control: a host command without the export sees no REVERSE_IT_DIR", got == "UNSET|shim", got)

        rc, out, cmds, cwds, cp, home = run_mode(base, bindir, "--shim", "/srv/rit")
        seed(cp)
        log = []
        host(base, bindir, cmds[-1] if cmds else "", home, log=log)
        canre_check = "py -B %s/tools/bench/canre_pin.py check [CANRE_DIR=%s/canre/%s]" % (cp, cp, CANRE_COMMIT)
        check("5 --shim: the shipped canre is checked, with CANRE_DIR at it, before make, then the shim runs",
              rc == 0 and log[:1] == [canre_check]
              and [l.split()[0] for l in log[1:]] == ["make", "make", "shim_test", "shim_test_pro"] and host.rc == 0,
              (rc, log, host.rc))
        for exe, ran in (("shim_test", ["shim_test"]), ("shim_test_pro", ["shim_test", "shim_test_pro"])):
            flog = []
            host(base, bindir, cmds[-1] if cmds else "", home, log=flog, shim_fails=exe)
            check("7 --shim: %s fails -> exit non-zero, nothing after it" % exe,
                  host.rc != 0 and [l for l in flog if l.startswith("shim")] == ran, (host.rc, flog))
        check("7 --shim: make is given WICANDIR, the synced pinned vtrux/wican",
              log[1:3] == ["make -s clean", "make -s WICANDIR=%s/shared/wican" % cp], log)
        host(base, bindir, cmds[-1] if cmds else "", home, py_fails=True, log=log)
        check("5 --shim: when the canre check fails, nothing after it runs", log == [canre_check], log)
        rc, out, cmds, cwds, cp, home = run_mode(base, bindir, "--canre", None)
        check("6 --canre with RROOT unset: exit 0, its command sent", rc == 0 and len(cmds) >= 2, (rc, out[-200:]))
        host(base, bindir, cmds[-1] if cmds else "", home, log=log)
        cc = "py -B %s/tools/bench/canre_pin.py check [CANRE_DIR=%s/canre/%s]" % (cp, cp, CANRE_COMMIT)
        check("6 --canre: the host command checks the shipped canre, with CANRE_DIR at it, and does nothing else",
              log == [cc], log)
        rc, out, cmds, cwds, cp, home = run_mode(base, bindir, "--canre", None, {"CANRE_DIR": "/nowhere/canre-elsewhere"})
        host(base, bindir, cmds[-1] if cmds else "", home, log=log)
        cc = "py -B %s/tools/bench/canre_pin.py check [CANRE_DIR=%s/canre/%s]" % (cp, cp, CANRE_COMMIT)
        check("11 --canre with CANRE_DIR set here to another folder: exit 0, the host command still checks the "
              "pin's shipped folder", rc == 0 and log == [cc], (rc, out[-300:], log))

        # 9. the scenarios, then the suite
        rc, out, cmds, cwds, cp, home = run_mode(base, bindir, "--only keyon", "/srv/rit")
        seed(cp)
        host(base, bindir, cmds[-1] if cmds else "", home, log=log)
        cd = "[CANRE_DIR=%s/canre/%s]" % (cp, CANRE_COMMIT)
        want = ["make -s", "py make_scenarios.py " + cd, "py replay_stimulus_delta.py --regen " + cd,
                "py run_tests.py --only keyon " + cd]
        check("9 the suite: the runner built, the scenarios made, the replays cut with the copy's canre, then "
              "run_tests.py with its arguments", log == want, log)
        host(base, bindir, cmds[-1] if cmds else "", home, make_fails="-s", log=log)
        check("9 ... and when the build fails, nothing after it runs", log == ["make -s"], log)
        check("13 without --bless, no goldens come back", not any("golden" in c for c in cmds), cmds[-2:])
        rc, out, cmds, cwds, cp, home = run_mode(base, bindir, "--bless", "/srv/rit")
        check("13 --bless: after run_tests.py --bless, the copy's goldens come back (a tar of its golden/)",
              rc == 0 and len(cmds) >= 2 and cmds[-2].endswith("run_tests.py --bless")
              and cmds[-1] == "tar -C %s -czf - test/gen_inhibit_host/golden" % shlex.quote(cp),
              (rc, out[-300:], cmds[-2:]))

        # 8. the sync, unpacked for real
        with planted_pycache() as planted:
            rc, out, cmds, cwds, cp, home = run_mode(base, bindir, "--sync-only", None)
        check("11 the install had bytecode to leave out while the sync ran", planted, CANRE_COMMIT)
        archive =os.path.join(base, "calls_%d_synconly.in" % len(RUNS), "0")
        check("8 --sync-only: exit 0, the archive sent, and its host command only unpacks into the copy",
              rc == 0 and os.path.isfile(archive) and cmds[:1] == ["tar xzf - -C " + shlex.quote(cp)],
              (rc, out[-200:], cmds[:1]))
        if cmds:
            with open(archive, "rb") as fh:
                r = subprocess.run([BASH, "-c", cmds[0]], stdin=fh, capture_output=True, timeout=120)
            got = {os.path.relpath(os.path.join(d, f), cp) for d, _, fs in os.walk(cp) for f in fs}
            check("8 unpacked into the empty copy: exit 0, the shipped files there",
                  r.returncode == 0 and [p for p in SHIPPED if p not in got] == [],
                  (r.returncode, r.stderr[-200:], [p for p in SHIPPED if p not in got]))
            ro = [os.path.relpath(p, cp) for d, ds, fs in os.walk(cp) for p in [d] + [os.path.join(d, f) for f in fs]
                  if not os.stat(p).st_mode & 0o200]
            check("8 every file and folder in it is writable by its owner (the copy's removal works)", ro == [], ro[:5])
            staged_checks(base, os.path.join(cp, "tools", "bench"))
            canre_checks(cp)

        # 12. the run's own copy; another run's export folder there meanwhile (the parent in use)
        in_use = os.path.join(EXPORTS, "in_use_%d" % os.getpid())
        os.makedirs(in_use, exist_ok=True)
        try:
            for fail in (None, "canre_pin.py check"):
                before = set(os.listdir(EXPORTS)) if os.path.isdir(EXPORTS) else set()
                rc, out, cmds, cwds, cp, home = run_mode(base, bindir, "--canre", None, copy=False, fail_on=fail)
                label = "12 --canre with no GI_HOST_COPY" + (", the check failing" if fail else "")
                mine = sorted(set(cwds))
                copy = mine[0] if len(mine) == 1 else None
                check("%s, another run's export folder there: exit %s, every command from "
                      "<worktree>/scratch/gen-inhibit-host/gi_host_<pid>" % (label, "non-zero" if fail else "0"),
                      (rc != 0 if fail else rc == 0) and copy is not None and os.path.dirname(copy) == HOSTS
                      and re.fullmatch(r"gi_host_\d+", os.path.basename(copy)) is not None, (rc, mine, out[-200:]))
                pid = os.path.basename(copy or "_x").split("_")[-1]
                pylog = os.path.join(base, "calls_%d_canre.pylog" % len(RUNS))
                py = open(pylog, encoding="utf-8").read().splitlines() if os.path.exists(pylog) else []
                exp = os.path.join(EXPORTS, pid, "diag_schemas")
                check("%s: the gi_diag export goes to the run's own folder, scratch/gi-host-export/<pid>" % label,
                      any(l.endswith(" export " + exp) for l in py), (exp, [l for l in py if " export " in l]))
                check("%s: afterwards the copy and the run's export folder are gone, the other run's kept" % label,
                      copy is not None and not os.path.exists(copy) and not os.path.exists(os.path.join(EXPORTS, pid))
                      and (set(os.listdir(EXPORTS)) if os.path.isdir(EXPORTS) else set()) == before, (copy, pid))
                check("%s: HOME, a fresh empty folder, is still empty" % label, os.listdir(home) == [], os.listdir(home))
        finally:
            if os.path.isdir(in_use):      # a run that removes the whole parent takes it (the check fails then)
                os.rmdir(in_use)
            try:
                os.rmdir(EXPORTS)
            except OSError:
                pass                       # another run's export folder in it

        # 14. retired
        for mode, more in (("--pull-goldens", None), ("--scenarios", None), ("--sched", {"DEST": "gi_host"})):
            rc, out, cmds, cwds, cp, home = run_mode(base, bindir, mode, "/srv/rit", more)
            check("14 %s%s: refused (2), nothing sent" % (mode, " with DEST" if more else ""),
                  rc == 2 and cmds == [] and "retired" in out, (rc, out[-200:], cmds[:1]))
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
    ("--shim sends no export", '"${RX}${CX}$PY -B $HOST_CQ/tools/bench/canre_pin.py check && cd $HOST_CQ/test/gen_inhibit_shim',
     '"${CX}$PY -B $HOST_CQ/tools/bench/canre_pin.py check && cd $HOST_CQ/test/gen_inhibit_shim'),
    ("--signals sends no export", '"${RX}cd $HOST_CQ/test/gen_inhibit_host', '"cd $HOST_CQ/test/gen_inhibit_host'),
    ("the scenarios made with no export", 'PREP="${RX}${CX}cd', 'PREP="${CX}cd'),
    ("RROOT not quoted", '      *)     RQ=$(printf %q "$RROOT") ;;\n    esac\n    RX=',
     '      *)     RQ=$RROOT ;;\n    esac\n    RX='),
    ("a leading ~/ quoted with the rest", '      "~/"*) RQ=\'"$HOME"/\'$(printf %q "${RROOT#"~/"}") ;;',
     '      "~/"*) RQ=$(printf %q "$RROOT") ;;'),
    ("RROOT given a default", 'RROOT="${RROOT:?set RROOT', 'RROOT="${RROOT:-/srv/default}"; : "${RROOT:?set RROOT'),
    ("RROOT only for --shim and --signals", "  shim|signals|suite|asan|checks|margin)\n    RROOT=", "  shim|signals)\n    RROOT="),
    ("RROOT not for --margin", "  shim|signals|suite|asan|checks|margin)\n    RROOT=", "  shim|signals|suite|asan|checks)\n    RROOT="),
    ("--shim without the canre check", '"${RX}${CX}$PY -B $HOST_CQ/tools/bench/canre_pin.py check && cd $HOST_CQ/test/gen_inhibit_shim',
     '"${RX}${CX}cd $HOST_CQ/test/gen_inhibit_shim'),
    ("--shim builds even when the canre check fails", "canre_pin.py check && cd $HOST_CQ/test/gen_inhibit_shim",
     "canre_pin.py check; cd $HOST_CQ/test/gen_inhibit_shim"),
    ("--canre not a mode", "  --canre)         mode=canre;     shift ;;\n", ""),
    ("--shim make without WICANDIR", "make -s WICANDIR=$HOST_CQ/shared/wican && ./shim_test", "make -s && ./shim_test"),
    # the WiCAN Pro's configuration (2026-12-29)
    ("--shim runs the C3's build only", " && echo '--- the WiCAN Pro configuration (spec 12.4 Per board)' && ./shim_test_pro\"", '"'),
    ("--shim passes when the C3's build fails", "/shared/wican && ./shim_test && echo", "/shared/wican && ./shim_test ; echo"),
    ("shared/state_copy not shipped", " shared/twai_port shared/state_copy \\\n", " shared/twai_port \\\n"),
    ("--canre installs in the copy again", '    on_host "${CX}$PY -B $HOST_CQ/tools/bench/canre_pin.py check"\n',
     '    on_host "${CX}$PY -B $HOST_CQ/tools/bench/canre_pin.py install"\n'),
    ("--canre sets no CANRE_DIR", '    on_host "${CX}$PY -B $HOST_CQ/tools/bench/canre_pin.py check"\n',
     '    on_host "$PY -B $HOST_CQ/tools/bench/canre_pin.py check"\n'),
    ("--shim sets no CANRE_DIR", '"${RX}${CX}$PY -B', '"${RX}$PY -B'),
    ("the scenarios made with no CANRE_DIR", 'PREP="${RX}${CX}cd', 'PREP="${RX}cd'),
    ("CANRE_DIR names the remote's old install", 'CX="export CANRE_DIR=$HOST_CQ/canre/$CANRE_COMMIT && "',
     'CX="export CANRE_DIR=$HOST_CQ/scratch/canre/$CANRE_COMMIT && "'),
    ("CANRE_DIR from the caller's environment", 'CANRE_LOCAL="$(env -u CANRE_DIR $LOCAL_PY', 'CANRE_LOCAL="$($LOCAL_PY'),
    ("canre not shipped", '    -C "$CANRE_SCRATCH" --exclude=__pycache__ "canre/$CANRE_COMMIT" \\\n', ""),
    ("canre shipped with its __pycache__", ' --exclude=__pycache__ "canre/', ' "canre/'),
    ("vtrux_pins not staged", '$LOCAL_PY -B "$CANRE_PY" stage "$EXPORT_PARENT/core/tools/bench" >/dev/null\n', ""),
    ("vtrux_pins not shipped", "      tools/bench/vtrux_pins tools/bench/vtrux_pins.json \\\n", ""),
    ("vtrux_pins shipped without its record", " tools/bench/vtrux_pins tools/bench/vtrux_pins.json \\",
     " tools/bench/vtrux_pins \\"),
    ("shared/diag not shipped", '    -C "$DIAG_ROOT" shared/diag \\\n', ""),
    ("the checkout's read-only mode carried across", "tar --mode=u+w -C", "tar -C"),
    ("the shared scratch helper not shipped",
     '    -C "$EXPORT_PARENT/core" tools/bench/gi_scratch_core.py tools/bench/gi_scratch_core.json \\\n', ""),
    ("the shared scratch helper shipped without its record",
     " tools/bench/gi_scratch_core.py tools/bench/gi_scratch_core.json \\", " tools/bench/gi_scratch_core.py \\"),
    # 2026-12-17: the run's own copy, the scenarios it makes, the goldens it brings back
    ("the sync into the home folder", '  | on_host "tar xzf - -C $HOST_CQ"', '  | on_host "tar xzf - -C ~"'),
    ("the copy and its export not removed at the end", "trap 'rc=$?; host_copy_end; rm -rf \"$EXPORT_PARENT\" || true;",
     "trap 'rc=$?;"),
    ("the export not removed at the end", "trap 'rc=$?; host_copy_end; rm -rf \"$EXPORT_PARENT\" || true;",
     "trap 'rc=$?; host_copy_end;"),
    # Without "exit $rc" bash keeps the status of an EXIT trap whose last command passes (checked
    # 2026-12-17), so dropping it alone changes nothing; under set -e a failing unguarded command
    # in the trap then sets it, as rmdir does with another run's export folder there (item 12).
    ("the exit status not kept at the end", "2>/dev/null || true; exit $rc' EXIT", "2>/dev/null' EXIT"),
    ("the export shared by every run", 'EXPORT_PARENT="$TOP/scratch/gi-host-export/$$"', 'EXPORT_PARENT="$TOP/scratch/gi-host-export"'),
    ("no scenarios made", " && $PY make_scenarios.py && $PY replay_stimulus_delta.py --regen && \"",
     " && $PY replay_stimulus_delta.py --regen && \""),
    ("no replays cut", " && $PY make_scenarios.py && $PY replay_stimulus_delta.py --regen && \"", " && $PY make_scenarios.py && \""),
    ("no runner built first", 'test/gen_inhibit_host && make -s && $PY make_scenarios.py', 'test/gen_inhibit_host && $PY make_scenarios.py'),
    ("the suite without the scenarios", '    on_host "${PREP}$PY run_tests.py $*"', '    on_host "${RX}cd $HOST_CQ/test/gen_inhibit_host && $PY run_tests.py $*"'),
    ("the goldens not brought back", '      *" --bless "*)\n', '      *" --never "*)\n'),
    ("the goldens always brought back", '    case " $* " in\n      *" --bless "*)', '    case " --bless " in\n      *" --bless "*)'),
    ("--pull-goldens taken", '  --pull-goldens|--scenarios)\n', '  --scenarios)\n'),
    ("DEST taken", '[ -z "${DEST:-}" ] || {', 'true || {'),
]


def main():
    if "--mutants" not in sys.argv[1:]:
        got = checks()
        print("\n%s" % ("all ok" if not got else "%d FAIL: %s" % (len(got), "; ".join(got))))
        return 1 if got else 0
    only = {int(x) for a in sys.argv[1:] if a.startswith("--only=") for x in a[7:].split(",")}
    base = gi_paths.scratch("test_gi_host_run_env_mutants")
    src = open(SCRIPT, encoding="utf-8", newline="").read()
    killed = errors = 0
    try:
        for n, (name, old, new) in enumerate(MUTANTS, 1):
            if only and n not in only:
                continue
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
            crashed = "Traceback" in r.stderr
            dead = bool(fails) and not crashed
            killed += dead
            print("%s m%d %s%s" % ("KILLED  " if dead else ("CRASHED " if crashed else "SURVIVED"), n, name,
                                   "".join("\n           " + f[:130] for f in fails[:2])))
            # a mutant that leaves its copy or export behind (the point of some): gone before the next one
            for parent in (HOSTS, EXPORTS):
                for x in (os.listdir(parent) if os.path.isdir(parent) else []):
                    pid = x.rsplit("_", 1)[-1]
                    if pid.isdigit() and not os.path.exists("/proc/" + pid):
                        gi_paths.remove_tree(os.path.join(parent, x))
            if os.path.isdir(EXPORTS) and set(os.listdir(EXPORTS)) & {"core", "diag_schemas"}:
                for x in ("core", "diag_schemas"):            # the shared export a mutant made
                    gi_paths.remove_tree(os.path.join(EXPORTS, x))
    finally:
        gi_paths.remove_tree(base)
    total = len(only) if only else len(MUTANTS)
    print("\n%d of %d killed by a check, %d errors" % (killed, total, errors))
    return 0 if killed == total and not errors else 1


if __name__ == "__main__":
    sys.exit(main())
