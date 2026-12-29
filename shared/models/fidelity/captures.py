"""Reading the real captures the models are checked against. This is the one
reader: the checks here and a project's harness both use it.

WHERE A CAPTURE IS. A log that the CAN log archive holds is read from the
archive, by name:

    canarchive://<vehicle>/<original log name>

Only a log that the archive does not hold is read as a raw file, from the
reverse-it folder. The pin says which. No top-level log of CANLogs is read as
a file: every one of them is in the archive (user, 2026-12-28).

  CANARCHIVE_LOCAL or   how this machine reaches the archive. can-tools'
  CANARCHIVE_SSH        canbench/archive/remote.py describes them. Their values
                        are the machine's own: no committed file holds one, and
                        no message of this module prints one.
  REVERSE_IT_DIR        the reverse-it project folder, for raw files.
  CAN_TOOLS_DIR         the can-tools clone, for canbench.

THE TWO KINDS OF PIN. A capture in a pins.json has one of these:

    "frames": {"logs": ["canarchive://vtrux/a.log", ...],
               "bus": "all", "ids": "051 410 18FFD4C0",
               "count": 75608, "sha256": "..."}

    "file": {"path": "projects/vtrux/logs/b.log", "sha256": "..."}

  frames  The sha256 is over the frame records as they are read, not over a
          file's bytes. So a parse that changes is refused. "bus" and "ids" say
          what the pin covers: "all", or one channel number; "all", or the ids
          in hex. The server sends only those ids. More than one log is one
          capture in pieces: the logs are joined in the order given, which must
          be the order they were recorded in.
  file    The sha256 is over the file's bytes, and covers the whole file. The
          path is under REVERSE_IT_DIR, or starts with CANLogs/ and names a
          subfolder there. The file is copied once into scratch/, hashed in
          that one read, and the copy is parsed.

THE RECORDS (RECORD). One frame is 24 bytes, little-endian:

    int64    time in whole microseconds: UTC since 1970 from the archive,
             from the file's first frame for a raw file
    uint32   the CAN id
    uint16   the channel number, as the log numbers it
    uint8    flags: 1 for a 29-bit id, 2 for a frame the logger sent
    uint8    the DLC in the high four bits, the number of data bytes in the
             low four
    8 bytes  the data, filled up with zeros

A frames pin's sha256 is over these records, one after the other, in the order
of the log, with nothing before, between or after them. Error frames and events
are not in them.

NOTHING READ is refused, whatever the pin says: a pin that covers no frame, a
file with no frame, and a filter that leaves none. A new frames pin names, as
"no_frame", each id it covers that has no frame in the logs: a mistyped id, or
one the capture does not hold. Look at them before the pin is committed.

A CUT LAST LINE is left out. A logger that was stopped in the middle of a write
leaves a last line without its end, and the archive has no time for it. A new
frames pin names, as "cut", each log that has one.

TIME. The archive holds whole microseconds and this module rounds nothing: a
time that is not a whole microsecond is refused.

    python -B captures.py --install          canbench at the pinned commit
    python -B captures.py --pin LOG [LOG ...] [--ids "051 410"] [--bus N]
    python -B captures.py --pin-file PATH    print a new pin

Reading the archive needs a Python with numpy and pyarrow.
"""

import argparse
import hashlib
import json
import os
import re
import struct
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
SHARED = os.path.dirname(os.path.dirname(HERE))
for _p in ("bench", "tools", os.path.join("models", "python")):
    if os.path.join(SHARED, _p) not in sys.path:
        sys.path.insert(0, os.path.join(SHARED, _p))
from vtrux_bench import scratch                             # noqa: E402
from vtrux_pins import cantools                             # noqa: E402
from vtrux_pins.pinsfile import PinsError                   # noqa: E402

from vtrux_models import wire as P                          # noqa: E402

PINS = os.path.join(HERE, "pins.json")      # canbench, for the models' checks

RECORD = struct.Struct("<qIHBB8s")
DTYPE = np.dtype([("t", "<i8"), ("id", "<u4"), ("bus", "<u2"), ("flags", "u1"),
                  ("size", "u1"), ("data", "V8")])
EXTENDED, SENT = 1, 2

# The ids that tell the powertrain bus by content; never by channel number.
PT_ANCHORS = {0x051, P.CMD_ID, 0x410, 0x420, 0x430, 0x440,
              0x18FFD4C0, 0x18FFD7C0}
# A powertrain channel must carry at least this many DISTINCT anchor ids.
# One stray frame must not name a bus: the threshold is what makes a
# single-channel capture evidence rather than a selection among one candidate.
PT_MIN_ANCHORS = 5

# switched off by a mutant in test_captures.py, which must then fail
RULES = {"frames_pin": True, "file_pin": True, "cover": True, "bus": True,
         "log_order": True, "hide_server": True, "whole_us": True,
         "archived": True, "empty": True, "ids_seen": True, "cut": True}


class CaptureError(Exception):
    """A capture is missing, is not its pin, or cannot be read."""


class BusUnresolved(Exception):
    """The powertrain bus could not be identified from content."""


def scratch_run(name):
    """A scratch folder of this worktree, removed when the block ends."""
    return scratch.run(scratch.scratch_root(HERE), name)


# --------------------------------------------------------------------------
# canbench
# --------------------------------------------------------------------------

_canbench = None


def use_canbench(pins_path=PINS):
    """canbench at the can-tools commit that a pins file names (shared/tools
    R35), and the folder it is in is checked against that commit. A harness
    calls this once with its own pins file, before it reads a capture; else
    the first read takes the models' own, PINS. canbench from anywhere else is
    refused."""
    global _canbench
    try:
        _canbench = cantools.use(pins_path)
    except PinsError as e:
        raise CaptureError(str(e))
    return _canbench


def _hidden(text):
    """The text without this machine's archive settings."""
    if RULES["hide_server"]:
        for var in ("CANARCHIVE_LOCAL", "CANARCHIVE_SSH_KEY",
                    "CANARCHIVE_SSH_OPTS", "CANARCHIVE_SSH"):
            value = os.environ.get(var, "").strip()
            for v in {value, " ".join(value.replace('"', "").split())}:
                if v:
                    text = text.replace(v, "$" + var)
    return text


def _parse(source, **how):
    """canbench's frames of a source, its errors as CaptureError."""
    if _canbench is None:
        use_canbench()
    from canbench.archive.remote import RemoteArchiveError, RemoteSource
    from canbench.parsers import parse_file
    name = source if source.startswith("canarchive:") else os.path.basename(source)
    try:
        if name is source and RULES["cut"]:
            from canbench.archive import direct
            src = RemoteSource(source)
            if _has_tail(src.meta):
                src.meta = dict(src.meta, tail="", tail_nuls=0)
                yield from direct.records(src, **how)
                return
        yield from parse_file(source, **how)
    except ImportError as e:
        raise CaptureError("%s: this Python cannot read the archive (%s). It "
                           "needs numpy and pyarrow" % (name, e)) from None
    except (OSError, ValueError, KeyError, RemoteArchiveError) as e:
        raise CaptureError("%s: %s: %s" % (name, type(e).__name__,
                                           _hidden(str(e)))) from None


def _has_tail(meta):
    """Whether an archived log has a last line without its end."""
    return bool(meta["tail"] or meta["tail_nuls"])


def cut_logs(logs):
    """The archived logs whose last line is cut."""
    if _canbench is None:
        use_canbench()
    from canbench.archive.remote import RemoteSource
    return [x for x in logs if _has_tail(RemoteSource(x).meta)]


# --------------------------------------------------------------------------
# records
# --------------------------------------------------------------------------

def record(f):
    """One canbench frame as its 24 bytes."""
    us = f.timestamp * 1e6
    t = round(us)
    # a float holds a time of today to 0.31 us, so nearer than 0.4 is exact
    if abs(us - t) > 0.4 and RULES["whole_us"]:
        raise CaptureError("a time of %r s is not a whole microsecond"
                           % f.timestamp)
    n = len(f.data)
    if n > 8 or not 0 <= f.dlc <= 15:
        raise CaptureError("a frame of %d bytes, DLC %d: only classic CAN is "
                           "read" % (n, f.dlc))
    return RECORD.pack(t, f.arbitration_id, f.bus,
                       EXTENDED * bool(f.is_extended) | SENT * bool(f.is_tx),
                       f.dlc << 4 | n, bytes(f.data))


def records(frames, ids=None, bus=None):
    """The records of canbench frames, of these ids and this channel only."""
    out = bytearray()
    for f in frames:
        if (ids is None or f.arbitration_id in ids) and (
                bus is None or f.bus == bus):
            out += record(f)
    return out


def digest(recs):
    return hashlib.sha256(recs).hexdigest()


class Capture:
    """The frames of one capture, in memory. `t0_us` is the first one's time,
    in microseconds; frames() counts from it."""

    def __init__(self, name, recs):
        self.name = name
        self.recs = np.frombuffer(bytes(recs), DTYPE)
        self.t0_us = int(self.recs["t"][0]) if len(self.recs) else None

    def __len__(self):
        return len(self.recs)

    def evidence(self):
        """{channel: (anchor frames, set of PT_ANCHORS ids seen, all frames)}
        of what was read. Without all PT_ANCHORS among the ids read, a channel
        shows fewer than it carries."""
        ev = {}
        anchors = np.array(sorted(PT_ANCHORS), "<u4")
        for bus in np.unique(self.recs["bus"]):
            ids = self.recs["id"][self.recs["bus"] == bus]
            mine = ids[np.isin(ids, anchors)]
            ev[int(bus)] = (len(mine), {int(i) for i in np.unique(mine)}, len(ids))
        return ev

    def pt_bus(self):
        """(channel, why): the powertrain bus by content, or BusUnresolved."""
        return choose_pt_bus(self.evidence())

    def _pick(self, bus, ids):
        r, keep = self.recs, np.ones(len(self.recs), bool)
        if bus is not None:
            keep &= r["bus"] == bus
        if ids is not None:
            keep &= np.isin(r["id"], np.array(sorted(ids), "<u4"))
        return r[keep]

    def frames(self, bus=None, ids=None):
        """(t_s, channel, id, data) of the frames of a channel and of some ids,
        in the order of the log. t_s is from the capture's first record."""
        for t, i, b, _f, n, d in RECORD.iter_unpack(self._pick(bus, ids).tobytes()):
            yield (t - self.t0_us) / 1e6, b, i, d[:n & 15]

    def on_bus(self, bus, ids, also=()):
        """(t_s, id, data) of the ids on one channel, timed from the first of
        them. The ids in `also` come too, from that first frame on: they do not
        set the time's zero."""
        r = self._pick(bus, set(ids) | set(also))
        first = np.flatnonzero(np.isin(r["id"], np.array(sorted(ids), "<u4")))
        if not len(first):
            return
        r = r[first[0]:]
        t0 = int(r["t"][0])
        for t, i, _b, _f, n, d in RECORD.iter_unpack(r.tobytes()):
            yield (t - t0) / 1e6, i, d[:n & 15]


# --------------------------------------------------------------------------
# reading a pinned capture
# --------------------------------------------------------------------------

_LOG = re.compile(r"canarchive://[A-Za-z0-9_-]+/[^/\\]+\Z")
_SHA = re.compile(r"[0-9a-f]{64}\Z")


def ids_text(ids):
    """A pin's "ids" for a set of ids, None for all."""
    return "all" if ids is None else " ".join("%03X" % i for i in sorted(set(ids)))


def cover_of(pin):
    """(ids or None for all, channel or None for all) that a frames pin
    covers."""
    ids, bus = pin.get("ids"), pin.get("bus")
    try:
        ids = None if ids == "all" else frozenset(int(x, 16) for x in ids.split())
        bus = None if bus == "all" else int(bus)
    except (AttributeError, TypeError, ValueError):
        raise CaptureError('a frames pin says what it covers: "ids" is "all" or '
                           'hex ids, "bus" is "all" or a channel; not %r, %r'
                           % (pin.get("ids"), pin.get("bus")))
    if ids is not None and not ids:
        raise CaptureError("a frames pin covers no id")
    return ids, bus


def read_logs(logs, ids=None, bus=None):
    """The records of archived logs, joined in the order given."""
    out, last = bytearray(), None
    for log in logs:
        if not _LOG.match(log):
            raise CaptureError("not canarchive://<vehicle>/<log name>: %r" % log)
        one = records(_parse(log, ids=ids, utc=True), bus=bus)
        if one:
            first = RECORD.unpack_from(one)[0]
            if last is not None and first <= last and RULES["log_order"]:
                raise CaptureError("%s starts before the log given ahead of it"
                                   % log)
            last = first
        out += one
    return out


def raw_path(path):
    """Where a file pin's path is on this machine."""
    root = os.environ.get("REVERSE_IT_DIR", "").strip()
    if not root:
        raise CaptureError("REVERSE_IT_DIR is not set (the reverse-it folder)")
    parts = path.split("/")
    if "\\" in path or ":" in path or {"", ".", ".."} & set(parts):
        raise CaptureError("not a path under the reverse-it folder: %r" % path)
    if parts[0] == "CANLogs":
        if len(parts) < 4 and RULES["archived"]:
            raise CaptureError("%s: the archive holds every top-level log of "
                               "CANLogs. Pin its frames" % path)
        root = os.path.join(root, "..", "..")
    return os.path.normpath(os.path.join(root, *parts))


def read_raw(path, sha256, ids=None):
    """The records of a raw file, refused if it is not its sha256 (None: not
    checked, for a new pin) -> (records, sha256)."""
    src = raw_path(path)
    with scratch_run("models-capture") as d:
        copy, h = os.path.join(d, os.path.basename(src)), hashlib.sha256()
        try:
            with open(src, "rb") as f, open(copy, "wb") as g:
                for b in iter(lambda: f.read(1 << 20), b""):
                    h.update(b)
                    g.write(b)
        except OSError as e:
            raise CaptureError("%s: %s" % (path, e.strerror or e)) from None
        got = h.hexdigest()
        if sha256 is not None and got != sha256 and RULES["file_pin"]:
            raise CaptureError("%s: sha256 %s, pinned %s"
                               % (path, got[:16], sha256[:16]))
        return records(_parse(copy), ids), got


def check_pin(name, cap):
    """The capture's one pin -> ("frames" or "file", pin); CaptureError when
    it has none, both, or one that is not complete."""
    kinds = [k for k in ("frames", "file") if k in cap]
    if len(kinds) != 1:
        raise CaptureError("%s: a capture has one pin, frames or file; this has "
                           "%s" % (name, " and ".join(kinds) or "none"))
    pin = cap[kinds[0]]
    if not _SHA.match(str(pin.get("sha256"))):
        raise CaptureError("%s: its pin has no sha256" % name)
    if kinds[0] == "file":
        if not isinstance(pin.get("path"), str):
            raise CaptureError("%s: its file pin has no path" % name)
        raw_path(pin["path"])
    else:
        if not pin.get("logs") or not isinstance(pin["logs"], list):
            raise CaptureError("%s: its frames pin names no log" % name)
        cover_of(pin)
    return kinds[0], pin


def sources_of(cap):
    """The names of a pinned capture's logs, or of its file."""
    return list(cap["frames"]["logs"]) if "frames" in cap else [cap["file"]["path"]]


def _some(name, recs, ids, bus=None):
    """The records, refused when there is none."""
    if not len(recs) and RULES["empty"]:
        raise CaptureError("%s: no frame of ids %s on channel %s"
                           % (name, ids_text(ids), "all" if bus is None else bus))
    return recs


def read(name, cap, ids=None):
    """The Capture `name` of a pins.json, `cap` its entry there. Refused unless
    it is its pin, and when no frame is left. With `ids`, only those ids are
    kept, after the check; a frames pin must cover them."""
    kind, pin = check_pin(name, cap)
    want = None if ids is None else frozenset(ids)
    if kind == "file":
        return Capture(name, _some(name, read_raw(pin["path"], pin["sha256"],
                                                  want)[0], want))
    has, bus = cover_of(pin)
    if RULES["cover"] and None not in (want, has) and want - has:
        raise CaptureError("%s: its pin does not cover %s"
                           % (name, ids_text(want - has)))
    recs = read_logs(pin["logs"], has, bus if RULES["bus"] else None)
    got = digest(recs)
    if got != pin["sha256"] and RULES["frames_pin"]:
        raise CaptureError(
            "%s: the archive's frames are not the pinned ones: %d frames, "
            "sha256 %s; pinned %s, %s" % (name, len(recs) // RECORD.size, got[:16],
                                         pin.get("count"), pin["sha256"][:16]))
    cap = Capture(name, _some(name, recs, has, bus))
    if want is not None and want != has:
        cap.recs = _some(name, cap._pick(None, want), want, bus)
        cap.t0_us = int(cap.recs["t"][0]) if len(cap.recs) else None
    return cap


def make_frames_pin(logs, ids=None, bus=None):
    """A new frames pin. Refused when it covers no frame. An id it covers that
    has none is named in it, and a log whose last line is cut."""
    recs = _some(", ".join(logs), read_logs(logs, ids, bus), ids, bus)
    seen = np.unique(np.frombuffer(bytes(recs), DTYPE)["id"]).tolist()
    none = set(ids or ()) - set(seen) if RULES["ids_seen"] else ()
    pin = {"logs": list(logs), "bus": "all" if bus is None else bus,
           "ids": ids_text(ids), "count": len(recs) // RECORD.size,
           "sha256": digest(recs)}
    if none:
        pin["no_frame"] = ids_text(none)
    cut = cut_logs(logs)
    if cut:
        pin["cut"] = cut
    return {"frames": pin}


def make_file_pin(path):
    recs, sha256 = read_raw(path, None)
    _some(path, recs, None)
    return {"file": {"path": path, "sha256": sha256}}


# --------------------------------------------------------------------------
# the powertrain bus
# --------------------------------------------------------------------------

def choose_pt_bus(ev, min_anchors=None):
    """-> (bus, why), or raise BusUnresolved saying why.

      - exactly one channel may carry anchors: anchors on two channels do not
        separate, and that is refused, not resolved by count;
      - that channel must carry >= min_anchors distinct anchor ids;
      - no anchors anywhere is refused."""
    k = PT_MIN_ANCHORS if min_anchors is None else min_anchors
    claim = {b: v for b, v in ev.items() if v[1]}
    desc = ", ".join("channel %s: %d of %d anchors, %d frames"
                     % (b, len(v[1]), len(PT_ANCHORS), v[2])
                     for b, v in sorted(ev.items(), key=lambda x: str(x[0])))
    if not claim:
        raise BusUnresolved("no powertrain anchor on any channel (%s)"
                            % (desc or "no frames"))
    if len(claim) > 1:
        raise BusUnresolved("UNRESOLVED -- powertrain anchors on %d channels, "
                            "so they do not separate (%s)" % (len(claim), desc))
    bus, (_frames_n, ids, _total) = next(iter(claim.items()))
    if len(ids) < k:
        raise BusUnresolved("channel %s carries only %d distinct powertrain "
                            "anchor(s) (%s), fewer than %d -- not evidence of "
                            "the bus (%s)" % (bus, len(ids), ", ".join(
                                "0x%X" % i for i in sorted(ids)), k, desc))
    return bus, ("channel %s by content: %d of %d anchors; %s"
                 % (bus, len(ids), len(PT_ANCHORS), desc))


# --------------------------------------------------------------------------
# gene_check.py's captures, as raw files. They go when it reads with read()
# --------------------------------------------------------------------------

def default_places():
    """(the flat CANLogs folder, the old logs/ folder)."""
    root = os.environ.get("REVERSE_IT_DIR", "").strip()
    if not root:
        raise CaptureError("REVERSE_IT_DIR is not set (the reverse-it folder)")
    return (os.path.normpath(os.path.join(root, "..", "..", "CANLogs",
                                          "VtruxLogs")),
            os.path.join(root, "projects", "vtrux", "logs"))


def locate_log(rel, places):
    """A capture's path under an old folder -> (path, place): its base name in
    the flat CANLogs folder first, then `rel` under the old folder. `places` is
    (CANLogs folder, old folder)."""
    for p, place in ((os.path.join(places[0], os.path.basename(rel)), "CANLogs"),
                     (os.path.join(places[1], *rel.split("/")), "reverse-it")):
        if os.path.isfile(p):
            return p, place
    raise CaptureError("capture %s is in neither place" % rel)


def main():
    ap = argparse.ArgumentParser(description="Pins for captures.")
    act = ap.add_mutually_exclusive_group(required=True)
    act.add_argument("--install", action="store_true",
                     help="write canbench at the pinned commit into scratch/")
    act.add_argument("--pin", nargs="+", metavar="LOG",
                     help="print a frames pin of canarchive:// logs")
    act.add_argument("--pin-file", metavar="PATH",
                     help="print a file pin of a raw file")
    ap.add_argument("--ids", help='the hex ids the pin covers, as "051 410"; '
                                  "all when left out")
    ap.add_argument("--bus", type=int, help="the channel the pin covers; all "
                                            "when left out")
    a = ap.parse_args()
    try:
        if a.install:
            where, new = cantools.install(PINS)
            print("canbench %s %s" % (os.path.basename(where)[:12],
                                      "written" if new else "is there"))
            return 0
        if a.pin:
            ids, _bus = cover_of({"ids": a.ids or "all", "bus": "all"})
            pin = make_frames_pin(a.pin, ids, a.bus)
            if "no_frame" in pin["frames"]:
                print("NO FRAME of %s: mistyped, or not in the capture?"
                      % pin["frames"]["no_frame"], file=sys.stderr)
        else:
            pin = make_file_pin(a.pin_file)
    except (CaptureError, PinsError) as e:
        print("REFUSED -- %s" % e)
        return 2
    print(json.dumps(pin, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
