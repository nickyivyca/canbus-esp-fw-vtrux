"""Harness test for x2_jam_cases.py: max_in_window, judge_threshold,
state_transitions, control_ok,
pcan_bus_off_time, judge_b_busoff, live_totals, StoppableSender (on the real LF.play with a fake bus).

Synthetic, no hardware. Every verdict of judge_threshold has a case that must
come out the other way, including the one the reviewer cares most about: trip 6
latching before the 200th delivered error frame (the 10th until 2026-12-16).

Run: py -3.14 gen-inhibit/tools/bench/test_x2_jam_cases.py
"""
import json
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import x2_jam_cases as C                                        # noqa: E402

T6 = "error-frame rate exceeded"
PH = {"arm_posted": 100.0, "pulses_start": 110.0, "pulses_end": 120.0,
      "mode0_posted": 135.0}


def errs(n, interval, start=110.001, per=None):
    out = []
    for k in range(n):
        for j in range((per or [1] * n)[k]):
            out.append(start + k * interval + j * 0.0003)
    return out


def sn(live=True, latched=False, reason="", tx=100, be=0, mode=3):
    return {"mode": mode, "inhibit_live": live and not latched, "abort_latched": latched,
            "abort_reason": reason, "tx_ok": tx, "drv_bus_error": be}


def req_at(ss, lo, hi, req):
    """ss with req_start set to req on the readings stamped in [lo, hi)."""
    return [(t, dict(x, req_start=req) if lo <= t < hi else x) for t, x in ss]


def samples(n, interval, latch_at=None, reason=T6, start=110.0, reset_at=None,
            live_before=True, prelatched=False, be_per=None):
    """Page readings every 0.1 s from 100.5 to 135; bus_error follows the pulses, be_per[i]
    interrupts for pulse i (default 1 each: a device multi-counting a pulse, 2026-12-11)."""
    out, t, tx = [], 100.5, 100
    per = be_per or [1] * n
    while t < 135.0:
        k = sum(per[i] for i in range(n) if start + 0.001 + i * interval < t)
        latched = prelatched or (latch_at is not None and t >= latch_at)
        tx += 10
        if reset_at is not None and t >= reset_at:
            out.append((round(t, 3), sn(live=False, tx=0, mode=0)))
        else:
            x = sn(live=live_before or t > start, latched=latched,
                   reason=reason if latched else "", tx=tx, be=k)
            if prelatched:
                x["inhibit_live"] = True   # reach the latched branch, not "not live"
            out.append((round(t, 3), x))
        t += 0.1
    return out


# Spec 7 trip 6 at 200 (user, 2026-12-13, Q95; 2026-12-16 here, 10 at 1 s and 9 at 1.1 s before):
# the main arm 200 pulses 48 ms apart (the 200th at 110.001 + 199 x 0.048 = 119.553), the control
# 199 at 50 ms (never 200); one pulse multi-counted is pulse 5.
N, IV = 200, 0.048
NC, IVC = 199, 0.05
T_N = 110.001 + (N - 1) * IV             # 119.553
MULTI = [1] * 4 + [7] + [1] * (N - 5)

CASES = [
    ("200 at 48 ms, trip 6 after the 200th", errs(N, IV), samples(N, IV, latch_at=119.65),
     N, IV, "PASS"),
    ("200 at 48 ms, no trip", errs(N, IV), samples(N, IV), N, IV, "FAIL"),
    ("200 at 48 ms, trip 6 before the 200th (device over-counts)", errs(N, IV),
     samples(N, IV, latch_at=117.5), N, IV, "FAIL"),
    ("200 at 48 ms, trip 6 at the old 10th", errs(N, IV),
     samples(N, IV, latch_at=110.5), N, IV, "FAIL"),
    # spec 7 trip 6 counts error EVENTS (2026-12-10, Q58/Q61/Q64): a pulse the device takes as
    # 7 interrupts (bench 2026-12-11, errtime_w_20261211) is one delivered error frame, one event.
    ("one pulse multi-counted (7 interrupts), trip 6 after the 200th delivered", errs(N, IV),
     samples(N, IV, latch_at=119.65, be_per=MULTI), N, IV, "PASS"),
    ("one pulse multi-counted, trip 6 at the 194th delivered (interrupts counted)", errs(N, IV),
     samples(N, IV, latch_at=119.3, be_per=MULTI), N, IV, "FAIL"),
    ("199 at 50 ms, no trip", errs(NC, IVC), samples(NC, IVC), NC, IVC, "PASS"),
    ("199 at 50 ms, trip 6 anyway", errs(NC, IVC), samples(NC, IVC, latch_at=119.95), NC, IVC,
     "FAIL"),
    ("another trip latched", errs(N, IV),
     samples(N, IV, latch_at=115.0, reason="3 inhibit frames skipped within 1 s"),
     N, IV, "FINDING"),
    ("one pulse gave two error frames", errs(N, IV, per=[1] * 4 + [2] + [1] * (N - 5)),
     samples(N, IV, latch_at=119.65), N, IV, "INCONCLUSIVE"),
    ("one pulse not delivered", errs(N - 1, IV), samples(N - 1, IV), N, IV, "INCONCLUSIVE"),
    ("device reset while armed", errs(N, IV), samples(N, IV, reset_at=113.0), N, IV,
     "INCONCLUSIVE"),
    ("not live before the pulses", errs(N, IV), samples(N, IV, live_before=False),
     N, IV, "INCONCLUSIVE"),
    ("abort already latched before the pulses", errs(N, IV),
     samples(N, IV, prelatched=True), N, IV, "INCONCLUSIVE"),
    ("stray error frame before the pulses", [105.0] + errs(N, IV),
     samples(N, IV, latch_at=119.65), N, IV, "INCONCLUSIVE"),
    # The latch bound (reviewer, 2026-10-20; spec 7: recorded within one worker pass,
    # at most 0.2 s): a page read whose request went out more than 0.2 s + 0.02 s after
    # the 200th (due 119.773) that still shows no latch is a FAIL; one sent before then is not.
    ("200 at 48 ms, trip 6 late: a page 0.25 s after the 200th unlatched", errs(N, IV),
     samples(N, IV, latch_at=119.85), N, IV, "FAIL"),
    ("200 at 48 ms, an unlatched page answered late but requested in time", errs(N, IV),
     req_at(samples(N, IV, latch_at=119.85), 119.773, 119.85, 119.75), N, IV, "PASS"),
]

# Tests of the max_in_window helper's own edge (reviewer, 2026-10-20), not bus judgements:
# spec 7 lets a bus span within 0.25 s of 10 s trip or not at the 10th, and threshold
# arguments that put the judged pulses there are refused (band_refusal).
WINDOW = [
    ("10 spanning 9.0 s", [k * 1.0 for k in range(10)], 10),
    ("10 spanning 9.9 s", [k * 1.1 for k in range(10)], 10),
    ("10 spanning exactly 10.0 s (inclusive, spec 7 ruling: 10)",
     [k * (10.0 / 9) for k in range(10)], 10),
    ("10 spanning 10.01 s", [k * (10.01 / 9) for k in range(10)], 9),
    ("10 spanning 10.35 s", [k * 1.15 for k in range(10)], 9),
    ("9 only", [k * 0.5 for k in range(9)], 9),
]


def poller_stamp_cases():
    """timed_page() must stamp at the response, after a slow page has answered."""
    out = []
    real = C.LF.page
    import time as _t

    def slow_page():
        _t.sleep(0.08)
        return {"mode": 3}
    try:
        C.LF.page = slow_page
        t_call = _t.time()
        t, sn = C.timed_page()
        out.append(("poller stamps after the response (80 ms page)",
                    t - t_call >= 0.075 and sn is not None and sn["req_start"] <= t_call + 0.01,
                    "stamp %.3f s after the call, req_start %.3f s" % (t - t_call,
                                                                   sn["req_start"] - t_call)))
        C.LF.page = lambda: None
        t, sn = C.timed_page()
        out.append(("an unanswered page is (time, None)", sn is None, repr(sn)))
    finally:
        C.LF.page = real
    return out


class FakeBus:
    """Records send times; stands in for the PCAN under LF.play."""

    def __init__(self):
        self.sent = []

    def send(self, msg, timeout=None):
        import time as _t
        self.sent.append(_t.perf_counter())


def replay_stop_check(stop):
    """Run the real LF.play through StoppableSender on a fake bus.

    Returns (sends before the stop, sends from 50 ms after it to 650 ms).
    stop False = never stopped (the negative control).
    """
    import threading as _th
    import time as _t
    stim = [(k * 0.01, 0x051, bytes(8)) for k in range(10)]
    fb = FakeBus()
    tx = C.StoppableSender(fb)
    th = _th.Thread(target=C.LF.play, args=(tx, stim, 1.5), daemon=True)
    th.start()
    _t.sleep(0.4)
    if stop:
        tx.stop()
    t_stop = _t.perf_counter()
    _t.sleep(0.05)
    n0 = len(fb.sent)
    _t.sleep(0.6)
    return n0, sum(1 for x in fb.sent if x > t_stop + 0.05)


def bsn(lat=True, live=False, st="bus_off", mode=3):
    return {"mode": mode, "abort_latched": lat, "inhibit_live": live, "drv_state": st}


# 0x7F1 on HEAD's schema (byte 0; gi_diag refuses a schema no DBC in git states, and
# these read schema 0 until 2026-10-24, when byte 3 was read by hand).
_S = "%02x" % C.gi_diag.schemas_for().head_version
F_OK = _S + "00009500000000"      # diag_flags = 0x95: bit7 set, bit5 clear
F_LIVE = _S + "0000b500000000"    # bit5 set
F_NOLAT = _S + "00001500000000"   # bit7 clear
LATCH_SAMPLES = [(10.0, bsn(st="running")), (10.2, bsn()), (10.4, bsn()), (25.0, bsn(mode=0))]
B_CASES = [
    ("bus-off, latched, no 0x051 after (the case B shape)", LATCH_SAMPLES, [], [9.9], "PASS"),
    ("a device 0x051 after the latch", LATCH_SAMPLES, [], [9.9, 10.3], "FAIL"),
    ("a page reading live again", LATCH_SAMPLES[:2] + [(10.4, bsn(live=True))], [], [], "FAIL"),
    ("0x7F1 after the latch with bit5 set", LATCH_SAMPLES, [(10.1, 0x7F1, F_LIVE)], [], "FAIL"),
    ("0x7F1 after the latch with bit7 clear", LATCH_SAMPLES, [(10.1, 0x7F1, F_NOLAT)], [], "FAIL"),
    ("0x7F1 after the latch, flags right", LATCH_SAMPLES, [(10.1, 0x7F1, F_OK)], [], "PASS"),
    ("no 0x7F1 and never bus-off", [(10.0, bsn(st="running")), (10.4, bsn(st="running"))], [], [],
     "FAIL"),
]


class FakeClock:
    def __init__(self):
        self.t = 1000.0

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += s


def reset_case(pages, cc=None, post_raises=False, select=None):
    """Run C.reset_to_off against a scripted page sequence (the last repeats)."""
    clk = FakeClock()
    seq = list(pages)
    posts = []
    kw = {} if select is None else {"select": select}

    def page():
        return seq.pop(0) if len(seq) > 1 else seq[0]

    def post(path):
        posts.append(path)
        if post_raises:
            raise OSError("connection reset")
        return True
    try:
        out = C.reset_to_off(cc, page, post, clk.now, clk.sleep, timeout_s=10.0, **kw)
    except Exception as e:          # a crash is reported as a failed check, never a pass
        out = {"ok": "CRASHED", "why": "%s: %s" % (type(e).__name__, e), "how": "", "posted": None}
    return out, posts


class FakeCC:
    def __init__(self):
        self.ser = object()
        self.pulses = 0

    def pulse_rts(self, s):
        self.pulses += 1
        return True


def reset_cases():
    """(label, ok, detail): reset_to_off proves a reset or refuses (2026-10-16)."""
    pg = lambda up, mode=0, lat=False: {"uptime_ms": up, "mode": mode, "abort_latched": lat,
                                        "abort_reason": "error-frame rate exceeded" if lat else ""}
    out = []
    r, posts = reset_case([pg(5000000, 3, True), pg(5001000, 3, True), pg(900)])
    out.append(("no WiCAN console: POSTs /system_reboot, ok on a lower uptime, mode 0, unlatched",
                r["ok"] and posts == ["/system_reboot"] and r["how"].startswith("POST"), r["why"]))
    r, _ = reset_case([pg(5000000), pg(5001000)])
    out.append(("no reset seen (uptime never drops), even unlatched: not ok", r["ok"] is False, r["why"]))
    r, _ = reset_case([pg(5000000, 0, True), pg(800, 0, True)])
    out.append(("reset but still latched: not ok", r["ok"] is False, r["why"]))
    r, _ = reset_case([None, pg(800)])
    out.append(("no page before: a reset cannot be shown, not ok", r["ok"] is False, r["why"]))
    r, _ = reset_case([pg(5000000), pg(800, 3)])
    out.append(("comes back in another mode: not ok", r["ok"] is False, r["why"]))
    r, _ = reset_case([pg(5000000, 0, True), pg(800)], post_raises=True)
    out.append(("the reboot POST's reply dropping is not a failure if the reset shows",
                r["ok"] is True and "OSError" in str(r["posted"]), r["why"]))
    cc = FakeCC()
    r, posts = reset_case([pg(5000000, 0, True), pg(800)], cc=cc)
    out.append(("WiCAN console open: USB-JTAG pulse, no POST, said", r["ok"] and cc.pulses == 1 and posts == []
                and r["how"] == "usb-jtag (WiCAN console)", r["how"]))
    # 2026-11-16: the hotspot rejoined through select() while the page cannot be read.
    calls = []

    def sel(result=(True, "joined")):
        def f():
            calls.append(1)
            if isinstance(result, Exception):
                raise result
            return result
        return f
    r, _ = reset_case([pg(5000000, 0, True)] + [None] * 7 + [pg(900)], select=sel())
    out.append(("rejoin: select() while the page is unread, at most every 5 s, each kept; then shown",
                r["ok"] is True and len(calls) == 2 and [x["after_s"] for x in r["rejoins"]] == [1.0, 6.0]
                and all(x["ok"] is True and x["why"] == "joined" for x in r["rejoins"])
                and "gi_wifi.select" in (r.get("rejoin") or ""),
                (r["why"], len(calls), r.get("rejoins"))))
    calls.clear()
    r, _ = reset_case([pg(5000000), pg(5001000), pg(5002000), pg(900)], select=sel())
    out.append(("rejoin: not called while the page reads", r["ok"] is True and calls == [] and r["rejoins"] == [],
                (len(calls), r.get("rejoins"))))
    calls.clear()
    r, _ = reset_case([pg(5000000)] + [None] * 3 + [pg(900)], select=sel(OSError("adb gone")))
    out.append(("rejoin: a select() that raises is kept, not a crash; the page read decides",
                r["ok"] is True and len(r["rejoins"]) == 1 and r["rejoins"][0]["ok"] is False
                and "OSError" in r["rejoins"][0]["why"], (r["why"], r.get("rejoins"))))
    calls.clear()
    r, _ = reset_case([pg(5000000)] + [None] * 20, select=sel((False, "not joined")))
    out.append(("rejoin: a hotspot never rejoined is not shown, every try kept",
                r["ok"] is False and len(r["rejoins"]) == 2 and all(x["ok"] is False for x in r["rejoins"]),
                (r["why"], r.get("rejoins"))))
    r, _ = reset_case([pg(5000000)] + [None] * 3 + [pg(900)])
    out.append(("rejoin: none without select, and said", r["ok"] is True and r.get("rejoin") is None
                and r["rejoins"] == [], r.get("rejoin")))
    # hotspot_refusal: GI_OTA_SETTINGS needed for --reset-wican, read into HOTSPOT.
    pa = lambda *x: C.build_parser().parse_args(["threshold", "--power", "x", "--jammer", "j"] + list(x))
    saved_h = C.HOTSPOT
    try:
        C.HOTSPOT = "stale"
        why = C.hotspot_refusal(pa(), {})
        out.append(("hotspot: without --reset-wican nothing is read, HOTSPOT None",
                    why is None and C.HOTSPOT is None, (why, C.HOTSPOT)))
        C.HOTSPOT = "stale"
        why = C.hotspot_refusal(pa("--reset-wican"), {})
        out.append(("hotspot: --reset-wican without GI_OTA_SETTINGS refused, HOTSPOT None",
                    why is not None and "GI_OTA_SETTINGS" in why and C.HOTSPOT is None, (why, C.HOTSPOT)))
        why = C.hotspot_refusal(pa("--reset-wican"), {"GI_OTA_SETTINGS": "not json"})
        out.append(("hotspot: GI_OTA_SETTINGS not JSON refused", why is not None and C.HOTSPOT is None, why))
        import gi_wifi as GW
        saved_gw = (GW.from_env, GW.select)
        try:
            got = []
            GW.from_env = lambda environ=None: {"cfg": environ.get("GI_OTA_SETTINGS")}
            GW.select = lambda cfg, be=None: (got.append(cfg), (True, "selected"))[1]
            why = C.hotspot_refusal(pa("--reset-wican"), {"GI_OTA_SETTINGS": "{\"x\": 1}"})
            res = C.HOTSPOT() if callable(C.HOTSPOT) else None
            out.append(("hotspot: a usable block sets HOTSPOT to gi_wifi.select on it",
                        why is None and res == (True, "selected") and got == [{"cfg": "{\"x\": 1}"}],
                        (why, res, got)))
            seen = {}
            saved_r = C.reset_to_off
            try:
                C.reset_to_off = lambda *a, **k: seen.update(k) or {"ok": True}
                C.reset_wican_to_off()
            finally:
                C.reset_to_off = saved_r
            out.append(("hotspot: reset_wican_to_off hands HOTSPOT to reset_to_off as select",
                        seen.get("select") is C.HOTSPOT and C.HOTSPOT is not None, seen))
        finally:
            GW.from_env, GW.select = saved_gw
        # main refuses before the page is read or anything opens
        saved_m = (sys.argv, C.LF.page, os.environ.get("GI_OTA_SETTINGS"))
        pages = []
        try:
            os.environ.pop("GI_OTA_SETTINGS", None)
            # no page: past the refusal main stops at "mode 0" (exit 1), never opening a port
            C.LF.page = lambda: pages.append(1)
            sys.argv = ["x2_jam_cases.py", "threshold", "--power", "x", "--jammer", "j", "--reset-wican"]
            rc = C.main()
        finally:
            sys.argv, C.LF.page = saved_m[0], saved_m[1]
            if saved_m[2] is not None:
                os.environ["GI_OTA_SETTINGS"] = saved_m[2]
        out.append(("hotspot: main exits 2 before the page is read", rc == 2 and pages == [], (rc, pages)))
    finally:
        C.HOTSPOT = saved_h
    # case_threshold must not arm when the reset was not shown.
    saved = (C.reset_wican_to_off, C.arm_live)
    called = []
    try:
        C.reset_wican_to_off = lambda: {"ok": False, "why": "scripted", "after": None}
        def armed(*a, **k):
            called.append(1)
            raise RuntimeError("armed although the reset was not shown")
        C.arm_live = armed
        args = C.build_parser().parse_args(["threshold", "--power", "x", "--jammer", "j", "--arms", "2",
                                            "--reset-wican"])
        rec = {}
        try:
            C.case_threshold(args, rec, None, None)
            err = None
        except RuntimeError as e:
            err = str(e)
        out.append(("threshold: an unshown reset does not arm, arms INCONCLUSIVE",
                    err is None and called == [] and rec.get("verdict") == "INCONCLUSIVE"
                    and [x["judge"]["verdict"] for x in rec["arms"]] == ["INCONCLUSIVE"] * 2,
                    err or rec.get("verdict")))
    finally:
        C.reset_wican_to_off, C.arm_live = saved
    return out



class FakePcan:
    """status() from a script (the last repeats); reset() counted, its answer scripted."""

    def __init__(self, codes, reset_ok=True):
        self.codes = list(codes)
        self.reset_ok = reset_ok
        self.resets = 0

    def status(self):
        return self.codes.pop(0) if len(self.codes) > 1 else self.codes[0]

    def status_string(self):
        return {0: "OK", 16: "BUSOFF"}.get(self.codes[0], "?")

    def reset(self):
        self.resets += 1
        if isinstance(self.reset_ok, Exception):
            raise self.reset_ok
        return self.reset_ok


def pcan_run(codes, recover, reset_ok=True, steps=None):
    """PcanStatus.step over the script, 0.25 s apart on a fake clock."""
    clk = FakeClock()
    bus = FakePcan(codes, reset_ok)
    def reopen(b):      # stands in for pcan_reopen: counted on the bus, its answer scripted
        r = b.reset()
        return r, "fake re-open"
    st = C.PcanStatus(bus, recover=recover, now=clk.now, sleep=clk.sleep, reopen=reopen)
    last, last_reset = object(), None
    try:
        for _ in range(steps or len(codes)):
            last, last_reset = st.step(last, last_reset)
            clk.sleep(0.25)
    except Exception as e:          # a crash is a failed check, never a pass
        return st, bus, "%s: %s" % (type(e).__name__, e)
    return st, bus, None


def pcan_cases():
    """(label, ok, detail): the replay's PCAN recovered after its own bus-off (2026-11-16, B7:
    on Linux PCAN_BUSOFF_AUTORESET is accepted and the channel stays BUSOFF)."""
    out = []
    st, bus, err = pcan_run([0, 16, 16, 16, 16, 16, 16, 0], recover=True)
    out.append(("recover: BUSOFF resets the channel, at most once a second, each kept",
                err is None and bus.resets == 2 and [ok for _, ok, _w in st.reopens] == [True, True]
                and [round(t - 1000.0, 2) for t, _, _w in st.reopens] == [0.25, 1.25]
                and all(w == "fake re-open" for _, _, w in st.reopens),
                (err, bus.resets, st.reopens)))
    out.append(("recover: status changes still kept as before",
                [c for _, c, _ in st.changes] == [0, 16, 0], st.changes))
    st, bus, err = pcan_run([0, 16, 16, 16, 0], recover=False)
    out.append(("no recover: BUSOFF is only recorded", err is None and bus.resets == 0 and st.reopens == [],
                (err, bus.resets)))
    st, bus, err = pcan_run([0, 0, 0, 0], recover=True)
    out.append(("recover: an OK channel is never reset", err is None and bus.resets == 0, bus.resets))
    st, bus, err = pcan_run([16, 16], recover=True, reset_ok=OSError("driver gone"))
    out.append(("recover: a reset that raises is kept, not a crash",
                err is None and len(st.reopens) == 1 and st.reopens[0][1] is False
                and "OSError" in str(st.reopens[0][2]), (err, st.reopens)))
    st, bus, err = pcan_run([16], recover=True, reset_ok=False)
    out.append(("recover: a refused reset is kept as False",
                err is None and len(st.reopens) == 1 and st.reopens[0][1] is False,
                (err, st.reopens)))
    # pcan_reopen against a stand-in PCAN-Basic (the gen-inhibit reviewer's option (a), 2026-11-16)
    from can.interfaces.pcan import pcan as PP

    class Api:
        def __init__(self, answers):
            self.calls, self.answers = [], dict(answers)

        def Uninitialize(self, h):
            self.calls.append(("Uninitialize", h))
            return self.answers.get("un", PP.PCAN_ERROR_OK)

        def Initialize(self, h, rate, hw, io, irq):
            self.calls.append(("Initialize", h, rate, hw, io, irq))
            return self.answers.get("in", PP.PCAN_ERROR_OK)

        def SetValue(self, h, param, value):
            self.calls.append(("SetValue", h, param, value))
            return self.answers.get("sv", PP.PCAN_ERROR_OK)

    class Bus:
        def __init__(self, api):
            self.m_objPCANBasic, self.m_PcanHandle = api, 0x51

    api = Api({})
    ok, why = C.pcan_reopen(Bus(api))
    out.append(("pcan_reopen: Uninitialize, then Initialize as python-can opens 500 kbit, then error frames on",
                ok is True and api.calls == [("Uninitialize", 0x51),
                                             ("Initialize", 0x51, PP.PCAN_BITRATES[500000], PP.PCAN_TYPE_ISA, 0x02A0, 11),
                                             ("SetValue", 0x51, PP.PCAN_ALLOW_ERROR_FRAMES, PP.PCAN_PARAMETER_ON)],
                (ok, why, api.calls)))
    api = Api({"in": 0x1})
    ok, why = C.pcan_reopen(Bus(api))
    out.append(("pcan_reopen: a failed Initialize is not ok, sets nothing, and is named",
                ok is False and [c[0] for c in api.calls] == ["Uninitialize", "Initialize"] and "Initialize 1" in why,
                (ok, why, api.calls)))
    api = Api({"sv": 0x4})
    ok, why = C.pcan_reopen(Bus(api))
    out.append(("pcan_reopen: error frames refused is not ok", ok is False and "error frames 4" in why, (ok, why)))
    api = Api({"un": 0x40000})
    ok, why = C.pcan_reopen(Bus(api))
    out.append(("pcan_reopen: an Uninitialize error is named; Initialize still decides",
                ok is True and "Uninitialize 262144" in why, (ok, why)))
    st = C.PcanStatus(Bus(Api({})), recover=True)
    out.append(("PcanStatus: re-opens with pcan_reopen unless told otherwise", st.reopen is C.pcan_reopen, st.reopen))
    # replay_start hands auto_reset on as recover
    saved = (C.can.Bus, C.LF.build_stimulus, C.LF.play)
    saved_kb = sys.modules.get("kvaser_bus")
    made = []
    try:
        class FakeBusCtor(FakePcan):
            def __init__(self, **kw):
                super().__init__([0])
                self.kw = kw

            def shutdown(self):
                pass
        def not_by_can_bus(**kw):
            raise AssertionError("the PCAN opened by can.Bus %r, not kvaser_bus.pcan_bus" % (kw,))
        C.can.Bus = not_by_can_bus
        # the PCAN by its canctl role (2026-11-18): replay_start opens it through kvaser_bus.pcan_bus
        kb = types.ModuleType("kvaser_bus")
        kb.pcan_bus = lambda **kw: made.append(FakeBusCtor(**kw)) or made[-1]
        saved_kb = sys.modules.get("kvaser_bus")
        sys.modules["kvaser_bus"] = kb
        C.LF.build_stimulus = lambda: []
        C.LF.play = lambda tx, stim, seconds, stats=None: None
        for ar in (True, False):
            pc, th, stats, st, tx = C.replay_start(seconds=0.1, auto_reset=ar)
            C.replay_stop(pc, th, st, tx)
            out.append(("replay_start(auto_reset=%s): PcanStatus recover=%s, auto_reset passed, by role "
                        "(pcan_bus, no channel)" % (ar, ar),
                        st.recover is ar and made[-1].kw.get("auto_reset") is ar and "channel" not in made[-1].kw,
                        (st.recover, made[-1].kw)))
    finally:
        C.can.Bus, C.LF.build_stimulus, C.LF.play = saved
        if saved_kb is None:
            sys.modules.pop("kvaser_bus", None)
        else:
            sys.modules["kvaser_bus"] = saved_kb
    return out


def witness_state_cases():
    """(label, ok, detail): the witness's own controller state (2026-10-16, item 4)."""
    out = []
    out.append(("flags: 0x8 is error_active only", C.kvaser_flags(0x8) == ["error_active"], C.kvaser_flags(0x8)))
    out.append(("flags: 0x3 is bus_off and error_passive", C.kvaser_flags(0x3) == ["bus_off", "error_passive"],
                C.kvaser_flags(0x3)))
    out.append(("flags: an unknown bit is kept as hex", "0x10000" in C.kvaser_flags(0x10008), C.kvaser_flags(0x10008)))
    st = [(10.0, 0, 0, 0, 0x8, 0, 0), (10.1, 120, 128, 0, 0x5, 40, 0), (10.2, 255, 128, 0, 0x2, 900, 1),
          (10.3, 255, 128, 0, 0x2, 900, 1), (10.4, 0, 0, 0, 0x8, 900, 1)]
    w = C.witness_state_summary(st, 10.05, 10.35)
    out.append(("summary: bus_off seen, from the first bus_off sample",
                w["bus_off"] and w["bus_off_from"] == 10.2 and w["bus_off_last"] == 10.3, w))
    out.append(("summary: error_passive and the maxima", w["error_passive"] and w["tec_max"] == 255
                and w["rec_max"] == 128 and w["err_frames_stat_delta"] == 860, w))
    w2 = C.witness_state_summary(st, 10.35, 10.5)
    out.append(("summary: a clean span is not bus_off", w2 and not w2["bus_off"] and not w2["error_passive"], w2))
    out.append(("summary: an unsampled span is None, not healthy", C.witness_state_summary(st, 11, 12) is None, ""))
    out += link_state_cases()
    out += baseline_cases()
    return out


def baseline_cases():
    """B8's baseline (the gen-inhibit reviewer's ruling of 2026-11-20, item 4(iii)): at least 5 s, until the
    stamp check has left pending with at least 20 data frames, at most 15 s, VOID past that."""
    import inspect
    import kvaser_bus as KB
    out = []
    hw = {"state": "hardware", "data_frames_judged": 20}
    out.append(("gate: hardware with 20 judged opens; pending, 19, host_only with 25 judged as stated",
                C.stamp_gate_open(hw) and not C.stamp_gate_open({"state": "pending", "data_frames_judged": 16})
                and not C.stamp_gate_open({"state": "hardware", "data_frames_judged": 19})
                and C.stamp_gate_open({"state": "host_only", "data_frames_judged": 25}), ""))
    out.append(("gate: no stamp check (CANlib) opens", C.stamp_gate_open(None), ""))
    out.append(("gate: still pending, whatever its count, stays shut",
                not C.stamp_gate_open({"state": "pending", "data_frames_judged": 20}), ""))
    out.append(("bounds: 5 s, 15 s, 20 frames", (C.BASELINE_MIN_S, C.BASELINE_MAX_S, C.STAMP_FRAMES) == (5.0, 15.0, 20), ""))

    def run(states):
        """wait_baseline on a fake clock; states: [(from_s, stamp_stats)]."""
        clock = [100.0]
        real = KB.stamp_stats

        def st(_bus):
            el = clock[0] - 100.0
            return [s for t, s in states if el >= t][-1]
        KB.stamp_stats = st
        try:
            return C.wait_baseline(object(), 100.0, clock=lambda: clock[0],
                                   sleep=lambda d: clock.__setitem__(0, clock[0] + d))
        finally:
            KB.stamp_stats = real
    pend = lambda n: {"state": "pending", "data_frames_judged": n, "frames_needed": 20, "error_frames_seen": 3}
    ok, el, s = run([(0.0, pend(0)), (7.9, hw)])
    out.append(("wait: the check decided at 7.9 s -> the baseline ends then (over 5 s)", ok and 7.9 <= el < 8.1, (ok, el)))
    ok, el, s = run([(0.0, hw)])
    out.append(("wait: already decided -> exactly the 5 s minimum", ok and 5.0 <= el < 5.15, (ok, el)))
    ok, el, s = run([(0.0, pend(0)), (14.0, pend(16))])
    out.append(("wait: still pending -> not ok at the 15 s bound, the check as last read", not ok and 15.0 <= el < 15.15
                and s["data_frames_judged"] == 16, (ok, el, s)))
    ok, el, s = run([(0.0, None)])
    out.append(("wait: no stamp check -> 5 s", ok and 5.0 <= el < 5.15, (ok, el)))
    note = C.baseline_void_note(pend(16), 15.04)
    out.append(("void note: the pending counts, how long, the bound",
                note == "B8 baseline: SOCKETCAN: stamp check pending (16 of 20 data frames, 3 error frames ignored) "
                        "after 15.0 s, the 15 s bound".replace("SOCKETCAN", C.WC.SOCKETCAN), note))
    out.append(("void note: a decided check short of 20 says its state and count",
                "stamp check hardware (19 data frames)" in C.baseline_void_note({"state": "hardware",
                                                                                "data_frames_judged": 19}, 15.0), ""))
    src = inspect.getsource(C.arm_busoff)
    i, j = src.find("ok, waited, st = wait_baseline(getattr(wit, \"bus\", None), time.time())"), src.find("ack = train(con")
    r = src.find("raise WC.ReceiptClock(baseline_void_note(st, waited))")
    out.append(("arm_busoff: the baseline waits on the stamp check before the train; past the bound the run is "
                "VOID on its witness clock, no train", 0 < i < r < j and "time.sleep(5.0)" not in src, (i, r, j)))
    return out


def lc(state, bus_off=0, error_passive=0, bus_error=0, restarts=0, tx_packets=0):
    """A kvaser_bus.link_counters() result."""
    c = {"netdev": "kvaser", "state": state}
    c.update({k: 0 for k in C.LINK_DELTAS})
    c.update(bus_off=bus_off, error_passive=error_passive, bus_error=bus_error, restarts=restarts,
             tx_packets=tx_packets)
    return c


def link_state_cases():
    """The witness's state on SocketCAN from its link counters (the gen-inhibit reviewer's ruling of
    2026-11-20, item 4(i)): CANlib's fields read "not available on socketcan", never 0."""
    out = []
    link = [(10.0, lc("ERROR-ACTIVE")), (10.25, lc("ERROR-PASSIVE", error_passive=1, bus_error=40)),
            (10.5, lc("BUS-OFF", bus_off=1, error_passive=1, bus_error=300)),
            (10.75, lc("BUS-OFF", bus_off=1, error_passive=1, bus_error=300)),
            (11.0, lc("ERROR-ACTIVE", bus_off=1, error_passive=1, bus_error=300, restarts=1))]
    w = C.witness_link_summary(link, 10.0, 10.8)
    out.append(("link: bus_off from the first BUS-OFF sample to the last", w and w["bus_off"]
                and w["bus_off_from"] == 10.5 and w["bus_off_last"] == 10.75, w))
    out.append(("link: error_passive, the states seen, the counter deltas", w and w["error_passive"]
                and w["states_seen"] == ["bus-off", "error-active", "error-passive"]
                and w["counter_deltas"]["bus_error"] == 300 and w["counter_deltas"]["bus_off"] == 1
                and w["samples"] == 4 and w["source"] == "socketcan link counters", w))
    na = ("tec_max", "rec_max", "overrun_max", "overruns_stat_delta", "err_frames_stat_delta", "flags_seen")
    out.append(("link: TEC, REC, overruns and flags read 'not available on socketcan', never 0",
                w and all(w[k] == "not available on socketcan" for k in na), {k: w[k] for k in na} if w else w))
    w2 = C.witness_link_summary(link, 10.9, 11.5)
    out.append(("link: a clean span is not bus_off", w2 and not w2["bus_off"] and not w2["error_passive"]
                and w2["counter_deltas"]["restarts"] == 0, w2))
    missed = [(10.0, lc("ERROR-ACTIVE")), (10.25, lc("ERROR-ACTIVE", bus_off=1, restarts=1))]
    w3 = C.witness_link_summary(missed, 10.0, 10.3)
    out.append(("link: a bus-off between samples (its counter up, the state back) is bus_off",
                w3 and w3["bus_off"] and w3["bus_off_from"] == 10.25 and w3["counter_deltas"]["restarts"] == 1, w3))
    w4 = C.witness_link_summary([(10.0, lc("ERROR-ACTIVE", error_passive=2)),
                                 (10.25, lc("ERROR-ACTIVE", error_passive=3))], 10.0, 10.3)
    out.append(("link: an error-passive between samples (its counter up) is error_passive",
                w4 and w4["error_passive"] and not w4["bus_off"], w4))
    w5 = C.witness_link_summary([(10.0, lc("ERROR-ACTIVE", bus_off=4, error_passive=5)),
                                 (10.25, lc("ERROR-ACTIVE", bus_off=4, error_passive=5))], 10.0, 10.3)
    out.append(("link: counters already high at the span's start are not this span's",
                w5 and not w5["bus_off"] and not w5["error_passive"], w5))
    w6 = C.witness_link_summary([(10.0, lc("BUS-OFF", bus_off=1)), (10.25, lc("BUS-OFF", bus_off=1))], 10.0, 10.3)
    out.append(("link: a span that starts bus-off (its counter flat) is bus_off, by the state",
                w6 and w6["bus_off"] and w6["bus_off_from"] == 10.0 and w6["bus_off_last"] == 10.25, w6))
    out.append(("link: an unsampled span is None, not healthy", C.witness_link_summary(link, 12, 13) is None, ""))
    st = [(10.0, 0, 0, 0, 0x8, 0, 0)]
    a, b = C.witness_states(True, st, link, (10.0, 10.8), (9.0, 12.0))
    out.append(("witness_states: on SocketCAN from the link counters", a and a.get("source") and b["samples"] == 5,
                (a, b)))
    a, b = C.witness_states(False, st, link, (9.0, 10.8), (9.0, 12.0))
    out.append(("witness_states: on CANlib from the status", a and "source" not in a and a["samples"] == 1, a))
    out += link_sampler_cases()
    lines = C.livetrain_lines(0, {"judge": {"verdict": "PASS"}, "jam": {"start": 10.0}, "wire": [],
                                  "witness_state_after_jam": w}, {"jam_stop": 10.4})
    out.append(("livetrain line: the SocketCAN state with its states and deltas, TEC/REC not available",
                "bus_off True (from 0.5)" in lines[1] and "counter deltas" in lines[1]
                and "tec/rec/flags not available on socketcan" in lines[1], lines[1]))
    return out


def link_sampler_cases():
    """Witness._sample_link / _sample_status / run on a SocketCAN bus, with kvaser_bus.link_counters faked."""
    import inspect
    import threading
    import kvaser_bus as KB
    out = []
    w = object.__new__(C.Witness)
    w.lock, w.link_status, w.status, w.status_error, w.socketcan = threading.Lock(), [], [], None, True
    real = getattr(KB, "link_counters", None)
    calls = []
    try:
        KB.link_counters = lambda: calls.append(1) or lc("ERROR-ACTIVE")
        w._sample_link()
        w._sample_status()          # on SocketCAN: no CANlib call, nothing recorded, no error
        out.append(("sampler: a link sample is kept with its time; the CANlib path is skipped",
                    len(w.link_status) == 1 and w.link_status[0][1]["state"] == "ERROR-ACTIVE"
                    and w.status == [] and w.status_error is None and calls == [1], (w.link_status, w.status_error)))

        def boom():
            raise KB.KvaserLinkError("link counters kvaser: lack info_xstats.bus_off")
        KB.link_counters = boom
        w._sample_link()
        KB.link_counters = lambda: (_ for _ in ()).throw(OSError("second"))
        w._sample_link()
        out.append(("sampler: a failed sample is recorded, the first failure kept",
                    len(w.link_status) == 1 and w.status_error is not None
                    and w.status_error.startswith("KvaserLinkError: ") and "second" not in w.status_error,
                    w.status_error))
    finally:
        if real is None:
            del KB.link_counters
        else:
            KB.link_counters = real
    src = inspect.getsource(C.Witness.run)
    out.append(("sampler: run starts the link loop in its own thread on SocketCAN",
                "if getattr(self, \"socketcan\", False):\n            threading.Thread(target=self._link_loop" in src, ""))
    loop = inspect.getsource(C.Witness._link_loop)
    out.append(("sampler: the loop samples every LINK_EVERY_S (0.25 s) until stopped",
                "self.stop_flag.wait(LINK_EVERY_S)" in loop and C.LINK_EVERY_S == 0.25, ""))
    return out


def pcan_rec(err_times, slope_ppm=0.0, extra=(), status_reports=0, epoch_stamps=False, kinds=None, rx=()):
    """A PCAN witness record as PcanWitness keeps it: a message every 50 ms over the whole arm
    (95-136 s) and one per error frame. Device stamps run 5000 s behind the true time (x (1 + slope)),
    receipt 1 ms after it; error frames carry id 4 (a bus error), status reports id 0.
    kinds: {error time: (id, data hex)} for error frames of another kind; rx: times of more frames the
    PCAN received."""
    dev = (lambda t: t) if epoch_stamps else (lambda t: (t - 5000.0) * (1.0 + slope_ppm * 1e-6))
    pts, det = [], []
    t = 95.0
    while t < 136.0:
        pts.append((t, t + 0.001, dev(t)))
        t += 0.05
    for t in list(err_times) + list(extra):
        pts.append((t, t + 0.001, dev(t)))
        i, h = (kinds or {}).get(t, (4, "0000"))
        det.append((t + 0.001, i, h, dev(t)))
    for t in rx:
        pts.append((t, t + 0.001, dev(t)))
    for k in range(status_reports):
        det.append((121.0 + k * 0.1 + 0.001, 0, "00007a00", dev(121.0 + k * 0.1)))
    return {"points": pts, "error_detail": det}


def with_err_n(ss, counted):
    """ss with err_n on every page: the device's count of the error times in counted up to the page,
    capped at 200 (spec 11)."""
    return [(t, dict(x, err_n=min(200, sum(1 for e in counted if e < t)))) for t, x in ss]


def two_witness_cases():
    """judge_two (B6 on two witnesses and err_n; the gen-inhibit reviewer, 2026-12-17, after bench run
    1fe2), with the reviewer's two can-fails: both witnesses short of 200 with err_n 200 at the latch
    is a FAIL; one witness missing a pulse the other saw is told apart and judged on the pulses."""
    out = []

    def case(label, ok, detail=""):
        out.append((label, ok, detail))

    class Guarded:
        """The module under test with judge_two guarded: a crash reads as verdict CRASH, so a mutant
        that crashes it is caught by a check here, not lost as a traceback (a crash is not a kill)."""
        M = globals()["C"]

        def __getattr__(self, name):
            return getattr(self.M, name)

        def judge_two(self, *a, **k):
            try:
                return self.M.judge_two(*a, **k)
            except Exception as e:      # noqa: BLE001  a crash is this check's FAIL
                return {"verdict": "CRASH", "why": "%s: %s" % (type(e).__name__, e)}
    C = Guarded()
    full = errs(N, IV)
    miss57 = [t for k, t in enumerate(full, 1) if k != 57]
    miss120 = [t for k, t in enumerate(full, 1) if k != 120]
    late = with_err_n(samples(N, IV, latch_at=119.65), full)
    j = C.judge_two(full, pcan_rec(full), late, PH, N, IV)
    tw = j.get("two_witness") or {}
    case("both witnesses see 200, trip 6 after the 200th: PASS", j["verdict"] == "PASS"
         and tw.get("pulses") == 200 and tw.get("kvaser_missed") == [] and tw.get("pcan_missed") == [], j.get("why"))
    case("the err_n at the latch is recorded (200)", j.get("err_n_at_latch") == 200, j.get("err_n_at_latch"))
    # can-fail B: one witness misses a frame the other sees
    j = C.judge_two(miss57, pcan_rec(full), late, PH, N, IV)
    tw = j.get("two_witness") or {}
    case("CAN-FAIL B: the Kvaser misses pulse 57, the PCAN sees it: PASS on 200 pulses, the miss named",
         j["verdict"] == "PASS" and tw.get("pulses") == 200 and tw.get("kvaser_missed") == [57]
         and tw.get("pcan_missed") == [] and tw.get("kvaser_events") == 199, (j["verdict"], j.get("why"), tw))
    one = C.judge_threshold(miss57, late, PH, N, IV)
    case("... where the Kvaser alone reads a short delivery", one["verdict"] == "INCONCLUSIVE"
         and one.get("why") == C.SHORT_WHY, one.get("why"))
    j = C.judge_two(full, pcan_rec(miss120), late, PH, N, IV)
    case("the PCAN misses pulse 120, the Kvaser sees it: PASS, the miss named", j["verdict"] == "PASS"
         and (j.get("two_witness") or {}).get("pcan_missed") == [120], (j["verdict"], j.get("two_witness")))
    j = C.judge_two(miss57, pcan_rec(full), with_err_n(samples(N, IV, latch_at=117.0), full), PH, N, IV)
    case("one witness short, trip 6 before the 200th pulse: FAIL", j["verdict"] == "FAIL"
         and "before the 200th" in j.get("why", ""), j.get("why"))
    # can-fail A: both witnesses short of 200 and err_n 200 at the latch
    j = C.judge_two(miss57, pcan_rec(miss57), late, PH, N, IV)
    case("CAN-FAIL A: both witnesses miss pulse 57 (199 events), err_n 200 at the latch: FAIL", j["verdict"] == "FAIL"
         and "both witnesses under 200" in j.get("why", "") and "err_n 200" in j.get("why", ""), j.get("why"))
    case("... naming each witness's count", "the Kvaser 199, the PCAN 199, either 199 of 200" in j.get("why", ""),
         j.get("why"))
    j = C.judge_two(miss57, pcan_rec(miss57), with_err_n(samples(N, IV), full), PH, N, IV)
    case("both short, no latch: the short delivery, re-sent (INCONCLUSIVE, SHORT_WHY)",
         j["verdict"] == "INCONCLUSIVE" and j.get("why") == C.SHORT_WHY and C.short_delivery(j), j.get("why"))
    j = C.judge_two(miss57, pcan_rec(miss57), with_err_n(samples(N, IV, latch_at=119.65), miss57[:-1]), PH, N, IV)
    case("both short, a latch with err_n 198: not judged (INCONCLUSIVE, not re-sent)",
         j["verdict"] == "INCONCLUSIVE" and "not judged" in j.get("why", "") and not C.short_delivery(j), j.get("why"))
    j = C.judge_two(miss57, pcan_rec(miss57), samples(N, IV, latch_at=119.65), PH, N, IV)
    case("both short, a latch with no err_n on the page: not judged", j["verdict"] == "INCONCLUSIVE"
         and "err_n None" in j.get("why", ""), j.get("why"))
    j = C.judge_two(miss57, pcan_rec(miss57), with_err_n(samples(N, IV, latch_at=119.65, reason="vcm_fault"), full),
                    PH, N, IV)
    case("both short, another trip latched: FINDING", j["verdict"] == "FINDING", j.get("why"))
    j = C.judge_two(full, pcan_rec(full, slope_ppm=3000.0), late, PH, N, IV)
    case("the PCAN's clock fit over the whole arm outside its bound: not judged, VOID by arm_rulings",
         j["verdict"] == "INCONCLUSIVE" and j.get("why", "").startswith(C.PCAN_CLOCK)
         and C.AR.b6_arm(j["why"]) == C.AR.BENCH, j.get("why"))
    j = C.judge_two(full, pcan_rec(full, epoch_stamps=True), late, PH, N, IV)
    case("the PCAN's stamps on the host clock: not judged", j["verdict"] == "INCONCLUSIVE"
         and j.get("why", "").startswith(C.PCAN_CLOCK), j.get("why"))
    j = C.judge_two(full, None, late, PH, N, IV)
    case("no PCAN record: not judged, named so, VOID by arm_rulings", j["verdict"] == "INCONCLUSIVE"
         and j.get("why", "").startswith(C.PCAN_NONE) and C.AR.b6_arm(j["why"]) == C.AR.BENCH, j.get("why"))
    j = C.judge_two(full, pcan_rec(full), late, PH, N, IV, thread_void="the witness thread died")
    case("the PCAN's read loop died: not judged, VOID by arm_rulings", j["verdict"] == "INCONCLUSIVE"
         and C.AR.b6_arm(j["why"]) == C.AR.BENCH, j.get("why"))
    j = C.judge_two(full, pcan_rec(full, extra=[full[9] + 0.0001]), late, PH, N, IV)
    case("two PCAN error frames 0.1 ms apart are one event (W 200 us): PASS", j["verdict"] == "PASS"
         and (j.get("two_witness") or {}).get("pcan_events") == 200, j.get("two_witness"))
    j = C.judge_two(full, pcan_rec(full, extra=[full[9] + 0.001]), late, PH, N, IV)
    case("two PCAN events 1 ms apart in one pulse: INCONCLUSIVE on delivery, not re-sent",
         j["verdict"] == "INCONCLUSIVE" and j.get("why", "").startswith(C.SHORT_WHY) and not C.short_delivery(j)
         and C.AR.b6_arm(j["why"]) == "inconclusive", j.get("why"))
    j = C.judge_two(full, pcan_rec(full, status_reports=5), late, PH, N, IV)
    case("the PCAN's id-0 status reports are not error events: PASS", j["verdict"] == "PASS"
         and (j.get("two_witness") or {}).get("pcan_events") == 200, j.get("two_witness"))
    ctl = errs(NC, IVC)
    j = C.judge_two(ctl, pcan_rec(ctl), with_err_n(samples(NC, IVC), ctl), PH, NC, IVC)
    case("the control, 199 at 50 ms on both, no latch: PASS", j["verdict"] == "PASS", j.get("why"))
    j = C.judge_two(ctl, pcan_rec(ctl), with_err_n(samples(NC, IVC, latch_at=119.95), ctl), PH, NC, IVC)
    case("the control with a trip 6 latch: FAIL", j["verdict"] == "FAIL", j.get("why"))
    more = errs(210, IV)
    cut = 110.0 + (N - 0.5) * IV
    j = C.judge_two([t for t in more if t < cut], pcan_rec(more), late, PH, N, IV, cut=cut)
    case("--judge-first: the PCAN's frames after the cut are not judged: PASS on 200", j["verdict"] == "PASS"
         and (j.get("two_witness") or {}).get("pulses") == 200, j.get("two_witness"))
    s = C.snapx({"mode": 3, "inhibit_live": True, "err_n": 7, "err_age_ms": 120, "err_burst": 1})
    case("the jammer sampler keeps err_n, err_age_ms and err_burst on every page",
         (s.get("err_n"), s.get("err_age_ms"), s.get("err_burst")) == (7, 120, 1), s)
    return out


SENT_EOF = (2, "001a0000")        # the PCAN's form error in the end of frame of a frame it sent


def sender_only_cases():
    """A pulse on the last bit of a frame's end of frame, an error for its sender only (the gen-inhibit
    reviewer, 2026-12-31, after bench run dc15): count_bounds and judge_bounds through judge_two."""
    out = []

    def case(label, ok, detail=""):
        out.append((label, ok, detail))

    def judge(*a, **k):
        try:
            return C.judge_two(*a, **k)
        except Exception as e:      # noqa: BLE001  a crash is this check's FAIL
            return {"verdict": "CRASH", "why": "%s: %s" % (type(e).__name__, e)}

    full = errs(N, IV)
    miss57 = [t for k, t in enumerate(full, 1) if k != 57]
    t57 = full[56]
    LATCH = 119.65
    trip, none = (lambda counted, at=LATCH, **k: with_err_n(samples(N, IV, latch_at=at, **k), counted)), \
        (lambda counted: with_err_n(samples(N, IV), counted))

    def b(j):
        return j.get("count_bounds") or {}

    # --- a frame the PCAN sent: the Kvaser misses the pulse, the device need not count it
    sent = pcan_rec(full, kinds={t57: SENT_EOF})
    j = judge(miss57, sent, none(miss57), PH, N, IV)
    case("PCAN's end of frame, the Kvaser misses it, err_n 199, no trip: PASS", j["verdict"] == "PASS", j.get("why"))
    case("... bounds 199 to 200, the pulse named with no repeat, no proof that 200 trip",
         (b(j).get("low"), b(j).get("high"), b(j).get("sender_only"), b(j).get("device_end")) == (199, 200, [[57, None]], [])
         and j.get("must_trip") is False, b(j))
    case("... the witnesses and the highest err_n are kept", (j.get("two_witness") or {}).get("kvaser_missed") == [57]
         and j.get("err_n_peak") == 199, j.get("err_n_peak"))
    j = judge(miss57, sent, trip(full), PH, N, IV)
    case("the same pulse counted by the device, err_n 200 and trip 6: PASS", j["verdict"] == "PASS"
         and "err_n 200, trip 6" in j.get("why", ""), j.get("why"))
    j = judge(miss57, sent, none(miss57[:-1]), PH, N, IV)
    case("CAN-FAIL err_n one under the least count: FAIL", j["verdict"] == "FAIL" and "reached 198" in j.get("why", ""), j.get("why"))
    j = judge(miss57, sent, trip(miss57), PH, N, IV)
    case("CAN-FAIL a latch at err_n 199: FAIL", j["verdict"] == "FAIL" and "latched at err_n 199" in j.get("why", ""), j.get("why"))
    j = judge(miss57, sent, none(full), PH, N, IV)
    case("CAN-FAIL no latch at err_n 200: FAIL", j["verdict"] == "FAIL" and "did not latch" in j.get("why", ""), j.get("why"))
    j = judge(miss57, sent, trip(full, at=119.95), PH, N, IV)
    case("CAN-FAIL a latch 0.35 s after err_n 200: FAIL", j["verdict"] == "FAIL" and "did not latch" in j.get("why", ""), j.get("why"))
    j = judge(miss57, sent, req_at(trip(full, at=119.95), 119.8, 119.95, 119.7), PH, N, IV)
    case("... an unlatched page answered late but requested in time: PASS", j["verdict"] == "PASS", j.get("why"))
    j = judge(miss57, sent, trip(full, reason="vcm_fault"), PH, N, IV)
    case("another trip latched: FINDING", j["verdict"] == "FINDING", j.get("why"))
    j = judge(miss57, sent, samples(N, IV, latch_at=LATCH), PH, N, IV)
    case("a page with no err_n: not judged", j["verdict"] == "INCONCLUSIVE" and "no err_n" in j.get("why", "")
         and C.AR.b6_arm(j["why"]) == "inconclusive", j.get("why"))
    j = judge(miss57, sent, with_err_n(samples(N, IV, reset_at=113.0), miss57), PH, N, IV)
    case("a reset while armed stands before the bounds", j["verdict"] == "INCONCLUSIVE"
         and j.get("why", "").startswith("device reset while armed"), j.get("why"))
    wire = [(t57 - 0.0002, 0x639, "0000b193"), (t57 + 0.000056, 0x639, "0000b193")]
    j = judge(miss57, sent, none(miss57), PH, N, IV, wire=wire)
    case("the PCAN's frame on the Kvaser twice: recorded with its id", b(j).get("sender_only") == [[57, 0x639]]
         and j["verdict"] == "PASS", b(j))

    # --- every pulse the device must count stays required
    j = judge(full, sent, none(miss57), PH, N, IV)
    case("CAN-FAIL the Kvaser saw the end-of-frame pulse, the device did not count it: FAIL", j["verdict"] == "FAIL"
         and b(j).get("low") == 200 and j.get("must_trip") is True, (j.get("why"), b(j)))
    # the PCAN's times map 1 ms late here (pcan_rec), so this Kvaser error frame is 50 us after the PCAN's
    after = [t if t != t57 else t + 0.00105 for t in full]
    j = judge(after, sent, none(miss57), PH, N, IV)
    case("CAN-FAIL ... also with the Kvaser's time just after the PCAN's: FAIL", j["verdict"] == "FAIL"
         and b(j).get("low") == 200 and b(j).get("sender_only") == [], (j.get("why"), b(j)))
    for label, kind in (("in the identifier", (4, "01020000")), ("a form error in the ACK delimiter", (2, "001b0000")),
                        ("in the end of frame of a frame the PCAN received", (2, "011a0000")),
                        ("a stuff error, not a form error, in the end of frame", (4, "001a0000"))):
        j = judge(miss57, pcan_rec(full, kinds={t57: kind}), none(miss57), PH, N, IV)
        case("CAN-FAIL the Kvaser misses a pulse %s, not counted: FAIL" % label, j["verdict"] == "FAIL"
             and b(j).get("low") == 200, (j.get("why"), b(j)))
    j = judge(full, pcan_rec(full), trip(full), PH, N, IV)
    case("no such pulse: the least count is 200 and the arm had to trip", j["verdict"] == "PASS"
         and j.get("must_trip") is True and (b(j).get("low"), b(j).get("high")) == (200, 200), b(j))

    # --- a frame the device sent: no witness sees the pulse; its frame twice on the wire is the proof
    pair = [t57 - 12e-6, t57 + 230e-6]
    own = [(t57 + 0.002, 0x051, "080080ff7f0f"), (t57 + 0.002171, 0x051, "080080ff7f0f")]
    j = judge(miss57, pcan_rec(miss57, rx=pair), trip(full), PH, N, IV, wire=own)
    case("the device's frame ends at the pulse and is sent again, err_n 200, trip 6: PASS", j["verdict"] == "PASS"
         and (b(j).get("low"), b(j).get("high"), b(j).get("device_end")) == (199, 200, [[57, 0x051]])
         and j.get("must_trip") is False, (j.get("why"), b(j)))
    j = judge(miss57, pcan_rec(miss57, rx=pair), none(miss57), PH, N, IV, wire=own)
    case("... err_n 199, no trip: PASS", j["verdict"] == "PASS", j.get("why"))
    for label, rx, w in (
            ("not sent again", pair, own[:1]),
            ("no wire at all", pair, None),
            ("the second frame has other data", pair, [own[0], (own[1][0], 0x051, "080080ff7f10")]),
            ("the second frame has another id", pair, [own[0], (own[1][0], 0x054, own[1][2])]),
            ("the second frame 0.4 ms later", pair, [own[0], (own[0][0] + 0.0004, 0x051, own[0][2])]),
            ("the repeat is 30 ms from the pulse", pair, [(t + 0.03, i, h) for t, i, h in own]),
            ("the PCAN received one frame only", pair[:1], own),
            ("the PCAN's frames are 0.1 ms off the pulse", [t57 - 100e-6, t57 + 130e-6], own)):
        j = judge(miss57, pcan_rec(miss57, rx=rx), trip(full), PH, N, IV, wire=w)
        case("CAN-FAIL no witness saw the pulse, %s, err_n 200: FAIL" % label, j["verdict"] == "FAIL"
             and "both witnesses under 200" in j.get("why", "") and b(j).get("unseen_unproven") == [57],
             (j.get("why"), b(j)))
    j = judge(full[:-1], pcan_rec(full[:-1], rx=[full[-1] - 12e-6, full[-1] + 230e-6]), none(full[:-1]), PH, N, IV,
              wire=[(t - t57 + full[-1], i, h) for t, i, h in own])
    case("the train's last pulse unseen: not placed, a short delivery", C.short_delivery(j) and b(j).get("high") == 199, b(j))

    # --- the control: 199 pulses can never reach 200
    ctl = errs(NC, IVC)
    cmiss = [t for k, t in enumerate(ctl, 1) if k != 57]
    crec = pcan_rec(ctl, kinds={ctl[56]: SENT_EOF})
    j = judge(cmiss, crec, with_err_n(samples(NC, IVC), cmiss), PH, NC, IVC)
    case("the control with a sender-only pulse, err_n 198, no trip: PASS", j["verdict"] == "PASS"
         and (b(j).get("low"), b(j).get("high")) == (198, 199), (j.get("why"), b(j)))
    j = judge(cmiss, crec, with_err_n(samples(NC, IVC, latch_at=119.95), ctl), PH, NC, IVC)
    case("... with a trip 6 latch: FAIL", j["verdict"] == "FAIL", j.get("why"))

    # --- lacks_must_trip
    def arm(low, high, verdict="PASS"):
        return {"judge": {"verdict": verdict, "must_trip": low >= 200, "count_bounds": {"low": low, "high": high}}}
    for label, arms, want in (
            ("two arms judged by bounds", [arm(199, 200), arm(199, 200)], True),
            ("one had to trip and did", [arm(199, 200), arm(200, 200)], False),
            ("the one that had to trip was not judged", [arm(199, 200), arm(200, 200, "INCONCLUSIVE")], True),
            ("an arm failed", [arm(199, 200), arm(200, 200, "FAIL")], False),
            ("the controls", [arm(198, 199), arm(199, 199)], False),
            ("an arm with no bounds", [{"judge": {"verdict": "INCONCLUSIVE", "why": "x"}}], False)):
        case("lacks an arm that had to trip: %s: %s" % (label, want), C.lacks_must_trip(arms) is want)
    return out


def main():
    bad = []
    for label, ok, detail in two_witness_cases() + sender_only_cases():
        print("  %-4s two      %-58s %s" % ("ok" if ok else "FAIL", label[:58], str(detail)[:80]))
        if not ok:
            bad.append(label)
    for label, ok, detail in poller_stamp_cases():
        print("  %-4s poller   %-58s %s" % ("ok" if ok else "FAIL", label, detail))
        if not ok:
            bad.append(label)
    for label, ts, want in WINDOW:
        got = C.max_in_window(ts, 10.0)[0]
        ok = got == want
        print("  %-4s helper   max_in_window: %-43s %s" % ("ok" if ok else "FAIL", label[:43], got))
        if not ok:
            bad.append(label)
    for label, e, s, n, iv, want in CASES:
        got = C.judge_threshold(e, s, PH, n, iv)
        ok = got["verdict"] == want
        if label.startswith("abort already latched"):
            ok = ok and "already latched" in got.get("why", "")
        print("  %-4s judge    %-58s %s %s" % ("ok" if ok else "FAIL", label[:58],
                                              got["verdict"], got.get("why", "")[:40]))
        if not ok:
            bad.append(label)
    # max_in_window's second value: the frame that first completes 200 (spec 7's 200, 2026-12-16)
    for label, ts, want in (
            ("200 at 48 ms: the 200th completes", [k * 0.048 for k in range(200)], 199 * 0.048),
            ("199 only: none", [k * 0.048 for k in range(199)], None),
            ("200 spanning exactly 10.0 s: the 200th", [k * (10.0 / 199) for k in range(200)], 10.0),
            ("200 spanning 10.01 s: none", [k * (10.01 / 199) for k in range(200)], None)):
        got = C.max_in_window(ts, 10.0)[1]
        ok = (got is None) if want is None else (got is not None and abs(got - want) < 1e-9)
        print("  %-4s helper   max_in_window: %-43s %s" % ("ok" if ok else "FAIL", label[:43], got))
        if not ok:
            bad.append(label)
    # per_pulse must report bus_error +1 per pulse; pulses 1 s apart, so page reads fall between
    # them (at 48 ms none clears per_pulse's 50 ms slack, and every delta is None)
    got = C.judge_threshold(errs(10, 1.0), samples(10, 1.0, latch_at=119.15), PH, 10, 1.0)
    ok = got["per_pulse"]["bus_error_delta_per_pulse"] == [1] * 10
    print("  %-4s judge    %-58s %s" % ("ok" if ok else "FAIL", "bus_error delta per pulse",
                                       got["per_pulse"]["bus_error_delta_per_pulse"]))
    if not ok:
        bad.append("bus_error deltas")
    # a stalled poll, sent before pulse 3's error frame and returned after it with the
    # count from before it (step 1d a61f n9_lead5 arm 0, 2026-11-05): the judge passes
    # req_start on, so it is not that pulse's "after" reading and the delta stays 1
    ss = [(t, dict(x, drv_bus_error=3, req_start=112.5)) if t == 113.1 else (t, x)
          for t, x in samples(10, 1.0, latch_at=119.15)]
    stalled = [x for t, x in ss if x.get("req_start") == 112.5]
    got = C.judge_threshold(errs(10, 1.0), ss, PH, 10, 1.0)
    ok = len(stalled) == 1 and got["per_pulse"]["bus_error_delta_per_pulse"] == [1] * 10
    print("  %-4s judge    %-58s %s" % ("ok" if ok else "FAIL", "a stalled poll is not the pulse's after reading",
                                       got["per_pulse"]["bus_error_delta_per_pulse"]))
    if not ok:
        bad.append("stalled poll")
    st = [(0.0, {"drv_present": True, "drv_state": "running", "bus_on": True}),
          (0.1, {"drv_present": True, "drv_state": "running", "bus_on": True}),
          (0.5, {"drv_present": True, "drv_state": "bus_off", "bus_on": False}),
          (0.6, None),
          (4.0, {"drv_present": True, "drv_state": "recovering", "bus_on": False}),
          (5.0, {"drv_present": False, "drv_state": None, "bus_on": False})]
    got = C.state_transitions(st, 0.0)
    want = [(0.0, "running", True), (0.5, "bus_off", False), (4.0, "recovering", False),
            (5.0, "drv_null", False)]
    ok = got == want
    print("  %-4s trans    %-58s %s" % ("ok" if ok else "FAIL", "state transitions", got))
    if not ok:
        bad.append("transitions")
    for label, ch, want in [
            ("pcan: ok, then bus-heavy, then bus-off", [(1.0, 0, "ok"), (2.0, 0x8, None),
                                                       (3.0, 0x10, None)], 3.0),
            ("pcan: bus-heavy only", [(1.0, 0, "ok"), (2.0, 0x8, None)], None),
            ("pcan: status unreadable", [(1.0, "status read failed: X", None)], None)]:
        got = C.pcan_bus_off_time(ch)
        ok = got == want
        print("  %-4s pcan     %-58s %s" % ("ok" if ok else "FAIL", label, got))
        if not ok:
            bad.append(label)
    for label, jb, want in [
            ("control: running only", {"page_mismatch_count": 0,
                                       "page_states": {"running": 50}}, True),
            ("control: a bus_off reading", {"page_mismatch_count": 0,
                                            "page_states": {"running": 40, "bus_off": 3}},
             False),
            ("control: a mismatch", {"page_mismatch_count": 1,
                                     "page_states": {"running": 50}}, False)]:
        ok = C.control_ok(jb) is want
        print("  %-4s control  %-58s" % ("ok" if ok else "FAIL", label))
        if not ok:
            bad.append(label)
    n0, late = replay_stop_check(True)
    ok = n0 > 10 and late == 0
    print("  %-4s replay   %-58s before %d, after %d" % ("ok" if ok else "FAIL",
                                                       "stopped replay sends nothing", n0, late))
    if not ok:
        bad.append("replay stop")
    n0, late = replay_stop_check(False)
    ok = late > 10
    print("  %-4s replay   %-58s after %d" % ("ok" if ok else "FAIL",
                                             "control: an unstopped replay keeps sending", late))
    if not ok:
        bad.append("replay control")
    for label, smp, wire, dev, want in B_CASES:
        got = C.judge_b_busoff(smp, wire, dev, 10.0)
        ok = got["verdict"] == want
        if label.startswith("bus-off, latched"):
            ok = ok and got["wire_half"].startswith("not observable: controller bus-off from +0.200")
        print("  %-4s B        %-58s %s %s" % ("ok" if ok else "FAIL", label[:58], got["verdict"],
                                              got["wire_half"][:40]))
        if not ok:
            bad.append(label)
    lv = {"inhibit_live": True}
    nl = {"inhibit_live": False}
    arms = [{"samples": [(1.0, nl), (2.0, lv), (62.0, lv), (63.0, nl)]},
            {"samples": [(1.0, nl), (2.0, None), (3.0, nl)]},
            {"samples": [(5.0, lv), (9.5, lv), (10.0, None)]}]
    got = C.live_totals(arms)
    ok = got == {"arms": 3, "arms_live": 2, "live_s": 64.5}
    print("  %-4s totals   %-58s %s" % ("ok" if ok else "FAIL", "live arms and live seconds", got))
    if not ok:
        bad.append("live totals")
    # drv_summary (arm (i), 2026-10-12)
    def ds(t, live=True, reason="", tec=0, rec=0, txf=0, present=True, st="running"):
        return (t, {"inhibit_live": live, "abort_reason": reason, "drv_present": present,
                    "drv_tec": tec, "drv_rec": rec, "drv_tx_failed": txf, "drv_state": st})
    smp = [ds(1.0, txf=2), ds(1.9, txf=3), ds(2.1, live=False, reason=T6, tec=40, rec=90, txf=3),
           ds(2.5, live=False, reason=T6, tec=136, rec=127, txf=5, st="running"),
           ds(3.0, live=False, reason="bus lost", tec=0, txf=0, present=False, st=None),
           ds(4.0, live=False, reason="bus lost", txf=7, tec=8)]
    got = C.drv_summary(smp, 2.0)
    want = {"tx_failed_before": 3, "tx_failed_after": 7, "max_tec": 136, "max_rec": 127,
            "states": ["None", "running"], "abort_reasons_in_order": [T6, "bus lost"]}
    ok = got == want
    print("  %-4s drv      %-58s %s" % ("ok" if ok else "FAIL",
                                       "tx_failed before/after, worst TEC/REC, reasons in order", got))
    if not ok:
        bad.append("drv_summary")
    got = C.drv_summary([ds(1.0, present=False, st=None)], 2.0)
    ok = got["tx_failed_before"] is None and got["tx_failed_after"] is None and got["max_tec"] is None
    print("  %-4s drv      %-58s %s" % ("ok" if ok else "FAIL", "no driver ever: None, never 0", got))
    if not ok:
        bad.append("drv_summary none")
    # --power is required and recorded as given (2026-10-12)
    try:
        C.build_parser().parse_args(["livetrain"])
        ok = False
    except SystemExit:
        ok = True
    ok = ok and C.build_parser().parse_args(["livetrain", "--power", "12 V", "--jammer", "j"]).power == "12 V"
    print("  %-4s args     %-58s" % ("ok" if ok else "FAIL", "--power required, kept as given"))
    if not ok:
        bad.append("power arg")
    # --jammer is required and recorded as given (2026-11-16: the record named the
    # PlatformIO jammer a89ece8c whatever the X2 ran)
    try:
        C.build_parser().parse_args(["livetrain", "--power", "12 V"])
        ok = False
    except SystemExit:
        ok = True
    print("  %-4s args     %-58s" % ("ok" if ok else "FAIL", "--jammer required"))
    if not ok:
        bad.append("jammer arg required")
    a = C.build_parser().parse_args(["threshold", "--power", "P-text", "--jammer", "row ea762c62044cb5c6"])
    rec = C.session_record(a, "B-build", "D-decoder", {"x2": "dev"})
    for label, ok, got in (
            ("the record's jammer is the one given", rec.get("jammer") == "X2 CAN1, row ea762c62044cb5c6",
             rec.get("jammer")),
            ("the record names no jammer it was not given", "a89ece8c" not in json.dumps(rec), rec.get("jammer")),
            ("the record's power is the one given", rec.get("power") == "P-text", rec.get("power")),
            ("the record keeps build, decoder, devices, case",
             (rec.get("build"), rec.get("decoder"), rec.get("serial_devices"), rec.get("case"))
             == ("B-build", "D-decoder", {"x2": "dev"}, "threshold"), "")):
        print("  %-4s record   %-58s %s" % ("ok" if ok else "FAIL", label, str(got)[:40]))
        if not ok:
            bad.append(label)
    for label, ok, detail in witness_state_cases():
        print("  %-4s witness  %-58s %s" % ("ok" if ok else "FAIL", label[:58], str(detail)[:60]))
        if not ok:
            bad.append(label)
    for label, ok, detail in reset_cases():
        print("  %-4s reset    %-58s %s" % ("ok" if ok else "FAIL", label[:58], detail))
        if not ok:
            bad.append(label)
    for label, ok, detail in pcan_cases():
        print("  %-4s pcan     %-58s %s" % ("ok" if ok else "FAIL", label[:58], detail))
        if not ok:
            bad.append(label)
    print("\n=== %s ===" % ("PASS" if not bad else "FAIL: " + "; ".join(bad)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
