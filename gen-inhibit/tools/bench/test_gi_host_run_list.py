#!/usr/bin/env python3
"""Test gi_host_run.sh's sync list: what it copies to the run's copy must be enough to run.

The copy (~/gi_host until 2026-12-17; since then the run's own, under the worktree's
scratch/gen-inhibit-host/) has no git, so a file outside the list is simply not there, and a tool that
imports it fails on the remote, or runs on a stale copy left by hand. project_dir.py was
outside it until 2026-10-26, so from_capture.py and replay_stimulus_delta.py could not
run there and its replay files went stale.

  1. The list (the `tar --mode=u+w -C "$FW" -czf -` block) is found and names more than 20 paths.
  2. Every path it names exists in this tree.
  3. No shipped .py imports a module of its own folder that is not shipped (imports
     anywhere in the file, inside functions too), nor one of a folder it puts on
     sys.path (check 5's form): from_capture.py reaches canre_pin.py in tools/bench/
     that way (the canre-pin step, 2026-10-26), and that folder is shipped for
     gi_diag.py, so check 5 alone passes without canre_pin.py.
  4. Controls: the real list with project_dir.py taken out must be flagged for
     from_capture.py and replay_stimulus_delta.py; a planted folder where a.py imports
     b inside a function must be flagged with b.py unlisted and pass with it listed.
  5. Every folder a shipped .py puts on sys.path as os.path.join(HERE, "..", ...) is in
     this tree and holds shipped files (port step 0d, 2026-10-26: run_tests.py reached
     gi_diag at ../../tools/gen_inhibit/bench, which a stale ~/gi_host still had, so a
     wrong path there passes on the stale copy). Control: a planted file pointing at a
     folder that is not shipped is flagged.
  6. The shared components the shim compiles (port steps 1a and 1b, 2026-10-31): the
     sync's `-C "$SHARED_ROOT"` section names shared/wican and every shared/<x> the
     shim's Makefile compiles from $(SHAREDDIR)/<x> (can_port and twai_port since 1b,
     when they replaced main/can.c), and each is in the pinned checkout wican_ref.py
     finds. The list in 1-5 is the $FW part only; it ends at the first other -C.
     Since 2026-11-23 the shim also compiles shared/diag (the implementor's fe8c58e5),
     which the sync ships from its own `-C "$DIAG_ROOT"` section (7), so check 6 reads
     both sections; it read only $SHARED_ROOT's and failed on shared/diag.
  7. Stage (b) batch 2 (2026-11-23): the sync ships the pinned shared/diag
     (`-C "$DIAG_ROOT" shared/diag`), firmware/main/gi_diag_table.c and test/diag_host/,
     which every host build of the core now compiles.
  8. The core is one file per layer (2026-12-28): the sync ships every source that
     test/diag_host/diag_host.py's CORE_C names. Check 5's glob ships the headers.

    py -3.14 -B gen-inhibit/tools/bench/test_gi_host_run_list.py
    py -3.14 -B gen-inhibit/tools/bench/test_gi_host_run_list.py --mutants

--mutants runs the test on copies of gi_host_run.sh with one edit (GI_HOST_RUN_SH names
the copy). Gen-inhibit tester, 2026-10-26 (reviewer item: the project_dir.py sync gap).
"""
import ast
import re
import os
import shutil
import subprocess
import sys
import gi_paths  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = gi_paths.project_root()      # the list is relative to $FW, the project folder (port step 0d)
SCRIPT = os.environ.get("GI_HOST_RUN_SH") or os.path.join(HERE, "gi_host_run.sh")
START = 'tar --mode=u+w -C "$FW" -czf - \\'   # --mode=u+w since 2026-11-23 (test_gi_host_run_env.py 9)
DIAG_SECTION = '-C "$DIAG_ROOT" shared/diag \\'
END = '-C "$EXPORT_PARENT"'
SHARED_START = '-C "$SHARED_ROOT"'
FAILS = []


def check(name, ok, detail=""):
    print("  %-4s %-70s %s" % ("ok" if ok else "FAIL", name, "" if ok else repr(detail)[:200]))
    if not ok:
        FAILS.append(name)


def sync_list(text):
    """The paths the sync's tar names, in order; shell variables ($MAIN_HDRS) left out."""
    lines = text.splitlines()
    try:
        i = next(n for n, l in enumerate(lines) if l.strip() == START)
    except StopIteration:
        return []
    out = []
    for l in lines[i + 1:]:
        s = l.strip()
        if s.startswith(END) or s.startswith("-C ") or not s.endswith("\\"):
            break
        s = s[:-1].strip()
        if s and not s.startswith("$"):
            out.append(s)
    return out


def shared_list(text):
    """The shared/<x> folders the sync ships: its -C "$SHARED_ROOT" section's, then its
    -C "$DIAG_ROOT" section's (shared/diag comes from diag_host.py's checkout since stage (b)
    batch 2; the shim compiles it since the implementor's fe8c58e5). [] without a
    $SHARED_ROOT section."""
    out = []
    for l in text.splitlines():
        s = l.strip()
        for start in (SHARED_START, '-C "$DIAG_ROOT"'):
            if s.startswith(start):
                out += [w for w in s[len(start):].rstrip("\\").split() if w.startswith("shared/")]
    return out if any(l.strip().startswith(SHARED_START) for l in text.splitlines()) else []


def shim_shared_needs():
    """shared/<x> for every $(SHAREDDIR)/<x> the shim's Makefile compiles, and shared/wican."""
    mk = open(os.path.join(ROOT, "test", "gen_inhibit_shim", "Makefile"), encoding="utf-8").read()
    return sorted({"shared/wican"} | {"shared/" + x for x in re.findall(r"\$\(SHAREDDIR\)/(\w+)", mk)})


def pinned_shared_root():
    """The pinned shared checkout (the folder holding shared/), as wican_ref.py finds it."""
    r = subprocess.run([sys.executable, "-B", "wican_ref.py"], cwd=os.path.join(ROOT, "test", "gen_inhibit_shim"),
                       capture_output=True, text=True)
    w = r.stdout.strip()
    return os.path.normpath(os.path.join(w, "..", "..")) if r.returncode == 0 and w else None


def shipped_files(listed, root):
    """Every file the list ships, as root-relative paths with forward slashes."""
    out = set()
    for p in listed:
        full = os.path.join(root, p)
        if os.path.isdir(full):
            for dp, dns, fns in os.walk(full):
                dns[:] = [d for d in dns if d != "__pycache__"]
                out |= {os.path.relpath(os.path.join(dp, f), root).replace("\\", "/") for f in fns}
        else:
            out.add(p)
    return out


def imported(path):
    """Top-level names of every module the file imports, anywhere in it."""
    tree = ast.parse(open(path, "rb").read(), path)
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names.add(node.module.split(".")[0])
    return names


def missing_imports(listed, root):
    """[(shipped .py, module)] for each module of the importer's own folder, or of a folder
    it puts on sys.path, that the list does not ship."""
    ship = shipped_files(listed, root)
    out = []
    for f in sorted(ship):
        if not f.endswith(".py") or not os.path.isfile(os.path.join(root, f)):
            continue
        own = os.path.dirname(f)
        folders = [own] + [os.path.normpath(os.path.join(own, *parts)).replace("\\", "/")
                           for _, parts in path_folders(os.path.join(root, f))]
        for name in sorted(imported(os.path.join(root, f))):
            for folder in folders:
                sib = (folder + "/" if folder and folder != "." else "") + name + ".py"
                if os.path.isfile(os.path.join(root, sib)) and sib not in ship:
                    out.append((f, name))
                    break
    return out


def path_folders(path):
    """[(line, folder parts)] for each sys.path.insert(_, ...os.path.join(HERE, "a", "b"...)...)
    in the file whose join arguments after HERE are all string constants."""
    out = []
    for node in ast.walk(ast.parse(open(path, "rb").read(), path)):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "insert"
                and ast.unparse(node.func.value) == "sys.path" and len(node.args) == 2):
            continue
        for j in ast.walk(node.args[1]):
            if (isinstance(j, ast.Call) and ast.unparse(j.func) == "os.path.join" and j.args
                    and ast.unparse(j.args[0]) == "HERE"
                    and all(isinstance(a, ast.Constant) and isinstance(a.value, str) for a in j.args[1:])):
                out.append((node.lineno, [a.value for a in j.args[1:]]))
    return out


def bad_path_folders(listed, root):
    """[(shipped .py, line, folder)] for each sys.path folder that is not in root or holds no shipped file."""
    ship = shipped_files(listed, root)
    out = []
    for f in sorted(ship):
        if not f.endswith(".py") or not os.path.isfile(os.path.join(root, f)):
            continue
        for line, parts in path_folders(os.path.join(root, f)):
            folder = os.path.normpath(os.path.join(os.path.dirname(f), *parts)).replace("\\", "/")
            if not os.path.isdir(os.path.join(root, folder)) or not any(s.startswith(folder + "/") for s in ship):
                out.append((f, line, folder))
    return out


def checks():
    listed = sync_list(open(SCRIPT, encoding="utf-8").read())
    check("1 the sync list is found and names more than 20 paths", len(listed) > 20, len(listed))
    absent = [p for p in listed if not os.path.exists(os.path.join(ROOT, p))]
    check("2 every path in the sync list exists in this tree", not absent, absent)
    miss = missing_imports(listed, ROOT)
    check("3 no shipped .py imports an unshipped module of its folder or of a sys.path folder", not miss, miss)
    pd = "test/gen_inhibit_host/project_dir.py"
    ctl = missing_imports([p for p in listed if p != pd], ROOT)
    check("4a control: without project_dir.py, from_capture.py and replay_stimulus_delta.py are flagged",
          {("test/gen_inhibit_host/from_capture.py", "project_dir"),
           ("test/gen_inhibit_host/replay_stimulus_delta.py", "project_dir")} <= set(ctl), ctl)
    found = sum(len(path_folders(os.path.join(ROOT, f))) for f in shipped_files(listed, ROOT)
                if f.endswith(".py") and os.path.isfile(os.path.join(ROOT, f)))
    check("5 shipped files put folders on sys.path (at least run_tests.py's gi_diag)", found >= 1, found)
    bad = bad_path_folders(listed, ROOT)
    check("5 every sys.path folder of a shipped .py is in this tree and shipped", not bad, bad)
    text = open(SCRIPT, encoding="utf-8").read()
    shared, need = shared_list(text), shim_shared_needs()
    check("6 the Makefile's shared folders are read (wican, can_port, twai_port at least)",
          {"shared/wican", "shared/can_port", "shared/twai_port"} <= set(need), need)
    check("6 the sync ships every shared folder the shim compiles", set(need) <= set(shared), (need, shared))
    proot = pinned_shared_root()
    check("6 each is in the pinned shared checkout", proot is not None
          and all(os.path.isdir(os.path.join(proot, p)) for p in shared), (proot, shared))
    # 7. Stage (b) batch 2: every host build of the core takes the pinned shared/diag
    # (test/diag_host/diag_host.py), the generated table, and the helper itself.
    listed_set = set(listed)
    check("7 the sync ships shared/diag from diag_host.py's checkout",
          any(l.strip() == DIAG_SECTION for l in text.splitlines()), DIAG_SECTION)
    check("7 the sync ships firmware/main/gi_diag_table.c and test/diag_host",
          {"firmware/main/gi_diag_table.c", "test/diag_host"} <= listed_set,
          sorted({"firmware/main/gi_diag_table.c", "test/diag_host"} - listed_set))
    # 8. The core's sources, one file per layer since 2026-12-28: diag_host.py's list.
    sys.path.insert(0, os.path.join(ROOT, "test", "diag_host"))
    import diag_host
    core = {"firmware/main/" + f for f in diag_host.CORE_C}
    check("8 the sync ships every source of the core (%d)" % len(core), len(core) > 1 and core <= listed_set,
          sorted(core - listed_set))
    base = gi_paths.scratch("test_gi_host_run_list")
    try:
        os.makedirs(os.path.join(base, "t"))
        with open(os.path.join(base, "t", "a.py"), "w") as fh:
            fh.write("import os\n\n\ndef f():\n    from b import g\n    return g\n")
        open(os.path.join(base, "t", "b.py"), "w").close()
        got = missing_imports(["t/a.py"], base)
        check("4b control: a.py importing b inside a function, b.py unlisted: flagged", got == [("t/a.py", "b")], got)
        got = missing_imports(["t/a.py", "t/b.py"], base)
        check("4c control: the same with b.py listed: not flagged", got == [], got)
        got = missing_imports(["t"], base)
        check("4d control: the same folder listed whole: not flagged", got == [], got)
        os.makedirs(os.path.join(base, "u", "lib"))
        open(os.path.join(base, "u", "lib", "m.py"), "w").close()
        with open(os.path.join(base, "t", "c.py"), "w") as fh:
            fh.write('import os, sys\nHERE = os.path.dirname(os.path.abspath(__file__))\n'
                     'sys.path.insert(0, os.path.normpath(os.path.join(HERE, "..", "u", "lib")))\n')
        got = bad_path_folders(["t/c.py"], base)
        check("5 control: a sys.path folder that is not shipped is flagged", got == [("t/c.py", 3, "u/lib")], got)
        got = bad_path_folders(["t/c.py", "u/lib"], base)
        check("5 control: the same with the folder shipped: not flagged", got == [], got)
        open(os.path.join(base, "u", "lib", "n.py"), "w").close()
        with open(os.path.join(base, "t", "e.py"), "w") as fh:
            fh.write('import os, sys\nHERE = os.path.dirname(os.path.abspath(__file__))\n'
                     'sys.path.insert(0, os.path.normpath(os.path.join(HERE, "..", "u", "lib")))\nimport n\n')
        got = missing_imports(["t/e.py", "u/lib/m.py"], base)
        check("3 control: a module of a sys.path folder, unlisted (the folder shipped for another): flagged",
              got == [("t/e.py", "n")], got)
        got = missing_imports(["t/e.py", "u/lib"], base)
        check("3 control: the same with it listed: not flagged", got == [], got)
    finally:
        gi_paths.remove_tree(base)
    return FAILS


MUTANTS = [
    ("project_dir.py dropped from the sync", "    test/gen_inhibit_host/project_dir.py \\\n", ""),
    ("a path in the sync misspelled", "    test/gen_inhibit_host/run_tests.py \\\n", "    test/gen_inhibit_host/run_test.py \\\n"),
    ("gi_diag.py and pins.json not shipped", "    tools/bench/gi_diag.py \\\n    tools/bench/pins.json \\\n", ""),
    ("canre_pin.py not shipped", "    tools/bench/canre_pin.py \\\n", ""),
    ("gi_paths.py not shipped (the sched mutate.py imports it)", "    tools/bench/gi_paths.py \\\n", ""),
    ("main/can.c back in the sync (deleted at 1b)", "    firmware/main/gen_inhibit.c \\\n",
     "    firmware/main/gen_inhibit.c \\\n    firmware/main/can.c \\\n"),
    ("twai_port not shipped", ' shared/can_port shared/twai_port shared/state_copy \\\n', ' shared/can_port shared/state_copy \\\n'),
    ("state_copy not shipped (2026-12-29)", ' shared/twai_port shared/state_copy \\\n', ' shared/twai_port \\\n'),
    ("no shared section", '    -C "$SHARED_ROOT" shared/wican shared/can_port shared/twai_port shared/state_copy \\\n', ""),
    ("shared/diag not shipped", '    -C "$DIAG_ROOT" shared/diag \\\n', ""),
    ("the generated table not shipped", "    firmware/main/gi_diag_table.c \\\n", ""),
    ("test/diag_host not shipped", "    test/diag_host \\\n", ""),
    ("a layer of the core not shipped", "    firmware/main/gi_intercept.c \\\n", ""),
]


def main():
    if "--mutants" not in sys.argv[1:]:
        got = checks()
        print("\n%s" % ("all ok" if not got else "%d FAIL: %s" % (len(got), "; ".join(got))))
        return 1 if got else 0
    base = gi_paths.scratch("test_gi_host_run_list_mutants")
    src = open(SCRIPT, encoding="utf-8", newline="").read()
    killed = errors = 0
    try:
        for n, (name, old, new) in enumerate(MUTANTS, 1):
            if src.count(old) != 1:
                print("ERROR    m%d %s: edit matched %d times" % (n, name, src.count(old)))
                errors += 1
                continue
            p = os.path.join(base, "m%d_gi_host_run.sh" % n)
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
