#!/usr/bin/env python3
"""Tests the raw-POST path of e4_device_calibration.py (--post-raw-timeout, --post-chain).

    py -3.14 test_e4_rawpost.py          # exits 1 on any failure

Added 2026-10-14 with the path itself (reviewer: the missing INHIBIT reply from
OBSERVE). The raw request is shared/bench's http_probe.raw_request from shared/bench
2026.12.04.2 (gen-inhibit's raw_http_probe.py before; batch 2026-12-03, group (b) item 10),
tested there by tests/test_http_probe.py. The local fake server below came from the
removed test_raw_http_probe.py, unchanged, with the cases this test uses. Checked here,
against that fake server:

  reply_failed      a clean complete 200 with a JSON body is not a failure; a
                    reset, a cut body, a bad Content-Length, a non-JSON body, a
                    bad status line or no reply each is
  ModePoster        records the raw reply, its HTTP status, and on a failed reply
                    a fresh GET; never raises (the 2026-10-12 thread did)
  schedule_due      with --post-chain the next POST waits for the previous one;
                    without it, it does not
  parse_netstat     keeps the device's rows only, by host, not by prefix
  run_arm wiring    arms now, or defers to a poster, by --arm-after alone; the
                    pre-replay page read by --post-raw-timeout alone (2026-10-16)
  http_probe        the poster's raw request is the pinned shared/bench one
"""

import os
import socket
import struct
import sys
import threading
import time
import types

import e4_device_calibration as E4

FAILS = []

GOOD = b'{"mode":3,"inhibit_live":true,"uptime_ms":1234}'


def reply(body, cl=None, extra=b""):
    cl = len(body) if cl is None else cl
    head = (b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
            b"Content-Length: %d\r\n" % cl) + extra + b"\r\n"
    return head + body


CASES = {
    # name: list of actions after reading the request
    "good":          [("send", reply(GOOD)), ("fin",)],
    "late_2s":       [("sleep", 2.0), ("send", reply(GOOD)), ("fin",)],
    "rst_no_reply":  [("rst",)],
    "fin_no_reply":  [("fin",)],
    "cl_longer":     [("send", reply(GOOD, cl=len(GOOD) + 40)), ("fin",)],
    "cl_shorter":    [("send", reply(GOOD, cl=len(GOOD) - 10)), ("fin",)],
    "cut_mid_json_cl":   [("send", reply(GOOD)[:-20]), ("fin",)],
    "cut_mid_json_nocl": [("send", b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n"
                           + GOOD[:20]), ("fin",)],
    # The pause lets the probe read the bytes first: on Windows a RST that lands
    # while data sits unread in the receive buffer discards it, so without the
    # pause the case races between "partial body, then RST" and "RST, no bytes".
    "cut_then_rst":  [("send", reply(GOOD)[:-20]), ("sleep", 0.3), ("rst",)],
    "no_reply_open": [("sleep", 3.0), ("fin",)],
    "garbage_status": [("send", b"HTTX/9 what\r\n\r\n"), ("fin",)],
    "complete_open": [("send", reply(GOOD)), ("sleep", 3.0), ("fin",)],
    "chunked_cut":   [("send", b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n"
                           b"%x\r\n" % len(GOOD) + GOOD[:10]), ("fin",)],
}


class Fake(threading.Thread):
    """A local HTTP server that reads one request, then plays its actions."""

    def __init__(self, actions):
        threading.Thread.__init__(self, daemon=True)
        self.actions = actions
        self.ls = socket.socket()
        self.ls.bind(("127.0.0.1", 0))
        self.ls.listen(1)
        self.port = self.ls.getsockname()[1]
        self.request = b""

    def run(self):
        c, _ = self.ls.accept()
        while b"\r\n\r\n" not in self.request:
            d = c.recv(4096)
            if not d:
                break
            self.request += d
        for a in self.actions:
            if a[0] == "send":
                c.sendall(a[1])
            elif a[0] == "sleep":
                time.sleep(a[1])
            elif a[0] == "fin":
                c.shutdown(socket.SHUT_WR)
                time.sleep(0.3)
                c.close()
            elif a[0] == "rst":
                c.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                c.close()
        self.ls.close()


HP = E4.http_probe()        # the pinned shared/bench http_probe, as the poster takes it


def probe(name, timeout=5.0, **kw):
    f = Fake(CASES[name])
    f.start()
    r = HP.raw_request("127.0.0.1", "/gen_inhibit_set?mode=3&offset=500", timeout=timeout,
                       port=f.port, base=time.perf_counter(), **kw)
    f.join(timeout=10)
    return r, f


def check(label, cond, detail=""):
    print("%s  %s%s" % ("PASS" if cond else "FAIL", label, ("  (%s)" % (detail,)) if detail != "" else ""))
    if not cond:
        FAILS.append(label)


def raw_case(name, timeout=3.0):
    r, _ = probe(name, timeout=timeout)
    return r


def run_poster(post_case, get_case="good", timeout=3.0):
    f_post = Fake(CASES[post_case])
    f_get = Fake(CASES[get_case])
    f_post.start()
    f_get.start()
    calls = []
    real = HP.raw_request

    def routed(host, path, timeout=30.0, method="POST", port=80, base=0.0, **kw):
        calls.append((method, path))
        p = f_post.port if method == "POST" else f_get.port
        return real(host, path, timeout=timeout, method=method, port=p, base=base, **kw)

    saved_hp = E4.http_probe
    E4.http_probe = lambda: types.SimpleNamespace(raw_request=routed)
    real_gi = E4.gi

    def page(path, method="GET", timeout=6.0):      # the page read after the reply (topic (E))
        calls.append(("page", path))
        return PAGE_REPLY

    E4.gi = page
    # The poster's raw timeout is this call's (2026-11-12). It was main()'s 3.0 s for every
    # case, so the silent case's 1.0 sized only the join, and its timeout raced the fake's
    # 3.0 s hold and FIN: on Linux the FIN won ("fin", not "timeout").
    saved = E4.POST_RAW_TIMEOUT
    E4.POST_RAW_TIMEOUT = timeout
    try:
        p = E4.ModePoster(3)
        p.base = time.perf_counter()
        p.start()
        p.join(timeout=4 * timeout + 10)
    finally:
        E4.http_probe = saved_hp
        E4.gi = real_gi
        E4.POST_RAW_TIMEOUT = saved
    return p, calls


PAGE_REPLY = (200, '{"mode": 3, "self_off": "", "drv": {"msgs_to_rx": 2, "rx_missed": 0}, "ssid": "FAKE_SSID_VALUE"}')


class _Stop(Exception):
    pass


def run_arm_wiring(arm_after, raw_timeout):
    """Drive run_arm with fakes as far as the witness start; return what it did."""
    did = {"calls": [], "posters": []}

    class Bus:
        def __init__(self, **kw):
            pass

        def recv(self, timeout=0.0):
            return None

    class Can:
        pass
    fake_can = Can()
    fake_can.Bus = Bus
    fake_can.Message = lambda **kw: kw

    def gi(path, method="GET", timeout=None):
        did["calls"].append((method, path))
        return 200, "{}"

    class Poster:
        def __init__(self, mode):
            did["posters"].append(mode)

    def witness(*a, **kw):
        raise _Stop()

    # run_arm opens the Kvaser through kvaser_bus (2026-11-12), which imports the real can, not
    # E4.can: without this fake the test opened the bench's real Kvaser (the opener's dev run,
    # 2026-11-12 01:26-01:48).
    did["kvaser_opens"] = []
    fake_kb = types.ModuleType("kvaser_bus")

    class FakeKvaser(Bus):
        pass

    def kvaser_bus(**kw):
        did["kvaser_opens"].append(kw)
        return FakeKvaser()
    fake_kb.kvaser_bus = kvaser_bus
    # the PCAN by its canctl role (2026-11-18): run_arm opens it through kvaser_bus.pcan_bus
    did["pcan_opens"] = []

    fake_pcan = Bus      # not called Bus here: test_kvaser_bus's scan reads Bus(...) as an open

    def pcan_bus(**kw):
        did["pcan_opens"].append(kw)
        return fake_pcan()
    fake_kb.pcan_bus = pcan_bus
    saved_kb = sys.modules.get("kvaser_bus")
    sys.modules["kvaser_bus"] = fake_kb

    # the arm's witness is ArmWitness (proc_witness.ProcWitness, 2026-11-19); Witness is the thread class
    saved = {k: getattr(E4, k) for k in ("can", "gi", "ModePoster", "ArmWitness", "device_sockets",
                                         "ARM_AFTER_S", "POST_RAW_TIMEOUT")}
    saved_sleep = E4.time.sleep
    try:
        E4.can, E4.gi, E4.ModePoster, E4.ArmWitness = fake_can, gi, Poster, witness
        E4.device_sockets = lambda: []
        E4.ARM_AFTER_S, E4.POST_RAW_TIMEOUT = arm_after, raw_timeout
        E4.time.sleep = lambda s: None
        try:
            E4.run_arm("idle", [], False, {}, mode=3)
            did["reached_witness"] = False
        except _Stop:
            did["reached_witness"] = True
    finally:
        for k, v in saved.items():
            setattr(E4, k, v)
        E4.time.sleep = saved_sleep
        if saved_kb is None:
            sys.modules.pop("kvaser_bus", None)
        else:
            sys.modules["kvaser_bus"] = saved_kb
    return did


def check_run_arm_wiring():
    """2026-10-16: the arm's if/else had been split by the pre-read block, so a run
    with neither flag crashed after arming and one with both never deferred."""
    for arm_after, raw, posts_now, deferred, pre_get in [
            (None, None, True, False, False),
            (None, 3.0, True, False, True),
            (5.0, None, False, True, False),
            (5.0, 3.0, False, True, True)]:
        tag = "run_arm(arm_after=%s, raw=%s)" % (arm_after, raw)
        try:
            d = run_arm_wiring(arm_after, raw)
        except Exception as e:      # the 2026-10-16 crash was a TypeError here
            check(tag + ": runs to the witness", False, repr(e))
            continue
        posts = [c for c in d["calls"] if c[0] == "POST"]
        gets = [c for c in d["calls"] if c[0] == "GET"]
        check(tag + ": runs to the witness", d["reached_witness"])
        check(tag + ": the Kvaser opened once, through the fake kvaser_bus (no real adapter)",
              len(d["kvaser_opens"]) == 1, d["kvaser_opens"])
        check(tag + ": the PCAN opened once, through the fake kvaser_bus.pcan_bus by role (no channel)",
              len(d["pcan_opens"]) == 1 and "channel" not in d["pcan_opens"][0], d["pcan_opens"])
        check(tag + ": %s POST before the replay" % ("one" if posts_now else "no"),
              len(posts) == (1 if posts_now else 0), posts)
        check(tag + ": %s deferred poster" % ("one" if deferred else "no"),
              d["posters"] == ([3] if deferred else []), d["posters"])
        check(tag + ": pre-replay page read %s" % ("made" if pre_get else "not made"),
              len(gets) == (1 if pre_get else 0), gets)


def main():
    E4.HOST = "127.0.0.1"
    E4.POST_RAW_TIMEOUT = 3.0

    # reply_failed
    for name, want in [("good", False), ("late_2s", False), ("complete_open", False),
                       ("rst_no_reply", True), ("fin_no_reply", True), ("cl_longer", True),
                       ("cl_shorter", True), ("cut_mid_json_cl", True), ("cut_mid_json_nocl", True),
                       ("cut_then_rst", True), ("garbage_status", True), ("chunked_cut", True)]:
        r = raw_case(name)
        check("reply_failed(%s) is %s" % (name, want), E4.reply_failed(r) is want, r["ending"])
    r = raw_case("good")
    r2 = dict(r, status_line="HTTP/1.1 500 Internal Server Error")
    check("reply_failed: a complete 500 is a failure", E4.reply_failed(r2) is True)
    check("reply_failed(None) is True", E4.reply_failed(None) is True)
    # The ending alone must decide it: a clean body that ended in a RST or a timeout.
    for ending in ("rst", "timeout", "connect_error"):
        check("reply_failed: a good body ending %s is a failure" % ending,
              E4.reply_failed(dict(r, ending=ending)) is True)

    # ModePoster, good reply: no follow-up.
    p, calls = run_poster("good")
    check("poster good: status 200", p.status == 200, p.status)
    check("poster good: raw recorded, ending fin", p.raw is not None and p.raw["ending"] == "fin")
    check("poster good: no follow-up GET; the page read once, after the POST",
          p.followup is None and calls == [("POST", "/gen_inhibit_set?mode=3&offset=500"), ("page", "/gen_inhibit")], calls)
    pa = p.page_after or {}
    check("poster good: the page after the reply kept: mode, msgs_to_rx, rx_missed, its send after the reply's end",
          pa.get("http") == 200 and pa.get("mode") == 3 and pa.get("msgs_to_rx") == 2 and pa.get("rx_missed") == 0
          and pa.get("error") is None and pa.get("t_sent") is not None and pa["t_sent"] >= p.raw["t_end"]
          and pa["t_answered"] >= pa["t_sent"], (pa, p.raw.get("t_end")))
    check("poster good: no other page field kept", "FAKE_SSID_VALUE" not in repr(pa), pa)
    check("poster good: t_end is the raw t_end", p.t_end == p.raw["t_end"])
    check("poster good: no exception", p.exc is None, p.exc)
    check("poster good: sockets recorded before and after",
          p.sockets_before is not None and p.sockets_after is not None)

    # ModePoster, cut reply: a follow-up GET on a new connection.
    p, calls = run_poster("cut_mid_json_cl")
    check("poster cut: follow-up GET made", p.followup is not None and calls[-1] == ("GET", "/gen_inhibit"), calls)
    check("poster cut: follow-up answered", p.followup is not None and p.followup["ending"] == "fin"
          and p.followup["body_json_ok"] is True)
    check("poster cut: follow-up after the POST", p.followup is not None
          and p.followup["t_sent"] >= p.raw["t_end"], (p.followup and p.followup["t_sent"], p.raw["t_end"]))
    check("poster cut: status still 200 (status line was fine)", p.status == 200, p.status)
    check("poster cut: no page-after read (the follow-up instead)", p.page_after is None, p.page_after)

    # ModePoster, no reply at all: timeout, then the follow-up also times out.
    p, calls = run_poster("no_reply_open", "no_reply_open", timeout=1.0)
    check("poster silent: ending timeout", p.raw["ending"] == "timeout", p.raw["ending"])
    check("poster silent: status None", p.status is None)
    check("poster silent: follow-up recorded its own timeout",
          p.followup is not None and p.followup["ending"] == "timeout")

    # page_after_read on an unanswered page: the error kept, no mode or queue invented
    real_gi = E4.gi
    E4.gi = lambda path, method="GET", timeout=6.0: (None, "URLError: <urlopen error timed out>")
    try:
        pa = E4.page_after_read(time.perf_counter())
    finally:
        E4.gi = real_gi
    check("page_after_read: an unanswered page keeps its error, mode and queue None",
          pa["http"] is None and "timed out" in pa["error"] and pa["mode"] is None and pa["msgs_to_rx"] is None, pa)

    # ModePoster never raises: an exception inside is recorded.
    saved_hp = E4.http_probe

    def boom(*a, **k):
        raise ValueError("planted")
    E4.http_probe = lambda: types.SimpleNamespace(raw_request=boom)
    try:
        p = E4.ModePoster(3)
        p.base = time.perf_counter()
        p.start()
        p.join(timeout=10)
    finally:
        E4.http_probe = saved_hp
    check("poster exception: recorded, thread ended", p.exc is not None and "planted" in p.exc
          and not p.is_alive(), p.exc)

    # The poster's raw request is the pinned shared/bench http_probe's (shared/bench 2026.12.04.2;
    # gen-inhibit's raw_http_probe.py before), with the bytes urllib sends.
    import gi_core_pin
    folder = gi_core_pin.check()["folder"]
    check("http_probe: E4.http_probe() is vtrux_bench.run.http_probe from the pinned shared/bench",
          HP.__name__ == "vtrux_bench.run.http_probe"
          and os.path.abspath(HP.__file__).startswith(os.path.join(folder, "")), (HP.__name__, HP.__file__, folder))
    r, f = probe("good")
    check("http_probe: the poster's request is urllib's POST with an empty body",
          f.request == HP.urllib_request_bytes("127.0.0.1:%d" % f.port, "/gen_inhibit_set?mode=3&offset=500", "POST")
          and f.request.startswith(b"POST /gen_inhibit_set?mode=3&offset=500 HTTP/1.1\r\n")
          and b"\r\nContent-Length: 0\r\n" in f.request, f.request)

    # The urllib path is unchanged when no raw timeout is set.
    E4.POST_RAW_TIMEOUT = None
    seen = []
    real_gi = E4.gi
    E4.gi = lambda path, method="GET", timeout=6.0: (seen.append((path, method)) or (200, "{}"))
    try:
        p = E4.ModePoster(3)
        p.base = time.perf_counter()
        p.run()
    finally:
        E4.gi = real_gi
        E4.POST_RAW_TIMEOUT = 3.0
    check("no raw timeout: urllib gi() POST as before",
          seen == [("/gen_inhibit_set?mode=3&offset=500", "POST")] and p.raw is None and p.status == 200, seen)

    # schedule_due
    class Alive:
        def __init__(self, a):
            self.a = a

        def is_alive(self):
            return self.a
    sched = [{"at_s": 20.0, "poster": Alive(True)}, {"at_s": 20.0, "poster": Alive(False)}]
    E4.POST_CHAIN = True
    check("chain: first due at its time", E4.schedule_due(sched, 0, 20.0) is True)
    check("chain: not before its time", E4.schedule_due(sched, 0, 19.99) is False)
    check("chain: second waits while the first is alive", E4.schedule_due(sched, 1, 20.5) is False)
    sched[0]["poster"].a = False
    check("chain: second starts once the first is done", E4.schedule_due(sched, 1, 20.5) is True)
    check("chain: past the end is never due", E4.schedule_due(sched, 2, 99.0) is False)
    sched[0]["poster"].a = True
    E4.POST_CHAIN = False
    check("no chain: second does not wait", E4.schedule_due(sched, 1, 20.5) is True)

    # parse_netstat
    txt = ("\nActive Connections\n\n  Proto  Local Address          Foreign Address        State\n"
           "  TCP    192.168.80.2:50001     198.51.100.1:80        ESTABLISHED\n"
           "  TCP    192.168.80.2:50002     198.51.100.10:80       ESTABLISHED\n"
           "  TCP    192.168.80.2:50003     198.51.100.1:80        TIME_WAIT\n"
           "  TCP    203.0.113.5:50004      203.0.113.4:8086         ESTABLISHED\n")
    rows = E4.parse_netstat(txt, "198.51.100.1")
    check("netstat: the device's two rows, not .10's", rows == [["50001", "198.51.100.1:80", "ESTABLISHED"],
                                                             ["50003", "198.51.100.1:80", "TIME_WAIT"]], rows)

    check_run_arm_wiring()

    # the arm's witness out of the replay's process (F1, 2026-11-19): ProcWitness, and an arm whose
    # witness child failed or did not end is VOID, its process recorded
    import proc_witness as PW
    check("run_arm's witness is proc_witness.ProcWitness (the thread witness lost 70-99 %% in run cb08)",
          E4.ArmWitness is PW.ProcWitness, E4.ArmWitness)
    src = open(E4.__file__, encoding="utf-8").read()
    check("run_arm builds its witness as ArmWitness", '    w = ArmWitness("kvaser", kv)\n' in src)
    check("run_arm voids the arm on a witness child that failed or did not end, and records the process",
          '    if w.info.get("error") or w.info.get("exitcode") != 0:\n        void_reasons.append("the witness process:'
          in src and '        "witness_process": dict(w.info),\n' in src)

    # arm_post_fields (2026-10-16): the --arm-after POST's raw record is kept
    class FakePoster:
        t_start, t_end, status = 1.04, 3.07, 200
        raw = {"t_sent": 1.045, "t_complete": 1.06, "status_line": "HTTP/1.1 200 OK"}
        followup, exc = None, None
    f = E4.arm_post_fields(FakePoster(), 2235)
    check("arm_post_fields: the arm POST keeps its raw record, index, times and status",
          f["post_raw"] is FakePoster.raw and f["post_index"] == 2235 and f["post_s"] == [1.04, 3.07]
          and f["post_http"] == 200 and "post_followup" in f and "post_exception" in f, f)
    f0 = E4.arm_post_fields(None, 99)
    check("arm_post_fields: no poster gives all-None fields", all(v is None for v in f0.values())
          and set(f0) == set(f), f0)

    print("\n%d failure(s)" % len(FAILS))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
