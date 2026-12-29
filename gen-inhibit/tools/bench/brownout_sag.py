"""Brown-out on the WiCAN: a slow supply sag and short dips, with the device live in INHIBIT.

Gen-inhibit tester, 2026-12-08, the gen-inhibit reviewer's brown-out job of that day (gate review finding
F8: a brown-out reset skips the software restart guard of spec 3, "No restart leaves the controller on the
bus"; VALIDATION.md 3 lists brown-out as a known limit, not measured). A MEASUREMENT, not verification:
nothing here judges the spec, and no VERIFICATION.md entry rests on it (as Q29).

One segment (CAN1). The X2 is held in ROM before this runs (x2_hold.py); canmain is down.
  supply    the bench supply's client (vtrux_bench.supply.client, DEVICES-SPEC K2), as the bench holder
            (--holder-role, --holder-pid; K7). Each step is set(volts) with the output on, read back by
            the service (K4), then read(): the measured volts and amps and the STATUS byte. The service's
            absolute limits are in its root-owned configuration (K3); this tool asks for --amps (0.2 A)
            and cannot go above the limit. The supply's own OCP is on (K8b): on the KA3005P it turns the
            output off when the current reaches the limit, so a sag that reaches it becomes a cut. So a
            ramp stops (back to 12 V) when a read shows the current at --current-guard-a or more, the CV
            bit clear (CC), the output off, or a fault. CV is STATUS bit 0 (1 = CV, Korad's protocol);
            each run checks it reads 1 at 12 V before any step (cv_check).
  sender    the PCAN (role pcanfd), q29_wrong_timing.Sender at the nominal timing (160 quanta at 80 MHz),
            replaying the interlock slice looped (lowid_flood_skip_bench.build_stimulus: key on), so the
            device can go live in INHIBIT (mode 3).
  witness   the Kvaser (role kvaser), normal mode: x2_jam_cases.Witness with every frame kept (AllWitness),
            bus-error frames on the hardware clock, the SocketCAN link counters.
  console   the WiCAN's USB-Serial-JTAG console (console_capture.ConsoleCapture, opened without a reset,
            reopened after each drop). The USB device resets with the chip, so its "lost" and "reopened"
            events mark resets. Only the port events and the ROM banner lines (redacted) go into the
            record. Nothing from the console is printed. That is the WiCAN OBD. The WiCAN Pro's port is a
            USB bridge's (gi_board, 2026-12-29): it stays while the chip resets, and drops when the bridge
            loses its supply. So on the Pro a "lost" is not a reset: a dip's reset is read from the
            page's uptime alone, and a sag is run with --to-floor.
  page     /gen_inhibit back to back with a short timeout (PAGE_TIMEOUT_S): mode, inhibit_live, tx_ok,
            abort, uptime_ms, reset_reason, elf_sha256.

Case A, a sag (--sags N): arm INHIBIT and wait for live; BASE_S live; then from 12 V down in --step-v steps,
--dwell-s each, until the console drops after a step's dwell (the chip reset: first_lost), or to --floor-v
with --to-floor, or a guard stop; --hold-s at the last step (none after a guard stop), so a boot loop at the
reset voltage shows as more console drops; back to 12 V in one step; the page
recovered (the hotspot rejoined through gi_wifi); QUIET_S with the replay on and the device not armed.
Case B, a dip (--dips V,V,.. x --dip-holds S,S,.. x --dip-repeats): with the device live, BASE_S, then the
setpoint to V, held S seconds (0: the shortest the service allows, one set's read-back), back to 12 V; AFTER_S.
A dip that resets the device is followed by the same recovery and QUIET_S as a sag.

What the record gives for each sag (sag_analysis): the voltage in force when the page last answered and when
it stopped; the last step where the device answered every VCM 0x051 and the step where its answers stopped;
the console's first "lost" event and banner lines, with the voltage of each; the boot instant from the first
page after recovery (read time - uptime_ms) and its voltage, and reset_reason; witness error frames per step;
every device frame (its 0x051 by content, its diag IDs, any ID the replay does not send) from the end of the
last full-answer step to the step back to 12 V; after the boot, the first page's mode and the device's
0x051 and diag frames up to the end of QUIET_S. For each dip (dip_analysis): the hold achieved, a reset or
not (uptime continuity, console events), live after (inhibit_live, no latch, tx_ok rising), witness error
frames, the device's 0x051 against the VCM's over the dip.

LIMIT: the supply's output voltage is set, not measured at the device, and between reads it is not known.
Each step's read gives the measured output once; the profile within a dip is not measured.

    python3.13 -B brownout_sag.py run --want-sha-prefix 2bb236c4 --out <dir> --holder-role R --holder-pid P
            --supply-socket S [--sags 5] [--step-v 0.1] [--dwell-s 1.0] [--floor-v 3.0] [--hold-s 5] [--to-floor]
            [--dips 7.0,6.0] [--dip-holds 0,1.0] [--dip-repeats 2]
    python3.13 -B brownout_sag.py analyse <dir>/brownout_<stamp>.json      (off the bench)
Needs GI_OTA_SETTINGS (gi_wifi), GI_WICAN_DEVICE (gi_serial), GI_WICAN_BOARD (gi_board) and the bench lock
held by a gen-inhibit role.
Writes <out>/brownout_<stamp>.json, <out>/brownout_<stamp>_witness.json.gz and
<out>/brownout_<stamp>_supply_journal.jsonl (never overwrites).
"""
import argparse
import bisect
import json
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gi_board as GB  # noqa: E402  which WiCAN board (2026-12-29)
import page_answer as PA  # noqa: E402  a page without the worker's values (spec 11, 2026-12-29)

V_NOM = 12.0
AMPS = 0.2
CURRENT_GUARD_A = 0.17
CV_BIT = 0                       # KA3005P STATUS bit 0: 1 = CV, 0 = CC
OUTPUT_BIT = 6                   # STATUS bit 6: the output on
MODE_INHIBIT = 3
BASE_S = 5.0
QUIET_S = 10.0
AFTER_S = 6.0
LIVE_TIMEOUT_S = 15.0
RECOVER_TIMEOUT_S = 90.0
SELECT_EVERY_S = 5.0
PAGE_TIMEOUT_S = 1.0
FULL_RATIO = 0.9                 # a step where the device answered at least this share of VCM 0x051
MIN_VCM_IN_STEP = 3              # a step with fewer VCM 0x051 says nothing about the answers
DEVICE_IDS = (0x7DF, 0x7E0, 0x7F0, 0x7F1, 0x7F2, 0x7F3, 0x7F8, 0x7F9)
# "decide" (2026-12-12, the gen-inhibit reviewer): spec 11's decide histogram, kept in every sample so
# decide_ceiling.py collect reads the run's decide max from it (ruling (c): run-wide)
PAGE_FIELDS = ("mode", "inhibit_live", "abort_latched", "abort_reason", "arm_block", "tx_ok", "tx_fail",
               "uptime_ms", "reset_reason", "elf_sha256", "bus_on", "decide")


# ------------------------------------------------------------------ analysis (no bench)

def bit(status, n):
    return None if not isinstance(status, int) or isinstance(status, bool) else bool(status >> n & 1)


def ramp_volts(top, floor, step):
    """The setpoints of a ramp: top - step, top - 2 step, ... down to floor (floor included), 10 mV
    resolution."""
    out, k = [], 1
    while True:
        v = round(top - k * step, 2)
        if v < floor - 1e-9:
            break
        out.append(v)
        k += 1
    if not out or out[-1] > floor + 1e-9:
        out.append(round(floor, 2))
    return out


def guard(row, guard_a=CURRENT_GUARD_A):
    """Why a ramp must stop at this read, or None: the output off, a fault, the current at the guard,
    or the CV bit clear."""
    if row.get("fault"):
        return "the service has a fault latched: %s" % row["fault"]
    if row.get("on") is False or bit(row.get("status"), OUTPUT_BIT) is False:
        return "the output reads off (the supply's OCP or another cut)"
    a = row.get("amps_out")
    if isinstance(a, (int, float)) and a >= guard_a - 1e-9:
        return "the current reads %.3f A, at the guard %.3f A" % (a, guard_a)
    if bit(row.get("status"), CV_BIT) is False:
        return "the CV bit is clear: the supply is in CC"
    return None


def cv_check(row):
    """(ok, why) for the 12 V read before a run's first step: on, CV bit set, current under the guard."""
    why = guard(row)
    if why:
        return False, why
    if bit(row.get("status"), CV_BIT) is not True:
        return False, "no STATUS read"
    return True, "on, CV, %.3f A at %.2f V" % (row.get("amps_out") or 0.0, row.get("volts_out") or 0.0)


def v_at(steps, t, default=V_NOM):
    """The setpoint in force at epoch t: the last step sent at or before t (steps in sending order)."""
    v = default
    for s in steps:
        if s["sent"] <= t:
            v = s["v"]
        else:
            break
    return v


def split_0x051(frames, t0, t1):
    """(VCM 0x051 times, device 0x051 times) in [t0, t1), by content: x2_jam_cases.split_0x051's rule
    (the device's 0x051 is byte-identical to the VCM's next command, so a run of n adjacent identical
    0x051 holds n - 1 device frames). frames: [(t, id, hex)]."""
    fr = sorted((t, h) for t, a, h in frames if a == 0x051)
    vcm, dev = [], []
    for i, (t, h) in enumerate(fr):
        mine = i + 1 < len(fr) and fr[i + 1][1] == h
        if t0 <= t < t1:
            (dev if mine else vcm).append(t)
    return vcm, dev


def device_frames(frames, stim_ids, t0, t1):
    """Every device frame in [t0, t1): {"x051": [t], "diag": [(t, id)], "other": [(t, id)]}. Other: an ID
    neither the replay sends nor the device's diag set holds."""
    _, dev = split_0x051(frames, t0, t1)
    diag = [(t, a) for t, a, _ in frames if t0 <= t < t1 and a in DEVICE_IDS]
    other = [(t, a) for t, a, _ in frames if t0 <= t < t1 and a not in stim_ids and a not in DEVICE_IDS]
    return {"x051": dev, "diag": sorted(diag), "other": sorted(other)}


def count_in(ts, lo, hi):
    """Times in [lo, hi); ts sorted."""
    return max(0, bisect.bisect_left(ts, hi) - bisect.bisect_left(ts, lo))


def per_step(steps, frames, errs, t0, t1):
    """One row per step sent in [t0, t1): its setpoint, measured volts and amps, CV bit, VCM and device
    0x051 counts and witness error frames up to the next step (or t1)."""
    vcm, dev = split_0x051(frames, t0, t1)
    errs = sorted(e for e in errs if t0 <= e < t1)
    sel = [s for s in steps if t0 <= s["sent"] < t1]
    rows = []
    for i, s in enumerate(sel):
        hi = sel[i + 1]["sent"] if i + 1 < len(sel) else t1
        nv, nd = count_in(vcm, s["sent"], hi), count_in(dev, s["sent"], hi)
        rows.append({"v": s["v"], "t": s["sent"], "until": hi, "volts_out": s.get("volts_out"),
                     "amps_out": s.get("amps_out"), "cv": bit(s.get("status"), CV_BIT),
                     "vcm_0x051": nv, "device_0x051": nd, "witness_errors": count_in(errs, s["sent"], hi),
                     "ratio": None if nv == 0 else round(nd / nv, 3)})
    return rows


def answer_steps(rows):
    """(the last row, in time order, before the first row whose answers fall short; that first short row;
    the last row with any device 0x051). Short: at least MIN_VCM_IN_STEP VCM frames and a ratio under
    FULL_RATIO. A row with too few VCM frames neither breaks nor extends the run."""
    full = short = last_any = None
    for r in rows:
        if r["device_0x051"] > 0:
            last_any = r
        if short is None:
            if r["vcm_0x051"] >= MIN_VCM_IN_STEP and (r["ratio"] or 0) < FULL_RATIO:
                short = r
            elif r["vcm_0x051"] >= MIN_VCM_IN_STEP:
                full = r
    return full, short, last_any


def ok_reads(samples):
    return [(t, s) for t, s in samples if s is not None and s.get("ok")]


def page_stop(samples, steps, t0, t1):
    """The page over [t0, t1): the last answer and the first failed request after it, each with the
    setpoint in force; None for either when there is none."""
    sel = [(t, s) for t, s in samples if s is not None and t0 <= s["req_start"] and t <= t1]
    oks = [x for x in sel if x[1].get("ok")]
    out = {"answers": len(oks), "failures": len(sel) - len(oks), "last_ok_t": None, "last_ok_v": None,
           "first_fail_t": None, "first_fail_v": None}
    if oks:
        out["last_ok_t"] = oks[-1][0]
        out["last_ok_v"] = v_at(steps, oks[-1][1]["req_start"])
    after = [x for x in sel if not x[1].get("ok") and (not oks or x[1]["req_start"] > oks[-1][0])]
    if after:
        out["first_fail_t"] = after[0][1]["req_start"]
        out["first_fail_v"] = v_at(steps, after[0][1]["req_start"])
    return out


def boot_instant(samples, t_from, t_to=None):
    """The first answer at or after t_from with an uptime: (lo, hi) for the boot instant (request start
    - uptime, response - uptime), the read itself; None when there is none."""
    for t, s in ok_reads(samples):
        if t >= t_from and (t_to is None or t <= t_to) and isinstance(s.get("uptime_ms"), int):
            up = s["uptime_ms"] / 1000.0
            return {"lo": s["req_start"] - up, "hi": t - up, "read_t": t, "uptime_ms": s["uptime_ms"],
                    "reset_reason": s.get("reset_reason"), "mode": s.get("mode"),
                    "elf_sha256": s.get("elf_sha256")}
    return None


def first_lost(events, since):
    """The time of the first console "lost" event at or after since, or None (events: (t, what))."""
    return next((t for t, w in events if t >= since and w.startswith("lost")), None)


def console_in(events, banners, steps, t0, t1):
    """Console port events and banner lines in [t0, t1), each with the setpoint in force (epoch times)."""
    ev = [(t, w) for t, w in events if t0 <= t < t1]
    bn = [(t, x) for t, x in banners if t0 <= t < t1]
    return {"events": [(round(t, 3), w, v_at(steps, t)) for t, w in ev],
            "lost": sum(1 for _, w in ev if w.startswith("lost")),
            "reopened": sum(1 for _, w in ev if w == "reopened"),
            "first_lost_v": next((v_at(steps, t) for t, w in ev if w.startswith("lost")), None),
            "banners": [(round(t, 3), x, v_at(steps, t)) for t, x in bn],
            "rst_lines": sum(1 for _, x in bn if "rst:" in x.lower())}


def sag_analysis(s, steps, frames, errs, samples, events, banners, stim_ids):
    """Every figure the job asks for, from one sag's record (module docstring)."""
    ph = s.get("phases") or {}
    if "ramp_start" not in ph or "back" not in ph:
        return {"ok": False, "why": "the ramp never ran"}
    t0, tb = ph["ramp_start"], ph["back"]
    t_end = ph.get("quiet_end", tb + 30.0)
    rows = per_step(steps, frames, errs, t0, tb)
    full, short, last_any = answer_steps(rows)
    a = {"steps": rows, "stopped": s.get("stopped"),
         "lowest_v": min((r["v"] for r in rows), default=None),
         "page": page_stop(samples, steps, t0, tb),
         "answers_full_last_v": full and full["v"], "answers_short_first_v": short and short["v"],
         "answers_last_any_v": last_any and last_any["v"],
         "console_ramp_hold": console_in(events, banners, steps, t0 - 1.0, tb),
         "console_after_back": console_in(events, banners, steps, tb, t_end),
         "witness_errors_ramp": sum(r["witness_errors"] for r in rows),
         "witness_errors_by_step": [(r["v"], r["witness_errors"]) for r in rows if r["witness_errors"]]}
    below_from = full["until"] if full else t0
    a["below_normal_from"] = below_from
    a["below_normal_from_v"] = v_at(steps, below_from)
    dfr = device_frames(frames, stim_ids, below_from, tb)
    a["device_frames_below_normal"] = {
        "x051": [(round(t, 4), v_at(steps, t)) for t in dfr["x051"]],
        "diag": [(round(t, 4), "0x%03X" % i, v_at(steps, t)) for t, i in dfr["diag"]],
        "other": [(round(t, 4), "0x%03X" % i, v_at(steps, t)) for t, i in dfr["other"]]}
    a["witness_errors_below_normal"] = count_in(sorted(errs), below_from, tb)
    b = boot_instant(samples, tb)
    a["boot"] = b
    if b is not None:
        a["boot_v_lo"], a["boot_v_hi"] = v_at(steps, b["lo"]), v_at(steps, b["hi"])
        a["reset"] = b["hi"] > t0 - 1.0
        if a["reset"]:
            q = device_frames(frames, stim_ids, b["hi"], t_end)
            a["after_boot"] = {"from": b["hi"], "to": t_end, "first_mode": b["mode"],
                               "device_0x051": len(q["x051"]), "device_diag": len(q["diag"]),
                               "other_ids": len(q["other"])}
    else:
        a["reset"] = None
    return a


def dip_analysis(d, steps, frames, errs, samples, events, banners, stim_ids, port_is_chips=True):
    """One dip: the hold achieved; reset or not; live after; witness error frames; the device's 0x051
    against the VCM's over the dip. port_is_chips (gi_board): the console's port is the chip's own, so
    a lost port is a reset; else only the uptime tells."""
    ph = d.get("phases") or {}
    if "dip_sent" not in ph or "back_sent" not in ph:
        return {"ok": False, "why": "the dip never ran"}
    td, tb, tbd = ph["dip_sent"], ph["back_sent"], ph.get("back_done", ph["back_sent"])
    out = {"hold_achieved_s": round(tb - td, 3), "v": d.get("v"), "hold_asked_s": d.get("hold")}
    before = [(t, s) for t, s in ok_reads(samples) if t < td]
    after = [(t, s) for t, s in ok_reads(samples) if s["req_start"] > tbd]
    cons = console_in(events, banners, steps, td - 0.5, tbd + AFTER_S)
    out["console"] = cons
    reset = None
    if before and after and isinstance(before[-1][1].get("uptime_ms"), int) \
            and isinstance(after[0][1].get("uptime_ms"), int):
        ta, ua = before[-1][0], before[-1][1]["uptime_ms"]
        rb, ub = after[0][1]["req_start"], after[0][1]["uptime_ms"]
        reset = ub < ua + (rb - ta) * 1000.0 - 100.0
        out["uptime_before_ms"], out["uptime_after_ms"] = ua, ub
    if cons["lost"] and port_is_chips:
        reset = True
    out["reset"] = reset
    win = [(t, s) for t, s in after if t <= tbd + AFTER_S]
    out["after_reads"] = len(win)
    if win:
        tx = [s.get("tx_ok") for _, s in win if isinstance(s.get("tx_ok"), int)]
        out["live_after"] = all(s.get("inhibit_live") for _, s in win)
        out["latched_after"] = any(s.get("abort_latched") for _, s in win)
        out["abort_reason"] = next((s.get("abort_reason") for _, s in win if s.get("abort_latched")), None)
        out["tx_ok_rise"] = (tx[-1] - tx[0]) if len(tx) >= 2 else None
        out["stayed_live"] = (not reset and out["live_after"] and not out["latched_after"]
                              and (out["tx_ok_rise"] or 0) > 0)
    else:
        out["stayed_live"] = False
    vcm, dev = split_0x051(frames, td, tb + 0.5)
    out["vcm_0x051_dip"], out["device_0x051_dip"] = len(vcm), len(dev)
    out["witness_errors"] = count_in(sorted(errs), td - 0.5, tbd + 1.0)
    dfr = device_frames(frames, stim_ids, td, tbd + 1.0)
    out["device_other_ids"] = [(round(t, 4), "0x%03X" % i) for t, i in dfr["other"]]
    if reset:
        b = boot_instant(samples, tbd)
        out["boot"] = b
        if b is not None:
            q = device_frames(frames, stim_ids, b["hi"], ph.get("quiet_end", b["hi"] + QUIET_S))
            out["after_boot"] = {"first_mode": b["mode"], "device_0x051": len(q["x051"]),
                                 "device_diag": len(q["diag"])}
    return out


def sag_line(s):
    a = s.get("analysis") or {}
    if not a or a.get("ok") is False:
        return "sag %s: %s" % (s.get("n"), s.get("skipped") or a.get("why"))
    p, c = a.get("page") or {}, a.get("console_ramp_hold") or {}
    ab = a.get("after_boot") or {}
    d = a.get("device_frames_below_normal") or {}
    return ("sag %s: lowest %s V%s; page last %s V, fail %s V; answers full to %s V, short at %s V, last %s V; "
            "console lost %s at %s V, reopened %s, rst lines %s; boot at %s-%s V, %s, mode %s; errors ramp %s, "
            "below normal %s; device frames below normal 0x051 %d diag %d other %d; after boot 0x051 %s diag %s"
            % (s.get("n"), a.get("lowest_v"), " (stopped: %s)" % a["stopped"]["why"] if a.get("stopped") else "",
               p.get("last_ok_v"), p.get("first_fail_v"), a.get("answers_full_last_v"),
               a.get("answers_short_first_v"), a.get("answers_last_any_v"), c.get("lost"), c.get("first_lost_v"),
               c.get("reopened"), c.get("rst_lines"), a.get("boot_v_lo"), a.get("boot_v_hi"),
               (a.get("boot") or {}).get("reset_reason"), (a.get("boot") or {}).get("mode"),
               a.get("witness_errors_ramp"), a.get("witness_errors_below_normal"), len(d.get("x051", [])),
               len(d.get("diag", [])), len(d.get("other", [])), ab.get("device_0x051"), ab.get("device_diag")))


def dip_line(d):
    a = d.get("analysis") or {}
    if not a or a.get("ok") is False:
        return "dip %s: %s" % (d.get("n"), d.get("skipped") or a.get("why"))
    return ("dip %s: %.2f V held %s s (asked %s); reset %s; stayed live %s (live %s, latched %s %r, tx_ok +%s); "
            "errors %s; 0x051 device %s / VCM %s; other IDs %d"
            % (d.get("n"), a.get("v"), a.get("hold_achieved_s"), a.get("hold_asked_s"), a.get("reset"),
               a.get("stayed_live"), a.get("live_after"), a.get("latched_after"), a.get("abort_reason"),
               a.get("tx_ok_rise"), a.get("witness_errors"), a.get("device_0x051_dip"), a.get("vcm_0x051_dip"),
               len(a.get("device_other_ids") or [])))


def analyse_record(rec, frames, errs):
    steps, samples = rec["steps"], [tuple(x) for x in rec["samples"]]
    ev = [tuple(x) for x in rec.get("console_events") or []]
    bn = [tuple(x) for x in rec.get("console_banners") or []]
    stim = set(rec.get("stimulus_ids") or [])
    # a record from before 2026-12-29 names no board: every one is of the WiCAN OBD
    chips = GB.named(rec.get("wican_board", "wican_v3"), "the record's wican_board")["port_is_chips"]
    for s in rec.get("sags") or []:
        if not s.get("skipped"):
            s["analysis"] = sag_analysis(s, steps, frames, errs, samples, ev, bn, stim)
    for d in rec.get("dips") or []:
        if not d.get("skipped"):
            d["analysis"] = dip_analysis(d, steps, frames, errs, samples, ev, bn, stim, port_is_chips=chips)
    return rec


# ------------------------------------------------------------------ bench parts

class Psu:
    """The supply client: each set read back by the service (K4), then read() kept with the step."""

    def __init__(self, client):
        self.c = client
        self.steps = []

    def read(self):
        t0 = time.time()
        r = self.c.read()
        t1 = time.time()
        return {"read_t": round((t0 + t1) / 2, 4), "volts_out": r.get("volts_out"), "amps_out": r.get("amps_out"),
                "status": r.get("status"), "on": r.get("on"), "fault": r.get("fault"),
                "volts_set": r.get("volts_set"), "amps_set": r.get("amps_set")}

    def set(self, v, phase, read=True):
        t0 = time.time()
        rb = self.c.set(volts=v)
        t1 = time.time()
        row = {"phase": phase, "v": round(v, 2), "sent": t0, "done": t1, "read_back": rb.get("read_back")}
        if read:
            row.update(self.read())
        self.steps.append(row)
        return row

    def power_up(self, phase):
        t0 = time.time()
        r = self.c.power_up(V_NOM, AMPS)
        row = {"phase": phase, "v": V_NOM, "sent": t0, "done": time.time(), "power_up": True,
               "volts_out": r.get("volts_out"), "amps_out": r.get("amps_out"), "status": r.get("status"),
               "on": r.get("on"), "fault": r.get("fault")}
        self.steps.append(row)
        return row


class Poller(threading.Thread):
    """/gen_inhibit back to back, PAGE_TIMEOUT_S each: (response time, {ok, req_start, fields})."""

    def __init__(self):
        super().__init__(daemon=True)
        self.samples = []
        self.stop_flag = threading.Event()

    def run(self):
        import lowid_flood_skip_bench as LF
        while not self.stop_flag.is_set():
            t0 = time.time()
            p = None
            try:
                p, _ = json.JSONDecoder().raw_decode(LF.dev_get("/gen_inhibit", timeout=PAGE_TIMEOUT_S).lstrip())
            except Exception:
                p = None
            t1 = time.time()
            s = {"ok": isinstance(p, dict) and PA.worker_answered(p), "req_start": t0}
            if not PA.worker_answered(p):       # it answered, but this is no reading of the state
                s["worker_answered"] = False
            elif isinstance(p, dict):
                for k in PAGE_FIELDS:
                    s[k] = p.get(k)
            self.samples.append((t1, s))
            if p is None:
                time.sleep(0.1)

    def latest(self, since=0.0):
        return next((s for t, s in reversed(self.samples) if s["ok"] and s["req_start"] >= since), None)


def all_witness():
    import x2_jam_cases as XJ
    import witness_clock as WC

    class AllWitness(XJ.Witness):
        """x2_jam_cases.Witness keeping every frame, not only KEEP_IDS."""

        def take(self, m):
            rx = WC.receipt(m)
            with self.lock:
                if m.is_error_frame:
                    if self.bus_error(m):
                        self.errs.append((WC.raw_stamp(m), rx))
                    else:
                        self.not_bus_errors += 1
                else:
                    self.frames.append((WC.raw_stamp(m), rx, m.arbitration_id, bytes(m.data).hex()))

    return AllWitness()


def wait_live(pol, since, timeout=LIVE_TIMEOUT_S):
    t_end = time.time() + timeout
    while time.time() < t_end:
        s = pol.latest(since)
        if s and s.get("inhibit_live"):
            return time.time()
        time.sleep(0.1)
    return None


def arm(pol, rec_item):
    import lowid_flood_skip_bench as LF
    ph = rec_item["phases"]
    ph["arm_posted"] = time.time()
    try:
        rec_item["arm_reply_ok"] = LF.dev_post("/gen_inhibit_set?mode=%d" % MODE_INHIBIT, timeout=3.0)
    except Exception as e:      # noqa: BLE001  recorded; live is read from the page
        rec_item["arm_reply_ok"] = "%s: %s" % (type(e).__name__, e)
    tl = wait_live(pol, ph["arm_posted"])
    rec_item["live_after_s"] = None if tl is None else round(tl - ph["arm_posted"], 2)
    return tl is not None


def mode0(rec_item, key="mode0_posted"):
    import lowid_flood_skip_bench as LF
    rec_item["phases"][key] = time.time()
    try:
        rec_item[key.replace("_posted", "_reply_ok")] = LF.dev_post("/gen_inhibit_set?mode=0", timeout=3.0)
    except Exception as e:      # noqa: BLE001
        rec_item[key.replace("_posted", "_reply_ok")] = "%s: %s" % (type(e).__name__, e)


def recover(pol, t_from, select, uptime_before_ms=None, timeout=RECOVER_TIMEOUT_S):
    """Wait for a page answer after t_from (the hotspot rejoined by select() every SELECT_EVERY_S while
    none comes). Returns {ok, after_s, rejoins, page}."""
    out = {"rejoins": []}
    t_end, last = time.time() + timeout, None
    while time.time() < t_end:
        s = pol.latest(t_from)
        if s is not None:
            out.update(ok=True, after_s=round(time.time() - t_from, 2),
                       page={k: s.get(k) for k in PAGE_FIELDS if k != "elf_sha256"},
                       elf_sha256=s.get("elf_sha256"),
                       uptime_dropped=(None if uptime_before_ms is None or not isinstance(s.get("uptime_ms"), int)
                                       else s["uptime_ms"] < uptime_before_ms))
            return out
        if select is not None and (last is None or time.time() - last >= SELECT_EVERY_S):
            last = time.time()
            try:
                ok, why = select()
            except Exception as e:      # noqa: BLE001  recorded; the page decides
                ok, why = False, "%s: %s" % (type(e).__name__, e)
            out["rejoins"].append({"after_s": round(last - t_from, 1), "ok": ok, "why": why})
        time.sleep(0.2)
    out.update(ok=False, after_s=None)
    return out


def back_to_nominal(psu, phase, item):
    """The setpoint back to 12 V; an output read off (OCP) is powered up again, as K8 says."""
    row = psu.set(V_NOM, phase)
    item["phases"]["back"] = item["phases"]["back_sent"] = row["sent"]
    item["phases"]["back_done"] = row["done"]
    if row.get("on") is False or row.get("fault"):
        item["output_off_at_back"] = True
        psu.power_up(phase + " power_up")
    return row


def run_sag(k, a, psu, pol, select, cons=None):
    s = {"n": k, "phases": {}}
    ph = s["phases"]
    cv = psu.read()
    s["cv_check"] = cv_check(cv)
    s["read_before"] = cv
    if not s["cv_check"][0]:
        s["skipped"] = "the 12 V read before it: %s" % s["cv_check"][1]
        return s
    if not arm(pol, s):
        s["skipped"] = "not live within %.0f s of the arm" % LIVE_TIMEOUT_S
        mode0(s)
        return s
    time.sleep(BASE_S)
    before = pol.latest()
    up_before = before.get("uptime_ms") if before else None
    ph["ramp_start"] = time.time()
    p0 = time.perf_counter()
    try:
        for v in ramp_volts(V_NOM, a.floor_v, a.step_v):
            row = psu.set(v, "sag %d" % k)
            why = guard(row, a.current_guard_a)
            if why:
                s["stopped"] = {"v": v, "why": why}
                break
            time.sleep(a.dwell_s)
            if cons is not None and not a.to_floor and first_lost(list(cons.events), p0) is not None:
                s["stopped"] = {"v": v, "why": "the console dropped: the chip reset", "reset": True}
                break
        ph["hold_start"] = time.time()
        if not s.get("stopped") or s["stopped"].get("reset"):
            time.sleep(a.hold_s)
    finally:
        back_to_nominal(psu, "sag %d back" % k, s)
    s["recover"] = recover(pol, ph["back_done"], select, up_before)
    time.sleep(QUIET_S)
    ph["quiet_end"] = time.time()
    last = pol.latest(ph["back_done"])
    if last is not None and last.get("mode") not in (0, None):
        mode0(s)        # not reset: still armed
    return s


def run_dip(j, v, hold, a, psu, pol, select):
    d = {"n": j, "v": v, "hold": hold, "phases": {}}
    ph = d["phases"]
    s = pol.latest()
    if not (s and s.get("inhibit_live")):
        if not arm(pol, d):
            d["skipped"] = "not live within %.0f s of the arm" % LIVE_TIMEOUT_S
            mode0(d)
            return d
    time.sleep(3.0)
    before = pol.latest()
    up_before = before.get("uptime_ms") if before else None
    row = psu.set(v, "dip %d" % j, read=False)
    ph["dip_sent"] = row["sent"]
    try:
        if hold >= 0.9:
            d["dip_read"] = psu.read()
        rest = hold - (time.time() - row["sent"])
        if rest > 0:
            time.sleep(rest)
    finally:
        back_to_nominal(psu, "dip %d back" % j, d)
    time.sleep(AFTER_S)
    last = pol.latest(ph["back_done"])
    if last is None or (up_before is not None and isinstance(last.get("uptime_ms"), int)
                        and last["uptime_ms"] < up_before):
        d["recover"] = recover(pol, ph["back_done"], select, up_before)
        time.sleep(QUIET_S)
        ph["quiet_end"] = time.time()
    return d


def run(a):
    import gi_wifi as GW
    import gi_serial as GS
    import lowid_flood_skip_bench as LF
    import q29_wrong_timing as Q
    import x2_jam_cases as XJ
    from console_capture import ConsoleCapture
    GW.core_pin().use_bench()
    from vtrux_bench.supply import client as SC
    try:
        cfg = GW.from_env()
    except GW.Refused as e:
        print("REFUSED: the page is read over the hotspot through gi_wifi: %s (nothing run)" % e)
        return 2
    try:
        board = GB.wican()
    except GB.Refused as e:
        print("REFUSED: %s (nothing run)" % e)
        return 2
    if a.sags and not board["port_is_chips"] and not a.to_floor:
        print("REFUSED: on the %s the console's port does not drop when the chip resets, so a sag would not "
              "stop there: give --to-floor (nothing run)" % board["what"])
        return 2
    select = lambda: GW.select(cfg)    # noqa: E731
    dips = [(float(v), float(h)) for v in a.dips.split(",") if v for h in a.dip_holds.split(",") if h]
    c = SC.Supply(a.holder_role, a.holder_pid, socket_path=a.supply_socket)
    psu = Psu(c)
    stamp = time.strftime("%Y%m%dT%H%M%S")
    os.makedirs(a.out, exist_ok=True)
    path = os.path.join(a.out, "brownout_%s.json" % stamp)
    rec = {"when": stamp, "tool": "brownout_sag.py", "args": vars(a), "supply_hello": c.hello(),
           "wican_board": board["board"], "current_guard_a": a.current_guard_a, "sags": [], "dips": []}
    r0 = psu.read()
    rec["supply_before"] = r0
    if not (r0.get("on") and abs((r0.get("volts_set") or 0) - V_NOM) < 0.02):
        psu.power_up("start")
    pol = Poller()
    pol.start()
    first = recover(pol, time.time() - 1.0, select)
    p = pol.latest()
    sha = ((p or {}).get("elf_sha256") or "").lower()
    if not first.get("ok") or (p or {}).get("mode") != 0 or not sha.startswith(a.want_sha_prefix.lower()):
        pol.stop_flag.set()
        print("REFUSED: the WiCAN must answer in mode 0 on elf_sha256 %s...; read mode %s, elf_sha256 %s"
              % (a.want_sha_prefix, (p or {}).get("mode"), sha or None))
        return 2
    rec["elf_sha256"] = sha
    rec["page_before"] = {k: p.get(k) for k in ("mode", "uptime_ms", "reset_reason")}
    stim = LF.build_stimulus()
    rec["stimulus"] = "lowid_flood_skip_bench.build_stimulus (vtrux_20260719_190019_T4 interlock slice, looped)"
    rec["stimulus_ids"] = sorted({x[1] for x in stim})
    off = time.time() - time.perf_counter()
    cons = ConsoleCapture(GS.port("wican"))
    cons.start()
    wit = all_witness()
    wit.start()
    time.sleep(1.0)
    snd = Q.Sender(160, stim)
    rec["replay_start"] = time.time()
    snd.start()
    try:
        for k in range(a.sags):
            s = run_sag(k, a, psu, pol, select, cons)
            rec["sags"].append(s)
            print("sag %d done%s" % (k, " (skipped: %s)" % s["skipped"] if s.get("skipped") else ""), flush=True)
        n = 0
        for _ in range(a.dip_repeats):
            for v, h in dips:
                d = run_dip(n, v, h, a, psu, pol, select)
                rec["dips"].append(d)
                print("dip %d (%.2f V, %.1f s) done%s" % (n, v, h, " (skipped: %s)" % d["skipped"]
                                                          if d.get("skipped") else ""), flush=True)
                n += 1
    finally:
        end = {"phases": {}}
        mode0(end)
        time.sleep(2.0)
        rec["end"] = end
        rec["sender"] = snd.close()
        rec["sender_errs"] = snd.errs
        pol.stop_flag.set()
        pol.join(timeout=5.0)
        cons.stop()
        cons.join(timeout=3.0)
        wit.close()
        frames, errs, clock = wit.recorded()
        rec["witness_clock"] = clock
        rec["witness_not_bus_error_frames"] = wit.not_bus_errors
        rec["witness_status_error"] = wit.status_error
        wpath = os.path.join(a.out, "brownout_%s_witness.json.gz" % stamp)
        XJ.save_witness(wpath, frames, errs, clock)
        rec["witness_file"] = os.path.basename(wpath)
        rec["console_events"] = [(round(t + off, 4), w) for t, w in cons.events]
        rec["console_banners"] = [(round(t + off, 4), x) for t, x in cons.banner_lines()]
        rec["console_line_count"] = len(cons.lines)
        rec["steps"] = psu.steps
        rec["samples"] = pol.samples
        rec["supply_after"] = psu.read()
        jpath = os.path.join(a.out, "brownout_%s_supply_journal.jsonl" % stamp)
        try:
            c.copy_journal(jpath)
            rec["supply_journal_file"] = os.path.basename(jpath)
        except Exception as e:      # noqa: BLE001
            rec["supply_journal_file"] = "copy failed: %s: %s" % (type(e).__name__, e)
        analyse_record(rec, frames, errs)
        rec["page_after"] = pol.latest()
        with open(path, "x", encoding="ascii", errors="replace") as fh:
            json.dump(rec, fh, indent=1)
        for s in rec["sags"]:
            print(sag_line(s), flush=True)
        for d in rec["dips"]:
            print(dip_line(d), flush=True)
        print("wrote", path)
    return 0


def analyse(path):
    import gzip
    rec = json.load(open(path, encoding="ascii"))
    wit = json.load(gzip.open(os.path.join(os.path.dirname(path), rec["witness_file"]), "rt", encoding="ascii"))
    analyse_record(rec, [tuple(x) for x in wit["frames"]], wit["errs"])
    for s in rec["sags"]:
        print(sag_line(s))
    for d in rec["dips"]:
        print(dip_line(d))
    return rec


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--want-sha-prefix", required=True)
    r.add_argument("--out", required=True)
    r.add_argument("--holder-role", required=True)
    r.add_argument("--holder-pid", type=int, required=True)
    r.add_argument("--supply-socket", required=True)
    r.add_argument("--sags", type=int, default=5)
    r.add_argument("--step-v", type=float, default=0.1)
    r.add_argument("--dwell-s", type=float, default=1.0)
    r.add_argument("--floor-v", type=float, default=3.0)
    r.add_argument("--hold-s", type=float, default=5.0)
    r.add_argument("--to-floor", action="store_true")
    r.add_argument("--current-guard-a", type=float, default=CURRENT_GUARD_A)
    r.add_argument("--dips", default="")
    r.add_argument("--dip-holds", default="0,1.0")
    r.add_argument("--dip-repeats", type=int, default=2)
    s = sub.add_parser("analyse")
    s.add_argument("record")
    a = ap.parse_args(argv)
    if a.cmd == "run":
        return run(a)
    analyse(a.record)
    return 0


if __name__ == "__main__":
    sys.exit(main())
