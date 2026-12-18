"""Tests regress.check_state_events offline (tester, 2026-10-08).

The 83 % replay case (spec 9, user 2026-10-08) asserts two transitions in
order and in time: TERMINATED on the charger's plug-out report at 57.9 s,
PASSTHROUGH on the STAND_BY at 59 s. This proves the check passes the events
the replay produced on 2026-10-08 and fails each way it should -- an event
missing, out of its window, out of order, or with the wrong state -- without
the multi-GB capture.

regress.py resolves REVERSE_IT_DIR at import, so a throwaway reverse-it
root is built for it and removed.

regress.case_files (the charge-interposer reviewer's batch 2026-12-17 (1),
the captures' move to CANLogs/VtruxLogs): a pinned case reads exactly its
pinned files, each by paths.locate_log (CANLogs by base name, else the old
logs/ folder), never a glob in the flat folder; a missing one is named;
prepare filters each where it was found and gives the sha256 of that same
read, by name under logs/, and refuses one that is not its pin (capture_
filter, 2026-12-18); a case with no pin globs the
old folder as before; and every real case's pinned names match its
patterns, each pattern at least one.

Run:  python charge-interposer/regress_offline_test.py
      python charge-interposer/regress_offline_test.py --can-fail
        runs this test with each mutant of regress.py in MUTANTS (its text
        run in the real module's namespace through REGRESS_UNDER_TEST); each
        must make it fail, and the unmutated text must pass.
"""

import fnmatch
import hashlib
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import scratch_dir                                        # noqa: E402

failures = 0


def check(cond, what):
    global failures
    print(("  ok  " if cond else "FAIL  ") + what)
    if not cond:
        failures += 1


# The replay of vtrux_partstruck_chargeagain3 at a9c139b (madhouse-debian,
# 2026-10-08), as (t_ms, state, text).
REAL = [
    (200, "PASSTHROUGH", "VCU mode 0, session over"),
    (9100, "MONITOR", "charge established (charger in state 12, contactors "
                      "closed, ibat -1.6 A)"),
    (12400, "MONITOR", "LOW_POWER seen at soc=83.0% -- waiting out the arm "
                       "delay (3.2 s into the charge)"),
    (57900, "TERMINATED", "charger reports the plug out (vehicleConnected "
                          "1 -> 0): transparent"),
    (59100, "PASSTHROUGH", "VCU mode 2, session over"),
]


def path_cases(RG):
    """regress.check_state_path (2026-10-09, partstruck P1): the whole path
    from core.state, exactly, each transition in its window."""
    want = RG.BY_NAME["partstruck"].expect["state_path"]
    real = [(0, "PASSTHROUGH"), (27870, "MONITOR"),
            (6582624, "TERMINATED"), (34217348, "PASSTHROUGH")]
    ok, why = RG.check_state_path(real, want)
    check(ok, "the decoded partstruck path passes -> %s" % why)

    def bad(states, what):
        ok, why = RG.check_state_path(states, want)
        check(not ok, "%s fails -> %s" % (what, why))

    bad(real[:2] + [(3000000, "SAFE"), (3000100, "MONITOR")] + real[2:],
        "a SAFE and back inside the MONITOR stretch (unlogged)")
    bad(real[:2] + [(6582624, "OVERRIDE")] + real[2:],
        "an OVERRIDE before the TERMINATED")
    bad([x for x in real if x[1] != "TERMINATED"],
        "TERMINATED missing")
    bad(real[:2] + [(6584000, "TERMINATED")] + real[3:],
        "TERMINATED at 6584.0 s, outside its window")
    bad(real[:3] + [(34219000, "PASSTHROUGH")],
        "PASSTHROUGH at 34219.0 s, after the STAND_BY window")
    bad([(0, "MONITOR")] + real[1:], "a wrong starting state")
    bad([], "an empty path")


def states_sampling_cases():
    """replay.replay_offline's `states` is read from core.state after every
    frame and tick, so a change the core never logs is still recorded."""
    import machine as MM
    import replay as RP

    class Quiet(object):
        """A core that changes state and logs nothing."""
        def __init__(self):
            self.state = 0
            self.events = []
            self.n = 0

        def on_vehicle_frame(self, arb, ext, data, t_ms):
            self.n += 1
            if self.n == 3:
                self.state = 5          # SAFE, unlogged
            if self.n == 4:
                self.state = 1          # MONITOR, unlogged
            return [(MM.TO_CHARGER, arb, ext, data)]

        on_charger_frame = on_vehicle_frame

        def tick(self, t_ms):
            if t_ms == 100:
                self.state = 4          # TERMINATED on a tick, unlogged
            return []

    frames = [(i * 0.02, 0x410, False, bytes(8)) for i in range(8)]
    saved = RP.iter_pt
    RP.iter_pt = lambda path, bus_filter=None, ids=None: iter(frames)
    try:
        res = RP.replay_offline("unused", Quiet(), bus_filter=2)
    finally:
        RP.iter_pt = saved
    got = [s for _, s in res["states"]]
    check(got == ["PASSTHROUGH", "SAFE", "MONITOR", "TERMINATED"],
          "unlogged changes on frames and on a tick are all recorded, with "
          "the starting state first -> %s" % res["states"])


def bus_cases():
    """replay.choose_pt_bus (rev 2): the powertrain bus is identified only
    when the evidence separates, else refused with the reason."""
    import replay as RP
    A = sorted(RP.PT_ANCHORS)
    k = RP.PT_MIN_ANCHORS

    def ev(**chans):
        # chans: name -> (ids seen, total frames); as pt_bus_evidence does,
        # only PT_ANCHORS ids are recorded in the set
        out = {}
        for b, (ids, tot) in chans.items():
            got = set(ids) & RP.PT_ANCHORS
            out[b] = (len(got) * 10, got, tot)
        return out

    def refused(e):
        try:
            RP.choose_pt_bus(e)
        except RP.BusUnresolved as exc:
            return str(exc)
        return None

    bus, why = RP.choose_pt_bus(ev(c1=(A, 5000), c2=([0x1E5, 0x500], 4000)))
    check(bus == "c1" and "8 of 8" in why,
          "all anchors on one channel, none on the other -> that channel")
    bus, _ = RP.choose_pt_bus(ev(c3=(A[:k], 900)))
    check(bus == "c3", "a single-channel capture with %d distinct anchors "
                       "-> accepted on its own evidence" % k)
    r = refused(ev(c3=(A[:k - 1], 900)))
    check(r is not None and "fewer than %d" % k in r,
          "one anchor short of the threshold -> refused, not selected "
          "(the single-candidate null discriminator) -> %s" % r)
    r = refused(ev(c1=(A, 5000), c2=([A[0]], 4000)))
    check(r is not None and "do not separate" in r,
          "one stray anchor on a second channel -> refused, not decided by "
          "frame count")
    r = refused(ev(c1=([0x1E5], 100), c2=([0x500], 100)))
    check(r is not None and "no powertrain anchor" in r,
          "no anchor anywhere -> refused; rev 1 returned None and fed every "
          "bus to the core")
    check(refused({}) is not None, "an empty capture -> refused")


def _put(p, text):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f:
        f.write(text)
    return hashlib.sha256(text.encode()).hexdigest()


def files_cases(RG, tmp):
    """regress.case_files and source_hashes on a stand-in pinned case."""
    from pathlib import Path
    import capture_pins
    import paths
    new = os.path.join(tmp, "CANLogs", "VtruxLogs")
    old = os.path.join(tmp, "projects", "vtrux", "logs")
    h1 = _put(os.path.join(new, "vtrux_charge_M1_T1.log"), "t1")
    _put(os.path.join(new, "vtrux_charge_M1_T99.log"), "unpinned")
    h2 = _put(os.path.join(old, "big-logs", "x.log"), "x")
    _put(os.path.join(old, "vtrux_charge_M1_T7.log"), "old, unpinned")
    case = RG.Case("standin", "", ["vtrux_charge_M1_T*.log", "big-logs/x.log"],
                   {})
    saved_logs = RG.LOGS
    capture_pins.REGRESS_PINS["standin"] = dict(
        sources={"vtrux_charge_M1_T1.log": h1, "big-logs/x.log": h2},
        stimulus="-", frames_in=0)
    try:
        RG.LOGS = Path(old)
        found, missing = RG.case_files(case, (new, old))
        want = [("big-logs/x.log", Path(old, "big-logs", "x.log"), paths.LOG_OLD),
                ("vtrux_charge_M1_T1.log", Path(new, "vtrux_charge_M1_T1.log"),
                 paths.LOG_NEW)]
        check((found, missing) == (want, []),
              "a pinned case reads exactly its pinned files, each where "
              "locate_log finds it, no file its globs would add -> %s"
              % [(r, pl) for r, _p, pl in found])
        os.remove(os.path.join(new, "vtrux_charge_M1_T1.log"))
        found, missing = RG.case_files(case, (new, old))
        check(missing == ["vtrux_charge_M1_T1.log"]
              and [f[0] for f in found] == ["big-logs/x.log"],
              "a pinned file in neither place is named missing -> %s" % missing)
        h1 = _put(os.path.join(new, "vtrux_charge_M1_T1.log"), "t1")
        real = RG.paths.locate_log
        RG.paths.locate_log = lambda rel, places=None: real(rel, (new, old))
        os.makedirs(str(RG.ARTIFACTS), exist_ok=True)
        try:
            out, got, err = RG.prepare(case, False, verbose=False)
            check(err is None and got == {"vtrux_charge_M1_T1.log": h1,
                                          "big-logs/x.log": h2}
                  and out is not None and out.is_file(),
                  "prepare filters each pinned file where it was found and "
                  "gives the hashes of that read, by name under logs/ -> %s %s"
                  % (got, err))
            if out is not None and out.is_file():
                os.remove(str(out))
            capture_pins.REGRESS_PINS["standin"]["sources"]["big-logs/x.log"] = \
                "0" * 64
            out, got, err = RG.prepare(case, False, verbose=False)
            check(out is None and err and "refused" in err and "pinned" in err
                  and not os.path.exists(str(RG.ARTIFACTS / "filt_standin.log")),
                  "prepare refuses a pinned file that is not its pin, in the "
                  "read that filters it, and keeps no output -> %s" % err)
            capture_pins.REGRESS_PINS["standin"]["sources"]["big-logs/x.log"] = h2
        finally:
            RG.paths.locate_log = real
        del capture_pins.REGRESS_PINS["standin"]
        found, missing = RG.case_files(case, (new, old))
        check(sorted(f[0] for f in found) == ["big-logs/x.log",
                                              "vtrux_charge_M1_T7.log"]
              and all(f[2] == paths.LOG_OLD for f in found) and not missing,
              "a case with no pin globs its patterns in the old folder, as "
              "before -> %s" % [f[0] for f in found])
    finally:
        capture_pins.REGRESS_PINS.pop("standin", None)
        RG.LOGS = saved_logs
    for c in RG.CASES:
        pin = capture_pins.REGRESS_PINS.get(c.name)
        names = sorted(pin["sources"]) if pin else []
        unmatched = [n for n in names
                     if not any(fnmatch.fnmatchcase(n, p) for p in c.sources)]
        empty = [p for p in c.sources
                 if not any(fnmatch.fnmatchcase(n, p) for n in names)]
        check(pin is not None and not unmatched and not empty,
              "case %s: pinned, each pinned name matches its patterns and "
              "each pattern a pinned name (%d file(s))" % (c.name, len(names)))


# (what, text in regress.py, its replacement): each must make this test fail.
MUTANTS = [
    ("a pinned case globbed in the old folder",
     "    if pin is None:\n        found = []\n",
     "    if True:\n        found = []\n"),
    ("the place not kept",
     "        found.append((rel, Path(p), place))\n",
     "        found.append((rel, Path(p), paths.LOG_OLD))\n"),
    ("a missing pinned file not named",
     "            missing.append(rel)\n", "            pass\n"),
    ("prepare's hashes not by name under logs/",
     "    raw = {rel_of[f]: h for f, h in hashes.items()}\n",
     "    raw = {os.path.basename(f): h for f, h in hashes.items()}\n"),
    ("prepare passes no pins to the filter",
     "    pins = [pin[\"sources\"].get(rel) for rel, _p, _pl in found] if pin else None\n",
     "    pins = None\n"),
    ("a pinned case also takes its glob's matches in CANLogs",
     "        found.append((rel, Path(p), place))\n",
     "        found.append((rel, Path(p), place))\n"
     "    if places and places[0]:\n"
     "        for pat in case.sources:\n"
     "            for q in sorted(Path(places[0]).glob(pat)):\n"
     "                if q.name not in [f[1].name for f in found]:\n"
     "                    found.append((q.name, q, paths.LOG_NEW))\n"),
]


def can_fail():
    here = os.path.join(HERE, "regress.py")
    with open(here, encoding="utf-8") as f:
        text = f.read()
    work = scratch_dir.make("regress-offline-canfail")
    bad = caught = 0
    try:
        runs = [("unmutated", text)]
        for what, o, n in MUTANTS:
            if text.count(o) != 1:
                print("FAIL  mutant %r: its text is in regress.py %d times"
                      % (what, text.count(o)))
                bad += 1
                continue
            runs.append((what, text.replace(o, n)))
        for i, (what, t) in enumerate(runs):
            p = os.path.join(work, "regress_%d.py" % i)
            with open(p, "w", encoding="utf-8") as f:
                f.write(t)
            env = dict(os.environ, REGRESS_UNDER_TEST=p)
            rc = subprocess.run([sys.executable, "-B", os.path.abspath(__file__)],
                                env=env, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL).returncode
            if i == 0:
                ok = rc == 0
                print(("  ok  " if ok else "FAIL  ") + "unmutated passes (rc %d)" % rc)
            else:
                ok = rc != 0
                print(("  ok  " if ok else "FAIL  ") + "mutant caught: %s (rc %d)"
                      % (what, rc))
            bad += not ok
            caught += ok and i > 0
    finally:
        scratch_dir.remove(work)
    print("\nregress_offline_test --can-fail: %d of %d mutants caught%s"
          % (caught, len(MUTANTS),
             "" if not bad else "; %d problem(s)" % bad))
    return 1 if bad else 0


def main():
    if sys.argv[1:] == ["--can-fail"]:
        return can_fail()
    tmp = scratch_dir.make("regress-offline-test")
    saved = os.environ.get("REVERSE_IT_DIR")
    try:
        os.makedirs(os.path.join(tmp, "projects", "vtrux", "notes",
                                 "artifacts"))
        os.environ["REVERSE_IT_DIR"] = tmp
        import regress as RG
        if os.environ.get("REGRESS_UNDER_TEST"):
            with open(os.environ["REGRESS_UNDER_TEST"], encoding="utf-8") as f:
                exec(compile(f.read(), RG.__file__, "exec"), RG.__dict__)
        files_cases(RG, tmp)
        want = RG.BY_NAME["above_ceiling_start"].expect["state_events"]
        check(len(want) == 2, "the 83 %% case declares two transitions (%s)"
              % (want,))

        ok, why = RG.check_state_events(REAL, want)
        check(ok, "the events the replay produced pass -> %s" % why)

        def mut(fn):
            return RG.check_state_events(fn(list(REAL)), want)

        ok, why = mut(lambda e: [x for x in e if x[1] != "TERMINATED"])
        check(not ok and "no TERMINATED" in why,
              "the plug-out transition missing fails -> %s" % why)
        ok, why = mut(lambda e: e[:3] + [(56500,) + e[3][1:]] + e[4:])
        check(not ok and "outside" in why,
              "the plug-out at 56.5 s, outside its window, fails -> %s" % why)
        ok, why = mut(lambda e: e[:3] + [e[4], e[3]])
        check(not ok, "PASSTHROUGH before TERMINATED fails -> %s" % why)
        ok, why = mut(lambda e: e[:3] + [(57900, "SAFE") + e[3][2:]] + e[4:])
        check(not ok, "the plug-out logged in SAFE, not TERMINATED, fails "
              "-> %s" % why)
        ok, why = mut(lambda e: e[:4] + [(61000,) + e[4][1:]])
        check(not ok and "outside" in why,
              "PASSTHROUGH at 61.0 s fails -> %s" % why)
        path_cases(RG)
        states_sampling_cases()
    finally:
        scratch_dir.remove(tmp)
        if saved is None:
            os.environ.pop("REVERSE_IT_DIR", None)
        else:
            os.environ["REVERSE_IT_DIR"] = saved

    bus_cases()

    if failures:
        print("\n%d failure(s)" % failures)
        return 1
    print("\nregress_offline_test: all checks OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
