#!/usr/bin/env python3
"""Harness test for variant_codehash_check.py (port stage (b), gen-inhibit tester,
2026-11-28), with real child processes: the check runs against a fake launcher at
gen-inhibit/vtrux_tools.py beside a fake tree (a git repo) in this run's scratch folder.
Each fake image file holds the summary the fake launcher's `image` prints for it (code
hash, image hash, project name, version), or "unreadable" for one it reports as an error.
The fake logs each call (its arguments and folder). No ESP-IDF, no real image.

Checks:
  - all variants alike on both sides: exit 0, PASS, every variant of the tree's
    vtrux_build.json EQUAL, in file order, none skipped; the launcher is the tree's own,
    asked once for `image` with every image, from the worktree's root;
  - the record: HEAD and git status of the tree, the patterns, each image's path relative
    to the tree with its code hash, image hash, project name and version, the counts;
  - each failure fails the run (exit 1, FAIL) and names its variant, the others staying
    EQUAL: a different code hash (DIFFERENT; an image hash difference alone is still
    EQUAL), different versions or a "-dirty" one (NOT-ONE-COMMIT), an old or new folder
    with no image or two (MISSING), a variant not built at all (MISSING), an image the
    reader could not read or that has no code hash (ERROR), and a reader that prints no
    JSON (ERROR for every variant);
  - --old and --new patterns are used as given, and --names limits the run;
  - refusals before any image is read (exit 2, no launcher call, no record): a tree that is
    not gen-inhibit/firmware, no launcher, no variants file, an unknown --names.

    python3.13 -B gen-inhibit/tools/bench/test_variant_codehash_check.py [--mutants]

--mutants: each mutant of variant_codehash_check.py is a copy in this run's scratch folder
with one edit, run through GI_VCC_DIR; a check must fail on each, and the unmutated copy,
the control, must pass. A crash is not a kill.
"""
import json
import os
import shutil
import subprocess
import sys

os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.environ.get("GI_VCC_DIR") or HERE
sys.path.insert(0, HERE)
import gi_paths  # noqa: E402

SCRIPT = os.path.join(SRC, "variant_codehash_check.py")
RESULTS = []
VARIANTS = ["man", "rt", "autoarm"]

FAKE = r'''#!%s -B
import json, os, sys
with open(os.environ["VCC_LOG"], "a", encoding="utf-8") as f:
    f.write(json.dumps({"file": os.path.abspath(__file__), "argv": sys.argv[1:], "cwd": os.getcwd()}) + "\n")
if os.environ.get("VCC_NOJSON"):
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


def summary(name, code=None, image=None, version="abc1234"):
    return json.dumps({"code_hash": code or ("c" * 63 + str(len(name))), "image_hash": image or ("i" * 64),
                       "project_name": "wican-fw_obd_" + name, "version": version, "size": 1000})


def layout(d, launcher=True, variants=True):
    root = os.path.join(d, "repo")
    tree = os.path.join(root, "gen-inhibit", "firmware")
    write(os.path.join(tree, "CMakeLists.txt"), "# fake\n")
    if variants:
        write(os.path.join(tree, "vtrux_build.json"),
              json.dumps({"variants": {"man": {}, "rt": {"RESTART_GUARD_TEST": "1"},
                                       "autoarm": {"GEN_INHIBIT_AUTOARM": "GEN_INHIBIT_INHIBIT"}}}))
    write(os.path.join(root, ".gitignore"), "build/\nbuild-*/\nalt/\n")
    if launcher:
        write(os.path.join(root, "gen-inhibit", "vtrux_tools.py"), FAKE % sys.executable)
    for args in (["init", "-q"], ["add", "-A"],
                 ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "fake"]):
        subprocess.run(["git", "-C", root] + args, check=True)
    return root, tree


def images(tree, old=None, new=None, skip=(), old_dir="build-tester-{}", new_dir="build/{}"):
    """Each variant's old and new image, alike unless old/new give {name: text}; skip: names
    with no image on either side."""
    for n in VARIANTS:
        if n in skip:
            continue
        for d, over in ((old_dir, old or {}), (new_dir, new or {})):
            text = over.get(n, summary(n))
            if text is not None:
                write(os.path.join(tree, d.format(n), "wican-fw_obd_%s.bin" % n), text)


def run(d, args=(), launcher=True, variants=True, setup=None, env=None, tree_arg=None):
    root, tree = layout(d, launcher, variants)
    if setup:
        setup(tree)
    log = os.path.join(d, "ran.jsonl")
    open(log, "w").close()
    out = os.path.join(d, "out", "record.json")
    e = dict(os.environ, VCC_LOG=log, **(env or {}))
    p = subprocess.run([sys.executable, "-B", SCRIPT, "--tree", tree_arg or tree, "--out", out] + list(args),
                       env=e, capture_output=True, text=True, timeout=120)
    with open(log, encoding="utf-8") as f:
        ran = [json.loads(line) for line in f if line.strip()]
    rec = None
    if os.path.isfile(out):
        with open(out, encoding="utf-8") as f:
            rec = json.load(f)
    return {"rc": p.returncode, "out": p.stdout + p.stderr, "ran": ran, "rec": rec, "root": root, "tree": tree}


def verdicts(r):
    return {row["variant"]: row["verdict"] for row in (r["rec"] or {}).get("rows", [])}


def one_bad(d, label, verdict, name, **kw):
    r = run(os.path.join(d, label.replace(" ", "_")), **kw)
    want = {n: ("EQUAL" if n != name else verdict) for n in VARIANTS}
    check("%s: exit 1, FAIL" % label, r["rc"] == 1 and (r["rec"] or {}).get("verdict") == "FAIL",
          (r["rc"], r["out"]))
    check("%s: %s is %s, the others EQUAL" % (label, name, verdict), verdicts(r) == want, verdicts(r))
    return r


def cases(d):
    r = run(os.path.join(d, "ok"), setup=lambda t: images(t))
    rec = r["rec"] or {}
    check("ok: exit 0, PASS", r["rc"] == 0 and rec.get("verdict") == "PASS", (r["rc"], r["out"]))
    check("ok: every variant of the tree's file, in file order, EQUAL",
          [(row["variant"], row["verdict"]) for row in rec.get("rows", [])] == [(n, "EQUAL") for n in VARIANTS],
          rec.get("rows"))
    check("ok: counts", rec.get("counts") == {"EQUAL": 3, "DIFFERENT": 0, "NOT-ONE-COMMIT": 0, "MISSING": 0,
                                              "ERROR": 0}, rec.get("counts"))
    check("ok: the launcher asked once, for image, with all six images",
          len(r["ran"]) == 1 and r["ran"][0]["argv"][0] == "image" and len(r["ran"][0]["argv"]) == 7, r["ran"])
    check("ok: the launcher is the tree's own, run from the worktree's root",
          r["ran"] and r["ran"][0]["file"] == os.path.join(r["root"], "gen-inhibit", "vtrux_tools.py")
          and r["ran"][0]["cwd"] == r["root"], r["ran"])
    head = subprocess.run(["git", "-C", r["root"], "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    check("ok: the record has the tree's HEAD and git status", rec.get("tree_head") == head
          and rec.get("tree_status") == [], (rec.get("tree_head"), rec.get("tree_status")))
    row = (rec.get("rows") or [{}])[0]
    check("ok: a row has both images relative to the tree, with code hash, image hash, project name, version",
          row.get("old", {}).get("image") == os.path.join("build-tester-man", "wican-fw_obd_man.bin")
          and row.get("new", {}).get("image") == os.path.join("build", "man", "wican-fw_obd_man.bin")
          and all(row.get(s, {}).get(k) for s in ("old", "new")
                  for k in ("code_hash", "image_hash", "project_name", "version")), row)
    check("ok: the record names the patterns", rec.get("old") == "{tree}/build-tester-{name}"
          and rec.get("new") == "{tree}/build/{name}", (rec.get("old"), rec.get("new")))

    one_bad(d, "a different code hash", "DIFFERENT", "rt",
            setup=lambda t: images(t, new={"rt": summary("rt", code="d" * 64)}))
    r = run(os.path.join(d, "image_hash_only"), setup=lambda t: images(t, new={"rt": summary("rt", image="j" * 64)}))
    check("an image hash difference alone: still PASS (R5: compared by code hash)", r["rc"] == 0
          and set(verdicts(r).values()) == {"EQUAL"}, (r["rc"], verdicts(r)))
    one_bad(d, "different versions", "NOT-ONE-COMMIT", "man",
            setup=lambda t: images(t, new={"man": summary("man", version="def5678")}))
    one_bad(d, "a dirty version", "NOT-ONE-COMMIT", "autoarm",
            setup=lambda t: images(t, old={"autoarm": summary("autoarm", version="abc1234-dirty")},
                                   new={"autoarm": summary("autoarm", version="abc1234-dirty")}))
    one_bad(d, "no old image", "MISSING", "rt", setup=lambda t: images(t, old={"rt": None}))
    one_bad(d, "no new image", "MISSING", "man", setup=lambda t: images(t, new={"man": None}))

    def two(t):
        images(t)
        write(os.path.join(t, "build", "rt", "wican-fw_obd_rt_2.bin"), summary("rt"))
    one_bad(d, "two new images", "MISSING", "rt", setup=two)

    def pro(t, both=False):     # rt's two images are the WiCAN Pro's (2026-12-29)
        images(t)
        for folder in ("build-tester-rt", os.path.join("build", "rt")):
            f = os.path.join(t, folder)
            (shutil.copy if both else os.rename)(os.path.join(f, "wican-fw_obd_rt.bin"), os.path.join(f, "wican-fw_pro_rt.bin"))
    r = run(os.path.join(d, "pro"), setup=pro)
    check("a WiCAN Pro image is read as an OBD one is: PASS, its file in the row", r["rc"] == 0
          and set(verdicts(r).values()) == {"EQUAL"} and os.path.join("build", "rt", "wican-fw_pro_rt.bin")
          in [row["new"]["image"] for row in r["rec"]["rows"]], (r["rc"], verdicts(r), r["out"]))
    one_bad(d, "both boards' images in one folder", "MISSING", "rt", setup=lambda t: pro(t, both=True))
    one_bad(d, "a variant not built at all", "MISSING", "autoarm", setup=lambda t: images(t, skip=("autoarm",)))
    one_bad(d, "an unreadable image", "ERROR", "man", setup=lambda t: images(t, old={"man": "unreadable"}))
    one_bad(d, "no code hash", "ERROR", "rt", setup=lambda t: images(t, new={"rt": json.dumps({"version": "abc1234"})}))
    r = run(os.path.join(d, "nojson"), setup=lambda t: images(t), env={"VCC_NOJSON": "1"})
    check("a reader that prints no JSON: exit 1, every variant ERROR", r["rc"] == 1
          and verdicts(r) == {n: "ERROR" for n in VARIANTS}, (r["rc"], verdicts(r), r["out"]))
    check("a reader that prints no JSON: each row says so",
          all("gave no JSON" in row["reason"] for row in (r["rec"] or {}).get("rows", [])) and r["rec"],
          r["rec"] and [row["reason"] for row in r["rec"]["rows"]])

    def untracked(t):
        images(t)
        write(os.path.join(t, "stray.txt"), "not committed\n")
    r = run(os.path.join(d, "status"), setup=untracked)
    check("the record carries the tree's git status as it is (an untracked file)",
          any("stray.txt" in s for s in (r["rec"] or {}).get("tree_status", [])), (r["rec"] or {}).get("tree_status"))

    r = run(os.path.join(d, "patterns"), args=["--old", "{tree}/alt/{name}-old", "--new", "{tree}/alt/{name}-new"],
            setup=lambda t: images(t, old_dir="alt/{}-old", new_dir="alt/{}-new"))
    check("--old and --new: the folders as given, PASS", r["rc"] == 0
          and (r["rec"] or {}).get("rows", [{}])[0].get("new", {}).get("image")
          == os.path.join("alt", "man-new", "wican-fw_obd_man.bin"), (r["rc"], r["out"]))
    r = run(os.path.join(d, "swapped"), args=["--old", "{tree}/alt/{name}"],
            setup=lambda t: (images(t), images(t, old_dir="alt/{}", new_dir="unused/{}",
                                               old={"man": summary("rt"), "rt": summary("man")})))
    check("--old with two images swapped: man and rt DIFFERENT", r["rc"] == 1
          and verdicts(r) == {"man": "DIFFERENT", "rt": "DIFFERENT", "autoarm": "EQUAL"}, (r["rc"], verdicts(r)))
    r = run(os.path.join(d, "names"), args=["--names", "rt"], setup=lambda t: images(t, old={"man": None}))
    check("--names rt: only rt, PASS", r["rc"] == 0 and verdicts(r) == {"rt": "EQUAL"}, (r["rc"], verdicts(r)))

    for label, kw in (("a tree that is not gen-inhibit/firmware", dict(tree_arg="REPO")),
                      ("no launcher", dict(launcher=False)),
                      ("no variants file", dict(variants=False)),
                      ("an unknown --names", dict(args=["--names", "man,nosuch"])),
                      ("an empty --names", dict(args=["--names", ","]))):
        dd = os.path.join(d, "pre_" + "".join(c if c.isalnum() else "_" for c in label))
        if kw.get("tree_arg") == "REPO":
            kw["tree_arg"] = os.path.join(dd, "repo")

            def plant(t, dd=dd):
                images(t)
                write(os.path.join(dd, "repo", "CMakeLists.txt"), "# fake\n")
                write(os.path.join(dd, "repo", "vtrux_build.json"), json.dumps({"variants": {"man": {}}}))
                # a launcher beside it too, so only the tree's place refuses it
                write(os.path.join(dd, "vtrux_tools.py"), FAKE % sys.executable)
            kw["setup"] = plant
        else:
            kw["setup"] = lambda t: images(t)
        r = run(dd, **kw)
        check("%s: exit 2, nothing read, no record" % label, r["rc"] == 2 and r["ran"] == [] and r["rec"] is None,
              (r["rc"], r["ran"], r["out"]))


MUTANTS = [
    ("code hashes not compared", '    if old["code_hash"] != new["code_hash"]:\n', "    if False:\n"),
    ("image hashes compared instead", '    if old["code_hash"] != new["code_hash"]:\n',
     '    if old["image_hash"] != new["image_hash"]:\n'),
    ("versions not compared", "    if not vo or vo != vn or vo.endswith(\"-dirty\"):\n",
     '    if not vo or vo.endswith("-dirty"):\n'),
    ("a dirty version accepted", "    if not vo or vo != vn or vo.endswith(\"-dirty\"):\n", "    if not vo or vo != vn:\n"),
    ("a reader error is not an error", '        if not isinstance(s, dict) or s.get("error") or not s.get("code_hash"):\n',
     '        if not isinstance(s, dict):\n'),
    ("the OBD's images only", "gi_board.image_files(folder)", 'gi_board.image_files(folder, "wican_v3")'),
    ("two images accepted, the first taken","    if len(got) != 1:\n", "    if not got:\n"),
    ("a missing image skipped", '            row["verdict"], row["reason"] = "MISSING", "; ".join(row["missing"])\n',
     '            row["verdict"], row["reason"] = "EQUAL", "skipped"\n'),
    ("a reader without JSON passes", '            reader_error = str(e)\n', "            read = {}\n"),
    ("PASS with any one EQUAL", '    ok = len(rows) == len(names) and all(r["verdict"] == "EQUAL" for r in rows)\n',
     '    ok = any(r["verdict"] == "EQUAL" for r in rows)\n'),
    ("a failure exits 0", "    return 0 if ok else 1\n", "    return 0\n"),
    ("only the first variant checked", '    names = [n for n in a.names.split(",") if n] if a.names is not None else known\n',
     '    names = [n for n in a.names.split(",") if n] if a.names is not None else known[:1]\n'),
    ("--old ignored", '        for side, pat in (("old", a.old), ("new", a.new)):\n',
     '        for side, pat in (("old", OLD), ("new", a.new)):\n'),
    ("old and new the same folder", '        for side, pat in (("old", a.old), ("new", a.new)):\n',
     '        for side, pat in (("old", a.new), ("new", a.new)):\n'),
    ("the launcher not the tree's own", '    launcher = os.path.join(os.path.dirname(tree), "vtrux_tools.py")\n',
     '    launcher = os.path.join(tree, "vtrux_tools.py")\n'),
    ("the reader from the tree, not the root", "    p = subprocess.run([sys.executable, \"-B\", launcher, \"image\"] + list(paths), cwd=root,\n",
     "    p = subprocess.run([sys.executable, \"-B\", launcher, \"image\"] + list(paths), cwd=os.path.dirname(launcher),\n"),
    ("an unknown name goes on", "    if not names or bad:\n", "    if not names:\n"),
    ("any tree accepted", "        say(\"refused: %s is not a worktree's gen-inhibit/firmware; nothing read\" % tree)\n        return REFUSED\n",
     "        say(\"refused: %s is not a worktree's gen-inhibit/firmware; nothing read\" % tree)\n"),
    ("no HEAD in the record", '           "tree_head": git(tree, "rev-parse", "HEAD"),\n', '           "tree_head": "",\n'),
    ("no status in the record", '           "tree_status": git(tree, "status", "--porcelain").splitlines(),\n',
     '           "tree_status": [],\n'),
    ("no hashes in the rows", '                    row[side].update({k: s.get(k) for k in ("code_hash", "image_hash", "project_name", "version")})\n',
     "                    pass\n"),
    ("paths absolute in the record", "    return path if r.startswith(\"..\") else r\n", "    return path\n"),
]


def mutants():
    base = gi_paths.scratch("mutants-variant_codehash_check", start=__file__)
    src = open(os.path.join(HERE, "variant_codehash_check.py"), encoding="utf-8").read()
    killed = errors = 0
    for n, (name, old, new) in enumerate([("the control: the unmutated copy", None, None)] + MUTANTS):
        if old is not None and src.count(old) != 1:
            print("ERROR    m%d %s: edit matched %d times" % (n, name, src.count(old)))
            errors += 1
            continue
        d = os.path.join(base, "m%d" % n)
        os.makedirs(d)
        with open(os.path.join(d, "variant_codehash_check.py"), "w", encoding="utf-8", newline="\n") as f:
            f.write(src if old is None else src.replace(old, new))
        shutil.copy(os.path.join(HERE, "gi_board.py"), d)       # the script reads the one beside it
        r = subprocess.run([sys.executable, "-B", os.path.abspath(__file__)], capture_output=True, text=True,
                           env=dict(os.environ, GI_VCC_DIR=d), timeout=600)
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
    d = gi_paths.scratch("test-variant_codehash_check", start=__file__)
    try:
        cases(d)
    except Exception as e:      # noqa: BLE001 -- a crash is a failed check, never a pass
        check("the cases ran to their end", False, repr(e))
    fails = [n for n, ok in RESULTS if not ok]
    print("PASS, %d ok" % len(RESULTS) if not fails else "FAIL: %d of %d" % (len(fails), len(RESULTS)))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(mutants() if "--mutants" in sys.argv[1:] else main())
