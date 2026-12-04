"""sha256 pins of a harness's input files and folders (toolkit item 9; the
gen-inhibit reviewer's batch of 2026-12-03, group (b) item 11, read by the
charge-interposer reviewer; gen-inhibit tester, 2026-12-04).

Moved from gen-inhibit's gi_paths.py (load_pins, sha256_file, verify,
pinned_tree, tree_digest). The pin tables stay each project's, and so do
the paths they are relative to. A pins file is JSON with a "files" object:

    {"files": {"<rel path>": "<sha256 hex>",
               "<rel folder>/": {"sha256": "<tree digest>", "exclude": [...]}}}

  sha256_file(path) -> hex
  tree_digest(path, exclude=()) -> hex
        the sha256 of the "<relpath> <sha256>" lines, one per file under
        path whose relpath (forward slashes) is not in exclude, joined by
        newlines with none at the end, in os.walk's order with names
        sorted: a folder's files, then each of its subfolders in turn.
        gen-inhibit's algorithm byte for byte, so its pins stay valid.
  load(pins_path) -> {normcase(rel): pin}
        keys compared case-folded where the file system is (Windows), so a
        path spelled in another case cannot slip past its pin.
  verify(rel, pins, root, require=False) -> the path
        root/rel, refused (PinError) when its sha256 differs from its pin.
        A file with no pin passes, unless require is true. Each file's
        hash is kept per (path, size, mtime) for the life of the process.
  verify_tree(rel, pins, root) -> the path
        root/rel, refused when its tree digest, over every file but its
        entry's exclude list, differs from its pin. A folder with no pin
        is refused: a tree pin is asked for only where one is expected.

Proof by running: tests/test_pins.py.
"""

import hashlib
import json
import os


class PinError(Exception):
    pass


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def tree_digest(path, exclude=()):
    lines = []
    for dp, dns, fns in os.walk(path):
        dns.sort()
        for fn in sorted(fns):
            p = os.path.join(dp, fn)
            r = os.path.relpath(p, path).replace("\\", "/")
            if r in exclude:
                continue
            lines.append("%s %s" % (r, sha256_file(p)))
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def load(pins_path):
    with open(pins_path, encoding="utf-8") as fh:
        return {os.path.normcase(k): v for k, v in json.load(fh)["files"].items()}


_checked = {}


def verify(rel, pins, root, require=False):
    path = os.path.join(root, rel)
    want = pins.get(os.path.normcase(rel))
    if want is None:
        if require:
            raise PinError("no pin for %s" % rel)
        return path
    st = os.stat(path)
    key = (os.path.abspath(path), st.st_size, st.st_mtime_ns)
    if key not in _checked:
        _checked[key] = sha256_file(path)
    if _checked[key] != want:
        raise PinError("pinned input changed: %s has sha256 %s, its pin is %s"
                       % (rel, _checked[key], want))
    return path


def verify_tree(rel, pins, root):
    rel = rel.rstrip("/")
    path = os.path.join(root, rel)
    entry = pins.get(os.path.normcase(rel + "/"))
    if entry is None:
        raise PinError("no tree pin for %s" % rel)
    got = tree_digest(path, set(entry.get("exclude", [])))
    if got != entry["sha256"]:
        raise PinError("pinned folder changed: %s has digest %s, its pin is %s"
                       % (rel, got, entry["sha256"]))
    return path
