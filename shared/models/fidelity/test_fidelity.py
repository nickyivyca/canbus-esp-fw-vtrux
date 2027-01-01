"""Tests for measures.py, reference.py's pins and summary, the judges, the
loop and the models' behaviours

Moved from the charge-interposer's sim_fidelity_test.py (charge-interposer/main
2571fc55, 2026-12-28)
(spec 12 "9.1"; the charge-interposer reviewer's acceptance of the design,
2026-12-08, step (1)).

Each measure runs on a hand-made frame stream, encoded with protocol.py's
encoders and the vehicle DBCs (the bytes the simulators send), whose figures
are known by construction. Needs the public repo's DBCs (P.dbc_dir), not
REVERSE_IT_DIR. Also: the m-fidelity judges (step (2)), the closed loop,
and the spec 12 "9.1" behaviours of the VCM and the BMS (step
(3)), each model alone, switched on and off, measured with the same
measures. Also records.py, the harness's call full_charge_holds(), and the
loads' 12 V steps.

    python3.13 -B test_fidelity.py [--can-fail]

--can-fail switches off each of sim_fidelity.RULES in turn (and the
extractor's pin check, the checks' and the loop's RULES), and changes one
figure of each model, and runs the test that guards it, which must then
fail; a control run with nothing switched off must pass first.
"""

import json
import os
import random
import re
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "python"))
from vtrux_models import Clock, Frame, connect                     # noqa: E402
from vtrux_models import wire as P                          # noqa: E402
from vtrux_models.bms import bms as BM                      # noqa: E402
from vtrux_models.charger import charger as CH              # noqa: E402
from vtrux_models.fidelity import captures                  # noqa: E402
from vtrux_models.fidelity import check as CK               # noqa: E402
from vtrux_models.fidelity import events as EV              # noqa: E402
from vtrux_models.fidelity import loop as LP                # noqa: E402
from vtrux_models.fidelity import measures as SF            # noqa: E402
from vtrux_models.fidelity import mutations as MU           # noqa: E402
from vtrux_models.fidelity import records as RC             # noqa: E402
from vtrux_models.fidelity import reference as REF          # noqa: E402
from vtrux_models.fidelity.parallel import pmap             # noqa: E402
from vtrux_models.loads import Loads, hv_draw_a             # noqa: E402
from vtrux_models.loads import loads as LD                  # noqa: E402
from vtrux_models.pack import Pack                          # noqa: E402
from vtrux_models.truck import PACK_TO_BMS, Truck           # noqa: E402
from vtrux_models.vcm import VCM                             # noqa: E402
from vtrux_models.vcm import charge_control as CC           # noqa: E402

EXP = P.Dbc("vtrux-powertrain-experimental.dbc")
DEC = SF.Decoder()


def grid(t0, t1, dt):
    n = int(round((t1 - t0) / dt))
    return [round(t0 + i * dt, 4) for i in range(n + 1)]


def cmd_cyclic(t0, t1, dt=0.3):
    """The VCM's cyclic page 09 (presence only)."""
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


def bel(t, state, src=0, arb=SF.BEL_STATUS, plug=0):
    return (t, arb, P.encode(P.BEL, SF.BEL_STATUS,
                             {"BELINV_state": state, "BELINV_shutdownSource": src,
                              "BELINV_vehicleConnected": plug},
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
    # 40 s with no VCM frame, then CHARGER with no STAND_BY before it
    f += page00(241.0, 1, P.MODE_CHARGER) + page00(244.0, 1, P.MODE_LOW_POWER)
    f += [ilim(t, 19.0) for t in grid(3.6, 69.9, 0.3)]
    return f


def test_startup_transients():
    """Three session starts: the first frame of CHARGER/1, one after
    STAND_BY, one after 40 s with no VCM frame. Each with its Low Power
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
    """Two wakes: the first 1.0 s after the VCM's first frame (trusted), SoC
    13.5 % for 1.0 s then 80 % (offset 66.5), hires 13.67 -> 80.12, the
    fill values 1023.5 A for 0.5 s and 8.19 V for 0.1 s, Ready up at
    +0.4 s; the second after a 10 s BMS silence the VCM ran through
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


# ---- AC -----------------------------------------------------------------------
def evap_flag(t, up):
    return (t, SF.EVAP, P.encode(EXP, SF.EVAP, {"vcm_evap_active": up}))


def ceiling_frames():
    """Four sessions, STAND_BY between them, a setpoint every 0.3 s:
      1.0 s    83 %, flag up, the first 0x410 stale at 60 %; Low Power at
               4.0 s, STAND_BY at 40.0 s; 0.0 A but for one 2.0 A at 2.5 s
      50.0 s   83 %, flag down, Low Power at 53.0 s
      100.0 s  79.5 %, flag up, Low Power at 103.0 s
      150.0 s  80 %, flag up, Low Power at 153.5 s, CHARGER at 170.0 s"""
    f = []
    for t0, t_lp, t_end, last in ((1.0, 4.0, 40.0, P.MODE_STANDBY),
                                  (50.0, 53.0, 90.0, P.MODE_STANDBY),
                                  (100.0, 103.0, 140.0, P.MODE_STANDBY),
                                  (150.0, 153.5, 170.0, P.MODE_CHARGER)):
        f += page00(t0, 1, P.MODE_CHARGER) + page00(t_lp, 1, P.MODE_LOW_POWER)
        f += page00(t_end, int(last == P.MODE_CHARGER), last)
    for t in grid(0.1, 180.0, 0.3):
        f.append(ilim(t, 2.0 if t == 2.5 else 0.0))
    for t in grid(0.0, 180.0, 0.1):
        f.append(m410(t, 60.0 if t < 1.5 else 83.0 if t < 95.0
                      else 79.5 if t < 145.0 else 80.0))
        f.append(evap_flag(t, 0 if 45.0 <= t < 95.0 else 1))
    return f


def test_ceiling_starts():
    """Only the first and the last session count: 80 % or more, read at the
    Low Power, with the flag up. The 2.0 A before the first Low Power is
    seen. The flag's frames count in neither the stream's frames nor its
    span. Can-fail: ac_evap, ac_soc, ac_from_start."""
    rows = measure(ceiling_frames(), SF.ceiling_starts)
    got = [(r["start_t"], r["soc"], r["delay_s"], r["hold_s"], r["then"],
            r["setpoint_min"], r["setpoint_max"]) for r in rows]
    assert got == [(1.0, 83.0, 3.0, 36.0, "STAND_BY", 0.0, 2.0),
                   (150.0, 80.0, 3.5, 16.5, "CHARGER", 0.0, 0.0)], got
    assert rows[0]["setpoint_frames"] == 131, rows[0]     # both ends
    fr = sorted(ceiling_frames(), key=lambda x: x[0])
    s = SF.streams([evap_flag(-5.0, 1)] + fr + [evap_flag(500.0, 1)], DEC)
    ts = [x[0] for x in fr if x[1] != SF.EVAP]
    assert (s.n, s.t0, s.t1) == (len(ts), ts[0], ts[-1]), (s.n, s.t0, s.t1)


# ---- PG -----------------------------------------------------------------------
def page_frames():
    """One frame per 50 ms slot from 1.0 s: a start (CHARGER with the flow bit
    off x5, 03.05, page 01 x2), CHARGER x10, 03.00, the rotation from page 01
    for 20 frames, then a handle pull out of Low Power: Low Power x3, the flow
    drop and the pages after it. The charger is back in 12 at 1.7 s, its plug
    comes out at 3.0 s, and it goes on for 5 s."""
    def m(on, mode, n):
        return [P.enc_master(on, mode)] * n
    zero = P.enc_setpoint(P.VLIM_DEFAULT_COUNTS, 0)
    cyc = [zero, P.enc_soc(50), P.enc_03_02(0), P.CONST_03_04, P.enc_03_07(0),
           P.CONST_03_06]
    pages = (m(0, P.MODE_CHARGER, 5) + [P.enc_03(5, 1)] + [zero] * 2
             + m(1, P.MODE_CHARGER, 10) + [P.enc_03(0, 1)] + (cyc * 4)[:20]
             + m(1, P.MODE_LOW_POWER, 3) + m(0, P.MODE_LOW_POWER, 1)
             + [P.enc_03(0, 0), P.enc_03(5, 0), P.enc_03_06(0), P.enc_03_07_stop()]
             + m(0, P.MODE_STANDBY, 5) + [P.enc_03(1, 1)] * 20)
    f = [(round(1.0 + 0.05 * i, 4), SF.CMD, d) for i, d in enumerate(pages)]
    f += [bel(t, 12 if t < 1.45 or 1.7 <= t < 3.0 else 15, plug=int(t < 3.0))
          for t in grid(0.0, 9.0, 0.1)]
    return f


def test_page_runs():
    """One new command: 10 frames, then 03.00 once, then page 01 0.10 s after
    the last page 00; the charger came back to 12 once, 0.2 s before the 03.00.
    One stop, at a pull out of Low Power: the 3 frames of Low Power before it
    are its own, no command; every page to the last, the STAND_BY 0.25 s
    after the drop, then silence. The start's CHARGER with the flow bit off is no
    stop. Can-fail: pg_resend, pg_flow_drop."""
    m = measure(page_frames(), SF.page_runs)
    assert len(m["commands"]) == 1 and len(m["stops"]) == 1, m
    c, x = m["commands"][0], m["stops"][0]
    assert c == {"t": 1.4, "command": "CHARGER/1", "frames": 10, "then": "03.00=1",
                 "then_frames": 1, "first_cyclic": "01", "gap_s": 0.1,
                 "charger_returns": 1, "after_12_s": 0.2}, c
    assert x["mode"] == "LOW_POWER" and x["plug_in"] is False, x
    assert x["runs"] == [["LOW_POWER/0", 1], ["03.00=0", 1], ["03.05=0", 1],
                         ["03.06=0", 1], ["03.07=0", 1], ["STAND_BY/0", 5],
                         ["03.01=1", 20]], x
    assert (x["resend"], x["standby_s"]) == (3, 0.25), x
    assert x["silent_s"] == round(9.0 - (x["t"] + 29 * 0.05), 3), x


def test_page_summary():
    """The bursts judged are the ones in which the charger came back once; the
    others are listed apart. The stops go by kind and by their pages, with each
    run's lowest and highest number of frames. Can-fail: the extractor's
    one_return."""
    def cmd(n, back):
        return {"command": "CHARGER/1", "frames": n, "then": "03.00=1",
                "then_frames": 1, "first_cyclic": "01", "gap_s": 0.1,
                "charger_returns": back, "after_12_s": 1.6 if back else None}

    def stop(plug, n):
        return {"mode": "CHARGER", "plug_in": plug, "resend": 0, "standby_s": 0.65,
                "silent_s": 3.0, "runs": [["CHARGER/0", 1], ["03.00=1", n]]}
    s = REF.summarise_pages({
        "a": {"commands": [cmd(62, 1), cmd(33, 0)], "stops": [stop(True, 9)]},
        "b": {"commands": [cmd(103, 2), cmd(55, 1)],
              "stops": [stop(True, 10), stop(False, 9)]}})
    assert s["burst_frames"] == [55, 62] and s["commands"] == 4, s
    assert s["other_bursts"] == [["a", "CHARGER/1", 33, 0],
                                 ["b", "CHARGER/1", 103, 2]], s
    k = s["stops"]["stop in CHARGER"]
    assert k["stops"] == 2 and k["sequences"] == [
        {"pages": ["CHARGER/0", "03.00=1"], "captures": ["a", "b"],
         "frames": [[1, 1], [9, 10]]}], k
    assert s["stops"]["pull in CHARGER"]["stops"] == 1, s


# ---- the extractor ------------------------------------------------------------
def test_diff():
    """--check's comparison names a changed figure, deep in a list; each
    committed reference.json passes its pin, and a copy with one figure
    edited fails it."""
    a = {"x": [1, {"y": 2.0}], "z": 3}
    assert REF.diff(a, {"x": [1, {"y": 2.0}], "z": 3}) == []
    d = REF.diff(a, {"x": [1, {"y": 2.5}], "z": 3})
    assert d == ["/x[1]/y: 2.0 != 2.5"], d
    with captures.scratch_run("models-fidelity-test") as tmp:
        for model in REF.BEHAVIOURS:
            assert REF.check_json(model) == [], REF.check_json(model)
            with open(REF.ref_path(model), "rb") as f:
                body = f.read()
            p = os.path.join(tmp, "ref.json")
            with open(p, "wb") as f:
                f.write(body.replace(b"0.", b"1.", 1))
            probs = REF.check_json(model, p)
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


HOLD_TEXT = """== a [OK] bus 1
  LOW POWER stretch from 1970-01-01 00:16:40 UTC, 9000 s (2.50 h)
     15 |  9.00/ 2.00/ 3.20 |    0% |
     20 |  2.40/ 2.00/ 3.20 |    0% |
     25 |  2.20/ 2.00/ 3.20 |    0% |
     30 |  2.10/ 2.00/ 3.20 |    0% |

== b [OK] bus 1
  LOW POWER stretch from 1970-01-01 00:16:40 UTC, 600 s (0.17 h)
      5 |  2.90/ 2.00/ 3.20 |    0% |
"""
TOPS_TEXT = """phase 2: genuine tops of charge. <=3.0 = first second

a  (900 s stored)
  <=3.0  t=   300  chgmax= 3.00 soc= 99.51 vmax=3.364
  =0     t=   400  chgmax= 0.00 soc=100.00 vmax=3.375
  LowPwr t=   500  chgmax= 0.00 soc=100.00 vmax=3.590
    t=    60 chgmax=  0.00 soc= 91.00 vmax=8.190
    t=   120 chgmax=171.25 soc= 94.01 vmax=3.334
    t=   300 chgmax=  3.00 soc= 99.51 vmax=3.364
"""


ENDINGS_TEXT = """\
session   mode    STBY |  chg!12     src vehConn  evseCn |    HVIL     EPO   mainc | src value
a_M0      LOW_P   0.25 |   -1.12   -1.12   -1.12   -1.12 |   -0.02   +0.30   +0.34 | 11
b         CHARG   0.65 |   -0.58   -0.58       -       - |   +0.90   +1.12   +1.16 | 3
b         CHARG   0.65 |   -0.58   -0.58       -       - |   +0.90   +1.12   +1.16 | 3
b         CHARG   0.65 |   -0.55   -0.55       -       - |   +0.85   +1.10   +1.14 | 3
c         CHARG   0.65 |   -0.55   -0.55       -       - |       -   +1.10   +1.14 | 3
d         EXPOR   0.20 |       -   +0.38       -       - |   +0.03   +0.28   +0.32 | 14
e         CHARG   0.25 |   -2.93   +0.67       -       - |   +0.51   +0.76   +0.80 | 14
  src      at or before HVIL: 42 of 44   (of the HVIL-before-drop pulls: 5 of 5)
"""


def _wake_end(source, on_plug, plug_out=None, silences=(), last=None, pilot=None):
    return {"source": source, "on_plug": on_plug, "plug_out": plug_out,
            "silences": list(silences), "last": last, "pilot": pilot}


def _pilot(at_fall, back, lost_s):
    return {"at_fall": at_fall, "back": back, "lost_s": lost_s}


WAKE_ENDINGS = [
    _wake_end(11, [[0.14, 0], [1.54, 1], [2.6, 0]], -1.0, [[0.5, 1.0]], 3.5,
              _pilot(1, True, 2.4)),
    _wake_end(11, [[0.15, 0]], -1.0, last=0.51, pilot=_pilot(0, False, 0.4)),
    _wake_end(11, [[0.15, 0], [0.4, 1]], 0.2, pilot=_pilot(1, True, None)),
    # the same, listed twice
    _wake_end(11, [[0.15, 0], [0.4, 1]], 0.2, pilot=_pilot(1, True, None)),
    _wake_end(3, [[4.4, 0]], last=4.6),
    _wake_end(3, [[2.07, 0]], 1.0, last=2.2),
    _wake_end(14, [])]                              # its log ends before it falls


DONE_ROWS = [
    {"capture": "a", "hours": 1.5, "first": 0, "falls": [[1.01, 0], [252.0, 0], [2.0, 1]],
     "held": [30, 15.2], "not_counted": 40.0,
     "runs": [{"rise_s": 71.8, "a": [2.5, 1.004]}, {"rise_s": None, "a": [0.0]},
              {"rise_s": 71.8, "a": [2.5, 1.004]}]},
    {"capture": "b", "hours": 0.25, "first": 1, "falls": [], "held": None,
     "not_counted": 90.5, "runs": []}]


def test_records():
    """records.py: a hold's figures come only from its settled part, from
    20 minutes after its Low Power; a hold with none is named; a top's rows
    leave out the one from before the contactors closed; an ending that is
    listed twice counts once, and neither the end of an export nor a row with source 14,
    which comes after the STAND_BY, counts; a stretch
    of CD that is there twice counts once, and a pause of the log is no boot; a
    source that is missing or not its pin is refused; each committed records.json passes its
    pin and an edited copy does not. Can-fail: settled, precharge,
    once, charges_only, cause, boots, source_pin."""
    def win(t, ibat, **kw):
        return dict({"t": t, "ibat": ibat, "chgmax": 0, "idc": 2.3, "soc": 100.0,
                     "p12": 60.0, "vdc": 420.0}, **kw)
    w = [win(1000 + 1200 + 60 * k, 0.1 * k) for k in range(11)]
    w += [win(1100, 9.0), win(2500, 9.0, chgmax=2), win(2500, 9.0, idc=6.0),
          win(2500, 9.0, soc=99.0)]
    holds, without = RC.settled_holds({"a": w, "b": [win(1100, 9.0)]}, HOLD_TEXT)
    assert holds == {"a": {"windows": 11, "setpoint_a": 2.2, "p12_w": 60,
                           "pack_v": 420.0, "ibat_p10_a": 0.1,
                           "ibat_p90_a": 0.9}}, holds
    assert without == ["b"], without
    assert RC.tops_of_charge(TOPS_TEXT) == {"a": {
        "rows": [[94.01, 171.25], [99.51, 3.0]], "soc_at_3a": 99.51,
        "soc_at_0a": 100.0}}, RC.tops_of_charge(TOPS_TEXT)
    ends = RC.session_endings(ENDINGS_TEXT)
    assert ends == {"11": [[-0.02, 0.3, 0.34]],
                    "3": [[0.85, 1.1, 1.14], [0.9, 1.12, 1.16]]}, ends
    wk = RC.wake_endings(WAKE_ENDINGS)
    assert wk == {
        "pull": {"fall": [0.14, 0.15, 0.15], "back": [1.54], "silence_s": [1.0],
                 "first": [1.5], "stopped": [0.51], "pilot_there": [True, True],
                 "pilot_gone": [False], "slow_s": [2.4], "quick_s": [0.4]},
        "plug_in": {"fall": [4.4], "last": [4.6]},
        "late_pull": {"fall_after_out": [1.07]}, "bounce": [0.25]}, wk
    assert RC.charge_done(DONE_ROWS) == {
        "captures": 2, "held": {"a": [30, 15.2]},
        "falls_s": [1.01], "not_counted_s": 90.5,
        "runs": [{"capture": "a", "rise_s": 71.8, "a": "2.50 1.00"},
                 {"capture": "a", "rise_s": None, "a": "0.00"}]}
    with captures.scratch_run("models-fidelity-test") as d:
        p = os.path.join(d, *RC.TOPS.split("/"))
        for made in (False, True):
            if made:
                os.makedirs(os.path.dirname(p))
                with open(p, "w", encoding="utf-8") as f:
                    f.write(TOPS_TEXT)
                texts = {RC.TOPS: TOPS_TEXT, RC.ENDINGS: ENDINGS_TEXT,
                         RC.WAKES: json.dumps(WAKE_ENDINGS),
                         RC.DONE: json.dumps(DONE_ROWS), RC.TIMING: "[]",
                         RC.CLOSING: "[]"}
                pins = {}
                for rel, text in texts.items():
                    q = os.path.join(d, *rel.split("/"))
                    os.makedirs(os.path.dirname(q), exist_ok=True)
                    with open(q, "w", encoding="utf-8") as f:
                        f.write(text)
                    pins[rel] = REF.sha256_file(q)
                assert RC.read_sources("bms", d, pins) == texts
            try:
                RC.read_sources("bms", d, {RC.TOPS: "0" * 64})
            except REF.Refused as e:
                assert ("not its pin" if made else "missing") in str(e), e
            else:
                raise AssertionError("a wrong source was read")
        for model in RC.SOURCES:
            assert RC.check_json(model) == [], RC.check_json(model)
            with open(RC.path_of(model), "rb") as f:
                body = f.read()
            q = os.path.join(d, "records.json")
            with open(q, "wb") as f:
                f.write(body.replace(b"9", b"8", 1))
            probs = RC.check_json(model, q)
            assert len(probs) == 1 and "pinned" in probs[0], probs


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
    closed from 0.5 s, before the VCM's CHARGER. With standby too, a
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
    # the boundary, not the VCM's CHARGER, opens the search: a charge in 12
    # with the contactors closed from 0.5 s is established at 0.5 s, 0.5 s
    # before the command (as the core arms in all 8 B1 captures, ~0.1 s
    # before it); a STAND_BY at 0.8 s is a boundary, so the 12 before it
    # does not count and the charge is established at 2.0 s
    r = measure(est_frames(early=True), SF.startup_transients)[0]
    assert (r["est_from_start_s"], r["return_from_est_s"]) == (-0.5, 69.5), r
    rows = measure(est_frames(early=True, standby=True), SF.startup_transients)
    assert rows[0]["est_from_start_s"] == 1.0, rows


# ---- the m-fidelity judges (check.py) ----------------------------
def _pg_ref(kind):
    """PG's reference for one kind of stop."""
    hold = kind.endswith("LOW_POWER")
    return {"stops": 2, "resend": [14, 18] if hold else [0, 0],
            "standby_s": [0.25, 0.26] if hold else [0.65, 0.7],
            "silent_s": [1.0, 3.0],
            "sequences": [{"pages": [kind[8:] + "/0", "03.00=0", "STAND_BY/0"],
                           "frames": [[1, 1], [9, 10], [1, 5]]}]}


def _pg(kind, **change):
    """GOOD's stops with one of them changed."""
    stops = GOOD["PG"]["stops"]
    return {"stops": dict(stops, **{kind: dict(stops[kind], **change)})}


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
                   "ramp_steps": [[1.4, 2.9, 3.2]], "values": [0.0, 2.9]},
            "AC": {"delays_s": [3.152], "holds_s": [46.7], "soc": [83.0],
                   "then": ["STAND_BY"], "setpoints": [0.0],
                   "setpoint_frames": 142},
            "FH": {"holds": {
                "m": {"setpoint_a": 2.3, "p12_w": 60, "pack_v": 420.0,
                      "ibat_p10_a": 0.0, "ibat_p90_a": 0.1},
                "p": {"setpoint_a": 2.9, "p12_w": 266, "pack_v": 417.0,
                      "ibat_p10_a": 0.0, "ibat_p90_a": 0.4}}},
            "CP": {"tops": {
                "a": {"rows": [[92.0, 240.0], [93.5, 195.0], [95.0, 150.0],
                               [96.5, 105.0], [97.8, 66.0], [98.3, 10.0],
                               [99.5, 3.0]],
                      "soc_at_3a": 99.5, "soc_at_0a": 100.0},
                "b": {"rows": [[91.0, 100.0], [92.5, 200.0], [94.0, 159.5],
                               [95.5, 119.0], [97.0, 78.5], [97.5, 65.0],
                               [98.2, 11.0], [99.6, 3.0]],
                      "soc_at_3a": 99.6, "soc_at_0a": 99.9}}},
            "HV": {"endings_s": {
                "11": [[-0.02, 0.24, 0.28], [0.04, 0.29, 0.28]],
                "3": [[0.83, 1.13, 1.12], [1.03, 1.28, 1.27]],
                "4": [[0.92, -0.18, 0.1], [1.01, -0.14, -0.06]]}},
            "WK": {"pull": {"fall": [0.13, 0.17], "back": [1.3, 1.6],
                            "silence_s": [0.8, 1.0], "first": [1.3, 1.6],
                            "stopped": [0.47, 0.57],
                            "pilot_there": [True] * 3, "pilot_gone": [False] * 2,
                            "slow_s": [2.4, 2.8], "quick_s": [0.4, 1.2]},
                   "plug_in": {"fall": [3.7, 4.7], "last": [3.8, 4.9]},
                   "late_pull": {"fall_after_out": [1.08, 1.08]},
                   "bounce": [0.25]},
            "CD": {"captures": 2, "held": {"a": [900, 15.0]},
                   "falls_s": [1.0], "not_counted_s": 100.0,
                   "runs": [{"capture": "a", "rise_s": 71.8, "a": "1.00"},
                            {"capture": "a", "rise_s": 288.3, "a": "1.00"},
                            {"capture": "b", "rise_s": None, "a": "1.00"}]},
            "PG": {"burst_frames": [55, 62, 64], "then": [["03.00=1", 1]],
                   "first_cyclic": ["01"], "gap_s": [0.09, 0.11],
                   "stops": {k: _pg_ref(k) for k in CK.PG_STOPS}}},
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
    "B2b": {"reset": True, "ready_drop": {"s": 1.55}, "ready_back_s": 2.15,
            "quick": {"reset": False, "bms_until_s": 0.54}},
    "B3": {"ramp_start_s": 158.0, "ramp_s": 21.5, "ramp_steps": [1.5, 2.9, 3.0],
           "values": [0.0, 2.9],
           "dwells": {"0.00": [2.0, 2.0, 2.5], "2.90": [9.0, 9.5, 9.0]}},
    "AC": {"soc": 83.0, "delay_s": 3.15, "hold_s": 46.8, "then": "STAND_BY",
           "setpoint_frames": 140, "setpoint_min": 0.0, "setpoint_max": 0.0},
    "FH": {"holds": {"m": {"reported_a": 2.3, "bus_a": 2.3, "delivered_a": 0.9,
                           "pack_a": 0.15},
                     "p": {"reported_a": 2.9, "bus_a": 2.9, "delivered_a": 1.6,
                           "pack_a": 0.05}},
           "zero": {"reported_a": 1.4, "bus_a": 1.4, "delivered_a": 0.0,
                    "pack_a": -1.5}},
    "CP": {"slope": 28.0, "step_soc": 98.0, "step_a": 10.5, "soc_at_3a": 99.55,
           "soc_at_0a": 100.0, "a_at_100": 0.0, "leader_diff_a": 0.0,
           "bus_diff_a": 0.12, "residuals": {"a": (1.0, 66.0, 97.8)}},
    "HV": {"11": {"drop_t": 9.0, "hvil_s": 0.09, "epo_s": 0.35, "mainc_s": 0.39},
           "3": {"drop_t": 9.0, "hvil_s": 0.9, "epo_s": 1.15, "mainc_s": 1.2},
           "4": {"drop_t": 9.0, "hvil_s": 1.0, "epo_s": -0.15, "mainc_s": 0.05}},
    "WK": {"slow pull": {"drop_t": 9.0, "falls": [0.15, 2.7], "silence_s": 1.05,
                         "first": 1.55, "last": 3.1, "out": None,
                         "pilot": _pilot(1, True, 2.4)},
           "quick pull": {
               "drop_t": 9.0, "falls": [0.15], "silence_s": None, "first": None,
               "last": 0.5, "out": None, "pilot": _pilot(0, False, 0.4)},
           "stop, plug in": {"drop_t": 9.0, "falls": [4.5], "silence_s": None,
                             "first": None, "last": 4.8, "out": None},
           "stop, then the plug out": {
               "drop_t": 9.0, "falls": [2.1], "silence_s": None, "first": None,
               "last": 2.4, "out": 1.0}},
    "PG": {"commands": [
        {"command": "CHARGER/1", "frames": 62, "then": "LOW_POWER/1",
         "then_frames": 62, "first_cyclic": None, "gap_s": None},
        {"command": "LOW_POWER/1", "frames": 62, "then": "03.00=1",
         "then_frames": 1, "first_cyclic": "01", "gap_s": 0.1}],
        "stops": {k: {"runs": [[k[8:] + "/0", 1], ["03.00=0", 9], ["STAND_BY/0", 1]],
                      "resend": 18 if k.endswith("LOW_POWER") else 0,
                      "standby_s": 0.25 if k.endswith("LOW_POWER") else 0.65,
                      "silent_s": 3.0} for k in CK.PG_STOPS}},
}


GOOD["CD"] = {"runs": [72.0, 72.0, None], "stays": True, "boot": [1, 0],
              "open": False, "low_power": False, "bus": True}


def _pg_last(**change):
    """GOOD's commands with the last one changed."""
    first, last = GOOD["PG"]["commands"]
    return {"commands": [first, dict(last, **change)]}


def _fh(name, **change):
    """GOOD's holds with one hold's figures changed."""
    holds = GOOD["FH"]["holds"]
    return {"holds": dict(holds, **{name: dict(holds[name], **change)})}



def _hv(src, **change):
    """GOOD's endings with one source's figures changed."""
    return {src: dict(GOOD["HV"][src], **change)}


def _wk(end, **change):
    """GOOD's endings with one ending's figures changed."""
    return {end: dict(GOOD["WK"][end], **change)}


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
            ("b2b_back", {"ready_back_s": 1.9}),
            ("b2b_quick", {"quick": {"reset": True, "bms_until_s": 0.54}}),
            ("b2b_quick", {"quick": {"reset": False, "bms_until_s": 9.9}})],
    "B3": [("b3_ramp_start", {"ramp_start_s": 162.5}),
           ("b3_ramp_s", {"ramp_s": 30.0}), ("b3_steps", {"ramp_steps": [5.0]}),
           ("b3_steps", {"ramp_steps": []}),
           ("b3_values", {"values": [0.0, 2.4]}),
           ("b3_dwell_median", {"dwells": {"0.00": [3.5, 3.5], "2.90": [9.0]}}),
           ("b3_dwell_range", {"dwells": {"0.00": [2.0, 2.0, 2.0, 10.0],
                                          "2.90": [9.0]}})],
    "AC": [("ac_delay", {"delay_s": 1.21}), ("ac_delay", {"delay_s": None}),
           ("ac_delay", {"delay_s": 3.21}),
           ("ac_setpoint", {"setpoint_max": 0.05}),
           ("ac_setpoint", {"setpoint_min": 19.4, "setpoint_max": 19.4}),
           ("ac_setpoint", {"setpoint_frames": 0, "setpoint_min": None,
                            "setpoint_max": None}),
           ("ac_hold", {"then": "CHARGER"}), ("ac_hold", {"then": None})],
    "FH": [("fh_pack", _fh("m", pack_a=0.19)), ("fh_pack", _fh("p", pack_a=-0.09)),
           ("fh_report", _fh("m", reported_a=2.31)),
           ("fh_report", _fh("p", bus_a=2.85)), ("fh_report", _fh("p", bus_a=None)),
           ("fh_zero", {"zero": dict(GOOD["FH"]["zero"], delivered_a=0.01)}),
           ("fh_drain", {"zero": dict(GOOD["FH"]["zero"], pack_a=0.0)})],
    # a's ramp falls 30.0 A per %, b's 27.0; the step is in 97.8..98.2
    "CP": [("cp_slope", {"slope": 26.9}), ("cp_slope", {"slope": 30.1}),
           ("cp_step_soc", {"step_soc": 97.7}), ("cp_step_soc", {"step_soc": 98.25}),
           ("cp_step_soc", {"step_soc": None}), ("cp_step_a", {"step_a": 11.1}),
           ("cp_soc_3a", {"soc_at_3a": 99.4}), ("cp_soc_0a", {"soc_at_0a": None}),
           ("cp_full", {"a_at_100": 0.25}), ("cp_leader", {"leader_diff_a": 0.1}),
           ("cp_bus", {"bus_diff_a": 0.25})],
    "HV": [("hv_after_drop", _hv("3", hvil_s=x, epo_s=x and x + 0.25,
                                 mainc_s=x and x + 0.29))
           for x in (0.09, 0.72, 1.14)]
    + [("hv_after_drop", _hv("11", hvil_s=x, epo_s=x + 0.25, mainc_s=x + 0.29))
       for x in (-0.13, 0.15)]
    + [("hv_after_drop", _hv("4", hvil_s=None)),
       # after a STAND_BY, as until 2026-12-28; with HVIL; not at all
       ("hv_epo", _hv("11", epo_s=1.13, mainc_s=1.17)),
       ("hv_epo", _hv("3", epo_s=0.9, mainc_s=0.94)),
       ("hv_epo", _hv("4", epo_s=1.25, mainc_s=1.45)),
       ("hv_epo", _hv("4", epo_s=-0.3, mainc_s=-0.1)),
       # the VCM does not follow the battery's EPO
       ("hv_epo", _hv("4", drop_t=None, hvil_s=None, epo_s=None, mainc_s=None)),
       ("hv_mainc", _hv("3", mainc_s=1.4)), ("hv_mainc", _hv("3", mainc_s=0.95)),
       ("hv_mainc", _hv("11", mainc_s=None)),
       ("hv_mainc", _hv("4", mainc_s=0.35))],
    "WK": [("wk_fall", _wk("slow pull", falls=[x, 2.7])) for x in (0.02, 0.28)]
    + [("wk_silence", _wk("slow pull", silence_s=x)) for x in (None, 0.6, 1.15)]
    + [("wk_first", _wk("slow pull", first=x)) for x in (1.1, 1.8)]
    + [("wk_pilot", _wk("slow pull", pilot=_pilot(*x))) for x in (
        (0, True, 2.4), (1, False, 2.4))]
    + [("wk_pilot", _wk("quick pull", pilot=_pilot(*x))) for x in (
        (1, False, 0.4), (0, True, 0.4))]
    + [("wk_lost", _wk("slow pull", pilot=_pilot(1, True, x))) for x in (None, 1.2)]
    + [("wk_lost", _wk("quick pull", pilot=_pilot(0, False, x))) for x in (0.0, 2.4)]
    + [("wk_back", _wk("slow pull", falls=[0.15])),
       ("wk_stopped", _wk("quick pull", last=None)),
       ("wk_stopped", _wk("quick pull", last=0.7)),
       ("wk_plug_in", _wk("stop, plug in", falls=[0.15])),
       ("wk_plug_in", _wk("stop, plug in", falls=[4.9])),
       ("wk_plug_in", _wk("stop, plug in", last=None)),
       ("wk_late_pull", _wk("stop, then the plug out", falls=[4.5])),
       ("wk_late_pull", _wk("stop, then the plug out", falls=[1.9])),
       ("wk_late_pull", _wk("stop, then the plug out", falls=[]))],
    "PG": [("pg_burst", _pg_last(frames=20)), ("pg_burst", _pg_last(frames=65)),
           ("pg_then", _pg_last(then="01")), ("pg_then", _pg_last(then_frames=2)),
           ("pg_restart", _pg_last(first_cyclic="09")),
           ("pg_restart", _pg_last(gap_s=0.2)),
           ("pg_pages", _pg("pull in CHARGER", runs=[["CHARGER/0", 20]])),
           ("pg_counts", _pg("stop in CHARGER", runs=[
               ["CHARGER/0", 1], ["03.00=0", 11], ["STAND_BY/0", 1]])),
           ("pg_resend", _pg("pull in LOW_POWER", resend=0)),
           ("pg_resend", _pg("pull in CHARGER", resend=1)),
           ("pg_standby", _pg("pull in LOW_POWER", standby_s=0.65)),
           ("pg_standby", _pg("stop in CHARGER", standby_s=None))],
    "CD": [("cd_rises", {"runs": [72.0, None, None]}),
           ("cd_lead", {"runs": [73.0, 72.0, None]}),
           ("cd_lead", {"runs": [72.0, 70.0, None]}),
           ("cd_none", {"runs": [72.0, 72.0, 62.0]}),
           ("cd_stays", {"stays": False}), ("cd_boot", {"boot": [1, 1]}),
           ("cd_boot", {"boot": [0, 0]}), ("cd_open", {"open": True}),
           ("cd_low_power", {"low_power": True}), ("cd_bus", {"bus": False})],
}


def _judge(beh):
    """GOOD passes with no FAIL; each BAD row FAILs, on its own band only
    (the band's line names it); no rows is VOID."""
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
    v = CK.judge_b2b([dict(GOOD["B2b"])], syn_ref())
    line = [x for x in v.ok if x.startswith("Ready 1 -> 0 after the flow drop:")]
    assert line and ("2 of 3 flow drops, 2 of 2 where the BMS kept sending"
                     in line[0]), v.ok


def test_judge_b3():
    """fid-hold-dither's bands: the median dwell inside the reference's
    interquartile range, every dwell inside its min..max. Can-fail: b3_*."""
    _judge("B3")


def test_judge_ac():
    """fid-above-ceiling-start's bands. Can-fail: ac_*."""
    _judge("AC")


def test_judge_fh():
    """fid-full-charge-holds's bands; a hold that was not run is VOID.
    Can-fail: fh_*."""
    _judge("FH")
    short = dict(GOOD["FH"], holds={"m": GOOD["FH"]["holds"]["m"]})
    assert CK.judge_fh([short], syn_ref()).void


def test_judge_cp():
    """fid-charge-permission's bands. Can-fail: cp_*."""
    _judge("CP")
    # no drop of 20 A between two rows is no step; no row before a step is no
    # slope
    assert CK.landmarks([[92.0, 48.0], [95.0, 30.0], [97.5, 15.0], [100.0, 0.0]]) \
        == {"slope": 6.0, "before_soc": None, "step_soc": None, "step_a": None}
    assert CK.landmarks([[92.0, 48.0], [95.0, 3.0]]) == {
        "slope": None, "before_soc": 92.0, "step_soc": 95.0, "step_a": 3.0}


def test_judge_hv():
    """fid-hvil-timing's band, one for each source; a source that was not
    run, or whose session had no flow drop, is VOID. Can-fail: hv_*."""
    _judge("HV")
    for row in ({"3": GOOD["HV"]["3"]},
                dict(GOOD["HV"], **{"3": {"drop_t": None, "hvil_s": None}})):
        assert CK.judge_hv([row], syn_ref()).void, row


def test_judge_wk():
    """fid-wake-line's bands; an ending that is missing, or had no flow drop, is
    VOID. Can-fail: wk_*."""
    _judge("WK")
    short = dict(GOOD["WK"])
    del short["slow pull"]
    for row in (short, dict(GOOD["WK"], **{"quick pull": {"drop_t": None}})):
        assert CK.judge_wk([row], syn_ref()).void, row


def test_judge_pg():
    """fid-vcm-pages's bands; a session without its stop is VOID. Can-fail:
    pg_*."""
    _judge("PG")
    stops = dict(GOOD["PG"]["stops"])
    del stops["pull in LOW_POWER"]
    assert CK.judge_pg([dict(GOOD["PG"], stops=stops)], syn_ref()).void


def test_judge_cd():
    """fid-charge-done's bands; a stretch that was not replayed is VOID.
    Can-fail: cd_*."""
    _judge("CD")
    assert CK.judge_cd([dict(GOOD["CD"], runs=[72.0, 72.0])], syn_ref()).void


def test_holds_for_a_harness():
    """full_charge_holds(): ok with the models as they are, with every hold
    in its words; not ok with a wrong charger or wrong loads, nor when a
    records.json is not its pin. Can-fail: HV_FIXED_A 0.759."""
    ok, why = CK.full_charge_holds()
    assert ok and why.count("pack current") == 8, why

    class Reports(CH.Charger):
        delivered_current_a = property(lambda self: self.current)

    class Heavy(Loads):
        def _on_step(self, t, dt):
            super()._on_step(t, dt)
            self.load_current_a += 0.3
    for kw, word in (({"charger": Reports}, "it delivers nothing"),
                     ({"loads": Heavy}, "pack current")):
        ok, why = CK.full_charge_holds(**kw)
        assert not ok and word in why, (kw, why)
    real = RC.check_json
    RC.check_json = lambda model, path=None: ["%s: not its pin" % model]
    try:
        ok, why = CK.full_charge_holds()
    finally:
        RC.check_json = real
    assert not ok and why.startswith("REFUSED"), why


def test_no_b4_check():
    """No fid-charger-retry: B4 has no judge, no scenario, no model and no
    mutant (the user's Q3 ruling, 2026-12-08: every retry in the captures
    is from the old charger). The reference keeps B4's figures, recorded.
    Can-fail: B4 back in the loop's MODELS."""
    assert "B4" not in CK.JUDGES and "B4" not in CK.NAMES, CK.NAMES
    assert "B4" not in LP.MODELS and "B4" not in MU.BEHAVIOURS, LP.MODELS
    assert not [m for m in MU.MUTANTS if m[0] == "B4"]
    try:
        CK.scenario("B4")
    except ValueError:
        pass
    else:
        raise AssertionError("a B4 scenario ran")
    assert not hasattr(CH, "RETRY_AFTER_S")
    import inspect
    assert "fault_retry" not in inspect.signature(CH.Charger).parameters
    ref, probs = CK.load_ref()
    assert not probs and "B4" in ref["summary"], probs


def test_report_exit():
    """The check's exit code: 0 PASS, 1 FAIL, 3 VOID."""
    import contextlib
    import io
    ref = syn_ref()
    codes = []
    for rows in ([GOOD["B2b"]], [dict(GOOD["B2b"], reset=False)], []):
        with contextlib.redirect_stdout(io.StringIO()):
            codes.append(CK.report("B2b", CK.judge_b2b(rows, ref), "test"))
    assert codes == [0, 1, 3], codes


# ---- the closed loop (loop.py) ----------------------------------
def test_loop():
    """The models in closed loop: the VCM's CHARGER/1 reaches the charger,
    which goes to 12; its pilot frames come every 1.0 s and the BMS's 0x410
    every 0.05 s, but for its silence after the pull; a handle pull at 20 s
    reaches the VCM, which drops the flow bit 0.8-1.1 s later (spec 9's measured
    reaction to source 11 with the plug out). Can-fail: the loop's vcm_to_charger, charger_to_vcm."""
    lp = LP.Loop(soc=50.0)
    lp.at(20.0, lambda x: x.charger.unplug(x.t))
    s = SF.streams(lp.run(30.0), DEC)
    p0 = s.changes("page00")
    assert p0 and p0[0][1] == (P.MODE_CHARGER, 1) and abs(p0[0][0] - 1.0) < 0.02, p0
    bel12 = [t for t, (st, _src) in s.samples.get("bel", []) if st == 12]
    assert bel12 and bel12[0] < 2.0, bel12[:3]
    pt = s.times("pilot")
    # one 10 ms step either way: the loop sends on its 10 ms steps
    gaps = [b - a for a, b in zip(pt, pt[1:])]
    assert pt and all(abs(g - 1.0) < 0.015 for g in gaps), sorted(set(gaps))
    bt = s.times("bms_410")
    gaps = [b - a for a, b in zip(bt, bt[1:])]
    assert len([g for g in gaps if abs(g - 0.05) >= 0.015]) == 1, sorted(set(gaps))
    drops = SF.flow_drops(s)
    assert drops and 20.8 <= drops[0] <= 21.1, drops
    # the pack took the delivered current less the HV draw (RULES delivered)
    lp = LP.Loop(soc=50.0)
    lp.run(30.0)
    want = (CH.delivered_a(lp.charger.current)
            - hv_draw_a(lp.loads.p12_w, lp.pack.pack_v))
    assert abs(lp.pack.current_a - want) < 0.02, (lp.pack.current_a, want)


# ---- the spec 12 "9.1" behaviours, each model alone ---------------------------
STEP = 0.01


def charge_control(evap=False, **kw):
    """The charge control of a VCM of its own."""
    return VCM(Clock(), evap=evap,
               charge_control=CC.ChargeControl(**kw)).charge_control


def charge_run(cc, until_s, soc=50.0, chg_max=300.0, charger=(), bms=()):
    """Step a charge control alone on the 10 ms grid from start(0), with its
    frames every 50 ms as the sims send them -> [(t, CMD, data)]. `charger`: the
    charger's status pages, [(t, state, source, plug)]. `bms`: when the BMS sends
    0x410, [(from, to)]."""
    ready = P.encode(P.EPRI, 0x410, {"bcm_ready": 1, "bcm_soc": soc})
    out = []
    charger = list(charger)
    cc.start(0.0)
    out.append((0.0, SF.CMD, cc.next_frame(soc)))
    for k in range(1, int(round(until_s / STEP)) + 1):
        t = round(k * STEP, 4)
        while charger and t >= charger[0][0]:
            cc.on_charger(t, *charger.pop(0)[1:])
        if k % 5 == 0 and any(a <= t <= b for a, b in bms):
            cc.hear(Frame(t, 0x410, ready))
        cc.update(t, STEP, soc, chg_max)
        data = cc.next_frame(soc) if k % 5 == 0 else None
        if data is not None:
            out.append((t, SF.CMD, data))
    return out


def test_model_pages():
    """The VCM alone. A burst is 62 frames of page 00, page 03.00 once, and the
    rotation from page 01, wherever it had stopped. A charger's stop (source 3)
    in CHARGER mode with the plug in, and a handle pull (source 11) out of the
    hold, send the truck's pages and then nothing. With no_standby the
    rotation goes on. A replug's session starts with a burst again. Can-fail:
    BURST_FRAMES 20; HOLD_RESEND_S 0; END_PLUG_IN; STANDBY_FRAMES."""
    def runs(cc, until_s, charger, **kw):
        return measure(charge_run(cc, until_s, charger=charger, **kw), SF.page_runs)
    on = (1.0, 12, 0, 1)
    cc = charge_control()
    m = runs(cc, 20.0, [on, (10.0, 15, 3, 1)])
    c = m["commands"][0]
    assert [c[k] for k in ("frames", "then", "then_frames", "first_cyclic",
                           "gap_s")] == [62, "03.00=1", 1, "01", 0.1], c
    assert m["stops"][0]["runs"] == [
        ["CHARGER/0", 1], ["03.00=1", 9], ["03.05=1", 1], ["03.06=2", 1],
        ["03.07=0", 1], ["STAND_BY/0", 1], ["03.01=1", 4], ["03.01=3", 10],
        ["03.01=1", 6]], m["stops"]
    assert cc.next_frame(50.0) is None
    m = runs(charge_control(evap=True, start_soc=83.0), 20.0,
             [on, (10.0, 15, 11, 0)], soc=83.0)
    assert [(c["command"], c["frames"]) for c in m["commands"]] == [
        ("CHARGER/1", 62), ("LOW_POWER/1", 62)], m["commands"]
    x = m["stops"][0]
    assert x["runs"] == [
        ["LOW_POWER/0", 1], ["03.00=0", 1], ["03.05=0", 1], ["03.06=0", 1],
        ["03.07=0", 1], ["STAND_BY/0", 5], ["03.01=1", 20]], x
    assert x["resend"] == 18 and x["standby_s"] == 0.25, x
    cc = charge_control()
    cc.no_standby = True
    last = charge_run(cc, 20.0, charger=[on, (10.0, 15, 3, 1)])[-1]
    assert last[0] == 20.0 and P.page_key(last[2]) in P.CYCLIC_ROTATION, last
    cc = charge_control()
    cc.restart_on_replug = True
    m = runs(cc, 25.0, [on, (5.0, 15, 11, 0), (9.0, 11, 0, 1)],
             bms=[(0.0, 6.3), (9.8, 25.0)])
    assert [c["t"] for c in m["commands"]] == [0.0, 18.9], m["commands"]
    assert [c["first_cyclic"] for c in m["commands"]] == ["01", "01"], m


def test_model_b1():
    """B1: Low Power on the 3.10 s frame slot after the session's CHARGER,
    held TRANSIENT_HOLD_S, then CHARGER; none with the model off.
    Can-fail: TRANSIENT_DELAY_S 5 s."""
    rows = measure(charge_run(charge_control(startup_transient=True), 80.0),
                   SF.startup_transients)
    r = rows[0]
    assert r["delay_s"] is not None and abs(r["delay_s"] - 3.1) < 0.03, r
    assert abs(r["hold_s"] - 63.4) < 0.06 and r["then"] == "CHARGER", r
    rows = measure(charge_run(charge_control(), 80.0), SF.startup_transients)
    assert rows and rows[0]["lp_t"] is None, rows


def test_model_charge_done():
    """bcm_chg_done in closed loop: not in a charge, nor with B1's Low Power; 62 s
    after the closing, at 6.1 s, where a start above the ceiling leaves the pack at 0 A; and off
    again after a handle pull's loss of power. Can-fail: CHG_DONE_S."""
    lp = LP.Loop(soc=50.0, models=LP.MODELS)
    lp.run(30.0)
    assert lp.charge_control.mode == P.MODE_LOW_POWER and lp.bms.chg_done == 0
    lp = LP.Loop(soc=83.0, evap=True, models=LP.MODELS)
    lp.at(76.0, lambda x: x.charger.unplug(x.t))
    lp.run(86.0)
    done = [(t, P.decode(P.EPRI, 0x410, d)["bcm_chg_done"])
            for t, i, d in lp.frames if i == 0x410]
    edges = [(t, b) for (_u, a), (t, b) in zip(done, done[1:]) if a != b]
    assert [b for _t, b in edges] == [1, 0], edges
    assert abs(edges[0][0] - 68.1) <= 0.2 and 76.0 < edges[1][0] < 79.0, edges


def test_model_b3():
    """B3: after the evap cutoff the setpoint holds HOLD_LEVEL_A, ramps
    through HOLD_RAMP_A from HOLD_RAMP_START_S (one value per 12 pages,
    21.6 s), then alternates 0 / 2.9 A for whole pages of the drawn dwells
    (here 0.9 s and 3.0 s), with no frame noise; the dwells come from the
    reference json; with the model off, no 0 / 2.9 A. The model is ON by
    default (the charge-interposer reviewer, 2026-12-08), in ChargeControl()
    and in the loop without `models`. Can-fail: HOLD_RAMP_PAGES 20;
    HOLD_DITHER_DEFAULT False; SIM_DEFAULTS without B3."""
    d = CC.load_dwells()
    assert sorted(d) == [0.0, 2.9] and len(d[0.0]) > 1000 and len(d[2.9]) > 1000, \
        {k: len(v) for k, v in d.items()}
    for on in ({"hold_dither": True}, {}):          # {}: the default
        cc = charge_control(evap=True, dwells={0.0: [0.9], 2.9: [3.0]}, **on)
        fr = charge_run(cc, 230.0, soc=80.0)
        lp = cc.complete_t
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
    r = measure(charge_run(charge_control(evap=True, hold_dither=False), 230.0, soc=80.0),
                SF.hold_dither)[0]
    assert r["values"] != [0.0, 2.9], r["values"]
    assert LP.Loop().charge_control.hold_dither is True, LP.Loop().models
    assert LP.Loop(models=()).charge_control.hold_dither is False


def test_model_ac():
    """AC: a start at 80 % or more with evap: every setpoint 0.0 A and Low
    Power on the 3.15 s frame slot, with no return to CHARGER, whatever B1
    and B3 are set to, for 400 s. A start without evap, or one below 80 %
    that then reaches it, keeps the CC setpoint and the 1.2 s cutoff. A
    restart decides it again from the SoC it starts at. Can-fail:
    ABOVE_CEILING_SETPOINT_A 19.4; ABOVE_CEILING_LP_DELAY_S 1.18;
    CEILING_SOC_PCT 84."""
    def run(until_s, soc, **kw):
        cc = charge_control(**kw)
        s = SF.streams(charge_run(cc, until_s, soc=soc), DEC)
        return s, [v for _t, v in s.samples["ilim"]]
    for kw in ({}, {"startup_transient": True}, {"hold_dither": False}):
        for soc in (80.0, 83.0):
            s, il = run(400.0, soc, evap=True, start_soc=soc, **kw)
            p0 = s.changes("page00")
            assert [k for _t, k in p0] == [(P.MODE_CHARGER, 1),
                                           (P.MODE_LOW_POWER, 1)], (kw, p0)
            assert abs(p0[1][0] - p0[0][0] - 3.15) < 0.001, (kw, p0)
            assert set(il) == {0.0} and len(il) > 1000, (kw, sorted(set(il))[:5])
    s, il = run(20.0, 83.0, start_soc=83.0)
    assert len(s.changes("page00")) == 1 and min(il) > 18.0, min(il)
    s, il = run(20.0, 80.0, evap=True, start_soc=79.9)
    assert s.changes("page00")[1][0] < 1.5 and min(il) > 18.0, min(il)
    # a session from 79 %, then one that starts at 82 %
    cc = charge_control(evap=True, start_soc=79.0)
    first = SF.streams(charge_run(cc, 20.0, soc=79.0), DEC)
    assert min(v for _t, v in first.samples["ilim"]) > 18.0
    cc.update(20.0, STEP, 82.0, 300.0)
    cc._restart(20.01)
    out = []
    for k in range(2001, 6001):
        t = round(k * STEP, 4)
        cc.update(t, STEP, 82.0, 300.0)
        if k % 5 == 0:
            out.append((t, SF.CMD, cc.next_frame(82.0)))
    s = SF.streams(out, DEC)
    lp = [t for t, k in s.changes("page00") if k[0] == P.MODE_LOW_POWER]
    assert cc.restarts == 1 and lp and abs(lp[0] - 23.15) < 0.06, lp
    assert {v for _t, v in s.samples["ilim"]} == {0.0}


def bms_alone(**kw):
    """A BMS on a 50 % pack, with no VCM and no charger: both its wires high."""
    clock = Clock()
    pk = Pack(clock, soc_pct=50.0, imbalance_pct=0.4, seed=1)
    bms = BM.BMS(clock, **kw)
    for name in PACK_TO_BMS:
        connect(pk, name, bms)
    bms.set_input("hvil_line", 1)
    bms.set_input("bms_wake", 1)
    return bms


def bms_run(bms, until_s, wires=()):
    """Step it on the 10 ms grid -> [(t, id, data)]. `wires`: [(t, input,
    level)], in time order."""
    out, wires = [], list(wires)
    for k in range(0, int(round(until_s / STEP)) + 1):
        if k:
            bms.clock.advance(STEP)
        while wires and k * STEP >= wires[0][0] - 1e-9:
            bms.set_input(*wires.pop(0)[1:])
        bms.step()
        bms.emit()
        out += [(round(k * STEP, 4), f.arb_id, f.data)
                for f in bms.ports["pt"].drain()]
    return out


def test_model_b2a():
    """B2a: the BMS's first bcm_soc reads WAKE_SOC_LOW_PCT low for its
    first 1.03 s (11 frames), with bcm_chg_max 1023.5, bcm_cell_vmax 8.19
    and Ready 0 in its first frame(s); with the model off, the true values.
    The model is ON by default (the user's Q1 ruling, 2026-12-08), in
    BMS() and in the loop without `models`; models () turns it off.
    Can-fail: WAKE_SOC_S 0; STALE_WAKE_DEFAULT False; SIM_DEFAULTS ()."""
    for kw in ({"stale_wake": True}, {}):          # {}: the default
        r = measure(bms_run(bms_alone(**kw), 3.0), SF.wakes)[0]
        assert 1.05 <= (r["soc0_s"] or 0) <= 1.135, (kw, r)
        assert r["soc_offset"] == 10.0, r  # inside the captures' 4.0-20.5 %
        assert (r["chg_max0"] == SF.FILL_CHG_MAX
                and r["vmax0"] == SF.FILL_VMAX), r
        assert (r["ready_up_s"] is not None
                and 0.4 <= r["ready_up_s"] <= 0.55), r
    r = measure(bms_run(bms_alone(stale_wake=False), 3.0),
                SF.wakes)[0]
    assert r["soc0_s"] is None and r["chg_max0"] != SF.FILL_CHG_MAX, r
    assert LP.Loop().bms.stale_wake is True, LP.Loop().models
    assert LP.Loop().models == {"B2a", "B2b", "B3"}, LP.Loop().models
    assert LP.Loop(models=()).bms.stale_wake is False


def test_model_b2a_extended():
    """B2a's stale SoC run extended to test the spec (the user's Q1 ruling,
    2026-12-08: up to the spec's ~60 s): with wake_soc_s 60 the first
    bcm_soc reads low for 60 s (601 frames), the fill values and Ready
    keep their capture figures. Can-fail: the BMS drops wake_soc_s."""
    fr = bms_run(bms_alone(stale_wake=True, wake_soc_s=60.0), 65.0)
    # the fill values and Ready: the wake measure (it follows WAKE_LOOK_S)
    r = measure(fr, SF.wakes)[0]
    assert r["chg_max0"] == SF.FILL_CHG_MAX and r["vmax0"] == SF.FILL_VMAX, r
    assert r["ready_up_s"] is not None and 0.4 <= r["ready_up_s"] <= 0.55, r
    # the stale SoC's whole run, past the measure's window
    v0, d0, v1 = measure(fr, lambda s: SF._first_run(s, "bcm_soc", 0.0, 65.0))
    assert d0 is not None and 60.0 <= d0 <= 60.15, (v0, d0, v1)
    assert v1 is not None and v1 - v0 == 10.0, (v0, d0, v1)


def _bms_drops_wake_soc_s():
    """Mutant: the BMS ignores its wake_soc_s (always the default)."""
    orig = BM.BMS.__init__

    def init(self, *a, **k):
        k.pop("wake_soc_s", None)
        orig(self, *a, **k)
    return (lambda: setattr(BM.BMS, "__init__", init),
            lambda: setattr(BM.BMS, "__init__", orig),
            "the BMS drops wake_soc_s")


def test_model_b2b():
    """B2b: the wake line gives the BMS its power. The line low at 1.14 s, back at
    1.75 s and low for good at 3.7 s, as at a pull whose flow drop is at 1 s: no
    frame from +0.54 s to +1.55 s, then a boot, with the chg_max fill, Ready off
    until +2.12 s and the contactor state 0, and chg_max ramps from 150.75 A;
    then no frame again. A line that is back after 0.25 s, less than the
    hold-up, changes nothing (debuglog_M6). A pull is a slow one by default (the
    user's Q2 ruling, 2026-12-08), and in the loop without `models`. Can-fail:
    BOOT_S 2.25; HOLD_UP_S 0.2; SIM_DEFAULTS without B2b."""
    at = 8.0                                    # the contactors have closed by then
    drop = cmd_cyclic(0.0, at + 8.0) + page00(0.5, 1, P.MODE_CHARGER, burst=1)
    drop += page00(at + 1.0, 0, P.MODE_CHARGER, burst=1)

    def run(*levels):
        f = bms_run(bms_alone(), at + 8.0, [(at + 1.03, "hvil_line", 0)] + [
            (at + t, "bms_wake", v) for t, v in levels])
        t410 = [t for t, i, _d in f if i == 0x410]
        gaps = [(a - at, b - at) for a, b in zip(t410, t410[1:]) if b - a > 0.15]
        for _a, b in gaps:                  # the first set has all five frames
            assert sorted(i for t, i, _d in f if abs(t - at - b) < 1e-6) == list(
                SF.BMS_IDS), b
        return measure(f + drop, SF.bms_resets)[0], gaps, t410[-1] - at
    r, gaps, last = run((1.14, 0), (1.75, 1), (3.7, 0))
    assert len(gaps) == 1 and 1.48 <= gaps[0][0] <= 1.55, gaps
    assert abs(gaps[0][1] - 2.55) < 1.1 * STEP and 4.0 <= last <= 4.1, (gaps, last)
    assert r["reset"] and abs(r["ready_drop"]["s"] - 1.55) < 0.02, r
    assert abs(r["ready_back_s"] - 2.15) < 0.02, r
    assert abs(r["fill_s"] - 1.55) < 0.02 and abs(r["mainc0_s"] - 1.55) < 0.02, r
    assert r["ramp_from"] == 150.75, r     # partstruck's first ramp value
    # off for 5.2 s: Ready as soon as at a wake
    f = bms_run(bms_alone(), 9.0, [(1.0, "bms_wake", 0), (5.8, "bms_wake", 1)])
    ready = [t for t, v in bms_state(f, "bcm_ready") if v and t > 5.8]
    assert len(ready) == 1 and abs(ready[0] - 7.05) < 0.02, ready
    r, gaps, last = run((1.14, 0), (1.39, 1))
    assert not r["reset"] and not gaps and last > 7.85, (r, gaps, last)
    r, gaps, last = run((1.14, 0))
    assert not r["reset"] and not gaps and 1.48 <= last <= 1.55, (r, gaps, last)
    assert LP.Loop().charger.pilot_lost_s == CH.PILOT_LOST_S, LP.Loop().models
    assert CH.Charger(Clock()).pilot_lost_s == CH.PILOT_LOST_S
    assert LP.Loop(models=()).charger.pilot_lost_s == CH.PILOT_LOST_QUICK_S


def same(got, want):
    """[(t, value)] the same, each time within one 10 ms step: the times of a
    model's frames are sums of steps."""
    return (len(got) == len(want) and all(
        abs(a[0] - b[0]) < 1.1 * STEP and a[1] == b[1] for a, b in zip(got, want)))


def bms_state(f, name, i=0x410):
    """[(t, value)] of each change of one signal in bms_run()'s frames."""
    out = []
    for t, arb_id, data in f:
        if arb_id == i:
            v = P.decode(P.EPRI, i, data)[name]
            if not out or out[-1][1] != v:
                out.append((t, v))
    return out


def test_model_hvil():
    """The BMS alone: the HVIL line low at 1 s gives EPO 0.25 s later and the
    contactors 0.04 s after that, with no VCM. The line back leaves both as they
    are; a boot clears them. Its own EPO (a battery-led ending) opens the
    contactors 0.19 s later, and an injected open HVIL gives EPO as the wire
    does. The contactors close 6.1 s after a wake: not with the HVIL line low, and
    not after EPO, which ends the steps as it opens closed ones. Can-fail:
    EPO_AFTER_HVIL_S 0.5; MAINC_AFTER_EPO_S 0.3; MAINC_AFTER_OWN_EPO_S 0.6."""
    def run(*wires, until=16.0, **kw):
        bms = bms_alone(**kw)
        times, was = {}, []
        orig = bms.update

        def update(t):
            orig(t)
            for k, on in (("hvil", not bms.hvil), ("epo", bms.epo),
                          ("mainc", was and not bms.contactors_closed)):
                if on:
                    times.setdefault(k, round(t, 2))
            was[:] = was or [1] * bms.contactors_closed
        bms.update = update
        return bms_run(bms, until, wires), times

    def states(f):
        return (bms_state(f, "bcm_hvil_mon"), bms_state(f, "bcm_epo"),
                bms_state(f, "bcm_mainc_stat", 0x440), bms_state(f, "bcm_on_plug"),
                bms_state(f, "bcm_chgc_stat"))

    def closing(t):
        """The seven states after a first frame at t, on the frames of 50.055 ms."""
        return [(t, 0)] + [(t + x, n) for x, n in (
            (5.31, 2), (5.46, 5), (5.56, 7), (5.96, 8), (6.01, 9), (6.11, 12))]
    f, t = run((9.0, "hvil_line", 0), (11.0, "hvil_line", 1))
    assert t == {"hvil": 9.0, "epo": 9.25, "mainc": 9.29}, t
    for got, want in zip(states(f), (
            [(0.0, 1), (9.01, 0), (11.02, 1)], [(0.0, 0), (9.26, 1)],
            closing(0.0) + [(9.31, 14)], [(0.0, 1)], [(0.0, 0), (6.11, 1), (9.26, 0)])):
        assert same(got, want), (got, want)
    # the line low from before the closing, and back 4 s after a boot's time for it
    f, t = run((1.0, "hvil_line", 0), (3.0, "bms_wake", 0), (4.0, "bms_wake", 1),
               (14.0, "hvil_line", 1))
    got = bms_state(f, "bcm_mainc_stat", 0x440)
    assert [x for _t, x in got] == [0, 2, 5, 7, 8, 9, 12] and abs(
        got[1][0] - 14.0) < 0.07, got
    assert [x for _t, x in bms_state(f, "bcm_epo")] == [0, 1, 0], f[-1]
    # HVIL opens in the middle of the steps
    f, t = run((5.7, "hvil_line", 0), (7.0, "hvil_line", 1), until=12.0)
    assert [x for _t, x in bms_state(f, "bcm_mainc_stat", 0x440)] == [0, 2, 5, 7, 14]
    f, t = run(fault_at=2.0, fault_kind="epo", until=12.0)
    assert [x for _t, x in bms_state(f, "bcm_mainc_stat", 0x440)] == [0], f[-1]
    f, t = run(fault_at=9.0, fault_kind="epo", until=12.0)
    assert abs(t["epo"] - 9.0) < 0.03 and round(t["mainc"] - t["epo"], 2) == 0.19, t
    assert "hvil" not in t, t
    f, t = run(fault_at=9.0, fault_kind="hvil", until=12.0)
    assert abs(t["hvil"] - 9.0) < 0.03 and round(t["epo"] - t["hvil"], 2) == 0.25, t
    bms = BM.BMS(Clock())
    assert set(bms.undriven()) == set(BM.BMS.INPUTS), bms.undriven()


def test_model_battery_led():
    """The VCM alone, in a session: bcm_epo on 0x410 at 10 s ends it, whatever the
    charger says: the flow drop 0.14 s later, the source 4, and the HVIL line low
    0.96 s after that. EPO after a flow drop does nothing, and a source-4 stop
    with no EPO is a simulator error. The line is low 0.02 s before a pull's drop
    with hvil_early, and high again from the replug on. Can-fail: REACT_EPO_S
    0.5; HVIL_AFTER_DROP_BY_SOURCE {}; HVIL_BEFORE_FLOW_DROP 0."""
    epo = P.encode(P.EPRI, 0x410, {"bcm_epo": 1, "bcm_soc": 50.0})

    def run(status=(), at_epo=None, until_s=20.0, **kw):
        clock = Clock()
        vcm = VCM(clock, charge_control=CC.ChargeControl(**kw))
        cc = vcm.charge_control
        vcm.set_input("evse_wake", 1)
        cc.restart_on_replug = True
        cc.start()
        seen, status = {}, list(status)
        while clock.now() < until_s:
            t = clock.advance(STEP)
            while status and t >= status[0][0] - 1e-9:
                cc.on_charger(t, *status.pop(0)[1:])
            if at_epo is not None and t >= at_epo - 1e-9:
                vcm.ports["pt"].deliver(Frame(t, 0x410, epo))
            vcm.step()
            if cc.flow == 0:
                seen.setdefault("drop", round(t, 2))
            if not vcm.output("hvil_line"):
                seen.setdefault("low", round(t, 2))
            elif "low" in seen:
                seen.setdefault("high", round(t, 2))
        return cc, seen
    def near(got, want):
        assert set(got) == set(want) and all(
            abs(got[k] - want[k]) < 1.1 * STEP for k in want), (got, want)
    on = (1.0, 12, 0, 1)
    cc, seen = run([on, (10.4, 15, 4, 1)], at_epo=10.0)
    assert cc.flow_off_src == 4, cc.flow_off_src
    near(seen, {"drop": 10.14, "low": 11.1})
    cc, seen = run([on, (10.0, 15, 3, 1)], at_epo=11.6)
    assert cc.flow_off_src == 3, cc.flow_off_src
    near(seen, {"drop": 10.45, "low": 11.33})
    for src in (4, 14):
        cc, seen = run([on, (10.0, 15, src, 1)])
        assert cc.flow == 1 and seen == {}, (src, seen)
    cc, seen = run([on, (10.0, 15, 3, 1), (10.2, 15, 14, 1)])   # 14 changes nothing
    assert cc.flow_off_src == 3, cc.flow_off_src
    near(seen, {"drop": 10.45, "low": 11.33})
    pull = [on, (10.0, 15, 11, 0), (15.0, 11, 0, 1)]
    near(run(pull)[1], {"drop": 10.95, "low": 10.98, "high": 15.0})
    cc, seen = run(pull, hvil_early=True, until_s=12.0)
    near(seen, {"drop": 10.95, "low": 10.93})
    assert seen["low"] < seen["drop"], seen


def test_model_replug():
    """The models in closed loop, the handle pulled at 12 s and back in: the next session
    starts 9.1 s after the first 0x410 of the BMS's new wake, with the contactors
    closed. After a quick pull, 10 s later. After a slow pull, 10 s later, when the BMS's
    boot in between is over; and 3 s later, in that boot, whose wake then counts. With
    the handle back in before the BMS has lost its power there is no new wake: its EPO
    stays, the contactors stay open, and no session starts until the handle has been
    out again; the VCM logs that once, and only then. The handle out again before the
    session starts: no session. Can-fail: RESTART_AFTER_WAKE_S 2; BMS_SILENT_S 1e9; a
    session with the BMS silent; one with no new wake; NO_WAKE_LOG_S 1e9."""
    import logging
    lines = []

    class Keep(logging.Handler):
        def emit(self, record):
            lines.append(record.getMessage())

    def run(until_s, *events, **kw):
        del lines[:]
        keep, level = Keep(), CC.log.level
        CC.log.addHandler(keep)
        CC.log.setLevel(logging.WARNING)
        CC.log.propagate = False
        try:
            return session(until_s, *events, **kw)
        finally:
            CC.log.removeHandler(keep)
            CC.log.setLevel(level)
            CC.log.propagate = True

    def none_said():
        return [x for x in lines if "NO new session" in x]

    def session(until_s, *events, **kw):
        lp = LP.Loop(vcm_start_s=9.1, **dict(dict(soc=50.0), **kw))
        lp.charge_control.restart_on_replug = True
        for t, pilot_s in events:
            lp.at(t, (lambda x: x.charger.replug(x.t)) if pilot_s is None else
                  (lambda x, p=pilot_s: x.charger.unplug(x.t, p)))
        frames = lp.run(until_s)
        firsts = [round(w["t"], 2) for w in EV.bms_wakes(frames)]
        flow = [t for t, i, d in frames if i == SF.CMD and d[0] == 0
                and P.dec_master(d)[:2] == (1, P.MODE_CHARGER)]
        starts = [round(b, 2) for a, b in zip([-9.0] + flow, flow) if b - a > 4.0]
        return lp, firsts, starts, EV.open_commands(frames)[1]
    quick, slow = CH.PILOT_LOST_QUICK_S, CH.PILOT_LOST_S
    for pull, back, wakes, wake_s in ((quick, 22.0, 2, 22.8), (slow, 22.0, 3, 22.8),
                                      (slow, 15.0, 2, 14.5)):
        lp, firsts, starts, bad = run(35.0, (12.0, pull), (back, None))
        assert len(firsts) == wakes and abs(firsts[-1] - wake_s) < 0.1, (back, firsts)
        assert len(starts) == 2 and abs(starts[1] - firsts[-1] - 9.1) < 0.06, (
            back, firsts, starts)
        assert bad == 0 and lp.bms.contactors_closed and lp.charge_control.restarts == 1
        assert not none_said(), lines
    # out of the hold: the handle is back in 0.3 s after the flow drop
    hold = dict(soc=83.0, evap=True)
    lp, firsts, starts, _bad = run(45.0, (20.0, quick), (21.4, None), **hold)
    drop = lp.charge_control.flow_off_t
    assert 0.25 < 21.4 - drop < 0.5, drop
    assert len(firsts) == 1 and len(starts) == 1, (firsts, starts)
    assert lp.bms.epo and not lp.bms.contactors_closed and lp.truck.vcm.output("bms_wake") == 1
    assert len(none_said()) == 1 and "did not lose its power" in none_said()[0], lines
    lp, firsts, starts, bad = run(75.0, (20.0, quick), (21.4, None), (45.0, quick),
                                  (55.0, None), **hold)
    assert len(firsts) == 2 and len(starts) == 2 and bad == 0, (firsts, starts)
    assert len(none_said()) == 1, lines
    # out again 4 s after it was back in, and in for good
    lp, firsts, starts, bad = run(40.0, (12.0, quick), (22.0, None), (26.0, quick))
    assert len(starts) == 1 and not lp.bms.on, (firsts, starts)
    lp, firsts, starts, bad = run(52.0, (12.0, quick), (22.0, None), (26.0, quick),
                                  (36.0, None))
    assert len(starts) == 2 and bad == 0 and abs(starts[1] - firsts[-1] - 9.1) < 0.06


def test_model_evse_wake():
    """The charger alone: its wake output and its pilot, by its status page and
    its output. The button at 5 s and the VCM's stop at 6 s. The output falls
    0.14 s after the stop; it is back 0.75 s after it and falls for good at 2.7 s,
    if the pilot is still there at 6.75 s, also when it never goes; otherwise it
    stays low. A button after the stop does not lower it (debuglog_M6): it falls
    1.08 s after the pilot's loss, or 4.05 s after the stop. The stop alone does
    not lower it. A replug brings pilot and output back. proxEnabled stays 1.
    Can-fail: WAKE_FALL_PULL_S 0.5; WAKE_BACK_S 1.15; WAKE_UNPLUG_S 9;
    PILOT_LOST_S 0.4."""
    def run(button=None, stop=6.0, replug=None, until_s=12.0, **kw):
        clock = Clock()
        ch = CH.Charger(clock)
        cmd = [(1.0, P.enc_master(1, P.MODE_CHARGER)),
               (stop, P.enc_master(0, P.MODE_CHARGER))]
        wake, pilot, prox = [(0.0, 1)], [(0.0, 1)], set()
        while clock.now() < until_s:
            t = clock.advance(STEP)
            while cmd and t >= cmd[0][0] - 1e-9:
                ch.ports["pt"].deliver(Frame(t, P.CMD_ID, cmd.pop(0)[1], True))
            if button is not None and t >= button - 1e-9:
                ch.unplug(t, **kw)
                button = None
            if replug is not None and t >= replug - 1e-9:
                ch.replug(t)
                replug = None
            ch.step()
            ch.emit()
            for f in ch.ports["pt"].drain():
                if f.arb_id == 0x18FFD4C0 and f.data[0] == 0:
                    d = P.decode(P.BEL, f.arb_id, f.data)
                    prox.add(d["BELINV_proxEnabled"])
                    assert (d["BELINV_wakeOutput"], d["BELINV_pilotControlSignal"]
                            ) == (ch.output("evse_wake"), ch.pilot), d
            for seen, v in ((wake, ch.output("evse_wake")), (pilot, ch.pilot)):
                if v != seen[-1][1]:
                    seen.append((round(t, 2), v))
        assert prox == {1}, prox
        return wake, pilot
    back = [(0.0, 1), (6.14, 0), (6.75, 1), (8.7, 0)]
    low = [(0.0, 1), (6.14, 0)]
    for kw, want, lost in (({}, back, 7.4), ({"pilot_s": 1.8}, back, 6.8),
                           ({"pilot_s": 1.7}, low, 6.7),
                           ({"pilot_s": CH.PILOT_LOST_QUICK_S}, low, 5.4)):
        wake, pilot = run(5.0, **kw)
        assert same(wake, want) and same(pilot, [(0.0, 1), (lost, 0)]), (
            kw, wake, pilot)
    wake, pilot = run(5.0, pilot_s=1e9)
    assert same(wake, back) and pilot == [(0.0, 1)], (wake, pilot)
    for button, kw, fall in ((None, {}, 10.05), (7.0, {"pilot_s": 0.0}, 8.08),
                             (7.0, {"pilot_s": 0.5}, 8.58),
                             (7.0, {"pilot_s": 9.0}, 10.05)):
        wake, _pilot_ = run(button, **kw)
        assert same(wake, [(0.0, 1), (fall, 0)]), (button, kw, wake)
    wake, pilot = run(5.0, pilot_s=0.4, replug=9.0, until_s=10.0)
    assert same(wake, low + [(9.0, 1)]), wake
    assert same(pilot, [(0.0, 1), (5.4, 0), (9.0, 1)]), pilot


def test_model_bms_wake():
    """The VCM alone drives the BMS's charge wake. In a session it is the
    charger's wake output, both ways. After a stop with the plug in (source 3 at
    10 s) the last command is at 12.1 s: the output holds through a fall of the
    charger's at 14.5 s, when the VCM is already silent, and falls 2.79 s after
    that command, whether the charger's falls or not. A charger's fall before the
    VCM is silent is passed on. After a replug it is high again. Undriven, it is
    refused. Can-fail: SLEEP_S 3.3; BMS_WAKE_OFF_S 0."""
    from vtrux_models.interface import InterfaceError

    def run(status, line=(), until_s=20.0):
        clock = Clock()
        vcm = VCM(clock, charge_control=CC.ChargeControl())
        cc = vcm.charge_control
        cc.restart_on_replug = True
        vcm.set_input("evse_wake", 1)
        cc.start()
        out, last, status, line = [(0.0, 1)], None, list(status), list(line)
        while clock.now() < until_s:
            t = clock.advance(STEP)
            while status and t >= status[0][0] - 1e-9:
                cc.on_charger(t, *status.pop(0)[1:])
            while line and t >= line[0][0] - 1e-9:
                vcm.set_input("evse_wake", line.pop(0)[1])
            vcm.step()
            vcm.emit()
            if any(f.arb_id == P.CMD_ID for f in vcm.ports["pt"].drain()):
                last = t
            if vcm.output("bms_wake") != out[-1][1]:
                out.append((round(t, 2), vcm.output("bms_wake")))
        return out, last
    on, stop = (1.0, 12, 0, 1), (10.0, 15, 3, 1)
    got, _last = run([on], [(5.0, 0), (6.0, 1)])
    assert same(got, [(0.0, 1), (5.0, 0), (6.0, 1)]), got
    for line in ([], [(14.5, 0)]):
        got, last = run([on, stop], line)
        assert 12.0 < last < 12.2 and same(got, [(0.0, 1), (last + 2.79, 0)]), (
            got, last)
    got, last = run([on, stop], [(13.0, 0)])
    assert same(got, [(0.0, 1), (13.0, 0)]), got
    got, _last = run([on, (10.0, 15, 11, 0), (18.0, 11, 0, 1)])
    assert len(got) == 3 and got[-1][1] == 1 and 17.9 < got[-1][0] < 18.1, got
    vcm = VCM(Clock(), charge_control=CC.ChargeControl())
    try:
        vcm.step()
    except InterfaceError as e:
        assert "evse_wake" in str(e), e
    else:
        raise AssertionError("it runs with no charger's wake output")


def test_model_load_steps():
    """The 12 V load steps: the load is p12_w until bcm_chg_max first reaches
    0 A; each step comes at its delay after that moment, once, in the order of
    the delays, whatever order they were given in; bcm_chg_max leaving 0 A or
    reaching it again moves nothing; each is logged with its time. The loads
    draw 0.559 + 1.512 x P12 / V (spec 9, P3a) at the load they are given. Moved
    from the charge-interposer's sims_test.py (aux_problems, 2026-10-09).
    Can-fail: the steps timed from the start; timed again from a later 0 A;
    P12_GAIN 1; the loads keep the load they were made with."""
    import logging
    lines = []

    class Keep(logging.Handler):
        def emit(self, record):
            lines.append(record.getMessage())
    keep, level = Keep(), LD.log.level
    LD.log.addHandler(keep)
    LD.log.setLevel(logging.INFO)
    try:
        clock = Clock()
        ld = Loads(clock, p12_w=266.0)
        steps = LD.AuxSchedule(266.0, [(120.0, 60.0), (60.0, 136.0)])
        ld.set_input("pack_v", 416.8)
        for t, chg_max, want, said in (
                (0.0, 300.0, 266.0, None),
                (500.0, 50.0, 266.0, None),
                (1000.0, 0.0, 266.0, "BMS: chg_max reached 0 A at t=1000.0s"),
                (1059.9, 0.0, 266.0, None),
                (1060.0, 0.25, 136.0, "12 V load step: 266.0 -> 136.0 W at "
                 "t=1060.000s (+60.0s after chg_max reached 0 A)"),
                (1100.0, 0.0, 136.0, None),
                (1120.0, 0.0, 60.0, "12 V load step: 136.0 -> 60.0 W at "
                 "t=1120.000s (+120.0s after chg_max reached 0 A)"),
                (5000.0, 0.0, 60.0, None)):
            del lines[:]
            clock.advance(t - clock.now())
            ld.set_input("p12_w", steps.run(clock.now(), chg_max))
            ld.step()
            assert ld.output("p12_w") == want, (t, ld.output("p12_w"))
            assert lines == ([said] if said else []), (t, lines)
            amps = 0.559 + 1.512 * want / 416.8
            assert abs(ld.output("load_current_a") - amps) < 1e-9, (t, amps)
    finally:
        LD.log.removeHandler(keep)
        LD.log.setLevel(level)


def test_truck_load_steps():
    """Truck times the load steps from the 0x420 that the BMS sent, and gives them
    to the loads: with the permission at 0 A from the start, nothing moves while
    0x420 carries the fill of a wake (0.43 s), and the step comes 0.5 s after the
    first 0 A. The VCM's log line has the cell voltages of 0x430, and none at the
    fill. Can-fail: the BMS's own value; the loads not given the step; the fill
    taken for a voltage."""
    clock = Clock()
    truck = Truck(clock, pack=dict(soc_pct=60.0, imbalance_pct=0.4),
                  bms=dict(stuck_chg_max=0.0, stale_wake=True),
                  loads=dict(p12_w=266.0, steps=[(0.5, 136.0)]))
    truck.pack.set_input("charger_current_a", 0.0)
    truck.vcm.set_input("evse_wake", 1)
    truck.vcm.charge_control.start()
    zero = moved = None
    views = []
    for _ in range(300):
        t = clock.advance(0.01)
        truck.step()
        truck.emit()
        views.append(truck.vcm.charge_control.last_view)
        for f in truck.drain():
            if (f.arb_id == 0x420 and zero is None and
                    P.decode(P.EPRI, 0x420, f.data)["bcm_chg_max"] == 0.0):
                zero = t
        if moved is None and truck.loads.p12_w != 266.0:
            moved = t
    assert zero > 0.43 and truck.loads.p12_w == 136.0, (zero, truck.loads.p12_w)
    assert abs(moved - zero - 0.51) < 1e-6, (zero, moved)    # seen one step later
    pk = truck.pack
    assert views[1].endswith("spread=n/a mV vmin=n/a V"), views[1]
    spread, vmin = re.match(r"soc=\S+ spread=(\S+) mV vmin=(\S+) V$",
                            views[-1]).groups()
    assert abs(float(spread) - pk.spread_mv) <= 1.05, (spread, pk.spread_mv)
    assert abs(float(vmin) - pk.vmin) <= 0.00105, (vmin, pk.vmin)


def _loads_keep_their_load():
    orig = LD.Loads._on_step

    def step(self, t, dt):
        self.inputs._read["p12_w"] = lambda: None
        orig(self, t, dt)
    return (lambda: setattr(LD.Loads, "_on_step", step),
            lambda: setattr(LD.Loads, "_on_step", orig),
            "the loads keep the load they were made with")


def _steps_from_the_bms():
    orig = Truck.step

    def step(self):
        self._chg_max = self.bms.chg_max
        orig(self)
    return (lambda: setattr(Truck, "step", step),
            lambda: setattr(Truck, "step", orig),
            "the load steps go by the BMS's own value")


def _steps_from_the_start():
    orig = LD.AuxSchedule.update

    def update(self, t, chg_max):
        if self.t_chg0 is None:
            self.t_chg0 = 0.0
        return orig(self, t, chg_max)
    return (lambda: setattr(LD.AuxSchedule, "update", update),
            lambda: setattr(LD.AuxSchedule, "update", orig),
            "load steps timed from the start")


def _steps_anchored_again():
    orig = LD.AuxSchedule.update

    def update(self, t, chg_max):
        if chg_max <= 0.0 and self.t_chg0 is not None and t - self.t_chg0 > 50:
            self.t_chg0 = t
        return orig(self, t, chg_max)
    return (lambda: setattr(LD.AuxSchedule, "update", update),
            lambda: setattr(LD.AuxSchedule, "update", orig),
            "load steps anchored again at a later 0 A")


def test_mutations_runner():
    """mutations.py: a mutant is caught only on a band the
    control passes (not on the control's own FAIL), a VOID run survives;
    end to end on B2a, a mutant that changes nothing survives and "no stale
    SoC" is caught, with a passing control. Can-fail: new_band_only,
    void_survives."""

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
    assert BM.WAKE_SOC_S == 1.03, BM.WAKE_SOC_S      # put back after the run


TESTS = [test_startup_transients, test_sorted, test_wakes, test_bms_resets,
         test_hold_dither, test_charger_retries, test_ceiling_starts,
         test_page_runs, test_page_summary,
         test_diff,
         test_summary, test_records, test_established, test_judge_b1, test_judge_b2a,
         test_judge_b2b, test_judge_b3, test_judge_ac, test_judge_fh, test_judge_cp,
         test_judge_hv, test_judge_wk, test_judge_pg, test_judge_cd,
         test_holds_for_a_harness, test_no_b4_check, test_report_exit,
         test_loop, test_model_pages, test_model_b1, test_model_b2a, test_model_b2a_extended,
         test_model_b2b, test_model_hvil, test_model_battery_led,
         test_model_evse_wake, test_model_bms_wake, test_model_replug,
         test_model_charge_done, test_model_b3, test_model_ac,
         test_model_load_steps, test_truck_load_steps,
         test_mutations_runner]


def _sf(name):
    return (lambda: SF.RULES.__setitem__(name, False),
            lambda: SF.RULES.__setitem__(name, True), name)


def _ref(name):
    return (lambda: REF.RULES.__setitem__(name, False),
            lambda: REF.RULES.__setitem__(name, True), "extractor " + name)


def _rc(name):
    return (lambda: RC.RULES.__setitem__(name, False),
            lambda: RC.RULES.__setitem__(name, True), "records " + name)


_CK_RULES = tuple(CK.RULES)
EVENT_RULES = ("er", "ec", "dp", "ce", "bp", "bc", "pk")    # test_events.py has these


def _ck(name):
    return (lambda: CK.RULES.__setitem__(name, False),
            lambda: CK.RULES.__setitem__(name, True), "check " + name)


def _lp(name):
    return (lambda: LP.RULES.__setitem__(name, False),
            lambda: LP.RULES.__setitem__(name, True), "loop " + name)


def _mu(name):
    return (lambda: MU.RULES.__setitem__(name, False),
            lambda: MU.RULES.__setitem__(name, True), "mutations " + name)


def _const(module, name, value):
    """A model figure changed: the model's own test must then fail."""
    import importlib
    mod = importlib.import_module("vtrux_models." + module)
    old = getattr(mod, name)
    return (lambda: setattr(mod, name, value),
            lambda: setattr(mod, name, old), "%s.%s=%s" % (module, name, value))


def _new_wake(name, rule):
    """The VCM's rule for a new wake of the BMS without its part `name`."""
    undo = []
    return (lambda: undo.append(MU.wrap(CC.ChargeControl, "_new_wake", lambda _o: rule)),
            lambda: undo.pop()(), "a new session whether or not the wake is " + name)


def _close_without(name, level):
    """The BMS closes its contactors as if its state `name` were at `level`."""
    undo = []

    def make(orig):
        def f(self, t):
            was = getattr(self, name)
            setattr(self, name, level)
            orig(self, t)
            setattr(self, name, was)
        return f
    return (lambda: undo.append(MU.wrap(BM.BMS, "_close", make)),
            lambda: undo.pop()(), "bms closes whatever its %s" % name)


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
    (_rc("source_pin"), test_records),
    (_rc("settled"), test_records),
    (_rc("precharge"), test_records),
    (_rc("once"), test_records),
    (_rc("charges_only"), test_records),
    (_rc("cause"), test_records),
    (_rc("boots"), test_records),
    (_sf("est_fresh"), test_established),
    (_sf("est_mainc"), test_established),
    (_sf("est_pilot"), test_established),
    (_sf("est_boundary"), test_established),
    (_sf("ac_evap"), test_ceiling_starts),
    (_sf("ac_soc"), test_ceiling_starts),
    (_sf("ac_from_start"), test_ceiling_starts),
    (_sf("pg_resend"), test_page_runs),
    (_sf("pg_flow_drop"), test_page_runs),
    (_ref("one_return"), test_page_summary),
] + [
    (_ck(r), {"b1": test_judge_b1, "b2a": test_judge_b2a, "b2b": test_judge_b2b,
              "b3": test_judge_b3, "ac": test_judge_ac,
              "fh": test_judge_fh, "cp": test_judge_cp, "hv": test_judge_hv,
              "wk": test_judge_wk, "pg": test_judge_pg, "cd": test_judge_cd,
              "premise": test_judge_b1}[r.split("_")[0]])
    for r in sorted(_CK_RULES) if r.split("_")[0] not in EVENT_RULES
] + [
    (_lp("vcm_to_charger"), test_loop),
    (_lp("charger_to_vcm"), test_loop),
    (_lp("delivered"), test_loop),
    (_const("vcm.charge_control", "TRANSIENT_DELAY_S", 5.0), test_model_b1),
    (_const("vcm.charge_control", "BURST_FRAMES", 20), test_model_pages),
    (_const("vcm.charge_control", "HOLD_RESEND_S", 0.0), test_model_pages),
    (_const("vcm.charge_control", "END_PLUG_IN", ((1, 20),)), test_model_pages),
    (_const("vcm.charge_control", "STANDBY_FRAMES", {1: 1, 3: 1}), test_model_pages),
    (_const("bms.bms", "WAKE_SOC_S", 0.0), test_model_b2a),
    (_const("bms.bms", "STALE_WAKE_DEFAULT", False), test_model_b2a),
    (_const("fidelity.loop", "SIM_DEFAULTS", ()), test_model_b2a),
    (_const("bms.bms", "HOLD_UP_S", 0.2), test_model_b2b),
    (_const("bms.bms", "CHG_DONE_S", 50.0), test_model_charge_done),
    (_const("fidelity.loop", "SIM_DEFAULTS", ("B2a",)), test_model_b2b),
    (_const("bms.bms", "BOOT_S", 2.25), test_model_b2b),
    (_const("bms.bms", "SHORT_OFF_S", 99.0), test_model_b2b),
    (_const("bms.bms", "EPO_AFTER_HVIL_S", 0.5), test_model_hvil),
    (_const("vcm.charge_control", "RESTART_AFTER_WAKE_S", 2.0), test_model_replug),
    (_const("vcm.charge_control", "BMS_SILENT_S", 1e9), test_model_replug),
    (_const("vcm.charge_control", "NO_WAKE_LOG_S", 1e9), test_model_replug),
    (_new_wake("on", lambda cc, t: cc.bms_first_t > cc.flow_off_t), test_model_replug),
    (_new_wake("new", lambda cc, t: cc._bms_on(t)), test_model_replug),
    (_close_without("hvil", 1), test_model_hvil),
    (_close_without("epo", 0), test_model_hvil),
    (_const("bms.bms", "MAINC_AFTER_EPO_S", 0.3), test_model_hvil),
    (_const("bms.bms", "MAINC_AFTER_OWN_EPO_S", 0.6), test_model_hvil),
    (_const("vcm.charge_control", "REACT_EPO_S", 0.5), test_model_battery_led),
    (_const("vcm.charge_control", "HVIL_AFTER_DROP_BY_SOURCE", {}), test_model_battery_led),
    (_const("vcm.charge_control", "REACT_BY_SOURCE", {11: 0.95, 3: 0.45, 14: 2.9}),
     test_model_battery_led),
    (_const("vcm.charge_control", "HVIL_BEFORE_FLOW_DROP", 0.0), test_model_battery_led),
    (_const("charger.charger", "WAKE_FALL_PULL_S", 0.5), test_model_evse_wake),
    (_const("charger.charger", "WAKE_BACK_S", 1.15), test_model_evse_wake),
    (_const("charger.charger", "WAKE_UNPLUG_S", 9.0), test_model_evse_wake),
    (_const("charger.charger", "PILOT_LOST_S", 0.4), test_model_evse_wake),
    (_const("vcm.charge_control", "SLEEP_S", 3.3), test_model_bms_wake),
    (_const("vcm.charge_control", "BMS_WAKE_OFF_S", 0.0), test_model_bms_wake),
    (_const("vcm.charge_control", "HOLD_RAMP_PAGES", 20), test_model_b3),
    (_const("vcm.charge_control", "HOLD_DITHER_DEFAULT", False), test_model_b3),
    (_const("fidelity.loop", "SIM_DEFAULTS", ("B2a", "B2b")), test_model_b3),
    (_const("vcm.charge_control", "ABOVE_CEILING_SETPOINT_A", 19.4), test_model_ac),
    (_const("vcm.charge_control", "ABOVE_CEILING_LP_DELAY_S", 1.18), test_model_ac),
    (_const("vcm.charge_control", "CEILING_SOC_PCT", 84), test_model_ac),
    (_const("loads.loads", "HV_FIXED_A", 0.759), test_holds_for_a_harness),
    (_const("loads.loads", "P12_GAIN", 1.0), test_model_load_steps),
    (_steps_from_the_start(), test_model_load_steps),
    (_steps_anchored_again(), test_model_load_steps),
    (_loads_keep_their_load(), test_model_load_steps),
    (_loads_keep_their_load(), test_truck_load_steps),
    (_steps_from_the_bms(), test_truck_load_steps),
    (_const("vcm.charge_control", "CELL_FILL_V", 9.0), test_truck_load_steps),
    (_bms_drops_wake_soc_s(), test_model_b2a_extended),
    (_const("fidelity.loop", "MODELS", LP.MODELS + ("B4",)), test_no_b4_check),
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
    for t, o in zip(TESTS, pmap(lambda i: outcome(TESTS[i]), len(TESTS))):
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

    def one(i):
        (on, off, _name), t = MUTANTS[i]
        on()
        try:
            return outcome(t)
        finally:
            off()
    caught = 0
    for ((_on, _off, name), _t), o in zip(MUTANTS, pmap(one, len(MUTANTS))):
        print("%-9s %-24s %s" % ("caught" if o else "SURVIVED", name,
                                 (o or "")[:120]))
        caught += o is not None
    print("\nRESULT: %d of %d mutants caught" % (caught, len(MUTANTS)))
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
