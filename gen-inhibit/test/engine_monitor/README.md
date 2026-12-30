# gen-inhibit/test/engine_monitor/

The implementor's unit tests of the engine monitor module, `firmware/main/gi_engmon.c`,
`gi_engmon.h` and `gi_engmon_page.c`. The spec is `gen-inhibit/engine-monitor/SPEC.md`; the
tests cover M2 to M7 and the status of M8.2. The hook into the intercept, the bus and the
requests are tested in `../gen_inhibit_shim/` (`shim_test_engmon`). No engine is behind
these tests: the simulation of M9.1, with the models, is the tester's.

They need only gcc, make and Python 3.

```sh
make && ./engmon_test         # the cases
make asan && ./engmon_test    # the same, with ASan and UBSan
make switches                 # the test switches stop a firmware build
python3.13 -B mutate.py       # do the cases notice a change?
```

| File | What |
|---|---|
| `engmon_test.c` | the parts, one by one: the VCM's command and its idle line, the cap and the limits, the controller, a run's start and normal end. It has `main()` |
| `engmon_module_test.c` | the module as a whole, with the truck's frames made in the file: the modes, the answer, the 2 hours, each trip, and what a dry run does not judge |
| `engmon_page_test.c` | the module's status, the object `engine_monitor`: whole pages, and every name in M8.2's table |
| `engmon_test.h` | what the three share |
| `mutate.py` | changes one thing at a time in a copy under `scratch/`, and names the case that must fail |
| `Makefile`, `.gitignore` | the build |

- **The figures in the cases are written out again,** and not taken from `gi_engmon.h`. A test
  that used the header's names would agree with any value.
- **Only the WiCAN Pro's images built with `GI_ENGINE_MONITOR=1` have the module,** such as
  the variant `pro_engmon`. No other image compiles any of it.
- **Two switches are for the host simulation only** (M9.1): `-DEM_SIM_STUCK_AT_CAP=1` and
  `-DEM_SIM_NO_CAP=1`. An ESP-IDF compile with either one stops with an `#error`.
  `make switches` checks that.
