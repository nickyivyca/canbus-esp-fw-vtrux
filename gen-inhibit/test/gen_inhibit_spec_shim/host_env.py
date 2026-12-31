"""Where run_spec_shim.py and mutate.py build, and what they record about it.

The build runs either in WSL (from Windows) or in the local bash (--local, on a
Linux host with gcc). Every run records the host and the compiler its build saw,
asked of that same shell: `uname -n` and the first line of `gcc --version`. Only a
run built on madhouse-debian with its gcc 14.2 counts for VERIFICATION.md; a WSL
build on NICKY-XPS is a self-check (user, 2026-10-24, through the reviewer).
Gen-inhibit tester, 2026-10-24.
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
IDENTITY_CMD = ('printf "host=%s\\n" "$(uname -n)"; '
                'printf "compiler=%s\\n" "$(gcc --version 2>/dev/null | head -1)"')
# probe_test.c's extra build.sh arguments (2026-11-23): its judge, and the harness's
# ft_deliver_at_count() (../gen_inhibit_shim/deliver_at_count.c, not edited) with the
# three wraps that file names. One string, so run_spec_shim.py, mutate.py and
# product_mutants.py build it the same way.
PROBE_BUILD_ARGS = ("probe_judge.c ../gen_inhibit_shim/deliver_at_count.c "
                    "-Wl,--wrap=twai_port_status,--wrap=can_msgs_to_rx,--wrap=gen_inhibit_get_stats_json")
# fixbatch_test.c's auto-arm build (2026-12-09): the define the autoarm variant of
# vtrux_build.json gives (GEN_INHIBIT_AUTOARM=GEN_INHIBIT_INHIBIT, which main/CMakeLists.txt
# passes as GEN_INHIBIT_AUTOARM_MODE); its one case is f3_autoarm. One string, so
# run_spec_shim.py and product_mutants.py build it the same way.
AUTOARM_ARGS = "-Wno-unused-function -DGEN_INHIBIT_AUTOARM_MODE=GEN_INHIBIT_INHIBIT"
# decide_test.c's extra build.sh argument (2026-12-12): the wrap of esp_timer_get_time()
# through which the case sets the cost of a clock read (its header, "THE CLOCK MODEL").
# One string, so run_spec_shim.py and product_mutants.py build it the same way.
DECIDE_BUILD_ARGS = "-Wl,--wrap=esp_timer_get_time"
# force_test.c's forceinh build (2026-12-13, spec 6.5): the define the forceinh variant
# gives (CMake option GI_FORCE_INHIBIT, passed to C as GI_FORCE_INHIBIT=1; the
# implementor's answer, 2026-12-13). The same file built without it has one case,
# fi_absent. One string, so run_spec_shim.py and product_mutants.py build it the same way.
FORCE_BUILD_ARGS = "-DGI_FORCE_INHIBIT=1"
# gaps_test.c's extra build.sh argument (2026-12-28, spec 12.4 "The shortest truck gaps"):
# the wraps of gi_on_frame() and esp_timer_get_time() through which a run holds the decide
# time and adds the preemption after it (its header, "THE DECIDE TIME, HELD"). One string,
# so run_spec_shim.py builds it the same way everywhere.
GAPS_BUILD_ARGS = "-Wl,--wrap=gi_on_frame,--wrap=esp_timer_get_time"
# page_test.c's extra build.sh argument (2026-12-29, spec 11 "A status reading is one
# snapshot"): the wrap of state_copy_create() through which a case sees each copy being made
# (its header, "HOW A CASE SEES THE COPY"). One string, so run_spec_shim.py and
# product_mutants.py build it the same way.
PAGE_BUILD_ARGS = "-Wl,--wrap=state_copy_create"
# arm_test.c's extra build.sh argument (2026-12-29, spec 3, 3.2, 8.1 rows 1, 2 and 5): the wraps
# through which a stock task looks at the bus inside a bring-up (its header). The auto-arm
# build of the same file adds AUTOARM_ARGS. One string, so run_spec_shim.py and
# product_mutants.py build it the same way.
ARM_BUILD_ARGS = ("-Wl,--wrap=can_port_up,--wrap=can_port_down,--wrap=twai_start,--wrap=xTimerCreate,"
                  "--wrap=xTimerStart,--wrap=xTimerReset,--wrap=ulTaskNotifyTake")
# engmon_test.c's extra build.sh arguments (2026-12-30, engine-monitor SPEC M8): the module's switch and
# its files, its request handlers on http/esp_http_server.h's stand-in. Only for SPEC_BOARD=wican_pro:
# no WiCAN OBD image has the module (SPEC 1 goal 2). One string, so run_spec_shim.py and
# product_mutants.py build it the same way.
ENGMON_BUILD_ARGS = ("-Ihttp -DGI_ENGINE_MONITOR=1 ../../firmware/main/gi_engmon.c ../../firmware/main/gi_engmon_page.c "
                     "../../firmware/main/gi_engmon_web.c ../../firmware/main/gi_engmon_module.c "
                     "../../firmware/main/gi_engmon_dev.c ../../firmware/main/gi_engmon_diag.c "
                     "../../firmware/main/gi_engmon_diag_table.c")


def _gi_paths():
    d = HERE
    while not os.path.exists(os.path.join(d, ".git")):
        if os.path.dirname(d) == d:
            raise RuntimeError("%s is in no git worktree" % HERE)
        d = os.path.dirname(d)
    bench = os.path.join(d, "gen-inhibit", "tools", "bench")
    if bench not in sys.path:
        sys.path.append(bench)
    import gi_paths
    return gi_paths


def remove(path):
    """gi_paths.remove_tree(path): a folder that can't go is printed with the reason."""
    return _gi_paths().remove_tree(path)


def scratch_dir(name):
    """This run's own folder in the worktree's gitignored scratch/ (AGENTS.md "Files and
    folders"), never the system temp folder: gen-inhibit/tools/bench/gi_paths.scratch()'s,
    removed with its owner file when the run ends, pass or fail (AGENTS.md "Removing
    scratch"). gi_paths is the one in the worktree found by walking up to its .git
    (harness-defects row, 2026-10-24)."""
    return _gi_paths().scratch(name, start=HERE)


def wsl_path(p):
    p = os.path.abspath(p).replace("\\", "/")
    return "/mnt/" + p[0].lower() + p[2:] if re.match(r"^[A-Za-z]:/", p) else p


def build_path(p, local):
    """p as the build shell sees it."""
    return os.path.abspath(p) if local else wsl_path(p)


def sh(cmd, local, timeout=900):
    """Run cmd in the build shell: (exit code, stdout, stderr)."""
    argv = ["bash", "-c", cmd] if local else ["wsl", "-e", "bash", "-c", cmd]
    r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    return r.returncode, r.stdout, r.stderr


def host_identity(local, run=sh):
    """The build shell's host and compiler: {"host", "compiler", "build_env"}; a value
    the shell did not give is "" (see missing())."""
    _rc, out, _err = run(IDENTITY_CMD, local)
    got = dict(l.split("=", 1) for l in out.splitlines() if "=" in l)
    return {"host": got.get("host", "").strip(), "compiler": got.get("compiler", "").strip(),
            "build_env": "local" if local else "wsl"}


def missing(ident):
    """The identity fields that are empty: a run with any is not a record."""
    return [k for k in ("host", "compiler") if not ident.get(k)]


def describe(ident):
    """One line for a run's summary or log."""
    how = ("built in WSL: a self-check only, not for VERIFICATION.md" if ident.get("build_env") == "wsl"
           else "built in the local shell")
    return "host %s; %s; %s" % (ident.get("host") or "NOT RECORDED", ident.get("compiler") or "compiler NOT RECORDED",
                                how)
