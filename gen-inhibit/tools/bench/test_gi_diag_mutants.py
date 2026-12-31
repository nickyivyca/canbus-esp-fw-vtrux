#!/usr/bin/env python3
"""Mutants of gi_diag.py; test_gi_diag.py must fail on each BY A CHECK. A crash is not a
kill (a FAIL whose detail starts CRASH does not count), and an edit that does not apply
is an error. Each mutant is a copy of gi_diag.py, with pins.json and gi_core_pin.py, in this run's scratch/
folder, run through GI_DIAG_DIR. Gen-inhibit tester, 2026-10-24 (toolkit item 10).

    py -3.14 -B test_gi_diag_mutants.py
"""
import os
import shutil
import subprocess
import sys
import gi_paths  # noqa: E402  scratch/ folders

HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = "gi_diag.py"
# From tag 2026.12.04.2 (batch 2026-12-03 group (b) item 12) the set and the decoder are
# vtrux_bench.decode's: the mutants of the table check, the unknown-schema refusal, the
# decoder's switches and identity check, from_git's history, run_identity's DBC check, a
# filed hash, an export's identity, the probe layout guard and decode_pages' order moved to
# shared/bench's tests/test_decode_names.py and test_decode.py. Here: what gen-inhibit gives
# the core (its table, its classes, decode_choices True, the export's core) and keeps.
MUTANTS = [
    # group (b) item 12: gen-inhibit's table and classes given to the core's SchemaSet and Decoder
    ("from_git gives no schema pages", "from_git(repo or repo_root(), path, SCHEMA_PAGES, UNVERSIONED)",
     "from_git(repo or repo_root(), path, {}, UNVERSIONED)"),
    ("from_git gives no frames outside the schema", "from_git(repo or repo_root(), path, SCHEMA_PAGES, UNVERSIONED)",
     "from_git(repo or repo_root(), path, SCHEMA_PAGES, {})"),    # None would be _build's default
    ("from_export gives no schema pages", "from_export(folder, SCHEMA_PAGES, UNVERSIONED)",
     "from_export(folder, {}, UNVERSIONED)"),
    ("from_export takes the pinned core, not the export's", "real = _classes(core((folder,)))[0]",
     "real = _classes(core())[0]"),
    ("_build called with rows alone gets no schema pages", "SCHEMA_PAGES if schema_pages is None else schema_pages,",
     "schema_pages or {},"),
    ("the set's refusals are the core's DecodeError", "    Error = DiagError\n    Unknown", "    Unknown"),
    ("an unknown schema byte is the core's UnknownSchema", "    Unknown = UnknownSchema\n", ""),
    ("a mismatch is the core's SchemaMismatch", '"Mismatch": SchemaMismatch,', '"Mismatch": D.SchemaMismatch,'),
    ("an undecodable page is the core's Undecodable", '"Undecodable": Undecodable, "decode_choices"',
     '"Undecodable": D.Undecodable, "decode_choices"'),
    ("choices left undecoded (the core's default)", '"decode_choices": True}', '"decode_choices": False}'),
    ("decode_pages through the core's own Decoder", "decoder=_classes(D)[1],", "decoder=None,"),
    ("run_identity checks another path", "run_identity(repo or repo_root(), DBC_PATH, s)",
     "run_identity(repo or repo_root(), \"gen-inhibit/diag/none.dbc\", s)"),
    ("a core with no SchemaSet is not refused", 'if not (hasattr(D, "SchemaSet") and hasattr(D, "Decoder")):',
     "if False:"),
    # batch 2026-12-03 group (b) item 6: the core from the shared/bench pin, the export's record
    ("core() never compares an export's decode.py with its record", '    if "blob" in rec and got != rec["blob"]:',
     "    if False:"),
    ("core() takes decode.py from the shared/tools pin's checkout",
     "        c = CP.check(HERE, CORE_COMPONENT)\n",
     "        c = CP.check(HERE, \"shared/tools\")\n"
     "        c[\"folder\"] = os.path.join(os.path.dirname(c[\"folder\"]), \"bench\")\n"),
    ("an export with no core record is taken",
     "            rec = json.load(fh)[\"core\"]\n        if not (isinstance(rec, dict)",
     "            rec = json.load(fh).get(\"core\") or {}\n        if False and not (isinstance(rec, dict)"),
    ("the export records no core", '"core": D.GI_CORE, "interposer"', '"core": {}, "interposer"'),
    # the engine monitor's own set (2026-12-31)
    ("the engine monitor's set is the inhibit's", "from_git(repo or repo_root(), ENGMON_DBC_PATH, ENGMON_SCHEMA_PAGES, {})",
     "from_git(repo or repo_root(), DBC_PATH, SCHEMA_PAGES, UNVERSIONED)"),
    ("the engine monitor's schema byte is another", 'ENGMON_SCHEMA_PAGES = {0x7FA: ("em_schema_ver", 0)}',
     'ENGMON_SCHEMA_PAGES = {0x7FA: ("em_mode", 1)}'),
    ("the interposer DBC's sha256 is not compared", '    if got != pin["sha256"]:', "    if False:"),
    ("an unpinned interposer read is allowed",
     '    if pin is None:\n        raise DiagError("%s has no pin',
     '    if pin is None:\n        pin = {"commit": "d83fc87", "sha256": ""}\n    if False:\n        raise DiagError("%s has no pin'),
    ("normalised traces keep the schema signals", "if k not in SCHEMA_SIGNALS)", "if True)"),
    ("normalised traces ignore RenamedFrom", "        sigs = sorted((ren.get(k, k), v) for k, v in page.items())",
     "        sigs = sorted((k, v) for k, v in page.items())"),
    ("an undecodable trace line loses its raw text", '            out.append("%s   [undecodable: %s]" % (ln, page.reason))',
     '            out.append("[undecodable: %s]" % page.reason)'),
    ("the export leaves out the identity", "export(folder, identity=identity, extra={",
     "export(folder, identity=None, extra={"),
    # port step 0d (2026-10-26): a copy with no git has its export at the project folder's root, two above tools/bench/
    ("the export looked for at the repo root", "os.path.join(project_root(), EXPORT_DIR)):",
     "os.path.join(repo_root(), EXPORT_DIR)):"),
]


def run_test(d):
    r = subprocess.run([sys.executable, "-B", os.path.join(HERE, "test_gi_diag.py")], capture_output=True, text=True,
                       env=dict(os.environ, GI_DIAG_DIR=d), cwd=HERE, timeout=900)
    fails = [l.strip() for l in r.stdout.splitlines() if l.startswith("FAIL  ")]
    crashed = "Traceback" in r.stderr
    dead = bool(fails) and not crashed and not all(" CRASH " in f for f in fails)
    return dead, crashed, fails, r.returncode


def copy(base, name, text):
    d = os.path.join(base, name)
    gi_paths.remove_tree(d)
    os.makedirs(d)
    open(os.path.join(d, TARGET), "w", encoding="utf-8", newline="").write(text)
    shutil.copy(os.path.join(HERE, "pins.json"), d)
    shutil.copy(os.path.join(HERE, "gi_core_pin.py"), d)    # core() loads it from beside gi_diag.py
    return d


def main():
    base = gi_paths.scratch("mutants-gi_diag")
    src = open(os.path.join(HERE, TARGET), encoding="utf-8", newline="").read()
    killed = errors = 0
    dead, crashed, fails, rc = run_test(copy(base, "control", src))
    control_ok = rc == 0 and not fails
    print("%s control: the unmutated copy  (exit %d, %d FAIL)%s"
          % ("PASS    " if control_ok else "FAILED  ", rc, len(fails), "".join("\n           " + f[:130] for f in fails[:3])))
    for n, (name, old, new) in enumerate(MUTANTS, 1):
        if src.count(old) != 1:
            print("ERROR    m%d %s: edit matched %d times" % (n, name, src.count(old)))
            errors += 1
            continue
        dead, crashed, fails, rc = run_test(copy(base, "m%d" % n, src.replace(old, new)))
        killed += dead
        print("%s m%d %s  (exit %d, %d FAIL%s)%s" % ("KILLED  " if dead else "SURVIVED", n, name, rc, len(fails),
                                                 ", CRASHED" if crashed else "",
                                                 "".join("\n           " + f[:130] for f in fails[:2])))
    gi_paths.remove_tree(base)
    print("\n%d of %d killed by a check, %d errors; the control %s"
          % (killed, len(MUTANTS), errors, "passes" if control_ok else "DOES NOT PASS"))
    return 0 if killed == len(MUTANTS) and not errors and control_ok else 1


if __name__ == "__main__":
    sys.exit(main())
