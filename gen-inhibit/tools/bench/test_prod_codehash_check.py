#!/usr/bin/env python3
"""Harness test for prod_codehash_check.py (spec 6.5, "Adding the feature must not change the
prod image's code hash"; gen-inhibit tester, 2026-12-13), with real child processes: the check
runs against a fake launcher at gen-inhibit/vtrux_tools.py beside a fake tree (a git repo) and
a fake release records folder, in this run's scratch folder. Each fake image file holds the
summary the fake launcher's `image` prints for it, or "unreadable" for one it reports as an
error. The fake logs each call. No ESP-IDF, no real image.

Checks:
  - two release builds of different commits with one code hash: exit 0, EQUAL; the launcher
    is the tree's own, asked once for `image` with both images, from the worktree's root; the
    record holds both sides' record fields and readings, HEAD and status, the verdict;
  - each failure exits 1 with its verdict: a different code hash (DIFFERENT; a different image
    hash alone is still EQUAL), one commit on both sides (SAME-COMMIT), a missing record, a
    record that is not a release build record, of another project or naming another image
    (NOT-PROD), a record that does not load, no image beside it, an image the reader cannot
    read, a reader that prints no JSON, an image whose code or image hash is not its record's
    (ERROR); before and after are each judged, not only one;
  - refusals before anything is read (exit 2, no launcher call, no record): a tree that is not
    gen-inhibit/firmware, no launcher, no records folder.

    python3.13 -B gen-inhibit/tools/bench/test_prod_codehash_check.py [--mutants]

--mutants: each mutant of prod_codehash_check.py is a copy in this run's scratch folder with
one edit, run through GI_PCC_DIR; a check must fail on each, and the unmutated copy, the
control, must pass. A crash is not a kill.
"""
import json
import os
import subprocess
import sys

os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.environ.get("GI_PCC_DIR") or HERE
sys.path.insert(0, HERE)
import gi_paths  # noqa: E402

SCRIPT = os.path.join(SRC, "prod_codehash_check.py")
RESULTS = []
KIND = "release build record (shared/tools SPEC R13)"
HB, HA = "b" * 64, "a" * 64            # the two image hashes
CODE = "c" * 64

FAKE = r'''#!%s -B
import json, os, sys
with open(os.environ["PCC_LOG"], "a", encoding="utf-8") as f:
    f.write(json.dumps({"file": os.path.abspath(__file__), "argv": sys.argv[1:], "cwd": os.getcwd()}) + "\n")
if os.environ.get("PCC_NOJSON"):
    print("Traceback: the reader fell over")
    sys.exit(1)
if sys.argv[1:2] != ["image"]:
    print("unknown command")
    sys.exit(2)
out, rc = {}, 0
for p in sys.argv[2:]:
    text = open(p, encoding="utf-8").read()
    if text == "unreadable":
        out[p] = {"error": "not an app image"}
        rc = 1
    else:
        out[p] = json.loads(text)
print(json.dumps(out, indent=2, sort_keys=True))
sys.exit(rc)
'''


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok)))
    print("  %-4s %s%s" % ("ok" if ok else "FAIL", name, "" if ok else "  [%s]" % (str(detail)[-400:],)))


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return path


def record(image, commit, code=CODE, kind=KIND, project="gen-inhibit"):
    return json.dumps({"code_hash": code, "commit": commit, "image_hash": image, "image_size": 1000, "kind": kind,
                       "project": project, "written": "2026-12-13T10:00:00-0800"})


def summary(image, code=CODE):
    return json.dumps({"code_hash": code, "image_hash": image, "project_name": "wican-fw_obd_man",
                       "version": "abc1234"})


def layout(d, launcher=True):
    root = os.path.join(d, "repo")
    tree = os.path.join(root, "gen-inhibit", "firmware")
    write(os.path.join(tree, "CMakeLists.txt"), "# fake\n")
    if launcher:
        write(os.path.join(root, "gen-inhibit", "vtrux_tools.py"), FAKE % sys.executable)
    for args in (["init", "-q"], ["add", "-A"],
                 ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "fake"]):
        subprocess.run(["git", "-C", root] + args, check=True)
    return root, tree


def records(d, over=None):
    """The two sides' record and image; over: {file name: text, or None for no file}."""
    folder = os.path.join(d, "records")
    files = {HB + ".json": record(HB, "1" * 40), HB + ".bin": summary(HB),
             HA + ".json": record(HA, "2" * 40), HA + ".bin": summary(HA)}
    files.update(over or {})
    os.makedirs(folder, exist_ok=True)
    for name, text in files.items():
        if text is not None:
            write(os.path.join(folder, name), text)
    return folder


def run(d, over=None, launcher=True, env=None, tree_arg=None, records_arg=None, before=HB, after=HA):
    root, tree = layout(d, launcher)
    folder = records(d, over)
    log = os.path.join(d, "ran.jsonl")
    open(log, "w").close()
    out = os.path.join(d, "out", "record.json")
    e = dict(os.environ, PCC_LOG=log, **(env or {}))
    e.pop("REVERSE_IT_DIR", None)
    p = subprocess.run([sys.executable, "-B", SCRIPT, "--tree", tree_arg or tree, "--before", before, "--after", after,
                        "--records", records_arg or folder, "--out", out], env=e, capture_output=True, text=True,
                       timeout=120)
    with open(log, encoding="utf-8") as f:
        ran = [json.loads(line) for line in f if line.strip()]
    rec = None
    if os.path.isfile(out):
        with open(out, encoding="utf-8") as f:
            rec = json.load(f)
    return {"rc": p.returncode, "out": p.stdout + p.stderr, "ran": ran, "rec": rec, "root": root, "tree": tree,
            "records": folder}


def bad(d, label, verdict, why=None, **kw):
    """One failure: exit 1 and its verdict, and with why, a reason that says it (a verdict
    reached by another road is not this check)."""
    r = run(os.path.join(d, label.replace(" ", "_").replace(",", "")), **kw)
    v = (r["rec"] or {}).get("verdict")
    reason = (r["rec"] or {}).get("reason", "")
    check("%s: exit 1, %s%s" % (label, verdict, ", the reason naming it" if why else ""),
          r["rc"] == 1 and v == verdict and (why is None or why in reason), "%s %s %s" % (r["rc"], v, r["out"]))
    return r


def cases(d):
    r = run(os.path.join(d, "equal"))
    rec = r["rec"] or {}
    check("one code hash on two commits: exit 0, EQUAL", r["rc"] == 0 and rec.get("verdict") == "EQUAL", r["out"])
    check("the tree's own launcher, once, `image` with both images, from the worktree's root",
          len(r["ran"]) == 1 and r["ran"][0]["file"] == os.path.join(r["root"], "gen-inhibit", "vtrux_tools.py")
          and r["ran"][0]["argv"] == ["image", os.path.join(r["records"], HB + ".bin"),
                                      os.path.join(r["records"], HA + ".bin")]
          and os.path.realpath(r["ran"][0]["cwd"]) == os.path.realpath(r["root"]), r["ran"])
    check("the record: both sides' commits, code hashes and readings",
          rec.get("before", {}).get("fields", {}).get("commit") == "1" * 40
          and rec.get("after", {}).get("fields", {}).get("commit") == "2" * 40
          and rec["before"]["fields"]["code_hash"] == CODE and rec["after"]["read"]["code_hash"] == CODE
          and rec["after"]["read"]["image_hash"] == HA and rec["before"]["fields"]["kind"] == KIND, rec)
    check("the record: the tree's HEAD and status, and the records folder",
          len(rec.get("tree_head", "")) == 40 and rec.get("tree_status") == []
          and rec.get("records") == r["records"], rec)

    bad(d, "a different code hash", "DIFFERENT",
        over={HA + ".json": record(HA, "2" * 40, code="d" * 64), HA + ".bin": summary(HA, code="d" * 64)})
    bad(d, "one commit on both sides", "SAME-COMMIT", over={HA + ".json": record(HA, "1" * 40)})
    for side, h, c in (("before", HB, "1" * 40), ("after", HA, "2" * 40)):
        bad(d, "%s: no record" % side, "NOT-PROD", over={h + ".json": None})
        bad(d, "%s: not a release record" % side, "NOT-PROD", over={h + ".json": record(h, c, kind="dev build")})
        bad(d, "%s: another project" % side, "NOT-PROD", over={h + ".json": record(h, c, project="charge-interposer")})
        bad(d, "%s: a record naming another image" % side, "NOT-PROD", over={h + ".json": record("e" * 64, c)})
        bad(d, "%s: a record that does not load" % side, "ERROR", over={h + ".json": "{not json"})
        bad(d, "%s: a record with no commit" % side, "ERROR", over={h + ".json": record(h, "")})
        bad(d, "%s: no image beside the record" % side, "ERROR", "no image", over={h + ".bin": None})
        bad(d, "%s: an image the reader cannot read" % side, "ERROR", "was not read", over={h + ".bin": "unreadable"})
        bad(d, "%s: an image whose code hash is not its record's" % side, "ERROR",
            over={h + ".bin": summary(h, code="f" * 64)})
        bad(d, "%s: an image whose image hash is not its record's" % side, "ERROR",
            over={h + ".bin": summary("9" * 64)})
    bad(d, "a reader that prints no JSON", "ERROR", "no JSON", env={"PCC_NOJSON": "1"})

    for label, kw, why in (("a tree that is not gen-inhibit/firmware", {"tree_arg": "TREE_PARENT"},
                            "not a worktree's gen-inhibit/firmware"),
                           ("no launcher", {"launcher": False}, "no launcher"),
                           ("no records folder", {"records_arg": "NOWHERE"}, "no records folder")):
        sub = os.path.join(d, "refused_" + label.replace(" ", "_").replace("/", "_"))
        if kw.get("tree_arg") == "TREE_PARENT":
            # a launcher beside the wrong folder too, so only the tree check can refuse it
            write(os.path.join(sub, "repo", "vtrux_tools.py"), FAKE % sys.executable)
            kw = dict(kw, tree_arg=os.path.join(sub, "repo", "gen-inhibit"))
        if kw.get("records_arg") == "NOWHERE":
            kw = dict(kw, records_arg=os.path.join(sub, "no-such-folder"))
        r = run(sub, **kw)
        check("refused, nothing read, no record: %s" % label,
              r["rc"] == 2 and not r["ran"] and r["rec"] is None and "refused" in r["out"] and why in r["out"],
              r["out"])


MUTANTS = [
    ("code hashes not compared", "    if hb != ha:\n", "    if False:\n"),
    ("commits not compared", "    if cb == ca:\n", "    if False:\n"),
    ("any record kind accepted", '    if not str(rec.get("kind") or "").startswith(RELEASE_KIND) or rec.get("project") != "gen-inhibit" \\\n',
     '    if rec.get("project") != "gen-inhibit" \\\n'),
    ("any project accepted", ' or rec.get("project") != "gen-inhibit" \\\n            or rec.get("image_hash") != image_hash:',
     ' \\\n            or rec.get("image_hash") != image_hash:'),
    ("the record's image hash not checked", "\n            or rec.get(\"image_hash\") != image_hash:", ":"),
    ("a record with no commit accepted", '    if not rec.get("code_hash") or not rec.get("commit"):\n',
     '    if not rec.get("code_hash"):\n'),
    ("the image's hashes not checked against the record",
     '        if r.get("image_hash") != f["image_hash"] or r.get("code_hash") != f["code_hash"]:\n', "        if False:\n"),
    ("the image hash not checked against the record",
     '        if r.get("image_hash") != f["image_hash"] or r.get("code_hash") != f["code_hash"]:\n',
     '        if r.get("code_hash") != f["code_hash"]:\n'),
    ("only the before side judged", '    for name, s in (("before", before), ("after", after)):\n',
     '    for name, s in (("before", before),):\n'),
    ("a reader error is not an error", '        if not isinstance(r, dict) or r.get("error") or not r.get("code_hash"):\n',
     "        if not isinstance(r, dict):\n"),
    ("a reader without JSON goes on", '            verdict = ("ERROR", str(e))\n', "            pass\n"),
    ("the after side's problem ignored", "    verdict = wb or wa\n", "    verdict = wb\n"),
    ("no image beside the record goes on", '    if not os.path.isfile(side["bin"]):\n', "    if False:\n"),
    ("a failure exits 0", '    return 0 if verdict[0] == "EQUAL" else 1\n', "    return 0\n"),
    ("the launcher not the tree's own", '    launcher = os.path.join(os.path.dirname(tree), "vtrux_tools.py")\n',
     '    launcher = os.path.join(tree, "vtrux_tools.py")\n'),
    ("the reader from the tree, not the root",
     '    p = subprocess.run([sys.executable, "-B", launcher, "image"] + list(paths), cwd=root,\n',
     '    p = subprocess.run([sys.executable, "-B", launcher, "image"] + list(paths), cwd=os.path.dirname(launcher),\n'),
    ("any tree accepted", "        say(\"refused: %s is not a worktree's gen-inhibit/firmware; nothing read\" % tree)\n        return REFUSED\n",
     "        say(\"refused: %s is not a worktree's gen-inhibit/firmware; nothing read\" % tree)\n"),
    ("no HEAD in the record", '           "tree_head": git(tree, "rev-parse", "HEAD"),', '           "tree_head": "",'),
    ("no readings in the record", '            s["read"] = {k: r.get(k) for k in ("code_hash", "image_hash", "project_name", "version", "error")}\n',
     '            s["read"] = {}\n'),
]


def mutants():
    base = gi_paths.scratch("mutants-prod_codehash_check", start=__file__)
    src = open(os.path.join(HERE, "prod_codehash_check.py"), encoding="utf-8").read()
    killed = errors = 0
    for n, (name, old, new) in enumerate([("the control: the unmutated copy", None, None)] + MUTANTS):
        if old is not None and src.count(old) != 1:
            print("ERROR    m%d %s: edit matched %d times" % (n, name, src.count(old)))
            errors += 1
            continue
        d = os.path.join(base, "m%d" % n)
        os.makedirs(d)
        with open(os.path.join(d, "prod_codehash_check.py"), "w", encoding="utf-8", newline="\n") as f:
            f.write(src if old is None else src.replace(old, new))
        r = subprocess.run([sys.executable, "-B", os.path.abspath(__file__)], capture_output=True, text=True,
                           env=dict(os.environ, GI_PCC_DIR=d), timeout=900)
        fails = [ln.strip() for ln in r.stdout.splitlines() if ln.strip().startswith("FAIL")]
        crashed = "Traceback" in r.stderr
        if old is None:
            ok = r.returncode == 0 and not fails and not crashed
            print("%s m0 %s  (exit %d)" % ("PASS    " if ok else "FAILED  ", name, r.returncode))
            if not ok:
                print(r.stdout[-1500:], r.stderr[-1500:])
                print("\nthe control FAILS: no mutant is judged")
                return 1
            continue
        dead = bool(fails) and not crashed
        killed += dead
        print("%s m%d %s  (%d FAIL%s)%s" % ("KILLED  " if dead else "SURVIVED", n, name, len(fails),
                                           ", CRASHED" if crashed else "", ("; " + fails[0][:90]) if fails else ""))
    print("\n%d of %d killed by a check, %d errors; the control passes" % (killed, len(MUTANTS), errors))
    return 0 if killed == len(MUTANTS) and not errors else 1


def main():
    d = gi_paths.scratch("test-prod_codehash_check", start=__file__)
    try:
        cases(d)
    except Exception as e:      # noqa: BLE001 -- a crash is a failed check, never a pass
        check("the cases ran to their end", False, repr(e))
    fails = [n for n, ok in RESULTS if not ok]
    print("PASS, %d ok" % len(RESULTS) if not fails else "FAIL: %d of %d" % (len(fails), len(RESULTS)))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(mutants() if "--mutants" in sys.argv[1:] else main())
