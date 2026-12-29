"""Implementor self-test of vehicle_runner.py's arm check on 0x617, and of the
zeros it decodes with. Not evidence.

    python3.13 -B gen-inhibit/tools/test_vehicle_runner_arm.py

Spec 7, arm gate condition 3: 0x617 must be fresh (1.0 s), and B7 must not read
0xCA (VCM fault active). If either fails, the runner refuses to arm and names
the reason, on both arm paths: --auto-arm-after (try_arm(), which retries until
its window ends) and the Enter key (interactive()). It arms on 0xC8 and 0xC9,
and once 0xCA clears or 0x617 comes. While armed it still disarms on 0xCA.

Trip 5: while armed, it disarms once the last 0x617 is older than 1.0 s. Trip 2,
link loss: while armed, it disarms once the last 0x051 is older than 0.5 s, with
or without other traffic, and a silent bus is named as that. The end verdict has
a NOTE for each. These run can_loop() itself, on a stand-in bus and a clock that
each recv() moves on.

The zeros: raw 0x7FFF for the RPM reference and the RPM, raw 0x8000 for the
torques. The engine runs from raw 0x8000 (condition 6).

A Runner is built with no bus and fed frames by hand, so nothing opens.
"""

import contextlib
import io
import os
import sys
import types
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import vehicle_runner as vr  # noqa: E402

REASON = "0x617 B7 = 0xCA -- the VCM reports an active fault"
NEVER = "no 0x617 seen yet -- the VCM's fault flag is unknown"
OLD = "0x617 is older than 1.0 s -- the VCM's fault flag is not current"
LINK = "link loss: the last 0x051 is older than 0.5 s. Disarming."
NOTE_OLD = "the last 0x617 was older than 1.0 s"
NOTE_LINK = "on link loss: the last 0x051 was older than 0.5 s"
IDLE = (0x08, 0x00, 0x80, 0xFF, 0x7F)      # 0x051: no torque asked, engine off


class Zeros(unittest.TestCase):

    def test_decode(self):
        m = vr.Monitor()
        m.update(vr.CMD, bytes((0x08, 0x00, 0x80, 0xFF, 0x7F, 0)), 0.0)
        m.update(vr.FB, bytes((0x00, 0x80)), 0.0)
        m.update(vr.RPM, bytes((0xFF, 0x7F)), 0.0)
        self.assertEqual((m.cmd, m.rpm_ref, m.fb, m.rpm), (0, 0, 0, 0))

    def test_running_from_raw_8000(self):
        for raw, running in ((0x7FFE, False), (0x7FFF, False), (0x8000, True),
                             (0x8001, True)):
            two = raw.to_bytes(2, "little")
            with self.subTest(hex(raw)):
                m = vr.Monitor()
                self.assertIsNone(m.engine_running())
                m.update(vr.CMD, bytes((0x08, 0x00, 0x80)) + two + b"\0", 0.0)
                self.assertIs(m.engine_running(), running)      # 0x051 B3-B4
                m = vr.Monitor()
                m.update(vr.RPM, two, 0.0)
                self.assertIs(m.engine_running(), running)      # 0x054 B0-B1


class RunnerCase(unittest.TestCase):

    def setUp(self):
        self.k = 0
        self.out = io.StringIO()
        c = contextlib.redirect_stdout(self.out)
        c.__enter__()
        self.addCleanup(c.__exit__, None, None, None)

    def runner(self, fault, **kw):
        a = dict(strategy="trail", payload="mirror", lead=2.0, trail=0.3,
                 tx_latency=0.5, target=0, live=True, err_trip=3,
                 allow_running=False, no_inverter=False, recovery=0.0,
                 max_armed=120.0, start_abort_rpm=300)
        a.update(kw)
        r = vr.Runner(types.SimpleNamespace(**a))
        self.feed(r, fault)
        return r

    def feed(self, r, fault, age=0.0):
        """One pass of a live bus: 0x471, 0x617 with this B7 (None for no
        0x617) received this long ago, then 0x051."""
        now = vr._now()
        r.mon.update(vr.FB, bytes((0x00, 0x80)), now)
        if fault is not None:
            r.mon.update(vr.FAULT, bytes(7) + bytes((fault,)), now - age)
        cmd = IDLE + (self.k % 16,)
        self.k += 1
        r.mon.update(vr.CMD, bytes(cmd), now)
        r.inh.on_genuine(now, cmd)


class ArmOnFault(RunnerCase):

    def test_refused_on_ca_with_the_reason(self):
        for kw in ({}, {"no_inverter": True}, {"allow_running": True}):
            with self.subTest(kw):
                r = self.runner(0xCA, **kw)
                self.assertEqual(r.arm_preconditions(vr._now()), (False, REASON))

    def test_c8_and_c9_do_not_refuse(self):
        for fault in (0xC8, 0xC9):
            with self.subTest(hex(fault)):
                r = self.runner(fault)
                self.assertTrue(r.arm_preconditions(vr._now())[0])

    def test_refused_with_no_617_or_an_old_one(self):
        for kw in ({}, {"no_inverter": True}, {"allow_running": True}):
            with self.subTest(kw):
                r = self.runner(None, **kw)
                self.assertEqual(r.arm_preconditions(vr._now()), (False, NEVER))
                for fault in (0xC8, 0xCA):
                    self.feed(r, fault, age=1.05)
                    self.assertEqual(r.arm_preconditions(vr._now()), (False, OLD))

    def test_a_617_inside_the_window_does_not_refuse(self):
        r = self.runner(0xC8)
        self.feed(r, 0xC8, age=0.8)         # three periods of the truck's 4 Hz
        self.assertTrue(r.arm_preconditions(vr._now())[0])

    def test_auto_arm_waits_and_gives_the_reason(self):
        for fault, age, why in ((0xCA, 0.0, REASON), (None, 0.0, NEVER),
                                (0xC8, 2.0, OLD)):
            with self.subTest(why):
                r = self.runner(None)
                self.feed(r, fault, age)
                with mock.patch.object(r, "_watch",
                                       lambda s: self.feed(r, fault, age)):
                    self.assertEqual(r.try_arm(window=0.02), (False, why))
                self.assertFalse(r.inh.armed)
                self.assertEqual([e[1] for e in r.events],
                                 ["waiting to arm: " + why])
                self.assertIn(why, self.out.getvalue())

    def test_auto_arm_arms_once_it_clears(self):
        for fault, why in ((0xCA, REASON), (None, NEVER)):
            with self.subTest(why):
                r = self.runner(fault)
                with mock.patch.object(r, "_watch", lambda s: self.feed(r, 0xC8)):
                    self.assertTrue(r.try_arm(window=5.0)[0])
                self.assertTrue(r.inh.armed)
                self.assertEqual([e[1] for e in r.events],
                                 ["waiting to arm: " + why])

    def test_enter_does_not_arm_and_prints_the_reason(self):
        for fault, why in ((0xCA, REASON), (None, NEVER)):
            with self.subTest(why):
                r = self.runner(fault)
                with mock.patch("builtins.input", side_effect=["", EOFError]), \
                        mock.patch.object(vr.time, "sleep"):
                    r.interactive()
                self.assertIsNone(r.armed_since)
                self.assertNotIn("ARMED", [e[1] for e in r.events])
                self.assertIn("NOT READY: " + why, self.out.getvalue())

    def test_still_disarms_on_ca_while_armed(self):
        r = self.runner(0xC8)
        self.assertTrue(r.try_arm(window=0.0)[0])
        self.feed(r, 0xCA)
        r.track(vr._now())
        self.assertFalse(r.inh.armed)
        self.assertEqual([e[1] for e in r.events],
                         ["0x617 B7 = 0xCA (fault active) -- disarming"])


class StaleWhileArmed(RunnerCase):

    def loop(self, stop_617, no_051=(9.0, 9.0), others=True, errors=False,
             armed=True):
        """can_loop() for 3 s of a made-up clock, armed at 0, 0x617 sent until
        stop_617, no 0x051 from no_051[0] until no_051[1]. others: 0x471 is sent
        in that gap too. Gives the events, when it was off, and when it sent;
        self.r is the Runner."""
        clock = [1000.0]
        patch = mock.patch.object(vr, "_now", lambda: clock[0])
        patch.start()
        self.addCleanup(patch.stop)
        r = self.r = self.runner(0xC8)
        if armed:
            self.assertTrue(r.try_arm(window=0.0)[0])
        t0, off, sent = clock[0], [], []
        frames = []
        for k in range(1, 300):                         # a tick is 10 ms
            t = k * 0.01
            if k % 25 == 0 and t <= stop_617 + 1e-9:    # 4 Hz
                frames.append((t, vr.FAULT, bytes(7) + b"\xC8"))
            gap = no_051[0] < t < no_051[1]
            if others or not gap:
                frames.append((t, vr.FB, b"\x00\x80"))
            if not gap:
                frames.append((t, vr.CMD, bytes(IDLE + (k % 16,))))
            if errors:                          # so many that no recv() times out
                frames += [(t + j * 0.0005, None, b"") for j in range(20)]

        def recv(timeout):
            if not r.inh.armed and not off:
                off.append(clock[0] - t0)
            if frames and t0 + frames[0][0] <= clock[0] + timeout:
                t, mid, d = frames.pop(0)
                clock[0] = max(clock[0], t0 + t)
                return types.SimpleNamespace(
                    is_error_frame=mid is None, arbitration_id=mid, data=d,
                    timestamp=None, is_extended_id=False)
            clock[0] += timeout
            if clock[0] - t0 > 3.0:
                r.stop.set()
            return None

        r.err_trip_count = 10 ** 6
        r.bus = types.SimpleNamespace(
            recv=recv, send=lambda m: sent.append(clock[0] - t0))
        r.can_loop()
        return [e[1] for e in r.events], (off[0] if off else None), sent

    def test_disarms_once_617_is_old(self):
        for kw in ({}, {"errors": True}):
            with self.subTest(kw):
                events, off, sent = self.loop(0.5, **kw)
                self.assertEqual(events, [OLD + ". Disarming."])
                self.assertIsNotNone(off)
                self.assertGreater(off, 1.5)
                self.assertLess(off, 1.52)
                self.assertFalse([t for t in sent if t > off])
                if not kw:
                    self.assertGreater(len(sent), 100)
                self.assertEqual(self.notes(), [NOTE_OLD])

    def test_link_loss_once_051_is_old(self):
        # The whole bus stops at 1.0 s, with 0x617 last sent at 0.75 s or at
        # 1.0 s; the same with error frames only; then only 0x051 stops.
        for last_617, kw in ((0.75, {"others": False}), (1.0, {"others": False}),
                             (0.75, {"others": False, "errors": True}),
                             (3.0, {})):
            with self.subTest(last_617=last_617, **kw):
                events, off, sent = self.loop(last_617, no_051=(1.0, 9.0),
                                              **kw)
                self.assertEqual(events, [LINK])
                self.assertIsNotNone(off)
                self.assertGreater(off, 1.5)
                self.assertLess(off, 1.52)
                self.assertFalse([t for t in sent if t > off])
                if "errors" not in kw:
                    self.assertGreater(len(sent), 50)
                self.assertEqual(self.notes(), [NOTE_LINK])

    def test_both_old_on_one_pass_is_link_loss(self):
        clock = [1000.0]
        with mock.patch.object(vr, "_now", lambda: clock[0]):
            r = self.r = self.runner(0xC8)
            self.assertTrue(r.try_arm(window=0.0)[0])

            def recv(timeout):
                clock[0] += 1.5             # one recv() that long: a stalled host
                r.stop.set()

            r.bus = types.SimpleNamespace(recv=recv)
            r.can_loop()
            self.assertFalse(r.inh.armed)
            self.assertEqual([e[1] for e in r.events], [LINK])
            self.assertEqual(self.notes(), [NOTE_LINK])

    def test_a_short_gap_in_051_does_not_disarm(self):
        events, off, _sent = self.loop(3.0, no_051=(1.0, 1.45))
        self.assertEqual((events, off), ([], None))

    def test_stays_armed_while_617_comes(self):
        events, off, _sent = self.loop(3.0)
        self.assertEqual((events, off), ([], None))
        self.assertEqual(self.notes(), [])

    def test_not_armed_says_nothing(self):
        for kw in ({}, {"no_051": (1.0, 9.0)}):
            with self.subTest(kw):
                events, _off, sent = self.loop(0.5, armed=False, **kw)
                self.assertEqual((events, sent), ([], []))
                self.assertEqual(self.notes(), [])

    def notes(self):
        """Which of the two disarm notes the end verdict has."""
        self.r.disarm_at = vr._now()
        text = "\n".join(self.r.verdict())
        return [n for n in (NOTE_OLD, NOTE_LINK) if n in text]


if __name__ == "__main__":
    unittest.main()
