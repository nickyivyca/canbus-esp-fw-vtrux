"""Mutants of the WiCAN jammer's app and boards: the can-fail of its host test.

TEST EQUIPMENT, NOT FOR VEHICLE (wican_test_images SPEC W3).

Each source mutant breaks one behaviour of one of the jammer's own files by
a text substitution that must match exactly once. The host test (Makefile:
three builds of test_wican_jammer.c per board) is built against the
mutated copy and must FAIL on every mutant; the unmutated sources must PASS
first. A mutant of main/wican_jammer.c, the source both boards share, is
given as MAIN= and runs both boards' builds; a mutant of one board's own
file runs that board's builds only (WJAM_BOARD=), given as BOARDSRC= (its
wjam_board_<board>.c) or CONSOLE= (the Pro's console_uart.c).

The board mutants change a copy of the board the Makefile takes from git
(vtrux/<board> at the version ../main/idf_component.yml names) and pass it
as BOARD=, with that board's WJAM_BOARD=. The test's expected pins are the
spec's (SPEC W12: the OBD's TXD GPIO0 and standby GPIO6; the Pro's TXD
GPIO2, standby GPIO38, co-processor reset GPIO41 and USB 5 V output switch
GPIO10), so each must FAIL. An unchanged copy of each board passed as BOARD=
must PASS first, so a kill is not BOARD= itself failing.

jam_pulse, console_usj.c and the X2 fakes are x2_test_images' and have their
own mutants there (x2_test_images/jammer/test/mutate.py); none is mutated
here.

A mutant that makes a test run away is stopped by the fakes' runaway guard,
or by the timeout here, and counts as killed. Copies and builds go in
<worktree>/scratch/wican-jammer-mutants/<pid>/, removed at the end, pass or
fail (AGENTS.md "Files and folders").

    python3.13 -B test/mutate.py          from the jammer folder, or anywhere
Exit 0: the original passes and every mutant fails. Exit 1 otherwise.
"""

import os
import shutil
import stat
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
MAIN_DIR = os.path.join(ROOT, "main")
TIMEOUT_S = 300
BOARDS = ("wican_v3", "wican_pro")

# The jammer's own files a mutant may change: (file in main/, the Makefile
# variable that takes a copy, the board whose builds use it; None: both).
FILES = {
    "wican_jammer.c": ("MAIN", None),
    "wjam_board_wican_v3.c": ("BOARDSRC", "wican_v3"),
    "wjam_board_wican_pro.c": ("BOARDSRC", "wican_pro"),
    "console_uart.c": ("CONSOLE", "wican_pro"),
}

# (name, file in main/, the behaviour it breaks, old text, new text)
MUTANTS = [
    ("standby-first", "wican_jammer.c",
     "the standby line is set up before TXD is recessive",
     "    jam_drive_recessive(s_tx);      /* first */\n\n"
     "    ESP_ERROR_CHECK(wjam_board_start());    /* the Pro: co-processor reset */\n\n"
     "    ESP_ERROR_CHECK(board_can_init(WJAM_CAN_PORT));     /* in standby */\n",
     "    ESP_ERROR_CHECK(board_can_init(WJAM_CAN_PORT));     /* in standby */\n"
     "    jam_drive_recessive(s_tx);      /* first */\n\n"
     "    ESP_ERROR_CHECK(wjam_board_start());    /* the Pro: co-processor reset */\n"),
    ("no-recessive-first", "wican_jammer.c", "TXD is not driven recessive first",
     "    jam_drive_recessive(s_tx);      /* first */\n", "\n"),
    ("board-start-late", "wican_jammer.c",
     "the board's own step (the Pro's co-processor reset) after the standby set-up",
     "    ESP_ERROR_CHECK(wjam_board_start());    /* the Pro: co-processor reset */\n\n"
     "    ESP_ERROR_CHECK(board_can_init(WJAM_CAN_PORT));     /* in standby */\n",
     "    ESP_ERROR_CHECK(board_can_init(WJAM_CAN_PORT));     /* in standby */\n"
     "    ESP_ERROR_CHECK(wjam_board_start());    /* the Pro: co-processor reset */\n"),
    ("no-board-start", "wican_jammer.c", "the board's own step is never run",
     "    ESP_ERROR_CHECK(wjam_board_start());    /* the Pro: co-processor reset */\n",
     "\n"),
    ("normal-early", "wican_jammer.c", "the transceiver leaves standby before the tasks",
     "    ESP_ERROR_CHECK(jcon_init());\n",
     "    s_stby_err = board_can_standby(WJAM_CAN_PORT, false);\n"
     "    ESP_ERROR_CHECK(jcon_init());\n"),
    ("stays-standby", "wican_jammer.c", "the transceiver never leaves standby",
     "s_stby_err = board_can_standby(WJAM_CAN_PORT, false);",
     "s_stby_err = board_can_standby(WJAM_CAN_PORT, true);"),
    ("no-normal", "wican_jammer.c", "the transceiver is never taken out of standby",
     "    s_stby_err = board_can_standby(WJAM_CAN_PORT, false);\n", "\n"),
    ("jam-core-1", "wican_jammer.c", "the jam task asks for core 1, which the C3 lacks",
     "#define JAM_CORE      0", "#define JAM_CORE      1"),
    ("line-core-1", "wican_jammer.c", "the line task asks for core 1",
     "                            NULL, JAM_CORE);",
     "                            NULL, 1);"),
    ("no-nfv", "wican_jammer.c", "the banner's first line lacks NOT FOR VEHICLE",
     "\"%s -- TEST EQUIPMENT, NOT FOR VEHICLE\"",
     "\"%s -- TEST EQUIPMENT\""),
    ("short-elf", "wican_jammer.c", "the banner gives a cut ELF hash",
     "esp_app_get_elf_sha256(elf, sizeof elf);",
     "esp_app_get_elf_sha256(elf, 10);"),
    ("board-key-fixed", "wican_jammer.c", "the banner names the OBD on every board",
     "               wjam_board_key, board_hw_name(),",
     "               \"wican_v3\", board_hw_name(),"),
    ("transceiver-lie", "wican_jammer.c",
     "the banner says normal though leaving standby failed",
     "s_stby_err == ESP_OK ? \"normal\" : \"standby_failed\"",
     "s_stby_err != ESP_OK ? \"normal\" : \"standby_failed\""),
    ("no-banner-wait", "wican_jammer.c", "the banner comes before the 300 ms wait",
     "    vTaskDelay(pdMS_TO_TICKS(300));\n    wjam_banner();\n",
     "    wjam_banner();\n"),
    ("no-id", "wican_jammer.c", "ID is not handled",
     "if (!strncmp(s, \"ID\", 2)", "if (!strncmp(s, \"IX\", 2)"),
    ("id-prefix", "wican_jammer.c", "IDX is taken as ID",
     "(s[2] == 0 || s[2] == ' ' || s[2] == '\\t')", "1"),
    ("no-unknown", "wican_jammer.c", "an unknown word gets no reply",
     "    if (jam_line(line) == JAM_LINE_NOT_MINE) jcon_line(\"ERR unknown_command\");",
     "    (void)jam_line(line);"),
    ("cr-kept", "wican_jammer.c", "'\\r' is kept in the line",
     "        if (ch == '\\r') continue;\n", "\n"),
    ("short-line", "wican_jammer.c", "a line is cut at 31 characters, not 63",
     "} else if (s_len < sizeof s_buf - 1) {",
     "} else if (s_len < sizeof s_buf / 2 - 1) {"),
    # the boards' own files (SPEC W1, W12)
    ("v3-key-pro", "wjam_board_wican_v3.c", "the OBD's build names the Pro",
     "const char wjam_board_key[] = \"wican_v3\";",
     "const char wjam_board_key[] = \"wican_pro\";"),
    ("pro-key-v3", "wjam_board_wican_pro.c", "the Pro's build names the OBD",
     "const char wjam_board_key[] = \"wican_pro\";",
     "const char wjam_board_key[] = \"wican_v3\";"),
    ("pro-no-reset", "wjam_board_wican_pro.c",
     "the Pro's co-processor is not held in reset",
     "    return board_obd_reset(true);", "    return ESP_OK;"),
    ("pro-reset-run", "wjam_board_wican_pro.c",
     "the Pro's co-processor is let run",
     "    return board_obd_reset(true);", "    return board_obd_reset(false);"),
    ("pro-usb-s3", "wjam_board_wican_pro.c",
     "the Pro's USB switch is set to the S3",
     "    return board_obd_reset(true);",
     "    board_usb_select(BOARD_USB_S3);\n    return board_obd_reset(true);"),
    ("pro-usb-ch342f", "wjam_board_wican_pro.c",
     "the Pro's USB switch is driven, even to its default side",
     "    return board_obd_reset(true);",
     "    board_usb_select(BOARD_USB_CH342F);\n    return board_obd_reset(true);"),
    ("uart-baud", "console_uart.c", "the Pro's console at 9600 baud",
     "#define JCON_BAUD 115200", "#define JCON_BAUD 9600"),
    ("uart-1", "console_uart.c", "the Pro's console on UART1",
     "#define JCON_UART UART_NUM_0", "#define JCON_UART 1"),
    ("uart-no-config", "console_uart.c", "the Pro's UART not configured",
     "    esp_err_t e = uart_param_config(JCON_UART, &c);",
     "    esp_err_t e = ESP_OK;"),
    ("uart-read-full", "console_uart.c",
     "the Pro's console read waits for a full buffer (the first boot's fault)",
     "    int got = uart_read_bytes(JCON_UART, buf, 1, wait);",
     "    return uart_read_bytes(JCON_UART, buf, (uint32_t)n, wait);\n"
     "    int got = uart_read_bytes(JCON_UART, buf, 1, wait);"),
    ("uart-read-one", "console_uart.c",
     "the Pro's console read gives one byte, not what is buffered",
     "    if (more > 0) {", "    if (0) {"),
    ("uart-bare-end", "console_uart.c",
     "a line end inside the text starts a line without the prefix",
     "        line[n++] = (ch == '\\r' || ch == '\\n') ? ' ' : ch;",
     "        line[n++] = ch;"),
    ("uart-no-prefix", "console_uart.c", "the Pro's lines lack the prefix",
     "    size_t n = strlen(CONSOLE_PREFIX);\n    memcpy(line, CONSOLE_PREFIX, n);\n",
     "    size_t n = 0;\n"),
]

# (name, board, board file, the behaviour it breaks, old text, new text)
BOARD_MUTANTS = [
    ("v3-tx-1", "wican_v3", "include/board_pins.h", "TXD on GPIO1, not GPIO0",
     "#define TX_GPIO_NUM                 0",
     "#define TX_GPIO_NUM                 1"),
    ("v3-stby-5", "wican_v3", "include/board_pins.h", "standby on GPIO5, not GPIO6",
     "#define CAN_STDBY_GPIO_NUM          6",
     "#define CAN_STDBY_GPIO_NUM          5"),
    ("v3-init-normal", "wican_v3", "board.c", "board_can_init leaves standby at once",
     "gpio_set_level(CAN_STDBY_GPIO_NUM, 1);",
     "gpio_set_level(CAN_STDBY_GPIO_NUM, 0);"),
    ("v3-standby-inverted", "wican_v3", "board.c",
     "board_can_standby(off) drives the line high",
     "REG_WRITE(on ? GPIO_OUT_W1TS_REG : GPIO_OUT_W1TC_REG,",
     "REG_WRITE(on ? GPIO_OUT_W1TC_REG : GPIO_OUT_W1TS_REG,"),
    ("pro-tx-1", "wican_pro", "include/board_pins.h", "TXD on GPIO1, not GPIO2",
     "#define TX_GPIO_NUM                 2",
     "#define TX_GPIO_NUM                 1"),
    ("pro-stby-39", "wican_pro", "include/board_pins.h",
     "standby on GPIO39, not GPIO38",
     "#define CAN_STDBY_GPIO_NUM          38",
     "#define CAN_STDBY_GPIO_NUM          39"),
    ("pro-reset-42", "wican_pro", "include/board_pins.h",
     "the co-processor's reset on GPIO42, not GPIO41",
     "#define OBD_RESET_PIN               41",
     "#define OBD_RESET_PIN               42"),
    ("pro-5v-11", "wican_pro", "include/board_pins.h",
     "the USB 5 V output switch on GPIO11 (the USB switch), not GPIO10",
     "#define USB_5V_OUT_EN_GPIO_NUM      10",
     "#define USB_5V_OUT_EN_GPIO_NUM      11"),
    ("pro-5v-on", "wican_pro", "board.c",
     "the start-up call drives GPIO10 high: the board drives the cable's 5 V",
     "    set_output((gpio_num_t)USB_5V_OUT_EN_GPIO_NUM, 0);",
     "    set_output((gpio_num_t)USB_5V_OUT_EN_GPIO_NUM, 1);"),
    ("pro-no-start-up", "wican_pro", "board.c",
     "no start-up call: GPIO10 left to its pull-up",
     "__attribute__((constructor))\n", ""),
    ("pro-init-normal", "wican_pro", "board.c", "board_can_init leaves standby at once",
     "gpio_set_level(CAN_STDBY_GPIO_NUM, 1);",
     "gpio_set_level(CAN_STDBY_GPIO_NUM, 0);"),
    ("pro-standby-out0", "wican_pro", "board.c",
     "board_can_standby writes the GPIO0-31 registers, not GPIO32-53's",
     "REG_WRITE(on ? GPIO_OUT1_W1TS_REG : GPIO_OUT1_W1TC_REG,",
     "REG_WRITE(on ? GPIO_OUT_W1TS_REG : GPIO_OUT_W1TC_REG,"),
    ("pro-standby-inverted", "wican_pro", "board.c",
     "board_can_standby(off) drives the line high",
     "REG_WRITE(on ? GPIO_OUT1_W1TS_REG : GPIO_OUT1_W1TC_REG,",
     "REG_WRITE(on ? GPIO_OUT1_W1TC_REG : GPIO_OUT1_W1TS_REG,"),
    ("pro-reset-inverted", "wican_pro", "board.c",
     "board_obd_reset(true) lets the co-processor run",
     "    return drive((gpio_num_t)OBD_RESET_PIN, hold ? 0 : 1);",
     "    return drive((gpio_num_t)OBD_RESET_PIN, hold ? 1 : 0);"),
]


def worktree_root():
    r = subprocess.run(["git", "-C", HERE, "rev-parse", "--show-toplevel"],
                       capture_output=True, text=True, check=True)
    return r.stdout.strip()


def ignored(root, path):
    r = subprocess.run(["git", "-C", root, "check-ignore", "-q", path])
    return r.returncode == 0


def remove(path):
    def onerror(func, p, exc):
        try:
            os.chmod(p, stat.S_IWRITE)
            func(p)
        except OSError as e:
            print("COULD NOT REMOVE %s: %s" % (p, e))
    if os.path.exists(path):
        shutil.rmtree(path, onerror=onerror)


def run_tests(overrides, out):
    args = ["make", "-s", "-C", HERE, "OUT=" + out]
    args += ["%s=%s" % kv for kv in overrides.items()]
    try:
        r = subprocess.run(args, capture_output=True, text=True,
                           timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return 124, "timed out after %d s" % TIMEOUT_S
    return r.returncode, r.stdout + r.stderr


def report(name, rc, what):
    if rc == 0:
        print("%-24s SURVIVED: %s" % (name, what))
        return 1
    how = "timeout" if rc == 124 else "killed"
    print("%-24s %-7s (%s)" % (name, how, what))
    return 0


def main():
    root = worktree_root()
    scratch = os.path.join(root, "scratch", "wican-jammer-mutants",
                           str(os.getpid()))
    if not ignored(root, scratch):
        print("REFUSED: %s is not ignored by git (scratch/ must be)" % scratch)
        return 1
    originals = {}
    for name in FILES:
        with open(os.path.join(MAIN_DIR, name), encoding="utf-8",
                  newline="") as f:
            originals[name] = f.read()
    bad = 0
    try:
        os.makedirs(scratch)
        rc, text = run_tests({}, os.path.join(scratch, "original"))
        if rc != 0:
            print("ORIGINAL FAILS: the host test must pass on the unmutated "
                  "sources")
            print(text)
            return 1
        print("%-24s PASS (as it must)" % "original")
        git_boards = {}
        for b in BOARDS:
            d = os.path.join(scratch, "original", b)
            found = [x for x in os.listdir(d) if x.startswith("board-")]
            if len(found) != 1:
                print("NO GIT BOARD: the original build of %s holds %d board "
                      "folders, not 1" % (b, len(found)))
                return 1
            git_boards[b] = os.path.join(d, found[0])
            same = os.path.join(scratch, "board-copy-" + b)
            shutil.copytree(git_boards[b], os.path.join(same, "board"))
            rc, text = run_tests({"WJAM_BOARD": b,
                                  "BOARD": os.path.join(same, "board")},
                                 os.path.join(same, "build"))
            if rc != 0:
                print("BOARD COPY FAILS: the test must pass on an unchanged "
                      "copy of the git board %s given as BOARD=" % b)
                print(text)
                return 1
            print("%-24s PASS (as it must)" % ("board-copy-" + b))
        for name, fname, what, old, new in MUTANTS:
            count = originals[fname].count(old)
            if count != 1:
                print("%-24s BROKEN MUTANT: its text matches %d times in %s, "
                      "not once" % (name, count, fname))
                bad += 1
                continue
            var, board = FILES[fname]
            d = os.path.join(scratch, name)
            os.makedirs(d)
            src = os.path.join(d, fname)
            with open(src, "w", encoding="utf-8", newline="") as f:
                f.write(originals[fname].replace(old, new))
            overrides = {var: src}
            if board:
                overrides["WJAM_BOARD"] = board
            rc, _ = run_tests(overrides, os.path.join(d, "build"))
            bad += report(name, rc, what)
        for name, b, rel, what, old, new in BOARD_MUTANTS:
            with open(os.path.join(git_boards[b], rel), encoding="utf-8",
                      newline="") as f:
                text = f.read()
            count = text.count(old)
            if count != 1:
                print("%-24s BROKEN MUTANT: its text matches %d times in %s's "
                      "%s, not once" % (name, count, b, rel))
                bad += 1
                continue
            d = os.path.join(scratch, name)
            board = os.path.join(d, "board")
            shutil.copytree(git_boards[b], board)
            with open(os.path.join(board, rel), "w", encoding="utf-8",
                      newline="") as f:
                f.write(text.replace(old, new))
            rc, _ = run_tests({"WJAM_BOARD": b, "BOARD": board},
                              os.path.join(d, "build"))
            bad += report(name, rc, what)
    finally:
        remove(scratch)
        try:
            os.rmdir(os.path.dirname(scratch))
        except OSError:
            pass    # another run's folder is still there, or it is gone
    print()
    total = len(MUTANTS) + len(BOARD_MUTANTS)
    if bad:
        print("%d of %d mutants survived or are broken" % (bad, total))
        return 1
    print("all %d mutants killed (%d of the jammer's files, %d of the boards)"
          % (total, len(MUTANTS), len(BOARD_MUTANTS)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
