"""Implementor self-test of vehicle_runner.py's arm check on 0x617 B7. Not
evidence.

    python3.13 -B gen-inhibit/tools/test_vehicle_runner_arm.py

Spec 7, arm gate condition 3: B7 must not read 0xCA (VCM fault active). While
it does, the runner refuses to arm and names the reason, on both arm paths:
--auto-arm-after (try_arm(), which retries until its window ends) and the
Enter key (interactive()). It arms on 0xC8 and 0xC9, and once 0xCA clears.
While armed it still disarms on 0xCA.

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
IDLE = (0x08, 0x00, 0x80, 0xFF, 0x7F)      # 0x051: no torque asked, engine off


class ArmOnFault(unittest.TestCase):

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

    def feed(self, r, fault):
        """One pass of a live bus: 0x471, 0x617 with this B7, then 0x051."""
        now = vr._now()
        r.mon.update(vr.FB, bytes((0x00, 0x80)), now)
        r.mon.update(vr.FAULT, bytes(7) + bytes((fault,)), now)
        cmd = IDLE + (self.k % 16,)
        self.k += 1
        r.mon.update(vr.CMD, bytes(cmd), now)
        r.inh.on_genuine(now, cmd)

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

    def test_auto_arm_waits_and_gives_the_reason(self):
        r = self.runner(0xCA)
        with mock.patch.object(r, "_watch", lambda s: self.feed(r, 0xCA)):
            self.assertEqual(r.try_arm(window=0.02), (False, REASON))
        self.assertFalse(r.inh.armed)
        self.assertEqual([e[1] for e in r.events], ["waiting to arm: " + REASON])
        self.assertIn(REASON, self.out.getvalue())

    def test_auto_arm_arms_once_it_clears(self):
        r = self.runner(0xCA)
        with mock.patch.object(r, "_watch", lambda s: self.feed(r, 0xC8)):
            self.assertTrue(r.try_arm(window=5.0)[0])
        self.assertTrue(r.inh.armed)
        self.assertEqual([e[1] for e in r.events], ["waiting to arm: " + REASON])

    def test_enter_does_not_arm_and_prints_the_reason(self):
        r = self.runner(0xCA)
        with mock.patch("builtins.input", side_effect=["", EOFError]), \
                mock.patch.object(vr.time, "sleep"):
            r.interactive()
        self.assertIsNone(r.armed_since)
        self.assertNotIn("ARMED", [e[1] for e in r.events])
        self.assertIn("NOT READY: " + REASON, self.out.getvalue())

    def test_still_disarms_on_ca_while_armed(self):
        r = self.runner(0xC8)
        self.assertTrue(r.try_arm(window=0.0)[0])
        self.feed(r, 0xCA)
        r.track(vr._now())
        self.assertFalse(r.inh.armed)
        self.assertEqual([e[1] for e in r.events],
                         ["0x617 B7 = 0xCA (fault active) -- disarming"])


if __name__ == "__main__":
    unittest.main()
