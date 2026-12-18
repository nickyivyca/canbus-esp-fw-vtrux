"""Tests for sim_fidelity.py and sim_fidelity_ref.py's pins and summary
(spec 12 "9.1"; the charge-interposer reviewer's acceptance of the design,
2026-12-08, step (1)).

Each measure runs on a hand-made frame stream, encoded with protocol.py's
encoders and the vehicle DBCs (the bytes the simulators send), whose figures
are known by construction. Needs the public repo's DBCs (paths.dbc_dir), not
REVERSE_IT_DIR. Also: the m-fidelity judges (step (2)), the closed loop,
and the spec 12 "9.1" models in vehicle_sim.py and charger_sim.py (step
(3)), each model alone, switched on and off, measured with the same
measures.

    python3.13 -B sim_fidelity_test.py [--can-fail]

--can-fail switches off each of sim_fidelity.RULES in turn (and the
extractor's pin check, the checks' and the loop's RULES), and changes one
figure of each model, and runs the test that guards it, which must then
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
    """check_pins names a raw capture with no pin and one missing, before
    any is read; extract() refuses a raw capture that does not match its
    pin, in the one read capture_filter makes of it (2026-12-18), before it
    parses anything. Can-fail: the extractor's pin_check."""
    with scratch_dir.run("sim-fidelity-test") as d:
        rel = REF.CAPTURES["megearevse2"][0][0]
        with open(os.path.join(d, rel), "wb") as f:
            f.write(b"one byte changed\n")
        pl = (None, d)                  # the old folder only
        probs = REF.check_pins(["megearevse2"], pl, {})
        assert len(probs) == 1 and "no pin" in probs[0], probs
        probs = REF.check_pins(["rainychargedebug4"], pl,
                               {REF.CAPTURES["rainychargedebug4"][0][0]: "0" * 64})
        assert len(probs) == 1 and "missing" in probs[0], probs
        assert REF.check_pins(["megearevse2"], pl, {rel: "0" * 64}) == [], \
            "check_pins reads no capture; the filter's read checks the hash"
        # extract() refuses on the real pins (the file here is not the
        # capture) before it parses anything
        parsed = []
        real = REF.replay.detect_pt_bus_why
        REF.replay.detect_pt_bus_why = lambda *a: parsed.append(a) or (2, "")
        try:
            try:
                REF.extract(["megearevse2"], pl, 1)
                refused = False
            except Exception as e:      # past the filter, the parse fails
                refused = isinstance(e, REF.Refused) and "pinned" in str(e)
        finally:
            REF.replay.detect_pt_bus_why = real
        assert refused and not parsed, (refused, parsed)


def test_pins_canlogs():
    """The extractor reads a raw capture where paths.locate_log finds it
    (the charge-interposer reviewer's batch 2026-12-17 (1)): by its base
    name in the flat CANLogs folder, its old subfolder dropped; from CANLogs
    when it is in both places; at its old path when only there; and the
    pin check and the parse read the same file. Can-fail: find_log."""
    with scratch_dir.run("sim-fidelity-test") as d:
        new, old = os.path.join(d, "canlogs"), os.path.join(d, "old")
        rel = REF.CAPTURES["charge_M0_T59"][0][0]       # in a subfolder
        assert "/" in rel, rel
        os.makedirs(new)
        os.makedirs(os.path.join(old, os.path.dirname(rel)))
        with open(os.path.join(new, os.path.basename(rel)), "w") as f:
            f.write("canlogs copy\n")
        h_new = REF.sha256_file(os.path.join(new, os.path.basename(rel)))
        pl = (new, old)
        assert REF.check_pins(["charge_M0_T59"], pl, {rel: h_new}) == []
        assert REF.places_of(["charge_M0_T59"], pl) == ["CANLogs"]
        with open(os.path.join(old, rel), "w") as f:
            f.write("old copy\n")
        assert REF.check_pins(["charge_M0_T59"], pl, {rel: h_new}) == [], \
            "in both places: the CANLogs copy is the one checked"
        seen = []
        real = REF.capture_filter.filter_captures
        REF.capture_filter.filter_captures = \
            lambda out, files, *a, **k: seen.append(list(files))
        try:
            try:
                REF.frames_of("charge_M0_T59", pl, d)
            except Exception:
                pass                    # nothing was filtered; only the call
        finally:
            REF.capture_filter.filter_captures = real
        assert seen and seen[0] == [os.path.join(new, os.path.basename(rel))], seen
        os.remove(os.path.join(new, os.path.basename(rel)))
        h_old = REF.sha256_file(os.path.join(old, rel))
        assert REF.check_pins(["charge_M0_T59"], pl, {rel: h_old}) == []
        assert REF.places_of(["charge_M0_T59"], pl) == ["reverse-it"]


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


# ---- B1: "charge established" (the reviewer's figure, 2026-12-08) -------------
def pilot(t, minutes=0):
    return (t, SF.CHG_PILOT, P.encode(P.BEL, SF.CHG_PILOT,
                                      {"BELINV_chargePilotOnlineTime": minutes}))


def est_frames(quiet=False, pilot_t=0.5, pilot_min=0, early=False,
               standby=False):
    """CHARGER/1 at 1.0 s, Low Power at 4.5 s, CHARGER again at 70 s. The
    charger in 12 from 2.0 s (status every 0.1 s; with quiet, silent from
    2.45 s to 5.0 s); the contactors (0x440) closed from 3.0 s; the BMS
    every 0.1 s; the first pilot frame at pilot_t with value pilot_min,
    then every 0.9 s. With early, the charger is in 12 and the contactors
    closed from 0.5 s, before the VCU's CHARGER. With standby too, a
    STAND_BY at 0.8 s ends a session, and the charger is out of 12 from
    0.7 s to 2.0 s."""
    f = cmd_cyclic(0, 100)
    if standby:
        f += page00(0.8, 0, P.MODE_STANDBY)
    f += page00(1.0, 1, P.MODE_CHARGER) + page00(4.5, 1, P.MODE_LOW_POWER)
    f += page00(70.0, 1, P.MODE_CHARGER)
    on12, onc = (0.5, 0.5) if early else (2.0, 3.0)
    for t in grid(0.0, 100.0, 0.1):
        in12 = t >= on12 and not (standby and 0.7 <= t < 2.0)
        if not (quiet and 2.45 < t < 5.0):
            f.append(bel(t, 12 if in12 else 0))
        f.append(m410(t))
        f.append(m440(t, 12 if t >= onc else 0))
    f += [pilot(t, pilot_min) for t in grid(pilot_t, 100.0, 0.9)]
    return f


def test_established():
    """Established at the first BMS frame with the charger's latest status
    12 and fresh, and the contactors closed: 3.0 s (2.0 s after the start);
    the return to CHARGER at 70 s is 67.0 s after it, 8.0 s inside the
    75 s arm delay. With the charger silent from 2.45 s, its 12 goes stale
    and the charge is established only when it speaks again, at 5.0 s. With
    the first pilot frame at 4.0 s, not before 4.0 s; with a first pilot
    value of 5 min, never (the core is boot-locked). Can-fail: est_fresh,
    est_mainc, est_pilot, est_boundary."""
    rows = measure(est_frames(), SF.startup_transients)
    r = rows[0]
    assert (r["start_t"], r["est_from_start_s"], r["return_from_est_s"],
            r["arm_margin_s"]) == (1.0, 2.0, 67.0, 8.0), r
    r = measure(est_frames(quiet=True), SF.startup_transients)[0]
    assert r["est_from_start_s"] == 4.0, r
    r = measure(est_frames(pilot_t=4.0), SF.startup_transients)[0]
    assert r["est_from_start_s"] == 3.0, r
    r = measure(est_frames(pilot_min=5), SF.startup_transients)[0]
    assert (r["est_from_start_s"], r["return_from_est_s"]) == (None, None), r
    # the boundary, not the VCU's CHARGER, opens the search: a charge in 12
    # with the contactors closed from 0.5 s is established at 0.5 s, 0.5 s
    # before the command (as the core arms in all 8 B1 captures, ~0.1 s
    # before it); a STAND_BY at 0.8 s is a boundary, so the 12 before it
    # does not count and the charge is established at 2.0 s
    r = measure(est_frames(early=True), SF.startup_transients)[0]
    assert (r["est_from_start_s"], r["return_from_est_s"]) == (-0.5, 69.5), r
    rows = measure(est_frames(early=True, standby=True), SF.startup_transients)
    assert rows[0]["est_from_start_s"] == 1.0, rows


# ---- the m-fidelity judges (sim_fidelity_check.py) ----------------------------
def syn_ref():
    """A reference with round figures, in the json's shape."""
    hold = {"dwells": {"0.00": [1.0, 2.0, 2.0, 3.0, 9.0],
                       "2.90": [5.0, 9.0, 9.0, 10.0, 20.0]}}
    return {
        "summary": {
            "B1": {"delays_s": [3.1, 3.15], "holds_s": [63.2, 71.7],
                   "returned_to_charger": 2, "transients": 2},
            "B2a": {"trusted": 1},
            "B2b": {"resets": 2, "flow_drops": 3, "ready_drop_s": [1.5, 1.6],
                    "ready_back_s": [2.1, 2.2]},
            "B3": {"ramp_start_s": [155.4, 161.8], "ramp_s": [21.0, 21.9],
                   "ramp_steps": [[1.4, 2.9, 3.2]], "values": [0.0, 2.9]}},
        "captures": {
            "w": {"for": ["B2a"], "wakes": [{"soc0_s": 1.03, "soc_offset": 4.0},
                                            {"soc0_s": 1.04, "soc_offset": 20.0}]},
            "h": {"for": ["B3"], "hold_dither": [hold]},
            # 3 flow drops: 2 resets; the BMS stopped 0.5 s after the third
            "r": {"for": ["B2b"], "bms_resets": [
                {"bms_until_s": 3.5, "reset": True},
                {"bms_until_s": 3.6, "reset": True},
                {"bms_until_s": 0.5, "reset": False}]}}}


GOOD = {
    "B1": {"delay_s": 3.11, "hold_s": 66.0, "then": "CHARGER",
           "sequence": ["CHARGER/1", "CHARGER/1", "LOW_POWER/1", "CHARGER/1"],
           "ilim_min": 19.0, "ilim_max": 19.0, "est_from_start_s": 1.5,
           "return_from_est_s": 67.5},
    "B2a": {"soc0_s": 1.0, "soc_offset": 10.0, "chg_max0": SF.FILL_CHG_MAX,
            "vmax0": SF.FILL_VMAX},
    "B2b": {"reset": True, "ready_drop": {"s": 1.55}, "ready_back_s": 2.15},
    "B3": {"ramp_start_s": 158.0, "ramp_s": 21.5, "ramp_steps": [1.5, 2.9, 3.0],
           "values": [0.0, 2.9],
           "dwells": {"0.00": [2.0, 2.0, 2.5], "2.90": [9.0, 9.5, 9.0]}},
}

# behaviour -> [(rule whose band the change breaks, field changes)]
BAD = {
    # spec 3's 3.09-3.15 s (the user's Q4 ruling, 2026-12-08): 3.0 s, in the
    # old 2-3 s band, and 3.2 s fail
    "B1": [("b1_delay", {"delay_s": 4.0}), ("b1_delay", {"delay_s": None}),
           ("b1_delay", {"delay_s": 3.0}), ("b1_delay", {"delay_s": 3.2}),
           ("b1_hold", {"hold_s": 60.0}), ("b1_then", {"then": "STAND_BY"}),
           ("b1_sequence", {"sequence": ["CHARGER/1", "STAND_BY/0"]})],
    "B2a": [("b2a_soc0_s", {"soc0_s": 1.3}), ("b2a_soc0_s", {"soc0_s": None}),
            ("b2a_offset", {"soc_offset": -5.0}),
            ("b2a_fill", {"chg_max0": 300.0})],
    "B2b": [("b2b_reset", {"reset": False}),
            ("b2b_drop", {"ready_drop": {"s": 1.8}}),
            ("b2b_back", {"ready_back_s": 1.9})],
    "B3": [("b3_ramp_start", {"ramp_start_s": 162.5}),
           ("b3_ramp_s", {"ramp_s": 30.0}), ("b3_steps", {"ramp_steps": [5.0]}),
           ("b3_steps", {"ramp_steps": []}),
           ("b3_values", {"values": [0.0, 2.4]}),
           ("b3_dwell_median", {"dwells": {"0.00": [3.5, 3.5], "2.90": [9.0]}}),
           ("b3_dwell_range", {"dwells": {"0.00": [2.0, 2.0, 2.0, 10.0],
                                          "2.90": [9.0]}})],
}


def _judge(beh):
    """GOOD passes with no FAIL; each BAD row FAILs, on its own band only
    (the band's line names it); no rows is VOID."""
    import sim_fidelity_check as CK
    ref = syn_ref()
    v = CK.JUDGES[beh]([dict(GOOD[beh])], ref)
    assert not v.fail and not v.void and v.ok, (beh, v.fail, v.void)
    n_ok = len(v.ok)
    for rule, change in BAD[beh]:
        v = CK.JUDGES[beh]([dict(GOOD[beh], **change)], ref)
        assert v.fail and not v.void, (beh, rule, change, v.ok)
        assert len(v.fail) + len(v.ok) == n_ok, (beh, rule, v.fail, v.ok)
    v = CK.JUDGES[beh]([], ref)
    assert v.void and not v.fail and not v.ok, (beh, v.void)


def test_judge_b1():
    """fid-startup-transient's bands. Can-fail: b1_*, premise."""
    _judge("B1")


def test_judge_b2a():
    """fid-stale-soc's bands. Can-fail: b2a_*."""
    _judge("B2a")


def test_judge_b2b():
    """fid-bms-reset's bands, and its count line: the flow drops, and those
    where the BMS kept sending past the earliest reset (the reviewer's
    nit, 2026-12-08). Can-fail: b2b_*."""
    _judge("B2b")
    import sim_fidelity_check as CK
    v = CK.judge_b2b([dict(GOOD["B2b"])], syn_ref())
    line = [x for x in v.ok if x.startswith("Ready 1 -> 0 after the flow drop:")]
    assert line and ("2 of 3 flow drops, 2 of 2 where the BMS kept sending"
                     in line[0]), v.ok


def test_judge_b3():
    """fid-hold-dither's bands: the median dwell inside the reference's
    interquartile range, every dwell inside its min..max. Can-fail: b3_*."""
    _judge("B3")


def test_no_b4_check():
    """No fid-charger-retry: B4 has no judge, no scenario, no model and no
    mutant (the user's Q3 ruling, 2026-12-08: every retry in the captures
    is from the old charger). The reference keeps B4's figures, recorded.
    Can-fail: B4 back in the loop's MODELS."""
    import charger_sim as CS
    import sim_fidelity_check as CK
    import sim_fidelity_loop as L
    import sim_fidelity_mutations as MU
    assert "B4" not in CK.JUDGES and "B4" not in CK.NAMES, CK.NAMES
    assert "B4" not in L.MODELS and "B4" not in MU.BEHAVIOURS, L.MODELS
    assert not [m for m in MU.MUTANTS if m[0] == "B4"]
    try:
        CK.scenario("B4")
    except ValueError:
        pass
    else:
        raise AssertionError("a B4 scenario ran")
    assert not hasattr(CS, "RETRY_AFTER_S")
    import inspect
    assert "fault_retry" not in inspect.signature(CS.Charger).parameters
    ref, probs = CK.load_ref()
    assert not probs and "B4" in ref["summary"], probs


def test_report_exit():
    """The check's exit code: 0 PASS, 1 FAIL, 3 VOID."""
    import sim_fidelity_check as CK
    import contextlib
    import io
    ref = syn_ref()
    codes = []
    for rows in ([GOOD["B2b"]], [dict(GOOD["B2b"], reset=False)], []):
        with contextlib.redirect_stdout(io.StringIO()):
            codes.append(CK.report("B2b", CK.judge_b2b(rows, ref), "test"))
    assert codes == [0, 1, 3], codes


# ---- the closed loop (sim_fidelity_loop.py) ----------------------------------
def test_loop():
    """The models in closed loop: the VCU's CHARGER/1 reaches the charger,
    which goes to 12; its pilot frames come every 0.9 s and the BMS's 0x410
    every 0.1 s; a handle pull at 20 s reaches the VCU, which drops the flow
    bit 0.8-1.1 s later (spec 9's measured reaction to source 11 with the
    plug out). Can-fail: the loop's vcu_to_charger, charger_to_vcu."""
    import sim_fidelity_loop as L
    lp = L.Loop(soc=50.0)
    lp.at(20.0, lambda x: x.charger.unplug(x.t))
    s = SF.streams(lp.run(30.0), DEC)
    p0 = s.changes("page00")
    assert p0 and p0[0][1] == (P.MODE_CHARGER, 1) and abs(p0[0][0] - 1.0) < 0.02, p0
    bel12 = [t for t, (st, _src) in s.samples.get("bel", []) if st == 12]
    assert bel12 and bel12[0] < 2.0, bel12[:3]
    pt = s.times("pilot")
    # one 10 ms step either way: the loop sends on its 10 ms steps
    gaps = [b - a for a, b in zip(pt, pt[1:])]
    assert pt and all(abs(g - 0.9) < 0.015 for g in gaps), sorted(set(gaps))
    bt = s.times("bms_410")
    gaps = [b - a for a, b in zip(bt, bt[1:])]
    assert all(abs(g - 0.1) < 0.015 for g in gaps), sorted(set(gaps))
    drops = SF.flow_drops(s)
    assert drops and 20.8 <= drops[0] <= 21.1, drops
    # the pack took the delivered current less the HV draw (RULES delivered)
    import charger_sim as CS
    import vehicle_sim as VS
    lp = L.Loop(soc=50.0)
    lp.run(30.0)
    want = (CS.delivered_a(lp.charger.current)
            - VS.hv_draw_a(lp.p12_w, lp.pack.pack_v))
    assert abs(lp.pack.current_a - want) < 0.02, (lp.pack.current_a, want)


# ---- the spec 12 "9.1" models (vehicle_sim.py, charger_sim.py) ---------------
STEP = 0.01


def vcu_run(vcu, until_s, soc=50.0, chg_max=300.0):
    """Step a VCU alone on the 10 ms grid from start(0), with its frames
    every 50 ms as the sims send them -> [(t, CMD, data)]."""
    out = []
    vcu.start(0.0)
    out.append((0.0, SF.CMD, vcu.next_frame(soc)))
    for k in range(1, int(round(until_s / STEP)) + 1):
        t = round(k * STEP, 4)
        vcu.update(t, STEP, soc, chg_max)
        if k % 5 == 0:
            out.append((t, SF.CMD, vcu.next_frame(soc)))
    return out


def test_model_b1():
    """B1: Low Power on the 3.10 s frame slot after the session's CHARGER,
    held TRANSIENT_HOLD_S, then CHARGER; none with the model off.
    Can-fail: TRANSIENT_DELAY_S 5 s."""
    import vehicle_sim as VS
    rows = measure(vcu_run(VS.VCU(startup_transient=True), 80.0),
                   SF.startup_transients)
    r = rows[0]
    assert r["delay_s"] is not None and abs(r["delay_s"] - 3.1) < 0.03, r
    assert abs(r["hold_s"] - 63.4) < 0.06 and r["then"] == "CHARGER", r
    rows = measure(vcu_run(VS.VCU(), 80.0), SF.startup_transients)
    assert rows and rows[0]["lp_t"] is None, rows


def test_model_b3():
    """B3: after the evap cutoff the setpoint holds HOLD_LEVEL_A, ramps
    through HOLD_RAMP_A from HOLD_RAMP_START_S (one value per 12 pages,
    21.6 s), then alternates 0 / 2.9 A for whole pages of the drawn dwells
    (here 0.9 s and 3.0 s), with no frame noise; the dwells come from the
    reference json; with the model off, no 0 / 2.9 A. The model is ON by
    default (the charge-interposer reviewer, 2026-12-08), in VCU() and in
    the loop without `models`. Can-fail: HOLD_RAMP_PAGES 20;
    HOLD_DITHER_DEFAULT False; SIM_DEFAULTS without B3."""
    import vehicle_sim as VS
    d = VS.load_dwells()
    assert sorted(d) == [0.0, 2.9] and len(d[0.0]) > 1000 and len(d[2.9]) > 1000, \
        {k: len(v) for k, v in d.items()}
    for on in ({"hold_dither": True}, {}):          # {}: the default
        vcu = VS.VCU(evap=True, dwells={0.0: [0.9], 2.9: [3.0]}, **on)
        fr = vcu_run(vcu, 230.0, soc=80.0)
        lp = vcu.complete_t
        assert lp is not None and lp < 2.0, lp
        r = measure(fr, SF.hold_dither)[0]
        # the captures' figures (evap80, truk1log), not the model's constants
        assert 155.436 <= r["ramp_start_s"] <= 161.826, (on, r)
        assert 19.2 <= r["level_before"] <= 19.55, (on, r)
        assert r["ramp_values"] == [17.85, 14.9, 12.0, 9.05, 5.85, 2.9, 0.0], \
            (on, r["ramp_values"])
        assert abs(r["ramp_s"] - 21.6) < 0.02, (on, r["ramp_s"])
        assert r["values"] == [0.0, 2.9], (on, r["values"])
        assert (set(r["dwells"]["0.00"]) == {0.9}
                and set(r["dwells"]["2.90"]) == {3.0}), (on, r["dwells"])
    r = measure(vcu_run(VS.VCU(evap=True, hold_dither=False), 230.0, soc=80.0),
                SF.hold_dither)[0]
    assert r["values"] != [0.0, 2.9], r["values"]
    import sim_fidelity_loop as L
    assert L.Loop().vcu.hold_dither is True, L.Loop().models
    assert L.Loop(models=()).vcu.hold_dither is False


def bms_run(bms, vcu, until_s):
    out = []
    for k in range(0, int(round(until_s / 0.1)) + 1):
        t = round(k * 0.1, 4)
        bms.update(t, vcu)
        out += [(t, fid, data) for fid, data in bms.frames().items()]
    return out


def test_model_b2a():
    """B2a: the BMS's first bcm_soc reads WAKE_SOC_LOW_PCT low for its
    first 1.03 s (11 frames), with bcm_chg_max 1023.5, bcm_cell_vmax 8.19
    and Ready 0 in its first frame(s); with the model off, the true values.
    The model is ON by default (the user's Q1 ruling, 2026-12-08), in
    BMS() and in the loop without `models`; models () turns it off.
    Can-fail: WAKE_SOC_S 0; STALE_WAKE_DEFAULT False; SIM_DEFAULTS ()."""
    import pack as packmod
    import sim_fidelity_loop as L
    import vehicle_sim as VS
    for kw in ({"stale_wake": True}, {}):          # {}: the default
        pk = packmod.Pack(soc_pct=50.0, imbalance_pct=0.4, seed=1)
        r = measure(bms_run(VS.BMS(pk, **kw), VS.VCU(), 3.0), SF.wakes)[0]
        assert 1.05 <= (r["soc0_s"] or 0) <= 1.135, (kw, r)
        assert r["soc_offset"] == 10.0, r  # inside the captures' 4.0-20.5 %
        assert (r["chg_max0"] == SF.FILL_CHG_MAX
                and r["vmax0"] == SF.FILL_VMAX), r
        assert (r["ready_up_s"] is not None
                and 0.4 <= r["ready_up_s"] <= 0.55), r
    pk = packmod.Pack(soc_pct=50.0, imbalance_pct=0.4, seed=1)
    r = measure(bms_run(VS.BMS(pk, stale_wake=False), VS.VCU(), 3.0),
                SF.wakes)[0]
    assert r["soc0_s"] is None and r["chg_max0"] != SF.FILL_CHG_MAX, r
    assert L.Loop().bms.stale_wake is True, L.Loop().models
    assert L.Loop().models == {"B2a", "B2b", "B3"}, L.Loop().models
    assert L.Loop(models=()).bms.stale_wake is False


def test_model_b2a_extended():
    """B2a's stale SoC run extended to test the spec (the user's Q1 ruling,
    2026-12-08: up to the spec's ~60 s): with wake_soc_s 60 the first
    bcm_soc reads low for 60 s (601 frames), the fill values and Ready
    keep their capture figures; vehicle_sim refuses --stale-wake-soc-s
    with --no-stale-wake-soc, or at 0. Can-fail: the BMS drops wake_soc_s."""
    import subprocess
    import pack as packmod
    import vehicle_sim as VS
    pk = packmod.Pack(soc_pct=50.0, imbalance_pct=0.4, seed=1)
    fr = bms_run(VS.BMS(pk, stale_wake=True, wake_soc_s=60.0), VS.VCU(), 65.0)
    # the fill values and Ready: the wake measure (it follows WAKE_LOOK_S)
    r = measure(fr, SF.wakes)[0]
    assert r["chg_max0"] == SF.FILL_CHG_MAX and r["vmax0"] == SF.FILL_VMAX, r
    assert r["ready_up_s"] is not None and 0.4 <= r["ready_up_s"] <= 0.55, r
    # the stale SoC's whole run, past the measure's window
    v0, d0, v1 = measure(fr, lambda s: SF._first_run(s, "bcm_soc", 0.0, 65.0))
    assert d0 is not None and 60.0 <= d0 <= 60.15, (v0, d0, v1)
    assert v1 is not None and v1 - v0 == 10.0, (v0, d0, v1)
    here = os.path.dirname(os.path.abspath(__file__))
    for argv in (["--no-stale-wake-soc", "--stale-wake-soc-s", "60"],
                 ["--stale-wake-soc-s", "0"],
                 ["--stale-wake-soc", "--stale-wake-soc-s", "0"]):
        p = subprocess.run([sys.executable, "-B",
                            os.path.join(here, "vehicle_sim.py")] + argv,
                           capture_output=True, text=True, timeout=60)
        assert p.returncode == 2 and "--stale-wake-soc-s needs" in p.stderr, \
            (argv, p.returncode, p.stderr[-300:])


def _bms_drops_wake_soc_s():
    """Mutant: the BMS ignores its wake_soc_s (always the default)."""
    import vehicle_sim as VS
    orig = VS.BMS.__init__

    def init(self, *a, **k):
        k.pop("wake_soc_s", None)
        orig(self, *a, **k)
    return (lambda: setattr(VS.BMS, "__init__", init),
            lambda: setattr(VS.BMS, "__init__", orig),
            "vehicle_sim.BMS drops wake_soc_s")


def test_model_b2b():
    """B2b: after the VCU's flow drop for a handle pull (source 11) at 1 s,
    Ready drops with the chg_max fill at the first frame from +1.55 s and
    comes back at the first from +2.12 s, the contactor state goes to 0 and
    chg_max ramps from 150.75 A; no reset after a drop for source 3, nor
    with the model off. The model is ON by default (the user's Q2 ruling,
    2026-12-08), in BMS() and in the loop without `models`. Can-fail:
    RESET_AFTER_DROP_S 3 s; RESET_ON_PULL_DEFAULT False; SIM_DEFAULTS
    without B2b."""
    import types
    import pack as packmod
    import vehicle_sim as VS

    def run(src, on=True):
        vcu = types.SimpleNamespace(
            mode=P.MODE_CHARGER, flow=0, complete_t=None, flow_off_t=1.0,
            flow_off_src=src, standby_t=1.65, flow_off_mode=P.MODE_CHARGER,
            closeout_due=None)
        pk = packmod.Pack(soc_pct=50.0, imbalance_pct=0.4, seed=1)
        f = bms_run(VS.BMS(pk, reset_on_pull=on), vcu, 6.0)
        f += cmd_cyclic(0.0, 6.0) + page00(0.5, 1, P.MODE_CHARGER, burst=1)
        f += page00(1.0, 0, P.MODE_CHARGER, burst=1)
        return measure(f, SF.bms_resets)[0]
    r = run(11)
    assert r["reset"] and abs(r["ready_drop"]["s"] - 1.6) < 0.02, r
    assert abs(r["ready_back_s"] - 2.2) < 0.02, r
    assert r["fill_s"] is not None and abs(r["fill_s"] - 1.6) < 0.02, r
    assert r["mainc0_s"] is not None and r["mainc0_s"] <= 1.75, r
    assert r["ramp_from"] == 150.75, r     # partstruck's first ramp value
    assert not run(3)["reset"] and not run(11, on=False)["reset"]
    assert run(11, on=None)["reset"]                  # None: the default
    import sim_fidelity_loop as L
    assert L.Loop().bms.reset_on_pull is True, L.Loop().models
    assert L.Loop(models=()).bms.reset_on_pull is False


def test_mutations_runner():
    """sim_fidelity_mutations.py: a mutant is caught only on a band the
    control passes (not on the control's own FAIL), a VOID run survives;
    end to end on B2a, a mutant that changes nothing survives and "no stale
    SoC" is caught, with a passing control. Can-fail: new_band_only,
    void_survives."""
    import sim_fidelity_check as CK
    import sim_fidelity_mutations as MU

    def verd(fails=(), void=()):
        v = CK.Verdicts()
        v.fail_rules = list(fails)
        v.fail = ["x"] * len(fails)
        v.void = list(void)
        return v
    assert MU.caught(verd(), verd(["b1_delay"]))[0]
    assert not MU.caught(verd(["b3_x"]), verd(["b3_x"]))[0]
    assert MU.caught(verd(["b3_x"]), verd(["b3_x", "b3_y"]))[0]
    assert not MU.caught(verd(), verd(void=["no event"]))[0]
    assert not MU.caught(verd(), verd())[0]
    ref, probs = CK.load_ref()
    assert not probs, probs
    noop = ("B2a", "nothing changed", lambda: (lambda: None))
    real = next(m for m in MU.MUTANTS if m[:2] == ("B2a", "no stale SoC"))
    bad_ctrl, survived = MU.run(["B2a"], ref, mutants=[noop, real],
                                out=lambda *a: None)
    assert bad_ctrl == [] and survived == ["B2a nothing changed"], \
        (bad_ctrl, survived)
    import vehicle_sim as VS
    assert VS.WAKE_SOC_S == 1.03, VS.WAKE_SOC_S      # put back after the run


def test_model_cli():
    """Each model's switch is on the sims' command lines, and --help
    renders (a bare % in a help text breaks it)."""
    import subprocess
    here = os.path.dirname(os.path.abspath(__file__))
    for script, flags, gone in (
            ("vehicle_sim.py", ("--startup-transient", "--transient-hold-s",
                                "--stale-wake-soc", "--no-stale-wake-soc",
                                "--stale-wake-soc-s",
                                "--bms-reset-on-pull", "--no-bms-reset-on-pull",
                                "--hold-dither", "--no-hold-dither"), ()),
            # B4's switch went with its check (the user's Q3 ruling)
            ("charger_sim.py", (), ("--fault-retry",))):
        p = subprocess.run([sys.executable, "-B", os.path.join(here, script),
                            "--help"], capture_output=True, text=True,
                           timeout=60)
        assert p.returncode == 0, (script, p.stderr[-400:])
        missing = [f for f in flags if f not in p.stdout]
        assert not missing, (script, missing)
        still = [f for f in gone if f in p.stdout]
        assert not still, (script, still)


TESTS = [test_startup_transients, test_sorted, test_wakes, test_bms_resets,
         test_hold_dither, test_charger_retries, test_pins_refuse,
         test_pins_canlogs, test_diff,
         test_summary, test_established, test_judge_b1, test_judge_b2a,
         test_judge_b2b, test_judge_b3, test_no_b4_check, test_report_exit,
         test_loop, test_model_b1, test_model_b2a, test_model_b2a_extended,
         test_model_b2b, test_model_b3, test_model_cli, test_mutations_runner]


def _sf(name):
    return (lambda: SF.RULES.__setitem__(name, False),
            lambda: SF.RULES.__setitem__(name, True), name)


def _ref(name):
    return (lambda: REF.RULES.__setitem__(name, False),
            lambda: REF.RULES.__setitem__(name, True), "extractor " + name)


import sim_fidelity_check as CK                             # noqa: E402
import sim_fidelity_loop as LP                              # noqa: E402
_CK_RULES = tuple(CK.RULES)


def _ck(name):
    return (lambda: CK.RULES.__setitem__(name, False),
            lambda: CK.RULES.__setitem__(name, True), "check " + name)


def _lp(name):
    return (lambda: LP.RULES.__setitem__(name, False),
            lambda: LP.RULES.__setitem__(name, True), "loop " + name)


def _mu(name):
    import sim_fidelity_mutations as MU
    return (lambda: MU.RULES.__setitem__(name, False),
            lambda: MU.RULES.__setitem__(name, True), "mutations " + name)


def _const(module, name, value):
    """A model figure changed: the model's own test must then fail."""
    import importlib
    mod = importlib.import_module(module)
    old = getattr(mod, name)
    return (lambda: setattr(mod, name, value),
            lambda: setattr(mod, name, old), "%s.%s=%s" % (module, name, value))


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
    (_ref("find_log"), test_pins_canlogs),
    (_sf("est_fresh"), test_established),
    (_sf("est_mainc"), test_established),
    (_sf("est_pilot"), test_established),
    (_sf("est_boundary"), test_established),
] + [
    (_ck(r), {"b1": test_judge_b1, "b2a": test_judge_b2a, "b2b": test_judge_b2b,
              "b3": test_judge_b3,
              "premise": test_judge_b1}[r.split("_")[0]])
    for r in sorted(_CK_RULES)
] + [
    (_lp("vcu_to_charger"), test_loop),
    (_lp("charger_to_vcu"), test_loop),
    (_lp("delivered"), test_loop),
    (_const("vehicle_sim", "TRANSIENT_DELAY_S", 5.0), test_model_b1),
    (_const("vehicle_sim", "WAKE_SOC_S", 0.0), test_model_b2a),
    (_const("vehicle_sim", "STALE_WAKE_DEFAULT", False), test_model_b2a),
    (_const("sim_fidelity_loop", "SIM_DEFAULTS", ()), test_model_b2a),
    (_const("vehicle_sim", "RESET_ON_PULL_DEFAULT", False), test_model_b2b),
    (_const("sim_fidelity_loop", "SIM_DEFAULTS", ("B2a",)), test_model_b2b),
    (_const("vehicle_sim", "RESET_AFTER_DROP_S", 3.0), test_model_b2b),
    (_const("vehicle_sim", "HOLD_RAMP_PAGES", 20), test_model_b3),
    (_const("vehicle_sim", "HOLD_DITHER_DEFAULT", False), test_model_b3),
    (_const("sim_fidelity_loop", "SIM_DEFAULTS", ("B2a", "B2b")), test_model_b3),
    (_bms_drops_wake_soc_s(), test_model_b2a_extended),
    (_const("sim_fidelity_loop", "MODELS", LP.MODELS + ("B4",)), test_no_b4_check),
    (_mu("new_band_only"), test_mutations_runner),
    (_mu("void_survives"), test_mutations_runner),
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
