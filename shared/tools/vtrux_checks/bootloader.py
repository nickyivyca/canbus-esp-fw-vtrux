"""B9, a board's bootloader: the build is byte-identical to the committed bootloader.bin.

    python -B -m vtrux_checks bootloader --built <out> [--repo <dir>]

shared/boards/SPEC.md B9 (shared/main 561cba67, tag 2026.12.12): shared/tools
builds a board's bootloader from the board's settings, with ESP-IDF v5.4.2,
from a tag's read-only checkout, and a build check confirms that the build is
byte-identical to the committed bootloader.bin. This is that check. It reads
the folder that `python -B -m vtrux_build bootloader <board> --tag <tag> --out
<out>` wrote (`../README.md`, "A board's bootloader"): <out>/bootloader.bin
and its record <out>/bootloader.json.

The committed bootloader.bin is read from git's objects, not from a checkout:
`<commit>:shared/boards/<board>/bootloader.bin` in the repository that holds
--repo (default: the current folder), where <commit> is the commit the
record's tag names (`git rev-parse refs/tags/<tag>^{commit}`). So a changed
file on disk cannot pass for the committed one.

It fails when:

  - <out>/bootloader.bin or <out>/bootloader.json is missing or cannot be
    read, or the record is not a JSON object;
  - the record names no board, or the record's size or sha256 is not the
    file's;
  - the record has no tag in built_from (a --folder build is not a tag's
    build: B9 builds from a tag's checkout), or no commit;
  - the tag is not in the repository, or names another commit than the
    record's;
  - the record's component is not shared/boards/<board>;
  - the record's ESP-IDF version is not v5.4.2 (B9);
  - that commit holds no shared/boards/<board>/bootloader.bin;
  - the built bytes are not the committed bytes: the output gives both
    sizes, both SHA-256 values and the first offset that differs.

Exit 0 is a pass, 1 a failure or an unreadable build, 2 a usage error. The
check changes nothing.
"""

import hashlib
import json
import os
import subprocess

IDF_VERSION = "v5.4.2"      # B9: the bootloaders' ESP-IDF version
BIN = "bootloader.bin"
RECORD = "bootloader.json"


class Unreadable(Exception):
    pass


def git(repo, *argv):
    """Run git in repo; the stdout bytes, or None when git exits non-zero."""
    p = subprocess.run(["git", "-C", repo] + list(argv), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return p.stdout if p.returncode == 0 else None


def sha256(b):
    return hashlib.sha256(b).hexdigest()


def first_diff(a, b):
    """The first offset where a and b differ, or None when they are the same bytes."""
    for i in range(min(len(a), len(b))):
        if a[i] != b[i]:
            return i
    return None if len(a) == len(b) else min(len(a), len(b))


def collect(built, repo):
    """Read the build and the committed file. Raises Unreadable when the build cannot be read."""
    try:
        with open(os.path.join(built, BIN), "rb") as f:
            data = f.read()
        with open(os.path.join(built, RECORD), encoding="utf-8") as f:
            rec = json.load(f)
    except (OSError, ValueError) as e:
        raise Unreadable(str(e))
    if not isinstance(rec, dict):
        raise Unreadable("%s is not a JSON object" % RECORD)
    origin = rec.get("built_from") if isinstance(rec.get("built_from"), dict) else {}
    f = {"board": rec.get("board"), "tag": origin.get("tag"), "commit": origin.get("commit"),
         "component": origin.get("component"), "idf": rec.get("idf_version"),
         "rec_size": rec.get("size"), "rec_sha": rec.get("sha256"),
         "size": len(data), "sha": sha256(data), "data": data,
         "tag_commit": None, "committed": None}
    if f["tag"]:
        out = git(repo, "rev-parse", "--verify", "-q", "refs/tags/%s^{commit}" % f["tag"])
        f["tag_commit"] = out.decode().strip() if out else None
    if f["commit"] and f["board"]:
        f["committed"] = git(repo, "cat-file", "blob", "%s:shared/boards/%s/%s" % (f["commit"], f["board"], BIN))
    return f


def judge(f):
    """The failures, as lines; empty when the check passes."""
    bad = []
    if not f["board"]:
        bad.append("the record names no board")
    if f["rec_size"] != f["size"]:
        bad.append("the record's size %r is not the file's %d" % (f["rec_size"], f["size"]))
    if f["rec_sha"] != f["sha"]:
        bad.append("the record's sha256 %r is not the file's %s" % (f["rec_sha"], f["sha"]))
    if not f["tag"]:
        bad.append("the record names no tag: not a tag's build (B9)")
    elif f["tag_commit"] is None:
        bad.append("tag %s is not in the repository" % f["tag"])
    elif f["tag_commit"] != f["commit"]:
        bad.append("tag %s names %s, the record %s" % (f["tag"], f["tag_commit"], f["commit"]))
    if not f["commit"]:
        bad.append("the record names no commit")
    if f["board"] and f["component"] != "shared/boards/%s" % f["board"]:
        bad.append("the record's component %r is not shared/boards/%s" % (f["component"], f["board"]))
    if f["idf"] != IDF_VERSION:
        bad.append("ESP-IDF %r, not %s (B9)" % (f["idf"], IDF_VERSION))
    if f["commit"] and f["board"]:
        c = f["committed"]
        if c is None:
            bad.append("%s holds no shared/boards/%s/%s" % (f["commit"], f["board"], BIN))
        elif c != f["data"]:
            bad.append("the build differs from the committed %s: %d bytes sha256 %s built, %d bytes sha256 %s "
                       "committed, first difference at offset 0x%x"
                       % (BIN, f["size"], f["sha"], len(c), sha256(c), first_diff(f["data"], c)))
    return bad


def main(args):
    repo = args.repo or os.getcwd()
    try:
        f = collect(args.built, repo)
    except Unreadable as e:
        print("FAIL B9: cannot read the build in %s: %s" % (args.built, e))
        return 1
    print("B9 bootloader of board %s: tag %s, commit %s, ESP-IDF %s"
          % (f["board"], f["tag"], f["commit"], f["idf"]))
    print("  built      %s, %d bytes, sha256 %s" % (os.path.join(args.built, BIN), f["size"], f["sha"]))
    c = f["committed"]
    print("  committed  %s" % ("(none)" if c is None else "%d bytes, sha256 %s" % (len(c), sha256(c))))
    bad = judge(f)
    if bad:
        print("FAIL B9: %d failure(s)" % len(bad))
        for b in bad:
            print("    %s" % b)
        return 1
    print("PASS B9: the build is byte-identical to the committed %s" % BIN)
    return 0
