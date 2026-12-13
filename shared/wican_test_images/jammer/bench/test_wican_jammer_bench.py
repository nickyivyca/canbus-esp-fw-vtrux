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
import time as REAL_TIME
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
        board = self.b.mod.BOARD[var]
        # an esptool reset: over the OBD's USB Serial/JTAG reset_reason 21;
        # on the Pro it pulls EN, which the S3 gives as 1 (bring-up 2026-12-11)
        usb_reason = {"wican_v3": "21", "wican_pro": "1"}[board]
        reason = {"power-on": "1"}.get(kind, sc.get("reset_reason_usb", usb_reason))
        if kind == "power-on":
            reason = sc.get("reset_reason_poweron", "1")
        if sc.get("no_banner"):
            return
        stops = {"a+b": "a+b", "a_only": "a_only(b at deadline+2000ms)",
                 "b_only": "b_only"}[self.b.mod.STOPS[var]]
        proj = self.b.mod.PROJECT[var]
        self.add(t, "JAMMER %s -- TEST EQUIPMENT, NOT FOR VEHICLE" % proj)
        elf = sc.get("banner_elf", ELF)
        if self.b.opens > sc.get("elf_after", 99):
            elf = "ef" * 32
        self.add(t, "JAMMER build version=x elf=%s idf=v5.4.2" % elf)
        self.add(t, "JAMMER board=%s tx=GPIO%s(CAN port 0) twai=never_started "
                    "transceiver=%s stops=%s reset_reason=%s uptime_us=%d"
                 % (sc.get("banner_board", {"wican_v3": "wican_v3/OBD",
                                            "wican_pro": "wican_pro/WiCAN Pro"}[board]),
                    {"wican_v3": "0", "wican_pro": "2"}[board],
                    sc.get("transceiver", "normal"), stops, reason, uptime))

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
        self.default_done = {"a_only": ("stopped", "deadline_timer"),
                             "b_only": ("deadline_layer_b", "none"),
                             "a+b": ("stopped", "deadline_timer")}[mod.STOPS[variant]]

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
        # stays_on_usb: a WiCAN still on USB with the output off (a Pro
        # back-powered, or its S3 still powered)
        return (self.on or bool(self.sc.get("stays_on_usb"))) == present

    def esptool(self, board, opts, tag):
        self.calls.append(("esptool", board, tag))
        if board == "x2":
            ok = not (tag in self.sc.get("hold_fail", ()))
            return {"rc": 0 if ok else 2, "opts": list(opts)}
        self.boot_at, self.boot_kind = self.clock.now + 0.05, "usb"
        for t in self.sc.get("reset_errs", {}).get(tag, []):
            self.wit.errs.append(self.clock.now + t)
        return {"rc": 0, "opts": list(opts)}

    def boot_check(self):
        self.calls.append("boot")
        return dict(self.sc.get("boot_check", {
            "ok": True, "detail": "wican: 0x0 holds the board's bootloader"}))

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
            made.append((a.check, a.board))
            m.time = Clock()
            return FakeBench(m, {"mod": m, "preflight_fail": True}, "stop_b_only")
        assert m.main(args, bench_class=bench) == 2 and not made, "stop_b_only taken for jam-cap"
        args[1] = "jam-stop"
        assert m.main(args, bench_class=bench) == 1 and made == [("jam-stop", "wican_v3")], made
        args[3] = "2222222222222222"
        assert m.main(args, bench_class=bench) == 2 and len(made) == 1, made
        # the Pro's rows: its b_only build is refused for jam-cap, its jammer
        # taken with the Pro as the board, and a Pro variant with the OBD's
        # project name refused
        with open(os.path.join(arch, "manifest.jsonl"), "a") as f:
            for h, var, proj in (("33", "pro_stop_b_only", m.PROJECT["pro_stop_b_only"]),
                                 ("44", "pro_jammer", m.PROJECT["pro_jammer"]),
                                 ("55", "pro_jammer", m.PROJECT["jammer"])):
                f.write(json.dumps({"app_sha256": h * 32, "variant": var,
                                    "project_name": proj, "app_elf_sha256": ELF}) + "\n")
        args[1], args[3] = "jam-cap", "3333333333333333"
        assert m.main(args, bench_class=bench) == 2 and len(made) == 1, \
            "pro_stop_b_only taken for jam-cap"
        args[3] = "4444444444444444"
        assert m.main(args, bench_class=bench) == 1 and made[-1] == ("jam-cap", "wican_pro"), made
        args[3] = "5555555555555555"
        assert m.main(args, bench_class=bench) == 2 and len(made) == 2, made
    finally:
        remove(tmp)


def t_tables(m):
    """PROJECT, BOARD and CHIP agree with the image's json (I2's variant
    form); each variant's stops are those its name gives; and each board
    has every check: jam-stop on its a_only and b_only builds, jam-cap and
    jam-boot-silence on its a+b jammer (W13: a pass on one board does not
    carry to the other)."""
    with open(os.path.join(HERE, "..", "wican_image.json")) as f:
        img = json.load(f)["variants"]
    assert set(img) == set(m.PROJECT) == set(m.BOARD) == set(m.STOPS), sorted(img)
    for var, v in img.items():
        assert m.PROJECT[var] == v["project_name"], var
        assert m.BOARD[var] == v["board"], var
        assert m.CHIP[m.BOARD[var]] == v["chip"], var
        want = ("a_only" if var.endswith("stop_a_only") else
                "b_only" if var.endswith("stop_b_only") else "a+b")
        assert m.STOPS[var] == want, var
    want = {"jam-stop": ["a_only", "b_only"], "jam-cap": ["a+b"],
            "jam-boot-silence": ["a+b"]}
    assert set(m.CHECKS) == set(want)
    for check, vs in m.CHECKS.items():
        for board in ("wican_v3", "wican_pro"):
            got = sorted(m.STOPS[v] for v in vs if m.BOARD[v] == board)
            assert got == want[check], (check, board, got)


def t_pro(m):
    """The Pro's builds: each check passes on its own variants, and fails
    or refuses as the OBD's do."""
    for var in ("pro_stop_a_only", "pro_stop_b_only"):
        v, p, d, b = run(m, "jam-stop", var)
        assert v == "PASS", (var, p)
        assert d["identity"]["banner"]["board"].startswith("wican_pro/"), d["identity"]
        assert b.wit.finished and not b.on
    v, p, _, _ = run(m, "jam-stop", "pro_stop_a_only", {"done": ("deadline_layer_b", "none")})
    assert v == "FAIL", p
    v, p, _, _ = run(m, "jam-stop", "pro_stop_b_only", {"done": ("stopped", "deadline_timer")})
    assert v == "FAIL", p
    v, p, _, _ = run(m, "jam-stop", "pro_stop_b_only", {"stop_offset": 1.2})
    assert v == "FAIL", p
    v, p, d, b = run(m, "jam-stop", "pro_stop_b_only", {"no_done": True})
    assert v == "FAIL" and d.get("missed_stop") and not b.on, p
    for cf in (False, True):
        v, p, _, _ = run(m, "jam-cap", "pro_jammer", can_fail=cf)
        assert v == ("FAIL" if cf else "PASS"), (cf, p)
    v, p, _, _ = run(m, "jam-cap", "pro_jammer", {"no_capped": True})
    assert v == "FAIL", p
    # the console opens after the power-on boot's banner; every Pro boot
    # gives reset_reason 1 (EN), and only the power-on boot's is judged
    v, p, d, _ = run(m, "jam-boot-silence", "pro_jammer",
                     {"poweron_late_console": True, "id_ignore": 1})
    assert v == "PASS", p
    assert [x["reset_reason"] for x in d["boots"]] == ["1", "1", "1"], d["boots"]
    for sc in ({"reset_errs": {"boot_3": [0.02]}}, {"poweron_errs": [0.05]},
               {"reset_reason_poweron": "21"}):
        v, p, _, _ = run(m, "jam-boot-silence", "pro_jammer", sc)
        assert v == "FAIL", (sc, p)
    v, p, _, _ = run(m, "jam-boot-silence", "pro_jammer", can_fail=True)
    assert v == "FAIL", p


def t_stays_on_usb(m):
    """A stand-in WiCAN that stays on USB after the output off (on the Pro:
    back-powered, or its S3 still powered; off USB is how the check knows
    VCC_3V3 is down). jam-stop and jam-cap FAIL at their end;
    jam-boot-silence refuses before its first boot. On both boards."""
    for check, var in (("jam-stop", "pro_stop_a_only"), ("jam-stop", "pro_stop_b_only"),
                       ("jam-cap", "pro_jammer"), ("jam-stop", "stop_a_only"),
                       ("jam-cap", "jammer")):
        v, p, _, b = run(m, check, var, {"stays_on_usb": True})
        assert v == "FAIL" and any("off USB False" in x for x in p), (check, var, v, p)
        assert not b.on and b.wit.finished, (check, var)
    for var in ("pro_jammer", "jammer"):
        v, p, d, b = run(m, "jam-boot-silence", var, {"stays_on_usb": True})
        assert v == "NOT-RUN" and "did not leave USB" in p[0], (var, v, p)
        assert "boots" not in d and b.calls.count("on") == 1, (var, b.calls)
        assert not b.on and ("esptool", "x2", "x2_leave") in b.calls, (var, b.calls)


def t_board(m):
    """The banner's board= must name the build's board: the other board's
    banner is NOT-RUN at the identity, on either board."""
    b = {"project": m.PROJECT["pro_jammer"], "elf": ELF, "twai": "never_started",
         "transceiver": "normal", "stops": "a+b", "board": "wican_pro/WiCAN"}
    assert m.banner_problems(b, "pro_jammer", ELF) == []
    for other in ("wican_v3/OBD", "wican_pro_x/WiCAN", None):
        bb = dict(b, board=other) if other else {k: x for k, x in b.items() if k != "board"}
        assert m.banner_problems(bb, "pro_jammer", ELF), other
    for var, other in (("pro_stop_a_only", "wican_v3/OBD"),
                       ("stop_a_only", "wican_pro/WiCAN Pro")):
        v, p, _, b = run(m, "jam-stop", var, {"banner_board": other})
        assert v == "NOT-RUN" and "board=" in p[0], (var, p)
        assert "off" in b.calls, b.calls


class FakeSerial:
    """pyserial's Serial, recording each DTR and RTS setting with whether
    the port was open then."""
    log = []

    def __init__(self):
        object.__setattr__(self, "opened", False)

    def __setattr__(self, k, v):
        if k in ("dtr", "rts"):
            FakeSerial.log.append((k, v, self.opened))
        object.__setattr__(self, k, v)

    def open(self):
        self.opened = True
        FakeSerial.log.append(("open",))

    def read(self, n):
        REAL_TIME.sleep(0.005)
        return b""

    def write(self, data):
        pass

    def flush(self):
        pass

    def close(self):
        FakeSerial.log.append(("close",))


def t_bench_board(m):
    """The real Bench's steps that differ per board, on a stand-in serial
    module and subprocess: esptool's --chip (the WiCAN's from the build's
    board, the X2's always esp32s3), and the console's open (DTR high and
    RTS low before it; on the Pro only, DTR low after it)."""
    tmp = os.path.join(SCRATCH, "%d-bench" % os.getpid())
    os.makedirs(tmp)
    saved = (sys.modules.get("serial"), m.subprocess)
    try:
        ran = []

        class Done:
            returncode, stdout, stderr = 0, "Chip type: ESP32-S3\n", ""
        m.subprocess = types.SimpleNamespace(run=lambda argv, **k: ran.append(argv) or Done())
        sys.modules["serial"] = types.SimpleNamespace(Serial=FakeSerial)
        for board, chip, release in (("wican_v3", "esp32c3", False),
                                     ("wican_pro", "esp32s3", True)):
            b = object.__new__(m.Bench)
            b.args = types.SimpleNamespace(board=board, out=tmp)
            b.settings = {"esptool": {"argv": ["esptool"], "device": {"v": 2}},
                          "wican": {"usb_device": {"v": 1}}}
            b.sd = types.SimpleNamespace(Refused=KeyError,
                                         resolve=lambda dev, what: {"port": "/dev/" + what})
            b.console = None
            del ran[:]
            b.esptool("wican", m.BOOT_RESET, "t1")
            b.esptool("x2", m.HOLD_CHECK, "t2")
            assert ran[0][ran[0].index("--chip") + 1] == chip, (board, ran)
            assert ran[0][ran[0].index("--port") + 1] == "/dev/wican", (board, ran)
            assert ran[1][ran[1].index("--chip") + 1] == "esp32s3", (board, ran)
            FakeSerial.log = []
            b.open_console()
            b.close_console()
            want = [("dtr", True, False), ("rts", False, False), ("open",)] \
                + ([("dtr", False, True)] if release else []) + [("close",)]
            assert FakeSerial.log == want, (board, FakeSerial.log)
    finally:
        if saved[0] is None:
            sys.modules.pop("serial", None)
        else:
            sys.modules["serial"] = saved[0]
        m.subprocess = saved[1]
        remove(tmp)


BOOT_CASES = (("jam-stop", "stop_a_only"), ("jam-stop", "stop_b_only"), ("jam-cap", "jammer"),
              ("jam-boot-silence", "jammer"), ("jam-stop", "pro_stop_a_only"),
              ("jam-cap", "pro_jammer"), ("jam-boot-silence", "pro_jammer"))


def t_boot_check_order(m):
    """B11: every check, on both boards, runs the bootloader check once,
    after the first output on and before the load and any other use of the
    WiCAN (its esptool, its console), and records it."""
    for check, var in BOOT_CASES:
        for cf in (False, True):
            v, p, d, b = run(m, check, var, can_fail=cf)
            assert v == ("FAIL" if cf else "PASS"), (check, var, cf, v, p)
            c = b.calls
            assert c.count("boot") == 1, (check, var, c)
            i = c.index("boot")
            assert c.index("on") < i < c.index("flash"), (check, var, c)
            assert not [x for x in c[:i] if isinstance(x, tuple) and x[:2] == ("esptool", "wican")
                        or isinstance(x, tuple) and x[0] == "send"], (check, var, c)
            assert d["boot_check"]["ok"] is True, d.get("boot_check")


def t_boot_check_fails(m):
    """A bootloader check that is not ok stops the check before the load:
    NOT-RUN (VOID), in the check and in its can-fail, with the end steps
    run (output off, the X2's hold checked and left)."""
    for check, var in BOOT_CASES:
        for cf in (False, True):
            sc = {"boot_check": {"ok": False, "detail": "wican: written, and read back "
                                 "as sha256 00: STILL DIFFERS"}}
            v, p, d, b = run(m, check, var, sc, can_fail=cf)
            assert v == "NOT-RUN" and p[0].startswith("VOID") and "B11" in p[0] \
                and "STILL DIFFERS" in p[0], (check, var, cf, v, p)
            assert "flash" not in b.calls and b.opens == 0, (check, var, b.calls)
            assert "off" in b.calls and not b.on, (check, var, b.calls)
            assert ("esptool", "x2", "x2_leave") in b.calls, (check, var, b.calls)
            assert d["boot_check"]["ok"] is False, d.get("boot_check")


X2_SETTINGS = {"argv": ["python3", "-m", "esptool"], "baud": 460800,
               "device": {"vid": "303a", "serial": "X2SERIAL"}, "chip": "ESP32-S3",
               "port": "/dev/x2port"}


def t_boot_params(m):
    """boot_params: the board, its chip type with the WiCAN's MAC, the
    WiCAN's USB IDs, at the keys flash_row.py reads them; only esptool's
    argv and baud from the settings, nothing of the X2's; refused when one
    is missing or the board is not a WiCAN. BOOT_CHIP agrees with CHIP."""
    for board in ("wican_v3", "wican_pro"):
        assert m.BOOT_CHIP[board] == m.CHIP[board].upper().replace("ESP32", "ESP32-"), board
    assert set(m.BOOT_CHIP) == set(m.BOARD.values())
    s = {"esptool": dict(X2_SETTINGS), "wican_esptool_device": {"vid": "303a", "serial": "W1"},
         "wican_mac": "m1"}
    for board, chip in (("wican_v3", "ESP32-C3"), ("wican_pro", "ESP32-S3")):
        p, st = m.boot_params(board, s)
        assert p == {"board": board, "chip": {"type": chip, "mac": "m1"},
                     "device": {"vid": "303a", "serial": "W1"}}, p
        assert st == {"esptool": {"argv": X2_SETTINGS["argv"], "baud": 460800}}, st
        text = json.dumps([p, st])
        assert "X2SERIAL" not in text and "/dev/x2port" not in text, text
    s2 = dict(s, wican={"usb_device": {"serial": "W2"}, "base_mac": "m2"})
    p, _ = m.boot_params("wican_v3", s2)
    assert p["device"] == {"serial": "W2"} and p["chip"]["mac"] == "m2", p
    for board, bad in (("x2", s), ("wican_v4", s),
                       ("wican_v3", {k: v for k, v in s.items() if k != "wican_esptool_device"}),
                       ("wican_v3", {k: v for k, v in s.items() if k != "wican_mac"}),
                       ("wican_v3", dict(s, esptool={"device": X2_SETTINGS["device"]}))):
        try:
            m.boot_params(board, bad)
        except m.Fail:
            continue
        raise AssertionError("boot_params took %s with %s" % (board, sorted(bad)))


def t_bench_boot_check(m):
    """The real Bench.boot_check calls this checkout's core flash.boot_check
    with the label "wican", the build's board's params, only esptool's argv
    and baud, and <out>/bootcheck/; a flash module from elsewhere is
    refused."""
    tmp = os.path.join(SCRATCH, "%d-boot" % os.getpid())
    os.makedirs(tmp)
    if m.BENCH not in sys.path:
        sys.path.insert(0, m.BENCH)
    from vtrux_bench.run import flash
    saved, f0 = flash.boot_check, flash.__file__
    got = []
    try:
        flash.boot_check = lambda label, params, st, d: got.append((label, params, st, d)) \
            or {"ok": True, "detail": "stand-in"}
        s = {"esptool": dict(X2_SETTINGS), "wican_esptool_device": {"serial": "W1"},
             "wican_mac": "m1"}
        for board, chip in (("wican_v3", "ESP32-C3"), ("wican_pro", "ESP32-S3")):
            b = object.__new__(m.Bench)
            b.args = types.SimpleNamespace(board=board, out=tmp)
            b.settings = s
            assert b.boot_check() == {"ok": True, "detail": "stand-in"}
            label, params, st, d = got[-1]
            assert label == "wican" and params["board"] == board \
                and params["chip"]["type"] == chip and params["device"] == {"serial": "W1"}, \
                (board, label, params)
            assert st == {"esptool": {"argv": X2_SETTINGS["argv"], "baud": 460800}}, st
            assert d == os.path.join(tmp, "bootcheck") and os.path.isdir(d), d
        flash.__file__ = os.path.join(tmp, "elsewhere", "vtrux_bench", "run", "flash.py")
        n = len(got)
        try:
            b.boot_check()
            raise AssertionError("a flash module from elsewhere was taken")
        except m.Fail:
            pass
        assert len(got) == n, "boot_check ran from a flash module from elsewhere"
    finally:
        flash.boot_check, flash.__file__ = saved, f0
        remove(tmp)


TESTS = [t_judges, t_stop_pass, t_stop_late, t_stop_wrong_done, t_stop_missed, t_stop_backstop,
         t_stop_canfail,
         t_cap, t_boot_pass, t_boot_fails, t_boot_stale, t_boot_late_console, t_data_frames,
         t_witness, t_identity, t_main_refusals, t_tables, t_pro, t_stays_on_usb, t_board,
         t_bench_board, t_boot_check_order, t_boot_check_fails, t_boot_params,
         t_bench_boot_check]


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
    ("          \"jam-cap\": (\"jammer\", \"pro_jammer\"),",
     "          \"jam-cap\": (\"jammer\", \"pro_jammer\", \"stop_b_only\"),"),
    # the Pro (W1, W12, W13; 2026-12-11)
    ("          \"jam-cap\": (\"jammer\", \"pro_jammer\"),",
     "          \"jam-cap\": (\"jammer\", \"pro_jammer\", \"pro_stop_b_only\"),"),
    ("\"jam-stop\": (\"stop_a_only\", \"stop_b_only\", \"pro_stop_a_only\", \"pro_stop_b_only\")",
     "\"jam-stop\": (\"stop_a_only\", \"stop_b_only\")"),
    ("\"pro_stop_a_only\": \"wican_pro_jam_a_NOT_FOR_VEHICLE\"",
     "\"pro_stop_a_only\": \"wican_jam_a_NOT_FOR_VEHICLE\""),
    ("\"pro_jammer\": \"wican_pro\", \"pro_stop_a_only\"",
     "\"pro_jammer\": \"wican_v3\", \"pro_stop_a_only\""),
    ("\"pro_stop_b_only\": \"b_only\"}", "\"pro_stop_b_only\": \"a_only\"}"),
    ("\"wican_pro\": \"esp32s3\"}", "\"wican_pro\": \"esp32c3\"}"),
    ("    return CHIP[\"x2\" if board == \"x2\" else wican_board]",
     "    return CHIP[\"x2\" if board == \"x2\" else \"wican_v3\"]"),
    ("RELEASE_DTR = {\"wican_v3\": False, \"wican_pro\": True}",
     "RELEASE_DTR = {\"wican_v3\": False, \"wican_pro\": False}"),
    ("RELEASE_DTR = {\"wican_v3\": False, \"wican_pro\": True}",
     "RELEASE_DTR = {\"wican_v3\": True, \"wican_pro\": True}"),
    ("        if release_dtr:\n            s.dtr = False", "        if release_dtr:\n            pass"),
    ("        s.dtr, s.rts = True, False\n        s.open()",
     "        s.dtr, s.rts = False, False\n        s.open()"),
    ("        self.console = Console(p, RELEASE_DTR[self.args.board])",
     "        self.console = Console(p)"),
    ("    if str(b.get(\"board\", \"\")).split(\"/\")[0] != BOARD[variant]:", "    if False:"),
    ("        args.board = BOARD[variant]", "        args.board = \"wican_v3\""),
    ("        want = STOP_DONE[STOPS[variant]]", "        want = STOP_DONE[\"a_only\"]"),
    # W4 review of the Pro form (2026-12-11): a WiCAN still on USB after the
    # output off
    ("        if td.get(\"error\") or not td.get(\"off_usb\"):", "        if td.get(\"error\"):"),
    ("        if not b.wait_usb(\"wican\", False):\n            raise Fail(\"the WiCAN did not leave USB",
     "        if False:\n            raise Fail(\"the WiCAN did not leave USB"),
    # trial_wjam_32923be1 (2026-12-07): the power-on boot shown by a later ID;
    # a boot not shown is NOT-RUN, not a FAIL problem
    ("ID_TRIES = 3", "ID_TRIES = 1"),
    ("                raise Fail(\"boot not shown: boot %d (%s): %s\" % (i, bt[\"kind\"],\n"
     "                                                                   bt.get(\"how\")))",
     "                p.append(\"boot %d (%s): no banner\" % (i, bt[\"kind\"]))\n"
     "                continue"),
    # B11 (shared/boards; the charge-interposer reviewer, 2026-12-13): the
    # WiCAN's bootloader check before its load
    ("        bc = self.b.boot_check()\n", "        bc = {\"ok\": True, \"detail\": \"skipped\"}\n"),
    ("        if not bc.get(\"ok\"):\n            raise Fail(\"VOID: the WiCAN's bootloader",
     "        if False:\n            raise Fail(\"VOID: the WiCAN's bootloader"),
    ("        # B11: 0x0 checked before the WiCAN is first used (its load)\n"
     "        bc = self.b.boot_check()\n",
     "        self.b.flash(self.variant)\n        bc = self.b.boot_check()\n"),
    ("    return params, {\"esptool\": {k: et[k] for k in (\"argv\", \"baud\") if k in et}}",
     "    return params, settings"),
    ("              \"device\": dict(dev)}", "              \"device\": dict(et.get(\"device\") or dev)}"),
    ("        params, st = boot_params(self.args.board, self.settings)",
     "        params, st = boot_params(\"wican_v3\", self.settings)"),
    ("        return flash.boot_check(\"wican\", params, st, d)",
     "        return flash.boot_check(\"x2\", params, st, d)"),
    ("BOOT_CHIP = {\"wican_v3\": \"ESP32-C3\", \"wican_pro\": \"ESP32-S3\"}",
     "BOOT_CHIP = {\"wican_v3\": \"ESP32-C3\", \"wican_pro\": \"ESP32-C3\"}"),
    ("        if not os.path.realpath(flash.__file__).startswith(",
     "        if False and not os.path.realpath(flash.__file__).startswith("),
    ("                    (\"the WiCAN's MAC (wican_mac)\", mac),\n", ""),
    ("        d = os.path.join(self.args.out, \"bootcheck\")",
     "        d = self.args.out"),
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
