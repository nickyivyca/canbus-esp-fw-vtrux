"""Tests of the input pins (vtrux_bench.pins), on made-up files in the run's
scratch folder. No hardware.

    python -B shared/bench/tests/test_pins.py            every test
    python -B shared/bench/tests/test_pins.py --can-fail  every test
        unmutated first (the control, which must pass, or no mutant is
        counted), then again under each of its mutants (a broken copy of
        the rule it guards), each of which must make it FAIL
    python -B shared/bench/tests/test_pins.py NAME...     some tests

Taken from gen-inhibit's test_gi_paths.py pin cases:

  test_sha256_file    a file's sha256 (a known value, and a file over the
                      1 MiB read size)
  test_tree_digest    the digest of a made-up tree equals GOLDEN, the value
                      gen-inhibit's gi_paths.tree_digest gave for the same
                      tree (gen-inhibit/main b731fa30), and the value made
                      here from its lines in os.walk order; an excluded
                      file changes nothing; a changed, added or renamed file
                      changes it
  test_load           the "files" table, its keys through os.path.normcase
                      (checked with a case-folding stand-in)
  test_verify         a file matching its pin passes and returns root/rel; a
                      changed file is refused, naming both hashes, also
                      after it passed once; a file with no pin passes, and
                      is refused with require=True; a key spelled in
                      another case meets its pin where the file system folds
                      case
  test_verify_tree    a folder matching its pin passes, with or without the
                      trailing /; a changed or added file is refused; a
                      change to an excluded file passes; a folder with no
                      pin is refused

The files are in this run's own folder (tests/_scratch.py run_dir), removed
when the process exits, pass or fail.

A mutant is a text edit of pins.py's source, executed into the module; an
edit whose text is not found exactly once is NOT APPLIED and counts as a
failure.
"""

import hashlib
import json
import os
import shutil
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from vtrux_bench import pins as P          # noqa: E402
import _scratch                            # noqa: E402

SRC = P.__file__
# gen-inhibit's gi_paths.tree_digest over make_tree()'s tree, computed with
# gen-inhibit/main b731fa30's gi_paths.py on 2026-12-04
GOLDEN = "4c7447a01f838e60a9ee23c0e355ee2789c4e591ae859f79ffc3cdc07fb152d6"
TREE = {"b.txt": b"two", "a/x.txt": b"one", "a/c/y": b"three", "z/q": b"four",
        "a/skip.bin": b"left out"}
WALK = ["b.txt", "a/skip.bin", "a/x.txt", "a/c/y", "z/q"]     # os.walk, names sorted
SCRATCH = []


def scratch():
    if not SCRATCH:
        SCRATCH.append(_scratch.run_dir("test_pins"))       # removed at exit
    return SCRATCH[0]


def fresh(name):
    d = os.path.join(scratch(), name)
    if os.path.exists(d):
        shutil.rmtree(d)
    os.makedirs(d)
    return d


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)


def make_tree(root):
    for rel, data in TREE.items():
        write(os.path.join(root, rel), data)
    return root


def h(data):
    return hashlib.sha256(data).hexdigest()


def check(ok, what):
    if not ok:
        raise AssertionError(what)


def refuses(fn, *words):
    try:
        fn()
    except P.PinError as e:
        for w in words:
            check(w in str(e), "the refusal does not name %r: %s" % (w, e))
        return
    raise AssertionError("not refused")


# ---- tests --------------------------------------------------------------

def test_sha256_file():
    d = fresh("sha")
    write(os.path.join(d, "abc"), b"abc")
    check(P.sha256_file(os.path.join(d, "abc")) ==
          "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
          "sha256 of 'abc' wrong")
    big = bytes(range(256)) * 5000                       # 1.28 MB, over one read
    write(os.path.join(d, "big"), big)
    check(P.sha256_file(os.path.join(d, "big")) == h(big), "a file over one read wrong")


def test_tree_digest():
    root = make_tree(fresh("tree"))
    lines = ["%s %s" % (r, h(TREE[r])) for r in WALK if r != "a/skip.bin"]
    by_hand = h("\n".join(lines).encode("utf-8"))
    got = P.tree_digest(root, {"a/skip.bin"})
    check(got == by_hand, "digest %s, from its lines in walk order %s" % (got, by_hand))
    check(got == GOLDEN, "digest %s, gen-inhibit's gi_paths.tree_digest gave %s"
          % (got, GOLDEN))
    write(os.path.join(root, "a/skip.bin"), b"changed")
    check(P.tree_digest(root, {"a/skip.bin"}) == got, "an excluded file changed the digest")
    check(P.tree_digest(root) != got, "an unexcluded file did not change the digest")
    write(os.path.join(root, "z/q"), b"FOUR")
    check(P.tree_digest(root, {"a/skip.bin"}) != got, "a changed file did not change it")
    write(os.path.join(root, "z/q"), b"four")
    write(os.path.join(root, "z/new"), b"")
    check(P.tree_digest(root, {"a/skip.bin"}) != got, "an added empty file did not change it")
    os.remove(os.path.join(root, "z/new"))
    os.rename(os.path.join(root, "z/q"), os.path.join(root, "z/r"))
    check(P.tree_digest(root, {"a/skip.bin"}) != got, "a renamed file did not change it")


def _pins_file(d, files):
    p = os.path.join(d, "pins.json")
    with open(p, "w", encoding="utf-8") as fh:
        json.dump({"_comment": "test", "files": files}, fh)
    return p


class Folding:
    """os.path.normcase as on Windows: lower case."""

    def __enter__(self):
        self.real = os.path.normcase
        os.path.normcase = lambda s: self.real(s).lower()

    def __exit__(self, *a):
        os.path.normcase = self.real


def test_load():
    d = fresh("load")
    p = _pins_file(d, {"Logs/A.log": "aa", "runs/x/": {"sha256": "bb", "exclude": []}})
    check(P.load(p) == {"Logs/A.log": "aa", "runs/x/": {"sha256": "bb", "exclude": []}},
          "the files table not returned as it is: %r" % P.load(p))
    with Folding():
        got = P.load(p)
    check("logs/a.log" in got, "keys not passed through os.path.normcase: %r" % got)


def test_verify():
    root = fresh("verify")
    write(os.path.join(root, "logs/a.log"), b"abc")
    pins = {"logs/a.log": h(b"abc")}
    got = P.verify("logs/a.log", pins, root)
    check(got == os.path.join(root, "logs/a.log"), "returned %r" % got)
    time.sleep(0.01)
    write(os.path.join(root, "logs/a.log"), b"abd")
    refuses(lambda: P.verify("logs/a.log", pins, root), "logs/a.log", h(b"abd"), h(b"abc"))
    write(os.path.join(root, "logs/b.log"), b"anything")
    check(P.verify("logs/b.log", pins, root) == os.path.join(root, "logs/b.log"),
          "a file with no pin did not pass")
    refuses(lambda: P.verify("logs/b.log", pins, root, require=True), "no pin", "logs/b.log")
    write(os.path.join(root, "logs/a.log"), b"abc")
    with Folding():
        folded = {os.path.normcase(k): v for k, v in pins.items()}
        write(os.path.join(root, "logs/A.log"), b"abd")
        refuses(lambda: P.verify("logs/A.log", folded, root, require=False), "logs/A.log")


def test_verify_tree():
    root = fresh("vtree")
    make_tree(os.path.join(root, "runs/r1"))
    pins = {"runs/r1/": {"sha256": GOLDEN, "exclude": ["a/skip.bin"]}}
    want = os.path.join(root, "runs/r1")
    check(P.verify_tree("runs/r1", pins, root) == want, "no trailing /: not passed")
    check(P.verify_tree("runs/r1/", pins, root) == want, "trailing /: not passed")
    write(os.path.join(root, "runs/r1/a/skip.bin"), b"changed")
    check(P.verify_tree("runs/r1", pins, root) == want, "an excluded file's change refused")
    write(os.path.join(root, "runs/r1/z/q"), b"FOUR")
    refuses(lambda: P.verify_tree("runs/r1", pins, root), "runs/r1", GOLDEN)
    write(os.path.join(root, "runs/r1/z/q"), b"four")
    write(os.path.join(root, "runs/r1/extra"), b"")
    refuses(lambda: P.verify_tree("runs/r1", pins, root), "runs/r1")
    refuses(lambda: P.verify_tree("runs/r2", pins, root), "no tree pin", "runs/r2")


TESTS = [test_sha256_file, test_tree_digest, test_load, test_verify, test_verify_tree]


# ---- mutants ------------------------------------------------------------

with open(SRC, encoding="utf-8") as _f:
    ORIGINAL = _f.read()


def _load(text):
    exec(compile(text, SRC, "exec"), P.__dict__)
    P._checked.clear()


def _edit(old, new):
    def on():
        n = ORIGINAL.count(old)
        if n != 1:
            raise RuntimeError("mutant text found %d times: %r" % (n, old[:60]))
        _load(ORIGINAL.replace(old, new))

    def off():
        _load(ORIGINAL)
    return on, off


MUTANTS = {
    "test_sha256_file": [
        ("only the first read hashed",
         _edit('        for b in iter(lambda: fh.read(1 << 20), b""):\n            h.update(b)\n',
               '        h.update(fh.read(1 << 20))\n')),
    ],
    "test_tree_digest": [
        ("folders not sorted", _edit("        dns.sort()\n", "        dns.sort(reverse=True)\n")),
        ("lines sorted", _edit('    return hashlib.sha256("\\n".join(lines)',
                               '    return hashlib.sha256("\\n".join(sorted(lines))')),
        ("exclude ignored", _edit("            if r in exclude:\n", "            if False:\n")),
        ("names only", _edit('            lines.append("%s %s" % (r, sha256_file(p)))',
                             '            lines.append(r)')),
        ("a newline at the end", _edit('"\\n".join(lines).encode("utf-8")',
                                       '("\\n".join(lines) + "\\n").encode("utf-8")')),
    ],
    "test_load": [
        ("keys not case-folded",
         _edit("        return {os.path.normcase(k): v for k, v in json.load(fh)[\"files\"].items()}",
               "        return dict(json.load(fh)[\"files\"])")),
    ],
    "test_verify": [
        ("changes pass", _edit("    if _checked[key] != want:\n", "    if False:\n")),
        ("hash kept per path only",
         _edit("    key = (os.path.abspath(path), st.st_size, st.st_mtime_ns)",
               "    key = os.path.abspath(path)")),
        ("require ignored", _edit("        if require:\n", "        if False:\n")),
        ("lookup not case-folded", _edit("    want = pins.get(os.path.normcase(rel))",
                                         "    want = pins.get(rel)")),
    ],
    "test_verify_tree": [
        ("changes pass", _edit("    if got != entry[\"sha256\"]:\n", "    if False:\n")),
        ("exclude list ignored", _edit('    got = tree_digest(path, set(entry.get("exclude", [])))',
                                       "    got = tree_digest(path)")),
        ("trailing / kept", _edit('    rel = rel.rstrip("/")\n', "")),
        ("no pin passes", _edit("    if entry is None:\n        raise PinError(\"no tree pin",
                                "    if entry is None:\n        return path\n"
                                "        raise PinError(\"no tree pin")),
    ],
}


def _run(t):
    try:
        t()
        return None
    except Exception as e:
        return "%s: %s" % (type(e).__name__, str(e)[:300])


def main(argv):
    can_fail = "--can-fail" in argv
    names = [a for a in argv if not a.startswith("--")]
    tests = [t for t in TESTS if not names or t.__name__ in names]
    bad = total = 0
    if can_fail:
        print("-- control: every test, unmutated", flush=True)
        control_failed = []
        for t in tests:
            outcome = _run(t)
            print("%s  %-18s %s" % ("ok  " if outcome is None else "FAIL", t.__name__,
                                    outcome or ""), flush=True)
            if outcome is not None:
                control_failed.append(t.__name__)
        if control_failed:
            print("\nREFUSED: the control fails (%s), so a mutant's failures would "
                  "mean nothing; no mutant is counted" % ", ".join(control_failed))
            return 1
        print("-- mutants", flush=True)
    for t in tests:
        if not can_fail:
            total += 1
            outcome = _run(t)
            print("%s  %-18s %s" % ("ok  " if outcome is None else "FAIL", t.__name__,
                                    outcome or ""))
            bad += outcome is not None
            continue
        for label, (on, off) in MUTANTS[t.__name__]:
            total += 1
            try:
                on()
            except RuntimeError as e:
                print("FAIL  %-18s %-36s NOT APPLIED: %s" % (t.__name__, label, e))
                bad += 1
                continue
            try:
                outcome = _run(t)
            finally:
                off()
            ok = outcome is not None
            print("%s  %-18s %-36s %s" % (
                "ok  " if ok else "FAIL", t.__name__, label,
                ("fails (" + outcome[:60] + ")") if ok else
                "STILL PASSES -- the test checks nothing"))
            bad += not ok
    print("\n%d of %d %s%s" % (total - bad, total, "mutants caught" if can_fail else "passed",
                              "; the control passes" if can_fail else ""))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
