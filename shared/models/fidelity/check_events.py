"""The fidelity checks on the events of a charge, and on the weakest cell in a hold.

check.py runs them (ER, EC, DP, CE, BP, BC and PK) and says what each one judges. ER,
EC, DP, CE, BP and BC run sessions of the models in closed loop, and take their figures from the
frames with events.py, as the truck's were taken from its captures. PK gives the
truck's own current to the pack alone.
"""

from vtrux_models.fidelity import events as EV

FRAME_S = 0.05            # one slot of the VCM's frames
PAGE_JITTER_S = 0.02      # the charger's status page comes every 0.400 s +/- this
PERIOD_TOL_S = 0.0005     # a median of the evap flag's period
AT_S = 10.0               # the pull, or the fault
AFTER_S = 5.0             # past source 14 and the timer's 0
HOLD_SOC = 83.0           # a start above the ceiling: in the hold after 3 s
DIPS_S = 75.0             # past B1's return to CHARGER, 67 s in
EC_SOC, EC_S = 79.6, 90.0  # 79.75 % is bcm_soc's 80.0, 22 s later; 80.00 after 58 s
MINUTES_S = 200.0
BP_S = 140.0              # BP: three rounds of 0x410's age at a page 01, 45 s each
BP_TOL_MS = 0.5
BP_DRIFT_TOL = 0.1        # ms a second: one step, 0.005 ms, of a capture's period
BP_AGE_TOL_MS = 5.0       # a tenth of a round
BC_FLOW_S = 9.1           # BC: the VCM's flow bit after the first 0x410, as on the truck
BC_PULL_S, BC_REPLUG_S, BC_S = 20.0, 30.0, 45.0
PK_COUNT_A = 0.025        # one count of bcm_ibat


def _verdicts():
    from vtrux_models.fidelity import check as CK
    return CK


def _sessions(todo):
    """measure() of a session for each (loop's arguments, event or None, its time,
    the end), side by side. An event is a function of the loop."""
    from vtrux_models.fidelity.parallel import pmap

    def one(i):
        from vtrux_models.fidelity import loop as L
        kw, event, at, end, start_min = todo[i]
        lp = L.Loop(**kw)
        lp.charger.pilot_start_min = start_min
        if event is not None:
            lp.at(at, event)
        frames = lp.run(end)
        return dict(EV.measure(frames), capture="session %d" % i,
                    top_soc=max(x for _t, x in EV.read(frames)["fine"]))
    return pmap(one, len(todo))


def _pull(x):
    x.charger.unplug(x.t)


def _fault(x):
    x.charger.inject_fault("inverter", x.t)


def endings():
    """A pull in CHARGER mode, a pull out of the hold, and an internal fault, each
    with the pilot timer at 1 minute."""
    end = AT_S + AFTER_S
    return _sessions([(dict(soc=50.0), _pull, AT_S, end, 1),
                      (dict(soc=HOLD_SOC, evap=True), _pull, AT_S, end, 1),
                      (dict(soc=50.0), _fault, AT_S, end, 1)])


def scenario_er():
    return [EV.vcm_figures(endings())], (
        "a handle pull in CHARGER mode and out of the hold, and a charger fault, each "
        "at %.0f s" % AT_S)


def scenario_ec():
    rows = _sessions([(dict(soc=EC_SOC, evap=evap), None, 0.0, EC_S, 0)
                      for evap in (True, False)])
    return [dict(EV.vcm_figures(rows), flag_of=[r["evaps"]["first"] for r in rows],
                 top_soc=min(r["top_soc"] for r in rows))], (
        "two charges from %.1f %% SoC for %.0f s, with the evap flag and without"
        % (EC_SOC, EC_S))


def scenario_dp():
    from vtrux_models.fidelity import loop as L
    rows = _sessions([(dict(soc=50.0, models=L.MODELS), None, 0.0, DIPS_S, 0)])
    return [EV.charger_figures(rows)], (
        "a charge's first %.0f s, with the VCM's start-up transient" % DIPS_S)


def _timer_alone():
    """The pilot timer of a charger on its own, plugged in for MINUTES_S."""
    from vtrux_models import Clock
    from vtrux_models.charger import Charger
    from vtrux_models.fidelity import loop as _quiet  # noqa: F401  its log level
    clock, frames = Clock(), []
    ch = Charger(clock)
    while clock.now() < MINUTES_S:
        clock.advance(0.1)
        ch.step()
        ch.emit()
        frames += [(f.t, f.arb_id, f.data) for f in ch.ports["pt"].drain()]
    s = EV.read(frames)
    return EV.minutes(s), s["pilot"][0][1]


def scenario_ce():
    row = EV.charger_figures(endings())
    m, row["first_min"] = _timer_alone()
    row["minute_s"] = m and m["s"]
    return [row], ("a handle pull in CHARGER mode and out of the hold, and a charger "
                   "fault, each at %.0f s; and the charger alone, plugged in for %.0f s"
                   % (AT_S, MINUTES_S))


def scenario_bp():
    from vtrux_models import wire
    from vtrux_models.fidelity import loop as L
    frames = L.Loop(soc=50.0).run_by_frames(BP_S)
    times = {k: [t for t, i, _d in frames if i == k] for k in EV.BMS_IDS}
    # 1 us: in a pass the VCM's frame is on the bus before the BMS's of the same time
    return [EV.bms_timing(times, [t - 1e-6 for t, i, d in frames
                                  if i == wire.CMD_ID and d[0] == 1])], (
        "a charge at 50 %% SoC for %.0f s" % BP_S)


def scenario_bc():
    """Three plug-ins: one that ends with a slow pull, one with a quick pull and the
    handle back in, and one whose VCM asks for the charge 1 s after the BMS's wake."""
    from vtrux_models.fidelity import loop as L
    from vtrux_models.fidelity.parallel import pmap

    def quick(x):
        from vtrux_models.charger import PILOT_LOST_QUICK_S
        x.charger.unplug(x.t, PILOT_LOST_QUICK_S)

    def run(i):
        lp = L.Loop(soc=50.0, vcm_start_s=1.0 if i == 2 else BC_FLOW_S)
        if i == 0:
            lp.at(BC_PULL_S, _pull)
        if i == 1:
            lp.charge_control.restart_on_replug = True
            lp.at(BC_PULL_S, quick)
            lp.at(BC_REPLUG_S, lambda x: x.charger.replug(x.t))
        frames = lp.run((BC_PULL_S + 10.0, BC_S, 10.0)[i])
        return EV.bms_wakes(frames), EV.open_commands(frames)
    (a, n), (b, m), (early, _n) = pmap(run, 3)
    return [dict(EV.closing_figures(a + b), open=[n[0] + m[0], n[1] + m[1]],
                 early=EV.closing_figures(early)["chg12_s"])], (
        "two plug-ins at 50 %% SoC, the VCM's flow bit after %.1f s: a slow pull at "
        "%.0f s, and a quick one with the handle back in at %.0f s, where the VCM starts "
        "the session by itself"
        % (BC_FLOW_S, BC_PULL_S, BC_REPLUG_S))


def _numbers(text):
    return [float(x) for x in text.split()]


def _when(amps, vmin, v):
    """(Ah, minutes) from the first minute on until the weakest cell is at v; the
    voltages are the means of whole minutes."""
    ah = [0.0]
    for a in amps:
        ah.append(ah[-1] + a / 60.0)
    for k in range(1, len(vmin)):
        if vmin[k] >= v:
            f = max(0.0, (v - vmin[k - 1]) / (vmin[k] - vmin[k - 1]))
            at = k - 0.5 + f                    # the middle of a minute is its mean
            i = min(int(at), len(amps) - 1)
            return ah[i] + (ah[i + 1] - ah[i]) * (at - i), at
    return None


def knee(amps, vmin, steps):
    """The charge that took the weakest cell through each step, and the minutes it
    took: [(Ah, min) or None]. A step that began before the first minute is None."""
    out = []
    for lo, hi in zip(steps, steps[1:]):
        a = _when(amps, vmin, lo) if vmin[0] <= lo else None
        b = _when(amps, vmin, hi)
        out.append(None if None in (a, b) else
                   (round(b[0] - a[0], 4), round(b[1] - a[1], 1)))
    return out


def _voltage_to_charge(pack_module, v):
    lo, hi = 0.0, pack_module._OCV_X[-1]
    for _ in range(50):
        mid = (lo + hi) / 2.0
        lo, hi = (mid, hi) if pack_module.ocv(mid) < v else (lo, mid)
    return lo


def _replay(hold):
    """The hold's current in the pack model: one cell at the weakest one's voltage,
    the others at the highest one's -> the means of the weakest cell's voltage in
    each minute. The current goes on after the last minute as it was, until the cell
    is through the steps."""
    from vtrux_models import Clock
    from vtrux_models.pack import pack as PK
    amps, vmin = _numbers(hold["a"]), _numbers(hold["vmin"])
    p = PK.Pack(Clock(), soc_pct=100.0, imbalance_pct=0.0)
    ir = amps[0] * p.r_cell
    p.q = [_voltage_to_charge(PK, hold["vmax0"] - ir)] * PK.N_CELLS
    p.q[0] = _voltage_to_charge(PK, vmin[0] - ir)
    amps = amps + [amps[-1]] * len(amps)
    out = []
    for k, a in enumerate(amps):
        seen = []
        # the first mean is the start's: the truck's is that of the whole minute
        for _ in range(15 if k == 0 else 30):
            p.integrate(2.0, a)
            seen.append(p.vmin)
        out.append(sum(seen) / len(seen) if k else vmin[0])
    return amps, out


def scenario_pk(holds):
    from vtrux_models.fidelity.parallel import pmap
    from vtrux_models.fidelity.records import KNEE_V
    names = sorted(holds)
    got = pmap(lambda i: knee(*_replay(holds[names[i]]), KNEE_V), len(names))
    return [{"steps": list(KNEE_V), "model": dict(zip(names, got))}], (
        "the pack alone, with the truck's current in %d long holds, from the end of "
        "the taper" % len(names))


# --------------------------------------------------------------------------

def _all_in(v, rule, what, got, truth, tol, src):
    """Every one of got (at least one) in truth's min..max +/- tol."""
    lo, hi = min(truth), max(truth)
    bad = [x for x in got if not lo - tol - 1e-9 <= x <= hi + tol + 1e-9]
    v.need(rule, got and not bad, "%s %s s, band %s..%s (the %d %s %s..%s%s; "
           "provisional)" % (what, ", ".join("%s" % x for x in got) or "none",
                             round(lo - tol, 3), round(hi + tol, 3), len(truth), src,
                             lo, hi, " +/- %s" % tol if tol else ""))


def judge_er(rows, ref):
    v = _verdicts().Verdicts()
    s, row = ref["summary"]["VCM"], rows[0] if rows else None
    seen = {} if row is None else {**row["stayed"], **row["drop_s"]}
    if not v.premise("0" in seen and ("1" in seen or "0" in row["drop_s"]),
                     "the charger's dips were not in the run"):
        return v
    for rule, src, n in (("er_pull", "11", 2), ("er_fault", "3", 1)):
        got = row["drop_s"].get(src, [])
        _all_in(v, rule, "shutdownSource %s: the flow drop after the charger left "
                "state 12" % src, got if len(got) == n else [], s["drop_s"][src],
                FRAME_S, "endings'")
    for src in ("0", "1"):
        v.need("er_stays", src not in row["drop_s"], "shutdownSource %s: the flow "
               "stayed on in %d of %d dips (the captures: %d of %d)"
               % (src, len(row["stayed"].get(src, [])),
                  len(row["stayed"].get(src, [])) + len(row["drop_s"].get(src, [])), len(s["stayed"][src]),
                  len(s["stayed"][src]) + len(s["drop_s"].get(src, []))))
    for src in ("0", "14"):
        v.rec.append("shutdownSource %s in the captures: flow drops %s, back in state "
                     "12 with the flow on %s time(s) (not judged)"
                     % (src, s["drop_s"].get(src, "none"),
                        len(s["stayed"].get(src, []))))
    v.rec.append("shutdownSource 11 with no flow drop: back in state 12 after %s s, and "
                 "the charge went on (not judged)" % s["stayed"].get("11"))
    return v


def judge_ec(rows, ref):
    v = _verdicts().Verdicts()
    s, row = ref["summary"]["VCM"], rows[0] if rows else None
    if not v.premise(row is not None and row["period_s"] and row["pages"][0]
                     and row["top_soc"] >= EC_SOC + 0.1,
                     "a session did not charge, or had no evap flag"):
        return v
    _all_in(v, "ec_cutoff", "with the flag at 1: Low Power after the fine SoC's 80 %",
            row["cutoffs_s"] if len(row["cutoffs_s"]) == 1 and None not in
            row["cutoffs_s"] else [], s["cutoffs_s"], FRAME_S, "captures'")
    v.need("ec_flag_0", row["no_cutoff"] == 1, "with the flag at 0 no Low Power at "
           "80 %%: %s (the captures: %d of %d)"
           % (row["no_cutoff"] == 1, s["no_cutoff"], s["no_cutoff"]))
    v.need("ec_fine", row["pages"][1] == 0 and row["pages"][2] > 0,
           "page 09 is the whole part of the BMS's fine SoC in all but %d of %d pages, "
           "and of bcm_soc in all but %d (the captures: %d and %d of %d)"
           % (row["pages"][1], row["pages"][0], row["pages"][2], s["pages"][1],
              s["pages"][2], s["pages"][0]))
    _all_in(v, "ec_period", "0x649: the period", row["period_s"], s["period_s"],
            PERIOD_TOL_S, "medians of the captures, from")
    v.need("ec_flag", row["flag_of"] == [1, 0] and not row["blips"]
           and row["flags"] == [1, 1], "vcm_evap_active reads %s in the two sessions, "
           "and does not change (the captures: %d at 0 and %d at 1 throughout, but for "
           "%d single frames at 0)" % (row["flag_of"], s["flags"][0], s["flags"][1],
                                       len(s["blips"])))
    v.rec.append("bcm_soc read 80 %% %s s before the fine SoC did (the captures: %s)"
                 % (row["coarse_s"], s["coarse_s"]))
    return v


def judge_dp(rows, ref):
    v = _verdicts().Verdicts()
    s, row = ref["summary"]["CHG"], rows[0] if rows else None
    if not v.premise(row is not None and row["starts"][0] == 1
                     and set(row["changes"]) == set(s["changes"]),
                     "no start of a charge, or not both changes of mode"):
        return v
    v.need("dp_start", row["starts"] == [1, 1], "a start's dip out of state 12: %d of "
           "%d (the captures: %d of %d)" % (row["starts"][1], row["starts"][0],
                                            s["starts"][1], s["starts"][0]))
    # the one of 2.4 s (vtruxchargemegearevse) is not in the band
    usual = [x for x in s["start_dip"] if x[1] < 2.0]
    for i, what in enumerate(("comes after the first 12", "lasts")):
        _all_in(v, "dp_start_s", "it " + what, [x[i] for x in row["start_dip"]],
                [x[i] for x in usual], PAGE_JITTER_S, "captures'")
    for mode, (n, left) in sorted(row["changes"].items()):
        v.need("dp_change", n and left == n, "a change to %s: out of state 12 in %d of "
               "%d (the captures: %d of %d)" % (mode, left, n, s["changes"][mode][1],
                                                s["changes"][mode][0]))
    _all_in(v, "dp_change_s", "out of 12 after the command", row["change_after_s"],
            s["change_after_s"], FRAME_S, "captures'")
    _all_in(v, "dp_change_s", "and for", row["change_dip_s"], s["change_dip_s"],
            PAGE_JITTER_S, "captures'")
    want = {k: max(c, key=c.get) for k, c in s["sources"].items()}
    v.need("dp_source", all(set(row["sources"][k]) == {want[k]} for k in want),
           "their shutdownSources: %s (the captures: %s)" % (row["sources"], s["sources"]))
    return v


def judge_ce(rows, ref):
    v = _verdicts().Verdicts()
    s, row = ref["summary"]["CHG"], rows[0] if rows else None
    n = None if row is None else sum(row["pull_evse"].values())
    if not v.premise(n == 2 and row["fault_flow"], "a pull or the fault was not seen"):
        return v
    v.need("ce_flags", row["pull_evse"] == {"0": 2}, "a pull: evseConnected on the "
           "first page with source 11 and vehicleConnected 0: %s (the captures: %s)"
           % (row["pull_evse"], s["pull_evse"]))
    _all_in(v, "ce_off", "a pull: out of state 15 after", row["pull_off_s"],
            s["pull_off_s"], PAGE_JITTER_S, "captures'")
    v.need("ce_off_state", row["pull_off"] and set(row["pull_off"]) <= set(
        s["pull_off"]), "a pull: then [state, flow bit] %s (the captures: %s)"
        % (row["pull_off"], s["pull_off"]))
    v.need("ce_flow", row["fault_flow"] == s["fault_flow"], "a fault: the flow bit of "
           "its pages with source 3 reads %s (the captures: %s)"
           % (row["fault_flow"], s["fault_flow"]))
    for src, what in (("11", "a pull"), ("3", "a fault")):
        _all_in(v, "ce_14", "%s: source 14 after the STAND_BY" % what,
                row["source14_s"].get(src, []), s["source14_s"][src], FRAME_S,
                "endings'")
        v.need("ce_last", set(row["last"].get(src, ["none"])) <= set(s["last"][src]),
               "%s: source 14 comes with state %s (the captures: %s)"
               % (what, row["last"].get(src), s["last"][src]))
    for side, what in (("out", "a pull"), ("in", "a fault, the plug in")):
        _all_in(v, "ce_timer_0", "%s: the pilot timer's first 0 after the STAND_BY"
                % what, row["zero_s"][side], s["zero_s"][side], FRAME_S, "endings'")
    m = row["minute_s"]
    v.need("ce_minute", row["first_min"] == 0 and m is not None and all(
        s["minute_s"][0] - 1.0 <= x <= s["minute_s"][1] + 1.0 for x in m),
        "the timer starts at %s and steps every %s s (the captures' medians: %s s; its "
        "frame comes every 1.0 s)" % (row["first_min"], m, s["minute_s"]))
    v.rec.append("one more pull in the captures had the timer's 0 after %s s"
                 % s["zero_s"]["late"])
    return v


def judge_bp(rows, ref):
    v = _verdicts().Verdicts()
    s, row = ref["summary"]["BP"], rows[0] if rows else None
    if not v.premise(row is not None and row["age_ms"], "no charge in the run"):
        return v
    for k, (lo, mid, hi) in s["period_ms"].items():
        v.band("bp_period", "0x%s: the period (ms)" % k,
               row["period_ms"].get(k, [0, None])[1], lo - BP_TOL_MS, hi + BP_TOL_MS,
               "the %d captures' %s..%s, median %s, +/- %s"
               % (s["with_period"], lo, hi, mid, BP_TOL_MS))
    if row["period_ms"].get("410", [0, None])[1] is not None:
        lo, mid, hi = s["drift_ms_per_s"]
        v.band("bp_drift", "the age of the newest 0x410 at the VCM's page 01 goes down by "
               "(ms a second)", EV.bms_drift(row), lo - BP_DRIFT_TOL, hi + BP_DRIFT_TOL,
               "the %d captures' %s..%s, median %s, +/- %s"
               % (s["with_age"], lo, hi, mid, BP_DRIFT_TOL))
    v.need("bp_age", all(abs(a - b) <= BP_AGE_TOL_MS for a, b in
                         zip(row["age_ms"], s["age_ms"])),
           "that age is %s ms at the 1st, 25th, 50th, 75th and 99th percentile (the median "
           "capture's %s +/- %s; provisional)" % (row["age_ms"], s["age_ms"], BP_AGE_TOL_MS))
    v.rec.append("page 01 comes every %s ms (the captures: %s..%s) (not judged)"
                 % (row["page_ms"], s["page_ms"][0], s["page_ms"][2]))
    return v


def judge_bc(rows, ref):
    v = _verdicts().Verdicts()
    s, row = ref["summary"]["BC"], rows[0] if rows else None
    if not v.premise(row is not None and row["wakes"] == 4,
                     "the run does not have its 4 wakes of the BMS"):
        return v
    v.need("bc_fill", (row["fills"], row["fills_closed"]) == (row["wakes"], 0),
           "%d 0x430 with the fill value in %d wakes, %d of them with the contactors "
           "closed (the captures: %d in %d, %d)"
           % (row["fills"], row["wakes"], row["fills_closed"], s["fills"], s["wakes"],
              s["fills_closed"]))
    v.need("bc_order", row["orders"] == s["orders"],
           "0x440's states up to the closing: %s (the captures: %s)"
           % (row["orders"], s["orders"]))
    v.need("bc_pull", row["closed"] == 3 and len(row["stayed_s"]) == 1,
           "the contactors close at %d of 3 plug-ins, and stay open in %d of 1 boots "
           "after a slow pull (the captures: %d plug-ins, %d boots)"
           % (row["closed"], len(row["stayed_s"]), s["closed"], len(s["stayed_s"])))
    for rule, key, what in (
            ("bc_first", "first_s", "the first step of the closing after Ready"),
            ("bc_closed", "closed_s", "state 12 after the first 0x410"),
            ("bc_flag", "chgc_s", "bcm_chgc_stat after state 12")):
        _all_in(v, rule, what, row[key], s[key], FRAME_S, "captures'")
    v.need("bc_main2", row["main2"] == s["main2"] and row["chgc_epo"] == [0],
           "0x410: bcm_mainc_stat reads %s through a charge, and bcm_chgc_stat %s 0.1 s "
           "after EPO (the captures: %s, and 0 after %s..%s s in %d endings)"
           % (row["main2"], row["chgc_epo"], s["main2"], s["chgc_off_s"][0],
              s["chgc_off_s"][-1], len(s["chgc_off_s"])))
    v.need("bc_steps", len(row["steps_s"]) == len(s["steps_s"]) and all(
        abs(a - b) <= FRAME_S + 1e-9 for a, b in zip(row["steps_s"], s["steps_s"])),
           "the later steps %s s after the first (the captures' medians %s +/- %s; "
           "provisional)" % (row["steps_s"], s["steps_s"], FRAME_S))
    v.need("bc_open", row["open"][0] and not row["open"][1],
           "%d of the VCM's %d commands with the flow bit on come with the contactors not "
           "closed (the captures: %d of %d first ones)"
           % (row["open"][1], row["open"][0], s["cmd_open"], len(s["cmd_s"])))
    _all_in(v, "bc_cmd", "the VCM's flow bit after the first 0x410, the last one after a "
            "replug", row["cmd_s"] if len(row["cmd_s"]) == 3 else [], s["cmd_s"], FRAME_S,
            "captures'")
    v.rec.append("the charger in state 12 %s s after the closing, with the flow bit at "
                 "%.1f s; %s s with it at 1 s (the captures: %s..%s, the flow bit %s..%s s "
                 "after state 12) (not judged)"
                 % (row["chg12_s"], BC_FLOW_S, row["early"], s["chg12_s"][0],
                    s["chg12_s"][-1], s["flow_s"][0], s["flow_s"][-1]))
    return v


def judge_pk(rows, ref):
    v = _verdicts().Verdicts()
    holds, row = ref["summary"]["PK"]["holds"], rows[0] if rows else None
    if not v.premise(row is not None and holds and set(row["model"]) == set(holds),
                     "a hold was not replayed"):
        return v
    steps = row["steps"]
    truck = {n: knee(_numbers(h["a"]), _numbers(h["vmin"]), steps)
             for n, h in holds.items()}
    for i, (lo, hi) in enumerate(zip(steps, steps[1:])):
        had = {n: k[i] for n, k in truck.items() if k[i] is not None}
        if not v.premise(had, "no hold went from %s to %s V" % (lo, hi)):
            continue
        ahs = [x[0] for x in had.values()]
        for n in sorted(had):
            # half a count of the BMS's current over the step
            tol = PK_COUNT_A / 2 * had[n][1] / 60.0
            got = row["model"][n][i]
            v.band("pk_knee", "%s: the weakest cell from %s to %s V (Ah)" % (n, lo, hi),
                   None if got is None else got[0], round(min(ahs) - tol, 4),
                   round(max(ahs) + tol, 4), "the %d hold(s)' %s..%s, +/- half a count "
                   "of bcm_ibat" % (len(ahs), min(ahs), max(ahs)))
    return v
