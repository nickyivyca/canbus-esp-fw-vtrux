"""Tests regress.check_state_events offline (tester, 2026-10-08).

The 83 % replay case (spec 9, user 2026-10-08) asserts two transitions in
order and in time: TERMINATED on the charger's plug-out report at 57.9 s,
PASSTHROUGH on the STAND_BY at 59 s. This proves the check passes the events
the replay produced on 2026-10-08 and fails each way it should -- an event
missing, out of its window, out of order, or with the wrong state -- without
the multi-GB capture.

read_cases (2026-12-28): a case reads the capture its pin names, through
replay.open_capture and so shared/models' reader; a capture the reader
refuses, a case with no pin and a powertrain bus that content does not name
each fail the case, by reason; any other error is raised, not judged; and
the stream fed to the core, the charge-control ids only, is held to its pin.
iter_cases: replay.iter_pt over small captures: channel, ids, exact whole
milliseconds, and pieces.

Run:  python charge-interposer/regress_offline_test.py
      python charge-interposer/regress_offline_test.py --can-fail
        runs this test with each mutant of regress.py and replay.py in
        MUTANTS (its text run in the real module's namespace through
        <MODULE>_UNDER_TEST); each must make it fail, and the unmutated
        text must pass.
"""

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

    frames = [(i * 20000, 0x410, False, bytes(8)) for i in range(8)]
    saved = RP.iter_pt
    RP.iter_pt = lambda cap, bus, ids: iter(frames)
    try:
        res = RP.replay_offline(None, Quiet(), bus_filter=2)
    finally:
        RP.iter_pt = saved
    got = [s for _, s in res["states"]]
    check(got == ["PASSTHROUGH", "SAFE", "MONITOR", "TERMINATED"],
          "unlogged changes on frames and on a tick are all recorded, with "
          "the starting state first -> %s" % res["states"])


def capture(reader, rows):
    """A Capture of rows (t_us, channel, id, extended, data)."""
    recs = b"".join(reader.RECORD.pack(t, i, b, 1 if x else 0,
                                       len(d) << 4 | len(d), d)
                    for t, b, i, x, d in rows)
    return reader.Capture("standin", recs)


T0 = 1766000000000000            # a UTC time in microseconds


def iter_cases(reader, RP):
    d8 = bytes(range(8))
    # channel 2 is the powertrain; the first of its frames that is asked for
    # sets the zero, not the capture's first
    rows = [(T0, 1, 0x410, False, d8), (T0 + 100, 2, 0x051, False, d8),
            (T0 + 1500, 2, 0x410, False, d8),
            (T0 + 2499, 2, 0x18FFD4C0, True, d8[:3]),
            (T0 + 30500, 1, 0x410, False, d8),
            (T0 + 30500, 2, 0x420, False, d8),
            (T0 + 30600, 2, 0x18FFD5C0, True, d8)]
    want = [(0, 0x410, False, d8), (999, 0x18FFD4C0, True, d8[:3]),
            (29000, 0x420, False, d8)]
    ids = {0x410, 0x420, 0x18FFD4C0}
    saved = RP.CHUNK
    try:
        for n in (saved, 1, 2, 3):
            RP.CHUNK = n
            got = list(RP.iter_pt(capture(reader, rows), 2, ids))
            check(got == want, "iter_pt in pieces of %d: one channel, the ids "
                  "asked for, whole microseconds from the first of them, the "
                  "extended flag and the data's length -> %s" % (n, got))
    finally:
        RP.CHUNK = saved
    check(list(RP.iter_pt(capture(reader, rows), 5, ids)) == [],
          "a channel with no frame gives none")

    class Clock(object):
        """A core that keeps the times it is given."""
        state, events = 0, ()

        def __init__(self):
            self.t = []

        def on_vehicle_frame(self, arb, ext, data, t_ms):
            self.t.append(t_ms)
            return []

        on_charger_frame = on_vehicle_frame

        def tick(self, t_ms):
            return []
    # each of these is one ms early as int(seconds * 1000)
    ms = [0, 1001, 1005, 2010, 4020, 8041]
    core = Clock()
    RP.replay_offline(capture(reader, [(T0 + m * 1000, 2, 0x410, False, d8)
                                       for m in ms]), core, bus_filter=2)
    check(core.t == ms, "a frame on a whole millisecond is fed at it -> %s"
          % core.t)


def read_cases(RG, reader):
    import capture_pins
    import shared_pin
    RP = RG.replay
    anchors = sorted(reader.PT_ANCHORS)
    d8 = bytes(8)
    good = [(T0 + 1000 * k, 2, i, i > 0x7FF, d8)
            for k, i in enumerate(anchors + [0x18FFD5C0])]
    calls = []

    class Fake(object):
        """The reader, with read() answering from here."""
        CaptureError, BusUnresolved = reader.CaptureError, reader.BusUnresolved
        answer = None

        @classmethod
        def read(cls, name, pin, ids=None):
            calls.append((name, pin))
            if isinstance(cls.answer, Exception):
                raise cls.answer
            return cls.answer

    case = RG.Case("standin", "", dict(modified=0))
    args = type("A", (), {"progress": 0})()
    pin = {"file": {"path": "x", "sha256": "0" * 64}}
    saved = shared_pin.use_captures
    shared_pin.use_captures = lambda *a, **k: Fake
    try:
        checks, info = RG.run_case(case, args)
        check(info is None and not checks[0][0]
              and "no pin in capture_pins.REGRESS" in checks[0][1]
              and not calls, "a case with no pin fails, and nothing is read "
              "-> %s" % checks)
        capture_pins.REGRESS_PINS["standin"] = dict(
            capture="cap", stimulus="-", frames_in=0)
        checks, info = RG.run_case(case, args)
        check(info is None and not checks[0][0]
              and "refused" in checks[0][1] and "no pin" in checks[0][1]
              and not calls, "a capture with no pin is refused, not read -> %s"
              % checks)
        capture_pins.CAPTURES["cap"] = pin
        Fake.answer = reader.CaptureError("cap: sha256 1, pinned 0")
        checks, info = RG.run_case(case, args)
        check(info is None and len(checks) == 1 and not checks[0][0]
              and "capture refused" in checks[0][1]
              and "pinned 0" in checks[0][1] and calls == [("cap", pin)],
              "the reader is asked for the case's capture by its pin, and its "
              "refusal fails the case -> %s" % checks)
        Fake.answer = OSError("not the reader's")
        try:
            RG.run_case(case, args)
            raised = False
        except OSError:
            raised = True
        check(raised, "an error that is no refusal is raised, not judged")
        Fake.answer = capture(reader, good[:3])
        checks, info = RG.run_case(case, args)
        check(info is None and not checks[0][0]
              and "powertrain bus" in checks[0][1],
              "a bus that content does not name fails the case -> %s" % checks)
        Fake.answer = capture(reader, good)
        checks, info = RG.run_case(case, args)
        n = info and info["res"]["frames_in"]
        check(info is not None and not checks[0][0] and n == 7,
              "a stream that is not its pin fails; 7 of the 9 frames are fed: "
              "not 0x051, and not 0x18FFD5C0, no charge-control id -> %s, %s"
              % (n, checks[0]))
        capture_pins.REGRESS_PINS["standin"].update(
            stimulus=info["res"]["stimulus_sha256"], frames_in=7)
        checks, info = RG.run_case(case, args)
        check(info is not None and all(x[0] for x in checks)
              and len(checks) == 2, "...and with its pin the case passes -> %s"
              % checks)
    finally:
        shared_pin.use_captures = saved
        capture_pins.REGRESS_PINS.pop("standin", None)
        capture_pins.CAPTURES.pop("cap", None)
    for c in RG.CASES:
        check(c.name in capture_pins.REGRESS_PINS, "case %s is pinned" % c.name)


# (file, what, its text there, the replacement): each must make this test fail.
MUTANTS = [
    ("regress.py", "a refused capture raised, not judged",
     '        if type(e).__name__ != "CaptureError":\n', "        if True:\n"),
    ("regress.py", "any error taken as a refusal",
     '        if type(e).__name__ != "CaptureError":\n            raise\n', ""),
    ("regress.py", "the case's name read, not its pin's capture",
     'replay.open_capture(pin["capture"])', "replay.open_capture(case.name)"),
    ("regress.py", "a case with no pin run without one",
     '        return None, "no pin in capture_pins.REGRESS_PINS (spec 9.1)"\n',
     '        pin = {"capture": case.name}\n'),
    ("regress.py", "every known id fed",
     "                                    ids=replay.CHARGE_CONTROL_IDS)\n",
     "                                    ids=None)\n"),
    ("regress.py", "an unnamed bus raised, not judged",
     '        if type(e).__name__ != "BusUnresolved":\n', "        if True:\n"),
    ("regress.py", "the stream's pin not judged",
     '    checks.append((not probs, "; ".join(probs) if probs else\n',
     '    checks.append((True, "; ".join(probs) if probs else\n'),
    ("replay.py", "a capture with no pin read without one",
     "    if pin is None:\n", "    if False:\n"),
    ("replay.py", "every channel taken",
     '(part["bus"] == bus) & ', ""),
    ("replay.py", "every id taken",
     ' & np.isin(part["id"], want)', ""),
    ("replay.py", "each piece timed from its own first frame",
     "        if t0 is None:\n            t0 = int(part",
     "        if True:\n            t0 = int(part"),
    ("replay.py", "timed from the capture's first frame",
     '            t0 = int(part["t"][0])\n', '            t0 = int(r["t"][0])\n'),
    ("replay.py", "the last piece left out",
     "range(0, len(r), CHUNK)", "range(0, len(r) - CHUNK + 1, CHUNK)"),
    ("replay.py", "every frame extended",
     "bool(flags & 1)", "True"),
    ("replay.py", "the data not cut to its length",
     "bytes(data)[:size & 15]", "bytes(data)"),
    ("replay.py", "milliseconds from decimal seconds (until 2026-12-28)",
     "        t_ms = t_us // 1000\n", "        t_ms = int(t * 1000)\n"),
]


def can_fail():
    text = {}
    for name in ("regress.py", "replay.py"):
        with open(os.path.join(HERE, name), encoding="utf-8") as f:
            text[name] = f.read()
    work = scratch_dir.make("regress-offline-canfail")
    bad = caught = 0
    try:
        runs = [("regress.py", "unmutated", text["regress.py"])]
        for name, what, o, n in MUTANTS:
            if text[name].count(o) != 1:
                print("FAIL  mutant %r: its text is in %s %d times"
                      % (what, name, text[name].count(o)))
                bad += 1
                continue
            runs.append((name, what, text[name].replace(o, n)))
        for i, (name, what, t) in enumerate(runs):
            p = os.path.join(work, "%s_%d.py" % (name[:-3], i))
            with open(p, "w", encoding="utf-8") as f:
                f.write(t)
            env = dict(os.environ, **{name[:-3].upper() + "_UNDER_TEST": p})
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
    import regress as RG
    for mod in (RG, RG.replay):
        p = os.environ.get(mod.__name__.upper() + "_UNDER_TEST")
        if p:
            with open(p, encoding="utf-8") as f:
                exec(compile(f.read(), mod.__file__, "exec"), mod.__dict__)
    import shared_pin
    reader = shared_pin.use_captures()
    iter_cases(reader, RG.replay)
    read_cases(RG, reader)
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

    if failures:
        print("\n%d failure(s)" % failures)
        return 1
    print("\nregress_offline_test: all checks OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
