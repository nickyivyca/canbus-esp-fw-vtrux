#!/usr/bin/env python3
"""Tests e4_device_calibration.py's --force-on-key, against a fake device page on 127.0.0.1.

    python3.13 -B test_e4_force_on.py              # the checks; exit 1 on a failure
    python3.13 -B test_e4_force_on.py --mutants    # each mutant must fail a check

Gen-inhibit tester, 2026-12-13. Spec 12.4 "force-inhibit", the bench replay; the gen-inhibit
reviewer's order (2026-12-13): arm INHIBIT before the replay, turn force-inhibit on only after the
page reads key_on and before the slice's first shift_lever_pos 4, and record the force request's
time and its reply. Checked:

  ForceOnPoster      no POST before a page read with key_on 1 and key_fresh 1; one POST after it,
                     its send time at or after that read's, before the deadline; the reply and a
                     page read after it recorded; no POST when the key never reads on, reads on
                     but not fresh, or reads on only after the deadline; never raises
  page_flag          true/1 -> 1, false/0 -> 0, anything else or absent -> None
  force_pre_reason   refuses no page, a page without force_inhibit, and force_inhibit 1
  force_args_reason  refuses a deadline of 0, another mode, both arms, --arm-after, --post-schedule
"""
import http.server
import json
import os
import subprocess
import sys
import threading
import time
import types

import gi_paths  # noqa: E402  scratch/ folders

HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = "e4_device_calibration.py"
FAILS = []


def check(label, cond, detail=""):
    print("%s  %s%s" % ("PASS" if cond else "FAIL", label, ("  (%s)" % (detail,)) if detail != "" else ""))
    if not cond:
        FAILS.append(label)


class Device(object):
    """The fake page. key(t) gives (key_on, key_fresh) at t s from start; every request is
    logged as (t, method, path)."""

    def __init__(self, key, delay=0.0):
        self.key = key
        self.delay = delay          # each GET's answer this late (s)
        self.force = 0
        self.log = []
        self.t0 = time.perf_counter()

    def page(self):
        on, fresh = self.key(time.perf_counter() - self.t0)
        return {"mode": 3, "inhibit_live": True, "key_on": on, "key_fresh": fresh,
                "force_inhibit": self.force}


def serve(dev):
    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, body):
            b = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            dev.log.append((time.perf_counter() - dev.t0, "GET", self.path))
            time.sleep(dev.delay)
            self._send(dev.page())

        def do_POST(self):
            dev.log.append((time.perf_counter() - dev.t0, "POST", self.path))
            if self.path == "/gen_inhibit_force?on=1":
                dev.force = 1
            self._send({"force_inhibit": dev.force})

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def run_poster(E4, key, deadline, poll=0.05, delay=0.0):
    dev = Device(key, delay)
    srv = serve(dev)
    E4.HOST = "127.0.0.1:%d" % srv.server_address[1]
    p = E4.ForceOnPoster(deadline, poll_s=poll)
    p.base = time.perf_counter()
    dev.t0 = p.base
    p.start()
    p.join(timeout=deadline + 10)
    srv.shutdown()
    return p, dev


def checks(E4):
    # 1. the key reads on (and fresh) from 0.3 s
    p, dev = run_poster(E4, lambda t: (1, 1) if t >= 0.3 else (0, 0), 2.0)
    posts = [e for e in dev.log if e[1] == "POST"]
    ready = [r for r in p.reads if r[2] == 1 and r[3] == 1]
    check("key on from 0.3 s: posted", p.outcome == "posted", p.outcome)
    check("key on from 0.3 s: one POST, to /gen_inhibit_force?on=1",
          len(posts) == 1 and posts[0][2] == "/gen_inhibit_force?on=1", posts)
    check("key on from 0.3 s: reads before it with the key off", len(p.reads) >= 3
          and all(r[2] == 0 for r in p.reads[:-1]), [r[:4] for r in p.reads])
    check("key on from 0.3 s: the POST only after a read with key_on and key_fresh",
          bool(ready) and posts and posts[0][0] >= 0.3 and p.post_s[0] >= p.key_read_s == ready[0][0],
          (p.key_read_s, p.post_s, posts[:1]))
    check("key on from 0.3 s: sent before the deadline, reply recorded",
          p.post_s and p.post_s[0] < 2.0 and p.post_s[1] >= p.post_s[0] and p.post_http == 200
          and "force_inhibit" in (p.post_body or ""), (p.post_s, p.post_http, p.post_body))
    check("key on from 0.3 s: the page after reads force_inhibit 1", p.after and p.after[2] == 1
          and p.after[0] >= p.post_s[1], p.after)
    f = p.fields()
    check("key on from 0.3 s: fields carry the times and the reply",
          f["post_s"] == p.post_s and f["post_http"] == 200 and f["key_read_s"] == p.key_read_s
          and f["deadline_s"] == 2.0 and f["path"] == "/gen_inhibit_force?on=1", f)

    # 2. key_on but never fresh
    p, dev = run_poster(E4, lambda t: (1, 0), 0.6)
    check("key on, not fresh: no POST", not [e for e in dev.log if e[1] == "POST"] and p.post_s is None,
          dev.log[-2:])
    check("key on, not fresh: outcome says no key_on by the deadline",
          p.outcome == "no key_on before the deadline", p.outcome)

    # 3. the key never on: stops at the deadline
    t0 = time.perf_counter()
    p, dev = run_poster(E4, lambda t: (0, 1), 0.5)
    check("key never on: no POST", not [e for e in dev.log if e[1] == "POST"], dev.log[-2:])
    check("key never on: stopped by the deadline (+0.3 s)", time.perf_counter() - t0 < 0.8 + 0.5,
          round(time.perf_counter() - t0, 3))
    check("key never on: reads every poll period", len(p.reads) >= 5, len(p.reads))

    # 4. the key reads on only after the deadline
    p, dev = run_poster(E4, lambda t: (1, 1) if t >= 0.7 else (0, 1), 0.4)
    check("key on after the deadline: no POST", not [e for e in dev.log if e[1] == "POST"], dev.log[-2:])

    # 4b. a read sent before the deadline shows the key on, but returns after it
    p, dev = run_poster(E4, lambda t: (1, 1), 0.3, delay=0.5)
    check("key read on, the read returned after the deadline: no POST",
          not [e for e in dev.log if e[1] == "POST"] and p.key_read_s is not None
          and p.outcome == "no key_on before the deadline", (p.outcome, dev.log[-2:]))

    # 5. JSON true for the flags
    p, dev = run_poster(E4, lambda t: (True, True), 1.0)
    check("key_on true, key_fresh true: posted", p.outcome == "posted", p.outcome)

    # 6. nothing listens: never raises, no POST
    E4.HOST = "127.0.0.1:9"
    p = E4.ForceOnPoster(0.4, poll_s=0.05)
    p.base = time.perf_counter()
    p.start()
    p.join(timeout=10)
    check("no device: no exception, no POST", p.exc is None and p.post_s is None and p.reads
          and all(r[1] is None for r in p.reads), (p.exc, p.post_s, p.reads[:1]))

    # 7. an exception in the thread (no base set): recorded, not raised
    p = E4.ForceOnPoster(0.4, poll_s=0.05)
    p.start()
    p.join(timeout=10)
    check("an exception: recorded as the outcome, no POST", p.outcome == "exception" and p.exc
          and p.post_s is None, (p.outcome, (p.exc or "")[-80:]))

    for v, want in ((True, 1), (1, 1), (False, 0), (0, 0), ("1", None), (1.0, None), (2, None),
                    (None, None)):
        check("page_flag(%r) -> %r" % (v, want), E4.page_flag({"k": v}, "k") == want,
              E4.page_flag({"k": v}, "k"))
    check("page_flag absent -> None", E4.page_flag({}, "k") is None)

    check("pre: no page refused", E4.force_pre_reason(None) is not None)
    check("pre: no force_inhibit refused", E4.force_pre_reason({"mode": 0}) is not None)
    check("pre: force_inhibit 1 refused", E4.force_pre_reason({"force_inhibit": 1}) is not None)
    check("pre: force_inhibit true refused", E4.force_pre_reason({"force_inhibit": True}) is not None)
    check("pre: force_inhibit 0 accepted", E4.force_pre_reason({"force_inhibit": 0}) is None)

    def a(**kw):
        d = dict(force_on_key=10.7, mode="inhibit", arm="idle", arm_after=None, post_schedule="")
        d.update(kw)
        return types.SimpleNamespace(**d)
    check("args: the asked run accepted", E4.force_args_reason(a()) is None)
    check("args: no --force-on-key, nothing refused", E4.force_args_reason(a(force_on_key=None, arm="both")) is None)
    for label, kw in (("a deadline of 0", {"force_on_key": 0.0}), ("--mode passive", {"mode": "passive"}),
                      ("both arms", {"arm": "both"}), ("--arm-after", {"arm_after": 1.0}),
                      ("--post-schedule", {"post_schedule": "5:1"})):
        check("args: %s refused" % label, E4.force_args_reason(a(**kw)) is not None)


def run_checks(path):
    sys.path.insert(0, os.path.dirname(path))
    import importlib.util
    spec = importlib.util.spec_from_file_location("e4_under_test", path)
    E4 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(E4)
    checks(E4)
    print("\n%d failure(s)" % len(FAILS))
    return 1 if FAILS else 0


MUTANTS = [
    ("key_fresh ignored", '    return page_flag(page, "key_on") == 1 and page_flag(page, "key_fresh") == 1',
     '    return page_flag(page, "key_on") == 1'),
    ("POST on the first read", "                if force_key_ready(page):\n", "                if True:\n"),
    ("the deadline not checked before the POST",
     "                    if t_send >= self.deadline_s:\n                        self.outcome",
     "                    if False:\n                        self.outcome"),
    ("the poll loop never stops", "                if t >= self.deadline_s:\n", "                if False:\n"),
    ("the reply not recorded", "                    self.post_http = st\n", "                    self.post_http = None\n"),
    ("no page read after", '                    st_a, txt_a = gi("/gen_inhibit", timeout=2.0)',
     '                    st_a, txt_a = None, ""'),
    ("a string flag taken as 1", "    if v is True or v == 1 and not isinstance(v, float):",
     "    if v is True or v in (1, \"1\") and not isinstance(v, float):"),
    ("force already on accepted", "    if f != 0:\n        return (\"the page reads force_inhibit",
     "    if f not in (0, 1):\n        return (\"the page reads force_inhibit"),
    ("both arms accepted", '    if args.arm == "both":', '    if False:'),
    ("--arm-after accepted", "    if args.arm_after is not None:\n        return \"--force-on-key arms",
     "    if False:\n        return \"--force-on-key arms"),
    ("the exception raised", "        except Exception:\n            import traceback\n            self.exc",
     "        except ZeroDivisionError:\n            import traceback\n            self.exc"),
]


def mutants():
    base = gi_paths.scratch("mutants-e4_force_on")
    src = open(os.path.join(HERE, TARGET), encoding="utf-8", newline="").read()
    me = open(os.path.abspath(__file__), encoding="utf-8", newline="").read()
    killed = errors = 0
    control_ok = False

    def run(name, text):
        d = os.path.join(base, name)
        os.makedirs(d)
        open(os.path.join(d, TARGET), "w", encoding="utf-8", newline="").write(text)
        open(os.path.join(d, "test_e4_force_on.py"), "w", encoding="utf-8", newline="").write(me)
        # the mutant's own folder first, then this one for every other bench module
        return subprocess.run([sys.executable, "-B", os.path.join(d, "test_e4_force_on.py")],
                              capture_output=True, text=True, cwd=d, timeout=300,
                              env=dict(os.environ, PYTHONPATH=HERE))

    try:
        r = run("control", src)
        control_ok = r.returncode == 0
        print("%s control  (exit %d) %s" % ("PASS    " if control_ok else "FAILED  ", r.returncode,
                                            (r.stdout.strip().splitlines() or [r.stderr[-200:]])[-1]))
        for n, (label, old, new) in enumerate(MUTANTS, 1):
            if src.count(old) != 1:
                print("ERROR    m%d %s: edit matched %d times" % (n, label, src.count(old)))
                errors += 1
                continue
            try:
                r = run("m%d" % n, src.replace(old, new))
                fails = [ln for ln in r.stdout.splitlines() if ln.startswith("FAIL")]
                dead = r.returncode != 0 and bool(fails)
                why = (fails[0] if fails else r.stderr[-150:])[:110]
                rc = r.returncode
            except subprocess.TimeoutExpired:
                dead, why, rc = True, "timed out (300 s)", None
            killed += dead
            print("%s m%d %s  (exit %s; %s)" % ("KILLED  " if dead else "SURVIVED", n, label, rc, why))
    finally:
        gi_paths.remove_tree(base)
    print("\n%d of %d killed by a check, %d errors; the control %s"
          % (killed, len(MUTANTS), errors, "passes" if control_ok else "DOES NOT PASS"))
    return 0 if killed == len(MUTANTS) and not errors and control_ok else 1


if __name__ == "__main__":
    if "--mutants" in sys.argv[1:]:
        sys.exit(mutants())
    sys.exit(run_checks(os.path.join(HERE, TARGET)))
