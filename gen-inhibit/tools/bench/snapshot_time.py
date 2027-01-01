#!/usr/bin/env python3
"""Spec 11, "A status reading is one snapshot": how long the worker's copy takes. When nothing
interrupts it, a copy must take at most 100 us on the WiCAN OBD (user, 2026-12-31, Q212; it was 50 us)
and at most 200 us on the WiCAN Pro (user, 2026-12-30, Q194). Gen-inhibit tester, 2026-12-30.

    GI_WICAN_BOARD=<board> python3.13 -B snapshot_time.py --out <file.json> [--pages 200]
    GI_WICAN_BOARD=<board> python3.13 -B snapshot_time.py --judge <file.json>

Reads /gen_inhibit back to back in the mode that the device is in, and changes nothing. Each page
shows the time of its own copy (snapshot_us) and of the longest one since boot (snapshot_us_max).

JUDGED: the median of 100 or more copies against the board's limit (the gen-inhibit reviewer's
reading, 2026-12-30: most copies are not interrupted, so the median stands for one that is not. The
shortest is one lucky copy). FAIL over the limit. VOID with fewer copies, with copies that are all 0 us
(no time was taken), or when the mode changed between the pages. The spec's limit holds in each
mode, so a board needs one run in OFF and one in INHIBIT. A page that the worker did not answer
has no copy and is not counted.
RECORDED: the shortest, the longest of the pages read, and snapshot_us_max.

Exit 0 PASS, 1 FAIL, 2 refused or VOID. GI_WICAN_HOST overrides the device's address.
"""
import argparse
import json
import os
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gi_board  # noqa: E402

LIMIT_US = {"wican_v3": 100, "wican_pro": 200}      # spec 11 (Q212, Q194)
MIN_COPIES = 100


def judge(pages, board):
    """(verdict, why, figures) from [{mode, worker_answered, snapshot_us, snapshot_us_max}]"""
    limit = LIMIT_US[board]
    got = [p["snapshot_us"] for p in pages if p.get("worker_answered") is not False and isinstance(p.get("snapshot_us"), int)]
    fig = {"board": board, "limit_us": limit, "pages": len(pages), "copies": len(got),
           "modes": sorted({p.get("mode") for p in pages if p.get("mode") is not None})}
    if len(got) < MIN_COPIES:
        return "VOID", "%d copies in %d pages, and %d are needed" % (len(got), len(pages), MIN_COPIES), fig
    longest = [p["snapshot_us_max"] for p in pages if isinstance(p.get("snapshot_us_max"), int)]
    fig.update(shortest_us=min(got), median_us=statistics.median(got), longest_us=max(got), snapshot_us_max=max(longest) if longest else None)
    text = "the median of %d copies %g us, at most %d allowed on the %s; shortest %d, longest read %d, longest since boot %s; mode %s" % (
        len(got), fig["median_us"], limit, gi_board.named(board)["what"], min(got), max(got), fig["snapshot_us_max"], fig["modes"])
    if len(fig["modes"]) != 1:
        return "VOID", "not one mode: " + text, fig
    if max(got) == 0:
        return "VOID", "every copy reads 0 us: " + text, fig
    return ("PASS" if fig["median_us"] <= limit else "FAIL"), text, fig


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out")
    ap.add_argument("--pages", type=int, default=200)
    ap.add_argument("--judge", metavar="FILE")
    a = ap.parse_args(argv)
    try:
        board = gi_board.wican()["board"]
    except gi_board.Refused as e:
        print("REFUSED: %s" % e)
        return 2
    if a.judge:
        with open(a.judge, encoding="ascii") as fh:
            rec = json.load(fh)
        if rec["board"] != board:
            print("REFUSED: the record is of a %s, and GI_WICAN_BOARD is %s" % (rec["board"], board))
            return 2
    elif not a.out:
        print("REFUSED: give --out or --judge")
        return 2
    else:
        import page_state
        rec = {"when": time.strftime("%Y%m%dT%H%M%S"), "board": board, "elf_sha256": None, "errors": [], "pages": []}
        for _i in range(a.pages):
            try:
                p = page_state.read_page(8.0)
            except Exception as e:      # noqa: BLE001  recorded; too few copies is VOID
                rec["errors"].append(repr(e)[:120])
                time.sleep(0.2)
                continue
            rec["elf_sha256"] = p.get("elf_sha256")
            rec["pages"].append({k: p.get(k) for k in ("mode", "worker_answered", "snapshot_us", "snapshot_us_max", "uptime_ms")})
    verdict, why, fig = judge(rec["pages"], board)
    rec.update(verdict=verdict, why=why, figures=fig)
    if not a.judge:
        with open(a.out, "x", encoding="ascii") as fh:
            json.dump(rec, fh, indent=1)
    print("SNAPSHOT %s: %s (elf %s, %d failed reads)" % (verdict, why, (rec.get("elf_sha256") or "?")[:16], len(rec.get("errors", []))))
    return {"PASS": 0, "FAIL": 1}.get(verdict, 2)


if __name__ == "__main__":
    sys.exit(main())
