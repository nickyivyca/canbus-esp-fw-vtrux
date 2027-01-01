"""Implementor self-test of gen-inhibit/vtrux_tools.py, the launcher of the
pinned shared build tooling. Not evidence.

    py -3.14 -B gen-inhibit/test_vtrux_tools.py

A copy of the launcher runs in a scratch worktree, under scratch/
vtrux-tools-test/<pid>/ at this worktree's root, laid out as this repo is:
the launcher in gen-inhibit/, the pin in gen-inhibit/firmware/, the checkout
beside the worktree. No pin, a pin with no tag, a pin anywhere but
gen-inhibit/firmware/ (not read), no checkout (the refusal names the
worktree command, and no chmod), and a stand-in checkout whose cli.main() reports the arguments it
was given and exits 7: release and build get --project gen-inhibit/firmware/
unless they name one, and the other commands (check-env, image, digest) get
nothing added. The stand-in's folder must have no __pycache__ afterwards:
the launcher keeps bytecode out of the checkout. Needs git.

The paired pins (gen-inhibit reviewer, 2026-12-02 for shared/twai_port,
2026-12-03 for shared/boards/wican_v3, shared/wican and shared/diag, and the
batch of 2026-12-03, group (b) item 6, for shared/can_port, and
2026-12-04 for shared/web_ota, and the port to the WiCAN Pro, 2026-12-29,
for shared/boards/wican_pro and shared/state_copy): every
command is refused, before the checkout's code runs, if one of those
shared_pins.json tags and its manifest dependency's version differ (either
side moved alone), or either is missing; the manifest stand-in has the real
one's layout. RealPairedPins runs the check on the real files.

RealVariants (port stage (b), 2026-11-28) reads the real
gen-inhibit/firmware/vtrux_build.json with the pinned tooling itself, from
its read-only checkout, in a child run with -B: the list is the stage (b)
set, each listed variant reaches idf.py with its own options and then ninja
(both replaced by recorders, so nothing is built), and an unlisted one is
refused, naming the list (shared/tools R31). Needs the pinned checkout.

The run's folder is removed when the run ends, pass or fail, clearing
read-only flags (git's objects) and with \\\\?\\ paths on Windows; anything it
cannot remove is printed (AGENTS.md "Removing scratch").
"""

import json
import os
import shutil
import stat
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
LAUNCHER = os.path.join(HERE, "vtrux_tools.py")
SCRATCH = os.path.join(os.path.dirname(HERE), "scratch", "vtrux-tools-test",
                       str(os.getpid()))
TAG = "2026.01.01"
GIT_ENV = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
CLI = ("import json, sys\n"
       "def main(argv=None):\n"
       "    print('ARGS ' + json.dumps(sys.argv[1:] if argv is None else argv))\n"
       "    return 7\n")
# The pin entries the launcher pairs with a manifest dependency (its PAIRED).
PAIRED = (("shared/twai_port", "vtrux/twai_port"),
          ("shared/can_port", "vtrux/can_port"),
          ("shared/boards/wican_v3", "vtrux/wican_v3"),
          ("shared/boards/wican_pro", "vtrux/wican_pro"),
          ("shared/wican", "vtrux/wican"),
          ("shared/diag", "vtrux/diag"),
          ("shared/web_ota", "vtrux/web_ota"),
          ("shared/state_copy", "vtrux/state_copy"))
# The real manifest's layout: an unpaired dependency's version before the
# paired ones, a comment and git and path lines before a version, and idf
# after them.
MANIFEST = """## IDF Component Manager Manifest File
dependencies:
  # the debug log, not paired
  vtrux/debug_logs:
    git: https://example.invalid/r.git
    path: shared/debug_logs
    version: "2000.01.01"
  # the stock code
  vtrux/wican:
    git: https://example.invalid/r.git
    path: shared/wican
    version: "%(vtrux/wican)s"
  # the web server
  vtrux/web_ota:
    git: https://example.invalid/r.git
    path: shared/web_ota
    version: "%(vtrux/web_ota)s"
  # the CAN port
  vtrux/can_port:
    git: https://example.invalid/r.git
    path: shared/can_port
    version: "%(vtrux/can_port)s"
  vtrux/twai_port:
    git: https://example.invalid/r.git
    # its path
    path: shared/twai_port
    version: "%(vtrux/twai_port)s"
  vtrux/diag:
    version: "%(vtrux/diag)s"
  # the board
  vtrux/wican_v3:
    git: https://example.invalid/r.git
    path: shared/boards/wican_v3
    version: "%(vtrux/wican_v3)s"
    rules:
      - if: "target == esp32c3"
  vtrux/wican_pro:
    git: https://example.invalid/r.git
    path: shared/boards/wican_pro
    version: "%(vtrux/wican_pro)s"
    rules:
      - if: "target == esp32s3"
  vtrux/state_copy:
    version: "%(vtrux/state_copy)s"
  idf:
    version: "==5.4.2"
"""


def manifest(dep, other=None):
    """MANIFEST with every paired dependency at dep, and those in other (a
    dict of dependency to version) at theirs."""
    v = {d: dep for _p, d in PAIRED}
    v.update(other or {})
    return MANIFEST % v


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def same(a, b):
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def long_path(p):
    p = os.path.abspath(p)
    return p if os.name != "nt" or p.startswith("\\\\?\\") else "\\\\?\\" + p


def remove_tree(path):
    """Remove path, clearing read-only flags and retrying; print what is
    left and why. True if nothing is left."""
    lp = long_path(path)
    if not os.path.lexists(lp):
        return True
    errors = []

    def retry(func, p, exc):
        try:
            os.chmod(p, stat.S_IREAD | stat.S_IWRITE | stat.S_IEXEC)
            func(p)
        except OSError as e:
            errors.append("%s: %s" % (p, e))

    if sys.version_info >= (3, 12):
        shutil.rmtree(lp, onexc=retry)
    else:
        shutil.rmtree(lp, onerror=lambda f, p, x: retry(f, p, x[1]))
    if not os.path.lexists(lp):
        return True
    print("could not remove %s: %s" % (path, "; ".join(errors[:5])
                                       or "(no error reported)"))
    return False


def tearDownModule():
    if remove_tree(SCRATCH):
        parent = os.path.dirname(SCRATCH)
        try:
            os.rmdir(parent)        # only if no other run's folder is there
        except OSError:
            pass


class Launcher(unittest.TestCase):

    def setUp(self):
        name = self.id().rsplit(".", 1)[-1]
        self.d = os.path.join(SCRATCH, name)
        self.assertTrue(remove_tree(self.d))
        self.wt = os.path.join(self.d, "wt")
        self.gi = os.path.join(self.wt, "gen-inhibit")
        self.proj = os.path.join(self.gi, "firmware")
        os.makedirs(self.proj)
        shutil.copyfile(LAUNCHER, os.path.join(self.gi, "vtrux_tools.py"))
        subprocess.run(["git", "-C", self.wt, "init", "-q"], check=True,
                       env=GIT_ENV)

    def pins(self, entry, where=None, paired=TAG, dep=TAG, pin_tags=None,
             leave_out=()):
        """shared_pins.json with entry as shared/tools and, unless paired is
        None, every paired entry at the tag paired (those in pin_tags, a
        dict of entry to tag, at theirs; those in leave_out left out); and,
        unless dep is None, a manifest with every paired dependency at
        dep."""
        p = {"shared/tools": entry}
        if paired is not None:
            for name, _d in PAIRED:
                if name not in leave_out:
                    p[name] = {"tag": (pin_tags or {}).get(name, paired)}
        write(os.path.join(where or self.proj, "shared_pins.json"),
              json.dumps(p))
        if dep is not None:
            write(os.path.join(self.proj, "main", "idf_component.yml"),
                  manifest(dep))

    def stand_in(self):
        pkg = os.path.join(self.d, "shared-" + TAG, "shared", "tools",
                           "vtrux_build")
        write(os.path.join(pkg, "__init__.py"), "")
        write(os.path.join(pkg, "cli.py"), CLI)

    def run_launcher(self, *args):
        # No -B: the launcher itself must keep bytecode out of the checkout.
        # Run from the worktree's root, as the release command is.
        r = subprocess.run([sys.executable,
                            os.path.join(self.gi, "vtrux_tools.py")]
                           + list(args), capture_output=True, text=True,
                           cwd=self.wt)
        return r.returncode, r.stdout + r.stderr

    def args_seen(self, out):
        lines = [l for l in out.splitlines() if l.startswith("ARGS ")]
        self.assertEqual(len(lines), 1, out)
        return json.loads(lines[0][5:])

    def test_no_pin(self):
        rc, out = self.run_launcher("image", "x.bin")
        self.assertEqual(rc, 1)
        self.assertIn("no 'shared/tools' tag", out)

    def test_pin_without_tag(self):
        self.pins({"commit": "c" * 40})
        rc, out = self.run_launcher("image", "x.bin")
        self.assertEqual(rc, 1)
        self.assertIn("no 'shared/tools' tag", out)
        self.pins({"tag": ""})
        rc, out = self.run_launcher("image", "x.bin")
        self.assertEqual(rc, 1)
        self.assertIn("names no tag", out)

    def test_a_pin_anywhere_but_firmware_is_not_read(self):
        self.stand_in()
        for where in (self.wt, self.gi):
            self.pins({"tag": TAG}, where=where)
        rc, out = self.run_launcher("image", "x.bin")
        self.assertEqual(rc, 1)
        self.assertIn("no 'shared/tools' tag", out)
        self.assertIn(os.path.join(self.proj, "shared_pins.json"), out)

    def test_missing_checkout_names_the_command(self):
        self.pins({"tag": TAG})
        rc, out = self.run_launcher("release")
        self.assertEqual(rc, 1)
        self.assertIn(os.path.normpath(os.path.join(self.d, "shared-" + TAG)),
                      out)
        self.assertIn("worktree add --detach ../shared-%s %s" % (TAG, TAG), out)
        self.assertNotIn("chmod", out)

    def test_paired_tags_that_differ_are_refused(self):
        self.stand_in()
        for name, dep in PAIRED:
            # the pin moved alone
            self.pins({"tag": TAG}, pin_tags={name: "2026.01.02"})
            for args in (["release"], ["build", "man"], ["image", "x.bin"]):
                rc, out = self.run_launcher(*args)
                self.assertEqual(rc, 1, out)
                self.assertNotIn("ARGS ", out)
                self.assertIn("%r pin" % name, out)
                self.assertIn("'2026.01.02'", out)
                self.assertIn(dep, out)
                self.assertIn("'%s'" % TAG, out)
                self.assertIn("move them together", out)
            # the dependency moved alone
            self.pins({"tag": TAG})
            write(os.path.join(self.proj, "main", "idf_component.yml"),
                  manifest(TAG, {dep: "2026.01.03"}))
            rc, out = self.run_launcher("image", "x.bin")
            self.assertEqual(rc, 1, out)
            self.assertNotIn("ARGS ", out)
            self.assertIn("%r pin" % name, out)
            self.assertIn("%s in" % dep, out)
            self.assertIn("'2026.01.03'", out)

    def test_no_paired_pin_is_refused(self):
        self.stand_in()
        for name, _d in PAIRED:
            self.pins({"tag": TAG}, leave_out=(name,))
            rc, out = self.run_launcher("release")
            self.assertEqual(rc, 1, out)
            self.assertNotIn("ARGS ", out)
            self.assertIn("no %r tag" % name, out)

    def test_no_paired_dependency_is_refused(self):
        self.stand_in()
        self.pins({"tag": TAG}, dep=None)
        rc, out = self.run_launcher("release")
        self.assertEqual(rc, 1, out)
        self.assertIn("cannot read", out)
        for _n, dep in PAIRED:
            write(os.path.join(self.proj, "main", "idf_component.yml"),
                  manifest(TAG).replace("  %s:\n" % dep, "  vtrux/other:\n"))
            rc, out = self.run_launcher("release")
            self.assertEqual(rc, 1, out)
            self.assertNotIn("ARGS ", out)
            self.assertIn("no %s version" % dep, out)

    def test_runs_the_checkouts_cli(self):
        self.pins({"tag": TAG})
        self.stand_in()
        rc, out = self.run_launcher("image", "a.bin", "b.bin")
        self.assertEqual(rc, 7, out)
        self.assertEqual(self.args_seen(out), ["image", "a.bin", "b.bin"])
        found = [d for d, _, _ in os.walk(os.path.join(self.d, "shared-" + TAG))
                 if os.path.basename(d) == "__pycache__"]
        self.assertEqual(found, [])

    def test_release_gets_the_project(self):
        self.pins({"tag": TAG})
        self.stand_in()
        rc, out = self.run_launcher("release", "--jobs", "1")
        self.assertEqual(rc, 7, out)
        seen = self.args_seen(out)
        self.assertEqual(seen[:4], ["release", "--jobs", "1", "--project"])
        self.assertEqual(len(seen), 5, seen)
        self.assertTrue(same(seen[4], self.proj), seen)

    def test_release_keeps_a_named_project(self):
        self.pins({"tag": TAG})
        self.stand_in()
        for args in (["release", "--project", "elsewhere"],
                     ["release", "--project=elsewhere", "--check-only"],
                     ["release", "--proj", "elsewhere"]):
            rc, out = self.run_launcher(*args)
            self.assertEqual(rc, 7, out)
            self.assertEqual(self.args_seen(out), args)

    def test_digest_gets_nothing_added(self):
        self.pins({"tag": TAG})
        self.stand_in()
        rc, out = self.run_launcher("digest", "--project")
        self.assertEqual(rc, 7, out)
        self.assertEqual(self.args_seen(out), ["digest", "--project"])

    def test_check_env_gets_nothing_added(self):
        self.pins({"tag": TAG})
        self.stand_in()
        rc, out = self.run_launcher("check-env")
        self.assertEqual(rc, 7, out)
        self.assertEqual(self.args_seen(out), ["check-env"])

    def test_build_gets_the_project(self):
        self.pins({"tag": TAG})
        self.stand_in()
        rc, out = self.run_launcher("build", "truck", "--jobs", "1")
        self.assertEqual(rc, 7, out)
        seen = self.args_seen(out)
        self.assertEqual(seen[:5], ["build", "truck", "--jobs", "1",
                                    "--project"])
        self.assertEqual(len(seen), 6, seen)
        self.assertTrue(same(seen[5], self.proj), seen)
        rc, out = self.run_launcher("build", "truck", "--project=elsewhere")
        self.assertEqual(self.args_seen(out),
                         ["build", "truck", "--project=elsewhere"])


# Port stage (b) (gen-inhibit reviewer, 2026-11-28): the bench images, each
# with the -D options baseline_builds.py's DEFS gave it at gen-inhibit/main
# 74555175, and autoarm with the one wican_autoarm_bench.py names; from
# 2026-12-04 (gen-inhibit reviewer), the C3 images for the refusal proof of
# vtrux/twai_port's T19 and T20 switches, s3probe and forcefb; from 2026-12-09
# (gen-inhibit reviewer), fstation, the ON image for the can-fail of
# shared/wican W19's row (spec 8); from 2026-12-10 (gen-inhibit reviewer,
# user Q53), autopassive, the measurement image that boots armed in PASSIVE
# for the parked truck steps; from 2026-12-10 (gen-inhibit reviewer, user
# Q58), errtime, the measurement image that records each bus-error
# interrupt's time and error code, and errtimeap, the same image booting
# armed in PASSIVE, so the driver runs from a cold power-on; from 2026-12-13
# (gen-inhibit reviewer, user Q87 to Q91), forceinh, the force-inhibit test
# image (spec 6.5), armed by hand; from 2026-12-29 (the port to the WiCAN
# Pro), the Pro's: pro_man, pro_rt and the one-core pro_uni, and those its
# measurements and bench rows need; from 2026-12-30 (gen-inhibit reviewer,
# user Q188), pro_engmon, the first with the engine monitor module; (user
# Q199) abortarb and pro_abortarb, whose first abort of each frame waits for the
# arbitration field (vtrux/twai_port T23); and pro_engmon23, pro_engmon with the
# zero point of its torque cap at 2300 rpm; from 2026-12-31 (gen-inhibit
# reviewer, spec 12.4 "Per board", user Q166), pro_engmon_*: the Pro's test
# images with both modules, each the pro_* of that name with the module added.
VARIANTS = {
    "man": {},
    "man2": {},
    "rt": {"RESTART_GUARD_TEST": "1"},
    "rxq": {"GI_INSTRUMENT_RXQ": "1"},
    "txabort": {"TWAI_PORT_TXABORT_PROBE": "1"},
    "abortwin": {"GI_INSTRUMENT_ABORTWIN": "1"},
    "abortarb": {"TWAI_PORT_ABORT_IN_ARBITRATION": "1"},
    "errtime": {"GI_INSTRUMENT_ERRTIME": "1"},
    "flt": {"OTA_HEALTH_FAULT_INJECT": "1"},
    "autoarm": {"GEN_INHIBIT_AUTOARM": "GEN_INHIBIT_INHIBIT"},
    "autopassive": {"GEN_INHIBIT_AUTOARM": "GEN_INHIBIT_PASSIVE"},
    "errtimeap": {"GI_INSTRUMENT_ERRTIME": "1",
                  "GEN_INHIBIT_AUTOARM": "GEN_INHIBIT_PASSIVE"},
    "forceinh": {"GI_FORCE_INHIBIT": "1"},
    "fmqtt": {"WICAN_FEATURE_MQTT": "ON"},
    "felm": {"WICAN_FEATURE_ELM327": "ON"},
    "fmqttelm": {"WICAN_FEATURE_MQTT": "ON", "WICAN_FEATURE_ELM327": "ON"},
    "fautopid": {"WICAN_FEATURE_MQTT": "ON", "WICAN_FEATURE_ELM327": "ON",
                 "WICAN_FEATURE_AUTOPID": "ON"},
    "frealdash": {"WICAN_FEATURE_REALDASH": "ON"},
    "fall": {"WICAN_FEATURE_MQTT": "ON", "WICAN_FEATURE_ELM327": "ON",
             "WICAN_FEATURE_AUTOPID": "ON", "WICAN_FEATURE_REALDASH": "ON"},
    "fslcan": {"WICAN_SLCAN_COMMANDS": "ON"},
    "fstation": {"WICAN_FEATURE_STATION": "ON"},
    "s3probe": {"TWAI_PORT_S3_PROBE": "1"},
    "forcefb": {"TWAI_PORT_FORCE_FALLBACK": "1"},
    "pro_man": {"GI_BOARD": "wican_pro"},
    "pro_engmon": {"GI_BOARD": "wican_pro", "GI_ENGINE_MONITOR": "1"},
    "pro_engmon23": {"GI_BOARD": "wican_pro", "GI_ENGINE_MONITOR": "1",
                     "EM_CAP_ZERO_RPM": "2300"},
    "pro_rt": {"GI_BOARD": "wican_pro", "RESTART_GUARD_TEST": "1"},
    "pro_rxq": {"GI_BOARD": "wican_pro", "GI_INSTRUMENT_RXQ": "1"},
    "pro_errtime": {"GI_BOARD": "wican_pro", "GI_INSTRUMENT_ERRTIME": "1"},
    "pro_flt": {"GI_BOARD": "wican_pro", "OTA_HEALTH_FAULT_INJECT": "1"},
    "pro_autoarm": {"GI_BOARD": "wican_pro",
                    "GEN_INHIBIT_AUTOARM": "GEN_INHIBIT_INHIBIT"},
    "pro_forceinh": {"GI_BOARD": "wican_pro", "GI_FORCE_INHIBIT": "1"},
    "pro_abortwin": {"GI_BOARD": "wican_pro", "GI_INSTRUMENT_ABORTWIN": "1"},
    "pro_abortarb": {"GI_BOARD": "wican_pro",
                     "TWAI_PORT_ABORT_IN_ARBITRATION": "1"},
    "pro_meas": {"GI_BOARD": "wican_pro", "GI_INSTRUMENT_BENCH": "1"},
    "pro_uni": {"GI_BOARD": "wican_pro", "GI_ONE_CORE": "1"},
    "pro_uni_meas": {"GI_BOARD": "wican_pro", "GI_ONE_CORE": "1",
                     "GI_INSTRUMENT_BENCH": "1"},
    "pro_uni_rxq": {"GI_BOARD": "wican_pro", "GI_ONE_CORE": "1",
                    "GI_INSTRUMENT_RXQ": "1"},
    "pro_uni_txabort": {"GI_BOARD": "wican_pro", "GI_ONE_CORE": "1",
                        "TWAI_PORT_TXABORT_PROBE": "1"},
    "pro_engmon_rt": {"GI_BOARD": "wican_pro", "GI_ENGINE_MONITOR": "1",
                      "RESTART_GUARD_TEST": "1"},
    "pro_engmon_rxq": {"GI_BOARD": "wican_pro", "GI_ENGINE_MONITOR": "1",
                       "GI_INSTRUMENT_RXQ": "1"},
    "pro_engmon_flt": {"GI_BOARD": "wican_pro", "GI_ENGINE_MONITOR": "1",
                       "OTA_HEALTH_FAULT_INJECT": "1"},
    "pro_engmon_autoarm": {"GI_BOARD": "wican_pro", "GI_ENGINE_MONITOR": "1",
                           "GEN_INHIBIT_AUTOARM": "GEN_INHIBIT_INHIBIT"},
    "pro_engmon_forceinh": {"GI_BOARD": "wican_pro", "GI_ENGINE_MONITOR": "1",
                            "GI_FORCE_INHIBIT": "1"},
    "pro_engmon_abortwin": {"GI_BOARD": "wican_pro", "GI_ENGINE_MONITOR": "1",
                            "GI_INSTRUMENT_ABORTWIN": "1"},
    "pro_engmon_abortarb": {"GI_BOARD": "wican_pro", "GI_ENGINE_MONITOR": "1",
                            "TWAI_PORT_ABORT_IN_ARBITRATION": "1"},
    "pro_engmon_meas": {"GI_BOARD": "wican_pro", "GI_ENGINE_MONITOR": "1",
                        "GI_INSTRUMENT_BENCH": "1"},
    "pro_engmon_uni": {"GI_BOARD": "wican_pro", "GI_ENGINE_MONITOR": "1",
                       "GI_ONE_CORE": "1"},
    "pro_engmon_uni_rxq": {"GI_BOARD": "wican_pro", "GI_ENGINE_MONITOR": "1",
                           "GI_ONE_CORE": "1", "GI_INSTRUMENT_RXQ": "1"},
    "pro_engmon_uni_txabort": {"GI_BOARD": "wican_pro",
                               "GI_ENGINE_MONITOR": "1", "GI_ONE_CORE": "1",
                               "TWAI_PORT_TXABORT_PROBE": "1"},
}

# Run with -B in a child: the pinned tooling's devbuild.build() on the real
# gen-inhibit/firmware/, with the idf.py and ninja runners replaced by
# recorders, so nothing is configured or built. argv: the launcher, then the
# variant names. Prints one line per variant: RAN <json of the two calls> or
# REFUSED <reason>.
REAL = r"""
import importlib.util, json, sys
spec = importlib.util.spec_from_file_location("launcher", sys.argv[1])
launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)
sys.path.insert(0, launcher.tools_dir())
from vtrux_build import devbuild
from vtrux_build.release import Refused
for v in sys.argv[2:]:
    calls = []
    def idf(args, env):
        calls.append(["idf.py"] + list(args))
        return 0
    def ninja(args, env):
        calls.append(["ninja"] + list(args))
        return 0
    try:
        devbuild.build(launcher.ROOT, v, idf=idf, ninja=ninja)
    except Refused as e:
        print("REFUSED " + json.dumps(str(e)))
    else:
        print("RAN " + json.dumps(calls))
"""


class RealPairedPins(unittest.TestCase):
    """The real shared_pins.json and idf_component.yml: the launcher pairs
    the entries this test names, its check passes, and for each pair the
    manifest reader finds the tag the pin names."""

    def test_the_real_paired_tags_agree(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("launcher_paired",
                                                      LAUNCHER)
        launcher = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(launcher)
        self.assertEqual(launcher.PAIRED, PAIRED)
        launcher.paired_pin_check()
        with open(os.path.join(HERE, "firmware", "shared_pins.json"),
                  encoding="utf-8") as f:
            pins = json.load(f)
        for name, dep in PAIRED:
            self.assertEqual(launcher._manifest_version(dep),
                             pins[name]["tag"], name)


class RealVariants(unittest.TestCase):
    """gen-inhibit/firmware/vtrux_build.json read by the pinned tooling
    itself (R31), from its read-only checkout: each listed variant is passed
    through with its own options, and an unlisted one is refused, naming the
    list. Needs the pinned checkout."""

    def run_real(self, *variants):
        tools = os.path.join(SCRATCH, "RealVariants", "idf-tools")
        env = dict(os.environ, IDF_PATH=os.path.join(tools, "idf"),
                   IDF_TOOLS_PATH=tools,
                   IDF_PYTHON_ENV_PATH=os.path.join(tools, "python_env"),
                   ESP_ROM_ELF_DIR=os.path.join(tools, "esp-rom-elfs"))
        r = subprocess.run([sys.executable, "-B", "-c", REAL, LAUNCHER]
                           + list(variants), capture_output=True, text=True,
                           env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        lines = [l for l in r.stdout.splitlines()
                 if l.startswith(("RAN ", "REFUSED "))]
        self.assertEqual(len(lines), len(variants), r.stdout + r.stderr)
        return [(l.split(" ", 1)[0], json.loads(l.split(" ", 1)[1]))
                for l in lines]

    def test_the_list_is_the_stage_b_set(self):
        with open(os.path.join(HERE, "firmware", "vtrux_build.json"),
                  encoding="utf-8") as f:
            self.assertEqual(json.load(f).get("variants"), VARIANTS)

    def test_each_listed_variant_is_passed_through(self):
        folder = os.path.join(HERE, "firmware", "build")
        for (kind, calls), v in zip(self.run_real(*VARIANTS), VARIANTS):
            self.assertEqual(kind, "RAN", (v, calls))
            d = os.path.join(folder, v)
            want_idf = ["idf.py", "-B", d]
            for opt, value in VARIANTS[v].items():
                want_idf += ["-D", "%s=%s" % (opt, value)]
            want_idf.append("reconfigure")
            self.assertEqual(calls, [want_idf, ["ninja", "-C", d, "all"]], v)

    def test_an_unlisted_variant_is_refused_naming_the_list(self):
        for v in ("nosuch", "wican_prod", "MAN"):
            [(kind, reason)] = self.run_real(v)
            self.assertEqual(kind, "REFUSED", (v, reason))
            self.assertIn("no variant %r" % v, reason)
            self.assertIn(" ".join(VARIANTS), reason)


if __name__ == "__main__":
    unittest.main()
