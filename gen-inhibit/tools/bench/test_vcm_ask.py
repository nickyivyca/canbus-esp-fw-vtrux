#!/usr/bin/env python3
"""Every tool that asks "does the VCM ask for the engine?" gives the same answer whether the
DBC gives gen_rpm_ref an offset of -32768 or of -32767.

    python3.13 -B gen-inhibit/tools/bench/test_vcm_ask.py
    python3.13 -B gen-inhibit/tools/bench/test_vcm_ask.py --mutants

Gen-inhibit tester, 2026-12-28 (user, Q129 and Q130; the gen-inhibit reviewer's job). Spec 7
condition 6 names the raw value: the VCM does not ask below raw 0x8000. The DBC's offset
moves from -32768 to -32767, which moves the scaled value by one and must move no verdict.

Two copies of vtrux-powertrain-experimental.dbc are made from the pinned one, one with each
offset, each in a stand-in reverse-it folder beside a copy of epri-pt-bus.dbc. Each user
runs on both, on frames at the boundary itself (raw 0x7FFF against raw 0x8000):
vcm_ask.py; arm_rulings.py's gate on the wire; autoarm_boot_to_live.py's gate windows;
keyon_replay_prep.py's first request; interlock_judge.py's decode (raw already);
../../test/gen_inhibit_spec_shim/run_spec_shim.py's payload check; and
../../test/gen_inhibit_host/test_signals.py, the C's extractor against the DBC (it builds
extract_probe). The first checks show that the two copies do differ, and that the old test,
">= 0 rpm", does change its answer between them.

--mutants: one edit in one of those files, made as it is loaded (no file changes). This test
must fail on it by a check; a crash is not a kill.
"""
import argparse
import contextlib
import io
import os
import re
import shutil
import subprocess
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
GI = os.path.dirname(os.path.dirname(HERE))
SPEC_SHIM = os.path.join(GI, "test", "gen_inhibit_spec_shim")
HOST = os.path.join(GI, "test", "gen_inhibit_host")
sys.path[:0] = [HERE, SPEC_SHIM, HOST]
import gi_paths  # noqa: E402

PTX, PT = "vtrux-powertrain-experimental.dbc", "epri-pt-bus.dbc"
OFFSETS = (-32768, -32767)
OFF, ASK = 0x7FFF, 0x8000               # the VCM's 0 rpm, and the first count that asks
SIG = re.compile(r"(SG_ gen_rpm_ref : 24\|16@1\+ \(1,)(-?\d+)(\))")

MUTANTS = [
    ("vcm_ask.py", "the count is scaled", "decode_choices=False, scaling=False)[", "decode_choices=False)["),
    ("vcm_ask.py", "asks above 0x8000 only", "return raw >= ASKS_FROM_RAW", "return raw > ASKS_FROM_RAW"),
    ("vcm_ask.py", "asks at 0x7FFF", "ASKS_FROM_RAW = 0x8000 ", "ASKS_FROM_RAW = 0x7FFF "),
    ("vcm_ask.py", "the encoder scales", "                             scaling=False, strict=False)",
     "                             strict=False)"),
    ("arm_rulings.py", "the gate reads the scaled value",
     'not vcm_ask.asks_by_speed(last[0x051][1].get("gen_rpm_ref_raw", vcm_ask.ASKS_FROM_RAW))',
     'last[0x051][1].get("gen_rpm_ref", 0) < 0'),
    ("autoarm_boot_to_live.py", "the windows read the scaled value",
     "vcm_ask.asks_by_speed(vcm_ask.rpm_ref_raw(pt_db, d))", 'm["gen_rpm_ref"] >= 0'),
    ("keyon_replay_prep.py", "the first request reads the scaled value",
     "vcm_ask.asks_by_speed(vcm_ask.rpm_ref_raw(pt, data))",
     'pt.decode_message(0x051, bytes(data), decode_choices=False)["gen_rpm_ref"] >= 0'),
    ("interlock_judge.py", "the decode is scaled",
     "bytes.fromhex(hexs), scaling=False,", "bytes.fromhex(hexs), scaling=True,"),
    ("run_spec_shim.py", "the payload check reads the scaled value",
     'dec(ex, 0x051, "VCM", scaling=False).get("gen_rpm_ref", 0x8000) < 0x8000',
     'dec(ex, 0x051, "VCM").get("gen_rpm_ref", 0) < 0'),
    ("test_signals.py", "the C against the scaled value", "v = raw[sn] - RAW_FROM[sn]", "pass"),
    ("test_signals.py", "the raw count one off", 'RAW_FROM = {"gen_rpm_ref": 0x8000}',
     'RAW_FROM = {"gen_rpm_ref": 0x7FFF}'),
]
USERS = [("vcm_ask", HERE), ("interlock_judge", HERE), ("arm_rulings", HERE), ("autoarm_boot_to_live", HERE),
         ("keyon_replay_prep", HERE), ("run_spec_shim", SPEC_SHIM), ("test_signals", HOST)]
results = []


def check(name, ok, detail=""):
    if callable(ok):
        try:
            ok = ok()
        except Exception as e:              # noqa: BLE001  a check that cannot run has failed
            ok, detail = False, "%s: %s" % (type(e).__name__, e)
    results.append(bool(ok))
    print("  %-4s %s%s" % ("ok" if ok else "FAIL", name, "" if ok else "  <- %s" % (detail,)), flush=True)


def load_users(mutant=None):
    """The users' modules, each loaded from its own path, one of them with the edit."""
    mods = {}
    for name, folder in USERS:
        path = os.path.join(folder, name + ".py")
        with open(path, encoding="utf-8") as f:
            src = f.read()
        if mutant and mutant[0] == name + ".py":
            if src.count(mutant[2]) != 1:
                raise SystemExit("EDIT DOES NOT APPLY: %d places" % src.count(mutant[2]))
            src = src.replace(mutant[2], mutant[3])
        m = types.ModuleType(name)
        m.__file__ = path
        sys.modules[name] = m
        exec(compile(src, path, "exec"), m.__dict__)
        mods[name] = m
    return types.SimpleNamespace(**mods)


def make_root(base, offset):
    """A stand-in reverse-it folder whose PTX gives gen_rpm_ref this offset."""
    root = os.path.join(base, "offset%d" % offset)
    folder = os.path.join(root, "projects", "vtrux")
    os.makedirs(folder)
    os.makedirs(os.path.join(root, "canre"))          # project_dir.py knows the root by it
    shutil.copy(gi_paths.vehicle_dbc(PT), folder)
    with open(gi_paths.vehicle_dbc(PTX), encoding="utf-8", newline="") as f:
        text = f.read()
    text, n = SIG.subn(lambda m: "%s%d%s" % (m.group(1), offset, m.group(3)), text)
    if n != 1:
        raise SystemExit("test_vcm_ask: gen_rpm_ref's line found %d times in %s" % (n, PTX))
    with open(os.path.join(folder, PTX), "w", encoding="utf-8", newline="") as f:
        f.write(text)
    return root


def frame(raw, torque=0):
    """An 0x051 built by hand, so that no DBC and no user is trusted for it."""
    tq = 0x8000 + torque
    return bytes((0x08, tq & 0xFF, tq >> 8, raw & 0xFF, raw >> 8, 0))


def gate_wire(raw):
    """Three seconds in which every other gate condition holds on the wire."""
    out = []
    for k in range(300):
        t = k * 0.01
        out.append((t, 0x051, frame(raw).hex()))
        if k % 5 == 0:
            out += [(t + 0.001, 0x440, bytes((11 << 2, 0, 0, 0, 0, 0, 0, 0)).hex()), (t + 0.002, 0x411, "4e20000000000000"),
                    (t + 0.003, 0x639, "0000000000002000"), (t + 0.004, 0x617, "00000000000000c8")]
    return out


def on_offset(U, root, offset):
    import cantools
    folder = os.path.join(root, "projects", "vtrux")
    pt = cantools.database.load_file(os.path.join(folder, PTX), strict=False)
    ep = cantools.database.load_file(os.path.join(folder, PT), strict=False)
    n = "offset %d: " % offset
    scaled = [pt.decode_message(0x051, frame(r), decode_choices=False)["gen_rpm_ref"] for r in (OFF, ASK)]
    check(n + "raw 0x7FFF and 0x8000 read %d and %d rpm in this copy" % (offset + OFF, offset + ASK),
          scaled == [offset + OFF, offset + ASK], scaled)
    V = U.vcm_ask
    check(n + "vcm_ask: raw 0x7FFF does not ask, 0x8000 does",
          lambda: [V.asks_by_speed(V.rpm_ref_raw(pt, frame(r))) for r in (0, OFF, ASK, 0xFFFF)] == [False, False, True, True])
    check(n + "vcm_ask: encode gives the hand-made B1 to B4 (the DBC has no signal in B0 and B5)",
          lambda: [V.encode(pt)[1:5], V.encode(pt, ASK, 50)[1:5], V.encode(pt, OFF, -50)[1:5]]
          == [frame(OFF)[1:5], frame(ASK, 50)[1:5], frame(OFF, -50)[1:5]])

    J = U.interlock_judge
    J.DBC_DIR = folder
    J._DB.clear()
    check(n + "interlock_judge: decode gives the raw counts",
          lambda: [int(J.decode(J.PTX, 0x051, frame(r).hex())["gen_rpm_ref"]) for r in (OFF, ASK)] == [OFF, ASK])

    def held(raw):
        sp = U.arm_rulings.gate_spans(gate_wire(raw), 1.0, 2.9, U.arm_rulings.decoder())
        return round(max([b - a for a, b in sp] or [-1]), 1)
    check(n + "arm_rulings: the gate holds on the wire at raw 0x7FFF", lambda: held(OFF) == 1.9)
    check(n + "arm_rulings: it never holds at raw 0x8000", lambda: held(ASK) == -1)

    def windows(*raws):
        fr = [(float(k), 0x051, frame(r), False) for k, r in enumerate(raws)]
        return U.autoarm_boot_to_live.gate_closed_windows(fr, pt, ep, contactors=False)
    check(n + "autoarm_boot_to_live: closed at the 0x051 with raw 0x8000 only, the first request",
          lambda: windows(OFF, OFF, ASK, OFF) == ([(2.0, 2.0)], 2))
    check(n + "autoarm_boot_to_live: no window and no request at raw 0x7FFF",
          lambda: windows(OFF, OFF, OFF) == ([], None))

    first = lambda *raws: U.keyon_replay_prep.first_request(       # noqa: E731
        [(float(k), 0x051, frame(r)) for k, r in enumerate(raws)], pt)
    check(n + "keyon_replay_prep: the first request is the 0x051 with raw 0x8000",
          lambda: first(OFF, OFF, ASK) == 2.0 and first(OFF, OFF) is None)

    def payloads():
        lines = []
        ok = U.run_spec_shim.check_payloads(folder, lines)
        if not ok:
            raise AssertionError([x for x in lines if x.startswith("FAIL")])
        return ok
    check(n + "run_spec_shim: the payload check passes", payloads)

    def signals():
        out, argv = io.StringIO(), sys.argv
        sys.argv = ["test_signals.py", "--project-dir", root]
        try:
            with contextlib.redirect_stdout(out):
                rc = U.test_signals.main()
        finally:
            sys.argv = argv
        t = out.getvalue()
        if rc != 0 or "[ok    ] cmd" not in t or "SKIP" in t:
            raise AssertionError(t[:400])
        return True
    check(n + "test_signals: the C's extractors agree with this DBC", signals)
    return [s >= 0 for s in scaled]


def run_checks(mutant=None):
    r = subprocess.run(["make", "-s", "-C", HOST, "extract_probe"], capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit("test_vcm_ask: extract_probe does not build: %s" % r.stderr[-300:])
    U = load_users(mutant)
    base = gi_paths.scratch("test_vcm_ask")
    old_rule = [on_offset(U, make_root(base, o), o) for o in OFFSETS]
    check("the old test, >= 0 rpm, does depend on the offset at raw 0x7FFF: no under -32768, yes under -32767",
          old_rule == [[False, True], [True, True]], old_rule)
    bad = results.count(False)
    print("\n%s, %d ok, %d FAIL" % ("FAIL" if bad else "PASS", len(results) - bad, bad))
    return 1 if bad else 0


def mutants():
    bad = 0
    for i in range(len(MUTANTS) + 1):
        r = subprocess.run([sys.executable, "-B", os.path.abspath(__file__), "--mutant", str(i)],
                           capture_output=True, text=True, timeout=300)
        fails = [ln.strip()[5:] for ln in r.stdout.splitlines() if ln.startswith("  FAIL")]
        ended = re.search(r"^(PASS|FAIL), \d+ ok", r.stdout, re.M)
        if i == 0:
            word = "PASS" if r.returncode == 0 and ended else "ERROR"
            print("%-8s m0 the control: no edit" % word, flush=True)
            if word != "PASS":
                print(r.stdout[-600:], r.stderr[-600:])
                return 1
            continue
        word = "KILLED" if fails and ended else "ERROR" if not ended else "SURVIVED"
        bad += word != "KILLED"
        print("%-8s m%d %s: %s  <- %d: %s" % (word, i, MUTANTS[i - 1][0], MUTANTS[i - 1][1], len(fails),
                                             fails[0][:110] if fails else r.stderr.strip()[-200:]), flush=True)
    print("\n%d of %d killed by a check; the control passes" % (len(MUTANTS) - bad, len(MUTANTS)))
    return 1 if bad else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mutants", action="store_true")
    ap.add_argument("--mutant", type=int, default=0, help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.mutants:
        return mutants()
    return run_checks(MUTANTS[a.mutant - 1] if a.mutant else None)


if __name__ == "__main__":
    sys.exit(main())
