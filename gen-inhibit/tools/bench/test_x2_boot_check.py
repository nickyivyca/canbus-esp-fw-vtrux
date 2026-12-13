#!/usr/bin/env python3
"""Harness test for x2_boot_check.py (the gen-inhibit reviewer's bootloader item 4, 2026-12-13).
No board, no esptool, no bench lock: the custody subcommands and the suite's identify are
stand-ins, and main() is run only where it refuses before any board command.

What it checks:
  - slice_why: bench.slice passes; build.slice and a tmux scope refuse, naming systemd-run;
  - images_why: an unknown image and an image named twice refuse; the defaults pass;
  - harness_why: this folder passes, another refuses;
  - interposer_why (2026-12-13), with stand-in folders: the suite's checkout check failing,
    no interposer_code, and a folder with no bench_identify each refuse; a folder with one
    passes, and the module is that folder's; a bench_identify already imported from another
    folder refuses;
  - check_image, per image kind, with a stand-in custody that writes the record a plan names:
    the subcommands and arguments (flash-pin --no-dump --image --pin-dir, verify-pin; for the
    jammer flash-jammer --no-dump --row --variant, verify-row), PASS when all three steps pass;
    the load not FLASHED, or FLASHED with a nonzero exit, or no record, or two records: ERROR,
    nothing after it run; verify FAIL: FAIL, identify not run; verify ERROR or REFUSED: ERROR;
    identify raising: ERROR; identify reading another image or none: FAIL;
  - overall: all PASS -> PASS; a FAIL -> FAIL; an ERROR with PASSes -> ERROR; nothing -> ERROR;
  - run_all: the order given, one folder per image;
  - main(): an unknown image, and (run here outside bench.slice) the slice check, each give a
    REFUSED record and exit 2 before the lock is read.
The mutants (--mutants): each is a copy of x2_boot_check.py with one edit, in scratch/, imported
through X2BC_DIR; the test must fail on each by a check. The unmutated copy runs first as the
control.

    python3.13 -B gen-inhibit/tools/bench/test_x2_boot_check.py [--mutants]

Gen-inhibit tester, 2026-12-13.
"""
import contextlib
import io
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
if os.environ.get("X2BC_DIR"):
    sys.path.insert(0, os.environ["X2BC_DIR"])
import gi_paths  # noqa: E402
import x2_boot_check as B  # noqa: E402

bad = []
oks = [0]


def check(label, ok, got=""):
    print("  %-4s %s%s" % ("ok" if ok else "FAIL", label, "" if ok else "  got %r" % (got,)))
    if ok:
        oks[0] += 1
    else:
        bad.append(label)


class Img:
    def __init__(self, name, expect):
        self.name, self.expect, self.board = name, expect, "x2"


IMAGES = {"x2_app": Img("x2_app", "756d6714"), "x2_slcan": Img("x2_slcan", "slcan:V0101:NF001"),
          "x2_jammer": Img("x2_jammer", "jammer:banner")}
CTX = {"pin_dir": "/pins", "jammer_row": "ea762c62044cb5c6", "jammer_variant": "jammer"}


class Custody:
    """A stand-in for x2_flash_custody.py: plan {sub: (rc, verdict or None, records)}; each call
    writes that many records x2_flash_custody_<sub>_<n>.json with the verdict."""
    def __init__(self, plan=None):
        self.plan, self.calls, self.n = plan or {}, [], 0

    def __call__(self, folder, args):
        self.calls.append(list(args))
        rc, verdict, nrec = self.plan.get(args[0], (0, {"flash-pin": "FLASHED", "flash-jammer": "FLASHED"}.get(
            args[0], "PASS"), 1))
        for _ in range(nrec):
            self.n += 1
            with open(os.path.join(folder, "x2_flash_custody_%s_%03d.json" % (args[0], self.n)), "w") as fh:
                json.dump({"verdict": verdict}, fh)
        return rc


class Ident:
    def __init__(self, answer=None, raises=None):
        self.answer, self.raises, self.calls = answer, raises, []

    def __call__(self, image, ctx, folder):
        self.calls.append(image.name)
        if self.raises:
            raise self.raises
        return image.expect if self.answer is None else self.answer


def one(work, name, plan=None, answer=None, raises=None):
    folder = os.path.join(work, "%s_%d" % (name, len(os.listdir(work))))
    os.makedirs(folder)
    c, i = Custody(plan), Ident(answer, raises)
    return B.check_image(name, IMAGES[name], CTX, c, i, folder), c, i


def cases(work):
    check("slice_why: bench.slice passes",
          B.slice_why("0::/user.slice/user-1000.slice/user@1000.service/bench.slice/run-r1.scope\n") is None)
    for label, cg in (("build.slice", "0::/user.slice/user-1000.slice/user@1000.service/build.slice/run-r2.scope"),
                      ("a tmux scope", "0::/user.slice/user-1000.slice/user@1000.service/tmux-spawn-x.scope")):
        w = B.slice_why(cg + "\n")
        check("slice_why: %s refuses, naming systemd-run" % label, w and "systemd-run" in w and "bench.slice" in w, w)
    check("images_why: the defaults pass", B.images_why(list(B.IMAGES)) is None)
    check("images_why: an unknown image refuses", "x2_held" in (B.images_why(["x2_app", "x2_held"]) or ""))
    check("images_why: an image twice refuses", "twice" in (B.images_why(["x2_app", "x2_app"]) or ""))
    check("harness_why: the tool's own folder passes", B.harness_why(B.HERE + "/") is None)
    check("harness_why: another folder refuses", "not this file's folder" in (B.harness_why(work) or ""))

    interposer_cases(work)

    for name in ("x2_app", "x2_slcan"):
        r, c, i = one(work, name)
        check("%s: all three pass -> PASS" % name, r["verdict"] == "PASS", r)
        check("%s: flash-pin --no-dump, then verify-pin, with the image and the pin folder" % name,
              c.calls == [["flash-pin", "--no-dump", "--image", name, "--pin-dir", "/pins"],
                          ["verify-pin", "--image", name, "--pin-dir", "/pins"]], c.calls)
        check("%s: identify asked once, for this image" % name, i.calls == [name], i.calls)
    r, c, i = one(work, "x2_jammer")
    check("x2_jammer: PASS; flash-jammer --no-dump --row --variant, then verify-row",
          r["verdict"] == "PASS" and c.calls == [
              ["flash-jammer", "--no-dump", "--row", CTX["jammer_row"], "--variant", "jammer"],
              ["verify-row", "--row", CTX["jammer_row"], "--variant", "jammer"]] and i.calls == ["x2_jammer"],
          (r, c.calls))

    for label, plan in (("load FAIL", {"flash-pin": (1, "FAIL", 1)}),
                        ("load REFUSED", {"flash-pin": (1, "REFUSED", 1)}),
                        ("load FLASHED with a nonzero exit", {"flash-pin": (1, "FLASHED", 1)}),
                        ("load left no record", {"flash-pin": (0, "FLASHED", 0)}),
                        ("load left two records", {"flash-pin": (0, "FLASHED", 2)})):
        r, c, i = one(work, "x2_app", plan)
        check("x2_app, %s -> ERROR, nothing after it" % label,
              r["verdict"] == "ERROR" and len(c.calls) == 1 and not i.calls, (r, c.calls, i.calls))
    r, c, i = one(work, "x2_app", {"verify-pin": (1, "FAIL", 1)})
    check("x2_app, verify FAIL -> FAIL, identify not run", r["verdict"] == "FAIL" and not i.calls, r)
    for v in ("ERROR", "REFUSED"):
        r, c, i = one(work, "x2_slcan", {"verify-pin": (1, v, 1)})
        check("x2_slcan, verify %s -> ERROR, identify not run" % v, r["verdict"] == "ERROR" and not i.calls, r)
    r, c, i = one(work, "x2_jammer", {"verify-row": (1, "FAIL", 1)})
    check("x2_jammer, verify-row FAIL -> FAIL", r["verdict"] == "FAIL", r)
    r, c, i = one(work, "x2_app", raises=RuntimeError("no port"))
    check("x2_app, identify raises -> ERROR naming it", r["verdict"] == "ERROR" and "no port" in r["why"], r)
    for label, ans in (("another image", "slcan:V0101:NF001"), ("none", "")):
        r, c, i = one(work, "x2_app", answer=ans)
        check("x2_app, identify reads %s -> FAIL" % label, r["verdict"] == "FAIL", r)
    r, c, i = one(work, "x2_slcan", answer="slcan:V0101:NF001:unpinned")
    check("x2_slcan, identify reads the SLCAN without its pinned app -> FAIL", r["verdict"] == "FAIL", r)

    check("overall: all PASS -> PASS", B.overall([{"verdict": "PASS"}] * 3) == "PASS")
    check("overall: a FAIL -> FAIL", B.overall([{"verdict": "PASS"}, {"verdict": "ERROR"}, {"verdict": "FAIL"}])
          == "FAIL")
    check("overall: an ERROR with PASSes -> ERROR", B.overall([{"verdict": "PASS"}, {"verdict": "ERROR"}]) == "ERROR")
    check("overall: nothing -> ERROR", B.overall([]) == "ERROR")

    out = os.path.join(work, "all")
    os.makedirs(out)
    c, i = Custody(), Ident()
    rs = B.run_all(list(B.IMAGES), IMAGES, CTX, c, i, out, say=lambda s: None)
    check("run_all: the order given, one folder each, all PASS",
          [r["image"] for r in rs] == ["x2_jammer", "x2_slcan", "x2_app"]
          and sorted(os.listdir(out)) == sorted(B.IMAGES) and all(r["verdict"] == "PASS" for r in rs)
          and i.calls == ["x2_jammer", "x2_slcan", "x2_app"], (rs, os.listdir(out)))
    check("run_all: the defaults end on x2_app", B.IMAGES[-1] == "x2_app")

    runs = os.path.join(work, "runs")
    saved = os.environ.get("GI_RUNS_DIR"), B.read_cgroup
    os.environ["GI_RUNS_DIR"] = runs
    B.read_cgroup = lambda: "0::/user.slice/user-1000.slice/user@1000.service/build.slice/run-r3.scope\n"
    try:
        for label, args, want in (("an unknown image", ["--image", "x2_held"], "not one of"),
                                  ("outside bench.slice", ["--image", "x2_app"], "not in bench.slice")):
            if os.path.isdir(runs):
                gi_paths.remove_tree(runs)
            with contextlib.redirect_stdout(io.StringIO()):
                rc = B.main(["--settings", os.path.join(work, "none.json")] + args)
            recs = [os.path.join(dp, f) for dp, _, fs in os.walk(runs) for f in fs if f.endswith(".json")]
            rec = json.load(open(recs[0])) if len(recs) == 1 else {}
            check("main, %s: REFUSED record, exit 2" % label,
                  rc == 2 and rec.get("verdict") == "REFUSED" and want in rec.get("why", ""), (rc, rec))
    finally:
        B.read_cgroup = saved[1]
        if saved[0] is None:
            os.environ.pop("GI_RUNS_DIR", None)
        else:
            os.environ["GI_RUNS_DIR"] = saved[0]


def interposer_cases(work):
    """interposer_why with stand-in interposer folders (2026-12-13, run x2_boot_check_20261213T043616)."""
    def folder(name, with_bi):
        d = os.path.join(work, name)
        os.makedirs(d)
        if with_bi:
            with open(os.path.join(d, "bench_identify.py"), "w") as fh:
                fh.write("WHERE = %r\n" % name)
        return d

    def ok_at(settings):
        return None

    def bad_at(settings):
        raise ValueError("not a clean checkout at interposer_code_commit")
    empty, ic_a, ic_b = folder("ic_empty", False), folder("ic_a", True), folder("ic_b", True)
    saved = list(sys.path)
    sys.modules.pop("bench_identify", None)
    try:
        w = B.interposer_why({"interposer_code": ic_a}, bad_at)
        check("interposer_why: the suite's checkout check fails -> refuses, naming it",
              w and "interposer_code_commit" in w and "bench_identify" not in sys.modules, w)
        w = B.interposer_why({}, ok_at)
        check("interposer_why: no interposer_code -> refuses", w and "interposer_code" in w, w)
        w = B.interposer_why({"interposer_code": empty}, ok_at)
        check("interposer_why: no bench_identify in the folder -> refuses", w and "does not import" in w, w)
        w = B.interposer_why({"interposer_code": ic_a}, ok_at)
        bi = sys.modules.get("bench_identify")
        check("interposer_why: the folder's bench_identify imports -> passes, from that folder",
              w is None and getattr(bi, "WHERE", None) == "ic_a", (w, bi))
        w = B.interposer_why({"interposer_code": ic_b}, ok_at)
        check("interposer_why: bench_identify already imported from another folder -> refuses",
              w and "not settings.interposer_code" in w, w)
    finally:
        sys.path[:] = saved
        sys.modules.pop("bench_identify", None)


MUTANTS = [
    ("the interposer checkout not checked", "        code_at(settings)\n", ""),
    ("the interposer folder not on sys.path", "    sys.path.insert(0, ic)\n", ""),
    ("bench_identify missing passes", '        return "bench_identify does not import from settings.interposer_code %s: %s" % (ic, e)',
     "        return None"),
    ("any folder's bench_identify passes", "    if got != ic:", "    if False:"),
    ("the slice check dropped", '    if "/%s/" % SLICE in cgroup_text', '    if True or "/%s/" % SLICE in cgroup_text'),
    ("an image twice let through", "    if len(set(names)) != len(names):", "    if False:"),
    ("the harness check dropped", "    if os.path.realpath(harness) != os.path.realpath(HERE):", "    if False:"),
    ("a step's verdict not required", '"ok": verdict == want and rc == 0}', '"ok": rc == 0}'),
    ("a step's exit ignored", '"ok": verdict == want and rc == 0}', '"ok": verdict == want}'),
    ("two records read as one", "    if len(recs) != 1:", "    if not recs:"),
    ("flash-pin without --no-dump", '        load = ("flash-pin", ["--no-dump"] + pin)', '        load = ("flash-pin", pin)'),
    ("flash-jammer without --no-dump", '        load = ("flash-jammer", ["--no-dump"] + row)',
     '        load = ("flash-jammer", row)'),
    ("the jammer verified by verify-pin", '        verify = ("verify-row", row)', '        verify = ("verify-pin", row)'),
    ("a failed load goes on", '            load[0], res["load"]["rc"], res["load"]["verdict"], res["load"]["record"]))\n'
     '        return res\n', '            load[0], res["load"]["rc"], res["load"]["verdict"], res["load"]["record"]))\n'),
    ("a verify FAIL reads ERROR", 'verdict="FAIL" if v == "FAIL" else "ERROR"', 'verdict="ERROR"'),
    ("identify's answer not compared", "    if got != image.expect:", "    if False:"),
    ("identify raising reads PASS", '        res.update(verdict="ERROR", why="identify could not look',
     '        res.update(verdict="PASS", why="identify could not look'),
    ("overall: any PASS is PASS", '    if vs and all(v == "PASS" for v in vs):', '    if "PASS" in vs:'),
    ("overall: nothing is PASS", '    if vs and all(v == "PASS" for v in vs):', '    if all(v == "PASS" for v in vs):'),
    ("main: the image check dropped", "    why = images_why(names)\n    if why:\n        return refuse(why)\n", ""),
]


def mutants():
    base = gi_paths.scratch("x2_boot_check_mutants")
    src = open(os.path.join(HERE, "x2_boot_check.py"), encoding="utf-8").read()
    killed = errors = 0
    try:
        for n, (name, old, new) in enumerate([("the control: the unmutated copy", None, None)] + MUTANTS):
            if old is not None and src.count(old) != 1:
                print("ERROR  %s: the edit matches %d times" % (name, src.count(old)))
                errors += 1
                continue
            d = os.path.join(base, "m%02d" % n)
            os.makedirs(d)
            with open(os.path.join(d, "x2_boot_check.py"), "w", encoding="utf-8") as fh:
                fh.write(src if old is None else src.replace(old, new))
            p = subprocess.run([sys.executable, "-B", os.path.abspath(__file__)], capture_output=True, text=True,
                               env=dict(os.environ, X2BC_DIR=d), timeout=300)
            by_check = p.returncode == 1 and "=== FAIL" in p.stdout and "Traceback" not in p.stderr
            if old is None:
                if p.returncode != 0:
                    print("CONTROL FAILED: no mutant judged\n" + p.stdout[-2000:] + p.stderr[-2000:])
                    return 1
                print("ok     the control passes")
                continue
            killed += by_check
            print("%s %s" % ("killed" if by_check else "LIVED ", name))
    finally:
        gi_paths.remove_tree(base)
    print("\n=== mutants: %d of %d killed, %d errors ===" % (killed, len(MUTANTS), errors))
    return 0 if killed == len(MUTANTS) and not errors else 1


def main():
    if "--mutants" in sys.argv[1:]:
        return mutants()
    work = gi_paths.scratch("x2_boot_check")
    try:
        cases(work)
    finally:
        gi_paths.remove_tree(work)
    print("\n=== %s === (%d ok)" % ("PASS" if not bad else "FAIL: " + "; ".join(bad), oks[0]))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
