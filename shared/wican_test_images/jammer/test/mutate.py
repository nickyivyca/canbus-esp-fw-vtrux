"""Mutants of the WiCAN jammer's app and board: the can-fail of its host test.

TEST EQUIPMENT, NOT FOR VEHICLE (wican_test_images SPEC W3).

Each source mutant breaks one behaviour of main/wican_jammer.c by a text
substitution that must match exactly once. The host test (Makefile: three
builds of test_wican_jammer.c) is built against the mutated copy, given as
MAIN=, and must FAIL on every mutant; the unmutated source must PASS first.

The board mutants change a copy of the board the Makefile takes from git
(vtrux/wican_v3 at the version ../main/idf_component.yml names) and pass it
as BOARD=. The test's expected pins are the spec's (SPEC W12: TXD GPIO0,
standby GPIO6), so each must FAIL. An unchanged copy passed as BOARD= must
PASS first, so a kill is not BOARD= itself failing.

jam_pulse, console_usj.c and the fakes are x2_test_images' and have their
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
MAIN = os.path.join(ROOT, "main", "wican_jammer.c")
TIMEOUT_S = 300

# (name, the behaviour it breaks, old text, new text)
MUTANTS = [
    ("standby-first", "the standby line is set up before TXD is recessive",
     "    jam_drive_recessive(s_tx);      /* first */\n\n"
     "    ESP_ERROR_CHECK(board_can_init(WJAM_CAN_PORT));     /* in standby */\n",
     "    ESP_ERROR_CHECK(board_can_init(WJAM_CAN_PORT));     /* in standby */\n"
     "    jam_drive_recessive(s_tx);      /* first */\n"),
    ("no-recessive-first", "TXD is not driven recessive first",
     "    jam_drive_recessive(s_tx);      /* first */\n", "\n"),
    ("normal-early", "the transceiver leaves standby before the tasks",
     "    ESP_ERROR_CHECK(jcon_init());\n",
     "    s_stby_err = board_can_standby(WJAM_CAN_PORT, false);\n"
     "    ESP_ERROR_CHECK(jcon_init());\n"),
    ("stays-standby", "the transceiver never leaves standby",
     "s_stby_err = board_can_standby(WJAM_CAN_PORT, false);",
     "s_stby_err = board_can_standby(WJAM_CAN_PORT, true);"),
    ("no-normal", "the transceiver is never taken out of standby",
     "    s_stby_err = board_can_standby(WJAM_CAN_PORT, false);\n", "\n"),
    ("jam-core-1", "the jam task asks for core 1, which the C3 lacks",
     "#define JAM_CORE      0", "#define JAM_CORE      1"),
    ("line-core-1", "the line task asks for core 1",
     "                            NULL, JAM_CORE);",
     "                            NULL, 1);"),
    ("no-nfv", "the banner's first line lacks NOT FOR VEHICLE",
     "\"%s -- TEST EQUIPMENT, NOT FOR VEHICLE\"",
     "\"%s -- TEST EQUIPMENT\""),
    ("short-elf", "the banner gives a cut ELF hash",
     "esp_app_get_elf_sha256(elf, sizeof elf);",
     "esp_app_get_elf_sha256(elf, 10);"),
    ("transceiver-lie", "the banner says normal though leaving standby failed",
     "s_stby_err == ESP_OK ? \"normal\" : \"standby_failed\"",
     "s_stby_err != ESP_OK ? \"normal\" : \"standby_failed\""),
    ("no-banner-wait", "the banner comes before the 300 ms wait",
     "    vTaskDelay(pdMS_TO_TICKS(300));\n    wjam_banner();\n",
     "    wjam_banner();\n"),
    ("no-id", "ID is not handled",
     "if (!strncmp(s, \"ID\", 2)", "if (!strncmp(s, \"IX\", 2)"),
    ("id-prefix", "IDX is taken as ID",
     "(s[2] == 0 || s[2] == ' ' || s[2] == '\\t')", "1"),
    ("no-unknown", "an unknown word gets no reply",
     "    if (jam_line(line) == JAM_LINE_NOT_MINE) jcon_line(\"ERR unknown_command\");",
     "    (void)jam_line(line);"),
    ("cr-kept", "'\\r' is kept in the line",
     "        if (ch == '\\r') continue;\n", "\n"),
    ("short-line", "a line is cut at 31 characters, not 63",
     "} else if (s_len < sizeof s_buf - 1) {",
     "} else if (s_len < sizeof s_buf / 2 - 1) {"),
]

# (name, board file, the behaviour it breaks, old text, new text)
BOARD_MUTANTS = [
    ("board-tx-1", "include/board_pins.h", "TXD on GPIO1, not GPIO0",
     "#define TX_GPIO_NUM                 0",
     "#define TX_GPIO_NUM                 1"),
    ("board-stby-5", "include/board_pins.h", "standby on GPIO5, not GPIO6",
     "#define CAN_STDBY_GPIO_NUM          6",
     "#define CAN_STDBY_GPIO_NUM          5"),
    ("board-init-normal", "board.c", "board_can_init leaves standby at once",
     "gpio_set_level(CAN_STDBY_GPIO_NUM, 1);",
     "gpio_set_level(CAN_STDBY_GPIO_NUM, 0);"),
    ("board-standby-inverted", "board.c",
     "board_can_standby(off) drives the line high",
     "REG_WRITE(on ? GPIO_OUT_W1TS_REG : GPIO_OUT_W1TC_REG,",
     "REG_WRITE(on ? GPIO_OUT_W1TC_REG : GPIO_OUT_W1TS_REG,"),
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
    with open(MAIN, encoding="utf-8", newline="") as f:
        original = f.read()
    bad = 0
    try:
        os.makedirs(scratch)
        rc, text = run_tests({}, os.path.join(scratch, "original"))
        if rc != 0:
            print("ORIGINAL FAILS: the host test must pass on the unmutated "
                  "source")
            print(text)
            return 1
        print("%-24s PASS (as it must)" % "original")
        boards = [d for d in os.listdir(os.path.join(scratch, "original"))
                  if d.startswith("board-")]
        if len(boards) != 1:
            print("NO GIT BOARD: the original build holds %d board folders, "
                  "not 1" % len(boards))
            return 1
        git_board = os.path.join(scratch, "original", boards[0])
        same = os.path.join(scratch, "board-copy")
        shutil.copytree(git_board, os.path.join(same, "board"))
        rc, text = run_tests({"BOARD": os.path.join(same, "board")},
                             os.path.join(same, "build"))
        if rc != 0:
            print("BOARD COPY FAILS: the test must pass on an unchanged copy "
                  "of the git board given as BOARD=")
            print(text)
            return 1
        print("%-24s PASS (as it must)" % "board-copy")
        for name, what, old, new in MUTANTS:
            count = original.count(old)
            if count != 1:
                print("%-24s BROKEN MUTANT: its text matches %d times, not "
                      "once" % (name, count))
                bad += 1
                continue
            d = os.path.join(scratch, name)
            os.makedirs(d)
            src = os.path.join(d, "wican_jammer.c")
            with open(src, "w", encoding="utf-8", newline="") as f:
                f.write(original.replace(old, new))
            rc, _ = run_tests({"MAIN": src}, os.path.join(d, "build"))
            bad += report(name, rc, what)
        for name, rel, what, old, new in BOARD_MUTANTS:
            with open(os.path.join(git_board, rel), encoding="utf-8",
                      newline="") as f:
                text = f.read()
            count = text.count(old)
            if count != 1:
                print("%-24s BROKEN MUTANT: its text matches %d times in %s, "
                      "not once" % (name, count, rel))
                bad += 1
                continue
            d = os.path.join(scratch, name)
            board = os.path.join(d, "board")
            shutil.copytree(git_board, board)
            with open(os.path.join(board, rel), "w", encoding="utf-8",
                      newline="") as f:
                f.write(text.replace(old, new))
            rc, _ = run_tests({"BOARD": board}, os.path.join(d, "build"))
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
    print("all %d mutants killed (%d of the app, %d boards)"
          % (total, len(MUTANTS), len(BOARD_MUTANTS)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
