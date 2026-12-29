#!/usr/bin/env python3
"""Part C's and the bench suite's images on Linux: clean builds of one commit, one build
directory each, in a tree nobody else uses. The Linux port of baseline_builds.ps1 (Windows
PowerShell, which madhouse-debian does not have), with the same steps, logs and exit codes
(gen-inhibit tester, 2026-11-16, the gen-inhibit reviewer's item 2: a Linux build route for
the bench variants, built by the tester).

Since port stage (b) (2026-11-28, the gen-inhibit reviewer's item after merge 0cf80b88)
each build is the shared tooling's dev build of one variant (shared/tools R31),
`gen-inhibit/vtrux_tools.py build <name>`, which builds in <tree>/build/<name>. The names
and their -D options are the tree's own firmware/vtrux_build.json "variants", not a table
here.

Run from a shell exported for ESP-IDF v5.4.2 (local-paths.md: IDF_TOOLS_PATH first, then
export.sh), in build.slice on madhouse-debian (AGENTS.md "Parallel work on the shared
machine"):

    export IDF_TOOLS_PATH="$HOME/.espressif-5.4.2"; . ~/esp/esp-idf-v5.4.2/export.sh
    systemd-run --user --scope --quiet --slice=build.slice -- \\
        python3.13 -B gen-inhibit/tools/bench/baseline_builds.py \\
        --tree <WiCAN tree: a worktree's gen-inhibit/firmware> --out <log dir> \\
        (--builds man,rt,rxq | --bench wican_v3 | --bench wican_pro)

--bench is the bench suite's set for one WiCAN board, by its shared/boards name (2026-12-29; it
took no value before, when there was the OBD only): the variants of gi_board.py's builds, which
the suite takes its images from. The suite's wican_prod image is the shared tooling's release
build (gen-inhibit/vtrux_tools.py release), not this.

Each build, logged to <out>/build_<name>.txt:
  - a build directory <tree>/build/<name> that already exists is refused rather than
    reused (each must be a clean build; R31 itself reconfigures an existing one);
  - git status and HEAD of the tree before;
  - check-env (shared/tools R32; user, 2026-11-03: every gen-inhibit build passes the
    check), `<this python> -B gen-inhibit/vtrux_tools.py check-env`, the tree's own
    launcher (beside --tree, so the commit under build's), run from that worktree's root
    with this shell's environment as it is; its output and exit. If it exits non-zero, or
    the launcher is not there, the build is refused: no build directory, the build command
    never run. (R31 runs R32 again itself.);
  - the build command (`<this python> -B gen-inhibit/vtrux_tools.py build <name>`, the same
    launcher, from the worktree's root), its full output, start and end times and seconds,
    and its exit;
  - git status of the tree after the build.

Exit: 0 every build passed; 3 a check-env refusal (a later failure does not hide it); else
2 an existing build directory refused; else 1 a failed build. Unknown names, an empty list,
a --tree that is not a gen-inhibit/firmware folder, a tree whose vtrux_build.json lists no
variants, or a shell not exported for ESP-IDF (IDF_PATH unset) are refused before anything
runs, exit 2. (The .ps1 refuses an unknown name in the loop and goes on; here nothing is
built when any name is unknown.)
"""
import argparse
import json
import os
import subprocess
import sys
import time
import gi_board  # noqa: E402  beside this file: each board's bench images (one table with the suite)

VARIANTS_FILE = "vtrux_build.json"

REFUSED_ENV = 3
REFUSED = 2
FAILED = 1


def stamp():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def git(tree, *args):
    p = subprocess.run(["git", "-C", tree] + list(args), capture_output=True, text=True)
    return p.stdout.strip()


def build_dir(tree, name):
    """Where the shared tooling's dev build of variant name lands (shared/tools R31)."""
    return os.path.join(tree, "build", name)


def variants(tree):
    """The tree's vtrux_build.json variant names, in file order; ValueError if none."""
    path = os.path.join(tree, VARIANTS_FILE)
    try:
        with open(path, encoding="utf-8") as f:
            v = json.load(f)["variants"]
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise ValueError("no variants in %s (%s: %s)" % (path, type(e).__name__, e))
    if not isinstance(v, dict) or not v:
        raise ValueError("no variants in %s" % path)
    return list(v)


def run_logged(argv, cwd, log):
    """argv in cwd, its stdout and stderr appended to the open log; its exit code, or None
    when it could not be started (the reason logged)."""
    log.flush()
    try:
        return subprocess.run(argv, cwd=cwd, stdout=log, stderr=subprocess.STDOUT,
                              stdin=subprocess.DEVNULL).returncode
    except OSError as e:
        log.write("could not start %s: %s\n" % (argv[0], e))
        return None


def build_one(name, tree, out, launcher, root, say):
    """One build; its outcome: 0, REFUSED_ENV, REFUSED or FAILED."""
    d = build_dir(tree, name)
    logp = os.path.join(out, "build_%s.txt" % name)
    if os.path.exists(d):
        say("%s : %s exists, refused" % (name, d))
        return REFUSED
    with open(logp, "w", encoding="utf-8", newline="\n") as log:
        st = "; ".join(git(tree, "status", "--porcelain").splitlines())
        log.write("git status before: [%s] HEAD %s\n" % (st, git(tree, "rev-parse", "HEAD")))
        env_cmd = [sys.executable, "-B", launcher, "check-env"]
        log.write("check-env: %s (in %s)\n" % (" ".join(env_cmd), root))
        if not os.path.isfile(launcher):
            log.write("check-env: no launcher at %s; refused, nothing built\n" % launcher)
            say("%s : no launcher at %s, check-env refused, nothing built" % (name, launcher))
            return REFUSED_ENV
        envrc = run_logged(env_cmd, root, log)
        log.write("check-env exit: %s\n" % envrc)
        if envrc != 0:
            log.write("check-env refused; nothing built\n")
            say("%s : check-env refused (exit %s), nothing built" % (name, envrc))
            return REFUSED_ENV
        cmd = [sys.executable, "-B", launcher, "build", name]
        log.write("command: %s (in %s)\n" % (" ".join(cmd), root))
        t0 = time.time()
        log.write("start: %s\n" % stamp())
        code = run_logged(cmd, root, log)
        secs = int(time.time() - t0)
        log.write("end: %s  seconds %d\n" % (stamp(), secs))
        log.write("build exit: %s\n" % code)
        st = "; ".join(git(tree, "status", "--porcelain").splitlines())
        log.write("git status after: [%s]\n" % st)
    say("%s: exit %s, %d s" % (name, code, secs))
    return 0 if code == 0 else FAILED


def main(argv=None, say=print):
    ap = argparse.ArgumentParser(description="clean dev builds of named variants of one tree (Linux)")
    ap.add_argument("--tree", required=True, help="the WiCAN tree: a worktree's gen-inhibit/firmware")
    ap.add_argument("--out", required=True, help="the log folder (build_<name>.txt)")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--builds", help="variant names, comma-separated (the tree's %s)" % VARIANTS_FILE)
    g.add_argument("--bench", choices=sorted(gi_board.BOARDS), metavar="BOARD", help="the bench suite's set for "
                   "this WiCAN board: " + "; ".join("%s: %s" % (b, ",".join(gi_board.BOARDS[b]["builds"].values()))
                                                    for b in sorted(gi_board.BOARDS)))
    a = ap.parse_args(argv)
    if not os.environ.get("IDF_PATH"):
        say("refused: IDF_PATH is not set; run from a shell exported for ESP-IDF v5.4.2 "
            "(local-paths.md); nothing built")
        return REFUSED
    tree = os.path.abspath(a.tree)
    if os.path.basename(tree) != "firmware" or os.path.basename(os.path.dirname(tree)) != "gen-inhibit" \
            or not os.path.isfile(os.path.join(tree, "CMakeLists.txt")):
        say("refused: %s is not a worktree's gen-inhibit/firmware; nothing built" % tree)
        return REFUSED
    try:
        known = variants(tree)
    except ValueError as e:
        say("refused: %s; nothing built" % e)
        return REFUSED
    names = list(gi_board.named(a.bench)["builds"].values()) if a.bench else [n for n in a.builds.split(",") if n]
    bad = [n for n in names if n not in known]
    if not names or bad:
        say("refused: %s; nothing built (variants: %s)" % (
            "unknown variant %s" % ", ".join(bad) if bad else "no variant named", ", ".join(known)))
        return REFUSED
    launcher = os.path.join(os.path.dirname(tree), "vtrux_tools.py")
    root = os.path.dirname(os.path.dirname(tree))
    out = os.path.abspath(a.out)
    os.makedirs(out, exist_ok=True)
    got = [build_one(n, tree, out, launcher, root, say) for n in names]
    for rc in (REFUSED_ENV, REFUSED, FAILED):
        if rc in got:
            return rc
    return 0


if __name__ == "__main__":
    sys.exit(main())
