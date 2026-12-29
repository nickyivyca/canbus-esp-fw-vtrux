#!/usr/bin/env python3
"""Tests of page_answer.py and of the bench tools that read the state from /gen_inhibit: a page
without the CAN worker's values (spec 11, "A status reading is one snapshot", 2026-12-29) is not
taken for a reading, and the image it names is still read.

    python3.13 -B gen-inhibit/tools/bench/test_page_answer.py
    python3.13 -B gen-inhibit/tools/bench/test_page_answer.py --mutants

A fake device on a local port answers /gen_inhibit with one of three pages: `full` (an answered
page), `old` (the same without worker_answered, an image from before 2026-12-29) and `none` (the
seven keys of a page without an answer). Every reader below is asked on each. `full` and `old` must
give the state, so that a reader that refuses everything fails; `none` must give no state, no
KeyError and no zero.

  source  every tool here and in the suite that names /gen_inhibit is in one of the two lists
          below, so a new reader is looked at. Tools that keep the page whole, or read fields with
          .get() into a record, show None for what is not there: that is no zero.

--mutants changes one thing at a time in a copy of the tool (PAGE_ANSWER_DIR) and wants a FAIL.
Opens no adapter and asks no WiCAN. Gen-inhibit tester, 2026-12-29.
"""
import contextlib
import http.server
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.environ.get("PAGE_ANSWER_DIR") or HERE
sys.path.insert(0, HERE)
import gi_paths                    # noqa: E402

SHA = "c0" * 32
NONE = {"worker_answered": False, "snapshot_us": 21, "snapshot_us_max": 44, "uptime_ms": 5000, "reset_reason": "SW",
        "elf_sha256": SHA, "boot_sha256": "b0" * 32}
OLD = {"mode": 3, "inhibit_live": True, "uptime_ms": 5000, "reset_reason": "SW", "elf_sha256": SHA, "tx_ok": 7,
       "abort_latched": False, "worker": "armed", "drv": {"state": "running", "rx_missed": 0},
       "self_off": "", "disabled": False}
FULL = dict(OLD, worker_answered=True)
PAGES = {"full": FULL, "old": OLD, "none": NONE}

# The tools that ask page_answer, and the ones that need not: they read only the image's name, keep
# the page whole, or put the fields they find in a record (None when absent).
ASK = {"lowid_flood_skip_bench", "tec_busoff_sweep", "e4_device_calibration", "brownout_sag",
       "autoarm_boot_to_live", "gi_bench_probe", "ota_failpaths_bench", "wican_txabort_bench",
       "wican_autoarm_bench", "ota_guard_raw_probe", "wican_trip_bench", "wican_crank_request_bench"}
NEED_NOT = {"failed_upload_probe", "decide_ceiling", "diag_build_page_check", "full_page_recorder",
            "ota_rollback_rehearsal", "page_state", "spec11_page_check", "x2_jam_cases", "wican_segment_probe",
            "probe_reachability", "diag_flags_trace", "uri_set_probe", "wican_diag_check", "wican_disable_bench",
            "wican_fw_version_check", "wican_keystate_bench", "kvaser_error_frame_capability",
            "txabort_refusal_check", "suite_gen_inhibit",
            # want a mode by its number, so a page with none is their failure or refusal
            "bench_flash_guard", "bench_ota_guard",
            # name the page in their text, and read it through lowid_flood_skip_bench.page() or not at all
            "page_only_baseline", "reset_matrix", "image_elf_sha"}

FAILS = []


def check(label, cond, detail=""):
    print("%s  %s  %s" % ("ok  " if cond else "FAIL", label, " | ".join(str(detail).splitlines())[:150]))
    if not cond:
        FAILS.append(label)


def load(name):
    """The tool from SRC's own file when it is there, else this folder's (the mutants copy one)."""
    p = os.path.join(SRC, name + ".py")
    p = p if os.path.isfile(p) else os.path.join(HERE, name + ".py")
    spec = importlib.util.spec_from_file_location(name, p)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


class Device(http.server.BaseHTTPRequestHandler):
    page = FULL
    asked = []

    def do_GET(self):
        Device.asked.append(self.path)
        body = json.dumps(Device.page).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def got(fn):
    """("value", v) or ("raised", the exception's class name, its text); what it printed apart."""
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            v = fn()
        return ("value", v), out.getvalue()
    except (Exception, SystemExit) as e:        # noqa: BLE001  the reader's answer to the page
        return ("raised", type(e).__name__, str(e)), out.getvalue()


def module():
    PA = load("page_answer")
    check("worker_answered: an answered page", PA.worker_answered(FULL) is True)
    check("worker_answered: a page from before the key", PA.worker_answered(OLD) is True)
    check("worker_answered: a page that says false", PA.worker_answered(NONE) is False)
    check("worker_answered: no page is not the worker's silence", PA.worker_answered(None) is True)
    check("refuse: gives an answered page back", PA.refuse(FULL) is FULL)
    r, _ = got(lambda: PA.refuse(NONE))
    check("refuse: raises NoAnswer, which is a ValueError", r[:2] == ("raised", "NoAnswer")
          and issubclass(PA.NoAnswer, ValueError), r)
    for label, body, want in [("an answered page", json.dumps(FULL), "value"), ("no page", "not json", "value"),
                              ("a trailing fragment", json.dumps(NONE) + "\n{", "raised"),
                              ("no answer", json.dumps(NONE), "raised")]:
        r, _ = got(lambda b=body: PA.refuse_text(b))
        check("refuse_text: %s" % label, r[0] == want and (want == "raised" or r[1] == body), r)


class Rejoin:
    def __init__(self):
        self.n = 0

    def unreadable(self, t):
        self.n += 1


def readers(host):
    """[(name, call, does this answer show the state, does it show that nothing was read)]"""
    LF, TB, E4, BS = (load(n) for n in ("lowid_flood_skip_bench", "tec_busoff_sweep", "e4_device_calibration",
                                        "brownout_sag"))
    AB, GP, OF, AA = (load(n) for n in ("autoarm_boot_to_live", "gi_bench_probe", "ota_failpaths_bench",
                                        "wican_autoarm_bench"))
    OG, TR, CR, TX = (load(n) for n in ("ota_guard_raw_probe", "wican_trip_bench", "wican_crank_request_bench",
                                        "wican_txabort_bench"))
    for m in (LF, TB, E4, AA, TR, CR, TX):
        m.HOST = host
    GP.PS.HOST = host
    E4.time.sleep = lambda s: None          # one module object: time, for every tool here
    sys.modules["lowid_flood_skip_bench"] = LF      # brownout_sag's thread imports it by name

    def brownout():
        pol = BS.Poller()
        pol.start()
        while len(pol.samples) < 2:
            pass
        pol.stop_flag.set()
        pol.join(5)
        return pol.latest()

    def autoarm(page):
        rec, reads, rj = {}, [], Rejoin()
        AB.keep_read(rec, reads, rj, 0.0, 12.5, page)
        return {"rec": rec, "reads": reads, "rejoins": rj.n}

    def mode_is_3(v):
        return isinstance(v, dict) and v.get("mode") == 3

    raised = lambda r: r[:2] == ("raised", "NoAnswer")      # noqa: E731
    is_none = lambda r: r == ("value", None)                # noqa: E731
    state = lambda r: r[0] == "value" and mode_is_3(r[1])   # noqa: E731
    return [
        ("lowid_flood_skip_bench.page", LF.page, state, is_none),
        ("tec_busoff_sweep.page", TB.page, state, is_none),
        ("e4_device_calibration.status", lambda: E4.status(tries=3), state, is_none),
        ("wican_autoarm_bench.status", AA.status, state, is_none),
        ("brownout_sag.Poller", brownout, state, is_none),
        ("gi_bench_probe.device_page", GP.device_page, state,
         lambda r: r[:2] == ("raised", "Refused") and "worker_answered" in r[2]),
        ("ota_failpaths_bench.page", lambda: OF.page(host), state, raised),
        ("ota_guard_raw_probe.page_read", lambda: OG.page_read(host), state,
         lambda r: r[0] == "value" and "worker_answered" in (r[1]["error"] or "")
         and all(r[1][k] is None for k in OG.PAGE_KEEP)),
        ("wican_trip_bench.dev_get", lambda: json.loads(TR.dev_get("/gen_inhibit")), state, raised),
        ("wican_crank_request_bench.dev_get", lambda: json.loads(CR.dev_get("/gen_inhibit")), state, raised),
        ("autoarm_boot_to_live.keep_read", lambda: autoarm(Device.page),
         lambda r: r[0] == "value" and [x[2] for x in r[1]["reads"]] == [3] and not r[1]["rejoins"] and not r[1]["rec"],
         lambda r: r == ("value", {"rec": {"pages_without_the_worker": [12.5]}, "reads": [], "rejoins": 0})),
    ], [("lowid_flood_skip_bench.build_id", lambda: LF.build_id()["elf_sha256"]),
        ("tec_busoff_sweep.build_id", lambda: TB.build_id()["elf_sha256"]),
        ("wican_autoarm_bench.build_id", AA.build_id),
        ("e4_device_calibration.device_identity", lambda: E4.device_identity()[0]),
        ("wican_txabort_bench.device_id", lambda: TX.device_id(TX.gi_status())["elf_sha256"])], LF, E4, TX, autoarm


def tools():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Device)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    host = "127.0.0.1:%d" % srv.server_port
    # the pinned HTTP client takes a host name with a port as any other
    state_readers, id_readers, LF, E4, TX, autoarm = readers(host)
    for kind in ("full", "old", "none"):
        Device.page = PAGES[kind]
        for name, call, is_state, is_unread in state_readers:
            r, said = got(call)
            ok = is_unread(r) if kind == "none" else is_state(r)
            check("%s: %s page -> %s" % (name, kind, "not read" if kind == "none" else "the state"), ok, r)
            if kind == "none" and r == ("value", None) and "brownout" not in name:
                check("%s: says why" % name, "worker_answered false" in said, said)
        for name, call in id_readers:
            r, _ = got(call)
            check("%s: %s page -> the image's name" % (name, kind), r == ("value", SHA), r)
    r = autoarm(None)
    check("autoarm_boot_to_live.keep_read: no page -> the rejoin", r == {"rec": {}, "reads": [], "rejoins": 1}, r)
    check("lowid_flood_skip_bench.NO_ANSWER: one time for its one page", len(LF.NO_ANSWER) == 1, LF.NO_ANSWER)
    Device.page, Device.asked = NONE, []
    got(lambda: E4.status(tries=3))
    check("e4_device_calibration.status: tries again after such a page", len(Device.asked) == 3, Device.asked)

    # the TX-abort bench: refused before it opens an adapter
    argv, sys.argv = sys.argv, ["wican_txabort_bench.py"]
    try:
        TX.analysis = lambda: None
        r, _ = got(TX.main)
    finally:
        sys.argv = argv
    check("wican_txabort_bench: REFUSED, nothing sent", r[:2] == ("raised", "SystemExit") and "REFUSED" in r[2]
          and "worker_answered" in r[2], r)
    check("only /gen_inhibit was asked for", set(Device.asked) == {"/gen_inhibit"}, set(Device.asked))
    srv.shutdown()


def source():
    named = {}
    for d in (HERE, os.path.dirname(HERE)):
        for f in sorted(os.listdir(d)):
            if f.endswith(".py") and not f.startswith(("test_", "_")):
                text = open(os.path.join(d, f), encoding="utf-8").read()
                if re.search(r"""(%s:%d|%s|base_url \+ ")?/gen_inhibit["']""", text):
                    named[f[:-3]] = "page_answer" in text
    asks = {n for n, a in named.items() if a}
    check("source: each tool that names the page is in a list", not set(named) - ASK - NEED_NOT,
          sorted(set(named) - ASK - NEED_NOT))
    check("source: no tool is in both lists", not ASK & NEED_NOT, ASK & NEED_NOT)
    check("source: a tool that need not ask does not", not asks & NEED_NOT, sorted(asks & NEED_NOT))


MUTANTS = [
    ("page_answer.py", 'page.get("worker_answered") is False', 'not page.get("worker_answered")'),
    ("page_answer.py", "    if not worker_answered(page):\n", "    if False:\n"),
    ("page_answer.py", "    refuse(page)\n    return body", "    return body"),
    ("lowid_flood_skip_bench.py", "    if not PA.worker_answered(d):\n", "    if False:\n"),
    ("lowid_flood_skip_bench.py", "        NO_ANSWER.append(time.time())\n", "        NO_ANSWER[:] = [time.time()] * 2\n"),
    ("lowid_flood_skip_bench.py", "    p = any_page()\n", "    p = page()\n"),
    ("tec_busoff_sweep.py", "    if not PA.worker_answered(d):\n", "    if False:\n"),
    ("tec_busoff_sweep.py", "        d = any_page()\n", "        d = page()\n"),
    ("e4_device_calibration.py", "return PA.refuse(json.loads(txt))", "return json.loads(txt)"),
    ("e4_device_calibration.py", '                st = "200, but %s" % e\n', "                return None\n"),
    ("wican_autoarm_bench.py", "    if not PA.worker_answered(page):\n", "    if False:\n"),
    ("wican_autoarm_bench.py", "    page = any_page()\n    sha", "    page = status()\n    sha"),
    ("brownout_sag.py", "isinstance(p, dict) and PA.worker_answered(p)", "isinstance(p, dict)"),
    ("gi_bench_probe.py", "PA.refuse(PS.read_page(8.0))", "PS.read_page(8.0)"),
    ("ota_failpaths_bench.py", "    PA.refuse(pg)\n", ""),
    ("ota_guard_raw_probe.py", "        pg, err = None, PA.WHY\n", "        pass\n"),
    ("wican_trip_bench.py", "PA.refuse_text(body) if", "body if"),
    ("wican_crank_request_bench.py", "PA.refuse_text(body) if", "body if"),
    ("wican_txabort_bench.py", "    if not PA.worker_answered(gi0):\n", "    if False:\n"),
    ("autoarm_boot_to_live.py", "    elif not PA.worker_answered(p):\n", "    elif False:\n"),
    ("autoarm_boot_to_live.py", '        rec.setdefault("pages_without_the_worker", []).append(t)\n',
     "        rejoin.unreadable(t_start)\n"),
]


def mutants():
    base = gi_paths.scratch("page-answer-mutants", start=HERE)
    left = 0
    for n, (f, old, new) in enumerate([(None, "", "")] + MUTANTS):
        d = os.path.join(base, "m%d" % n)
        os.makedirs(d)
        if f:
            text = open(os.path.join(HERE, f), encoding="utf-8").read()
            if text.count(old) != 1:
                print("ERROR    m%d %s: the edit matched %d times" % (n, f, text.count(old)))
                left += 1
                continue
            with open(os.path.join(d, f), "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text.replace(old, new))
        r = subprocess.run([sys.executable, "-B", os.path.abspath(__file__)], capture_output=True, text=True,
                           timeout=300, env=dict(os.environ, PAGE_ANSWER_DIR=d))
        fails = [x for x in r.stdout.splitlines() if x.startswith("FAIL")]
        if not f:
            print("%s control (exit %d, %d FAIL)" % ("ok      " if r.returncode == 0 and not fails else "ERROR   ",
                                                     r.returncode, len(fails)))
            if r.returncode or fails:
                print((r.stdout + r.stderr)[-1500:])
                return 1
            continue
        killed = r.returncode == 1 and bool(fails)
        left += not killed
        print("%s m%d %s: %r -> %r  (%s)" % ("KILLED  " if killed else "SURVIVED", n, f, old.strip()[:50],
                                             new.strip()[:40], fails[0][:110] if fails else "exit %d" % r.returncode))
        sys.stdout.flush()
        shutil.rmtree(d)
    print("%d of %d killed by a check" % (len(MUTANTS) - left, len(MUTANTS)))
    return 1 if left else 0


def main():
    if "--mutants" in sys.argv[1:]:
        return mutants()
    module()
    tools()
    source()
    print("\n%s" % ("%d FAILED: %s" % (len(FAILS), "; ".join(FAILS)) if FAILS else "all ok"))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
