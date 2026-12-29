#!/usr/bin/env python3
"""Tests build_output.py's partition-table row against the image's own build dir.

Gen-inhibit tester, 2026-10-08. The row used to read build/ whatever image it
was given, so an image built with -B build-tester-<sha> failed it ("no
build/partition_table/partition-table.bin") although its own table was
byte-identical to stock. Three cases, each in a throwaway build dir:

  matching table beside the image   -> ok
  a table that differs by one byte  -> FAIL
  no table beside the image         -> FAIL, naming that dir, not build/

Plus the guard against the old behaviour: with a mismatched table beside the
image, a stock-matching table in build/ must NOT rescue it.

Since port step 1a (2026-10-27) stock is the board's reference table, in the
copy of the board component the build downloaded (gen-inhibit reviewer: one
copy, the board's). Each case's build dir sits in a throwaway project whose
managed_components/vtrux__wican_v3/ holds board.json and the table, copied from
the board's checkout at the tag the project pins (board_ref.py). Two more
cases: no board in managed_components/, and a board.json naming no file, each
NO REF, never a pass.

Two boards since 2026-12-29 (the port to the WiCAN Pro): every case runs for each
board, the build's record naming its chip. With only the other board's component in
managed_components/, or a chip that is no WiCAN board's, the row is NO REF, and one
board's table fails the other board's build.

    python3 test_partition_row.py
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
import board_ref as R                                           # noqa: E402
import build_output as B                                        # noqa: E402

TMP = os.path.join(B.WORKTREE, "scratch", "build-checks", "test_partition_row")   # not beside this file (0d finding 6)
BUILD = os.path.join(TMP, "build")


def project(target, managed, board_folder, board_json=None):
    """TMP as a project with BUILD in it, its record naming the chip `target`, and the board's
    copy in managed_components/<managed>/ (board_folder None: no board)."""
    gi_paths.remove_tree(TMP)
    os.makedirs(os.path.join(BUILD, "partition_table"))
    with open(os.path.join(BUILD, "project_description.json"), "w") as fh:
        json.dump({"project_path": TMP, "target": target}, fh)
    if board_folder is not None:
        dst = os.path.join(TMP, "managed_components", managed)
        os.makedirs(dst)
        board, table = R.read(board_folder)
        shutil.copyfile(table, os.path.join(dst, board["partition_table"]))
        with open(os.path.join(dst, "board.json"), "w") as fh:
            json.dump(board_json or board, fh)


def run(table_bytes):
    """check_partitions() on BUILD holding `table_bytes` (None = no table)."""
    gi_paths.remove_tree(os.path.join(BUILD, "partition_table"))
    os.makedirs(os.path.join(BUILD, "partition_table"))
    if table_bytes is not None:
        with open(os.path.join(BUILD, "partition_table", "partition-table.bin"), "wb") as fh:
            fh.write(table_bytes)
    B.rows.clear()
    B.check_partitions(BUILD)
    (_name, ok, detail, _ref), = B.rows
    return ok, detail


# Spelled here, not taken from board_ref: spec 2's boards and chips, and the component
# manager's folder name for vtrux/<board>.
TWO = (("wican_v3", "esp32c3", "vtrux__wican_v3"), ("wican_pro", "esp32s3", "vtrux__wican_pro"))


def main():
    tables, rc = {}, 0
    for name, _target, _managed in TWO:
        try:
            tag, folder = R.pinned_folder(board=name)
            board, table = R.read(folder)
        except R.BoardRefError as e:
            print("no board to take stock from: %s: cannot test" % e)
            return 2
        tables[name] = (tag, folder, board, open(table, "rb").read())
    for k, (name, target, managed) in enumerate(TWO):
        print("-- %s" % name)
        rc |= one_board(target, managed, TWO[1 - k][2], tables[name], tables[TWO[1 - k][0]])
    return rc


def one_board(target, managed, other_managed, mine, others):
    tag, folder, board, stock = mine
    bad = bytearray(stock)
    bad[0x20] ^= 0x01
    print("stock: %s at %s" % (board["partition_table"], tag))
    cases = [
        ("matching table beside the image -> ok", stock, True, None),
        ("one byte differs -> FAIL", bytes(bad), False, None),
        ("the other board's table -> FAIL", others[3], False, None),
        ("no table beside the image -> FAIL naming its dir", None, False,
         os.path.basename(BUILD)),
    ]
    fails = 0
    try:
        project(target, managed, folder)
        for label, data, want, must_mention in cases:
            ok, detail = run(data)
            good = ok is want and (must_mention is None or must_mention in detail)
            fails += not good
            print("  %-4s %-48s %s" % ("ok" if good else "FAIL", label, detail[:70]))
        # The old code read build/ regardless; a good table there must not
        # rescue a bad one beside the image. Only meaningful if build/ has one.
        repo_table = os.path.join(B.REPO, "build", "partition_table", "partition-table.bin")
        ok, detail = run(bytes(bad))
        good = ok is False
        fails += not good
        print("  %-4s %-48s %s" % ("ok" if good else "FAIL",
                                  "bad table beside image, build/ ignored", detail[:70]))
        if not os.path.exists(repo_table):
            print("       (build/ has no table here, so this case also passes on the old code;"
                  " the 'names its dir' case is the one that fails it)")
        for label, args in (("no board in managed_components/ -> NO REF", (target, managed, None)),
                            ("board.json naming no file -> NO REF",
                             (target, managed, folder, dict(board, partition_table="none.bin"))),
                            ("only the other board's component -> NO REF", (target, other_managed, others[1])),
                            ("a chip no WiCAN board has -> NO REF", ("esp32", managed, folder)),
                            ("a record with no chip -> NO REF", (None, managed, folder))):
            project(*args)
            ok, detail = run(stock)
            good = ok is None and B.rows[0][3] is True
            fails += not good
            print("  %-4s %-48s %s" % ("ok" if good else "FAIL", label, detail[:70]))
    finally:
        gi_paths.remove_tree(TMP)
    print("\n=== %s ===" % ("PASS" if not fails else "FAIL"))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
