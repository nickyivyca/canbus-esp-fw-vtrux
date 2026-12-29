"""One measure per truck behaviour the models must reproduce.

Moved from the charge-interposer's measures.py (charge-interposer/main
2571fc55, 2026-12-28). "Spec" in this file is the charge-interposer spec.

The models must reproduce these truck behaviours, which the interposer
reacts to (spec 12 "9.1"; the charge-interposer reviewer's acceptance of the design,
2026-12-08). Each measure here takes a stream of raw frames, (t, arb_id,
data), and returns its figures. The same function reads a real capture (the
extractor, reference.py) and a simulator's output (the m-fidelity
checks), so the two are compared like with like: the same decode, the same
definitions, the same cuts.

  B1 startup_transients  the VCM's Low Power 2-3 s after the first CHARGER,
                         held 63-72 s, then CHARGER again (spec 3, "VCM
                         start-up transient")
  B2a wakes              the BMS's first SoC after a wake, how long it lasts
                         and how far it is off; the fill values (bcm_chg_max
                         1023.5 A, bcm_cell_vmax 8.19 V) at the wake
  B2b bms_resets         after a flow drop: Ready, chg_done and EPO, the
                         bcm_chg_max fill run, contactors 0, Ready back, the
                         ramp start
  B3 hold_dither         after Low Power: the setpoint ramp to 0 A, then the
                         0 / 2.9 A dither and its dwell lists
  B4 charger_retries     each charger edge out of 12 with shutdownSource 3:
                         the flow drop, the retry to 12, the next edge out of
                         12 and its source
  AC ceiling_starts      a session start at 80 % SoC or more with the evap flag
                         up: the Low Power after the CHARGER, and every
                         setpoint from the start to the hold's end (spec 7, the
                         83 % start; the charge-interposer reviewer's ruling,
                         2026-12-28)
  PG page_runs           the VCM's pages in order: each burst of page 00 at a
                         new command and what follows it, and every page from a
                         flow drop to the VCM's last frame (the
                         charge-interposer reviewer's ruling, 2026-12-28)

Decoding: cantools, from the vehicle DBCs in the public repo
(wire.dbc_dir), for every signal a DBC defines. The page-01
setpoint has no DBC signal, so it is read with wire.dec_setpoint (0.05 A
per count), the decoder the simulators' encoder pairs with. Frames are
matched by exact id, source address included: a second Bel-family unit at
source B3 sends the same PGNs (termination_ordering_raw.py).

Times: every series is sorted by time before a change or a gap is taken
(reverse-it AGENTS.md, "Frames arrive in file order, and file order is not
time order"). Times are in seconds of the stream's own clock.

Definitions taken from the reverse-it scripts whose figures the spec rests
on, so the extractor can reproduce them:
  - flow drop: 0x18EFC000 page 00 chgcmd_enable 1 -> 0
    (termination_ordering_raw.py, charger_fault_flag_timing.py);
  - an edge out of 12: the first BELINV_state (mux 0) not 12, with the
    shutdownSource of that frame; the flow drop is looked for in [-5, +10] s
    of it (charger_fault_flag_timing.py, Phase 2);
  - a wake: the first 0x410 of the stream, or the first after a 0x410
    silence of at least 2 s (soc_wake_transient_scan.py's GAP_S).

RULES: each is switched off by a mutant in test_fidelity.py, which must
then fail.
"""

import bisect
import os
import statistics

import cantools

from vtrux_models import wire

RULES = {k: True for k in (
    "sort_series",        # sort each series by time before changes and gaps
    "exact_id",           # match the charger by its exact id (source C0)
    "wake_gap",           # a 0x410 silence of GAP_S starts a new wake
    "start_after_standby",  # a CHARGER after STAND_BY is a new session start
    "session_gap",        # so is one after SESSION_GAP_S with no VCM frame
    "lp_hold_end",        # the hold ends at the next page-00 mode change
    "reset_window",       # B2b looks only in the window after the drop
    "ramp_step_min",      # a ramp step is a drop of at least RAMP_STEP_MIN_A
    "cut_last_dwell",     # the dwell cut by the hold's end is left out
    "retry_src3",         # B4 takes only edges with shutdownSource 3
    "drop_window",        # B4's flow drop only in [-5, +10] s of the edge
    "est_fresh",          # B1 established: the charger's 12 is its latest
                          # status, no older than CHG_STALE_S
    "est_mainc",          # B1 established: the contactors are closed now
    "est_pilot",          # B1 established: a pilot frame was read first
    "est_boundary",       # B1 established: searched from the session's
                          # boundary, not from the VCM's CHARGER
    "ac_evap",            # AC: only a start with the evap flag up
    "ac_soc",             # AC: only a start at CEILING_SOC_PCT or more
    "ac_from_start",      # AC: the setpoints from the start on, not only
                          # those in the hold
    "pg_resend",          # PG: page 00 with the flow bit on, sent right before
                          # its flow drop, is no new command
    "pg_flow_drop",       # PG: a stop begins only where the flow bit was on
)}

CMD = wire.CMD_ID                    # 0x18EFC000, VCM -> charger
BEL_STATUS = 0x18FFD4C0                  # BINV_status, source C0
CHG_PILOT = 0x18FFD8C0                   # BELINV_j1772Info, source C0
BMS_IDS = (0x410, 0x411, 0x420, 0x430, 0x440)
IDS = frozenset((CMD, BEL_STATUS, CHG_PILOT) + BMS_IDS)
EVAP = 0x649                             # VCM_EvapControl
# Read too, but they do not count in a stream's span, start or frames.
ALSO_IDS = frozenset((EVAP,))

GAP_S = 2.0                # soc_wake_transient_scan.py GAP_S
PRE_S = 0.5                # soc_wake_transient_scan.py PRE_S: trusted first wake
WAKE_LOOK_S = 10.0         # how long after a wake the values are followed
RESET_WINDOW_S = 10.0      # B2b: how long after a flow drop
SESSION_GAP_S = 30.0       # B1: no VCM frame this long, then a new session
DROP_WINDOW = (-5.0, 10.0)  # charger_fault_flag_timing.py, Phase 2
RAMP_STEP_MIN_A = 1.0      # the CC setpoint dithers +/-0.5 A (wire.py)
FILL_CHG_MAX = 1023.5      # bcm_chg_max fill value (0x420)
FILL_VMAX = 8.19           # bcm_cell_vmax sentinel 0x1FFE (0x430)
DITHER_VALUES = (0.0, 2.9)
CEILING_SOC_PCT = 80.0     # AC: the evap ceiling (spec 7)
# B1's "charge established" (spec 3: the charger's latest status is state 12
# and the contactors are closed now; A3: not before the first pilot value,
# and never if that value is 2 min or more), tested on each 0x410 and 0x440
# frame (the reviewer's definition, 2026-12-08). It says when the interposer
# would count a charge as established; it is recorded, and judges no model.
CHG_STALE_S = 0.5          # an older charger status does not count
MAINC_CLOSED = (11, 12)    # 0x440 bcm_mainc_stat, main contactors closed
PILOT_BOOT_LOCK_MIN = 2    # a first pilot value >= 2 never establishes
ARM_DELAY_S = 75.0         # spec 3, the arm delay
STATE_CHARGING = wire.CHG_STATE_CHARGING     # 12
SRC_INTERNAL = 3
MODE_CHARGER = wire.MODE_CHARGER
MODE_STANDBY = wire.MODE_STANDBY
MODE_LOW_POWER = wire.MODE_LOW_POWER
CYCLIC = frozenset(wire.page_name(k) for k in wire.CYCLIC_ROTATION)
PG_SILENCE_S = 1.0         # PG: a stop's pages end at a silence this long
PG_MAX_RUNS = 60           # PG: ... or after this many runs of one page
MODE_NAMES = {0: "EXPORT", 1: "CHARGER", 2: "STAND_BY", 3: "LOW_POWER",
              4: "INVALID"}

# (dbc file, frame id, signal names); the Bel file first (its status page
# is multiplexed; epri-pt-bus.dbc's copy is not)
_DECODE = {
    CMD: ("vtrux-powertrain-experimental.dbc", ("chgcmd_enable", "chgcmd_mode")),
    BEL_STATUS: ("BelInverter-v2.dbc",
                 ("BELINV_statusMultiplexer", "BELINV_state",
                  "BELINV_shutdownSource", "BELINV_vehicleConnected")),
    CHG_PILOT: ("BelInverter-v2.dbc", ("BELINV_chargePilotOnlineTime",)),
    0x410: ("epri-pt-bus.dbc", ("bcm_soc", "bcm_ready", "bcm_epo",
                                "bcm_chg_done")),
    0x411: ("vtrux-powertrain-experimental.dbc", ("bms_soc_hires",)),
    0x420: ("epri-pt-bus.dbc", ("bcm_chg_max",)),
    0x430: ("epri-pt-bus.dbc", ("bcm_cell_vmax",)),
    0x440: ("epri-pt-bus.dbc", ("bcm_mainc_stat",)),
    EVAP: ("vtrux-powertrain-experimental.dbc", ("vcm_evap_active",)),
}
DBC_FILES = ("BelInverter-v2.dbc", "epri-pt-bus.dbc",
             "vtrux-powertrain-experimental.dbc")


class Decoder:
    """cantools decode of the frames the measures read, cached by payload
    (most payloads repeat)."""

    def __init__(self, dbc_dir=None):
        d = dbc_dir or wire.dbc_dir()
        self.dbs = {f: cantools.database.load_file(os.path.join(d, f))
                    for f in DBC_FILES}
        self.msgs = {i: self.dbs[f].get_message_by_frame_id(i)
                     for i, (f, _n) in _DECODE.items()}
        self.cache = {}

    def decode(self, arb, data):
        """{signal: value} for the signals the measures read, or None."""
        key = (arb, data)
        hit = self.cache.get(key)
        if hit is not None or key in self.cache:
            return hit
        out = None
        if arb == CMD:
            if data[:1] == b"\x00":
                d = self.msgs[CMD].decode(data, decode_choices=False,
                                          allow_truncated=True)
                out = {"mode": int(d["chgcmd_mode"]),
                       "enable": int(d["chgcmd_enable"])}
                out["page"] = "%s/%d" % (MODE_NAMES.get(out["mode"], out["mode"]),
                                         out["enable"])
            elif len(data) >= 3:
                # a page 03.xx with its B2: 03.00 to 03.07 say what they say there
                key = wire.page_key(data)
                out = {"page": wire.page_name(key)
                       + ("=%d" % data[2] if data[0] == 0x03 else "")}
                if data[0] == 0x01 and len(data) >= 5:
                    out["ilim"] = round(wire.dec_setpoint(data)[1], 2)
        elif arb in self.msgs:
            try:
                d = self.msgs[arb].decode(data, decode_choices=False,
                                          allow_truncated=True)
            except Exception:
                d = None
            if d is not None:
                names = _DECODE[arb][1]
                if arb == BEL_STATUS:
                    if d.get("BELINV_statusMultiplexer") == 0:
                        out = {"bel": (int(d["BELINV_state"]),
                                       int(d["BELINV_shutdownSource"])),
                               "plug": int(d["BELINV_vehicleConnected"])}
                elif arb == CHG_PILOT:
                    out = {"pilot": int(d["BELINV_chargePilotOnlineTime"])}
                else:
                    out = {n: d[n] for n in names if n in d}
        if len(self.cache) < 200000:
            self.cache[key] = out
        return out


class Streams:
    """Per-signal series from one frame stream: samples [(t, value)],
    sorted by time (RULES sort_series), and the stream's span."""

    def __init__(self):
        self.samples = {}
        self.t0 = None
        self.t1 = None
        self.n = 0
        self._times = {}
        self._changes = {}

    def add(self, t, name, v):
        self.samples.setdefault(name, []).append((t, v))

    def finish(self):
        if RULES["sort_series"]:
            for s in self.samples.values():
                s.sort(key=lambda x: x[0])
        self._times = {k: [t for t, _v in s] for k, s in self.samples.items()}
        self._changes = {}
        return self

    def times(self, name):
        return self._times.get(name, [])

    def window(self, name, a, b):
        """The samples of `name` with a <= t <= b."""
        ts = self.times(name)
        i, j = bisect.bisect_left(ts, a), bisect.bisect_right(ts, b)
        return self.samples.get(name, [])[i:j]

    def changes(self, name):
        """[(t, value)]: the first sample, then each change of value."""
        if name not in self._changes:
            out = []
            for t, v in self.samples.get(name, ()):
                if not out or out[-1][1] != v:
                    out.append((t, v))
            self._changes[name] = out
        return self._changes[name]

    def value_at(self, name, t):
        """The last sample at or before t, or None."""
        i = bisect.bisect_right(self.times(name), t)
        return self.samples[name][i - 1][1] if i else None


def streams(frames, decoder=None):
    """Frames (t, arb_id, data) -> Streams. Ids are matched exactly (the
    charger at source C0 only; RULES exact_id)."""
    dec = decoder or Decoder()
    s = Streams()
    for t, arb, data in frames:
        if not RULES["exact_id"] and (arb & 0x1FFFFF00) == (BEL_STATUS & 0x1FFFFF00):
            arb = BEL_STATUS
        if arb not in IDS and arb not in ALSO_IDS:
            continue
        data = bytes(data)
        if arb in IDS:
            s.n += 1
            s.t0 = t if s.t0 is None else min(s.t0, t)
            s.t1 = t if s.t1 is None else max(s.t1, t)
        if arb in BMS_IDS:
            s.add(t, "bms_%x" % arb, 1)
        elif arb in IDS:
            s.add(t, "other", 1)
            if arb == CMD:
                s.add(t, "cmd", 1)
        d = dec.decode(arb, data)
        if not d:
            continue
        if arb == CMD:
            s.add(t, "page", d["page"])
            if "mode" in d:
                s.add(t, "page00", (d["mode"], d["enable"]))
            elif "ilim" in d:
                s.add(t, "ilim", d["ilim"])
        elif arb == BEL_STATUS:
            s.add(t, "bel", d["bel"])
            s.add(t, "plug", d["plug"])
        elif arb == CHG_PILOT:
            s.add(t, "pilot", d["pilot"])
        else:
            for k, v in d.items():
                s.add(t, k, round(v, 4) if isinstance(v, float) else v)
    return s.finish()


def _r(x, n=3):
    return None if x is None else round(x, n)


# --------------------------------------------------------------------------
# B1: VCM start-up transient
# --------------------------------------------------------------------------

def established(s, ts, t_hi):
    """The first moment in [ts, t_hi] the core counts the charge as
    established (spec 3; the reviewer's definition,
    2026-12-08): a 0x410 or 0x440 frame at which the charger's latest
    BELINV_state is 12 and no older than CHG_STALE_S (RULES est_fresh), a
    12 has come since ts (the session's boundary, which the caller gives:
    the core's chg_seen_charging is cleared at a boundary, not at the
    VCM's CHARGER, so the charge can be established before the command
    is seen), the latest bcm_mainc_stat is 11 or 12
    (RULES est_mainc), and a pilot frame has been read (RULES est_pilot)
    whose first value is under PILOT_BOOT_LOCK_MIN (else the core is
    boot-locked and never arms). -> t or None."""
    pil = s.samples.get("pilot", [])
    if RULES["est_pilot"] and (not pil or pil[0][1] >= PILOT_BOOT_LOCK_MIN):
        return None
    bel = s.samples.get("bel", [])
    bel_ts = s.times("bel")
    j = bisect.bisect_left(bel_ts, ts)
    first12 = next((t for t, (st, _src) in bel[j:]
                    if st == STATE_CHARGING), None)
    if first12 is None:
        return None
    cand = sorted([t for t, _v in s.window("bms_410", first12, t_hi)] +
                  [t for t, _v in s.window("bms_440", first12, t_hi)])
    for t in cand:
        if RULES["est_pilot"] and pil[0][0] > t:
            continue
        i = bisect.bisect_right(bel_ts, t)
        t_b, (st, _src) = bel[i - 1]
        if st != STATE_CHARGING:
            continue
        if RULES["est_fresh"] and t - t_b > CHG_STALE_S:
            continue
        if RULES["est_mainc"] and s.value_at("bcm_mainc_stat", t) not in MAINC_CLOSED:
            continue
        return t
    return None


def session_starts(s):
    """-> (the page-00 changes, the session starts, the ends of the VCM's
    silences). A session start is a page-00 change to CHARGER with flow 1,
    the first of the stream, the first after STAND_BY (RULES
    start_after_standby), or the first after SESSION_GAP_S with no VCM
    frame (page 00 is sent only on a change; the cyclic pages show the VCM
    is up)."""
    cmd = s.times("cmd")
    # the ends of the VCM's silences of SESSION_GAP_S or more
    gap_ends = [b for a, b in zip(cmd, cmd[1:]) if b - a >= SESSION_GAP_S]
    # page-00 changes; after a silence the same value counts again
    p0 = []
    t_last = None
    for t, k in s.samples.get("page00", ()):
        after_gap = False
        if t_last is not None and RULES["session_gap"]:
            i = bisect.bisect_right(gap_ends, t_last)
            after_gap = i < len(gap_ends) and gap_ends[i] <= t
        if not p0 or p0[-1][1] != k or after_gap:
            p0.append((t, k))
        t_last = t
    starts = []
    seen_standby = True
    t_prev = None
    for t, (mode, en) in p0:
        if RULES["session_gap"] and t_prev is not None:
            i = bisect.bisect_right(gap_ends, t_prev)
            if i < len(gap_ends) and gap_ends[i] <= t:
                seen_standby = True
        t_prev = t
        if mode == MODE_CHARGER and en == 1:
            if seen_standby or not starts:
                starts.append(t)
            seen_standby = False
        if mode == MODE_STANDBY or not RULES["start_after_standby"]:
            seen_standby = True
    return p0, starts, gap_ends


def startup_transients(s):
    """One row per session start (session_starts). For each: the first Low
    Power after it (before the next start), its delay from the start, the
    hold (to the next page-00 mode change, RULES lp_hold_end; None if the
    stream ends first), the mode it went to, the page-00 mode sequence from
    the start to the hold's end, and the setpoint's range during the hold
    (recorded only: no ruling judges it). Also the moment the charge is
    established (established()), from the start, and the return to CHARGER
    timed from it, with its margin to the arm delay (ARM_DELAY_S less that
    time): the reviewer's figure, 2026-12-08."""
    p0, starts, gap_ends = session_starts(s)
    rows = []
    for i, ts in enumerate(starts):
        t_next = starts[i + 1] if i + 1 < len(starts) else None
        lp = next(((t, k) for t, k in p0 if t > ts and k[0] == MODE_LOW_POWER
                   and (t_next is None or t < t_next)), None)
        row = {"start_t": _r(ts), "lp_t": None, "delay_s": None,
               "hold_s": None, "then": None, "ended_in_hold": False,
               "sequence": [], "ilim_min": None, "ilim_max": None,
               "est_from_start_s": None, "return_from_est_s": None,
               "arm_margin_s": None}
        # the session's boundary before this start: the latest of the
        # stream's start, the last STAND_BY and the last VCM silence's end
        lo = max([s.t0] + [t for t, k in p0 if t <= ts and k[0] == MODE_STANDBY]
                 + [g for g in gap_ends if g <= ts]) if RULES["est_boundary"] else ts
        t_est = established(s, lo, t_next if t_next is not None else s.t1)
        if t_est is not None:
            row["est_from_start_s"] = _r(t_est - ts)
        if lp is not None:
            t_lp = lp[0]
            after = [(t, k) for t, k in p0 if t > t_lp
                     and (k[0] != MODE_LOW_POWER if RULES["lp_hold_end"]
                          else k[0] == MODE_STANDBY)]
            t_end = after[0][0] if after else None
            row.update(lp_t=_r(t_lp), delay_s=_r(t_lp - ts),
                       hold_s=_r(t_end - t_lp) if t_end is not None else None,
                       then=MODE_NAMES.get(after[0][1][0]) if after else None,
                       ended_in_hold=t_end is None)
            if (t_est is not None and t_end is not None
                    and row["then"] == "CHARGER"):
                row["return_from_est_s"] = _r(t_end - t_est)
                row["arm_margin_s"] = _r(ARM_DELAY_S - (t_end - t_est))
            hi = t_end if t_end is not None else s.t1
            row["sequence"] = ["%s/%d" % (MODE_NAMES.get(k[0], k[0]), k[1])
                               for t, k in p0 if ts <= t <= hi]
            il = [v for _t, v in s.window("ilim", t_lp, hi)]
            if il:
                row["ilim_min"], row["ilim_max"] = min(il), max(il)
        rows.append(row)
    return rows


# --------------------------------------------------------------------------
# B2a: the BMS's first SoC after a wake
# --------------------------------------------------------------------------

def _wake_times(s):
    ts = s.times("bms_410")
    out = []
    for i, t in enumerate(ts):
        if i == 0:
            out.append((t, None))
        elif RULES["wake_gap"] and t - ts[i - 1] >= GAP_S:
            out.append((t, ts[i - 1]))
    return out


def _first_run(s, name, t0, t1):
    """The first value of `name` in [t0, t1], how long it lasts (to the
    first different value, None if none in the window) and that value."""
    xs = s.window(name, t0, t1)
    if not xs:
        return None, None, None
    v0 = xs[0][1]
    for t, v in xs:
        if v != v0:
            return v0, t - xs[0][0], v
    return v0, None, None


def _alive_through(s, a, b):
    """Other frames (VCM, charger) kept coming through (a, b): no gap of
    1 s or more among them."""
    ts = [t for t, _v in s.window("other", a, b)]
    if not ts:
        return False
    edges = [a] + ts + [b]
    return all(y - x < 1.0 for x, y in zip(edges, edges[1:]))


def wakes(s):
    """One row per wake of the BMS: the first 0x410 bcm_soc and how long it
    lasts, the next value, the offset (next - first); the same for 0x411
    bms_soc_hires; bcm_chg_max and bcm_cell_vmax at the wake and how long
    each fill value lasts; Ready 0 -> 1. `trusted`: the first wake of the
    stream with PRE_S of other frames before it, or a wake after a gap that
    other frames kept running through (soc_wake_transient_scan.py's caveat:
    a logger that started late can join mid-transient)."""
    rows = []
    for tw, prev in _wake_times(s):
        hi = tw + WAKE_LOOK_S
        v0, d0, v1 = _first_run(s, "bcm_soc", tw, hi)
        h0, hd, h1 = _first_run(s, "bms_soc_hires", tw, tw + WAKE_LOOK_S)
        c0, cd, c1 = _first_run(s, "bcm_chg_max", tw, hi)
        x0, xd, x1 = _first_run(s, "bcm_cell_vmax", tw, hi)
        ready = s.changes("bcm_ready")
        r_up = next((t for t, v in ready if tw <= t <= hi and v == 1), None)
        if prev is None:
            pre = tw - s.t0
            trusted = pre >= PRE_S
            gap = None
        else:
            pre = None
            gap = tw - prev
            trusted = _alive_through(s, prev, tw)
        rows.append({
            "t": _r(tw), "gap_s": _r(gap), "pre_s": _r(pre), "trusted": trusted,
            "soc0": v0, "soc0_s": _r(d0), "soc1": v1,
            "soc_offset": _r(v1 - v0, 2) if v1 is not None else None,
            "hires0": h0, "hires0_s": _r(hd), "hires1": h1,
            "hires_offset": _r(h1 - h0, 2) if h1 is not None else None,
            "chg_max0": c0, "chg_max_fill_s": _r(cd) if c0 == FILL_CHG_MAX else None,
            "vmax0": x0, "vmax_fill_s": _r(xd) if x0 == FILL_VMAX else None,
            "ready_up_s": _r(r_up - tw) if r_up is not None else None})
    return rows


# --------------------------------------------------------------------------
# B2b: the BMS reset after a flow drop
# --------------------------------------------------------------------------

def flow_drops(s):
    """Times of page-00 chgcmd_enable 1 -> 0."""
    out = []
    prev = None
    for t, (_m, en) in s.changes("page00"):
        if prev == 1 and en == 0:
            out.append(t)
        prev = en
    return out


def _first_change(s, name, a, b, frm=None, to=None):
    prev = s.value_at(name, a)
    for t, v in s.changes(name):
        if t <= a:
            continue
        if t > b:
            break
        if v != prev and (frm is None or prev == frm) and (to is None or v == to):
            return t, prev, v
        prev = v
    return None


def bms_resets(s):
    """One row per flow drop: in RESET_WINDOW_S after it (RULES
    reset_window), the first change of bcm_ready, bcm_chg_done and bcm_epo
    (time from the drop, from and to), the bcm_chg_max fill run (1023.5),
    0x440 bcm_mainc_stat to 0, Ready back to 1 and the first bcm_chg_max
    after it that is not the fill value (the ramp start). `reset`: Ready
    went 1 -> 0 in the window. `seen_s`: how much of the window the stream
    covers; `bms_until_s`: the last 0x410 in the window (a BMS that stops
    sending shows no reset)."""
    rows = []
    for td in flow_drops(s):
        hi = td + RESET_WINDOW_S if RULES["reset_window"] else (s.t1 or td)

        def rel(x):
            return None if x is None else {"s": _r(x[0] - td), "from": x[1],
                                           "to": x[2]}
        rd = _first_change(s, "bcm_ready", td, hi, frm=1, to=0)
        bms = s.window("bms_410", td, hi)
        row = {"t": _r(td), "seen_s": _r(min(hi, s.t1) - td),
               "bms_until_s": _r(bms[-1][0] - td) if bms else None,
               "reset": rd is not None, "ready_drop": rel(rd),
               "chg_done": rel(_first_change(s, "bcm_chg_done", td, hi)),
               "epo": rel(_first_change(s, "bcm_epo", td, hi)),
               "fill_s": None, "fill_end_s": None, "mainc0_s": None,
               "ready_back_s": None, "ramp_from": None}
        fill = [t for t, v in s.window("bcm_chg_max", td, hi)
                if t > td and v == FILL_CHG_MAX]
        if fill:
            row["fill_s"], row["fill_end_s"] = _r(fill[0] - td), _r(fill[-1] - td)
        m0 = _first_change(s, "bcm_mainc_stat", td, hi, to=0)
        if m0:
            row["mainc0_s"] = _r(m0[0] - td)
        if rd:
            rb = _first_change(s, "bcm_ready", rd[0], hi, frm=0, to=1)
            if rb:
                row["ready_back_s"] = _r(rb[0] - td)
                row["ramp_from"] = next(
                    (v for _t, v in s.window("bcm_chg_max", rb[0], hi)
                     if v != FILL_CHG_MAX), None)
        rows.append(row)
    return rows


# --------------------------------------------------------------------------
# B3: the setpoint ramp and the 0 / 2.9 A dither in Low Power
# --------------------------------------------------------------------------

def _dwells(series, t_end):
    out = []
    for i, (t, v) in enumerate(series):
        t1 = series[i + 1][0] if i + 1 < len(series) else t_end
        if out and out[-1][0] == v:
            out[-1] = (v, out[-1][1] + (t1 - t))
        else:
            out.append((v, t1 - t))
    return out


def hold_dither(s):
    """One row per Low Power entry (a page-00 change to mode 3). In the
    hold (to the next page-00 mode change or the stream's end): the ramp's
    start (the first setpoint drop of RAMP_STEP_MIN_A or more, RULES
    ramp_step_min) from the Low Power, the level before it, the values and
    step sizes down to the first 0.0 A, the ramp's length; then, from that
    first 0.0 A, the dwell list of each value, the dwell cut by the hold's
    end left out (RULES cut_last_dwell)."""
    p0 = s.changes("page00")
    il = s.changes("ilim")
    rows = []
    for i, (t_lp, k) in enumerate(p0):
        if k[0] != MODE_LOW_POWER or (i and p0[i - 1][1][0] == MODE_LOW_POWER):
            continue
        end = next((t for t, kk in p0[i + 1:] if kk[0] != MODE_LOW_POWER), None)
        t_end = end if end is not None else s.t1
        xs = [(t, v) for t, v in il if t_lp <= t <= t_end]
        before = s.value_at("ilim", t_lp)
        seq = ([(t_lp, before)] if before is not None else []) + \
            [(t, v) for t, v in xs if t > t_lp]
        row = {"lp_t": _r(t_lp), "hold_s": _r(t_end - t_lp),
               "ended_in_hold": end is None, "ramp_start_s": None,
               "level_before": None, "ramp_values": [], "ramp_steps": [],
               "ramp_s": None, "first_zero_s": None, "values": [],
               "dwells": {}}
        k0 = None
        for j in range(1, len(seq)):
            drop = seq[j - 1][1] - seq[j][1]
            if (drop >= RAMP_STEP_MIN_A if RULES["ramp_step_min"] else drop > 0):
                k0 = j
                break
        z = next((j for j in range(len(seq)) if seq[j][1] == 0.0
                  and (k0 is None or j >= k0)), None)
        if k0 is not None:
            row["ramp_start_s"] = _r(seq[k0][0] - t_lp)
            row["level_before"] = seq[k0 - 1][1]
            if z is not None:
                vals = [v for _t, v in seq[k0:z + 1]]
                row["ramp_values"] = vals
                row["ramp_steps"] = [_r(a - b, 2) for a, b in
                                     zip([seq[k0 - 1][1]] + vals, vals)]
                row["ramp_s"] = _r(seq[z][0] - seq[k0][0])
        if z is not None:
            row["first_zero_s"] = _r(seq[z][0] - t_lp)
            runs = _dwells(seq[z:], t_end)
            if RULES["cut_last_dwell"]:
                runs = runs[:-1]
            row["values"] = sorted({v for v, _d in runs})
            for v, d in runs:
                row["dwells"].setdefault("%.2f" % v, []).append(_r(d, 3))
        rows.append(row)
    return rows


# --------------------------------------------------------------------------
# B4: the charger's retry after an internal fault
# --------------------------------------------------------------------------

def charger_retries(s):
    """One row per BELINV_state edge out of 12 whose shutdownSource is 3
    (RULES retry_src3): the flow drop in [-5, +10] s of it (RULES
    drop_window), the return to 12 (the retry) before the next edge, the
    next edge out of 12 and its source; times from the edge and from the
    flow drop, and the retry's length (its time in 12)."""
    bel = s.changes("bel")
    drops = flow_drops(s)
    edges = []
    prev = None
    for t, (st, src) in bel:
        if prev == STATE_CHARGING and st != STATE_CHARGING:
            edges.append((t, st, src))
        prev = st
    rows = []
    for i, (te, st, src) in enumerate(edges):
        if RULES["retry_src3"] and src != SRC_INTERNAL:
            continue
        lo, hi = DROP_WINDOW if RULES["drop_window"] else (-1e9, 1e9)
        td = next((t for t in drops if te + lo <= t <= te + hi), None)
        t_next = edges[i + 1][0] if i + 1 < len(edges) else None
        back = next((t for t, (x, _s) in bel if t > te and x == STATE_CHARGING
                     and (t_next is None or t < t_next)), None)
        row = {"t": _r(te), "state": st, "src": src,
               "drop_from_edge_s": _r(td - te) if td is not None else None,
               "retry": back is not None, "retry_from_edge_s": None,
               "retry_from_drop_s": None, "next_edge_from_edge_s": None,
               "next_edge_from_drop_s": None, "next_src": None, "retry_s": None}
        if back is not None:
            row["retry_from_edge_s"] = _r(back - te)
            row["retry_from_drop_s"] = _r(back - td) if td is not None else None
            if t_next is not None:
                row.update(next_edge_from_edge_s=_r(t_next - te),
                           next_edge_from_drop_s=_r(t_next - td)
                           if td is not None else None,
                           next_src=edges[i + 1][2], retry_s=_r(t_next - back))
        rows.append(row)
    return rows


# --------------------------------------------------------------------------
# AC: a start above the ceiling with evap pending
# --------------------------------------------------------------------------

def ceiling_starts(s):
    """One row per session start (session_starts) with the evap flag up at
    the start (RULES ac_evap) and bcm_soc at CEILING_SOC_PCT or more (RULES
    ac_soc). The SoC is read at the Low Power, or at the session's end when
    none came: at the start it can still be the BMS's stale wake value
    (B2a). For each: the Low Power after the start and its delay, the hold
    (to the next page-00 mode change, None if the stream ends first), the
    mode it went to, and the setpoints from the start to the hold's end
    (RULES ac_from_start): how many frames, the lowest and the highest."""
    p0, starts, _gaps = session_starts(s)
    rows = []
    for i, ts in enumerate(starts):
        t_next = starts[i + 1] if i + 1 < len(starts) else s.t1
        evap = s.value_at("vcm_evap_active", ts)
        t_lp = next((t for t, k in p0 if ts < t <= t_next
                     and k[0] == MODE_LOW_POWER), None)
        soc = s.value_at("bcm_soc", t_next if t_lp is None else t_lp)
        if RULES["ac_evap"] and evap != 1:
            continue
        if RULES["ac_soc"] and (soc is None or soc < CEILING_SOC_PCT):
            continue
        end = None if t_lp is None else next(
            ((t, k) for t, k in p0 if t > t_lp and k[0] != MODE_LOW_POWER), None)
        hi = end[0] if end is not None else t_next
        lo = ts if RULES["ac_from_start"] or t_lp is None else t_lp
        il = [v for _t, v in s.window("ilim", lo, hi)]
        rows.append({
            "start_t": _r(ts), "soc": soc, "lp_t": _r(t_lp),
            "delay_s": None if t_lp is None else _r(t_lp - ts),
            "hold_s": None if end is None else _r(end[0] - t_lp),
            "then": None if end is None else MODE_NAMES.get(end[1][0]),
            "setpoint_frames": len(il),
            "setpoint_min": min(il) if il else None,
            "setpoint_max": max(il) if il else None})
    return rows


# --------------------------------------------------------------------------
# PG: the VCM's pages, in order
# --------------------------------------------------------------------------

def _returns(s, a, b):
    """The times in (a, b] at which the charger's status is back in 12."""
    out, prev = [], None
    for t, (st, _src) in s.changes("bel"):
        if a < t <= b and st == STATE_CHARGING and prev not in (None, st):
            out.append(t)
        prev = st
    return out


def page_runs(s):
    """{"commands", "stops"} from the runs of one page (its name: page 00 as
    mode/flow, 03.xx with its B2).

    A command is a run of page 00 with the flow bit on (RULES pg_resend: not
    the one that goes right over into its own flow drop). For each: its
    frames; the page after it (`then`) and that one's frames; the first cyclic
    page after it (None if another command comes first) and its time from the
    last page 00; how often the charger came back to state 12 in it, and the
    time from the last of these to the next page.

    A stop begins at page 00 with the flow bit off in CHARGER or Low Power,
    after one with it on (RULES pg_flow_drop: a session's start sends CHARGER
    with the flow bit off too). For each: the mode; whether the plug was in, as
    the charger's status last said; `resend`, the frames of the same mode with
    the flow bit on right before it; every run from there to a silence of
    PG_SILENCE_S, a new command or an export, [page, frames]; the STAND_BY's
    time from the drop; and how long the VCM was silent after its last frame,
    to its next one or the stream's end."""
    runs = []
    for t, name in s.samples.get("page", ()):
        if runs and runs[-1][0] == name and t - runs[-1][3] < PG_SILENCE_S:
            runs[-1][1] += 1
            runs[-1][3] = t
        else:
            runs.append([name, 1, t, t])
    commands, stops = [], []
    was_on = False                      # the last page 00's flow bit
    for i, (name, n, t0, t1) in enumerate(runs):
        if "/" not in name:
            continue
        mode, on = name.split("/")
        nxt = runs[i + 1] if i + 1 < len(runs) else None
        if on == "1":
            was_on = True
            if (RULES["pg_resend"] and nxt is not None
                    and nxt[0] == mode + "/0"):
                continue
            first = next((r for r in runs[i + 1:]
                          if "/" in r[0] or r[0].split("=")[0] in CYCLIC), None)
            if first is not None and "/" in first[0]:
                first = None
            back = _returns(s, t0, nxt[2] if nxt is not None else t1)
            commands.append({
                "t": _r(t0), "command": name, "frames": n,
                "then": nxt[0] if nxt is not None else None,
                "then_frames": nxt[1] if nxt is not None else None,
                "first_cyclic": first[0] if first is not None else None,
                "gap_s": _r(first[2] - t1) if first is not None else None,
                "charger_returns": len(back),
                "after_12_s": _r(nxt[2] - back[-1])
                if back and nxt is not None else None})
            continue
        drop = mode in ("CHARGER", "LOW_POWER") and (
            was_on or not RULES["pg_flow_drop"])
        was_on = False
        if not drop:
            continue
        its = [runs[i]]
        for r in runs[i + 1:]:
            if (r[2] - its[-1][3] >= PG_SILENCE_S or len(its) >= PG_MAX_RUNS
                    or r[0].endswith("/1") or r[0].startswith("EXPORT")):
                break
            its.append(r)
        before = runs[i - 1] if i else None
        sb = next((r[2] for r in its if r[0].startswith("STAND_BY")), None)
        later = runs[i + len(its)][2] if i + len(its) < len(runs) else s.t1
        stops.append({
            "t": _r(t0), "mode": mode, "plug_in": s.value_at("plug", t0) != 0,
            "resend": before[1] if before and before[0] == mode + "/1" else 0,
            "runs": [[r[0], r[1]] for r in its],
            "standby_s": None if sb is None else _r(sb - t0),
            "silent_s": _r(later - its[-1][3])})
    return {"commands": commands, "stops": stops}


MEASURES = (("startup_transients", startup_transients), ("wakes", wakes),
            ("bms_resets", bms_resets), ("hold_dither", hold_dither),
            ("charger_retries", charger_retries),
            ("ceiling_starts", ceiling_starts), ("page_runs", page_runs))


def measure_all(frames, decoder=None):
    """{measure: rows} for one frame stream, and its span and frame count."""
    s = streams(frames, decoder)
    out = {name: fn(s) for name, fn in MEASURES}
    out["span"] = {"t0": _r(s.t0), "t1": _r(s.t1), "frames": s.n}
    return out


def dwell_summary(xs):
    """(median, min, max, n) of a dwell list, or None."""
    if not xs:
        return None
    return (_r(statistics.median(xs)), min(xs), max(xs), len(xs))
