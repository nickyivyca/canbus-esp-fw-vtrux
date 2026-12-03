#!/usr/bin/env python3
"""Test of what stays in unacked_bench.py (F5 on the bench) after the shared probe-analysis move (the
gen-inhibit reviewer's batch of 2026-12-02, item 1), with no bench. The plan, the echo check, the
processing of each answer, the tables, the control, the rejudge and the restart and stop rules are
shared/twai_port's probe_analysis/unacked_judge.py now, tested there (test_unacked_judge.py, 51
checks and 35 mutants). Here:
  - the analysis is loaded through gi_core_pin.use_probe_analysis, called before the import, and
    once; a refused pin refuses the run (exit 2) before anything else;
  - the query is unacked_judge.call_args joined with "&" after "/gi_txabort?";
  - the node reads only the trial ID unacked_judge names;
  - the rejudge writes <record>_rejudged.json from unacked_judge.rejudge_record and names the
    probe_analysis folder;
  - a call that cannot connect gives no status and its reason, no exception;
  - the start refusals: all shown, the X2 not held, the Kvaser not down, a frame in the quiet.
The analysis is a stand-in module here, so this test runs before and after the re-pin writes the
"shared/twai_port" entry; test_gi_core_pin.py tests the pin itself.

    python3.13 -B test_unacked_bench.py [--mutants]
--mutants applies each edit in MUTANTS to a copy in scratch/ and runs this test on it: each must
fail a check (test_unacked_bench_mutants.py runs it so). Gen-inhibit tester, 2026-11-27; cut to
the transport 2026-12-02.
"""
import json
import os
import shutil
import subprocess
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.environ.get("UNACKED_BENCH_DIR") or HERE)
sys.path.insert(1, HERE)
import unacked_bench as B  # noqa: E402

fails = []
oks = 0


def check(name, cond, detail=""):
    global oks
    if cond:
        oks += 1
        print("ok   %s" % name)
    else:
        fails.append(name)
        print("FAIL %s  -- %s" % (name, str(detail)[-300:]))


def stand_in_judge(folder):
    """A stand-in unacked_judge.py in folder: call_args, TRIAL_ID, PLANS and rejudge_record."""
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "unacked_judge.py"), "w", encoding="utf-8") as f:
        f.write("TRIAL_ID = 0x7FE\nPLANS = {'smoke': {}}\n"
                "def call_args(call):\n    return ['phase=%s' % call['phase'], 'x=1', 'label=%s' % call['label']]\n"
                "def rejudge_record(rec):\n    return dict(rec, tables={'t': 1}, control='passed', rejudged=True)\n")


def main():
    import gi_paths
    base = gi_paths.scratch("test_unacked_bench")
    real_core_pin = sys.modules.get("gi_core_pin")
    saved_path = list(sys.path)
    try:
        # 1. the loader: the pin checked, then the import, once
        probe = os.path.join(base, "probe_analysis")
        stand_in_judge(probe)
        seen = []

        class Refused(Exception):
            pass

        def use_ok():
            seen.append(("use", "unacked_judge" in sys.modules))
            sys.path.insert(0, probe)
            return probe

        sys.modules.pop("unacked_judge", None)
        sys.modules["gi_core_pin"] = types.SimpleNamespace(use_probe_analysis=use_ok, Refused=Refused)
        B._J[:] = []
        try:
            J = B.analysis()
            J2 = B.analysis()
        except Exception as e:      # noqa: BLE001  the checks below fail on it, not the test
            J = J2 = types.SimpleNamespace(__file__="raised %s: %s" % (type(e).__name__, e))
        check("analysis: gi_core_pin.use_probe_analysis is called before the import, and the module is the pinned folder's",
              seen == [("use", False)] and os.path.realpath(os.path.dirname(J.__file__)) == os.path.realpath(probe),
              (seen, getattr(J, "__file__", None)))
        check("analysis: loaded once", J2 is J and len(seen) == 1, seen)

        # 2. the query, the node's ID, the rejudge
        call = {"phase": "m2", "label": "M2a00", "hold_ms": 2000}
        check("the query: unacked_judge.call_args joined with & after /gi_txabort?",
              B.query(call) == "/gi_txabort?phase=m2&x=1&label=M2a00", B.query(call))
        class Msg(object):
            def __init__(self, i, data, err=False):
                self.arbitration_id, self.data, self.is_error_frame = i, data, err

        class FakeBus(object):
            def __init__(self, node, msgs):
                self.node, self.msgs = node, list(msgs)

            def recv(self, timeout=None):
                if not self.msgs:
                    self.node.stop.set()
                    return None
                return self.msgs.pop(0)

        n = B.Node(None)
        n.bus = FakeBus(n, [Msg(0x7FE, b"\x00\x01\xab\x7e"), Msg(0x123, b"\x00\x01\xab\x7e"),
                            Msg(0x7FE, b"\x00\x00\x00\x00", err=True), Msg(0x7FE, b"\x00\x02\xab\x7e")])
        n.run()
        check("the node records only the trial ID unacked_judge names, no error frame",
              n.trial_id == 0x7FE and [h for _t, h in n.rx] == ["0001ab7e", "0002ab7e"], (n.trial_id, n.rx))
        rec_path = os.path.join(base, "unacked_bench_x.json")
        with open(rec_path, "w", encoding="utf-8") as f:
            json.dump({"rows": [{"label": "a"}]}, f)
        rc = B.rejudge(rec_path)
        with open(os.path.join(base, "unacked_bench_x_rejudged.json"), encoding="utf-8") as f:
            nr = json.load(f)
        check("the rejudge: unacked_judge.rejudge_record's record beside the old one, naming probe_analysis",
              rc == 0 and nr.get("rejudged") is True
              and nr.get("rejudged_from") == "unacked_bench_x.json"
              and os.path.realpath(nr.get("probe_analysis", "")) == os.path.realpath(probe), nr)

        # 3. a refused pin refuses the run before anything else
        def use_refused():
            raise Refused("the checkout ../shared-x/ is missing")

        sys.modules["gi_core_pin"] = types.SimpleNamespace(use_probe_analysis=use_refused, Refused=Refused)
        B._J[:] = []
        try:
            rc = B.main(["--plan", "smoke"])
        except BaseException as e:      # noqa: BLE001  the check below fails on it, not the test
            rc = "raised %s: %s" % (type(e).__name__, e)
        check("a refused pin: exit 2, nothing sent", rc == 2, rc)
        B._J[:] = []
    except Exception as e:      # noqa: BLE001  a failure, not a crash
        check("the loader, the query, the node and the rejudge ran without an exception", False,
              "%s: %s" % (type(e).__name__, e))
    finally:
        if real_core_pin is None:
            sys.modules.pop("gi_core_pin", None)
        else:
            sys.modules["gi_core_pin"] = real_core_pin
        sys.modules.pop("unacked_judge", None)
        sys.path[:] = saved_path
        gi_paths.remove_tree(base)

    # 4. a call that cannot connect
    host = B.HOST
    try:
        B.HOST = "127.0.0.1:9"       # nothing listens: refused, as a missing route is
        st, body = B.http_post("/gi_txabort?phase=m1", timeout=2.0)
    except Exception as e:          # noqa: BLE001  the check below fails on it, not the test
        st, body = "raised", str(e)
    finally:
        B.HOST = host
    check("a call that cannot connect gives no status and its reason, no exception", st is None and body, (st, body))

    # 5. start refusals
    good = {"x2_pins_start": "pins: TX (GPIO7) recessive -- read", "kvaser_link_start": {"down": True},
            "quiet_frames": 0}
    check("all shown: no refusal", B.start_refusal(good) is None, B.start_refusal(good))
    check("the X2 not held: refused", B.start_refusal(dict(good, x2_pins_start="pins: TX (GPIO7) driven -- x"))
          is not None, "x2")
    check("the Kvaser not down: refused",
          B.start_refusal(dict(good, kvaser_link_start={"down": False, "error": "up"})) is not None, "kvaser")
    check("a frame in the quiet: refused", B.start_refusal(dict(good, quiet_frames=3)) is not None, "quiet")

    print("\n%d ok, %d FAIL" % (oks, len(fails)))
    return 1 if fails else 0


MUTANTS = [
    ("a frame in the quiet not refused", "    if rec.get(\"quiet_frames\"):\n", "    if False:\n"),
    ("the Kvaser not checked", "    if kl.get(\"down\") is not True:\n", "    if False:\n"),
    ("a refused call raises", "    except (urllib.error.URLError, OSError) as e:", "    except urllib.error.HTTPError as e:"),
    # 2026-12-02: the shared analysis
    ("the analysis imported without the pin check", "        gi_core_pin.use_probe_analysis()\n", ""),
    ("the analysis loaded on every call", "    if not _J:\n", "    if True:\n        _J[:] = []\n"),
    ("the query not from call_args", '    return "/gi_txabort?" + "&".join(analysis().call_args(call))',
     '    return "/gi_txabort?phase=%s&label=%s" % (call["phase"], call["label"])'),
    ("the node reads every ID", "m.arbitration_id == self.trial_id:", "True:"),
    ("the rejudge without the probe_analysis folder",
     '    new["probe_analysis"] = os.path.dirname(os.path.abspath(J.__file__))\n', ""),
    ("a refused pin runs on", "        print(\"REFUSED: the pinned shared/twai_port probe_analysis did not load: %s: %s\" % (type(e).__name__, e))\n        return 2\n",
     "        J = None\n"),
]


def mutants():
    import gi_paths
    src = open(os.path.join(HERE, "unacked_bench.py"), encoding="utf-8", newline="").read()
    if subprocess.run([sys.executable, "-B", os.path.abspath(__file__)], capture_output=True).returncode != 0:
        print("ERROR    control: the unmutated tool fails this test")
        return 1
    print("PASS     control: the unmutated tool passes this test")
    base = gi_paths.scratch("mutants-unacked_bench")
    killed = errors = 0
    try:
        for n, (name, old, new) in enumerate(MUTANTS, 1):
            if src.count(old) != 1:
                print("ERROR    m%d %s: edit matched %d times" % (n, name, src.count(old)))
                errors += 1
                continue
            d = os.path.join(base, "m%d" % n)
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, "unacked_bench.py"), "w", encoding="utf-8", newline="") as f:
                f.write(src.replace(old, new))
            r = subprocess.run([sys.executable, "-B", os.path.abspath(__file__)], capture_output=True, text=True,
                               env=dict(os.environ, UNACKED_BENCH_DIR=d, PYTHONDONTWRITEBYTECODE="1"))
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
