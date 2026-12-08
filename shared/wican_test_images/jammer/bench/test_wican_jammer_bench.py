"""wican_jammer_bench.py's tests, no hardware: its judges, and each check's
whole run on a stand-in bench (console, witness, supply, esptool, flash)
under a stand-in clock, so a 30 s train takes no time.

    python3.13 -B test_wican_jammer_bench.py            the tests
    python3.13 -B test_wican_jammer_bench.py --mutants  the can-fail: each
        mutant (one judge or step broken in the source, loaded in memory)
        must make a test fail

Exit 0: every test passes (with --mutants: every mutant caught).
"""

import json
import os
import shutil
import stat
import sys
import traceback
import types

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "wican_jammer_bench.py")
# <worktree>/scratch/wican-jammer-bench-tests/<pid>/, removed at the end
SCRATCH = os.path.normpath(os.path.join(HERE, "..", "..", "..", "..", "scratch",
                                        "wican-jammer-bench-tests"))
ELF = "ab" * 32


def remove(path):
    """Removes a test folder, clearing a read-only flag and retrying; one it
    cannot remove is printed with the reason (never ignored)."""
    def again(func, p, _exc):
        os.chmod(p, stat.S_IWRITE)
        func(p)
    try:
        shutil.rmtree(path, onerror=again)
    except OSError as e:
        print("could not remove %s: %s" % (path, e))


def load(source=None, name="wjb"):
    src = source if source is not None else open(SRC).read()
    m = types.ModuleType(name)
    m.__file__ = SRC
    exec(compile(src, SRC, "exec"), m.__dict__)
    return m


# ---------------------------------------------------------------- stand-ins

class Clock:
    def __init__(self):
        self.now = 1000.0

    def time(self):
        return self.now

    def monotonic(self):
        return self.now

    def sleep(self, s):
        self.now += max(0.0, s)

    def strftime(self, fmt, *a):
        return "T"


class FakeWitness:
    def __init__(self, sc):
        self.sc, self.errs, self.frames, self.finished = sc, [], [], False

    def err_times(self):
        if self.sc.get("dead"):
            raise self.sc["mod"].witness.Dead("stand-in dead")
        return sorted(self.errs)

    def summary(self):
        return {"errors": len(self.errs), "frames": len(self.frames)}

    def finish(self):
        self.finished = True


class FakeConsole:
    def __init__(self, bench):
        self.b, self.all, self.sent = bench, [], []
        # poweron_late_console: the console opens after the power-on boot's
        # banner, as on the bench (trial_wjam_32923be1)
        if bench.boot_at is not None and not (
                bench.boot_kind == "power-on" and bench.sc.get("poweron_late_console")):
            self.boot_lines(bench.boot_at + 0.3, bench.boot_kind)

    @property
    def lines(self):
        return [(t, ln) for t, ln in self.all if t <= self.b.clock.now]

    def add(self, t, ln):
        self.all.append((t, ln))
        self.all.sort(key=lambda x: x[0])

    def boot_lines(self, t, kind):
        sc, var = self.b.sc, self.b.variant
        uptime = sc.get("uptime_us", 290000) if kind != "id" else int((t - self.b.boot_at) * 1e6)
        if kind == "id":         # ID prints the running boot's banner
            kind = self.b.boot_kind
        reason = {"power-on": "1"}.get(kind, sc.get("reset_reason_usb", "21"))
        if kind == "power-on":
            reason = sc.get("reset_reason_poweron", "1")
        if sc.get("no_banner"):
            return
        stops = {"jammer": "a+b", "stop_a_only": "a_only(b at deadline+2000ms)",
                 "stop_b_only": "b_only"}[var]
        proj = self.b.mod.PROJECT[var]
        self.add(t, "JAMMER %s -- TEST EQUIPMENT, NOT FOR VEHICLE" % proj)
        elf = sc.get("banner_elf", ELF)
        if self.b.opens > sc.get("elf_after", 99):
            elf = "ef" * 32
        self.add(t, "JAMMER build version=x elf=%s idf=v5.4.2" % elf)
        self.add(t, "JAMMER board=wican_v3/OBD tx=GPIO0(CAN port 0) twai=never_started "
                    "transceiver=%s stops=%s reset_reason=%s uptime_us=%d"
                 % (sc.get("transceiver", "normal"), stops, reason, uptime))

    def send(self, text):
        t = self.b.clock.now
        self.sent.append((t, text))
        self.b.calls.append(("send", text.split()[0]))
        sc, w = self.b.sc, self.b.wit
        words = text.split()
        if words[0] == "ID":
            # id_ignore: that many IDs get no reply first (the C3 still in
            # its ROM or bootloader)
            if sc.get("id_ignore", 0) > 0:
                sc["id_ignore"] -= 1
            elif not sc.get("no_id"):
                self.boot_lines(t + 0.01, "id")
        elif words[0] == "TRAIN":
            ms = int(words[3])
            eff = min(ms, 30000)
            if ms > 30000 and not sc.get("no_capped"):
                self.add(t + 0.001, "JAMMER CAPPED ms %d -> 30000" % ms)
            self.add(t + 0.002, "JAMMER ACK TRAIN w_us=20 p_us=5000 ms=%d t0_us=1"
                     % sc.get("ack_ms", eff))
            stop = t + eff / 1000.0 + sc.get("stop_offset", -0.01)
            k = t + 0.003
            while k <= stop:
                w.errs.append(k)
                k += 0.005
            for x in sc.get("extra_errs", []):
                w.errs.append(t + eff / 1000.0 + x)
            if not sc.get("no_done"):
                end, by = sc.get("done", self.b.default_done)
                self.add(t + eff / 1000.0 + 0.001, "JAMMER DONE TRAIN end=%s stop_by=%s "
                         "pulses=600 chunks=15 elapsed_us=%d over_deadline_us=0"
                         % (end, by, eff * 1000))
        elif words[0] == "PULSES":
            if not sc.get("deaf_closing"):
                w.errs.append(t + 0.001)
            self.add(t + 0.02, "JAMMER DONE PULSES end=complete stop_by=none pulses=1")
        elif words[0] == "STOP":
            self.add(t + 0.001, "JAMMER ACK STOP busy=1")
        return t

    def wait(self, pred, timeout, since=0):
        end = self.b.clock.now + timeout
        for t, _ in list(self.all):
            if t > end:
                break
            if t >= self.b.clock.now:
                vis = [x for x in self.all if x[0] <= t]
                got = pred(vis[since:])
                if got:
                    self.b.clock.now = t
                    return got
        got = pred(self.lines[since:])
        if got:
            return got
        self.b.clock.now = end
        return pred(self.lines[since:])

    def close(self):
        pass


class FakeBench:
    def __init__(self, mod, sc, variant):
        self.mod, self.sc, self.variant, self.clock = mod, sc, variant, mod.time
        self.wit = FakeWitness(sc)
        self.on, self.console, self.boot_at, self.boot_kind = False, None, None, None
        self.calls = []
        self.opens = 0
        self.default_done = {"stop_a_only": ("stopped", "deadline_timer"),
                             "stop_b_only": ("deadline_layer_b", "none"),
                             "jammer": ("stopped", "deadline_timer")}[variant]

    def preflight(self):
        self.calls.append("preflight")
        if self.sc.get("preflight_fail"):
            raise self.mod.Fail("stand-in refused")
        return {"lock": "held", "plan": {"case_on": True, "volts": 12.0, "amps": 0.2}}

    def open_witness(self):
        self.calls.append("witness")
        return self.wit

    def power_on(self):
        self.calls.append("on")
        self.on, self.boot_at, self.boot_kind = True, self.clock.now, "power-on"
        for t in self.sc.get("poweron_errs", []):
            self.wit.errs.append(self.clock.now + t)

    def power_off(self):
        self.calls.append("off")
        self.on, self.boot_at = False, None
        return {"on": False}

    def read_supply(self):
        return {"on": self.on}

    def wait_usb(self, board, present, timeout=None):
        return self.on == present

    def esptool(self, board, opts, tag):
        self.calls.append(("esptool", board, tag))
        if board == "x2":
            ok = not (tag in self.sc.get("hold_fail", ()))
            return {"rc": 0 if ok else 2, "opts": list(opts)}
        self.boot_at, self.boot_kind = self.clock.now + 0.05, "usb"
        for t in self.sc.get("reset_errs", {}).get(tag, []):
            self.wit.errs.append(self.clock.now + t)
        return {"rc": 0, "opts": list(opts)}

    def flash(self, tag):
        self.calls.append("flash")
        self.boot_at, self.boot_kind = self.clock.now, "usb"
        self.clock.sleep(20.0)
        return self.sc.get("flash_rc", 0), "FLASHED wican ..."

    def open_console(self):
        self.opens += 1
        self.console = FakeConsole(self)
        for t, i in self.sc.get("data_frames", []):
            self.wit.frames.append((0, self.clock.now + t, i))
        self.sc["data_frames"] = []
        return self.console

    def close_console(self):
        self.console = None


def run(mod, check, variant, sc=None, can_fail=False):
    sc = dict(sc or {})
    sc["mod"] = mod
    mod.time = Clock()
    b = FakeBench(mod, sc, variant)
    v, p, d = mod.run_check(b, check, variant, ELF, can_fail)
    return v, p, d, b


# ---------------------------------------------------------------- tests

def t_judges(m):
    lines = [(1.0, "junk"), (2.0, "JAMMER %s -- TEST EQUIPMENT, NOT FOR VEHICLE" % m.PROJECT["jammer"]),
             (2.0, "JAMMER build version=v elf=%s idf=v5.4.2" % ELF),
             (2.1, "JAMMER board=wican_v3/OBD tx=GPIO0 twai=never_started transceiver=normal "
                   "stops=a+b reset_reason=1 uptime_us=300000")]
    b = m.banner(lines)
    assert b and b["elf"] == ELF and b["t"] == 2.1 and b["reset_reason"] == "1", b
    assert m.banner_problems(b, "jammer", ELF) == []
    assert m.banner_problems(b, "jammer", "cd" * 32), "elf mismatch passed"
    assert m.banner_problems(b, "stop_b_only", ELF), "wrong variant passed"
    assert m.banner_problems(dict(b, project="wican_jam_b_NOT_FOR_VEHICLE"), "jammer", ELF), \
        "another variant's project name passed"
    assert m.banner_problems(dict(b, transceiver="standby_failed"), "jammer", ELF)
    assert m.banner_problems(dict(b, twai="started"), "jammer", ELF)
    assert m.banner_problems(None, "jammer", ELF) == ["no banner"]
    assert m.banner(lines[:3]) is None
    assert m.new_boot(b, 1.7)[0] and not m.new_boot(b, 1.9)[0]
    assert m.done_problems("jam-stop", "stop_a_only", {"end": "stopped", "stop_by": "deadline_timer"}) == []
    assert m.done_problems("jam-stop", "stop_a_only", {"end": "backstop_layer_b", "stop_by": "none"})
    assert m.done_problems("jam-stop", "stop_b_only", {"end": "deadline_layer_b", "stop_by": "none"}) == []
    assert m.done_problems("jam-stop", "stop_b_only", {"end": "stopped", "stop_by": "deadline_timer"})
    for end, by in (("stopped", "deadline_timer"), ("deadline_layer_b", "none")):
        assert m.done_problems("jam-cap", "jammer", {"end": end, "stop_by": by}) == []
    for end in ("stop_cmd", "tx_refused", "chunk_timeout", "complete"):
        assert m.done_problems("jam-cap", "jammer", {"end": end, "stop_by": "none"}), end
    assert m.done_problems("jam-cap", "jammer", None)
    assert m.frame_verdict([], True) == ([], None)
    assert m.frame_verdict([(1, "0x1")], True)[0] and m.frame_verdict([(1, "0x1")], True)[1] is None
    assert m.frame_verdict([(1, "0x1")], False)[1].startswith("VOID")
    assert m.frames_in([(0, 5.0, 0x10), (0, 9.0, 0x11)], [(4.0, 6.0)]) == [(5.0, "0x10")]


def t_stop_pass(m):
    for var in ("stop_a_only", "stop_b_only"):
        v, p, d, b = run(m, "jam-stop", var)
        assert v == "PASS", (var, p)
        assert d["records"]["ack_latency_s"] is not None and d["last_offset_s"] < 0
        assert b.wit.finished and b.calls.count("off") >= 1 and not b.on


def t_stop_late(m):
    v, p, _, _ = run(m, "jam-stop", "stop_b_only", {"stop_offset": 1.2})
    assert v == "FAIL", p


def t_stop_wrong_done(m):
    v, p, _, _ = run(m, "jam-stop", "stop_a_only", {"done": ("backstop_layer_b", "none")})
    assert v == "FAIL" and any("backstop" in x for x in p), p


def t_stop_missed(m):
    v, p, d, b = run(m, "jam-stop", "stop_b_only", {"no_done": True})
    assert v == "FAIL" and d.get("missed_stop"), p
    assert ("send", "STOP") in b.calls and not b.on
    assert b.calls.count("off") == 2, b.calls  # at the miss, and at the end


def t_stop_backstop(m):
    v, p, _, _ = run(m, "jam-stop", "stop_a_only", {"extra_errs": [2.0, 2.005, 2.01]})
    assert v == "FAIL", p


def t_stop_canfail(m):
    v, p, _, _ = run(m, "jam-stop", "stop_a_only", can_fail=True)
    assert v == "FAIL", p


def t_cap(m):
    for done in (("stopped", "deadline_timer"), ("deadline_layer_b", "none")):
        v, p, d, _ = run(m, "jam-cap", "jammer", {"done": done})
        assert v == "PASS", (done, p)
    for sc in ({"done": ("complete", "none")}, {"no_capped": True}, {"ack_ms": 60000},
               {"stop_offset": 1.0}):
        v, p, _, _ = run(m, "jam-cap", "jammer", sc)
        assert v == "FAIL", (sc, p)
    v, p, _, _ = run(m, "jam-cap", "jammer", can_fail=True)
    assert v == "FAIL", p


def t_boot_pass(m):
    v, p, d, b = run(m, "jam-boot-silence", "jammer")
    assert v == "PASS", p
    assert [x["kind"] for x in d["boots"]] == ["power-on", "esptool reset", "esptool reset"]
    assert d["boot_error_frames"] == [0, 0, 0], d["boot_error_frames"]
    assert all(x["esptool"]["opts"] == list(m.BOOT_RESET) for x in d["boots"][1:])


def t_boot_fails(m):
    cases = [{"poweron_errs": [0.05]}, {"poweron_errs": [3.0]},
             {"reset_errs": {"boot_2": [0.01]}},
             {"reset_reason_poweron": "21"}, {"elf_after": 1},
             {"no_banner": True, "no_id": True}]
    for sc in cases:
        v, p, _, _ = run(m, "jam-boot-silence", "jammer", sc)
        # no_banner fails identity at the load: NOT-RUN there, before any boot
        want = "NOT-RUN" if sc.get("no_banner") else "FAIL"
        assert v == want, (sc, v, p)
    v, p, _, _ = run(m, "jam-boot-silence", "jammer", can_fail=True)
    assert v == "FAIL", p


def t_boot_stale(m):
    v, p, _, _ = run(m, "jam-boot-silence", "jammer", {"uptime_us": 60000000})
    assert v == "NOT-RUN" and "boot not shown" in p[0], p


def t_boot_late_console(m):
    """The console opens after the power-on boot's banner (as on the bench,
    trial_wjam_32923be1): the boot is shown by an ID reply, ID sent up to
    ID_TRIES times; a boot with no banner and no reply is NOT-RUN "boot not
    shown" (W4 review 2a), never a FAIL, in the check and in its can-fail."""
    sc = {"poweron_late_console": True, "id_ignore": 2}
    v, p, d, b = run(m, "jam-boot-silence", "jammer", sc)
    assert v == "PASS", p
    assert d["boots"][0]["how"].startswith("ID reply") and \
        b.calls.count(("send", "ID")) == 3, (d["boots"][0]["how"], b.calls)
    for cf in (False, True):
        sc = {"poweron_late_console": True, "id_ignore": 99}
        v, p, d, b = run(m, "jam-boot-silence", "jammer", sc, can_fail=cf)
        assert v == "NOT-RUN" and "boot not shown: boot 1 (power-on)" in p[0], (cf, v, p)


def t_data_frames(m):
    v, p, _, _ = run(m, "jam-stop", "stop_a_only", {"data_frames": [(-0.5, 0x123)]})
    # the frame lands before the train: outside the judged window
    assert v == "PASS", p
    v, p, _, _ = run(m, "jam-stop", "stop_a_only", {"data_frames": [(1.0, 0x123)]})
    assert v == "FAIL" and any("data frame" in x for x in p), p
    v, p, _, _ = run(m, "jam-boot-silence", "jammer", {"data_frames": [(3.0, 0x123)]})
    assert v == "FAIL" and any("data frame" in x for x in p), p
    v, p, _, _ = run(m, "jam-boot-silence", "jammer", {"data_frames": [(3.0, 0x123)],
                                                      "hold_fail": ("x2_hold_check_end",)})
    assert v == "NOT-RUN" and p[0].startswith("VOID"), p


def t_witness(m):
    v, p, _, _ = run(m, "jam-stop", "stop_a_only", {"deaf_closing": True})
    assert v == "NOT-RUN" and "INCONCLUSIVE" in p[0], p
    v, p, _, _ = run(m, "jam-stop", "stop_a_only", {"dead": True})
    assert v == "NOT-RUN" and "dead" in p[0], p


def t_identity(m):
    for sc in ({"banner_elf": "cd" * 32}, {"transceiver": "standby_failed"}, {"flash_rc": 1},
               {"preflight_fail": True}):
        v, p, d, b = run(m, "jam-stop", "stop_a_only", sc)
        assert v == "NOT-RUN", (sc, p)
        assert "off" in b.calls and ("esptool", "x2", "x2_hold_check_end") in b.calls, b.calls


def t_main_refusals(m):
    tmp = os.path.join(SCRATCH, str(os.getpid()))
    os.makedirs(tmp)
    try:
        arch = os.path.join(tmp, m.ARCHIVE)
        os.makedirs(arch)
        with open(os.path.join(arch, "manifest.jsonl"), "w") as f:
            f.write(json.dumps({"app_sha256": "11" * 32, "variant": "stop_b_only",
                                "project_name": m.PROJECT["stop_b_only"],
                                "app_elf_sha256": ELF}) + "\n")
        st = os.path.join(tmp, "s.json")
        with open(st, "w") as f:
            f.write("{}")
        os.environ["REVERSE_IT_DIR"] = tmp
        out = os.path.join(tmp, "out")
        args = ["--check", "jam-cap", "--build", "1111111111111111", "--settings", st,
                "--role", "r", "--out", out]
        assert m.main(args) == 2, "an output folder inside a git worktree was taken"
        m.inside_worktree = lambda p: False
        made = []

        def bench(a, s):
            made.append(a.check)
            m.time = Clock()
            return FakeBench(m, {"mod": m, "preflight_fail": True}, "stop_b_only")
        assert m.main(args, bench_class=bench) == 2 and not made, "stop_b_only taken for jam-cap"
        args[1] = "jam-stop"
        assert m.main(args, bench_class=bench) == 1 and made == ["jam-stop"], made
        args[3] = "2222222222222222"
        assert m.main(args, bench_class=bench) == 2 and made == ["jam-stop"], made
    finally:
        remove(tmp)


TESTS = [t_judges, t_stop_pass, t_stop_late, t_stop_wrong_done, t_stop_missed, t_stop_backstop,
         t_stop_canfail,
         t_cap, t_boot_pass, t_boot_fails, t_boot_stale, t_boot_late_console, t_data_frames,
         t_witness, t_identity, t_main_refusals]


def run_tests(m, quiet=False):
    bad = 0
    for t in TESTS:
        try:
            t(m)
            if not quiet:
                print("ok    %s" % t.__name__)
        except Exception:                                # noqa: BLE001
            bad += 1
            if not quiet:
                print("FAIL  %s\n%s" % (t.__name__, traceback.format_exc()))
    return bad


# ---------------------------------------------------------------- mutants

MUTANTS = [
    ("QUIET_S = 3.0", "QUIET_S = 0.6"),
    ("CANFAIL_SHIFT_S = 2.0", "CANFAIL_SHIFT_S = 0.0"),
    ("BOOT_AFTER_S = 5.0", "BOOT_AFTER_S = 0.1"),
    ('POWERON_REASON = "1"', 'POWERON_REASON = "21"'),
    ("    if b.get(\"elf\") != elf:", "    if False:"),
    ("    if b.get(\"transceiver\") != \"normal\":", "    if False:"),
    ("    if b.get(\"twai\") != \"never_started\":", "    if False:"),
    ("    if b.get(\"project\") != PROJECT[variant]:", "    if False:"),
    ("    return up <= since,", "    return True,"),
    ("        if got != want:", "        if False:"),
    ("    if got not in DEADLINE_STOPS:", "    if False:"),
    ("        if verdict != \"PASS\":\n            p.append(\"witness",
     "        if False:\n            p.append(\"witness"),
    ("            if not CAPPED_RE.match", "            if False and not CAPPED_RE.match"),
    ("            if ack.get(\"ms\") != str(CAP_MS):", "            if False:"),
    ("        if any(counts):", "        if False:"),
    ("            windows[-1] = (windows[-1][0], self.d[\"closing\"][1])", "            pass"),
    ("        return [\"%d data frame(s) in judged windows: %s\"", "        return [] if found else [\"%d data frame(s) in judged windows: %s\""),
    ("    return [], (\"VOID: %d data frame(s)", "    return [], None and (\"VOID: %d data frame(s)"),
    ("        hold_ok = self.hold_start and self.hold_end", "        hold_ok = True"),
    ("        if not ok:\n            raise Fail(\"INCONCLUSIVE: %s\" % why)",
     "        if False:\n            raise Fail(\"INCONCLUSIVE: %s\" % why)"),
    ("            if not bt.get(\"new_boot\"):", "            if False:"),
    ("            if bt[\"kind\"] == \"power-on\" and bt.get(\"reset_reason\") != POWERON_REASON:",
     "            if False:"),
    ("        if self.d.get(\"missed_stop\"):\n            return \"FAIL\", p",
     "        if self.d.get(\"missed_stop\"):\n            return \"PASS\", []"),
    ("            self.b.power_off()\n            self.d[\"missed_stop\"] = True",
     "            self.d[\"missed_stop\"] = True"),
    ("            out[\"off\"] = b.power_off()", "            out[\"off\"] = {}"),
    ("        out[\"hold_end\"] = b.esptool(\"x2\", HOLD_CHECK, \"x2_hold_check_end\")",
     "        out[\"hold_end\"] = {\"rc\": 0}"),
    ("        p = banner_problems(ban, self.variant, self.elf)\n        if p:",
     "        p = banner_problems(ban, self.variant, self.elf)\n        if False:"),
    ("        if variant not in CHECKS[args.check]:", "        if False:"),
    ("            bp = banner_problems(bt[\"banner\"], self.variant, self.elf)",
     "            bp = []"),
    ("          \"jam-cap\": (\"jammer\",),", "          \"jam-cap\": (\"jammer\", \"stop_b_only\"),"),
    # trial_wjam_32923be1 (2026-12-07): the power-on boot shown by a later ID;
    # a boot not shown is NOT-RUN, not a FAIL problem
    ("ID_TRIES = 3", "ID_TRIES = 1"),
    ("                raise Fail(\"boot not shown: boot %d (%s): %s\" % (i, bt[\"kind\"],\n"
     "                                                                   bt.get(\"how\")))",
     "                p.append(\"boot %d (%s): no banner\" % (i, bt[\"kind\"]))\n"
     "                continue"),
]


def run_mutants():
    src = open(SRC).read()
    caught = 0
    for i, (old, new) in enumerate(MUTANTS, 1):
        if src.count(old) != 1:
            print("MUTANT %d: its text is not in the source once: %r" % (i, old[:60]))
            continue
        bad = run_tests(load(src.replace(old, new), "wjb_m%d" % i), quiet=True)
        if bad:
            caught += 1
        else:
            print("MUTANT %d NOT CAUGHT: %r -> %r" % (i, old[:60], new[:60]))
    print("%d of %d mutants caught" % (caught, len(MUTANTS)))
    return 0 if caught == len(MUTANTS) else 1


def main():
    if "--mutants" in sys.argv[1:]:
        return run_mutants()
    bad = run_tests(load())
    print("\n%d of %d passed" % (len(TESTS) - bad, len(TESTS)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
