#!/usr/bin/env python3
"""Tests for inhibit_score.py: score() and worst(), the judge of the product against the
GENE MCU's receive rules (the gen-inhibit reviewer's batch of 2026-12-28, item 2b).
No hardware.

    python3.13 -B gen-inhibit/tools/test_inhibit_score.py

What it checks:
  - a known timeline: zero_fraction, longest_nonzero_s, peak_abs, mean_abs and n_changes
    are the values worked out by hand; a command of exactly the threshold counts as zero;
  - D2: a rule that acted on no command (an empty timeline, or one that starts after
    t_end) gives no_frames True and None for every measure, with every key; a real
    receive rule from the pinned shared/models (bench/gi_core_pin.py use_models()) fed
    no frame gives the same;
  - worst(): a no_frames score comes first, ahead of any mean_abs; else the largest
    mean_abs;
  - every score, both kinds, has exactly the keys KEYS;
  - where D2 does not apply, score() gives what the old tools/models.py score() gave
    (read from git at gen-inhibit/main 17ad4a56, before the move), on 200 random
    timelines and windows, every key but no_frames;
  - replay_inhibit.py, which prints these scores, says "no frames: not scored" for a
    no_frames score and gives it no percentage.

INHIBIT_SCORE_UNDER_TEST and REPLAY_UNDER_TEST name another inhibit_score.py and another
replay_inhibit.py to test (the mutant runner's copies). Prints "ok ..." or "FAIL ..." per check, then PASS or FAIL; exit 0 only on PASS.
Gen-inhibit tester, 2026-12-28.
"""
import importlib.util
import os
import random
import subprocess
import sys
import types

os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.dont_write_bytecode = True

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "bench"))
import gi_core_pin  # noqa: E402

UNDER = os.path.abspath(os.environ.get("INHIBIT_SCORE_UNDER_TEST") or os.path.join(HERE, "inhibit_score.py"))
_spec = importlib.util.spec_from_file_location("inhibit_score", UNDER)
S = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(S)

REPLAY = os.path.abspath(os.environ.get("REPLAY_UNDER_TEST") or os.path.join(HERE, "replay_inhibit.py"))
OLD_COMMIT = "17ad4a56"          # gen-inhibit/main before the models moved
OLD_PATH = "gen-inhibit/tools/models.py"

fails = []
oks = 0


def check(name, cond, detail=""):
    global oks
    if cond:
        oks += 1
        print("ok   %s" % name)
    else:
        fails.append(name)
        print("FAIL %s  -- %s" % (name, str(detail)[:300]))


class Fake(object):
    def __init__(self, timeline, name="fake"):
        self.timeline = list(timeline)
        self.name = name


def near(a, b):
    return a is not None and abs(a - b) < 1e-9


def old_models():
    """The old tools/models.py, from git at OLD_COMMIT, as a module."""
    src = subprocess.run(["git", "-C", HERE, "show", "%s:%s" % (OLD_COMMIT, OLD_PATH)],
                         capture_output=True, text=True, check=True).stdout
    m = types.ModuleType("old_models")
    exec(compile(src, "<git %s:%s>" % (OLD_COMMIT, OLD_PATH), "exec"), m.__dict__)
    return m


def main():
    # 1. a known timeline: 0 for 1 s, 328 for 0.5 s, 0 for 0.5 s, in 0..2 s
    sc = S.score(Fake([(0.0, 0), (1.0, 328), (1.5, 0)]), 0.0, 2.0)
    check("known timeline: zero_fraction 0.75", near(sc["zero_fraction"], 0.75), sc)
    check("known timeline: longest_nonzero_s 0.5", near(sc["longest_nonzero_s"], 0.5), sc)
    check("known timeline: peak_abs 328", sc["peak_abs"] == 328, sc)
    check("known timeline: mean_abs 82 (328 x 0.5 / 2)", near(sc["mean_abs"], 82.0), sc)
    check("known timeline: n_changes 3, no_frames False", sc["n_changes"] == 3 and sc["no_frames"] is False, sc)
    sc = S.score(Fake([(0.0, 50), (1.0, -51)]), 0.0, 2.0)
    check("threshold: 50 counts as zero, -51 does not", near(sc["zero_fraction"], 0.5) and sc["peak_abs"] == 51, sc)
    sc = S.score(Fake([(0.0, 400), (0.2, 0), (0.3, -400), (0.9, 0)]), 0.0, 1.0)
    check("two leaks: longest is the longer one, 0.6 s", near(sc["longest_nonzero_s"], 0.6), sc)

    # 2. D2: no command in the window
    keys = set(S.KEYS)
    for label, tl in (("an empty timeline", []), ("a timeline that starts after t_end", [(3.0, 328)])):
        sc = S.score(Fake(tl, "dead"), 0.0, 2.0)
        check("D2: %s gives no_frames True" % label, sc.get("no_frames") is True, sc)
        check("D2: %s gives None for every measure, never zero_fraction 1.0" % label,
              all(sc.get(k) is None for k in ("zero_fraction", "longest_nonzero_s", "peak_abs", "mean_abs")), sc)
        check("D2: %s has every key, n_changes 0, its model's name" % label,
              set(sc) == keys and sc["n_changes"] == 0 and sc["model"] == "dead", sc)
    try:
        gi_core_pin.use_models()
        from vtrux_models.gene import receivers as RV
        rules = RV.all_models()
        for m in rules:
            m.finish(2.0)
        scores = [S.score(m, 0.0, 2.0) for m in rules]
        got = [s["no_frames"] for s in scores]
    except Exception as e:                        # noqa: BLE001
        scores, got = [], "%s: %s" % (type(e).__name__, e)
    check("D2: every pinned receive rule fed no frame (a dead bus) gives no_frames True",
          bool(scores) and got == [True] * len(scores), got)

    # 3. worst()
    def worst_name(scores):
        try:
            return S.worst(scores)["model"]
        except Exception as e:                    # noqa: BLE001
            return "%s: %s" % (type(e).__name__, e)

    # "long" leaks 400 for 1 s (mean 200, peak 400); "spike" leaks 1500 for 0.1 s (mean 75)
    live = [S.score(Fake([(0.0, 0), (1.0, 100)], "low"), 0.0, 2.0),
            S.score(Fake([(0.0, 0), (1.0, 400)], "long"), 0.0, 2.0),
            S.score(Fake([(0.0, 0), (1.0, 1500), (1.1, 0)], "spike"), 0.0, 2.0)]
    got = worst_name(live)
    check("worst: the largest mean_abs, not the largest peak", got == "long",
          (got, [(s["mean_abs"], s["peak_abs"]) for s in live]))
    dead = S.score(Fake([], "dead"), 0.0, 2.0)
    got = (worst_name(live + [dead]), worst_name([dead] + live))
    check("worst: a no_frames score comes first, ahead of any mean_abs", got == ("dead", "dead"), got)

    # 4. the same keys in both kinds
    check("every score has exactly KEYS", set(live[0]) == keys and set(dead) == keys, (sorted(live[0]), sorted(dead)))

    # 5. where D2 does not apply, the old score's values
    try:
        OM = old_models()
    except (subprocess.CalledProcessError, OSError) as e:
        OM = None
        check("the old models.py is readable from git at %s" % OLD_COMMIT, False, e)
    if OM is not None:
        rnd = random.Random(20261228)
        diffs = []
        for i in range(200):
            n = rnd.randint(1, 12)
            ts = sorted(rnd.uniform(0.0, 3.0) for _ in range(n))
            tl = [(t, rnd.choice((0, 0, 30, -60, 328, 1815, -1200))) for t in ts]
            t0, t1 = sorted((rnd.uniform(-0.5, 3.0), rnd.uniform(0.0, 3.5)))
            if not [x for x in tl if x[0] <= t1]:
                continue
            new, old = S.score(Fake(tl), t0, t1), OM.score(Fake(tl), t0, t1)
            if {k: v for k, v in new.items() if k != "no_frames"} != old:
                diffs.append((i, new, old))
        check("where D2 does not apply, score() gives the old score() values (200 random timelines)",
              not diffs, diffs[:1])

    # 6. replay_inhibit.py on a no_frames score
    try:
        RI = types.ModuleType("replay_inhibit")
        RI.__file__ = os.path.join(HERE, "replay_inhibit.py")
        with open(REPLAY, encoding="utf-8") as f:
            exec(compile(f.read(), REPLAY, "exec"), RI.__dict__)
        rows = RI.fmt_scores([dead, live[1]], baseline=[live[1], live[1]]).splitlines()[1:]
        base_dead = RI.fmt_scores([live[1]], baseline=[dead]).splitlines()[1:]
        pct = (RI.leak_pct(dead, 200.0), RI.leak_pct(live[1], 400.0), RI.worst([dead] + live)["model"])
    except BaseException as e:                    # noqa: BLE001  SystemExit too: a refused pin
        rows, base_dead, pct = [], [], "%s: %s" % (type(e).__name__, e)
    check("replay_inhibit: a no_frames row reads \"no frames: not scored\", with no percentage",
          len(rows) == 2 and "no frames: not scored" in rows[0] and "%" not in rows[0]
          and "100.00%" in rows[1], (rows, pct))
    check("replay_inhibit: a no_frames baseline gives a row with no \"vs none\" figure",
          len(base_dead) == 1 and base_dead[0].count("%") == 1, (base_dead, pct))
    check("replay_inhibit: leak_pct is None for no_frames, else the share of the baseline; its worst() "
          "is inhibit_score's", pct == (None, 50.0, "dead"), pct)

    print("\n%s, %d ok, %d FAIL" % ("PASS" if not fails else "FAIL", oks, len(fails)))
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
