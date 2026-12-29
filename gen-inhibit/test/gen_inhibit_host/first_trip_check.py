#!/usr/bin/env python3
"""Judge spec 12.4's row "the first trip's reason" against the SPEC, not a golden.

Spec 7 (added 2026-12-28, user, Q148): "The first trip's reason stays until its latch is
cleared. A later trip must not replace it. The later one is still counted and still raises
its event." The 12.4 row: with an inhibit frame in the transmit buffer, a VCM fault trips;
the controller then reports that frame as failed, or the driver refuses it. The page and the
diag frames keep the VCM fault as the reason, tx_fail goes up by 1 and the event is raised.
After a key-on or a re-arm, the next trip shows its own reason.

This is the core's half: host_runner calls the core directly, and its `verdict` directive
gives an answer its verdict after the trip. The device's worker does not make this order: a
trip gives the answer up as a stand-down (5.2 items 5 and 6), so the core is not told that it
failed. The page, and what the worker does with such an answer, are
../gen_inhibit_spec_shim/first_trip_test.c's.

Four rows: the verdict failed or refused, the latch cleared by a key-on (7.1) or by a re-arm.
Each scenario, by the scenario's own times: armed at 0, the interlock set from 1 s, so live
at 2.5 s (6.2's wake guard); the 0x051 at 4.000 s is answered and that answer held; 0x617 B7
reads 0xCA at 4.005 s (trip 1); the verdict comes at 4.010 s; the latch is cleared at 6 s
(re-arm) or 6.5 s (key-on); the 0x051 at 10.000 s is answered and that answer alone fails.

What must be true:
  R1  the reason in the state, and in every 0x7F8 from the trip to the clear, is the VCM
      fault (diag_abort_reason 2), and the latch stays set (state, 0x7F1 diag_flags bit7)
  R2  tx_fail goes up by 1 at the verdict, and the last 0x7F2 before the clear shows it
  R3  the verdict raises one abort event, with the later trip's own code (1 tx_failed, 13
      tx_not_queued)
  R4  from the clear on, no reason (in the state at once, not only when live again; 0x7F8
      reads 0) until the next trip; then that trip's own code, in the event, the state and
      every 0x7F8
INCONCLUSIVE when the scenario did not make the order: not live, no answer held, no trip 1
before the verdict, or a page that the rule needs did not come.

    make && python3.13 -B first_trip_check.py
    python3.13 -B first_trip_check.py --selftest
    python3.13 -B first_trip_check.py --control <firmware/main of a core before Q148>
    python3.13 -B first_trip_check.py --mutants
--control needs every row to FAIL. --mutants: the implementor's E54 and E55 and the tester's
below, each on a copy of the core; each must make a row not PASS. Exit 0 only when all of it
is as said. Gen-inhibit tester, 2026-12-28.
"""
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.normpath(os.path.join(HERE, "..", "..", "tools", "bench")))
import gate_fix_check as G  # noqa: E402  the background traffic and the control build
import make_scenarios as M  # noqa: E402  the frame helpers only; nothing is written
import gi_diag  # noqa: E402  the diag DBCs, by schema byte
import gi_paths  # noqa: E402

S, MS = M.S, M.MS
VCM_FAULT, TX_FAILED, TX_NOT_QUEUED = 2, 1, 13      # diag_abort_reason (DBC VAL_ 2040)
T_ANSWER, T_TRIP, T_VERDICT = 4 * S, 4 * S + 5 * MS, 4 * S + 10 * MS
T_NEXT, T_END = 10 * S, 13 * S
KEY_OFF, KEY_ON, T_REARM = 6 * S, 6500 * MS, 6 * S
LATCHED = 0x80                                       # 0x7F1 diag_flags bit7

STATE_RE = re.compile(r"^(\d+) STATE mode=(\d+) live=(\d) block=.*? abort=(.*?) latched=(\d) ")
EV_RE = re.compile(r"^(\d+) EV ABORT a=(-?\d+)")
VERDICT_RE = re.compile(r"^(\d+) VERDICT (failed|refused) tx_fail=(\d+)->(\d+)$")


def scenario(refused, clear):
    """(lines, {code: the later trip's, clear: when the latch is cleared})."""
    keys = [(1 * S, T_END, True)] if clear == "rearm" else [
        (1 * S, KEY_OFF, True), (KEY_OFF, KEY_ON, False), (KEY_ON, T_END, True)]
    L = G._bg(1 * S, T_END, 1 * S, lambda t: G.SOC_OK_RAW, 50 * MS) + G._key(keys)
    L += [M.fault(T_TRIP, 0xCA)]
    # each window opens 1 ms early: the runner takes a frame before a directive of the same instant
    L += ["verdict %d %d %d %d" % (T_ANSWER - MS, T_ANSWER + MS, T_VERDICT, refused)]
    L += ["%s %d %d" % ("txfail" if refused else "txdone", T_NEXT - MS, T_NEXT + MS)]
    if clear == "rearm":
        L += ["mode %d 3 500" % T_REARM]
    L += ["end %d" % T_END]
    return M.sorted_directives(L), {"code": TX_NOT_QUEUED if refused else TX_FAILED,
                                    "clear": T_REARM if clear == "rearm" else KEY_ON}


ROWS = tuple(("%s-then-%s" % (v, c), lambda r=(v == "refused"), c=c: scenario(r, c))
             for v in ("failed", "refused") for c in ("keyon", "rearm"))


def parse(lines, schemas=None):
    """What the judge reads: {states: [(t, live, reason text, latched)], aborts: [(t, code)],
    held: [t], verdicts: [(t, before, after)], pages: [(t, id, page)]}."""
    out = {"states": [], "aborts": [], "held": [], "verdicts": []}
    for ln in lines:
        m = STATE_RE.match(ln)
        if m:
            out["states"].append((int(m.group(1)), m.group(3) == "1", m.group(4), m.group(5) == "1"))
        m = EV_RE.match(ln)
        if m:
            out["aborts"].append((int(m.group(1)), int(m.group(2))))
        m = VERDICT_RE.match(ln)
        if m:
            out["verdicts"].append((int(m.group(1)), int(m.group(3)), int(m.group(4))))
        if ln.endswith(" HELD"):
            out["held"].append(int(ln.split()[0]))
    frames = [(int(m.group("t")), int(m.group("id"), 16), m.group("data"))
              for m in (gi_diag.TRACE_RE.match(ln) for ln in lines) if m]
    pages, _dec = gi_diag.decode_pages(frames, schemas, decode_choices=False)
    out["pages"] = [(t, i, pg) for t, i, pg in pages if pg]
    return out


def at(states, t):
    """The state in force at t (a STATE line comes only on a change)."""
    return next((s for s in reversed(states) if s[0] <= t), None)


def values(p, can_id, name, a, b):
    return [int(pg[name]) for t, i, pg in p["pages"] if i == can_id and a <= t < b]


def judge(p, exp):
    code, clear = exp["code"], exp["clear"]
    before = at(p["states"], T_ANSWER)
    if not before or not before[1]:
        return "INCONCLUSIVE", "not live at 4.000 s"
    if p["held"] != [T_ANSWER] or [v[0] for v in p["verdicts"]] != [T_VERDICT]:
        return "INCONCLUSIVE", "held at %s, verdict at %s" % (p["held"], [v[0] for v in p["verdicts"]])
    early = [a for a in p["aborts"] if a[0] < T_VERDICT]
    if early != [(T_TRIP, VCM_FAULT)]:
        return "INCONCLUSIVE", "aborts before the verdict %s, not trip 1 alone" % early
    fault_text = at(p["states"], T_TRIP)[2]
    page8 = values(p, 0x7F8, "diag_abort_reason", T_VERDICT, clear)
    page1 = values(p, 0x7F1, "diag_flags", T_VERDICT, clear)
    page2 = values(p, 0x7F2, "diag_tx_fail", T_VERDICT, clear)
    free8 = values(p, 0x7F8, "diag_abort_reason", clear + MS, T_NEXT)
    next8 = values(p, 0x7F8, "diag_abort_reason", T_NEXT + MS, T_END + S)
    if not (page8 and page1 and page2 and free8 and next8):
        return "INCONCLUSIVE", "a page did not come: %s" % [len(x) for x in (page8, page1, page2, free8, next8)]
    bad = []
    held = [at(p["states"], T_VERDICT)] + [s for s in p["states"] if T_VERDICT <= s[0] < clear]
    if any(s[2] != fault_text for s in held) or set(page8) != {VCM_FAULT}:
        bad.append("R1: after the later trip the state says %r and 0x7F8 %s (want %r, 2)" % (
            held[-1][2], sorted(set(page8)), fault_text))
    if any(not s[3] or s[1] for s in held) or not all(v & LATCHED for v in page1):
        bad.append("R1: the latch did not hold to the clear")
    _t, was, now = p["verdicts"][0]
    if now != was + 1 or page2[-1] != now:
        bad.append("R2: tx_fail %d -> %d, 0x7F2 %d (want up by 1)" % (was, now, page2[-1]))
    late = [a for a in p["aborts"] if T_VERDICT <= a[0] < clear]
    if late != [(T_VERDICT, code)]:
        bad.append("R3: abort events at the verdict %s (want one, %d)" % (late, code))
    again = at(p["states"], T_NEXT - 1)
    kept = [s for s in p["states"] if clear <= s[0] < T_NEXT and not s[3] and s[2] != before[2]]
    if kept:
        bad.append("R4: the latch is cleared at %.3f s and the state still says %r" % (kept[0][0] / 1e6, kept[0][2]))
    if set(free8) != {0} or again[3] or not again[1]:
        bad.append("R4: after the clear 0x7F8 reads %s, latched %d, live %d (want 0, 0, 1)" % (
            sorted(set(free8)), again[3], again[1]))
    last = [a for a in p["aborts"] if a[0] >= clear]
    end = p["states"][-1]
    if last != [(T_NEXT, code)] or set(next8) != {code} or not end[3] or end[2] == fault_text:
        bad.append("R4: the next trip: events %s, 0x7F8 %s, state %r (want %d alone)" % (
            last, sorted(set(next8)), end[2], code))
    if bad:
        return "FAIL", "; ".join(bad)
    return "PASS", ("0x7F8 reads 2 on %d pages after the later trip; tx_fail %d -> %d; one event %d; the next trip "
                    "reads %d" % (len(page8), was, now, code, code))


# ------------------------------------------------------------------- the runs

def run(runner):
    """[(row, verdict, detail)]."""
    out = []
    for name, build in ROWS:
        lines, exp = build()
        r = subprocess.run([runner], input="\n".join(lines) + "\n", capture_output=True, text=True, timeout=300)
        if r.returncode:
            out.append((name, "ERROR", "host_runner rc %d: %s" % (r.returncode, r.stderr.strip()[:200])))
            continue
        try:
            out.append((name,) + judge(parse(r.stdout.splitlines()), exp))
        except gi_diag.DiagError as e:
            out.append((name, "ERROR", "diag decode: %s" % e))
    return out


CLEAR_KEYON = "    inh->abort_latched = false;\n    inh->abort_reason  = GI_ABORT_NONE;\n    inh->disabled      = false;"
FAIL_LATE = "    ic->tx_fail++;\n    gi_ev_add(ev, t_done, GI_EV_TX_FAIL,"
FAIL_QUEUE = "    ic->tx_fail++;\n    gi_ev_add(ev, t_tx, GI_EV_TX_FAIL,"
IMPL = ("E54_last_trip_wins", "E55_later_trip_no_event")
# The tester's, against d4f205fd's core: (file, edits), as product_mutants.py's.
TESTER_MUT = {
    # a key-on, or a re-arm, takes the latch and leaves the reason (R4)
    "F1_keyon_keeps_reason": ("firmware/main/gi_inhibit.c", [(
        CLEAR_KEYON, "    inh->abort_latched = false;\n    inh->disabled      = false;")]),
    "F2_rearm_keeps_reason": ("firmware/main/gi_inhibit.c", [(
        "    inh->arm_block    = GI_BLOCK_GATE_NOT_EVALUATED;\n    inh->abort_reason = GI_ABORT_NONE;\n",
        "    inh->arm_block    = GI_BLOCK_GATE_NOT_EVALUATED;\n")]),
    # the first reason of all stays for ever: a clear does not let the next one in (R4)
    "F3_first_reason_for_ever": ("firmware/main/gi_inhibit.c", [(
        "    if (!inh->abort_latched)\n    {\n        inh->abort_reason = why;\n",
        "    static gi_abort_t first;\n    if (!first) first = why;\n    {\n        inh->abort_reason = first;\n")]),
    # a failed transmit not counted, as failed and as refused (R2)
    "F4_failed_not_counted": ("firmware/main/gi_intercept.c", [(
        FAIL_LATE, FAIL_LATE.replace("    ic->tx_fail++;\n", ""))]),
    "F5_refused_not_counted": ("firmware/main/gi_intercept.c", [(
        FAIL_QUEUE, FAIL_QUEUE.replace("    ic->tx_fail++;\n", ""))]),
    # the later trip lets the latch go (R1)
    "F6_later_trip_unlatches": ("firmware/main/gi_inhibit.c", [(
        "    inh->abort_latched = true;\n    inh->arm_block     = GI_BLOCK_ABORTED;",
        "    inh->abort_latched = !inh->abort_latched;\n    inh->arm_block     = GI_BLOCK_ABORTED;")]),
    # the page gives the reason only while there is no later failure: 0x7F8 alone (R1)
    "F7_page_reason_tx_failed": ("firmware/main/gen_inhibit_core.c", [(
        "WICAN_Diag_Status2, diag_abort_reason, st->inh.abort_reason,",
        "WICAN_Diag_Status2, diag_abort_reason, (gi_abort_t)(st->inh.abort_latched && st->ic.tx_fail ? "
        "GI_ABORT_TX_FAILED : st->inh.abort_reason),")]),
}


def impl_mutants():
    """The implementor's E54 and E55, read as product_mutants.py reads its table."""
    import importlib.util
    p = os.path.join(os.path.dirname(HERE), "gen_inhibit_spec_shim", "product_mutants.py")
    spec = importlib.util.spec_from_file_location("product_mutants", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    table, _skipped = mod.t_mutants(prefix="E")
    gone = [k for k in IMPL if k not in table]
    if gone:
        raise SystemExit("not in the implementor's table: %s" % ", ".join(gone))
    return {k: table[k] for k in IMPL}


def mutants():
    core = os.path.normpath(os.path.join(HERE, "..", "..", "firmware", "main"))
    muts = dict(impl_mutants(), **TESTER_MUT)
    base = gi_paths.scratch("first_trip_mutants", start=__file__)
    caught = errors = 0

    def rows_of(coredir):
        runner = G.build_control(coredir)
        try:
            return run(runner)
        finally:
            os.remove(runner)
    try:
        got = rows_of(core)
        ok = all(v == "PASS" for _n, v, _d in got)
        print("%s control: %s" % ("ok      " if ok else "ERROR   ", ", ".join("%s %s" % x[:2] for x in got)))
        if not ok:
            return 1
        for name in sorted(muts):
            f, edits = muts[name]
            d = os.path.join(base, name)
            shutil.copytree(core, d)
            p = os.path.join(d, os.path.basename(f))
            with open(p, encoding="utf-8", newline="") as fh:
                src = fh.read()
            wrong = [src.count(old) for old, _n in edits if src.count(old) != 1]
            if wrong:
                print("ERROR    %s: an edit matched %d times" % (name, wrong[0]))
                errors += 1
                continue
            for old, new in edits:
                src = src.replace(old, new)
            with open(p, "w", encoding="utf-8", newline="") as fh:
                fh.write(src)
            hits = [(n, det) for n, v, det in rows_of(d) if v == "FAIL"]
            caught += bool(hits)
            print("%s %s  (%s)" % ("CAUGHT  " if hits else "SURVIVED", name,
                                   "%s; %s" % (", ".join(n for n, _d in hits), hits[0][1][:150]) if hits else "no row FAILs"))
    finally:
        gi_paths.remove_tree(base)
    print("\n%d of %d caught by a row, %d errors" % (caught, len(muts), errors))
    return 0 if caught == len(muts) and not errors else 1


# ---------------------------------------------------------------- the selftest

def selftest():
    """The judge on made-up observations: the right one passes, each wrong one fails, and one
    that did not make the order is INCONCLUSIVE."""
    fails = 0
    exp = {"code": TX_FAILED, "clear": T_REARM}

    def good():
        pages = [(t, i, pg) for t, i, pg in (
            (5 * S, 0x7F8, {"diag_abort_reason": 2}), (5 * S, 0x7F1, {"diag_flags": 0x80}),
            (5 * S, 0x7F2, {"diag_tx_fail": 1}), (8 * S, 0x7F8, {"diag_abort_reason": 0}),
            (11 * S, 0x7F8, {"diag_abort_reason": 1}))]
        return {"states": [(2500 * MS, True, "", False), (T_TRIP, False, "VCM", True), (T_REARM, True, "", False),
                           (T_NEXT, False, "TX", True)],
                "aborts": [(T_TRIP, 2), (T_VERDICT, 1), (T_NEXT, 1)], "held": [T_ANSWER],
                "verdicts": [(T_VERDICT, 0, 1)], "pages": pages}

    def chk(name, want, change=None, rule=""):
        nonlocal fails
        p = good()
        if change:
            change(p)
        got = judge(p, exp)
        ok = got[0] == want and rule in got[1]
        fails += not ok
        print("%s %-52s %s (%s)" % ("ok  " if ok else "FAIL", name, got[0], got[1][:90]))

    def page(n, field, v):
        return lambda p: p["pages"][n][2].__setitem__(field, v)

    chk("right", "PASS")
    chk("0x7F8 gives the later reason", "FAIL", page(0, "diag_abort_reason", 1), "R1")
    chk("the state gives the later reason", "FAIL",
        lambda p: p["states"].insert(2, (T_VERDICT, False, "TX", True)), "R1")
    chk("0x7F1 without the latch bit", "FAIL", page(1, "diag_flags", 0), "R1")
    chk("the latch gone in the state", "FAIL", lambda p: p["states"].insert(2, (5 * S, False, "VCM", False)), "R1")
    chk("tx_fail not counted", "FAIL", lambda p: p.update(verdicts=[(T_VERDICT, 0, 0)]), "R2")
    chk("tx_fail up by 2", "FAIL", lambda p: p.update(verdicts=[(T_VERDICT, 0, 2)]), "R2")
    chk("0x7F2 does not show it", "FAIL", page(2, "diag_tx_fail", 0), "R2")
    chk("no event for the later trip", "FAIL", lambda p: p["aborts"].pop(1), "R3")
    chk("its event carries the first code", "FAIL", lambda p: p["aborts"].__setitem__(1, (T_VERDICT, 2)), "R3")
    chk("two events", "FAIL", lambda p: p["aborts"].insert(1, (T_VERDICT, 1)), "R3")
    chk("the reason stays past the clear", "FAIL", page(3, "diag_abort_reason", 2), "R4")
    chk("the reason goes only when live again", "FAIL",
        lambda p: p["states"].insert(2, (T_REARM, False, "VCM", False)), "R4")
    chk("the latch stays past the clear", "FAIL", lambda p: p["states"].pop(2), "R4")
    chk("the next trip shows the old reason", "FAIL", page(4, "diag_abort_reason", 2), "R4")
    chk("no next trip", "FAIL", lambda p: p["aborts"].pop(), "R4")
    chk("not live at the answer", "INCONCLUSIVE", lambda p: p["states"].pop(0))
    chk("no answer held", "INCONCLUSIVE", lambda p: p.update(held=[]))
    chk("no trip before the verdict", "INCONCLUSIVE", lambda p: p["aborts"].pop(0))
    chk("another trip before it", "INCONCLUSIVE", lambda p: p["aborts"].__setitem__(0, (T_TRIP, 9)))
    chk("no 0x7F8 before the clear", "INCONCLUSIVE", lambda p: p["pages"].pop(0))
    print("selftest: %s" % ("FAIL, %d" % fails if fails else "PASS"))
    return 1 if fails else 0


def main():
    if "--selftest" in sys.argv:
        return selftest()
    if "--mutants" in sys.argv:
        return mutants()
    runner, want = os.path.join(HERE, "host_runner"), "PASS"
    if "--control" in sys.argv:
        runner, want = G.build_control(sys.argv[sys.argv.index("--control") + 1]), "FAIL"
        print("# control: %s, every row must FAIL" % runner)
    try:
        got = run(runner)
    finally:
        if want == "FAIL":
            os.remove(runner)
    for name, verdict, detail in got:
        print("[%-12s] 7 %-20s %s" % (verdict, name, detail))
    return 0 if all(v == want for _n, v, _d in got) else 1


if __name__ == "__main__":
    sys.exit(main())
