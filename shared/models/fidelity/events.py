"""What the VCM and the charger do at the events of a charge, from raw frames.

measures.py holds the measures of the 23 captures that reference.py reads. This
module holds the ones for the checks ER, EC, DP and CE, which rest on every
pinned capture of a charge. The extract they come from,
interposer-firmware/charge_events_records.json in reverse-it, was made by the
functions below, and the checks give them a model's frames. So the truck and the
model are compared like with like.

read(frames) takes raw frames, (t, arb_id, data), and sorts them by time. The
measures take what it returns:

  departures  each time the charger leaves state 12: when in the charge, after
              which command, every status page until it is back or stays out, and
              when the VCM dropped the flow bit and sent STAND_BY
  commands    each change between CHARGER and Low Power with the flow bit on,
              and whether the charger left state 12 for it
  pilots      the pilot timer at each STAND_BY: its last value and its first 0
  minutes     how long the timer stays at each value
  evaps       the evap flag's frame: its period and its changes
  soc_pages   the VCM's page 09 against the BMS's fine SoC, 0x411
  starts      the charges that began in the log
  ceilings    each time the fine SoC reaches 80 % in CHARGER mode: the evap flag,
              and the Low Power after it

bms_timing() is for the check BP, and has an extract of its own,
interposer-firmware/bms_frame_records.json: the period of each of the BMS's frames,
and how old the newest 0x410 is at each page 01 of the VCM's command.

bms_wakes() is for the check BC, with interposer-firmware/bms_closing_records.json: at
each wake of the BMS, how its contactors close and whether a fill value comes with
them closed.

vcm_figures() and charger_figures() turn the measures of some captures, or of a
model's sessions, into the figures the checks compare.

The charger's status page 0 comes every 0.4 s, so the time of a change on it is up
to 0.4 s late. Each signal is decoded with cantools. A log that pauses for GAP_S or
more ends what was being followed: nothing is measured across the pause.

RULES: each is switched off by a mutant in test_events.py, which must then fail.
"""

import json
import statistics

from vtrux_models import wire

CMD, STATUS, PILOT = wire.CMD_ID, 0x18FFD4C0, 0x18FFD8C0
BMS, FINE, EVAP = 0x410, 0x411, 0x649
VCM = wire.Dbc("vtrux-powertrain-experimental.dbc")
IDS = frozenset((CMD, STATUS, PILOT, BMS, FINE, EVAP))
CHARGING = wire.CHG_STATE_CHARGING
LP, CHARGER = wire.MODE_LOW_POWER, wire.MODE_CHARGER
MODES = {CHARGER: "CHARGER", LP: "LOW_POWER"}

GAP_S = 2.0             # a longer silence of a message is a pause of the log
START_S = 10.0          # out of state 12 this long: the next 12 is a new charge
SETTLED_S = 20.0        # how long a departure is followed
DROP_S = 200.0          # how long after a departure a flow drop still counts
STANDBY_S = 2.0         # a session's end: STAND_BY this soon after the flow drop
CEILING, LP_WAIT_S = 80.0, 10.0
BLIP_S = 0.06           # the flag at 0 for one frame
BMS_IDS = (0x410, 0x411, 0x420, 0x430, 0x440)
RUN = 20                # frames in a row: a period is the median run's
PAGE_SETS = 6           # BMS periods in the time between two page 01s
PAUSE_S = 0.4           # BP: the logger lost frames; page 01 comes every 0.3 s
CONTACTORS, CELLS = 0x440, 0x430
CLOSED = (11, 12)       # bcm_mainc_stat with the main contactors closed
WAKE_GAP_S = 0.5        # the BMS was off: no 0x410 for this long
FILL_V = 8.0            # bcm_cell_vmax reads 8.19 V until it has a value
PAGE_LAG_S = 0.4        # a page 09 comes every 0.3 s, and 0x411 every 0.1 s at most

RULES = {k: True for k in (
    "sort", "gap", "new_charge", "flow_on", "page_0", "first_12_seen",
    "after_standby", "below_first", "own_drop",
    "once", "runs", "whole", "wake_gap", "newest", "plug_in",
    "open")}

_PAGE = {"state": "BELINV_state", "source": "BELINV_shutdownSource",
         "plug": "BELINV_vehicleConnected", "evse": "BELINV_evseConnected",
         "flow": "BELINV_chargerEnergyFlowEnable",
         "busy": "BELINV_chargingInProgress"}


def _decoded(arb, data, cache):
    key = (arb, data)
    if key not in cache:
        if arb == CMD and data[0] == 9:
            cache[key] = data[1]
        elif arb == CMD:
            flow, mode = wire.dec_master(data)
            cache[key] = (int(mode), int(flow))
        elif arb == STATUS:
            d = wire.decode(wire.BEL, arb, data)
            cache[key] = {k: int(d[s]) for k, s in _PAGE.items()}
        elif arb == PILOT:
            cache[key] = int(wire.decode(wire.BEL, arb, data)
                             ["BELINV_chargePilotOnlineTime"])
        elif arb == BMS:
            cache[key] = float(wire.decode(wire.EPRI, arb, data)["bcm_soc"])
        elif arb == FINE:
            cache[key] = round(wire.decode(VCM, arb, data)["bms_soc_hires"], 2)
        else:
            cache[key] = int(wire.decode(VCM, arb, data)["vcm_evap_active"])
    return cache[key]


def read(frames):
    """{"cmd": [(t, (mode, flow))], "page": [(t, {signal: value})],
    "pilot": [(t, minutes)], "soc": [(t, %)], "fine": [(t, %)], "p09": [(t, %)],
    "evap": [(t, flag)]}, each in the order of time. "cmd" is page 00 of the
    command and "p09" its page 09, and "page" page 0 of the status."""
    name = {CMD: "cmd", STATUS: "page", PILOT: "pilot", BMS: "soc", FINE: "fine",
            EVAP: "evap"}
    out = {k: [] for k in list(name.values()) + ["p09"]}
    cache = {}
    for t, arb, data in frames:
        if arb not in IDS or len(data) < 8:
            continue
        if arb == CMD and data[0] not in (0, 9):
            continue
        if arb == STATUS and data[0] != 0 and RULES["page_0"]:
            continue
        out["p09" if arb == CMD and data[0] else name[arb]].append(
            (t, _decoded(arb, bytes(data), cache)))
    if RULES["sort"]:
        for xs in out.values():
            xs.sort(key=lambda x: x[0])
    return out


def _paused(a, b):
    return RULES["gap"] and b - a >= GAP_S


def _changes(cmd):
    """The commands that differ from the one before: [(t, mode, flow, the mode
    before, the flow before)]. The first has None before it."""
    out, was = [], (None, None)
    for t, x in cmd:
        if x != was:
            out.append((t,) + x + was)
            was = x
    return out


def _drops(changes):
    """The flow drops: [(t, mode, the STAND_BY's time after it or None)]."""
    out = []
    for i, (t, mode, flow, _m, was) in enumerate(changes):
        if was == 1 and flow == 0:
            stby = next((x[0] - t for x in changes[i:]
                         if x[1] == wire.MODE_STANDBY), None)
            out.append((t, _m if mode == wire.MODE_STANDBY else mode, stby))
    return out


def _r(x):
    return None if x is None else round(x, 3)


def departures(s):
    """One entry for each time state 12 is left:

      after_12_s  since the first 12 of this charge; None where the log began
                  with the charger in 12 already
      after_mode_s, to  since the last change between CHARGER and Low Power, and
                  the new mode; None without one in this charge
      mode, flow  the command that stood
      pages       [[s after the departure, state, source, plug, evse, flow, busy]],
                  each page that differs from the one before it, up to the return
                  to 12, or for SETTLED_S. The first is the departure's own
      back_s      the return to 12, or None
      drop_s, standby_s  the flow drop before the return to 12, in s after the
                  departure (negative: before it), and the STAND_BY after the
                  drop. None: the charge went on
      cut         the log pauses or ends in the time that is followed"""
    page, changes = s["page"], _changes(s["cmd"])
    drops = _drops(changes)
    modes = [(t, m) for t, m, f, m0, f0 in changes
             if (f == 1 and f0 == 1 or not RULES["flow_on"]) and {m, m0} == {CHARGER, LP}]
    out, first, last_12, prev = [], None, None, None
    for i, (t, p) in enumerate(page):
        if prev is None or _paused(prev[0], t):
            first = last_12 = prev = None
        if p["state"] == CHARGING:
            if prev is not None and prev[1]["state"] != CHARGING and (
                    last_12 is None
                    or (t - last_12 >= START_S and RULES["new_charge"])):
                first = t
            elif prev is None and not RULES["first_12_seen"]:
                first = t
            last_12 = t
        elif prev is not None and prev[1]["state"] == CHARGING:
            out.append(_departure(page, i, first, modes, drops, s["cmd"]))
        prev = (t, p)
    return out


def _departure(page, i, first, modes, drops, cmd):
    t0 = page[i][0]
    pages, back, cut, at = [], None, True, t0
    for t, p in page[i:]:
        if _paused(at, t):
            break
        at = t
        if p["state"] == CHARGING:
            back, cut = t - t0, False
            break
        if t - t0 > SETTLED_S:
            cut = False
            break
        row = [p[k] for k in _PAGE]
        if not pages or pages[-1][1:] != row:
            pages.append([_r(t - t0)] + row)
    stood = next((x for t, x in reversed(cmd) if t <= t0), (None, None))
    mode = next((x for x in reversed(modes) if x[0] <= t0
                 and (first is None or x[0] >= first)), None)
    end = t0 + (DROP_S if back is None or not RULES["own_drop"] else back)
    drop = next((x for x in drops if t0 - STANDBY_S <= x[0] <= end), None)
    return {"after_12_s": _r(None if first is None else t0 - first),
            "after_mode_s": _r(None if mode is None else t0 - mode[0]),
            "to": None if mode is None else MODES[mode[1]],
            "mode": MODES.get(stood[0], stood[0]), "flow": stood[1],
            "pages": pages, "back_s": _r(back),
            "drop_s": _r(None if drop is None else drop[0] - t0),
            "standby_s": _r(None if drop is None else drop[2]), "cut": cut}


def commands(s):
    """Each change between CHARGER and Low Power, flow on, that found the charger
    in state 12: {"to", "left_s": the departure after it within 2 s, or None}."""
    page, out = s["page"], []
    for t, m, f, m0, f0 in _changes(s["cmd"]):
        if not (f == 1 and f0 == 1 and {m, m0} == {CHARGER, LP}):
            continue
        near = [(a, p["state"]) for a, p in page if t - 1.0 <= a <= t + 2.0]
        before = [x for a, x in near if a <= t]
        if before and before[-1] == CHARGING and near[-1][0] > t + 1.0:
            out.append({"to": MODES[m], "left_s": _r(next(
                (a - t for a, x in near if a > t and x != CHARGING), None))})
    return out


def pilots(s):
    """Each session's end (a flow drop, and STAND_BY within STANDBY_S of it) with
    the timer at 1 minute or more:

      source, plug  the charger's last page before the STAND_BY
      before      the timer's value at the STAND_BY
      last_s      its last frame above 0, in s after the STAND_BY
      zero_s      its first frame at 0 after the last one above it, or None where
                  the log or the charger's frames end first
      until_s     its last frame before a pause of the log"""
    out = []
    for t, _mode, stby in _drops(_changes(s["cmd"])):
        if stby is None or stby > STANDBY_S:
            continue
        at = t + stby
        if not RULES["after_standby"]:
            at = t
        was = [v for a, v in s["pilot"] if at - 60.0 <= a <= at]
        if not was or was[-1] < 1:
            continue
        last = zero = None
        seen = at
        for a, v in s["pilot"]:
            if a <= at:
                continue
            if a - seen >= SETTLED_S:
                break
            seen = a
            if v == 0:
                zero = a - at
                break
            last = a - at
        page = next((p for a, p in reversed(s["page"]) if a <= at), None) or {}
        out.append({"source": page.get("source"), "plug": page.get("plug"),
                    "before": was[-1], "last_s": _r(last), "zero_s": _r(zero),
                    "until_s": _r(None if seen == at else seen - at)})
    return out


def minutes(s):
    """The time between two steps of the timer, each by 1, with no pause between
    them -> {"steps", "s": [lowest, median, highest]}, or None."""
    at, was, prev, got = None, None, None, []
    for t, v in s["pilot"]:
        if prev is not None and _paused(prev, t):
            at = was = None
        if was is not None and v != was:
            if v == was + 1:
                if at is not None:
                    got.append(t - at)
                at = t
            else:
                at = None
        prev, was = t, v
    if not got:
        return None
    return {"steps": len(got), "s": [_r(min(got)), _r(statistics.median(got)),
                                     _r(max(got))]}


def evaps(s):
    """The evap flag's frame -> {"frames", "period_s": the median time between two,
    "first": the flag at first, "changes": [[s from the first frame, flag]]}, or
    None without one."""
    ev = s["evap"]
    if len(ev) < 2:
        return None
    changes = [[_r(b[0] - ev[0][0]), b[1]] for a, b in zip(ev, ev[1:]) if a[1] != b[1]]
    return {"frames": len(ev),
            "period_s": round(statistics.median(b[0] - a[0] for a, b in
                                                zip(ev, ev[1:])), 4),
            "first": ev[0][1], "changes": changes}


def soc_pages(s):
    """Each page 09 against the fine SoC of the PAGE_LAG_S before it -> {"frames",
    "not_whole": how many are not the whole part of any of them, "not_coarse": how
    many are not the whole part of bcm_soc in that time}, or None."""
    n = off = coarse = 0
    fine, soc = s["fine"], s["soc"]
    i = j = 0
    for t, v in s["p09"]:
        i, near = _recent(fine, i, t)
        j, rough = _recent(soc, j, t)
        if not near or not rough:
            continue
        n += 1
        off += v not in near
        coarse += v not in rough
    return {"frames": n, "not_whole": off, "not_coarse": coarse} if n else None


def _recent(xs, i, t):
    """The whole parts of xs in the PAGE_LAG_S before t; i is where to look from."""
    while i < len(xs) and xs[i][0] < t - PAGE_LAG_S:
        i += 1
    got, k = set(), i
    while k < len(xs) and xs[k][0] <= t:
        got.add(int(xs[k][1] + 1e-6))
        k += 1
    return i, got


def ceilings(s):
    """Each time the fine SoC goes from below CEILING to it or above while the VCM
    commands CHARGER with the flow bit on -> [{"evap": the flag then, "lp_s": the
    next Low Power, if it comes within LP_WAIT_S, else None, "coarse_s": how long
    before that bcm_soc read CEILING or more}]. Once for each time it was under
    CEILING - 0.5, as the fine SoC goes up and down by 0.01."""
    out, low = [], not RULES["below_first"]
    changes = _changes(s["cmd"])
    for t, soc in s["fine"]:
        if soc < CEILING - 0.5:
            low = True
        if soc < CEILING or not low:
            continue
        low = False
        stood = next((x for x in reversed(changes) if x[0] <= t), None)
        page = next((p for a, p in reversed(s["page"]) if a <= t), {})
        # page 00 comes only on a change, so a log that began in the charge has none
        if (stood is not None and stood[1:3] != (CHARGER, 1)
                or page.get("state") != CHARGING):
            continue
        flag = next((v for a, v in reversed(s["evap"]) if a <= t), None)
        lp = next((x[0] - t for x in changes if x[0] > t and x[1:3] == (LP, 1)), None)
        rough = None
        for a, v in reversed(s["soc"]):
            if a > t:
                continue
            if v < CEILING:
                break
            rough = t - a
        out.append({"evap": flag, "coarse_s": _r(rough),
                    "lp_s": _r(lp) if lp is not None and lp <= LP_WAIT_S else None})
    return out


def starts(s):
    """The charges that began in the log -> [how many, how many of them left state 12
    again within 1 s]. A charge begins at a 12 after START_S or more out of it, with
    1 s of pages after it."""
    n = dips = 0
    prev, last_12, page = None, None, s["page"]
    for i, (t, p) in enumerate(page):
        if prev is None or _paused(prev[0], t):
            prev = last_12 = None
        if p["state"] == CHARGING:
            if (prev is not None and prev[1]["state"] != CHARGING
                    and (last_12 is None or t - last_12 >= START_S)
                    and page[-1][0] > t + 1.0):
                n += 1
                dips += any(q["state"] != CHARGING for a, q in page[i:i + 8]
                            if a <= t + 1.0)
            last_12 = t
        prev = (t, p)
    return [n, dips]


def measure(frames):
    s = read(frames)
    return {"departures": departures(s), "commands": commands(s),
            "starts": starts(s), "pilots": pilots(s), "minutes": minutes(s),
            "evaps": evaps(s), "soc_pages": soc_pages(s), "ceilings": ceilings(s)}


def _period(x):
    """The median, over every RUN frames in a row without a pause, of their mean time
    apart, in ms. None where at most half of the runs are without one: a logger that
    loses pieces also bunches what it keeps."""
    n = len(x) - RUN
    pauses = [0]                # how many before each frame
    for a, b in zip(x, x[1:]):
        pauses.append(pauses[-1] + (b - a >= PAUSE_S and RULES["whole"]))
    runs = [x[i + RUN] - x[i] for i in range(n) if pauses[i + RUN] == pauses[i]]
    if not RULES["runs"]:
        return round((x[-1] - x[0]) / (len(x) - 1) * 1000, 3)
    return round(statistics.median(runs) / RUN * 1000, 3) if 2 * len(runs) > n else None


def bms_timing(times, pages):
    """times {id: the times of its frames, s}, pages the times of the page 01s ->
      period_ms  {id: [frames, _period()]}
      page_ms    _period() of the page 01s
      age_ms     the age of the newest 0x410 at a page 01: its 1st, 25th, 50th,
                 75th and 99th percentile
    The last two are None with fewer than 100 page 01s."""
    times = {k: sorted(x) for k, x in times.items()}
    pages = sorted(pages)
    out = {"period_ms": {"%03X" % k: [len(times[k]), _period(times[k])]
                         for k in BMS_IDS if len(times.get(k, [])) > RUN},
           "page_ms": None, "age_ms": None}
    x, i, ages = times.get(BMS, []), 0, []
    for t in pages:
        while i < len(x) and x[i] <= t:
            i += 1
        if i and t - x[i - 1] < PAUSE_S:
            ages.append(t - x[i - 1])
    if len(ages) >= 100:
        ages.sort()
        out["page_ms"] = _period(pages)
        out["age_ms"] = [round(ages[int(f * (len(ages) - 1))] * 1000, 1)
                         for f in (.01, .25, .5, .75, .99)]
    return out


def bms_wakes(frames):
    """[one entry for each wake of the BMS], a wake being its first 0x410 or the first
    after WAKE_GAP_S without one. In s from that frame, None where it did not come:
      ready_s   the first frame with Ready
      steps     0x440's states up to the first of CLOSED: [[s, state]]
      chgc_s    the first 0x410 with bcm_chgc_stat at 1
      chgc_epo  bcm_chgc_stat 0.1 s after bcm_epo came, or None without one
      main2     the values of 0x410's own bcm_mainc_stat, of 2 bits
      chg12_s   the charger's first status page with state 12
      flow_s    the VCM's first command with the flow bit on
      last_s    the last 0x440
      fills     the 0x430 that carry the fill value, and fills_closed, those of them
                whose newest 0x440 is one of CLOSED"""
    out, w, last, state, epo_t = [], None, None, None, None
    for t, arb, data in sorted(frames, key=lambda f: f[0]):
        if len(data) < 8:
            continue
        data = bytes(data)
        if arb == BMS:
            if last is None or t - last >= WAKE_GAP_S and RULES["wake_gap"]:
                w = {"t": t, "ready_s": None, "steps": [], "chgc_s": None,
                     "chg12_s": None, "flow_s": None, "last_s": None, "fills": 0,
                     "fills_closed": 0, "main2": [], "chgc_epo": None}
                state, open_, epo_t = None, True, None
                out.append(w)
            last = t
            d = wire.decode(wire.EPRI, arb, data)
            for key, name in (("ready_s", "bcm_ready"), ("chgc_s", "bcm_chgc_stat")):
                if w[key] is None and int(d[name]) == 1:
                    w[key] = _r(t - w["t"])
            w["main2"] = sorted(set(w["main2"]) | {int(d["bcm_mainc_stat"])})
            if int(d["bcm_epo"]) and epo_t is None:
                epo_t = t
            if epo_t is not None and w["chgc_epo"] is None and t >= epo_t + 0.1:
                w["chgc_epo"] = int(d["bcm_chgc_stat"])
        elif w is None:
            continue
        elif arb == CONTACTORS:
            new = int(wire.decode(wire.EPRI, arb, data)["bcm_mainc_stat"])
            if open_ and new != state:
                w["steps"].append([_r(t - w["t"]), new])
            state, open_ = new, open_ and new not in CLOSED
            w["last_s"] = _r(t - w["t"])
        elif arb == CELLS and wire.decode(wire.EPRI, arb, data)["bcm_cell_vmax"] >= FILL_V:
            w["fills"] += 1
            w["fills_closed"] += state in CLOSED and RULES["newest"]
        elif arb == STATUS and data[0] == 0 and w["chg12_s"] is None:
            if int(wire.decode(wire.BEL, arb, data)["BELINV_state"]) == CHARGING:
                w["chg12_s"] = _r(t - w["t"])
        elif arb == CMD and data[0] == 0 and w["flow_s"] is None:
            if int(wire.dec_master(data)[0]):
                w["flow_s"] = _r(t - w["t"])
    return out


def open_commands(frames):
    """[the VCM's commands with the flow bit on, those of them whose newest 0x440 is
    not one of CLOSED]"""
    n, state = [0, 0], None
    for _t, arb, data in sorted(frames, key=lambda f: f[0]):
        if arb == CONTACTORS:
            state = int(wire.decode(wire.EPRI, arb, bytes(data))["bcm_mainc_stat"])
        elif arb == CMD and data[0] == 0 and int(wire.dec_master(bytes(data))[0]):
            n[0] += 1
            n[1] += state not in CLOSED and RULES["open"]
    return n


# --------------------------------------------------------------------------
# the figures the checks compare, the truck's and a model's alike
# --------------------------------------------------------------------------

def _once(xs):
    """Without the entries that are there twice: debuglog_M3.log and debuglog_M6.log
    hold their data twice, on another time base."""
    out, seen = [], set()
    for x in xs:
        k = json.dumps(_coarse(x))
        if k not in seen or not RULES["once"]:
            seen.add(k)
            out.append(x)
    return out


def _coarse(x):
    if isinstance(x, dict):
        return {k: _coarse(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_coarse(v) for v in x]
    return round(x, 1) if isinstance(x, float) else x


def vcm_figures(rows):
    """The VCM's figures from measure()'s results, one for each capture:

      drop_s     {shutdownSource: the flow drops after the charger left state 12
                 with it, in s}
      stayed     {shutdownSource: how long the charger was out of 12 where the VCM
                 kept the flow on}
      period_s   the evap flag's period in each capture: [lowest, highest]
      flags      [captures with the flag at 0 throughout, at 1 throughout]
      blips      [capture, s]: the flag at 0 in between, and for how long
      cutoffs_s  the Low Power after the fine SoC's 80 % with the flag at 1
      coarse_s   ... and how long before that bcm_soc read 80 %
      no_cutoff  the times it reached 80 % with the flag at 0 and no Low Power came
      pages      [the page 09s compared, those that were not the whole part of the
                 fine SoC, those that were not that of bcm_soc]"""
    out = {"drop_s": {}, "stayed": {}, "blips": [], "cutoffs_s": [], "coarse_s": [],
           "no_cutoff": 0, "pages": [0, 0, 0], "flags": [0, 0]}
    periods = []
    for r in rows:
        for d in _once(r["departures"]):
            src = str(d["pages"][0][2])
            if d["drop_s"] is not None and d["drop_s"] >= 0:
                out["drop_s"].setdefault(src, []).append(d["drop_s"])
            elif d["back_s"] is not None and d["drop_s"] is None:
                out["stayed"].setdefault(src, []).append(d["back_s"])
        ev = r["evaps"]
        if ev is not None:
            periods.append(ev["period_s"])
            low = [[a[0], b[0]] for a, b in zip(ev["changes"], ev["changes"][1:])
                   if a[1] == 0]
            out["blips"] += [[r.get("capture"), _r(b - a)] for a, b in low]
            out["flags"][ev["first"]] += not [x for x in low if x[1] - x[0] > BLIP_S]
        for c in r["ceilings"]:
            if not c["evap"]:
                out["no_cutoff"] += c["lp_s"] is None
            else:
                out["cutoffs_s"].append(c["lp_s"])
                out["coarse_s"].append(c["coarse_s"])
        if r["soc_pages"]:
            for i, k in enumerate(("frames", "not_whole", "not_coarse")):
                out["pages"][i] += r["soc_pages"][k]
    out["period_s"] = [min(periods), max(periods)] if periods else None
    for k in ("drop_s", "stayed"):
        out[k] = {s: sorted(xs) for s, xs in sorted(out[k].items())}
    return out


def bms_drift(row):
    """How fast the age of the newest 0x410 at a page 01 goes down, in ms a second, from
    the two periods of bms_timing(): 0 where the two keep step."""
    page = row["page_ms"]
    return round((PAGE_SETS * row["period_ms"]["410"][1] - page) / page * 1000, 3)


def bms_figures(rows):
    """The BMS's figures from bms_timing()'s results, in ms: {id: [the shortest, the
    median, the longest period of a capture]}, the same of page_ms and of bms_drift(),
    and the median capture's age_ms; with how many captures have a period and an age."""
    def spread(x):
        return [min(x), statistics.median(x), max(x)] if x else None
    whole = [r for r in rows if r["period_ms"].get("410", [0, None])[1] is not None]
    aged = [r for r in whole if r["age_ms"] and r["page_ms"]]
    per = {k: spread([r["period_ms"][k][1] for r in whole if k in r["period_ms"]
                      and r["period_ms"][k][1] is not None])
           for k in ("%03X" % i for i in BMS_IDS)}
    return {"period_ms": {k: x for k, x in per.items() if x}, "with_period": len(whole),
            "page_ms": spread([r["page_ms"] for r in aged]), "with_age": len(aged),
            "drift_ms_per_s": spread([bms_drift(r) for r in aged]),
            "age_ms": [round(statistics.median(r["age_ms"][i] for r in aged), 1)
                       for i in range(5)] if aged else None}


def closing_figures(wakes):
    """The BMS's figures from bms_wakes()'s results, in s: of the wakes that closed the
    contactors for a charge (state 12), `orders`, the different orders of the states;
    `first_s`, the first step after Ready; `closed_s`, the closing after the first
    frame; `steps_s`, each later step's median after the first one; `chgc_s`,
    bcm_chgc_stat after the closing; `chg12_s`, the charger's state 12 after it;
    `flow_s`, the VCM's flow bit after that; `cmd_s`, that after the first frame; and
    `cmd_open`, how many of these came before the closing. `stayed_s`: how long 0x440 was there in the
    other wakes, whose state stayed 0. `main2` and `chgc_epo`: every value of these in the
    wakes that closed. `fills` and `fills_closed` over all of them."""
    def diffs(rows, a, b):
        return sorted(_r(a(w) - b(w)) for w in rows if None not in (a(w), b(w)))

    def end(w):
        return w["steps"][-1][0]
    shut = [w for w in wakes if w["steps"] and (w["steps"][-1][1] == 12 or
                                                not RULES["plug_in"])]
    orders = sorted({tuple(x for _t, x in w["steps"]) for w in shut})
    timed = [w for w in shut if len(w["steps"]) > 1]
    return {
        "wakes": len(wakes), "orders": [list(o) for o in orders], "closed": len(shut),
        "main2": sorted({x for w in shut for x in w["main2"]}),
        "chgc_epo": sorted({w["chgc_epo"] for w in shut} - {None}),
        "first_s": diffs(timed, lambda w: w["steps"][1][0], lambda w: w["ready_s"]),
        "closed_s": sorted(end(w) for w in shut),
        "steps_s": [_r(statistics.median(w["steps"][i][0] - w["steps"][1][0]
                                         for w in timed))
                    for i in range(2, len(orders[0]))] if timed and len(orders) == 1
        else [],
        "chgc_s": diffs(shut, lambda w: w["chgc_s"], end),
        "chg12_s": diffs(shut, lambda w: w["chg12_s"], end),
        "flow_s": diffs(shut, lambda w: w["flow_s"], lambda w: w["chg12_s"]),
        "cmd_s": sorted(w["flow_s"] for w in shut if w["flow_s"] is not None),
        "cmd_open": sum(w["flow_s"] < end(w) for w in shut if w["flow_s"] is not None),
        "stayed_s": sorted(w["last_s"] for w in wakes
                           if [x for _t, x in w["steps"]] == [0]),
        "fills": sum(w["fills"] for w in wakes),
        "fills_closed": sum(w["fills_closed"] for w in wakes)}


def charger_figures(rows):
    """The charger's figures from measure()'s results, in s:

      starts     [the charges that began in a log, those that left 12 in the first s]
      start_dip  [[when it came after the first 12, how long it lasted]]
      changes    {the new mode: [the commands that found it in 12, those for which
                 it left 12]}
      change_after_s, change_dip_s  when after the command, and for how long
      sources    {"start", "change": the shutdownSources of those dips}
      pull_evse  {evseConnected on a pull's first page, with vehicleConnected at 0:
                 how many}
      pull_off_s after a pull (source 11, the plug out): its first page out of 15
      pull_off   the [state, flow bit] of that page
      fault_flow the flow bit of its pages from an internal fault to source 14
      source14_s {the source before: source 14 after the VCM's STAND_BY}
      last       {the source before: the states source 14 came with}
      zero_s     {"in", "out": the pilot timer's first 0 after the STAND_BY, by the
                 plug}, and "late": those after more than SETTLED_S / 2
      held_s     the timer's last frame above 0, after the STAND_BY
      minute_s   [the shortest, the longest median minute of the timer]"""
    out = {"starts": [0, 0], "start_dip": [], "changes": {}, "change_after_s": [],
           "change_dip_s": [], "sources": {"start": [], "change": []},
           "pull_evse": [], "pull_off_s": [], "pull_off": [], "fault_flow": [], "source14_s": {},
           "last": {}, "zero_s": {"in": [], "out": [], "late": []}, "held_s": []}
    med = []
    for r in rows:
        out["starts"] = [a + b for a, b in zip(out["starts"], r["starts"])]
        was = None
        for d in _once(r["departures"]):
            pages, src = d["pages"], d["pages"][0][2]
            if d["after_12_s"] is not None and d["after_12_s"] <= 1.0 \
                    and d["back_s"] is not None and d["drop_s"] is None:
                out["start_dip"].append([d["after_12_s"], d["back_s"]])
                out["sources"]["start"].append(src)
            elif d["after_mode_s"] is not None and d["after_mode_s"] <= 1.0 \
                    and d["back_s"] is not None and d["drop_s"] is None:
                out["change_after_s"].append(d["after_mode_s"])
                out["change_dip_s"].append(d["back_s"])
                out["sources"]["change"].append(src)
            if src == 11 and pages[0][3] == 0:
                out["pull_evse"].append(pages[0][4])
                off = next((p for p in pages if p[1] != 15), None)
                if off is not None:
                    out["pull_off_s"].append(off[0])
                    out["pull_off"].append([off[1], off[5]])
            if src != 14:
                was = src
            if d["drop_s"] is None or d["standby_s"] is None:
                continue
            if src == 3:
                out["fault_flow"] += [p[5] for p in pages if p[2] == 3]
            end = next((p for p in pages if p[2] == 14), None)
            if end is not None and was is not None and (
                    end[0] - d["drop_s"] <= SETTLED_S / 2):
                k = str(was)
                out["source14_s"].setdefault(k, []).append(
                    _r(end[0] - d["drop_s"] - d["standby_s"]))
                out["last"].setdefault(k, []).append(end[1])
        for c in _once(r["commands"]):
            k = out["changes"].setdefault(c["to"], [0, 0])
            k[0] += 1
            k[1] += c["left_s"] is not None
        for p in _once(r["pilots"]):
            if p["last_s"] is not None and p["last_s"] <= SETTLED_S / 2:
                out["held_s"].append(p["last_s"])
            if p["zero_s"] is not None:
                out["zero_s"]["late" if p["zero_s"] > SETTLED_S / 2 else
                              "in" if p["plug"] else "out"].append(p["zero_s"])
        if r["minutes"]:
            med.append(r["minutes"]["s"][1])
    out["minute_s"] = [min(med), max(med)] if med else None
    for k in ("start_dip", "change_after_s", "change_dip_s", "pull_off_s", "held_s"):
        out[k].sort()
    out["fault_flow"] = sorted(set(out["fault_flow"]))
    for d in (out["sources"], out["last"]):
        for k in d:
            d[k] = {str(x): d[k].count(x) for x in sorted(set(d[k]))}
    ev = out["pull_evse"]
    out["pull_evse"] = {str(x): ev.count(x) for x in sorted(set(ev))}
    off = [json.dumps(x) for x in out["pull_off"]]
    out["pull_off"] = {x: off.count(x) for x in sorted(set(off))}
    for d in (out["source14_s"], out["zero_s"]):
        for k in d:
            d[k].sort()
    return out
