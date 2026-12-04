"""Harness test for bench_link_check's phases 2 and 3 (gen-inhibit tester, 2026-12-04).

From 2026-12-04 (the gen-inhibit reviewer's batch of 2026-12-03, group (b) item 9,
ruling (b): only the link check is shared) directional_test runs shared/bench's
vtrux_bench.link_check.link_check and reports its result. This shows, on stand-in buses
joined by a stand-in wire, with the real pinned link_check:
  1. shared_link_check() is link_check from the folder gi_core_pin checks;
  2. a clean link: every frame sent arrives, on ids base_id..base_id+7, and the phase
     PASSes with the counts;
  3. a frame lost on the wire: the phase FAILs, with one missing;
  4. a frame changed on the wire: the phase FAILs, and the changed frame is printed as
     unexpected;
  5. a send that raises at frame 3: the phase FAILs with the send error, 3 sent;
  6. count is passed through (20 frames sent when asked for 20).
--can-fail runs the same on mutants of bench_link_check.py and passes only if the
unchanged copy passes and every mutant fails.

  python3.13 -B gen-inhibit/tools/bench/test_bench_link_check.py [--can-fail]
"""
import contextlib
import io
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gi_core_pin                                              # noqa: E402


class Wire:
    """tx.send puts the frame (maybe changed, maybe lost) in rx's queue."""
    def __init__(self, lose=None, change=None, fail_at=None):
        self.q, self.ids, self.n = [], [], 0
        self.lose, self.change, self.fail_at = lose, change, fail_at
        wire = self

        class Tx:
            def send(self, msg, timeout=None):
                if wire.fail_at is not None and wire.n == wire.fail_at:
                    raise OSError("stand-in send failure")
                i = wire.n
                wire.n += 1
                wire.ids.append(msg.arbitration_id)
                if i == wire.lose:
                    return
                if i == wire.change:
                    msg.data = bytearray(b"\x00" * 8)
                msg.is_error_frame = False
                wire.q.append(msg)

        class Rx:
            def recv(self, timeout=None):
                return wire.q.pop(0) if wire.q else None
        self.tx, self.rx = Tx(), Rx()


def run_case(mod, wire, label, base_id, count=50):
    """-> (result, printed text, FAILURES added)."""
    del mod.FAILURES[:]
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        r = mod.directional_test(wire.tx, wire.rx, label, base_id, count=count)
    return r, out.getvalue(), list(mod.FAILURES)


def check_all(mod):
    fails = []

    def chk(name, ok, detail=""):
        print("  %-4s %s%s" % ("ok" if ok else "FAIL", name, (" -- %r" % (detail,)) if detail else ""))
        if not ok:
            fails.append(name)
    lc = mod.shared_link_check()
    folder = gi_core_pin.check()["folder"]
    src = sys.modules[lc.__module__].__file__
    chk("1. shared_link_check() is vtrux_bench.link_check.link_check of the checked pin",
        lc.__name__ == "link_check" and lc.__module__ == "vtrux_bench.link_check"
        and os.path.realpath(src).startswith(os.path.realpath(folder) + os.sep), src)
    w = Wire()
    r, text, failed = run_case(mod, w, "p->k", 0x200)
    chk("2. a clean link PASSes with its counts, on ids base_id..base_id+7",
        text.startswith("[PASS] p->k: sent 50, received 50, unmatched 0, missing 0, error frames 0")
        and not failed and sorted(set(w.ids)) == list(range(0x200, 0x208)), text)
    r, text, failed = run_case(mod, Wire(lose=7), "p->k", 0x100)
    chk("3. a frame lost: the phase FAILs, one missing",
        text.startswith("[FAIL] p->k: sent 50, received 49, unmatched 0, missing 1")
        and failed == ["p->k"], text)
    r, text, failed = run_case(mod, Wire(change=4), "k->p", 0x100)
    chk("4. a frame changed: the phase FAILs and prints it as unexpected",
        text.startswith("[FAIL] k->p: sent 50, received 50, unmatched 1, missing 1")
        and "      unexpected: id=0x104 data=0000000000000000" in text and failed == ["k->p"], text)
    r, text, failed = run_case(mod, Wire(fail_at=3), "k->p", 0x100)
    chk("5. a send that raises: the phase FAILs with the send error",
        text.startswith("[FAIL] k->p: send failed at frame 3: OSError: stand-in send failure (3 sent)")
        and failed == ["k->p"], text)
    w = Wire()
    r, text, failed = run_case(mod, w, "p->k", 0x100, count=20)
    chk("6. count passed through", w.n == 20 and text.startswith("[PASS] p->k: sent 20, received 20"), text)
    return fails


MUTANTS = [   # (name, old, new): bench_link_check.py text edits
    ("the verdict always PASS", 'report(label, r["ok"], "sent', 'report(label, True, "sent'),
    ("base_id not passed", "count=count, base_id=base_id, can_mod=can)", "count=count, can_mod=can)"),
    ("count not passed", "count=count, base_id=base_id, can_mod=can)", "base_id=base_id, can_mod=can)"),
    ("unexpected frames not printed", 'print("      unexpected: id=0x%03X data=%s" % (arb, hexdata))', "pass"),
    ("a send error reported as counts", '    if r["send_error"]:\n', '    if False:\n'),
    ("missing not reported", ', missing %d, error frames %d"\n           % (r["sent"], r["received"], len(r["unmatched"]), r["missing"],',
     ', missing %d, error frames %d"\n           % (r["sent"], r["received"], len(r["unmatched"]), 0,'),
]


def load(text):
    m = types.ModuleType("bench_link_check_mut")
    m.__file__ = os.path.join(HERE, "bench_link_check.py")
    exec(compile(text, m.__file__, "exec"), m.__dict__)
    return m


def can_fail():
    src = open(os.path.join(HERE, "bench_link_check.py"), encoding="utf-8").read()
    print("control: the unchanged bench_link_check.py")
    control = check_all(load(src))
    killed = errors = 0
    for name, old, new in MUTANTS:
        if src.count(old) != 1:
            print("NOT APPLIED  %s: matched %d times" % (name, src.count(old)))
            errors += 1
            continue
        print("mutant: %s" % name)
        try:
            dead = bool(check_all(load(src.replace(old, new))))
        except Exception as e:
            print("  CRASHED %r (not a kill)" % (e,))
            dead = False
        killed += dead
        print("  -> %s" % ("KILLED" if dead else "SURVIVED"))
    print("\ncontrol %s; %d of %d killed, %d not applied"
          % ("passes" if not control else "FAILS %s" % control, killed, len(MUTANTS), errors))
    return 0 if not control and killed == len(MUTANTS) and not errors else 1


def main():
    if sys.argv[1:] == ["--can-fail"]:
        return can_fail()
    if sys.argv[1:]:
        print("usage: test_bench_link_check.py [--can-fail]", file=sys.stderr)
        return 2
    import bench_link_check as BLC
    fails = check_all(BLC)
    print("%s" % ("PASS" if not fails else "FAIL: %s" % fails))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
