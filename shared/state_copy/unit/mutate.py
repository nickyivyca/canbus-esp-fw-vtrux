#!/usr/bin/env python3
"""Break state_copy one behaviour at a time; its unit tests must fail on each.

The implementor's, beside the unit tests it scores. Each mutant below undoes
one behaviour in a copy of state_copy.c, and builds and runs the unit binaries
against the copy; a mutant is caught when any of them fails. The run passes
only if the unmutated build passes and every mutant builds and fails. A mutant
that does not build is not a catch, and one whose text does not occur exactly
once ran nothing; either fails the run. Self-checks, not verification.

    python3 shared/state_copy/unit/mutate.py [--only N,N...]

From the repo root, on Linux. The copies and binaries go in this run's own
folder, scratch/state_copy-unit-mutants/<time>_<pid>/ at the worktree's root,
removed when the run ends, pass or fail.
"""
import argparse
import os
import shutil
import stat
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
COMPONENT = "shared/state_copy"
SRC = "shared/state_copy/state_copy.c"
# The binaries, the quick ones first, each with its arguments.
BINS = (("test_cases",), ("test_header",), ("test_orders",), ("test_threads_tsan", "20000"),
        ("test_threads", "20000"))
BOUND_S = 120   # a mutant that hangs is caught by this

WITHDRAW = ("        atomic_store(&sc->request, 0);\n"
            "        if (atomic_load(&sc->begun) == n)\n"
            "        {\n"
            "            sc->owed = n;\n"
            "        }\n")
POST = "    atomic_store(&sc->request, n);\n"
WAKE = "    if (sc->cfg.wake != NULL)\n    {\n        sc->cfg.wake(sc->cfg.ctx);\n    }\n"
DONE = "    atomic_store_explicit(&sc->done, n, memory_order_release);\n"
BEGIN = "    atomic_store(&sc->begun, n);\n"

# (name, text, its replacement). Each text occurs once in state_copy.c.
MUTANTS = [
    ("the owner copies for a withdrawn request",
     "    const bool wanted = atomic_load(&sc->request) == n;\n", "    const bool wanted = true;\n"),
    ("the owner does not say that it has begun", BEGIN, ""),
    ("the owner looks at the request again before it says so",
     BEGIN + "    const bool wanted = atomic_load(&sc->request) == n;\n",
     "    const bool wanted = atomic_load(&sc->request) == n;\n" + BEGIN),
    ("the reader looks at `begun` before it withdraws", WITHDRAW,
     WITHDRAW.replace("        atomic_store(&sc->request, 0);\n", "", 1)
     + "        atomic_store(&sc->request, 0);\n"),
    ("the request is not withdrawn", "        atomic_store(&sc->request, 0);\n", ""),
    ("a copy begun is not noted", "            sc->owed = n;\n", "            (void)n;\n"),
    ("every timeout is noted, begun or not",
     "        if (atomic_load(&sc->begun) == n)\n", "        if (1)\n"),
    ("a late copy does not make the next read busy",
     "        if (!is_done(sc, sc->owed))\n", "        if (0)\n"),
    ("finished before the copy is made", BEGIN, BEGIN + DONE),
    ("a finished request is served again",
     "    if (n == 0 || n == sc->served)\n", "    if (n == 0)\n"),
    ("no finish for a withdrawn request", DONE, "    if (wanted)\n    {\n    " + DONE + "    }\n"),
    ("a second reader is let in",
     "    if (atomic_exchange_explicit(&sc->reading, 1, memory_order_acquire) != 0)\n",
     "    if (0)\n"),
    ("the reader's place is not given back",
     "    atomic_store_explicit(&sc->reading, 0, memory_order_release);\n", ""),
    ("the reader's place is kept after a refusal",
     "    atomic_store_explicit(&sc->reading, 0, memory_order_release);\n",
     "    if (r == STATE_COPY_OK)\n    {\n"
     "        atomic_store_explicit(&sc->reading, 0, memory_order_release);\n    }\n"),
    ("the finish does not order the buffer (owner)", DONE, DONE.replace("release", "relaxed")),
    ("the finish does not order the buffer (reader)",
     "atomic_load_explicit(&sc->done, memory_order_acquire) == n",
     "atomic_load_explicit(&sc->done, memory_order_relaxed) == n"),
    ("a number of 0 is given out", "        sc->number = 1;", "        (void)0;"),
    ("the wake comes before the request", POST + WAKE, WAKE + POST),
    ("no wake", WAKE, ""),
    ("a sleep before the first look", "    while (!is_done(sc, n))\n",
     "    vTaskDelay(1);\n    while (!is_done(sc, n))\n"),
    ("one tick too many", "xTaskGetTickCount() - from) < wait)", "xTaskGetTickCount() - from) <= wait)"),
    ("the wait compared as a deadline",
     "        if ((TickType_t)(xTaskGetTickCount() - from) < wait)\n",
     "        if (xTaskGetTickCount() < (TickType_t)(from + wait))\n"),
    ("the wait is a busy loop on the clock", "            vTaskDelay(1);\n",
     "            vTaskDelay(0);\n"),
    ("the clock is read with no request",
     "    const uint32_t n = atomic_load(&sc->request);\n",
     "    (void)esp_timer_get_time();\n    const uint32_t n = atomic_load(&sc->request);\n"),
    ("the longest is the last",
     "        if (us > atomic_load_explicit(&sc->longest_us, memory_order_relaxed))\n", "        if (1)\n"),
    ("the time of a copy is not kept",
     "        atomic_store_explicit(&sc->last_us, us, memory_order_relaxed);\n", ""),
    ("true though no copy was made", "    return wanted;\n", "    return true;\n"),
    ("a size of 0 is taken", " || cfg->size == 0)", ")"),
    ("no memory is not reported", "    if (sc == NULL || buf == NULL)\n", "    if (sc == NULL)\n"),
    ("a part of the state is left out", "    memcpy(out, sc->buf, sc->cfg.size);\n",
     "    memcpy(out, sc->buf, sc->cfg.size / 2);\n"),
]


def remove_tree(p):
    def retry(func, path, _exc):
        try:
            os.chmod(path, stat.S_IWRITE)
            func(path)
        except OSError as e:
            print("could not remove %s: %s" % (path, e))
    if os.path.lexists(p):
        shutil.rmtree(p, onexc=retry)
    if os.path.lexists(p):
        print("LEFT BEHIND: %s" % p)


def score(copy, out):
    """('pass' | 'did not build' | 'fail', which binary failed)."""
    p = subprocess.run(["make", "-s", "-C", os.path.join(copy, COMPONENT, "unit"), "OUT=" + out,
                        "all"], capture_output=True, text=True)
    if p.returncode:
        return "did not build", p.stderr[-800:]
    for b in BINS:
        try:
            p = subprocess.run([os.path.join(out, b[0])] + list(b[1:]), capture_output=True,
                               timeout=BOUND_S)
        except subprocess.TimeoutExpired:
            return "fail", "%s, still running after %d s" % (b[0], BOUND_S)
        if p.returncode:
            return "fail", b[0]
    return "pass", ""


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--only", help="comma-separated mutant numbers")
    a = ap.parse_args()
    only = None if not a.only else {int(n) for n in a.only.split(",")}
    with open(os.path.join(ROOT, SRC), encoding="utf-8", newline="") as fh:
        text = fh.read()
    run_dir = os.path.join(ROOT, "scratch", "state_copy-unit-mutants",
                           "%s_%d" % (time.strftime("%Y%m%dT%H%M%S"), os.getpid()))
    copy = os.path.join(run_dir, "copy")
    ok = True
    try:
        shutil.copytree(os.path.join(ROOT, COMPONENT), os.path.join(copy, COMPONENT))
        for i, (name, old, new) in enumerate([("unmutated", "", "")] + MUTANTS):
            i -= 1
            if i >= 0 and only is not None and i not in only:
                continue
            if i >= 0 and text.count(old) != 1:
                print("M%02d %-56s BAD MUTANT: its text occurs %d times" % (i, name, text.count(old)))
                ok = False
                continue
            with open(os.path.join(copy, SRC), "w", encoding="utf-8", newline="") as fh:
                fh.write(text if i < 0 else text.replace(old, new))
            out = os.path.join(run_dir, "bin")
            remove_tree(out)
            verdict, by = score(copy, out)
            if i < 0:
                print("unmutated: %s %s" % (verdict, by), flush=True)
                if verdict != "pass":
                    print("the unmutated build must pass before any mutant means anything")
                    return 2
                continue
            print("M%02d %-56s %s" % (i, name, "killed by " + by if verdict == "fail"
                                      else "SURVIVED (%s) %s" % (verdict, by)), flush=True)
            ok = ok and verdict == "fail"
        print("mutants: %d, %s" % (len(MUTANTS), "all killed" if ok else "NOT ALL KILLED"))
        return 0 if ok else 1
    finally:
        remove_tree(run_dir)


if __name__ == "__main__":
    sys.exit(main())
