# Engine monitor module: specification

**Owner:** gen-inhibit reviewer. **Status:** approved by the user on 2026-12-29 (Q186), in
the gen-inhibit reviewer's session. Added the same day (user, Q187): M2.7, M2.8, M3.6, M3.7,
the 0.1 s in M4, M5.6, M7.3, M7.4 and the switches in M9.1. Approved on 2026-12-30: M8's
requests, status and rules (user, Q188, Q196), and the numbers in M7 and M9.1 and the sudden end
(user, Q189). Approved on 2026-12-31: M8.3's diag frames (user, Q204). In code: M2 to M8.
The bench builds `pro_engmon` and `pro_engmon23` have the module. No image for the truck has it.

- **Why** each requirement is written as it is: `VALIDATION.md`, beside this file.
- **The project's spec,** `gen-inhibit/SPEC.md`, covers the shared `0x051` intercept, the
  image and the boards. This file covers the module only.
- Requirements are numbered M1 to M10. The numbers are stable.
- **Numbers in [brackets] are open.** The simulation or the bench must give them, and the
  user rules on each before it is final.

## M1. Purpose

1. While the truck drives and the VCM lets the engine idle, the module holds the engine at
   a higher speed with the generator. The ECM then sees what it would see while coasting in
   gear. So it can run its catalyst and O2 sensor monitors. The generator conversion keeps
   these from completing in normal driving.
2. It is part of WiCAN Pro images only.
3. It keeps the engine's speed safe by its torque cap (M6), with no help from the ECM's fuel
   cut-off or from the VCM. The overspeed trip (M7) is for a fault of the module itself.

## M2. Modes

| Mode | What it does |
|---|---|
| Off | nothing. The default |
| Dry run | all of this spec, but it sends no `0x051`. Its page shows the torque that it would send. It is the first step on the truck |
| Until passed | runs until both monitors are complete |

1. Dry run and Until passed are armed by hand. A reset, a power loss and a key-off end in Off.
2. **Until passed** ends when `0x63C` B5 bit 6 and B7 bit 3 are both 1: the catalyst and the
   O2 sensor are complete since the codes were cleared. It also ends after 2 hours of running
   time, counted only while the module sends torque.
3. If both bits are already 1 when the user arms it, the request is refused with that reason.
4. The module runs without these bits too: they are a reason to stop, never a condition to
   run. While `0x63A` B6 bit 5 is 1, the VCM's copy stands still (a scan tool is connected).
   The page then says that the status is not live.
5. The modes are independent of the inhibit's modes, latches and releases.
6. *Later, not now:* Until passed can become the default when the module is mature (user,
   Q180). A build that arms at every boot and runs until both monitors are complete in that
   drive cycle is on hold (user, Q181). The bits it needs are not known yet.
7. **A dry run does not judge two trips of M7:** "Out of the band" and "Generator does not
   follow". The VCM's command acts there, so the engine stays near its idle speed. All other
   ends and trips apply.
8. The 2 hours count over all runs since the module was armed. A new arm starts at zero.

## M3. The bus

1. The module's only output is the torque in `0x051`. It answers the VCM's frame through the
   shared intercept, at most once for each frame.
2. Its answer has the VCM's B0, speed reference and next counter, and the module's own torque.
3. With no answer from the module, the VCM's command acts. So "the module stops" always means
   "the VCM has control again", within one VCM frame.
4. It reads the powertrain bus only: `0x051` (the VCM's command), `0x054` (engine speed),
   `0x471` (generator torque), `0x5A2` (vehicle speed), `0x617` (VCM fault), `0x592` (the
   key), and `0x63A` and `0x63C` (the monitors).
5. It cannot see whether the fuel is cut off, the cylinder mode, or the ECM's extra fuel. It
   must be safe in every one of them.
6. **The key** is read as the inhibit reads it (gen-inhibit SPEC 7.1): `0x592` B0 bit 4. A
   received key-off ends in Off. A missing `0x592` is not a key-off.
7. **A signal is fresh** if its last frame is at most 0.5 s old, or 1.0 s for `0x617`. For the
   engine speed `0x054` see also M4.2.

## M4. When it runs

The VCM's own command decides. **The VCM idles the engine** when its `0x051` has B0 `0x0B`, a
speed reference of 1000 rpm, and a torque within 10 Nm of its idle line: -35.3 Nm at
1000 rpm, and 5.24 Nm lower for each 1000 rpm above that. The line goes on in the same way
below 1000 rpm.

1. **A run starts** when all of these have held for 1 s:
   - the VCM idles the engine;
   - the engine speed is 600 to 2300 rpm;
   - the truck moves at 40 mph or more (4140 rpm on `0x5A2`; the module does not handle
     4-Low);
   - there is no VCM fault, and every signal of M3.4 is fresh, but for the key's and the
     monitors'. The engine speed is at most 0.1 s old.
2. **A run ends** at once in each of these cases:
   - the VCM no longer idles the engine;
   - the truck is slower than 37 mph (3830 rpm);
   - the last engine speed is over 0.1 s old.

   The VCM's command then acts. This is a normal end: the module starts the next run by
   itself when all of M4.1 has held for 1 s again.
3. **The 1 s is a safety figure.** Just after the throttle shuts, the engine still makes
   torque, and a run that starts at once can run away.
4. The driver's throttle is not an input. When the driver or the cruise control wants power,
   the VCM's command leaves idle before the throttle opens, and the run ends.

## M5. The speed controller

1. The target is 1800 rpm, and the band is 300 rpm to each side.
2. The torque goes through zero inside the band, so the module brakes before the top of it.
3. For each VCM frame the torque changes by at most 5 Nm towards driving and 10 Nm towards
   braking. A run starts from the VCM's present torque.
4. The controller is built for what the inverter does: its driving torque is about 2.3 Nm
   over the command, and a rising torque waits near -10 Nm until the command is over about
   +4 Nm.
5. It rides through the ECM's own sequence, with extra fuel and a short cut-off before the
   long one. The torque that holds the speed is 8 to 22 Nm with the fuel on and 43.5 Nm with
   it off.
6. The limits of M6 always win over the steps of M5.3. This holds at a run's start too.

## M6. The torque limits

1. **The cap** at engine speed *n* is (2100 - *n*) / 6 Nm, but never over 50 Nm and never
   under -20 Nm. So it is 50 Nm up to 1800 rpm, 0 at 2100, and from 2220 rpm the module
   must brake.
2. The most braking is 40 Nm.
3. Both are compiled in. No request can change them. The cap's zero point, 2100 rpm, is a
   build setting. If the ECM does not cut the fuel at these speeds, it becomes 2300 rpm.
4. With the controller stuck at the cap, the engine must stay below the overspeed trip in
   every state of the ECM (M9.1).

## M7. Trips

A trip ends the run at once. The module then stays stopped until it is armed again by hand.
The page keeps the first trip's reason.

| Trip | When |
|---|---|
| Overspeed | the engine speed is 3000 rpm or more, on 2 frames in a row |
| Out of the band | after a run's first 5 s, the speed is outside the band for 3 s in total within any 20 s |
| Generator does not follow | `0x471` differs from the command by over 15 Nm for 0.3 s |
| VCM fault or lost signal | `0x617` B7 reads `0xCA`, or a signal of M4.1 is not fresh (M3.7) during a run |
| The intercept's trips | link loss, error frames, failed transmits, a short VCM frame |

1. The overspeed trip reads the raw speed in its own check, before the controller runs.
2. After a trip the VCM's own command brakes the engine. The module adds nothing to it.
3. The first 5 s and the 20 s window start new with each run.
4. A lost engine speed ends the run first (M4.2). If it then stays lost until it is 0.5 s
   old, it is a trip. With no run on, a lost signal only keeps a run from starting.

## M8. Control and diagnostics

1. **The requests** are the module's own, separate from the inhibit's (*names, answers and
   items 2 and 4 to 6: 2026-12-30, user, Q188*):

   | Request | What it does |
   |---|---|
   | `POST /engine_monitor_arm?mode=dry_run` | arms Dry run |
   | `POST /engine_monitor_arm?mode=until_passed` | arms Until passed |
   | `POST /engine_monitor_disarm` | ends in Off |

   | Answer | When |
   |---|---|
   | 200 | done. The body is the status page |
   | 400 | no mode, or an unknown one |
   | 403 | a firmware update holds the bus |
   | 405 | not a POST |
   | 409 | refused. The body names the reason |
   | 500 | the worker did not take the request within 1 s. It is withdrawn and never applied later |

2. **The status** is the object `engine_monitor` in `GET /gen_inhibit`:

   | Field | What |
   |---|---|
   | `mode` | `off`, `dry_run` or `until_passed` |
   | `off_reason` | why the mode is Off: `boot`, `request`, `key_off`, `passed`, `time_limit` or `bus_lost` |
   | `run` | whether a run is on |
   | `wait` | what a start waits for: `signals`, `vcm_idle`, `engine_speed`, `road_speed`, `hold` (the 1 s of M4.1) or `intercept_busy` (item 6) |
   | `last_end` | why the last run ended: `speed_old`, `vcm` or `road_speed` (M4.2) |
   | `trip` | the first trip (M7): `overspeed`, `out_of_band`, `not_following`, `vcm_fault`, `lost_051`, `lost_054`, `lost_471`, `lost_5a2`, `lost_617` or `intercept` |
   | `trip_intercept` | which of the intercept's trips it was |
   | `engine_rpm`, `torque_nm`, `cap_nm` | the engine speed, the torque sent (in a dry run, the torque that it would send), and the cap |
   | `cap_zero_rpm` | the cap's zero point in this image (M6.3) |
   | `running_ms` | the running time used (M2.8) |
   | `monitors_done` | how many of the two monitors are complete: 0, 1 or 2, or `null` if `0x63C` was not received. It is a count, because it is not known which bit is which monitor |
   | `monitors_live` | whether that status is live (M2.4) |

   **`bus_lost`** (*added 2026-12-30, user, Q196*): the device lost the CAN bus while the
   module was armed. The causes are gen-inhibit SPEC 8.1 rows 7 and 9, and a driver reinstall
   that fails (row 5). The module goes to Off, and a run ends. This is not a trip.

3. The same goes on the bus in two diag frames of the module's own, `0x7FA` and `0x7FB`
   (*2026-12-31, user, Q204*). The layout, and when they are sent, are in
   `diag/engmon_diag_schema.md`; the firmware's table is generated from the DBC beside it. The
   schema has its own version. The inhibit's frames do not change.
4. **The module can be armed with the inhibit off.** An arm brings the bus up in normal mode.
   The bus is released when the module and the inhibit are both off. The module cannot be
   armed in OBSERVE, and OBSERVE is refused while the module is armed.
5. **A firmware upload is refused (403) while the module is armed,** as it is for the inhibit
   (gen-inhibit SPEC 9.3). So is every other flash write (gen-inhibit SPEC 5.1 item 3).
6. **If the inhibit already answers the VCM,** the module waits: no run starts, and it does
   not trip. `wait` then reads `intercept_busy`.

## M9. Tests

1. **The simulation comes first.** The module's real code runs against the engine, VCM and
   inverter models, in both cylinder modes, both extra-fuel states and the model's range for
   the ECM's torque. The fueling is driven in four ways: measured, sudden steps, random, and
   the worst case. Required:
   - with the controller stuck at the cap, the speed stays below 2500 rpm, with either zero
     point of the cap (M6.3);
   - with the cap taken away, any of the module's own trips ends the run, and the peak is
     recorded;
   - after a run's first 5 s, the speed is in the band for at least 99 % of the time, with no
     limit cycle over 10 min;
   - every end and every trip happens, each from its own cause.

   The first two cases use two test switches: the controller stuck at the cap, and no cap,
   which is 50 Nm at every speed. They are set at compile time, by the simulation only. A
   firmware build with either one set stops.
2. The old script runs in the same simulation as the control: it must show its limit cycle.
3. **The bench** repeats the ends, the trips and the timing on the WiCAN Pro, with the models
   on the bus.
4. **The truck,** each step on the user's word: the dry run, then short runs, then a full
   run. No scan tool is connected, and the OBD bus is logged. The user's routine (Q182):
   - drive at 65 mph in cruise control, towards a downhill part of the road;
   - as the downhill begins, set the cruise control 20 mph lower and arm the module, so that
     the VCM lets the engine fall to idle;
   - the module runs until the road goes uphill and the VCM asks for generator power again.
5. The first full run also shows whether the powertrain bus has the bits for "complete in
   this drive cycle" (M2.6).

## M10. Open

1. **Does the ECM start a fuel cut-off in a steady hold at 1800 to 2100 rpm?** Not known. All
   that we have seen started while the speed rose. The first runs hold 1800, 1900, 2000 and
   2100 rpm for 25 s each, and M6.3 has the fallback.
2. *Closed 2026-12-30 (user, Q189):* a run ends suddenly, with no ramp (M4.2).
3. *Closed 2026-12-31 (user, Q204):* the diag frames are `0x7FA` and `0x7FB` (M8.3).
4. Above about 3000 rpm the engine model rests on one event, the runaway of 2026-06-17. The
   cap's results do not.
