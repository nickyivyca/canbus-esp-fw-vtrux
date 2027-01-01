# gen-inhibit/engine-monitor/

The engine monitor module, for WiCAN Pro images only: it holds the engine at a higher speed
with the generator while the VCM lets it idle, so that the ECM can run its catalyst and O2
sensor monitors. Its code is
`../firmware/main/gi_engmon.c`/`.h`, `gi_engmon_page.c` and `gi_engmon_web.c`/`.h`, with unit
tests in `../test/engine_monitor/`. The bench builds `pro_engmon`,
`pro_engmon23` (M6.3's 2300 rpm) and `pro_engmon_*` (the test images, `../firmware/README.md`) have it. No image
for the truck has it. Owners are in the project's file map, `gen-inhibit/README.md`.

| File | What |
|---|---|
| `SPEC.md` | the module's requirements, M1 to M10 (the gen-inhibit reviewer's) |
| `VALIDATION.md` | why each requirement is written as it is (the gen-inhibit reviewer's) |
| `diag/` | the module's diag frames: the schema doc and the DBC (the gen-inhibit reviewer's) |
| `VERIFICATION.md` | the test results (the gen-inhibit tester's) |
| `VERIFICATION-manifest.txt` | the hashes of the run files that it cites, made by `../tools/verification_manifest.py write --doc ... --manifest ...` |
