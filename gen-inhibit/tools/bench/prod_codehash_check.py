#!/usr/bin/env python3
"""Spec 6.5 (user, 2026-12-13, Q87-Q91): "Adding the feature must not change the prod image's
code hash." The spec 12.4 force-inhibit row's build half: "the prod code hash unchanged by the
change". Gen-inhibit tester, 2026-12-13.

Two prod builds, one from a commit before a change and one from a commit with it, compared by
code hash (shared/tools R2). A prod build is a release build (spec 12.3 item 3), so each side
is named by its image hash and found by its release record (shared/tools R13):

    python3.13 -B gen-inhibit/tools/bench/prod_codehash_check.py \\
        --tree <a worktree's gen-inhibit/firmware> --before <image hash> --after <image hash> \\
        --out <record.json> [--records <folder>]

--records defaults to $REVERSE_IT_DIR/firmware/builds/gen-inhibit. For each side the folder
must hold <image hash>.json, a release build record of project gen-inhibit naming that image
hash, and <image hash>.bin beside it. The image is read by the tree's own launcher,
`<this python> -B gen-inhibit/vtrux_tools.py image <bin> <bin>`, run from the worktree's root
(the pinned shared/tools' reader, R1 and R2), and its image hash and code hash must be the
record's.

The verdict:
  EQUAL        both sides read and agree with their records, the commits differ, and the
               code hashes are the same: the change left the prod code as it was;
  DIFFERENT    as EQUAL, but the code hashes differ;
  SAME-COMMIT  both records name one commit: nothing was compared across a change;
  NOT-PROD     a side has no record, or its record is not a gen-inhibit release build record
               for that image hash;
  ERROR        a record that does not load, no image beside it, the reader failing, or an
               image whose hashes are not its record's.
Exit: 0 EQUAL; 1 any other verdict; 2 refused before anything was read (a --tree that is not
a gen-inhibit/firmware folder, no launcher beside it, no records folder).

The record (--out, JSON): the tree's HEAD and git status, the launcher, the records folder,
each side's record fields (commit, code hash, image hash, image size, kind, written) and the
reader's code hash, image hash, project name and version, and the verdict with its reason.
"""
import argparse
import json
import os
import subprocess
import sys
import time

REFUSED = 2
RELEASE_KIND = "release build record"


def git(tree, *args):
    p = subprocess.run(["git", "-C", tree] + list(args), capture_output=True, text=True)
    return p.stdout.strip()


def read_images(launcher, root, paths):
    """{path: summary} from the launcher's image command; RuntimeError when it gives no JSON."""
    p = subprocess.run([sys.executable, "-B", launcher, "image"] + list(paths), cwd=root,
                       capture_output=True, text=True, stdin=subprocess.DEVNULL)
    try:
        out = json.loads(p.stdout)
    except ValueError:
        raise RuntimeError("the image command gave no JSON (exit %s): %s" % (p.returncode,
                                                                            (p.stdout + p.stderr)[-400:]))
    if not isinstance(out, dict):
        raise RuntimeError("the image command gave %r, not an object" % type(out).__name__)
    return out


def load_side(records, image_hash):
    """(side dict, None) or (side dict, (verdict, reason)) for one image hash."""
    side = {"image_hash": image_hash, "record": os.path.join(records, image_hash + ".json"),
            "bin": os.path.join(records, image_hash + ".bin")}
    if not os.path.isfile(side["record"]):
        return side, ("NOT-PROD", "no release record %s" % side["record"])
    try:
        with open(side["record"], encoding="utf-8") as f:
            rec = json.load(f)
    except (OSError, ValueError) as e:
        return side, ("ERROR", "record %s does not load: %s" % (side["record"], e))
    if not isinstance(rec, dict):
        return side, ("ERROR", "record %s is not an object" % side["record"])
    side["fields"] = {k: rec.get(k) for k in ("commit", "code_hash", "image_hash", "image_size", "kind",
                                              "project", "written")}
    if not str(rec.get("kind") or "").startswith(RELEASE_KIND) or rec.get("project") != "gen-inhibit" \
            or rec.get("image_hash") != image_hash:
        return side, ("NOT-PROD", "record %s is not a gen-inhibit %s for image %s (kind %r, project %r, "
                      "image_hash %r)" % (side["record"], RELEASE_KIND, image_hash[:16], rec.get("kind"),
                                          rec.get("project"), rec.get("image_hash")))
    if not rec.get("code_hash") or not rec.get("commit"):
        return side, ("ERROR", "record %s has no code hash or no commit" % side["record"])
    if not os.path.isfile(side["bin"]):
        return side, ("ERROR", "no image %s beside the record" % side["bin"])
    return side, None


def judge(before, after):
    """The verdict and reason once both sides loaded and were read."""
    for name, s in (("before", before), ("after", after)):
        r = s.get("read")
        if not isinstance(r, dict) or r.get("error") or not r.get("code_hash"):
            return "ERROR", "the %s image was not read: %s" % (name, (r or {}).get("error", "no code hash"))
        f = s["fields"]
        if r.get("image_hash") != f["image_hash"] or r.get("code_hash") != f["code_hash"]:
            return "ERROR", "the %s image's hashes are not its record's (image %s vs %s, code %s vs %s)" % (
                name, str(r.get("image_hash"))[:16], f["image_hash"][:16], str(r.get("code_hash"))[:16],
                f["code_hash"][:16])
    cb, ca = before["fields"]["commit"], after["fields"]["commit"]
    if cb == ca:
        return "SAME-COMMIT", "both records name commit %s: nothing compared across a change" % cb[:12]
    hb, ha = before["fields"]["code_hash"], after["fields"]["code_hash"]
    if hb != ha:
        return "DIFFERENT", "code hash %s on %s, %s on %s" % (hb[:16], cb[:12], ha[:16], ca[:12])
    return "EQUAL", "code hash %s on %s and on %s" % (hb[:16], cb[:12], ca[:12])


def main(argv=None, say=print):
    ap = argparse.ArgumentParser(description="two prod release builds compared by code hash")
    ap.add_argument("--tree", required=True, help="the WiCAN tree: a worktree's gen-inhibit/firmware")
    ap.add_argument("--before", required=True, help="the image hash of the prod build before the change")
    ap.add_argument("--after", required=True, help="the image hash of the prod build with the change")
    ap.add_argument("--records", help="the release records folder (default $REVERSE_IT_DIR/firmware/builds/gen-inhibit)")
    ap.add_argument("--out", required=True, help="the record (JSON)")
    a = ap.parse_args(argv)
    tree = os.path.abspath(a.tree)
    if os.path.basename(tree) != "firmware" or os.path.basename(os.path.dirname(tree)) != "gen-inhibit" \
            or not os.path.isfile(os.path.join(tree, "CMakeLists.txt")):
        say("refused: %s is not a worktree's gen-inhibit/firmware; nothing read" % tree)
        return REFUSED
    launcher = os.path.join(os.path.dirname(tree), "vtrux_tools.py")
    if not os.path.isfile(launcher):
        say("refused: no launcher at %s; nothing read" % launcher)
        return REFUSED
    records = a.records or (os.path.join(os.environ["REVERSE_IT_DIR"], "firmware", "builds", "gen-inhibit")
                            if os.environ.get("REVERSE_IT_DIR") else None)
    if not records or not os.path.isdir(records):
        say("refused: no records folder (%s); nothing read" % (records or "--records not given, REVERSE_IT_DIR unset"))
        return REFUSED
    records = os.path.abspath(records)
    root = os.path.dirname(os.path.dirname(tree))

    before, wb = load_side(records, a.before)
    after, wa = load_side(records, a.after)
    verdict = wb or wa
    if not verdict:
        try:
            read = read_images(launcher, root, [before["bin"], after["bin"]])
            before["read"], after["read"] = read.get(before["bin"]), read.get(after["bin"])
        except RuntimeError as e:
            verdict = ("ERROR", str(e))
    if not verdict:
        verdict = judge(before, after)
    for s in (before, after):
        r = s.get("read")
        if isinstance(r, dict):
            s["read"] = {k: r.get(k) for k in ("code_hash", "image_hash", "project_name", "version", "error")}
    rec = {"tool": "prod_codehash_check.py", "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
           "tree_head": git(tree, "rev-parse", "HEAD"), "tree_status": git(tree, "status", "--porcelain").splitlines(),
           "launcher": launcher, "records": records, "before": before, "after": after,
           "verdict": verdict[0], "reason": verdict[1]}
    out = os.path.abspath(a.out)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(rec, f, indent=2, sort_keys=True)
        f.write("\n")
    say("%s: %s; record %s" % (verdict[0], verdict[1], out))
    return 0 if verdict[0] == "EQUAL" else 1


if __name__ == "__main__":
    sys.exit(main())
