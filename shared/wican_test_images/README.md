# wican_test_images/

Sources of the test-equipment images for the MeatPi WiCAN boards, the OBD
and the Pro, one build per board from one source, to `SPEC.md` (user,
2026-12-04; the Pro 2026-12-10). Test equipment, not product code: built images are never
committed; they go to Seafile with a manifest, and each consumer pins them by
hash (SPEC W2, W6, W8).

## Owners (the per-file exception to shared ownership, SPEC W4)

| Folder | Image | Owner |
|---|---|---|
| `jammer/` | dominant pulses on the WiCAN's CAN port, to drive another node bus-off, NOT FOR VEHICLE; uses `jam_pulse` from `../x2_test_images/jammer/components/jam_pulse` and that jammer's `main/console_usj.c` (the OBD's build), unchanged (SPEC W11); see `jammer/README.md`. Host test on fakes for both boards; the bench checks (SPEC W13) in `jammer/bench/`, passed on tag `2026.12.07.2`'s OBD builds and tag `2026.12.13.4`'s Pro builds (`jammer/VERIFICATION.md`) | charge-interposer tester |
| `SPEC.md` | the specification | charge-interposer reviewer, which drafted it (user rules on changes) |
| `README.md` | this file | the testers, each for its own rows; ownership rows by the reviewers |
