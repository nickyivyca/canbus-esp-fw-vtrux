# WiCAN test images: specification

**Status:** approved by the user on 2026-12-04, in the charge-interposer
reviewer's session, which drafted it for the interposer spec's bench item
"Vehicle-side bus-off" (its section 9, and section 2, B-7c). Read by the
gen-inhibit reviewer before merge (AGENTS.md "Shared code"). The component,
its owner and its safety properties follow the gen-inhibit reviewer's answer
of 2026-12-04. It is modelled on `shared/x2_test_images`.

## 1. What the component holds

- **W1. Sources only.** `shared/wican_test_images/` holds the source of each
  test image for the MeatPi WiCAN OBD (`shared/boards` `wican_v3`, ESP32-C3),
  one folder per image:
  - `jammer/`: puts dominant pulses on the WiCAN's CAN port, so that a bench
    can drive another node on that segment into bus-off.

  A WiCAN image belongs here, not in `x2_test_images`, because that
  component holds X2 images only (its T1).
- **W2. No images in git.** As `x2_test_images` T2: built images go to
  Seafile, each build with an append-only manifest row (W6).
- **W3. Test equipment, NOT FOR VEHICLE.** No image here is product code.
  None is built into, pinned by or flashed by a product build. "NOT FOR
  VEHICLE" is in each image's project name and boot banner.

## 2. Who owns what

- **W4. `jammer/` is the charge-interposer tester's,** because the
  interposer needs it, as `x2_test_images` T4 gives `slcan_spi` to that
  tester. The component's `README.md` records this as its per-file
  exception. The pulse engine `jam_pulse` stays in `x2_test_images` and
  stays the gen-inhibit tester's. A change it needs for the C3 is made by
  its owner on a `shared/x2_test_images/<topic>` branch. The gen-inhibit
  tester reviews the jamming checks.
- **W5. Changes** follow the shared code rules, on
  `shared/wican_test_images/<topic>` branches.

## 3. Builds, pins and flashing

- **W6. One toolchain.** As `x2_test_images` T6: ESP-IDF v5.4.2 through the
  shared build tooling (`shared/tools`), its IDF environment check first,
  and a manifest row for each build.
- **W7. Only a tag's build is pinned,** as `x2_test_images` T7: a build from
  a shared tag's read-only checkout, with a clean tree.
- **W8. Consumers pin by hash and confirm identity,** as `x2_test_images` T9
  and T10: by the boot banner if it names the build, otherwise by esptool's
  `verify_flash` against the pinned files.
- **W9. Flashing** goes over the WiCAN's USB, through the shared flasher
  (`shared/bench`), to the WiCAN's port resolved by its USB identifiers,
  never the X2's. The bench gives the WiCAN USB and fixed power (user,
  2026-12-04).
- The tools that carry out W6, W7 and W9 are `shared/test_image_tools`'s
  (its I3 and I5; user, 2026-12-05).
- **W10. The WiCAN's settings survive.** The image uses the board's
  partition table. The stock WiCAN keeps its settings in `config.json` on
  the SPIFFS `storage` partition, and mounts that partition with
  formatting on a failed mount. So the image never mounts the `storage`
  partition. Nothing it flashes, and nothing it does when it runs, writes
  or erases the `storage` or the NVS partition. Then a plain reflash brings
  back gen-inhibit's image with its settings.

## 4. jammer

- **W11. The pulse engine is `jam_pulse`, unchanged,** linked from
  `x2_test_images/jammer/components/jam_pulse` in the same shared tag, as
  `slcan_spi` does. Its limits are checked against the C3's RMT (2 TX
  channels, 48-symbol blocks): `JAM_LOOPS_MAX` was measured on the S3. A
  limit that does not hold on the C3 is a `jam_pulse` change (W4).
- **W12. Safety properties,** carried from `x2_test_images` T8 and T13:
  - The TWAI controller is never started, and the image sends no CAN frame.
  - At boot it drives TXD (GPIO0) recessive first, before anything that can
    take time. Only then does it take the transceiver out of standby (GPIO6
    low). It boots silent.
  - Pulses only. Each command has a duration capped at 30 s, with two
    independent stops at the deadline.
  - Commands come as `jam_pulse` text lines over the WiCAN's USB serial
    port.
- **W13. New code.** The X2 jammer's passes do not carry to this image
  (AGENTS.md, "Spec, validation and verification"). Before a result rests
  on it, it passes its own bench checks of each stop alone, the 30 s cap,
  and boot silence.
- **W14. OTA later.** When the shared OTA mechanism exists, the jammer
  carries it, so that it can also be loaded and restored over the air (user,
  2026-12-04). Until then it is loaded and restored over USB only (W9).
