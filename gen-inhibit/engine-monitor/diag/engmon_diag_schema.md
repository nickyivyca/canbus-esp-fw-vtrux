# Engine monitor diag frames: schema (source of truth)

**Owner:** gen-inhibit reviewer. **Status:** approved by the user on 2026-12-31 (Q204).
This is a published interface, so it is spec (`AGENTS.md`).

The engine monitor module sends its own state on CAN, so that a log of a drive shows what the
module did and why. The decode DBC is `vtrux-engmon-diag.dbc`, beside this file. The firmware's
frame table is generated from the DBC (shared/diag D3). What the module does is in
`../SPEC.md` (M8.3).

**This schema is separate from the inhibit's** (`gen-inhibit/diag/`). It has its own DBC and its
own version. So a change here does not change the inhibit's frames, or an image without the
module.

## When they are sent

- Only an image that contains the module sends them.
- Both frames are standard 11-bit, DLC 8, little-endian.
- They go round-robin with the inhibit's five pages while the inhibit or the module is armed.
  Each of the seven pages repeats about every 1.2 s. The step is 1.2 s divided by the number of
  pages.
- While only the module is armed, the inhibit's `0x7F1` says mode 0, OFF.
- When both are off, the device is off the bus and sends nothing. The status page then still
  has the reason (`off_reason`).
- They are telemetry-class frames of the transmit scheduler (`gen-inhibit/SPEC.md` 5.2). An
  answer to `0x051` always goes first.
- `0x7F3` names the image, for this module too.

## `0x7FA`: ENGMON_Status

| Bytes | Signal | Meaning |
|---|---|---|
| B0 | `em_schema_ver` | the version of this schema, **1** |
| B1 | `em_mode` | 0 off, 1 dry_run, 2 until_passed |
| B2 bit 0 | `em_run` | 1 while a run is on, in a dry run too |
| B2 bit 1 | `em_monitors_live` | 1 if the monitors' status is live (M2.4) |
| B2 bits 2-3 | `em_monitors_done` | 0, 1 or 2 of the two monitors are complete; 3: the status was not received |
| B2 bits 4-7 | | not used, sent 0 |
| B3 | `em_wait` | what a start waits for: 0 none, 1 signals, 2 vcm_idle, 3 engine_speed, 4 road_speed, 5 hold, 6 intercept_busy |
| B4 | `em_off_reason` | why the module last went to Off: 0 boot, 1 request, 2 key_off, 3 passed, 4 time_limit, 5 bus_lost |
| B5 | `em_last_end` | why the last run ended by itself: 0 none, 1 speed_old, 2 vcm, 3 road_speed |
| B6 | `em_trip` | the first trip since the arm: 0 none, 1 overspeed, 2 out_of_band, 3 not_following, 4 vcm_fault, 5 lost_051, 6 lost_054, 7 lost_471, 8 lost_5a2, 9 lost_617, 10 intercept |
| B7 | `em_trip_intercept` | with `em_trip` 10: which of the intercept's trips, by the numbers of `diag_abort_reason` (`gen-inhibit/diag/wican_diag_schema.md`). Else 0 |

The names are those of the status page (M8.2). New values are added at the end of a list.

## `0x7FB`: ENGMON_Values

| Bytes | Signal | Scale | Meaning |
|---|---|---|---|
| B0-B1 | `em_engine_rpm` | 1 rpm | the engine speed as the module reads it. Below 0 is sent as 0 |
| B2-B3 | `em_torque` | 0.125 Nm, offset -1000 Nm | the torque sent; in a dry run, the torque that it would send; 0 Nm with no run. Above 0 the generator drives the engine |
| B4 | `em_cap` | 0.5 Nm, offset -40 Nm | the torque cap at this engine speed, rounded down |
| B5 | `em_cap_zero_rpm` | 10 rpm | the cap's zero point in this image: 2100 or 2300 rpm (M6.3) |
| B6-B7 | `em_running` | 1 s | the running time used since the arm (M2.8) |

No signal is signed: the two torques use an offset, because shared/diag's build-time checks
refuse a signed signal (D6).

## Versions

| Version | Date | What |
|---|---|---|
| 1 | 2026-12-31 (user, Q204) | the first one. `DiagSchemaHash` `422671d920f2932e` |

Any change to a name, position, scale, value table or meaning bumps `DiagSchemaVersion` and
`em_schema_ver` together (shared/diag D5).

The frame IDs come from the allocation table in `gen-inhibit/diag/wican_diag_schema.md`, "ID
allocation on this truck".
