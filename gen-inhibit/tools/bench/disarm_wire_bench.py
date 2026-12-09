#!/usr/bin/env python3
"""Spec 12.4 "A disarm waits for the frame on the wire" (added 2026-12-08, user, F5; spec 8.1
rows 5 and 6), the bench half: repeated disarms from a live INHIBIT on the replay put no error
frame on the witness. Gen-inhibit tester, 2026-12-09 (the gen-inhibit reviewer's go of
2026-12-09, user Q44).

ONE RUN: the PCAN replays the interlock slice (lowid_flood_skip_bench.build_stimulus,
vtrux_20260719_190019_T4, key on, looped) at nominal timing; the Kvaser witnesses every frame
and every bus-error frame (normal mode, it ACKs). The page is read back to back over the
hotspot (gi_wifi). Then --cycles times: POST mode 3, wait for inhibit_live on the page, hold a
random 0.3-1.0 s (so the disarm lands at a random phase against the VCM's 0x051 and the
device's answer), POST mode 0, wait until the page reads mode 0. Every disarm is taken from a
live INHIBIT, while answers go out every 10 ms, so some land with an answer on the wire.

JUDGED (exit 0 PASS, 1 FAIL):
  - every cycle went live and its disarm was posted (else VOID, exit 2: the row was not
    exercised that many times);
  - 0 bus-error frames on the witness from the replay's start to the end, and so 0 within
    0.1 s before to 1.5 s after any disarm (the per-disarm count is recorded);
  - the witness clock is on the hardware stamps (x2_jam_cases.Witness.clocked(); a receipt
    clock makes the run VOID).
RECORDED, not judged: each disarm's reply, the page's mode after it, the device's 0x051
answers in the 0.5 s before each disarm (it was live and answering) and after it (none
expected: mode 0 releases the bus), the sender's errors.

    GI_WICAN_SSID=... python3.13 -B disarm_wire_bench.py --out <folder> [--cycles 30] [--seed N]
GI_RUNS_DIR is the default --out (the chain runner's check folder). Writes
disarm_wire_<stamp>.json and its witness file. Exit 2: refused or VOID.
Tested by test_disarm_wire_bench.py (the analysis, no bench).
"""
import argparse
import json
import os
import random
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

MODE_INHIBIT = 3
LIVE_TIMEOUT_S = 15.0
OFF_TIMEOUT_S = 5.0
HOLD_S = (0.3, 1.0)
BEFORE_S, AFTER_S = 0.1, 1.5         # the window around a disarm whose error frames are listed
ANSWER_WIN_S = 0.5
SETTLE_S = 0.5                        # after mode 0 reads back, before the next arm


# ------------------------------------------------------------------ analysis (no bench)

def count_in(ts, lo, hi):
    return sum(1 for t in ts if lo <= t <= hi)


def device_answers(frames, t0, t1):
    """The device's 0x051 in [t0, t1): byte-identical to the VCM's next one, so told apart by
    content (x2_jam_cases.split_0x051's rule). frames: [(t, id, hex)]."""
    import x2_jam_cases as XJ
    _vcm, dev = XJ.split_0x051(frames, t0, t1)
    return len(dev)


def analyse(cycles, frames, errs, t_start, t_end):
    """{cycles judged, errors total, per-cycle errors, answers before/after, verdict, why}."""
    out = {"errors_total": count_in(errs, t_start, t_end), "per_cycle": []}
    for c in cycles:
        tp = c.get("disarm_posted")
        row = {"k": c["k"], "live": c.get("live_after_s") is not None, "disarm_posted": tp is not None}
        if tp is not None:
            row["errors_near"] = count_in(errs, tp - BEFORE_S, tp + AFTER_S)
            row["answers_before"] = device_answers(frames, tp - ANSWER_WIN_S, tp)
            row["answers_after"] = device_answers(frames, tp + ANSWER_WIN_S, tp + AFTER_S)
        out["per_cycle"].append(row)
    done = [r for r in out["per_cycle"] if r["live"] and r["disarm_posted"]]
    out["cycles_done"] = len(done)
    if len(done) < len(cycles) or not cycles:
        out["verdict"] = "VOID"
        out["why"] = "%d of %d cycles went live and were disarmed" % (len(done), len(cycles))
    elif out["errors_total"]:
        near = [r["k"] for r in done if r.get("errors_near")]
        out["verdict"] = "FAIL"
        out["why"] = "%d bus-error frame(s) on the witness; near the disarms of cycles %s" % (
            out["errors_total"], near or "none")
    else:
        out["verdict"] = "PASS"
        out["why"] = "%d disarms from live INHIBIT, 0 bus-error frames on the witness" % len(done)
    return out


# ------------------------------------------------------------------ bench parts

def post_mode(mode, item, key):
    import lowid_flood_skip_bench as LF
    item[key] = time.time()
    try:
        item[key + "_reply"] = LF.dev_post("/gen_inhibit_set?mode=%d" % mode, timeout=3.0)
    except Exception as e:      # noqa: BLE001  recorded; the page decides
        item[key + "_reply"] = "%s: %s" % (type(e).__name__, e)


def wait_page(pol, since, pred, timeout):
    t_end = time.time() + timeout
    while time.time() < t_end:
        s = pol.latest(since)
        if s and pred(s):
            return time.time(), s
        time.sleep(0.05)
    return None, None


def run(a):
    import brownout_sag as BO
    import gi_wifi as GW
    import lowid_flood_skip_bench as LF
    import q29_wrong_timing as Q
    import x2_jam_cases as XJ
    GW.core_pin().use_bench()
    try:
        cfg = GW.from_env()
    except GW.Refused as e:
        print("REFUSED: the page is read over the hotspot through gi_wifi: %s (nothing run)" % e)
        return 2
    rnd = random.Random(a.seed)
    stamp = time.strftime("%Y%m%dT%H%M%S")
    os.makedirs(a.out, exist_ok=True)
    path = os.path.join(a.out, "disarm_wire_%s.json" % stamp)
    rec = {"when": stamp, "tool": "disarm_wire_bench.py", "args": vars(a), "cycles": []}
    pol = BO.Poller()
    pol.start()
    first = BO.recover(pol, time.time() - 1.0, lambda: GW.select(cfg))
    p = pol.latest()
    if not first.get("ok") or (p or {}).get("mode") != 0:
        pol.stop_flag.set()
        print("REFUSED: the WiCAN must answer in mode 0; read mode %s" % (p or {}).get("mode"))
        return 2
    rec["elf_sha256"] = (p.get("elf_sha256") or "").lower()
    stim = LF.build_stimulus()
    rec["stimulus"] = "lowid_flood_skip_bench.build_stimulus (vtrux_20260719_190019_T4 interlock slice, looped)"
    wit = BO.all_witness()
    wit.start()
    time.sleep(1.0)
    snd = Q.Sender(160, stim)
    rec["replay_start"] = time.time()
    snd.start()
    time.sleep(2.0)
    try:
        for k in range(a.cycles):
            c = {"k": k}
            post_mode(MODE_INHIBIT, c, "arm_posted")
            tl, _s = wait_page(pol, c["arm_posted"], lambda s: s.get("inhibit_live"), LIVE_TIMEOUT_S)
            c["live_after_s"] = None if tl is None else round(tl - c["arm_posted"], 2)
            if tl is not None:
                c["hold_s"] = round(rnd.uniform(*HOLD_S), 3)
                time.sleep(c["hold_s"])
                post_mode(0, c, "disarm_posted")
            else:
                post_mode(0, c, "mode0_after_no_live")
            to, s0 = wait_page(pol, time.time(), lambda s: s.get("mode") == 0, OFF_TIMEOUT_S)
            c["mode0_read_after_s"] = None if to is None else round(to - (c.get("disarm_posted")
                                                                            or c["mode0_after_no_live"]), 2)
            c["page_after"] = {k2: (s0 or {}).get(k2) for k2 in ("mode", "bus_on", "abort_latched", "abort_reason")}
            rec["cycles"].append(c)
            print("cycle %d: live after %s s, disarm %s, mode 0 read after %s s" % (
                k, c["live_after_s"], "posted" if c.get("disarm_posted") else "NOT posted",
                c["mode0_read_after_s"]), flush=True)
            time.sleep(SETTLE_S)
    finally:
        rec["replay_end"] = time.time()
        end = {}
        post_mode(0, end, "end_mode0")
        time.sleep(1.0)
        rec["end"] = end
        rec["sender"] = snd.close()
        rec["sender_errs"] = snd.errs
        pol.stop_flag.set()
        pol.join(timeout=5.0)
        wit.close()
    verdict = None
    try:
        frames, errs, clock = wit.closed_clocked()     # closed above: clocked() would read it as dead
    except Exception as e:      # noqa: BLE001  a receipt clock or a dead witness: VOID, never judged
        frames, errs, clock = wit.recorded()
        verdict = {"verdict": "VOID", "why": "the witness: %s: %s" % (type(e).__name__, e)}
    rec["witness_clock"] = clock
    rec["witness_not_bus_error_frames"] = wit.not_bus_errors
    wpath = os.path.join(a.out, "disarm_wire_%s_witness.json.gz" % stamp)
    XJ.save_witness(wpath, frames, errs, clock)
    rec["witness_file"] = os.path.basename(wpath)
    rec["samples"] = pol.samples
    an = analyse(rec["cycles"], frames, errs, rec["replay_start"], rec["replay_end"])
    if verdict:
        an.update(verdict)
    rec["analysis"] = an
    with open(path, "x", encoding="ascii", errors="replace") as fh:
        json.dump(rec, fh, indent=1)
    for r in an["per_cycle"]:
        print("  cycle %(k)d: live %(live)s, errors near the disarm %(e)s, device 0x051 before %(b)s / after %(a)s"
              % dict(r, e=r.get("errors_near"), b=r.get("answers_before"), a=r.get("answers_after")))
    print("VERDICT %s: %s" % (an["verdict"], an["why"]))
    print("wrote", path)
    return {"PASS": 0, "FAIL": 1}.get(an["verdict"], 2)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=os.environ.get("GI_RUNS_DIR"))
    ap.add_argument("--cycles", type=int, default=30)
    ap.add_argument("--seed", type=int, default=None)
    a = ap.parse_args(argv)
    if not a.out:
        print("REFUSED: give --out or GI_RUNS_DIR")
        return 2
    return run(a)


if __name__ == "__main__":
    sys.exit(main())
