"""Filter raw captures down to the charge-control ids, each capture read once
(spec 9.1; tester, 2026-12-18, the charge-interposer reviewer's tracker row
"Capture read errors through the filter").

The harness's own copy of reverse-it's notes/artifacts/charge_cmd_filter.sh,
which no role owns and which is not committed. Its output is byte-identical
to that script's for the same inputs in the same order (`--vs-script` shows
it on every pinned capture). What it adds: each capture is read ONCE, and
that one read is both hashed (sha256) and fed to grep through its stdin, so
the hash a pin is checked against is the hash of the bytes filtered. The
filter is refused (CaptureRefused, the output removed) when:

  - reading a capture raises an error (SeaDrive gives EIO when a download
    fails: 2026-12-18 03:39, fid-reference);
  - a capture gives fewer or more bytes than its size when it was opened,
    or its size changes while it is read (a short read);
  - a capture's sha256 is not its pin, when the caller gives pins;
  - grep exits with an error (not 0 or 1) or writes anything to stderr.
    This covers a capture with a NUL byte or bytes that are not UTF-8:
    grep then stops printing lines and says "binary file matches" on
    stderr, so the script's output is cut short without an error.

The script, for reference:

    head -20 "$1" | grep '^\\*\\*\\*' > "$out"
    for f in "$@"; do grep -E "$pat" "$f" >> "$out"; done

so the output is the first file's '***' header lines among its first 20
lines, then each file's matching lines in order. With order_by_header the
files are put in START DATE header order first (vtrux_charge_M1's chunk
numbers wrap; sim_fidelity_ref sorts every capture this way); the header is
read from the same single read, and each file's lines then go to a part
file in a scratch_dir run folder until the order is known.

    python3.13 -B capture_filter.py OUT IN [IN ...]   # as the script
    python3.13 -B capture_filter.py --vs-script       # every pinned capture

--vs-script runs the script and this filter on each regress case and each
sim_fidelity_ref capture with its pins, files in the filter's order, and
compares the two outputs' sha256 (build.slice: it reads every pinned
capture twice, about 10 GB each time).
"""

import hashlib
import os
import re
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scratch_dir                                          # noqa: E402

# The script's pattern, as grep -E reads it. 18FFD8C0
# (BELINV_chargePilotOnlineTime) was added to the script 2026-09-30.
PATTERN = (" 0x(18EFC000|18EFB3FE|18FFD4C0|18FFD7C0|18FFD8C0|18FFD9C0|"
           "410|411|412|420|430|440|50|600|644|649|596) ")
HEADER_PATTERN = r"^\*\*\*"
HEAD_LINES = 20
CHUNK = 1 << 20
HEAD_MAX = 16 << 20     # a header region longer than this is not looked past

# switched off by a mutant in capture_filter_test.py, which must then fail
RULES = {"read_error": True, "short_read": True, "pin": True,
         "grep_status": True}


class CaptureRefused(Exception):
    pass


def grep_command():
    """The grep the script would run: the one on PATH (on madhouse-debian
    that is ugrep's grep). On Windows, Git's, as regress.py chose Git's
    bash."""
    g = shutil.which("grep")
    if g:
        return g
    git = r"C:\Program Files\Git\usr\bin\grep.exe"
    if os.name == "nt" and os.path.isfile(git):
        return git
    raise CaptureRefused("no grep on PATH")


def head_lines(head, n=HEAD_LINES):
    """The bytes `head -n` gives for a file that starts with `head`."""
    pos = 0
    for _ in range(n):
        j = head.find(b"\n", pos)
        if j < 0:
            return head
        pos = j + 1
    return head[:pos]


def _head_done(head):
    """True once `head` holds HEAD_LINES whole lines and a line that is not
    a '***' header line (where header_key stops)."""
    if head.count(b"\n") < HEAD_LINES:
        return False
    for line in head.split(b"\n")[:-1]:
        if not line.startswith(b"***"):
            return True
    return False


def header_key(head):
    """The START DATE of a BUSMASTER capture from its first bytes, as a
    sortable tuple; (9999,) when it has none. As regress.py's and
    sim_fidelity_ref.py's key read it from the file before 2026-12-18."""
    for line in head.decode("utf-8", "replace").splitlines():
        if line.startswith("***START DATE"):
            m = re.search(r"TIME (\d+):(\d+):(\d+) (\d+):(\d+):(\d+)", line)
            if m:
                d, mo, y, H, Mi, S = map(int, m.groups())
                return (y, mo, d, H, Mi, S)
        if not line.startswith("***"):
            break
    return (9999,)


def header_bytes(head, grep=None):
    """The script's first line: head -20 | grep '^\\*\\*\\*'."""
    r = subprocess.run([grep or grep_command(), HEADER_PATTERN],
                       input=head_lines(head), stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE)
    if RULES["grep_status"] and (r.returncode not in (0, 1) or r.stderr):
        raise CaptureRefused("grep (header) exit %d: %s"
                             % (r.returncode, r.stderr.decode("utf-8", "replace")
                                .strip()[:300]))
    return r.stdout


def open_capture(path):
    """Opens a capture for its one read. Replaced in capture_filter_test.py
    to inject a read error or a short read."""
    return open(path, "rb")


def feed(path, pin, dest, on_head=None, grep=None):
    """One read of `path`: sha256 it, and pipe it through grep -E PATTERN
    into `dest` (a binary file, appended at its position). `on_head(head)`
    is called with the capture's first bytes before grep writes anything.
    -> (sha256 hex, the first bytes). CaptureRefused on a read error, a
    short read, a pin missed (pin None: no pin check) or a grep error."""
    grep = grep or grep_command()
    h = hashlib.sha256()
    total = 0
    err_path = dest.name + ".grep-stderr"
    try:
        f = open_capture(path)
    except OSError as e:
        raise CaptureRefused("%s: cannot open: %s" % (path, e))
    proc = None
    try:
        size0 = os.fstat(f.fileno()).st_size
        head = b""
        eof = False
        while not eof and not _head_done(head) and len(head) < HEAD_MAX:
            try:
                b = f.read(CHUNK)
            except OSError as e:
                if RULES["read_error"]:
                    raise CaptureRefused("%s: read error after %d bytes: %s"
                                         % (path, len(head), e))
                b = b""
            if not b:
                eof = True
            head += b
        if on_head is not None:
            on_head(head)
        dest.flush()
        with open(err_path, "wb") as err:
            proc = subprocess.Popen([grep, "-E", PATTERN],
                                    stdin=subprocess.PIPE, stdout=dest,
                                    stderr=err)
        block = head
        while True:
            if block:
                h.update(block)
                total += len(block)
                try:
                    proc.stdin.write(block)
                except BrokenPipeError:
                    break               # grep stopped; its status says why
            if eof:
                break
            try:
                block = f.read(CHUNK)
            except OSError as e:
                if RULES["read_error"]:
                    raise CaptureRefused("%s: read error after %d bytes: %s"
                                         % (path, total, e))
                block = b""
            if not block:
                eof = True
        proc.stdin.close()
        rc = proc.wait()
        proc = None
        size1 = os.fstat(f.fileno()).st_size
        with open(err_path, "rb") as err:
            stderr = err.read()
        if RULES["grep_status"] and (rc not in (0, 1) or stderr):
            raise CaptureRefused("%s: grep exit %d: %s"
                                 % (path, rc, stderr.decode("utf-8", "replace")
                                    .strip()[:300]))
        if RULES["short_read"] and not total == size0 == size1:
            raise CaptureRefused("%s: short read: %d bytes read, %d at open, "
                                 "%d at the end" % (path, total, size0, size1))
        got = h.hexdigest()
        if RULES["pin"] and pin is not None and got != pin:
            raise CaptureRefused("%s: sha256 %s, pinned %s -- a capture "
                                 "changed (spec 9.1)" % (path, got[:16], pin[:16]))
        return got, head
    finally:
        if proc is not None:
            proc.kill()
            proc.wait()
            if proc.stdin:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
        f.close()
        if os.path.exists(err_path):
            os.remove(err_path)


def filter_captures(out, files, pins=None, order_by_header=False):
    """Writes `out` as charge_cmd_filter.sh would for `files` (in START DATE
    header order when order_by_header). `pins`: a sha256 per file (a list
    beside `files`), or None for no pin check. -> (the files in the order
    filtered, {file: sha256}). CaptureRefused, `out` removed, on any of the
    refusals in the module docstring."""
    files = list(files)
    if not files:
        raise CaptureRefused("no capture to filter")
    pins = list(pins) if pins is not None else [None] * len(files)
    if len(pins) != len(files):
        raise ValueError("one pin per file")
    grep = grep_command()
    hashes = {}
    try:
        if not order_by_header or len(files) == 1:
            with open(out, "wb") as o:
                for i, (p, pin) in enumerate(zip(files, pins)):
                    first = (lambda head: o.write(header_bytes(head, grep))) \
                        if i == 0 else None
                    hashes[p] = feed(p, pin, o, first, grep)[0]
            return files, hashes
        heads = {}
        with scratch_dir.run("capture-filter") as work:
            parts = {}
            for i, (p, pin) in enumerate(zip(files, pins)):
                parts[p] = os.path.join(work, "part%d.log" % i)
                with open(parts[p], "wb") as part:
                    hashes[p], heads[p] = feed(p, pin, part, None, grep)
            order = sorted(files, key=lambda p: header_key(heads[p]))
            with open(out, "wb") as o:
                o.write(header_bytes(heads[order[0]], grep))
                for p in order:
                    with open(parts[p], "rb") as part:
                        shutil.copyfileobj(part, o, CHUNK)
        return order, hashes
    except BaseException:
        if os.path.exists(out):
            os.remove(out)
        raise


def script_path():
    import paths
    return os.path.join(paths.artifacts(), "charge_cmd_filter.sh")


def run_script(out, files):
    """reverse-it's charge_cmd_filter.sh, for --vs-script and the test."""
    subprocess.run(["bash", script_path(), out] + list(files), check=True,
                   stdout=subprocess.DEVNULL)


def sha256_file(path):
    import capture_pins
    return capture_pins.sha256_file(path)


def units():
    """[(what, [(name under logs/, path)], [pin], order_by_header)]: every
    regress case with pins and every sim_fidelity_ref capture."""
    import capture_pins
    import paths
    import regress
    import sim_fidelity_ref as REF
    out = []
    for case in regress.CASES:
        pin = capture_pins.REGRESS_PINS.get(case.name)
        if pin is None:
            continue
        found, missing = regress.case_files(case)
        if missing:
            raise CaptureRefused("regress %s: missing %s" % (case.name, missing))
        out.append(("regress " + case.name,
                    [(rel, str(p)) for rel, p, _pl in found],
                    [pin["sources"][rel] for rel, _p, _pl in found],
                    case.order_by_header))
    raw = capture_pins.FIDELITY_PINS["raw"]
    for name in sorted(REF.CAPTURES):
        rels = REF.CAPTURES[name][0]
        out.append(("fidelity " + name,
                    [(rel, paths.locate_log(rel)[0]) for rel in rels],
                    [raw[rel] for rel in rels], True))
    return out


def vs_script():
    """Each unit through the script and through filter_captures, the files
    in the filter's order -> 0 when every output is byte-identical."""
    bad = 0
    seen = set()
    us = units()
    with scratch_dir.run("capture-filter-vs-script") as work:
        for what, files, pins, by_header in us:
            mine = os.path.join(work, "mine.log")
            theirs = os.path.join(work, "script.log")
            paths_ = [p for _r, p in files]
            try:
                order, _h = filter_captures(mine, paths_, pins, by_header)
            except CaptureRefused as e:
                print("FAIL  %s: refused: %s" % (what, e))
                bad += 1
                continue
            run_script(theirs, order)
            a, b = sha256_file(mine), sha256_file(theirs)
            same = a == b
            size = os.path.getsize(mine)
            print("%s  %s: %d file(s), %d bytes out, filter %s, script %s"
                  % ("ok  " if same else "FAIL", what, len(files), size,
                     a[:16], b[:16]))
            for rel, _p in files:
                seen.add(rel)
            bad += 0 if same else 1
            os.remove(mine)
            os.remove(theirs)
    print("\n%d unit(s), %d distinct pinned capture(s), %d differ"
          % (len(us), len(seen), bad))
    if bad:
        print("capture_filter --vs-script: FAILED")
        return 1
    print("capture_filter --vs-script: every output byte-identical to "
          "charge_cmd_filter.sh")
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv == ["--vs-script"]:
        return vs_script()
    if len(argv) < 2 or argv[0].startswith("-"):
        print(__doc__)
        return 2
    out, files = argv[0], argv[1:]
    try:
        _order, hashes = filter_captures(out, files)
    except CaptureRefused as e:
        print("REFUSED: %s" % e)
        return 1
    for p in files:
        print("%s  %s" % (hashes[p], p))
    with open(out, "rb") as f:
        print("%d %s" % (sum(1 for _ in f), out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
