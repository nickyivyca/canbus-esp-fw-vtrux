#!/usr/bin/env python3
"""Tests host_env.py and how run_spec_shim.py and mutate.py record the build's host
and compiler (2026-10-24: every host C run records `uname -n` and `gcc --version`).

    python3 -B test_host_env.py --dbc-dir <reverse-it>/projects/vtrux
    python3 -B test_host_env.py --dbc-dir ... --mutants   # each mutant must fail a check,
                                                           # the unmutated copy must pass

The pure checks run anywhere. The real-shell checks run only on Linux, where
--local is meant to run (on Windows a bare `bash` is WSL's): the identity command
in a real bash with a fake gcc on PATH and with none; run_spec_shim.py --local
with each (identity.json, the summary line, a FAIL naming the missing compiler);
mutate.py --local with no gcc (an error, exit 1, before any mutant). --dbc-dir
(or $REVERSE_IT_DIR) is for run_spec_shim.py's payload check. Gen-inhibit tester,
2026-10-24. Since 2026-11-26 the pure checks also cover mutate.py's catch rule
against its control run (verdicts(), differs()). Since 2026-12-29 also the board's
configuration, in build.sh and from run_spec_shim.py's --board (boards(); Linux only).
"""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys

def _bench_dir():
    """gen-inhibit/tools/bench in this file's worktree, found by walking up to its .git (a
    copy in scratch/ finds the same one); in a copy with no git, two folders up."""
    d = here = os.path.dirname(os.path.abspath(__file__))
    while not os.path.exists(os.path.join(d, ".git")):
        if os.path.dirname(d) == d:
            return os.path.normpath(os.path.join(here, "..", "..", "tools", "bench"))
        d = os.path.dirname(d)
    return os.path.join(d, "gen-inhibit", "tools", "bench")


sys.path.append(_bench_dir())
import gi_paths  # noqa: E402  remove_tree (AGENTS.md "Removing scratch")

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "..", ".."))
FAKE_GCC = "gcc (Fake 9.9.9-1) 9.9.9"
TOOLS = ["bash", "sh", "uname", "head", "grep", "rm", "timeout", "git", "cat", "printf", "env"]
bad = []


def check(name, ok, detail=""):
    print("  %-4s %-66s %s" % ("ok" if ok else "FAIL", name, detail))
    if not ok:
        bad.append(name)


def toolbin(root, with_gcc):
    """A PATH holding only the tools the runs need, and a fake gcc if with_gcc."""
    d = os.path.join(root, "bin_gcc" if with_gcc else "bin_nogcc")
    os.makedirs(d)
    for t in TOOLS:
        w = shutil.which(t)
        if w:
            os.symlink(w, os.path.join(d, t))
    if with_gcc:
        p = os.path.join(d, "gcc")
        with open(p, "w", encoding="utf-8", newline="\n") as fh:
            fh.write('#!/bin/sh\nif [ "$1" = "--version" ]; then echo "%s"; echo "Copyright line two"; exit 0; fi\n'
                     'exit 1\n' % FAKE_GCC)
        os.chmod(p, 0o755)
    return d


def pure(he):
    fake = lambda out: (lambda cmd, local: (0, out, ""))   # noqa: E731
    seen = []
    he.host_identity(True, lambda cmd, local: seen.append(cmd) or (0, "", ""))
    check("the identity command asks uname -n", "uname -n" in seen[0])
    check("the identity command asks gcc --version, its first line", "gcc --version" in seen[0] and "head -1" in seen[0])
    i = he.host_identity(True, fake("host=madhouse-debian\ncompiler=gcc (Debian 14.2.0-19) 14.2.0\n"))
    check("host and compiler read from the shell's answer",
          i["host"] == "madhouse-debian" and i["compiler"] == "gcc (Debian 14.2.0-19) 14.2.0", i)
    check("--local is recorded as the local shell", i["build_env"] == "local")
    check("without --local, WSL", he.host_identity(False, fake("host=x\ncompiler=y\n"))["build_env"] == "wsl")
    check("nothing missing when both are given", he.missing(i) == [])
    check("no gcc: the compiler is missing", he.missing(he.host_identity(True, fake("host=h\ncompiler=\n"))) == ["compiler"])
    check("no answer: both are missing", he.missing(he.host_identity(True, fake(""))) == ["host", "compiler"])
    check("the summary line of a WSL build says self-check",
          "self-check only" in he.describe({"host": "h", "compiler": "c", "build_env": "wsl"}))
    check("the summary line of a local build does not",
          "self-check" not in he.describe({"host": "h", "compiler": "c", "build_env": "local"}))
    d = he.describe({"host": "", "compiler": "", "build_env": "local"})
    check("a missing value reads NOT RECORDED", d.count("NOT RECORDED") == 2, d)
    d = he.describe(i)
    check("the summary line names host and compiler", "madhouse-debian" in d and "14.2.0" in d, d)


def shared(folder, tmp):
    """run_spec_shim.py's record of the shared checkout build.sh compiles from (port step
    1b, 2026-10-31): found as build.sh finds it, every built file's md5, the pinned tag;
    and a checkout that is not there gives no md5 (main() then FAILs: real())."""
    sys.path.insert(0, folder)
    sys.modules.pop("run_spec_shim", None)
    old = os.environ.get("WICANDIR")
    try:
        import run_spec_shim as rs
        i = rs.shared_identity("wican_v3")
        check("shared: the checkout is found", bool(i["shared_dir"]) and os.path.isdir(i["shared_dir"]),
              i["shared_dir"][-40:])
        for board, chip, other in (("wican_v3", "esp32c3", "esp32s3"), ("wican_pro", "esp32s3", "esp32c3")):
            i = rs.shared_identity(board)
            check("shared: every file build.sh compiles from it has an md5, %s" % board,
                  len(i["shared_md5"]) == 6 and None not in i["shared_md5"].values(), i["shared_md5"])
            check("shared: %s's register file is recorded, and not the other's" % board,
                  any(chip in f for f in i["shared_md5"]) and not any(other in f for f in i["shared_md5"]), i["shared_md5"])
        check("shared: the twai_port host fake is among them", bool(i["shared_md5"].get("shared/twai_port/test/twai_fake.c")))
        check("shared: the tag the project pins is recorded", bool(i["shared_tag"]), i["shared_tag"])
        os.environ["WICANDIR"] = os.path.join(tmp, "no_checkout", "wican")
        i = rs.shared_identity("wican_v3")
        check("shared: no checkout there, no md5", list(i["shared_md5"].values()) == [None] * 6, i["shared_md5"])
    finally:
        if old is None:
            os.environ.pop("WICANDIR", None)
        else:
            os.environ["WICANDIR"] = old
        sys.path.remove(folder)
        sys.modules.pop("run_spec_shim", None)
        sys.modules.pop("wican_ref", None)


def boards(folder, dbc, tmp):
    """The board's configuration (spec 12.4 "Per board", 2026-12-29). build.sh, with a compiler
    that only writes down its arguments: each board's register file and core setting, and any
    other name refused. run_spec_shim.py, with the build shell faked: --board reaches every
    build.sh it starts, and the record and the summary name the board."""
    log = os.path.join(tmp, "cc.log")
    cc = os.path.join(tmp, "logcc")
    with open(cc, "w", encoding="utf-8", newline="\n") as fh:
        fh.write('#!/bin/sh\necho "$@" > "%s"\n' % log)
    os.chmod(cc, 0o755)
    for board, chip, other, two in ((None, "esp32c3", "esp32s3", False), ("wican_v3", "esp32c3", "esp32s3", False),
                                    ("wican_pro", "esp32s3", "esp32c3", True), ("x2", None, None, None)):
        if os.path.exists(log):
            os.remove(log)
        env = dict(os.environ, CC=cc, PYTHON=sys.executable)
        env.pop("SPEC_BOARD", None)
        if board:
            env["SPEC_BOARD"] = board
        r = subprocess.run(["bash", "build.sh", os.path.join(tmp, "none")], cwd=folder, env=env,
                           capture_output=True, text=True, timeout=300)
        said = open(log, encoding="utf-8").read() if os.path.exists(log) else ""
        if chip is None:
            check("build.sh: a board it does not know is refused, and nothing is compiled",
                  r.returncode == 2 and "SPEC_BOARD is 'x2'" in r.stderr and not said, (r.returncode, r.stderr[-200:]))
            continue
        check("build.sh, SPEC_BOARD %s: the %s register file only, %s" % (board or "not set", chip, "two cores" if two else "one core"),
              r.returncode == 0 and "twai_port_ll_%s.c" % chip in said and other not in said
              and ("-DSHIM_TWO_CORES=1" in said) == two, (r.returncode, r.stderr[-200:], said[-300:]))
        check("build.sh, SPEC_BOARD %s: page_copy.c in state_copy.c's place" % (board or "not set"),
              "gen_inhibit_shim/page_copy.c" in said and "state_copy.c" not in said, said[-300:])

    sys.path.insert(0, folder)
    sys.modules.pop("run_spec_shim", None)
    old = sys.argv
    try:
        import run_spec_shim as rs
        for args, want in (([], "wican_v3"), (["--board", "wican_pro"], "wican_pro")):
            cmds = []
            real_sh = rs.host_env.sh
            rs.host_env.sh = lambda cmd, local, timeout=None: cmds.append(cmd) or (0, "", "")
            out = os.path.join(tmp, "board_" + want)
            sys.argv = ["run_spec_shim.py", "--local", "--out", out, "--dbc-dir", dbc] + args
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    rs.main()
            finally:
                rs.host_env.sh = real_sh
            built = [c for c in cmds if "build.sh" in c]
            check("run_spec_shim, board %s: every build.sh gets it" % want,
                  len(built) > 10 and all(c.startswith("export SPEC_BOARD=%s; " % want) for c in built),
                  [c[:60] for c in built if not c.startswith("export SPEC_BOARD=%s; " % want)] or len(built))
            with open(os.path.join(out, "identity.json"), encoding="utf-8") as fh:
                board = json.load(fh).get("board")
            with open(os.path.join(out, "summary.txt"), encoding="utf-8") as fh:
                summ = fh.read().splitlines()
            check("run_spec_shim, board %s: in the record and the summary" % want,
                  board == want and "board: %s's configuration" % want in summ, (board, summ[:3]))
    finally:
        sys.argv = old
        sys.path.remove(folder)
        sys.modules.pop("run_spec_shim", None)


def real(he, folder, dbc, tmp):
    env_gcc = dict(os.environ, PATH=toolbin(tmp, True))
    env_none = dict(os.environ, PATH=toolbin(tmp, False))
    node = os.uname().nodename

    def ident(env):
        old = os.environ["PATH"]
        os.environ["PATH"] = env["PATH"]
        try:
            return he.host_identity(True)
        finally:
            os.environ["PATH"] = old
    i = ident(env_gcc)
    check("real bash, fake gcc: host is this machine's", i["host"] == node, i)
    check("real bash, fake gcc: the compiler is its first line only", i["compiler"] == FAKE_GCC, i)
    i = ident(env_none)
    check("real bash, no gcc: the compiler is missing", he.missing(i) == ["compiler"], i)

    for label, env, want in (("fake gcc", env_gcc, FAKE_GCC), ("no gcc", env_none, "")):
        out = os.path.join(tmp, "run_" + label.replace(" ", "_"))
        r = subprocess.run([sys.executable, "-B", os.path.join(folder, "run_spec_shim.py"), "--local", "--out", out,
                            "--dbc-dir", dbc], env=env, capture_output=True, text=True, timeout=600)
        try:
            idj = json.load(open(os.path.join(out, "identity.json")))
            summ = open(os.path.join(out, "summary.txt"), encoding="utf-8").read()
        except (OSError, ValueError) as e:
            check("run_spec_shim, %s: wrote identity.json and summary.txt" % label, False, repr(e)[:80])
            continue
        check("run_spec_shim, %s: identity.json has this host" % label, idj.get("host") == node, idj.get("host"))
        check("run_spec_shim, %s: identity.json has the compiler" % label, idj.get("compiler") == want,
              idj.get("compiler"))
        check("run_spec_shim, %s: identity.json says local" % label, idj.get("build_env") == "local")
        line = he.describe({"host": node, "compiler": want, "build_env": "local"})
        check("run_spec_shim, %s: the summary carries the host line" % label, line in summ.splitlines())
        named = any("not recorded: compiler" in f for f in idj.get("fails", []))
        check("run_spec_shim, %s: %s" % (label, "a FAIL names the missing compiler" if not want
                                         else "no FAIL about the record"), named == (not want), idj.get("fails"))
        check("run_spec_shim, %s: not exit 0 (the fake builds nothing)" % label, r.returncode != 0, r.returncode)

    out = os.path.join(tmp, "run_no_shared")
    subprocess.run([sys.executable, "-B", os.path.join(folder, "run_spec_shim.py"), "--local", "--out", out,
                    "--dbc-dir", dbc], env=dict(env_gcc, WICANDIR=os.path.join(tmp, "no_checkout", "wican")),
                   capture_output=True, text=True, timeout=600)
    try:
        fails = json.load(open(os.path.join(out, "identity.json"))).get("fails", [])
    except (OSError, ValueError) as e:
        fails = [repr(e)[:80]]
    check("run_spec_shim, no shared checkout: a FAIL names it", any("shared checkout" in f for f in fails), fails)

    r = subprocess.run([sys.executable, "-B", os.path.join(folder, "mutate.py"), "--local", "--only", "1"],
                       env=env_none, capture_output=True, text=True, timeout=300)
    lines = r.stdout.splitlines()
    check("mutate, no gcc: the second line is the host line",
          len(lines) > 1 and lines[1] == he.describe({"host": node, "compiler": "", "build_env": "local"}), lines[1:2])
    check("mutate, no gcc: an error naming the compiler, exit 1, no mutant run",
          r.returncode == 1 and "ERROR    not recorded: compiler" in r.stdout and " m1 " not in r.stdout,
          (r.returncode, r.stdout[-120:]))


def mutate_rule(mu):
    """mutate.py's catch rule against its control (2026-11-26): a layer or case mutant is caught
    only by a verdict that differs from the unmutated build's."""
    out = ("RESULT a R1 PASS x\nRESULT a layer PASS y\nRESULT a layer VOID z\nRESULT b W1 NOT-AS-SPECIFIED w\n"
           "noise\nSUMMARY a 2 PASS\n")
    v = mu.verdicts(out)
    check("mutate verdicts: one key per RESULT line, a repeated requirement counted",
          v == {("a", "R1", 0): "PASS", ("a", "layer", 0): "PASS", ("a", "layer", 1): "VOID",
                ("b", "W1", 0): "NOT-AS-SPECIFIED"}, v)
    check("mutate: the same verdicts as the control, failing ones too, are not a catch", mu.differs(v, v) == [])
    check("mutate: a line that failed in the control and passes now is a catch",
          len(mu.differs(v | {("b", "W1", 0): "PASS"}, v)) == 1)
    check("mutate: a line that passed in the control and fails now is a catch",
          len(mu.differs(v | {("a", "R1", 0): "VOID"}, v)) == 1)
    check("mutate: a failing line the control does not have is a catch",
          len(mu.differs(v | {("c", "W2", 0): "NOT-AS-SPECIFIED"}, v)) == 1)
    check("mutate: a passing line the control does not have is not a catch",
          mu.differs(v | {("c", "W2", 0): "PASS"}, v) == [])
    check("mutate: a control line the mutant does not print is not a catch (a crash is not a catch)",
          mu.differs({("a", "R1", 0): "PASS"}, v) == [])


def checks(folder, dbc, tmp):
    del bad[:]
    sys.path.insert(0, folder)
    sys.modules.pop("host_env", None)
    sys.modules.pop("mutate", None)
    import host_env as he
    import mutate as mu
    try:
        pure(he)
        mutate_rule(mu)
        shared(folder, tmp)
        if os.name == "nt":
            print("  ---- the real-shell checks run on Linux only (on Windows a bare bash is WSL's)")
        else:
            boards(folder, dbc, tmp)
            real(he, folder, dbc, tmp)
    finally:
        sys.path.remove(folder)
        sys.modules.pop("host_env", None)
        sys.modules.pop("mutate", None)
    return list(bad)


def copy_tree(d):
    """The project folder's layout under d (firmware/main/, the fakes, this folder), so
    run_spec_shim.py finds ../../firmware/main as it does here; returns the copy of this folder."""
    shutil.copytree(os.path.join(REPO, "firmware", "main"), os.path.join(d, "firmware", "main"))
    shutil.copytree(os.path.join(REPO, "test", "gen_inhibit_shim"), os.path.join(d, "test", "gen_inhibit_shim"))
    # run_spec_shim.py records and gaps_sched_test.c builds ../gen_inhibit_sched/fake_buf.c
    # since 2026-12-28 (spec 12.4 "The shortest truck gaps")
    shutil.copytree(os.path.join(REPO, "test", "gen_inhibit_sched"), os.path.join(d, "test", "gen_inhibit_sched"),
                    ignore=shutil.ignore_patterns("sched_test"))
    # run_spec_shim.py records and build.sh compiles ../diag_host's files since stage (b)
    # batch 2 (2026-11-23); until 2026-11-26 the copy lacked them and the control failed
    shutil.copytree(os.path.join(REPO, "test", "diag_host"), os.path.join(d, "test", "diag_host"),
                    ignore=shutil.ignore_patterns("__pycache__"))
    # diag_host.py, which build.sh runs, loads it (boards() runs build.sh itself, 2026-12-29)
    os.makedirs(os.path.join(d, "test", "build_checks"))
    shutil.copy2(os.path.join(REPO, "test", "build_checks", "board_ref.py"), os.path.join(d, "test", "build_checks"))
    shutil.copytree(HERE, os.path.join(d, "test", "gen_inhibit_spec_shim"),
                    ignore=shutil.ignore_patterns("__pycache__"))
    os.makedirs(os.path.join(d, "tmp"))
    # the copy is not beside the worktree root, so build.sh's wican_ref.py would not
    # find the pinned vtrux/wican checkout from it: give it this tree's (port step 1a)
    if "WICANDIR" not in os.environ:
        r = subprocess.run([sys.executable, os.path.join(REPO, "test", "gen_inhibit_shim", "wican_ref.py")],
                           capture_output=True, text=True)
        if r.returncode == 0:
            os.environ["WICANDIR"] = r.stdout.strip()
    return os.path.join(d, "test", "gen_inhibit_spec_shim")


MUTANTS = [
    ("host_env.py", "WSL recorded as local", '"build_env": "local" if local else "wsl"}', '"build_env": "local"}'),
    ("host_env.py", "the compiler is never missing", 'for k in ("host", "compiler")', 'for k in ("host",)'),
    ("host_env.py", "no self-check note", '"built in WSL: a self-check only, not for VERIFICATION.md"',
     '"built in the local shell"'),
    ("host_env.py", "cc asked, not gcc", '"$(gcc --version', '"$(cc --version'),
    ("run_spec_shim.py", "run_spec_shim records no host", "    ident.update(host_env.host_identity(a.local))\n", ""),
    ("run_spec_shim.py", "run_spec_shim takes a missing compiler",
     '        fails.append("not recorded: %s" % ", ".join(host_env.missing(ident)))\n', "        pass\n"),
    ("run_spec_shim.py", "the summary has no host line", "               host_env.describe(ident),\n", ""),
    ("mutate.py", "mutate runs on with no compiler", "        gi_paths.remove_tree(base)\n        return 1\n",
     "        pass\n"),
    ("run_spec_shim.py", "the shared files are not recorded", "    for f in SHARED_BUILT + [BOARDS[board]]:\n", "    for f in SHARED_BUILT[:0]:\n"),
    # the two boards (2026-12-29)
    ("run_spec_shim.py", "the board's register file is not recorded", "SHARED_BUILT + [BOARDS[board]]", "SHARED_BUILT"),
    ("run_spec_shim.py", "--board does not reach build.sh", '"export SPEC_BOARD=%s; %s" % (a.board, cmd)', "cmd"),
    ("run_spec_shim.py", "the record names no board", 'ident = {"board": a.board, ', "ident = {"),
    ("run_spec_shim.py", "the summary names no board", '               "board: %s\'s configuration" % a.board,\n', ""),
    ("build.sh", "the Pro is built with one core", "CORES=-DSHIM_TWO_CORES=1 ;;", "CORES= ;;"),
    ("build.sh", "the Pro is built with the C3's register file", "LL=twai_port_ll_esp32s3.c", "LL=twai_port_ll_esp32c3.c"),
    ("build.sh", "a board it does not know is the OBD", "    wican_v3) LL=", "    wican_v3|x2) LL="),
    ("run_spec_shim.py", "run_spec_shim takes a missing shared checkout",
     '        fails.append("the shared checkout or a file it builds is missing")\n', "        pass\n"),
    # mutate.py's catch rule against its control (2026-11-26)
    ("mutate.py", "mutate ignores the control", 'for k, v in got.items() if v != ctl.get(k, "PASS")]',
     'for k, v in got.items() if v != "PASS"]'),
    ("mutate.py", "mutate never judges a line the control lacks", 'for k, v in got.items() if v != ctl.get(k, "PASS")]',
     'for k, v in got.items() if v != ctl.get(k, v)]'),
    ("mutate.py", "mutate keeps one line per requirement", "            n = seen.get((p[1], p[2]), 0)\n",
     "            n = 0\n"),
]
# Not a mutant: gcc --version without head -1. Its later lines hold no "=", and only
# key=value lines are read, so the record comes out the same (equivalent).
# The run_spec_shim and mutate mutants are caught only by the real-shell checks, so
# --mutants counts on Linux (madhouse-debian) only.


def main():
    dbc = None
    if "--dbc-dir" in sys.argv:
        dbc = sys.argv[sys.argv.index("--dbc-dir") + 1]
    elif os.environ.get("REVERSE_IT_DIR"):
        dbc = os.path.join(os.environ["REVERSE_IT_DIR"], "projects", "vtrux")
    if os.name != "nt" and not (dbc and os.path.exists(os.path.join(dbc, "epri-pt-bus.dbc"))):
        print("REFUSED: give --dbc-dir <reverse-it>/projects/vtrux (run_spec_shim.py's payload check needs the DBCs)")
        return 2
    sys.path.insert(0, HERE)
    import host_env
    base = host_env.scratch_dir("test_host_env")
    try:
        if "--mutants" not in sys.argv[1:]:
            os.makedirs(os.path.join(base, "t"))
            got = checks(HERE, dbc, os.path.join(base, "t"))
            print("\n%s" % ("all ok" if not got else "%d FAIL: %s" % (len(got), "; ".join(got))))
            return 1 if got else 0
        print("--- control: the unmutated copy")
        got = checks(copy_tree(os.path.join(base, "control")), dbc, os.path.join(base, "control", "tmp"))
        control_ok = not got
        print("%s control  (%d failing check(s)%s)" % ("PASS    " if control_ok else "FAILED  ", len(got),
                                                    ("; " + got[0]) if got else ""))
        if not control_ok:
            print("\nno mutant run: a kill means nothing when the unmutated copy fails too")
            return 1
        killed = errors = 0
        for n, (f, name, old, new) in enumerate(MUTANTS, 1):
            src = open(os.path.join(HERE, f), encoding="utf-8", newline="").read()
            if src.count(old) != 1:
                print("ERROR    m%d %s: edit matched %d times" % (n, name, src.count(old)))
                errors += 1
                continue
            d = os.path.join(base, "m%d" % n)
            folder = copy_tree(d)
            open(os.path.join(folder, f), "w", encoding="utf-8", newline="").write(src.replace(old, new))
            print("--- m%d %s" % (n, name))
            got = checks(folder, dbc, os.path.join(d, "tmp"))
            killed += bool(got)
            print("%s m%d %s  (%d failing check(s)%s)" % ("KILLED  " if got else "SURVIVED", n, name, len(got),
                                                        ("; " + got[0]) if got else ""))
        print("\n%d of %d killed by a check, %d errors; the control %s"
              % (killed, len(MUTANTS), errors, "passes" if control_ok else "DOES NOT PASS"))
        return 0 if killed == len(MUTANTS) and not errors and control_ok else 1
    finally:
        gi_paths.remove_tree(base)


if __name__ == "__main__":
    sys.exit(main())
