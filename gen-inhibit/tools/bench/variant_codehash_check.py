#!/usr/bin/env python3
"""Port stage (b)'s proof (gen-inhibit reviewer's item, 2026-11-28; spec 12.3): each bench
variant built on the new path, the shared tooling's dev build (shared/tools R31,
`vtrux_tools.py build <name>`, in <tree>/build/<name>), has the same code hash (R2) as the
same variant built on the old path (`idf.py -B <tree>/build-tester-<name> <its -D options>
build`), both from one tree at one commit. Equal code hashes carry the old path's passes to
the new path's images (R3).

    python3.13 -B gen-inhibit/tools/bench/variant_codehash_check.py \\
        --tree <a worktree's gen-inhibit/firmware> --out <record.json> \\
        [--old '{tree}/build-tester-{name}'] [--new '{tree}/build/{name}'] [--names man,rt]

Variants: every name in the tree's own firmware/vtrux_build.json, or --names (each must be
listed there). --old and --new are folder patterns; {tree} and {name} are filled in. Each
folder must hold exactly one wican-fw_obd_*.bin or wican-fw_pro_*.bin (either board's, 2026-12-29).

Each image is read by the tree's own launcher, `<this python> -B gen-inhibit/vtrux_tools.py
image <old> <new>`, run from the worktree's root (the pinned shared/tools' reader, R1 and
R2): its code hash, image hash, project name and version.

A variant is EQUAL when both images were read, their code hashes are the same, their
version strings (the commit, R4) are the same and neither is "-dirty". Otherwise it is
DIFFERENT (code hashes differ), NOT-ONE-COMMIT (the versions differ, or one is dirty),
MISSING (a folder without exactly one image) or ERROR (the reader failed or gave no code
hash). The run PASSes only when every variant asked for is EQUAL.

The record (--out, JSON): the tree's HEAD and git status, the launcher, the patterns, and
per variant both images' paths (relative to the tree), hashes, project names, versions and
its verdict. Paths outside the tree are kept as given.

Exit: 0 PASS; 1 FAIL; 2 refused before any image was read (a --tree that is not a
gen-inhibit/firmware folder, no launcher beside it, no variants, or an unknown --names).
"""
import argparse
import json
import os
import subprocess
import sys
import time
import gi_board  # noqa: E402  beside this file: the boards' image names

VARIANTS_FILE = "vtrux_build.json"
OLD = "{tree}/build-tester-{name}"
NEW = "{tree}/build/{name}"
REFUSED = 2


def git(tree, *args):
    p = subprocess.run(["git", "-C", tree] + list(args), capture_output=True, text=True)
    return p.stdout.strip()


def variants(tree):
    path = os.path.join(tree, VARIANTS_FILE)
    try:
        with open(path, encoding="utf-8") as f:
            v = json.load(f)["variants"]
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise ValueError("no variants in %s (%s: %s)" % (path, type(e).__name__, e))
    if not isinstance(v, dict) or not v:
        raise ValueError("no variants in %s" % path)
    return list(v)


def one_image(folder):
    """(path, None) for the folder's one WiCAN app image, either board's, else (None, why)."""
    got = gi_board.image_files(folder)
    if len(got) != 1:
        return None, "%d images in %s (one wanted)" % (len(got), folder)
    return got[0], None


def read_images(launcher, root, paths):
    """{path: summary} from the launcher's image command; a path it could not read maps
    to {"error": ...}. Raises RuntimeError when its output is not that JSON."""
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


def rel(tree, path):
    if path is None:
        return None
    r = os.path.relpath(path, tree)
    return path if r.startswith("..") else r


def judge(old, new):
    """The verdict and its reason for one variant's two summaries."""
    for side, s in (("old", old), ("new", new)):
        if not isinstance(s, dict) or s.get("error") or not s.get("code_hash"):
            return "ERROR", "the %s image was not read: %s" % (side, (s or {}).get("error", "no code hash"))
    if old["code_hash"] != new["code_hash"]:
        return "DIFFERENT", "code hash %s (old) vs %s (new)" % (old["code_hash"][:16], new["code_hash"][:16])
    vo, vn = old.get("version"), new.get("version")
    if not vo or vo != vn or vo.endswith("-dirty"):
        return "NOT-ONE-COMMIT", "versions %r (old) and %r (new): one clean commit wanted" % (vo, vn)
    return "EQUAL", "code hash %s, version %s" % (old["code_hash"][:16], vo)


def main(argv=None, say=print):
    ap = argparse.ArgumentParser(description="each variant's old-path and new-path images by code hash")
    ap.add_argument("--tree", required=True, help="the WiCAN tree: a worktree's gen-inhibit/firmware")
    ap.add_argument("--out", required=True, help="the record (JSON)")
    ap.add_argument("--old", default=OLD, help="the old path's folder pattern (default %s)" % OLD)
    ap.add_argument("--new", default=NEW, help="the new path's folder pattern (default %s)" % NEW)
    ap.add_argument("--names", help="variant names, comma-separated (default: every variant of the tree)")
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
    root = os.path.dirname(os.path.dirname(tree))
    try:
        known = variants(tree)
    except ValueError as e:
        say("refused: %s; nothing read" % e)
        return REFUSED
    names = [n for n in a.names.split(",") if n] if a.names is not None else known
    bad = [n for n in names if n not in known]
    if not names or bad:
        say("refused: %s; nothing read (variants: %s)" % (
            "unknown variant %s" % ", ".join(bad) if bad else "no variant named", ", ".join(known)))
        return REFUSED

    rows, paths = [], []
    for n in names:
        row = {"variant": n}
        for side, pat in (("old", a.old), ("new", a.new)):
            folder = os.path.abspath(pat.format(tree=tree, name=n))
            path, why = one_image(folder)
            row[side] = {"folder": rel(tree, folder), "image": rel(tree, path)}
            row["_" + side] = path
            if why:
                row.setdefault("missing", []).append("%s: %s" % (side, why))
            else:
                paths.append(path)
        rows.append(row)
    read = {}
    reader_error = None
    if paths:
        try:
            read = read_images(launcher, root, paths)
        except RuntimeError as e:
            reader_error = str(e)
    for row in rows:
        if row.get("missing"):
            row["verdict"], row["reason"] = "MISSING", "; ".join(row["missing"])
        elif reader_error:
            row["verdict"], row["reason"] = "ERROR", reader_error
        else:
            so, sn = read.get(row["_old"]), read.get(row["_new"])
            row["verdict"], row["reason"] = judge(so, sn)
            for side, s in (("old", so), ("new", sn)):
                if isinstance(s, dict):
                    row[side].update({k: s.get(k) for k in ("code_hash", "image_hash", "project_name", "version")})
        del row["_old"], row["_new"]
        row.pop("missing", None)
    ok = len(rows) == len(names) and all(r["verdict"] == "EQUAL" for r in rows)
    rec = {"tool": "variant_codehash_check.py", "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
           "tree_head": git(tree, "rev-parse", "HEAD"),
           "tree_status": git(tree, "status", "--porcelain").splitlines(),
           "launcher": rel(tree, launcher), "old": a.old, "new": a.new, "variants": names,
           "verdict": "PASS" if ok else "FAIL",
           "counts": {v: sum(r["verdict"] == v for r in rows)
                      for v in ("EQUAL", "DIFFERENT", "NOT-ONE-COMMIT", "MISSING", "ERROR")},
           "rows": rows}
    out = os.path.abspath(a.out)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(rec, f, indent=2, sort_keys=True)
        f.write("\n")
    for r in rows:
        say("%-10s %-15s %s" % (r["variant"], r["verdict"], r["reason"]))
    say("%s: %d of %d variants EQUAL (HEAD %s); record %s" % (
        rec["verdict"], rec["counts"]["EQUAL"], len(names), rec["tree_head"][:12], out))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
