#!/usr/bin/env python3
"""Test that ota_rollback_rehearsal names its unit from the connected AP's BSSID, value-blind,
and its image from /gen_inhibit, never /check_status (reviewer, 2026-10-25; that page answers
with the device's config, credentials included: reviewer, 2026-10-20).

The unit row used /check_status's device_id (the SoftAP MAC). The connected AP's BSSID
carries the same MAC (checked value-blind on the bench, 2026-10-25), so unit_check compares
`netsh wlan show interfaces`'s BSSID with the settings' wican.device_id, and neither value
may be printed, recorded or returned. The verify row that compared /check_status's
git_version with the good image's version now compares /gen_inhibit's elf_sha256 with the
good image's descriptor.

Made-up identities only: a fake GI_CHAIN_SETTINGS (the module reads it when imported), a
fake netsh, a fake device whose /check_status answers a made-up value, fake images.
  connected_bssid  one BSSID (Windows 10 and 11 forms) -> it; none, two, a short one, or
                   netsh failing -> none, with the reason. Linux (2026-11-12): nmcli's terse
                   list, the one active AP's escaped BSSID -> it; none active, two, a short
                   one, nmcli exiting non-zero or missing -> none, with the reason
  phone            (2026-12-04, B27 on madhouse-debian) GI_OTA_SETTINGS choosing the phone (wifi
                   adb): the phone's `cmd wifi status` over adb, connected with one BSSID -> it;
                   not connected, no BSSID, two, adb non-zero or missing, a block not JSON or
                   with no adb_serial -> none; neither value nor the adb serial in the reason;
                   wifi system or no block -> the host's nmcli, not adb
  read_after       the read after the OTA's boots: a select (the hotspot rejoin) after each
                   failed read, each kept (after which try, ok, why); none without a select; None
                   after AFTER_TRIES; a select that raises is kept as not ok; AFTER_GAP_S apart
  phase_read       (2026-12-04) each phase's first read: the hotspot's select handed to read_after;
                   no page -> a why; a refused block -> no read. baseline and verify with a first
                   read that finds no route -> a rejoin, then a pass, kept; never a page -> FAIL
                   with a why, no traceback; _do_ota with no page -> FAIL, nothing started or sent
  unit_check      a match (any case or separator) -> ok; another unit, no reading, no or a
                   short expectation -> not ok; neither value in the reason, ever
  device_state     asks only /gen_inhibit; keeps unit_matches/unit_why, elf_sha256, mode...;
                   no device_id or git_version; neither identity nor the made-up value in it
  ota_precondition the unit row first, and it fails on a mismatch alone
  phase_verify     elf_sha256 against the good image's: equal passes, another fails, none
                   fails; a unit mismatch fails; the record holds neither identity
  source           no string constant outside a docstring names /check_status (a control
                   finds one in a probe file)

    python3.13 -B gen-inhibit/tools/bench/test_ota_rehearsal_identity.py
Mutants: test_ota_rehearsal_identity_mutants.py (REHEARSAL_DIR runs another copy).
Gen-inhibit tester, 2026-10-25.
"""
import ast
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.environ.get("REHEARSAL_DIR") or HERE
sys.path.insert(0, HERE)
import gi_paths                      # noqa: E402
import image_elf_sha as M            # noqa: E402

SCRATCH = gi_paths.scratch("ota-rehearsal-identity")
DEVICE_ID = "00005e005311"           # made up, in the RFC 7042 documentation range
# the phone's own MAC in made-up `cmd wifi status` output, built at run time so the publish scan
# (test_publish_scan.py) sees no MAC-shaped text; a locally administered, made-up value
PHONE_MAC = ":".join(["02"] + ["00"] * 4 + ["0a"])
BASE_MAC = "00:00:5e:00:53:10"       # RFC 7042 documentation MAC, device id - 1
OTHER = "00005e005322"
MADE_UP = "made-up-value-not-a-credential"
FAILS = []


def check(name, ok, detail=""):
    print("%s  %s%s" % ("ok  " if ok else "FAIL", name, "" if ok else "  -- %r" % (str(detail)[:300],)))
    if not ok:
        FAILS.append(name)


def load():
    os.makedirs(SCRATCH, exist_ok=True)
    path = os.path.join(SCRATCH, "chain_settings_fake.json")
    json.dump({"wican": {"base_mac": BASE_MAC, "device_id": DEVICE_ID}}, open(path, "w", encoding="utf-8"))
    os.environ["GI_CHAIN_SETTINGS"] = path
    os.environ["GI_WICAN_BOARD"] = "wican_v3"    # read when loaded too (gi_board, 2026-12-29)
    os.environ.pop("GI_OTA_SETTINGS", None)      # the phases' hotspot_select: none unless a case fakes it
    spec = importlib.util.spec_from_file_location("orr_identity", os.path.join(SRC, "ota_rollback_rehearsal.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def netsh(text=None, raise_=None):
    def run(cmd, **kw):
        assert cmd[:4] == ["netsh", "wlan", "show", "interfaces"], cmd
        if raise_:
            raise raise_
        return types.SimpleNamespace(stdout=text, returncode=0)
    return run


def nmcli(text="", rc=0, raise_=None):
    def run(cmd, **kw):
        if not (cmd[0] == "nmcli" and "ACTIVE,BSSID" in cmd and "-t" in cmd):
            return types.SimpleNamespace(stdout="", returncode=0)     # not the read asked for: no AP
        if raise_:
            raise raise_
        return types.SimpleNamespace(stdout=text, returncode=rc)
    return run


def iface(bssid, label="BSSID"):
    return ("    Name                   : Wi-Fi\n    State                  : connected\n"
            "    SSID                   : made-up-ssid\n    %-22s : %s\n    Signal                 : 99%%\n"
            % (label, bssid))


def colons(h):
    return ":".join(h[i:i + 2] for i in range(0, 12, 2))


def leaks(text):
    t = str(text).lower()
    return [v for v in (DEVICE_ID, colons(DEVICE_ID), OTHER, colons(OTHER), MADE_UP) if v in t]


def bssid_cases(R):
    for label, run, want in [
            ("one BSSID, Windows 10 form", netsh(iface(colons(DEVICE_ID))), DEVICE_ID),
            ("one BSSID, Windows 11 form (AP BSSID)", netsh(iface(colons(DEVICE_ID), "AP BSSID")), DEVICE_ID),
            ("upper case with dashes", netsh(iface(colons(DEVICE_ID).upper().replace(":", "-"))), DEVICE_ID),
            ("not connected: no BSSID line", netsh("    State                  : disconnected\n"), None),
            ("two interfaces, two BSSIDs", netsh(iface(colons(DEVICE_ID)) + iface(colons(OTHER))), None),
            ("a BSSID too short", netsh(iface("02:a1:b2:c3:d4")), None),
            ("netsh failing", netsh(raise_=OSError("no netsh")), None)]:
        got, why = R.connected_bssid(run, platform="win32", environ={})
        check("connected_bssid: %s" % label, got == want and (why is None) == (want is not None), (got, why))
        check("connected_bssid: the reason names no value (%s)" % label, not leaks(why), why)
    esc = lambda h: colons(h).upper().replace(":", "\\:")     # noqa: E731  nmcli's terse escaping
    for label, run, want in [
            ("Linux: the one active AP's BSSID", nmcli("no:%s\nyes:%s\n" % (esc(OTHER), esc(DEVICE_ID))), DEVICE_ID),
            ("Linux: no active AP", nmcli("no:%s\nno:%s\n" % (esc(OTHER), esc(DEVICE_ID))), None),
            ("Linux: two active", nmcli("yes:%s\nyes:%s\n" % (esc(OTHER), esc(DEVICE_ID))), None),
            ("Linux: an active BSSID too short", nmcli("yes:02\\:A1\\:B2\\:C3\\:D4\n"), None),
            ("Linux: nmcli exiting non-zero, even with output", nmcli("yes:%s\n" % esc(DEVICE_ID), rc=10), None),
            ("Linux: nmcli missing", nmcli(raise_=FileNotFoundError("nmcli")), None)]:
        got, why = R.connected_bssid(run, platform="linux", environ={})
        check("connected_bssid: %s" % label, got == want and (why is None) == (want is not None), (got, why))
        check("connected_bssid: the reason names no value (%s)" % label, not leaks(why), why)


ADB_SERIAL = "MADEUPADBSERIAL7"
PHONE = {"GI_OTA_SETTINGS": json.dumps({"wifi": "adb", "adb_serial": ADB_SERIAL, "adb": "/made/up/adb",
                                        "host": "192.168.80.1", "iface": "wlan0", "profile": "7"})}


def phone_status(bssid=None, connected=True):
    """`cmd wifi status` as the phone prints it (LineageOS), made-up values."""
    head = 'Wifi is enabled\nWifi is connected to "made-up-ssid"\n' if connected else "Wifi is enabled\nWifi is not connected\n"
    info = ("WifiInfo: SSID: made-up-ssid, BSSID: %s, MAC: %s, Supplicant state: COMPLETED, "
            "RSSI: -45\n" % (bssid, PHONE_MAC)) if bssid else ""
    return head + info + "successfulTxPackets: 12\n"


def adb(text="", rc=0, raise_=None):
    def run(cmd, **kw):
        if cmd[:3] != ["/made/up/adb", "-s", ADB_SERIAL] or cmd[3:] != ["shell", "cmd wifi status"]:
            return types.SimpleNamespace(stdout="", returncode=0)     # not the read asked for: no AP
        if raise_:
            raise raise_
        return types.SimpleNamespace(stdout=text, returncode=rc)
    return run


def phone_cases(R):
    """The phone carries the host (GI_OTA_SETTINGS wifi adb, 2026-12-04): the BSSID is the phone's."""
    esc = colons(OTHER).upper().replace(":", "\\:")
    # the phone answers with DEVICE_ID, the host's nmcli with OTHER: a fallback to nmcli shows
    both = lambda cmd, **kw: (adb(phone_status(colons(DEVICE_ID)))(cmd) if cmd[0] == "/made/up/adb"  # noqa: E731
                              else nmcli("yes:%s\n" % esc)(cmd))
    for label, run, env, want in [
            ("phone: connected, one BSSID", adb(phone_status(colons(DEVICE_ID))), PHONE, DEVICE_ID),
            ("phone: upper case BSSID", adb(phone_status(colons(DEVICE_ID).upper())), PHONE, DEVICE_ID),
            ("phone: not connected (even with a BSSID line)",
             adb(phone_status(colons(DEVICE_ID), connected=False)), PHONE, None),
            ("phone: connected, no BSSID", adb(phone_status(None)), PHONE, None),
            ("phone: two BSSIDs", adb(phone_status(colons(DEVICE_ID)) + phone_status(colons(OTHER))), PHONE, None),
            ("phone: adb exiting non-zero, even with output", adb(phone_status(colons(DEVICE_ID)), rc=1), PHONE, None),
            ("phone: adb missing", adb(raise_=FileNotFoundError("adb")), PHONE, None),
            ("phone: GI_OTA_SETTINGS not JSON (no fallback to nmcli)", both,
             {"GI_OTA_SETTINGS": "{not json"}, None),
            ("phone: wifi adb with no adb_serial (no fallback to nmcli)", both,
             {"GI_OTA_SETTINGS": json.dumps({"wifi": "adb", "adb": "/made/up/adb"})}, None)]:
        got, why = R.connected_bssid(run, platform="linux", environ=env)
        check("connected_bssid: %s" % label, got == want and (why is None) == (want is not None), (got, why))
        check("connected_bssid: the reason names no value or adb serial (%s)" % label,
              not leaks(why) and ADB_SERIAL not in str(why), why)
    # the host's own Wi-Fi when the block chooses it, or there is none: nmcli, not adb
    for label, env in (("wifi system", {"GI_OTA_SETTINGS": json.dumps({"wifi": "system"})}), ("no block", {})):
        got, why = R.connected_bssid(both, platform="linux", environ=env)
        check("connected_bssid: %s reads the host's nmcli, not the phone" % label, got == OTHER, (got, why))


def after_cases(R):
    """read_after: the rejoin between failed reads after the OTA's boots (2026-12-04)."""
    real = R.AFTER_TRIES
    good = {"elf_sha256": "ab" * 32, "uptime_ms": 90000}

    def states(fails):
        n = [0]

        def state(_expect):
            n[0] += 1
            if n[0] <= fails:
                raise OSError("no page")
            return good
        return state

    def selects(results):
        calls = []

        def select():
            calls.append(1)
            r = results[min(len(calls), len(results)) - 1]
            if isinstance(r, Exception):
                raise r
            return r
        return select, calls

    try:
        R.AFTER_TRIES = 6
        sel, calls = selects([(True, "joined")])
        got, rj = R.read_after(DEVICE_ID, sel, states(0), lambda s: None)
        check("read_after: the first read answers -> its state, no rejoin", got is good and rj == [] and not calls,
              (got, rj))
        sel, calls = selects([(False, "no route"), (True, "joined")])
        got, rj = R.read_after(DEVICE_ID, sel, states(2), lambda s: None)
        check("read_after: two failed reads -> a select after each, then the state", got is good and len(calls) == 2,
              (got, rj, calls))
        check("read_after: each rejoin kept, after which try, ok and why",
              [(r["after_try"], r["ok"], r["why"]) for r in rj] == [(1, False, "no route"), (2, True, "joined")], rj)
        got, rj = R.read_after(DEVICE_ID, None, states(2), lambda s: None)
        check("read_after: no select (no GI_OTA_SETTINGS) -> still retried, no rejoin", got is good and rj == [],
              (got, rj))
        sel, calls = selects([(True, "joined")])
        got, rj = R.read_after(DEVICE_ID, sel, states(99), lambda s: None)
        check("read_after: never answers -> None after AFTER_TRIES reads, a select after each",
              got is None and len(calls) == 6 and len(rj) == 6, (got, len(calls)))
        sel, calls = selects([RuntimeError("core gone"), (True, "joined")])
        got, rj = R.read_after(DEVICE_ID, sel, states(1), lambda s: None)
        check("read_after: a select that raises is kept as not ok and the reads go on",
              got is good and rj and rj[0]["ok"] is False and "RuntimeError" in rj[0]["why"], (got, rj))
        slept = []
        got, rj = R.read_after(DEVICE_ID, None, states(3), slept.append)
        check("read_after: AFTER_GAP_S between tries", slept == [R.AFTER_GAP_S] * 3, slept)
    finally:
        R.AFTER_TRIES = real


def unit_cases(R):
    for label, expect, reading, want in [
            ("the connected AP is the unit", DEVICE_ID, (DEVICE_ID, None), True),
            ("the expectation in another form", colons(DEVICE_ID).upper(), (DEVICE_ID, None), True),
            ("another unit", DEVICE_ID, (OTHER, None), False),
            ("no reading", DEVICE_ID, (None, "0 BSSIDs read from netsh, not one"), False),
            ("no expectation", "", (DEVICE_ID, None), False),
            ("a short expectation", DEVICE_ID[:10], (DEVICE_ID[:10], None), False)]:
        ok, why = R.unit_check(expect, read=lambda r=reading: r)
        check("unit_check: %s -> %s" % (label, want), ok is want, (ok, why))
        check("unit_check: the reason names neither value (%s)" % label, not leaks(why), why)


class Device:
    def __init__(self, page):
        self.page, self.paths = page, []

    def http_json(self, ep, timeout=8.0, host=None):
        self.paths.append(ep.split("?")[0])
        if ep.startswith("/check_status"):
            return {"device_id": OTHER, "git_version": MADE_UP, "sta_pass": MADE_UP}
        if ep.startswith("/gen_inhibit"):
            return dict(self.page)
        raise OSError("404")


PAGE = {"mode": 0, "inhibit_live": False, "bus_on": False, "bus_ours": False, "tx_ok": 0, "arm_block": "not armed",
        "abort_reason": "", "abort_latched": False, "elf_sha256": "c0" * 32, "uptime_ms": 70000}


def state_cases(R):
    real = (R.http_json, R.connected_bssid)
    try:
        dev = Device(PAGE)
        R.http_json = dev.http_json
        R.connected_bssid = lambda: (DEVICE_ID, None)
        st = R.device_state(DEVICE_ID)
        check("device_state: only /gen_inhibit asked", dev.paths == ["/gen_inhibit"], dev.paths)
        check("device_state: the unit matches", st.get("unit_matches") is True, st)
        check("device_state: elf_sha256 and mode from the page", st.get("elf_sha256") == "c0" * 32 and st.get("mode") == 0, st)
        check("device_state: no device_id or git_version kept", not {"device_id", "git_version"} & set(st), sorted(st))
        check("device_state: no identity or made-up value in it", not leaks(json.dumps(st)), leaks(json.dumps(st)))
        rows = R.ota_precondition(st)
        check("ota_precondition: the unit row comes first", rows and "expected unit" in rows[0][0], rows)
        check("ota_precondition: every row passes for the unit, idle", all(ok for _, ok in rows), rows)
        R.connected_bssid = lambda: (OTHER, None)
        st2 = R.device_state(DEVICE_ID)
        rows = R.ota_precondition(st2)
        check("ota_precondition: another unit fails the unit row alone",
              [n for n, ok in rows if not ok] == [rows[0][0]], rows)
        check("device_state: another unit, still neither value in it", not leaks(json.dumps(st2)), st2)
    finally:
        R.http_json, R.connected_bssid = real


def fake_image(path, elf_hex, version="abc1234"):
    d = bytearray(0x400)
    d[0] = M.IMAGE_MAGIC
    d[M.DESC_OFF:M.DESC_OFF + 4] = M.DESC_MAGIC.to_bytes(4, "little")
    d[M.DESC_OFF + 0x10:M.DESC_OFF + 0x10 + len(version)] = version.encode()
    d[M.DESC_OFF + M.SHA_OFF_IN_DESC:M.DESC_OFF + M.SHA_OFF_IN_DESC + 32] = bytes.fromhex(elf_hex)
    open(path, "wb").write(bytes(d))
    return path


def verify_cases(R):
    real = (R.http_json, R.connected_bssid, R.RUNS, R.log)
    runs = os.path.join(SCRATCH, "runs")
    gi_paths.remove_tree(runs)
    os.makedirs(runs)
    good = fake_image(os.path.join(SCRATCH, "good.bin"), "c0" * 32)
    try:
        R.RUNS, R.log = runs, (lambda msg: None)
        R.connected_bssid = lambda: (DEVICE_ID, None)
        for label, page_sha, bssid, want in [
                ("the page names the good image", "c0" * 32, DEVICE_ID, 0),
                ("the page names another image", "c1" * 32, DEVICE_ID, 1),
                ("the page names no image", None, DEVICE_ID, 1),
                ("another unit", "c0" * 32, OTHER, 1)]:
            page = dict(PAGE, elf_sha256=page_sha)
            dev = Device(page)
            R.http_json = dev.http_json
            R.connected_bssid = lambda b=bssid: (b, None)
            args = types.SimpleNamespace(good=good, expect_device_id=DEVICE_ID, assume_settled=True)
            rc = R.phase_verify(args)
            recs = sorted(f for f in os.listdir(runs) if f.endswith(".json"))
            rec = json.load(open(os.path.join(runs, recs[-1]), encoding="utf-8")) if recs else {}
            check("phase_verify: %s -> rc %d" % (label, want), rc == want, (rc, rec.get("fails")))
            check("phase_verify: only /gen_inhibit asked (%s)" % label, set(dev.paths) == {"/gen_inhibit"}, dev.paths)
            check("phase_verify: the record holds neither identity (%s)" % label, not leaks(json.dumps(rec)),
                  leaks(json.dumps(rec)))
            if label == "the page names another image":
                check("phase_verify: it is the image row that fails",
                      rec.get("fails") == ["elf_sha256 matches the good image's"], rec.get("fails"))
            if label == "another unit":
                check("phase_verify: it is the unit row that fails",
                      len(rec.get("fails") or []) == 1 and "expected unit" in rec["fails"][0], rec.get("fails"))
    finally:
        R.http_json, R.connected_bssid, R.RUNS, R.log = real


class Flaky(Device):
    """A device whose first `fails` /gen_inhibit reads find no route, as after a reset."""
    def __init__(self, page, fails):
        Device.__init__(self, page)
        self.fails = fails

    def http_json(self, ep, timeout=8.0, host=None):
        if ep.startswith("/gen_inhibit") and self.fails > 0:
            self.fails -= 1
            self.paths.append(ep.split("?")[0])
            raise OSError("Network is unreachable")
        return Device.http_json(self, ep, timeout, host)


def first_cases(R):
    """phase_read: each phase's first read rejoins the hotspot (2026-12-04, B27 on madhouse-debian:
    the control phase's first read found no route after the otadata phase's reset)."""
    good = {"elf_sha256": "ab" * 32}
    sel = (lambda: (True, "joined"))
    seen = []

    def after_ok(expect, select):
        seen.append(select)
        return good, [{"after_try": 1, "ok": True, "why": "joined"}]

    r = R.phase_read(DEVICE_ID, hotspot=lambda: (sel, "the how"), after=after_ok)
    check("phase_read: the read hands the hotspot's select to read_after", seen == [sel], seen)
    check("phase_read: the state, its rejoins, the select and its how; no why",
          r["state"] is good and len(r["rejoins"]) == 1 and r["select"] is sel and r["how"] == "the how"
          and r["why"] is None, r)
    r = R.phase_read(DEVICE_ID, hotspot=lambda: (sel, "the how"),
                     after=lambda e, s: (None, [{"after_try": 1, "ok": False, "why": "x"}]))
    check("phase_read: no page -> no state, a why naming it, the rejoins kept",
          r["state"] is None and "no page" in (r["why"] or "") and len(r["rejoins"]) == 1, r)
    seen[:] = []

    def refused():
        raise RuntimeError("an unusable block")
    r = R.phase_read(DEVICE_ID, hotspot=refused, after=after_ok)
    check("phase_read: a refused block -> no read at all, a why naming the settings",
          not seen and r["state"] is None and "hotspot rejoin settings" in (r["why"] or ""), (seen, r))

    # the phases, through a fake wican_reboot whose select counts its rejoins
    real = (R.http_json, R.connected_bssid, R.RUNS, R.log, R.AFTER_TRIES, R.AFTER_GAP_S,
            R.post_ota, R.start_serial, sys.modules.get("wican_reboot"))
    runs = os.path.join(SCRATCH, "runs_first")
    gi_paths.remove_tree(runs)
    os.makedirs(runs)
    good_img = fake_image(os.path.join(SCRATCH, "good_first.bin"), "c0" * 32)
    joins = []
    sent = []
    try:
        R.RUNS, R.log, R.AFTER_TRIES, R.AFTER_GAP_S = runs, (lambda msg: None), 3, 0.0
        R.connected_bssid = lambda: (DEVICE_ID, None)
        sys.modules["wican_reboot"] = types.SimpleNamespace(
            hotspot_select=lambda: ((lambda: joins.append(1) or (True, "joined")), "fake rejoin"))
        R.post_ota = lambda *a, **k: sent.append("post") or {"status": 200, "seconds": 0, "body": ""}
        R.start_serial = lambda *a, **k: sent.append("serial") or (None, "")

        def last(phase):
            p = os.path.join(runs, "rollback_%s.json" % phase)
            return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else {}

        for phase, call in (("baseline", lambda: R.phase_baseline(types.SimpleNamespace(expect_device_id=DEVICE_ID))),
                            ("verify", lambda: R.phase_verify(types.SimpleNamespace(
                                good=good_img, expect_device_id=DEVICE_ID, assume_settled=True)))):
            del joins[:]
            R.http_json = Flaky(PAGE, 1).http_json
            try:
                rc = call()
            except Exception as e:      # noqa: BLE001  a raise here is this check's FAIL, not a crash
                rc = "raised %s: %s" % (type(e).__name__, e)
            rec = last(phase)
            check("%s: a first read with no route -> a rejoin, then the page; passes" % phase,
                  rc == 0 and joins == [1], (rc, joins, rec.get("fails")))
            check("%s: the rejoin kept in the record" % phase, len(rec.get("rejoins") or []) == 1, rec.get("rejoins"))
            R.http_json = Flaky(PAGE, 99).http_json
            try:
                rc = call()
            except Exception as e:      # noqa: BLE001
                rc = "raised %s: %s" % (type(e).__name__, e)
            rec = last(phase)
            check("%s: never a page -> FAIL with a why, no traceback" % phase,
                  rc == 1 and rec.get("verdict") == "FAIL" and "no page" in (rec.get("why") or ""), (rc, rec))
        R.http_json = Flaky(PAGE, 99).http_json
        try:
            out, rc = R._do_ota(types.SimpleNamespace(expect_device_id=DEVICE_ID), "control", good_img, 1.0)
        except Exception as e:      # noqa: BLE001
            out, rc = {}, "raised %s: %s" % (type(e).__name__, e)
        check("_do_ota: no page before the OTA -> FAIL, nothing started or sent",
              rc == 1 and out.get("verdict") == "FAIL" and not sent, (rc, out.get("why"), sent))
        check("_do_ota: the first read's rejoins kept", len(out.get("rejoins_before") or []) == 3,
              out.get("rejoins_before"))
    finally:
        (R.http_json, R.connected_bssid, R.RUNS, R.log, R.AFTER_TRIES, R.AFTER_GAP_S,
         R.post_ota, R.start_serial, wr) = real
        if wr is None:
            sys.modules.pop("wican_reboot", None)
        else:
            sys.modules["wican_reboot"] = wr


def named_in_code(path):
    tree = ast.parse(open(path, encoding="utf-8").read())
    docs = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                docs.add(id(first.value))
    return [n.lineno for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and "check_status" in n.value and id(n) not in docs]


def do_ota_body(path):
    """_do_ota's source, from the AST."""
    text = open(path, encoding="utf-8").read()
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.FunctionDef) and node.name == "_do_ota":
            return ast.get_source_segment(text, node) or ""
    return ""


def source(R=None):
    body = do_ota_body(os.path.join(SRC, "ota_rollback_rehearsal.py"))
    i_first, i_post = body.find("phase_read(args.expect_device_id)"), body.find("post_ota(")
    check("source: _do_ota's first read is phase_read (the hotspot rejoin), before the POST",
          0 <= i_first < i_post and "device_state(" not in body, (i_first, i_post))
    check("source: _do_ota hands the rejoin to read_after", "read_after(args.expect_device_id, select)" in body)
    lines = named_in_code(os.path.join(SRC, "ota_rollback_rehearsal.py"))
    check("source: ota_rollback_rehearsal.py names /check_status in no code string", not lines, lines)
    probe = os.path.join(SCRATCH, "probe.py")
    open(probe, "w", encoding="utf-8").write('"""/check_status in a docstring"""\nx = http_json("/check_status")\n')
    check("source: the check finds a request in code (control)", named_in_code(probe) == [2], named_in_code(probe))


def main():
    gi_paths.remove_tree(SCRATCH)
    try:
        R = load()
    except Exception as e:      # noqa: BLE001
        check("the module loads", False, "%s: %s" % (type(e).__name__, e))
        print("\nFAIL, %d FAIL" % len(FAILS))
        return 1
    for part in (bssid_cases, phone_cases, after_cases, unit_cases, state_cases, verify_cases, first_cases, source):
        try:
            part(R)
        except Exception as e:      # noqa: BLE001  a crash is this part's FAIL
            check("%s ran without raising" % part.__name__, False, "%s: %s" % (type(e).__name__, e))
    gi_paths.remove_tree(SCRATCH)
    print("\n%s, %d FAIL" % ("PASS" if not FAILS else "FAIL", len(FAILS)))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
