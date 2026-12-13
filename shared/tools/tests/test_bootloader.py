"""Tests of the board bootloader command (vtrux_build.bootloader,
shared/boards SPEC B8 and B9).

    python -B shared/tools/tests/test_bootloader.py
    python -B shared/tools/tests/test_bootloader.py --can-fail

idf.py is replaced by a stand-in that writes what the configure and the
bootloader build would: project_description.json, the configured sdkconfig
and bootloader.bin. Nothing is built. The --tag tests use scratch git
repositories (pinkit), so they need git.

--can-fail runs this file against edited copies of
vtrux_build/bootloader.py (MUTANTS), each a way the command could be wrong,
and passes only if the unedited copy passes and every edited one fails. The
copy is imported through VTRUX_BUILD_UNDER_TEST, the folder holding its
vtrux_build/.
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
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
CODE = os.path.dirname(HERE)
UNDER_TEST = os.environ.get("VTRUX_BUILD_UNDER_TEST")
sys.path.insert(0, CODE)
sys.path.insert(0, HERE)
if UNDER_TEST:
    # Imported before pinkit, which puts the real shared/tools first.
    sys.path.insert(0, UNDER_TEST)
    import vtrux_build                                           # noqa: F401

import pinkit                                                   # noqa: E402
import scratch                                                   # noqa: E402
from pinkit import TAG, git                                      # noqa: E402
from vtrux_build import bootloader as bl                         # noqa: E402
from vtrux_build import cli                                      # noqa: E402
from vtrux_build.release import Refused                          # noqa: E402

TOOLS = os.path.abspath(os.path.join(os.sep, "t", "espressif-5.4.2"))
IDF_ENV = {
    "IDF_PATH": os.path.abspath(os.path.join(os.sep, "t", "esp-idf-v5.4.2")),
    "IDF_TOOLS_PATH": TOOLS,
    "IDF_PYTHON_ENV_PATH": os.path.join(TOOLS, "python_env", "v"),
    "ESP_ROM_ELF_DIR": os.path.join(TOOLS, "tools", "esp-rom-elfs", "r"),
}
TABLE = "managed_components/vtrux__b1/partitions.csv"
BOARD_TEXT = (
    "# the board\n"
    'CONFIG_IDF_TARGET="esp32c3"\n'
    "CONFIG_ESPTOOLPY_FLASHSIZE_4MB=y\n"
    "CONFIG_PARTITION_TABLE_CUSTOM=y\n"
    'CONFIG_PARTITION_TABLE_CUSTOM_FILENAME="%s"\n' % TABLE)
BOOT_TEXT = (
    "# the bootloader\n"
    "\n"
    "CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE=y\n"
    "# CONFIG_SECURE_BOOT is not set\n")
CSV = "# Name, Type\nnvs, data\n"
BOARD_FILES = {"sdkconfig.board": BOARD_TEXT,
               "sdkconfig.bootloader": BOOT_TEXT,
               "partitions.csv": CSV,
               "bootloader.bin": "committed\n"}


def image(chip=5, magic=0xE9, size=64):
    head = bytes([magic, 3, 2, 0x2F]) + bytes(8) + chip.to_bytes(2, "little")
    return head + bytes(size - len(head))


def board_folder(name, files=None):
    root = scratch.fresh(name)
    folder = os.path.join(root, "b1")
    for rel, text in (files or BOARD_FILES).items():
        scratch.write(os.path.join(folder, rel), text)
    return folder


class FakeIdf:
    """Stands in for idf.py. reconfigure writes project_description.json
    with revision and the configured sdkconfig: the two defaults files'
    options, less drop, with change applied, and extra lines. bootloader
    writes bin_bytes. Each call and its environment are recorded."""

    def __init__(self, revision="v5.4.2", drop=(), change=None, extra="",
                 bin_bytes=None, rc=None):
        self.revision, self.drop, self.change = revision, drop, change or {}
        self.extra = extra
        self.bin_bytes = image() if bin_bytes is None else bin_bytes
        self.rc = rc or {}
        self.calls, self.envs = [], []

    def __call__(self, args, env):
        self.calls.append(list(args))
        self.envs.append(env)
        step = args[-1]
        if self.rc.get(step):
            return self.rc[step]
        opts = dict(a.split("=", 1) for a in args if "=" in a)
        bdir = args[args.index("-B") + 1]
        if step == "reconfigure":
            scratch.write(os.path.join(bdir, "project_description.json"),
                          json.dumps({"git_revision": self.revision}))
            lines = []
            for path in opts["SDKCONFIG_DEFAULTS"].split(";"):
                for name, value in bl.read_settings(path).items():
                    if name in self.drop:
                        continue
                    value = self.change.get(name, value)
                    lines.append("# %s is not set" % name if value is None
                                 else "%s=%s" % (name, value))
            scratch.write(opts["SDKCONFIG"],
                          "\n".join(lines) + "\n" + self.extra)
        elif step == "bootloader":
            scratch.write(os.path.join(bdir, "bootloader", "bootloader.bin"),
                          self.bin_bytes)
        return 0


def quiet(fn, *a, **kw):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*a, **kw)


class Settings(unittest.TestCase):

    def test_read_forms(self):
        p = os.path.join(scratch.fresh("bl_read"), "s")
        scratch.write(p, "# c\n\nCONFIG_A=y\n# CONFIG_B is not set\n"
                         'CONFIG_C="x y"\nCONFIG_D=\n')
        self.assertEqual(bl.read_settings(p),
                         {"CONFIG_A": "y", "CONFIG_B": None,
                          "CONFIG_C": '"x y"', "CONFIG_D": ""})

    def test_read_refuses(self):
        root = scratch.fresh("bl_readbad")
        for i, text in enumerate(("A=y\n", "CONFIG_A = y\n",
                                  " CONFIG_A=y\n",
                                  "CONFIG_A=y\nCONFIG_A=n\n",
                                  "CONFIG_A=y\n# CONFIG_A is not set\n")):
            p = os.path.join(root, "s%d" % i)
            scratch.write(p, text)
            with self.assertRaises(Refused, msg=text):
                bl.read_settings(p)
        with self.assertRaises(Refused):
            bl.read_settings(os.path.join(root, "missing"))

    def test_settings(self):
        board, boot, target, table = bl.settings(board_folder("bl_set"))
        self.assertEqual(target, "esp32c3")
        self.assertEqual(table, TABLE)
        self.assertEqual(boot["CONFIG_SECURE_BOOT"], None)
        self.assertIn("CONFIG_ESPTOOLPY_FLASHSIZE_4MB", board)

    def test_settings_refuse(self):
        cases = {
            "no_boot": dict(BOARD_FILES, **{"sdkconfig.bootloader": None}),
            "no_board": dict(BOARD_FILES, **{"sdkconfig.board": None}),
            "both": dict(BOARD_FILES, **{"sdkconfig.bootloader":
                                         BOOT_TEXT + "CONFIG_ESPTOOLPY_"
                                         "FLASHSIZE_4MB=n\n"}),
            "no_target": dict(BOARD_FILES, **{"sdkconfig.board":
                                              "CONFIG_X=y\n"}),
            "unquoted": dict(BOARD_FILES, **{"sdkconfig.board":
                                             "CONFIG_IDF_TARGET=esp32c3\n"}),
            "unknown_chip": dict(BOARD_FILES, **{"sdkconfig.board":
                                                 'CONFIG_IDF_TARGET="x"\n'}),
            "table_up": dict(BOARD_FILES, **{"sdkconfig.board": BOARD_TEXT
                                             .replace(TABLE, "../p.csv")}),
            "table_abs": dict(BOARD_FILES, **{"sdkconfig.board": BOARD_TEXT
                                              .replace(TABLE, "/p.csv")}),
            "no_table_name": dict(BOARD_FILES, **{"sdkconfig.board":
                                                  BOARD_TEXT.split(
                                                      "CONFIG_PARTITION_"
                                                      "TABLE_CUSTOM_")[0]}),
        }
        for name, files in cases.items():
            folder = board_folder("bl_s_" + name,
                                  {k: v for k, v in files.items()
                                   if v is not None})
            with self.assertRaises(Refused, msg=name):
                bl.settings(folder)


class Build(unittest.TestCase):

    def setUp(self):
        p = mock.patch.dict(os.environ, IDF_ENV)
        p.start()
        self.addCleanup(p.stop)

    def build(self, folder, out, idf, **kw):
        try:
            return quiet(bl.build, folder, out, {"folder": folder}, idf=idf,
                         **kw), None
        except Refused as e:
            return None, str(e)

    def test_builds_and_records(self):
        folder = board_folder("bl_ok")
        out = os.path.join(os.path.dirname(folder), "out")
        idf = FakeIdf()
        rec, why = self.build(folder, out, idf)
        self.assertIsNone(why)
        bdir = os.path.join(out, "build")
        common = ["--no-ccache", "-B", bdir,
                  "-D", "SDKCONFIG=%s" % os.path.join(bdir, "sdkconfig"),
                  "-D", "SDKCONFIG_DEFAULTS=%s;%s"
                  % (os.path.join(folder, "sdkconfig.board"),
                     os.path.join(folder, "sdkconfig.bootloader")),
                  "-D", "IDF_TARGET=esp32c3"]
        self.assertEqual(idf.calls, [common + ["reconfigure"],
                                     common + ["bootloader"]])
        # The project, with the partition table where the settings say.
        proj = os.path.join(out, "project")
        self.assertEqual(scratch.read(os.path.join(proj, *TABLE.split("/"))),
                         CSV.encode())
        self.assertIn(b"project.cmake",
                      scratch.read(os.path.join(proj, "CMakeLists.txt")))
        self.assertIn(b"app_main",
                      scratch.read(os.path.join(proj, "main", "main.c")))
        # The output and its record.
        self.assertEqual(scratch.read(os.path.join(out, "bootloader.bin")),
                         image())
        with open(os.path.join(out, "bootloader.json")) as f:
            self.assertEqual(json.load(f), rec)
        self.assertEqual(rec["sha256"], hashlib.sha256(image()).hexdigest())
        self.assertEqual(rec["size"], 64)
        self.assertEqual(rec["idf_version"], "v5.4.2")
        self.assertEqual(rec["board"], "b1")
        # Nothing written into the board's folder.
        self.assertEqual(sorted(os.listdir(folder)), sorted(BOARD_FILES))
        self.assertEqual(scratch.read(os.path.join(folder, "bootloader.bin")),
                         b"committed\n")

    def test_release_environment(self):
        """The build gets R24's environment: the caller's other names are
        dropped, and it has no date of its own."""
        folder = board_folder("bl_env")
        idf = FakeIdf()
        with mock.patch.dict(os.environ, {"EXTRA_CFLAGS": "-DX",
                                          "IDF_TARGET": "esp32s3"}):
            _, why = self.build(folder, os.path.join(folder, "..", "o"), idf)
        self.assertIsNone(why)
        for env in idf.envs:
            self.assertNotIn("EXTRA_CFLAGS", env)
            self.assertNotIn("IDF_TARGET", env)
            self.assertEqual(env["IDF_PATH"], IDF_ENV["IDF_PATH"])

    def test_idf_version(self):
        for rev in ("v5.4.1", "v5.4.2-dirty", "v5.4.2-3-gabc", "", None):
            folder = board_folder("bl_ver")
            idf = FakeIdf(revision=rev)
            _, why = self.build(folder, os.path.join(folder, "..", "o"), idf)
            self.assertIn("B9", why, rev)
            self.assertEqual(len(idf.calls), 1, rev)

    def test_settings_not_in_effect(self):
        cases = (
            dict(drop=("CONFIG_SECURE_BOOT",)),
            dict(drop=("CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE",)),
            dict(change={"CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE": None}),
            dict(change={"CONFIG_SECURE_BOOT": "y"}),
            dict(change={"CONFIG_ESPTOOLPY_FLASHSIZE_4MB": None}),
        )
        for kw in cases:
            folder = board_folder("bl_eff")
            idf = FakeIdf(**kw)
            _, why = self.build(folder, os.path.join(folder, "..", "o"), idf)
            self.assertIsNotNone(why, kw)
            self.assertIn("not in effect", why, kw)
            self.assertEqual(len(idf.calls), 1, kw)

    def test_other_options_in_sdkconfig_pass(self):
        folder = board_folder("bl_more")
        _, why = self.build(folder, os.path.join(folder, "..", "o"),
                            FakeIdf(extra="CONFIG_OTHER=1\n"))
        self.assertIsNone(why)

    def test_image_checked(self):
        for kw in (dict(bin_bytes=image(chip=9)),
                   dict(bin_bytes=image(magic=0xE8)),
                   dict(bin_bytes=b"\xe9\x03")):
            folder = board_folder("bl_img")
            out = os.path.join(folder, "..", "o")
            _, why = self.build(folder, out, FakeIdf(**kw))
            self.assertIsNotNone(why, kw)
            self.assertFalse(os.path.exists(os.path.join(out,
                                                         "bootloader.bin")))

    def test_idf_failures(self):
        for step in ("reconfigure", "bootloader"):
            folder = board_folder("bl_fail")
            _, why = self.build(folder, os.path.join(folder, "..", "o"),
                                FakeIdf(rc={step: 2}))
            self.assertIn("idf.py %s failed (exit 2)" % step, why)

    def test_out_folder(self):
        folder = board_folder("bl_out")
        busy = os.path.join(folder, "..", "busy")
        scratch.write(os.path.join(busy, "x"), "x")
        afile = os.path.join(folder, "..", "afile")
        scratch.write(afile, "x")
        for out in (busy, afile, os.path.join(folder, "o")):
            idf = FakeIdf()
            _, why = self.build(folder, out, idf)
            self.assertIn("--out", why)
            self.assertEqual(idf.calls, [])
        empty = os.path.join(folder, "..", "empty")
        os.makedirs(empty)
        _, why = self.build(folder, empty, FakeIdf())
        self.assertIsNone(why)

    def test_out_not_in_checkout(self):
        folder = board_folder("bl_outco")
        co = os.path.dirname(folder)
        idf = FakeIdf()
        _, why = self.build(folder, os.path.join(co, "o"), idf, checkout=co)
        self.assertIn("checkout", why)
        self.assertEqual(idf.calls, [])

    def test_r32_first(self):
        folder = board_folder("bl_r32")
        with mock.patch.dict(os.environ, {}):
            os.environ.pop("IDF_TOOLS_PATH")
            idf = FakeIdf()
            _, why = self.build(folder, os.path.join(folder, "..", "o"), idf)
        self.assertIn("R32", why)
        self.assertEqual(idf.calls, [])

    def test_missing_table_file(self):
        files = dict(BOARD_FILES)
        del files["partitions.csv"]
        folder = board_folder("bl_notable", files)
        _, why = self.build(folder, os.path.join(folder, "..", "o"),
                            FakeIdf())
        self.assertIn("partition table", why)


class FromTag(unittest.TestCase):
    """--tag: the board is built from ../shared-<tag>/ beside the worktree's
    root, checked through git before and after the build."""

    def setUp(self):
        p = mock.patch.dict(os.environ, IDF_ENV)
        p.start()
        self.addCleanup(p.stop)

    def setup_repo(self, name):
        parent = scratch.fresh(name)
        pinkit.checkout(parent, others={"shared/boards/b1": BOARD_FILES})
        wt = os.path.join(parent, "wt")
        os.makedirs(wt)
        git(wt, "init", "-q")
        co = os.path.join(parent, "shared-" + TAG)
        return wt, co, os.path.join(co, "shared", "boards", "b1")

    def run_main(self, wt, argv, idf):
        args = cli.argparse.Namespace(**dict(
            {"board": None, "tag": None, "folder": None, "out": None}, **argv))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = bl.main(args, idf=idf, where=wt)
        return rc, out.getvalue()

    def test_ok(self):
        wt, co, folder = self.setup_repo("bl_tag_ok")
        out = os.path.join(wt, "o")
        rc, text = self.run_main(wt, {"board": "b1", "tag": TAG, "out": out},
                                 FakeIdf())
        self.assertEqual(rc, 0, text)
        with open(os.path.join(out, "bootloader.json")) as f:
            rec = json.load(f)
        self.assertEqual(rec["built_from"],
                         {"tag": TAG, "commit": git(co, "rev-parse", "HEAD"),
                          "component": "shared/boards/b1"})
        self.assertIn("unchanged", text)

    def refused(self, wt, argv, *words, idf=None):
        idf = idf or FakeIdf()
        argv = dict({"board": "b1", "tag": TAG,
                     "out": os.path.join(wt, "o")}, **argv)
        rc, text = self.run_main(wt, argv, idf)
        self.assertEqual(rc, 1, text)
        for w in words:
            self.assertIn(w, text)
        return idf

    def test_changed_added_or_staged_file(self):
        wt, co, folder = self.setup_repo("bl_tag_changed")
        scratch.write(os.path.join(folder, "sdkconfig.bootloader"),
                      BOOT_TEXT + "CONFIG_X=y\n")
        idf = self.refused(wt, {}, "differ on disk")
        self.assertEqual(idf.calls, [])
        wt, co, folder = self.setup_repo("bl_tag_added")
        scratch.write(os.path.join(folder, "sdkconfig.extra"), "x\n")
        self.assertEqual(self.refused(wt, {}, "does not").calls, [])
        wt, co, folder = self.setup_repo("bl_tag_staged")
        scratch.write(os.path.join(folder, "new"), "x\n")
        git(co, "add", "shared/boards/b1/new")
        self.assertEqual(self.refused(wt, {}, "staged").calls, [])

    def test_head_not_the_tag(self):
        wt, co, folder = self.setup_repo("bl_tag_head")
        scratch.write(os.path.join(co, "other"), "x\n")
        git(co, "add", "other")
        git(co, "commit", "-qm", "later")
        self.refused(wt, {}, "the tag %s marks" % TAG)

    def test_no_tag_no_checkout_no_board(self):
        wt, co, folder = self.setup_repo("bl_tag_none")
        self.refused(wt, {"tag": "2027.01.01"}, "does not exist",
                     "worktree add --detach")
        self.refused(wt, {"tag": "abc1234"}, "commit")
        self.refused(wt, {"board": "b2"}, "has no folder shared/boards/b2")
        for bad in ("../b1", "b1/x", "", ".x"):
            self.refused(wt, {"board": bad}, "not a board's name")

    def test_changed_during_the_build(self):
        wt, co, folder = self.setup_repo("bl_tag_during")

        class Touch(FakeIdf):
            def __call__(s, args, env):
                if args[-1] == "bootloader":
                    scratch.write(os.path.join(folder, "bootloader.bin"),
                                  "changed\n")
                return FakeIdf.__call__(s, args, env)
        out = os.path.join(wt, "o")
        self.refused(wt, {"out": out}, "after the build", idf=Touch())
        self.assertFalse(os.path.exists(os.path.join(out, "bootloader.bin")))

    def test_arguments(self):
        wt, co, folder = self.setup_repo("bl_tag_args")
        self.refused(wt, {"tag": None}, "--tag")
        self.refused(wt, {"folder": folder}, "--tag")
        self.refused(wt, {"tag": None, "folder": folder}, "takes no BOARD")
        rc, text = self.run_main(wt, {"folder": folder,
                                      "out": os.path.join(wt, "f")},
                                 FakeIdf())
        self.assertEqual(rc, 0, text)
        self.assertIn("NOT FROM A TAG", text)

    def test_command_line(self):
        with mock.patch.object(bl, "main", return_value=7) as m:
            self.assertEqual(cli.main(["bootloader", "b1", "--tag", TAG,
                                       "--out", "o"]), 7)
        a = m.call_args[0][0]
        self.assertEqual((a.board, a.tag, a.folder, a.out),
                         ("b1", TAG, None, "o"))


class UnderTest(unittest.TestCase):
    def test_imported_from_the_copy(self):
        """--can-fail's copies are the code these tests run."""
        want = os.path.join(UNDER_TEST or CODE, "vtrux_build")
        self.assertEqual(os.path.dirname(os.path.realpath(bl.__file__)),
                         os.path.realpath(want))


MUTANTS = [
    ("the bootloader's file may name a board option",
     "    if both:\n", "    if False:\n"),
    ("the settings not checked after the reconfigure",
     "    check_in_effect(sdkconfig, wanted)\n", "    pass\n"),
    ("a changed value passes",
     "        elif got[name] != value:\n", "        elif False:\n"),
    ("a missing option passes",
     "        if name not in got:\n",
     "        if name not in got:\n            continue\n        if False:\n"),
    ("the IDF version not checked",
     "    check_idf(bdir, idf_version)\n", "    pass\n"),
    ("the chip id not compared",
     "    if chip != CHIP_IDS[target]:\n", "    if False:\n"),
    ("the magic not checked",
     "    if len(data) < 24 or data[0] != IMAGE_MAGIC:\n",
     "    if len(data) < 2:\n"),
    ("--out may hold files",
     "        if not os.path.isdir(out) or os.listdir(out):\n",
     "        if not os.path.isdir(out):\n"),
    ("--out may be inside the board or the checkout",
     "        if keep and _inside(out, keep):\n", "        if False:\n"),
    ("the checkout not checked after the build",
     "    if after is not None:\n        after()\n", "    pass\n"),
    ("tracked files not compared",
     "    changed = pin.tracked_differences(checkout, head, component)\n",
     "    changed = []\n"),
    ("other files allowed",
     "    extra = pin.untracked_files(checkout, head, component)\n",
     "    extra = []\n"),
    ("HEAD not compared with the tag",
     "    if rc != 0 or head != tagged:\n", "    if rc != 0:\n"),
    ("the caller's environment passed",
     "    env, passed, _ = buildenv.environment()\n",
     "    env, passed, _ = dict(os.environ), [], []\n"),
    ("any board name",
     "    if not isinstance(board, str) or not _BOARD.match(board):\n",
     "    if not isinstance(board, str):\n"),
    ("the partition table not copied",
     "        shutil.copyfile(src, dst)\n", "        pass\n"),
    ("the compiler cache not turned off",
     '    args = ["--no-ccache", "-B", bdir,\n', '    args = ["-B", bdir,\n'),
    ("a table path with .. accepted",
     'any(p in ("", ".", "..") for p in parts)', 'any(p in ("",) for p in parts)'),
    ("the bootloader's settings not passed",
     '               os.path.join(board_dir, BOOT_SETTINGS)),\n',
     '               os.path.join(board_dir, BOARD_SETTINGS)),\n'),
]


def can_fail():
    """Run this file against an unedited copy of vtrux_build and each
    mutant of bootloader.py; True if the first passes and every mutant
    fails."""
    path = os.path.join(CODE, "vtrux_build", "bootloader.py")
    with open(path, encoding="utf-8") as f:
        source = f.read()
    ok = True
    for i, (name, old, new) in enumerate([("control", None, None)]
                                         + MUTANTS):
        if old is not None and source.count(old) != 1:
            print("%-56s BAD MUTANT (its text occurs %d times)"
                  % (name, source.count(old)))
            ok = False
            continue
        base = scratch.fresh("bl_canfail_%02d" % i)
        shutil.copytree(os.path.join(CODE, "vtrux_build"),
                        os.path.join(base, "vtrux_build"),
                        ignore=shutil.ignore_patterns("__pycache__"))
        if old is not None:
            scratch.write(os.path.join(base, "vtrux_build", "bootloader.py"),
                          source.replace(old, new))
        env = dict(os.environ, VTRUX_BUILD_UNDER_TEST=base,
                   PYTHONDONTWRITEBYTECODE="1")
        r = subprocess.run([sys.executable, "-B", os.path.abspath(__file__)],
                           env=env, capture_output=True, text=True)
        last = (r.stderr.strip().splitlines() or ["(no output)"])[-1]
        good = (r.returncode == 0) if old is None else (r.returncode != 0)
        print("%-56s %s (%s)" % (name, ("passes" if good else "FAILS")
                                 if old is None else
                                 ("caught" if good else "MISSED"), last))
        if old is None and not good:
            print(r.stderr[-3000:])
        ok = ok and good
    print("can-fail: %s" % ("PASS, the control passes and all %d mutants "
                            "fail" % len(MUTANTS) if ok else "FAIL, see above"))
    return ok


if __name__ == "__main__":
    if sys.argv[1:] == ["--can-fail"]:
        sys.exit(0 if can_fail() else 1)
    unittest.main()
