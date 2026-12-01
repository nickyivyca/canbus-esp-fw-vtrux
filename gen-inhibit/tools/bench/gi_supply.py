#!/usr/bin/env python3
"""The bench supply inside a check: the runner's client from VTRUX_SUPPLY, and the K8
sequence split in time so the output's on lands when a check wants it.

DEVICES-SPEC K8 (the bullet of 2026-11-30): a test may turn the output off and on again
within a case, each change read back and each on settled as at a run's start. The
client's power_up() does off, setpoint, limit, on and settle in one call, and on the real
supply that took 2.1 s from OUT0 to OUT1 (korad K8a C6, 2026-11-30), too loose for a
power-on timed to a key-on. So:
  prepare(client, plan)   off, read back; the setpoint and the limit, each read back.
  power_on(client, plan)  on, read back; then settled (client.settle; not settled turns
                          the output off and raises NotSettled).
  cut(client)             off, read back.
Each returns {epoch_sent, epoch_done, read_back}. out_epochs(client, since) reads the
holder's journal (K9) for the OUT0 and OUT1 commands' own times (ms, host clock). A
refusal (Refused, NotSettled, NotInForce) is raised to the caller, which reports it with
refused(); the runner then makes the check NOT-RUN.

The client comes from the pinned core (gi_core_pin, as gi_wifi takes it). Gen-inhibit
tester, 2026-11-30 (the auto-arm supply batch).
"""
import datetime
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def core():
    """vtrux_bench.run.supply_run from the pinned core."""
    import gi_wifi as GW
    GW.core_pin().use_bench()
    from vtrux_bench.run import supply_run as SR
    return SR


def client():
    """(client, info, supply_run) from VTRUX_SUPPLY; info["plan"] is the setpoint in force."""
    SR = core()
    c, info = SR.from_env()
    return c, info, SR


def _step(fn):
    t0 = time.time()
    r = fn()
    return {"epoch_sent": t0, "epoch_done": time.time(),
            "read_back": (r or {}).get("read_back") if isinstance(r, dict) else None}


def prepare(c, plan):
    out = {"off": _step(lambda: c.output(False))}
    out["volts"] = _step(lambda: c.set(volts=plan["volts"]))
    out["amps"] = _step(lambda: c.set(amps=plan["amps"]))
    return out


def power_on(c, plan):
    out = _step(lambda: c.output(True))
    t0 = time.time()
    r = c.settle(plan["volts"])
    out["settled"] = {"epoch_done": time.time(), "s": round(time.time() - t0, 3),
                      "volts_out": (r or {}).get("volts_out")}
    return out


def cut(c):
    return _step(lambda: c.output(False))


def is_refusal(e, SR):
    return isinstance(e, (SR.SC.Refused, SR.SC.NotSettled, SR.SC.NotInForce))


def epoch_of(ts):
    return datetime.datetime.fromisoformat(ts).timestamp()


def out_epochs(c, since):
    """{"OUT0": [epochs], "OUT1": [epochs]} from the holder's journal, commands at or after
    `since` (epoch). Empty lists when the journal cannot be read (said in "error")."""
    out = {"OUT0": [], "OUT1": []}
    try:
        path = c.journal_path()
        with open(path, encoding="utf-8") as f:
            for ln in f:
                try:
                    e = json.loads(ln)
                except ValueError:
                    continue
                if e.get("kind") == "command" and e.get("command") in out and e.get("ts"):
                    t = epoch_of(e["ts"])
                    if t >= since:
                        out[e["command"]].append(t)
    except Exception as e:      # noqa: BLE001  recorded, judged by the caller
        out["error"] = "%s: %s" % (type(e).__name__, e)
    return out
