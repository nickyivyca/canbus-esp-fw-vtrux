"""The chain runner's bench supply calls (DEVICES-SPEC K8, K8a, K9), through
the client library of this shared/bench (vtrux_bench.supply.client).

A suite names its supply plan in Suite.supply (model.SupplyPlan, or a
callable settings -> SupplyPlan); the machine's settings name the service:

    "supply": {"socket": "/run/vtrux-supply/supply.sock"}

A run that needs the bench is refused before its take when one of the two
is there without the other (resolve()): K8 says a run never assumes the
output's state, so a suite with no plan on a bench with a supply cannot
run, and a plan with no service named cannot be carried out. The key is in
each project's own machine settings file; a runner from before this module
ignores it (it reads only the keys it knows).

Where the engine calls RunSupply (engine.py):
  start    after the take and canmain's bring-down, before the start hooks:
           power_up(volts, amps), or in an off run the output off, read
           back. A failure stops the bench before the hooks.
  entry    before each bench check (Check.supply): "keep" reads the output
           back on at the setpoint in force; "cycle" or an own setpoint
           cycles (the engine then identifies the boards again); the next
           "keep" after an own setpoint cycles back to the run's setpoint
           ("restored"). A "keep" that finds the output not in force makes
           that check NOT-RUN, cycles, and the engine identifies the boards
           again. In an off run each entry reads the output back off; found
           on, the check is NOT-RUN and the output goes off. A recovery that
           fails stops the bench. A group's first check that runs gets its
           entry before the group's image identify (K8: the output on, read
           back, before any board is identified); the other checks get it
           in the group's order, after the gates before each one.
  after    after each bench check that ran, whatever its verdict (a timeout
           or a crash too): a "cycles" check (it turned the output off and
           on itself, DEVICES-SPEC K8's bullet of 2026-11-30) marks the run
           "dirty". The next entry then cycles at the run's setpoint and
           returns "cycled", so the engine identifies the boards again, and
           clears the mark. A "cycle" or own-setpoint entry clears it too.
  powered  while dirty, before a group's identify after its checks (it
           reads the boards, so they need power, a cut left off by a
           timeout too): the output read back at the setpoint in force, and
           cycled at the run's setpoint only if it is not. The mark stays,
           so the next entry still cycles and identifies. The end pass
           follows the last group's identify, so it finds the boards
           powered. A failure stops the bench.
  resume   after a resume's take and canmain check, before its start hooks:
           client.resume_check against the setpoint in force (an off run:
           read back off, turned off if on). A failure stops the run.
  end      after the end pass and the end hooks, before the release: the
           output off, read back (an off run: read back off). A failure is
           a "SUPPLY NOT OFF: <text>" line opening the record, index.txt and
           board_state.txt. Not after a lost lock (K8a acts).
  journal  at the end, even after a lost lock: the holder's journal copied
           into <run>/supply/journal.jsonl (K9).

A check of a bench group gets VTRUX_SUPPLY (JSON: socket, role, the
runner's pid, the plan in force, refusal_file), so its own steps (a
brownout's setpoint steps) go through client.step(); it passes K7 as the
runner's child. from_env() gives it the client. A refusal inside the check
is the check's to report: report_refusal() writes refusal_file, and the
runner then records each of the check's results NOT-RUN with the refusal's
text (check_refusal()).

AN OFF RUN'S CHECKS (DEVICES-SPEC K8: the off-run bullet of 2026-11-30 and
the case-on bullet of 2026-12-05; the charge-interposer reviewer's
acceptance of the design, 2026-12-06):
  end_read  after each bench check's judge, before its results are
           recorded, whatever its verdict: the output read back off. Found
           on, it is turned off and read back, and the check cannot PASS:
           the engine makes each PASS result ERROR and adds an ERROR result
           "supply-end" (a FAIL stays FAIL). A read or an off that fails
           stops the bench. Until 2026-12-06 the runner had no read at an
           off-run check's end, though K8's off-run bullet asked for one.
  CaseOn   a check whose Check.supply is model.CaseOn(volts, amps) may turn
           the output on itself: VTRUX_SUPPLY's plan carries its setpoint
           and "case_on": true, and it calls client.power_up() and, before
           it ends, client.output(False). At the run's start each CaseOn's
           setpoint is checked against the service's absolute limits (K3,
           from hello); one above them stops the bench before the start
           hooks.
  identify after every CaseOn check, and after any check whose end read
           found the output on, the next entry returns "identify" and the
           engine identifies the boards again before that check.

RULES: each is switched off by a mutant in tests/test_run_supply.py, which
must then fail.
"""

import json
import os

from ..supply import client as SC
from .model import CaseOn, SupplyPlan, SuiteError, plan_problems
from .record import stamp

SETTING = "supply"
ENV = "VTRUX_SUPPLY"
REFUSAL_FILE = "supply_refused.json"
CALL_ERRORS = (SC.Refused, SC.NotSettled, SC.NotInForce, OSError, ValueError)

RULES = {k: True for k in (
    "need_plan", "need_setting", "settings_keys", "start", "start_off",
    "start_stops", "entry_cycle", "entry_own", "restore", "mismatch",
    "entry_stops", "entry_first", "off_entry", "resume", "resume_stops", "end_off",
    "end_line", "lost_skip", "journal", "check_env", "check_refusal",
    "hello_masked", "cycles_after", "dirty_entry", "dirty_group",
    # the off run's checks (2026-12-06)
    "off_end", "end_not_pass", "end_stops", "case_on_env", "case_on_limits",
    "off_identify",
    # index.txt names the CaseOn checks that turned the output on (2026-12-08)
    "case_on_named")}


def config(settings):
    """The machine settings' supply setting, {"socket": path}, or None.
    Refused (SuiteError) if it is there and not that shape."""
    s = settings.get(SETTING)
    if s is None:
        return None
    if not isinstance(s, dict):
        raise SuiteError("settings %s must be an object, not %r" % (SETTING, s))
    extra = sorted(set(s) - {"socket"})
    if extra and RULES["settings_keys"]:
        raise SuiteError("settings %s has unknown keys %s" % (SETTING,
                                                              ", ".join(extra)))
    if not isinstance(s.get("socket"), str) or not s.get("socket"):
        raise SuiteError("settings %s.socket must name the supply service's "
                         "socket" % SETTING)
    return {"socket": s["socket"]}


def resolve(suite, settings):
    """(setting, plan) for a run that needs the bench, or (None, None) when
    neither the settings nor the suite name a supply. Refused (SuiteError)
    before the take when one is there without the other, or the plan is
    not one this suite can run."""
    cfg = config(settings)
    if suite.supply is None:
        if cfg is not None and RULES["need_plan"]:
            raise SuiteError(
                "the settings name a bench supply (%s), and suite %s has no "
                "Suite.supply: a run never assumes the output's state "
                "(DEVICES-SPEC K8)" % (SETTING, suite.name))
        return None, None
    if cfg is None:
        if RULES["need_setting"]:
            raise SuiteError(
                "suite %s has a Suite.supply, and the settings name no bench "
                "supply (%s: {\"socket\": ...})" % (suite.name, SETTING))
        return None, None
    plan = suite.supply
    if not isinstance(plan, SupplyPlan):
        plan = plan(settings)
    errs = plan_problems(suite, plan)
    if errs:
        raise SuiteError("suite %s's supply plan is not runnable:\n  %s"
                         % (suite.name, "\n  ".join(errs)))
    return cfg, plan


def plan_dict(plan):
    return {"off": plan.off, "volts": plan.volts, "amps": plan.amps}


def _reading(r):
    """The parts of a read or a write's reply the record keeps."""
    if not isinstance(r, dict):
        return r
    keep = ("on", "volts_set", "amps_set", "volts_out", "amps_out", "status",
            "supply", "read_back")
    out = {k: r[k] for k in keep if k in r}
    if r.get("fault"):
        out["fault"] = r["fault"].get("reason") if isinstance(
            r["fault"], dict) else r["fault"]
    return out


def _err(e):
    kind = getattr(e, "kind", None) or type(e).__name__
    return "%s: %s" % (kind, e)


class RunSupply:
    """One run's supply calls and their record."""

    def __init__(self, cfg, plan, role, pid, rec=None, out=print):
        self.cfg, self.plan, self.role, self.pid = cfg, plan, role, pid
        self.client = SC.Supply(role, pid, socket_path=cfg["socket"])
        self.rec, self.out = rec, out
        self.in_force = plan          # the setpoint the output should be at
        self.own = False              # the last check cycled to its own
        self.dirty = None             # the "cycles" check that marked it
        self.calls = []
        self.hello = None
        self.end_line = None
        self.journal = None
        # an off run: which checks turned the output on (index.txt's line)
        self._journal_at = {}         # CaseOn check -> journal offset at entry
        self.turned_on_by = []        # CaseOn checks with an OUT1 of their own
        self.turned_on_unknown = []   # CaseOn checks whose journal was not read
        self.found_on = []            # checks whose end read found it on

    # ---- the calls --------------------------------------------------------
    def _call(self, at, what, fn):
        """(ok, reply or error text); each call is recorded."""
        e = {"t": stamp(), "at": at, "what": what}
        try:
            r = fn()
            e.update(ok=True, reading=_reading(r))
            ok, val = True, r
        except CALL_ERRORS as ex:
            e.update(ok=False, error=_err(ex))
            ok, val = False, _err(ex)
        self._log(e)
        return ok, val

    def _log(self, e):
        """Into the record's calls, and the run's progress as a "supply"
        event (whose own time is the event's)."""
        self.calls.append(e)
        if self.rec is not None:
            self.rec.event("supply", **{k: v for k, v in e.items() if k != "t"})

    def _power_up(self, at, plan):
        return self._call(at, "power_up %s" % plan.text(),
                          lambda: self.client.power_up(plan.volts, plan.amps))

    def _off(self, at):
        ok, r = self._call(at, "output off", lambda: self.client.output(False))
        if ok and (r.get("read_back") or {}).get("on") is not False:
            return False, "the output did not read back off: %r" % (r,)
        return ok, r

    def start(self):
        """At the run's start. None, or the text the bench stops with."""
        ok, h = self._call("start", "hello", self.client.hello)
        if not ok:
            return "supply at the run's start: %s" % h
        self.hello = ({k: h.get(k) for k in ("protocol", "absolute",
                                             "settle_tolerance_v", "supply")}
                      if RULES["hello_masked"] else dict(h))
        if not RULES["start"]:
            return None
        if self.plan.off and RULES["start_off"]:
            ok, r = self._off("start")
        else:
            ok, r = self._power_up("start", self.plan)
        return None if ok else "supply at the run's start: %s" % r

    def case_on_limits(self, checks):
        """At the run's start, after start(): None, or the text the bench
        stops with when a CaseOn's setpoint is above the service's
        absolute limits (K3, from hello). checks: [(name, model.Check)]."""
        if not self.plan.off or not RULES["case_on_limits"]:
            return None
        ab = (self.hello or {}).get("absolute") or {}
        over = []
        for name, c in checks:
            s = getattr(c, "supply", "keep")
            if not isinstance(s, CaseOn):
                continue
            if not isinstance(ab.get("volts"), (int, float)) or \
                    not isinstance(ab.get("amps"), (int, float)):
                return "supply at the run's start: the service gave no " \
                    "absolute limits (K3) to check %s against" % name
            if s.volts > ab["volts"] or s.amps > ab["amps"]:
                over.append("%s (%s)" % (name, s.text()))
        if over:
            return "supply at the run's start: CaseOn above the service's " \
                "absolute limits %.2f V, %.3f A (K3): %s" % (
                    ab["volts"], ab["amps"], ", ".join(over))
        return None

    def entry(self, check, name):
        """Before a bench check (a model.Check, named name): (kind, text).
        kind is "ok", "cycled", "restored" (the engine identifies the boards
        again), "identify" (an off run, after a CaseOn check or an end read
        that found the output on: the engine identifies the boards again),
        "not-run" (that check is NOT-RUN with text; outside an off run the
        boards are identified again) or "stop" (the bench stops with
        text)."""
        at = "entry %s" % name
        if self.plan.off:
            if not RULES["off_entry"]:
                return "ok", ""
            ok, r = self._call(at, "read", self.client.live_read)
            if not ok:
                return "stop", "supply at %s: %s" % (at, r)
            if not r.get("on"):
                if isinstance(getattr(check, "supply", "keep"), CaseOn):
                    # where its own writes start in the holder's journal
                    self._journal_at[name] = self._journal_size()
                if self.dirty and RULES["off_identify"]:
                    by, self.dirty = self.dirty, None
                    return "identify", "after %s" % by
                return "ok", ""
            ok2, r2 = self._off(at)
            if not ok2:
                return "stop", "supply at %s: on in an off run, and the off " \
                    "failed: %s" % (at, r2)
            return "not-run", ("supply on at entry in an off run (%s); turned "
                               "off and read back" % json.dumps(_reading(r),
                                                                sort_keys=True))
        want = getattr(check, "supply", "keep")
        if isinstance(want, SupplyPlan) and RULES["entry_own"]:
            ok, r = self._power_up(at, want)
            if not ok:
                return "stop", "supply at %s: %s" % (at, r)
            self.own, self.in_force, self.dirty = True, want, None
            return "cycled", "cycled to its own setpoint %s" % want.text()
        if want == "cycle" and RULES["entry_cycle"]:
            ok, r = self._power_up(at, self.plan)
            if not ok:
                return "stop", "supply at %s: %s" % (at, r)
            self.own, self.in_force, self.dirty = False, self.plan, None
            return "cycled", "cycled at %s" % self.plan.text()
        if self.dirty and RULES["dirty_entry"]:
            by = self.dirty
            ok, r = self._power_up(at, self.plan)
            if not ok:
                return "stop", "supply at %s: after %s turned the output off " \
                    "and on, the cycle failed: %s" % (at, by, r)
            self.own, self.in_force, self.dirty = False, self.plan, None
            return "cycled", "cycled at %s: %s turned the output off and on " \
                "itself" % (self.plan.text(), by)
        if self.own and RULES["restore"]:
            ok, r = self._power_up(at, self.plan)
            if not ok:
                return "stop", "supply at %s: %s" % (at, r)
            self.own, self.in_force = False, self.plan
            return "restored", "restored to the run's setpoint %s" % \
                self.plan.text()
        p = self.in_force
        ok, r = self._call(at, "case_entry %s" % p.text(),
                           lambda: self.client.case_entry(p.volts, p.amps))
        if ok:
            return "ok", ""
        if not r.startswith("NotInForce") or not RULES["mismatch"]:
            if r.startswith("NotInForce"):
                return "ok", ""
            return "stop", "supply at %s: %s" % (at, r)
        ok2, r2 = self._power_up(at, self.plan)
        if not ok2:
            return "stop", "supply at %s: not in force (%s), and the cycle " \
                "failed: %s" % (at, r, r2)
        self.own, self.in_force = False, self.plan
        return "not-run", "supply not in force at entry (%s); cycled to %s" \
            % (r, self.plan.text())

    def end_read(self, check, name):
        """After a bench check's judge, before its results are recorded,
        whatever its verdict (a model.Check, named name): (kind, text).
        Outside an off run always ("ok", ""). In an off run the output is
        read back off: "ok"; found on, turned off and read back: "on" (the
        check cannot PASS); a read or an off that fails: "stop". A CaseOn
        check, and any check that left the output on, marks the run, so
        the next entry returns "identify"."""
        if not self.plan.off or not RULES["off_end"]:
            return "ok", ""
        at = "end %s" % name
        if isinstance(getattr(check, "supply", "keep"), CaseOn):
            self._mark(name)
            self._case_on_done(name)
        ok, r = self._call(at, "read", self.client.live_read)
        if not ok:
            self._mark(name)
            return "stop", "supply at %s: %s" % (at, r)
        if not r.get("on"):
            return "ok", ""
        self._mark(name)
        self.found_on.append(name)
        seen = json.dumps(_reading(r), sort_keys=True)
        ok2, r2 = self._off(at)
        if not ok2:
            return "stop", "supply at %s: on at the check's end in an off run " \
                "(%s), and the off failed: %s" % (at, seen, r2)
        return "on", ("supply on at the check's end in an off run (%s); "
                      "turned off and read back (DEVICES-SPEC K8)" % seen)

    def _journal_size(self):
        """The holder's journal's size now (bytes), or None if unreadable."""
        try:
            path = self.client.journal_path()
            return os.path.getsize(path) if path else None
        except CALL_ERRORS:
            return None

    def _case_on_done(self, name):
        """At a CaseOn check's end in an off run: did it turn the output on?
        An OUT1 command in the holder's journal since its entry names it in
        turned_on_by; a journal that cannot be read, in turned_on_unknown
        (index.txt's SUPPLY line, the charge-interposer reviewer's Q3,
        2026-12-08)."""
        if not RULES["case_on_named"]:
            return
        start = self._journal_at.pop(name, None)
        try:
            path = self.client.journal_path()
            if start is None or not path:
                raise OSError("no journal offset or path")
            with open(path, "rb") as f:
                f.seek(start)
                lines = f.read().splitlines()
        except CALL_ERRORS:
            self.turned_on_unknown.append(name)
            return
        for ln in lines:
            try:
                e = json.loads(ln)
            except ValueError:
                continue
            if isinstance(e, dict) and e.get("kind") == "command" and \
                    e.get("command") == "OUT1":
                self.turned_on_by.append(name)
                return

    def _mark(self, name):
        self.dirty = name
        if self.rec is not None:
            self.rec.event("supply-dirty", check=name)

    def after(self, check, name):
        """After a bench check that ran (a model.Check, named name),
        whatever its verdict: a "cycles" check marks the run dirty."""
        if getattr(check, "supply", "keep") == "cycles" and \
                RULES["cycles_after"]:
            self.dirty = name
            if self.rec is not None:
                self.rec.event("supply-dirty", check=name)

    def powered(self, at):
        """While dirty, before a group's identify after its checks: None,
        or the error text. The output is read back at the setpoint in
        force, and cycled at the run's setpoint only if it is not. The mark
        stays."""
        if not self.dirty or self.plan.off or not RULES["dirty_group"]:
            return None
        p = self.in_force
        ok, r = self._call(at, "case_entry %s" % p.text(),
                           lambda: self.client.case_entry(p.volts, p.amps))
        if ok:
            return None
        if not r.startswith("NotInForce"):
            return "supply at %s: %s" % (at, r)
        ok2, r2 = self._power_up(at, self.plan)
        if not ok2:
            return "supply at %s: not in force (%s) after %s, and the cycle " \
                "failed: %s" % (at, r, self.dirty, r2)
        self.own, self.in_force = False, self.plan
        return None

    def resume(self):
        """After a resume's take: (stop text or None, status text)."""
        if not RULES["resume"]:
            return None, "supply: not checked"
        if self.plan.off:
            ok, r = self._call("resume", "read", self.client.live_read)
            if not ok:
                return "supply at the resume: %s" % r, "SUPPLY: %s" % r
            if not r.get("on"):
                return None, "supply: off, as the run keeps it"
            ok2, r2 = self._off("resume")
            if not ok2:
                return ("supply at the resume: on in an off run, and the off "
                        "failed: %s" % r2), "SUPPLY: %s" % r2
            return None, "supply: on in an off run; turned off and read back"
        p = self.in_force
        ok, r = self._call("resume", "resume_check %s" % p.text(),
                           lambda: self.client.resume_check(p.volts, p.amps))
        if not ok:
            return "supply at the resume: %s" % r, "SUPPLY: %s" % r
        how = r[0]
        return None, "supply: %s at %s" % (how, p.text())

    def end(self):
        """At the run's end: None, or the SUPPLY NOT OFF line."""
        if not RULES["end_off"]:
            return None
        if self.plan.off:
            ok, r = self._call("end", "read", self.client.live_read)
            if ok and not r.get("on"):
                return None
            if ok:
                ok, r = self._off("end")
        else:
            ok, r = self._off("end")
        if ok:
            return None
        if RULES["end_line"]:
            self.end_line = "SUPPLY NOT OFF: %s" % r
            self.out(self.end_line)
        return self.end_line

    def copy_journal(self, run_dir):
        """K9: the holder's journal into <run>/supply/journal.jsonl."""
        if not RULES["journal"]:
            return None
        dest_dir = os.path.join(run_dir, "supply")
        dest = os.path.join(dest_dir, "journal.jsonl")
        e = {"t": stamp(), "at": "journal", "what": "copy_journal"}
        try:
            path = self.client.journal_path()
            if path is None or not os.path.exists(path):
                raise OSError("no journal for this holder (%r)" % (path,))
            os.makedirs(dest_dir, exist_ok=True)
            n = self.client.copy_journal(dest, 0, path)
            self.journal = {"source": path, "copy": "supply/journal.jsonl",
                            "bytes": n}
            e.update(ok=True, reading=self.journal)
        except CALL_ERRORS as ex:
            self.journal = {"error": _err(ex)}
            e.update(ok=False, error=_err(ex))
        self._log(e)
        return self.journal

    # ---- a check's own steps ------------------------------------------------
    def env(self, outdir, check=None):
        """VTRUX_SUPPLY for a check of a bench group. A CaseOn check of an
        off run gets its own setpoint as the plan, with "case_on": true."""
        if not RULES["check_env"]:
            return None
        plan = plan_dict(self.in_force)
        s = getattr(check, "supply", "keep")
        if self.plan.off and isinstance(s, CaseOn) and RULES["case_on_env"]:
            plan = {"off": False, "volts": s.volts, "amps": s.amps,
                    "case_on": True}
        return json.dumps({"socket": self.cfg["socket"], "role": self.role,
                           "pid": self.pid, "plan": plan,
                           "refusal_file": os.path.join(outdir, REFUSAL_FILE)},
                          sort_keys=True)

    def record(self):
        return {"plan": plan_dict(self.plan), "mode": "off" if self.plan.off
                else "on", "text": self.plan.text(), "hello": self.hello,
                "calls": self.calls, "end_line": self.end_line,
                "journal": self.journal, "turned_on_by": self.turned_on_by,
                "turned_on_unknown": self.turned_on_unknown,
                "found_on_at_end": self.found_on}


def check_refusal(outdir):
    """The refusal a check reported with report_refusal(), as text, or None."""
    if not RULES["check_refusal"]:
        return None
    p = os.path.join(outdir, REFUSAL_FILE)
    if not os.path.exists(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        return "%s: %s" % (d.get("kind"), d.get("text"))
    except (OSError, ValueError) as e:
        return "unreadable %s: %s" % (REFUSAL_FILE, e)


def from_env(environ=None):
    """In a check's process: (client, info) from VTRUX_SUPPLY."""
    info = json.loads((environ or os.environ)[ENV])
    return SC.Supply(info["role"], int(info["pid"]),
                     socket_path=info["socket"]), info


def report_refusal(exc, environ=None):
    """In a check's process: record the supply's refusal of the check's own
    step, so the runner makes the check's results NOT-RUN with it."""
    info = json.loads((environ or os.environ)[ENV])
    with open(info["refusal_file"], "w", encoding="utf-8") as f:
        json.dump({"kind": getattr(exc, "kind", None) or type(exc).__name__,
                   "text": str(exc)}, f)
    print("SUPPLY REFUSED: %s" % _err(exc), flush=True)
