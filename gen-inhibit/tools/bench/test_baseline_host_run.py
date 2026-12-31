#!/usr/bin/env python3
"""Test baseline_host_run.sh's project-folder lines (methodology, 2026-10-20).

The remote script sets $REVERSE_IT_DIR to $RROOT, and the long-arm fixture step
passes the folder to from_capture.py as --project-dir when the archive has
test/gen_inhibit_host/project_dir.py, else as --repo (the commits before the
rename). $GEN_INHIBIT_REPO is $RROOT for those earlier commits only, and unset for
the others, even when the remote's environment has it: gi_paths refuses it as
retired on import (2026-10-31, the step 1b acceptance's emulated run).

RROOT reaches the remote script as one quoted word (host-run commit, 2026-10-22):
a root with spaces is one path in the exports, in from_capture's two arguments and
in the fixture-source hash, and a leading ~/ is the remote's $HOME.

A fake host shell (HOST_BASH; a fake `ssh` first on PATH until the remote mode was retired,
2026-12-17) swallows the archive, saves the heredoc (the remote script, now the host
script) and writes nothing else. Then the script's project-folder lines,
its long-arm step and its fixture-source hash are run in fake archive trees, one
with project_dir.py and one without, with `step` printing each argument in
brackets; then again for a root with spaces and a root under ~/. Nothing reaches
madhouse-debian.

The archive (2026-10-25): the fake ssh saves what the copy's tar would unpack. A
commit with the bench's gi_diag.py ships it, pins.json and the diag_schemas/ export beside
main/ and test/; the old commit ships main/ and test/ only. The test_cfg_build_id step
runs where the archive has the test, and not where it does not.

Each commit at its own layout (port step 0d, 2026-10-26): a commit before the move
(GI_TEST_ROOT_COMMIT, default e7263bb) gives a copy with main/, test/ and
tools/gen_inhibit/bench/; a commit from the move on (GI_TEST_DECODE_COMMIT, default this
tree's HEAD, so run it at a merge of both halves of the move) gives firmware/main/, test/
and tools/bench/, and no main/ at the root; a commit with only the tester's half of the
move (c6c7fe4) is refused. The remote script takes the WiCAN sources from firmware/main/
where the copy has it, else main/. Needs a gen-inhibit worktree (FW, default this project
folder, gi_paths.project_root()) for `git archive`.

canre and the stock headers (2026-10-29, found on the step 1a acceptance's first emulated
run, where every replay regen, the long-arm fixture and the shims failed on them): a commit
with tools/bench/canre_pin.py ships it, and the remote script runs a canre_install step
before replays_regen; a commit with the shim's wican_ref.py (port step 1a on) ships
shared/wican at the tag its idf_component.yml pins, byte for byte, at shared/wican/, and the
remote script exports WICANDIR to it. A project-layout commit before 1a
(GI_TEST_PRE1A_COMMIT, default 0b03841) has canre_pin.py and ships no headers; the
root-layout commit has neither.

The CAN port (port step 1b, 2026-10-31): a commit with no firmware/main/can.c
(GI_TEST_DECODE_COMMIT, HEAD) also ships shared/can_port and shared/twai_port at the same
tag beside shared/wican, the five files the shim compiles from them byte for byte, and its
source hashes name those five instead of $M/can.c. A 1a commit (GI_TEST_1A_COMMIT, default
17ec04c) ships shared/wican only, can.h in it, and hashes $M/can.c.

The WiCAN Pro (2026-12-29): a commit whose shim has page_copy.c (GI_TEST_DECODE_COMMIT, HEAD)
also ships shared/state_copy, byte for byte, and its source hashes name state_copy.c and
twai_port's S3 register file too. One before it (GI_TEST_PRE_PRO_COMMIT, default baf9a84c)
ships and hashes neither. Where the shim's Makefile has the target shim_test_pro, the host
script runs that build, plain and with the sanitisers, and not where it has none.

gi_paths beside canre_pin (2026-10-31, found on the step 1b acceptance's emulated run,
where canre_install, every replay regen, the long-arm fixture and the shims' longarm
build failed on the import): a commit with both ships gi_paths.py beside canre_pin.py,
byte for byte, and canre_pin imports from the copy's tools/bench/ alone, with no
retired setting in the environment.

shared/diag (stage (b) batch 2, 2026-11-23, found on batch 2's emulated run, where H's
make stopped at diag_host.py): a commit with test/diag_host/diag_host.py (DECODE_COMMIT)
ships every file of shared/diag at the tag its idf_component.yml pins vtrux/diag at, byte
for byte, at shared/diag/, and nothing else there; the copy's own diag_host.py finds it;
the log names the tag and diag_pack.c's hash before the first step. The 1a commit ships
none.

The shared scratch helper (port step 4 item 3; the gen-inhibit reviewer's ruling,
2026-11-26): a commit whose gi_paths names gi_scratch_core.json (DECODE_COMMIT) also ships
tools/bench/gi_scratch_core.py, byte for byte shared/bench's vtrux_bench/scratch.py at the
pin its own shared_pins.json gives, and gi_scratch_core.json, which names that pin and the
file's sha256; the copy's gi_paths, with no git, removes a folder through it. A commit
whose gi_paths has its own removal (GI_TEST_OLD_GP_COMMIT, default 4c3afb4d) ships
gi_paths.py and neither file. The stage does not hang on how git writes (2026-11-27,
found by the whole tools test set on d9c087b5): with a git first on PATH that writes
gi_paths.py in two parts with a pause, the copy still holds both files. Under pipefail,
"git show | grep -q" was false about 1 time in 4, and the stage was skipped.

    python3.13 -B gen-inhibit/tools/bench/test_baseline_host_run.py
    python3.13 -B gen-inhibit/tools/bench/test_baseline_host_run.py --mutants [--only=N,M]

--mutants runs the unmutated copy first, as the control (2026-10-29): if it fails, no
mutant is judged and the run exits 1. On Windows (py -3.14) run it from Git Bash: the
checks need Git's bash first on PATH, and under a PATH whose bash is WSL's every check
fails.

No home-folder writes (2026-12-17, gen-inhibit reviewer, on the user's order): each run has
HOME a fresh empty folder, REMOTE this host. After the plain run its copy,
<worktree>/scratch/gen-inhibit-host/baseline_<commit>_<pid>, is gone, the host script starts
in it, and HOME is still empty; CANRE_DIR and WICANDIR name that copy. Then --b15host runs for
real on GI_TEST_DECODE_COMMIT (the copy built, the check run over it): exit 0, the mode line
first, every diag frame decoding and "exit 0" last; and with PY a command that fails, the file
ends with the build's failure and "exit 2". After each, no copy, no stage, HOME empty. And
--b15host with the fake host shell on GI_TEST_B15_OLD_COMMIT (default 55f82fc2, whose
diag_decode_check.py is not this harness's): the copy's b15host/ holds this harness's
diag_decode_check.py, gi_diag.py and pins.json byte for byte, not the commit's.

On Linux (2026-11-12, the reviewer's Linux leftovers): the fake ssh is made executable,
else bash passes it over for the real one, and the script's local Python (LOCAL_PY) is
python3.13 by default, not Windows' py -3.14. Before these, 52 checks and the control
failed on madhouse-debian. Gen-inhibit tester.
"""
import contextlib
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import gi_paths  # noqa: E402  SeaDrive paths (goal-20 move, 2026-10-22)

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = "baseline_host_run.sh"
BASH = shutil.which("bash") or r"C:/Program Files/Git/usr/bin/bash.exe"
FW = os.environ.get("FW") or gi_paths.project_root()
COMMIT = os.environ.get("GI_TEST_COMMIT", "2a1a0f1")
DECODE_COMMIT = os.environ.get("GI_TEST_DECODE_COMMIT", "HEAD")    # the project layout, with gi_diag.py
B15_OLD_COMMIT = os.environ.get("GI_TEST_B15_OLD_COMMIT", "55f82fc2")  # its diag_decode_check.py not this one's
ROOT_COMMIT = os.environ.get("GI_TEST_ROOT_COMMIT", "e7263bb")      # the root layout, with gi_diag.py
PART_COMMIT = "c6c7fe4"                                             # only the tester's half of the move
PRE1A_COMMIT = os.environ.get("GI_TEST_PRE1A_COMMIT", "0b03841")    # the project layout, canre pinned, before 1a
ONEA_COMMIT = os.environ.get("GI_TEST_1A_COMMIT", "17ec04c")        # 1a: vtrux/wican, main/can.c still there
# What the shims compile from the shared checkout at 1b (the shim's Makefile), shipped byte for byte
SHARED_1B = ["shared/wican/comm_server.h", "shared/can_port/include/can.h", "shared/can_port/can_port.c",
             "shared/can_port/can_stock.c", "shared/twai_port/twai_port.c", "shared/twai_port/twai_port_ll_esp32c3.c",
             "shared/twai_port/test/twai_fake.c"]
# $LAYERS: the core's other sources, where the commit has them (one file per layer, 2026-12-28)
HASH_1B = ("sha256sum $M/gen_inhibit_core.c $LAYERS $M/gen_inhibit.c $M/gi_sched.c shared/can_port/can_port.c "
           "shared/can_port/can_stock.c shared/twai_port/twai_port.c shared/twai_port/twai_port_ll_esp32c3.c "
           "shared/twai_port/test/twai_fake.c")
# The WiCAN Pro (2026-12-29): what a commit with the shim's page_copy.c adds to both
SHARED_PRO = ["shared/state_copy/state_copy.c", "shared/twai_port/twai_port_ll_esp32s3.c"]
HASH_PRO = HASH_1B + " " + " ".join(SHARED_PRO)
PRE_PRO_COMMIT = os.environ.get("GI_TEST_PRE_PRO_COMMIT", "baf9a84c")   # 1b's layout, no page_copy.c
HASH_OLD ="sha256sum $M/gen_inhibit_core.c $LAYERS $M/gen_inhibit.c $M/gi_sched.c $M/can.c"
RROOT = "fake-rit-root"
SPACED = "fake rit/My Libraries"            # spaces, as NICKY-XPS's own root has (relative, made in the tree)
TILDE = "~/fake-rit"                        # as the settings' gi_host_root is written
CAPTURE_REL = "projects/vtrux/notes/artifacts/gen-inhibit/runs/scottsvalley_armable_300s.log"
CAPTURE_BODY = b"fake capture\n"
FAILS = []


def fw(p):
    return p.replace("\\", "/")


def check(name, ok, detail=""):
    print("%s  %s%s" % ("ok  " if ok else "FAIL", name, "" if ok else "  -- %r" % (detail,)))
    if not ok:
        FAILS.append(name)


# The fake ssh reads stdin only where the remote command does ("bash -s", "tar xf -"), as a real
# ssh's remote end does; any other command ends without reading it, as a real ssh returns when
# its remote command exits. Until 2026-11-20 the last branch was `cat > /dev/null`, which waited
# for the caller's stdin to close: the script's last call (`tar czf -` of the traces) has no
# stdin of its own, so with the test's stdin an open pipe, as some of the tester's full runs'
# were, the script hung there to the 300 s timeout (the gen-inhibit reviewer's answer to
# b2386988: 5 of 7 full runs from 2026-11-18 to 2026-11-20; alone it passed).
#
# Since 2026-12-17 (the remote mode retired; no home-folder writes) the fake is the host shell,
# host_target.sh's HOST_BASH, called as `fake -c <command>` from the run's copy with only HOME,
# USER, LOGNAME, PATH, LANG and PYTHONUSERBASE in its environment, so where it saves is
# written in a file beside it (@BIN@), not passed as CAPTURE and ARCHIVE.
FAKE_SSH = r"""#!/usr/bin/env bash
# the second argument is the host command; "bash -s" carries the script on stdin
CAPTURE=$(cat @BIN@/capture_to); ARCHIVE=$(cat @BIN@/archive_to)
case "$2" in
  "bash -s") cat > "$CAPTURE"; echo "=== exit 0 (fake)" ;;
  *"tar xf"*) if [ -n "$ARCHIVE" ]; then cat > "$ARCHIVE"; else cat > /dev/null; fi ;;
  *) ;;
esac
exit 0
"""
# The fake as it was before 2026-11-20, for the can-fail of "stdin held open": it hangs there.
FAKE_SSH_READS_ALL = FAKE_SSH.replace("  *) ;;\n", "  *) cat > /dev/null ;;\n")


def remote_script(script_dir, tmp, rroot=RROOT, tag="plain", commit=None, fake=FAKE_SSH, stdin=subprocess.DEVNULL,
                  timeout=300, b15host=False, gi_out=True, reverse_it=None):
    """Run the script with the fake host shell as HOST_BASH, REMOTE this host and HOME a fresh
    empty folder (HOMES[tag]). Its stdin is /dev/null unless `stdin` is given; a run past
    `timeout` is killed and returns rc None. With b15host, it is a --b15host run, with
    B15_HARNESS this test's folder. With gi_out False, GI_OUT is not set; reverse_it, if
    given, is its REVERSE_IT_DIR."""
    import site
    import socket
    bin_ = os.path.join(tmp, "bin")
    if not os.path.isdir(bin_):
        os.makedirs(bin_)
        with open(os.path.join(bin_, "ssh"), "w", newline="\n") as fh:
            fh.write(fake.replace("@BIN@", shlex.quote(bin_)))
        os.chmod(os.path.join(bin_, "ssh"), 0o755)
    cap = os.path.join(tmp, "remote_%s.sh" % tag)
    arc = os.path.join(tmp, "archive_%s.tar" % tag)
    for name, path in (("capture_to", cap), ("archive_to", arc)):
        with open(os.path.join(bin_, name), "w") as fh:
            fh.write(path)
    home = HOMES[tag] = os.path.join(tmp, "home_" + tag)
    os.makedirs(home, exist_ok=True)
    e = {k: v for k, v in os.environ.items() if k not in ("GI_HOST_COPY", "B15_HARNESS")}
    e.update({"FW": fw(FW), "RROOT": rroot, "PY": "PYTHON", "GI_OUT": fw(os.path.join(tmp, "out_" + tag)),
              "REMOTE": socket.gethostname(), "HOST_BASH": os.path.join(bin_, "ssh"), "HOME": home,
              "PYTHONUSERBASE": site.getuserbase(), "MSYS_NO_PATHCONV": "1"})
    if b15host:
        e["B15_HARNESS"] = HERE
    if not gi_out:
        del e["GI_OUT"]
    if reverse_it is not None:
        e["REVERSE_IT_DIR"] = reverse_it
    try:
        r = subprocess.run([BASH, fw(os.path.join(script_dir, SCRIPT))] + (["--b15host"] if b15host else [])
                           + [commit or COMMIT], capture_output=True,
                           text=True, env=e, timeout=timeout, stdin=stdin)
    except subprocess.TimeoutExpired as x:
        return None, "", "timed out after %s s; %s" % (timeout, (x.stdout or b"")[-300:])
    s = open(cap, encoding="utf-8").read() if os.path.exists(cap) else ""
    return r.returncode, s, r.stdout + r.stderr


def pro_checks(script_dir, tmp, script):
    """The WiCAN Pro's shim build (2026-12-29): its two steps where the Makefile has the target, none
    where it has not; and a commit from before page_copy.c ships and hashes nothing of it."""
    m = re.search(r"^if grep -q '\^shim_test_pro:' Makefile; then\n.*?^fi\n", script, re.S | re.M)
    check("the host script has the Pro's shim steps, after the C3's and before the scheduler's",
          m is not None and script.find("step shim_autoarm_asan") < m.start() < script.find("step sched bash"),
          script[-1500:-900])
    for label, make, want in (("with", "shim_test: a\n\nshim_test_pro: a\n", ["shim_pro", "shim_pro_asan"]),
                              ("without", "shim_test: a\nx := shim_test_pro\n", [])):
        d = os.path.join(tmp, "pro_make_" + label)
        os.makedirs(d)
        with open(os.path.join(d, "Makefile"), "w", encoding="utf-8") as fh:
            fh.write(make)
        r = subprocess.run([BASH, "-c", 'step() { echo "STEP|$1|$4"; }\n' + (m.group(0) if m else "false\n")], cwd=d,
                           capture_output=True, text=True, timeout=30)
        steps = [ln.split("|") for ln in r.stdout.splitlines() if ln.startswith("STEP|")]
        check("a Makefile %s the target: %s" % (label, " and ".join(want) if want else "no Pro step"),
              [s[1] for s in steps] == want and all("shim_test_pro && ./shim_test_pro" in s[2] for s in steps)
              and ["-fsanitize=address,undefined" in s[2] for s in steps] == [False, True][:len(want)],
              (r.stdout, r.stderr[-200:]))
    rc, s, out = remote_script(script_dir, tmp, tag="prepro", commit=PRE_PRO_COMMIT)
    names = archive_names(tmp, "prepro")
    check("a commit from before page_copy.c (%s): runs to the end, ships no shared/state_copy" % PRE_PRO_COMMIT,
          rc == 0 and s and any(n.startswith("shared/twai_port/") for n in names)
          and not any(n.startswith("shared/state_copy") for n in names), (rc, out[-300:]))
    check("... and its source hashes name neither file",
          HASH_1B in s and not any(f in s for f in SHARED_PRO), [ln for ln in s.splitlines() if ln.startswith("sha256sum")])


HOMES = {}
HOSTS =os.path.join(gi_paths.worktree_of(HERE), "scratch", "gen-inhibit-host")


STAGES = os.path.join(gi_paths.worktree_of(HERE), "scratch", "baseline-host-stage")


def dead(name):
    """A <...>_<pid> folder whose run has ended. Other runs (a parallel test) may use the same
    folders, so the checks count only what an ended run left."""
    pid = name.rsplit("_", 1)[-1]
    return pid.isdigit() and not os.path.exists("/proc/" + pid)


def stages(commit):
    """This commit's stages (<commit>_<pid>) that an ended run left in the worktree's scratch/."""
    return sorted(n for n in os.listdir(STAGES) if n.startswith(commit + "_") and dead(n)) \
        if os.path.isdir(STAGES) else []


def clear_dead():
    """Remove the stages and copies a killed run left (its EXIT trap never ran): those whose
    pid, the last part of the name, is gone. A live run's are left alone."""
    for parent in (STAGES, HOSTS):
        for n in (os.listdir(parent) if os.path.isdir(parent) else []):
            if dead(n):
                gi_paths.remove_tree(os.path.join(parent, n))


def copies(commit, kind="baseline"):
    """This commit's copies of `kind` that an ended run left in scratch/gen-inhibit-host/."""
    return sorted(n for n in os.listdir(HOSTS) if n.startswith("%s_%s_" % (kind, commit)) and dead(n)) \
        if os.path.isdir(HOSTS) else []


def b15_real(script_dir, tmp):
    """--b15host for real on DECODE_COMMIT (2026-12-17), HOME a fresh empty folder: a pass, then
    a fail (PY a python whose make_scenarios.py run fails). Each leaves no copy, no stage and
    an empty HOME."""
    import site
    import socket
    for tag, py in (("b15pass", "python3.13"), ("b15fail", "false")):
        home, out = os.path.join(tmp, "home_" + tag), os.path.join(tmp, "out_" + tag)
        os.makedirs(home)
        e = {k: v for k, v in os.environ.items() if k not in ("GI_HOST_COPY", "B15_HARNESS", "HOST_BASH")}
        e.update(FW=FW, RROOT=gi_paths.reverse_it_dir(), GI_OUT=out, REMOTE=socket.gethostname(), HOME=home, PY=py,
                 PYTHONUSERBASE=site.getuserbase(), B15_HARNESS=HERE)
        r = subprocess.run([BASH, os.path.join(script_dir, SCRIPT), "--b15host", DECODE_COMMIT], capture_output=True,
                           text=True, env=e, timeout=600, stdin=subprocess.DEVNULL)
        f = os.path.join(out, "B15_diag_decode_check_host_%s.txt" % DECODE_COMMIT)
        lines = open(f, encoding="utf-8").read().splitlines() if os.path.exists(f) else []
        if tag == "b15pass":
            check("--b15host for real on %s: exit 0, the mode line first, every diag frame decodes, exit 0 last"
                  % DECODE_COMMIT, r.returncode == 0 and lines[:1] and lines[0].startswith("# local mode: ")
                  and "all emitted diag frames decode against the DBC" in lines and lines[-1:] == ["exit 0"],
                  (r.returncode, lines[:1], lines[-3:], (r.stdout + r.stderr)[-300:]))
        else:
            check("--b15host for real, the copy's build failing: the file says so and ends exit 2",
                  lines[-2:] == ["B15host: the copy's host_runner or scenarios were not built", "exit 2"],
                  (r.returncode, lines[-3:], (r.stdout + r.stderr)[-300:]))
        check("--b15host for real (%s): afterwards no copy and no stage of this commit, and HOME is still empty"
              % tag[3:], copies(DECODE_COMMIT, "b15host") == [] and stages(DECODE_COMMIT) == [] and os.listdir(home) == [],
              (copies(DECODE_COMMIT, "b15host"), stages(DECODE_COMMIT), os.listdir(home)))


B15_FILES = ("diag_decode_check.py", "gi_diag.py", "pins.json")


def b15_files(script_dir, tmp):
    """--b15host ships THIS harness's check, decoder and pins, not the commit's (2026-12-17):
    with the fake host shell on B15_OLD_COMMIT, whose diag_decode_check.py is not this
    harness's, the copy's b15host/ holds this harness's three files byte for byte; afterwards
    no copy and no stage of that commit. On HEAD the two are the same files, so only an older
    commit tells them apart."""
    import tarfile
    old = subprocess.run(["git", "-C", HERE, "show", "%s:gen-inhibit/tools/bench/diag_decode_check.py" % B15_OLD_COMMIT],
                         capture_output=True).stdout
    want = {}
    for f in B15_FILES:
        with open(os.path.join(HERE, f), "rb") as fh:
            want[f] = fh.read()
    rc, _, out = remote_script(script_dir, tmp, tag="b15files", commit=B15_OLD_COMMIT, b15host=True)
    got = {}
    try:
        with tarfile.open(os.path.join(tmp, "archive_b15files.tar")) as t:
            for m in t.getmembers():
                n = m.name[2:] if m.name.startswith("./") else m.name
                if m.isfile() and n.startswith("b15host/") and n[len("b15host/"):] in B15_FILES:
                    got[n[len("b15host/"):]] = t.extractfile(m).read()
    except (OSError, tarfile.TarError) as e:
        got = {"error": repr(e)}
    check("--b15host with the fake host shell on %s, whose diag_decode_check.py is not this harness's: the copy's "
          "b15host/ holds this harness's %s, byte for byte" % (B15_OLD_COMMIT, ", ".join(B15_FILES)),
          bool(old) and old != want["diag_decode_check.py"] and got == want,
          (rc, bool(old) and old != want["diag_decode_check.py"],
           got.get("error") or sorted(f for f in B15_FILES if got.get(f) != want[f]), out[-300:]))
    check("... and afterwards no copy and no stage of %s, and HOME is still empty" % B15_OLD_COMMIT,
          copies(B15_OLD_COMMIT, "b15host") == [] and stages(B15_OLD_COMMIT) == [] and os.listdir(HOMES["b15files"]) == [],
          (copies(B15_OLD_COMMIT, "b15host"), stages(B15_OLD_COMMIT), os.listdir(HOMES["b15files"])))


def b15_no_out(script_dir, tmp):
    """--b15host without GI_OUT is refused before it writes anything (2026-12-18): a suite-test
    mutant with no GI_OUT wrote B15host's file and export into the record folder
    runs/baseline_<commit>/host, H's fallback. REVERSE_IT_DIR is an empty folder here, so a
    script that falls back writes there, not into the record."""
    rit = os.path.join(tmp, "rit_b15noout")
    os.makedirs(rit)
    rc, _, out = remote_script(script_dir, tmp, tag="b15noout", b15host=True, gi_out=False, reverse_it=rit)
    left = sorted(os.path.relpath(os.path.join(p, n), rit) for p, ds, fs in os.walk(rit) for n in ds + fs)
    check("--b15host with no GI_OUT: refused (exit 2) naming GI_OUT, and nothing written under REVERSE_IT_DIR",
          rc == 2 and "--b15host needs GI_OUT" in out and left == [], (rc, out[-300:], left[:5]))
    check("... and afterwards no copy and no stage of %s, and HOME is still empty" % COMMIT,
          copies(COMMIT, "b15host") == [] and stages(COMMIT) == [] and os.listdir(HOMES["b15noout"]) == [],
          (copies(COMMIT, "b15host"), stages(COMMIT), os.listdir(HOMES["b15noout"])))


def held_open(script_dir, tmp, fake, timeout):
    """The script run with its stdin a pipe whose write end this test keeps open (as a chain
    runner's or a session's background task's can be) until the run ends: (rc or None, output)."""
    rfd, wfd = os.pipe()
    try:
        rc, _, out = remote_script(script_dir, tmp, tag="heldopen", fake=fake, stdin=rfd, timeout=timeout)
    finally:
        os.close(rfd)
        os.close(wfd)    # a reader the timeout left behind (the old fake's cat) gets EOF and exits
    return rc, out


def run_lines(s, tree, home=None):
    """The project-folder lines, the long-arm step and the fixture-source hash of the
    remote script, in `tree` (HOME set to `home` when given)."""
    keep = []
    on = False
    for ln in s.splitlines():
        if ln.startswith("# The project folder"):
            on = True
        if on:
            keep.append(ln)
            if ln.startswith('echo "# project folder'):
                on = False
    keep += [ln for ln in s.splitlines() if ln.startswith("step longarm_fixture ")]
    keep += [ln for ln in s.splitlines() if ln.startswith('echo "fixture source sha256')]
    body = "\n".join(["step() { n=\"$1\"; shift; printf 'STEP %s:' \"$n\"; printf ' [%s]' \"$@\"; echo; }"] + keep +
                     ['echo "ENV REVERSE_IT_DIR=$REVERSE_IT_DIR GEN_INHIBIT_REPO=$GEN_INHIBIT_REPO"',
                      'echo "HOME IS $HOME"'])
    e = {k: v for k, v in os.environ.items() if k not in ("REVERSE_IT_DIR", "GEN_INHIBIT_REPO")}
    e["GEN_INHIBIT_REPO"] = "stale-from-the-remote"   # set for earlier commits, unset for the others
    e["MSYS_NO_PATHCONV"] = "1"
    if home is not None:
        e["HOME"] = fw(home)
    r = subprocess.run([BASH, "-c", body], cwd=tree, capture_output=True, text=True, env=e, timeout=60)
    return r.stdout + r.stderr, len(keep)


def archive_names(tmp, tag):
    """The members of the archive the fake ssh saved for `tag`, without the leading ./"""
    import tarfile
    p = os.path.join(tmp, "archive_%s.tar" % tag)
    if not os.path.exists(p) or not os.path.getsize(p):
        return []
    with tarfile.open(p) as t:
        return [n[2:] if n.startswith("./") else n for n in t.getnames()]


def cfg_step(s, tree):
    """The test_cfg_build_id lines of the remote script, run in `tree` with `step` printing."""
    keep = [ln for ln in s.splitlines() if "test_cfg_build_id" in ln and not ln.startswith("#")]
    body = "\n".join(["step() { printf 'STEP %s\\n' \"$1\"; }"] + keep)
    r = subprocess.run([BASH, "-c", body], cwd=tree, capture_output=True, text=True, timeout=60)
    return r.stdout + r.stderr, len(keep)


def guarded(s, word, tree, home=None, extra=()):
    """The remote script's one-line `if [ ... ]; then ...; fi` lines naming `word`, run in
    `tree` with `step` printing its name (HOME set to `home` when given)."""
    keep = [ln for ln in s.splitlines() if ln.startswith("if [ ") and word in ln]
    body = "\n".join(["step() { printf 'STEP %s\\n' \"$1\"; }"] + keep + list(extra))
    e = dict(os.environ)
    e["MSYS_NO_PATHCONV"] = "1"
    if home is not None:
        e["HOME"] = fw(home)
    r = subprocess.run([BASH, "-c", body], cwd=tree, capture_output=True, text=True, env=e, timeout=60)
    return r.stdout + r.stderr, len(keep)


def git_show(ref):
    r = subprocess.run(["git", "-C", FW, "show", ref], capture_output=True)
    return r.stdout if r.returncode == 0 else None


def tar_member(tmp, tag, name):
    import tarfile
    p = os.path.join(tmp, "archive_%s.tar" % tag)
    if not os.path.exists(p) or not os.path.getsize(p):
        return None
    with tarfile.open(p) as t:
        for m in t.getmembers():
            if m.name in (name, "./" + name):
                return t.extractfile(m).read()
    return None


def fake_root(base, rel):
    """A reverse-it root at base/rel holding the long-arm capture."""
    p = os.path.join(base, *rel.split("/"), *CAPTURE_REL.split("/"))
    os.makedirs(os.path.dirname(p))
    with open(p, "wb") as fh:
        fh.write(CAPTURE_BODY)


def diag_checks(tmp, s4, names):
    """shared/diag (stage (b) batch 2, 2026-11-23; found on batch 2's emulated run, where H's
    make stopped at diag_host.py): a commit with test/diag_host/diag_host.py (DECODE_COMMIT)
    ships shared/diag at the tag its idf_component.yml pins vtrux/diag at, every file byte for
    byte, at shared/diag/; the copy's own diag_host.py then finds it there; the log names the
    tag and diag_pack.c's hash."""
    if git_show("%s:gen-inhibit/test/diag_host/diag_host.py" % DECODE_COMMIT) is None:
        check("a batch 2 commit: %s has test/diag_host/diag_host.py (set GI_TEST_DECODE_COMMIT)" % DECODE_COMMIT,
              False, DECODE_COMMIT)
        return
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "gi_board_ref_t", os.path.join(FW, "test", "build_checks", "board_ref.py"))
    board_ref = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(board_ref)
    man = git_show("%s:gen-inhibit/firmware/main/idf_component.yml" % DECODE_COMMIT)
    dtag = board_ref.parse_pin(man.decode(), "vtrux/diag") if man else None
    # --full-tree: from FW, a subfolder, ls-tree would list only paths under it (none)
    r = subprocess.run(["git", "-C", FW, "ls-tree", "-r", "--full-tree", "--name-only", "%s:shared/diag" % dtag],
                       capture_output=True, text=True) if dtag else None
    files = r.stdout.split() if r is not None and r.returncode == 0 else []
    check("a batch 2 commit (%s): it pins vtrux/diag (%s), whose shared/diag has diag_pack.c" % (DECODE_COMMIT, dtag),
          "diag_pack.c" in files and "include/diag_pack.h" in files, files[:6])
    bad = [f for f in files if tar_member(tmp, "decode", "shared/diag/" + f) != git_show("%s:shared/diag/%s" % (dtag, f))]
    check("a batch 2 commit: the copy holds every file of shared/diag at %s, byte for byte, at shared/diag/" % dtag,
          bool(files) and not bad, bad[:5])
    dirs = {"/".join(f.split("/")[:i]) for f in files for i in range(1, f.count("/") + 1)}
    extra = [n for n in names if n.startswith("shared/diag/") and n.rstrip("/")[len("shared/diag/"):] not in set(files) | dirs]
    check("... and nothing else under shared/diag/", not extra, extra[:5])
    import tarfile
    copy = os.path.join(tmp, "copy_decode")
    os.makedirs(copy, exist_ok=True)
    arc = os.path.join(tmp, "archive_decode.tar")
    if os.path.exists(arc) and os.path.getsize(arc):     # a refused run sent none: the checks fail, not crash
        with tarfile.open(arc) as t:
            t.extractall(copy, filter="data")
    dh = os.path.join(copy, "test", "diag_host")
    rd = subprocess.run([sys.executable, "-B", "diag_host.py", "dir"], cwd=dh, capture_output=True, text=True,
                        env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"), timeout=60) if os.path.isdir(dh) else None
    want = os.path.realpath(os.path.join(copy, "shared", "diag"))
    check("a batch 2 commit: the copy's own diag_host.py finds shared/diag in the copy",
          rd is not None and rd.returncode == 0 and os.path.realpath(rd.stdout.strip() or "/nonexistent") == want,
          rd and (rd.returncode, rd.stdout.strip()[-120:], rd.stderr.strip()[-200:]))
    out_d, nd = guarded(s4, "# shared/diag: ", copy)     # $DIAG and $DTAG are expanded in the remote script
    want_h = hashlib.sha256(git_show("%s:shared/diag/diag_pack.c" % dtag) or b"").hexdigest()[:16]
    check("a batch 2 commit: the log names shared/diag's tag and diag_pack.c's hash, once",
          nd == 1 and out_d.strip() == "# shared/diag: %s, diag_pack.c sha256 %s" % (dtag, want_h), (nd, out_d))
    check("... before the first step", 0 <= s4.find("# shared/diag: ") < s4.find("\nstep make "),
          (s4.find("# shared/diag: "), s4.find("\nstep make ")))


STAGED = ("tools/bench/gi_scratch_core.py", "tools/bench/gi_scratch_core.json")
OLD_GP_COMMIT = os.environ.get("GI_TEST_OLD_GP_COMMIT", "4c3afb4d")   # gi_paths with its own removal


def scratch_core_checks(tmp, names, bench):
    """The shared scratch helper staged beside gi_paths (port step 4 item 3; the gen-inhibit
    reviewer's ruling, 2026-11-26): a commit whose gi_paths names gi_scratch_core.json
    (DECODE_COMMIT) ships gi_scratch_core.py, byte for byte shared/bench's
    vtrux_bench/scratch.py at the pin its own shared_pins.json gives, and a record whose
    sha256 is that file's; the copy's gi_paths then removes through it, with no git (a
    stand-in: IN_WORKTREE=False, as the copy is under this worktree's scratch/)."""
    gp_src = git_show("%s:gen-inhibit/tools/bench/gi_paths.py" % DECODE_COMMIT) or b""
    if b"gi_scratch_core.json" not in gp_src:
        check("a commit whose gi_paths takes the shared scratch helper: %s's does (set GI_TEST_DECODE_COMMIT)"
              % DECODE_COMMIT, False, DECODE_COMMIT)
        return
    try:
        pin = json.loads(git_show("%s:gen-inhibit/firmware/shared_pins.json" % DECODE_COMMIT))["shared/bench"]
    except (TypeError, ValueError, KeyError) as e:
        pin = {"tag": None, "commit": None}
        check("%s pins shared/bench" % DECODE_COMMIT, False, e)
    want = git_show("%s:shared/bench/vtrux_bench/scratch.py" % pin["commit"]) if pin["commit"] else None
    got = tar_member(tmp, "decode", STAGED[0])
    check("a commit whose gi_paths takes the shared scratch helper (%s): the copy holds %s, byte for byte "
          "shared/bench's vtrux_bench/scratch.py at its pin (%s)" % (DECODE_COMMIT, STAGED[0], pin["tag"]),
          want is not None and got == want, (pin, got is None))
    try:
        rec = json.loads(tar_member(tmp, "decode", STAGED[1]) or b"null")
    except ValueError as e:
        rec = repr(e)
    check("... and its record names the pin and the file's sha256",
          isinstance(rec, dict) and rec.get("tag") == pin["tag"] and rec.get("commit") == pin["commit"]
          and rec.get("sha256") == hashlib.sha256(want or b"").hexdigest() and rec.get("file") == "vtrux_bench/scratch.py",
          rec)
    for f in STAGED:
        b = tar_member(tmp, "decode", f)
        if b is not None:
            with open(os.path.join(bench, os.path.basename(f)), "wb") as fh:
                fh.write(b)
    gone = os.path.join(tmp, "rm-through-staged")
    os.makedirs(os.path.join(gone, "sub"))
    e_imp = {k: v for k, v in os.environ.items() if k not in ("GI_FW_TOOLS", "GEN_INHIBIT_REPO", "VTRUX_DATA",
                                                             "REVERSE_IT_ROOT", "PYTHONPATH")}
    code = ("import os, sys, gi_paths; gi_paths.IN_WORKTREE = False; S = gi_paths.scratch_core(); "
            "print(os.path.basename(S.__file__)); print(gi_paths.remove_tree(sys.argv[1]))")
    r = subprocess.run([sys.executable, "-B", "-c", code, gone], cwd=bench, capture_output=True, text=True,
                       env=dict(e_imp, PYTHONDONTWRITEBYTECODE="1"), timeout=60)
    check("... and the copy's gi_paths, with no git, removes a folder through the staged file",
          r.returncode == 0 and r.stdout.split() == ["gi_scratch_core.py", "True"] and not os.path.lexists(gone),
          (r.returncode, r.stdout[-200:], r.stderr[-300:]))


# A git first on PATH whose "git show <C>:.../gi_paths.py" writes the blob in two parts, with a
# pause after the first line that names gi_scratch_core.json. Every other call is the real
# git's. A reader that stops at the first match (grep -q) has gone when the second part is
# written, so this git dies of SIGPIPE (exit 141) every time, as the real one did about 1 time
# in 4 on 2026-11-27.
SPLIT_GIT = r'''#!/bin/bash
REAL="__REAL__"
case "$*" in
  *" show "*gi_paths.py*) ;;
  *) exec "$REAL" "$@" ;;
esac
f="$(mktemp)" || exit 2
trap 'rm -f "$f"' EXIT
"$REAL" "$@" > "$f" || exit $?
k="$(grep -n -m1 gi_scratch_core.json "$f" | cut -d: -f1)"
if [ -z "$k" ]; then cat "$f"; exit $?; fi
head -n "$k" "$f"
sleep 1
tail -n "+$((k + 1))" "$f"
'''


@contextlib.contextmanager
def planted_pycache(tmp):
    """A bytecode file in this worktree's install of DECODE_COMMIT's canre, while the script
    runs; True when it is there. Without one the script has nothing to leave out: in a
    worktree where Python always ran with -B, the mutant that ships __pycache__ survived
    (2026-12-29). canre_pin sets __pycache__ aside, so the install still checks."""
    pins = os.path.join(tmp, "decode_pins.json")
    with open(pins, "wb") as fh:
        fh.write(git_show("%s:gen-inhibit/tools/bench/pins.json" % DECODE_COMMIT) or b"{}")
    e = {k: v for k, v in os.environ.items() if k != "CANRE_DIR"}
    at = [subprocess.run([sys.executable, "-B", os.path.join(HERE, "canre_pin.py"), cmd, "--pins", pins], env=e,
                         capture_output=True, text=True, timeout=300) for cmd in ("install", "where")][1]
    pkg = os.path.join(at.stdout.strip(), "canre")
    if at.returncode or not os.path.isdir(pkg):
        yield False
        return
    d = os.path.join(pkg, "__pycache__")
    f = os.path.join(d, "planted_%d.pyc" % os.getpid())
    os.makedirs(d, exist_ok=True)
    try:
        with open(f, "wb") as fh:
            fh.write(b"planted by test_baseline_host_run.py\n")
        yield True
    finally:
        os.remove(f)
        if not os.listdir(d):
            os.rmdir(d)


def canre_ship_checks(tmp, s4, names, empty, planted):
    """canre installed here and shipped (the gen-inhibit reviewer's batch of 2026-12-03, group
    (b) item 3, 2026-12-04): a commit whose canre_pin.py is the front end over vtrux_pins.canre
    (it names vtrux_pins.json; DECODE_COMMIT) gets canre/<its canre commit>/ in the copy, this
    worktree's install with no __pycache__, and tools/bench/vtrux_pins/ with its record
    vtrux_pins.json, every file byte for byte shared/tools' vtrux_pins at the pin its own
    shared_pins.json gives. The remote script runs canre_check, not canre_install, with
    CANRE_DIR at the shipped folder; and the copy's canre_pin, with no git (stood in for, as
    the copy is under this worktree's scratch/), checks canre there."""
    import tarfile
    src = git_show("%s:gen-inhibit/tools/bench/canre_pin.py" % DECODE_COMMIT) or b""
    if b"vtrux_pins.json" not in src:
        check("a commit whose canre_pin.py is the vtrux_pins front end: %s's is (set GI_TEST_DECODE_COMMIT)"
              % DECODE_COMMIT, False, DECODE_COMMIT)
        return
    canre_commit = json.loads(git_show("%s:gen-inhibit/tools/bench/pins.json" % DECODE_COMMIT))["canre"]["commit"]
    tools = json.loads(git_show("%s:gen-inhibit/firmware/shared_pins.json" % DECODE_COMMIT))["shared/tools"]
    shipped = [n for n in names if n.startswith("canre/")]
    check("a vtrux_pins-front-end commit (%s): the copy holds canre/%s/ (canre/__init__.py, a dist-info), "
          "and nothing else under canre/" % (DECODE_COMMIT, canre_commit[:12]),
          "canre/%s/canre/__init__.py" % canre_commit in names
          and any(n.startswith("canre/%s/canre-" % canre_commit) and n.endswith(".dist-info/RECORD") for n in names)
          and all(n == "canre" or n.startswith("canre/%s" % canre_commit) for n in shipped), shipped[:5])
    check("... with no __pycache__, though the install had one", planted and not any("__pycache__" in n for n in shipped),
          (planted, [n for n in shipped if "__pycache__" in n][:3]))
    listing = subprocess.run(["git", "-C", FW, "ls-tree", "-r", "--full-tree", "--name-only", tools["commit"],
                              "shared/tools/vtrux_pins/"], capture_output=True, text=True).stdout.split()
    want = {n.rsplit("/", 1)[1]: git_show("%s:%s" % (tools["commit"], n)) for n in listing}
    got = {n[len("tools/bench/vtrux_pins/"):]: tar_member(tmp, "decode", n) for n in names
           if n.startswith("tools/bench/vtrux_pins/") and not n.endswith("/")}
    check("... and tools/bench/vtrux_pins/, byte for byte shared/tools' vtrux_pins at its pin (%s)" % tools["tag"],
          want and got == want and "canre.py" in got, sorted(set(got) ^ set(want)))
    try:
        rec = json.loads(tar_member(tmp, "decode", "tools/bench/vtrux_pins.json") or b"null")
    except ValueError as e:
        rec = repr(e)
    check("... and its record names that pin and every file's sha256",
          isinstance(rec, dict) and rec.get("tag") == tools["tag"] and rec.get("commit") == tools["commit"]
          and rec.get("sha256") == {k: hashlib.sha256(v).hexdigest() for k, v in want.items()}, rec)
    home = os.path.join(tmp, "canre home")
    out_k, nk = guarded(s4, "canre_check", empty, home, ['echo "CANRE_DIR IS [${CANRE_DIR-}]"'])
    out_i, _ = guarded(s4, "canre_install", empty)
    check("... the canre_check step runs, from the copy's tools/bench/, with CANRE_DIR at "
          "<worktree>/scratch/gen-inhibit-host/baseline_<commit>_<pid>/canre/<commit>; canre_install does not",
          nk == 1 and out_k.splitlines()[:1] == ["STEP canre_check"]
          and re.search(r"CANRE_DIR IS \[%s/baseline_%s_\d+/canre/%s\]" % (re.escape(HOSTS), DECODE_COMMIT,
                                                                           canre_commit), out_k) is not None
          and out_i.strip() == "" and "$PY -B tools/bench/canre_pin.py check" in s4.replace("PYTHON", "$PY"),
          (nk, out_k, out_i))
    copy = os.path.join(tmp, "copy_decode")
    try:
        with tarfile.open(os.path.join(tmp, "archive_decode.tar")) as t:
            t.extractall(copy, filter="data")
    except (OSError, tarfile.TarError) as e:
        check("the decode archive unpacks", False, e)
        return
    code = ("import os, sys; sys.path.insert(0, os.getcwd()); import canre_pin; canre_pin.IN_WORKTREE = False\n"
            "cr = canre_pin.tools(); sys.modules['vtrux_pins.pinsfile'].worktree = lambda p, exists=None: None\n"
            "print(os.path.dirname(cr.__file__)); print(canre_pin.check())")
    bench = os.path.join(copy, "tools", "bench")
    if not os.path.isfile(os.path.join(bench, "canre_pin.py")):   # a FAIL, not a crash (mutant m20)
        check("... and the copy's canre_pin, with no git, checks the shipped canre: the copy has %s"
              % os.path.join("tools", "bench", "canre_pin.py"), False, sorted(os.listdir(copy)))
        return
    e = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "CANRE_DIR")}
    r = subprocess.run([sys.executable, "-B", "-c", code], cwd=bench, capture_output=True, text=True, timeout=60,
                       env=dict(e, CANRE_DIR=os.path.join(copy, "canre", canre_commit)))
    check("... and the copy's canre_pin, with no git, takes vtrux_pins from the staged copy and checks the "
          "shipped canre", r.returncode == 0 and r.stdout.split() == [
              os.path.join(bench, "vtrux_pins"), os.path.join(copy, "canre", canre_commit)],
          (r.returncode, r.stdout[-300:], r.stderr[-300:]))


def split_git_checks(script_dir, tmp):
    """The record test does not hang on how git writes (2026-11-27): under pipefail,
    "git show | grep -q" was false about 1 time in 4 on madhouse-debian, and the stage was
    skipped. With SPLIT_GIT first on PATH, the copy of DECODE_COMMIT still holds both staged
    files."""
    sub = os.path.join(tmp, "split_git")
    gbin = os.path.join(sub, "gitbin")
    os.makedirs(gbin)
    with open(os.path.join(gbin, "git"), "w", newline="\n") as fh:
        fh.write(SPLIT_GIT.replace("__REAL__", fw(shutil.which("git") or "git")))
    os.chmod(os.path.join(gbin, "git"), 0o755)
    old_path = os.environ.get("PATH", "")
    os.environ["PATH"] = fw(gbin) + os.pathsep + old_path
    try:
        rc, s, out = remote_script(script_dir, sub, tag="splitgit", commit=DECODE_COMMIT)
    finally:
        os.environ["PATH"] = old_path
    check("a git that writes gi_paths.py in two parts, with a pause (the SIGPIPE race, 2026-11-27): "
          "the script runs to the end", rc == 0 and s, (rc, out[-300:]))
    got = [tar_member(sub, "splitgit", f) is not None for f in STAGED]
    check("... and the copy still holds %s and %s" % STAGED, got == [True, True], (got, out[-300:]))


def checks(script_dir):
    want_sha = hashlib.sha256(CAPTURE_BODY).hexdigest()
    with tempfile.TemporaryDirectory(prefix="gi-host-run-", dir=gi_paths.scratch("tmp", run=False)) as tmp:
        rc, s, out = remote_script(script_dir, tmp)
        check("the script runs to the end with the fake host shell", rc == 0 and s, (rc, out[-300:]))
        stage = os.path.join(os.path.dirname(os.path.abspath(FW)), "scratch", "baseline-host-stage")
        check("... and its stage in scratch/ is gone after it (2026-11-12)", stages(COMMIT) == [], stages(COMMIT))
        check("... and so is its copy in scratch/gen-inhibit-host/, and HOME is still empty (2026-12-17)",
              copies(COMMIT) == [] and os.listdir(HOMES["plain"]) == [], (copies(COMMIT), os.listdir(HOMES["plain"])))
        check("... the host script starts in that copy, <worktree>/scratch/gen-inhibit-host/baseline_<commit>_<pid>",
              re.match(r"cd %s/baseline_%s_\d+\n" % (re.escape(HOSTS), COMMIT), s) is not None, s[:120])
        b15_real(script_dir, tmp)
        b15_files(script_dir, tmp)
        b15_no_out(script_dir, tmp)
        names = archive_names(tmp, "plain")
        check("an old commit (%s): the copy holds main/ and test/, and no tools/ or diag_schemas/" % COMMIT,
              any(n.startswith("main/") for n in names) and any(n.startswith("test/") for n in names)
              and not any(n.startswith(("tools/", "diag_schemas")) for n in names), sorted(set(n.split("/")[0] for n in names)))
        # stdin held open (2026-11-20, the gen-inhibit reviewer's answer to b2386988): the script
        # reads its caller's stdin nowhere, so it ends; can-fail, the fake as it was, which read
        # stdin to its end on the last call, hangs there
        with tempfile.TemporaryDirectory(prefix="held-", dir=tmp) as t2:
            rc_h, out_h = held_open(script_dir, t2, FAKE_SSH, 120)
        check("stdin held open: the script runs to the end (it reads its caller's stdin nowhere)", rc_h == 0,
              (rc_h, out_h[-300:]))
        with tempfile.TemporaryDirectory(prefix="held-old-", dir=tmp) as t3:
            rc_o, out_o = held_open(script_dir, t3, FAKE_SSH_READS_ALL, 15)
        clear_dead()    # the killed run's EXIT trap never ran, so its stage and copy stayed
        check("stdin held open, can-fail: the fake before 2026-11-20 (its last branch read stdin to the end) "
              "hangs to the timeout", rc_o is None, (rc_o, out_o[-200:]))
        rc5, s5, out5 = remote_script(script_dir, tmp, tag="rootdecode", commit=ROOT_COMMIT)
        names = archive_names(tmp, "rootdecode")
        check("a root-layout commit with gi_diag.py (%s): the script runs to the end" % ROOT_COMMIT,
              rc5 == 0 and s5, (rc5, out5[-300:]))
        check("a root-layout commit with gi_diag.py: the copy holds gi_diag.py and pins.json in tools/gen_inhibit/bench/",
              "tools/gen_inhibit/bench/gi_diag.py" in names and "tools/gen_inhibit/bench/pins.json" in names,
              [n for n in names if n.startswith("tools/")])
        check("a root-layout commit with gi_diag.py: the diag_schemas export at the copy's root, main/ and test/ too",
              "diag_schemas/manifest.json" in names and any(n.startswith("main/") for n in names)
              and any(n.startswith("test/") for n in names) and not any(n.startswith("firmware/") for n in names),
              sorted(set(n.split("/")[0] for n in names)))
        with planted_pycache(tmp) as planted:
            rc4, s4, out4 = remote_script(script_dir, tmp, tag="decode", commit=DECODE_COMMIT)
        names = archive_names(tmp, "decode")
        check("a project-layout commit (%s): the script runs to the end" % DECODE_COMMIT, rc4 == 0 and s4, (rc4, out4[-300:]))
        check("a project-layout commit: the copy holds gi_diag.py and pins.json in tools/bench/",
              "tools/bench/gi_diag.py" in names and "tools/bench/pins.json" in names,
              [n for n in names if n.startswith("tools/")])
        check("a project-layout commit: the copy holds the diag_schemas export at its root",
              "diag_schemas/manifest.json" in names, [n for n in names if n.startswith("diag")])
        check("a project-layout commit: the copy holds firmware/main/ and test/, and no main/ at its root",
              "firmware/main/gen_inhibit_core.c" in names and "test/gen_inhibit_host/Makefile" in names
              and "test/gen_inhibit_shim/Makefile" in names and not any(n.startswith("main/") for n in names),
              sorted(set("/".join(n.split("/")[:2]) for n in names)))
        # canre at the pinned commit, and vtrux/wican's headers (2026-10-29)
        check("a project-layout commit: the copy holds tools/bench/canre_pin.py",
              "tools/bench/canre_pin.py" in names, [n for n in names if n.startswith("tools/")])
        # gi_paths beside canre_pin (2026-10-31): canre_pin imports it from 488ef9f on
        want_gp = git_show("%s:gen-inhibit/tools/bench/gi_paths.py" % DECODE_COMMIT)
        check("a commit with canre_pin.py and gi_paths.py (%s): the copy holds tools/bench/gi_paths.py, byte for byte"
              % DECODE_COMMIT, want_gp is not None and tar_member(tmp, "decode", "tools/bench/gi_paths.py") == want_gp,
              [n for n in names if n.startswith("tools/")])
        bench = os.path.join(tmp, "copy_bench")
        os.makedirs(bench)
        for n in ("canre_pin.py", "gi_paths.py", "pins.json"):
            b = tar_member(tmp, "decode", "tools/bench/" + n)
            if b is not None:
                with open(os.path.join(bench, n), "wb") as fh:
                    fh.write(b)
        e_imp = {k: v for k, v in os.environ.items()
                 if k not in ("GI_FW_TOOLS", "GEN_INHIBIT_REPO", "VTRUX_DATA", "REVERSE_IT_ROOT", "PYTHONPATH")}
        r_imp = subprocess.run([sys.executable, "-B", "-c", "import canre_pin; print('imported')"], cwd=bench,
                               capture_output=True, text=True, env=e_imp, timeout=60)
        check("... and canre_pin imports from the copy's tools/bench/ alone",
              r_imp.returncode == 0 and r_imp.stdout.strip() == "imported", (r_imp.returncode, r_imp.stderr[-300:]))
        scratch_core_checks(tmp, names, bench)
        split_git_checks(script_dir, tmp)
        check("the canre steps come before replays_regen and the long-arm fixture",
              0 <= s4.find("step canre_install") < s4.find("step canre_check") < s4.find("step replays_regen")
              < s4.find("step longarm_fixture"), (s4.find("step canre_check"), s4.find("step replays_regen")))
        empty = os.path.join(tmp, "guard_tree")
        os.makedirs(os.path.join(empty, "shared", "wican"))
        open(os.path.join(empty, "shared", "wican", "comm_server.h"), "w").close()
        canre_ship_checks(tmp, s4, names, empty, planted)
        sys.path.insert(0, os.path.join(FW, "test", "gen_inhibit_shim"))
        import wican_ref
        man = git_show("%s:gen-inhibit/firmware/main/idf_component.yml" % DECODE_COMMIT)
        wtag = wican_ref.pinned_tag(man.decode()) if man else None
        check("a 1b commit (%s): no firmware/main/can.c in it or in the copy" % DECODE_COMMIT,
              git_show("%s:gen-inhibit/firmware/main/can.c" % DECODE_COMMIT) is None
              and "firmware/main/can.c" not in names, "")
        for f in SHARED_1B + SHARED_PRO + ["shared/state_copy/include/state_copy.h"]:
            want_f = git_show("%s:%s" % (wtag, f)) if wtag else None
            got_f = tar_member(tmp, "decode", f)
            check("a 1b commit: the copy holds %s at the pinned tag (%s), byte for byte" % (f, wtag),
                  want_f is not None and got_f == want_f, (wtag, got_f is None))
        home = os.path.join(tmp, "wican home")
        out_w, nw = guarded(s4, "WICANDIR", empty, home, ['echo "WICANDIR IS $WICANDIR"'])
        seen_w = [ln[len("WICANDIR IS "):] for ln in out_w.splitlines() if ln.startswith("WICANDIR IS ")]
        check("a commit from 1a on: WICANDIR is exported as <copy>/shared/wican (can_port beside it), the copy "
              "<worktree>/scratch/gen-inhibit-host/baseline_<commit>_<pid>",
              nw == 1 and seen_w and re.fullmatch(r"%s/baseline_%s_\d+/shared/wican" % (re.escape(HOSTS), DECODE_COMMIT),
                                                  seen_w[0]) is not None, (nw, out_w))
        check("... before the first step", 0 <= s4.find("export WICANDIR") < s4.find("\nstep make "),
              (s4.find("export WICANDIR"), s4.find("\nstep make ")))
        check("a 1b commit: the source hashes name the shared CAN port and the fake, not $M/can.c",
              HASH_1B in s4 and "$M/can.c" not in s4, [ln for ln in s4.splitlines() if ln.startswith("sha256sum")])
        check("a commit with page_copy.c: the source hashes name state_copy.c and the S3 register file too",
              HASH_PRO in s4, [ln for ln in s4.splitlines() if ln.startswith("sha256sum")])
        pro_checks(script_dir, tmp, s4)
        diag_checks(tmp, s4, names)
        rc8, s8, out8 = remote_script(script_dir, tmp, tag="onea", commit=ONEA_COMMIT)
        names8 = archive_names(tmp, "onea")
        man8 = git_show("%s:gen-inhibit/firmware/main/idf_component.yml" % ONEA_COMMIT)
        wtag8 = wican_ref.pinned_tag(man8.decode()) if man8 else None
        check("a 1a commit (%s): runs to the end, ships shared/wican and not can_port or twai_port" % ONEA_COMMIT,
              rc8 == 0 and s8 and any(n.startswith("shared/wican/") for n in names8)
              and not any(n.startswith(("shared/can_port", "shared/twai_port")) for n in names8), (rc8, out8[-300:]))
        for h in ("can.h", "comm_server.h"):
            want_h = git_show("%s:shared/wican/%s" % (wtag8, h)) if wtag8 else None
            check("a 1a commit: the copy holds shared/wican's %s at its tag (%s), byte for byte" % (h, wtag8),
                  want_h is not None and tar_member(tmp, "onea", "shared/wican/" + h) == want_h, wtag8)
        check("a 1a commit: the source hashes name $M/can.c", HASH_OLD in s8,
              [ln for ln in s8.splitlines() if ln.startswith("sha256sum")])
        check("a commit before batch 2 (%s, no test/diag_host/): no shared/diag shipped" % ONEA_COMMIT,
              not any(n.startswith("shared/diag") for n in names8), [n for n in names8 if n.startswith("shared/diag")][:3])
        rcg, sg, outg = remote_script(script_dir, tmp, tag="oldgp", commit=OLD_GP_COMMIT)
        namesg = archive_names(tmp, "oldgp")
        check("a commit whose gi_paths has its own removal (%s): runs to the end, ships gi_paths.py and no staged "
              "scratch helper" % OLD_GP_COMMIT, rcg == 0 and sg and "tools/bench/gi_paths.py" in namesg
              and not any(n in STAGED for n in namesg), (rcg, outg[-300:], [n for n in namesg if n.startswith("tools/")]))
        rc7, s7, out7 = remote_script(script_dir, tmp, tag="pre1a", commit=PRE1A_COMMIT)
        names7 = archive_names(tmp, "pre1a")
        out7w, _ = guarded(s7, "WICANDIR", empty, home, ['echo "WICANDIR IS [$WICANDIR]"'])
        out7c, _ = guarded(s7, "canre_install", empty)
        check("a project-layout commit before 1a (%s): runs to the end, ships canre_pin.py and no headers" % PRE1A_COMMIT,
              rc7 == 0 and s7 and "tools/bench/canre_pin.py" in names7
              and not any(n.startswith("shared") for n in names7), (rc7, out7[-300:]))
        check("... the canre_install step runs, and WICANDIR is not set",
              out7c.strip() == "STEP canre_install" and "WICANDIR IS []" in out7w, (out7c, out7w))
        out7k, _ = guarded(s7, "canre_check", empty)
        check("... and, its canre_pin.py being self-contained, no canre/ or vtrux_pins shipped, no canre_check step",
              out7k.strip() == "" and not any(n.startswith("canre/") or "vtrux_pins" in n for n in names7),
              (out7k, [n for n in names7 if "canre" in n]))
        check("... and the source hashes name $M/can.c", HASH_OLD in s7, "")
        names5 = archive_names(tmp, "rootdecode")
        out5w, _ = guarded(s5, "WICANDIR", empty, home, ['echo "WICANDIR IS [$WICANDIR]"'])
        out5c, _ = guarded(s5, "canre_install", empty)
        check("a root-layout commit: no canre_pin.py and no headers shipped, no canre_install step, no WICANDIR",
              not any(n.endswith("canre_pin.py") or n.startswith("shared") for n in names5)
              and out5c.strip() == "" and "WICANDIR IS []" in out5w, (out5c, out5w))
        rc6, s6, out6 = remote_script(script_dir, tmp, tag="part", commit=PART_COMMIT)
        check("a commit with only part of the move (%s) is refused, before anything is sent" % PART_COMMIT,
              rc6 == 2 and not s6 and not archive_names(tmp, "part") and "neither layout" in out6, (rc6, out6[-300:]))
        check("... and its stage is gone after the refusal too", stages(PART_COMMIT) == [], stages(PART_COMMIT))
        # the remote script takes the WiCAN sources from the copy's own layout
        for label, sub, want in (("a project-layout copy", "firmware/main", "firmware/main"), ("a root-layout copy", "main", "main")):
            tree = os.path.join(tmp, "M_" + sub.replace("/", "_"))
            os.makedirs(os.path.join(tree, *sub.split("/")))
            keep = [ln for ln in s4.splitlines() if ln.startswith("M=")]
            r = subprocess.run([BASH, "-c", "\n".join(keep + ['echo "M IS $M"'])], cwd=tree, capture_output=True,
                               text=True, timeout=60)
            check("%s: the WiCAN sources are read from %s/" % (label, want),
                  len(keep) == 1 and r.stdout.strip() == "M IS %s" % want, (keep, r.stdout, r.stderr[-200:]))
        check("the source hashes read the WiCAN sources through $M",
              "sha256sum $M/gen_inhibit_core.c $LAYERS $M/gen_inhibit.c $M/gi_sched.c " in s4, "")
        # the core's other sources (2026-12-28): test/diag_host/diag_host.py's CORE_C, where the copy has them
        sys.path.insert(0, os.path.join(gi_paths.project_root(), "test", "diag_host"))
        import diag_host
        # and from spec 3.4's step 3 (6026b6a6) the worker's other files
        layers = list(diag_host.CORE_C[1:])
        for label, have in (("one file per layer", layers), ("the core in one file", []),
                            ("the worker in three files", layers + ["gi_page.c", "gi_inhibit_dev.c"])):
            tree = os.path.join(tmp, "L_%d" % len(have))
            os.makedirs(os.path.join(tree, "firmware", "main"))
            for f in have + ["gen_inhibit_core.c", "gi_wican.c"]:
                open(os.path.join(tree, "firmware", "main", f), "w").close()
            keep = [ln for ln in s4.splitlines() if ln.startswith(("M=", "LAYERS="))]
            r = subprocess.run([BASH, "-c", "\n".join(keep + ['echo "LAYERS ARE" $LAYERS'])], cwd=tree,
                               capture_output=True, text=True, timeout=60)
            check("a copy with %s: the source hashes take %d more file(s)" % (label, len(have)),
                  len(keep) == 2 and r.stdout.split()[2:] == ["firmware/main/" + f for f in have],
                  (keep, r.stdout, r.stderr[-200:]))
        has = os.path.join(tmp, "cfg_has")
        hasnt = os.path.join(tmp, "cfg_hasnt")
        os.makedirs(has)
        os.makedirs(hasnt)
        open(os.path.join(has, "test_cfg_build_id.py"), "w").close()
        out_has, nk = cfg_step(s4, has)
        out_hasnt, _ = cfg_step(s4, hasnt)
        check("test_cfg_build_id: one line in the remote script", nk == 1, nk)
        check("test_cfg_build_id: a step where the archive has the test", out_has.strip() == "STEP test_cfg_build_id",
              out_has)
        check("test_cfg_build_id: no step where it does not", out_hasnt.strip() == "", out_hasnt)
        new = os.path.join(tmp, "new", "test", "gen_inhibit_host")
        old = os.path.join(tmp, "old", "test", "gen_inhibit_host")
        os.makedirs(new)
        os.makedirs(old)
        open(os.path.join(new, "project_dir.py"), "w").close()
        out_new, n = run_lines(s, os.path.join(tmp, "new"))
        out_old, _ = run_lines(s, os.path.join(tmp, "old"))
        la_new = [ln for ln in out_new.splitlines() if ln.startswith("STEP longarm_fixture")]
        la_old = [ln for ln in out_old.splitlines() if ln.startswith("STEP longarm_fixture")]
        check("the long-arm step is in the remote script once", len(la_new) == 1 and len(la_old) == 1, (out_new, out_old))
        check("a commit with project_dir.py: from_capture gets --project-dir <RROOT>, not --repo",
              la_new and (" [--project-dir] [%s] " % RROOT) in la_new[0] and "--repo" not in la_new[0], la_new)
        check("a commit without it: from_capture gets --repo <RROOT>",
              la_old and (" [--repo] [%s] " % RROOT) in la_old[0] and "--project-dir" not in la_old[0], la_old)
        check("a commit with project_dir.py: REVERSE_IT_DIR is RROOT and GEN_INHIBIT_REPO unset (gi_paths refuses it)",
              ("ENV REVERSE_IT_DIR=%s GEN_INHIBIT_REPO=\n" % RROOT) in out_new, out_new[-200:])
        check("a commit without it: both variables are RROOT",
              ("ENV REVERSE_IT_DIR=%s GEN_INHIBIT_REPO=%s\n" % (RROOT, RROOT)) in out_old, out_old[-200:])
        check("the log records the folder and the flag",
              ("# project folder: %s (from_capture --project-dir)" % RROOT) in out_new and
              ("# project folder: %s (from_capture --repo)" % RROOT) in out_old, (out_new[-300:], out_old[-300:]))
        check("the exports come before the first step", 0 <= s.find("export REVERSE_IT_DIR") < s.find("\nstep make "),
              (s.find("export REVERSE_IT_DIR"), s.find("\nstep make ")))

        # a root with spaces: one path everywhere it is used
        rc, s2, out = remote_script(script_dir, tmp, SPACED, "spaced")
        check("a root with spaces: the script runs to the end", rc == 0 and s2, (rc, out[-300:]))
        sp = os.path.join(tmp, "spaced")
        os.makedirs(os.path.join(sp, "test", "gen_inhibit_host"))
        open(os.path.join(sp, "test", "gen_inhibit_host", "project_dir.py"), "w").close()
        fake_root(sp, SPACED)
        out_sp, _ = run_lines(s2, sp)
        la = [ln for ln in out_sp.splitlines() if ln.startswith("STEP longarm_fixture")]
        check("a root with spaces: from_capture gets the capture as one argument",
              la and (" [%s/%s] " % (SPACED, CAPTURE_REL)) in la[0], la or out_sp[-300:])
        check("a root with spaces: from_capture gets the folder as one argument after the flag",
              la and (" [--project-dir] [%s] [--channel] " % SPACED) in la[0], la or out_sp[-300:])
        check("a root with spaces: REVERSE_IT_DIR is exported whole",
              ("ENV REVERSE_IT_DIR=%s GEN_INHIBIT_REPO=\n" % SPACED) in out_sp, out_sp[-300:])
        check("a root with spaces: the fixture-source hash reads the capture",
              ("fixture source sha256: %s" % want_sha) in out_sp, out_sp[-300:])

        # a root under ~/: the remote's $HOME, not a literal ~
        rc, s3, out = remote_script(script_dir, tmp, TILDE, "tilde")
        check("a root under ~/: the script runs to the end", rc == 0 and s3, (rc, out[-300:]))
        tl = os.path.join(tmp, "tilde")
        home = os.path.join(tmp, "home dir")
        os.makedirs(os.path.join(tl, "test", "gen_inhibit_host"))
        open(os.path.join(tl, "test", "gen_inhibit_host", "project_dir.py"), "w").close()
        fake_root(home, TILDE[2:])
        out_tl, _ = run_lines(s3, tl, home)
        # bash's own spelling of HOME (Git Bash shows a temp folder as /tmp/...)
        seen = [ln[len("HOME IS "):] for ln in out_tl.splitlines() if ln.startswith("HOME IS ")]
        check("a root under ~/: the shell's HOME is the fake home",
              seen and seen[0].endswith("/" + os.path.basename(home)), seen)
        full = "%s/%s" % (seen[0] if seen else fw(home), TILDE[2:])
        la = [ln for ln in out_tl.splitlines() if ln.startswith("STEP longarm_fixture")]
        check("a root under ~/: REVERSE_IT_DIR is $HOME/<rest>",
              ("ENV REVERSE_IT_DIR=%s GEN_INHIBIT_REPO=\n" % full) in out_tl, out_tl[-300:])
        check("a root under ~/: from_capture gets $HOME/<rest> for the capture and the folder",
              la and (" [%s/%s] " % (full, CAPTURE_REL)) in la[0] and (" [--project-dir] [%s] " % full) in la[0],
              la or out_tl[-300:])
        check("a root under ~/: the fixture-source hash reads the capture",
              ("fixture source sha256: %s" % want_sha) in out_tl, out_tl[-300:])


EXPORT = 'export REVERSE_IT_DIR="\\$RR"'
LONGARM_CAP = '"\\$RR/projects/vtrux/notes/artifacts/gen-inhibit/runs/scottsvalley_armable_300s.log" \\$PDFLAG'
MUTANTS = [
    ("REVERSE_IT_DIR is not exported", EXPORT, 'true'),
    ("GEN_INHIBIT_REPO is not exported (older commits)", '; export GEN_INHIBIT_REPO="\\$RR"; fi', "; fi"),
    ("GEN_INHIBIT_REPO exported for every commit (2026-10-31)", "unset GEN_INHIBIT_REPO;",
     'export GEN_INHIBIT_REPO="\\$RR";'),
    ("GEN_INHIBIT_REPO left as the remote has it (2026-10-31)", "unset GEN_INHIBIT_REPO; ", ""),
    ("the flag is always --repo", "then PDFLAG=--project-dir;", "then PDFLAG=--repo;"),
    ("the flag is always --project-dir", "else PDFLAG=--repo;", "else PDFLAG=--project-dir;"),
    ("the flag is tested on the wrong file", "[ -e test/gen_inhibit_host/project_dir.py ]",
     "[ -e test/gen_inhibit_host/from_capture.py ]"),
    ("the long-arm step keeps --repo", '\\$PDFLAG "\\$RR" --channel 0', '--repo "\\$RR" --channel 0'),
    ("the exports come after the steps", EXPORT + "\n", "\n"),
    # the quoting (host-run commit, 2026-10-22). No mutant unquotes the exports: bash does
    # not split an assignment's value, export's included, so that mutant is equivalent.
    ("from_capture's capture path is unquoted", LONGARM_CAP,
     '\\$RR/projects/vtrux/notes/artifacts/gen-inhibit/runs/scottsvalley_armable_300s.log \\$PDFLAG'),
    ("from_capture's folder is unquoted", '\\$PDFLAG "\\$RR" --channel 0', "\\$PDFLAG \\$RR --channel 0"),
    ("the fixture-source hash's path is unquoted",
     '< "\\$RR/projects/vtrux/notes/artifacts/gen-inhibit/runs/scottsvalley_armable_300s.log" | cut',
     "< \\$RR/projects/vtrux/notes/artifacts/gen-inhibit/runs/scottsvalley_armable_300s.log | cut"),
    ("RROOT is pasted in without printf %q", '*)     RQ=$(printf %q "$RROOT") ;;', '*)     RQ=$RROOT ;;'),
    # the archive and the build-id step (2026-10-25)
    ("gi_diag.py and pins.json not shipped",
     '  for f in gi_diag.py pins.json; do git -C "$TOP" show "$C:$BENCH/$f" > "$STAGE/$BENCH_AT/$f" || exit 2; done\n', ""),
    ("the stage left in scratch/ (2026-11-12)", "trap 'rc=$?; rm -rf \"$STAGE\"; rmdir", "trap 'rc=$?; rmdir"),
    # the run's own copy (2026-12-17)
    ("the copy left in scratch/ (2026-12-17)", " 2>/dev/null; host_copy_end; exit $rc' EXIT", " 2>/dev/null; exit $rc' EXIT"),
    ("the copy shared by every run of a commit", 'host_copy "$TOP" "${CNAME}_${C}_$$"', 'host_copy "$TOP" "${CNAME}_${C}"'),
    ("--b15host's file written without its build failing", '  printf \'%s\\n\' "\\$b"; echo "B15host: the copy\'s host_runner or scenarios were not built"; echo "exit 2"; exit 0\n',
     '  printf \'%s\\n\' "\\$b"\n'),
    ("--b15host's check from the commit's tree, not this harness", 'cp "$BH/$f" "$STAGE/b15host/"',
     'git -C "$TOP" show "$C:$BENCH/$f" > "$STAGE/b15host/$f"'),
    ("the export not made", '  $LOCAL_PY -B "$TOP/gen-inhibit/tools/bench/gi_diag.py" export "$STAGE/diag_schemas" >/dev/null || exit 2\n', ""),
    ("the decode files shipped for every commit", 'if tree "$BENCH/gi_diag.py"; then', 'if true; then'),
    # each commit at its own layout (port step 0d, 2026-10-26)
    ("the project layout never chosen", "if tree gen-inhibit/firmware/main && tree gen-inhibit/test; then", "if false; then"),
    ("a project commit's main/ at the copy's root", "put gen-inhibit/firmware/main firmware/main", "put gen-inhibit/firmware/main main"),
    ("a project commit's bench in the old place", "BENCH_AT=tools/bench\n", "BENCH_AT=tools/gen_inhibit/bench\n"),
    ("a part-moved commit taken as the root layout", "elif tree main && tree test && ! tree gen-inhibit/test; then",
     "elif tree main && tree test; then"),
    ("the remote script always reads main/", "M=main; [ -d firmware/main ] && M=firmware/main", "M=main"),
    ("the source hashes read main/ whatever the layout", "sha256sum \\$M/gen_inhibit_core.c", "sha256sum main/gen_inhibit_core.c"),
    ("a layer of the core not hashed", "in gi_signals.c gi_intercept.c gi_inhibit.c gi_inhibit_module.c", "in gi_signals.c gi_inhibit.c gi_inhibit_module.c"),
    ("the worker's other files not hashed", "gi_inhibit_module.c gi_page.c gi_inhibit_dev.c; do", "gi_inhibit_module.c; do"),
    ("the core's layers not hashed", "gen_inhibit_core.c \\$LAYERS \\$M", "gen_inhibit_core.c \\$M"),
    ("the build-id step not guarded", "if [ -e test_cfg_build_id.py ]; then step test_cfg_build_id $PY test_cfg_build_id.py; fi",
     "step test_cfg_build_id $PY test_cfg_build_id.py"),
    ("the build-id step dropped", "if [ -e test_cfg_build_id.py ]; then step test_cfg_build_id $PY test_cfg_build_id.py; fi\n", ""),
    # canre and the stock headers (2026-10-29)
    ("canre_pin.py not shipped",
     '  git -C "$TOP" show "$C:$BENCH/canre_pin.py" > "$STAGE/$BENCH_AT/canre_pin.py" || exit 2\n', ""),
    ("gi_paths.py not shipped beside canre_pin.py (2026-10-31)",
     '    git -C "$TOP" show "$C:$BENCH/gi_paths.py" > "$STAGE/$BENCH_AT/gi_paths.py" || exit 2\n', ""),
    # the shared scratch helper staged beside gi_paths (port step 4 item 3, 2026-11-26)
    ("the shared scratch helper not staged",
     '      $LOCAL_PY -B "$TOP/gen-inhibit/tools/bench/gi_paths.py" --stage-scratch "$STAGE/$BENCH_AT" --at "$C" >/dev/null || exit 2\n',
     ""),
    ("the shared scratch helper staged for every commit with gi_paths",
     'if grep -q gi_scratch_core.json "$STAGE/$BENCH_AT/gi_paths.py"; then', "if true; then"),
    ("the record test reads git show through grep -q (the SIGPIPE race, 2026-11-27)",
     'if grep -q gi_scratch_core.json "$STAGE/$BENCH_AT/gi_paths.py"; then',
     'if git -C "$TOP" show "$C:$BENCH/gi_paths.py" | grep -q gi_scratch_core.json; then'),
    ("the canre_install step dropped",
     "if [ $CANRE = 1 ]; then step canre_install $PY -B $BENCH_AT/canre_pin.py install; fi\n", ""),
    ("the canre_install step for every commit", "if [ $CANRE = 1 ]; then step canre_install",
     "if [ 1 = 1 ]; then step canre_install"),
    # canre installed here and shipped (batch 2026-12-03 group (b) item 3, 2026-12-04)
    ("the front end's canre installed on the remote", "    CANRE=2\n    echo", "    CANRE=1\n    echo"),
    ("the front end told apart for every commit", 'if grep -q vtrux_pins.json "$STAGE/$BENCH_AT/canre_pin.py"; then',
     "if true; then"),
    ("canre not shipped", '    mkdir -p "$STAGE/canre" && cp -r "$CANRE_LOCAL" "$STAGE/canre/$CANRE_COMMIT" || exit 2\n', ""),
    ("canre shipped with its __pycache__", '    find "$STAGE/canre" -name __pycache__ -prune -exec rm -rf {} + || exit 2\n', ""),
    ("vtrux_pins not staged", '    $LOCAL_PY -B "$CP" stage "$STAGE/$BENCH_AT" --at "$C" >/dev/null || exit 2\n', ""),
    ("the canre_check step without CANRE_DIR", 'export CANRE_DIR=$HOST_CQ/canre/$CANRE_COMMIT; ', ""),
    ("the canre_check step dropped", "step canre_check $PY -B $BENCH_AT/canre_pin.py check;", "true;"),
    ("the headers shipped for every commit", 'if [ -e "$STAGE/test/gen_inhibit_shim/wican_ref.py" ]; then', "if true; then"),
    ("the headers from another folder", '  SHIP="shared/wican"\n', '  SHIP="shared/debug_logs"\n'),
    ("WICANDIR not exported", 'export WICANDIR=$HOST_CQ/shared/wican; ', ""),
    ("WICANDIR names the copy's root", 'export WICANDIR=$HOST_CQ/shared/wican;', 'export WICANDIR=$HOST_CQ;'),
    # the CAN port (port step 1b, 2026-10-31)
    ("a 1b commit ships shared/wican only", '    SHIP="shared/wican shared/can_port shared/twai_port"\n', ""),
    ("1b told apart by the wrong file", "  if tree gen-inhibit/firmware/main/can.c; then",
     "  if tree gen-inhibit/firmware/main/gen_inhibit.c; then"),
    ("a 1b commit's source hashes name can.c", '    CANSRC="shared/can_port/can_port.c', '    CANSRCX="shared/can_port/can_port.c'),
    ("every commit hashes the shared CAN port", "CANSRC='$M/can.c'\n",
     "CANSRC='shared/can_port/can_port.c shared/can_port/can_stock.c'\n"),
    # the WiCAN Pro (2026-12-29)
    ("shared/state_copy not shipped", '      SHIP="$SHIP shared/state_copy"\n', ""),
    ("the Pro's two files not hashed", '      CANSRC="$CANSRC $PROSRC"\n', ""),
    ("shared/state_copy shipped for every 1b commit", 'if [ -e "$STAGE/test/gen_inhibit_shim/page_copy.c" ]; then', "if true; then"),
    ("the Pro's shim steps for every commit", "if grep -q '^shim_test_pro:' Makefile; then", "if true; then"),
    ("the Pro's shim steps dropped", "if grep -q '^shim_test_pro:' Makefile; then", "if false; then"),
    ("the Pro's step runs the C3's build", "make -s shim_test_pro && ./shim_test_pro'\n  step shim_pro_asan",
     "make -s shim_test && ./shim_test'\n  step shim_pro_asan"),
    ("a leading ~/ is quoted as a literal ~",'''  "~/"*) RQ='"$HOME"/'$(printf %q "${RROOT#"~/"}") ;;\n''', ""),
    # shared/diag (stage (b) batch 2, 2026-11-23)
    ("shared/diag not shipped",
     '  mkdir -p "$STAGE/shared/diag" && git -C "$TOP" archive "$DTAG:shared/diag" | tar -x -C "$STAGE/shared/diag" || exit 2\n',
     ""),
    ("shared/diag shipped for every commit", 'if [ -e "$STAGE/test/diag_host/diag_host.py" ]; then', "if true; then"),
    ("shared/diag's files at the copy's shared/", 'tar -x -C "$STAGE/shared/diag" || exit 2', 'tar -x -C "$STAGE/shared" || exit 2'),
    ("shared/diag from the commit, not the tag it pins", 'git -C "$TOP" archive "$DTAG:shared/diag"',
     'git -C "$TOP" archive "$C:gen-inhibit/test/diag_host"'),
    ("the shared/diag log line dropped",
     '''if [ $DIAG = 1 ]; then echo "# shared/diag: $DTAG, diag_pack.c sha256 \\$(sha256sum < shared/diag/diag_pack.c | cut -c1-16)"; fi\n''',
     ""),
    # stdin held open (2026-11-20)
    ("the script waits on its caller's stdin", 'echo "commit $C: $LAYOUT layout"\n',
     'cat > /dev/null; echo "commit $C: $LAYOUT layout"\n'),
    # --b15host needs GI_OUT (2026-12-18)
    ("--b15host without GI_OUT not refused", '[ "$PART" = H ] || [ -n "${GI_OUT:-}" ] || {',
     '[ "$PART" = H ] || true || {'),
]


def main():
    if "--mutants" not in sys.argv[1:]:
        checks(HERE)
        print("%d FAIL" % len(FAILS) if FAILS else "all ok")
        return 1 if FAILS else 0
    # the unmutated copy runs first as the control: where the checks cannot pass (on 2026-10-29
    # a PATH whose bash was WSL's failed all 40), every mutant would read killed
    killed, control_ok = 0, False
    # --only=N,M: the control and those mutants only (a re-run after a fix)
    only = {int(x) for a in sys.argv[1:] if a.startswith("--only=") for x in a[7:].split(",") if x}
    for i, (name, old, new) in enumerate([("the control: the unmutated copy", None, None)] + MUTANTS):
        if only and i and i not in only:
            continue
        clear_dead()     # a mutant that leaves a stage or a copy must not fail the next one's check
        with tempfile.TemporaryDirectory(prefix="gi-host-run-m%d-" % i, dir=gi_paths.scratch("tmp", run=False)) as tmp:
            src = open(os.path.join(HERE, SCRIPT), encoding="utf-8", newline="").read()
            if old is not None and src.count(old) != 1:
                print("ERROR    m%d %s: the substitution matches %d times" % (i, name, src.count(old)))
                continue
            if old is None:
                new_src = src
            elif name == "the exports come after the steps":
                new_src = src.replace(old, new).replace("step make make -s\n", "step make make -s\n" + old)
            else:
                new_src = src.replace(old, new)
            with open(os.path.join(tmp, SCRIPT), "w", encoding="utf-8", newline="") as fh:
                fh.write(new_src)
            shutil.copy(os.path.join(HERE, "host_target.sh"), tmp)   # sourced since the local mode (2026-11-12)
            r = subprocess.run([sys.executable, "-B", os.path.abspath(__file__), "--in-dir", tmp],
                               capture_output=True, text=True, timeout=600)
            fails = [ln for ln in r.stdout.splitlines() if ln.startswith("FAIL")]
            crashed = r.returncode not in (0, 1) or "Traceback" in r.stderr
            if old is None:
                control_ok = r.returncode == 0 and not fails and not crashed
                print("%s m0 %s  (rc %d, %d FAIL%s)" % ("PASS    " if control_ok else "FAILED  ", name, r.returncode,
                                                       len(fails), ("; " + fails[0][6:90]) if fails else ""))
                if not control_ok:
                    break
                continue
            if fails and not crashed:
                killed += 1
                print("KILLED   m%d %s  (%d FAIL; %s)" % (i, name, len(fails), fails[0][6:90]))
            else:
                print("%s m%d %s  (rc %d)" % ("CRASHED " if crashed else "SURVIVED", i, name, r.returncode))
    if not control_ok:
        print("the control FAILS: no mutant is judged, so none is killed")
        return 1
    total = len(only) if only else len(MUTANTS)
    print("%d of %d killed by a check; the control passes" % (killed, total))
    return 0 if killed == total else 1


if __name__ == "__main__":
    if sys.argv[1:2] == ["--in-dir"]:
        checks(sys.argv[2])
        print("%d FAIL" % len(FAILS) if FAILS else "all ok")
        sys.exit(1 if FAILS else 0)
    sys.exit(main())
