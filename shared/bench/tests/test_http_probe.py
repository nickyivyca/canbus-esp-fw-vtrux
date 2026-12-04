"""Tests of the HTTP probes (vtrux_bench.run.http_probe) against fake servers
on 127.0.0.1, one way a reply can go wrong per case. No device. Moved from
gen-inhibit's test_raw_http_probe.py and test_stale_bench_reads.py (its
probe_reachability part), with the probes.

    python -B shared/bench/tests/test_http_probe.py            every test
    python -B shared/bench/tests/test_http_probe.py --can-fail  every test
        unmutated first (the control, which must pass, or no mutant is
        counted), then again under each of its mutants (a broken copy of
        the rule it guards), each of which must make it FAIL
    python -B shared/bench/tests/test_http_probe.py NAME...     some tests

  test_request_bytes  the request is urllib's, byte for byte, for a POST and
                      a GET (only the Host line's port may differ)
  test_endings        each fast case's ending, cl_matches, body_json_ok and
                      lengths: a good reply, a reset or a close with no reply,
                      a Content-Length longer or shorter than the body, a body
                      cut with or without one, a cut then a reset, a bad status
                      line, a chunked body whole or cut
  test_verdict        for the same cases and a HEAD reply, http_client is what
                      urllib itself raises on the same server, the expected
                      class, and caught_by_gi is "an OSError"
  test_timing         a late reply, a split one, a whole reply with the peer
                      left open (reading stops after_complete_s later), no
                      reply (reading stops at the timeout), and a deadline
                      passed before the first read (a stepping clock)
  test_refused        a refused connect is "connect_error"
  test_parts          split_reply and dechunk on their own
  test_reachability   tcp_up up and down; http_up up on 200, up on 404 as
                      "HTTP 404", down on a close with no reply, and the path
                      asked is the one given
  test_forbidden      /check_status and /load_config, with a query, a sub-path
                      or upper case, are refused by raw_request and http_up
                      before any connect; other paths pass

A mutant is a text edit of http_probe.py's source, executed into the module;
an edit whose text is not found exactly once is NOT APPLIED and counts as a
failure.
"""

import os
import re
import socket
import struct
import sys
import threading
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from vtrux_bench.run import http_probe as P      # noqa: E402

SRC = P.__file__
PATH = "/gen_inhibit_set?mode=3&offset=500"
GOOD = b'{"mode":3,"inhibit_live":true,"uptime_ms":1234}'


def reply(body, cl=None, extra=b"", status=b"200 OK"):
    cl = len(body) if cl is None else cl
    head = (b"HTTP/1.1 " + status + b"\r\nContent-Type: application/json\r\n"
            b"Content-Length: %d\r\n" % cl) + extra + b"\r\n"
    return head + body


CASES = {
    # name: the actions after reading the request
    "good":          [("send", reply(GOOD)), ("fin",)],
    "late_2s":       [("sleep", 2.0), ("send", reply(GOOD)), ("fin",)],
    "split_late":    [("send", reply(GOOD)[:30]), ("sleep", 1.0),
                      ("send", reply(GOOD)[30:]), ("fin",)],
    "rst_no_reply":  [("rst",)],
    "fin_no_reply":  [("fin",)],
    "cl_longer":     [("send", reply(GOOD, cl=len(GOOD) + 40)), ("fin",)],
    "cl_shorter":    [("send", reply(GOOD, cl=len(GOOD) - 10)), ("fin",)],
    "cut_mid_json_cl":   [("send", reply(GOOD)[:-20]), ("fin",)],
    "cut_mid_json_nocl": [("send", b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n"
                           + GOOD[:20]), ("fin",)],
    # The pause lets the probe read the bytes first: on Windows a RST that lands
    # while data sits unread in the receive buffer discards it.
    "cut_then_rst":  [("send", reply(GOOD)[:-20]), ("sleep", 0.3), ("rst",)],
    "no_reply_open": [("sleep", 3.0), ("fin",)],
    "garbage_status": [("send", b"HTTX/9 what\r\n\r\n"), ("fin",)],
    "complete_open": [("send", reply(GOOD)), ("sleep", 3.0), ("fin",)],
    "chunked_good":  [("send", b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n"
                       + b"%x\r\n" % len(GOOD) + GOOD + b"\r\n0\r\n\r\n"), ("fin",)],
    "chunked_cut":   [("send", b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n"
                       b"%x\r\n" % len(GOOD) + GOOD[:10]), ("fin",)],
    # A HEAD reply: a Content-Length and no body, as HTTP allows.
    "head_reply":    [("send", reply(b"", cl=len(GOOD))), ("fin",)],
    "not_found":     [("send", reply(b"no", status=b"404 Not Found")), ("fin",)],
}

# name: (ending, cl_matches, body_json_ok, urllib's result)
FAST = {
    "good":              ("fin", True, True, "ok"),
    "rst_no_reply":      ("rst", None, None, "ConnectionResetError"),
    "fin_no_reply":      ("fin", None, None, "RemoteDisconnected"),
    "cl_longer":         ("fin", False, True, "IncompleteRead"),
    "cl_shorter":        ("fin", False, True, "ok"),
    "cut_mid_json_cl":   ("fin", False, False, "IncompleteRead"),
    "cut_mid_json_nocl": ("fin", None, False, "ok"),
    "cut_then_rst":      ("rst", False, False, "ConnectionResetError"),
    "garbage_status":    ("fin", None, False, "BadStatusLine"),
    "chunked_good":      ("fin", None, True, "ok"),
    "chunked_cut":       ("fin", None, False, "IncompleteRead"),
}


class Fake(threading.Thread):
    def __init__(self, actions):
        threading.Thread.__init__(self, daemon=True)
        self.actions = actions
        self.ls = socket.socket()
        self.ls.bind(("127.0.0.1", 0))
        self.ls.listen(1)
        self.port = self.ls.getsockname()[1]
        self.request = b""

    def run(self):
        try:
            c, _ = self.ls.accept()
        except OSError:
            return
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


def probe(name, timeout=5.0, method="POST", **kw):
    f = Fake(CASES[name])
    f.start()
    r = P.raw_request("127.0.0.1", PATH, timeout=timeout, method=method, port=f.port,
                      base=time.perf_counter(), **kw)
    f.join(timeout=10)
    return r, f


def via_urllib(name, timeout=5.0, method="POST"):
    """The exception class urllib raises on this case, or 'ok'; and the request."""
    f = Fake(CASES[name])
    f.start()
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (f.port, PATH),
                                 data=b"" if method == "POST" else None, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            r.read()
        out = "ok"
    except Exception as e:
        # urlopen wraps an OSError raised while SENDING in URLError, but not one
        # raised while reading the reply; unwrap so both name the cause.
        out = (type(getattr(e, "reason", None) or e).__name__ if type(e).__name__ == "URLError"
               else type(e).__name__)
    f.join(timeout=10)
    return out, f.request


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def check(ok, what):
    if not ok:
        raise AssertionError(what)


# ---- tests --------------------------------------------------------------

def test_request_bytes():
    def norm(b):
        return re.sub(rb"Host: 127\.0\.0\.1:\d+", b"Host: H", b)
    for method in ("POST", "GET"):
        _, ureq = via_urllib("good", method=method)
        _, f = probe("good", method=method)
        check(norm(f.request) == norm(ureq) and b"Host: 127.0.0.1:" in f.request,
              "%s request %r, urllib's %r" % (method, f.request, ureq))


def test_endings():
    for name, (ending, clm, jok, _) in FAST.items():
        r, _ = probe(name)
        check(r["ending"] == ending, "%s: ending %r, not %r" % (name, r["ending"], ending))
        check(r["cl_matches"] == clm, "%s: cl_matches %r, not %r" % (name, r["cl_matches"], clm))
        if name not in ("rst_no_reply", "fin_no_reply"):
            check(r["body_json_ok"] == jok, "%s: body_json_ok %r, not %r"
                  % (name, r["body_json_ok"], jok))
        if name in ("rst_no_reply", "fin_no_reply"):
            check(r["raw_len"] == 0 and r["t_first_byte"] is None and r["body_json_ok"] is None,
                  "%s: bytes or a first byte %r" % (name, r))
        else:
            check(r["raw_len"] > 0 and r["raw"].encode("latin-1") == b"".join(
                a[1] for a in CASES[name] if a[0] == "send"), "%s: raw not the bytes sent" % name)
        if name.startswith("cl_") or name.startswith("cut_mid"):
            want_cl = {"cl_longer": len(GOOD) + 40, "cl_shorter": len(GOOD) - 10,
                       "cut_mid_json_cl": len(GOOD), "cut_mid_json_nocl": None}[name]
            check(isinstance(r["body_len"], int) and r["content_length"] == want_cl,
                  "%s: body_len %r content_length %r" % (name, r["body_len"], r["content_length"]))
        if name == "good":
            check(r["status_line"] == "HTTP/1.1 200 OK" and
                  r["headers"]["content-type"] == "application/json",
                  "good: status %r headers %r" % (r["status_line"], r["headers"]))
            check(isinstance(r["local_port"], int) and r["local_port"] > 0
                  and r["local_port"] != r["host_port"], "good: local_port %r" % r["local_port"])
            check(r["t_start"] <= r["t_connected"] <= r["t_sent"] <= r["t_first_byte"]
                  <= r["t_complete"] <= r["t_end"], "good: times out of order %r" % r)
        if name == "chunked_good":
            check(r["chunked"] and r["chunked_complete"] is True and r["payload_len"] == len(GOOD),
                  "chunked_good: %r %r %r" % (r["chunked"], r["chunked_complete"], r["payload_len"]))
        if name == "chunked_cut":
            check(r["chunked"] and r["chunked_complete"] is False,
                  "chunked_cut: complete %r" % r["chunked_complete"])


def test_verdict():
    for name, (_, _, _, hc) in list(FAST.items()) + [("head_reply", (0, 0, 0, "ok"))]:
        method = "HEAD" if name == "head_reply" else "POST"
        r, _ = probe(name, method=method)
        u, _ = via_urllib(name, method=method)
        v = r["http_client"]
        check(v["result"] == u, "%s: verdict %r, urllib raised %s" % (name, v, u))
        check(u == hc, "%s: urllib raised %s, not %s" % (name, u, hc))
        if v["result"] == "ok":
            check(v["caught_by_gi"] is None and v["status"] == 200, "%s: %r" % (name, v))
        else:
            want = v["result"] in ("ConnectionResetError", "RemoteDisconnected", "TimeoutError")
            check(v["caught_by_gi"] == want, "%s: caught_by_gi %r, not %r" % (name, v, want))


def test_timing():
    r, _ = probe("late_2s")
    check(1.9 <= r["t_first_byte"] - r["t_sent"] < 2.5,
          "late_2s: first byte %.3f s after the send" % (r["t_first_byte"] - r["t_sent"]))
    r, _ = probe("good")
    check(0 <= r["t_first_byte"] - r["t_sent"] < 0.5,
          "good: first byte %.3f s after the send" % (r["t_first_byte"] - r["t_sent"]))
    r, _ = probe("split_late")
    check(len(r["chunks"]) == 2 and r["chunks"][1][0] - r["chunks"][0][0] >= 0.9,
          "split_late: chunks %r" % r["chunks"])
    check(r["t_complete"] == r["chunks"][1][0] and [n for _, n in r["chunks"]] == [30, len(
        reply(GOOD)) - 30], "split_late: t_complete %r chunks %r" % (r["t_complete"], r["chunks"]))
    r, _ = probe("complete_open", timeout=10.0, after_complete_s=1.0)
    check(r["ending"] == "complete_open" and 0.9 <= r["t_end"] - r["t_complete"] < 1.5,
          "complete_open: %r, %.3f s after the whole reply" % (r["ending"],
                                                              r["t_end"] - r["t_complete"]))
    r, _ = probe("no_reply_open", timeout=1.0)
    check(r["ending"] == "timeout" and r["raw_len"] == 0
          and 0.9 <= r["t_end"] - r["t_sent"] < 2.0,
          "no_reply_open: %r, %d bytes, %.3f s" % (r["ending"], r["raw_len"],
                                                  r["t_end"] - r["t_sent"]))
    # The deadline passed before the first read: a clock that moves 1 s per call
    # is past a 0.5 s timeout at the first look, so nothing is read.
    ticks = iter(range(100))
    r, _ = probe("rst_no_reply", timeout=0.5, clock=lambda: float(next(ticks)))
    check(r["ending"] == "timeout" and r["raw_len"] == 0 and r["chunks"] == [],
          "deadline before a read: %r, %d bytes" % (r["ending"], r["raw_len"]))


def test_refused():
    r = P.raw_request("127.0.0.1", "/x", timeout=2.0, port=free_port())
    check(r["ending"] == "connect_error" and r["error"].startswith("ConnectionRefusedError")
          and r["http_client"] == {"result": "connect_error", "caught_by_gi": True},
          "refused: %r %r %r" % (r["ending"], r["error"], r["http_client"]))


def test_parts():
    check(P.split_reply(b"HTTP/1.1 200 OK\r\nX-A: 1\r\n") == (None, None, None, None),
          "split_reply before the end of the headers")
    s, h, b, end = P.split_reply(b"HTTP/1.1 200 OK\r\nX-Thing:  v w \r\nbad\r\n\r\nBODY")
    check((s, h, b, end) == ("HTTP/1.1 200 OK", {"x-thing": "v w"}, b"BODY", 40),
          "split_reply %r" % ((s, h, b, end),))
    check(P.dechunk(b"3\r\nabc\r\n2;x=y\r\nde\r\n0\r\n\r\n") == (b"abcde", True),
          "dechunk whole %r" % (P.dechunk(b"3\r\nabc\r\n2;x=y\r\nde\r\n0\r\n\r\n"),))
    check(P.dechunk(b"3\r\nabc\r\n5\r\nde") == (b"abcde", False), "dechunk cut %r"
          % (P.dechunk(b"3\r\nabc\r\n5\r\nde"),))
    check(P.dechunk(b"3\r\nabc\r\nzz\r\n") == (b"abc", False), "dechunk bad size %r"
          % (P.dechunk(b"3\r\nabc\r\nzz\r\n"),))
    check(P.dechunk(b"3\r\nabc\r\n") == (b"abc", False), "dechunk no end %r"
          % (P.dechunk(b"3\r\nabc\r\n"),))


def test_reachability():
    ls = socket.socket()
    ls.bind(("127.0.0.1", 0))
    ls.listen(1)
    try:
        up = P.tcp_up("127.0.0.1", ls.getsockname()[1], 1.0)
    finally:
        ls.close()
    check(up[0] is True and up[2] == "" and 0 <= up[1] < 1.0, "tcp_up on a listener %r" % (up,))
    down = P.tcp_up("127.0.0.1", free_port(), 1.0)
    check(down[0] is False and down[2] == "ConnectionRefusedError", "tcp_up refused %r" % (down,))
    for name, want in (("good", (True, "%d bytes" % len(GOOD))), ("not_found", (True, "HTTP 404")),
                       ("fin_no_reply", (False, "RemoteDisconnected"))):
        f = Fake(CASES[name])
        f.start()
        got = P.http_up("127.0.0.1:%d" % f.port, "/gen_inhibit", 2.0)
        f.join(timeout=10)
        check((got[0], got[2]) == want, "http_up on %s %r, not %r" % (name, got, want))
        check(f.request.startswith(b"GET /gen_inhibit HTTP/1.1\r\n"),
              "http_up asked %r" % f.request[:40])


def test_forbidden():
    ls = socket.socket()
    ls.bind(("127.0.0.1", 0))
    ls.listen(4)
    ls.setblocking(False)
    port = ls.getsockname()[1]
    try:
        for path in ("/check_status", "/load_config", "/check_status?x=1", "/CHECK_STATUS",
                     "/load_config/"):
            for call in (lambda: P.raw_request("127.0.0.1", path, timeout=1.0, port=port),
                         lambda: P.http_up("127.0.0.1:%d" % port, path, 1.0)):
                try:
                    call()
                    raised = None
                except Exception as e:
                    raised = e
                check(isinstance(raised, P.ForbiddenPath), "%s not refused: %r" % (path, raised))
        try:
            ls.accept()
            connected = True
        except BlockingIOError:
            connected = False
        check(not connected, "a forbidden path connected")
    finally:
        ls.close()
    for path in ("/gen_inhibit", "/check_statusx", "/gen_inhibit?check_status"):
        P.refuse_forbidden(path)


TESTS = [test_request_bytes, test_endings, test_verdict, test_timing, test_refused, test_parts,
         test_reachability, test_forbidden]


# ---- mutants ------------------------------------------------------------

with open(SRC, encoding="utf-8") as _f:
    ORIGINAL = _f.read()


def _load(text):
    exec(compile(text, SRC, "exec"), P.__dict__)


def _edit(old, new):
    def on():
        n = ORIGINAL.count(old)
        if n != 1:
            raise RuntimeError("mutant text found %d times: %r" % (n, old[:60]))
        _load(ORIGINAL.replace(old, new))

    def off():
        _load(ORIGINAL)
    return on, off


MUTANTS = {
    "test_request_bytes": [
        ("header order changed", _edit('"Accept-Encoding: identity"]', '"Accept-Encoding: Identity"]')),
        ("GET sends a body length", _edit('    if method == "POST":\n        lines +=',
                                          '    if True:\n        lines +=')),
        ("Host without the port", _edit('host if port == 80 else "%s:%d" % (host, port)', "host")),
    ],
    "test_endings": [
        ("RST read as FIN", _edit('rec["ending"] = "rst"', 'rec["ending"] = "fin"')),
        ("FIN read as timeout", _edit('rec["ending"] = "fin"\n                break',
                                      'rec["ending"] = "timeout"\n                break')),
        ("cl_matches always True", _edit("else len(body) == cl)", "else True)")),
        ("JSON always ok", _edit('json.loads(payload.decode("utf-8"))', "pass")),
        ("chunked not decoded", _edit("dechunk(body) if chunked else (body, None)", "(body, None)")),
        ("received bytes dropped", _edit("raw += d", "raw += d[:0]")),
        ("local port not kept", _edit('rec["local_port"] = s.getsockname()[1]',
                                      'rec["local_port"] = port')),
        ("headers not lower-cased", _edit("hdrs[k.strip().lower()] = v.strip()",
                                          "hdrs[k.strip()] = v.strip()")),
    ],
    "test_verdict": [
        ("verdict always ok", _edit('r.begin()\n        r.read()\n        return {"result": "ok"',
                                    'return {"result": "ok"')),
        ("replay without buffering", _edit("return io.BufferedReader(self.raw)", "return self.raw")),
        ("caught_by_gi inverted", _edit('"caught_by_gi": isinstance(e, OSError)',
                                        '"caught_by_gi": not isinstance(e, OSError)')),
        ("verdict always POST", _edit('http_client_verdict(raw, rec["ending"], method)',
                                      'http_client_verdict(raw, rec["ending"])')),
        ("replayed RST read as end", _edit('raise ConnectionResetError("replayed RST")',
                                           "return 0")),
    ],
    "test_timing": [
        ("first byte time wrong", _edit('rec["t_first_byte"] = round(t - base, 4)',
                                        'rec["t_first_byte"] = round(clock() + 5 - base, 4)')),
        ("no wait cap after complete",
         _edit("left = min(deadline, t_complete_abs + after_complete_s) - now", "left = deadline - now")),
        ("t_complete never set", _edit('rec["t_complete"] = round(t - base, 4)', "pass")),
        ("timeout read as complete_open",
         _edit('if left <= 0:\n                rec["ending"] = "complete_open" if rec["t_complete"] is not None else "timeout"',
               'if left <= 0:\n                rec["ending"] = "complete_open"')),
        ("chunks not recorded", _edit('rec["chunks"].append([round(t - base, 4), len(d)])', "pass")),
    ],
    "test_refused": [
        ("connect error swallowed", _edit('rec.update(ending="connect_error"', 'rec.update(ending="fin"')),
    ],
    "test_parts": [
        ("split_reply without the end", _edit('    i = raw.find(b"\\r\\n\\r\\n")\n    if i < 0:',
                                              '    i = raw.find(b"\\r\\n\\r\\n")\n    if i < -1:')),
        ("dechunk extension not cut", _edit('n = int(body[pos:j].split(b";")[0], 16)',
                                            "n = int(body[pos:j], 16)")),
        ("dechunk cut drops the rest", _edit("return out + body[j + 2:], False", "return out, False")),
        ("dechunk complete without the end", _edit("        if j < 0:\n            return out, False",
                                                   "        if j < 0:\n            return out, True")),
    ],
    "test_reachability": [
        ("tcp_up always up", _edit('return False, time.perf_counter() - t, type(exc).__name__\n    finally:',
                                   'return True, time.perf_counter() - t, type(exc).__name__\n    finally:')),
        ("HTTP error status is down", _edit('return True, time.perf_counter() - t, "HTTP %d" % exc.code',
                                            'return False, time.perf_counter() - t, "HTTP %d" % exc.code')),
        ("http_up path ignored", _edit('"http://%s%s" % (host, path)', '"http://%s/" % host')),
        ("http_up down is up", _edit("exc.code\n    except Exception as exc:\n        return False",
                                     "exc.code\n    except Exception as exc:\n        return True")),
    ],
    "test_forbidden": [
        ("raw_request not guarded", _edit("    refuse_forbidden(path)\n    rec = {", "    rec = {")),
        ("http_up not guarded", _edit("    refuse_forbidden(path)\n    t = time.perf_counter()",
                                      "    t = time.perf_counter()")),
        ("case not folded", _edit('p = path.split("?", 1)[0].lower()', 'p = path.split("?", 1)[0]')),
        ("query not cut", _edit('p = path.split("?", 1)[0].lower()', "p = path.lower()")),
        ("sub-path passes", _edit('if p == f or p.startswith(f + "/"):', "if p == f:")),
        ("prefix refused", _edit('if p == f or p.startswith(f + "/"):', "if p.startswith(f):")),
    ],
}


def _run(t):
    try:
        t()
        return None
    except Exception as e:
        return "%s: %s" % (type(e).__name__, str(e)[:300])


def main(argv):
    can_fail = "--can-fail" in argv
    names = [a for a in argv if not a.startswith("--")]
    tests = [t for t in TESTS if not names or t.__name__ in names]
    bad = total = 0
    if can_fail:
        print("-- control: every test, unmutated", flush=True)
        control_failed = []
        for t in tests:
            outcome = _run(t)
            print("%s  %-20s %s" % ("ok  " if outcome is None else "FAIL", t.__name__,
                                    outcome or ""), flush=True)
            if outcome is not None:
                control_failed.append(t.__name__)
        if control_failed:
            print("\nREFUSED: the control fails (%s), so a mutant's failures would "
                  "mean nothing; no mutant is counted" % ", ".join(control_failed))
            return 1
        print("-- mutants", flush=True)
    for t in tests:
        if not can_fail:
            total += 1
            outcome = _run(t)
            print("%s  %-20s %s" % ("ok  " if outcome is None else "FAIL", t.__name__,
                                    outcome or ""), flush=True)
            bad += outcome is not None
            continue
        for label, (on, off) in MUTANTS[t.__name__]:
            total += 1
            try:
                on()
            except RuntimeError as e:
                print("FAIL  %-20s %-36s NOT APPLIED: %s" % (t.__name__, label, e))
                bad += 1
                continue
            try:
                outcome = _run(t)
            finally:
                off()
            ok = outcome is not None
            print("%s  %-20s %-36s %s" % (
                "ok  " if ok else "FAIL", t.__name__, label,
                ("fails (" + outcome[:60] + ")") if ok else
                "STILL PASSES -- the test checks nothing"), flush=True)
            bad += not ok
    print("\n%d of %d %s%s" % (total - bad, total, "mutants caught" if can_fail else "passed",
                              "; the control passes" if can_fail else ""))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
