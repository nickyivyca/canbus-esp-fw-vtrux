#!/usr/bin/env python3
"""Test of what stays in wican_txabort_bench.py after the shared probe-analysis move (the gen-inhibit
reviewer's batch of 2026-12-02, item 1), with no bench. The analysis (the echo check, the arguments,
the witness's reading methods, the outcome, the join and the summary) is shared/twai_port's
probe_analysis/txabort_analysis.py, tested there (test_txabort_analysis.py, 56 checks, 39 mutants).
Here, with a stand-in analysis module so the test runs before and after the re-pin writes the
"shared/twai_port" entry:
  - the analysis is loaded through gi_core_pin.use_probe_analysis, before the import, and once;
  - a refused pin refuses the run (exit 2) before the device or an adapter is touched;
  - run_probe sends txabort_analysis.probe_args's arguments joined with "&" after "/gi_txabort?"
    as a POST, and returns txabort_analysis.answer_record's record; an HTTP refusal, no route and
    an answer that is not JSON each stop the run (SystemExit);
  - the witness's reading methods run txabort_analysis.WitnessRows over its rows as they are now,
    under its own name.

    python3.13 -B test_wican_txabort_bench.py [--mutants]
--mutants applies each edit in MUTANTS to a copy in scratch/ and runs this test on it: each must
fail a check. Gen-inhibit tester, 2026-12-02.
"""
import io
import json
import os
import subprocess
import sys
import types
import urllib.error

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.environ.get("TXABORT_BENCH_DIR") or HERE)
sys.path.insert(1, HERE)
import wican_txabort_bench as W  # noqa: E402

fails = []
oks = 0

STAND_IN = '''
calls = []
def probe_args(phase, **kw):
    calls.append(("probe_args", phase, kw))
    sent = dict(kw, phase=phase)
    return sent, ["phase=%s" % phase] + ["%s=%s" % (k, v) for k, v in kw.items()]
def answer_record(sent, rec):
    calls.append(("answer_record", sent, rec))
    return dict(rec, sent=sent, checked=True)
class WitnessRows(object):
    def __init__(self, name, rows=None):
        self.name, self.rows = name, rows
    def errors(self):
        return ("errors", self.name, len(self.rows))
    def fps(self):
        return ("fps", self.name, len(self.rows))
    def trials(self, tag):
        return ("trials", self.name, tag, len(self.rows))
    def id_census(self):
        return ("id_census", self.name, len(self.rows))
'''


def check(name, cond, detail=""):
    global oks
    if cond:
        oks += 1
        print("ok   %s" % name)
    else:
        fails.append(name)
        print("FAIL %s  -- %s" % (name, str(detail)[-300:]))


def main():
    import gi_paths
    base = gi_paths.scratch("test_wican_txabort_bench")
    real_core_pin = sys.modules.get("gi_core_pin")
    saved_path = list(sys.path)
    real_http = W.http
    try:
        probe = os.path.join(base, "probe_analysis")
        os.makedirs(probe)
        with open(os.path.join(probe, "txabort_analysis.py"), "w", encoding="utf-8") as f:
            f.write(STAND_IN)
        seen = []

        class Refused(Exception):
            pass

        def use_ok():
            seen.append(("use", "txabort_analysis" in sys.modules))
            sys.path.insert(0, probe)
            return probe

        # 1. the loader
        sys.modules.pop("txabort_analysis", None)
        sys.modules["gi_core_pin"] = types.SimpleNamespace(use_probe_analysis=use_ok, Refused=Refused)
        W._T[:] = []
        try:
            T = W.analysis()
            T2 = W.analysis()
        except Exception as e:      # noqa: BLE001  the checks below fail on it, not the test
            T = T2 = types.SimpleNamespace(__file__="raised %s: %s" % (type(e).__name__, e), calls=[])
        check("analysis: gi_core_pin.use_probe_analysis is called before the import, the module is the pinned folder's",
              seen == [("use", False)] and os.path.realpath(os.path.dirname(T.__file__)) == os.path.realpath(probe),
              (seen, T.__file__))
        check("analysis: loaded once", T2 is T and len(seen) == 1, seen)

        # 2. run_probe
        posted = []

        def fake_http(path, method="GET", timeout=120.0):
            posted.append((path, method))
            return 200, json.dumps({"query_given": True, "phase": "abort"}).encode()

        W.http = fake_http
        rec = W.run_probe("abort", label="held", gate="rs", reps=20)
        check("run_probe: probe_args's arguments joined with & after /gi_txabort?, as a POST",
              posted == [("/gi_txabort?phase=abort&label=held&gate=rs&reps=20", "POST")], posted)
        check("run_probe: the record is answer_record's, given what was sent",
              rec.get("checked") is True and rec.get("sent") == {"label": "held", "gate": "rs", "reps": 20,
                                                                 "phase": "abort"}
              and [c[0] for c in T.calls] == ["probe_args", "answer_record"], (rec, T.calls))

        def refusing(path, method="GET", timeout=120.0):
            raise urllib.error.HTTPError("http://x" + path, 400, "bad", {}, io.BytesIO(b"no such phase"))

        def unreachable(path, method="GET", timeout=120.0):
            raise urllib.error.URLError("no route")

        def not_json(path, method="GET", timeout=120.0):
            return 200, b"<html>"

        for what, fn, word in (("an HTTP refusal", refusing, "HTTP 400"), ("no route", unreachable, "unreachable"),
                               ("an answer that is not JSON", not_json, "not JSON")):
            W.http = fn
            try:
                W.run_probe("control", label="control")
                got = "returned"
            except SystemExit as e:
                got = str(e)
            except Exception as e:      # noqa: BLE001
                got = "raised %s: %s" % (type(e).__name__, e)
            check("run_probe: %s stops the run (SystemExit, %r)" % (what, word), word in got, got)
        W.http = real_http

        # 3. the witness's reading methods
        w = W.Witness(None, "kvaser")
        w.rows = [(0.0, 0x7FE, b"\x00\x00\xab\x7e", False, False)]
        r1 = w.trials(0x7E)
        w.rows.append((0.1, 0x123, b"", False, False))
        check("witness: trials, errors, fps and id_census are WitnessRows's, over the rows as they are now",
              r1 == ("trials", "kvaser", 0x7E, 1) and w.trials(0x7F) == ("trials", "kvaser", 0x7F, 2)
              and w.errors() == ("errors", "kvaser", 2) and w.fps() == ("fps", "kvaser", 2)
              and w.id_census() == ("id_census", "kvaser", 2), (r1, w.errors(), w.fps(), w.id_census()))

        # 4. a refused pin refuses the run before anything is touched
        def use_refused():
            raise Refused("the checkout ../shared-x/ is missing")

        touched = []
        W.gi_status = lambda: touched.append("gi_status") or {"mode": 0}
        sys.modules["gi_core_pin"] = types.SimpleNamespace(use_probe_analysis=use_refused, Refused=Refused)
        W._T[:] = []
        try:
            rc = W.main(["--phases", "control"])
        except BaseException as e:      # noqa: BLE001  the check below fails on it, not the test
            rc = "raised %s: %s" % (type(e).__name__, e)
        check("a refused pin: exit 2, the device not read", rc == 2 and touched == [], (rc, touched))
        W._T[:] = []
    except Exception as e:      # noqa: BLE001  a failure, not a crash
        check("the loader, run_probe, the witness and main ran without an exception", False,
              "%s: %s" % (type(e).__name__, e))
    finally:
        W.http = real_http
        if real_core_pin is None:
            sys.modules.pop("gi_core_pin", None)
        else:
            sys.modules["gi_core_pin"] = real_core_pin
        sys.modules.pop("txabort_analysis", None)
        sys.path[:] = saved_path
        gi_paths.remove_tree(base)
    print("\n%d ok, %d FAIL" % (oks, len(fails)))
    return 1 if fails else 0


MUTANTS = [
    ("the analysis imported without the pin check", "        gi_core_pin.use_probe_analysis()\n", ""),
    ("the analysis loaded on every call", "    if not _T:\n", "    if True:\n        _T[:] = []\n"),
    ("the arguments not from probe_args", '    q = "&".join(args)\n', '    q = "phase=%s" % phase\n'),
    ("the answer not checked", "    return T.answer_record(sent, rec)\n", "    return rec\n"),
    ("the probe sent as a GET", 'http("/gi_txabort?" + q, method="POST", timeout=300.0)',
     'http("/gi_txabort?" + q, method="GET", timeout=300.0)'),
    ("no route not stopping the run", "    except urllib.error.URLError as e:\n        raise SystemExit(",
     "    except urllib.error.URLError as e:\n        return {}\n        raise SystemExit("),
    ("the witness reads its first rows only", "        return analysis().WitnessRows(self.name, self.rows)\n",
     "        self._first = getattr(self, '_first', None) or list(self.rows)\n"
     "        return analysis().WitnessRows(self.name, self._first)\n"),
    ("a refused pin runs on", "        print(\"REFUSED: the pinned shared/twai_port probe_analysis did not load: %s: %s\" % (type(e).__name__, e))\n        return 2\n",
     "        T = None\n"),
]


def mutants():
    import gi_paths
    src = open(os.path.join(HERE, "wican_txabort_bench.py"), encoding="utf-8", newline="").read()
    if subprocess.run([sys.executable, "-B", os.path.abspath(__file__)], capture_output=True).returncode != 0:
        print("ERROR    control: the unmutated tool fails this test")
        return 1
    print("PASS     control: the unmutated tool passes this test")
    base = gi_paths.scratch("mutants-wican_txabort_bench")
    killed = errors = 0
    try:
        for n, (name, old, new) in enumerate(MUTANTS, 1):
            if src.count(old) != 1:
                print("ERROR    m%d %s: edit matched %d times" % (n, name, src.count(old)))
                errors += 1
                continue
            d = os.path.join(base, "m%d" % n)
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, "wican_txabort_bench.py"), "w", encoding="utf-8", newline="") as f:
                f.write(src.replace(old, new))
            r = subprocess.run([sys.executable, "-B", os.path.abspath(__file__)], capture_output=True, text=True,
                               env=dict(os.environ, TXABORT_BENCH_DIR=d, PYTHONDONTWRITEBYTECODE="1"))
            failed = [l for l in r.stdout.splitlines() if l.startswith("FAIL ")]
            dead = bool(failed) and "Traceback" not in r.stderr
            killed += dead
            print("%s m%d %s%s" % ("KILLED  " if dead else "SURVIVED", n, name,
                                   "  (%s)" % failed[0][:150] if failed else ""))
    finally:
        gi_paths.remove_tree(base)
    print("\n%d of %d killed by a check, %d errors" % (killed, len(MUTANTS), errors))
    return 0 if killed == len(MUTANTS) and not errors else 1


if __name__ == "__main__":
    sys.exit(mutants() if sys.argv[1:] == ["--mutants"] else main())
