"""Harness test for q29_wrong_timing's analysis: the per-read counts, the window ratio, the trip 6 latch
times, the WiCAN's and the sender's states, the gaps, and the case table. No bench.

    python3.13 -B gen-inhibit/tools/bench/test_q29_wrong_timing.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
if os.environ.get("Q29_TARGET"):        # --mutants: a copy of the tool with one rule broken
    import importlib.util
    _spec = importlib.util.spec_from_file_location("q29_wrong_timing_t", os.environ["Q29_TARGET"])
    Q = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(Q)
else:
    import q29_wrong_timing as Q                                   # noqa: E402

T0 = 1000.0


def page(t, be, **kw):
    """A read whose request started 20 ms before its response at t."""
    s = {"req_start": t - 0.020, "drv_bus_error": be, "drv_state": "running", "drv_tec": 0, "drv_rec": 0,
         "abort_latched": False, "abort_reason": "", "err_n": 0, "err_burst": False}
    s.update(kw)
    return (t, s)


def series(deltas, start=T0, step=0.1, be0=5):
    """Reads every step; deltas[i] is added to bus_error at read i+1."""
    out, be = [page(start, be0)], be0
    for i, d in enumerate(deltas):
        be += d
        out.append(page(start + (i + 1) * step, be))
    return out


def per_read_checks():
    # reads at 1000.0, .1, .2, .3, .4, .5; certain span of interval i: (t_i + 2 ms, t_{i+1} - 22 ms)
    samples = series([1, 7, 0, 2, 1])
    errs = [T0 + 0.05,          # interval 0: one error, counted once
            T0 + 0.15,          # interval 1: one error, counted 7 times
            # interval 2: no error, no count
            # interval 3: no error, counted 2 (a count with no error frame)
            T0 + 0.45]          # interval 4: one error, counted once
    pr = Q.per_read(samples, errs, T0 - 1, T0 + 1)
    amb_samples = series([1])
    amb = Q.per_read(amb_samples, [T0 + 0.085], T0 - 1, T0 + 1)      # in read 1's span (0.078..0.102)
    fell = Q.per_read(series([-3]), [], T0 - 1, T0 + 1)
    return [
        ("per_read: one error counted once -> '1': 2", pr["counts_for_one_error_frame"] == {"1": 2, "7": 1}),
        ("per_read: three single-error intervals", pr["single_error_intervals"] == 3),
        ("per_read: a zero-error interval with a count is found", pr["zero_error_intervals_counted"] == 1
         and pr["zero_error_counts"] == 2 and pr["zero_error_intervals"] == 2),
        ("per_read: an error in a read's uncertain span drops the interval",
         amb["intervals_ambiguous"] == 1 and amb["intervals_kept"] == 0),
        ("per_read: a falling bus_error is not a count", fell["intervals_bus_error_fell"] == 1
         and fell["intervals_kept"] == 0),
        ("per_read: reads outside [t0, t1] unused", Q.per_read(samples, errs, T0 + 10, T0 + 11)["intervals_kept"] == 0),
    ]


def total_checks():
    samples = series([0, 2, 2, 2, 0, 0])        # reads 1000.0 .. 1000.6
    errs = [T0 + 0.15, T0 + 0.25, T0 + 0.35]
    link = [(T0 - 0.01, {"bus_error": 10}), (T0 + 0.7, {"bus_error": 13})]
    t = Q.window_total(samples, errs, T0 + 0.1, T0 + 0.5, link)
    none = Q.window_total(samples, errs, T0 - 5, T0 + 0.5)
    late = Q.window_total(samples, errs, T0 + 0.1, T0 + 9)
    down = Q.window_total(series([0, -4]), [], T0 + 0.05, T0 + 0.15)
    return [
        ("total: base is the last read at or before t_on", t["base_t"] == T0 + 0.1),
        ("total: end is the first read starting at or after t_end", abs(t["end_req"] - (T0 + 0.58)) < 1e-9),
        ("total: 6 counts for 3 error frames -> ratio 2.0", t["bus_error_delta"] == 6 and t["witness_errors"] == 3
         and t["ratio"] == 2.0 and t["ok"]),
        ("total: the witness link counter differenced too", t["witness_link_bus_error_delta"] == 3),
        ("total: no read before the window -> not ok", not none["ok"] and "before" in none["why"]),
        ("total: no read after the window -> not ok", not late["ok"] and "after" in late["why"]),
        ("total: a falling bus_error -> not ok", not down["ok"] and "re-installed" in down["why"]),
        ("total: no error frame -> ratio None", Q.window_total(series([0, 0]), [], T0, T0 + 0.1)["ratio"] is None),
    ]


def trip6_checks():
    samples = series([0, 1, 1, 8, 0])
    samples[4] = page(T0 + 0.4, samples[4][1]["drv_bus_error"], abort_latched=True,
                      abort_reason="error-frame rate exceeded", err_n=200, err_burst=True)  # spec 7's 200
    samples[5] = page(T0 + 0.5, samples[5][1]["drv_bus_error"], abort_latched=True,
                      abort_reason="error-frame rate exceeded")
    errs = [T0 + 0.15, T0 + 0.25, T0 + 0.35]
    tr = Q.trip6(samples, errs, T0 + 0.1)
    other = series([0, 0])
    other[2] = page(T0 + 0.2, 5, abort_latched=True, abort_reason="0x051 went stale while live")
    to = Q.trip6(other, [T0 + 0.15], T0 + 0.1)
    never = Q.trip6(series([1, 1]), [T0 + 0.05], T0)
    return [
        ("trip6: latched, trip 6 named", tr["latched"] and tr["trip6"]),
        ("trip6: latency max = latched response - first error", tr["latency_s_max"] == 0.25),
        ("trip6: latency min = the read before's request start - first error", tr["latency_s_min"] == 0.13),
        ("trip6: errors before the latch lo 2, hi 3", tr["errors_before_latch"] == {"lo": 2, "hi": 3}),
        ("trip6: err_n and err_burst at the latch kept", tr["err_n_at_latch"] == 200 and tr["err_burst_at_latch"]),
        ("trip6: first err_burst read found", tr["first_err_burst_read_t"] == T0 + 0.4),
        ("trip6: another latch is named, not trip 6", to["latched"] and not to["trip6"]
         and "stale" in to["reason"]),
        ("trip6: never latched", not never["latched"] and never["first_error_t"] == T0 + 0.05),
    ]


def state_checks():
    s = series([0, 0, 0])
    s[1] = page(T0 + 0.1, 5, drv_tec=130, drv_rec=4, err_n=3)
    s[2] = page(T0 + 0.2, 5, drv_state="bus_off", drv_tec=256)
    st = Q.wican_states(s, T0, T0 + 1)
    calm = Q.wican_states(series([0, 0]), T0, T0 + 1)
    warn = series([0])
    warn[1] = page(T0 + 0.1, 5, drv_tec=127, drv_rec=100)
    warned = Q.wican_states(warn, T0, T0 + 1)
    serr = [(T0 + 0.1, 0x200, "0000000000008000"), (T0 + 0.2, 0x200 | 0x04, "0020000000000000"),
            (T0 + 0.3, 0x40, "0000000000000000"), (T0 + 0.5, 0x100, "0000000000000000"),
            (T0 + 0.6, 0x40, "0000000000000000"), (T0 + 9.0, 0x40, "0000000000000000")]
    ss = Q.sender_summary(serr, T0, T0 + 1)
    return [
        ("states: TEC 130 -> error-passive seen", st["error_passive_seen"] and st["max_tec"] == 256),
        ("states: bus_off seen", st["bus_off_seen"] and "bus_off" in st["states"]),
        ("states: err_n max", st["err_n_max"] == 3),
        ("states: a calm controller", not calm["error_passive_seen"] and not calm["bus_off_seen"]
         and calm["states"] == ["running"]),
        ("states: TEC 127 and REC 100 are not error-passive", not warned["error_passive_seen"]),
        ("sender: 2 bus-offs in the window, 1 restart", ss["bus_offs"] == 2 and ss["restarted"] == 1),
        ("sender: worst TEC from the CNT frames' data[6]", ss["max_tec"] == 0x80),
        ("sender: first bus-off 0.3 s in", ss["first_bus_off_s"] == 0.3),
        ("sender: frames outside the window left out", ss["error_frames"] == 5),
    ]


def gap_checks():
    fr = [(T0 + k * 0.01, 0x051, "") for k in range(100) if not 40 <= k < 60] + [(T0 + 0.45, 0x054, "")]
    g = Q.gaps(fr, (0x051,), T0, T0 + 0.99)
    ga = Q.gaps(fr, (0x051, 0x054), T0, T0 + 0.99)
    empty = Q.gaps([], (0x051,), T0, T0 + 1.0)
    return [
        ("gaps: a 210 ms hole in 0x051 is one gap", g["gaps_ge_170ms"] == 1 and g["max_gap_ms"] == 210.0),
        ("gaps: another id inside the hole splits it", ga["gaps_ge_170ms"] == 0),
        ("gaps: no frame at all is one gap the window long", empty["gaps_ge_170ms"] == 1 and empty["frames"] == 0
         and empty["max_gap_ms"] == 1000.0),
    ]


def window_checks():
    on, off = T0 + 10.0, T0 + 20.0
    samples = [page(T0 + 3 + 0.1 * k, 5 + 2 * max(0, min(k, 170) - 70)) for k in range(250)]
    errs = [on + 0.05 + 0.1 * k for k in range(100)]
    fr = [(T0 + 0.01 * k, 0x051, "") for k in range(3000)]
    w = {"case": "p105", "mode": 4, "phases": {"replay_start": T0, "arm_posted": T0 + 3, "on": on, "off": off,
                                                 "mode0_posted": off + 5},
         "samples": samples, "sender_errs": [], "link_status": []}
    a = Q.analyse_window(w, fr, errs)
    never = Q.analyse_window({"phases": {"replay_start": T0}}, fr, errs)
    return [
        ("window: 100 witness error frames in the window", a["witness_errors_window"] == 100
         and a["witness_errors_lead"] == 0 and a["enough_errors"]),
        ("window: 200 counts for 100 error frames -> ratio 2.0", a["total"]["ratio"] == 2.0),
        ("window: trip 6 analysed in PASSIVE", "trip6" in a),
        ("window: no gap in 0x051 at 100 Hz", a["gaps_0x051"]["gaps_ge_170ms"] == 0),
        ("window: canmain never started -> not ok", never == {"ok": False, "why": "the window never started canmain"}),
        ("window: its line prints", "p105 PASSIVE" in Q.window_line(dict(w, analysis=a))),
    ]


def case_checks():
    t = Q.sender_timing(161)
    return [
        ("cases: p166 is canmain +1.05 % against a sender at 161 tq", Q.CASES["p166"] == (Q.P105, 161)),
        ("cases: p105 against the nominal sender", Q.CASES["p105"] == (Q.P105, 160)),
        ("cases: controls at the kernel's timing", Q.CASES["control_nom"][0] == Q.KERNEL == (6, 7, 2, 1, 6)
         and Q.CASES["control_slow"] == (Q.KERNEL, 161)),
        ("cases: canmain's tseg1 (prop + seg1) within its 1..16", all(1 <= c[0][0] + c[0][1] <= 16
                                                                         for c in Q.CASES.values())),
        ("cases: +1.05 % is 48 MHz / (5 x 19)", abs(48e6 / (5 * (1 + sum(Q.P105[:3]))) / 500000 - 1.0105) < 1e-4),
        ("sender timing: 161 quanta at 80 MHz, 0.62 % slow", t.nom_tseg1 + t.nom_tseg2 + 1 == 161
         and abs(t.nbt - 161) < 1e-9 and round((160 / 161 - 1) * 100, 2) == -0.62),
    ]


def errtime_checks():
    """--errtime (2026-12-11): the /gi_errtime fetch after a window."""
    import json
    import tempfile
    import gi_paths
    d = tempfile.mkdtemp(prefix="q29e_", dir=gi_paths.scratch("test_q29_wrong_timing"))
    w = {"case": "p105", "mode": 4}
    calls = []

    def ok(path):
        calls.append(path)
        return 200, '{"probe":"gi_errtime","isr_total":7,"isr_overwritten":0,"isr":[]}'

    def down(path):
        raise OSError("unreachable")
    try:
        s1 = Q.errtime_after(3, w, d, "STAMP", ok)
        f1 = os.path.join(d, "q29_STAMP_errtime_03_p105_PASSIVE.json")
        r1 = json.load(open(f1)) if os.path.exists(f1) else {}
        s2 = Q.errtime_after(4, dict(w, case="p166"), d, "STAMP", lambda p: (200, "not json"))
        try:                        # a raise is this check failing, not the test crashing
            s3 = Q.errtime_after(5, dict(w, case="control_nom", mode=1), d, "STAMP", down)
        except Exception as e:      # noqa: BLE001
            s3 = {"error": "raised %s" % type(e).__name__, "http_status": None}
        f3 = os.path.join(d, "q29_STAMP_errtime_05_control_nom_OBSERVE.json")
        r3 = json.load(open(f3)) if os.path.exists(f3) else {}
    finally:
        gi_paths.remove_tree(d)
    return [
        ("errtime: one GET of /gi_errtime", calls == ["/gi_errtime"]),
        ("errtime: the answer kept in fetch form beside the record, named by window, case and mode",
         r1.get("answer", {}).get("isr_total") == 7 and r1.get("http_status") == 200
         and s1["file"] == "q29_STAMP_errtime_03_p105_PASSIVE.json"),
        ("errtime: the window keeps the ring's totals", s1["isr_total"] == 7 and s1["isr_overwritten"] == 0
         and s1["error"] is None),
        ("errtime: a body that is not JSON kept as text, no totals invented",
         s2["http_status"] == 200 and s2["isr_total"] is None),
        ("errtime: an unreachable device recorded as the error, the file still written",
         s3["error"] == "OSError: unreachable" and s3["http_status"] is None and r3.get("error") == s3["error"]),
    ]


MUTANTS = [
    ("errtime: the wrong path", 'getter("/gi_errtime")', 'getter("/gen_inhibit")'),
    ("errtime: no file", '    with open(os.path.join(out, name), "w", encoding="ascii") as fh:\n        json.dump(rec, fh, indent=1)\n',
     ""),
    ("errtime: totals from the wrong key", '"isr_total": ans.get("isr_total")', '"isr_total": ans.get("isr")'),
    ("errtime: an error raises", '    except Exception as e:      # noqa: BLE001  recorded; the run goes on\n        rec["error"]',
     '    except ValueError as e:\n        rec["error"]'),
]


def mutants():
    import subprocess
    import tempfile
    import gi_paths
    tool = os.path.join(os.path.dirname(os.path.abspath(__file__)), "q29_wrong_timing.py")
    src = open(tool).read()
    d = tempfile.mkdtemp(prefix="q29m_", dir=gi_paths.scratch("test_q29_wrong_timing"))
    caught = 0
    try:
        for name, old, new in MUTANTS:
            if src.count(old) != 1:
                print("NOT APPLIED  %s (%d matches)" % (name, src.count(old)))
                continue
            p = os.path.join(d, "q29_wrong_timing.py")
            open(p, "w").write(src.replace(old, new, 1))
            r = subprocess.run([sys.executable, "-B", os.path.abspath(__file__)], env=dict(os.environ, Q29_TARGET=p),
                               capture_output=True, text=True, timeout=120)
            ok = r.returncode == 1 and "FAIL" in r.stdout and "Traceback" not in r.stderr
            caught += ok
            print("%s  mutant %-40s %s" % ("ok  " if ok else "FAIL", name, "caught" if ok else
                                          "NOT CAUGHT (exit %d)" % r.returncode), flush=True)
    finally:
        gi_paths.remove_tree(d)
    print("\n%d of %d mutants caught" % (caught, len(MUTANTS)))
    return 0 if caught == len(MUTANTS) else 1


def main():
    checks = (per_read_checks() + total_checks() + trip6_checks() + state_checks() + gap_checks()
              + window_checks() + case_checks() + errtime_checks())
    bad = [n for n, ok in checks if not ok]
    for n, ok in checks:
        print("%s %s" % ("ok  " if ok else "FAIL", n))
    print("%d ok, %d failed" % (len(checks) - len(bad), len(bad)))
    return 1 if bad else 0


if __name__ == "__main__":
    if "--mutants" in sys.argv:
        sys.exit(mutants())
    sys.exit(main())
