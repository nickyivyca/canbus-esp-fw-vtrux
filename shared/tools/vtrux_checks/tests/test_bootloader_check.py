"""B9 bootloader check (shared/boards/SPEC.md B9): each rule shown failing on a planted input
and passing on a faithful one. Runs alone:

    python -B shared/tools/vtrux_checks/tests/test_bootloader_check.py
    python -B shared/tools/vtrux_checks/tests/test_bootloader_check.py --can-fail

Each test makes a small git repository in a scratch folder, with a board's bootloader.bin
committed and tagged, and a build folder as `vtrux_build bootloader --tag` writes it
(bootloader.bin and bootloader.json, `../../README.md` "A board's bootloader").

--can-fail runs this file against edited copies of bootloader.py (MUTANTS) and passes only
if the unedited copy passes and every edited one fails. Each copy of vtrux_checks and
vtrux_build is made in the worktree's scratch/ and loaded through VTRUX_CHECKS_UNDER_TEST.
"""

import contextlib
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, TOOLS)
sys.path.insert(0, os.path.join(TOOLS, "verification"))
if os.environ.get("VTRUX_CHECKS_UNDER_TEST"):      # --can-fail: an edited copy
    sys.path.insert(0, os.environ["VTRUX_CHECKS_UNDER_TEST"])
from vtrux_checks import bootloader as BL  # noqa: E402
from vtrux_checks import cli  # noqa: E402
from vtrux_checks.tests.test_scope import scratch  # noqa: E402
import independent as I  # noqa: E402

BOARD = "b1"
TAG = "2099.01.01"
TAG2 = "2099.01.02"
# An ESP image header's first bytes (magic 0xE9), then filler: the check reads bytes only.
GOOD = bytes([0xE9, 0x03, 0x02, 0x20]) + bytes(range(256)) * 8


def sha(b):
    return hashlib.sha256(b).hexdigest()


def git(repo, *args):
    return subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@t"] + list(args),
                          check=True, capture_output=True, text=True).stdout.strip()


class Fixture:
    """A repository with shared/boards/b1/bootloader.bin committed at TAG (GOOD) and changed at
    TAG2, and a build folder for TAG."""

    def __init__(self, test):
        d = scratch(test)
        self.repo = os.path.join(d, "repo")
        self.built = os.path.join(d, "out")
        os.makedirs(os.path.join(self.repo, "shared", "boards", BOARD))
        os.makedirs(os.path.join(self.repo, "shared", "boards", "b2"))
        git(d, "init", "-q", "-b", "fixture", self.repo)
        self.put(GOOD)
        with open(os.path.join(self.repo, "shared", "boards", "b2", "board.json"), "w") as f:
            f.write("{}\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "one")
        git(self.repo, "tag", "-a", "-m", "t", TAG)
        self.commit = git(self.repo, "rev-parse", "HEAD")
        self.put(GOOD[:-1] + b"\x00")
        git(self.repo, "commit", "-q", "-am", "two")
        git(self.repo, "tag", "-a", "-m", "t", TAG2)
        self.commit2 = git(self.repo, "rev-parse", "HEAD")
        self.write(GOOD)

    def put(self, data):
        with open(os.path.join(self.repo, "shared", "boards", BOARD, "bootloader.bin"), "wb") as f:
            f.write(data)

    def record(self, data, **over):
        rec = {"board": BOARD,
               "built_from": {"commit": self.commit, "component": "shared/boards/%s" % BOARD, "tag": TAG},
               "file": os.path.join(self.built, "bootloader.bin"), "idf_version": "v5.4.2",
               "sha256": sha(data), "size": len(data), "target": "esp32c3"}
        for k, v in over.items():
            if k in ("commit", "component", "tag"):
                if v is None:
                    rec["built_from"].pop(k)
                else:
                    rec["built_from"][k] = v
            elif v is None:
                rec.pop(k)
            else:
                rec[k] = v
        return rec

    def write(self, data, rec=None, **over):
        os.makedirs(self.built, exist_ok=True)
        with open(os.path.join(self.built, "bootloader.bin"), "wb") as f:
            f.write(data)
        with open(os.path.join(self.built, "bootloader.json"), "w", encoding="utf-8") as f:
            json.dump(self.record(data, **over) if rec is None else rec, f)

    def run(self):
        """(exit code, output) of the check through the command line."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = cli.main(["bootloader", "--built", self.built, "--repo", self.repo])
        return rc, out.getvalue()


class Check(unittest.TestCase):
    def setUp(self):
        self.fx = Fixture(self)

    def fails(self, words):
        rc, out = self.fx.run()
        self.assertEqual(rc, 1, out)
        self.assertIn("FAIL B9", out)
        self.assertNotIn("PASS B9", out)
        self.assertIn(words, out)
        return out

    def test_faithful_passes(self):
        rc, out = self.fx.run()
        self.assertEqual(rc, 0, out)
        self.assertIn("PASS B9: the build is byte-identical", out)
        self.assertIn("committed  %d bytes, sha256 %s" % (len(GOOD), sha(GOOD)), out)

    def test_repo_defaults_to_the_current_folder(self):
        old = os.getcwd()
        os.chdir(self.fx.repo)
        try:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = cli.main(["bootloader", "--built", self.fx.built])
        finally:
            os.chdir(old)
        self.assertEqual(rc, 0, out.getvalue())

    def test_one_byte_differs(self):
        bad = GOOD[:100] + bytes([GOOD[100] ^ 1]) + GOOD[101:]
        self.fx.write(bad)
        out = self.fails("first difference at offset 0x64")
        self.assertIn(sha(bad), out)
        self.assertIn(sha(GOOD), out)

    def test_first_byte_differs(self):
        self.fx.write(b"\x00" + GOOD[1:])
        self.fails("first difference at offset 0x0")

    def test_last_byte_differs(self):
        self.fx.write(GOOD[:-1] + bytes([GOOD[-1] ^ 0x80]))
        self.fails("first difference at offset 0x%x" % (len(GOOD) - 1))

    def test_longer_build(self):
        self.fx.write(GOOD + b"\xff")
        self.fails("first difference at offset 0x%x" % len(GOOD))

    def test_shorter_build(self):
        self.fx.write(GOOD[:-16])
        self.fails("first difference at offset 0x%x" % (len(GOOD) - 16))

    def test_read_from_the_tags_commit_not_the_disk(self):
        # The file on disk is the build's bytes; the commit the tag names holds others.
        bad = GOOD[:-1] + b"\x07"
        self.fx.put(bad)
        self.fx.write(bad)
        self.fails("the build differs from the committed bootloader.bin")

    def test_read_from_the_tags_commit_not_head(self):
        # HEAD (TAG2) holds other bytes; the record's TAG holds GOOD.
        rc, out = self.fx.run()
        self.assertEqual(rc, 0, out)

    def test_a_later_tags_bytes_against_the_earlier_tag(self):
        self.fx.write(GOOD[:-1] + b"\x00")
        self.fails("first difference at offset 0x%x" % (len(GOOD) - 1))

    def test_tag_names_another_commit(self):
        self.fx.write(GOOD, tag=TAG2)
        self.fails("tag %s names %s, the record %s" % (TAG2, self.fx.commit2, self.fx.commit))

    def test_tag_not_in_the_repository(self):
        self.fx.write(GOOD, tag="2000.01.01")
        self.fails("tag 2000.01.01 is not in the repository")

    def test_a_folder_build_is_not_a_tags_build(self):
        rec = self.fx.record(GOOD)
        rec["built_from"] = {"folder": os.path.join(self.fx.repo, "shared", "boards", BOARD)}
        self.fx.write(GOOD, rec=rec)
        self.fails("the record names no tag: not a tag's build (B9)")

    def test_no_commit(self):
        self.fx.write(GOOD, commit=None)
        self.fails("the record names no commit")

    def test_wrong_component(self):
        self.fx.write(GOOD, component="shared/boards/b2")
        self.fails("the record's component 'shared/boards/b2' is not shared/boards/b1")

    def test_wrong_idf(self):
        self.fx.write(GOOD, idf_version="v5.4.1")
        self.fails("ESP-IDF 'v5.4.1', not v5.4.2 (B9)")

    def test_no_idf(self):
        self.fx.write(GOOD, idf_version=None)
        self.fails("ESP-IDF None, not v5.4.2 (B9)")

    def test_record_size_not_the_files(self):
        self.fx.write(GOOD, size=len(GOOD) + 1)
        self.fails("the record's size %d is not the file's %d" % (len(GOOD) + 1, len(GOOD)))

    def test_record_sha_not_the_files(self):
        self.fx.write(GOOD, sha256="0" * 64)
        self.fails("the record's sha256 '%s' is not the file's %s" % ("0" * 64, sha(GOOD)))

    def test_no_board(self):
        self.fx.write(GOOD, board=None)
        self.fails("the record names no board")

    def test_board_without_a_bootloader(self):
        self.fx.write(GOOD, board="b2", component="shared/boards/b2")
        self.fails("%s holds no shared/boards/b2/bootloader.bin" % self.fx.commit)

    def test_missing_bin(self):
        os.remove(os.path.join(self.fx.built, "bootloader.bin"))
        self.fails("FAIL B9: cannot read the build in")

    def test_missing_record(self):
        os.remove(os.path.join(self.fx.built, "bootloader.json"))
        self.fails("FAIL B9: cannot read the build in")

    def test_record_not_json(self):
        with open(os.path.join(self.fx.built, "bootloader.json"), "w") as f:
            f.write("{not json")
        self.fails("FAIL B9: cannot read the build in")

    def test_record_not_an_object(self):
        with open(os.path.join(self.fx.built, "bootloader.json"), "w") as f:
            f.write("[]")
        self.fails("is not a JSON object")

    def test_built_from_not_an_object(self):
        rec = self.fx.record(GOOD)
        rec["built_from"] = "2099.01.01"
        self.fx.write(GOOD, rec=rec)
        self.fails("the record names no tag")

    def test_built_is_required(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as e:
                cli.main(["bootloader"])
        self.assertEqual(e.exception.code, 2)


class FirstDiff(unittest.TestCase):
    def test_values(self):
        self.assertIsNone(BL.first_diff(b"abc", b"abc"))
        self.assertEqual(BL.first_diff(b"abc", b"abd"), 2)
        self.assertEqual(BL.first_diff(b"abc", b"ab"), 2)
        self.assertEqual(BL.first_diff(b"", b"a"), 0)
        self.assertEqual(BL.first_diff(b"xbc", b"abc"), 0)


# ---------- --can-fail ----------

MUTANTS = [
    ("the bytes not compared",
     '        elif c != f["data"]:\n', "        elif False:\n"),
    ("the committed file read from HEAD",
     '"%s:shared/boards/%s/%s" % (f["commit"], f["board"], BIN)', '"HEAD:shared/boards/%s/%s" % (f["board"], BIN)'),
    ("the committed file read from the disk",
     '        f["committed"] = git(repo, "cat-file", "blob", "%s:shared/boards/%s/%s" % (f["commit"], f["board"], BIN))\n',
     '        f["committed"] = open(os.path.join(repo, "shared", "boards", f["board"], BIN), "rb").read()\n'),
    ("a missing committed file passes",
     "            bad.append(\"%s holds no shared/boards/%s/%s\" % (f[\"commit\"], f[\"board\"], BIN))\n",
     "            pass\n"),
    ("a folder build accepted",
     '        bad.append("the record names no tag: not a tag\'s build (B9)")\n', "        pass\n"),
    ("the tag's commit not compared",
     '    elif f["tag_commit"] != f["commit"]:\n', "    elif False:\n"),
    ("a missing tag passes",
     '    elif f["tag_commit"] is None:\n        bad.append', '    elif False:\n        bad.append'),
    ("the component not checked",
     '    if f["board"] and f["component"] != "shared/boards/%s" % f["board"]:\n', "    if False:\n"),
    ("any ESP-IDF version passes",
     '    if f["idf"] != IDF_VERSION:\n', "    if False:\n"),
    ("the record's size not checked",
     '    if f["rec_size"] != f["size"]:\n', "    if False:\n"),
    ("the record's sha256 not checked",
     '    if f["rec_sha"] != f["sha"]:\n', "    if False:\n"),
    ("no board passes",
     '    if not f["board"]:\n        bad.append', '    if False:\n        bad.append'),
    ("no commit passes",
     '    if not f["commit"]:\n', "    if False:\n"),
    ("an unreadable build passes",
     "        return 1\n    print(\"B9 bootloader", "        return 0\n    print(\"B9 bootloader"),
    ("a failure exits 0",
     "            print(\"    %s\" % b)\n        return 1\n", "            print(\"    %s\" % b)\n        return 0\n"),
    ("a trailing extra byte not seen",
     "    return None if len(a) == len(b) else min(len(a), len(b))\n", "    return None\n"),
]


def can_fail():
    """This file run against the unedited bootloader.py and each mutant; True if the first
    passes and every mutant fails."""
    src_path = os.path.join(TOOLS, "vtrux_checks", "bootloader.py")
    with open(src_path, encoding="utf-8") as f:
        source = f.read()
    ok = True
    top = I.scratch("bootloader-canfail")           # removed at exit, pass or fail
    for i, (name, old, new) in enumerate([("control", None, None)] + MUTANTS):
        if old is not None and source.count(old) != 1:
            print("%-56s BAD MUTANT (its text occurs %d times)" % (name, source.count(old)))
            ok = False
            continue
        base = os.path.join(top, "%02d" % i)
        for pkg in ("vtrux_checks", "vtrux_build"):
            shutil.copytree(os.path.join(TOOLS, pkg), os.path.join(base, pkg),
                            ignore=shutil.ignore_patterns("__pycache__"))
        if old is not None:
            with open(os.path.join(base, "vtrux_checks", "bootloader.py"), "w", encoding="utf-8", newline="\n") as f:
                f.write(source.replace(old, new))
        env = dict(os.environ, VTRUX_CHECKS_UNDER_TEST=base, PYTHONDONTWRITEBYTECODE="1")
        r = subprocess.run([sys.executable, "-B", os.path.abspath(__file__)], env=env,
                           capture_output=True, text=True)
        last = (r.stderr.strip().splitlines() or ["(no output)"])[-1]
        good = (r.returncode == 0) if old is None else (r.returncode != 0)
        print("%-56s %s (%s)" % (name, ("passes" if good else "FAILS") if old is None else
                                 ("caught" if good else "MISSED"), last))
        if old is None and not good:
            print(r.stderr[-3000:])
        ok = ok and good
    print("can-fail: %s" % ("PASS, the control passes and all %d mutants fail" % len(MUTANTS) if ok
                            else "FAIL, see above"))
    return ok


if __name__ == "__main__":
    if sys.argv[1:] == ["--can-fail"]:
        sys.exit(0 if can_fail() else 1)
    unittest.main()
