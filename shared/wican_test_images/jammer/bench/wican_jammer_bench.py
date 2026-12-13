"""The WiCAN jammer's bench checks (wican_test_images SPEC W12, W13). NOT FOR
VEHICLE (SPEC W3).

The charge-interposer tester's (SPEC W4). The judges and bounds were
reviewed by the gen-inhibit tester before this code (W4; its answer of
2026-12-06, (b) accepted with changes, written into each check below).

Each check is one process, run by shared/bench's chain runner as a check
whose Check.supply is model.CaseOn(12, 0.2): the bench supply is the
WiCAN's only power, the runner keeps the output off between checks, and
VTRUX_SUPPLY's plan carries this check's setpoint with "case_on": true
(shared/bench supply_run.py).

The WiCAN is the board of the build given (W1, W13), the OBD (wican_v3)
or the Pro (wican_pro): its variants are jammer, stop_a_only and
stop_b_only on the OBD, and pro_jammer, pro_stop_a_only and
pro_stop_b_only on the Pro, each named by its project name (PROJECT,
BOARD). The settings name the WiCAN the bench carries at the same keys for
both boards, and flash_row.py refuses a build for another chip. Per board:
  - esptool's --chip: esp32c3 on the OBD, esp32s3 on the Pro;
  - the console: the OBD's USB Serial/JTAG, the Pro's CH342F interface 0
    (UART0, W12), both at 115200, found by the settings' USB IDs; it opens
    with DTR high and RTS low, which resets neither board, and on the Pro
    DTR then goes low, so the CH342F's auto-reset circuit holds IO0 free;
  - the banner's board= must name the build's board (identity, W8).

The check:

  1. confirms the bench lock is held by --role, canmain is down, and the
     supply reads off;
  2. holds the X2 in its ROM download mode through its USB (esptool
     --before default_reset --after no_reset --no-stub chip_id), and
     confirms it answers the ROM loader (--before no_reset): its CAN1 TX
     pin is then an input and the MCP2562 pull-up holds it recessive, so
     the X2 neither sends nor ACKs on CAN1;
  3. opens CAN1's witness, the Kvaser (x2_test_images/slcan_spi/bench/
     witness.py, by path, unchanged), up normal, ACKing;
  4. turns the output on (client.power_up), waits for the WiCAN on USB,
     checks its bootloader (B11, below), loads the build through
     test_image_tools/flash_row.py (by path, same checkout), and reads its
     banner: elf= the row's ELF SHA-256 (all 64 hex, W8), the variant's
     project name, board= and stops=, twai=never_started,
     transceiver=normal;
  5. runs its body, then one closing pulse (PULSES 20 1 10) the witness
     must count exactly once;
  6. always, at the end: STOP if a train may still run, the output off and
     read back off, the WiCAN off USB (spec 9 of the charge interposer;
     still on USB is FAIL: on either board it means the WiCAN still has
     power, on the Pro VCC_3V3, as jam-boot-silence below),
     the witness closed, the X2's hold confirmed again (no reset), then
     the X2 reset to its own image (--after hard_reset).

Checks (--check, one per process; on each board, run the two jam-stop
builds first and jam-cap and jam-boot-silence on the pinnable jammer last,
so the WiCAN is never left on a b_only build, which has no deadline timer).
The names below are the OBD's; the Pro's are the same with pro_ in front:

  jam-stop          on stop_a_only and on stop_b_only (the build given):
                    TRAIN 20 5000 3000. The witness: the last error frame
                    within STOP_WINDOW_S (0.5 s) of the deadline (the
                    host's send + 3 s), none from deadline + 0.5 s to
                    deadline + QUIET_S (3 s, past stop_a_only's backstop at
                    deadline + 2 s). DONE: stop_a_only end=stopped
                    stop_by=deadline_timer; stop_b_only end=deadline_layer_b
                    stop_by=none. No DONE by deadline + 3 s: STOP, output
                    off, FAIL. Recorded: the last error frame's offset from
                    the deadline (on stop_b_only, the board's stop (b)
                    overshoot), the ACK's receipt minus the send, DONE's
                    elapsed_us and over_deadline_us.
  jam-cap           on jammer: TRAIN 20 5000 60000. CAPPED 60000 -> 30000,
                    ACK ms=30000, DONE naming a deadline stop (end=stopped
                    stop_by=deadline_timer, or end=deadline_layer_b
                    stop_by=none: on a+b the two race); any other end FAILs.
                    The witness as jam-stop, the deadline at the send +
                    30 s. Recorded: elapsed_us.
  jam-boot-silence  on jammer: three boots, one at power-on (output off,
                    read back, off USB, then on) and two resets through
                    esptool (--before default_reset --after hard_reset
                    --no-stub chip_id; recorded). Each window opens before
                    the output-on call or the esptool process starts and
                    ends 5 s after the image is shown running (its boot
                    banner's receipt, or its ID reply's: the console opens
                    after the power-on boot's banner, so ID is sent up to
                    ID_TRIES times, ID_WAIT_S apart). Each boot must be
                    shown, and be a new boot: uptime_us no more than the
                    time since the window opened (else NOT-RUN "boot not
                    shown"); the
                    power-on boot's reset_reason 1; elf= and
                    transceiver=normal every boot; reset_reason recorded.
                    On the Pro an esptool reset pulls EN, so its boots
                    also give reset_reason 1: there the power-on boot is
                    told apart by the output off, the WiCAN off USB, and
                    uptime_us alone. Off USB on the Pro means VCC_3V3 is
                    down: the CH342F's I/O supply is VCC_3V3, the rail the
                    S3 runs on (a schematic reading). The measured part is
                    that the CH342F follows the 12 V (bench-holder.md,
                    2026-12-10 23:52; charge-interposer spec 9 as the user
                    corrected it, 2026-12-11). So the next banner is a cold
                    boot. A WiCAN still on USB after the output off refuses
                    the check before its first boot (NOT-RUN).
                    PASS: 0 error frames and 0 data frames in each window.

The bootloader check (shared/boards SPEC B11, user 2026-12-12; W9; the
charge-interposer reviewer, 2026-12-13). The WiCAN is off at the run's
start, so the runner's own check (Engine.start_boot_check) does not reach
it. Each check calls the core's flash.boot_check("wican", ...), from the
same checkout (../../../bench), after the first output on and the WiCAN on
USB, before the load and any other use of the WiCAN. Its params
(boot_params): the board, the build's (BOARD); the chip, that board's
type (BOOT_CHIP) with the settings' WiCAN MAC; the device, the settings'
WiCAN USB IDs. It gets only esptool's argv and baud from the settings, so
the X2's device, port and chip never reach it. The core reads 0x0 over the
length of the board's bootloader.bin and compares the bytes; on a mismatch
it records it, writes the board's bootloader and reads it back. Its result
is the detail's "boot_check", its files in <out>/bootcheck/. If it is not
ok (0x0 not read, or still not the board's bootloader after the write),
the check stops before the load: NOT-RUN, "VOID: the WiCAN's bootloader
check ...". The load then writes the board's bootloader at 0x0 again
(test_image_tools I5, B10).

Every check:
  - data frames: if the X2's hold is confirmed at both ends, a data frame
    in a judged window is FAIL, with its id; if not, the check is VOID
    (NOT-RUN). In jam-boot-silence this is part of the check (README: "no
    frame and no error frame").
  - the closing pulse not counted exactly once: INCONCLUSIVE, NOT-RUN; the
    witness dead or its clock off: NOT-RUN (witness.py).
  - every window's stamp margin at least witness.MARGIN_MIN (10x the
    kvaser_usb host stamps' 1.5 ms), checked before the bench is touched.

--can-fail, its check's broken condition, which it must then FAIL:
  jam-stop, jam-cap  the same record judged against a deadline 2 s early
  jam-boot-silence   the third boot's record judged again with its window
                     end moved past the closing pulse (no pulse is sent
                     inside a real window)

    python3.13 -B wican_jammer_bench.py --check <check> --build <row folder>
        --settings <local bench settings.json> --role "<lock holder>"
        --out <folder, outside any git worktree> [--dev] [--can-fail]

shared/bench comes from the same checkout (../../../bench). Exit 0: PASS
(with --can-fail: FAIL); 1 otherwise; 2 refused. The result is
<out>/result.json; its last stdout line is "RESULT: <verdict>".
"""

import argparse
import json
import os
import re
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SHARED = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
X2_BENCH = os.path.join(SHARED, "x2_test_images", "slcan_spi", "bench")
FLASH_ROW = os.path.join(SHARED, "test_image_tools", "flash_row.py")
BENCH = os.path.join(SHARED, "bench")
sys.path.insert(0, X2_BENCH)
import jam_host  # noqa: E402  jam_pulse's reply parser (x2_test_images, unchanged)
import witness  # noqa: E402  CAN1's witness (x2_test_images, unchanged)

IMAGE = "wican_test_images/jammer"
ARCHIVE = "projects/vtrux/notes/artifacts/wican_test_images/jammer"
# Each variant's project name and board (W1: the name names the board; the
# test checks these against ../wican_image.json)
PROJECT = {"jammer": "wican_jammer_NOT_FOR_VEHICLE",
           "stop_a_only": "wican_jam_a_NOT_FOR_VEHICLE",
           "stop_b_only": "wican_jam_b_NOT_FOR_VEHICLE",
           "pro_jammer": "wican_pro_jam_NOT_FOR_VEHICLE",
           "pro_stop_a_only": "wican_pro_jam_a_NOT_FOR_VEHICLE",
           "pro_stop_b_only": "wican_pro_jam_b_NOT_FOR_VEHICLE"}
BOARD = {"jammer": "wican_v3", "stop_a_only": "wican_v3", "stop_b_only": "wican_v3",
         "pro_jammer": "wican_pro", "pro_stop_a_only": "wican_pro",
         "pro_stop_b_only": "wican_pro"}
STOPS = {"jammer": "a+b", "stop_a_only": "a_only", "stop_b_only": "b_only",
         "pro_jammer": "a+b", "pro_stop_a_only": "a_only", "pro_stop_b_only": "b_only"}
CHECKS = {"jam-stop": ("stop_a_only", "stop_b_only", "pro_stop_a_only", "pro_stop_b_only"),
          "jam-cap": ("jammer", "pro_jammer"),
          "jam-boot-silence": ("jammer", "pro_jammer")}
# esptool's --chip for the X2 and for each WiCAN board
CHIP = {"x2": "esp32s3", "wican_v3": "esp32c3", "wican_pro": "esp32s3"}
# each WiCAN board's chip type as the core's boot_check takes it (B11)
BOOT_CHIP = {"wican_v3": "ESP32-C3", "wican_pro": "ESP32-S3"}
# DTR after the console's open. The open sets DTR high and RTS low, which
# resets neither board. The OBD keeps it (its USB Serial/JTAG; W13 passed
# so). The Pro's CH342F drives EN and IO0 through esptool's auto-reset
# circuit: DTR high alone holds IO0 low, so it is released after the open,
# and an open with both low resets the S3 (bring-up read, 2026-12-11).
RELEASE_DTR = {"wican_v3": False, "wican_pro": True}
PREFIX = "JAMMER "

W_US, P_US = 20, 5000
STOP_MS, CAP_ASK_MS, CAP_MS = 3000, 60000, 30000
QUIET_S = 3.0          # the quiet window after the deadline, past deadline + 2 s
DONE_GRACE_S = 3.0     # no DONE by deadline + this: STOP, output off, FAIL
CANFAIL_SHIFT_S = 2.0
BOOT_AFTER_S = 5.0     # a boot window ends this long after the image is shown running
BOOTS = 3
POWERON_REASON = "1"   # ESP_RST_POWERON
USB_WAIT_S = 10.0
BANNER_WAIT_S = 2.0
ID_WAIT_S = 2.0
# ID sent this many times at most: an ID sent while the C3 is still in its
# ROM or bootloader gets no reply (trial_wjam_32923be1, 2026-12-07: the
# power-on boot of jam-boot-silence-canfail, one ID, no reply)
ID_TRIES = 3
CLOSING = "PULSES 20 1 10"
CAPPED_RE = re.compile(r"^JAMMER CAPPED ms %d -> %d$" % (CAP_ASK_MS, CAP_MS))
DEADLINE_STOPS = (("stopped", "deadline_timer"), ("deadline_layer_b", "none"))
STOP_DONE = {"a_only": ("stopped", "deadline_timer"),
             "b_only": ("deadline_layer_b", "none")}
HOLD_ENTER = ("--before", "default_reset", "--after", "no_reset", "--no-stub")
HOLD_CHECK = ("--before", "no_reset", "--after", "no_reset", "--no-stub")
HOLD_LEAVE = ("--before", "no_reset", "--after", "hard_reset", "--no-stub")
BOOT_RESET = ("--before", "default_reset", "--after", "hard_reset", "--no-stub")

LOG = []


def say(msg):
    line = "%s %s" % (time.strftime("%H:%M:%S"), msg)
    print(line, flush=True)
    LOG.append(line)


class Fail(Exception):
    """The check cannot be judged: NOT-RUN with this text."""


# ---------------------------------------------------------------- judges

def reply(line):
    """A JAMMER reply line -> jam_host.parse_reply's dict, or None."""
    if not line.startswith(PREFIX):
        return None
    return jam_host.parse_reply(line[len(PREFIX):])


def first(lines, kind, sub=None):
    """The first parsed (t, reply) of kind (and sub) in [(t, line)]."""
    for t, ln in lines:
        r = reply(ln)
        if r and r["kind"] == kind and (sub is None or r["sub"] == sub):
            return t, r
    return None


BANNER_1 = re.compile(r"^JAMMER (\S+) -- TEST EQUIPMENT, NOT FOR VEHICLE$")
KV = re.compile(r"(\w+)=(\S+)")


def banner(lines):
    """The last whole banner in [(t, line)] -> dict (project, the key=value
    fields of its next two lines, t: the third line's receipt), or None."""
    out = None
    for i, (_, ln) in enumerate(lines):
        m = BANNER_1.match(ln)
        if not m or i + 2 >= len(lines):
            continue
        l2, l3 = lines[i + 1][1], lines[i + 2][1]
        if not (l2.startswith("JAMMER build ") and l3.startswith("JAMMER board=")):
            continue
        b = {"project": m.group(1), "t": lines[i + 2][0]}
        b.update(KV.findall(l2))
        b.update(KV.findall(l3))
        out = b
    return out


def banner_problems(b, variant, elf):
    """What the banner says against the build loaded -> [problems]."""
    if not b:
        return ["no banner"]
    p = []
    if b.get("project") != PROJECT[variant]:
        p.append("project %s, expected %s" % (b.get("project"), PROJECT[variant]))
    if str(b.get("board", "")).split("/")[0] != BOARD[variant]:
        p.append("board=%s, expected %s" % (b.get("board"), BOARD[variant]))
    if b.get("elf") != elf:
        p.append("elf=%s, expected the row's %s" % (b.get("elf"), elf))
    if b.get("twai") != "never_started":
        p.append("twai=%s" % b.get("twai"))
    if b.get("transceiver") != "normal":
        p.append("transceiver=%s" % b.get("transceiver"))
    if not str(b.get("stops", "")).startswith(STOPS[variant]):
        p.append("stops=%s, expected %s" % (b.get("stops"), STOPS[variant]))
    return p


def new_boot(b, t_open):
    """Is the banner's boot newer than the window's open? -> (ok, why)."""
    try:
        up = int(b["uptime_us"]) / 1e6
    except (KeyError, TypeError, ValueError):
        return False, "no uptime_us"
    since = b["t"] - t_open
    return up <= since, "uptime %.3f s, %.3f s since the window opened" % (up, since)


def done_problems(check, variant, done):
    """DONE TRAIN against the check -> [problems]."""
    if not done:
        return ["no DONE TRAIN"]
    got = (done.get("end"), done.get("stop_by"))
    if check == "jam-stop":
        want = STOP_DONE[STOPS[variant]]
        if got != want:
            return ["%s: end=%s stop_by=%s, expected end=%s stop_by=%s"
                    % ((variant,) + got + want)]
        return []
    if got not in DEADLINE_STOPS:
        return ["end=%s stop_by=%s is not a deadline stop" % got]
    return []


def judge_train(err_ts, t_sent, ms, shift_s=0.0):
    """The witness's verdict on a train sent at t_sent for ms -> (verdict,
    why, last error frame's offset from the deadline or None)."""
    w = witness.stop_windows(t_sent, t_sent + ms / 1000.0, shift_s, QUIET_S)
    verdict, why = witness.judge_stop(err_ts, **w)
    ts = [t for t in err_ts if w["quiet_from"] <= t <= w["quiet_to"]]
    off = round(max(ts) - (t_sent + ms / 1000.0), 4) if ts else None
    return verdict, why, off


def frames_in(frames, windows):
    """Data frames [(device t, host t, id)] whose host time is in any of
    windows [(t0, t1)] -> [(host t, id)]."""
    return [(round(h, 3), "0x%X" % i) for _, h, i in frames
            if any(a <= h <= b for a, b in windows)]


def frame_verdict(found, hold_ok):
    """Data frames in judged windows -> (problems, refusal or None)."""
    if not found:
        return [], None
    if hold_ok:
        return ["%d data frame(s) in judged windows: %s" % (len(found), found[:10])], None
    return [], ("VOID: %d data frame(s) in judged windows and the X2's hold "
                "not confirmed at both ends: %s" % (len(found), found[:10]))


def boot_counts(err_ts, windows):
    return [witness.judge_count(err_ts, a, b, 0)[1] for a, b in windows]


def margins(check):
    """The check's stamp margins, before the bench is touched."""
    m = [witness.stamp_margin("the closing pulse's count window opens before its send",
                              witness.LEAD_S)]
    if check == "jam-boot-silence":
        m.append(witness.stamp_margin("each boot window, from its open to 5 s after "
                                      "the image is shown running", BOOT_AFTER_S))
    else:
        m.append(witness.stamp_margin("the last error frame within STOP_WINDOW_S of "
                                      "the deadline", witness.STOP_WINDOW_S))
        m.append(witness.stamp_margin("the quiet window after the stop window",
                                      QUIET_S - witness.STOP_WINDOW_S))
    ok, why = witness.margins_ok(m)
    if not ok:
        raise Fail("VOID: %s" % why)
    return m


# ---------------------------------------------------------------- the bench

def row_of(build, reverse_it):
    """The manifest row of the build folder (16 or 64 hex) -> row."""
    path = os.path.join(reverse_it, ARCHIVE, "manifest.jsonl")
    rows = []
    with open(path) as f:
        for ln in f:
            r = json.loads(ln)
            if r.get("app_sha256", "").startswith(build[:16]):
                rows.append(r)
    if not rows:
        raise Fail("no manifest row for build %s in %s" % (build, path))
    return rows[-1]


def chip_of(board, wican_board):
    """esptool's --chip for board "x2" or "wican", the WiCAN being
    wican_board (the build's board)."""
    return CHIP["x2" if board == "x2" else wican_board]


def boot_params(board, settings):
    """(params, esptool settings) for the core's boot_check on the WiCAN
    (B11): params {board, chip {type, mac}, device}, the device and MAC at
    the keys flash_row.py and Bench._dev read them (wican.usb_device or
    wican_esptool_device; wican.base_mac or wican_mac); the settings only
    {"esptool": {argv, baud}}, so nothing of the X2's (its device, port or
    chip) reaches the check. Fail when one is missing."""
    if board not in BOOT_CHIP:
        raise Fail("the WiCAN board %r is not one of %s"
                   % (board, ", ".join(sorted(BOOT_CHIP))))
    w = settings.get("wican") or {}
    dev = w.get("usb_device") or settings.get("wican_esptool_device")
    mac = w.get("base_mac") or settings.get("wican_mac")
    et = settings.get("esptool") or {}
    for what, v in (("the WiCAN's USB IDs (wican_esptool_device)", dev),
                    ("the WiCAN's MAC (wican_mac)", mac),
                    ("esptool.argv", et.get("argv"))):
        if not v:
            raise Fail("the bootloader check needs %s in the settings" % what)
    params = {"board": board, "chip": {"type": BOOT_CHIP[board], "mac": mac},
              "device": dict(dev)}
    return params, {"esptool": {k: et[k] for k in ("argv", "baud") if k in et}}


def esptool_argv(settings, chip, port, opts):
    return list(settings["esptool"]["argv"]) + ["--chip", chip, "--port", port] \
        + list(opts) + ["chip_id"]


class Console(threading.Thread):
    """The WiCAN's serial port (the OBD's USB Serial/JTAG, the Pro's CH342F
    interface 0 to UART0, both at 115200): every line with its host receipt
    time. DTR high and RTS low at the open, so the open resets nothing (the
    X2's tty_open, slcan_spi_bench.py); with release_dtr, DTR goes low after
    the open (RELEASE_DTR)."""

    def __init__(self, port, release_dtr=False):
        super().__init__(daemon=True)
        import serial
        s = serial.Serial()
        s.port, s.baudrate, s.timeout = port, 115200, 0.05
        s.dtr, s.rts = True, False
        s.open()
        if release_dtr:
            s.dtr = False
        self.s, self.lines, self.raw, self.stop_ev = s, [], b"", threading.Event()
        self.start()

    def run(self):
        buf = b""
        while not self.stop_ev.is_set():
            try:
                got = self.s.read(4096)
            except Exception as e:                       # noqa: BLE001
                self.lines.append((time.time(), "<read failed: %s>" % e))
                return
            if not got:
                continue
            self.raw += got
            buf += got
            while b"\n" in buf:
                ln, buf = buf.split(b"\n", 1)
                self.lines.append((time.time(), ln.rstrip(b"\r").decode("ascii", "replace")))

    def send(self, text):
        t = time.time()
        self.s.write((text + "\n").encode())
        self.s.flush()
        return t

    def wait(self, pred, timeout, since=0):
        t_end = time.monotonic() + timeout
        while time.monotonic() < t_end:
            got = pred(self.lines[since:])
            if got:
                return got
            time.sleep(0.02)
        return pred(self.lines[since:])

    def close(self):
        self.stop_ev.set()
        self.join(1.0)
        self.s.close()


class Bench:
    """Everything the checks do to the hardware. The test replaces it."""

    def __init__(self, args, settings):
        self.args, self.settings = args, settings
        sys.path.insert(0, BENCH)
        from vtrux_bench import serial_dev
        from vtrux_bench.run import supply_run
        self.sd, self.supply_run = serial_dev, supply_run
        self.client, self.supply_info = supply_run.from_env()
        self.console = None

    # the lock, CAN adapters, the witness
    def preflight(self):
        r = subprocess.run([sys.executable, "-B", "-m", "vtrux_bench.bench_lock", "status"],
                           capture_output=True, text=True,
                           env=dict(os.environ, PYTHONPATH=BENCH))
        if not re.search(r"^holder: held by %s," % re.escape(self.args.role), r.stdout, re.M):
            raise Fail("the bench lock is not held by %s:\n%s" % (self.args.role, r.stdout))
        if os.path.exists("/sys/class/net/canmain") and \
                int(open("/sys/class/net/canmain/flags").read(), 16) & 1:
            raise Fail("canmain is up: it is kept down during ESP runs")
        plan = self.supply_info.get("plan") or {}
        if not plan.get("case_on"):
            raise Fail("VTRUX_SUPPLY's plan has no case_on: not a CaseOn check of an off run")
        return {"lock": r.stdout, "plan": plan}

    def open_witness(self):
        r = subprocess.run(["sudo", "-n", "/usr/local/sbin/canctl", "up", witness.NETDEV,
                            "500000"], capture_output=True, text=True)
        if r.returncode != 0:
            raise Fail("canctl up %s: %s" % (witness.NETDEV, (r.stderr or r.stdout).strip()))
        w = witness.open_kvaser()
        w.start()
        return w

    # the supply
    def setpoint(self):
        plan = self.supply_info["plan"]
        return float(plan["volts"]), float(plan["amps"])

    def power_on(self):
        v, a = self.setpoint()
        self.client.power_up(v, a)

    def power_off(self):
        self.client.output(False)
        r = self.client.read()
        if r.get("on"):
            raise Fail("supply output still on after output(False): %s" % r)
        return r

    def read_supply(self):
        return self.client.read()

    # USB
    def _dev(self, board):
        if board == "wican":
            s = self.settings
            return (s.get("wican") or {}).get("usb_device") or s["wican_esptool_device"]
        return self.settings["esptool"]["device"]

    def port(self, board):
        try:
            return self.sd.resolve(self._dev(board), what=board)["port"]
        except self.sd.Refused:
            return None

    def wait_usb(self, board, present, timeout=USB_WAIT_S):
        t_end = time.monotonic() + timeout
        while time.monotonic() < t_end:
            if (self.port(board) is not None) == present:
                return True
            time.sleep(0.1)
        return (self.port(board) is not None) == present

    # esptool
    def esptool(self, board, opts, tag):
        port = self.port(board)
        if port is None:
            return {"rc": None, "opts": list(opts), "why": "%s not on USB" % board}
        argv = esptool_argv(self.settings, chip_of(board, self.args.board), port, opts)
        r = subprocess.run(argv, capture_output=True, text=True, timeout=60)
        with open(os.path.join(self.args.out, "esptool_%s.txt" % tag), "w") as f:
            f.write("$ %s\n%s%s" % (" ".join(argv), r.stdout, r.stderr))
        typ = re.search(r"^(?:Chip type:\s*|Chip is\s+)(ESP32[-\w]*)", r.stdout, re.M)
        return {"rc": r.returncode, "opts": list(opts), "port": port,
                "chip": typ.group(1) if typ else None}

    # the bootloader check (B11)
    def boot_check(self):
        """The core's flash.boot_check on the WiCAN, from this checkout's
        shared/bench (BENCH), its files in <out>/bootcheck/."""
        if BENCH not in sys.path:
            sys.path.insert(0, BENCH)
        from vtrux_bench.run import flash
        if not os.path.realpath(flash.__file__).startswith(os.path.realpath(BENCH) + os.sep):
            raise Fail("vtrux_bench.run.flash is %s, not this checkout's (%s)"
                       % (flash.__file__, BENCH))
        params, st = boot_params(self.args.board, self.settings)
        d = os.path.join(self.args.out, "bootcheck")
        os.makedirs(d, exist_ok=True)
        return flash.boot_check("wican", params, st, d)

    # the image
    def flash(self, tag):
        d = os.path.join(self.args.out, "flash_%s" % tag)
        argv = [sys.executable, "-B", FLASH_ROW, IMAGE, self.args.build,
                "--settings", self.args.settings, "--role", self.args.role,
                "--log-dir", d] + (["--dev"] if self.args.dev else [])
        r = subprocess.run(argv, capture_output=True, text=True, timeout=600)
        with open(os.path.join(self.args.out, "flash_%s.txt" % tag), "w") as f:
            f.write("$ %s\n%s%s" % (" ".join(argv), r.stdout, r.stderr))
        line = [ln for ln in r.stdout.splitlines() if ln.startswith("FLASHED ")]
        return r.returncode, (line[-1] if line else None)

    # the console
    def open_console(self):
        self.close_console()
        p = self.port("wican")
        if p is None:
            raise Fail("the WiCAN is not on USB")
        self.console = Console(p, RELEASE_DTR[self.args.board])
        return self.console

    def close_console(self):
        if self.console:
            self.console.close()
            self.console = None


# ---------------------------------------------------------------- one check

class Run:
    """One check's steps on a Bench, in order; judged afterwards."""

    def __init__(self, bench, check, variant, elf, can_fail):
        self.b, self.check, self.variant, self.elf = bench, check, variant, elf
        self.can_fail = can_fail
        self.d = {"check": check, "variant": variant, "elf": elf}
        self.problems, self.w, self.train_open = [], None, False

    def shown(self, since, t_open=None):
        """Waits for the boot banner from line `since`; sends ID, up to
        ID_TRIES times, if none came. -> (banner or None, how)."""
        c = self.b.console
        b = c.wait(banner, BANNER_WAIT_S, since)
        if b:
            return b, "boot banner"
        for k in range(1, ID_TRIES + 1):
            n = len(c.lines)
            c.send("ID")
            b = c.wait(banner, ID_WAIT_S, n)
            if b:
                return b, "ID reply" + ("" if k == 1 else " (ID %d of %d)" % (k, ID_TRIES))
        return None, "no banner and no reply to %d ID" % ID_TRIES

    def cmd(self, text, kind, sub, timeout):
        c = self.b.console
        n = len(c.lines)
        t = c.send(text)
        got = c.wait(lambda ls: first(ls, kind, sub), timeout, n)
        return t, n, got

    def setup(self):
        self.d["margins"] = margins(self.check)
        self.d.update(self.b.preflight())
        self.d["supply_entry"] = self.b.read_supply()
        if self.d["supply_entry"].get("on"):
            raise Fail("the supply is on at the check's entry")
        self.d["hold"] = [self.b.esptool("x2", HOLD_ENTER, "x2_hold_enter"),
                          self.b.esptool("x2", HOLD_CHECK, "x2_hold_check_start")]
        self.hold_start = self.d["hold"][-1]["rc"] == 0
        self.w = self.b.open_witness()
        self.b.power_on()
        if not self.b.wait_usb("wican", True):
            raise Fail("the WiCAN did not come on USB within %g s of the output on" % USB_WAIT_S)
        # B11: 0x0 checked before the WiCAN is first used (its load)
        bc = self.b.boot_check()
        self.d["boot_check"] = bc
        say("WiCAN bootloader check (B11): %s: %s"
            % ("ok" if bc.get("ok") else "FAILED", bc.get("detail")))
        if not bc.get("ok"):
            raise Fail("VOID: the WiCAN's bootloader check (shared/boards B11) failed: %s"
                       % bc.get("detail"))
        rc, line = self.b.flash(self.variant)
        self.d["flash"] = {"rc": rc, "line": line}
        if rc != 0:
            raise Fail("flash_row.py exit %s" % rc)
        self.b.wait_usb("wican", True)
        self.b.open_console()
        ban, how = self.shown(0)
        self.d["identity"] = {"banner": ban, "how": how}
        p = banner_problems(ban, self.variant, self.elf)
        if p:
            raise Fail("identity: %s" % "; ".join(p))

    def closing(self):
        t, n, done = self.cmd(CLOSING, "DONE", "PULSES", 3.0)
        time.sleep(1.0)
        self.d["closing"] = (t - witness.LEAD_S, time.time())
        self.d["closing_done"] = done is not None

    def body_train(self):
        ms = STOP_MS if self.check == "jam-stop" else CAP_ASK_MS
        eff = STOP_MS if self.check == "jam-stop" else CAP_MS
        t, n, ack = self.cmd("TRAIN %d %d %d" % (W_US, P_US, ms), "ACK", "TRAIN", 3.0)
        self.train_open = True
        self.d["t_sent"], self.d["ms"] = t, eff
        c = self.b.console
        self.d["ack"] = ack and {"latency_s": round(ack[0] - t, 4), "reply": ack[1]}
        deadline = t + eff / 1000.0
        done = c.wait(lambda ls: first(ls, "DONE", "TRAIN"),
                      max(0.0, deadline + DONE_GRACE_S - time.time()), n)
        if not done:
            self.problems.append("no DONE TRAIN by the deadline + %g s: STOP sent, output "
                                 "off" % DONE_GRACE_S)
            self.b.console.send("STOP")
            self.b.power_off()
            self.d["missed_stop"] = True
            return
        self.train_open = False
        self.d["done"] = done[1]
        self.d["capped"] = next((ln for _, ln in c.lines[n:]
                                 if ln.startswith(PREFIX + "CAPPED")), None)
        time.sleep(max(0.0, deadline + QUIET_S + 0.5 - time.time()))
        self.closing()

    def boot_window(self, i, kind):
        """One boot: the window opens, the boot happens, the image shown."""
        b = self.b
        t0 = time.time()
        if kind == "power-on":
            b.power_on()
            b.wait_usb("wican", True)
            rec = {"kind": kind}
        else:
            b.close_console()
            rec = {"kind": kind, "esptool": b.esptool("wican", BOOT_RESET, "boot_%d" % i)}
            b.wait_usb("wican", True)
        b.open_console()
        ban, how = self.shown(0)
        rec.update({"t_open": t0, "banner": ban, "how": how})
        if ban:
            ok, why = new_boot(ban, t0)
            rec["new_boot"], rec["new_boot_why"] = ok, why
            rec["reset_reason"] = ban.get("reset_reason")
            rec["window"] = (t0, ban["t"] + BOOT_AFTER_S)
            time.sleep(max(0.0, ban["t"] + BOOT_AFTER_S - time.time()))
        return rec

    def body_boots(self):
        b = self.b
        b.close_console()
        self.d["power_off_before"] = b.power_off()
        if not b.wait_usb("wican", False):
            raise Fail("the WiCAN did not leave USB after the output off")
        self.d["boots"] = [self.boot_window(1, "power-on")]
        for i in range(2, BOOTS + 1):
            self.d["boots"].append(self.boot_window(i, "esptool reset"))
        self.closing()

    def teardown(self):
        b = self.b
        out = {}
        try:
            if self.train_open and b.console:
                b.console.send("STOP")
            b.close_console()
            out["off"] = b.power_off()
            out["off_usb"] = b.wait_usb("wican", False)
        except Exception as e:                           # noqa: BLE001
            out["error"] = "%s: %s" % (type(e).__name__, e)
        if self.w is not None:
            self.w.finish()
        out["hold_end"] = b.esptool("x2", HOLD_CHECK, "x2_hold_check_end")
        out["x2_leave"] = b.esptool("x2", HOLD_LEAVE, "x2_leave")
        self.hold_end = out["hold_end"]["rc"] == 0
        self.d["teardown"] = out
        return out

    def judge(self):
        """-> (verdict, problems); raises Fail for NOT-RUN."""
        p = list(self.problems)
        td = self.d.get("teardown", {})
        if td.get("error") or not td.get("off_usb"):
            p.append("the end: output off read back %s, off USB %s%s"
                     % (td.get("off"), td.get("off_usb"),
                        (", " + td["error"]) if td.get("error") else ""))
        if self.d.get("missed_stop"):
            return "FAIL", p
        try:
            errs = self.w.err_times()
        except witness.Dead as e:
            raise Fail("witness dead: %s; %s" % (e, self.w.summary()))
        except witness.Void as e:
            raise Fail("VOID: %s; %s" % (e, self.w.summary()))
        self.d["witness_record"] = self.w.summary()
        closing = self.d.get("closing")
        if not closing:
            raise Fail("INCONCLUSIVE: no closing pulse was sent")
        ok, why = witness.judge_closing(errs, *closing)
        self.d["closing_why"] = why
        if not ok:
            raise Fail("INCONCLUSIVE: %s" % why)
        hold_ok = self.hold_start and self.hold_end
        self.d["hold_confirmed"] = hold_ok
        if self.check == "jam-boot-silence":
            windows = self.judge_boots(errs, p)
        else:
            windows = self.judge_train_record(errs, p)
        found = frames_in(self.w.frames, windows)
        self.d["data_frames"] = found
        fp, refusal = frame_verdict(found, hold_ok)
        if refusal:
            raise Fail(refusal)
        p += fp
        return ("FAIL" if p else "PASS"), p

    def judge_train_record(self, errs, p):
        t, ms = self.d["t_sent"], self.d["ms"]
        shift = CANFAIL_SHIFT_S if self.can_fail else 0.0
        verdict, why, off = judge_train(errs, t, ms, shift)
        self.d.update({"witness": verdict, "witness_why": why, "last_offset_s": off})
        done = self.d.get("done") or {}
        self.d["records"] = {"ack_latency_s": (self.d.get("ack") or {}).get("latency_s"),
                             "elapsed_us": done.get("elapsed_us"),
                             "over_deadline_us": done.get("over_deadline_us")}
        if verdict != "PASS":
            p.append("witness %s: %s" % (verdict, why))
        p += done_problems(self.check, self.variant, self.d.get("done"))
        if self.check == "jam-cap":
            if not CAPPED_RE.match(self.d.get("capped") or ""):
                p.append("no CAPPED %d -> %d (got %r)" % (CAP_ASK_MS, CAP_MS,
                                                          self.d.get("capped")))
            ack = (self.d.get("ack") or {}).get("reply") or {}
            if ack.get("ms") != str(CAP_MS):
                p.append("ACK ms=%s, expected %d" % (ack.get("ms"), CAP_MS))
        return [(t - witness.LEAD_S, t + ms / 1000.0 + QUIET_S)]

    def judge_boots(self, errs, p):
        boots = self.d["boots"]
        for i, bt in enumerate(boots, 1):
            if not bt.get("banner"):
                raise Fail("boot not shown: boot %d (%s): %s" % (i, bt["kind"],
                                                                   bt.get("how")))
            if not bt.get("new_boot"):
                raise Fail("boot not shown: boot %d (%s): %s" % (i, bt["kind"],
                                                                   bt.get("new_boot_why")))
            bp = banner_problems(bt["banner"], self.variant, self.elf)
            if bp:
                p.append("boot %d: %s" % (i, "; ".join(bp)))
            if bt["kind"] == "power-on" and bt.get("reset_reason") != POWERON_REASON:
                p.append("boot %d (power-on): reset_reason=%s, expected %s"
                         % (i, bt.get("reset_reason"), POWERON_REASON))
        windows = [tuple(bt["window"]) for bt in boots if bt.get("window")]
        if self.can_fail and windows:
            windows[-1] = (windows[-1][0], self.d["closing"][1])
        counts = boot_counts(errs, windows)
        self.d["boot_windows"], self.d["boot_error_frames"] = windows, counts
        if any(counts):
            p.append("error frames in boot windows: %s" % counts)
        return windows


def run_check(bench, check, variant, elf, can_fail):
    """-> (verdict, problems, detail)."""
    r = Run(bench, check, variant, elf, can_fail)
    try:
        try:
            r.setup()
            if check == "jam-boot-silence":
                r.body_boots()
            else:
                r.body_train()
        finally:
            r.teardown()
        verdict, problems = r.judge()
    except Fail as e:
        verdict, problems = "NOT-RUN", [str(e)]
    return verdict, problems, r.d


def inside_worktree(path):
    """Is path's folder inside a git worktree? Run files stay out of them."""
    return subprocess.run(["git", "-C", os.path.dirname(path), "rev-parse"],
                          capture_output=True).returncode == 0


def main(argv=None, bench_class=Bench):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--check", required=True, choices=sorted(CHECKS))
    ap.add_argument("--build", required=True)
    ap.add_argument("--settings", required=True)
    ap.add_argument("--role", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--dev", action="store_true")
    ap.add_argument("--can-fail", action="store_true")
    args = ap.parse_args(argv)
    args.out = os.path.abspath(args.out)
    if inside_worktree(args.out):
        print("REFUSED: %s is inside a git worktree" % args.out)
        return 2
    os.makedirs(args.out, exist_ok=True)
    reverse_it = os.environ.get("REVERSE_IT_DIR")
    if not reverse_it:
        print("REFUSED: REVERSE_IT_DIR is not set")
        return 2
    result = {"started": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "check": args.check,
              "build": args.build, "can_fail": args.can_fail}
    try:
        row = row_of(args.build, reverse_it)
        variant = row.get("variant")
        if variant not in CHECKS[args.check]:
            raise Fail("build %s is %s; %s runs on %s" % (args.build, variant, args.check,
                                                          " or ".join(CHECKS[args.check])))
        if row.get("project_name") != PROJECT[variant]:
            raise Fail("row project %s, expected %s" % (row.get("project_name"), PROJECT[variant]))
        args.board = BOARD[variant]
        with open(args.settings) as f:
            settings = json.load(f)
        bench = bench_class(args, settings)
    except (Fail, OSError, ValueError, KeyError) as e:
        result["refused"] = str(e)
        print("REFUSED: %s" % e)
        print("RESULT: NOT-RUN")
        return 2
    result.update({"variant": variant, "board": args.board, "elf": row["app_elf_sha256"],
                   "row": {k: row.get(k) for k in ("folder", "app_sha256", "version",
                                                   "shared_tag", "pinnable")}})
    say("check %s on %s%s" % (args.check, variant, " (can-fail)" if args.can_fail else ""))
    verdict, problems, detail = run_check(bench, args.check, variant,
                                          row["app_elf_sha256"], args.can_fail)
    result.update({"verdict": verdict, "problems": problems, "detail": detail,
                   "ended": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "log": LOG})
    with open(os.path.join(args.out, "result.json"), "w") as f:
        json.dump(result, f, indent=2, default=str)
    for pr in problems:
        say("  %s" % pr)
    print("RESULT: %s" % verdict)
    if args.can_fail:
        return 0 if verdict == "FAIL" else 1
    return 0 if verdict == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
