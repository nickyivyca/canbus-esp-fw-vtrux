"""Harness test for brownout_sag's analysis: the ramp's setpoints, the supply guard and the CV check, the
setpoint in force, the device's 0x051 and other frames, the per-step answers, the page's stop, the boot
instant, the console events, and a whole sag and dip, each with a case that must come out the other way.
No bench.

    python3.13 -B gen-inhibit/tools/bench/test_brownout_sag.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import brownout_sag as B                                           # noqa: E402

T0 = 1000.0
STIM = {0x051, 0x054, 0x411, 0x440, 0x471, 0x592, 0x617, 0x639}
CV_ON = 0b11110001          # OVP, output, OCP, bit 4, CV
CC_ON = 0b11110000


def step(v, t, **kw):
    s = {"v": v, "sent": t, "done": t + 0.3, "volts_out": v, "amps_out": 0.05, "status": CV_ON, "on": True,
         "fault": None}
    s.update(kw)
    return s


def vcm_train(t0, t1, period=0.01, answered=lambda t: True, start=0):
    """VCM 0x051 every period with a counter payload; the device's copy of the next payload 1 ms after each
    one it answers."""
    out, k, t = [], start, t0
    while t < t1:
        out.append((t, 0x051, "%02x" % (k % 256)))
        if answered(t):
            out.append((t + 0.001, 0x051, "%02x" % ((k + 1) % 256)))
        k += 1
        t = round(t + period, 6)
    return out


def page(t, ok=True, **kw):
    s = {"ok": ok, "req_start": t - 0.05}
    if ok:
        s.update({"mode": 3, "inhibit_live": True, "abort_latched": False, "abort_reason": "", "tx_ok": 0,
                  "uptime_ms": int((t - 500.0) * 1000), "reset_reason": "SW"})
    s.update(kw)
    return (t, s)


def basic_checks():
    r = B.ramp_volts(12.0, 11.0, 0.25)
    r2 = B.ramp_volts(12.0, 3.0, 0.1)
    r3 = B.ramp_volts(12.0, 10.9, 0.5)
    return [
        ("ramp: 11.75 .. 11.0 in 0.25 V", r == [11.75, 11.5, 11.25, 11.0]),
        ("ramp: 90 steps of 0.1 V, the last 3.0 V, all two decimals",
         len(r2) == 90 and r2[0] == 11.9 and r2[-1] == 3.0 and all(round(v, 2) == v for v in r2)),
        ("ramp: a floor between steps is still the last step", r3 == [11.5, 11.0, 10.9]),
        ("guard: a clean CV read passes", B.guard(step(8.0, T0)) is None),
        ("guard: current at the guard stops", "guard" in (B.guard(step(8.0, T0, amps_out=0.17)) or "")),
        ("guard: current just under passes", B.guard(step(8.0, T0, amps_out=0.169)) is None),
        ("guard: CC stops", "CC" in (B.guard(step(8.0, T0, status=CC_ON)) or "")),
        ("guard: output off (on False) stops", "off" in (B.guard(step(8.0, T0, on=False)) or "")),
        ("guard: output bit clear stops", "off" in (B.guard(step(8.0, T0, status=CV_ON & ~0x40)) or "")),
        ("guard: a fault stops", "fault" in (B.guard(step(8.0, T0, fault={"reason": "x"})) or "")),
        ("cv_check: on, CV at 12 V passes", B.cv_check(step(12.0, T0))[0] is True),
        ("cv_check: CC at 12 V fails", B.cv_check(step(12.0, T0, status=CC_ON))[0] is False),
        ("cv_check: no status fails", B.cv_check(step(12.0, T0, status=None))[0] is False),
        ("bit: a bool is not a status", B.bit(True, 0) is None and B.bit(1, 0) is True),
    ]


def frame_checks():
    steps = [step(11.0, T0 + 1), step(10.0, T0 + 2), step(9.0, T0 + 3)]
    fr = vcm_train(T0, T0 + 1.0, answered=lambda t: int((t - T0) * 100) % 2 == 0)
    vcm, dev = B.split_0x051(fr, T0, T0 + 1.0)
    fr2 = [(T0 + 0.5, 0x7F1, "00"), (T0 + 0.6, 0x123, "00"), (T0 + 0.7, 0x592, "00"), (T0 + 1.5, 0x7F3, "00")]
    d = B.device_frames(fr2, STIM, T0, T0 + 1.0)
    return [
        ("v_at: before the first step is 12 V", B.v_at(steps, T0) == 12.0),
        ("v_at: at a step's send time it is in force", B.v_at(steps, T0 + 2) == 10.0),
        ("v_at: after the last step", B.v_at(steps, T0 + 99) == 9.0),
        ("split: 100 VCM, every other one answered", len(vcm) == 100 and len(dev) == 50),
        ("split: no answers, no device frames",
         B.split_0x051(vcm_train(T0, T0 + 1, answered=lambda t: False), T0, T0 + 1)[1] == []),
        ("device frames: diag ID kept", d["diag"] == [(T0 + 0.5, 0x7F1)]),
        ("device frames: an ID the replay does not send is other", d["other"] == [(T0 + 0.6, 0x123)]),
        ("device frames: a replay ID is not other, a frame outside the window is not kept",
         all(i != 0x592 for _, i in d["other"]) and all(t < T0 + 1.0 for t, _ in d["diag"])),
    ]


def ramp_fixture(reset=True, late_frame=True):
    """A sag: ramp 11, 10, 9, 8 V (1 s each from T0+10), back at T0+15. The device answers fully at 11 and
    10 V, half at 9 V, none at 8 V. Page answers to 9.5 s in (10 V), fails after. Console: lost at 8.2 s in
    (8 V), reopened twice. After back the page answers at T0+20 with uptime 3 s (booted T0+17) or the old
    uptime (no reset)."""
    steps = [step(11.0, T0 + 10), step(10.0, T0 + 11), step(9.0, T0 + 12), step(8.0, T0 + 13),
             step(12.0, T0 + 15)]

    def answered(t):
        if t < T0 + 12:
            return True
        if t < T0 + 13:
            return int((t - T0) * 100) % 2 == 0
        return False
    fr = vcm_train(T0 + 5, T0 + 30, answered=lambda t: answered(t) and t < T0 + 15)
    if late_frame:
        fr.append((T0 + 13.5, 0x7F3, "00"))
        fr.append((T0 + 13.6, 0x6A5, "00"))
    errs = [T0 + 13.2, T0 + 13.3, T0 + 14.0]
    samples = [page(T0 + 10 + 0.1 * i) for i in range(16)]           # to 11.5 s in (10 V)
    samples += [page(T0 + 11.6 + 0.5 * i, ok=False) for i in range(7)]
    if reset:
        samples.append(page(T0 + 20.0, uptime_ms=3000, mode=0, inhibit_live=False, reset_reason="BROWNOUT"))
    else:
        samples.append(page(T0 + 20.0))
    events = [(T0 + 13.2, "lost: SerialException"), (T0 + 13.9, "reopened"), (T0 + 17.0, "reopened")]
    banners = [(T0 + 17.1, "rst:0xf (BROWNOUT_RST),boot:0xc")]
    s = {"n": 0, "phases": {"ramp_start": T0 + 9.99, "back": T0 + 15, "quiet_end": T0 + 30}}
    return s, steps, fr, errs, samples, events, banners


def sag_checks():
    s, steps, fr, errs, samples, ev, bn = ramp_fixture()
    a = B.sag_analysis(s, steps, fr, errs, samples, ev, bn, STIM)
    s2, steps2, fr2, errs2, samples2, ev2, bn2 = ramp_fixture(reset=False, late_frame=False)
    n = B.sag_analysis(s2, steps2, fr2, errs2, samples2, [], [], STIM)
    rows = a["steps"]
    dfb = a["device_frames_below_normal"]
    return [
        ("sag: four ramp steps, lowest 8 V", len(rows) == 4 and a["lowest_v"] == 8.0),
        ("sag: answers full to 10 V, short at 9 V, last any at 9 V",
         a["answers_full_last_v"] == 10.0 and a["answers_short_first_v"] == 9.0 and a["answers_last_any_v"] == 9.0),
        ("sag: page last answered at 10 V, first failure at 10 V",
         a["page"]["last_ok_v"] == 10.0 and a["page"]["first_fail_v"] == 10.0),
        ("sag: console first lost at 8 V, reopened once in the ramp, once after back",
         a["console_ramp_hold"]["first_lost_v"] == 8.0 and a["console_ramp_hold"]["reopened"] == 1
         and a["console_after_back"]["reopened"] == 1 and a["console_after_back"]["rst_lines"] == 1),
        ("sag: boot at T0+17 (12 V), BROWNOUT, mode 0", a["reset"] is True and a["boot_v_hi"] == 12.0
         and a["boot"]["reset_reason"] == "BROWNOUT" and a["boot"]["mode"] == 0),
        ("sag: below normal from the end of the 10 V step", a["below_normal_from"] == T0 + 12
         and a["below_normal_from_v"] == 9.0),
        ("sag: device frames below normal: 50 device 0x051 at 9 V, the 0x7F3 and the 0x6A5 at 8 V",
         len(dfb["x051"]) == 50 and dfb["diag"] == [(T0 + 13.5, "0x7F3", 8.0)]
         and dfb["other"] == [(T0 + 13.6, "0x6A5", 8.0)]),
        ("sag: three witness error frames, all below normal, two in the 8 V step",
         a["witness_errors_ramp"] == 3 and a["witness_errors_below_normal"] == 3
         and (8.0, 3) in a["witness_errors_by_step"]),
        ("sag: after the boot no device 0x051", a["after_boot"]["device_0x051"] == 0
         and a["after_boot"]["first_mode"] == 0),
        ("sag (no reset): reset False, no after_boot, no frames below normal",
         n["reset"] is False and "after_boot" not in n and n["device_frames_below_normal"]["diag"] == []),
        ("sag: a ramp that never ran says so", B.sag_analysis({"phases": {}}, [], [], [], [], [], [], STIM)["ok"]
         is False),
    ]


def after_boot_frame_check():
    s, steps, fr, errs, samples, ev, bn = ramp_fixture()
    fr = fr + [(T0 + 21.0, 0x051, "aa"), (T0 + 21.001, 0x051, "aa")]
    a = B.sag_analysis(s, steps, fr, errs, samples, ev, bn, STIM)
    return [("sag: a device 0x051 after the boot is counted", a["after_boot"]["device_0x051"] == 1)]


def dip_fixture(reset=False, latched=False, lost=False, tx_rise=True):
    steps = [step(6.0, T0 + 10), step(12.0, T0 + 10.3)]
    d = {"n": 0, "v": 6.0, "hold": 0.0, "phases": {"dip_sent": T0 + 10, "back_sent": T0 + 10.3,
                                                     "back_done": T0 + 10.6, "quiet_end": T0 + 30}}
    samples = [page(T0 + 9 + 0.1 * i, tx_ok=100 + i) for i in range(10)]
    for i in range(20):
        t = T0 + 11 + 0.2 * i
        if reset:
            samples.append(page(t, uptime_ms=1000 + 200 * i, mode=0, inhibit_live=False, reset_reason="BROWNOUT"))
        else:
            samples.append(page(t, tx_ok=200 + (i if tx_rise else 0), abort_latched=latched,
                                abort_reason="trip 3" if latched else "", inhibit_live=not latched))
    fr = vcm_train(T0 + 9, T0 + 16, answered=lambda t: not (T0 + 10.05 < t < T0 + 10.25))
    errs = [T0 + 10.1]
    ev = [(T0 + 10.2, "lost: SerialException")] if lost else []
    return d, steps, fr, errs, samples, ev


def board_dip(board, **kw):
    """(reset, stayed_live, console losses) of one dip through analyse_record, on a record that names
    board (None: a record that names none)."""
    d, steps, fr, errs, samples, ev = dip_fixture(**kw)
    rec = {"steps": steps, "samples": samples, "console_events": ev, "stimulus_ids": sorted(STIM), "dips": [d]}
    if board:
        rec["wican_board"] = board
    a = B.analyse_record(rec, fr, errs)["dips"][0]["analysis"]
    return a["reset"], a["stayed_live"], a["console"]["lost"]


def dip_checks():
    a = B.dip_analysis(*dip_fixture(), [], STIM)
    r = B.dip_analysis(*dip_fixture(reset=True), [], STIM)
    lt = B.dip_analysis(*dip_fixture(latched=True), [], STIM)
    cl = B.dip_analysis(*dip_fixture(lost=True), [], STIM)
    nt = B.dip_analysis(*dip_fixture(tx_rise=False), [], STIM)
    return [
        ("dip: hold achieved 0.3 s", a["hold_achieved_s"] == 0.3),
        ("dip: no reset, stayed live, tx_ok rose", a["reset"] is False and a["stayed_live"] is True
         and a["tx_ok_rise"] == 19),
        ("dip: the device skipped answers during the dip", a["device_0x051_dip"] < a["vcm_0x051_dip"]),
        ("dip: one witness error frame", a["witness_errors"] == 1),
        ("dip (reset): uptime dropped, not live, boot read", r["reset"] is True and r["stayed_live"] is False
         and r["boot"]["reset_reason"] == "BROWNOUT"),
        ("dip (latched): not stayed live, reason kept", lt["stayed_live"] is False and lt["abort_reason"] == "trip 3"),
        ("dip (console lost): a reset", cl["reset"] is True and cl["stayed_live"] is False),
        # the WiCAN Pro's port is a USB bridge's (2026-12-29): only the uptime tells a reset
        ("dip on a Pro (console lost, uptime runs on): no reset, stayed live, the loss recorded",
         board_dip("wican_pro", lost=True) == (False, True, 1)),
        ("dip on a Pro (uptime dropped, console kept): a reset", board_dip("wican_pro", reset=True)[0] is True),
        ("dip on an OBD, named in the record (console lost): a reset", board_dip("wican_v3", lost=True)[0] is True),
        ("dip in a record that names no board (console lost): a reset, as on the OBD",
         board_dip(None, lost=True)[0] is True),
        ("dip (tx_ok flat): not stayed live", nt["stayed_live"] is False),
        ("dip: a dip that never ran says so", B.dip_analysis({"phases": {}}, [], [], [], [], [], [], STIM)["ok"]
         is False),
    ]


def edge_checks():
    # a device booted 0.5 s before the dip: a reset 1.5 s later reads 1.2 s, above the 0.5 s before it
    d, steps, fr, errs, samples, ev = dip_fixture()
    samples = [page(T0 + 9.9, uptime_ms=500, tx_ok=5), page(T0 + 11.5, uptime_ms=1200, tx_ok=0),
               page(T0 + 12.0, uptime_ms=1700, tx_ok=0)]
    r = B.dip_analysis(d, steps, fr, errs, samples, ev, [], STIM)
    # an error frame exactly at a step's send time belongs to that step
    st = [step(11.0, T0 + 1), step(10.0, T0 + 2)]
    rows = B.per_step(st, [], [T0 + 2.0], T0 + 1, T0 + 3)
    return [
        ("dip: uptime above the one before but short of the time passed is a reset", r["reset"] is True),
        ("per step: an error at a step's send time is that step's", [x["witness_errors"] for x in rows] == [0, 1]),
    ]


def boot_checks():
    samples = [page(T0 + 1, ok=False), page(T0 + 2, uptime_ms=1500)]
    b = B.boot_instant(samples, T0)
    return [
        ("boot: from the first answer with an uptime", abs(b["hi"] - (T0 + 0.5)) < 1e-9
         and abs(b["lo"] - (T0 + 0.45)) < 1e-9),
        ("boot: none when no answer comes", B.boot_instant([page(T0 + 1, ok=False)], T0) is None),
    ]


class FakePsu:
    """set() returns a step row; the console drops while the setpoint is at or below drop_v; status_at
    gives a STATUS byte per setpoint."""

    def __init__(self, cons, drop_v, status_at=lambda v: CV_ON):
        self.cons, self.drop_v, self.status_at, self.sets, self.t = cons, drop_v, status_at, [], T0

    def read(self):
        return step(12.0, self.t)

    def set(self, v, label, read=True):
        self.t += 1.0
        self.sets.append(v)
        if self.drop_v is not None and v <= self.drop_v + 1e-9 and v < 12.0:
            self.cons.events.append((B.time.perf_counter(), "lost: gone"))
        return step(v, self.t, status=self.status_at(v))

    def power_up(self, label):
        pass


class FakePol:
    def latest(self, since=None):
        return {"mode": 0, "uptime_ms": 1}


class FakeCons:
    def __init__(self):
        self.events = []


class Args:
    def __init__(self, to_floor=False):
        self.floor_v, self.step_v, self.dwell_s, self.hold_s = 3.0, 0.5, 0.25, 7.5
        self.current_guard_a, self.to_floor = 0.17, to_floor


def sag_run(drop_v, to_floor=False, status_at=lambda v: CV_ON, with_cons=True):
    """run_sag with the bench calls faked; returns (record, setpoints, sleeps)."""
    sleeps, saved = [], (B.arm, B.recover, B.time.sleep)
    B.arm = lambda pol, item: True
    B.recover = lambda *x, **kw: {"ok": True}
    B.time.sleep = sleeps.append
    try:
        cons = FakeCons()
        psu = FakePsu(cons, drop_v, status_at)
        s = B.run_sag(0, Args(to_floor), psu, FakePol(), None, cons if with_cons else None)
    finally:
        B.arm, B.recover, B.time.sleep = saved
    return s, psu.sets, sleeps


def stop_checks():
    lost = [(5.0, "open"), (6.0, "reopened"), (7.0, "lost: SerialException"), (8.0, "lost: x")]
    s1, v1, z1 = sag_run(6.0)
    s2, v2, z2 = sag_run(6.0, to_floor=True)
    s3, v3, z3 = sag_run(6.0, status_at=lambda v: CC_ON if v <= 7.0 else CV_ON)
    s4, v4, z4 = sag_run(None)
    s5, v5, z5 = sag_run(6.0, with_cons=False)
    return [
        ("first_lost: the first lost at or after since", B.first_lost(lost, 6.5) == 7.0),
        ("first_lost: a lost before since does not count", B.first_lost(lost[:3], 7.5) is None),
        ("first_lost: open and reopened are not lost", B.first_lost(lost[:2], 0.0) is None),
        ("first_lost: a lost at since counts", B.first_lost(lost, 7.0) == 7.0),
        ("run_sag: stops at the step where the console dropped", s1.get("stopped", {}).get("reset") is True
         and s1["stopped"]["v"] == 6.0 and v1[:-1][-1] == 6.0 and v1[-1] == 12.0),
        ("run_sag: holds after a reset stop", 7.5 in z1),
        ("run_sag: --to-floor ramps to the floor through a drop", "stopped" not in s2 and v2[-2] == 3.0
         and 7.5 in z2),
        ("run_sag: a guard stop does not hold", s3["stopped"]["v"] == 7.0 and "reset" not in s3["stopped"]
         and 7.5 not in z3),
        ("run_sag: no drop ramps to the floor", "stopped" not in s4 and v4[-2] == 3.0),
        ("run_sag: no console ramps to the floor", "stopped" not in s5 and v5[-2] == 3.0),
    ]


def main():
    checks = (basic_checks() + frame_checks() + sag_checks() + after_boot_frame_check() + dip_checks()
              + edge_checks() + boot_checks() + stop_checks())
    bad = [n for n, ok in checks if not ok]
    for n, ok in checks:
        print("%s %s" % ("ok  " if ok else "FAIL", n))
    print("%d ok, %d failed" % (len(checks) - len(bad), len(bad)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
