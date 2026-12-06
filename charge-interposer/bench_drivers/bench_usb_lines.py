"""Spec 8.3 on the board's console from the Arduino removal (spec 9, "The
interposer builds on ESP-IDF v5.4.2 with no Arduino component"; the
charge-interposer reviewer's order for the pair with the implementor's
5dfdf3b6, 2026-12-05, item 3). Check usb-lines.

Since the removal the console is ESP-IDF's USB Serial/JTAG driver: each
line goes to its TX ring whole with no wait, so a host that does not read
loses whole lines, and the zero-length packet that ends a burst is the
driver's own (firmware/main/board_io.h; before, main.cpp's usb_zlp.h, now
deleted). Spec 8.3: "output a host is not reading is dropped rather than
held, after at most 2 ms once each time a host stops reading". This check
shows, on the board, the parts of that the usb-host checks
(bench_usb_host.py) do not:

  1. A HOST THAT READS GETS EVERY LINE WHOLE. Over --read-s of reading,
     from the first status line: every line ends in a bare LF, with no CR
     in it, and is printable ASCII (spec 8.3, "unchanged in format", and
     spec 9, "8.3's lines ... are unchanged": the bridge before the removal,
     de7c30ab, ends every line with a bare LF -- 43 of 43 lines, no CR, read
     raw on the bench 2026-12-05 by a diagnostic probe, bench_pair_11b1a1e1's
     follow-up; until then this check wrongly required CRLF); no status
     or diag line starts inside another line; no status or diag line's keys are a strict prefix of its kind's usual keys (a
     cut line); every event line has spec 8.3's form, `[t] STATE event
     a=<int> b=<int> c=<int>`; and the board's t= status sequence has no
     hole.
  2. NO STALL AT THE END OF A BURST. A missing zero-length packet holds a
     burst's last full packet in the host until the next burst, about 1 s
     later. A held packet always holds the end of the burst's last line,
     so that line's first and last bytes arrive apart. Every line's first
     byte and its line end must arrive within SPLIT_MAX_S of each other.
     A hold needs the ring to empty just after a full 64-byte packet, which
     depends on timing, so it is a chance event per burst (about 1 in 64
     ring empties, and at least one empty per burst). So the part needs at
     least MIN_BURSTS host bursts (reads separated by more than
     BURST_GAP_S) or it is VOID: with 800 and a 1-in-128 chance (half of
     the holds land where the host's 128-byte read completes anyway), a
     console with no zero-length packet passes with a chance of about
     0.2 %.
  3. A HOST THAT STOPS READING LOSES WHOLE LINES. The reads stop for
     --stop-s, then resume for --resume-s. The stop is judged only if a
     hole in the board's t= sequence overlaps it (the host side filled:
     bench_usb_host.stop_premise), else VOID. Every line read after the
     stop, those around the hole included, must be whole, as in 1.

That the bridge does not wait while a host stops reading (0 ms, inside the
2 ms bound) is the usb-host-bridge-cycles check's (bench_usb_host.py
--case bridge --com3 cycles, against usb-host-bridge-absent), which
differences the bridge's forwarding gaps across each stop; it is run beside
this one for the pair.

RECORDED, NOT JUDGED: serial_attached, 0x7F4 byte 4 bit 7 (diag schema
5), read by the PCAN (role pcanfd, listen-only) with the Kvaser's link up
to acknowledge: the first 0x7F4 after the reset, then each change, with
the host time and the phase (read, stop, resume). The implementor's note
for the pair: it reads 1 from the plug at boot, and 0 from a dropped line
until a line is taken.

    python3.13 -B bench_usb_lines.py --self-test
    python3.13 -B bench_usb_lines.py --can-fail
    python3.13 -B bench_usb_lines.py --port /dev/ttyACM0 --out DIR \\
        [--read-s 900] [--stop-s 300] [--resume-s 60]

Exit 0 PASS, 1 FAIL, 3 VOID (a part VOID and none FAILED). Run in
bench.slice under the bench lock, with the image whose console is judged on
the X2. Tester, 2026-12-05.
"""

import argparse
import datetime
import os
import re
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

READ_S = 900.0
STOP_S = 300.0
RESUME_S = 60.0
BURST_GAP_S = 0.2       # a host burst: reads with gaps of at most this
SPLIT_MAX_S = 0.25      # a line's first byte to its line end
MIN_BURSTS = 800
STATUS_T = re.compile(r"^t=(\d+)s state=")
STATUS_START = re.compile(r"t=\d+s state=")
DIAG_START = "diag st="
EVENT_START = re.compile(r"^\[\d+\] ")
EVENT_FORM = re.compile(r"^\[\d+\] \S+ +.+ a=-?\d+ b=-?\d+ c=-?\d+$")
KEY_RE = re.compile(r"(?:^| )([A-Za-z_][\w.()]*)=")
DIAG_ID = 0x7F4


# --- what the host received (pure) -------------------------------------------

class Rec(object):
    """One line as received: t0 the arrival of the read holding its first
    byte, t1 of the read holding its '\\n', text without the '\\n' (a CR
    kept), cr whether a CR is anywhere in it, raw its bytes."""

    __slots__ = ("t0", "t1", "text", "cr", "raw")

    def __init__(self, t0, t1, raw):
        self.t0, self.t1, self.raw = t0, t1, raw
        self.cr = b"\r" in raw
        self.text = raw[:-1].decode("ascii", errors="replace")


def split_lines(chunks):
    """[(host time, bytes)] in arrival order -> [Rec], the bytes after the
    last '\\n' left out."""
    out, buf, t0 = [], b"", None
    for h, raw in chunks:
        for i in range(len(raw)):
            if not buf:
                t0 = h
            b = raw[i:i + 1]
            buf += b
            if b == b"\n":
                out.append(Rec(t0, h, buf))
                buf = b""
    return out


def bursts(chunks, gap=BURST_GAP_S):
    """[(host time, bytes)] -> [(first time, last time, bytes)], reads
    separated by more than gap starting a new burst."""
    out = []
    for h, raw in chunks:
        if out and h - out[-1][1] <= gap:
            f, _, n = out[-1]
            out[-1] = (f, h, n + len(raw))
        else:
            out.append((h, h, len(raw)))
    return out


def kind(text):
    if STATUS_T.match(text):
        return "status"
    if text.startswith(DIAG_START):
        return "diag"
    if EVENT_START.match(text):
        return "event"
    return None


def keys(text):
    return tuple(KEY_RE.findall(text))


def usual_keys(recs):
    """{kind: the keys most status (diag) lines carry}, from recs."""
    counts = {}
    for r in recs:
        k = kind(r.text)
        if k in ("status", "diag"):
            sig = keys(r.text)
            counts.setdefault(k, {})
            counts[k][sig] = counts[k].get(sig, 0) + 1
    return {k: max(c.items(), key=lambda kv: (kv[1], len(kv[0])))[0]
            for k, c in counts.items()}


def judge_whole(recs, usual, tag):
    """1 and 3's line checks. -> (ok, lines); ok False on any bad line."""
    bad = []
    for r in recs:
        why = []
        if r.cr:
            why.append("a CR (the line end is a bare LF)")
        if any(c < 0x20 or c > 0x7E for c in r.raw[:-1].replace(b"\r", b"")):
            why.append("a byte outside printable ASCII")
        m = STATUS_START.search(r.text, 1)
        if m:
            why.append("a status line starts inside it at %d" % m.start())
        i = r.text.find(DIAG_START, 1)
        if i > 0:
            why.append("a diag line starts inside it at %d" % i)
        k = kind(r.text)
        if k in usual:
            sig, want = keys(r.text), usual[k]
            if len(sig) < len(want) and want[:len(sig)] == sig:
                why.append("%s line cut: %d of its %d keys" % (k, len(sig),
                                                              len(want)))
        if k == "event" and not EVENT_FORM.match(r.text):
            why.append("event line not in 8.3's form")
        if why:
            bad.append("  bad line (%s) at %.3f: %r" % ("; ".join(why), r.t1,
                                                        r.text[:120]))
    n_k = {}
    for r in recs:
        n_k[kind(r.text)] = n_k.get(kind(r.text), 0) + 1
    head = ("%s %s whole lines: %d line(s) (status %d, diag %d, event %d, "
            "other %d), %d bad" % ("PASS" if not bad else "FAIL", tag,
                                   len(recs), n_k.get("status", 0),
                                   n_k.get("diag", 0), n_k.get("event", 0),
                                   n_k.get(None, 0), len(bad)))
    if not recs:
        return None, ["VOID %s whole lines: no line received" % tag]
    return not bad, [head] + bad[:20]


def judge_split(recs, n_bursts, tag, split_max=SPLIT_MAX_S,
                min_bursts=MIN_BURSTS):
    """2. -> (ok, lines); None when too few bursts to say."""
    split = [r for r in recs if r.t1 - r.t0 > split_max]
    worst = max((r.t1 - r.t0 for r in recs), default=0.0)
    lines = ["  %s line split %.3f s at %.3f: %r" % (tag, r.t1 - r.t0, r.t1,
                                                     r.text[:80])
             for r in split[:20]]
    if split:
        return False, ["FAIL %s no stall at a burst's end: %d line(s) with "
                       "first byte and line end over %.3f s apart (worst "
                       "%.3f s), over %d burst(s)" % (tag, len(split),
                                                      split_max, worst,
                                                      n_bursts)] + lines
    if n_bursts < min_bursts:
        return None, ["VOID %s no stall at a burst's end: %d burst(s), fewer "
                      "than %d, too few for a held packet to have been "
                      "likely (worst split %.3f s)" % (tag, n_bursts,
                                                       min_bursts, worst)]
    return True, ["PASS %s no stall at a burst's end: %d burst(s), every "
                  "line's first byte and line end within %.3f s (worst "
                  "%.3f s)" % (tag, n_bursts, split_max, worst)]


def status_ts(recs):
    return [int(STATUS_T.match(r.text).group(1)) for r in recs
            if STATUS_T.match(r.text)]


def own_period(ts):
    d = sorted(b - a for a, b in zip(ts, ts[1:]) if b > a)
    return d[len(d) // 2] if len(d) >= 2 else None


def judge_no_hole(recs, tag):
    """1: a reading host gets every status line. -> (ok, lines)."""
    import bench_usb_host as H
    ts = status_ts(recs)
    per = own_period(ts)
    if per is None:
        return None, ["VOID %s every line arrives: too few status lines" % tag]
    hs = H.holes(ts, per)
    if hs:
        return False, ["FAIL %s every line arrives: hole(s) in the t= "
                       "sequence while reading: %s" % (
                           tag, ", ".join("t=%d..%d" % h for h in hs[:10]))]
    return True, ["PASS %s every line arrives: %d status lines, t=%d..%d, "
                  "period %d s, no hole" % (tag, len(ts), ts[0], ts[-1], per)]


def judge_stop(before, after, stop_h0, stop_h1):
    """3's premise: a hole in the t= sequence overlapping the stop. before,
    after: the Recs read before and after the stop; stop_h0, stop_h1 its
    host times. -> (met, line)."""
    import bench_usb_host as H
    ts = status_ts(before + after)
    per = own_period(ts)
    offs = [r.t1 - int(STATUS_T.match(r.text).group(1)) for r in before
            if STATUS_T.match(r.text)]
    if per is None or not offs:
        return False, "VOID stop: too few status lines before it"
    off = min(offs)
    met, fill, why = H.stop_premise(ts, per, stop_h0 - off, stop_h1 - off)
    if not met:
        return False, "%s" % why
    return True, "stop premise met: %s (the host side full %.0f s into the stop)" % (
        why, fill)


def reader_note(void):
    """void: bench_usb_host.void_if_dead's (ok, lines) for the PCAN reader.
    -> [] while it lived, else RECORD lines saying serial_attached covers
    only what it read (the record is not judged, so its death voids
    nothing; until 2026-12-05 this compared the tuple with None and never
    printed)."""
    ok, vl = void
    if ok is True:
        return []
    return ["RECORD the PCAN reader stopped; serial_attached above covers "
            "only what it read: " + "; ".join(vl)]


def serial_attached(rows, marks):
    """rows: PCAN (stamp, host, id, err, data); marks: [(host, phase)] in
    order. -> RECORD lines: the first 0x7F4's bit, then each change."""
    out, last = [], None

    def phase(h):
        p = "before"
        for t, name in marks:
            if h >= t:
                p = name
        return p

    n = {}
    for _, h, i, err, data in rows:
        if err or i != DIAG_ID or len(data) < 5:
            continue
        v = (data[4] >> 7) & 1
        n.setdefault(phase(h), [0, 0])[v] += 1
        if v != last:
            out.append("RECORD serial_attached %d from %.3f (%s)%s" % (
                v, h, phase(h), "" if last is not None else
                ", the first 0x7F4 after the reset"))
            last = v
    if last is None:
        return ["RECORD serial_attached: no 0x7F4 read"]
    out.append("RECORD serial_attached per phase (0x7F4 frames with 0 / 1): %s"
               % ", ".join("%s %d/%d" % (p, c[0], c[1])
                           for p, c in sorted(n.items())))
    return out


def verdict(oks):
    """-> (exit code, word): 1 FAIL if any False, 3 VOID if any None, else
    0 PASS."""
    oks = list(oks)
    if any(o is False for o in oks):
        return 1, "FAIL"
    if any(o is None for o in oks):
        return 3, "VOID"
    return 0, "PASS"


def judge_run(chunks, marks, rows):
    """The whole check from what was recorded. chunks: [(host, bytes)];
    marks: {"reset", "stop", "resume", "end"} host times; rows: PCAN rows.
    -> (exit code, lines)."""
    recs = split_lines(chunks)
    # the board's first status line after the reset: output from before it
    # (the open can read the old boot's last lines, t= in the thousands)
    # would set the board clock's offset and put the stop outside the t=
    # sequence (bench_pair_11b1a1e1, 2026-12-05: "no hole", with one)
    app = next((i for i, r in enumerate(recs)
                if STATUS_T.match(r.text) and r.t0 > marks["reset"]), None)
    if app is None:
        return 3, ["VOID: no status line from the board"]
    t_app = recs[app].t0
    read = [r for r in recs[app:] if r.t1 < marks["stop"]]
    after = [r for r in recs if r.t0 >= marks["resume"]]
    read_chunks = [c for c in chunks if t_app <= c[0] < marks["stop"]]
    nb = len(bursts(read_chunks))
    usual = usual_keys(read + after)
    lines, oks = [], []
    for ok, ls in (judge_whole(read, usual, "read:"),
                   judge_no_hole(read, "read:"),
                   judge_split(read, nb, "read:")):
        oks.append(ok)
        lines += ls
    met, why = judge_stop(read, after, marks["stop"], marks["resume"])
    lines.append(why)
    if met:
        ok, ls = judge_whole(after, usual, "after the stop:")
        oks.append(ok)
        lines += ls
    else:
        oks.append(None)
    lines += serial_attached(rows, [(marks["reset"], "read"),
                                    (marks["stop"], "stop"),
                                    (marks["resume"], "resume")])
    rc, word = verdict(oks)
    lines.append("RESULT: usb-lines %s rc=%d" % (word, rc))
    return rc, lines


# --- the bench (not in the self-test) -----------------------------------------

class ByteReader(object):
    """The X2's port opened quiet (DTR and RTS low, serial_open), read raw
    while `reading` is set; every read kept as (host time, bytes) and
    written to chunks.txt as "<time>\\t<hex>"."""

    def __init__(self, port, path):
        import serial_open
        self.ser = serial_open.open_quiet(port, 115200, 0.05)
        self.chunks, self.lock = [], threading.Lock()
        self.fh = open(path, "w", encoding="ascii")
        self.reading = threading.Event()
        self.reading.set()
        self.stop_ev = threading.Event()
        self.t = threading.Thread(target=self._run, daemon=True)
        self.t.start()

    def _run(self):
        while not self.stop_ev.is_set():
            if not self.reading.is_set():
                time.sleep(0.01)
                continue
            with self.lock:
                raw = self.ser.read(4096)
            if raw:
                h = time.perf_counter()
                self.chunks.append((h, raw))
                self.fh.write("%.6f\t%s\n" % (h, raw.hex()))

    def stop_reading(self):
        self.reading.clear()
        time.sleep(0.05)
        return time.perf_counter()

    def resume(self):
        h = time.perf_counter()
        self.reading.set()
        return h

    def hard_reset(self):
        """esptool's USB-Serial/JTAG hard reset, as bench_usb_host's
        HostPort sends it."""
        with self.lock:
            s = self.ser
            s.dtr = False
            t0 = time.perf_counter()
            s.rts = True
            s.dtr = s.dtr
            time.sleep(0.2)
            s.rts = False
            s.dtr = s.dtr
            time.sleep(0.2)
        return t0

    def close(self):
        self.stop_ev.set()
        self.t.join(timeout=2.0)
        self.ser.close()
        self.fh.close()


def run_bench(a):
    import kvaser_link
    import bench_usb_host as H
    os.makedirs(a.out, exist_ok=True)
    print("usb-lines start %s" % datetime.datetime.now().isoformat())
    print(H.wican_usb_figure(H.usb_ports(), a.port))
    t0 = time.time()
    try:
        print(kvaser_link.set_link(True))
    except kvaser_link.LinkError as e:
        print(kvaser_link.link_void(e, t0, time.time()))
        return 3
    rx = H.Rx(H.open_pcan(False), "pcan")
    rd = ByteReader(a.port, os.path.join(a.out, "chunks.txt"))
    marks = {}
    try:
        marks["reset"] = rd.hard_reset()
        time.sleep(a.read_s)
        marks["stop"] = rd.stop_reading()
        time.sleep(a.stop_s)
        marks["resume"] = rd.resume()
        time.sleep(a.resume_s)
        marks["end"] = time.perf_counter()
    finally:
        rd.close()
        rx.close()
    rows = rx.take()
    with open(os.path.join(a.out, "pcan_7f4.txt"), "w", encoding="ascii") as f:
        for st, h, i, err, data in rows:
            if i == DIAG_ID and not err:
                f.write("%.6f\t%.6f\t%s\n" % (st, h, data.hex()))
    with open(os.path.join(a.out, "marks.txt"), "w", encoding="ascii") as f:
        for k in ("reset", "stop", "resume", "end"):
            f.write("%s\t%.6f\n" % (k, marks[k]))
    rc, lines = judge_run(rd.chunks, marks, rows)
    lines += reader_note(H.void_if_dead(True, [], rx, "pcan"))
    for ln in lines:
        print(ln)
    print("end %s rc=%d" % (datetime.datetime.now().isoformat(), rc))
    return rc


# --- self-test ------------------------------------------------------------------

def _status(t, extra=""):
    return "t=%ds state=MONITOR v2c=%d c2v=%d%s" % (t, 10 * t, 3 * t, extra)


def _diag(t):
    return "diag st=1 build=7f197bfd up=%d bok=1 sa=1" % t


def _synth(n=900, cut_at=None, glue_at=None, hold_at=None, hole=None,
           stop_hole=True, event=None, crlf_at=None, glue_status_at=None,
           stale=False):
    """A recorded run: one burst a second, a status, a diag and sometimes
    an event line, the reads stopped at n s for 300 s, resumed for 60 s."""
    chunks, rows = [], []
    reset = 100.0
    hold = b""
    for t in range(1, n + 361):
        h = reset + t
        reading = t <= n or t > n + 300
        # the board's 0x7F4: serial_attached 0 from the first dropped line
        # (the host side full at n + 120) until a line is taken again
        dropped = stop_hole and n + 120 < t <= n + 300
        rows.append((0.0, h + 0.01, DIAG_ID, False,
                     bytes([0, 0, 0, 0, 0 if dropped else 0x80, 0, 0, 0])))
        if not reading:
            continue
        if hole and hole[0] < t < hole[1]:
            continue
        lines = [_status(t), _diag(t)]
        if event and t == event[0]:
            lines.append(event[1])
        if t == cut_at:
            lines[1] = "diag st=1 build=7f197bfd"
        if t == glue_at:
            lines[0] = lines[0][:20] + _diag(t)
        if t == glue_status_at:
            # a diag line's start, then a whole status line inside it
            lines[1] = "diag st=1 build=7f197bfd up=" + _status(t)
        data = b"".join(ln.encode() + (b"\r\n" if t == crlf_at else b"\n")
                        for ln in lines)
        if hold:
            chunks.append((h, hold))
            hold = b""
        if t == hold_at:
            chunks.append((h, data[:-30]))
            hold = data[-30:]
        else:
            chunks.append((h, data[:40]))
            chunks.append((h + 0.002, data[40:]))
    # the host side filled at n + 120: lines n+1..n+120 were held by the
    # host's buffer and come at the resume, the rest dropped; with no
    # stop_hole it never filled, and all of them come
    held = []
    for t in range(n + 1, n + (121 if stop_hole else 301)):
        held.append(_status(t).encode() + b"\n" + _diag(t).encode()
                    + b"\n")
    chunks.append((reset + n + 300.5, b"".join(held)))
    if stale:
        # the old boot's last status line, read at the open, before the reset
        chunks.append((reset - 0.001, _status(3205).encode() + b"\n"))
    chunks.sort(key=lambda c: c[0])
    marks = {"reset": reset, "stop": reset + n + 0.5,
             "resume": reset + n + 300.2, "end": reset + n + 360.5}
    return chunks, marks, rows


def self_test():
    fails = []

    def check(cond, what):
        print("%s %s" % ("ok  " if cond else "FAIL", what))
        if not cond:
            fails.append(what)

    recs = split_lines([(1.0, b"ab"), (2.0, b"c\nd"), (3.0, b"e\n")])
    check([(r.t0, r.t1, r.text, r.cr) for r in recs]
          == [(1.0, 2.0, "abc", False), (2.0, 3.0, "de", False)],
          "split_lines: a line's first byte's read and its end's read")
    check(split_lines([(1.0, b"x\r\n")])[0].cr is True, "a CRLF line end has a CR")
    check(split_lines([(1.0, b"x\ry\n")])[0].cr is True, "a CR inside a line is a CR")
    check(reader_note((True, [])) == [], "a live PCAN reader: no note")
    note = reader_note(("reader died", ["VOID pcan: the pcan reader lost frames"]))
    check(len(note) == 1 and "covers only what it read" in note[0]
          and "lost frames" in note[0], "a stopped PCAN reader is noted")
    check(bursts([(1.0, b"aa"), (1.1, b"b"), (1.5, b"c")]) ==
          [(1.0, 1.1, 3), (1.5, 1.5, 1)], "bursts split on a gap over 0.2 s")
    check(keys(_status(5)) == ("t", "state", "v2c", "c2v"), "keys in order")
    check(kind(_status(5)) == "status" and kind(_diag(5)) == "diag"
          and kind("[5] MONITOR      x a=1 b=2 c=3") == "event"
          and kind("vehicle port -> listen-only (5 us)") is None, "kinds")

    rc, lines = judge_run(*_synth())
    print("\n".join("    " + ln for ln in lines))
    check(rc == 0, "a clean run PASSES (rc %d)" % rc)
    check(any(ln.startswith("PASS read: no stall") for ln in lines),
          "the stall part is judged")
    check(any("RECORD serial_attached 1 from" in ln and "first 0x7F4" in ln
              for ln in lines), "serial_attached's first value recorded")
    check(any("RECORD serial_attached 0 from" in ln for ln in lines),
          "serial_attached's change recorded")
    check(any(ln.startswith("PASS after the stop:") for ln in lines),
          "the lines after the stop judged")

    for label, kw, want in (
            ("a cut diag line", dict(cut_at=50), "diag line cut"),
            ("a line glued into another", dict(glue_at=60),
             "diag line starts inside it"),
            ("a status line glued into a diag line", dict(glue_status_at=65),
             "status line starts inside it"),
            ("a held tail (no zero-length packet)", dict(hold_at=70),
             "line(s) with first byte and line end"),
            ("a hole while reading", dict(hole=(80, 83)), "hole(s) in the t="),
            ("a CRLF line end", dict(crlf_at=90), "a CR"),
            ("an event line out of form",
             dict(event=(95, "[95] MONITOR      charge a=1 b=2")),
             "event line not in 8.3's form")):
        rc, lines = judge_run(*_synth(**kw))
        check(rc == 1 and any(want in ln for ln in lines),
              "%s FAILS (rc %d)" % (label, rc))
    rc, lines = judge_run(*_synth(event=(95, "[95] MONITOR      charge a=1 b=-2 c=3")))
    check(rc == 0, "a well-formed event line passes (rc %d)" % rc)
    rc, lines = judge_run(*_synth(n=300))
    check(rc == 3 and any(ln.startswith("VOID read: no stall") for ln in lines),
          "too few bursts: the stall part VOID, the run VOID (rc %d)" % rc)
    rc, lines = judge_run(*_synth(stale=True))
    check(rc == 0 and any("stop premise met" in ln for ln in lines),
          "a status line read before the reset is not the board's clock "
          "(rc %d)" % rc)
    rc, lines = judge_run(*_synth(stop_hole=False))
    check(rc == 3 and any("no hole" in ln for ln in lines),
          "a stop with no hole is VOID (rc %d)" % rc)
    rc, lines = judge_run([(1.0, b"ESP-ROM:esp32s3\r\n")], {"reset": 0.0,
                          "stop": 2.0, "resume": 3.0, "end": 4.0}, [])
    check(rc == 3, "no status line: VOID (rc %d)" % rc)
    check(verdict([True, None, True]) == (3, "VOID")
          and verdict([None, False]) == (1, "FAIL")
          and verdict([True, True]) == (0, "PASS"), "verdict")
    print("\nbench_usb_lines self-test: %s" % (
        "all checks OK" if not fails else "%d FAILED" % len(fails)))
    return 1 if fails else 0


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--can-fail", action="store_true",
                    help="run the self-test under each of MUTANTS")
    ap.add_argument("--port")
    ap.add_argument("--out")
    ap.add_argument("--read-s", type=float, default=READ_S)
    ap.add_argument("--stop-s", type=float, default=STOP_S)
    ap.add_argument("--resume-s", type=float, default=RESUME_S)
    a = ap.parse_args()
    if a.self_test:
        return self_test()
    if a.can_fail:
        import script_can_fail
        return script_can_fail.run(__file__, MUTANTS)
    if not (a.port and a.out):
        ap.error("--port and --out are required for a bench run")
    return run_bench(a)


MUTANTS = [
    ("a CR accepted", "        if r.cr:\n            why.append",
     "        if False:\n            why.append"),
    ("a cut line not seen",
     "            if len(sig) < len(want) and want[:len(sig)] == sig:",
     "            if False:"),
    ("a glued status line not seen",
     "        m = STATUS_START.search(r.text, 1)", "        m = None"),
    ("a glued diag line not seen",
     "        i = r.text.find(DIAG_START, 1)", "        i = -1"),
    ("the event form not checked",
     "        if k == \"event\" and not EVENT_FORM.match(r.text):",
     "        if False:"),
    ("a split line not seen",
     "    split = [r for r in recs if r.t1 - r.t0 > split_max]",
     "    split = []"),
    ("a line's first byte taken from its end's read",
     "            if not buf:\n                t0 = h",
     "            if True:\n                t0 = h"),
    ("too few bursts judged",
     "    if n_bursts < min_bursts:", "    if False:"),
    ("a hole while reading not seen",
     "    if hs:\n        return False, [\"FAIL %s every line arrives",
     "    if False:\n        return False, [\"FAIL %s every line arrives"),
    ("a stop with no hole judged",
     "    else:\n        oks.append(None)", "    else:\n        oks.append(True)"),
    ("VOID read as PASS",
     "    if any(o is None for o in oks):\n        return 3, \"VOID\"",
     "    if False:\n        return 3, \"VOID\""),
    ("FAIL read as PASS",
     "    if any(o is False for o in oks):\n        return 1, \"FAIL\"",
     "    if False:\n        return 1, \"FAIL\""),
    ("a stopped PCAN reader not noted", "    if ok is True:\n        return []",
     "    if True:\n        return []"),
    ("output from before the reset taken as the board's",
     " and r.t0 > marks[\"reset\"]), None)", "), None)"),
    ("serial_attached's bit 6 read",
     "        v = (data[4] >> 7) & 1", "        v = (data[4] >> 6) & 1"),
]


if __name__ == "__main__":
    sys.exit(main())
