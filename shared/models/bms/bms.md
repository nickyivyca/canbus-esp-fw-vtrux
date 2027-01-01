# The BMS

`bms.py`, class `BMS`: what the A123 BMS broadcasts about the pack, how it closes the
contactors after a wake, and how it closes a session out.

"Spec" is the charge-interposer spec. Artifacts are in reverse-it, under
`projects/vtrux/notes/artifacts/`.

## What it models

- `0x410`, `0x411`, `0x430` and `0x440` every 50.055 ms and `0x420` every 100.11 ms,
  from the moment the model is made, while its charge wake gives it power. That moment is
  its wake. The five go out together, `0x420` in every second set.
- **The period is the truck's, not a round 50 ms.** The VCM's page 01 comes every 300 ms.
  So the two do not keep step, and the newest `0x410` is anywhere from 0 to 50 ms old at a
  page 01, as on the truck. At 50.000 ms that age would stay the same for a whole session.
- **The SoC, twice.** `bcm_soc` in `0x410` has steps of 0.5 %, rounded to the
  nearest. `0x411` has the same SoC in steps of 0.01 %, and the VCM goes by it
  (`../vcm/vcm.md`, "The cutoff").
- **The charge-current permission** (`bcm_chg_max`). It follows the reported
  SoC: 30 A per % below 98.2 %, then 6 A per %, then 0 A at 100 %. The
  highest value is 300 A.
- **The first frames after a wake** (B2a). The first SoC is too low for about
  1 s. `bcm_chg_max` and `bcm_cell_vmax` read their fill values, and Ready is
  off. The first `0x430` of a wake is the only one with the fill value.
- **The HVIL line.** One rule, which the user accepted on 2026-12-31: while the line is
  open, the contactors open if they are closed, and do not close if they are open. They
  open by way of EPO (see "The end of a session"). That they do not close is not in any
  capture (see "What the closing follows").
- **The closing of the contactors.** The BMS wakes with them open. At a plug-in the model
  closes them with no command, 4.87 s after Ready. That is an assumption (see "What the
  closing follows"). `0x440` `bcm_mainc_stat` goes through these states, in s after the
  first frame:

  | State | 0 | 2 | 5 | 7 | 8 | 9 | 12 |
  |---|---|---|---|---|---|---|---|
  | Name in the DBC | `ALL_OPEN` | `CLOSE_MAINR` | `CLOSE_MAINN` | `WAIT_PRECHARGE` | `CLOSE_MAINP` | `OPEN_MAINR` | `MAIN_P_CLOSED_CHARGE` |
  | Truck, the median of 47 plug-ins | 0.02 | 5.32 | 5.47 | 5.57 | 5.97 | 6.02 | 6.12 |
  | Model | 0 | 5.31 | 5.46 | 5.56 | 5.96 | 6.01 | 6.11 |

  `0x410` `bcm_chgc_stat` is 1 from the closing to EPO. `0x410` `bcm_mainc_stat` stays 0
  in a charge. After a handle pull the BMS boots with the contactors open and loses its
  power before it would close them. See "What the closing follows".
- **The end of a session.** The HVIL line opens, EPO follows 0.25 s later, and
  the contactors open 0.04 s after EPO. The BMS does this by itself. The VCM
  opens the HVIL line, after its flow drop, by the charger's `shutdownSource`
  that it reacted to (spec 6's table; user, 2026-12-28):

  | Source | Truck: HVIL opens after the flow drop | Model | Truck: EPO after HVIL |
  |---|---|---|---|
  | 11, a handle pull | -0.02 to 0.04 s (13 endings) | 0.03 s | 0.24 to 0.30 s |
  | 3, the charger stops first | 0.83 to 1.03 s (24) | 0.88 s | 0.24 to 0.30 s |
  | 4, battery-led | 0.92 and 1.01 s (2) | 0.96 s | EPO comes first |

  A start that fails, with source 0, is not modelled (user, 2026-12-31). In the one
  capture, `vtrux_980charge`, HVIL opened 0.51 s after the flow drop, and EPO came 0.25 s
  after that.

- **A battery-led ending** (source 4) starts with the BMS's own EPO. The
  contactors open 0.19 s after it (truck: 0.09 and 0.29 s). The VCM drops the
  flow 0.14 s after it sees `bcm_epo` (truck: 0.14 and 0.19 s). There are two
  such endings, both on the original pack. In the model the injected fault `epo`
  starts one.
- **The loss of power after a handle pull** (B2b). Its charge wake falls. The BMS
  sends for 0.4 s more, then nothing. 0.8 s after the line is back it sends
  again, from a boot: the first SoC too low, the fill values, EPO and
  charge-done cleared, the contactors open. Ready comes 0.57 s after the first
  frame, and `bcm_chg_max` then ramps up from 150.75 A. See "The wires". After more than
  5 s without power, Ready comes 0.43 s after the first frame, as at a wake.
- **Charge-done** (`bcm_chg_done`). The BMS sets it by itself when the charge
  current has stopped: the pack current, as a mean over 5 s, is below 1.25 A for
  62 s, with the contactors closed for charging (user, 2026-12-28). It does not
  follow the VCM's Low Power. It stays set when the current comes back. A loss of
  power clears it. The truck's BMS has its own limit and time. They are not known:
  the figures are what fits the captures.
- Injected faults, for a harness.

## Ports and signals

**Port** `pt`: sends the five frames. It reads none.

| Input | Unit | Meaning |
|---|---|---|
| `soc_pct`, `vmax`, `vmin`, `pack_v`, `current_a`, `balancing_cnt`, `temp_c` | | the pack's own state, which the BMS measures |
| `hvil_line` | level | the HVIL line, from the VCM: 1 high (closed), 0 low (open) |
| `bms_wake` | level | its charge wake, from the VCM: 1 high, 0 low |

Each input must be driven.

| Output | Unit | Meaning |
|---|---|---|
| `contactors_closed` | bool | the main contactors are closed: state 11 or 12. The BMS drives them, inside the pack |
| `chg_max` | A | the charge-current permission, without the fill values. No model reads it. It is there for the checks |

## The wires

No document or capture shows the pack's 16-pin connector pin by pin. What is
known comes from VIA's service documents (reverse-it,
`projects/vtrux/notes/via-docs/via-docs.md`) and from the frames around the
captures' starts and endings, in `interposer-firmware/`: `bms_wake_chain.txt`,
`bms_wires_endings.txt`, `bms_wake_line.txt` and `bms_boot_frames.txt`.

| Wire | Direction | States |
|---|---|---|
| **HVIL line** | the VCM to the pack | high: closed. Low: open, and the BMS opens the contactors |
| **The charger's wake output** | the charger to the VCM | high: awake |
| **The BMS's charge wake** | the VCM to the BMS | high: the BMS has power. Low: it has none |
| **Contactor drive** | the BMS to the contactors, inside the pack | open, closed |

**The HVIL line.** The VCM's connector P24 has the pin that drives it, H4, and
the pack's manual disconnect is in the loop. `bcm_hvil_mon` reads it. It falls
2 to 54 ms after the VCM's `0x644` B0 goes to `07`, in every ending.

**Who wakes whom.** The charger wakes the VCM, and the VCM wakes the BMS (user,
2026-12-28).

**What the models assume.** The user accepted these four as the simulator's
assumptions on 2026-12-28. The times are measured. Nobody has traced the wires.

| | Assumption | Where |
|---|---|---|
| B | The VCM switches the BMS's charge wake, and that line powers the BMS. When it falls, the BMS loses power and goes silent. | here |
| C | A stop with the plug left in: the charger's wake output keeps the VCM awake. The VCM goes silent 2.30 s after its last command, and the BMS's charge wake falls 0.49 s after that. | `../vcm/vcm.md` |
| D | A handle pull: the charger's wake output falls 0.1 to 0.2 s after the VCM's stop. With the control pilot still there, it comes back about 0.75 s after the stop and falls for good about 2.7 s after it. The BMS starts again in between. With the pilot gone it stays low, and the BMS does not start again. | `../charger/charger.md` |
| E | The BMS sends for about 0.4 s after its charge wake falls. It sends again 0.36 to 0.85 s after the line is back. The model uses 0.80 s. | here |

What the captures show:

- **The BMS wakes with the VCM's switch bit, with or without the charger's wake
  output.** Before each of 32 plug-ins and 6 export starts the BMS was silent. Its
  first `0x410` came 0.04 to 0.14 s after the VCM's `0x592` showed the switch, the
  same for both. In export the charger's `wakeOutput` is not 1, and the charger's
  first frame comes after the switch.
- **At a plug-in the charger is first on the bus.** Its first frame comes up to 0.16 s before
  the VCM's `EVSESwitchState`, and in three more than 1.5 s before.
- **At a handle pull the lines move together.** `bcm_on_plug` changes within 0.07 s
  of `EVSESwitchState`, which comes every 0.1 s. `wakeOutput` comes every 0.4 s.
  So the delay of each link cannot be measured.
- **After a stop with the plug in, the VCM goes silent first.** In 26 endings its
  last `0x592` came 0.39 to 0.76 s before `bcm_on_plug` fell, and it still showed
  the plug in.
- **With the VCM still on, the BMS's wake falls with the charger's.** In 4 more
  stops `EVSESwitchState` and `bcm_on_plug` fell within 0.06 s of each
  other, 1.15 to 1.35 s after the charger's last frame.

**Not proven:**

- which wires these are, and which one `bcm_on_plug` and `bcm_chga_mon` read. In
  a boot `bcm_on_plug` rises 0.04 s after the first frame, always;
- whether the VCM switches the BMS's supply itself, or a relay does. The truck's
  low-voltage fuse box has a relay for the charge wake (K3), a fuse for the
  charger's (F19), and diodes for export (D1) and for the plug (D3);
- that the silence is a loss of power. It is an inference from the frames:
  `0x410` stops 0.33 to 0.45 s after `bcm_on_plug` falls. In 7 of 13 pulls it came
  back after 0.78 to 1.01 s, with the frames of a start. In 5 it stayed away. In
  the last, `debuglog_M6`, the line was low for only 0.25 s, and the BMS sent on
  with no reset. The charger's control pilot decides whether it comes back
  (`../charger/charger.md`);
- how the delay at a pull divides: between the charger's output, the VCM and the
  BMS's charge wake. The model puts all of it in the charger. The VCM passes the
  line on at once;
- the boot time. After a pull the first `0x410` came 0.36 to 0.85 s after
  `EVSESwitchState` was back. At a plug-in it took no more than about 0.2 s.

**EPO is the BMS's own.** The VCM has an EPO bit and a contactor bit in `0x400`. In
a charge that frame reads `08`: neither is set. In the two battery-led endings the
VCM's bit came 0.18 s after `bcm_epo`.

## What the closing follows

In the model it follows the BMS's own Ready, whatever the VCM and the charger do. **That is
an assumption.** The frames show only that no close command comes before it on CAN. A wire
from the VCM or the charger is not excluded. `interposer-firmware/bms_closing_events.py` read every
boot of the BMS in the archive, 202, and `bms_closing_records.json` holds the plug-ins and
the pulls. 50 of the boots are a plug-in that closes the contactors. Three of the 50 are
second copies of a start, in another log of the same capture: `debuglog_M3_T11`,
`debuglog_M6_T21` and `truklog_M0_T10`. So there are 47 different ones.

- The first step comes 4.77 to 5.06 s after Ready, median 4.89 s, and state 12 comes 5.96 to
  6.25 s after the first `0x410`, median 6.12 s.
- **No command comes before it on CAN.** The VCM's `0x400` reads `08` at a plug-in, and its bit for
  the contactors stays 0. In 12 starts all frames on the bus were compared, and none
  changes each time before the first step.
- **The VCM's late frames did not move it.** In one start
  (`vtruxchargeafterscottsvalley`) the VCM's commands came 0.77 s late and HVIL closed at
  0.98 s, and the first step came at 5.32 s, as in the others. In one of `vtrux_980charge`
  the VCM sent no `0x18EFC000`, and the contactors closed.
- **A key-on and an export are different, and not modelled.** There the VCM sets the
  contactor bit in `0x400`, and state 11 comes about 1.17 s after the first frame.
- **HVIL must be closed.** This is the HVIL line's rule at the top of this file. The user
  accepted it on 2026-12-31, and no capture shows it. In every plug-in HVIL closed at least 4.3 s before
  the first step. No capture shows a BMS that is awake that long, at a plug, with HVIL
  open. The model does not close with HVIL open. If HVIL closes later than 4.87 s after
  Ready, the steps start then.
- **EPO in the steps ends them.** In `debuglog_M4_T20` EPO came in state 5, and state 14
  0.04 s after it. The model does the same.

**The charger comes after it.** On the truck the charger is first in state 12 at 2.44 to
4.87 s after the closing, median 2.82 s (45 starts). The VCM's flow bit follows, at a median
of 0.13 s after that and 9.1 s after the BMS's first frame. The models do not hold each
other to that order. The charger goes to state 12 when the VCM asks, with the contactors
open too. So a harness calls the VCM's `start()` about 9.1 s after the BMS's first frame
(`../vcm/vcm.md`). After a replug the VCM waits that long by itself (`../vcm/vcm.md`, "A
session after a replug").

## Parameters and switches

| Name | Default | Meaning |
|---|---|---|
| `stale_wake` | on | B2a (user, 2026-12-08) |
| `wake_soc_low_pct` | 10 | how far the first SoC reads low, in % |
| `wake_soc_s` | 1.03 | how long. A longer time tests a product, not the model |
| `stuck_chg_max` | none | pins the permission at this value, in A |
| `fault_at`, `fault_kind` | none | one fault at this time: `overvolt`, `alarm`, `epo`, `contactor` or `hvil`. After `epo` the contactors open, and after `hvil` EPO comes, as on the truck. The VCM then ends the session |

B2b's switch is the charger's `pilot_lost_s`, and `hvil_early` is the VCM's.

`bms_chg_max(vmax)` is the permission by cell voltage that was used until
2026-10-10. Nothing here calls it. It stays so that a check can show the
difference.

## Known gaps

| Gap | Direction of the error |
|---|---|
| **Charge-done can come before the truck's.** The model sets it after 62 s below 1.25 A. The truck took 61.6 to 278.3 s. The long times are slow tapers to a full pack. | Up to 216 s too early at the end of a full charge. A stop of the current gives the truck's time to 2 s. |
| At EPO the truck also sets the alarm TYPE3, and `bcm_cpwr_cmd` goes to 0. The model leaves them. | A product that reads only those sees no end of the session. |
| `0x400`, the VCM's command to the BMS, is neither sent nor read. On the truck the BMS shuts down 0.17 s after it stops (`battery-fault-codes.md`). | A lost VCM is not shown. |
| The hold-up is always 0.4 s. After a stop with the plug in, the truck's last frame came 0.10 to 0.20 s after the line fell, and after a pull's last fall 0.15 to 0.91 s. | The last frame is up to 0.3 s late, or 0.5 s early. |
| A stop with source 11 and the plug still in opens HVIL as a handle pull does. The one clean capture of such a stop (`chargingafterturning`) ended 84 s later with source 3, and HVIL opened 0.87 s after the flow drop. | HVIL may open too early there. |
| **The age of the newest `0x410` at the VCM's page 01** goes down by 1.1 ms a second. On the truck it goes down by 0.68 to 1.05 ms, because its page 01 comes every 300.0 to 300.1 ms, and the model's every 300.0 ms. | The age goes through its whole range, 0 to 50 ms, in 45 s. On the truck that takes 48 to 73 s. |
| The five frames of a set go out at the same moment. On the truck `0x411` comes 4 ms after `0x410`, `0x420` 13 ms, `0x430` 30 ms and `0x440` 40 ms, each to a few ms. | A change of the pack shows on `0x430` and `0x440` up to 40 ms earlier than on the truck. |
| Only the closing at a plug-in is modelled. A key-on's and an export's need the VCM's `0x400`. | The BMS closes for a charge only. |
| `bcm_hvil_mon` reads closed from a wake's first frame. On the truck it closed after 0.23 to 0.98 s. | HVIL reads closed up to 1 s too soon. The contactors are open then. |
| `bcm_vbus_pos` is the pack's voltage from the first frame. On the truck, in the three starts looked at, it reads under 60 V until the first step, and the pack's voltage from the end of the precharge on. `bcm_vbus_neg` and `bcm_vbat` have fill values in a wake's first frames. | A product that reads the bus voltage sees it 5 s too soon. |
| At a wake the truck's alarm goes from none to TYPE2 at 5.4 s in most starts, and `bcm_chga_ena` to 1 at about 8.5 s, in three starts looked at. The model's stay at 0 and at 1. | Not shown. |
| By default every handle pull is a slow one, and the BMS starts again after it. On the truck 8 of 13 were (`../charger/charger.md`, "The default is a slow pull"). | A harness that wants a BMS that stays silent makes a quick pull: `unplug(t, PILOT_LOST_QUICK_S)` (`../charger/charger.md`). |
| The permission falls 30 A per % on its ramp. On the parts truck it fell 26.8 A per %, and in the three other charges 30.0 to 30.1. | For the parts truck, up to 14.7 A too high, at 93.7 % SoC where it read 173.75 A. The charger's limit is far below that, so the current does not change. |
| The first SoC is always 10 % low. The captures show 4.0 to 20.5 %. | Inside the measured range. |
| `bcm_cell_overvolt` is set above 3.75 V and `bcm_cell_undervolt` below 2.0 V. The truck has never set the first (spec 7). | The real thresholds are not known. |
| `bcm_dis_max`, `bcm_gfd` and `bcm_lvbat` are constants. `bcm_cell_tmin` is always 2 degC under `bcm_cell_tmax`. | The truck's changes are not shown. |

## Data it was fitted on

| Part | Captures | Where |
|---|---|---|
| B2a | `partstruck`, `evap80`, `chargeagain3`, `chargingafterturning`: 4 wakes | `pins.json`, `reference.json` |
| B2b, Ready and the ramp | `partstruck`, `charge_M0_T59`: 2 resets. `evap80`: a flow drop where the BMS stopped sending after 0.5 s | `pins.json`, `reference.json` |
| The closing | the 47 plug-ins and 7 pulls of the archive, and 13 endings for `bcm_chgc_stat` | `interposer-firmware/bms_closing_records.json` |
| The permission | `charge_M0`, `full-charge-then-fail`, `vtrux_20260503_192242`, `vtrux_partstruck_charge`: the four charges that reach 100 % SoC | `partstruck_top_of_charge_p2.txt`; residuals by `interposer-firmware/bms_soc_chgmax_fit.py` |
| The periods | the 49 pinned charges of `../fidelity/fit_captures.json`, but for `vtrux_20260425_102730`, whose logger lost frames | `interposer-firmware/bms_frame_records.json`; the order of the frames: `bms_frame_order.txt` |
| Charge-done | 36 of the archived sessions, with 8 of the rises known so far | `interposer-firmware/chg_done_current.txt` |
| B2b, the silence and the boot | the 13 handle pulls of the corpus | `interposer-firmware/bms_wake_records.json`; `bms_boot_frames.txt` |
| The charge wake after the charger stops | the 26 endings with the plug left in | `interposer-firmware/bms_wake_chain.txt` |
| HVIL by source, EPO, the contactors | the 40 endings of a charge in the corpus: 13 with source 11, 24 with 3, 2 with 4, and a start that failed, with source 0, for EPO and the contactors only | `interposer-review-2026-09-22/handle_pull_sequence.txt`; spec 6 |

**Pins:** `pins.json` pins the B2a and B2b captures and `reference.json` by
sha256. The permission, and the delays of HVIL, EPO and the contactors, were
fitted on InfluxDB rows, and the wake line and charge-done on the log archive.
`pins.json` also pins the six extracts in reverse-it that hold them, and
`records.json`, the figures as the checks below read them.

`fits.json` names the captures behind the closing, the permission, the endings, the
charge wake and charge-done, part by part, and their extracts by sha256. Each capture's pin is in
`../fidelity/fit_captures.json`. For the closing it names the pinned ones: 8 of the
plug-ins and 1 of the pulls are in logs without a pin, which the extract alone holds. The
pins do not cover `0x592` and `0x644`, which
the figures of the wires also use. Those are held by the extracts only, and so
are the export starts in `bms_wake_chain.txt`.

## Checks against real data

Commit `f607e679`, 2026-12-31. The run files are in reverse-it (see
`../fidelity/README.md`, "Results"). `fid-bms-closing` is new there, and `fid-hvil-timing`
no longer judges source 14. The other checks gave the figures of `b690bdd1`. `fid-evap-ceiling` (`../vcm/vcm.md`) runs on
`0x411`, and the page 09 it judges is made from it.

| Check | Result | Run file |
|---|---|---|
| `fid-bms-periods` (BP) | **PASS.** A charge of 140 s. `0x410`, `0x411`, `0x430` and `0x440` come every 50.055 ms, band 49.550 to 50.565. `0x420` comes every 100.11 ms, band 99.600 to 100.645. The age of the newest `0x410` at the VCM's page 01 goes down by 1.1 ms a second, band 0.583 to 1.150. That age is 0.5, 12.5, 24.9, 37.4 and 49.5 ms at its 1st, 25th, 50th, 75th and 99th percentile. The median capture's is 0.0, 12.0, 25.0, 37.1 and 51.9 ms, and the band is 5 ms on each side. | `fid-bms-periods.txt` |
| `fid-bms-closing` (BC) | **PASS.** Two sessions: one with a slow pull, and one with a quick pull and a replug. So there are 3 plug-ins and one boot after a slow pull. The contactors close at the 3 plug-ins, in the captures' seven states and order, and stay open after the slow pull. The first step comes 4.85 s after Ready, band 4.717 to 5.112. State 12 comes 6.10 to 6.11 s after the first `0x410`, band 5.913 to 6.297. The later steps are at the captures' medians. `bcm_chgc_stat` goes to 1 with state 12, band -0.090 to 0.065. Each of the 4 wakes has one fill `0x430`, none with the contactors closed. None of the VCM's 186 commands with the flow bit on comes with them open. The first one after the replug comes 9.14 s after the first `0x410`, band 8.593 to 10.721. | `fid-bms-closing.txt` |
| `fid-stale-soc` (B2a) | **PASS.** The first SoC lasts 1.05 s, band 0.930 to 1.135. It reads 10.0 % low, band 4.0 to 20.5. The fill values are 1023.5 A and 8.19 V. | `fid-stale-soc.txt` |
| `fid-bms-reset` (B2b) | **PASS.** Two sessions, a slow and a quick handle pull. Slow: Ready drops at 1.56 s, band 1.397 to 1.692. It is back at 2.17 s, band 1.974 to 2.271. Quick: no reset, and the last `0x410` comes at 0.51 s, band 0.410 to 0.610. | `fid-bms-reset.txt` |
| `fid-charge-permission` (CP) | **PASS.** Against the four charges that reached 100 % SoC: the ramp falls 30.0 A per %, band 26.786 to 30.122. The step is at 98.2 % SoC, band 97.90 to 98.21, and lands on 10.8 A, band 10.0 to 11.25. 3.0 A comes at 99.5 %, band 99.46 to 99.64, and 0 A at 100 %, band 99.95 to 100. The highest cell changes nothing. `0x420` carries the value. | `fid-charge-permission.txt` |
| `fid-hvil-timing` (HV) | **PASS.** The modelled truck, and a session that ends with each source. HVIL opens after the flow drop, on the bus: source 11 at 0.0 s, band -0.12 to 0.14; source 3 at 0.86 s, band 0.73 to 1.13; source 4 at 0.96 s, band 0.82 to 1.11. EPO comes 0.25 to 0.26 s after HVIL, band 0.14 to 0.40. At source 4 it comes 0.15 s before the flow drop, band 0.04 to 0.28 s before. The contactors open 0.05 s after EPO, and 0.2 s after it at source 4, each in its band. | `fid-hvil-timing.txt` |
| `fid-wake-line` (WK) | **PASS.** Four sessions. Slow pull: `bcm_on_plug` falls at 0.16 s, band 0.027 to 0.274. `0x410` is silent for 1.05 s, band 0.681 to 1.114, and is back at 1.56 s, band 1.183 to 1.692. The plug bit then falls again. Quick pull: the last `0x410` comes at 0.51 s, band 0.374 to 0.674. A stop with the plug in: the plug bit falls at 4.46 s, band 3.564 to 4.820, and the last `0x410` comes at 4.81 s, band 3.712 to 4.967. The plug out after the flow drop: 1.09 s, band 0.977 to 1.578. The pilot's part is in `../charger/charger.md`. | `fid-wake-line.txt` |
| `fid-charge-done` (CD) | **PASS.** The BMS alone, with the truck's current in 29 stretches of a charge. The flag rises in 13 of the 13 stretches where the truck's did, and in 0 of the 16 others. It rises from 0.4 s after the truck's to 216.3 s before it, band 1.0 s after to 217.3 s before. It stays when the current comes back, as in 4 captures. A loss of power clears it, as 5 times on the truck. It does not rise with the contactors open, nor in Low Power at 10 A. `0x410` carries it. | `fid-charge-done.txt` |
| Their can-fail | **PASS.** 8 of 8 changes to BP, a round 50.000 ms among them, 3 of 3 changes to B2a, 4 of 4 to B2b, 6 of 6 to CP, 17 of 17 to BC, 13 of 13 to HV, 15 of 15 to WK and 11 of 11 to CD fail their check. The unchanged models pass. | `fid-mutations.txt` |
| `fid-records` | **PASS.** The rows of the four charges, of the 39 endings, of the 29 stretches, and of the plug-ins and pulls of BC read again from the extracts: 0 figures differ from `records.json` | `fid-records.txt` |
| `fid-reference` | **PASS.** The 5 pinned captures measured again, from the archive: 0 figures differ from `reference.json` | `fid-reference.txt` |
| `fid-fit-captures` | **PASS.** The 39 captures that the BMS was fitted on, and their extracts, are their pins. Its can-fail catches 7 of 7 changes. | `fid-fit-captures.txt`, `fits-tests-can-fail.txt` |

- The bands are the captures' own range, with 0.1 s (two frames of `0x410`) added on each
  side for the times. The check prints them as provisional. The
  charge-interposer reviewer accepted them as they are on 2026-12-08.
- BP's bands for the periods are the captures' range, with 0.5 ms added on each side. The
  check prints them as provisional. The charge-interposer reviewer accepted them as they
  are on 2026-12-29, and the bands for the age too: how fast it goes down, and its spread.
  A capture's period is the median, over every 20 frames in a row, of their mean time
  apart. `vtrux_20260425_102730` gives none: its logger lost frames in more than half of
  its runs of 20.
- BP's band for how fast the age goes down is the range of the 41 captures with 100 page
  01s or more, with 0.1 ms a second added on each side. That is what one step of a
  capture's period, 0.005 ms, makes. In this check a step of the models goes to the time
  of the next frame, because the 10 ms steps of the other sessions would hide 0.055 ms.
- BC's bands for the first step after Ready and for state 12 after the first `0x410` are the
  range of all the plug-ins, with one frame, 0.05 s, added on each side. The
  charge-interposer reviewer set them so on 2026-12-29. They are not an independent check:
  the closing was fitted on the same plug-ins.
- BC's band for the VCM's flow bit after the first `0x410` is made the same way, from 44
  plug-ins, and the check prints it as provisional. The VCM's 9.1 s after a replug comes from
  the same plug-ins.
- CP's bands are the four captures' own range. The check prints them as
  provisional. The rows are 60 s apart, so the step's place is only known to
  lie between two of them. Its band is what all four captures allow.
- CP is not an independent check: the curve was fitted on the same four
  charges.
- HV is not an independent check either: the delays were chosen inside the
  same endings' range. Its bands are that range with 0.1 s on each side. The
  check prints them as provisional. Source 4 rests on two endings.
- WK is not an independent check: the delays were chosen inside the same endings'
  range. Its bands are that range with 0.1 s on each side. The check prints them as
  provisional. It judges the times and the frames. It does not show which wires
  carry them, nor that the silence is a loss of power.
- CD gives the BMS the truck's own current, a second at a time, in each stretch of a
  charge with the flag off and a mean below 3 A. The band for how early it may rise is
  the approved rule's own, from the 8 rises it was fitted on. The check prints it as
  provisional. For the fitted captures it is not an independent check. For the 13
  pinned captures that the rule was not fitted on it is. Five of the 13 rises are in
  those. The model's flag comes 0.4 s after the truck's in `truk1log`, and before it by
  0.2 s in `vtrux_20260627_164210`, 14.8 s in `vtrux_20260912_192748`, 25.5 s in
  `vtrux_20260726_191901` and 48.1 s in `vtrux_20260816_111915`. Three stretches there
  have no rise, on the truck or in the model.
- **Not checked against real data by a committed check:** the injected faults other
  than `epo`.
