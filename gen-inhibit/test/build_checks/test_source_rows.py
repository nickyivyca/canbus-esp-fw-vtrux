#!/usr/bin/env python3
"""Tests build_output.py's source rows over the shipping source, on throwaway projects.

Gen-inhibit tester, 2026-10-29, port step 1a's rest. The stock code moved into the
shared component vtrux/wican, compiled from the build's managed_components/, and the
rows that read it had looked only in main/:

  "one transmit owner (spec 5.2 item 1)" and "the private TWAI abort is confined"
      scan the shipping source: main/ whole, and every file the build's compiles read
      (its record, `ninja -t deps`) from a shared component vtrux_build.json names
      (gen-inhibit reviewer, 2026-10-29: the spec's "shipping source" includes the
      stock code compiled from managed_components/). No record, or a record with no
      file of a shared component, is NO REF, never a pass on main/ alone.
  "WiFi storage is RAM-only"
      reads vtrux/wican's wifi_network.c in the build's copy, not main/'s. Since the web
      server's move (shared tag 2026.12.04.5, 2026-12-05): vtrux/web_ota's copy when the
      project lists vtrux/web_ota, and then only that one.

Port step 1b (2026-10-31): main/can.c is gone and the CAN port is shared/can_port on
shared/twai_port (spec 3.3, 5.1 item 1, 5.2 item 1; twai_port T6, T8). So:

  the owner row allows one twai_transmit, in vtrux/twai_port's twai_port.c, and no
      other anywhere -- gen_inhibit.c included, which now sends through the port;
  the abort row wants the private abort once, in twai_port's C3 register file, and,
      with the scheduler wired in, gen_inhibit.c calling twai_port_abort_if_awaiting;
  the RX rows read GEN_INHIBIT_RX_QUEUE_LEN and its live assignment to rx_queue_len
      in gen_inhibit.c, of the project the build belongs to.

Port step 1c (2026-11-01): the transmit-abort probe, exempt from both rows, moved from
main/gi_txabort_probe.c to twai_port's test_app/twai_port_txabort_probe.c (T13), compiled
only in the probe build. The probe build passes with it in the scan; its calls in any other
file, its old path in main/ included, fail both rows.

Each case builds a project in scratch/: main/, managed_components/vtrux__wican/,
vtrux__twai_port/, vtrux__can_port/ and espressif__mdns/ (not this project's source),
vtrux_build.json, and a build directory whose deps record is a fake `ninja -t deps`.

    python3 test_source_rows.py
"""
import json
import os
import shutil
import sys

def _bench_dir():
    """gen-inhibit/tools/bench in this file's worktree, found by walking up to its .git (a
    copy in scratch/ finds the same one); in a copy with no git, two folders up."""
    d = here = os.path.dirname(os.path.abspath(__file__))
    while not os.path.exists(os.path.join(d, ".git")):
        if os.path.dirname(d) == d:
            return os.path.normpath(os.path.join(here, "..", "..", "tools", "bench"))
        d = os.path.dirname(d)
    return os.path.join(d, "gen-inhibit", "tools", "bench")


sys.path.append(_bench_dir())
import gi_paths  # noqa: E402  remove_tree (AGENTS.md "Removing scratch")

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import build_output as B                                        # noqa: E402

TMP = os.path.join(B.WORKTREE, "scratch", "build-checks", "test_source_rows")
BUILD = os.path.join(TMP, "build")
WICAN = os.path.join(TMP, "managed_components", "vtrux__wican")
MDNS = os.path.join(TMP, "managed_components", "espressif__mdns")
BOARD = os.path.join(TMP, "managed_components", "vtrux__wican_v3")
LOGS = os.path.join(TMP, "managed_components", "vtrux__debug_logs")
TPORT = os.path.join(TMP, "managed_components", "vtrux__twai_port")
CPORT = os.path.join(TMP, "managed_components", "vtrux__can_port")
WEBOTA = os.path.join(TMP, "managed_components", "vtrux__web_ota")

GI_C = ('#include "gi_sched.h"\n'
        "#define GEN_INHIBIT_RX_QUEUE_LEN    64\n"
        "void hal(void) { twai_port_send(0, 0); }\n"
        "int abort_hal(void) { return twai_port_abort_if_awaiting(); }\n"
        "void setup(void) {\n    c.rx_queue_len    = GEN_INHIBIT_RX_QUEUE_LEN;\n}\n")
MAIN = {
    "gen_inhibit.c": GI_C,
    "main.c": "void app_main(void) { wican_init(); wican_start(); }\n",
}
PORT = {
    "twai_port.c": "int twai_port_send(void) {\n    /* the only twai_transmit (T6) */\n    return twai_transmit(0, 0);\n}\n",
    "twai_port_ll_esp32c3.c": "int twai_port_abort_if_awaiting(void) { twai_ll_set_cmd_abort_tx(0); return 0; }\n",
    "twai_port.h": "int twai_port_send(void);\n",
}
# The transmit-abort probe (twai_port T13), main/gi_txabort_probe.c until port step 1c: in
# twai_port's test_app/, compiled only in the probe build, and exempt from both rows there.
PROBE_REL = "test_app/twai_port_txabort_probe.c"
PROBE_C = "void probe(void) { twai_transmit(0, 0); twai_ll_set_cmd_abort_tx(0); }\n"
PORT_WITH_PROBE = dict(PORT, **{PROBE_REL: PROBE_C})
CAN_PORT = {"can_port.c": "int can_port_send(void) { return twai_port_send(0, 0); }\n"}
WIFI_LIVE = "void wifi(void) {\n    esp_wifi_set_storage(WIFI_STORAGE_RAM);\n}\n"
STOCK = {
    "wican.c": "void wican_start(void) { }\n",
    "slcan.c": "void slcan(void) {\n    // twai_transmit(0, 0);\n}\n",
    "wifi_network.c": WIFI_LIVE,
    "wican.h": "void wican_start(void);\n",
}


NAMES = ("vtrux/wican_v3", "vtrux/wican", "vtrux/debug_logs", "vtrux/can_port", "vtrux/twai_port")


def project(main=None, stock=None, port=None, can_port=None, mdns_call=False, names=NAMES,
            build_file=True, web_ota=None, target="esp32c3"):
    """web_ota: vtrux/web_ota's files ({name: text}), written when given; the project
    lists it only when names does. target: the chip the build's record names."""
    gi_paths.remove_tree(TMP)
    for d in (os.path.join(TMP, "main"), WICAN, MDNS, BUILD, BOARD, LOGS, TPORT, CPORT):
        os.makedirs(d)
    for f, text in (web_ota or {}).items():
        os.makedirs(WEBOTA, exist_ok=True)
        if text is not None:
            with open(os.path.join(WEBOTA, f), "w") as fh:
                fh.write(text)
    for p, text in ((os.path.join(BOARD, "board.h"), "#define BOARD 1\n"),
                    (os.path.join(LOGS, "debug_logs.c"), "void dl(void) { }\n")):
        with open(p, "w") as fh:
            fh.write(text)
    for folder, files in ((os.path.join(TMP, "main"), dict(MAIN, **(main or {}))), (WICAN, dict(STOCK, **(stock or {}))),
                          (TPORT, dict(PORT, **(port or {}))), (CPORT, dict(CAN_PORT, **(can_port or {})))):
        for f, text in files.items():
            if text is not None:
                os.makedirs(os.path.dirname(os.path.join(folder, f)), exist_ok=True)
                with open(os.path.join(folder, f), "w") as fh:
                    fh.write(text)
    with open(os.path.join(MDNS, "mdns.c"), "w") as fh:
        fh.write("void m(void) { %s }\n" % ("twai_transmit(0, 0);" if mdns_call else ""))
    if build_file:
        with open(os.path.join(TMP, "vtrux_build.json"), "w") as fh:
            json.dump({"project": "gen-inhibit", "shared_components": list(names)}, fh)
    with open(os.path.join(BUILD, "project_description.json"), "w") as fh:
        json.dump({"project_path": TMP, "target": target}, fh)
    with open(os.path.join(BUILD, "CMakeCache.txt"), "w") as fh:
        fh.write("CMAKE_MAKE_PROGRAM:FILEPATH=ninja\n")
    open(os.path.join(BUILD, "build.ninja"), "w").close()


def deps(compiled, stale=(), rc=0, fail_in=None):
    """A fake subprocess.run for `ninja -t deps`: one VALID record per compiled file
    (absolute paths), one STALE record per stale one. fail_in: a folder where ninja
    fails, whatever rc says elsewhere."""
    lines = []
    for p in compiled:
        lines += ["%s.obj: #deps 1, deps mtime 1 (VALID)" % os.path.basename(p), "    " + p, ""]
    for p in stale:
        lines += ["%s.obj: #deps 1, deps mtime 1 (STALE)" % os.path.basename(p), "    " + p, ""]

    class R:
        returncode = rc
        stdout = "\n".join(lines)
        stderr = "" if rc == 0 else "ninja: error"

    def run(cmd, **kw):
        if cmd[1:] != ["-t", "deps"]:
            raise AssertionError(cmd)
        if fail_in is not None and os.path.normpath(kw.get("cwd", "")) == os.path.normpath(fail_in):
            class F(R):
                returncode, stdout, stderr = 1, "", "ninja: error"
            return F()
        return R()
    return run


def product_record(extra=()):
    """The files a product build's compiles read: main/'s compiled files, vtrux/wican's,
    the two ports', and mdns's."""
    m = [os.path.join(TMP, "main", f) for f in ("gen_inhibit.c", "main.c")]
    w = [os.path.join(WICAN, f) for f in ("wican.c", "slcan.c", "wifi_network.c", "wican.h")]
    p = [os.path.join(TPORT, f) for f in sorted(PORT)] + [os.path.join(CPORT, f) for f in sorted(CAN_PORT)]
    return m + w + p + [os.path.join(MDNS, "mdns.c"), os.path.join(BOARD, "board.h"),
                        os.path.join(LOGS, "debug_logs.c")] + list(extra)


def rows_of(fn, run):
    B.rows.clear()
    fn(BUILD, run)
    out = {n: (ok, d, ref) for n, ok, d, ref in B.rows}
    B.rows.clear()
    return out


OWNER = "one transmit owner (spec 5.2 item 1)"
ABORT = "the private TWAI abort is confined"
WIFI = "WiFi storage is RAM-only"


def both(run):
    r = rows_of(B.check_one_transmit_owner, run)
    r.update(rows_of(B.check_private_abort_confined, run))
    return r


APPLIED = "rx_queue_len override applied"
DEPTH = B.RXQ_ROW
E4 = "E4 RX_DEPTH matches firmware"


def source_rows():
    B.rows.clear()
    B.check_source(BUILD)
    out = {n: (ok, d, ref) for n, ok, d, ref in B.rows}
    B.rows.clear()
    return out


def wifi_row():
    return source_rows()[WIFI]


def main():
    checks = []

    def case(label, good, detail=""):
        checks.append((label, bool(good), detail))

    project(port=PORT_WITH_PROBE)
    r = both(deps(product_record()))
    case("product shape: one transmit owner passes", r[OWNER][0] is True and not r[OWNER][2], r[OWNER][1])
    case("product shape: the private abort is confined", r[ABORT][0] is True, r[ABORT][1])
    case("product shape: the shared components' files are in the scan, the probe not compiled "
         "(12: main/ 2, vtrux/wican 4, twai_port 3, can_port 1, board 1, logs 1)",
         "in 12 files" in r[OWNER][1], r[OWNER][1])
    case("product shape: the abort row names the port's C3 file and gen_inhibit.c's port call",
         "twai_port_ll_esp32c3.c" in r[ABORT][1] and "twai_port_abort_if_awaiting (x1)" in r[ABORT][1], r[ABORT][1])

    # port step 1c: the probe build compiles twai_port's test_app/ probe, the one exempt file
    project(port=PORT_WITH_PROBE)
    r = both(deps(product_record(extra=[os.path.join(TPORT, PROBE_REL)])))
    case("the probe build (twai_port's test_app/ probe compiled): both rows pass, the probe in the scan",
         r[OWNER][0] is True and r[ABORT][0] is True and "in 13 files" in r[OWNER][1], (r[OWNER][1], r[ABORT][1]))
    other = "test_app/other_probe.c"
    project(port=dict(PORT, **{other: PROBE_C}))
    r = both(deps(product_record(extra=[os.path.join(TPORT, other)])))
    case("the probe's calls in another compiled test_app/ file fail both rows, naming it",
         r[OWNER][0] is False and "vtrux__twai_port/" + other in r[OWNER][1]
         and r[ABORT][0] is False and "vtrux__twai_port/" + other in r[ABORT][1], (r[OWNER][1], r[ABORT][1]))
    project(main={"gi_txabort_probe.c": PROBE_C})
    r = both(deps(product_record()))
    case("the probe at its pre-1c path, main/gi_txabort_probe.c, is no longer exempt: fails both rows",
         r[OWNER][0] is False and "main/gi_txabort_probe.c" in r[OWNER][1] and r[ABORT][0] is False,
         (r[OWNER][1], r[ABORT][1]))

    project(stock={"slcan.c": "void slcan(void) { twai_transmit(0, 0); }\n"})
    r = both(deps(product_record()))
    case("twai_transmit in a compiled vtrux/wican file fails the owner row, naming it",
         r[OWNER][0] is False and "managed_components/vtrux__wican/slcan.c" in r[OWNER][1], r[OWNER][1])
    project(stock={"slcan.c": "void slcan(void) { twai_transmit(0, 0); }\n"})
    rec = [p for p in product_record() if not p.endswith("slcan.c")]
    r = both(deps(rec))
    case("... but not when the build did not compile that file", r[OWNER][0] is True, r[OWNER][1])
    r = both(deps(rec, stale=[os.path.join(WICAN, "slcan.c")]))
    case("... nor when its record is STALE", r[OWNER][0] is True, r[OWNER][1])

    project(stock={"wican.h": "static inline void tx(void) { twai_transmit(0, 0); }\n"})
    r = both(deps(product_record()))
    case("twai_transmit in a vtrux/wican header a compile read fails the owner row",
         r[OWNER][0] is False and "vtrux__wican/wican.h" in r[OWNER][1], r[OWNER][1])

    project(mdns_call=True)
    r = both(deps(product_record()))
    case("twai_transmit in a managed component that is not a shared one (mdns) is not this project's source",
         r[OWNER][0] is True, r[OWNER][1])

    project(main={"extra.c": "void x(void) { twai_transmit(0, 0); }\n"})
    r = both(deps(product_record()))
    case("twai_transmit in a main/ file the build did not compile still fails (main/ is scanned whole)",
         r[OWNER][0] is False and "main/extra.c" in r[OWNER][1], r[OWNER][1])

    # port step 1b: the one caller is twai_port's send (T6); gen_inhibit.c sends through it
    project(main={"gen_inhibit.c": GI_C + "void direct(void) { twai_transmit(0, 0); }\n"})
    r = both(deps(product_record()))
    case("twai_transmit called directly in gen_inhibit.c fails the owner row (1b: only the port's send)",
         r[OWNER][0] is False and "main/gen_inhibit.c calls it 1" in r[OWNER][1], r[OWNER][1])
    project(main={"can.c": "int can_send(void) { return twai_transmit(0, 0); }\n"})
    r = both(deps(product_record(extra=[os.path.join(TMP, "main", "can.c")])))
    case("a main/can.c calling twai_transmit is no longer allowed: fails, naming it",
         r[OWNER][0] is False and "main/can.c calls it 1" in r[OWNER][1], r[OWNER][1])
    project(can_port={"can_port.c": "int can_port_send(void) { return twai_transmit(0, 0); }\n"})
    r = both(deps(product_record()))
    case("twai_transmit in vtrux/can_port (bypassing twai_port) fails the owner row, naming it",
         r[OWNER][0] is False and "managed_components/vtrux__can_port/can_port.c" in r[OWNER][1], r[OWNER][1])
    project(port={"twai_port.c": "int s(void) { twai_transmit(0, 0); return twai_transmit(1, 0); }\n"})
    r = both(deps(product_record()))
    case("a second call in twai_port.c fails the owner row",
         r[OWNER][0] is False and "vtrux__twai_port/twai_port.c has 2" in r[OWNER][1], r[OWNER][1])
    project(port={"twai_port.c": None})
    r = both(deps([p for p in product_record() if not p.endswith("twai_port.c")]))
    case("no twai_port.c (the rest of vtrux/twai_port compiled): the owner row is NO REF, naming it",
         r[OWNER][0] is None and r[OWNER][2] and "twai_port.c is missing" in r[OWNER][1], r[OWNER][1])
    project()
    r = both(deps([p for p in product_record() if not p.startswith(TPORT)]))
    case("a record with no vtrux/twai_port file: both rows NO REF, naming it",
         r[OWNER][0] is None and "vtrux/twai_port" in r[OWNER][1] and r[ABORT][0] is None, r[OWNER][1])

    project(stock={"wican.c": "void w(void) { twai_ll_set_cmd_abort_tx(0); }\n"})
    r = both(deps(product_record()))
    case("the private abort in a compiled vtrux/wican file fails the abort row, naming it",
         r[ABORT][0] is False and "managed_components/vtrux__wican/wican.c" in r[ABORT][1], r[ABORT][1])
    project(main={"gen_inhibit.c": GI_C + "void old(void) { twai_ll_set_cmd_abort_tx(0); }\n"})
    r = both(deps(product_record()))
    case("the private abort at its pre-1b site, gen_inhibit.c, fails the abort row, naming it",
         r[ABORT][0] is False and "main/gen_inhibit.c x1" in r[ABORT][1], r[ABORT][1])
    project(main={"gen_inhibit.c": GI_C + "void old(void) { twai_ll_set_cmd_abort_tx(0); }\n"},
            port={"twai_port_ll_esp32c3.c": "int twai_port_abort_if_awaiting(void) { return 0; }\n"})
    r = both(deps(product_record()))
    case("... and so does the one abort moved out of the port into gen_inhibit.c (one site, the wrong file)",
         r[ABORT][0] is False and "main/gen_inhibit.c x1" in r[ABORT][1], r[ABORT][1])
    project(main={"gen_inhibit.c": GI_C + PORT["twai_port_ll_esp32c3.c"]},
            port={"twai_port_ll_esp32c3.c": "int nothing(void) { return 0; }\n"})
    r = both(deps(product_record()))
    case("... also when the function keeps its name there", r[ABORT][0] is False and "main/gen_inhibit.c x1" in r[ABORT][1],
         r[ABORT][1])
    project(port={"twai_port_ll_esp32c3.c": "int twai_port_abort_if_awaiting(void) { return 0; }\n"})
    r = both(deps(product_record()))
    case("no abort in twai_port's C3 file fails the abort row (lost from the port)",
         r[ABORT][0] is False and "has lost it" in r[ABORT][1], r[ABORT][1])
    project(port={"twai_port_ll_esp32c3.c": "void a(void) { twai_ll_set_cmd_abort_tx(0);\n twai_ll_set_cmd_abort_tx(0); }\n"})
    r = both(deps(product_record()))
    case("two aborts in twai_port's C3 file fail the abort row", r[ABORT][0] is False and "x2" in r[ABORT][1],
         r[ABORT][1])
    project(main={"gen_inhibit.c": GI_C.replace("return twai_port_abort_if_awaiting();", "return 0;")})
    r = both(deps(product_record()))
    case("the scheduler wired in, gen_inhibit.c never calling the port's abort: fails (lost)",
         r[ABORT][0] is False and "lost" in r[ABORT][1] and "gen_inhibit.c never calls" in r[ABORT][1], r[ABORT][1])
    project(main={"gen_inhibit.c": GI_C.replace("int abort_hal(void) { return twai_port_abort_if_awaiting(); }",
                                                "// int abort_hal(void) { return twai_port_abort_if_awaiting(); }")})
    r = both(deps(product_record()))
    case("... and a commented-out port call does not count", r[ABORT][0] is False and "lost" in r[ABORT][1],
         r[ABORT][1])
    project(main={"gen_inhibit.c": GI_C.replace('#include "gi_sched.h"\n', "").replace(
        "return twai_port_abort_if_awaiting();", "return 0;")})
    r = both(deps(product_record()))
    case("the scheduler not wired in, no port call: the abort row passes on the port's one site",
         r[ABORT][0] is True and "not wired in" in r[ABORT][1], r[ABORT][1])

    project()
    r = both(deps(product_record(), rc=1))
    case("the record cannot be read: both rows NO REF",
         r[OWNER][0] is None and r[OWNER][2] and r[ABORT][0] is None and r[ABORT][2], r[OWNER][1])
    boot = os.path.join(BUILD, "bootloader")         # a CMake build folder below the build directory
    os.makedirs(boot)
    for f in ("CMakeCache.txt", "build.ninja"):
        open(os.path.join(boot, f), "w").close()
    r = both(deps(product_record(), fail_in=boot))
    case("the record cannot be read in one build folder (the bootloader's): both rows NO REF",
         r[OWNER][0] is None and r[OWNER][2] and r[ABORT][0] is None and r[ABORT][2], r[OWNER][1])
    r = both(deps(product_record()))
    case("... and with it readable, both rows pass", r[OWNER][0] is True and r[ABORT][0] is True, r[OWNER][1])
    r = both(deps([p for p in product_record() if not p.startswith(WICAN)]))
    case("a record with no vtrux/wican file: both rows NO REF, naming it",
         r[OWNER][0] is None and "vtrux/wican" in r[OWNER][1] and r[ABORT][0] is None, r[OWNER][1])
    project(build_file=False)
    r = both(deps(product_record()))
    case("no vtrux_build.json: both rows NO REF", r[OWNER][0] is None and r[ABORT][0] is None, r[OWNER][1])

    project(stock={"slcan.c": "void slcan(void) { twai_transmit(0, 0); }\n"},
            names=("vtrux/wican_v3", "vtrux/twai_port"))
    r = both(deps(product_record()))
    case("a component vtrux_build.json does not name is not scanned (the list is the project's)",
         r[OWNER][0] is True, r[OWNER][1])
    project()
    r = both(deps([p for p in product_record() if not p.startswith(LOGS)]))
    case("a record with no file of one shared component (debug_logs): NO REF, naming it",
         r[OWNER][0] is None and "vtrux/debug_logs" in r[OWNER][1], r[OWNER][1])

    # The two boards (2026-12-29, the port to the WiCAN Pro). vtrux_build.json lists the OBD's
    # board only: a Pro build's scan has the Pro's in its place, and its private abort is in
    # the ESP32-S3's register file.
    S3_T8 = ("/* twai_ll_set_cmd_abort_tx() in here only */\nstatic IRAM_ATTR twai_port_buf_t abort_if_awaiting_raw(twai_dev_t *hw)\n{\n"
             "    if (seen)\n    {\n        twai_ll_set_cmd_abort_tx(hw);\n    }\n    return seen;\n}\n"
             "twai_port_buf_t twai_port_abort_if_awaiting(void)\n{\n    return abort_if_awaiting_raw(0);\n}\n")
    S3_T17 = ("twai_port_buf_t twai_port_ll_%s(void)\n{\n    twai_ll_set_cmd_abort_tx(hw);\n    return seen;\n}\n")
    S3_FILE = S3_T8 + S3_T17 % "abort" + S3_T17 % "reabort"
    s3 = {"twai_port_ll_esp32c3.c": None, "twai_port_ll_esp32s3.c": S3_FILE}
    pro_board = os.path.join(TMP, "managed_components", "vtrux__wican_pro", "board.h")

    def pro(port=s3, board_text="#define BOARD 2\n", **kw):
        """A Pro build's project (board_text None: its board's component taken out since), and
        the files its compiles read."""
        project(port=port, target="esp32s3", **kw)
        if board_text is not None:
            os.makedirs(os.path.dirname(pro_board))
            with open(pro_board, "w") as fh:
                fh.write(board_text)
        return [p.replace("ll_esp32c3", "ll_esp32s3") for p in product_record() if not p.startswith(BOARD)] + [pro_board]

    for label, names in (("the project's list names the OBD's board", NAMES), ("it names both boards", NAMES + ("vtrux/wican_pro",))):
        r = both(deps(pro(names=names)))
        case("a Pro build, %s: both rows pass, the Pro's board in the scan, the S3's register file" % label,
             r[OWNER][0] is True and "in 12 files" in r[OWNER][1] and r[ABORT][0] is True
             and "twai_port_ll_esp32s3.c" in r[ABORT][1], (r[OWNER][1], r[ABORT][1]))
    project(names=NAMES + ("vtrux/wican_pro",))
    r = both(deps(product_record()))
    case("an OBD build, the list naming both boards: both rows pass", r[OWNER][0] is True and r[ABORT][0] is True,
         r[OWNER][1])
    r = both(deps(pro(board_text="static inline void t(void) { twai_transmit(0, 0); }\n")))
    case("twai_transmit in the Pro's board component fails the owner row, naming it",
         r[OWNER][0] is False and "vtrux__wican_pro/board.h" in r[OWNER][1], r[OWNER][1])
    r = both(deps(pro(board_text=None)))
    case("the Pro's board taken out of managed_components/ since the build: both rows NO REF, naming the file",
         r[OWNER][0] is None and r[OWNER][2] and "vtrux__wican_pro/board.h" in r[OWNER][1] and r[ABORT][0] is None,
         r[OWNER][1])
    rec = pro(port={"twai_port_ll_esp32s3.c": "int twai_port_abort_if_awaiting(void) { return 0; }\n"})
    r = both(deps(rec + [os.path.join(TPORT, "twai_port_ll_esp32c3.c")]))
    case("a Pro build with the abort in the C3's register file only: the abort row fails",
         r[ABORT][0] is False and "twai_port_ll_esp32c3.c x1" in r[ABORT][1], r[ABORT][1])
    # The S3's two more sites, the kept-driver switch's (spec 12.4, user, 2026-12-29, Q179)
    def s3_file(text):
        return dict(s3, **{"twai_port_ll_esp32s3.c": text})
    r = both(deps(pro()))
    case("a Pro build: the row names T17's two sites and says that no source names the setting",
         r[ABORT][0] is True and "twai_port_ll_abort and twai_port_ll_reabort" in r[ABORT][1]
         and "no other source names kept_driver_switch" in r[ABORT][1], r[ABORT][1])
    r = both(deps(pro(port=s3_file(S3_T8))))
    case("a Pro build with T8's site only passes", r[ABORT][0] is True and "T17" not in r[ABORT][1], r[ABORT][1])
    setting = "void port(void) {\n    c.kept_driver_switch = true;\n}\n"
    r = both(deps(pro(main={"gen_inhibit.c": GI_C + setting})))
    case("a Pro build, gen_inhibit.c setting kept_driver_switch: fails, naming the file and the sites",
         r[ABORT][0] is False and "main/gen_inhibit.c names kept_driver_switch" in r[ABORT][1]
         and "twai_port_ll_reabort" in r[ABORT][1], r[ABORT][1])
    r = both(deps(pro(main={"gi_port.h": "#define PORT_INIT { .kept_driver_switch = true }\n"})))
    case("... or a header of main/", r[ABORT][0] is False and "main/gi_port.h" in r[ABORT][1], r[ABORT][1])
    r = both(deps(pro(main={"gen_inhibit.c": GI_C + "// c.kept_driver_switch = true;\n/* kept_driver_switch\n   is false */\n"})))
    case("... a comment about it does not count", r[ABORT][0] is True, r[ABORT][1])
    r = both(deps(pro(port=dict(s3, **{"twai_port.h": "int twai_port_send(void);\nbool kept_driver_switch;\n"}))))
    case("... nor twai_port's own definition of it", r[ABORT][0] is True, r[ABORT][1])
    for label, text, words in (
            ("a fourth site, in another function of the S3's file", S3_FILE + S3_T17 % "other", "twai_port_ll_other"),
            ("T17's abort twice in one function", S3_T8 + S3_T17 % "abort" + S3_T17 % "abort", "x3"),
            ("T8's function twice", S3_T8 + S3_T8, "x2"),
            ("T17's sites and not T8's", S3_T17 % "abort" + S3_T17 % "reabort", "abort_if_awaiting_raw"),
            ("a site in a macro", S3_FILE + "#define ABORT(hw) twai_ll_set_cmd_abort_tx(hw)\n", "no function")):
        r = both(deps(pro(port=s3_file(text))))
        case("a Pro build, %s: fails" % label, r[ABORT][0] is False and words in r[ABORT][1], r[ABORT][1])
    project(port={"twai_port_ll_esp32c3.c": PORT["twai_port_ll_esp32c3.c"] + S3_T17 % "abort"})
    r = both(deps(product_record()))
    case("an OBD build with a T17 site: fails, the OBD keeps one", r[ABORT][0] is False and "twai_port_ll_abort" in r[ABORT][1],
         r[ABORT][1])
    for target in ("esp32", None):
        project(target=target)
        r = both(deps(product_record()))
        case("a build for chip %r: both rows NO REF" % target,
             r[OWNER][0] is None and r[OWNER][2] and r[ABORT][0] is None, r[OWNER][1])

    project()
    ok, d, ref = wifi_row()
    case("WiFi row: vtrux/wican's wifi_network.c with a live call passes, naming it",
         ok is True and not ref and "vtrux/wican" in d, d)
    project(stock={"wifi_network.c": "void wifi(void) {\n    // esp_wifi_set_storage(WIFI_STORAGE_RAM);\n}\n"})
    ok, d, ref = wifi_row()
    case("WiFi row: a commented-out call fails", ok is False, d)
    project(stock={"wifi_network.c": None}, main={"wifi_network.c": WIFI_LIVE})
    ok, d, ref = wifi_row()
    case("WiFi row: no file in vtrux/wican is NO REF, and main/'s old copy does not rescue it",
         ok is None and ref, d)
    project(names=("vtrux/wican_v3", "vtrux/debug_logs"))
    ok, d, ref = wifi_row()
    case("WiFi row: vtrux/wican not a shared component is NO REF", ok is None and ref, d)
    # the web server's move (shared tag 2026.12.04.5): wifi_network.c is vtrux/web_ota's
    moved = NAMES + ("vtrux/web_ota",)
    project(names=moved, stock={"wifi_network.c": None}, web_ota={"wifi_network.c": WIFI_LIVE})
    ok, d, ref = wifi_row()
    case("WiFi row: with vtrux/web_ota listed, its wifi_network.c with a live call passes, naming it",
         ok is True and not ref and "vtrux/web_ota" in d, d)
    project(names=moved, stock={"wifi_network.c": None},
            web_ota={"wifi_network.c": "void wifi(void) {\n    // esp_wifi_set_storage(WIFI_STORAGE_RAM);\n}\n"})
    ok, d, ref = wifi_row()
    case("WiFi row: with vtrux/web_ota listed, a commented-out call there fails", ok is False, d)
    project(names=moved, web_ota={"web_ota.c": "void w(void) { }\n"})
    ok, d, ref = wifi_row()
    case("WiFi row: with vtrux/web_ota listed and no file in it, NO REF naming it; "
         "vtrux/wican's copy does not rescue it",
         ok is None and ref and "vtrux/web_ota" in d, d)
    project(stock={"wifi_network.c": None}, web_ota={"wifi_network.c": WIFI_LIVE})
    ok, d, ref = wifi_row()
    case("WiFi row: a vtrux/web_ota copy the project does not list is not read (NO REF on vtrux/wican)",
         ok is None and ref and "vtrux/wican" in d, d)

    # port step 1b: the RX depth is gen_inhibit.c's (spec 3.3, 5.1 item 1). make_scenarios.RX_DEPTH
    # is the real file's (64), so E4's row is read against it.
    project()
    r = source_rows()
    case("RX rows, product shape: 64, assigned live, E4 equal, all pass and name gen_inhibit.c",
         r[APPLIED][0] is True and r[DEPTH][0] is True and r[E4][0] is True
         and "main/gen_inhibit.c assigns c.rx_queue_len" in r[APPLIED][1], r[APPLIED][1])
    project(main={"gen_inhibit.c": GI_C.replace("RX_QUEUE_LEN    64", "RX_QUEUE_LEN    32")})
    r = source_rows()
    case("RX rows: a depth of 32 fails the depth row and E4's", r[DEPTH][0] is False and r[E4][0] is False
         and "is 32" in r[DEPTH][1], r[DEPTH][1])
    project(main={"gen_inhibit.c": GI_C.replace("    c.rx_queue_len", "    // c.rx_queue_len")})
    r = source_rows()
    case("RX rows: a commented-out assignment fails the applied row", r[APPLIED][0] is False, r[APPLIED][1])
    project(main={"gen_inhibit.c": GI_C.replace("c.rx_queue_len    = GEN_INHIBIT_RX_QUEUE_LEN;",
                                                "c.rx_queue_len    = 32;")})
    r = source_rows()
    case("RX rows: rx_queue_len assigned from something else fails the applied row", r[APPLIED][0] is False,
         r[APPLIED][1])
    project(main={"gen_inhibit.c": GI_C.replace("c.rx_queue_len    = GEN_INHIBIT_RX_QUEUE_LEN;",
                                                "c.rx_queue_len    = GEN_INHIBIT_RX_QUEUE_LEN_MIN;")})
    r = source_rows()
    case("RX rows: ... including a longer name that starts with the constant's", r[APPLIED][0] is False,
         r[APPLIED][1])
    project(main={"gen_inhibit.c": None,
                  "can.c": "#define CAN_RX_QUEUE_LEN 64\nvoid c(void) { g_config.rx_queue_len = CAN_RX_QUEUE_LEN; }\n"})
    r = source_rows()
    case("RX rows: no gen_inhibit.c is NO REF for all three, and an old can.c does not rescue them",
         all(r[k][0] is None and r[k][2] for k in (APPLIED, DEPTH, E4)), r[APPLIED][1])

    gi_paths.remove_tree(TMP)
    fails = 0
    for label, good, detail in checks:
        print("  %-4s %s%s" % ("ok" if good else "FAIL", label, "" if good else "  -- " + str(detail)[:140]))
        fails += not good
    print("PASS" if not fails else "FAIL: %d" % fails)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
