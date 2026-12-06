#!/usr/bin/env python3
"""An OTA upload cut part way, then the device's next boot and two full uploads: spec 12.4's
"a power cut during an OTA upload" (added 2026-11-30, user; spec 9.1, 9.2), and its rehearsal.
Gen-inhibit tester, 2026-11-30 (the auto-arm supply batch, accepted by the gen-inhibit
reviewer the same day).

Kinds (--kind):
  kill      the rehearsal, C1r (not a spec row: a rehearsal for our own testing, because the
            USB recovery is not set up yet; user, 2026-11-30). The upload of --other runs in
            a child process, which SIGKILLs itself once the device has ACKed --at of the
            image. Then POST /system_reboot. The child's death closes its socket in the
            kernel, as a client that crashes does.
  powercut  C1. The upload of --other runs here. Once the device has ACKed --at of the image,
            the bench supply's output goes off (the WiCAN's 12 V), for --off-s s, then
            power_up at the run's setpoint (read back, settled; DEVICES-SPEC K8). The supply
            client is VTRUX_SUPPLY's (the runner's child, K7), so the check is supply "cycles"
            in the suite. A refusal is reported to the runner (report_refusal): the check is
            then NOT-RUN, never FAIL.
Then, in both kinds:
  1. the page read until a new boot shows (wican_reboot.await_new_boot, with the hotspot's
     rejoin from GI_OTA_SETTINGS);
  2. a full upload of --other, and the page until its new boot;
  3. a full upload of --image back, and the page until its new boot.
The uploaded image is --other, never the running one, so a boot of the partial image would
show as a different elf_sha256.

Rows (each PASS or FAIL; REC is recorded, not judged):
  cut      the device ACKed --at of the image before the cut, within --upload-s s; for kill,
           the child died by SIGKILL; for powercut, the output read back off, then on.
  boot     after the cut: a new boot; elf_sha256 the image it ran before (--image), not
           --other; mode 0; for kill, reset_reason SW. For powercut the reset reason is REC.
  other    after the full upload of --other, a new boot runs --other: the device installed
           and booted it.
  back     after the full upload of --image, a new boot runs --image, mode 0.
  reply    REC: each full upload's reply (its status line, or how the connection ended).
           Row 27 judges the device's state, not the reply (Q27, user, 2026-12-06): the
           device starts its restart before it sends the 303, so a slow link can lose it.
  W14      REC: the longest ACK stall of each full upload (ota_failpaths_bench's judge).
Refused (exit 2, nothing sent) unless the page answers, in mode 0, running --image's
elf_sha256, and --other's differs. Exit 0 every row passes, 1 a row fails, 2 refused.
Reads /gen_inhibit only (page_state's fields), never /check_status or any config.
GI_WICAN_HOST ("host[:port]") overrides the device's address, for the test's fake.

    python3.13 -B upload_cut_probe.py --kind kill|powercut --image <running .bin>
        --other <another image .bin> --at 0.5 --out <record.json> [--off-s 3] [--wait 90]

Tested by test_upload_cut_probe.py on loopback, against a fake device and a fake supply.
"""
import argparse
import json
import os
import signal
import socket
import struct
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import image_elf_sha as IMG      # noqa: E402
import ota_failpaths_bench as FP  # noqa: E402
import page_state as PS          # noqa: E402
import wican_reboot as WR        # noqa: E402

KINDS = ("kill", "powercut")
SEG = 1436


def host_port():
    """The device's (host, port) from page_state.HOST ("host" or "host:port")."""
    h = PS.HOST
    if ":" in h:
        h, p = h.rsplit(":", 1)
        return h, int(p)
    return h, 80


def supply():
    """(client, info) from VTRUX_SUPPLY, through the pinned core's supply_run (gi_core_pin)."""
    import gi_wifi as GW
    GW.core_pin().use_bench()
    from vtrux_bench.run import supply_run as SR
    return SR.from_env(), SR


# ---------------------------------------------------------------- the upload --

def upload_until(data, frac, on_reached, timeout=120.0, sndbuf=16384):
    """POST data as an OTA upload, and call on_reached(sock, state) once the device has ACKed
    the request head, the multipart head and frac of data. Returns the state: target and
    total bytes, the bytes ACKed when reached, epochs, and the sender's error if any."""
    host, port = host_port()
    body, pre = FP.multipart(data)
    head = FP.request_head(len(body), host)
    payload = head + body
    st = {"target": len(head) + pre + int(frac * len(data)), "total": len(payload),
          "image_len": len(data), "frac": frac, "reached": False}
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, sndbuf)
    s.settimeout(10)
    st["epoch_start"] = time.time()
    s.connect((host, port))
    err = []

    def sender():
        try:
            for i in range(0, len(payload), SEG):
                s.sendall(payload[i:i + SEG])
        except OSError as e:
            err.append("%s: %s" % (type(e).__name__, e))
    th = threading.Thread(target=sender, daemon=True)
    th.start()
    at = FP.wait_acked(s, st["target"], timeout)
    ti = FP.tcp_info(s)
    st.update(epoch_reached=at, acked=ti.get("bytes_acked"), sender_error=err[:1])
    if at is None:
        st["why"] = "the device had not ACKed %d bytes within %.0f s (%s ACKed)" % (
            st["target"], timeout, ti.get("bytes_acked"))
        s.close()
        return st
    st["reached"] = True
    on_reached(s, st)
    return st


def reset_close(s):
    """Close with a reset (SO_LINGER 0), so nothing blocks on unsent data."""
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        s.close()
    except OSError:
        pass


def client_main(a):
    """--client: the kill kind's child. Uploads --other, prints its state as one JSON line once
    --at is ACKed, then SIGKILLs itself. Exit 3 if --at was never reached."""
    data = open(a.other, "rb").read()

    def die(s, st):
        st["epoch_kill"] = time.time()
        print(json.dumps(st), flush=True)
        os.kill(os.getpid(), signal.SIGKILL)
    st = upload_until(data, a.at, die, timeout=a.upload_s)
    print(json.dumps(st), flush=True)
    return 3


def cut_kill(a):
    """The kill kind: the child, then POST /system_reboot. (row, t_event, record)."""
    argv = [sys.executable, "-B", os.path.abspath(__file__), "--client", "--kind", "kill",
            "--image", a.image, "--other", a.other, "--at", str(a.at), "--out", os.devnull,
            "--upload-s", str(a.upload_s)]
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=a.upload_s + 60)
        out, rc = p.stdout, p.returncode
    except subprocess.TimeoutExpired as e:
        out, rc = (e.stdout or b"").decode() if isinstance(e.stdout, bytes) else (e.stdout or ""), "timeout"
    lines = [ln for ln in out.splitlines() if ln.startswith("{")]
    st = json.loads(lines[-1]) if lines else {}
    rec = {"child": st, "child_rc": rc}
    rec["reboot_post"] = WR.post("/system_reboot", 8)
    t_event = time.time()
    ok = bool(st.get("reached")) and rc == -signal.SIGKILL
    row = ("cut", ok, "child %s at %s of %s bytes ACKed (target %s, --at %.2f), exit %s; then POST "
           "/system_reboot: %s" % ("killed" if rc == -signal.SIGKILL else "NOT killed", st.get("acked"),
                                   st.get("total"), st.get("target"), a.at, rc,
                                   rec["reboot_post"].get("status") or rec["reboot_post"].get("error")))
    return row, t_event, rec


def cut_power(a):
    """The powercut kind: off once --at is ACKed, --off-s s, then power_up. (row, t_event, record),
    or raises the supply's refusal (after report_refusal)."""
    (client, info), SR = supply()
    plan = info["plan"]
    rec = {"plan": plan}
    data = open(a.other, "rb").read()

    def cut(s, st):
        st["epoch_off_sent"] = time.time()
        try:
            r = client.output(False)
        except Exception as e:      # the supply's refusal: reported, the check NOT-RUN
            rec["off_error"] = "%s: %s" % (type(e).__name__, e)
            reset_close(s)
            raise
        st["epoch_off_done"] = time.time()
        rec["off"] = {"read_back": (r or {}).get("read_back")}
        reset_close(s)
    try:
        st = upload_until(data, a.at, cut, timeout=a.upload_s)
        rec["upload"] = st
        if not st.get("reached"):
            return ("cut", False, st.get("why")), time.time(), rec
        time.sleep(a.off_s)
        rec["epoch_on_sent"] = time.time()
        r = client.power_up(plan["volts"], plan["amps"])
        rec["epoch_on_done"] = time.time()
        rec["on"] = {"read_back": (r or {}).get("read_back") if isinstance(r, dict) else None}
    except Exception as e:
        if isinstance(e, (SR.SC.Refused, SR.SC.NotSettled, SR.SC.NotInForce)):
            SR.report_refusal(e)        # the runner makes the check NOT-RUN
        raise
    off_ok = (rec["off"]["read_back"] or {}).get("on") is False
    row = ("cut", off_ok, "output off at %s of %s bytes ACKed (target %s, --at %.2f), read back off %s; "
           "%.1f s off; power_up %s V, %s A done %.2f s after it was sent"
           % (st.get("acked"), st.get("total"), st.get("target"), a.at, off_ok, a.off_s, plan["volts"],
              plan["amps"], rec["epoch_on_done"] - rec["epoch_on_sent"]))
    return row, rec["epoch_on_done"], rec


# ---------------------------------------------------------------- the device --

def await_boot(before, t_event, a, rec_list):
    """The page until a boot later than before ((state, t0, t1)): (read or None, why, record)."""
    errors, rejoins = [], []
    select, how = WR.hotspot_select()
    after, why = WR.await_new_boot(before, t_event, a.wait, 1.0, 8.0, select, errors, rejoins)
    r = {"why": why, "page": after[0] if after else None, "s": round(time.time() - t_event, 1),
         "rejoin": how, "rejoins": rejoins, "errors": errors[-5:]}
    rec_list.append(r)
    return after, why, r


def full_upload(path, label, before, a, rec):
    """A full upload of path and the next boot: (rows, the boot's read or None). The row is
    judged on the device's state alone; the reply is recorded (Q27, user, 2026-12-06)."""
    data = open(path, "rb").read()
    want = IMG.read_desc(data)["elf_sha256"]
    host, port = host_port()
    try:
        up = FP.run_kind("full", data, host, port)
        jr = FP.judge(up, (0.0, 0.0), 2.0)
        up.pop("samples", None)
    except OSError as e:        # the device's state is still read, and judged
        up, jr = {"error": "%s: %s" % (type(e).__name__, e), "epoch_end": time.time()}, []
    rec[label] = {"upload": up, "judge": [list(r) for r in jr]}
    reply = up.get("status") or up.get("end") or up.get("error")
    rows = [("W14", None, "%s: %s" % (label, d)) for r, _, d in jr if r == "W14"]
    rows.append(("reply", None, "%s: the upload of %s: %s" % (label, os.path.basename(path), reply)))
    after, why, br = await_boot(before, up.get("epoch_end", time.time()), a, rec.setdefault("boots", []))
    pg = after[0] if after else {}
    ok = after is not None and pg.get("elf_sha256") == want
    if label == "back":
        ok = ok and pg.get("mode") == 0
    rows.append((label, ok, "upload of %s (reply recorded: %s); next boot: %s; runs %s... (want %s...), mode %s"
                 % (os.path.basename(path), reply, why if after is None else "seen",
                    str(pg.get("elf_sha256"))[:8], want[:8], pg.get("mode"))))
    return rows, after


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--kind", required=True, choices=KINDS)
    ap.add_argument("--image", required=True, help="the image the device runs")
    ap.add_argument("--other", required=True, help="another image: the one uploaded")
    ap.add_argument("--at", type=float, required=True, help="the fraction ACKed at the cut")
    ap.add_argument("--out", required=True)
    ap.add_argument("--off-s", type=float, default=3.0)
    ap.add_argument("--wait", type=float, default=90.0)
    ap.add_argument("--upload-s", type=float, default=120.0)
    ap.add_argument("--client", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    if a.client:
        return client_main(a)
    try:
        dimg = IMG.read_desc(open(a.image, "rb").read())
        doth = IMG.read_desc(open(a.other, "rb").read())
    except (OSError, ValueError) as e:
        print("REFUSED: an image: %s" % e)
        return 2
    if dimg["elf_sha256"] == doth["elf_sha256"]:
        print("REFUSED: --other is the same image as --image (%s...)" % dimg["elf_sha256"][:8])
        return 2
    if not 0.0 < a.at < 1.0:
        print("REFUSED: --at %s is not strictly between 0 and 1" % a.at)
        return 2
    errors = []
    before = WR.read_tries(4, 1.0, 8.0, errors)
    if before is None:
        print("REFUSED: no page before: %s" % (errors[-1:] or "no error"))
        return 2
    b = before[0]
    if b.get("elf_sha256") != dimg["elf_sha256"]:
        print("REFUSED: the device runs %s..., --image is %s..."
              % (str(b.get("elf_sha256"))[:8], dimg["elf_sha256"][:8]))
        return 2
    if b.get("mode") != 0:
        print("REFUSED: the device is in mode %s, not 0" % b.get("mode"))
        return 2
    rec = {"kind": a.kind, "at": a.at, "off_s": a.off_s if a.kind == "powercut" else None,
           "image": os.path.basename(a.image), "image_elf_sha256": dimg["elf_sha256"],
           "other": os.path.basename(a.other), "other_elf_sha256": doth["elf_sha256"],
           "page_before": b, "boots": []}
    rows = []
    try:
        row, t_event, crec = (cut_kill if a.kind == "kill" else cut_power)(a)
    except Exception as e:      # the supply refused (reported to the runner) or failed
        rec["cut"] = {"error": "%s: %s" % (type(e).__name__, e)}
        rows.append(("cut", False, "the supply: %s: %s" % (type(e).__name__, e)))
        return finish(a, rec, rows)
    rec["cut"] = crec
    rows.append(row)
    after, why, br = await_boot(before, t_event, a, rec["boots"])
    if after is None:
        rows.append(("boot", False, "no new boot after the cut within %.0f s: %s" % (a.wait, why)))
        return finish(a, rec, rows)
    pg = after[0]
    ok = pg.get("elf_sha256") == dimg["elf_sha256"] and pg.get("mode") == 0
    if a.kind == "kill":
        ok = ok and pg.get("reset_reason") == "SW"
    which = ("the image it ran before" if pg.get("elf_sha256") == dimg["elf_sha256"] else
             "THE UPLOADED IMAGE" if pg.get("elf_sha256") == doth["elf_sha256"] else "another image")
    rows.append(("boot", ok, "new boot %.1f s after the %s: %s (%s...), mode %s, reset_reason %s"
                 % (br["s"], "reboot POST" if a.kind == "kill" else "power-on", which,
                    str(pg.get("elf_sha256"))[:8], pg.get("mode"), pg.get("reset_reason"))))
    if a.kind == "powercut":
        rows.append(("reset", None, "reset_reason after the power-on: %s" % pg.get("reset_reason")))
    r2, after2 = full_upload(a.other, "other", after, a, rec)
    rows += r2
    if after2 is None:
        return finish(a, rec, rows)
    r3, _ = full_upload(a.image, "back", after2, a, rec)
    rows += r3
    return finish(a, rec, rows)


def finish(a, rec, rows):
    rec["rows"] = [list(r) for r in rows]
    with open(a.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(rec, f, indent=1)
    for row, ok, detail in rows:
        print("%-5s %-6s %s" % ("REC" if ok is None else "PASS" if ok else "FAIL", row, detail))
    return 1 if any(ok is False for _, ok, _ in rows) or not rows else 0


if __name__ == "__main__":
    sys.exit(main())
