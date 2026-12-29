# shared/models/: the models

Models of what the products work with but do not contain: the truck's pack,
its controllers, its generator inverter and the charger. This file is the index of the models and the
description of their common interface.

The modelers own this folder (AGENTS.md, "Who owns what"). A change to the
interface goes to the modeler's reviewer first, because every harness that
connects to it changes with it.

## The models

| Folder | What it models | Doc | Pinned by |
|---|---|---|---|
| `pack/` | the truck's 116-cell A123 LFP pack | `pack/pack.md` | charge-interposer |
| `loads/` | the truck's HV-side loads, and steps in its 12 V load | `loads/loads.md` | charge-interposer |
| `bms/` | the A123 BMS: `0x410`, `0x411`, `0x420`, `0x430`, `0x440` | `bms/bms.md` | charge-interposer |
| `vcm/` | the VCM, the truck's vehicle controller: its charge control, `0x18EFC000`, and its evap flag, `0x649` (used by charge-interposer), and its generator command, `0x051` with `0x644`, `0x617` and `0x5A0`: the start request, its retry, its give-up and the count of failed starts, the speed loop and a stall (used by gen-inhibit) | `vcm/vcm.md` | charge-interposer, gen-inhibit |
| `gene/` | the GENE MCU, the generator inverter: how it takes `0x051`, its torque answer, its limit and its status frames | `gene/gene.md` | gen-inhibit |
| `engine/` | the engine and its ECM: inertia, drag, torque, the idle governor, starting and stalling. Fueling, extra fuel at a closed throttle, and running on four of the six cylinders are inputs | `engine/engine.md` | gen-inhibit |
| `charger/` | the Bel Fuse charger/inverter, charging: `0x18FFD4C0` to `0x18FFD9C0` | `charger/charger.md` | charge-interposer |

Each project's `shared_pins.json` has the tag that it pins.

Not models:

| Folder | What |
|---|---|
| `python/` | the package `vtrux_models`: the interface, the frame codecs, and the truck and the generator set wired together. See `python/README.md` |
| `fidelity/` | the checks of the models against real captures. See `fidelity/README.md` |

## Using a model

Put `shared/models/python` on `PYTHONPATH`. Each model's folder is then a
module of `vtrux_models`:

```python
from vtrux_models import Clock, connect
from vtrux_models.charger import Charger
from vtrux_models.truck import Truck

clock = Clock()
truck = Truck(clock, evap=True, pack=dict(soc_pct=79.0))
charger = Charger(clock)
connect(truck.pack, "pack_v", charger)
connect(charger, "delivered_current_a", truck.pack, "charger_current_a")
connect(charger, "evse_wake", truck.vcm)
truck.vcm.charge_control.start()
```

`Truck` is the pack, the loads, the BMS and the VCM with its charge control,
already wired. It gives each of them the frames of the others, as the bus does. A
harness that makes the models itself must deliver them.
A harness may make and wire them itself.

The models need Python 3.10. The BMS, the VCM's charge control and the charger
need `cantools` too, and read the vehicle DBCs of the public canbus-reveng-vtrux-coda repo:
`VTRUX_PUBLIC_REPO` names the clone, or `wire.set_dbc_dir()` the folder.

## The interface

The code is `python/vtrux_models/interface.py`. A model opens no bus, imports
no project code and reads no host clock.

### CAN ports

- A model names its ports in `PORTS`. Every model here has one, `pt`, the
  powertrain bus.
- `model.ports["pt"].deliver(frame)` gives the model a frame. The model acts
  on it at once and ignores an id it does not read.
- `model.ports["pt"].drain()` gives the frames the model has sent since the
  last call, in order.
- A `Frame` is `(t, arb_id, data, ext, sender)`:
  - `t` is seconds on the model's clock. Frames are delivered in the order of
    their times. Frames with the same `t` are delivered in the order they
    were on the bus. A harness that reads its bus once a pass may give every
    frame that pass's time.
  - `sender` says who sent the frame, for a harness or model that counts
    genuine and injected frames apart. A real receiver cannot see it, so no
    model's behaviour may depend on it.

### Signals

- **A model reads only what the real unit can observe:** CAN frames on its
  ports, and signals. No signal carries another model's internal state (user,
  2026-12-28).
- A signal stands for a real physical link that is not CAN: the current and
  voltage on the HV cable, a contactor, or a wire into a unit's GPIO, such as
  the HVIL loop, a wake line or a key line. The model's doc says which wire it
  is, which way it goes, its states, and how that is known.
- Two links of the generator set:
  - **the shaft**, between the engine and the generator, which turn as one: the
    generator's torque goes to `engine/`, and the speed comes back;
  - **the throttle wire**, from the VCM to the ECM: the throttle position in %, as
    the ECM reads it. The VCM repeats that reading on the powertrain bus, in `0x395` B7.
- An input can also be a harness's own switch or figure, such as `engine/`'s `fueling`, `gene/`'s
  `brake_limit_nm`, `loads/`'s `p12_w` or the load that `vcm/` is asked for. The model's doc names them.
  No other model drives such an input.
- **`engine/`'s `extra_fuel` has no default.** A harness must choose (`engine/engine.md`, "The extra fuel").
- **The ranges of `engine/`'s `ecm_shift_nm`** were measured with the generator driving the engine at a throttle
  reading of 0. They hold only there, and differ by `extra_fuel` (`engine/engine.md`, "Signals" and "Known gaps").
- `INPUTS` and `OUTPUTS` give each signal's name, unit and meaning.
- `connect(source, "output", model, "input")` joins two models. The input
  reads the output's value at the moment the model asks for it.
- `model.set_input(name, value)` drives an input by hand, for a link the
  harness carries between two processes. An input cannot be both connected
  and set.
- `model.output(name)` reads an output.
- An input with no default must be driven. Reading it undriven is an
  `InterfaceError`. `model.undriven()` lists them.

### The generator set

`vtrux_models.genset.GenSet` is the VCM with its generator command, the inverter and the
engine, wired by the shaft and the throttle wire:

```python
from vtrux_models import Clock
from vtrux_models.genset import GenSet

clock = Clock()
gs = GenSet(clock, gen_command=dict(start_at=1.0), extra_fuel=False)
while clock.now() < 20:
    clock.advance(0.01)
    frames = gs.run_pass()          # what the VCM and the inverter sent
```

- **Something between the two:** `between(frame, to)` gets each frame of one side and gives
  the frames that reach the other side. `to` is "gene" or "vcm". So a bridge can sit on the bus.
  G5 of `fidelity/genset_check.py` puts the old smog script there.
- **On two real buses,** or in two processes, a harness makes the models itself. The VCM is on one
  side of the bridge, and the inverter with the engine on the other. The throttle wire does not go
  through the bridge: `connect()` it, or carry it with `set_input()`.
- **In a pass** the VCM goes first, then the inverter, then the engine. The inverter reads the
  shaft's speed from the pass before.
- It runs on the virtual clock and on `HostClock`.

### The clock

- `Clock` is virtual time. Only `advance(dt)` moves it.
- `HostClock(scale, max_gap_s)` follows the host. `tick()` moves it once a
  pass. `max_gap_s` drops the time of a pass that came late.
- All models of one harness take the same clock.

### A pass

In this order:

1. `clock.advance(dt)` or `clock.tick()`.
2. `deliver()` every frame read from the bus.
3. `step()` every model: its state moves on to the clock's time.
4. `emit()` every model: it makes the frames that are due.
5. `drain()` every port, and send the frames.

A harness injects a fault or a test stimulus between steps 3 and 4, or before
step 3. `Truck` steps its models in the order their results depend on.

- A frame that is due several times in a late pass is sent once for each
  slot, up to a limit in the model. Past the limit the slots are dropped.
- The VCM's `0x051` has a limit of one frame a pass. A burst would make gaps
  shorter than the truck's shortest, 3.97 ms. Its next frame takes the next
  slot of the 10 ms grid that is 3.97 ms away or more.
- `next_due()` says when a model next has a frame to send, for a harness that
  sleeps between passes. The pack and the charger's current also move between
  frames, so they need steps of their own. The checks step every 10 ms.

### Adding a model

- Give it a folder, `<model>/`, with `<model>.py`, `__init__.py` and
  `<model>.md`, and a row in the table above.
- Derive it from `Model`. Fill `NAME`, `PORTS`, `INPUTS` and `OUTPUTS`, and
  any of `_on_step(t, dt)`, `_on_emit(t)`, `on_frame(port, frame)` and
  `next_due()`.
- Use `Cadence` for a periodic frame.
- A model with a control loop faster than the harness's pass runs that loop
  itself, up to the clock's time in `_on_step()` and up to `frame.t` in
  `on_frame()`.
- Log through `logging.getLogger("vtrux_models.<model>")`.

## A model's doc

`<model>.md` holds what the model covers and leaves out, its ports, signals,
parameters and switches, the data it was fitted on, and each check against
real data by the model's commit (AGENTS.md, "Spec, validation and
verification"). How close a model must be for a project is in that project's
spec.
