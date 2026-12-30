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
  - 0 bus-error frames on the witness from the replay's start to the end, except those after an
    arm (below). So 0 at any disarm: from 0.1 s before its POST to 1.5 s after it, or to the
    next arm's POST if that is sooner (the per-disarm count is recorded);
  - the witness clock is on the hardware stamps (x2_jam_cases.Witness.clocked(); a receipt
    clock makes the run VOID).
COUNTED APART (2026-12-30, the gen-inhibit reviewer's ruling: the row is about disarms):
  bus-error frames from an arm's POST to 0.5 s after its answer. They do not fail that row, and
  the VERDICT line always gives their number, their cycles and their times after the POST.
THE ROW "NO ERROR FRAME AT AN ARM" (spec 12.4, added 2026-12-30, user, Q192): 500 arms from OFF
put 0 error frames on the bus after an arm. With --arm-row the run is judged for it too, on a line
of its own ("ARM ROW"): FAIL on any error frame after an arm, however many arms; VOID with fewer
than 500 arms, a cycle not done, or no witness; else PASS. Every arm here is from OFF. The exit is
then 0 only if both rows pass, and 1 if one fails.
RECORDED, not judged: each disarm's reply, the page's mode after it, the device's 0x051
answers in the 0.5 s before each disarm (it was live and answering) and after it (none
expected: mode 0 releases the bus), the sender's errors.

    GI_WICAN_SSID=... python3.13 -B disarm_wire_bench.py --out <folder> [--cycles 30] [--seed N]
                                                         [--errtime-every N] [--arm-row]
    python3.13 -B disarm_wire_bench.py --judge <record.json>      (a saved run, both rows; no bench)
GI_RUNS_DIR is the default --out (the chain runner's check folder). Writes
disarm_wire_<stamp>.json and its witness file. --errtime-every N (1 to 16, an errtime build
only): GET /gi_errtime before the replay, after every N-th cycle and after the last one, in
mode 0, each to disarm_wire_<stamp>_errtime_<cycles done>.json, for errtime_events.py starts.
Its ring of driver starts holds 16. Exit 2: refused or VOID.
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
ARM_S = 0.5                          # after an arm's answer: its error frames are counted apart
ANSWER_WIN_S = 0.5
SETTLE_S = 0.5                        # after mode 0 reads back, before the next arm
ROW_ARMS = 500                        # 12.4 "No error frame at an arm"
ERRTIME_RING = 16                     # /gi_errtime's "starts" rows; one driver start per arm


# ------------------------------------------------------------------ analysis (no bench)

def device_answers(frames, t0, t1):
    """The device's 0x051 in [t0, t1): byte-identical to the VCM's next one, so told apart by
    content (x2_jam_cases.split_0x051's rule). frames: [(t, id, hex)]."""
    import x2_jam_cases as XJ
    _vcm, dev = XJ.split_0x051(frames, t0, t1)
    return len(dev)


def place(t, cycles):
    """Where an error frame at t belongs: ("disarm", index), ("arm", index) or ("elsewhere", None).
    A disarm's window ends at the next arm's POST. A disarm comes first, then an arm."""
    for n, c in enumerate(cycles):
        tp = c.get("disarm_posted")
        nxt = cycles[n + 1].get("arm_posted") if n + 1 < len(cycles) else None
        if tp is not None and tp - BEFORE_S <= t <= tp + AFTER_S and (nxt is None or t < nxt):
            return "disarm", n
    for n, c in enumerate(cycles):
        ta = c.get("arm_posted")
        if ta is not None and ta <= t <= (c.get("arm_posted_done") or ta) + ARM_S:
            return "arm", n
    return "elsewhere", None


def analyse(cycles, frames, errs, t_start, t_end):
    """{cycles judged, errors total, at a disarm, after an arm and elsewhere, answers before/after,
    verdict, why}."""
    errs = [t for t in errs if t_start <= t <= t_end]
    at = [(t,) + place(t, cycles) for t in errs]
    after_arm = [(t, n) for t, w, n in at if w == "arm"]
    out = {"errors_total": len(errs), "errors_judged": len(errs) - len(after_arm),
           "errors_elsewhere": sum(1 for _t, w, _n in at if w == "elsewhere"),
           "errors_after_arm": [{"k": cycles[n]["k"], "after_post_ms": round(1e3 * (t - cycles[n]["arm_posted"]), 1)}
                                for t, n in after_arm], "per_cycle": []}
    arm_text = "after an arm, counted apart: %d%s" % (len(after_arm), "".join(
        ", cycle %(k)d %(after_post_ms).1f ms" % e for e in out["errors_after_arm"]))
    for i, c in enumerate(cycles):
        tp = c.get("disarm_posted")
        row = {"k": c["k"], "live": c.get("live_after_s") is not None, "disarm_posted": tp is not None,
               "errors_after_arm": sum(1 for _t, n in after_arm if n == i)}
        if tp is not None:
            row["errors_near"] = sum(1 for _t, w, n in at if w == "disarm" and n == i)
            row["answers_before"] = device_answers(frames, tp - ANSWER_WIN_S, tp)
            row["answers_after"] = device_answers(frames, tp + ANSWER_WIN_S, tp + AFTER_S)
        out["per_cycle"].append(row)
    done = [r for r in out["per_cycle"] if r["live"] and r["disarm_posted"]]
    out["cycles_done"] = len(done)
    if len(done) < len(cycles) or not cycles:
        out["verdict"] = "VOID"
        out["why"] = "%d of %d cycles went live and were disarmed" % (len(done), len(cycles))
    elif out["errors_judged"]:
        near = [r["k"] for r in done if r.get("errors_near")]
        out["verdict"] = "FAIL"
        out["why"] = "%d bus-error frame(s) on the witness; near the disarms of cycles %s; elsewhere %d" % (
            out["errors_judged"], near or "none", out["errors_elsewhere"])
    else:
        out["verdict"] = "PASS"
        out["why"] = "%d disarms from live INHIBIT, 0 bus-error frames at a disarm or elsewhere" % len(done)
    out["why"] += "; " + arm_text
    return out


def arm_row(an):
    """(verdict, why) of 12.4's row "No error frame at an arm", from analyse()'s result."""
    bad, n = an["errors_after_arm"], an["cycles_done"]
    if an.get("witness_void"):
        return "VOID", an["why"]
    if bad:
        return "FAIL", "%d error frame(s) after an arm in %d arms: %s" % (
            len(bad), n, ", ".join("cycle %(k)d %(after_post_ms).1f ms" % e for e in bad))
    if n < ROW_ARMS or n < len(an["per_cycle"]):
        return "VOID", "0 error frames after an arm, but %d of %d cycles done, and the row needs %d arms" % (
            n, len(an["per_cycle"]), ROW_ARMS)
    return "PASS", "0 error frames after an arm in %d arms from OFF" % n


def both_rows(disarm, arm):
    """The exit code: 0 both PASS, 1 one FAILs, 2 else."""
    return 1 if "FAIL" in (disarm, arm) else 0 if (disarm, arm) == ("PASS", "PASS") else 2


def judge(path):
    """Both rows of a saved run, judged again from its record and its witness file."""
    import gzip
    with open(path, encoding="ascii") as fh:
        rec = json.load(fh)
    with gzip.open(os.path.join(os.path.dirname(path), rec["witness_file"]), "rt") as fh:
        wit = json.load(fh)
    an = analyse(rec["cycles"], [tuple(f) for f in wit["frames"]], wit["errs"], rec["replay_start"], rec["replay_end"])
    was = rec["analysis"]
    if was["verdict"] == "VOID" and was["why"].startswith("the witness"):
        an.update(verdict="VOID", why=was["why"], witness_void=True)
    print("%s, elf %s, %d cycles" % (rec["when"], rec["elf_sha256"][:16], len(rec["cycles"])))
    print("VERDICT %s: %s" % (an["verdict"], an["why"]))
    row = arm_row(an)
    print("ARM ROW %s: %s" % row)
    return both_rows(an["verdict"], row[0])


# ------------------------------------------------------------------ bench parts

def post_mode(mode, item, key):
    import lowid_flood_skip_bench as LF
    item[key] = time.time()
    try:
        item[key + "_reply"] = LF.dev_post("/gen_inhibit_set?mode=%d" % mode, timeout=3.0)
    except Exception as e:      # noqa: BLE001  recorded; the page decides
        item[key + "_reply"] = "%s: %s" % (type(e).__name__, e)
    item[key + "_done"] = time.time()


def errtime_due(done, cycles, every):
    """Whether /gi_errtime is read after `done` of `cycles` cycles: every `every`-th and the last."""
    return bool(every) and (done % every == 0 or done == cycles)


def errtime_read(rec, path, done):
    """GET /gi_errtime into <record>_errtime_<cycles done>.json; False when it gave no answer."""
    import errtime_events as EE
    f = "%s_errtime_%03d.json" % (path[:-5], done)
    item = {"cycles_done": done, "file": os.path.basename(f)}
    rec["errtime"].append(item)
    try:
        got = EE.fetch(f, "after %d cycles" % done)
        ok = isinstance(got["answer"], dict) and got["answer"].get("probe") == "gi_errtime"
        item["error"] = None if ok else "http %s, not a /gi_errtime answer" % got["http_status"]
    except Exception as e:      # noqa: BLE001  recorded and printed; the row is judged without it
        ok, item["error"] = False, "%s: %s" % (type(e).__name__, e)
    if not ok:
        print("  /gi_errtime after %d cycles: %s" % (done, item["error"]))
    return ok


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
    rec["errtime"] = []
    if a.errtime_every and not errtime_read(rec, path, 0):
        pol.stop_flag.set()
        print("REFUSED: --errtime-every needs an errtime build's GET /gi_errtime (nothing run)")
        return 2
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
            if errtime_due(k + 1, a.cycles, a.errtime_every):
                errtime_read(rec, path, k + 1)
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
        verdict = {"verdict": "VOID", "why": "the witness: %s: %s" % (type(e).__name__, e), "witness_void": True}
    rec["witness_clock"] = clock
    rec["witness_not_bus_error_frames"] = wit.not_bus_errors
    wpath = os.path.join(a.out, "disarm_wire_%s_witness.json.gz" % stamp)
    XJ.save_witness(wpath, frames, errs, clock)
    rec["witness_file"] = os.path.basename(wpath)
    rec["samples"] = pol.samples
    an = analyse(rec["cycles"], frames, errs, rec["replay_start"], rec["replay_end"])
    if verdict:
        an.update(verdict)
    an["arm_row"] = list(arm_row(an))
    rec["analysis"] = an
    with open(path, "x", encoding="ascii", errors="replace") as fh:
        json.dump(rec, fh, indent=1)
    for r in an["per_cycle"]:
        print("  cycle %(k)d: live %(live)s, errors near the disarm %(e)s, after the arm %(errors_after_arm)d, "
              "device 0x051 before %(b)s / after %(a)s"
              % dict(r, e=r.get("errors_near"), b=r.get("answers_before"), a=r.get("answers_after")))
    print("VERDICT %s: %s" % (an["verdict"], an["why"]))
    if a.arm_row:
        print("ARM ROW %s: %s" % tuple(an["arm_row"]))
    print("wrote", path)
    if a.arm_row:
        return both_rows(an["verdict"], an["arm_row"][0])
    return {"PASS": 0, "FAIL": 1}.get(an["verdict"], 2)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=os.environ.get("GI_RUNS_DIR"))
    ap.add_argument("--cycles", type=int, default=30)
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--errtime-every", type=int, default=0)
    ap.add_argument("--arm-row", action="store_true", help="judge 12.4's row 'No error frame at an arm' too")
    ap.add_argument("--judge", metavar="RECORD")
    a = ap.parse_args(argv)
    if a.judge:
        return judge(a.judge)
    if a.arm_row and a.cycles < ROW_ARMS:
        print("REFUSED: the row needs %d arms: --cycles %d or more" % (ROW_ARMS, ROW_ARMS))
        return 2
    if not 0 <= a.errtime_every <= ERRTIME_RING:
        print("REFUSED: --errtime-every is 1 to %d: the ring of driver starts holds no more" % ERRTIME_RING)
        return 2
    if not a.out:
        print("REFUSED: give --out or GI_RUNS_DIR")
        return 2
    return run(a)


if __name__ == "__main__":
    sys.exit(main())
