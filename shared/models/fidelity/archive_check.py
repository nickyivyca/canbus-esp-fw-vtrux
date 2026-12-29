"""Does the CAN log archive give the same frames as the files the models were
pinned to? A one-time check, for the move from file pins to frames pins
(charge-interposer reviewer, 2026-12-28, item c).

    python -B archive_check.py FOLDER [--can-fail] [--jobs N]

FOLDER holds the raw logs by base name. The logs are those of the five models'
pins.json at the commit BASE, before the move, that the archive holds. For each:

  1. The file is read once. Its sha256 must be its pin at BASE.
  2. In that read, grep takes the lines with the ids that a check uses, and
     canbench parses them. A log of at most ALL_IDS_MB is parsed whole too.
  3. The archive gives its frames of the same ids. Every record must be the
     file's: time, channel, id, flags, DLC and data, in the same order. The
     file's clock is local, so its first frame is put at the archive's time and
     every other one is compared from there, to the microsecond.
  4. The records made from the files must have the sha256 that the models'
     frames pins now hold.

--can-fail changes the records of one file: one bit, one time by a microsecond,
one frame less, two frames changed over, and one byte of the file itself. Each
must be found.

Exit 0 all the same, 1 a difference, 2 a file is missing or is not its pin.
"""

import argparse
import hashlib
import json
import multiprocessing as mp
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "python"))
from vtrux_models.fidelity import captures as C             # noqa: E402
from vtrux_models.fidelity import gene_check as GC          # noqa: E402
from vtrux_models.fidelity import gene_speed as SP          # noqa: E402
from vtrux_models.fidelity import measures as SF            # noqa: E402

BASE = "1138ae51"
MINE = ("vcu", "bms", "charger")
# where these pins are now, if not in the folder they were in at BASE
NOW = {"vcu": os.path.join("vcm", "charge_pins.json")}
IDS = {False: frozenset(SF.IDS | SF.ALSO_IDS | C.PT_ANCHORS),
       True: frozenset(set(GC.IDS) | C.PT_ANCHORS | SP.OBD_ANCHORS
                       | SP.VEHICLE_ONLY | {SP.ECM_ID})}
ALL_IDS_MB = 100
RAW = ("unidentified-bus/", "gen-inhibit/", "gen-inhibit-truck/")


def pinned():
    """{log name: (sha256, whether gene_check reads it)} at BASE."""
    out = {}
    for m in MINE + ("gene", "vcm"):
        r = subprocess.run(["git", "-C", HERE, "show",
                            "%s:shared/models/%s/pins.json" % (BASE, m)],
                           check=True, capture_output=True, text=True)
        for c in json.loads(r.stdout)["captures"].values():
            for rel, sha in c["files"]:
                if not rel.startswith(RAW):
                    out[os.path.basename(rel)] = (sha, m not in MINE)
    return out


def file_records(path, ids, work, change=None):
    """(sha256 of the file, its records of the ids) from one read. The time is
    from the first of them."""
    cut = os.path.join(work, os.path.basename(path))
    h = hashlib.sha256()
    pat = r"^\*\*\*| 0x0*(%s) " % "|".join("%X" % i for i in sorted(ids))
    with open(cut, "wb") as out:
        g = subprocess.Popen(["grep", "-aiE", pat], stdin=subprocess.PIPE,
                             stdout=out, env=dict(os.environ, LC_ALL="C"))
        with open(path, "rb") as f:
            for b in iter(lambda: f.read(1 << 20), b""):
                if change:
                    b, change = change(b), None
                h.update(b)
                g.stdin.write(b)
        g.stdin.close()
        if g.wait():
            raise C.CaptureError("grep exits %d on %s" % (g.returncode, path))
    recs = C.records(C._parse(cut, ids=ids))
    os.remove(cut)
    return h.hexdigest(), recs


def at(recs, t0):
    """The records with the first one's time at t0."""
    a = C.np.frombuffer(bytes(recs), C.DTYPE).copy()
    if len(a):
        a["t"] += t0 - a["t"][0]
    return a.tobytes()


def compare(a, b):
    """None, or how the archive's records `a` differ from the file's `b`."""
    if a == b:
        return None
    n = C.RECORD.size
    k = next((k for k in range(0, min(len(a), len(b)), n) if a[k:k + n] != b[k:k + n]),
             min(len(a), len(b)))
    return "%d frames in the archive, %d in the file; frame %d is the first " \
           "that differs" % (len(a) // n, len(b) // n, k // n)


def one(args):
    """(name, figures, problem, records) of one log."""
    folder, name, sha, gene = args
    path, t, said = os.path.join(folder, name), time.monotonic(), []
    url = "canarchive://vtrux/" + name
    try:
        with C.scratch_run("archive-check") as work:
            got, recs = file_records(path, IDS[gene], work)
        if got != sha:
            return name, "", "REFUSED: sha256 %s, pinned %s" % (got[:16], sha[:16]), b""
        ours = C.read_logs([url], IDS[gene])
        recs = at(recs, C.RECORD.unpack_from(ours)[0])
        said.append("%d frames of %d ids" % (len(recs) // C.RECORD.size, len(IDS[gene])))
        bad = compare(bytes(ours), recs)
        if not bad and os.path.getsize(path) <= ALL_IDS_MB * 1e6:
            whole = C.read_logs([url])
            text = at(C.records(C._parse(path)), C.RECORD.unpack_from(whole)[0])
            said.append("%d of all ids" % (len(text) // C.RECORD.size))
            bad = compare(bytes(whole), text)
    except (C.CaptureError, OSError) as e:
        return name, "", "REFUSED: %s" % e, b""
    return name, "%s, %.0f s" % ("; ".join(said), time.monotonic() - t), bad, recs


def can_fail(folder, name, sha):
    """Changes to the smallest log, each of which must be found."""
    ours = bytes(C.read_logs(["canarchive://vtrux/" + name], IDS[False]))
    t0, n = C.RECORD.unpack_from(ours)[0], C.RECORD.size
    path = os.path.join(folder, name)
    with C.scratch_run("archive-check") as work:
        got, recs = file_records(path, IDS[False], work)
        hurt, _r = file_records(path, IDS[False], work,
                                lambda b: b[:-1] + bytes([b[-1] ^ 1]))
    recs = at(recs, t0)
    k = len(recs) // n // 2 * n
    q = next(j for j in range(k, len(recs), n) if recs[j:j + n] != recs[j + n:j + 2 * n])
    a, b, rest = recs[:q], recs[q:q + n], recs[q + n:]
    cases = {
        "nothing changed": (got == sha and compare(ours, recs) is None, True),
        "one bit of one frame": (compare(ours, a + b[:16] + bytes([b[16] ^ 1])
                                         + b[17:] + rest) is None, False),
        "one time by 1 us": (compare(ours, a + bytes([b[0] ^ 1]) + b[1:] + rest)
                             is None, False),
        "one frame less": (compare(ours, a + rest) is None, False),
        "the last frame gone": (compare(ours, recs[:-n]) is None, False),
        "two frames changed over": (compare(ours, a + rest[:n] + b + rest[n:])
                                    is None, False),
        "one bit of the file": (hurt == sha, False)}
    bad = 0
    print("\ncan-fail, on %s" % name)
    for what, (same, want) in cases.items():
        bad += same != want
        print("%-9s %s" % (("ok" if want else "caught") if same == want
                           else "SURVIVED", what))
    return len(cases) - 1, bad


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("folder")
    ap.add_argument("--can-fail", action="store_true")
    ap.add_argument("--jobs", type=int, default=8)
    a = ap.parse_args()
    logs = pinned()
    lost = [n for n in logs if not os.path.isfile(os.path.join(a.folder, n))]
    if lost:
        print("REFUSED: not in the folder: %s" % ", ".join(sorted(lost)))
        return 2
    try:
        C.use_canbench()
    except C.CaptureError as e:
        print("REFUSED: %s" % e)
        return 2
    size = {n: os.path.getsize(os.path.join(a.folder, n)) for n in logs}
    jobs = [(a.folder, n) + logs[n] for n in sorted(logs, key=lambda n: -size[n])]
    recs, bad, no = {}, 0, 0
    with mp.get_context("fork").Pool(a.jobs) as pool:
        for name, said, problem, r in pool.imap_unordered(one, jobs, chunksize=1):
            recs[name] = r
            bad += problem is not None
            no += bool(problem) and problem.startswith("REFUSED")
            print("%-5s %s: %s" % ("same" if problem is None else "DIFF", name,
                                   problem or said), flush=True)
    pins = 0
    for m in MINE:
        with open(os.path.join(
                HERE, "..", NOW.get(m, os.path.join(m, "pins.json"))), encoding="utf-8") as f:
            for name, cap in json.load(f)["captures"].items():
                if "frames" not in cap:
                    continue
                h = C.digest(b"".join(recs[x.rsplit("/", 1)[1]]
                                      for x in cap["frames"]["logs"]))
                pins += 1
                if h != cap["frames"]["sha256"]:
                    bad += 1
                    print("DIFF  %s/pins.json: %s is not the files' frames" % (m, name))
    print("%d frames pins of %s made again from the files" % (pins, ", ".join(MINE)))
    n = missed = 0
    if a.can_fail:
        small = min((x for x in logs if not logs[x][1]), key=size.get)
        n, missed = can_fail(a.folder, small, logs[small][0])
    print("\nRESULT: %d logs, %.1f GB: %d different%s" % (
        len(logs), sum(size.values()) / 1e9, bad,
        "; can-fail %d of %d caught" % (n - missed, n) if a.can_fail else ""))
    return 2 if no else 1 if bad or missed else 0


if __name__ == "__main__":
    sys.exit(main())
