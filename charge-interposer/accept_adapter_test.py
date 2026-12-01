#!/usr/bin/env python3
"""Tests of accept_adapter.py, the charge interposer's adapter for the
acceptance runner (shared/bench ACCEPT-SPEC A15). No hardware.

    ACCEPT_CORE=<a shared/bench with vtrux_bench.accept> \\
        py -3.14 -B charge-interposer/accept_adapter_test.py [--can-fail]

ACCEPT_CORE names the acceptance runner's core this adapter is tested
against: until the core is tagged, the shared/bench of the
shared/bench/accept-runner worktree; after, the pinned ../shared-<tag>/'s.
No default: unset is a refusal. --can-fail runs every test first unchanged
(the control, which must pass), then under each mutant of accept_adapter.py
(an edited copy in this run's folder; an edit not found exactly once counts
as a failure); every mutant must make a test fail.

Each test names what it checks. Throwaway folders come from scratch_dir.py
and are removed when the test ends.
"""

import importlib.util
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
CORE = os.environ.get("ACCEPT_CORE", "").strip()
if not CORE or not os.path.isdir(os.path.join(CORE, "vtrux_bench", "accept")):
    sys.exit("REFUSED: ACCEPT_CORE must name a shared/bench holding vtrux_bench/accept "
             "(the acceptance runner's core this adapter is tested against)")
sys.path.insert(0, CORE)
sys.path.insert(0, HERE)

import scratch_dir                                   # noqa: E402
from vtrux_bench.accept import listfile as L         # noqa: E402

MODULE = os.path.join(HERE, "accept_adapter.py")


def load(path):
    spec = importlib.util.spec_from_file_location("accept_adapter_under_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def git(repo, *args):
    r = subprocess.run(["git", "-C", repo] + list(args), capture_output=True, text=True)
    if r.returncode:
        raise AssertionError("git %s: %s" % (" ".join(args), r.stderr))
    return r.stdout.strip()


# ---- the tests --------------------------------------------------------------
def test_identity(A, work):
    """A15: the adapter is the charge interposer's: its suites are the three
    in bench_suite.py, committed at HEAD; its product files are the suite's
    own split (bench_suite.product_files), so the runner's digest and the
    chain runner's agree."""
    import bench_suite
    assert A.PROJECT == "charge-interposer" and A.ROLE == bench_suite.ROLE, (A.PROJECT, A.ROLE)
    assert A.SUITES == {n: "charge-interposer/bench_suite.py:%s" % n
                        for n in ("emulated", "bench", "harness")}, A.SUITES
    assert sorted(A.product_files(REPO)) == sorted(bench_suite.product_files(REPO))


def test_catalogue(A, work):
    """A8, A15: the harness-test catalogue is the suite's own lists (the
    Python tests, the bench drivers' self-tests and can-fails, the local
    harness checks), each entry a committed file in this tree, with its
    arguments, tags and the paths it covers; ids unique."""
    import bench_suite as BS
    cat = A.catalogue(REPO, git(REPO, "rev-parse", "HEAD"))
    ids = [e["id"] for e in cat]
    assert len(ids) == len(set(ids)), "duplicate ids"
    by = {e["id"]: e for e in cat}
    for s in BS.SELF_TESTS:
        e = by["st." + s.replace("_", "-")]
        assert e["path"] == "charge-interposer/bench_drivers/%s.py" % s and e["args"] == ["--self-test"], e
    for s in BS.CAN_FAILS:
        assert by["cf." + s.replace("_", "-")]["args"] == ["--can-fail"]
    # each can-fail's timeout the suite's (cf.bench-vport 7200 s, run 69d8)
    tos = {s: by["cf." + s.replace("_", "-")]["timeout_s"] for s in BS.CAN_FAILS}
    assert tos["bench_vport"] == 7200 and tos == {
        s: BS.CAN_FAIL_TIMEOUTS.get(s, BS.CAN_FAIL_TIMEOUT_S) for s in BS.CAN_FAILS}, tos
    for t in BS.HARNESS_PY_TESTS + BS.LOGIC_PY_TESTS:
        assert by[t[:-3].replace("_", "-")]["path"] == "charge-interposer/" + t
    for t in BS.HARNESS_PY_CANFAILS:
        e = by[t[:-3].replace("_", "-") + "-canfail"]
        assert e["path"] == "charge-interposer/" + t and e["args"] == ["--can-fail"], e
    for cid, _argv in BS.HARNESS_LOCAL:
        assert cid in by, cid
    for e in cat:
        assert git(REPO, "cat-file", "-t", "HEAD:" + e["path"]) == "blob", e["path"]
        assert e["tags"] and e["covers"] and e["shell"] in A.SHELLS, e


def test_list_loads(A, work):
    """A2, A3, A8 with this adapter: a list naming this tree, a catalogue
    set and one check is accepted, and the set takes exactly its tag's
    entries."""
    import bench_suite as BS
    clone = os.path.join(work, "clone")
    git(REPO, "worktree", "list")                      # git is there
    subprocess.run(["git", "clone", "-q", "--shared", "--no-checkout", REPO, clone], check=True)
    head = git(REPO, "rev-parse", "HEAD")
    git(clone, "checkout", "-q", "--detach", head)
    git(clone, "config", "user.name", "test")
    git(clone, "config", "user.email", "test@example.invalid")
    lst = os.path.join(clone, "charge-interposer", "acceptance", "t.toml")
    # acceptance/ is in the tree since the reviewer's 2a list (f22c570d)
    os.makedirs(os.path.dirname(lst), exist_ok=True)
    with open(lst, "w", encoding="utf-8", newline="\n") as f:
        f.write('[step]\nid = "t"\nproject = "charge-interposer"\nordered_by = "test"\n'
                'ordered_on = "2026-11-01"\nspec = ["9.1"]\nverification = "9.1"\n\n'
                '[trees.head]\nproject = "%s"\n\n[[set]]\nid = "st"\ntree = "head"\n'
                'select = ["tag:self-test"]\n\n[[check]]\nid = "paths"\ntree = "head"\n'
                'run = ["charge-interposer/paths_test.py"]\n\n[[build]]\nid = "bridge"\n'
                'tree = "head"\ntarget = "idf-build"\noptions = { variant = "bridge" }\n' % head)
    git(clone, "add", "-A")
    git(clone, "commit", "-q", "-m", "list")
    got = L.load(clone, "%s:charge-interposer/acceptance/t.toml"
                 % git(clone, "rev-parse", "HEAD"), A)
    st = [c for c in got.checks if c.get("from_set") == "st"]
    assert len(st) == len(BS.SELF_TESTS), (len(st), len(BS.SELF_TESTS))
    assert any(c["id"] == "paths" for c in got.checks)
    # the build target and its option are the adapter's; the tree gets the
    # harness's shared pin from the pin file at its commit
    assert [b["id"] for b in got.builds] == ["bridge"], got.builds
    pins = json.loads(git(REPO, "show", "%s:charge-interposer/firmware/shared_pins.json" % head))
    assert got.trees["head"]["shared"] == {c: pins["shared/" + c]["commit"]
                                           for c in ("bench", "tools", "twai_port")}, \
        got.trees["head"]


def test_tree_names(A, work):
    """A15: a check in a tree is told that tree: INTERPOSER_CODE (which
    paths.code_dir() checks) and a suite run's interposer_code setting are
    the tree's own charge-interposer/."""
    t = {"project_dir": os.path.join(work, "tree-x", "repo"), "shared_dirs": {}}
    want = os.path.join(t["project_dir"], "charge-interposer")
    assert A.tree_env(t) == {"INTERPOSER_CODE": want}, A.tree_env(t)
    assert A.tree_settings(t) == {"interposer_code": want}, A.tree_settings(t)
    # a tree the list gives a twai_port checkout is also told the shared TWAI
    # fake in it, which host_bridge's run.sh builds on (since port step 2b
    # its only fake, with that checkout's twai_port and can_port)
    sd = os.path.join(work, "tree-x", "s-twai_port")
    t["shared_dirs"] = {"twai_port": sd}
    assert A.tree_env(t) == {"INTERPOSER_CODE": want, "TWAI_FAKE_DIR": os.path.join(
        sd, "shared", "twai_port", "test")}, A.tree_env(t)
    r = {"project_dir": "/w/accept-x/tree-m/p", "remote": True,
         "shared_dirs": {"twai_port": "/w/accept-x/tree-m/s-twai_port"}}
    assert A.tree_env(r) == {"INTERPOSER_CODE": "/w/accept-x/tree-m/p/charge-interposer",
                             "TWAI_FAKE_DIR": "/w/accept-x/tree-m/s-twai_port/shared/twai_port/test"}, \
        A.tree_env(r)


def test_shells(A, work):
    """A15: a check's shell: python is the host's python from the settings;
    git-bash is the settings' bash by its full path (a bare "bash" on
    Windows is WSL's), refused when the settings name none."""
    s = {"hosts": {"local": {"python": ["py", "-3.14"]}}, "bash": r"C:\Program Files\Git\bin\bash.exe"}
    assert A.shell_argv("python", s) == ["py", "-3.14", "-B"], A.shell_argv("python", s)
    assert A.shell_argv("git-bash", s) == [s["bash"]]
    try:
        A.shell_argv("git-bash", {"hosts": s["hosts"]})
    except A.AdapterError:
        pass
    else:
        raise AssertionError("git-bash with no bash setting was taken")
    assert A.default_shell("x/run.sh") == "git-bash" and A.default_shell("x/t.py") == "python"
    # on a remote host (ACCEPT-SPEC A4, A7): its own python, -B once; its own
    # bash, which on a Linux host is plain bash
    s["hosts"]["madhouse"] = {"python": ["python3", "-B"], "ssh": "m", "workroot": "/w"}
    assert A.shell_argv("python", s, host="madhouse") == ["python3", "-B"], \
        A.shell_argv("python", s, host="madhouse")
    assert A.shell_argv("git-bash", s, host="madhouse") == ["bash"]
    try:
        A.shell_argv("powershell", s, host="madhouse")
    except A.AdapterError:
        pass
    else:
        raise AssertionError("powershell on madhouse was taken")


def test_settings_tree_vars(A, work):
    """A7, A15 (the charge-interposer reviewer, 2026-11-05, after run f308):
    machine settings whose hosts.<host>.env names INTERPOSER_CODE or
    PYTHONPATH, on any host, are refused at the first shell the runner asks
    for, naming the host and the key; madhouse's real settings (no such key)
    and a host with no env pass."""
    def s():
        return {"hosts": {"local": {"python": ["py", "-3.14"],
                                    "env": {"REVERSE_IT_DIR": "C:/r", "PYTHONUTF8": "1"}},
                          "madhouse": {"python": ["python3", "-B"], "ssh": "m", "workroot": "/w",
                                       "env": {"PYTHONDONTWRITEBYTECODE": "1",
                                               "REVERSE_IT_DIR": "/r"}},
                          "other": {"python": ["python3"]}},
                "bash": r"C:\bash.exe"}
    assert A.settings_refusal(s()) is None, A.settings_refusal(s())
    assert A.shell_argv("python", s()) == ["py", "-3.14", "-B"]
    assert A.shell_argv("python", s(), host="madhouse") == ["python3", "-B"]
    for host in ("local", "madhouse"):
        for key in ("INTERPOSER_CODE", "PYTHONPATH"):
            t = s()
            t["hosts"][host]["env"][key] = "C:/somewhere/charge-interposer"
            why = A.settings_refusal(t)
            assert why and ("hosts.%s.env names %s" % (host, key)) in why, (host, key, why)
            for shell, h in (("python", "local"), ("git-bash", "local"),
                             ("python", "madhouse")):
                try:
                    A.shell_argv(shell, t, host=h)
                except A.AdapterError as e:
                    assert ("hosts.%s.env names %s" % (host, key)) in str(e), str(e)
                    continue
                raise AssertionError("%s on %s taken with hosts.%s.env %s"
                                     % (shell, h, host, key))
    # both keys on both hosts: every one named
    t = s()
    for host in ("local", "madhouse"):
        t["hosts"][host]["env"].update(INTERPOSER_CODE="x", PYTHONPATH="y")
    why = A.settings_refusal(t)
    for host in ("local", "madhouse"):
        for key in ("INTERPOSER_CODE", "PYTHONPATH"):
            assert ("hosts.%s.env names %s" % (host, key)) in why, why


def test_settings_guard(A, work):
    """The re-pin to shared/bench 2026.11.12 (the charge-interposer reviewer,
    2026-11-12), changed at the re-pin to 2026.11.30 (tracker J): the
    adapter keeps no pattern list of its own; the core's
    procs.DEFAULT_WALLCLOCK_PATTERNS, which the runner uses when the
    settings give none, matches each of our wall-clock processes (the
    sims, run_scenario and every bench driver in bench_drivers/) and each
    of the CAN replay tooling session's timing-sensitive scripts, as it
    named them, and none of its analysis-only scripts. A settings list need
    not hold the default's patterns, and null is taken; a string, a number
    entry, a null entry or a pattern that does not compile is refused,
    naming it. On Linux, settings with wallclock_patterns or placement must
    give the slices (wallclock and lock in bench.slice, build in
    build.slice), and off Linux they need not; settings with neither key
    are not looked at."""
    import re
    from vtrux_bench.run import procs
    assert not hasattr(A, "WALLCLOCK_PATTERNS"), "the adapter keeps its own copy"
    pats = [re.compile(p) for p in procs.DEFAULT_WALLCLOCK_PATTERNS]

    def matched(cmd):
        return [p.pattern for p in pats if p.search(cmd)]
    ours = ["charge-interposer/%s.py" % n for n in (
        "run_scenario", "vehicle_sim", "charger_sim", "interposer_sim")]
    drivers = sorted(f for f in os.listdir(os.path.join(HERE, "bench_drivers"))
                     if f.startswith("bench_") and f.endswith(".py"))
    assert "bench_t19.py" in drivers and len(drivers) > 10, drivers
    ours += ["charge-interposer/bench_drivers/" + f for f in drivers]
    for p in ours:
        cmd = "python3.13 -B /w/%s --seconds 30" % p
        assert matched(cmd), "a wall-clock process of ours matches no pattern: %s" % cmd
    timed = (["can_replayer", "can_logger", "can_gui", "cantools_bench_trc_errors"]
             + ["adapter-characterisation/" + n for n in (
                 "wiring_check", "step1_open", "step2_innomaker_echo",
                 "step2_can1_clock", "step2_pcan_stamp_base", "step3_echo_order",
                 "step3_canchg_lo_switch", "step4_replay_witness", "step5_ack",
                 "step6_errors", "step7_x2_serial", "rx_logger", "pcan_raw_confirm",
                 "verify_canbench_fixes")]
             + ["adapter-characterisation/ref/" + n for n in (
                 "pcan_backtoback_capability", "kvaser_error_frame_capability",
                 "e4_rig_calibration")]
             + ["can-tools-bench/h2_backends"])
    for n in timed:
        cmd = "python3.13 /r/tools/artifacts/%s.py --seconds 30" % n
        assert matched(cmd), "a CAN replay harness matches no pattern: %s" % cmd
    for n in ("h3_summary", "h3_trc_readback", "reanalyse_can1_clock",
              "replay_fidelity"):
        cmd = "python3.13 /r/tools/artifacts/can-tools-bench/%s.py x" % n
        assert not matched(cmd), "analysis-only %s matches %s" % (n, matched(cmd))
    good = {"hosts": {"local": {"python": ["python3.13"]}},
            "wallclock_patterns": [r"extra\.py"],
            "placement": {"slices": dict(A.PLACEMENT_SLICES, light="build.slice")}}
    saved = A.PLATFORM
    try:
        A.PLATFORM = "linux"
        assert A.settings_refusal(good) is None, A.settings_refusal(good)
        for v in (None, [], list(procs.DEFAULT_WALLCLOCK_PATTERNS)):
            t = json.loads(json.dumps(good))
            t["wallclock_patterns"] = v
            assert A.settings_refusal(t) is None, (v, A.settings_refusal(t))
        t = json.loads(json.dumps(good))
        del t["wallclock_patterns"]
        assert A.settings_refusal(t) is None, A.settings_refusal(t)
        for v, want in ((r"bench_[a-z]+\.py", "is str, not a list"),
                        ({"a": 1}, "is dict, not a list"),
                        ([r"ok\.py", 5], "entry 5"),
                        ([None], "entry None"),
                        ([r"ok\.py", "(unclosed"], "entry '(unclosed'")):
            t = json.loads(json.dumps(good))
            t["wallclock_patterns"] = v
            why = A.settings_refusal(t)
            assert why and "wallclock_patterns" in why and want in why, (v, why)
        for k in A.PLACEMENT_SLICES:
            t = json.loads(json.dumps(good))
            t["placement"]["slices"][k] = "app.slice"
            why = A.settings_refusal(t)
            assert why and ("%s=app.slice" % k) in why, (k, why)
        t = json.loads(json.dumps(good))
        del t["placement"]
        why = A.settings_refusal(t)
        assert why and "placement.slices" in why, why
        try:
            A.shell_argv("python", t)
        except A.AdapterError as e:
            assert "placement.slices" in str(e), str(e)
        else:
            raise AssertionError("shell_argv took settings with no placement")
        assert A.settings_refusal({"hosts": {}}) is None
        A.PLATFORM = "win32"                  # off Linux: no placement needed
        assert A.settings_refusal(t) is None, A.settings_refusal(t)
    finally:
        A.PLATFORM = saved


def test_machine_env_user_bus(A, work):
    """Run 2548 (the charge-interposer reviewer, 2026-11-12): the environment
    the acceptance runner starts a suite run from, compile.machine_env with
    this adapter, carries XDG_RUNTIME_DIR and DBUS_SESSION_BUS_ADDRESS, and
    nothing it was not given. Since the re-pin to shared/bench 2026.11.13.2
    the core supplies the two (compile.USER_BUS_VARS, its rule user_bus and
    that rule's mutant in tests/test_accept_compile.py) and the adapter no
    longer lists them, so this checks the pinned core with this adapter;
    no adapter edit can drop them. On Linux with the user's bench.slice (as on
    madhouse-debian), the real acceptance path: a process started in exactly
    that environment, as a nested suite run is, runs the chain runner's own
    placement probe (procs.scope_argv, systemd-run --user, then
    procs.cgroup_slice) and reads back bench.slice; the same process
    without the two variables does not (the control: the check can fail
    here)."""
    from vtrux_bench.accept import compile as CO
    fake = {"PATH": "/usr/bin:/bin", "HOME": "/h", "XDG_RUNTIME_DIR": "/run/user/1000",
            "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus",
            "SOMETHING_ELSE": "x", "INTERPOSER_CODE": "/somewhere"}
    env = CO.machine_env(A, environ=fake)
    for k in ("XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS"):
        assert env.get(k) == fake[k], (k, env)
    assert "SOMETHING_ELSE" not in env and "INTERPOSER_CODE" not in env, env
    if not sys.platform.startswith("linux"):
        return
    r = subprocess.run(["systemctl", "--user", "show", "bench.slice", "-p", "LoadState"],
                       capture_output=True, text=True)
    if "LoadState=loaded" not in r.stdout:
        return                       # no user bench.slice on this machine
    probe = ("import subprocess, sys; sys.path.insert(0, %r); "
             "from vtrux_bench.run import procs; "
             "r = subprocess.run(procs.scope_argv(['systemd-run'], 'bench.slice', "
             "['cat', '/proc/self/cgroup']), capture_output=True, text=True); "
             "print(procs.cgroup_slice(r.stdout))" % CORE)

    def read_back(environ):
        p = subprocess.run([sys.executable, "-B", "-c", probe], env=environ,
                           capture_output=True, text=True, timeout=120)
        return p.stdout.strip()
    real = CO.machine_env(A)
    assert read_back(real) == "bench.slice", (
        "a process in the acceptance runner's environment read back %r, not "
        "bench.slice" % read_back(real))
    bare = {k: v for k, v in real.items()
            if k not in ("XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS")}
    assert read_back(bare) != "bench.slice", "the control placed without the user bus"


def test_idf_shell(A, work):
    """A5, A15: the "idf" shell is the host's python running
    fw_harness/idf_build_shell.py with the machine settings' ESP-IDF
    export (idf_path, idf_tools_path, python_dir), local only; a setting
    missing is a refusal."""
    idf = {"idf_path": r"C:\idf", "idf_tools_path": r"C:\tools", "python_dir": r"C:\py311"}
    s = {"hosts": {"local": {"python": ["py", "-3.14"]},
                   "madhouse": {"python": ["python3"], "ssh": "m", "workroot": "/w"}},
         "idf": dict(idf)}
    want = ["py", "-3.14", "-B", A.IDF_SHELL, "--idf-path", idf["idf_path"],
            "--idf-tools-path", idf["idf_tools_path"], "--python-dir", idf["python_dir"], "--"]
    assert A.shell_argv("idf", s) == want, A.shell_argv("idf", s)
    assert "idf" in A.SHELLS
    assert os.path.normcase(A.IDF_SHELL).endswith(os.path.normcase(
        os.path.join("fw_harness", "idf_build_shell.py"))), A.IDF_SHELL
    assert os.path.isfile(os.path.join(HERE, "fw_harness", "idf_build_shell.py"))
    for k in idf:
        t = dict(s, idf={x: v for x, v in idf.items() if x != k})
        try:
            A.shell_argv("idf", t)
        except A.AdapterError:
            continue
        raise AssertionError("idf with no %s was taken" % k)
    try:
        A.shell_argv("idf", s, host="madhouse")
    except A.AdapterError:
        pass
    else:
        raise AssertionError("idf on madhouse was taken")


def _fake_build(work, variant, project=None, drop=(), idf="v5.4.2"):
    """A tree as the runner makes it for a build, with what an IDF build of
    variant leaves in firmware/build/<variant>/; its out folder."""
    t = os.path.join(work, "build-%s" % variant)
    bd = os.path.join(t, "repo", "charge-interposer", "firmware", "build", variant)
    for rel in ("interposer_%s.bin" % variant, "interposer_%s.elf" % variant,
                os.path.join("bootloader", "bootloader.bin"),
                os.path.join("partition_table", "partition-table.bin")):
        if rel in drop:
            continue
        os.makedirs(os.path.dirname(os.path.join(bd, rel)), exist_ok=True)
        with open(os.path.join(bd, rel), "wb") as f:
            f.write(rel.encode())
    desc = {"project_name": project or "interposer_%s" % variant,
            "app_bin": "interposer_%s.bin" % variant, "app_elf": "interposer_%s.elf" % variant,
            "git_revision": idf, "target": "esp32s3",
            "c_compiler": "C:/x/.espressif-5.4.2/tools/xtensa-esp-elf/esp-14.2.0_20241119/"
                          "xtensa-esp-elf/bin/xtensa-esp32s3-elf-gcc.exe"}
    with open(os.path.join(bd, "project_description.json"), "w", encoding="utf-8") as f:
        json.dump(desc, f)
    return os.path.join(t, "out"), bd


def test_targets(A, work):
    """A5, A15: the build target "idf-build" (option variant) runs the
    product's own charge-interposer/vtrux_tools.py build <variant> through
    the idf shell; what it made is read in the build's tree, from
    firmware/build/<variant>/ (reviewer, 2026-11-04): the app, bootloader
    and partition-table images, the ELF, the variant and the toolchain; a
    description of another variant, or a file missing, is refused."""
    t = A.TARGETS["idf-build"]
    assert t["options"] == ["variant"] and t["shell"] == "idf", t
    assert t["run"] == "charge-interposer/vtrux_tools.py" and git(
        REPO, "cat-file", "-t", "HEAD:" + t["run"]) == "blob", t["run"]
    assert t["args"]({"variant": "bridge"}, "x") == ["build", "bridge"]
    out, bd = _fake_build(work, "bridge")
    got = A.TARGETS["idf-build"]["outputs"](out, {"variant": "bridge"})
    assert got["images"] == {
        "app": os.path.join(bd, "interposer_bridge.bin"),
        "bootloader": os.path.join(bd, "bootloader", "bootloader.bin"),
        "partition-table": os.path.join(bd, "partition_table", "partition-table.bin")}, got
    assert got["elf"] == os.path.join(bd, "interposer_bridge.elf") and got["variant"] == "bridge"
    assert got["toolchain"] == {"esp_idf": "v5.4.2", "target": "esp32s3",
                                "compiler": "esp-14.2.0_20241119"}, got["toolchain"]
    for name, kw in (("another variant's description", {"project": "interposer_witness"}),
                     ("no bootloader", {"drop": (os.path.join("bootloader", "bootloader.bin"),)}),
                     ("no ELF", {"drop": ("interposer_diag.elf",)}),
                     ("another ESP-IDF", {"idf": "v5.4.1"})):
        v = "diag" if "ELF" in name else "w%d" % len(name)
        o, _ = _fake_build(os.path.join(work, name.replace(" ", "-").replace("'", "")), v, **kw)
        try:
            A.TARGETS["idf-build"]["outputs"](o, {"variant": v})
        except A.AdapterError:
            continue
        raise AssertionError("outputs took a build with %s" % name)


def test_settings_keys(A, work):
    """A6: the settings a list's checks name come from the build records:
    for each build that made its images, build_<id> (its build folder),
    image_<id> and elf_<id>; none for a failed build."""
    bd = os.path.join(work, "b", "build", "bridge")
    builds = {"bridge": {"images": {"app": {"path": os.path.join(bd, "interposer_bridge.bin")},
                                    "bootloader": {"path": os.path.join(bd, "bl.bin")}},
                         "elf": {"path": os.path.join(bd, "interposer_bridge.elf")}},
              "witness": {"verdict": "FAIL"}}
    assert A.settings_keys(builds, {}) == {
        "build_bridge": bd, "image_bridge": os.path.join(bd, "interposer_bridge.bin"),
        "elf_bridge": os.path.join(bd, "interposer_bridge.elf")}, A.settings_keys(builds, {})


def test_suite_settings(A, work):
    """A9 (the charge-interposer reviewer, 2026-11-04): a suite run's
    images come from its images_from builds' records, as the core wrote
    them: each variant's build folder, its id and the recorded ELF and app
    sha256. A bench suite run missing a variant the bench suite flashes,
    or naming a build that is not an idf-build, is refused."""
    def rec(v, elf="e", app="a", target="idf-build"):
        bd = os.path.join(work, "s", "build", v)
        return {"id": "b-" + v, "target": target, "variant": v,
                "images": {"app": {"path": os.path.join(bd, "interposer_%s.bin" % v),
                                   "sha256": app + v},
                           "bootloader": {"path": os.path.join(bd, "bl.bin"), "sha256": "x"}},
                "elf": {"path": os.path.join(bd, "interposer_%s.elf" % v), "sha256": elf + v}}
    recs = [rec(v) for v in A.BENCH_VARIANTS]
    got = A.suite_settings({"id": "b", "suite": "bench"}, recs)
    assert got == {"interposer_builds": {v: {
        "dir": os.path.join(work, "s", "build", v), "build": "b-" + v,
        "elf_sha256": "e" + v, "app_sha256": "a" + v} for v in A.BENCH_VARIANTS}}, got
    # another suite may take what it names
    assert set(A.suite_settings({"id": "e", "suite": "emulated"}, recs[:1])
               ["interposer_builds"]) == {"bridge"}
    for why, run, rs in (("a bench run without the truck", {"id": "b", "suite": "bench"},
                          recs[:2]),
                         ("a build that is not idf-build", {"id": "e", "suite": "emulated"},
                          [rec("bridge", target="other")])):
        try:
            A.suite_settings(run, rs)
        except A.AdapterError:
            continue
        raise AssertionError("not refused: %s" % why)


def test_shared_pins(A, work):
    """A4, A15: a tree's shared component is the harness's pin,
    shared/twai_port, from charge-interposer/firmware/shared_pins.json at
    its commit; its checkout is shared-<tag>/ beside repo/ (where
    shared_pin.py and vtrux_tools.py look), and one at another commit is
    named for its component."""
    head = git(REPO, "rev-parse", "HEAD")
    comps = ("bench", "tools", "twai_port")

    def pins_at(c):
        return json.loads(git(REPO, "show", "%s:charge-interposer/firmware/shared_pins.json" % c))

    def want_paths(pins):
        """each pinned tag's first component (by name) in shared-<tag>, a
        second at a taken tag in shared-<component>"""
        out, taken = {"project": "repo"}, set()
        for c in comps:
            d = "shared-%s" % pins["shared/" + c]["tag"]
            out[c] = d if d not in taken else "shared-%s" % c
            taken.add(out[c])
        return out

    pins = pins_at(head)
    tp = pins["shared/twai_port"]
    got = A.shared_pins(REPO, head)
    assert got == {c: pins["shared/" + c]["commit"] for c in comps}, got
    assert A.tree_paths("x", {"project": head, "shared": got}) == want_paths(pins), \
        A.tree_paths("x", {"project": head, "shared": got})
    assert A.tree_paths("x", {"project": head, "shared": {"twai_port": head}}) == {
        "project": "repo", "twai_port": "shared-twai_port"}
    # the 2a product commit: every pin at one tag, so one shared-<tag> and
    # the other two named for themselves; at HEAD shared/bench is at another
    # tag (2026.11.04.2) than the rest
    prod = "cf1b911326d62fc7a7a743be2050ff51bf37f0d6"
    pp = pins_at(prod)
    assert len({pp["shared/" + c]["tag"] for c in comps}) == 1, pp
    assert A.tree_paths("x", {"project": prod, "shared": A.shared_pins(REPO, prod)}) == {
        "project": "repo", "bench": "shared-%s" % pp["shared/bench"]["tag"],
        "tools": "shared-tools", "twai_port": "shared-twai_port"}
    assert A.tree_paths("x", {"project": head, "shared": {}}) == {"project": "repo"}
    # a commit from before the pin file (port step 2a) carries its own
    # shared/: no pins, and a component the list gives is named for itself
    old = git(REPO, "log", "-1", "--format=%H", "--diff-filter=A", "--",
              "charge-interposer/firmware/shared_pins.json") + "^"
    old = git(REPO, "rev-parse", old)
    assert A.shared_pins(REPO, old) == {}, A.shared_pins(REPO, old)
    assert A.tree_paths("x", {"project": old, "shared": {"twai_port": tp["commit"]}}) == {
        "project": "repo", "twai_port": "shared-twai_port"}


def test_harness_files(A, work):
    """A15, A17: the bench suite requires the emulated one (SUITE_REQUIRES,
    as bench_suite.py says), and harness_files names the emulated suite's
    harness, listed from the tree's own checkout: what it runs (its
    definition, run_scenario and the sims, regress, the logic tests, the
    capture trace rebuild, the host_bridge, host_diff and host_unit folders),
    what those import and what its shell scripts name outside comments, the
    pins it runs through (shared_pins.json, pins.json), and shared/bench's
    chain runner and shared/twai_port from their checkouts; never notes,
    other suites' tests, the bench drivers, the acceptance runner or this
    adapter. Another suite has none; a remote tree is refused."""
    src = open(os.path.join(HERE, "bench_suite.py"), encoding="utf-8").read()
    assert 'requires="charge-interposer-emulated"' in src and \
        'name="charge-interposer-emulated"' in src
    assert A.SUITE_REQUIRES == {"bench": "emulated"}, A.SUITE_REQUIRES
    head = git(REPO, "rev-parse", "HEAD")
    proj = os.path.join(work, "repo")
    subprocess.run(["git", "clone", "-q", "--shared", "--no-checkout", REPO, proj], check=True)
    git(proj, "checkout", "-q", "--detach", head)
    # a fixture commit in the clone: a from-import in a script the suite
    # runs, whose module must then be listed; in that module, a bench-side
    # module imported on load (listed), another imported in a function (not
    # listed), and a module of its own imported in a function (listed)
    for name, text in (
            ("zz_from_import.py", "import canx2_slcan  # noqa\nX = 1\n\n\n"
                                  "def f():\n    import canchg_mode  # noqa\n"
                                  "    import zz_lazy  # noqa\n"),
            ("zz_lazy.py", "Y = 1\n")):
        with open(os.path.join(proj, "charge-interposer", name), "w", encoding="utf-8",
                  newline="\n") as f:
            f.write(text)
    with open(os.path.join(proj, "charge-interposer", "run_scenario.py"), "a",
              encoding="utf-8", newline="\n") as f:
        f.write("\nfrom zz_from_import import X  # noqa\n")
    git(proj, "add", "-A")
    git(proj, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm",
        "fixture", "--no-verify")
    shared = {}
    for c, commit in A.shared_pins(REPO, head).items():
        d = os.path.join(work, "shared-" + c)
        subprocess.run(["git", "clone", "-q", "--shared", "--no-checkout", REPO, d], check=True)
        git(d, "checkout", "-q", "--detach", commit)
        shared[c] = d
    tree = {"dir": work, "project_dir": proj, "shared_dirs": shared}
    got = A.harness_files("emulated", tree)
    assert got == sorted(set(got)), "not sorted or repeated"
    ci = "charge-interposer/"
    for p in ("bench_suite.py", "run_scenario.py", "charger_sim.py", "vehicle_sim.py",
              "interposer_sim.py", "regress.py", "test_machine.py", "test_trips.py",
              "rebuild_capture_traces.py", "fw_harness/host_diff/check_port.py",
              "fw_harness/host_bridge/run.sh", "fw_harness/host_bridge/l2_build.sh",
              "fw_harness/host_diff/make_golden.py", "host_unit/run.sh",
              "host_unit/test_bridge_health.cpp",
              "bus.py", "protocol.py", "replay.py", "capture_pins.py",   # imports
              "zz_from_import.py",                                   # a from-import
              "zz_lazy.py", "diag_cadence.py",                       # a function's import
              "canx2_slcan.py",                    # a bench-side module imported on load
              "scratch_run.sh",                                      # named by a .sh
              "firmware/shared_pins.json", "pins.json"):
        assert ci + p in got, ci + p
    for p in ("shared/bench/vtrux_bench/run/engine.py", "shared/bench/vtrux_bench/__init__.py",
              "shared/twai_port/test/twai_fake.c"):
        assert p in got, p
    for p in (ci + "accept_adapter.py", ci + "sims_test.py", ci + "kvaser_link_test.py",
              ci + "shared_pin_test.py", ci + "scratch_run_test.py",     # named in comments
              ci + "bench_drivers/bench_c12.py", ci + "fw_harness/host_bridge/README.md",
              "shared/bench/vtrux_bench/accept/run.py"):
        assert p not in got, p
    # the bench side, which only a function imports (bench_suite.bench,
    # bus.open_kvaser, vehicle_sim's Kvaser transport; the fixture's f), and
    # what only it imports (the charge-interposer reviewer, 2026-11-16)
    for m in ("kvaser_link.py", "bench_identify.py", "bench_wican.py", "canchg_mode.py",
              "build_lookup.py", "wican_pin.py"):
        assert ci + m not in got, ci + m
    assert not [p for p in got if p.endswith(".md")], [p for p in got if p.endswith(".md")]
    assert A.harness_files("bench", tree) == [] and A.harness_files("harness", tree) == []
    try:
        A.harness_files("emulated", dict(tree, remote=True))
    except A.AdapterError:
        pass
    else:
        raise AssertionError("a remote tree was listed")


def _blobs(repo, commit, files):
    """{path: bytes or None} of the project's files at commit (what the
    core's harness digest reads, ACCEPT-SPEC A17)."""
    out = {}
    for p in files:
        r = subprocess.run(["git", "-C", repo, "cat-file", "blob", "%s:%s" % (commit, p)],
                           capture_output=True)
        out[p] = r.stdout if r.returncode == 0 else None
    return out


def test_harness_bench_only_change(A, work):
    """A17 (the charge-interposer reviewer, 2026-11-16): a bench-side fix,
    a change to kvaser_link.py alone (as main afa970ca's), leaves every
    file of the emulated suite's harness list as it was, so the harness
    digest is equal and an earlier emulated run may stand; a change to a
    file the emulated suite runs (bus.py, which its sims import) does
    not."""
    proj = os.path.join(work, "repo")
    subprocess.run(["git", "clone", "-q", "--shared", "--no-checkout", REPO, proj], check=True)
    git(proj, "checkout", "-q", "--detach", git(REPO, "rev-parse", "HEAD"))
    base = git(proj, "rev-parse", "HEAD")
    files = [p for p in A.harness_files("emulated", {"dir": work, "project_dir": proj})
             if p.startswith("charge-interposer/")]
    commits = {}
    for name in ("kvaser_link.py", "bus.py"):
        git(proj, "checkout", "-q", "--detach", base)
        with open(os.path.join(proj, "charge-interposer", name), "a", encoding="utf-8",
                  newline="\n") as f:
            f.write("\n# a change\n")
        git(proj, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qam",
            "change " + name, "--no-verify")
        commits[name] = git(proj, "rev-parse", "HEAD")
    before = _blobs(proj, base, files)
    assert all(v is not None for v in before.values()), [p for p, v in before.items()
                                                         if v is None]
    after_k = _blobs(proj, commits["kvaser_link.py"], files)
    assert after_k == before, [p for p in files if after_k[p] != before[p]]
    after_b = _blobs(proj, commits["bus.py"], files)
    assert [p for p in files if after_b[p] != before[p]] == ["charge-interposer/bus.py"]


def test_harness_identity(A, work):
    """A17 (the charge-interposer reviewer, 2026-11-16: no build pin exists,
    so the toolchain's identities are compared): harness_identity gives the
    emulated suite's, bench_suite.toolchain_identity's, which every run's
    code_info records as harness_identity: gcc's first version line and the
    settings' python's sys.version, read on this host when the m-* groups
    run here; {} for another suite; refused when the m-* groups run on
    another host or a string cannot be read."""
    import bench_suite as BS
    src = open(os.path.join(HERE, "bench_suite.py"), encoding="utf-8").read()
    assert '"harness_identity": toolchain_identity(settings)' in src
    s = {"m_lanes_host": "local", "hosts": {"local": {"python": [sys.executable, "-B"]}}}
    got = A.harness_identity("emulated", {}, s)
    assert got == BS.toolchain_identity(s), got
    assert set(got) == {"gcc --version", "python sys.version"}, got
    assert got["python sys.version"] == sys.version, got
    assert got["gcc --version"].startswith("gcc"), got
    assert A.harness_identity("bench", {}, s) == {} and A.harness_identity("harness", {}, s) == {}
    for bad in (dict(s, m_lanes_host="madhouse"),
                dict(s, hosts={"local": {"python": [sys.executable, "-c", "raise SystemExit(3)",
                                                    "--"]}})):
        try:
            A.harness_identity("emulated", {}, bad)
        except A.AdapterError as e:
            assert "toolchain identity" in str(e) and BS.NOT_READ in str(e), e
        else:
            raise AssertionError("an unread identity was given: %r" % bad)


def test_bench_side_lazy(A, work):
    """A17: loading bench_suite.py (as the chain runner does for the
    emulated suite) loads none of the bench side's modules
    (accept_adapter.BENCH_SIDE), which bench() imports itself, so the
    harness list may leave them out."""
    mods = [os.path.basename(p)[:-3] for p in A.BENCH_SIDE]
    assert "kvaser_link" in mods and "bench_wican" in mods, mods
    code = ("import sys; sys.path.insert(0, %r); import bench_suite; "
            "print(sorted(m for m in %r if m in sys.modules))" % (HERE, mods))
    r = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True,
                       cwd=HERE, env=dict(os.environ, PYTHONPATH=CORE))
    assert r.returncode == 0, r.stderr[-1500:]
    assert r.stdout.strip() == "[]", r.stdout


def test_madhouse_entries(A, work):
    """A8, A15: the checks bench_suite runs on madhouse only are catalogue
    entries tagged "madhouse", each a committed file in this tree with the
    suite's arguments, judge and L3_STIMULUS: the host bridge, host unit and
    host diff, check-port, regress, the madhouse mutants and every sim."""
    import bench_suite as BS
    by = {e["id"]: e for e in A.catalogue(REPO, git(REPO, "rev-parse", "HEAD"))}
    mad = {i: e for i, e in by.items() if "madhouse" in e["tags"]}
    for i in ("host-bridge", "host-unit", "host-diff", "check-port", "regress-all"):
        assert i in mad, i
    assert mad["host-bridge"]["judge"] == "host-bridge" and mad["host-bridge"]["shell"] == "git-bash"
    assert mad["host-bridge"]["args"] == [] and \
        not any(k.startswith("TWAI_FAKE") for k in mad["host-bridge"]["env"]), \
        mad["host-bridge"]
    # port step 2b: no TWAI_FAKE option, so no host-bridge-shared-fake; the
    # shared fake's can-fail is run.sh's own --can-fail (its fake folder
    # comes from tree_env)
    assert "host-bridge-shared-fake" not in by, sorted(by)
    cf = mad["host-bridge-canfail"]
    assert cf["path"] == mad["host-bridge"]["path"] and cf["args"] == ["--can-fail"] \
        and cf["shell"] == "git-bash" and cf["judge"] == "script" \
        and cf["timeout_s"] >= 4 * 3600, cf
    assert "charge-interposer/harness_checks/shared_fake_canfail.py" in cf["covers"], cf
    assert mad["regress-all"]["args"] == ["--all"], mad["regress-all"]
    for cid, _argv in BS.MADHOUSE_MUTANTS:
        assert cid in mad, cid
    assert mad["monitor-6h-diff-corrupt-pin"]["judge"] == "corrupt-pin"
    for s in BS.SIM_SCENARIOS:
        e = mad["sim." + s]
        assert e["args"][:1] == [s] and "--time-scale" in e["args"] and e["judge"] == "scenario" \
            and e.get("cls") == "wallclock", e
    for e in mad.values():
        assert e["env"].get("L3_STIMULUS") == "{madhouse_artifacts}/l3_stimulus.txt", e
        assert git(REPO, "cat-file", "-t", "HEAD:" + e["path"]) == "blob", e["path"]
        assert e["judge"] in A.JUDGES, e


class _Reached(Exception):
    """The madhouse tree got past the settings check, to its first git or ssh."""


class _MadeStub:
    def add_remote(self, *a):
        pass


def test_madhouse_refused_when_local(A, work):
    """On madhouse-debian the m-lanes run locally (bench_suite m_lanes_host
    "local"; user, 2026-11-11) and the machine settings name no host
    madhouse. A list naming host madhouse is then refused by the core before
    anything runs (charge-interposer reviewer, 2026-11-11, option A: no
    adapter or core change): a tree in make_trees, before any build or ssh
    (trees._to_remote); a check, selection or can-fail at the Engine's
    validate, before any check (named by its group, the item's id). Under
    Windows-shaped settings that name hosts.madhouse neither is refused: the
    tree reaches its first git/ssh step (stubbed here), and validate takes
    the group, so the refusal comes from the settings, not from the host
    name."""
    from vtrux_bench.accept import trees as T
    from vtrux_bench.run import model as M
    mad = {"m_lanes_host": "local", "hosts": {"local": {"python": ["python3.13", "-B"]}}}
    win = {"hosts": {"local": {"python": ["py", "-3.14", "-B"]},
                     "madhouse": {"ssh": "madhouse-debian", "python": ["python3", "-B"],
                                  "workroot": "/srv/workroot/accept"}}}
    tree = {"host": "madhouse", "project": "0" * 40, "shared": {}}
    local = {"project_dir": os.path.join(work, "p"), "shared_dirs": {}, "dir": work,
             "record": {}}

    def reached(*a, **k):
        raise _Reached()

    saved = (T._git, T._ssh)
    T._git, T._ssh = reached, reached
    try:
        try:
            T._to_remote("mtree", tree, local, {"project": "p"},
                         {"settings": mad, "record_id": "r"}, _MadeStub(), print, "tree-")
            raise AssertionError("a madhouse tree was not refused under the madhouse settings")
        except T.TreeError as e:
            assert "mtree" in str(e) and "madhouse" in str(e), str(e)
        try:
            T._to_remote("mtree", tree, local, {"project": "p"},
                         {"settings": win, "record_id": "r"}, _MadeStub(), print, "tree-")
            raise AssertionError("the stubbed git/ssh step was never reached")
        except _Reached:
            pass
    finally:
        T._git, T._ssh = saved
    suite = M.Suite(name="s", role="tester (charge-interposer)", groups=[
        M.Group(name="host-diff", host="madhouse", checks=[M.Check("c", ["true"])])])
    try:
        M.validate(suite, mad)
        raise AssertionError("a madhouse group was not refused under the madhouse settings")
    except M.SuiteError as e:
        assert "host-diff" in str(e) and "'madhouse' not in settings" in str(e), str(e)
    M.validate(suite, win)


def test_tree_setup(A, work):
    """A15, the core's tree_setup (the charge-interposer reviewer,
    2026-11-02): every tree installs and then checks the pinned canre; a
    local tree also the pinned can-tools canbench (madhouse has no can-tools
    clone); each command a committed file here. tree_installed reads back
    the commits and folders as the pin tools' checks verified them."""
    local = A.tree_setup({"project_dir": "x", "shared_dirs": {}})
    remote = A.tree_setup({"project_dir": "/w/x", "shared_dirs": {}, "remote": True,
                           "host": "madhouse"})
    assert local == [["charge-interposer/canre_pin.py", "install"],
                     ["charge-interposer/canre_pin.py", "check"],
                     ["charge-interposer/can_tools_pin.py", "install"],
                     ["charge-interposer/can_tools_pin.py", "check"]], local
    assert remote == local[:2], remote
    for argv in local:
        assert git(REPO, "cat-file", "-t", "HEAD:" + argv[0]) == "blob", argv
    c1, c2 = "1" * 40, "2" * 40
    results = [
        {"argv": local[0], "rc": 0, "console": "canre %s installed and checked at /a\n" % c1},
        {"argv": local[1], "rc": 0, "console": "canre %s checked at /w/x/scratch/canre/%s\n"
                                               % (c1, c1)},
        {"argv": local[2], "rc": 0, "console": "can-tools %s canbench/ written and checked at /b\n"
                                               % c2},
        {"argv": local[3], "rc": 0, "console": "can-tools %s canbench/ checked at "
                                               "/w/x/scratch/can-tools/%s\n" % (c2, c2)}]
    got = A.tree_installed({}, results)
    assert got == {"canre": {"commit": c1, "folder": "/w/x/scratch/canre/" + c1},
                   "can-tools": {"commit": c2, "folder": "/w/x/scratch/can-tools/" + c2}}, got
    assert A.tree_installed({}, results[:2]) == {"canre": got["canre"]}
    # an install's own line is not a check: nothing is recorded as verified
    assert A.tree_installed({}, results[:1]) == {}, A.tree_installed({}, results[:1])


def test_identifier_scan(A, work):
    """A13: the identifier scan is reverse-it's prepush scan (its patterns
    and private value file) over every file of a record: each file's hits
    by category and count, never the text that matched."""
    d = os.path.join(work, "rec")
    os.makedirs(os.path.join(d, "chain"))
    planted = "10.20.30.40"
    with open(os.path.join(d, "chain", "check.log"), "w", encoding="utf-8") as f:
        f.write("ok\nreached %s twice: %s\n" % (planted, planted))
    with open(os.path.join(d, "clean.txt"), "w", encoding="utf-8") as f:
        f.write("nothing here\n")
    hits = A.identifier_scan(d)
    assert any(h.startswith("chain/check.log:") and "ipv4 x2" in h for h in hits), hits
    assert not any("clean.txt" in h for h in hits), hits
    assert not any(planted in h for h in hits), "a hit shows the text it matched"
    # a value-file value (the charge-interposer reviewer, 2026-11-01): a fake
    # value file, a fake MAC planted in a record, written bare as a log has it
    fake = "02:00:00:00:12:34"                       # locally administered, no board's
    vf = os.path.join(work, "fake_values.txt")
    with open(vf, "w", encoding="utf-8") as f:
        f.write("# a fake value file\nmac %s\n" % fake)
    with open(os.path.join(d, "board.txt"), "w", encoding="utf-8") as f:
        f.write("chip mac %s\n" % fake.replace(":", ""))
    hits = A.identifier_scan(d, values=vf)
    bare = fake.replace(":", "")
    assert any(h.startswith("board.txt:") and "value:mac" in h and "x1" in h for h in hits), hits
    for h in hits:
        assert fake not in h and bare not in h and bare.upper() not in h, \
            "a hit shows the value it matched: %s" % h


def test_artifacts_row(A, work):
    """A13: the record's row goes into the artifacts README beside the runs
    folder, at the top of its runs/ folder rows, never beside a row naming
    a file under runs/ in another table (run f308's row went there,
    2026-11-05); a README with no runs/ folder rows is a failure the close
    reports, never a row put anywhere."""
    art = os.path.join(work, "art")
    runs = os.path.join(art, "runs")
    os.makedirs(os.path.join(runs, "accept_s_1"))
    readme = os.path.join(art, "README.md")
    with open(readme, "w", encoding="utf-8", newline="\n") as f:
        f.write("# x\n\n## Moved\n\n| Was | Now |\n|---|---|\n"
                "| `runs/step4_x/reset_check.py` | `charge-interposer/bench_drivers/reset_check.py` |\n"
                "\n## Runs\n\n| Path | What |\n|---|---|\n| `runs/old_1/` | an old run |\n")
    summary = {"step": {"id": "s", "verification": "9.1"},
               "verdict": {"lines": ["ACCEPTANCE PASS"]}}
    row = A.artifacts_row(os.path.join(runs, "accept_s_1"), summary)
    with open(readme, encoding="utf-8") as f:
        lines = f.read().splitlines()
    i = lines.index(row)
    assert lines[i + 1].startswith("| `runs/old_1/`") and "accept_s_1" in row \
        and "ACCEPTANCE PASS" in row, lines
    # a --dev run is never evidence: no row (the charge-interposer reviewer,
    # 2026-11-02), and the README is left as it was
    with open(readme, encoding="utf-8") as f:
        before = f.read()
    assert A.artifacts_row(os.path.join(runs, "accept_s_1"), dict(summary, dev=True)) is None
    with open(readme, encoding="utf-8") as f:
        assert f.read() == before, "a dev run wrote a row"
    for text in ("# x\n\nno table\n",
                 "# x\n\n| Was | Now |\n|---|---|\n| `runs/step4_x/reset_check.py` | `x.py` |\n"):
        with open(readme, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        try:
            A.artifacts_row(os.path.join(runs, "accept_s_1"), summary)
        except A.AdapterError:
            continue
        raise AssertionError("a README with no runs/ folder rows took the row: %r" % text)


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def test_masked_log(A, work):
    """A10 (port step 0's comparison, committed): two check logs compare
    line by line with run ids, temp and Windows paths, clock times,
    durations and timestamps masked and the runner's echo lines dropped;
    a real change is one difference."""
    a = os.path.join(work, "a.log")
    b = os.path.join(work, "b.log")
    _write(a, "$ py x.py\n# cwd=C:/one throttled=False\nrun charge-interposer-emulated_20261020T075920_d5cd\n"
              "wrote /tmp/abc123/x.bin at 07:59:20 in 12.5 s, 2026-10-20T07:59:20+01:00\nok 4 cases\n")
    _write(b, "$ py y.py\n# cwd=C:/two throttled=True\nrun charge-interposer-emulated_20261101T120000_beef\n"
              "wrote /tmp/zz9/x.bin at 12:00:01 in 9.1 s, 2026-11-01T12:00:01+00:00\nok 4 cases\n")
    f = A.comparer("masked-log")
    assert f({"log": a}, {"log": b}, {}, A) == [], f({"log": a}, {"log": b}, {}, A)
    _write(b, open(b).read().replace("ok 4 cases", "ok 3 cases"))
    d = f({"log": a}, {"log": b}, {}, A)
    assert len(d) == 2 and all(x["kind"] == "text" for x in d), d       # -old, +new


def test_sim_judged(A, work):
    """A10: a sim compares its judged and state lines by shape: the same
    line with other numbers is a figure difference carrying both sides'
    numbers; a line on one side only is a text difference naming its side;
    other lines do not count."""
    a = os.path.join(work, "a.log")
    b = os.path.join(work, "b.log")
    _write(a, "noise 1\n[PASS] trip within 120 ms (limit 200)\n[STATE] HOLD a=1 b=2\n"
              "[PASS] evap released\n")
    _write(b, "noise 2\n[PASS] trip within 131 ms (limit 200)\n[STATE] HOLD a=1 b=2\n"
              "[FAIL] evap still held\n")
    d = A.comparer("sim-judged")({"log": a}, {"log": b}, {}, A)
    figs = [x for x in d if x["kind"] == "figure"]
    text = [x for x in d if x["kind"] == "text"]
    assert len(figs) == 1 and "120" in figs[0]["line"] and "131" in figs[0]["line"], d
    assert len(text) == 2 and any("a only" in x["line"] and "evap released" in x["line"]
                                  for x in text), d


def test_run_logs(A, work):
    """A10: two whole runs compare case by case: verdicts, cases in one run
    only, a sim (m-sims/) by its judged lines, any other case by its masked
    log; a result carried from an earlier run has its log read there."""
    runs = os.path.join(work, "runs")

    def run(name, results, logs):
        d = os.path.join(runs, name)
        for rel, text in logs.items():
            _write(os.path.join(d, rel), text)
        _write(os.path.join(d, "record.json"), json.dumps({"results": results}))
        return {"kind": "run", "dir": d, "record": {"results": results}}
    r = lambda i, v, **k: dict({"id": i, "check": i, "verdict": v}, **k)  # noqa: E731
    run("early", [], {"m-host/host-unit/check.log": "ok all\n"})
    a = run("a", [r("m-sims/sim.x", "PASS"), r("m-host/host-unit", "PASS"),
                  r("m-host/gone", "PASS")],
            {"m-sims/sim.x/check.log": "[PASS] trip in 120 ms\n",
             "m-host/host-unit/check.log": "ok all\n", "m-host/gone/check.log": "x\n"})
    b = run("b", [r("m-sims/sim.x", "PASS"), r("m-host/host-unit", "PASS", carried_from="early"),
                  r("m-host/new", "FAIL")],
            {"m-sims/sim.x/check.log": "[PASS] trip in 125 ms\n"})
    d = A.comparer("run-logs")(a, b, {}, A)
    kinds = sorted((x["kind"], x["line"].split(":")[0]) for x in d)
    assert ("missing", "MISSING in b") in kinds and ("new", "NEW in b") in kinds, kinds
    assert any(x["kind"] == "figure" and "m-sims/sim.x" in x["line"] for x in d), d
    assert not any("host-unit" in x["line"] for x in d), "the carried log was not read from its run"
    b2 = run("b2", [r("m-sims/sim.x", "FAIL")], {"m-sims/sim.x/check.log": "[FAIL] trip\n"})
    d2 = A.comparer("run-logs")(a, b2, {}, A)
    assert any(x["kind"] == "verdict" and "m-sims/sim.x" in x["line"] for x in d2), d2


VP_IDLE = ("  250k, idle: 352088 error frame(s) in 69 burst(s) over 60 s: per burst min 1 / "
           "p50 2 / max 351940, 69.0 bursts per minute; node frames that got through: 1521 "
           "of the 6021 it tried to send in the window (25.3 %; 1521 queued, 4500 refused "
           "for a full queue); 0 frame(s) from earlier windows' backlog also seen, not counted")
VP_FLOOD = ("  1M, flooding 7F4: 575234 error frame(s) in 8 burst(s) over 60 s: per burst min "
            "690 / p50 22670 / max 356454, 8.0 bursts per minute; node frames that got "
            "through: 1556 of the 6028 it tried to send in the window (25.8 %; 1556 queued, "
            "4472 refused for a full queue); 538 frame(s) from earlier windows' backlog also "
            "seen, not counted")


def _vp_report(windows=(VP_IDLE, VP_FLOOD), arms=(("dominant/witness", "PASS"),),
               flag="    FLAG: 4 backward stamp step(s) -- the burst count may be off by up to 4"):
    lines = ["run at 2026-11-04T00:00:00; vehicle port only", "",
             "== 2 wrong bit rate (normal mode, AUTORECOVER on)",
             "    board> @STATUS installed=1 state=running tec=0 rec=128"]
    for w in windows:
        lines += [w, "    error-frame gaps within 2 ms of the 10 ms burst threshold: 142"]
    if flag:
        lines.append(flag)
    lines += ["", "== verdicts"] + ["  %-28s %s" % a for a in arms]
    return "\n".join(lines) + "\n"


def test_vport_windows(A, work):
    """A10 (the charge-interposer reviewer, 2026-11-04: port step 2a (f),
    the vport x3 runs, each against vp1 and against 6019): vport-windows
    counts the check's verdict, each arm's verdict, a window on one side
    only and every TEST FAULT on either side; the windows' figures and the
    FLAG lines are shown with both sides' values, never counted; a run
    with no report is refused."""
    runs = os.path.join(work, "vp")
    n = [0]

    def run(report, verdict="PASS"):
        n[0] += 1
        d = os.path.join(runs, "r%d" % n[0])
        res = [{"id": A.VPORT_CHECK, "check": A.VPORT_CHECK, "verdict": verdict}]
        if report is not None:
            _write(os.path.join(d, "b-vport", "vport-bitrate", "vport-bitrate.txt"), report)
        _write(os.path.join(d, "b-vport", "vport-bitrate", "check.log"), "log\n")
        _write(os.path.join(d, "record.json"), json.dumps({"results": res}))
        return {"kind": "run", "dir": d, "record": {"results": res}}

    def counted(a, b):
        d = A.comparer("vport-windows")(a, b, {}, A)
        return [x["line"] for x in d if x["kind"] in ("verdict", "missing", "new")], d
    base = run(_vp_report())
    c, d = counted(base, run(_vp_report()))
    assert c == [], c
    assert [x["kind"] for x in d] == ["flag", "flag"] and "burst count" in d[0]["line"], d
    # figures only: shown side by side, nothing counted
    c, d = counted(base, run(_vp_report(windows=(VP_IDLE.replace("352088", "494441"),
                                                 VP_FLOOD))))
    assert c == [], c
    figs = [x for x in d if x["kind"] == "figure"]
    assert [x["line"] for x in figs] == [
        "figure 250k/idle error frames, bursts, seconds: a 352088 69 60 | b 494441 69 60"], figs
    for why, b, word in (
            ("an arm's verdict changed", run(_vp_report(arms=(("dominant/witness", "FAIL"),))),
             "VERDICT arm dominant/witness: PASS -> FAIL"),
            ("the check's verdict changed", run(_vp_report(), verdict="VOID"),
             "VERDICT %s: PASS -> VOID" % A.VPORT_CHECK),
            ("a TEST FAULT added", run(_vp_report(windows=(
                VP_IDLE, "  1M, flooding 7F4: TEST FAULT: 1M flooding 7F4: the witness's "
                         "receive failed 12 time(s) in the window"))),
             "TEST FAULT in b: 1M, flooding 7F4: TEST FAULT"),
            ("a window gone", run(_vp_report(windows=(VP_IDLE,))),
             "MISSING in b: window 1M/flooding 7F4")):
        c, _d = counted(base, b)
        assert any(word in x for x in c), (why, c)
    # the same TEST FAULT on both sides still counts
    faulty = _vp_report(windows=(VP_IDLE, "  1M, idle: TEST FAULT: 1M idle: x"))
    c, _d = counted(run(faulty), run(faulty))
    assert len([x for x in c if x.startswith("TEST FAULT in ")]) == 2, c
    good = _vp_report()
    drifted = VP_IDLE.replace("error frame(s) in", "errors in").replace(
        "per burst", "each burst").replace("bursts per minute", "a minute").replace(
        "got through", "went").replace("queued,", "queued /").replace("backlog", "queue")
    for why, b, word in (
            ("no report", run(None), "no %s report" % A.VPORT_REPORT),
            ("no vport-bitrate result", dict(base, record={"results": []}),
             "no %s result" % A.VPORT_CHECK),
            ("no bit-rate step", run(good.replace(A.VP_STEP, "== 2 something else")),
             "no bit-rate step"),
            ("no window", run(_vp_report(windows=())), "no window line"),
            ("a window line that drifted", run(_vp_report(windows=(drifted, VP_FLOOD))),
             "no figure read"),
            ("no verdicts section", run(good.replace("== verdicts", "== results")),
             "no verdicts section")):
        try:
            counted(base, b)
        except ValueError as e:
            assert word in str(e), (why, e)
            continue
        raise AssertionError("not refused: %s" % why)


VP_REAL = {"6019": "charge-interposer-bench_20261027T132847_6019",
           "c40b": "charge-interposer-bench_20261022T192854_c40b"}


def test_vport_real(A, work):
    """A10 (the charge-interposer reviewer, 2026-11-04): the parser reads
    the real format. 6019 (the 2a baseline, a passing run) parses to its
    four windows, each with all six figure groups, and no arm (a passing
    run lists none); against itself it holds with nothing counted. c40b
    parses to its one arm, bitrate/1M/idle FAIL, with that window a TEST
    FAULT. Read in place under REVERSE_IT_DIR (6019's report names a user
    profile path, so it is not copied into git); skipped without it."""
    root = os.path.join(os.environ.get("REVERSE_IT_DIR", ""), "projects", "vtrux", "notes",
                        "artifacts", "interposer-firmware", "runs")
    sides = {}
    for k, name in VP_REAL.items():
        d = os.path.join(root, name)
        if not (os.environ.get("REVERSE_IT_DIR") and
                os.path.isfile(os.path.join(d, "b-vport", "vport-bitrate", A.VPORT_REPORT))):
            print("skip  test_vport_real: no %s report under REVERSE_IT_DIR" % k)
            return
        with open(os.path.join(d, "record.json"), encoding="utf-8") as f:
            sides[k] = {"kind": "run", "dir": d, "record": json.load(f)}
    want = {"250k/idle", "250k/flooding 7F4", "1M/idle", "1M/flooding 7F4"}
    groups = {n for n, _rx in A._VP_FIGURES}
    v, p = A._vport_read(sides["6019"])
    assert v == "PASS" and set(p["windows"]) == want, (v, sorted(p["windows"]))
    for w, figs in p["windows"].items():
        assert set(figs) == groups, (w, sorted(figs))
    assert p["arms"] == {} and p["final"] is None and p["faults"] == [], p
    d = A.comparer("vport-windows")(sides["6019"], sides["6019"], {}, A)
    assert [x for x in d if x["kind"] in ("verdict", "missing", "new")] == [], d
    v, p = A._vport_read(sides["c40b"])
    assert v == "FAIL" and p["arms"] == {"bitrate/1M/idle": "FAIL"}, (v, p["arms"])
    assert set(p["windows"]) == want and "fault" in p["windows"]["1M/idle"], p["windows"]
    assert len(p["faults"]) == 1 and "1249" in p["faults"][0], p["faults"]


def _sim_trace(gap_at=None, gap_ms=0, n=100, period=50):
    """An l1.trace with one periodic stream per side (period ms, n frames),
    each with one frame late by gap_ms after frame gap_at, and an id seen
    four times with one long gap (too few frames to count as periodic)."""
    lines, t = [], 0
    for i in range(n):
        lines += ["T %d" % t, "V %d 18EFC000 8 0000000000000000" % t,
                  "C %d 18FFD4C0 8 0000000000000000" % t]
        t += period + (gap_ms if i == gap_at else 0)
    lines += ["V %d 7F4 8 00" % x for x in (0, 10, 20, 3000)]
    return "\n".join(lines) + "\n"


def test_sim_timing(A, work):
    """The sim-timing comparer (the charge-interposer reviewer, 2026-11-16:
    job B's trial). Per sim: STALL lines per sim log, and from the l1.trace
    the gaps over 40 ms beyond each periodic stream's median and their
    99th percentile, each within [min, max] of the serial runs widened by
    the margin (both ends); each segment's isolation-event rate within side
    a's range with tolerance.fps = "a". Only a figure outside its band is a
    difference; a sim on one side only is missing or new; a missing file, a
    serial run without the sim, side a without isolation events or an
    unreadable tolerance is refused."""
    assert "sim-timing" in A.COMPARERS, A.COMPARERS
    root = os.path.join(work, "runs")

    def run(name, sims, fps=None):
        d = os.path.join(root, name, "runs", name + "-emulated")
        res, events = [], []
        for sim, (stalls, trace) in sims.items():
            cid = "m-sims/sim." + sim
            res.append({"id": cid, "check": cid, "verdict": "PASS"})
            f = os.path.join(d, "m-sims", "sim." + sim)
            _write(os.path.join(f, "check.log"), "log\n")
            for proc, k in zip(A.SIM_PROCS, stalls):
                _write(os.path.join(f, "%s.%s.log" % (sim, proc)), "up\n" + "".join(
                    "12:00:0%d x STALL %d ms wall at sim t=3s host=1.5 gc\n" % (i, 50 + i)
                    for i in range(k)))
            if trace is not None:
                _write(os.path.join(f, "%s.l1.trace" % sim), trace)
            if fps and sim in fps:
                events.append({"type": "event", "kind": "isolation", "check": cid,
                               "fps": fps[sim]})
        rec = {"results": res, "events": events}
        _write(os.path.join(d, "record.json"), json.dumps(rec))
        return {"kind": "run", "dir": d, "record": rec}, "%s/runs/%s-emulated" % (name, name)

    quiet, gap = _sim_trace(), _sim_trace(10, 60)
    s1, n1 = run("s1", {"x": ((0, 0, 0), quiet), "y": ((0, 0, 0), gap)})
    s2, n2 = run("s2", {"x": ((1, 0, 0), gap), "y": ((0, 1, 0), gap)})
    tol = {"serial": [n1, n2], "margin": {"stalls": {"abs": 1}, "gaps_over_40ms": {"abs": 0},
                                          "p99_gap_ms": {"abs": 0}}}
    spec = {"tolerance": tol}

    def lines(a, b, sp=spec):
        return [d["line"] for d in A.comparer("sim-timing")(a, b, sp, A)]
    t = A.sim_timing(os.path.join(s2["dir"], "m-sims", "sim.x"), "sim.x")
    assert t == {"charger.stalls": 1, "vehicle.stalls": 0, "interposer.stalls": 0,
                 "vehicle.gaps_over_40ms": 1, "vehicle.p99_gap_ms": 60,
                 "charger.gaps_over_40ms": 1, "charger.p99_gap_ms": 60}, t
    # within the bands: nothing (charger stalls 2 = max 1 + margin 1)
    b, _ = run("b1", {"x": ((2, 0, 0), gap), "y": ((0, 1, 0), gap)})
    assert lines(s1, b) == [], lines(s1, b)
    # outside: above max + margin, and below min - margin
    b, _ = run("b2", {"x": ((3, 0, 2), _sim_trace(10, 200)), "y": ((0, 3, 0), quiet)})
    got = lines(s1, b)
    want = ["figure sim.x charger.p99_gap_ms: b 200 outside [0, 60] (serial 0 60)",
            "figure sim.x charger.stalls: b 3 outside [-1, 2] (serial 0 1)",
            "figure sim.x interposer.stalls: b 2 outside [-1, 1] (serial 0 0)",
            "figure sim.x vehicle.p99_gap_ms: b 200 outside [0, 60] (serial 0 60)",
            "figure sim.y charger.gaps_over_40ms: b 0 outside [1, 1] (serial 1 1)",
            "figure sim.y charger.p99_gap_ms: b 0 outside [60, 60] (serial 60 60)",
            "figure sim.y vehicle.gaps_over_40ms: b 0 outside [1, 1] (serial 1 1)",
            "figure sim.y vehicle.p99_gap_ms: b 0 outside [60, 60] (serial 60 60)",
            "figure sim.y vehicle.stalls: b 3 outside [-1, 2] (serial 0 1)"]
    assert got == want, got
    # the margin's rel part widens each end by that part of itself
    sp = {"tolerance": dict(tol, margin=dict(tol["margin"], p99_gap_ms={"rel": 3.5}))}
    assert not any("p99" in x for x in lines(s1, b, sp)), lines(s1, b, sp)
    # a sim on one side only
    a, _ = run("a3", {"x": ((0, 0, 0), quiet), "y": ((0, 0, 0), gap)})
    b, _ = run("b3", {"x": ((0, 0, 0), quiet), "z": ((0, 0, 0), None)})
    try:
        lines(a, b)
    except ValueError as e:
        assert "serial run %s has no sim.z" % n1 in str(e), e
    else:
        raise AssertionError("a sim the serial runs lack: not refused")
    b, _ = run("b4", {"x": ((0, 0, 0), quiet)})
    assert lines(a, b) == ["MISSING in b: sim.y"], lines(a, b)
    # fps against side a's range per segment
    fa = {"x": {"vehicle": 100.0, "charger": 50.0}, "y": {"vehicle": 120.0, "charger": 52.0}}
    a, _ = run("a5", {"x": ((0, 0, 0), quiet), "y": ((0, 0, 0), gap)}, fps=fa)
    b, _ = run("b5", {"x": ((0, 0, 0), quiet), "y": ((0, 0, 0), gap)},
               fps={"x": {"vehicle": 110.0, "charger": 49.0},
                    "y": {"vehicle": 120.0, "charger": 50.0}})
    sp = {"tolerance": dict(tol, fps="a")}
    assert lines(a, b, sp) == ["figure sim.x fps.charger: b 49 outside [49.5, 52.52] "
                               "(a's range)"], lines(a, b, sp)
    assert lines(a, b) == [], "fps judged without tolerance.fps"
    # the fps margin, 1 % of each end of side a's range (the user, 2026-11-19):
    # 1 % under the low end (49.5) or over the high end (52.52) is within it,
    # more than 1 % is a difference
    assert A.FPS_MARGIN == {"rel": 0.01}, A.FPS_MARGIN
    b, _ = run("b5m", {"x": ((0, 0, 0), quiet), "y": ((0, 0, 0), gap)},
               fps={"x": {"vehicle": 99.01, "charger": 49.51},
                    "y": {"vehicle": 121.19, "charger": 52.51}})
    assert lines(a, b, sp) == [], lines(a, b, sp)
    b, _ = run("b5n", {"x": ((0, 0, 0), quiet), "y": ((0, 0, 0), gap)},
               fps={"x": {"vehicle": 98.99, "charger": 49.49},
                    "y": {"vehicle": 121.21, "charger": 52.53}})
    assert lines(a, b, sp) == [
        "figure sim.x fps.charger: b 49.49 outside [49.5, 52.52] (a's range)",
        "figure sim.x fps.vehicle: b 98.99 outside [99, 121.2] (a's range)",
        "figure sim.y fps.charger: b 52.53 outside [49.5, 52.52] (a's range)",
        "figure sim.y fps.vehicle: b 121.21 outside [99, 121.2] (a's range)"], lines(a, b, sp)
    # a list's own fps margin is used in its place (the slot trial's margin 0)
    sp0 = {"tolerance": dict(tol, fps="a", margin=dict(tol["margin"], fps={"abs": 0}))}
    b, _ = run("b5o", {"x": ((0, 0, 0), quiet), "y": ((0, 0, 0), gap)},
               fps={"x": {"vehicle": 100.0, "charger": 49.51},
                    "y": {"vehicle": 120.0, "charger": 52.0}})
    assert lines(a, b, sp0) == ["figure sim.x fps.charger: b 49.51 outside [50, 52] "
                                "(a's range)"], lines(a, b, sp0)
    assert lines(a, b, sp) == [], lines(a, b, sp)
    # refusals
    no_trace, _ = run("b6", {"x": ((0, 0, 0), None), "y": ((0, 0, 0), gap)})
    no_events, _ = run("a7", {"x": ((0, 0, 0), quiet), "y": ((0, 0, 0), gap)})
    with_fps = {"tolerance": dict(tol, fps="a")}
    for why, a_, b_, sp_, word in (
            ("b without a trace the serial runs have", s1, no_trace, spec,
             "sim.x has no charger.gaps_over_40ms in b"),
            ("side a without isolation events", no_events, b, with_fps, "no isolation event"),
            ("side b without isolation events", a, no_events, with_fps,
             "side b has no isolation event"),
            ("one serial run", s1, s1, {"tolerance": dict(tol, serial=[n1])}, "two or more"),
            ("no serial runs", s1, s1, {}, "two or more"),
            ("a margin for no figure", s1, s1,
             {"tolerance": dict(tol, margin={"stall": {"abs": 1}})}, "has no figure"),
            ("fps from elsewhere", a, b, {"tolerance": dict(tol, fps="b")}, "tolerance.fps")):
        try:
            lines(a_, b_, sp_)
        except ValueError as e:
            assert word in str(e), (why, e)
            continue
        raise AssertionError("not refused: %s" % why)


SIM_REAL = "accept_3_20261114T035628_e79d/runs/accept_3_20261114T035628_e79d-emulated"


def test_sim_timing_real(A, work):
    """sim-timing reads the real files: e79d's sim.balance-hold (a serial
    1x run of port step 3) gives every figure, three sim logs and both
    trace sides, with no STALL and the trace's p99 excess a few ms. Read in
    place under REVERSE_IT_DIR; skipped without it."""
    d = os.path.join(os.environ.get("REVERSE_IT_DIR", ""), "projects", "vtrux", "notes",
                     "artifacts", "interposer-firmware", "runs", SIM_REAL, "m-sims",
                     "sim.balance-hold")
    if not (os.environ.get("REVERSE_IT_DIR") and os.path.isdir(d)):
        print("skip  test_sim_timing_real: no e79d sim under REVERSE_IT_DIR")
        return
    t = A.sim_timing(d, "sim.balance-hold")
    assert sorted(t) == sorted(["%s.stalls" % p for p in A.SIM_PROCS] + [
        "%s.%s" % (s, f) for _k, s in A.TRACE_SIDES
        for f in ("gaps_over_40ms", "p99_gap_ms")]), t
    assert all(t["%s.stalls" % p] == 0 for p in A.SIM_PROCS), t
    assert 0 < t["vehicle.p99_gap_ms"] < 10 and t["vehicle.gaps_over_40ms"] == 0, t


TESTS = [test_identity, test_catalogue, test_list_loads, test_tree_names, test_shells,
         test_settings_tree_vars, test_settings_guard, test_machine_env_user_bus,
         test_idf_shell, test_targets, test_settings_keys, test_suite_settings,
         test_shared_pins, test_harness_files, test_harness_bench_only_change,
         test_harness_identity, test_bench_side_lazy,
         test_madhouse_entries, test_madhouse_refused_when_local, test_tree_setup, test_identifier_scan, test_artifacts_row,
         test_masked_log,
         test_sim_judged, test_run_logs, test_vport_windows, test_vport_real,
         test_sim_timing, test_sim_timing_real]

MUTANTS = [
    # the re-pin to 2026.11.12's settings guard (the charge-interposer
    # reviewer, 2026-11-12), as changed at the re-pin to 2026.11.30 (tracker
    # J: the runner's default list, no copy here, no list asked to hold it)
    ("the adapter keeps its own pattern list",
     "PLACEMENT_SLICES = {", "WALLCLOCK_PATTERNS = []\nPLACEMENT_SLICES = {"),
    ("a list asked to hold the default's patterns",
     "    pats = s.get(\"wallclock_patterns\")\n",
     "    pats = s.get(\"wallclock_patterns\")\n"
     "    if pats is not None and r\"run_scenario\\.py\" not in pats:\n"
     "        return \"the machine settings are refused: wallclock_patterns lacks\"\n"),
    ("null refused", "    if pats is not None:\n", "    if \"wallclock_patterns\" in s:\n"),
    ("a string taken as patterns", "        if not isinstance(pats, list):\n",
     "        if False:\n"),
    ("a pattern not compiled", "                re.compile(p)           # a number",
     "                str(p)           # a number"),
    ("the slices not checked", "        if wrong:\n", "        if False:\n"),
    ("the slices asked for off Linux too", '    if PLATFORM.startswith("linux") and',
     '    if True and'),
    ("suites from another file", '"charge-interposer/bench_suite.py:%s"', '"charge-interposer/suite.py:%s"'),
    ("product files not the suite's", "    return bench_suite.product_files(root)\n",
     "    return bench_suite.product_files(root)[1:]\n"),
    ("self-tests without their flag", '["--self-test"]', "[]"),
    ("a harness check dropped", "    for cid, argv in BS.HARNESS_LOCAL:\n",
     "    for cid, argv in BS.HARNESS_LOCAL[1:]:\n"),
    ("a harness test's can-fail dropped", "    for t in BS.HARNESS_PY_CANFAILS:\n",
     "    for t in BS.HARNESS_PY_CANFAILS[:-1]:\n"),
    ("the can-fails' timeouts not the suite's (cf.bench-vport 3600 s, run 69d8)",
     '                          ["harness", "can-fail"],\n'
     "                          BS.CAN_FAIL_TIMEOUTS.get(s, BS.CAN_FAIL_TIMEOUT_S)))",
     '                          ["harness", "can-fail"]))'),
    ("INTERPOSER_CODE not the tree's", 'env = {"INTERPOSER_CODE": _code(tree)}',
     'env = {"INTERPOSER_CODE": HERE}'),
    ("no TWAI_FAKE_DIR", '        env["TWAI_FAKE_DIR"] = fake\n', "        pass\n"),
    # Windows' local form (ntpath) on any host: os.path.join is posixpath on
    # Linux, where an os.path mutant changes nothing (found on madhouse,
    # 2026-11-11: it survived there)
    ("the shared fake's folder on a remote tree in Windows' local form",
     '        return posixpath.join(d, "shared", "twai_port", "test")',
     '        return __import__("ntpath").join(d, "shared", "twai_port", "test")'),
    ("host_bridge's can-fail without --can-fail",
     '             ["--can-fail"], shell="git-bash", timeout_s=4 * 3600)',
     '             [], shell="git-bash", timeout_s=4 * 3600)'),
    ("host_bridge's can-fail under the default timeout",
     '             ["--can-fail"], shell="git-bash", timeout_s=4 * 3600)',
     '             ["--can-fail"], shell="git-bash")'),
    ("interposer_code not the tree's", 'return {"interposer_code": _code(tree)}',
     'return {"interposer_code": HERE}'),
    ("a bare bash", '        raise AdapterError("the settings name no bash',
     '        return ["bash"]\n        raise AdapterError("the settings name no bash'),
    ("the hit's text shown", "                        key = cat\n",
     "                        key = line[s:e]\n"),
    ("counts not kept", '"%s: %s x%d" % (rel, cat, k)', '"%s: %s" % (rel, cat)'),
    ("the row anywhere", '        raise AdapterError("%s has no runs/ rows',
     '        lines.append(""); first = len(lines)\n        if 0: raise AdapterError("%s has no runs/ rows'),
    ("the row beside any runs/ path", r'RUN_ROW = re.compile(r"^\| `runs/[^`/]+/` \|")',
     r'RUN_ROW = re.compile(r"^\| `runs/")'),
    ("run ids not masked", '    (re.compile(r"charge-interposer-(?:emulated|bench|harness)_',
     '    (re.compile(r"NO-charge-interposer-(?:emulated|bench|harness)_'),
    ("echo lines kept", '            if line.startswith(("$ ", "# cwd=")):\n                continue\n', ""),
    ("numbers not masked by shape", '    return [(NUM.sub("#", s), NUM.findall(s), raw)',
     '    return [(s, NUM.findall(s), raw)'),
    ("one-side lines dropped", '                    out.append({"kind": "text", "line": "%s%s only: %s"',
     '                    0 and out.append({"kind": "text", "line": "%s%s only: %s"'),
    ("carried logs from this run", '    src = r.get("carried_from") or os.path.basename(side["dir"])',
     '    src = os.path.basename(side["dir"])'),
    ("sims by whole log", '        if cid.startswith("m-sims/"):', '        if False:'),
    ("the local python on a host", 'list(settings["hosts"][host]["python"])',
     'list(settings["hosts"]["local"]["python"])'),
    ("a sim's judge dropped", '                        judge="scenario", cls="wallclock")',
     '                        cls="wallclock")'),
    ("no L3_STIMULUS on madhouse", '    env = {"L3_STIMULUS": "{madhouse_artifacts}/l3_stimulus.txt"}',
     '    env = {}'),
    ("a madhouse mutant dropped", "    for cid, argv in BS.MADHOUSE_MUTANTS:\n",
     "    for cid, argv in BS.MADHOUSE_MUTANTS[1:]:\n"),
    ("can-tools on madhouse too", "    if not tree.get(\"remote\"):\n        cmds +=",
     "    if True:\n        cmds +="),
    ("no check after the install", '["charge-interposer/canre_pin.py", "check"]',
     '["charge-interposer/canre_pin.py", "where"]'),
    ("a dev run gets a row", '    if summary.get("dev"):\n        return None\n', ""),
    ("installed read from the install's line", r'r"^canre ([0-9a-f]{40}) checked at (.+)$"',
     r'r"^canre ([0-9a-f]{40}) .*at (.+)$"'),
    ("the variant not passed", '    return ["build", opts["variant"]]', '    return ["build"]'),
    ("another variant's build taken",
     '    if desc.get("project_name") != "interposer_%s" % v:', "    if False:"),
    ("the bootloader image dropped",
     '              "bootloader": os.path.join(bd, "bootloader", "bootloader.bin"),\n', ""),
    ("a missing file taken", "        if not os.path.isfile(p):\n", "        if False:\n"),
    ("no compiler recorded", "cc[i + 1] if i is not None", "None if i is not None"),
    ("the idf shell without its tools path",
     ' "--idf-tools-path", idf["idf_tools_path"],\n', "\n"),
    ("the idf shell on madhouse", '    if shell == "idf" and host == "local":',
     '    if shell == "idf":'),
    ("an idf setting missing, taken", "        if missing:\n", "        if False:\n"),
    ("no shared pin for the trees", '        out[comp] = pins[key]["commit"]\n', "        pass\n"),
    ("the pinned checkout not named by its tag", '("shared-%s" % p["tag"]) if',
     '("shared-%s" % c) if'),
    ("a checkout at another commit named by the tag",
     'if p.get("commit") == commit else', 'if p else'),
    ("only the TWAI fake checked out",
     'TREE_SHARED = {"bench": "shared/bench", "tools": "shared/tools",\n'
     '               "twai_port": "shared/twai_port"}',
     'TREE_SHARED = {"twai_port": "shared/twai_port"}'),
    ("two components at one tag in one folder", "        if d in taken:\n", "        if False:\n"),
    ("another ESP-IDF taken", '    if desc.get("git_revision") != IDF_VERSION:', "    if False:"),
    ("a failed build's keys given", "        if not app:\n            continue\n",
     '        if not app:\n            app = "none"\n'),
    ("the build folder not the image's", '        out["build_%s" % bid] = os.path.dirname(app)',
     '        out["build_%s" % bid] = app'),
    ("no ELF key", '        out["elf_%s" % bid] = b["elf"]["path"]\n', ""),
    ("a commit from before the pin file refused", "    if pins is None:\n        return {}\n",
     '    if pins is None:\n        raise AdapterError("no pin file")\n'),
    ("the ELF sha256 not the record's",
     '"elf_sha256": r["elf"]["sha256"], "app_sha256"', '"elf_sha256": "", "app_sha256"'),
    ("the app sha256 not the record's", '"app_sha256": app["sha256"]}', '"app_sha256": ""}'),
    ("a bench run missing a variant taken", "        if absent:\n", "        if False:\n"),
    ("any target's build taken", '        if r.get("target") != "idf-build":',
     "        if False:"),
    ("the build folder not the app's", '{"dir": os.path.dirname(app["path"]), "build"',
     '{"dir": app["path"], "build"'),
    ("vport: an arm's verdict not counted", '        if x != y:\n            counted("VERDICT arm',
     '        if False:\n            counted("VERDICT arm'),
    ("vport: the check's verdict not counted", "    if va != vb:\n", "    if False:\n"),
    ("vport: a TEST FAULT not counted",
     '            counted("TEST FAULT in %s: %s" % (side, ln))', "            pass"),
    ("vport: a missing report taken", "    if not os.path.isfile(path):\n",
     '    if not os.path.isfile(path):\n        return rs[0]["verdict"], ""\n'),
    ("vport: figures counted", '{"kind": "figure", "name": "%s %s" % (w, name)',
     '{"kind": "verdict", "name": "%s %s" % (w, name)'),
    ("vport: a window on one side only not counted",
     '"kind": "missing", "line": "MISSING in b: window', '"kind": "flag", "line": "MISSING in b: window'),
    ("vport: FLAG lines not shown", '        out += [{"kind": "flag"', '        out += [] and [{"kind": "flag"'),
    ("vport: a report with no bit-rate step taken", '    if VP_STEP not in p["headers"]:',
     "    if False:"),
    ("vport: a report with no window taken", '    if not p["windows"]:\n', "    if False:\n"),
    ("vport: a drifted window line taken", '    if p["unparsed"]:\n', "    if False:\n"),
    ("vport: a report with no verdicts section taken",
     '    if "== verdicts" not in p["headers"]:', "    if False:"),
    ("vport: the window figures misread", r'(\d+) error frame\(s\) in (\d+) burst\(s\) over',
     r'(\d+) error frame\(s\) in (\d) burst\(s\) over'),
    # sim-timing (the charge-interposer reviewer, 2026-11-16: job B's trial)
    ("sim-timing: not a comparer",
     'COMPARERS = ("masked-log", "sim-judged", "run-logs", "vport-windows", "sim-timing")',
     'COMPARERS = ("masked-log", "sim-judged", "run-logs", "vport-windows")'),
    ("sim-timing: STALL lines not counted", r'SIM_STALL = re.compile(r"\bSTALL \d+ ms wall\b")',
     r'SIM_STALL = re.compile(r"\bSTALLED \d+ ms wall\b")'),
    ("sim-timing: gaps not against the stream's median",
     "                med = sorted(gaps)[len(gaps) // 2]\n", "                med = 0\n"),
    ("sim-timing: an id with few frames counted as periodic",
     "                if k != key or len(ts) < PERIODIC_MIN:\n", "                if k != key:\n"),
    ("sim-timing: no margin",
     '    a, r = float(margin.get("abs") or 0), float(margin.get("rel") or 0)',
     '    a, r = 0, float(margin.get("rel") or 0)'),
    ("sim-timing: the rel margin not used",
     '    a, r = float(margin.get("abs") or 0), float(margin.get("rel") or 0)',
     '    a, r = float(margin.get("abs") or 0), 0'),
    ("sim-timing: rel x the larger end at both ends (more than 1 % under passes)",
     "    return lo - a - r * abs(lo), hi + a + r * abs(hi)",
     "    return lo - a - r * max(abs(lo), abs(hi)), hi + a + r * max(abs(lo), abs(hi))"),
    ("sim-timing: no fps margin by default (the user's 1 % not applied)",
     'FPS_MARGIN = {"rel": 0.01}', 'FPS_MARGIN = {"rel": 0}'),
    ("sim-timing: a 2 % fps margin (more than 1 % under passes)",
     'FPS_MARGIN = {"rel": 0.01}', 'FPS_MARGIN = {"rel": 0.02}'),
    ("sim-timing: a list's own fps margin ignored",
     'lo, hi = _band(vals, margin.get("fps", FPS_MARGIN))',
     'lo, hi = _band(vals, FPS_MARGIN)'),
    ("sim-timing: the band's low end not judged", "            if not lo <= got[fig] <= hi:",
     "            if not got[fig] <= hi:"),
    ("sim-timing: a figure missing in b taken", "            if fig not in got:\n",
     "            if fig not in got:\n                continue\n"),
    ("sim-timing: a serial run without the sim taken", "            if sim not in sims:\n",
     "            if sim not in sims:\n                continue\n"),
    ("sim-timing: a sim missing in b not listed",
     '    out = [{"kind": "missing", "line": "MISSING in b: %s" % s}',
     '    out = [] and [{"kind": "missing", "line": "MISSING in b: %s" % s}'),
    ("sim-timing: fps not judged", "                if not lo <= fb[sim][seg] <= hi:",
     "                if False:"),
    ("sim-timing: fps against b's own range",
     "                vals = [f[seg] for f in fa.values() if seg in f]",
     "                vals = [f[seg] for f in fb.values() if seg in f]"),
    ("sim-timing: fps judged without tolerance.fps", '    if tol.get("fps") is not None:',
     "    if True:"),
    ("sim-timing: side a without isolation events taken", "        if not fa:\n",
     "        if False:\n"),
    ("sim-timing: side b without an isolation event taken", "            if sim not in fb:\n",
     "            if sim not in fb:\n                continue\n"),
    ("sim-timing: one serial run taken", "len(serial) < 2:", "len(serial) < 1:"),
    ("sim-timing: a margin for no figure taken",
     '    if unknown:\n        raise ValueError("sim-timing: tolerance.margin',
     '    if False:\n        raise ValueError("sim-timing: tolerance.margin'),
    ("sim-timing: fps from any side", '        if tol["fps"] != "a":', "        if False:"),
    ("settings naming a tree variable taken", "    if why:\n        raise AdapterError(why)\n",
     "    pass\n"),
    ("only the local host's env looked at",
     '    for host, cfg in sorted((s.get("hosts") or {}).items()):',
     '    for host, cfg in [("local", (s.get("hosts") or {}).get("local"))]:'),
    ("PYTHONPATH not refused", 'TREE_VARS = ("INTERPOSER_CODE", "PYTHONPATH")',
     'TREE_VARS = ("INTERPOSER_CODE",)'),
    ("the refusal not naming the host and key", '["hosts.%s.env names %s" % (host, k) for k',
     '["a host env names a tree variable" for k'),
    # A17: the emulated suite's harness (harness_files)
    ("another suite required", 'SUITE_REQUIRES = {"bench": "emulated"}',
     'SUITE_REQUIRES = {"bench": "harness"}'),
    ("another suite's harness listed", '    if suite != "emulated":\n        return []\n',
     "    if False:\n        return []\n"),
    ("a remote tree listed", '    if tree.get("remote"):\n        raise AdapterError("harness_files',
     '    if False:\n        raise AdapterError("harness_files'),
    ("files not followed", "        if p in tracked:\n            todo += _refs(root, p, tracked)\n",
     ""),
    ("plain imports not followed",
     '                        got += find(a.name.replace(".", "/") + ".py")\n',
     "                        pass\n"),
    ("from-imports not followed",
     '                    got += find(n.module.replace(".", "/") + ".py")\n',
     "                    pass\n"),
    # A17, the reviewer's narrowing (2026-11-16): the bench side
    ("a function's bench-side import followed",
     "                out += [p for p in got if not (in_func and p in BENCH_SIDE)]\n",
     "                out += got\n"),
    ("a bench-side import on load not followed",
     "                out += [p for p in got if not (in_func and p in BENCH_SIDE)]\n",
     "                out += [p for p in got if p not in BENCH_SIDE]\n"),
    ("a function's imports not followed",
     "                out += [p for p in got if not (in_func and p in BENCH_SIDE)]\n",
     "                out += [p for p in got if not in_func]\n"),
    ("kvaser_link not bench-side", '    "kvaser_link.py", "bench_identify.py"',
     '    "bench_identify.py"'),
    # A17: the toolchain identity (harness_identity)
    ("another suite's identity given", '    if suite != "emulated":\n        return {}\n',
     "    if False:\n        return {}\n"),
    ("an unread identity taken", "    if bad:\n        raise AdapterError(\"the emulated suite",
     "    if False:\n        raise AdapterError(\"the emulated suite"),
    ("no identity", "    return ident\n", "    return {}\n"),
    ("shell scripts not read", '    elif rel.endswith(".sh"):', "    elif False:"),
    ("shell comments read", '            if not ln.lstrip().startswith("#"):', "            if True:"),
    ("notes listed", 'if p and not p.endswith(".md")]', "if p]"),
    ("the acceptance runner listed", '("shared/bench/vtrux_bench/accept/",)', "()"),
    ("no shared files", "        if d:\n            out |=", "        if False:\n            out |="),
    ("the pins not listed", "    out |= set(EMULATED_PINS)\n", ""),
    ("a sim not listed",
     'EMULATED_SIMS = ("charger_sim.py", "vehicle_sim.py", "interposer_sim.py")',
     'EMULATED_SIMS = ("charger_sim.py", "vehicle_sim.py")'),
    ("the logic tests not listed", "    todo += [CI + t for t in BS.LOGIC_PY_TESTS]\n", ""),
    ("the local scripts not listed",
     '    todo += [argv[0].replace("{interposer_code}/", CI) for _cid, argv in BS.EMULATED_LOCAL]\n',
     ""),
    ("the shell folders not listed",
     'EMULATED_DIRS = ("fw_harness/host_bridge/", "fw_harness/host_diff/", "host_unit/")',
     'EMULATED_DIRS = ("fw_harness/host_bridge/", "fw_harness/host_diff/")'),
    ("vport: the same TEST FAULT on both sides counted once",
     '    for side, p in (("a", pa), ("b", pb)):\n        for ln in p["faults"]:',
     '    for side, p in (("a", pa),):\n        for ln in p["faults"]:'),
]


def run_all(mod_path, base):
    A = load(mod_path)
    bad = []
    for t in TESTS:
        work = os.path.join(base, t.__name__)
        os.makedirs(work)
        try:
            t(A, work)
            print("ok    %s" % t.__name__, flush=True)
        except Exception as e:
            print("FAIL  %s  %s: %s" % (t.__name__, type(e).__name__, str(e)[:240]), flush=True)
            bad.append(t.__name__)
    return bad


def main(argv):
    with scratch_dir.run("accept-adapter-test") as base:
        if "--can-fail" not in argv:
            bad = run_all(MODULE, os.path.join(base, "tests"))
            print("\n%d of %d passed" % (len(TESTS) - len(bad), len(TESTS)))
            return 1 if bad else 0
        print("-- control: the unmutated adapter", flush=True)
        bad = run_all(MODULE, os.path.join(base, "control"))
        if bad:
            print("\nREFUSED: the control fails (%s)" % ", ".join(bad))
            return 1
        src = open(MODULE, encoding="utf-8").read()
        caught = 0
        for n, (name, old, new) in enumerate(MUTANTS, 1):
            if src.count(old) != 1:
                print("FAIL  m%d %s: NOT APPLIED (the edit matched %d times)" % (n, name, src.count(old)))
                continue
            mdir = os.path.join(base, "m%d" % n)
            os.makedirs(mdir)
            mp = os.path.join(mdir, "accept_adapter.py")
            with open(mp, "w", encoding="utf-8", newline="\n") as f:
                f.write(src.replace(old, new))
            print("-- m%d %s" % (n, name), flush=True)
            bad = run_all(mp, os.path.join(mdir, "tests"))
            caught += bool(bad)
            print("%s  m%d %s: %s" % ("ok  " if bad else "FAIL", n, name,
                                      ("fails " + ", ".join(bad)) if bad else
                                      "STILL PASSES -- nothing checks it"))
        print("\n%d of %d mutants caught" % (caught, len(MUTANTS)))
        return 0 if caught == len(MUTANTS) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
