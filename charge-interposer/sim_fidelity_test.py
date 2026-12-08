"""Tests for sim_fidelity.py and sim_fidelity_ref.py's pins and summary
(spec 12 "9.1"; the charge-interposer reviewer's acceptance of the design,
2026-12-08, step (1)).

Each measure runs on a hand-made frame stream, encoded with protocol.py's
encoders and the vehicle DBCs (the bytes the simulators send), whose figures
are known by construction. Needs the public repo's DBCs (paths.dbc_dir), not
REVERSE_IT_DIR.

    python3.13 -B sim_fidelity_test.py [--can-fail]

--can-fail switches off each of sim_fidelity.RULES in turn (and the
extractor's pin check) and runs the test that guards it, which must then
fail; a control run with nothing switched off must pass first.
"""

import os
import random
import sys
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cantools                                             # noqa: E402
import paths                                                # noqa: E402
import protocol as P                                        # noqa: E402
import scratch_dir                                          # noqa: E402
import sim_fidelity as SF                                   # noqa: E402
import sim_fidelity_ref as REF                              # noqa: E402

EXP = cantools.database.load_file(
    os.path.join(paths.dbc_dir(), "vtrux-powertrain-experimental.dbc"))
DEC = SF.Decoder()


def grid(t0, t1, dt):
    n = int(round((t1 - t0) / dt))
    return [round(t0 + i * dt, 4) for i in range(n + 1)]


def cmd_cyclic(t0, t1, dt=0.3):
    """The VCU's cyclic page 09 (presence only)."""
    return [(t, SF.CMD, P.enc_soc(50)) for t in grid(t0, t1, dt)]


def page00(t, flow, mode, burst=3):
    return [(round(t + 0.05 * i, 4), SF.CMD, P.enc_master(flow, mode))
            for i in range(burst)]


def ilim(t, amps):
    return (t, SF.CMD, P.enc_setpoint(P.VLIM_DEFAULT_COUNTS, round(amps / P.UNIT)))


def m410(t, soc=50.0, ready=1, epo=0, chg_done=0):
    return (t, 0x410, P.encode(P.EPRI, 0x410, {"bcm_soc": soc, "bcm_ready": ready,
                                                "bcm_epo": epo,
                                                "bcm_chg_done": chg_done}))


def m411(t, soc):
    return (t, 0x411, P.encode(EXP, 0x411, {"bms_soc_hires": soc}))


def m420(t, chg_max):
    return (t, 0x420, P.encode(P.EPRI, 0x420, {"bcm_chg_max": chg_max}))


def m430(t, vmax):
    return (t, 0x430, P.encode(P.EPRI, 0x430, {"bcm_cell_vmax": vmax}))


def m440(t, mainc):
    return (t, 0x440, P.encode(P.EPRI, 0x440, {"bcm_mainc_stat": mainc}))


def bel(t, state, src=0, arb=SF.BEL_STATUS):
    return (t, arb, P.encode(P.BEL, SF.BEL_STATUS,
                             {"BELINV_state": state, "BELINV_shutdownSource": src},
                             mux_signal="BELINV_statusMultiplexer", mux_value=0))


def measure(frames, fn, shuffle=False):
    frames = sorted(frames, key=lambda f: f[0])
    if shuffle:
        random.Random(7).shuffle(frames)
    return fn(SF.streams(frames, DEC))


# ---- B1 ---------------------------------------------------------------------
def startup_frames():
    f = cmd_cyclic(0, 200) + cmd_cyclic(240, 300)
    f += page00(1.0, 1, P.MODE_CHARGER) + page00(3.5, 1, P.MODE_LOW_POWER)
    f += page00(70.0, 1, P.MODE_CHARGER) + page00(150.0, 0, P.MODE_STANDBY)
    f += page00(160.0, 1, P.MODE_CHARGER) + page00(162.5, 1, P.MODE_LOW_POWER)
    f += page00(190.0, 1, P.MODE_CHARGER)
    # 40 s with no VCU frame, then CHARGER with no STAND_BY before it
    f += page00(241.0, 1, P.MODE_CHARGER) + page00(244.0, 1, P.MODE_LOW_POWER)
    f += [ilim(t, 19.0) for t in grid(3.6, 69.9, 0.3)]
    return f


def test_startup_transients():
    """Three session starts: the first frame of CHARGER/1, one after
    STAND_BY, one after 40 s with no VCU frame. Each with its Low Power
    2.5 s / 2.5 s / 3.0 s later; the first held 66.5 s and back to CHARGER,
    the second held 27.5 s, the third still in it at the end. The return to
    CHARGER at 70 s is not a start. Can-fail: start_after_standby,
    session_gap, lp_hold_end."""
    rows = measure(startup_frames(), SF.startup_transients)
    got = [(r["start_t"], r["delay_s"], r["hold_s"], r["then"], r["ended_in_hold"])
           for r in rows]
    want = [(1.0, 2.5, 66.5, "CHARGER", False), (160.0, 2.5, 27.5, "CHARGER", False),
            (241.0, 3.0, None, None, True)]
    assert got == want, got
    assert rows[0]["sequence"] == ["CHARGER/1", "LOW_POWER/1", "CHARGER/1"], rows[0]
    assert (rows[0]["ilim_min"], rows[0]["ilim_max"]) == (19.0, 19.0), rows[0]


def test_sorted():
    """The same stream in shuffled order gives the same figures (file order
    is not time order). Can-fail: sort_series."""
    a = measure(startup_frames(), SF.startup_transients)
    b = measure(startup_frames(), SF.startup_transients, shuffle=True)
    assert a == b, (a, b)


# ---- B2a --------------------------------------------------------------------
def wake_frames():
    f = cmd_cyclic(0, 40)
    for t in grid(1.0, 20.0, 0.1):
        dt = t - 1.0
        f.append(m410(t, soc=13.5 if dt < 1.0 else 80.0, ready=0 if dt < 0.35 else 1))
        f.append(m411(t, 13.67 if dt < 1.0 else 80.12))
        f.append(m420(t, 1023.5 if dt < 0.5 else 200.0))
        f.append(m430(t, 8.19 if dt < 0.1 else 3.3))
    for t in grid(30.0, 40.0, 0.1):
        f.append(m410(t, soc=50.0 if t < 30.5 else 52.0))
        f.append(m420(t, 250.0))
        f.append(m430(t, 3.3))
    return f


def test_wakes():
    """Two wakes: the first 1.0 s after the VCU's first frame (trusted), SoC
    13.5 % for 1.0 s then 80 % (offset 66.5), hires 13.67 -> 80.12, the
    fill values 1023.5 A for 0.5 s and 8.19 V for 0.1 s, Ready up at
    +0.4 s; the second after a 10 s BMS silence the VCU ran through
    (trusted), 50 % for 0.5 s then 52 %, no fill. Can-fail: wake_gap."""
    rows = measure(wake_frames(), SF.wakes)
    assert len(rows) == 2, rows
    a, b = rows
    assert (a["t"], a["pre_s"], a["trusted"], a["soc0"], a["soc0_s"], a["soc1"],
            a["soc_offset"]) == (1.0, 1.0, True, 13.5, 1.0, 80.0, 66.5), a
    assert (a["hires0"], a["hires0_s"], a["hires_offset"]) == (13.67, 1.0, 66.45), a
    assert (a["chg_max0"], a["chg_max_fill_s"], a["vmax0"], a["vmax_fill_s"],
            a["ready_up_s"]) == (1023.5, 0.5, 8.19, 0.1, 0.4), a
    assert (b["t"], b["gap_s"], b["trusted"], b["soc0_s"], b["soc_offset"],
            b["chg_max_fill_s"]) == (30.0, 10.0, True, 0.5, 2.0, None), b


# ---- B2b --------------------------------------------------------------------
def reset_frames():
    f = cmd_cyclic(0, 60)
    f += page00(1.0, 1, P.MODE_CHARGER) + page00(10.0, 0, P.MODE_CHARGER)
    f += page00(15.0, 1, P.MODE_CHARGER) + page00(20.0, 0, P.MODE_CHARGER)
    for t in grid(0.0, 60.0, 0.1):
        ready = 0 if (11.5 <= t < 12.1 or 33.0 <= t < 34.0) else 1
        f.append(m410(t, ready=ready, epo=1 if 11.5 <= t < 12.1 else 0,
                      chg_done=1 if t < 11.5 else 0))
        f.append(m420(t, 1023.5 if 11.5 <= t < 12.1 else
                      (150.75 if 12.1 <= t < 13 else 300.0)))
        f.append(m440(t, 0 if 11.6 <= t < 12.5 else 12))
    return f


def test_bms_resets():
    """Two flow drops. After the first: Ready 1 -> 0 at +1.5 s (EPO 0 -> 1,
    chg_done 1 -> 0 with it), the 1023.5 fill from +1.5 to +2.0 s,
    contactors 0 at +1.6 s, Ready back at +2.1 s, the ramp from 150.75 A.
    After the second: no reset in its 10 s window (the Ready drop at
    +13 s is outside it). Can-fail: reset_window."""
    rows = measure(reset_frames(), SF.bms_resets)
    assert len(rows) == 2, rows
    a, b = rows
    assert a["reset"] and a["ready_drop"] == {"s": 1.5, "from": 1, "to": 0}, a
    assert a["epo"] == {"s": 1.5, "from": 0, "to": 1}, a
    assert a["chg_done"] == {"s": 1.5, "from": 1, "to": 0}, a
    assert (a["fill_s"], a["fill_end_s"], a["mainc0_s"], a["ready_back_s"],
            a["ramp_from"]) == (1.5, 2.0, 1.6, 2.1, 150.75), a
    assert (b["t"], b["reset"], b["seen_s"], b["bms_until_s"]) == \
        (20.0, False, 10.0, 10.0), b


# ---- B3 ---------------------------------------------------------------------
RAMP = [17.85, 14.9, 12.0, 9.05, 5.85, 2.9, 0.0]
RAMP_AT = 159.9


def dither_value(dt):
    """The setpoint dt s after Low Power: 19.2/19.15 alternating (a drop of
    0.05 A, below the ramp step) to +159.9 s (on the 0.3 s grid); the ramp,
    3.6 s a step; then 0 A for 1.8 s and 2.9 A for 9.3 s, five times, then
    2.9 A to the end."""
    if dt < RAMP_AT - 1e-6:
        return 19.2 if int(round(dt / 0.3)) % 2 == 0 else 19.15
    k = int((dt - RAMP_AT + 1e-6) // 3.6)
    if k < 6:
        return RAMP[k]
    x = dt - (RAMP_AT + 6 * 3.6)
    cyc = int((x + 1e-6) // 11.1)
    if cyc >= 5:
        return 2.9
    return 0.0 if (x - cyc * 11.1) < 1.8 - 1e-6 else 2.9


def dither_frames():
    f = cmd_cyclic(0, 300) + page00(10.0, 1, P.MODE_LOW_POWER)
    f += [ilim(t, dither_value(round(t - 10.0, 4))) for t in grid(10.0, 300.0, 0.3)]
    f += [ilim(round(t, 4), 19.2) for t in grid(0.2, 9.8, 0.3)]
    return f


def test_hold_dither():
    """Low Power at 10 s: the ramp starts at +159.9 s from 19.2/19.15, steps
    to 0 A in 21.6 s; then 0 A dwells of 1.8 s and 2.9 A dwells of 9.3 s,
    the last 2.9 A dwell (cut by the stream's end) left out. Can-fail:
    ramp_step_min, cut_last_dwell."""
    rows = measure(dither_frames(), SF.hold_dither)
    assert len(rows) == 1, rows
    r = rows[0]
    assert (r["ramp_start_s"], r["ramp_values"], r["ramp_s"], r["first_zero_s"]) == \
        (159.9, RAMP, 21.6, 181.5), r
    assert r["level_before"] in (19.2, 19.15) and r["ramp_steps"][1:] == \
        [2.95, 2.9, 2.95, 3.2, 2.95, 2.9], r
    assert r["values"] == [0.0, 2.9], r
    assert r["dwells"] == {"0.00": [1.8] * 5, "2.90": [9.3] * 4}, r["dwells"]
    assert SF.dwell_summary(r["dwells"]["2.90"]) == (9.3, 9.3, 9.3, 4)


# ---- B4 ---------------------------------------------------------------------
def retry_frames():
    f = cmd_cyclic(0, 120)
    f += page00(1.0, 1, P.MODE_CHARGER) + page00(30.0, 0, P.MODE_CHARGER)
    f += page00(31.0, 1, P.MODE_CHARGER) + page00(100.58, 0, P.MODE_CHARGER)

    def state(t):
        if 50.0 <= t < 51.0:
            return 15, 0
        if 100.0 <= t < 101.2:
            return 15, 3
        if t >= 101.7:
            return 15, 14
        return 12, 0
    for t in grid(0.0, 120.0, 0.1):
        f.append(bel(t, *state(t)))
        # the second Bel-family unit at source B3: all-zero page 0
        f.append(bel(round(t + 0.05, 4), 0, 0, arb=0x18FFD4B3))
    return f


def test_charger_retries():
    """One edge out of 12 with source 3 at 100 s: the flow drop +0.58 s
    after it, the retry to 12 at +1.2 s (+0.62 s from the drop), the next
    edge, source 14, at +1.7 s (+1.12 s from the drop), the retry 0.5 s
    long. The edge with source 0 at 50 s is not taken; the flow drop at
    30 s is outside [-5, +10] s; the source-B3 unit is not the charger.
    Can-fail: retry_src3, drop_window, exact_id."""
    rows = measure(retry_frames(), SF.charger_retries)
    assert len(rows) == 1, rows
    r = rows[0]
    want = {"t": 100.0, "state": 15, "src": 3, "drop_from_edge_s": 0.58,
            "retry": True, "retry_from_edge_s": 1.2, "retry_from_drop_s": 0.62,
            "next_edge_from_edge_s": 1.7, "next_edge_from_drop_s": 1.12,
            "next_src": 14, "retry_s": 0.5}
    assert r == want, r


# ---- the extractor ------------------------------------------------------------
def test_pins_refuse():
    """check_pins names a raw capture that does not match its pin, one with
    no pin and one missing; extract() refuses on a mismatch before it
    parses anything. Can-fail: the extractor's pin_check."""
    with scratch_dir.run("sim-fidelity-test") as d:
        rel = REF.CAPTURES["megearevse2"][0][0]
        with open(os.path.join(d, rel), "wb") as f:
            f.write(b"one byte changed\n")
        good = {rel: "0" * 64}
        probs = REF.check_pins(["megearevse2"], d, good)
        assert len(probs) == 1 and "pinned" in probs[0], probs
        probs = REF.check_pins(["megearevse2"], d, {})
        assert len(probs) == 1 and "no pin" in probs[0], probs
        probs = REF.check_pins(["rainychargedebug4"], d,
                               {REF.CAPTURES["rainychargedebug4"][0][0]: "0" * 64})
        assert len(probs) == 1 and "missing" in probs[0], probs
        h = REF.sha256_file(os.path.join(d, rel))
        assert REF.check_pins(["megearevse2"], d, {rel: h}) == []
        # extract() refuses on the real pins (the file here is not the
        # capture) before it parses anything
        parsed = []
        real = REF.frames_of
        REF.frames_of = lambda *a: parsed.append(a) or ((), "")
        try:
            try:
                REF.extract(["megearevse2"], d, 1)
                refused = False
            except REF.Refused as e:
                refused = "pinned" in str(e)
        finally:
            REF.frames_of = real
        assert refused and not parsed, (refused, parsed)


def test_diff():
    """--check's comparison names a changed figure, deep in a list; the
    committed json passes its pin and a copy with one figure edited
    fails it."""
    a = {"x": [1, {"y": 2.0}], "z": 3}
    assert REF.diff(a, {"x": [1, {"y": 2.0}], "z": 3}) == []
    d = REF.diff(a, {"x": [1, {"y": 2.5}], "z": 3})
    assert d == ["/x[1]/y: 2.0 != 2.5"], d
    # the committed json against its pin: a copy passes, one figure edited
    # does not
    with open(REF.REF_JSON, "rb") as f:
        body = f.read()
    with scratch_dir.run("sim-fidelity-test") as tmp:
        p = os.path.join(tmp, "ref.json")
        with open(p, "wb") as f:
            f.write(body)
        assert REF.check_json(p) == [], REF.check_json(p)
        with open(p, "wb") as f:
            f.write(body.replace(b'"transients": 8', b'"transients": 9', 1))
        probs = REF.check_json(p)
        assert len(probs) == 1 and "pinned" in probs[0], probs


def test_summary():
    """The summary takes a behaviour's figures only from the captures named
    for it, and counts a start-up transient only within STARTUP_MAX_S."""
    s = SF.streams(sorted(startup_frames()), DEC)
    rows = SF.startup_transients(s)
    late = dict(rows[0], start_t=0.0, delay_s=50.0)
    caps = {"a": {"for": ["B1"], "startup_transients": rows + [late], "wakes": [],
                  "bms_resets": [], "hold_dither": [], "charger_retries": []},
            "b": {"for": ["B4"], "startup_transients": rows, "wakes": [],
                  "bms_resets": [], "hold_dither": [], "charger_retries": []}}
    b1 = REF.summarise(caps)["B1"]
    assert (b1["transients"], b1["returned_to_charger"], b1["other_low_power"],
            b1["ended_in_hold"], b1["holds_s"]) == (3, 2, 1, 1, [27.5, 66.5]), b1


TESTS = [test_startup_transients, test_sorted, test_wakes, test_bms_resets,
         test_hold_dither, test_charger_retries, test_pins_refuse, test_diff,
         test_summary]


def _sf(name):
    return (lambda: SF.RULES.__setitem__(name, False),
            lambda: SF.RULES.__setitem__(name, True), name)


def _ref(name):
    return (lambda: REF.RULES.__setitem__(name, False),
            lambda: REF.RULES.__setitem__(name, True), "extractor " + name)


MUTANTS = [
    (_sf("sort_series"), test_sorted),
    (_sf("exact_id"), test_charger_retries),
    (_sf("wake_gap"), test_wakes),
    (_sf("start_after_standby"), test_startup_transients),
    (_sf("session_gap"), test_startup_transients),
    (_sf("lp_hold_end"), test_startup_transients),
    (_sf("reset_window"), test_bms_resets),
    (_sf("ramp_step_min"), test_hold_dither),
    (_sf("cut_last_dwell"), test_hold_dither),
    (_sf("retry_src3"), test_charger_retries),
    (_sf("drop_window"), test_charger_retries),
    (_ref("pin_check"), test_pins_refuse),
]


def outcome(t):
    try:
        t()
        return None
    except Exception as e:
        return "%s: %s" % (type(e).__name__, str(e)[:300])


def run_all():
    failed = []
    for t in TESTS:
        o = outcome(t)
        print("%-5s %-26s %s" % ("ok" if o is None else "FAIL", t.__name__, o or ""))
        if o is not None:
            failed.append(t.__name__)
    return failed


def can_fail():
    failed = run_all()
    if failed:
        print("\nREFUSED: the control fails (%s); no mutant is counted"
              % ", ".join(failed))
        return 1
    caught = 0
    for (on, off, name), t in MUTANTS:
        on()
        try:
            o = outcome(t)
        finally:
            off()
        print("%-9s %-24s %s" % ("caught" if o else "SURVIVED", name,
                                 (o or "")[:120]))
        caught += o is not None
    print("\n%d of %d mutants caught" % (caught, len(MUTANTS)))
    return 0 if caught == len(MUTANTS) else 1


def main():
    if "--can-fail" in sys.argv[1:]:
        return can_fail()
    try:
        failed = run_all()
    except Exception:
        traceback.print_exc()
        return 1
    print("\n%d of %d passed" % (len(TESTS) - len(failed), len(TESTS)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
