"""Tests for events.py and check_events.py.

The measures run on hand-made frames, encoded with the vehicle DBCs, whose figures
are known by construction. Each judge passes a good row and fails each bad one.

    python3.13 -B test_events.py [--can-fail]

--can-fail switches off each of events.RULES, the rule of records.weakest_cell and
each of check.RULES that check_events.py uses, and runs the test that guards it,
which must then fail. A control run with nothing switched off must pass first.
"""

import copy
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "python"))
from vtrux_models import wire as P                          # noqa: E402
from vtrux_models.fidelity import check as CK               # noqa: E402
from vtrux_models.fidelity import check_events as CE        # noqa: E402
from vtrux_models.fidelity import events as EV              # noqa: E402
from vtrux_models.fidelity import records as RC             # noqa: E402
from vtrux_models.fidelity.parallel import pmap             # noqa: E402

LP, CHG, STBY = P.MODE_LOW_POWER, P.MODE_CHARGER, P.MODE_STANDBY


def page(t, state, src=0, plug=1, evse=1, flow=1, mux=0):
    d = {"BELINV_state": state, "BELINV_shutdownSource": src,
         "BELINV_vehicleConnected": plug, "BELINV_evseConnected": evse,
         "BELINV_chargerEnergyFlowEnable": flow,
         "BELINV_chargingInProgress": int(state == 12)}
    return (t, EV.STATUS, P.encode(P.BEL, EV.STATUS, d if mux == 0 else {},
                                   "BELINV_statusMultiplexer", mux))


def pages(t0, t1, change):
    """A status page every 0.4 s, and one of the fault pages between; change is
    [(from, page()'s arguments)]."""
    out = []
    for k in range(round((t1 - t0) / 0.4)):
        t = round(t0 + 0.4 * k, 3)
        out += [page(t, *next(a for at, a in reversed(change) if t >= at - 1e-6)),
                page(t + 0.3, 0, mux=3)]
    return out


def cmd(t, flow, mode, n=3):
    return [(round(t + 0.05 * i, 3), EV.CMD, P.enc_master(flow, mode)) for i in range(n)]


def timer(t, minutes):
    return (t, EV.PILOT, P.encode(P.BEL, EV.PILOT,
                                  {"BELINV_chargePilotOnlineTime": minutes}))


def fine(t, soc):
    return (t, EV.FINE, P.encode(EV.VCM, EV.FINE, {"bms_soc_hires": soc}))


def coarse(t, soc):
    return (t, EV.BMS, P.encode(P.EPRI, EV.BMS, {"bcm_soc": soc}))


def flag(t, up):
    return (t, EV.EVAP, bytes((0, 0, 0, 0, 0x83 if up else 3, 0, 0, 0)))


def every(t0, t1, dt, make, value):
    return [make(round(t0 + dt * k, 3), value(t0 + dt * k))
            for k in range(round((t1 - t0) / dt))]


def session():
    """A charge at 4 s, the fine SoC at 80 % at 19 s, Low Power at 20.25 s, a pull seen
    at 40 s, the flow drop at 41.05 s and STAND_BY at 41.30 s."""
    f = pages(0.0, 48.0, [(0.0, (11,)), (4.0, (12,)), (4.4, (15, 0)), (5.6, (12, 0)),
                          (20.4, (15, 1)), (21.2, (12, 1)), (40.0, (15, 11, 0, 0)),
                          (41.2, (10, 11, 0, 0, 0)), (42.0, (15, 14, 0, 0, 0))])
    f += cmd(1.0, 0, CHG) + cmd(2.0, 1, CHG) + cmd(20.25, 1, LP)
    f += cmd(41.05, 0, LP) + cmd(41.30, 0, STBY)
    f += every(0.5, 47.0, 1.0, timer, lambda t: 3 if t < 42.0 else 0)
    soc = lambda t: 79.0 if t < 5.0 else 79.97 if t < 19.0 - 1e-6 else 80.01    # noqa: E731
    f += every(0.0, 45.0, 0.1, fine, soc)
    f += every(0.0, 45.0, 0.1, coarse, lambda t: 79.5 if t < 10.0 - 1e-6 else 80.0)
    f += every(0.15, 40.0, 0.3, lambda t, v: (t, EV.CMD, P.enc_soc(v)),
               lambda t: int(soc(t)))
    f += every(0.0, 45.0, 0.05, flag, lambda t: not 0.99 < t < 1.04)
    return f


def test_session():
    """One charge from its first page to its last. Can-fail: sort, page_0."""
    f = session()
    random.Random(3).shuffle(f)
    m = EV.measure(f)
    d = m["departures"]
    assert [(x["after_12_s"], x["after_mode_s"], x["to"], x["back_s"], x["drop_s"],
             x["standby_s"]) for x in d] == [
        (0.4, None, None, 1.2, None, None),
        (16.4, 0.15, "LOW_POWER", 0.8, None, None),
        (36.0, 19.75, "LOW_POWER", None, 1.05, 0.25)], d
    assert d[2]["pages"] == [[0.0, 15, 11, 0, 0, 1, 0], [1.2, 10, 11, 0, 0, 0, 0],
                             [2.0, 15, 14, 0, 0, 0, 0]], d[2]
    assert m["commands"] == [{"to": "LOW_POWER", "left_s": 0.15}], m["commands"]
    assert m["starts"] == [1, 1], m["starts"]
    assert m["pilots"] == [{"source": 11, "plug": 0, "before": 3, "last_s": 0.2,
                            "zero_s": 1.2, "until_s": 1.2}], m["pilots"]
    assert m["evaps"] == {"frames": 900, "period_s": 0.05, "first": 1,
                          "changes": [[1.0, 0], [1.05, 1]]}, m["evaps"]
    assert m["ceilings"] == [{"evap": 1, "coarse_s": 9.0, "lp_s": 1.25}], m["ceilings"]
    sp = m["soc_pages"]
    assert sp["not_whole"] == 0 and 25 <= sp["not_coarse"] <= 31, sp
    v = EV.vcm_figures([dict(m, capture="a")])
    assert v["drop_s"] == {"11": [1.05]} and v["stayed"] == {"0": [1.2], "1": [0.8]}, v
    assert v["cutoffs_s"] == [1.25] and v["flags"] == [0, 1], v
    assert v["blips"] == [["a", 0.05]], v
    c = EV.charger_figures([m])
    assert c["pull_off_s"] == [1.2] and c["pull_off"] == {"[10, 0]": 1}, c
    assert c["source14_s"] == {"11": [0.7]} and c["last"] == {"11": {"15": 1}}, c
    assert c["zero_s"] == {"in": [], "out": [1.2], "late": []}, c
    assert c["start_dip"] == [[0.4, 1.2]] and c["change_dip_s"] == [0.8], c


def test_starts():
    """A charge that comes after 10 s out of state 12 is a new one; a log that
    begins in state 12 does not show its start. Can-fail: new_charge,
    first_12_seen."""
    f = pages(0.0, 60.0, [(0.0, (12,)), (4.0, (15, 1)), (5.2, (12, 1)), (10.0, (15, 3)),
                          (30.0, (12, 0)), (30.4, (15, 0)), (31.6, (12, 0))])
    m = EV.measure(f)
    assert [x["after_12_s"] for x in m["departures"]] == [None, None, 0.4], m
    assert m["starts"] == [1, 1], m["starts"]


def test_pause():
    """Nothing is measured across a pause of the log. Can-fail: gap."""
    f = pages(0.0, 20.0, [(0.0, (11,)), (2.0, (12,))])
    f += pages(25.0, 30.0, [(25.0, (15, 3))])
    m = EV.measure(f)
    assert m["departures"] == [], m["departures"]


def test_flow():
    """A command with the flow bit off is no change of mode. A flow drop after the
    return to 12 is not the departure's. Can-fail: flow_on, own_drop."""
    f = pages(0.0, 60.0, [(0.0, (11,)), (2.0, (12,)), (10.0, (15, 11)), (11.2, (12, 11)),
                          (40.0, (15, 3))])
    f += cmd(3.0, 0, CHG) + cmd(5.0, 0, LP) + cmd(6.0, 1, CHG)
    f += cmd(40.45, 0, CHG) + cmd(41.1, 0, STBY)
    d = EV.measure(f)["departures"]
    assert [(x["to"], x["back_s"], x["drop_s"], x["standby_s"]) for x in d] == [
        (None, 1.2, None, None), (None, None, 0.45, 0.65)], d


def test_timer():
    """A 0 that comes before the STAND_BY is no reset after it; the timer's steps
    count between two changes by 1. Can-fail: after_standby."""
    f = pages(0.0, 260.0, [(0.0, (11,)), (2.0, (12,)), (240.0, (15, 11, 0, 0))])
    f += cmd(1.0, 1, CHG) + cmd(241.0, 0, CHG) + cmd(242.5, 0, STBY)
    f += every(0.0, 250.0, 1.0, timer, lambda t: int(t // 60) if t < 242.0 else 0)
    m = EV.measure(f)
    assert m["pilots"] == [], m["pilots"]
    assert m["minutes"] == {"steps": 3, "s": [60.0, 60.0, 60.0]}, m["minutes"]


def test_ceiling():
    """A charge that begins above 80 % did not reach it. Without page 00, which comes
    only on a change, a charger in state 12 is a charge. Can-fail: below_first."""
    def run(soc0, soc1):
        f = pages(0.0, 30.0, [(0.0, (12,))]) + cmd(21.2, 1, LP)
        f += every(0.0, 30.0, 0.1, fine, lambda t: soc0 if t < 20.0 - 1e-6 else soc1)
        f += every(0.0, 30.0, 0.1, coarse, lambda t: 80.0)
        return EV.measure(f + [flag(0.0, 0), flag(0.05, 0)])["ceilings"]
    assert run(81.0, 81.1) == [], run(81.0, 81.1)
    got = run(79.0, 80.0)
    assert got == [{"evap": 0, "coarse_s": 20.0, "lp_s": 1.2}], got


def test_twice():
    """A log that holds its data twice counts once. Can-fail: once."""
    m = EV.measure(session())
    m = {k: v * 2 if isinstance(v, list) and k != "starts" else v for k, v in m.items()}
    assert EV.vcm_figures([dict(m, capture="a")])["drop_s"] == {"11": [1.05]}
    c = EV.charger_figures([m])
    assert c["pull_off_s"] == [1.2] and len(c["zero_s"]["out"]) == 1, c


def test_weakest_cell():
    """A hold counts from the end of the taper, and only if its cell was still low
    then. Can-fail: tapered."""
    a = [3.0, 2.0, 0.9, 0.5, 0.4, 0.4, 0.4, 0.4]
    v = [3.49, 3.47, 3.476, 3.49, 3.53, 3.57, 3.581, 3.59]
    rows = [{"capture": "x", "a": a, "vmin": v, "vmax": [3.6] * 8},
            {"capture": "full", "a": a, "vmin": [x + 0.05 for x in v],
             "vmax": [3.6] * 8},
            {"capture": "taper", "a": a, "vmin": [3.47, 3.48] + v[4:] + [3.6, 3.6],
             "vmax": [3.6] * 8}]
    got = RC.weakest_cell(rows)
    assert got == {"x": {"vmax0": 3.6, "a": "0.900 0.500 0.400 0.400 0.400 0.400",
                         "vmin": "3.4760 3.4900 3.5300 3.5700 3.5810 3.5900"}}, got
    k = CE.knee([0.6] * 5, [3.48, 3.50, 3.52, 3.56, 3.58], (3.48, 3.52, 3.56, 3.58, 3.6))
    assert k == [(0.02, 2.0), (0.01, 1.0), (0.01, 1.0), None], k


# --------------------------------------------------------------------------
# the judges
# --------------------------------------------------------------------------

VCM_REF = {"drop_s": {"0": [0.53], "11": [0.82, 1.25], "3": [0.23, 0.66]},
           "stayed": {"0": [1.2] * 3, "1": [0.8, 1.2], "11": [1.2]},
           "period_s": [0.0098, 0.01], "flags": [4, 2], "blips": [["a", 0.01]],
           "cutoffs_s": [1.18, 1.46], "coarse_s": [29.0, 35.0], "no_cutoff": 3,
           "pages": [1000, 1, 100]}
CHG_REF = {"starts": [3, 3], "start_dip": [[0.4, 1.2], [0.4, 1.2], [0.4, 2.4]],
           "changes": {"CHARGER": [2, 2], "LOW_POWER": [3, 2]},
           "change_after_s": [0.13, 0.47], "change_dip_s": [0.8, 1.2],
           "sources": {"start": {"0": 2, "14": 1}, "change": {"1": 4}},
           "pull_evse": {"0": 2}, "pull_off_s": [0.8, 1.2],
           "pull_off": {"[10, 0]": 2}, "fault_flow": [1],
           "source14_s": {"11": [0.37, 0.73], "3": [0.32, 0.49]},
           "last": {"11": {"15": 1, "33": 1}, "3": {"15": 2}},
           "zero_s": {"in": [0.2, 1.1], "out": [0.3, 1.3], "late": [15.7]},
           "minute_s": [60.0, 60.0]}
BMS_REF = {"period_ms": {"410": [50.0, 50.05, 50.1], "420": [100.0, 100.1, 100.2]},
           "age_ms": [0.0, 12.0, 25.0, 38.0, 52.0], "page_ms": [299.9, 300.0, 300.1],
           "drift_ms_per_s": [0.7, 0.8, 1.0],
           "with_period": 3, "with_age": 2}
BC_REF = {"wakes": 3, "orders": [[0, 2, 12]], "closed": 2, "main2": [0],
          "chgc_epo": [0], "chgc_off_s": [0.0, 0.05],
          "first_s": [4.84, 4.95], "closed_s": [6.08, 6.17], "steps_s": [0.8],
          "chgc_s": [0.0, 0.01], "chg12_s": [2.4, 3.3], "flow_s": [0.1, 0.2],
          "cmd_s": [8.6, 10.7], "cmd_open": 0,
          "stayed_s": [2.0], "fills": 3, "fills_closed": 0}
HOLDS = {"h": {"vmax0": 3.6, "a": "0.600 0.600 0.600 0.600 0.600",
               "vmin": "3.4800 3.5000 3.5200 3.5600 3.5800"}}
REF = {"summary": {"VCM": VCM_REF, "CHG": CHG_REF, "BP": BMS_REF, "BC": BC_REF,
                   "PK": {"holds": HOLDS}}}
GOOD = {
    "ER": {"drop_s": {"11": [0.95, 1.0], "3": [0.5]}, "stayed": {"0": [1.2], "1": [0.8]}},
    "EC": {"cutoffs_s": [1.25], "coarse_s": [34.0], "no_cutoff": 1,
           "pages": [500, 0, 100], "period_s": [0.01, 0.01], "flag_of": [1, 0],
           "flags": [1, 1], "blips": [], "top_soc": 80.1},
    "DP": {"starts": [1, 1], "start_dip": [[0.4, 1.21]],
           "changes": {"CHARGER": [1, 1], "LOW_POWER": [1, 1]},
           "change_after_s": [0.1, 0.3], "change_dip_s": [0.8, 1.2],
           "sources": {"start": {"0": 1}, "change": {"1": 2}}},
    "CE": {"pull_evse": {"0": 2}, "pull_off_s": [0.8, 1.2], "pull_off": {"[10, 0]": 2},
           "fault_flow": [1], "source14_s": {"11": [0.4, 0.5], "3": [0.45]},
           "last": {"11": {"33": 2}, "3": {"15": 1}},
           "zero_s": {"in": [0.45], "out": [0.35, 0.75], "late": []},
           "first_min": 0, "minute_s": [60.0, 60.0, 60.1]},
    "BP": {"period_ms": {"410": [1200, 50.055], "420": [600, 100.1]},
           "age_ms": [1.0, 13.0, 26.0, 37.0, 49.0], "page_ms": 300.0},
    "BC": dict(BC_REF, wakes=4, closed=3, fills=4, first_s=[4.85] * 3,
               closed_s=[6.1, 6.1, 6.2], chg12_s=[3.0], early=[-3.0], open=[186, 0],
               cmd_s=[9.1] * 3),
    "PK": {"steps": [3.48, 3.52, 3.56, 3.58],
           "model": {"h": [(0.02, 2.0), (0.01, 1.0), (0.01, 1.0)]}}}
BAD = {
    "ER": [("er_pull", {"drop_s": {"11": [0.95, 1.4], "3": [0.5]}}),
           ("er_pull", {"drop_s": {"11": [0.95], "3": [0.5]}}),
           ("er_fault", {"drop_s": {"11": [0.95, 1.0], "3": [0.1]}}),
           ("er_fault", {"drop_s": {"11": [0.95, 1.0]}}),
           ("er_stays", {"drop_s": {"11": [0.95, 1.0], "3": [0.5], "1": [0.5]}})],
    "EC": [("ec_cutoff", {"cutoffs_s": [1.0]}),
           ("ec_cutoff", {"cutoffs_s": [None]}),
           ("ec_cutoff", {"cutoffs_s": []}), ("ec_flag_0", {"no_cutoff": 0}),
           ("ec_fine", {"pages": [500, 2, 100]}), ("ec_fine", {"pages": [500, 0, 0]}),
           ("ec_period", {"period_s": [0.05, 0.05]}), ("ec_flag", {"flag_of": [0, 1]}),
           ("ec_flag", {"blips": [["a", 0.01]]})],
    "DP": [("dp_start", {"starts": [1, 0]}),
           ("dp_start_s", {"start_dip": [[0.4, 1.6]]}),
           ("dp_start_s", {"start_dip": [[0.8, 1.2]]}),
           ("dp_change", {"changes": {"CHARGER": [1, 0], "LOW_POWER": [1, 1]}}),
           ("dp_change_s", {"change_after_s": [0.7, 0.3]}),
           ("dp_change_s", {"change_dip_s": [2.0, 1.2]}),
           ("dp_source", {"sources": {"start": {"1": 1}, "change": {"1": 2}}})],
    "CE": [("ce_flags", {"pull_evse": {"1": 2}}), ("ce_off", {"pull_off_s": [0.4, 1.2]}),
           ("ce_off_state", {"pull_off": {"[33, 0]": 2}}),
           ("ce_flow", {"fault_flow": [0, 1]}),
           ("ce_14", {"source14_s": {"11": [0.0, 0.5], "3": [0.45]}}),
           ("ce_14", {"source14_s": {"11": [0.4, 0.5]}}),
           ("ce_last", {"last": {"11": {"33": 2}, "3": {"33": 1}}}),
           ("ce_timer_0", {"zero_s": {"in": [], "out": [0.35, 0.75]}}),
           ("ce_timer_0", {"zero_s": {"in": [0.45], "out": [0.35, 2.0]}}),
           ("ce_minute", {"first_min": 1}), ("ce_minute", {"minute_s": [54.0, 54.0, 54.0]})],
    "BP": [("bp_period", {"period_ms": {"410": [1200, 50.055], "420": [1200, 50.05]}}),
           ("bp_period", {"period_ms": {"410": [1200, 50.055]}}),
           ("bp_period", {"period_ms": {"420": [600, 100.1]}}),
           ("bp_drift", {"period_ms": {"410": [1200, 50.0], "420": [600, 100.0]}}),
           ("bp_drift", {"period_ms": {"410": [1200, 50.1], "420": [600, 100.2]}}),
           ("bp_age", {"age_ms": [50.0] * 5}),
           ("bp_age", {"age_ms": [1.0, 3.0, 26.0, 37.0, 49.0]})],
    "BC": [("bc_fill", {"fills_closed": 1}), ("bc_fill", {"fills": 8}),
           ("bc_fill", {"fills": 3}), ("bc_order", {"orders": [[0, 2, 11]]}),
           ("bc_order", {"orders": [[0, 2, 12], [0, 12]]}), ("bc_pull", {"closed": 2}),
           ("bc_pull", {"stayed_s": []}), ("bc_first", {"first_s": [4.85, 5.01]}),
           ("bc_first", {"first_s": []}), ("bc_closed", {"closed_s": [6.0, 6.1]}),
           ("bc_closed", {"closed_s": [6.1, 6.25]}), ("bc_flag", {"chgc_s": [-6.0]}),
           ("bc_flag", {"chgc_s": []}), ("bc_main2", {"main2": [0, 3]}),
           ("bc_main2", {"chgc_epo": [1]}), ("bc_main2", {"chgc_epo": []}), ("bc_steps", {"steps_s": [0.7]}),
           ("bc_open", {"open": [186, 62]}), ("bc_open", {"open": [0, 0]}),
           ("bc_cmd", {"cmd_s": [1.2, 9.1, 9.1]}), ("bc_cmd", {"cmd_s": [9.1, 9.1]}),
           ("bc_steps", {"steps_s": []})],
    "PK": [("pk_knee", {"model": {"h": [(0.02, 2.0), (0.02, 2.0), (0.01, 1.0)]}}),
           ("pk_knee", {"model": {"h": [None, (0.01, 1.0), (0.01, 1.0)]}})]}


def _judge(beh):
    judge = CK.JUDGES[beh]
    v = judge([copy.deepcopy(GOOD[beh])], REF)
    assert not v.fail and not v.void and v.ok, (v.fail, v.void)
    for rule, change in BAD[beh]:
        v = judge([dict(copy.deepcopy(GOOD[beh]), **change)], REF)
        assert not v.void and set(v.fail_rules) == {rule}, (rule, change, v.fail, v.void)
    assert judge([], REF).void, "no row is not VOID"


def test_bms_timing():
    """0x410 every 50.06 ms with a logger's jitter, a piece of 0.5 s lost every 15 s
    and a pause of an hour; 0x420 every 100 ms; a page 01 every 300 ms, which jumps by
    10 ms at every 50th. A logger that loses a piece every second gives no period.
    Can-fail: runs, whole."""
    rnd = random.Random(5)
    x = [0.05006 * i + (3600.0 if i >= 5000 else 0.0) for i in range(6000)
         if i % 300 >= 10]
    late = [t + rnd.uniform(0.0, 0.002) for t in x]
    rnd.shuffle(late)
    pages = [0.3 * i + 0.01 * (i // 50) + 10.0 for i in range(700)]
    got = EV.bms_timing({0x410: late, 0x420: [0.1 * i for i in range(50)]}, pages)
    n, p = got["period_ms"]["410"]
    assert n == 5800 and abs(p - 50.06) < 0.02 and got["page_ms"] == 300.0, got
    assert got["period_ms"]["420"] == [50, 100.0] and set(got["period_ms"]) == {
        "410", "420"}, got
    a = got["age_ms"]
    assert a == sorted(a) and a[0] < 2.0 and 20.0 < a[2] < 30.0 and a[4] > 48.0, got
    few = EV.bms_timing({0x410: x}, pages[:50])
    assert few["age_ms"] is None and few["page_ms"] is None, few
    lossy = EV.bms_timing({0x410: [0.05 * i for i in range(2000) if i % 25 >= 10]}, pages)
    assert lossy["period_ms"]["410"] == [1200, None], lossy
    f = EV.bms_figures([got, few, lossy, dict(few, period_ms={"410": [9, 51.0]})])
    lo, mid, hi = f["period_ms"]["410"]
    assert abs(lo - 50.06) < 0.02 and abs(mid - 50.06) < 0.02 and hi == 51.0, f
    assert f["with_period"] == 3 and f["with_age"] == 1 and f["age_ms"] == a, f
    assert f["drift_ms_per_s"] == [EV.bms_drift(got)] * 3, f
    assert EV.bms_drift({"page_ms": 300.0, "period_ms": {"410": [9, 50.06]}}) == 1.2
    assert EV.bms_drift({"page_ms": 300.0, "period_ms": {"410": [9, 50.0]}}) == 0.0


def bms_frames(t0, closing, ready_s=0.45, last_s=8.0, fills=1, epo_s=99.0):
    """A BMS that wakes at t0: 0x410, 0x430 and 0x440 every 50 ms up to last_s, its
    states as in closing, [(s, state)], and EPO from epo_s on."""
    out = []
    for i in range(int(round(last_s / 0.05))):
        s = 0.05 * i
        state = [x for a, x in closing if s >= a - 1e-6][-1]
        out += [(t0 + s, 0x410, P.encode(P.EPRI, 0x410, {
                    "bcm_ready": int(s >= ready_s - 1e-6),
                    "bcm_mainc_stat": int(state == 11), "bcm_epo": int(s >= epo_s),
                    "bcm_chgc_stat": int(state == 12)})),
                (t0 + s + 0.002, 0x430, P.encode(P.EPRI, 0x430, {
                    "bcm_cell_vmax": 8.19 if i < fills else 3.3})),
                (t0 + s + 0.004, 0x440, P.encode(P.EPRI, 0x440, {
                    "bcm_mainc_stat": state}))]
    return out


def test_bms_wakes():
    """A wake that closes for a charge, and 3 s after its end one that does not; a
    key-on, which closes to 11; a wake that ends with EPO; and one with two fill frames
    and the contactors closed. Can-fail: wake_gap, newest, plug_in."""
    steps = [(0, 0), (5.3, 2), (5.5, 5), (6.1, 12)]
    fr = bms_frames(100.0, steps) + bms_frames(111.0, [(0, 0)], last_s=2.0)
    fr += [(108.0 - 0.3, P.CMD_ID, P.enc_master(1, P.MODE_CHARGER))]
    fr += [(107.0, 0x18FFD4C0, P.encode(P.BEL, 0x18FFD4C0, {"BELINV_state": 12},
                                        "BELINV_statusMultiplexer", 0))]
    random.Random(3).shuffle(fr)
    a, b = EV.bms_wakes(fr)
    assert a["steps"] == [[0.004, 0], [5.304, 2], [5.504, 5], [6.104, 12]], a
    assert (a["ready_s"], a["chgc_s"], a["chg12_s"], a["flow_s"]) == (
        0.45, 6.1, 7.0, 7.7), a
    assert (a["fills"], a["fills_closed"], a["main2"], a["chgc_epo"]) == (
        1, 0, [0], None), a
    assert b["steps"] == [[0.004, 0]] and b["last_s"] == 1.954 and b["fills"] == 1, b
    key_on = EV.bms_wakes(bms_frames(0.0, [(0, 0), (0.35, 2), (1.15, 11)]))
    ends = EV.bms_wakes(bms_frames(0.0, [(0, 0), (5.4, 2), (5.6, 5), (6.3, 12), (7.05, 14)],
                                   epo_s=7.0))
    shut = EV.bms_wakes(bms_frames(0.0, [(0, 11)], fills=2))
    f = EV.closing_figures([a, b] + key_on + ends)
    assert (f["wakes"], f["orders"], f["closed"], f["main2"], f["chgc_epo"]) == (
        4, [[0, 2, 5, 12]], 2, [0], [0]), f
    assert (f["first_s"], f["closed_s"], f["steps_s"]) == (
        [4.854, 4.954], [6.104, 6.304], [0.2, 0.85]), f
    assert (f["chgc_s"], f["chg12_s"], f["flow_s"], f["stayed_s"]) == (
        [-0.004, -0.004], [0.896], [0.7], [1.954]), f
    assert (f["cmd_s"], f["cmd_open"]) == ([7.7], 0), f
    assert (f["fills"], f["fills_closed"]) == (4, 0), f
    assert EV.closing_figures(shut)["fills_closed"] == 1, shut


def test_open_commands():
    """Commands with the flow bit on before a wake's first 0x440, before the closing, after
    it and after the contactors opened; one with it off does not count. Can-fail: open."""
    fr = bms_frames(100.0, [(0, 0), (6.1, 12), (12.0, 14)], last_s=14.0)
    for t, flow in ((99.0, 1), (104.0, 1), (107.0, 1), (108.0, 1), (111.0, 0), (113.0, 1)):
        fr.append((t, P.CMD_ID, P.enc_master(flow, P.MODE_CHARGER)))
    random.Random(3).shuffle(fr)
    assert EV.open_commands(fr) == [5, 3], EV.open_commands(fr)


def test_judge_er():
    """fid-vcm-reaction. Can-fail: er_*."""
    _judge("ER")


def test_judge_ec():
    """fid-evap-ceiling. Can-fail: ec_*."""
    _judge("EC")


def test_judge_dp():
    """fid-charger-dips. Can-fail: dp_*."""
    _judge("DP")


def test_judge_ce():
    """fid-charger-endings. Can-fail: ce_*."""
    _judge("CE")


def test_judge_bp():
    """fid-bms-periods. Can-fail: bp_*."""
    _judge("BP")


def test_judge_bc():
    """fid-bms-closing. Can-fail: bc_*."""
    _judge("BC")


def test_judge_pk():
    """fid-weakest-cell. Can-fail: pk_*."""
    _judge("PK")


TESTS = [t for n, t in sorted(globals().items()) if n.startswith("test_")]
GUARDS = {"sort": test_session, "page_0": test_session, "gap": test_pause,
          "new_charge": test_starts, "first_12_seen": test_starts, "flow_on": test_flow,
          "own_drop": test_flow, "after_standby": test_timer,
          "below_first": test_ceiling, "once": test_twice,
          "runs": test_bms_timing, "whole": test_bms_timing,
          "wake_gap": test_bms_wakes, "newest": test_bms_wakes,
          "plug_in": test_bms_wakes, "open": test_open_commands}
JUDGE_OF = {"er": test_judge_er, "ec": test_judge_ec, "dp": test_judge_dp,
            "ce": test_judge_ce, "bp": test_judge_bp, "bc": test_judge_bc,
            "pk": test_judge_pk}
MUTANTS = [(EV.RULES, r, GUARDS[r]) for r in sorted(EV.RULES)] + [
    (RC.RULES, "tapered", test_weakest_cell)] + [
    (CK.RULES, r, JUDGE_OF[r.split("_")[0]]) for r in sorted(CK.RULES)
    if r.split("_")[0] in JUDGE_OF]


def outcome(t):
    try:
        t()
        return None
    except Exception as e:
        return "%s: %s" % (type(e).__name__, str(e)[:300])


def run_all():
    got = pmap(lambda i: outcome(TESTS[i]), len(TESTS))
    for t, o in zip(TESTS, got):
        print("%-5s %-20s %s" % ("ok" if o is None else "FAIL", t.__name__, o or ""))
    return [t.__name__ for t, o in zip(TESTS, got) if o is not None]


def main():
    failed = run_all()
    if "--can-fail" not in sys.argv[1:] or failed:
        print("\nRESULT: %d of %d tests pass" % (len(TESTS) - len(failed), len(TESTS)))
        return 1 if failed else 0

    def one(i):
        rules, name, t = MUTANTS[i]
        rules[name] = False
        try:
            return outcome(t)
        finally:
            rules[name] = True
    caught = 0
    for (_r, name, _t), o in zip(MUTANTS, pmap(one, len(MUTANTS))):
        print("%-9s %-14s %s" % ("caught" if o else "SURVIVED", name, (o or "")[:110]))
        caught += o is not None
    print("\nRESULT: %d of %d tests pass, %d of %d mutants caught"
          % (len(TESTS), len(TESTS), caught, len(MUTANTS)))
    return 0 if caught == len(MUTANTS) else 1


if __name__ == "__main__":
    sys.exit(main())
