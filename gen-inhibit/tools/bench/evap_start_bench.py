#!/usr/bin/env python3
"""An engine start with an evap pending, on the bench (the gen-inhibit reviewer's job of 2026-12-31): is the inhibit live before
the VCM asks for the engine, and is every VCM 0x051 answered while the VCM cranks? Gen-inhibit tester, 2026-12-31.

    GI_WICAN_SSID=... GI_OTA_SETTINGS=... python3.13 -B evap_start_bench.py --case cold --power "<text>" --out <folder>
    python3.13 -B evap_start_bench.py --case rekey --out <folder>
    python3.13 -B evap_start_bench.py --judge <summary.json>          (saved runs; no bench)

THE REPLAYS are reverse-it's runs/evap_<name>_40s.log and evap_<name>_rekey.log, made by evap_replay_prep.py from truck captures: two whole
starts, 20261206 and 20261207, and `short`, the first of them with idle time taken out, so that its first request comes 2.71 s after the
first frame. That is as early as on 2026-10-28, the shortest known. That day's own capture lost most of its frames, and a device rightly stands
down on it (2026-12-31).
  cold    the auto-arm image. The 12 V comes on through the bench supply 1.49 s before the replay's first frame, and at it. The first is
          the truck's case at its shortest: in 30 wakes of the archive the contactors closed 1.49 s after the wake or later, and in
          these captures they are closed from the start. It must pass. The second is harder than the truck: RECORDED, with its margin.
          Run by autoarm_boot_to_live.py, whose output comes on about 0.49 s after the time asked for; the judge reads the real one.
  rekey   the manual image, armed in mode 3 before the replay. The replay holds a real key-off and key-on, and then the start.
          Run by e4_device_calibration.py. It must pass.

JUDGED on the Kvaser's log, by order (provenance_classifier.py: the wire is walked in the replay's own order, so what is over is the
device's. The bytes alone cannot tell: an idle VCM's next frame has the bytes of the answer, and can come 1 ms after the last one):
  - LIVE is the first answer of the device after the start (cold) or the key-on (rekey). An answer is the bytes of the VCM's frame
    before it with B0 0x08, torque zero and the next counter (spec 4);
  - live before the VCM's FIRST request: the first frame of the VCM with a torque or a speed reference (spec 7 condition 6). From
    that frame on the arm gate stays shut, so a device that is late then stays out. The margin is the time between the two;
  - from live until the replayed engine turns (GENE_RotSpd 300 rpm or more, 0x054), each VCM 0x051 has its answer before the VCM's
    next one, and the device sends no other 0x051. The engine turns only in the replay. After it trip 4 is expected, and the answers
    end: RECORDED.
VOID: a frame of the replay is not on the witness before the engine turns; no request in the replay; under 50 requesting frames before
the engine turns (these have 80 and more); for `cold`, an output that came on more than 0.15 s from its place. A FAIL outranks a VOID.
Exit 0 PASS, 1 FAIL, 2 VOID or refused, 3 the supply refused. Tested by test_evap_start_bench.py (no bench)."""
import argparse
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import provenance_classifier as PC  # noqa: E402
DATES = ("short", "20261206", "20261207")
LEAD_S, OUT1_LATE_S, OUT1_TOL_S = 1.49, 0.49, 0.15
TURNING_RPM, MIN_ASKING = 300, 50
SECONDS = {"cold": 15, "rekey": 50}


def answer_to(d):
    """Spec 4: B0 0x08, torque zero, the speed reference mirrored, the next counter."""
    return bytes([0x08, 0x00, 0x80, d[3], d[4], (d[5] + 1) & 0x0F])


def asks(d):
    """Spec 7 condition 6: a torque, or a speed reference of raw 0x8000 or more."""
    return d[1:3] != b"\x00\x80" or (d[3] | d[4] << 8) >= 0x8000


def judge(case, wire, src, rpm, key, out1=None, want_out1=None):
    """(verdict, [why], figures). wire: the witness's frames; src: the replayed ones, [(t, id, data)] both; rpm(data) of 0x054,
    key(data) of 0x592."""
    fails, voids, fig = [], [], {}
    k = [(n, key(d)) for n, (_t, i, d) in enumerate(src) if i == 0x592]
    on = [b[0] for a, b in zip(k, k[1:]) if not a[1] and b[1]] if case == "rekey" else [0]
    if len(on) != 1:
        return "VOID", ["%d key-on edges in the replay, 1 is needed" % len(on)], fig
    cmd = [n for n, f in enumerate(src) if f[1] == 0x051 and n >= on[0]]
    req = next((n for n in cmd if asks(src[n][2])), None)
    turn = next((n for n, (_t, i, d) in enumerate(src) if i == 0x054 and n >= on[0] and abs(rpm(d)) >= TURNING_RPM), None)
    if req is None:
        return "VOID", ["no request in the replay"], fig
    end = turn if turn is not None else len(src) - 1
    if req >= end:
        return "VOID", ["the engine turns before the first request of the replay"], fig
    p = PC.classify(src, wire, None, keep_frames=True)
    at = p["replayed_wire_times"]                       # by the place in the replay
    fig.update(replay_frames_found="%d of %d" % (len(at), len(src)), ambiguous=len(p["ambiguous"]))
    if out1 is not None:
        fig["out1_s"] = round(out1, 3)
    if want_out1 is not None and (out1 is None or abs(out1 - want_out1) > OUT1_TOL_S):
        voids.append("the 12 V came on at %s s, and %.2f s is wanted" % (fig.get("out1_s"), want_out1))
    if len(at) <= end:
        return "VOID", voids + ["the witness has no frame %d of the replay, and the engine turns at frame %d" % (len(at), end)], fig
    start = at[on[0]]
    rel = lambda t: None if t is None else round(t - start, 4)                                 # noqa: E731
    bytes_at = {}
    for t, i, d in wire:
        if i == 0x051:
            bytes_at.setdefault(round(t, 6), []).append(d)
    answered, odd = {}, []                              # the VCM frame's wire time: its answer's
    by_time = {round(at[n], 6): src[n][2] for n in cmd if n < len(at)}
    for t, vcm, _delta in p["device_answers"]:
        if t < start:
            continue
        good = vcm in by_time and answer_to(by_time[vcm]) in bytes_at[t] and vcm not in answered
        if good:
            answered[vcm] = t
        elif t <= at[end]:
            odd.append(t)
    live = min(answered.values(), default=None)
    fig.update(times_from="the key-on" if case == "rekey" else "the first frame", live_s=rel(live), first_request_s=rel(at[req]),
               turning_s=rel(at[turn]) if turn is not None else None, margin_s=None if live is None else round(at[req] - live, 4))
    if odd:
        fails.append("%d 0x051 of the device that are not the answer to the VCM's last one, the first at %.3f s" % (len(odd), rel(odd[0])))
    if live is None or live >= at[req]:
        return "FAIL", ["never live" if live is None else "live %.3f s after the first request" % (live - at[req])] + fails + voids, fig
    first = min(answered)
    span = [n for n in cmd if n < end and first <= round(at[n], 6)]
    lost = [n for n in span[:-1] if round(at[n], 6) not in answered]        # the last one's answer may come after the engine turns
    asking = [n for n in span if asks(src[n][2])]
    after = [t for t in answered.values() if t > at[end]]
    fig.update(vcm_frames=len(span), asking=len(asking), missing=len(lost), last_answer_after_turning_s=round(max(after) - at[end], 4) if after else None)
    if lost:
        fails.append("%d of %d VCM 0x051 with no answer, the first %.3f s after the first request" % (len(lost), len(span), at[lost[0]] - at[req]))
    if len(asking) < MIN_ASKING:
        voids.append("only %d requesting frames before the engine turns, %d are needed" % (len(asking), MIN_ASKING))
    if fails:
        return "FAIL", fails + voids, fig
    return ("VOID", voids, fig) if voids else ("PASS", ["live %.3f s before the first request, %d frames answered, %d of them requests" % (
        fig["margin_s"], len(span), len(asking))], fig)


def overall(rows):
    """The case's verdict: the rows that must pass. FAIL before VOID; no row is VOID."""
    v = [r["verdict"] for r in rows if r["must"]]
    return "FAIL" if "FAIL" in v else "PASS" if v and all(x == "PASS" for x in v) else "VOID"


def signals():
    import cantools
    import gi_paths
    pt = cantools.database.load_file(gi_paths.vehicle_dbc("epri-pt-bus.dbc"), strict=False)
    get = lambda i, n: lambda d: pt.decode_message(i, d, decode_choices=False)[n]             # noqa: E731
    return get(0x054, "GENE_RotSpd"), get(0x592, "IgnitionKeyState")


def plan(case):
    """[(name, the replay's file name, where the 12 V must come on or None, must it pass)]"""
    if case == "rekey":
        return [("rekey %s" % d, "evap_%s_rekey.log" % d, None, True) for d in DATES]
    return [("cold %s, on at %+.2f s" % (d, at), "evap_%s_40s.log" % d, at, must) for d in DATES for at, must in ((-LEAD_S, True), (0.0, False))]


def judge_row(case, row, folder, sig):
    import gi_paths
    replay = PC.read_witness(gi_paths.runs(row["replay"]))
    t0 = replay[0][0]
    replay = [f for f in replay if f[0] - t0 < SECONDS[case]]
    v, why, fig = judge(case, PC.read_witness(os.path.join(folder, row["witness"])), replay, *sig, out1=row.get("out1"), want_out1=row["want_out1"])
    row.update(verdict=v, why=why, figures=fig)
    print("%-6s %-32s %s%s" % (v, row["name"], "; ".join(why), "" if row["must"] else "   (recorded, need not pass)"), flush=True)
    print("       %s" % json.dumps(fig))


def one(case, name, replay, at, a):
    """Run one replay. (row, None) or (None, (exit, words))."""
    import gi_paths
    row = {"name": name, "replay": replay, "want_out1": at}
    if case == "cold":
        cmd = ["autoarm_boot_to_live.py", "--capture", gi_paths.runs(replay), "--seconds", str(SECONDS[case]), "--power", a.power,
               "--out-dir", a.out, "--power-on-at", "%.2f" % (at - OUT1_LATE_S)]
    else:
        rec = os.path.join(a.out, "%s_%s.json" % (replay.split(".")[0], time.strftime("%Y%m%dT%H%M%S")))
        cmd = ["e4_device_calibration.py", "--capture", gi_paths.runs(replay), "--window-start", "0", "--seconds", str(SECONDS[case]),
               "--arm", "idle", "--out", rec]
    p = subprocess.run([sys.executable, "-B", os.path.join(HERE, cmd[0])] + cmd[1:], capture_output=True, text=True, timeout=600)
    tail = " / ".join((p.stdout + p.stderr).strip().splitlines()[-3:])
    if p.returncode == 3:
        return None, (3, "the supply refused: " + tail)
    if case == "cold":
        m = re.findall(r"wrote (\S+\.json)\s*$", p.stdout, re.M)
        if not m or not os.path.exists(m[-1]):
            return None, (2, "no record (exit %d): %s" % (p.returncode, tail))
        with open(m[-1], encoding="utf-8") as fh:
            r = json.load(fh)
        row.update(record=os.path.basename(m[-1]), witness=r["witness_raw"], out1=(r.get("supply") or {}).get("out1_from_first_frame_s"))
    else:
        w = rec[:-5] + "_idle_witness.log.gz"
        if not os.path.exists(w):
            return None, (2, "no witness log (exit %d): %s" % (p.returncode, tail))
        row.update(record=os.path.basename(rec), witness=os.path.basename(w))
    return row, None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--case", choices=("cold", "rekey"))
    ap.add_argument("--out", default=os.environ.get("GI_RUNS_DIR"))
    ap.add_argument("--power", default="bench supply")
    ap.add_argument("--judge", metavar="SUMMARY")
    a = ap.parse_args(argv)
    if a.judge:
        with open(a.judge, encoding="utf-8") as fh:
            s = json.load(fh)
        for row in s["rows"]:
            judge_row(s["case"], row, os.path.dirname(os.path.abspath(a.judge)), signals())
        print("%s %s" % (s["case"], overall(s["rows"])))
        return {"PASS": 0, "FAIL": 1, "VOID": 2}[overall(s["rows"])]
    if not a.case or not a.out:
        print("REFUSED: give --case and --out")
        return 2
    os.makedirs(a.out, exist_ok=True)
    s, sig = {"tool": "evap_start_bench.py", "case": a.case, "when": time.strftime("%Y%m%dT%H%M%S"), "rows": []}, signals()
    try:
        for name, replay, at, must in plan(a.case):
            row, stop = one(a.case, name, replay, at, a)
            if stop:
                print("STOP: %s: %s" % (name, stop[1]))
                return stop[0]
            row["must"] = must
            judge_row(a.case, row, a.out, sig)
            s["rows"].append(row)
            time.sleep(3.0)
    finally:
        s["verdict"] = overall(s["rows"]) if len(s["rows"]) == len(plan(a.case)) else "VOID"
        path = os.path.join(a.out, "evap_start_%s_%s.json" % (a.case, s["when"]))
        with open(path, "x", encoding="utf-8", newline="\n") as fh:
            json.dump(s, fh, indent=1)
        print("%s %s\nwrote %s" % (a.case, s["verdict"], path))
    return {"PASS": 0, "FAIL": 1, "VOID": 2}[s["verdict"]]


if __name__ == "__main__":
    sys.exit(main())
