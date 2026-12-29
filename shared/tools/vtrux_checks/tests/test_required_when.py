"""R29 on a required setting with conditions, "when", or with the board's own value, "value"
(shared/boards B12: the core layout of an image that starts the network). Runs alone:

    python -B shared/tools/vtrux_checks/tests/test_required_when.py
    python -B shared/tools/vtrux_checks/tests/test_required_when.py --can-fail

--can-fail runs this file against edited copies of boarddata.py and options.py (MUTANTS), in
scratch/shared-tools-verification/. It passes only if the unedited copy passes and every edited
one fails.

Real images too, given their ELFs, separated as PATH is: VTRUX_TEST_NETWORK_ELFS, images that
start the network, and VTRUX_TEST_NO_NETWORK_ELFS, images that do not.
"""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(TOOLS, "verification"))
sys.path.insert(0, HERE)
sys.path.insert(0, os.environ.get("VTRUX_CHECKS_UNDER_TEST") or TOOLS)      # --can-fail: an edited copy
import independent as I  # noqa: E402
from vtrux_checks import boarddata as D  # noqa: E402
from vtrux_checks import cli  # noqa: E402
from vtrux_checks import options as O  # noqa: E402
from test_scope import scratch  # noqa: E402
from test_switches import FUNC_GLOBAL, elf  # noqa: E402
import boardkit as K  # noqa: E402

BOARDS = os.path.join(os.path.dirname(TOOLS), "boards")
UNI = "CONFIG_FREERTOS_UNICORE"
WIFI = "CONFIG_ESP_WIFI_TASK_PINNED_TO_CORE_0"
LWIP = "CONFIG_LWIP_TCPIP_TASK_AFFINITY_CPU0"
TIMER = "CONFIG_FREERTOS_TIMER_TASK_AFFINITY_CPU0"
THREE = (WIFI, LWIP, TIMER)
TWO_CORES = {UNI: False, WIFI: True, LWIP: True, TIMER: True}


def core_settings(board):
    """The B12 entries of a real board.json, read by the reader under test."""
    return [r for r in D.read(os.path.join(BOARDS, board))["required"] if r["options"][0] in (UNI,) + THREE]


def judged(board, build, profile, network):
    """judge_required() on a real board's B12 entries. build, profile: {option: True | False}; an
    option left out is absent from the build, or not named by the profile."""
    prof = {k: (True if v else O.UNSET, "s") for k, v in profile.items()}
    return O.judge_required(core_settings(board), prof, {"build": {k[len("CONFIG_"):]: v for k, v in build.items()}},
                            "build", network)


def without(d, k):
    return {x: v for x, v in d.items() if x != k}


class RealBoards(unittest.TestCase):
    """The x2's and the wican_pro's board.json, and wican_v3's, which has one core."""

    def test_two_cores(self):
        for b in ("x2", "wican_pro"):
            self.assertEqual(judged(b, TWO_CORES, TWO_CORES, True), [], b)

    def test_no_network_is_not_asked(self):
        for b in ("x2", "wican_pro"):
            self.assertEqual(len(core_settings(b)), 4, b)
            for build in (TWO_CORES, {UNI: True}, {UNI: False, WIFI: True, LWIP: False, TIMER: False}, {}):
                self.assertEqual(judged(b, build, {}, False), [], (b, build))

    def test_a_setting_left_out_of_the_profile(self):
        for b in ("x2", "wican_pro"):
            for k in TWO_CORES:
                got = judged(b, TWO_CORES, without(TWO_CORES, k), True)
                self.assertEqual(len(got), 1, (b, k, got))
                self.assertIn("the profile does not name %s" % k, got[0])

    def test_a_setting_absent_from_the_build(self):
        for b in ("x2", "wican_pro"):
            for k in THREE:
                got = judged(b, without(TWO_CORES, k), TWO_CORES, True)
                self.assertEqual(len(got), 1, (b, k, got))
                self.assertIn("%s is not in the app's build folder's options" % k, got[0])
            got = judged(b, without(TWO_CORES, UNI), TWO_CORES, True)
            self.assertIn("%s is not in the app's build folder's options" % UNI, got[0])

    def test_a_wrong_value_in_the_build(self):
        for b in ("x2", "wican_pro"):
            for k in THREE:
                got = judged(b, dict(TWO_CORES, **{k: False}), TWO_CORES, True)
                self.assertEqual(len(got), 1, (b, k, got))
                self.assertIn("%s is false in the app's build folder, the board's spec says true" % k, got[0])

    def test_a_wrong_value_in_the_profile(self):
        for b in ("x2", "wican_pro"):
            for k in THREE:
                got = judged(b, TWO_CORES, dict(TWO_CORES, **{k: False}), True)
                self.assertEqual(len(got), 1, (b, k, got))
                self.assertIn("the profile sets %s to unset, the board's spec says true" % k, got[0])

    def test_one_core_on_the_pro(self):
        """Allowed, and the other three are not asked for."""
        self.assertEqual(judged("wican_pro", {UNI: True}, {UNI: True}, True), [])
        self.assertEqual(judged("wican_pro", dict(TWO_CORES, **{UNI: True, TIMER: False}), {UNI: True}, True), [])
        got = judged("wican_pro", {UNI: True}, {}, True)
        self.assertEqual(len(got), 1, got)
        self.assertIn("the profile does not name %s" % UNI, got[0])

    def test_one_core_on_the_x2_fails(self):
        """For a measurement only (B12), so no release image."""
        got = judged("x2", {UNI: True}, {UNI: True}, True)
        self.assertEqual(len(got), 2, got)
        self.assertIn("%s is true in the app's build folder, the board's spec says unset" % UNI, got[0])
        self.assertIn("the profile sets %s to true, the board's spec says unset" % UNI, got[1])

    def test_wican_v3_is_not_asked(self):
        """One core: its board.json is of the older form, with no condition, so no ELF is read."""
        req = D.read(os.path.join(BOARDS, "wican_v3"))["required"]
        self.assertFalse(O.asks_network(req))
        self.assertEqual([r for r in req if set(r["options"]) & (set(THREE) | {UNI})], [])
        self.assertTrue(O.asks_network(D.read(os.path.join(BOARDS, "x2"))["required"]))

    def test_network_not_known(self):
        with self.assertRaises(O.OptionsError):
            judged("x2", TWO_CORES, TWO_CORES, None)


class OlderForm(unittest.TestCase):
    """A board.json with neither key reads and judges as before, network or not."""

    def test(self):
        d = scratch(self)
        with open(os.path.join(d, D.BOARD_JSON), "w", newline="\n") as f:
            json.dump(K.data(), f)
        req = D.read(d)["required"]
        self.assertEqual(req, [{"setting": "a single option", "kind": "option", "options": ["CONFIG_REQ"]},
                               {"setting": "a choice", "kind": "choice",
                                "options": ["CONFIG_CON_A", "CONFIG_CON_B", "CONFIG_CON_C"]}])
        good = {"CONFIG_REQ": (True, "s"), "CONFIG_CON_B": (True, "s")}
        for network in (None, True, False):
            self.assertEqual(O.judge_required(req, good, {"build": K.REQ_BUILD}, "build", network), [])
            self.assertEqual(len(O.judge_required(req, {}, {"build": K.REQ_BUILD}, "build", network)), 2)


class Reader(unittest.TestCase):
    def setUp(self):
        self.d = scratch(self)

    def read(self, *required):
        with open(os.path.join(self.d, D.BOARD_JSON), "w", newline="\n") as f:
            json.dump(K.data(required=list(required)), f)
        return D.read(self.d)["required"]

    def test_reads(self):
        got = self.read({"setting": "s", "option": "CONFIG_A", "value": "unset", "when": {"network": True}},
                        {"setting": "t", "choice": ["CONFIG_B", "CONFIG_C"], "when": {"CONFIG_A": True}})
        self.assertEqual(got, [{"setting": "s", "kind": "option", "options": ["CONFIG_A"], "value": "unset",
                                "when": {"network": True}},
                               {"setting": "t", "kind": "choice", "options": ["CONFIG_B", "CONFIG_C"],
                                "when": {"CONFIG_A": True}}])

    def test_a_choice_with_a_condition(self):
        req = self.read({"setting": "t", "choice": ["CONFIG_B", "CONFIG_C"], "when": {"CONFIG_A": True}})
        self.assertEqual(O.judge_required(req, {}, {"build": {"A": False}}, "build"), [])
        self.assertNotEqual(O.judge_required(req, {}, {"build": {"A": True, "B": False, "C": False}}, "build"), [])

    def test_bad(self):
        o = {"setting": "s", "option": "CONFIG_A"}
        for what, r in (("a value on a choice", {"setting": "s", "choice": ["CONFIG_A", "CONFIG_B"], "value": True}),
                        ("a value false", dict(o, value=False)), ("a value 1", dict(o, value=1)),
                        ("a value null", dict(o, value=None)),
                        ("a when that is no object", dict(o, when="network")), ("an empty when", dict(o, when={})),
                        ("network false", dict(o, when={"network": False})),
                        ("network 1", dict(o, when={"network": 1})),
                        ("an unknown condition", dict(o, when={"wifi": True})),
                        ("a condition false", dict(o, when={"CONFIG_B": False})),
                        ("a condition of itself", dict(o, when={"CONFIG_A": True})),
                        ("an unknown key", dict(o, unless={"network": True}))):
            with self.assertRaises(D.BoardError, msg=what):
                self.read(r)


class TheImage(unittest.TestCase):
    def test_symbols(self):
        self.assertTrue(O.starts_network({"app_main", "esp_wifi_start"}))
        self.assertTrue(O.starts_network({"app_main", "httpd_start"}))
        self.assertFalse(O.starts_network({"app_main", "esp_wifi_init", "esp_wifi_start_x", "httpd_stop"}))

    def real(self, var, want):
        paths = [p for p in os.environ.get(var, "").split(os.pathsep) if p]
        if not paths:
            self.skipTest("%s not given" % var)
        for p in paths:
            with open(p, "rb") as f:
                self.assertEqual(O.starts_network(O.elf_defined_symbols(f.read())), want, os.path.basename(p))

    def test_real_network_images(self):
        self.real("VTRUX_TEST_NETWORK_ELFS", True)

    def test_real_images_with_no_network(self):
        self.real("VTRUX_TEST_NO_NETWORK_ELFS", False)


class CommandLine(unittest.TestCase):
    """The options check on a small build whose board is the real x2's board.json."""

    def setUp(self):
        self.d = scratch(self)
        self.build = os.path.join(self.d, "build")
        with open(os.path.join(BOARDS, "x2", "board.json"), encoding="utf-8") as f:
            board = json.load(f)
        K.board(self.d, board)
        self.opts = dict(K.FIXED, APP_ONLY=True, FREERTOS_HZ=1000, SECURE_FLASH_ENC_ENABLED=False,
                         FLASH_ENCRYPTION_ENABLED=False, EFUSE_VIRTUAL=False, LOG_DEFAULT_LEVEL=0, LOG_MAXIMUM_LEVEL=0,
                         BOOTLOADER_LOG_LEVEL=1)
        self.prof = {"CONFIG_FREERTOS_HZ": 1000}
        for r in board["required"]:
            if "when" in r:
                continue
            for i, o in enumerate(r.get("choice", [r.get("option")])):
                self.opts[o[len("CONFIG_"):]] = i == 0
                if i == 0:
                    self.prof[o] = True

    def write(self, rel, data):
        p = os.path.join(self.d, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data if isinstance(data, bytes) else json.dumps(data).encode())

    def run_cli(self, symbols, build, profile):
        """(exit code, the output from the first line that names R29 on). symbols: the ELF's, or None for no ELF."""
        self.write("build/project_description.json",
                   {"project_path": self.d, "app_elf": "app.elf", "build_components": ["main", ""],
                    "build_component_info": {"main": {"dir": os.path.join(self.d, "main")}}})
        self.write("build/compile_commands.json", [])
        self.write("build/config/sdkconfig.json", dict(self.opts, **{k[len("CONFIG_"):]: v for k, v in build.items()}))
        prof = dict(self.prof, **{k: True if v else O.UNSET for k, v in profile.items()})
        self.write(O.DATA_FILE, {"release_profile": {k: {"value": v, "spec": "s"} for k, v in prof.items()}})
        if symbols is not None:
            self.write("build/app.elf", elf([(s, FUNC_GLOBAL, 1) for s in symbols]))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli.main(["options", "--build", self.build])
        out = buf.getvalue()
        return rc, out[out.rindex("\n", 0, out.index("R29")) + 1:]

    def test_network_image(self):
        rc, out = self.run_cli(["app_main", "httpd_start"], TWO_CORES, TWO_CORES)
        self.assertEqual(rc, 0, out)
        self.assertIn("(its ELF defines esp_wifi_start or httpd_start): yes", out)
        self.assertIn("PASS R29", out)

    def test_network_image_that_names_nothing(self):
        rc, out = self.run_cli(["app_main", "esp_wifi_start"], TWO_CORES, {})
        self.assertEqual(rc, 1, out)
        self.assertIn("FAIL R29", out)
        for k in TWO_CORES:
            self.assertIn("the profile does not name %s" % k, out)

    def test_no_network_image(self):
        """As every x2 image is today, with ESP-IDF's defaults for the three."""
        rc, out = self.run_cli(["app_main"], {UNI: False, WIFI: True, LWIP: False, TIMER: False}, {})
        self.assertEqual(rc, 0, out)
        self.assertIn("(its ELF defines esp_wifi_start or httpd_start): no", out)
        self.assertEqual(out.count("not asked: the image starts no network"), 4, out)

    def test_no_elf(self):
        rc, out = self.run_cli(None, TWO_CORES, TWO_CORES)
        self.assertEqual(rc, 1, out)
        self.assertIn("FAIL R29", out)
        self.assertIn("whether the image starts the network is not known", out)


# ---------- --can-fail ----------

MUTANTS = [     # the file, the name, its text, the replacement
    ("options.py", "every image asked", "            if not network:\n", "            if False:\n"),
    ("options.py", "no image asked", "            if not network:\n", "            if True:\n"),
    ("options.py", "an option's condition ignored",
     '        elif not meets(want, app_opts.get(k[len("CONFIG_"):], ABSENT)):\n', "        elif False:\n"),
    ("options.py", "the build's value not judged",
     '            elif "value" in r and not meets(r["value"], got):\n', "            elif False:\n"),
    ("options.py", "the profile's value not judged",
     '            elif "value" in r and not same(profile[opts[0]][0], r["value"]):\n', "            elif False:\n"),
    ("options.py", "an unknown answer taken as no network",
     "            if network is None:\n", "            if False:\n"),
    ("options.py", "only Wi-Fi counts as the network",
     'NETWORK_SYMBOLS = ("esp_wifi_start", "httpd_start")', 'NETWORK_SYMBOLS = ("esp_wifi_start",)'),
    ("options.py", "only the HTTP server counts as the network",
     'NETWORK_SYMBOLS = ("esp_wifi_start", "httpd_start")', 'NETWORK_SYMBOLS = ("httpd_start",)'),
    ("options.py", "a name that begins alike counts",
     "    return any(s in symbols for s in NETWORK_SYMBOLS)",
     "    return any(x.startswith(s) for s in NETWORK_SYMBOLS for x in symbols)"),
    ("options.py", "an ELF read for every board",
     '    return any(boarddata.NETWORK in r.get("when", {}) for r in required)', "    return True"),
    ("options.py", "an ELF that cannot be read taken as no network",
     '            print("FAIL R29: %s, so whether the image starts the network is not known" % e)\n'
     "            return False\n", "            network = False\n"),
    ("options.py", "the command line does not pass the answer on",
     "judge_required(board[\"required\"], profile, options, app, network)",
     "judge_required(board[\"required\"], profile, options, app, False)"),
    ("boarddata.py", "the condition not read", '            s["when"] = _when(r["when"], what)\n',
     '            s["when"] = {}\n'),
    ("boarddata.py", "the value not read", '            s["value"] = _on_or_unset(r["value"], what)\n',
     "            _on_or_unset(r[\"value\"], what)\n"),
    ("boarddata.py", "a value on a choice accepted", '        if "value" in r and "option" not in r:\n',
     "        if False:\n"),
    ("boarddata.py", "any value accepted", "    if v is not True and v != UNSET:\n", "    if False:\n"),
    ("boarddata.py", "an empty condition accepted", "    if not isinstance(w, dict) or not w:\n",
     "    if not isinstance(w, dict):\n"),
    ("boarddata.py", "network false accepted", "            if v is not True:\n", "            if False:\n"),
    ("boarddata.py", "a condition of itself accepted", '            if set(opts) & set(s["when"]):\n',
     "            if False:\n"),
    ("boarddata.py", "an unknown key accepted",
     '                or set(r) - {"setting", "option", "choice", "when", "value"}:\n', "                or False:\n"),
]


def can_fail():
    """This file run against the unedited copies and each mutant; True if the first passes and
    every mutant fails."""
    ok = True
    top = I.scratch("required-when-canfail")           # removed at exit, pass or fail
    for i, (fname, name, old, new) in enumerate([(None, "control", None, None)] + MUTANTS):
        base = os.path.join(top, "%02d" % i)
        for pkg in ("vtrux_checks", "vtrux_build"):
            shutil.copytree(os.path.join(TOOLS, pkg), os.path.join(base, pkg),
                            ignore=shutil.ignore_patterns("__pycache__"))
        if fname:
            p = os.path.join(base, "vtrux_checks", fname)
            with open(p, encoding="utf-8") as f:
                source = f.read()
            if source.count(old) != 1:
                print("%-56s BAD MUTANT (its text occurs %d times)" % (name, source.count(old)))
                ok = False
                continue
            with open(p, "w", encoding="utf-8", newline="\n") as f:
                f.write(source.replace(old, new))
        env = dict(os.environ, VTRUX_CHECKS_UNDER_TEST=base, PYTHONDONTWRITEBYTECODE="1")
        r = subprocess.run([sys.executable, "-B", os.path.abspath(__file__)], env=env, capture_output=True, text=True)
        last = (r.stderr.strip().splitlines() or ["(no output)"])[-1]
        good = (r.returncode == 0) == (fname is None)
        print("%-56s %s (%s)" % (name, ("passes" if good else "FAILS") if fname is None else
                                 ("caught" if good else "MISSED"), last))
        if fname is None and not good:
            print(r.stderr[-3000:])
        ok = ok and good
    print("can-fail: %s" % ("PASS, the control passes and all %d mutants fail" % len(MUTANTS) if ok
                            else "FAIL, see above"))
    return ok


if __name__ == "__main__":
    if sys.argv[1:] == ["--can-fail"]:
        sys.exit(0 if can_fail() else 1)
    unittest.main()
