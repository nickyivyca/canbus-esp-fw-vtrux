# shared/models/python/

The Python package `vtrux_models`. Put this folder on `PYTHONPATH`. The
package adds `shared/models/` to its own search path, so each model's folder
is a module of it (`vtrux_models.pack` is `shared/models/pack/`).

| File | What |
|---|---|
| `vtrux_models/__init__.py` | the package: exports the interface and finds the models |
| `vtrux_models/interface.py` | the common interface: `Clock`, `HostClock`, `Frame`, `CanPort`, `Signal`, `Model`, `connect`, `Cadence`. Described in `../MODELS.md` |
| `vtrux_models/wire.py` | the powertrain-bus messages: the `0x18EFC000` page codec, and `encode` / `decode` through the public repo's DBCs |
| `vtrux_models/table.py` | the lookup of a fitted curve |
| `vtrux_models/truck.py` | `Truck`: the pack, loads, BMS, VCU and VCM wired together |
| `vtrux_models/genset.py` | `GenSet`: the VCM's generator command, the inverter and the engine wired together |
| `test_interface.py` | the interface's own tests, with `--can-fail` |
