# wican_test_images/

Sources of the test-equipment images for the MeatPi WiCAN OBD, to `SPEC.md`
(user, 2026-12-04). Test equipment, not product code: built images are never
committed; they go to Seafile with a manifest, and each consumer pins them by
hash (SPEC W2, W6, W8).

## Owners (the per-file exception to shared ownership, SPEC W4)

| Folder | Image | Owner |
|---|---|---|
| `jammer/` | dominant pulses on the WiCAN's CAN port, to drive another node bus-off, NOT FOR VEHICLE; uses `jam_pulse` from `../x2_test_images/jammer/components/jam_pulse` and that jammer's `main/console_usj.c`, unchanged (SPEC W11); see `jammer/README.md`. Host test on fakes; the bench checks (SPEC W13) in `jammer/bench/`, passed on tag `2026.12.07.2`'s builds (`jammer/VERIFICATION.md`) | charge-interposer tester |
| `SPEC.md` | the specification | charge-interposer reviewer, which drafted it (user rules on changes) |
| `README.md` | this file | the testers, each for its own rows; ownership rows by the reviewers |
