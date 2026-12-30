#!/usr/bin/env python3
"""Test host_target.sh, and the host runs of baseline_host_run.sh, gi_host_run.sh and the
two shim probes through it.

The local mode (gen-inhibit reviewer, 2026-11-12): madhouse-debian cannot ssh to itself,
so when REMOTE names this host the commands run here without ssh, and the record says
local mode and names the host. The remote mode is retired, and every run's copy is its
own, in the worktree's scratch/, removed when the run ends (2026-12-17, gen-inhibit
reviewer, on the user's order that no harness or tool writes the home folder).

  1. host_target, sourced in a real bash: REMOTE as this host's name (as hostname gives
     it, upper-cased, short and full), localhost, 127.0.0.1, ::1 and this user@this host
     are local, and the record line says local mode, REMOTE and this host's name; another
     user at this host, another host, and names with this host's name in them or a
     prefix of it are refused (exit 2, naming the retired remote mode), and so are an
     empty REMOTE and one with shell characters; a refusal sets nothing.
  2. host_copy, host_copy_end and on_host:
     - host_copy <worktree> <name> makes <worktree>/scratch/gen-inhibit-host/<name>
       empty (a stale one replaced), owned (HOST_OWN 1), and HOST_CQ is it quoted as one
       word (a worktree path with a space); host_copy_end removes it, a read-only file in
       it too, and the parent folder once empty, and leaves a parent another copy uses;
     - GI_HOST_COPY, an empty folder under a scratch/ folder, is used and not owned:
       host_copy_end leaves it; one not empty, one missing and one under no scratch/
       folder are refused (exit 2);
     - in a script under set -e, host_copy_end from the EXIT trap leaves the exit
       status as it was, even with the parent folder in use;
     - on_host runs from the copy, with an environment of only HOME, USER, LOGNAME, PATH
       and LANG, and PYTHONUSERBASE only when it is set (a marker and REVERSE_IT_DIR
       exported here don't reach it), passes stdin through and returns the command's exit
       status; before host_target passes, or with no copy, it is refused (exit 2).
  3. baseline_host_run.sh on an old commit (no gi_diag, quick), HOST_BASH a fake shell
     that records each command, its folder, stdin and environment, and HOME a fresh
     empty folder: exit 0; the copy's tar, the host script on "bash -s" and the traces'
     tar, each from the copy, <worktree>/scratch/gen-inhibit-host/baseline_<commit>_<pid>,
     the tar into it by that path; no REVERSE_IT_DIR; the first output line and
     host_run.log's first line say local mode and name this host. --b15host: the copy's
     tar and the host script, from b15host_<commit>_<pid>, its output file's first line
     the mode line. With the copy's tar failing: exit non-zero, nothing after it. With
     REMOTE another host: exit 2, nothing run. After each run the copy is gone and HOME
     is still empty.
  4. gi_host_run.sh --sched, the same way (LOCAL_PY a fake for the gi_diag export and
     wican_ref.py, the shared checkout a fake): the sync's tar into the copy,
     gi_host_<pid>, the host identity, the scheduler's command in the copy; then the same
     with the last command failing: exit non-zero. DEST is refused. After each, the copy
     and the run's export folder are gone and HOME is empty.
  5. shim_wire_probe.sh, two scenarios, GI_HOST_SYNC a fake sync that records what it was
     given: the sync gets GI_HOST_COPY its copy, wireprobe_<pid>, FW, and --sync-only;
     then the host identity, the scenarios made in the copy, the probe source as cat's
     stdin, the build with the copy as its argument, and each scenario, all from the
     copy; scp never called; each output file in GI_OUT, its first line the mode line and
     its second the host identity. DEST is refused. The copy gone, HOME empty.
  6. shim_7f3_probe.sh, run from a git worktree of this test's with a space in its path (so
     the copies' paths have one), two trees, one with a space: the fake sync gets each tree as FW
     and a copy of its own, 7f3probe_1_<pid> and 7f3probe_2_<pid>, as GI_HOST_COPY; the
     host identity once, then each tree's probe with its copy, PY and RROOT (with a space
     and a leading ~/) quoted; the first copy is gone before the second tree's probe
     runs, and both are gone at the end; HOME empty. Without RROOT it is refused, naming
     it, before any command. What the probe does on a real tree is test_shim_7f3_probe.py's.

    python3.13 -B gen-inhibit/tools/bench/test_host_target.py
    python3.13 -B gen-inhibit/tools/bench/test_host_target.py --mutants [--only=N,M]

--mutants runs the test on copies of the scripts with one edit each (GI_HOST_TARGET_DIR
names the folder of copies). The unmutated copy runs first, as the control. Gen-inhibit
tester, 2026-11-12; rewritten 2026-12-17 for the retired remote mode and the run copies.
"""
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import gi_paths  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
DIR = os.environ.get("GI_HOST_TARGET_DIR") or HERE
FW = gi_paths.project_root()
TOP = gi_paths.worktree_of(HERE)
HOSTS = os.path.join(TOP, "scratch", "gen-inhibit-host")
BASH = shutil.which("bash")
OLD_COMMIT = os.environ.get("GI_TEST_COMMIT", "2a1a0f1")    # root layout, no gi_diag: quick to stage
FILES = ("host_target.sh", "baseline_host_run.sh", "gi_host_run.sh", "host_identity.sh", "shim_wire_probe.sh",
         "shim_wire_probe.c", "shim_7f3_probe.sh")
FAILS = []


def check(name, ok, detail=""):
    print("  %-4s %-78s %s" % ("ok" if ok else "FAIL", name, "" if ok else repr(detail)[:240]))
    if not ok:
        FAILS.append(name)


def inside(home):
    """What a fresh HOME holds now, or None when it is gone (a run that removed it fails the check)."""
    return sorted(os.listdir(home)) if os.path.isdir(home) else None


def script(path, body):
    with open(path, "w", newline="\n") as fh:
        fh.write("#!/usr/bin/env bash\n" + body)
    os.chmod(path, 0o755)


def recorder(path, calls, kind, hosts=HOSTS):
    """A fake shell (kind "shell": $1 is -c, $2 the command), sync (kind "sync": records
    GI_HOST_COPY, FW and its arguments) or scp. Paths are written in, since the local
    mode's env -i drops the test's variables. Each call n leaves n.cmd, n.cwd, n.env, n.in
    and n.ls (the copies in scratch/gen-inhibit-host/ then); "bash -s" answers as the host
    script's first step would. A command holding the text in <calls>/fail_on exits 7."""
    os.makedirs(calls, exist_ok=True)
    cmd = '"$2"' if kind == "shell" else '"GI_HOST_COPY=${GI_HOST_COPY-UNSET} FW=${FW-UNSET} ARGS=$*"'
    script(path, 'd=%s; n=$(ls "$d" | grep -c "\\.cmd$")\n'
                 'printf %%s %s > "$d/$n.cmd"\n'
                 'pwd > "$d/$n.cwd"; env | sort > "$d/$n.env"; cat > "$d/$n.in"\n'
                 'ls %s > "$d/$n.ls" 2>/dev/null || true\n'
                 'if [ -s "$d/fail_on" ] && grep -qF -- "$(cat "$d/fail_on")" "$d/$n.cmd"; then exit 7; fi\n'
                 'case "$2" in "bash -s") echo "=== exit 0 (fake)" ;; esac\n'
                 'exit 0\n' % (shlex.quote(calls), cmd, shlex.quote(hosts)))


def calls_of(calls):
    if not os.path.isdir(calls):
        return []
    n = len([f for f in os.listdir(calls) if f.endswith(".cmd")])
    out = []
    for i in range(n):
        rd = lambda ext, mode="r": open(os.path.join(calls, "%d.%s" % (i, ext)), mode).read()  # noqa: E731
        out.append({"cmd": rd("cmd"), "cwd": rd("cwd").strip(), "env": rd("env"), "in": rd("in", "rb"),
                    "ls": rd("ls").split()})
    return out


def sh(body, env, stdin=None):
    r = subprocess.run([BASH, "-c", body], capture_output=True, text=True, env=env, timeout=60,
                       input=stdin, stdin=None if stdin is not None else subprocess.DEVNULL)
    return r.returncode, r.stdout, r.stderr


def names_here():
    me = socket.gethostname()
    out = subprocess.run(["hostname"], capture_output=True, text=True).stdout.strip() or me
    short = subprocess.run(["hostname", "-s"], capture_output=True, text=True).stdout.strip()
    full = subprocess.run(["hostname", "-f"], capture_output=True, text=True).stdout.strip()
    return out, short, full


def target(remote, base_env):
    q = shlex.quote(os.path.join(DIR, "host_target.sh"))
    rc, out, err = sh('. %s; REMOTE=%s; host_target; rc=$?; printf "%%s|%%s|%%s" "$rc" "${HOST_LOCAL-UNSET}" '
                      '"${HOST_MODE-UNSET}"' % (q, shlex.quote(remote)), base_env)
    parts = out.split("|", 2)
    return ((parts + ["", "", ""])[:3] if len(parts) == 3 else ["?", "?", out]) + [err]


def part_target(base_env, me, short, full):
    print("1. host_target")
    user = subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip()
    for label, remote in (("this host as hostname gives it", me), ("upper-cased", me.upper()),
                          ("short", short or me), ("full", full or me), ("localhost", "localhost"),
                          ("127.0.0.1", "127.0.0.1"), ("::1", "::1"), ("this user at this host", "%s@%s" % (user, me))):
        rc, local, mode, _ = target(remote, base_env)
        check("REMOTE=%s (%s) is local" % (remote.replace(user + "@", "<user>@"), label),
              rc == "0" and local == "1", (rc, local, mode.replace(user, "<user>")))
    rc, local, mode, _ = target(me, base_env)
    check("the record says local mode, REMOTE and this host, and without ssh",
          mode == "local mode: REMOTE=%s names this host, %s; the commands run here without ssh" % (me, me), mode)
    for label, remote in (("another user at this host", "not-%s@%s" % (user, me)),
                          ("another host", "nowhere.invalid"), ("this host's name as a prefix", me + "x"),
                          ("a prefix of this host's name", me[:-1]),
                          ("a host with this host's name in it", "x" + me)):
        rc, local, mode, err = target(remote, base_env)
        check("REMOTE=%s (%s) is refused (2), the remote mode retired, nothing set"
              % (remote.replace(user + "@", "<user>@"), label),
              rc == "2" and local == "UNSET" and mode == "UNSET" and "remote mode is retired" in err,
              (rc, local, mode.replace(user, "<user>"), err[-120:]))
    for label, remote in (("empty", ""), ("a space", "a b"), ("a semicolon", "a;b"), ("a $()", "$(id)"),
                          ("a quote", 'a"b')):
        rc, local, mode, err = target(remote, base_env)
        check("REMOTE with %s is refused (2) as not a host name, nothing set" % label,
              rc == "2" and local == "UNSET" and "is not a host name" in err, (rc, local, mode, err[-120:]))


def part_copy(base, base_env, me):
    print("2. host_copy, host_copy_end and on_host")
    q = shlex.quote(os.path.join(DIR, "host_target.sh"))
    wt = os.path.join(base, "a worktree")              # a worktree path with a space
    os.makedirs(os.path.join(wt, "scratch", "gen-inhibit-host", "c1", "stale"))
    home1 = os.path.join(base, "home1", "h")      # HOME a fresh empty folder, so a copy made there is seen
    os.makedirs(home1)
    e = dict(base_env, HOME=home1)
    e.pop("GI_HOST_COPY", None)
    rc, out, err = sh('. %s; host_copy %s c1 || exit 9; printf "%%s|%%s|%%s|" "$HOST_COPY" "$HOST_OWN" "$HOST_CQ"; '
                      'ls -A "$HOST_COPY" | wc -l; eval "ls -d $HOST_CQ"' % (q, shlex.quote(wt)), e)
    want = os.path.join(wt, "scratch", "gen-inhibit-host", "c1")
    parts = out.split("|")
    check("host_copy makes <worktree>/scratch/gen-inhibit-host/<name>, owned, empty (a stale one replaced)",
          rc == 0 and parts[:2] == [want, "1"] and parts[3:4] and parts[3].split("\n")[0].strip() == "0",
          (rc, out, err[-200:]))
    check("HOST_CQ is the copy quoted as one word (a path with a space)",
          rc == 0 and out.strip().endswith(want) and shlex.split(parts[2]) == [want] if len(parts) > 2 else False,
          parts)
    # host_copy_end: a read-only file in it, the parent folder once empty, a parent in use kept
    rc, out, err = sh('. %s; host_copy %s c1 || exit 9; touch "$HOST_COPY/ro"; chmod a-w "$HOST_COPY/ro" "$HOST_COPY"; '
                      'host_copy_end; echo "rc=$?"' % (q, shlex.quote(wt)), e)
    check("host_copy_end removes the copy, a read-only file in it, and the parent once empty",
          rc == 0 and "rc=0" in out and not os.path.exists(want)
          and not os.path.exists(os.path.dirname(want)), (rc, out, err[-200:], os.path.exists(want)))
    os.makedirs(os.path.join(wt, "scratch", "gen-inhibit-host", "other"))
    rc, out, err = sh('. %s; host_copy %s c2 || exit 9; host_copy_end; echo "rc=$?"' % (q, shlex.quote(wt)), e)
    check("... and leaves a parent another copy uses",
          rc == 0 and "rc=0" in out and os.listdir(os.path.join(wt, "scratch", "gen-inhibit-host")) == ["other"],
          (rc, out, os.listdir(os.path.join(wt, "scratch", "gen-inhibit-host"))))
    # set -e: the EXIT trap keeps the exit status, with the parent in use
    for code in (0, 5):
        rc, out, err = sh('set -e; . %s; trap host_copy_end EXIT; host_copy %s c3; exit %d'
                          % (q, shlex.quote(wt), code), e)
        check("under set -e, host_copy_end from the EXIT trap keeps exit %d, the parent in use" % code,
              rc == code and not os.path.exists(os.path.join(wt, "scratch", "gen-inhibit-host", "c3")),
              (rc, err[-200:]))
    # GI_HOST_COPY
    given = os.path.join(base, "caller", "scratch", "given copy")
    os.makedirs(given)
    rc, out, err = sh('. %s; host_copy %s c4 || exit 9; printf "%%s|%%s" "$HOST_COPY" "$HOST_OWN"; host_copy_end'
                      % (q, shlex.quote(wt)), dict(e, GI_HOST_COPY=given))
    check("GI_HOST_COPY, an empty folder under scratch/, is the copy, not owned, and host_copy_end leaves it",
          rc == 0 and out == "%s|0" % given and os.path.isdir(given)
          and not os.path.exists(os.path.join(wt, "scratch", "gen-inhibit-host", "c4")), (rc, out, err[-200:]))
    os.makedirs(given, exist_ok=True)               # gone if a run removed it (the check above fails then)
    open(os.path.join(given, "f"), "w").close()
    for label, g, why in (("not empty", given, "not an empty folder"),
                          ("missing", given + "-missing", "not an empty folder"),
                          ("under no scratch/ folder", "/elsewhere/given", "not a folder under a scratch/")):
        rc, out, err = sh('. %s; host_copy %s c5; echo "rc=$?"' % (q, shlex.quote(wt)), dict(e, GI_HOST_COPY=g))
        check("GI_HOST_COPY %s is refused (2), saying so" % label, "rc=2" in out and why in err, (out, err[-200:]))
    # on_host
    home = os.path.join(base, "home2")
    os.makedirs(home)
    e2 = dict(e, HOME=home, MARKER_FROM_HERE="1", REVERSE_IT_DIR="/from/here")
    e2.pop("PYTHONUSERBASE", None)
    pre = '. %s; REMOTE=%s; host_target || exit 9; host_copy %s c6 || exit 9; ' % (q, shlex.quote(me), shlex.quote(wt))
    copy6 = os.path.join(wt, "scratch", "gen-inhibit-host", "c6")
    rc, out, err = sh(pre + 'on_host "pwd; env | sort"', e2)
    lines = out.splitlines()
    check("on_host runs the command from the copy", rc == 0 and lines[:1] == [copy6], (rc, lines[:1], err[-200:]))
    names = sorted(l.split("=", 1)[0] for l in lines[1:] if "=" in l)
    extra = [n for n in names if n not in ("HOME", "USER", "LOGNAME", "PATH", "LANG", "PWD", "SHLVL", "_")]
    check("its environment holds only HOME, USER, LOGNAME, PATH, LANG (and bash's own)", not extra, extra)
    check("REVERSE_IT_DIR and a marker exported here don't reach it",
          "REVERSE_IT_DIR" not in names and "MARKER_FROM_HERE" not in names, names)
    # the \$: expanded by on_host's shell, not by the shell that calls on_host
    rc, out, err = sh(pre + 'on_host "printf %s \\"\\${PYTHONUSERBASE-UNSET}\\""', dict(e2, PYTHONUSERBASE="/py base"))
    check("PYTHONUSERBASE reaches it when it is set", rc == 0 and out == "/py base", (rc, out, err[-200:]))
    rc, out, err = sh(pre + 'on_host "tr a-z A-Z"', e2, stdin="through stdin\n")
    check("stdin is passed through", out == "THROUGH STDIN\n", (rc, out, err[-200:]))
    rc, out, err = sh(pre + 'on_host "exit 7"', e2)
    check("the command's exit status comes back", rc == 7, rc)
    rc, out, err = sh('. %s; host_copy %s c7 || exit 9; on_host "echo ran"' % (q, shlex.quote(wt)), e2)
    check("before host_target passes, on_host is refused (2)", rc == 2 and "ran" not in out, (rc, out))
    rc, out, err = sh('. %s; REMOTE=%s; host_target || exit 9; on_host "echo ran"' % (q, shlex.quote(me)), e2)
    check("with no copy, on_host is refused (2)", rc == 2 and "ran" not in out, (rc, out))
    check("HOME is still empty", inside(home) == [] and inside(home1) == [], (inside(home), inside(home1)))


def ours(prefix):
    return sorted(n for n in os.listdir(HOSTS) if n.startswith(prefix)) if os.path.isdir(HOSTS) else []


def run_one(base, tag, argv, env_extra, me, remote=None, fail_on=None, sync=False, hosts=HOSTS):
    """Run argv with HOST_BASH the fake shell and HOME a fresh empty folder:
    (rc, output, shell calls, sync calls, home, run folder). hosts: the copies' folder."""
    d = os.path.join(base, tag)
    bindir = os.path.join(d, "bin")
    os.makedirs(bindir)
    sh_calls, sy_calls = os.path.join(d, "shell_calls"), os.path.join(d, "sync_calls")
    recorder(os.path.join(bindir, "fakeshell"), sh_calls, "shell", hosts)
    recorder(os.path.join(bindir, "fakesync"), sy_calls, "sync")
    recorder(os.path.join(bindir, "scp"), os.path.join(d, "scp_calls"), "shell")
    recorder(os.path.join(bindir, "ssh"), os.path.join(d, "ssh_calls"), "shell")
    if fail_on:
        with open(os.path.join(sh_calls, "fail_on"), "w") as fh:
            fh.write(fail_on)
    home = os.path.join(d, "home")
    os.makedirs(home)
    e = {k: v for k, v in os.environ.items()
         if k not in ("REMOTE", "FW", "DEST", "PY", "RROOT", "HOST_BASH", "GI_HOST_COPY", "GI_HOST_SYNC")}
    e.update(env_extra(d))
    import site      # gi_diag's export (--b15host) runs here: keep this user's packages, HOME being empty
    e.update(PATH=bindir + os.pathsep + e.get("PATH", ""), HOME=home, HOST_BASH="fakeshell",
             REMOTE=remote or me, REVERSE_IT_DIR=e.get("REVERSE_IT_DIR", "/x"), PYTHONUSERBASE=site.getuserbase())
    if sync:
        e["GI_HOST_SYNC"] = os.path.join(bindir, "fakesync")
    r = subprocess.run([BASH] + argv, capture_output=True, text=True, env=e, timeout=300, stdin=subprocess.DEVNULL)
    return r.returncode, r.stdout + r.stderr, calls_of(sh_calls), calls_of(sy_calls), home, d


def common(label, res, me, kind):
    """The checks every run gets: (the copy all its commands ran from, or None)."""
    rc, out, sh_c, _, home, d = res
    folders = sorted(set(c["cwd"] for c in sh_c))
    copy = folders[0] if len(folders) == 1 else None
    check("%s: every command runs from one copy, <worktree>/scratch/gen-inhibit-host/%s_<pid>" % (label, kind),
          copy is not None and os.path.dirname(copy) == HOSTS
          and re.fullmatch(r"%s_\d+" % re.escape(kind), os.path.basename(copy)) is not None, folders)
    check("%s: afterwards the copy is gone" % label, copy is None or not os.path.exists(copy), copy)
    check("%s: HOME, a fresh empty folder, is still empty" % label, inside(home) == [], inside(home))
    check("%s: ssh and scp never called" % label,
          calls_of(os.path.join(d, "ssh_calls")) == [] and calls_of(os.path.join(d, "scp_calls")) == [], "")
    check("%s: no command sees REVERSE_IT_DIR from here" % label,
          not any("\nREVERSE_IT_DIR=" in "\n" + c["env"] for c in sh_c), "")
    first = out.splitlines()[:1]
    check("%s: the first output line says local mode and names this host" % label,
          bool(first) and "local mode: REMOTE=%s names this host, %s;" % (me, me) in first[0], first)
    return copy


def part_baseline(base, me):
    print("3. baseline_host_run.sh")
    # B15_HARNESS: --b15host's check, decoder and pins from this folder, wherever the script copy is
    env = lambda d: {"FW": FW, "RROOT": "~/rit", "GI_OUT": os.path.join(d, "out"), "PY": "PYTHON",  # noqa: E731
                     "B15_HARNESS": HERE}
    sb = os.path.join(DIR, "baseline_host_run.sh")
    res = run_one(base, "baseline", [sb, OLD_COMMIT], env, me)
    rc, out, sh_c, _, home, d = res
    copy = common("baseline", res, me, "baseline_" + OLD_COMMIT)
    cq = shlex.quote(copy or "?")
    check("baseline: exit 0; the copy's tar into the copy, the host script, the traces' tar",
          rc == 0 and [c["cmd"] for c in sh_c] == ["tar xf - -C " + cq, "bash -s",
                                                   "cd %s/test/gen_inhibit_host && tar czf - traces scenarios golden" % cq],
          (rc, [c["cmd"][:80] for c in sh_c], out[-300:]))
    check("baseline: the host script starts in the copy",
          len(sh_c) > 1 and sh_c[1]["in"].decode().startswith("cd %s\n" % cq), sh_c[1]["in"][:80] if len(sh_c) > 1 else "")
    log = os.path.join(d, "out", "host_run.log")
    first = open(log).read().splitlines()[:2] if os.path.exists(log) else []
    check("baseline: host_run.log's first line says local mode",
          bool(first) and first[0].startswith("# local mode: REMOTE=%s names this host, %s;" % (me, me))
          and first[1:] == ["=== exit 0 (fake)"], first)
    res = run_one(base, "b15host", [sb, "--b15host", OLD_COMMIT], env, me)
    rc, out, sh_c, _, home, d = res
    copy = common("baseline --b15host", res, me, "b15host_" + OLD_COMMIT)
    cq = shlex.quote(copy or "?")
    check("baseline --b15host: exit 0; the copy's tar into the copy, then the host script",
          rc == 0 and [c["cmd"] for c in sh_c] == ["tar xf - -C " + cq, "bash -s"], (rc, [c["cmd"][:80] for c in sh_c],
                                                                                    out[-300:]))
    f = os.path.join(d, "out", "B15_diag_decode_check_host_%s.txt" % OLD_COMMIT)
    first = open(f).read().splitlines()[:1] if os.path.exists(f) else []
    check("baseline --b15host: its output file's first line is the mode line",
          bool(first) and first[0].startswith("# local mode: REMOTE=%s names this host" % me), first)
    res = run_one(base, "baseline_tarfail", [sb, OLD_COMMIT], env, me, fail_on="tar xf - -C ")
    rc, out, sh_c, _, home, d = res
    common("baseline, the copy's tar failing", res, me, "baseline_" + OLD_COMMIT)
    check("baseline, the copy's tar failing: exit non-zero, nothing after it",
          rc != 0 and len(sh_c) == 1, (rc, [c["cmd"][:60] for c in sh_c]))
    rc, out, sh_c, _, home, d = run_one(base, "baseline_remote", [sb, OLD_COMMIT], env, me, remote="nowhere.invalid")
    check("baseline, REMOTE another host: exit 2, nothing run, no copy, HOME empty",
          rc == 2 and sh_c == [] and ours("baseline_%s_" % OLD_COMMIT) == [] and inside(home) == [],
          (rc, len(sh_c), out[-200:]))


def part_gi_host(base, me):
    print("4. gi_host_run.sh --sched")
    shared = os.path.join(base, "sharedco")
    for comp in ("wican", "can_port", "twai_port", "state_copy", "diag"):
        os.makedirs(os.path.join(shared, "shared", comp))
        open(os.path.join(shared, "shared", comp, "README.md"), "w").close()

    def extra(d):
        b = os.path.join(d, "pybin")
        os.makedirs(b)
        # diag_host.py dir: the pinned shared/diag (batch 2); answered, so the fake
        # makes no folder named "dir" in the real tree's test/diag_host.
        # gi_paths --stage-scratch is the real Python (port step 4 item 3): the copy ships its output.
        # So is canre_pin.py (batch 2026-12-03 group (b) item 3): its install (this worktree's, so
        # no network), where and stage, whose output the copy ships too.
        script(os.path.join(b, "fakepy"), 'case "$*" in *--stage-scratch*|*canre_pin.py*) exec %s "$@" ;; esac\n'
                                          'case "${@: -1}" in wican_ref.py) printf "%%s\\n" %s ;; '
                                          'dir) printf "%%s\\n" %s ;; '
                                          '*) mkdir -p "${@: -1}" ;; esac\n'
               % (shlex.quote(sys.executable),
                  shlex.quote(os.path.join(shared, "shared", "wican")),
                  shlex.quote(os.path.join(shared, "shared", "diag"))))
        return {"FW": FW, "LOCAL_PY": os.path.join(b, "fakepy"), "PY": "PYTHON"}
    sg = os.path.join(DIR, "gi_host_run.sh")
    exports = os.path.join(TOP, "scratch", "gi-host-export")
    for tag, fail in (("gihost", None), ("gihost_fail", "gen_inhibit_sched")):
        res = run_one(base, tag, [sg, "--sched"], extra, me, fail_on=fail)
        rc, out, sh_c, _, home, d = res
        label = "gi_host_run --sched" + (", its command failing" if fail else "")
        copy = common(label, res, me, "gi_host")
        cq = shlex.quote(copy or "?")
        check("%s: exit %s; the sync's tar into the copy, the host identity, the scheduler in the copy" % (
              label, "non-zero" if fail else "0"),
              (rc != 0 if fail else rc == 0) and [c["cmd"] for c in sh_c] == [
                  "tar xzf - -C " + cq, "bash -s",
                  "cd %s/test/gen_inhibit_sched && make -s clean && make -s && ./sched_test" % cq],
              (rc, [c["cmd"][:80] for c in sh_c], out[-300:]))
        pid = os.path.basename(copy or "_?").split("_")[-1]
        check("%s: the run's export folder is gone" % label, not os.path.exists(os.path.join(exports, pid)), pid)
    rc, out, sh_c, _, home, d = run_one(base, "gihost_dest", [sg, "--sched"], lambda d: dict(extra(d), DEST="gi_host"), me)
    check("gi_host_run with DEST: refused (2), nothing run, HOME empty",
          rc == 2 and sh_c == [] and "DEST is retired" in out and inside(home) == [], (rc, out[-200:]))


def read_bytes(name):
    with open(os.path.join(DIR, name), "rb") as fh:
        return fh.read()


def part_wire(base, me):
    print("5. shim_wire_probe.sh")
    sw = os.path.join(DIR, "shim_wire_probe.sh")
    env = lambda d: {"GI_OUT": os.path.join(d, "out"), "REVERSE_IT_DIR": os.path.join(d, "rit"),  # noqa: E731
                     "PY": "PYTHON", "FW": FW}
    res = run_one(base, "wire", [sw, "probe-a", "probe-b"], env, me, sync=True)
    rc, out, sh_c, sy_c, home, d = res
    copy = common("wire", res, me, "wireprobe")
    cq = shlex.quote(copy or "?")
    check("wire: exit 0; the sync gets its copy as GI_HOST_COPY, FW, and --sync-only",
          rc == 0 and [c["cmd"] for c in sy_c] == ["GI_HOST_COPY=%s FW=%s ARGS=--sync-only" % (copy, FW)],
          (rc, [c["cmd"] for c in sy_c], out[-300:]))
    want = ["bash -s", "cd %s/test/gen_inhibit_host && PYTHON -B make_scenarios.py >/dev/null" % cq,
            "cat > %s/test/shim_wire_probe.c" % cq, "bash -s " + cq,
            "cd %s/test/gen_inhibit_shim_wireprobe && timeout 120 ./shim_wire_probe probe-a" % cq,
            "cd %s/test/gen_inhibit_shim_wireprobe && timeout 120 ./shim_wire_probe probe-b" % cq]
    check("wire: the identity, the scenarios, the probe source, the build and each scenario, in the copy",
          [c["cmd"] for c in sh_c] == want, [c["cmd"] for c in sh_c])
    check("wire: the source's stdin is shim_wire_probe.c, the identity's host_identity.sh",
          len(sh_c) == 6 and sh_c[2]["in"] == read_bytes("shim_wire_probe.c")
          and sh_c[0]["in"] == read_bytes("host_identity.sh"), [len(c["in"]) for c in sh_c])
    files = sorted(os.listdir(os.path.join(d, "out"))) if os.path.isdir(os.path.join(d, "out")) else []
    heads = [open(os.path.join(d, "out", f)).read().splitlines()[:2] for f in files]
    check("wire: one file per scenario in GI_OUT, nothing in reverse-it's runs/",
          len(files) == 2 and files[0].startswith("shim_wire_probe_probe-a_")
          and files[1].startswith("shim_wire_probe_probe-b_") and not os.path.exists(os.path.join(d, "rit")),
          (files, os.path.exists(os.path.join(d, "rit"))))
    check("wire: each file's first line is the mode line, its second the host identity",
          len(heads) == 2 and all(h[:1] and h[0].startswith("# local mode: REMOTE=%s" % me)
                                  and h[1:] == ["=== exit 0 (fake)"] for h in heads), heads)
    rc, out, sh_c, sy_c, home, d = run_one(base, "wire_dest", [sw, "probe-a"], lambda d: dict(env(d), DEST="x"),
                                           me, sync=True)
    check("wire with DEST: refused (2), nothing run", rc == 2 and sh_c == [] and sy_c == [], (rc, out[-200:]))


def bash_q(s):
    """s quoted as bash's printf %q quotes it."""
    return subprocess.run([BASH, "-c", 'printf %q "$1"', "_", s], capture_output=True, text=True).stdout


def part_7f3(base, me):
    print("6. shim_7f3_probe.sh")
    # the probe from a git worktree with a space in its path, so the copy's path has one too
    wt = os.path.join(base, "a top")
    os.makedirs(os.path.join(wt, "bench"))
    subprocess.run(["git", "init", "-q", wt], check=True)
    for x in ("shim_7f3_probe.sh", "host_target.sh", "host_identity.sh"):
        shutil.copy(os.path.join(DIR, x), os.path.join(wt, "bench"))
    hosts = os.path.join(wt, "scratch", "gen-inhibit-host")
    sp = os.path.join(wt, "bench", "shim_7f3_probe.sh")
    trees = [os.path.join(base, "tree a"), os.path.join(base, "tree_b")]
    res = run_one(base, "p7f3", [sp] + trees, lambda d: {"PY": "py3x", "RROOT": "~/r it"}, me, sync=True, hosts=hosts)
    rc, out, sh_c, sy_c, home, d = res
    copies = [re.search(r"GI_HOST_COPY=(.+) FW=", c["cmd"]) for c in sy_c]
    copies = [m.group(1) if m else "?" for m in copies]
    check("7f3: exit 0; the sync gets each tree as FW and a copy of its own, 7f3probe_<n>_<pid>, and --sync-only",
          rc == 0 and len(sy_c) == 2 and all(os.path.dirname(c) == hosts for c in copies)
          and [re.sub(r"_\d+$", "", os.path.basename(c)) for c in copies] == ["7f3probe_1", "7f3probe_2"]
          and [c["cmd"] for c in sy_c] == ["GI_HOST_COPY=%s FW=%s ARGS=--sync-only" % (c, t)
                                           for c, t in zip(copies, trees)], (rc, [c["cmd"] for c in sy_c], out[-300:]))
    want = ["bash -s"] + ["bash -s %s py3x \\~/r\\ it" % bash_q(c) for c in copies]
    check("7f3: the identity once, then each tree's probe with its copy, PY and RROOT quoted",
          [c["cmd"] for c in sh_c] == want, [c["cmd"] for c in sh_c])
    check("7f3: each probe runs from its own copy",
          [c["cwd"] for c in sh_c[1:]] == copies, [c["cwd"] for c in sh_c])
    check("7f3: each probe gets the probe script on stdin, the same for both trees",
          len(sh_c) == 3 and sh_c[1]["in"] == sh_c[2]["in"] and sh_c[1]["in"].startswith(b"set -euo pipefail\ndest="),
          [c["in"][:30] for c in sh_c])
    check("7f3: the first copy is gone before the second tree's probe runs",
          len(sh_c) == 3 and os.path.basename(copies[0]) not in sh_c[2]["ls"]
          and os.path.basename(copies[1]) in sh_c[2]["ls"], [c["ls"] for c in sh_c])
    check("7f3: afterwards both copies are gone", not any(os.path.exists(c) for c in copies), copies)
    check("7f3: HOME, a fresh empty folder, is still empty", inside(home) == [], inside(home))
    check("7f3: the first output line says local mode and names this host",
          out.splitlines()[:1] and "local mode: REMOTE=%s names this host" % me in out.splitlines()[0],
          out.splitlines()[:1])
    # 2026-11-17: the copy's shim build needs REVERSE_IT_DIR, so RROOT has no default
    rc, out, sh_c, sy_c, home, d = run_one(base, "p7f3_norroot", [sp, trees[0]], lambda d: {"PY": "py3x"}, me,
                                           sync=True, hosts=hosts)
    check("7f3: without RROOT refused before any command, naming RROOT",
          rc != 0 and not sh_c and not sy_c and "RROOT" in out, (rc, out[-200:], len(sh_c)))
    # a probe that fails: the copy goes through the EXIT trap
    res = run_one(base, "p7f3_fail", [sp, trees[0]], lambda d: {"PY": "py3x", "RROOT": "/r"}, me, sync=True,
                  fail_on="/7f3probe_1_", hosts=hosts)
    rc, out, sh_c, sy_c, home, d = res
    copies = [c["cwd"] for c in sh_c[1:]]
    check("7f3, the probe failing: exit non-zero, its copy gone, HOME empty",
          rc != 0 and len(copies) == 1 and not os.path.exists(copies[0]) and inside(home) == [],
          (rc, copies, inside(home)))


def checks():
    base = gi_paths.scratch("test_host_target")
    try:
        me, short, full = names_here()
        base_env = {k: v for k, v in os.environ.items() if k not in ("REMOTE", "HOST_LOCAL", "HOST_MODE", "HOST_BASH")}
        part_target(base_env, me, short, full)
        part_copy(base, base_env, me)
        part_baseline(base, me)
        part_gi_host(base, me)
        part_wire(base, me)
        part_7f3(base, me)
    finally:
        gi_paths.remove_tree(base)
    return FAILS


MUTANTS = [
    ("host_target.sh", "any user at this host is local",
     '  if [ -z "$user" ] || [ "$user" = "$(id -un)" ]; then\n', "  if true; then\n"),
    ("host_target.sh", "the case matters", '[ "${host,,}" = "${n,,}" ]', '[ "$host" = "$n" ]'),
    ("host_target.sh", "a prefix of a name is local", '[ "${host,,}" = "${n,,}" ]', '[[ "${n,,}" == "${host,,}"* ]]'),
    ("host_target.sh", "localhost is not local", " localhost 127.0.0.1 ::1; do", " 127.0.0.1 ::1; do"),
    ("host_target.sh", "never local", "here=1; break;", "here=0; break;"),
    ("host_target.sh", "another host not refused (the remote mode back)", '  if [ "$here" != 1 ]; then\n',
     "  if false; then\n"),
    ("host_target.sh", "REMOTE not checked", '    "" | *[!A-Za-z0-9@._:-]*)\n', '    "")\n'),
    ("host_target.sh", "the record reads as remote",
     'HOST_MODE="local mode: REMOTE=$REMOTE names this host, $me;', 'HOST_MODE="remote: REMOTE=$REMOTE names this host, $me;'),
    ("host_target.sh", "the record names no host", "names this host, $me; the commands", "names this host; the commands"),
    ("host_target.sh", "on_host runs in this shell's folder", '(cd "$HOST_COPY" && env -i', "(env -i"),
    ("host_target.sh", "on_host keeps this shell's environment",
     'env -i HOME="$HOME" USER="${USER:-}" LOGNAME="${LOGNAME:-}" PATH="$PATH" \\\n    LANG="${LANG:-C.UTF-8}" ', ""),
    ("host_target.sh", "on_host drops PYTHONUSERBASE", ' ${PYTHONUSERBASE:+PYTHONUSERBASE="$PYTHONUSERBASE"}', ""),
    ("host_target.sh", "on_host drops stdin", '"${HOST_BASH:-bash}" -c "$1")', '"${HOST_BASH:-bash}" -c "$1" < /dev/null)'),
    ("host_target.sh", "on_host without host_target", '  [ "${HOST_LOCAL:-0}" = 1 ] || { echo "on_host: host_target', '  true || { echo "on_host: host_target'),
    ("host_target.sh", "on_host without a copy", '  [ -n "${HOST_COPY:-}" ] && [ -d "$HOST_COPY" ] || { echo "on_host: no run copy',
     '  true || { echo "on_host: no run copy'),
    ("host_target.sh", "the copy in the home folder", 'HOST_COPY="$1/scratch/gen-inhibit-host/$2"', 'HOST_COPY="$HOME/gi_host_copy_$2"'),
    ("host_target.sh", "a stale copy kept", '    rm -rf "$HOST_COPY" && mkdir -p "$HOST_COPY" || { HOST_OWN=0; return 2; }',
     '    mkdir -p "$HOST_COPY" || { HOST_OWN=0; return 2; }'),
    ("host_target.sh", "the copy not removed", '  rm -rf "$HOST_COPY" || echo "the run\'s copy', '  true || echo "the run\'s copy'),
    ("host_target.sh", "a read-only copy not made writable first", '  chmod -R u+w "$HOST_COPY" 2>/dev/null || true\n', ""),
    ("host_target.sh", "the parent kept", '  rmdir "$(dirname "$HOST_COPY")" 2>/dev/null || true\n', ""),
    ("host_target.sh", "a parent in use changes the exit status", '  rmdir "$(dirname "$HOST_COPY")" 2>/dev/null || true\n',
     '  rmdir "$(dirname "$HOST_COPY")" 2>/dev/null\n'),
    ("host_target.sh", "a caller's copy removed too", '    HOST_COPY="$GI_HOST_COPY"\n    HOST_OWN=0\n',
     '    HOST_COPY="$GI_HOST_COPY"\n    HOST_OWN=1\n'),
    ("host_target.sh", "a caller's copy not empty is taken", '    if [ ! -d "$GI_HOST_COPY" ] || [ -n "$(ls -A "$GI_HOST_COPY")" ]; then',
     '    if [ ! -d "$GI_HOST_COPY" ]; then'),
    ("host_target.sh", "a caller's copy anywhere", "      /*/scratch/?*) ;;", "      *) ;;"),
    ("host_target.sh", "HOST_CQ not quoted", 'printf -v HOST_CQ %q "$HOST_COPY"', 'HOST_CQ="$HOST_COPY"'),
    ("baseline_host_run.sh", "baseline: the log's record line dropped", 'echo "# $HOST_MODE" > "$OUT/host_run.log"\n', ""),
    ("baseline_host_run.sh", "baseline: the log written over the record",
     'on_host "bash -s" >> "$OUT/host_run.log"', 'on_host "bash -s" > "$OUT/host_run.log"'),
    ("baseline_host_run.sh", "baseline: no record on its output", 'host_target || exit 2\necho "$HOST_MODE"\n',
     "host_target || exit 2\n"),
    ("baseline_host_run.sh", "baseline: the copy not removed at the end",
     ' 2>/dev/null; host_copy_end; exit $rc\' EXIT', ' 2>/dev/null; exit $rc\' EXIT'),
    ("baseline_host_run.sh", "baseline: a failed copy goes on", 'on_host "tar xf - -C $HOST_CQ" || exit 2', 'on_host "tar xf - -C $HOST_CQ"'),
    ("baseline_host_run.sh", "baseline: the host script starts elsewhere", "EOF\ncd $HOST_CQ\n", "EOF\ncd ~\n"),
    ("baseline_host_run.sh", "baseline: --b15host is H", '[ "${1:-}" = --b15host ] && { PART=b15host; shift; }',
     '[ "${1:-}" = --b15host ] && { shift; }'),
    ("baseline_host_run.sh", "baseline: B15host's file without the record line",
     '  { echo "# $HOST_MODE"\n    on_host "bash -s" <<EOF', '  { on_host "bash -s" <<EOF'),
    ("gi_host_run.sh", "gi_host_run: no record", 'echo "--- $HOST_MODE"\n', ""),
    ("gi_host_run.sh", "gi_host_run: the sync elsewhere", '  | on_host "tar xzf - -C $HOST_CQ"', '  | on_host "tar xzf - -C ~"'),
    ("gi_host_run.sh", "gi_host_run: --sched elsewhere", '    on_host "cd $HOST_CQ/test/gen_inhibit_sched', '    on_host "cd ~/test/gen_inhibit_sched'),
    ("gi_host_run.sh", "gi_host_run: DEST taken", '[ -z "${DEST:-}" ] || {', 'true || {'),
    ("gi_host_run.sh", "gi_host_run: the copy and export not removed", "trap 'rc=$?; host_copy_end; rm -rf \"$EXPORT_PARENT\" || true;",
     "trap 'rc=$?;"),
    ("shim_wire_probe.sh", "wire: no record on its output", 'host_target || exit 2\necho "$HOST_MODE"\n',
     "host_target || exit 2\n"),
    ("shim_wire_probe.sh", "wire: no record in its files", '{ echo "# $HOST_MODE"; echo "$ID"; } > "$out"',
     'echo "$ID" > "$out"'),
    ("shim_wire_probe.sh", "wire: the copy not removed", "trap 'rc=$?; host_copy_end; exit $rc' EXIT\n", ""),
    ("shim_wire_probe.sh", "wire: the sync not given the copy", 'GI_HOST_COPY="$HOST_COPY" FW="$FW"', 'FW="$FW"'),
    ("shim_wire_probe.sh", "wire: no scenarios made", 'on_host "cd $QD/test/gen_inhibit_host && $PY -B make_scenarios.py >/dev/null"\n', ""),
    ("shim_wire_probe.sh", "wire: the build not given the copy", 'on_host "bash -s $QD" <<', 'on_host "bash -s" <<'),
    ("shim_wire_probe.sh", "wire: DEST taken", '[ -z "${DEST:-}" ] || {', 'true || {'),
    ("shim_wire_probe.sh", "wire: GI_OUT not read", 'OUT="${GI_OUT:-', 'OUT="${GI_OUT_NOT:-'),
    ("shim_7f3_probe.sh", "7f3: no record", 'host_target || exit 2\necho "$HOST_MODE"\n', "host_target || exit 2\n"),
    ("shim_7f3_probe.sh", "7f3: the identity for each tree", '  [ "$n" -gt 1 ] || on_host "bash -s"', '  on_host "bash -s"'),
    ("shim_7f3_probe.sh", "7f3: one copy for both trees", 'host_copy "$TOP" "7f3probe_${n}_$$"', 'host_copy "$TOP" "7f3probe_1_$$"'),
    ("shim_7f3_probe.sh", "7f3: a tree's copy kept until the end", "EOS\n  host_copy_end\ndone", "EOS\ndone"),
    ("shim_7f3_probe.sh", "7f3: the last copy not removed on a failure", "trap 'rc=$?; host_copy_end; exit $rc' EXIT\n", ""),
    ("shim_7f3_probe.sh", "7f3: the sync given the probe's own folder", 'FW="$tree" REMOTE=', 'FW="$HERE/../.." REMOTE='),
    ("shim_7f3_probe.sh", "7f3: the copy not quoted", """$(printf '%q %q %q' "$HOST_COPY" "$PY" "$RROOT")""",
     """$HOST_COPY $(printf '%q %q' "$PY" "$RROOT")"""),
    ("shim_7f3_probe.sh", "7f3: RROOT not required", 'RROOT="${RROOT:?', 'RROOT="${RROOT-'),
    ("shim_7f3_probe.sh", "7f3: RROOT not passed", """ "$PY" "$RROOT")" <<""", """ "$PY" "")" <<"""),
    ("shim_7f3_probe.sh", "7f3: RROOT not quoted", """$(printf '%q %q %q' "$HOST_COPY" "$PY" "$RROOT")""",
     """$(printf '%q %q' "$HOST_COPY" "$PY") $RROOT"""),
]


def main():
    if "--mutants" not in sys.argv[1:]:
        got = checks()
        print("\n%s" % ("all ok" if not got else "%d FAIL: %s" % (len(got), "; ".join(got))))
        return 1 if got else 0
    only = {int(x) for a in sys.argv[1:] if a.startswith("--only=") for x in a[7:].split(",")}
    base = gi_paths.scratch("test_host_target_mutants")
    killed = errors = 0
    control_ok = False
    try:
        for n, (f, name, old, new) in enumerate([(None, "the control: unmutated copies", None, None)] + MUTANTS):
            if only and n and n not in only:
                continue
            d = os.path.join(base, "m%d" % n)
            os.makedirs(d)
            for x in FILES:
                shutil.copy(os.path.join(HERE, x), d)
            if f is not None:
                src = open(os.path.join(HERE, f), encoding="utf-8", newline="").read()
                if src.count(old) != 1:
                    print("ERROR    m%d %s: edit matched %d times" % (n, name, src.count(old)))
                    errors += 1
                    continue
                open(os.path.join(d, f), "w", encoding="utf-8", newline="").write(src.replace(old, new))
            r = subprocess.run([sys.executable, "-B", os.path.abspath(__file__)], capture_output=True, text=True,
                               env=dict(os.environ, GI_HOST_TARGET_DIR=d), timeout=900)
            fails = [l.strip() for l in r.stdout.splitlines() if l.strip().startswith("FAIL")]
            crashed = "Traceback" in r.stderr
            if f is None:
                control_ok = r.returncode == 0 and not fails and not crashed
                print("%s m0 %s%s" % ("PASS    " if control_ok else "FAILED  ", name,
                                      "".join("\n           " + x[:130] for x in fails[:3]) + r.stderr[-300:]))
                if not control_ok:
                    break
                continue
            dead = bool(fails) and not crashed
            killed += dead
            print("%s m%d %s%s" % ("KILLED  " if dead else ("CRASHED " if crashed else "SURVIVED"), n, name,
                                   "".join("\n           " + x[:130] for x in fails[:1])))
            # a mutant that leaves a copy behind (the point of some): gone before the next one
            for x in ours(""):
                if re.search(r"_\d+$", x) and not os.path.exists("/proc/" + x.rsplit("_", 1)[1]):
                    gi_paths.remove_tree(os.path.join(HOSTS, x))
    finally:
        gi_paths.remove_tree(base)
    if not control_ok:
        print("\nthe control FAILS: no mutant is judged")
        return 1
    total = len(only) if only else len(MUTANTS)
    print("\n%d of %d killed by a check, %d errors; the control passes" % (killed, total, errors))
    return 0 if killed == total and not errors else 1


if __name__ == "__main__":
    sys.exit(main())
