# Engine monitor module: validation

Why each requirement in `SPEC.md` is written as it is: the measurements, readings and user
rulings behind it. Test evidence, that a commit meets the spec, goes in a `VERIFICATION.md`
beside this file when there is code to test. Entries are keyed by `SPEC.md`'s numbers.

**Where things are.** `notes/` below is `$REVERSE_IT_DIR/projects/vtrux/notes/`. The step by
step findings are in `notes/engine-monitor-scoping.md`. Scripts and outputs are in
`notes/artifacts/engine-monitor-step5/` and `notes/artifacts/engine-model/`. All rulings were
made in the gen-inhibit reviewer's session.

**Model** below means `shared/models/engine` with the generator inverter's model
(`shared/main`, tag `2026.12.29.2`). Its figures are predictions, not measurements of the
truck. `shared/models/engine/engine.md` says how well it matches the truck.

## M1. Purpose
- **The module:** user, Q115 to Q117, 2026-12-28. It has torque authority (Q124), and it is
  independent of the inhibit (Q140). Its own folder and spec: user, Q184, 2026-12-29.
- **Only the catalyst and the O2 sensor:** user, 2026-12-29: "those are the ones that don't
  normally run because of the generator conversion". In 76 logged sessions neither completed
  in a normal drive's cycle, and the O2 heater and EGR monitors often did.
- **The cap and the trip are two separate protections:** user, Q138, 2026-12-28. On
  2026-06-17 the old script's torque ran the engine to 4945 rpm.
- **Status:** validated.

## M2. Modes
- **By hand, for one boot:** user, Q125, Q180. "Until passed" may become the default later
  (Q180). The build that always runs is on hold (Q181).
- **Dry run first:** user, Q183: "similar to the diagnostic message mode that inhibit uses,
  though at a different layer".
- **Knowing that the monitors are complete** is "a nice to have, not a need to have" (user,
  2026-12-29). So the bits only stop the module, and the 2 hours end it without them.
- **The bits:** `notes/ecm-monitor-status.md` (user, Q185). `0x63C` was compared with every
  answer of the ECM to OBD PID 01 in the logs, about 122,000. The two bits have never
  differed, so which one is the catalyst is not known. The module needs both.
- **The copy stands still with a scan tool:** in the drive of 2026-06-17 the ECM completed
  the catalyst at 3500 s and the O2 sensor at 6941 s, and `0x63C` showed them only at the
  next engine start. `0x63A` B6 bit 5 was 1 from 2193 s on.
- **2 hours of running time:** that drive needed 6941 s in all, stops included.
- **The two trips that a dry run skips, and how the 2 hours count:** user, Q187, 2026-12-29,
  on the implementor's questions.
- **Status:** validated.

## M3. The bus
- **Powertrain bus only:** user, Q131, 2026-12-28. The shared intercept: user, Q140.
- **What it cannot see:** no copy of the fuel cut-off, the cylinder mode or the extra fuel
  was found on the powertrain bus.
- **The key and the freshness limits** are the inhibit's (user, Q187, 2026-12-29).
  `gen-inhibit/VALIDATION.md` has their basis.
- **Status:** validated.

## M4. When it runs
- **The VCM's command decides, not the throttle:** user, Q182, 2026-12-29: "by naturally
  being aware of the VCM's torque request like the old script was, we simply fall back to
  normal VCM control once it starts trying to use the generator again".
- **It is soon enough** (`idle_exit_command.txt`): the throttle opened 353 times after 3 s or
  more of idle, 107 of them at 40 mph or more. The command left idle first every time, 0.5 to
  2 s before the throttle opened.
- **The idle line** is the VCM's own command with a reference of 1000 rpm, measured up to
  4942 rpm. In 4104 s of idle at 40 mph or more, the torque was within 10 Nm of it in
  99.9 % of the time (`idle_speed_highway.txt`). The old script ended a push at a fixed
  torque. The idle line reaches such a value by itself as the speed rises, and that made its
  speed cycle.
- **600 rpm:** at 40 mph or more the engine idles over 600 rpm in 98 % of the time, mostly at
  700 to 800 (`idle_speed_highway.txt`).
- **40 mph:** user, Q145, 2026-12-28. 4140 rpm of the traction motor is 40 mph (64.3 rpm for
  each km/h). 4-Low is not handled (user). 37 mph keeps a run from ending and starting again
  at the limit.
- **0.1 s for the engine speed** (user, Q187, 2026-12-29): the module drives the engine on
  this value. In 54 hours of the truck's logs, `0x054` was missing by itself for over 50 ms
  four times with the engine turning before and after it, and for 145 ms at most. The whole
  bus was silent for 100 to 500 ms 108 times in the logs, so an old speed ends the run and
  does not trip.
- **The 1 s:** *model:* a run that starts as the throttle shuts reaches 3100 to 4400 rpm.
  From 0.6 s on, nothing of that is left.
- **Status:** validated.

## M5. The speed controller
- **1800 rpm, 300 rpm to each side:** user, Q135, 2026-12-28. In the drive of 2026-06-17 the
  engine was in fuel cut-off at 1810 rpm (median).
- **5 Nm and 10 Nm a frame:** *model:* how soon the braking comes matters more than how
  strong it is.
- **The limits win over the steps** (user, Q187): the cap falls by more than 10 Nm in a frame
  if the speed rises by over 60 rpm in it. At 2300 rpm the VCM's idle line asks for 42.1 Nm of
  braking, and M6.2 allows 40.
- **The inverter:** measured (`shared/models/gene/gene.md`).
- **The ECM's sequence and the holding torques:** the drive of 2026-06-17, and the *model*.
- **Status:** basis pending: the simulation of M9.1 must show that the controller holds the
  band with these figures.

## M6. The torque limits
- **The cap:** user, Q176, 2026-12-29: "err on the side of simplicity here". So it is one
  line with two limits.
- ***Model,*** with the controller stuck at the cap for 40 s (`cap_table.txt`,
  `cap_cutoff.txt`):

  | Cap | Highest speed in the worst state of the ECM | With 10 Nm more from the engine than ever measured |
  |---|---|---|
  | as specified | 2114 rpm | 2169 rpm |
  | the same, but it stops at 0 | 2267 rpm | runs away |
  | zero point at 2300 rpm | 2300 rpm | 2353 rpm |

- **It can still hold a fuel cut-off:** *model:* at 1837 rpm on six cylinders and 1901 on
  four.
- **40 Nm of braking:** *model:* 15 Nm turn the worst rise around before the top of the band.
- **Status:** validated as the first values. The truck decides on the zero point (M10.1).

## M7. Trips
- **Four trips of its own:** user, Q182, 2026-12-29, in place of nine in the draft before.
  "Out of the band" also catches a repeating speed cycle and a stall. Its window starts new
  with each run (user, Q187).
- **3000 rpm:** user, Q138. *Model,* with the module stuck at 50 Nm: the peak is 3060 rpm, and
  the VCM's own command brings the speed under 2100 rpm after 0.6 s (`cap_latch.txt`).
- **Status:** basis pending for the numbers in brackets.

## M8. Control and diagnostics
- **Separate from the inhibit's:** user, Q140.
- **Status:** basis pending: the diag frame's ID.

## M9. Tests
- **The simulation first, with the old script as its control:** user, Q141, 2026-12-28.
- **The two test switches:** user, Q187, 2026-12-29.
- **The truck's steps and the routine:** user, Q182 and Q183.
- **No scan tool:** the VCM asks the ECM for its status and its spark timing only while no
  scan tool does (M2).
- **Status:** basis pending for the numbers in brackets.

## M10. Open
- **The ending:** user, Q142, 2026-12-28: to be decided, leaning towards sudden.
