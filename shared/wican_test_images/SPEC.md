# WiCAN test images: specification

**Status:** approved by the user on 2026-12-04, in the charge-interposer
reviewer's session, which drafted it for the interposer spec's bench item
"Vehicle-side bus-off" (its section 9, and section 2, B-7c). Read by the
gen-inhibit reviewer before merge (AGENTS.md "Shared code"). The component,
its owner and its safety properties follow the gen-inhibit reviewer's answer
of 2026-12-04. It is modelled on `shared/x2_test_images`. W1 and W9 to W13
amended for the WiCAN Pro (user, 2026-12-10, in the same session): the WiCAN
OBD leaves the bench for the truck, and the Pro takes its place as the
jammer; the bench knows both boards. W9 and W12 amended the same day for
the Pro's USB (option A). W12's GPIO10 line worded 2026-12-11 and its
GPIO41 line 2026-12-12 (user, in the same session): each holds from the
application's start, because the ROM and the bootloader do not drive it.
W8, W9 and W14 amended 2026-12-12 (user, in the same session) for the one
bootloader per board of `shared/boards` B8 to B11.

## 1. What the component holds

- **W1. Sources only.** `shared/wican_test_images/` holds the source of each
  test image for the MeatPi WiCAN boards in `shared/boards`: the WiCAN OBD
  (`wican_v3`, ESP32-C3) and the WiCAN Pro (`wican_pro`, ESP32-S3). One
  folder per image, and one build per board from the same source. Each
  build's project name names its board, and the image tools judge the board
  from that name, as they judge the variant:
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
  stays the gen-inhibit tester's. A change it needs for a WiCAN board is made by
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
  `verify_flash` against the pinned files, with the board's bootloader
  (`shared/boards` B8) in place of the row's at `0x0`.
- **W9. Flashing** goes over the USB of the WiCAN the bench carries,
  through the shared flasher (`shared/bench`), to its port resolved by that
  board's USB identifiers, never the X2's. The bench gives the WiCAN USB and
  fixed power (user, 2026-12-04). Both boards take their power from the
  bench supply (user, 2026-12-10):
  - The OBD connects through the adapter that cuts its USB 5 V.
  - The Pro connects with a normal USB cable, which keeps its 5 V. It is
    flashed through its CH342F bridge, which the board's USB switch selects
    by default. The CH342F takes its power from the cable's 5 V, so the
    Pro is not on USB through the cut adapter (implementor, 2026-12-10;
    user, 2026-12-10, option A).
  - A load writes the board's bootloader at `0x0` (`shared/boards` B8,
    B10), not the bootloader of the image's own build. Each image runs on
    it (user, 2026-12-12).
- The tools that carry out W6, W7 and W9 are `shared/test_image_tools`'s
  (its I3 and I5; user, 2026-12-05).
- **W10. The WiCAN's settings survive.** The image uses the board's
  partition table. The stock WiCAN keeps its settings in `config.json` on
  the SPIFFS `storage` partition, and mounts that partition with
  formatting on a failed mount. So the image never mounts the `storage`
  partition. Nothing it flashes, and nothing it does when it runs, writes
  or erases the `storage` or the NVS partition. Then a plain reflash brings
  back gen-inhibit's image with its settings. On the Pro, the same holds
  for its own settings partitions, as `shared/boards` `wican_pro` names
  them, so a plain reflash brings back the firmware it carried.

## 4. jammer

- **W11. The pulse engine is `jam_pulse`, unchanged,** linked from
  `x2_test_images/jammer/components/jam_pulse` in the same shared tag, as
  `slcan_spi` does. Its limits are checked against each board's RMT: on the
  C3, 2 TX channels and 48-symbol blocks; on the Pro's S3, the chip on
  which `JAM_LOOPS_MAX` was measured (the X2). A limit that does not hold on
  a board is a `jam_pulse` change (W4).
- **W12. Safety properties,** carried from `x2_test_images` T8 and T13:
  - The TWAI controller is never started, and the image sends no CAN frame.
  - At boot it drives TXD (the board layer's port 0 TX: OBD GPIO0, Pro
    GPIO2) recessive first, before anything that can take time. Only then
    does it take the transceiver out of standby (OBD GPIO6, Pro GPIO38,
    low). It boots silent.
  - On the Pro, it holds the OBD co-processor in reset (GPIO41 low) from
    the application's start, so that chip cannot reach the bench segment if
    it shares the CAN pins of the OBD connector. Through the ROM and the
    bootloader GPIO41 is not driven (user, 2026-12-10; wording 2026-12-12,
    user).
  - Pulses only. Each command has a duration capped at 30 s, with two
    independent stops at the deadline.
  - On the Pro, it holds the board's USB 5 V output switch off (GPIO10 low)
    from the application's start, through the board layer (`shared/boards`
    `wican_pro`). Through the ROM and the bootloader GPIO10 is not driven
    (user, 2026-12-10; wording 2026-12-11, user).
  - Commands come as `jam_pulse` text lines over the WiCAN's USB serial
    port. On the Pro, that is UART0 through the CH342F. The image never
    sets the USB switch to the S3, so the board's USB identity is the
    CH342F's at every step (user, 2026-12-10).
- **W13. New code.** The X2 jammer's passes do not carry to this image
  (AGENTS.md, "Spec, validation and verification"), and a pass on one
  board does not carry to the other board's build. Before a result rests
  on a board's build, that build passes its own bench checks of each stop
  alone, the 30 s cap, and boot silence, on that board.
- **W14. OTA later.** When the shared OTA mechanism exists, the jammer
  carries it, so that it can also be loaded and restored over the air (user,
  2026-12-04). Until then it is loaded and restored over USB only (W9).
  An image loaded over the air marks itself valid at boot, after its W12
  boot steps. The board's bootloader has rollback on (`shared/boards` B8),
  so an image that does not mark itself valid rolls back at its next
  reboot (user, 2026-12-12).
