#!/usr/bin/env python3
"""Spec 9's hold on the parts truck, judged over the phases of the load's
return (charge-interposer tester, 2026-12-29; the charge-interposer
reviewer's item of that day).

After the 12 V load comes back, the pack current goes above bcm_chg_max or
not by two phases that a scenario run does not choose:
  - when the load returns, inside the 300 ms between two page-01 frames;
  - how old the newest 0x410 is at a page 01. The BMS's period, 50.055 ms, is
    not a divisor of 300 ms, so this age goes through 0 to 50 ms in about 45 s
    (shared/models, bms.md).
evap-override-imbalanced-hold meets one pair of them per run, so its PASS
does not show that no pair goes over. This check runs the core (machine.py)
with the pinned models on a virtual clock, and moves both phases.

It is the emulated suite's check l-emulated/hold-phases, with --link-ms 0, in
build.slice (the charge-interposer reviewer, 2026-12-29). By itself:

    systemd-run --user --scope --slice=build.slice \\
        python3.13 -B charge-interposer/hold_phases.py [--jobs N] [--out FILE]

THE RUN. One charge as the scenario sets it (its own command lines, less the
load steps): the override, the release, the hold. SETTLE_S after the later of
the release and bcm_chg_max's 0 A, the load drops 266 -> 136 W. LOW_S later
the sweep starts. At each of --ages times, evenly spread over one cycle of
the age, it forks one child per offset (0 to 295 ms, every --offset-step-ms).
The child puts the load back to 266 W at that offset, runs AFTER_S more, and
reports. No bus, no wall clock: the result is the same at any load.

JUDGED as clause 1 of run_scenario's hold_follows_loads: each 0x410's
bcm_ibat against the newest 0x420's bcm_chg_max, by at most one count
(IBAT_COUNT_A, 0.025 A). A load's return exempts nothing.

THE CONTROL, in the same run, shows that the check can fail: the same sweep
at one age, with each 0x410 reaching the core CONTROL_DELAY_S late. It must
go over.

Exit 0: no case over, and the control over. 1: a case over. 2: the control
not over, or the charge never reached the settled hold.

--link-ms 20 carries the delivered current and the pack voltage every 20 ms,
as the simulators' physics link does (bus.py). The default, 0, is the truck's
cable: no delay.
"""

import argparse
import json
import logging
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import charger_sim as CS           # noqa: E402  (puts the pinned models on sys.path)
import machine as M                # noqa: E402
import protocol as P               # noqa: E402
import run_scenario as RS          # noqa: E402
import shared_pin                  # noqa: E402
import vehicle_sim as VS           # noqa: E402

from vtrux_models import Clock, Frame                   # noqa: E402
from vtrux_models.bms import bms as BMSM                # noqa: E402

SCENARIO = "evap-override-imbalanced-hold"
HIGH_W, LOW_W = 266.0, 136.0       # the scenario's load steps
SETTLE_S = 300.0
LOW_S = 300.0                      # the scenario: 300 s to 600 s
AFTER_S = 8.0                      # the walk back up takes about 2 s
PAGE01_S = 0.300
TICK_S = 0.010                     # interposer_sim's --tick-interval-ms
CONTROL_DELAY_S = 0.100
MAX_S = 9000.0                     # the charge's limit, simulated


def scenario_args():
    """(vehicle args, charger args) of the scenario, without its load steps
    and its handle pull: the check sets the steps itself."""
    sc = RS.BY_NAME[SCENARIO]
    v, skip = [], False
    for a in sc.vehicle:
        if skip:
            skip = False
        elif a == "--aux-step":
            skip = True
        else:
            v.append(a)
    return VS.parse_args(v), CS.build_parser().parse_args([])


class Loop(object):
    """The truck, the core and the charger on one virtual clock. Each step
    goes to the next frame, tick, link update or load step, so a frame's
    time is its own."""

    def __init__(self, link_s=0.0):
        vargs, cargs = scenario_args()
        self.clock = Clock()
        self.truck = VS.make_truck(vargs, self.clock)
        self.charger = CS.make_charger(cargs, self.clock)
        self.core = M.InterposerCore(M.Config(), 0)
        self.link_s = link_s
        self.next_link = 0.0
        self.next_tick = 0.0
        self.load = None                # (t, W): the next load step
        self.delay_410_s = 0.0          # the control's
        self.late = []                  # [(due, frame)]
        self.last_410 = None            # when the core got the newest 0x410
        self.chg_max = None
        self.sp = []                    # [(t, A)] page 01 sent to the charger
        self.ages = []                  # [(t, s)] the newest 0x410's age at each
        self.ibat = []                  # [(t, A, chg_max then)]
        self.true = []                  # [(t, A)] the pack's own current
        self.session = VS.SessionStart(self.truck)

    @property
    def t(self):
        return self.clock.now()

    def state(self):
        return M.STATE_NAMES[self.core.state]

    def _link(self):
        c, truck = self.charger, self.truck
        truck.pack.set_input("charger_current_a", c.delivered_current_a)
        truck.vcm.set_input("evse_wake", c.output("evse_wake"))
        c.set_input("pack_v", truck.pack.pack_v)

    def _route(self, outs):
        for side, arb, ext, data in outs:
            f = Frame(self.t, arb, bytes(data), ext, "bus")
            if side == M.TO_CHARGER:
                self.charger.ports["pt"].deliver(f)
                if arb == M.CMD_ID and data[0] == 0x01:
                    self.sp.append((self.t, P.dec_setpoint(bytes(data))[1]))
            else:
                self.truck.deliver(f)

    def _to_core(self, f):
        if f.arb_id == 0x410:
            self.last_410 = self.t
        elif f.arb_id == M.CMD_ID and f.data[0] == 0x01 \
                and self.last_410 is not None:
            self.ages.append((self.t, self.t - self.last_410))
        self._route(self.core.on_vehicle_frame(
            f.arb_id, f.ext, f.data, int(self.t * 1000.0)))

    def step(self):
        due = [self.truck.next_due(), self.charger.next_due(), self.next_tick,
               self.session.due]
        if self.link_s:
            due.append(self.next_link)
        if self.load is not None:
            due.append(self.load[0])
        due += [d for d, _f in self.late]
        due = min(d for d in due if d is not None)
        t = self.clock.advance(max(0.0, due - self.t) + 1e-7)
        if self.load is not None and t >= self.load[0]:
            self.truck.schedule.p12_w = self.load[1]
            self.load = None
        if not self.link_s:
            self._link()
        elif t >= self.next_link:
            self._link()
            self.next_link += self.link_s
        self.session.run(t)
        self.truck.step()
        self.charger.step()
        while self.late and t >= self.late[0][0]:
            self._to_core(self.late.pop(0)[1])
        self.truck.emit()
        for f in self.truck.drain():
            self.session.seen(f)
            if f.arb_id == 0x420:
                self.chg_max = P.decode(P.EPRI, 0x420, f.data)["bcm_chg_max"]
            elif f.arb_id == 0x410 and self.chg_max is not None:
                self.ibat.append((t, P.decode(P.EPRI, 0x410, f.data)[
                    "bcm_ibat"], self.chg_max))
                self.true.append((t, self.truck.pack.current_a))
            if f.arb_id == 0x410 and self.delay_410_s:
                self.late.append((t + self.delay_410_s, f))
            else:
                self._to_core(f)
        self.charger.emit()
        for f in self.charger.ports["pt"].drain():
            self._route(self.core.on_charger_frame(
                f.arb_id, f.ext, f.data, int(t * 1000.0)))
        if t >= self.next_tick:
            self._route(self.core.tick(int(t * 1000.0)))
            self.next_tick += TICK_S

    def run(self, until):
        while self.t < until:
            self.step()

    def forget(self):
        """Keep the last second of each series: the sweep reads no more."""
        for s in (self.sp, self.ages, self.ibat, self.true):
            s[:] = [r for r in s if r[0] >= self.t - 1.0]


def judge(ibat, since, until):
    """-> (the most bcm_ibat goes above bcm_chg_max in [since, until], the
    frames over it by more than IBAT_COUNT_A). ibat: [(t, A, chg_max)]."""
    ex = [a - cm for t, a, cm in ibat if since <= t <= until]
    if not ex:
        raise ValueError("no 0x410 in %.3f to %.3f s" % (since, until))
    return max(ex), sum(e > RS.IBAT_COUNT_A + 1e-6 for e in ex)


def one_case(lp, offset_s, delay_s):
    """In a child: the load back at `offset_s` from now -> its row."""
    lp.delay_410_s = delay_s
    back = lp.t + offset_s
    lp.load = (back, HIGH_W)
    lp.run(back + AFTER_S)
    if lp.state() != "HOLD":
        raise RuntimeError("the core left the hold: %s" % lp.state())
    excess, n = judge(lp.ibat, back, back + AFTER_S)
    first = next((t, a) for t, a in lp.ages if t >= back)
    return {"t": round(back, 4), "offset_ms": round(offset_s * 1000.0, 1),
            "age_ms": round(first[1] * 1000.0, 1),
            "to_page01_ms": round((first[0] - back) * 1000.0, 1),
            "excess_a": round(excess, 3), "over": n,
            "true_a": round(max(a for t, a in lp.true if t >= back), 4),
            "chg_max": max(cm for t, _a, cm in lp.ibat if t >= back)}


def fork_cases(lp, offsets, delay_s, jobs):
    """one_case() for each offset, each in a child of this process, which
    holds the charge so far. A child that fails stops the check."""
    rows, todo, live = [], list(offsets), {}
    while todo or live:
        while todo and len(live) < jobs:
            off = todo.pop(0)
            r, w = os.pipe()
            sys.stdout.flush()
            pid = os.fork()
            if pid == 0:
                code = 1
                try:
                    os.close(r)
                    text = json.dumps(one_case(lp, off, delay_s))
                    os.write(w, text.encode())
                    code = 0
                except Exception as e:                  # noqa: BLE001
                    sys.stderr.write("offset %.3f s: %s: %s\n"
                                     % (off, type(e).__name__, e))
                finally:
                    os._exit(code)
            os.close(w)
            live[pid] = r
        pid, status = os.wait()
        with os.fdopen(live.pop(pid)) as f:
            text = f.read()
        if status or not text:
            raise RuntimeError("a case failed (wait status %d)" % status)
        rows.append(json.loads(text))
    return sorted(rows, key=lambda x: x["offset_ms"])


def to_settled_hold(lp, say):
    """Charge to the hold and drop the load -> None, or why it did not."""
    t0 = None
    while lp.t < MAX_S:
        lp.run(lp.t + 1.0)
        lp.forget()
        if lp.state() == "SAFE":
            return "a trip at t=%.0f s: %s" % (lp.t, lp.core.trip_reason)
        if lp.state() == "HOLD" and lp.chg_max is not None \
                and lp.chg_max <= 0.0:
            t0 = lp.t
            break
    if t0 is None:
        return "no hold with bcm_chg_max at 0 A by t=%.0f s (%s, %s A)" % (
            lp.t, lp.state(), lp.chg_max)
    say("in the hold with bcm_chg_max 0 A at t=%.0f s" % t0)
    lp.run(t0 + SETTLE_S)
    say("settled: setpoint %.2f A, bcm_ibat %.3f A" % (lp.sp[-1][1],
                                                       lp.ibat[-1][1]))
    lp.load = (lp.t, LOW_W)
    lp.run(lp.t + LOW_S)
    say("%.0f s after the drop to %.0f W: setpoint %.2f A, bcm_ibat %.3f A"
        % (LOW_S, LOW_W, lp.sp[-1][1], lp.ibat[-1][1]))
    return None


def report(rows, say):
    """One line per age, then the worst -> the number of cases over."""
    for age in sorted(set(r["sweep"] for r in rows)):
        rs = [r for r in rows if r["sweep"] == age]
        over = [r for r in rs if r["over"]]
        say("  0x410 %4.1f-%4.1f ms old at the page 01 after the return: %d "
            "of %d offsets over, the most %+.3f A (offset %.0f ms, %.0f ms "
            "before that page 01)"
            % ((min(r["age_ms"] for r in rs), max(r["age_ms"] for r in rs),
                len(over), len(rs))
               + max((r["excess_a"], r["offset_ms"], r["to_page01_ms"])
                     for r in rs)))
    return sum(bool(r["over"]) for r in rows)


def main(argv=None):
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ages", type=int, default=10)
    ap.add_argument("--offset-step-ms", type=float, default=5.0)
    ap.add_argument("--link-ms", type=float, default=0.0)
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--out", help="write every case here, as JSON")
    args = ap.parse_args(argv)
    logging.disable(logging.CRITICAL)

    def say(s):
        print(s, flush=True)
    say("hold_phases: machine.py with shared/models %s; the link every %g ms "
        "(0: no delay)" % (shared_pin.read("shared/models")["tag"],
                           args.link_ms))
    lp = Loop(link_s=args.link_ms / 1000.0)
    why = to_settled_hold(lp, say)
    if why:
        say("hold_phases: NOT JUDGED: " + why)
        return 2
    n = int(round(PAGE01_S * 1000.0 / args.offset_step_ms))
    offsets = [k * args.offset_step_ms / 1000.0 for k in range(n)]
    # one cycle of the age: the time in which the BMS's frames slip one whole
    # period against the VCM's 50 ms slots
    slip = abs(BMSM.FRAME_PERIOD_S - 0.050) / BMSM.FRAME_PERIOD_S
    cycle = BMSM.FRAME_PERIOD_S / slip if slip > 1e-9 else 0.0
    say("the age's cycle: %.1f s" % cycle)
    control = fork_cases(lp, offsets, CONTROL_DELAY_S, args.jobs)
    for r in control:
        r["sweep"] = 0
    t0, rows = lp.t, []
    for k in range(args.ages):
        lp.run(t0 + k * cycle / args.ages)
        lp.forget()
        for r in fork_cases(lp, offsets, 0.0, args.jobs):
            r["sweep"] = k
            rows.append(r)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump({"cases": rows, "control": control}, f, indent=1)
    say("the control, each 0x410 %.0f ms late:" % (CONTROL_DELAY_S * 1000.0))
    n_control = report(control, say)
    say("the product:")
    n_over = report(rows, say)
    say("the pack's own current above 0 A, at the most: %+.4f A; bcm_chg_max "
        "%g A" % (max(r["true_a"] for r in rows),
                  max(r["chg_max"] for r in rows)))
    if not n_control:
        say("hold_phases: NOT JUDGED: the control did not go over")
        return 2
    # bench_suite's script_judge takes a FAIL line, or the RESULT line of a PASS
    say("%s: %d of %d cases more than %.3f A above bcm_chg_max, "
        "the most %+.3f A" % ("FAIL hold_phases" if n_over else
                              "RESULT: hold_phases PASS", n_over, len(rows),
                              RS.IBAT_COUNT_A,
                              max(r["excess_a"] for r in rows)))
    return 1 if n_over else 0


if __name__ == "__main__":
    sys.exit(main())
