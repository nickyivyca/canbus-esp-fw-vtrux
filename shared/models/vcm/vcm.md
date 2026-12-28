# The VCM

`vcm.py`, class `VCM`: one frame of the VCM, `0x649` VCM_EvapControl, which
says whether an evap purge is pending.

"Spec" is the charge-interposer spec.

## What it models

- `0x649` every 50 ms, from the moment the model is made.
- Byte 4 bit 7, `vcm_evap_active`: 1 for the whole session if a purge is
  pending, otherwise 0 (spec 3, 7).

## Ports, signals and parameters

- **Port** `pt`: sends `0x649`. It reads nothing.
- **Signals:** none.
- **Parameter** `evap` (default False): a purge is pending.

## Known gaps

| Gap | Direction of the error |
|---|---|
| The other bytes are 0, the counter included. Their meaning during a charge is not known. | A product that checks the counter would see it stand still. |
| The flag does not change during a session. | A flag that changes in a session is not shown. |

## Data it rests on

The flag was 1 from the first frame in the 3 captures with an evap ceiling,
and 0 in the 60 s before each of the other Low Power commands of the first
survey (spec 7). The sweep of 2026-12-08 found one start-up transient with
the flag at 1 (`vtrux_20260925_155857`).

**Pins:** none.

## Checks against real data

**None is committed.** Every fidelity check that sets `evap` runs this model,
and none judges `0x649`.

## The move into shared/models/

`../fidelity/move_check.py` compares it with the flag that
charge-interposer/main 2571fc55 sent from its VCU class. See
`../fidelity/README.md`, "Results".

One order can differ. When a pass comes so late that several frames are due,
the order of `0x649` against `0x18EFC000` within that pass can change. The
frames of each id are the same.
