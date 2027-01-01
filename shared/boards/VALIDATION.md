# Shared board layer: validation evidence

Why each requirement in `SPEC.md` is written as it is. Test evidence, that a
board component meets them, is in `VERIFICATION.md`, when there is code to
test. Each entry has a **Basis**, and a **Status**: *validated*, or *basis
pending*, saying what is missing.

**Where things are.** The port plan is
`$REVERSE_IT_DIR/projects/vtrux/notes/plans/esp-shared-code-port.md`.
gen-inhibit's spec is
`gen-inhibit/SPEC.md` on `gen-inhibit/main` (moved from reverse-it 2026-11-07).

## 1. Common

### B1. One component per board
- **Basis:** port plan goal 5 (user, 2026-10-16; scope 2026-10-17), board
  definitions in shared code; `shared/tools` R22 (user, 2026-10-25), every
  board's data in its own folder under `shared/boards/`; goal 20 items 7 and
  8, shared code only as a pinned tag.
- **Dev builds at a tag, no layering** (user, 2026-10-27, in the
  gen-inhibit reviewer's session, raised by the gen-inhibit implementor's
  first build): ESP-IDF checks that an `SDKCONFIG_DEFAULTS` file exists in
  `project()` (`project.cmake`), before the Component Manager downloads
  anything (`build.cmake`), so a fresh checkout cannot layer a downloaded
  board's `sdkconfig.board`. `CONFIG_PARTITION_TABLE_CUSTOM_FILENAME` can
  name the downloaded `partitions.csv`, and does, so a board has no
  `override_path` form.
- **Status:** validated.

### B2. A project names its board by its dependency
- **Basis:** user, 2026-10-26, in the gen-inhibit reviewer's session,
  proposed by the charge-interposer reviewer: the fact is recorded once, so
  it cannot disagree with a second record. The other option was a `board`
  key in the project's build data, checked against the lock.
- **Status:** validated.

### B3. Three kinds of setting
- **Basis:** user, 2026-10-26, in the gen-inhibit reviewer's session: "there
  should be a set of required parameters set by the consuming project, such
  as console, watchdogs, bluetooth status, and then things like LEDs and
  buttons are exposed but not required at the same level". This narrows
  the plan's Layer 1 list of `wican_v3` chip defaults: the 20 ms erase
  yield and the watchdog settings are gen-inhibit spec requirements (9.3
  and 9.1), so they stay project data.
- **Any option, judged in the app's folder** (user, 2026-10-27, in the
  gen-inhibit reviewer's session). Earlier that day the user limited board
  settings to ESP-IDF's own options, on the charge-interposer reviewer's
  point that the bootloader's build folder has no options from downloaded
  components. The gen-inhibit tester then read a real build (gen-inhibit
  `6926fb0`, IDF 5.4.1): the bootloader folder builds 22 components and
  holds 652 options against the app's 1351, all with the app's values, and
  lacks ESP-IDF's own `CONFIG_BT_ENABLED` and
  `CONFIG_TWAI_ERRATA_FIX_LISTEN_ONLY_DOM`. So the limit did not do what it
  was for. The ruling that replaced it: a setting must be in the app's
  folder with its value, and in other folders where they have it
  (`shared/tools` R18 and R29); the limit was dropped.
- **Choices** (user, 2026-10-27, read by the gen-inhibit tester): the
  console is ESP-IDF's pick-one "Channel for console output" (esp_system
  Kconfig), not one option, so a required setting may be a choice with its
  members listed, decided by exactly one member on. The choice's own
  symbol never reaches `sdkconfig`, and `CONFIG_ESP_CONSOLE_UART` there is a
  separate derived bool (on for the UART members), so a choice is judged
  by its members only (charge-interposer reviewer, IDF 5.4.1
  `esp_system/Kconfig`, 2026-10-27). The members are listed in each
  board's section, which `board.json` is checked against (user,
  2026-10-27). The secondary console is a second required choice on
  `wican_v3` (user, 2026-10-27, raised by the charge-interposer reviewer):
  only a USB-Serial/JTAG primary forces it to none, and a UART primary
  would leave it to ESP-IDF's default. The same on `x2` (user, 2026-10-28,
  in the charge-interposer reviewer's session).
- **Status:** validated.

### B4. `board.json`
- **Basis:** `shared/tools` R21 and its readings (2026-10-24): the reference
  table is a `.bin` named by path, with no stored hash beside it, since git
  is the reference copy, and the slot is the smallest app partition of the
  reference table. The project-required settings (B3) and the hardware name
  (B5) are added for the checks of `shared/tools` R29 and for
  `board_hw_name()` (user, 2026-10-26).
- **Status:** validated.

### B5. Interface
- **Basis:** port plan goal 5 and Layer 1 (user, 2026-10-16/17): project
  code asks for a port, never a pin; standby control is a board-layer call,
  because gen-inhibit's restart guard handles only standby pins below 32 and
  the WiCAN Pro's is GPIO 38. Offered outputs and inputs: B3. The hardware
  name comes from the board (user, 2026-10-26), replacing the string upstream
  WiCAN sets from `HARDWARE_VER`; it is board data whether or not a project
  has a status page to show it (wording, user, 2026-10-27, raised by the
  charge-interposer reviewer: the X2 has none yet).
- **Init call** (user, 2026-10-27, raised by the gen-inhibit implementor):
  the standby line must be made an output before it is driven, which is
  more than a register write; a start-up call keeps the restart path to
  the one write it makes today.
- **Per-model values** (user, 2026-10-27, raised by the gen-inhibit
  implementor): upstream WiCAN picks the filesystem mount point and the
  hotspot address by model at compile time (`hw_config.h`,
  `wifi_network.c`). As board data, the WiCAN Pro can later be added with
  no change to project code (goal 5).
- **Port count and kind on the restart path** (user, 2026-11-01, port step
  1c): the restart guard stops and puts into standby every port the board
  has, before any project code may have run in this boot, so it reads the
  count and each port's kind from the board there (`shared/can_port` C7).
- **The core constants and the supply voltage input** (user, 2026-12-29,
  Q165): B12, and `shared/wican` W22. Stock WiCAN picks the ADC channel and
  the ratio by model number (`sleep_mode.c`).
- **Status:** validated.

### B6. Pins in `include/board_pins.h`
- **Basis:** user, 2026-10-26, in the gen-inhibit reviewer's session: a
  separate file, with the stock files that still use pins listed, so the
  port-not-pin rule is checked rather than left to review. Same names
  across a family: upstream WiCAN builds one tree for every WiCAN by giving
  each model the same pin names (`hw_config.h`), which the WiCAN boards
  keep.
- **A shared component's own list** (user, 2026-10-29, in the gen-inhibit
  reviewer's session): when the stock code moves into `shared/wican/`, its
  start-up still drives the LEDs and reads the Bluetooth-enable input by
  pin, and its objects are no longer compiled from the project root, so
  the project's list could not cover them (`shared/wican/VALIDATION.md`
  W10).
- **Status:** validated.

### B7. Ownership
- **Basis:** AGENTS.md "Who owns what" and "Shared code": product code is
  the implementor's, everything that verifies it the tester's, and a
  shared file is owned by the role, in whichever project needs the change.
  The board data and reference table are the tester's today, in
  gen-inhibit's `vtrux_checks.json` and `test/build_checks/reference/`
  (user, 2026-10-26).
- **Status:** validated.

### B8 to B11. One bootloader per board
- **What exposed it:** from 2026-12-08 to 2026-12-12 the bench's WiCAN OBD
  ran the WiCAN jammer test image's bootloader, written by that image's USB
  load, which writes every file at `0x0` and up. gen-inhibit's USB loads
  wrote only `0xd000` and `0x10000`, and an OTA load cannot write the
  bootloader. On the jammer's bootloader (rollback off) a faulty OTA image
  was not rolled back (gen-inhibit `VERIFICATION.md` 9.1, "B27 on the
  flight code, `7edc49af`", try 1; gen-inhibit tester, 2026-12-12).
- **The bootloaders compared** (2026-12-12):
  - WiCAN OBD, gen-inhibit's `sdkconfig` against the jammer's (gen-inhibit
    reviewer): only rollback (on, off), the log level (ERROR, NONE) and the
    jammer's build date differ. Flash, secure boot, partition-table offset
    and anti-rollback settings are the same. gen-inhibit's bootloader is
    reproducible: `7edc49af` and `b401a782` give the same bytes.
  - X2 (charge-interposer reviewer, `charge-interposer/main` `99c9019b`):
    the interposer firmware has rollback on, ERROR, and an RTC reserve for
    `SKIP_VALIDATE_IN_DEEP_SLEEP`, which it never uses; the
    `x2_test_images` builds have rollback off, NONE and the build date;
    gen-inhibit's X2 images carry the PlatformIO Arduino build's bootloader.
    No image needs rollback off, and no interposer check depends on the
    bootloader's log level.
- **Rollback on serves every image:** a USB-loaded image boots as usual
  under it and is never rolled back; only an OTA load puts an image in
  pending verify.
- **The user's rulings** (2026-12-12, in the gen-inhibit reviewer's
  session): Q75, a test image's load may write a bootloader, but each
  image's bootloader needs must be defined and controlled; Q78, one pinned
  bootloader per board for all projects; Q79, the file and the bytes in
  flash cannot differ when the write keeps the header (B10); Q80, this text.
- **B8's console** (user, 2026-12-12, Q83, raised by the gen-inhibit
  implementor): ESP-IDF v5.4.2 compiles the bootloader's console start-up
  from the primary console choice (`bootloader_support`,
  `bootloader_console.c`), so the console changes the bootloader's bytes
  and must be fixed per board. The secondary console does not reach the
  bootloader. A `wican_v3` build with B8's settings and USB Serial/JTAG is
  byte-identical to gen-inhibit `7edc49af`'s bootloader (sha256
  `a2a167d2...`, 19,088 bytes; gen-inhibit implementor, 2026-12-12). The
  charge interposer's checks put the bootloader's lines out of scope, so
  UART on `x2` and `wican_pro` changes no interposer result. The UART
  console's baud rate (`CONFIG_ESP_CONSOLE_UART_BAUDRATE`) is compiled into
  the bootloader's console set-up as well, so B8 names it: 115200, the
  interposer's (charge-interposer reviewer's read, 2026-12-12, from the IDF
  source).
- **B11 per board, and recovery** (user, 2026-12-12, Q81 and Q82, after the
  charge-interposer reviewer's read): an interposer run keeps the WiCAN
  unpowered between checks, and the WiCAN is on USB only while its 12 V is
  on, so its bootloader can be read only inside a check that powers it.
  After a load the pinned bootloader is already written, so a mismatch
  remains only when nothing was loaded; writing it there lets the run go on,
  and the run record keeps the bootloader found, so the cause is still seen.
- **B11 at each resume** (user, 2026-12-13, Q86): during a pause another
  role may hold the bench and load a board (shared/bench SPEC section 8).
  Not every load writes the board's bootloader: a pin older than
  `2026.12.13.2` writes the image's own. So the check at the run's start
  says nothing about the board after a pause. The cost is one read of
  `0x0` per board; the runner already checks `canmain` again at each
  resume.
- **Status:** validated.

### B12. The core layout
- **Basis:** user, 2026-12-29, in the gen-inhibit reviewer's session. Q156:
  the server and OTA may run on the second core if the same layout suits the
  X2 and the WiCAN OBD's image stays cleanly separate. Q161: in shared code
  where possible, so that the X2 can pick up the same architecture. Q165: the
  text.
- **The X2 has this layout already,** but for the timer task (read by the
  charge-interposer reviewer, 2026-12-29): its bridge task is on core 1
  (`app_task.cpp`), and its `sdkconfig` has Wi-Fi and lwIP on core 0. It
  takes the timer task's option with its stage (b), because it changes the
  code hash. `shared/web_ota` N9 was written for this layout.
- **Not measured:** no X2 or Pro image has run Wi-Fi beside the CAN task yet.
- **No one-core product image for the X2:** its bridge task never waits, so
  on one core the idle task would not run, and the 2 s task watchdog would
  restart the board (read, not run).
- **Images with no network** are exempt, or every test image would have to
  name the options at its next pin.
- **What tells them apart** (user, 2026-12-29, Q168, on the gen-inhibit
  tester's question): the finished image, not a setting.
  `CONFIG_ESP_WIFI_ENABLED` is on in images that never start the network,
  such as `slcan_spi` and the Pro jammer.
- **Status:** validated.

## 2. `wican_v3`

- **Basis:**
  - target, flash size, slot and the partition table byte-identical to
    stock: gen-inhibit spec section 2 and 12.3 item 3;
  - the reference table and its entries: the stock v4.13 full flash set's
    partition table, as gen-inhibit's build checks hold it (read
    2026-10-26);
  - flash frequency and mode, the errata workaround, the console hardware:
    gen-inhibit's committed `sdkconfig` and spec section 2 (the internal USB
    port, 2026-09-10);
  - pins and the hardware name: upstream WiCAN's `main/hw_config.h` and
    top-level `CMakeLists.txt`, `WICAN_V300` (read 2026-10-26);
  - the per-model values: `hw_config.h`'s non-Pro `FS_MOUNT_POINT` and
    `wifi_network.c`'s non-Pro hotspot address (read 2026-10-27);
  - standby polarity and the pull-up: gen-inhibit spec section 14 item 1,
    which describes the wiring (that section binds nothing), and the stock
    code, which sets GPIO6 high at boot and low on the bus (`main.c`,
    `can.c`); the receiver off in standby: gen-inhibit spec section 3;
  - the required settings: B3 (user, 2026-10-26). gen-inhibit's spec sets
    them in 9.1, 9.4 and 12.3 item 3;
  - the supply voltage input: `shared/wican/sleep_mode.c`, `ADC_CHANNEL_4`
    and `(avg_voltage*116)/(16*1000.0f)` for `WICAN_V300` (read 2026-12-29).
- **Status:** validated.

## 3. `x2`

- **Basis:**
  - target, flash size and frequency, and the partition table: the board
    itself, read 2026-10-25 by the charge-interposer reviewer from its
    2026-09-29 flash backup (the table at 0x8000; chip id 9, size code 3 in
    the bootloader and app headers), and confirmed by that project's tester
    the same day against the baseline images (`36edf3e55552`, built at
    `4a59647`): the baseline `partitions.bin` is byte-identical to the
    board's table, and the header bytes are the same in all six images
    (charge-interposer review tracker, "X2 board data"). The table is
    PlatformIO's `default_8MB.csv`, which the interposer's `platformio.ini`
    has used since `7a27421` (2026-10-08);
  - flash mode: `platformio.ini` sets QIO; the headers read DIO because
    ESP-IDF writes DIO for QIO (`components/esptool_py/Kconfig.projbuild`,
    v5.4.1, read 2026-10-26);
  - the errata workaround: ESP-IDF's TWAI Kconfig lists the S3 among the
    affected chips; it is on in the prebuilt Arduino libraries the
    interposer builds with today, and that project's spec 2.3 relies on a
    silent listen-only port;
  - the required settings: B3 (user, 2026-10-26), with the same list as
    `wican_v3`, plus PSRAM, which the module carries, and the core dump,
    for which the table has a partition (user, 2026-10-27). The charge
    interposer's spec sets them at its port step 2a;
  - the console members: both choices with every S3 member listed, the
    secondary required as on `wican_v3` (user, 2026-10-28, in the
    charge-interposer reviewer's session), from ESP-IDF v5.4.1
    `components/esp_system/Kconfig` (`CONFIG_ESP_CONSOLE_USB_CDC` is S2 and
    S3 only, and absent when TinyUSB is used; the secondary choice exists
    on chips with USB-Serial/JTAG). The interposer's PlatformIO build today
    has UART0 as the primary and USB-Serial/JTAG as the secondary, which is
    how its output reaches the USB connector;
  - pins and crystal: the port plan's Layer 1, the interposer's board
    wiring in `firmware/src/main.cpp` and `port_mcp2515.h`, arduino-esp32's
    `aslcanx2` variant, and the Autosport Labs wiki for INT on GPIO3, which
    the variant lacks; STBY hardwired: the interposer's `main.cpp` header,
    from the board;
  - the SPI host: the interposer's code opens the MCP2515's bus as
    `SPIClass(HSPI)`, and arduino-esp32 3.2.1 defines `HSPI` as 1 on the S3,
    which is SPI3 (`cores/esp32/esp32-hal-spi.h:36`, and `esp32-hal-spi.c`'s
    S3 bus table), so every bench result so far ran it on SPI3. The section
    first said "SPI2 (HSPI)", which holds on the original ESP32 but not on
    the S3; corrected 2026-11-03 (charge-interposer reviewer, read that day;
    user, 2026-11-03). GPIO10-13 are SPI2's IO MUX pins on the S3 (ESP-IDF
    v5.4.1 `components/soc/esp32s3/include/soc/spi_pins.h`:
    `SPI2_IOMUX_PIN_NUM_CS` 10, `_MOSI` 11, `_CLK` 12, `_MISO` 13), the
    reason for the later move to SPI2. **When (user, 2026-11-08, in the
    charge-interposer reviewer's session):** in the interposer's port stage
    (b), with `mcp2515_port`, not at its port step 2b as first planned.
    arduino-esp32 3.2.1's SPI driver attaches SCK, MISO, MOSI and CS
    through the GPIO matrix on every host (`esp32-hal-spi.c`'s
    `spiAttachSCK`, `spiAttachMISO`, `spiAttachMOSI` and `spiAttachSS`
    call `pinMatrixOutAttach` / `pinMatrixInAttach`), so on the Arduino
    driver SPI2 would route these pins exactly as SPI3 does. The IO MUX
    path comes with ESP-IDF's own SPI master driver, which `mcp2515_port` is
    to use. The MCP2515's SPI clock limit, 10 MHz, is within the GPIO
    matrix's range either way. **Written (user, 2026-12-02, in the
    charge-interposer reviewer's session)** with `mcp2515_port`'s spec, for
    the interposer's adoption of it;
  - console hardware: the interposer's first bring-up, 2026-09-10 (UART0
    pins with nothing attached);
  - the LED on GPIO2: the `aslcanx2` variant, and the board itself: a
    throwaway image toggling GPIO2 every 500 ms blinked LED1, seen by the
    user (charge-interposer test evidence, section 9, "BOARD DATA ONLY --
    the X2's LED1 is on GPIO2", 2026-10-27). Its polarity was not
    separated.
- **Status:** validated.

## 4. `wican_pro`

- **Basis:** the user's ruling of 2026-12-10, in the charge-interposer
  reviewer's session: the WiCAN OBD leaves the bench for the truck, and the
  WiCAN Pro takes its place on the bench as the jammer; the bench knows both
  boards, and the Pro's USB is set up as the OBD's. The values come from
  upstream WiCAN v4.13 (supporting context, not measured on this board):
  - `main/hw_config.h`, `HARDWARE_VER == WICAN_PRO`: TX GPIO2, RX GPIO1,
    CAN standby GPIO38, `OBD_RESET_PIN` GPIO41. GPIO38 and GPIO41 do not
    exist on the C3, so the board is an S3;
  - `sch/wican_obd_pro_sch_v151.pdf` (one sheet, page 3 of 3, 2024-08-30):
    the ESP32-S3-WROOM-1-N16R8 module, the TJA1044 on HS_CAN_H/L, and the
    USB-C connector through a PI3USB102 switch, whose select line
    `ESP_USB_EN` has a pull-down, to the S3's USB or a CH342F bridge. The
    sheets with the OBD co-processor are not published.
- **The USB switch and the USB 5 V output** (charge-interposer
  implementor's read, 2026-12-10, from the same sheet at 600 dpi, and the
  Diodes PI3USB102E datasheet DS44731 Rev 2-2):
  - `ESP_USB_EN` leaves the module at pin 19, IO11. Pin 17 (IO9) is
    `POWER_DOWN`, and pin 18 (IO10) goes through R268 to `USB_5V_OUT_EN`.
    The SD-card pins on the same sheet match `hw_config.h`, which confirms
    the reading of the pin columns.
  - The switch's truth table: OE# low and SEL low connect Y to M; SEL high
    connects Y to D. Y is the USB-C connector, M the CH342F, D the S3. OE#
    is tied to ground, and R85 (51k) pulls SEL down, so the CH342F is the
    default side.
  - The CH342F's VDD5 and VBUS are on `BUS_5V`, the cable's 5 V. Through
    the adapter that cuts the 5 V, the Pro powered at 12 V (32-48 mA for
    60 s) never came on USB, and the kernel logged no USB event
    (2026-12-10, nothing written to the board).
  - GPIO10 low is the user's condition for a normal USB cable on the Pro
    (2026-12-10, option A): the risk the user weighed is an overcurrent on
    the cable's 5 V, not damage.
- **The flash and the partition table** (charge-interposer implementor's
  read, 2026-12-10, read only, through the CH342F, esptool v4.13.0 from
  ESP-IDF v5.4.2, auto-reset by DTR/RTS):
  - esptool `flash_id`: 16 MB (JEDEC manufacturer 0x46, device 0x4018);
    eFuse flash type quad; the chip an ESP32-S3 (QFN56) v0.2 with 8 MB
    embedded PSRAM.
  - `read_flash 0x8000 0xC00`: 3072 bytes, sha256 `0d08abf3...4c02b0a`, its
    MD5 entry correct, decoded by ESP-IDF's `gen_esp32part.py` to the table
    in section 4.
  - The image header at 0x0: `e9 03 02 4f`, DIO, 16 MB, 80 MHz. ESP-IDF
    writes DIO for QIO too, so the header does not tell them apart. QIO
    follows `wican_v3` and `x2` and the quad eFuse (reviewer, 2026-12-10).
- **On USB only with the 12 V** (tester, 2026-12-10): with a normal cable,
  the CH342F (`1a86:55d2`) came on USB when the Pro's 12 V was on and left
  when it went off; with the 12 V off, no USB event at all.
- **The values for the stock WiCAN code** (user, 2026-12-29, Q165):
  - the supply voltage input, the colour LED's driver and `POWER_DOWN`: the
    same schematic sheet (gen-inhibit reviewer's read, 2026-12-29): net
    `VBAT_ADC/IO4` through R76 (620 k), R79 (62 k) and a follower; U52
    (AW2023) on `I2C_SDA` (IO5) and `I2C_SCL` (IO6); `POWER_DOWN` on IO9;
  - the mount point: `hw_config.h`'s Pro `FS_MOUNT_POINT`, `/fatfs`, and the
    `storage` partition's type in the table read off the board;
  - the hotspot address: the WiCAN OBD's, so that the bench tools and the
    Android app need no change. Upstream uses another address on the Pro
    (`wifi_network.c`).
- **Open:** the pins, confirmed on the board by the tester; the supply
  voltage ratio, measured on the board; what `POWER_DOWN` does.
- **Status:** validated, except the pins and the supply voltage ratio on the
  board.
