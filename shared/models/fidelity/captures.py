"""Reading the real captures the models are checked against: where a capture
is, its powertrain bus, and its frames.

Moved from the charge-interposer's paths.py and replay.py (charge-interposer/
main 2571fc55, 2026-12-28), the parts the extractor used.

  REVERSE_IT_DIR     the reverse-it project folder. The captures are in
                     CANLogs/VtruxLogs, two levels above it, by base name
                     (user, 2026-12-17), or at their old path under its
                     projects/vtrux/logs/.
  VTRUX_PUBLIC_REPO  the canbus-reveng-vtrux-coda clone. Its canre library
                     parses the captures, at one commit (CANRE_COMMIT) that
                     is taken out of the clone's git for each run.
"""

import importlib
import io
import os
import subprocess
import sys
import tarfile

HERE = os.path.dirname(os.path.abspath(__file__))
SHARED = os.path.dirname(os.path.dirname(HERE))
if os.path.join(SHARED, "bench") not in sys.path:
    sys.path.insert(0, os.path.join(SHARED, "bench"))
from vtrux_bench import scratch                             # noqa: E402

from vtrux_models import wire as P                          # noqa: E402

CANRE_COMMIT = "ffbe0291f7b817360f03f1082e07240804cf6084"   # canre 0.1.0
LOG_NEW, LOG_OLD = "CANLogs", "reverse-it"

# The ids that tell the powertrain bus by content; never by channel number.
PT_ANCHORS = {0x051, P.CMD_ID, 0x410, 0x420, 0x430, 0x440,
              0x18FFD4C0, 0x18FFD7C0}
# A powertrain channel must carry at least this many DISTINCT anchor ids.
# One stray frame must not name a bus: the threshold is what makes a
# single-channel capture evidence rather than a selection among one candidate.
PT_MIN_ANCHORS = 5


class CaptureError(Exception):
    """A capture, or what is needed to read it, is missing."""


class BusUnresolved(Exception):
    """The powertrain bus could not be identified from content."""


def scratch_run(name):
    """A scratch folder of this worktree, removed when the block ends."""
    return scratch.run(scratch.scratch_root(HERE), name)


# --------------------------------------------------------------------------
# where a capture is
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
    """A capture named by its path under the old logs/ folder (the key the
    models' pins use) -> (path, place).

    First its base name in the flat CANLogs folder, then `rel` under the old
    folder. A capture in both is taken from CANLogs, the folder it moves to:
    the pins say whether its bytes are the pinned ones. `places` is (CANLogs
    folder, old folder), either None to leave it out."""
    new_dir, old_dir = places
    tried = []
    if new_dir is not None:
        p = os.path.join(new_dir, os.path.basename(rel))
        if os.path.isfile(p):
            return p, LOG_NEW
        tried.append(p)
    if old_dir is not None:
        p = os.path.join(old_dir, *rel.split("/"))
        if os.path.isfile(p):
            return p, LOG_OLD
        tried.append(p)
    raise CaptureError("capture %s is in neither place: %s"
                       % (rel, ", ".join(tried) or "no place given"))


# --------------------------------------------------------------------------
# canre
# --------------------------------------------------------------------------

def use_canre(work):
    """Import canre as it is at CANRE_COMMIT, taken from the public clone's
    git into `work`. Git checks the objects, so the bytes are that commit's.
    A canre already imported from anywhere else is refused."""
    repo = os.environ.get("VTRUX_PUBLIC_REPO", "").strip()
    if not repo:
        raise CaptureError("VTRUX_PUBLIC_REPO is not set (the "
                           "canbus-reveng-vtrux-coda clone)")
    d = os.path.join(work, "canre-" + CANRE_COMMIT[:12])
    r = subprocess.run(["git", "-C", repo, "archive", CANRE_COMMIT, "canre"],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if r.returncode:
        raise CaptureError("canre %s is not in %s (git fetch it): %s" % (
            CANRE_COMMIT[:12], repo,
            r.stderr.decode("utf-8", "replace").strip()))
    with tarfile.open(fileobj=io.BytesIO(r.stdout)) as tar:
        tar.extractall(d, filter="data")
    if "canre" in sys.modules:
        raise CaptureError("canre was already imported from %s"
                           % sys.modules["canre"].__file__)
    sys.path.insert(0, d)
    got = os.path.realpath(importlib.import_module("canre.parsers").__file__)
    if not got.startswith(os.path.realpath(d) + os.sep):
        raise CaptureError("import canre loaded %s, not the pinned commit" % got)


def _frames(path):
    from canre.parsers import parse_file
    return parse_file(path)


# --------------------------------------------------------------------------
# the powertrain bus
# --------------------------------------------------------------------------

def pt_bus_evidence(path, sample=400000):
    """{bus: (frames, set of PT_ANCHORS ids seen, all frames)} over the
    first `sample` frames, for every channel present."""
    ev = {}
    n = 0
    for fr in _frames(path):
        frames, ids, total = ev.get(fr.bus, (0, set(), 0))
        if fr.arbitration_id in PT_ANCHORS:
            frames += 1
            ids.add(fr.arbitration_id)
        ev[fr.bus] = (frames, ids, total + 1)
        n += 1
        if n >= sample:
            break
    return ev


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


def detect_pt_bus_why(path, sample=400000):
    """(bus, why): the powertrain bus and the evidence line for a run file."""
    return choose_pt_bus(pt_bus_evidence(path, sample))


def iter_pt(path, bus, ids, also=()):
    """Yield (t_s, arb_id, data) of the given ids on the given bus, timed
    from the first of them. The ids in `also` are yielded too, from that
    first frame on: they do not set the time's zero."""
    t0 = None
    for fr in _frames(path):
        if fr.bus != bus:
            continue
        if fr.arbitration_id in ids:
            if t0 is None:
                t0 = fr.timestamp
        elif t0 is None or fr.arbitration_id not in also:
            continue
        yield fr.timestamp - t0, fr.arbitration_id, bytes(fr.data)
