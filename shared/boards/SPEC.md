# Shared board layer: specification

**Status:** the common section (1) and the `wican_v3` section (2) were
approved by the user on 2026-10-26, in the gen-inhibit reviewer's session,
and drafted that day by the gen-inhibit reviewer; B3 and B5 amended there
2026-10-27, after the charge-interposer reviewer's read, and B1, B3 and B5
again that day, after the gen-inhibit tester's reading of a real build and
the gen-inhibit implementor's first build of `wican_v3`; section 2's
console members listed 2026-10-27, after the charge-interposer reviewer's
read; B6 amended 2026-10-29, for the stock code's own list of files that
use pins (`shared/wican/SPEC.md` W10); B5 amended 2026-11-01 (user), for the
restart guard's port loop (port step 1c). The `x2` section (3) is
drafted by the charge-interposer reviewer and ruled in its session; its
console members listed 2026-10-28, its SPI host corrected from SPI2 to
SPI3 2026-11-03, the move to SPI2 set for the interposer's port stage
(b) 2026-11-08, and written for it 2026-12-02. The `wican_pro` section
(4) is drafted by the charge-interposer reviewer and ruled in its session
(2026-12-10). B8 to B11, one bootloader per board, were drafted by the
gen-inhibit reviewer and approved by the user on 2026-12-12 (Q78, Q80), in
that reviewer's session; the charge-interposer reviewer read the design and
the text the same day, and B11 was amended after its read (Q81, Q82), and again on 2026-12-13
(Q86, the check at each resume). B12, the core layout, and with it B5's core
constants and supply voltage input, the core options in sections 3 and 4, and
section 4's values for the stock WiCAN code, were drafted by the gen-inhibit
reviewer and approved by the user on 2026-12-29 (Q165), in that reviewer's
session, after the charge-interposer reviewer's read. As a
shared component's spec this follows port plan goal 20: the reviewer whose
project needs a section drafts it, the user rules in that reviewer's
session, and the other project's reviewer reads it before it merges into
`shared/main`.

- **Why** each requirement is written as it is: `VALIDATION.md`, beside
  this file.
- **Test evidence** that a board component meets it: `VERIFICATION.md`,
  the tester's, when there is code to test.
- **Sources:** the ESP shared-code port plan,
  `$REVERSE_IT_DIR/projects/vtrux/notes/plans/esp-shared-code-port.md`
  (goal 5, Layer 1 of "The split"), and `shared/tools/SPEC.md` R21 and R22.

Requirements in section 1 are numbered B1 to B12. The numbers are stable.

## 1. Common

- **B1. One component per board.** `shared/boards/<board>/` is one ESP-IDF
  component on `shared/main`. A project takes it at a pinned tag like any
  shared firmware component (`shared/tools` R16 and R25), through the
  Component Manager, so it is recorded in the project's `dependencies.lock`.
  The project's build takes the partition table from the downloaded copy
  in `managed_components/`, so every build, dev builds included, takes the
  board at a tag, never through `override_path`; a board change is tried
  at a tag, if need be in a scratch repo. The board's settings are not
  layered into the project's: the project's committed `sdkconfig` carries
  the board's fixed values, and `shared/tools` R29 holds it to them.
- **B2. A project names its board by its dependency, and nowhere else.** A
  release build is refused unless `dependencies.lock` has exactly one
  `shared/boards/*` component. The checks read that component's data from
  `managed_components/`, so the board checked is the board built
  (`shared/tools` R21).
- **B3. Three kinds of setting.**
  1. *Fixed by the board.* The board's `sdkconfig.board` holds what the
     hardware fixes: the target, the flash size, frequency and mode, the
     partition table, and chip-bug workarounds. A project's build has the
     board's value for each of them (`shared/tools` R29).
  2. *Required of the project.* The board's section lists settings it
     leaves to the project but that every project building for it must
     decide. The project's spec sets and cites each value, and its release
     profile names it. A release build whose profile leaves one out fails
     (`shared/tools` R29). A required setting is one option, or one of
     ESP-IDF's pick-one choices (such as the console) listed with its
     member options; the project decides a choice by setting exactly one
     member on.
  3. *Offered.* Outputs and inputs the board provides through calls, such
     as LEDs and buttons. A project uses them or not.

- **B4. `board.json` is the checks' data:** `target`, `flash_size`, the
  path of the reference partition table `.bin`, the project-required
  settings (B3.2), and the hardware name. It holds no pins. The application
  slot is the smallest app partition of the reference table, not a separate
  number (`shared/tools` R21).
- **B5. Interface.** Project code asks the board for a port, never for a
  pin.
  - `board_can_ports()`: the number of CAN ports.
  - `board_can_kind(port)`: the port's kind, TWAI or SPI.
  - `board_can_ports()` and `board_can_kind(port)` are also safe to call
    from the restart path: in IRAM, no locks, no allocation, no logging,
    constants only (`shared/can_port` C7, `shared/restart_guard` G3; user,
    2026-11-01).
  - `board_twai_pins(port)`: the ESP's own TWAI pins, for a TWAI port.
  - `board_spi_can(port)`: the controller, SPI host, pins and crystal, for
    an SPI CAN port.
  - `board_can_init(port)`: run once at start-up, outside the restart path.
    It sets up the port's standby line and puts the transceiver into
    standby. It returns "not supported" where the board has no standby
    line.
  - `board_can_standby(port, on)`: puts the port's transceiver into standby
    (on) or normal operation (off). It returns "not supported" where the
    board has no standby line. It is safe to call from the restart path: no
    locks, no allocation, no logging, a register write only. It replaces the
    restart guard's direct `GPIO_OUT_W1TS` write and its GPIO-below-32
    assertion.
  - The offered outputs and inputs (B3.3), by name, where the board has
    them.
  - `board_hw_name()`: the hardware name, which a status page shows where
    the project has one.
  - Values upstream code sets per hardware model and uses at compile time,
    such as WiCAN's filesystem mount point and hotspot address, are macros
    in `include/board.h`, under the names that code uses, so a second model
    of the family needs no change to project code.
  - `BOARD_CORE_NET` and `BOARD_CORE_CAN`: the network core and the CAN core
    (B12) (*added 2026-12-29, user, Q165*).
  - The supply voltage input, where the board has one: its ADC channel and
    the divider's ratio (*added 2026-12-29, user, Q165*).
- **B6. Pins live in `include/board_pins.h`.** `board.c` includes it, and so
  may test equipment such as gen-inhibit's X2 jammer. A project file may
  include it only if it is on that project's list of stock files that still
  use pins, and a file of a shared component only if it is on that
  component's own list (`shared/tools` R30). A file leaves its list when it
  moves to board calls. Boards of one family, such as the WiCANs, give their pins
  the same names, so stock code builds for any of them.
- **B7. Ownership** is recorded per file in each board's `README.md`.
  `board.c`, `include/board.h`, `include/board_pins.h`, `sdkconfig.board`
  and `partitions.csv` are product code, owned by the implementor of the
  project that needs the change. `board.json` and the reference partition
  table `.bin` are the checks' data, owned by that project's tester.
  The bootloader's settings and `bootloader.bin` (B8) are product code,
  owned by the implementor of the project that needs the change.
- **B8. One bootloader per board** (*added 2026-12-12, user, Q78*). Each
  board's component holds one bootloader, `bootloader.bin`, committed
  beside its reference partition table. Every image for that board runs on
  it, products and test images alike. Its settings:
  - `CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE=y`;
  - log level ERROR;
  - no build date or time (`CONFIG_BOOTLOADER_COMPILE_TIME_DATE` off);
  - no RTC memory reserve (`CONFIG_BOOTLOADER_SKIP_VALIDATE_IN_DEEP_SLEEP`
    off);
  - anti-rollback, secure boot and flash encryption off;
  - flash mode, frequency and size the board's (B3.1);
  - the console of the product that runs on the board (*user, 2026-12-12,
    Q83*): `wican_v3` USB Serial/JTAG (gen-inhibit's), `x2` UART default
    at 115200 baud (the charge interposer's), `wican_pro` UART default at
    115200 baud (UART0 reaches the board's USB through its CH342F). The
    baud rate is compiled into the bootloader too. It sets only where the bootloader's
    own lines go. Each image sets its own console after boot.

  Rollback is on for every image because under it an image loaded over USB
  boots as usual and is never rolled back. Only an OTA load puts an image
  in pending verify. So one bootloader serves every image.
- **B9. The bootloader is built and checked like an image.** `shared/tools`
  builds it from the board's settings (B8), with ESP-IDF v5.4.2, from a
  tag's read-only checkout. A build check confirms that the build is
  byte-identical to the committed `bootloader.bin`. An IDF version change
  rebuilds it, at a new tag.
- **B10. A USB load writes the board's bootloader at `0x0`,** never the
  image's own build's. It writes the file unchanged: the write must not
  change the flash mode, frequency or size in its header, so the bytes in
  flash are the file's bytes. An OTA load never writes the bootloader.
- **B11. Every bench run checks the bootloader** of each board it loads or
  runs an image on, before the first check that uses that board (*user,
  2026-12-12, Q81*). It reads `0x0` over the file's length and compares the
  bytes with the board's `bootloader.bin`. It does this even when the
  running app already matches. On a mismatch (*user, 2026-12-12, Q82*):
  - it records the mismatch and the SHA-256 of the bootloader found in the
    run record;
  - it writes the board's bootloader (B10) and reads it back;
  - it stops only if the bytes still differ.

  The run checks each such board again at each resume after a pause,
  before the next check that uses that board, in the same way (*user,
  2026-12-13, Q86*).
- **B12. The core layout** (*added 2026-12-29, user, Q165*). An image that
  starts the network (Wi-Fi, the HTTP server) on a board with two cores uses
  this layout:
  - the network core is core 0. The Wi-Fi task, the TCP/IP task, the HTTP
    server, the OTA upload, the health gate and the FreeRTOS timer task run
    on it. The project gives this core to `shared/web_ota` (its N9);
  - the CAN core is core 1. The task that owns the CAN ports runs on it, and
    so does the interrupt of the chip's own CAN controller
    (`shared/twai_port` T22).

  `include/board.h` gives both as constants, `BOARD_CORE_NET` and
  `BOARD_CORE_CAN`. On a board with one core, both are 0. A project names a
  core only by these constants. So the same source builds for one core and
  for two. That it also runs well on one core is each project's to show.

  The values in such a two-core image, for `x2` and `wican_pro`:
  - `CONFIG_FREERTOS_UNICORE` off;
  - `CONFIG_ESP_WIFI_TASK_PINNED_TO_CORE_0` on;
  - `CONFIG_LWIP_TCPIP_TASK_AFFINITY_CPU0` on;
  - `CONFIG_FREERTOS_TIMER_TASK_AFFINITY_CPU0` on.

  An image with no network is not held to this layout. Test images are of
  this kind. An image starts the network if its program contains the call that
  starts Wi-Fi or the web server: its ELF defines `esp_wifi_start` or
  `httpd_start` (*added 2026-12-29, user, Q168*).

  A project may build a one-core image for `wican_pro`, for a measurement or
  as a fallback, and for `x2` for a measurement only. Then
  `CONFIG_FREERTOS_UNICORE` is on, both constants are 0, and the other three
  options do not apply.

## 2. `wican_v3`: MeatPi WiCAN OBD, hardware v3

- **Target** `esp32c3`, single core. **Hardware name** `OBD`.
- **Fixed by the board:**
  - Flash: 4 MB, 80 MHz, QIO. ESP-IDF writes DIO into the image headers when
    QIO is chosen, and the bootloader switches to quad itself; R21 checks
    the size, not the mode.
  - Partition table: byte-identical to stock WiCAN v4.13 (gen-inhibit spec
    section 2):

    | Name | Type | Offset | Size |
    |---|---|---|---|
    | `nvs` | data, nvs | 0x9000 | 16K |
    | `otadata` | data, ota | 0xd000 | 8K |
    | `phy_init` | data, phy | 0xf000 | 4K |
    | `ota_0` | app | 0x10000 | 0x1b3000 (1,781,760 bytes) |
    | `ota_1` | app | 0x1d0000 | 0x1b3000 (1,781,760 bytes) |
    | `storage` | data, spiffs | 0x383000 | 300K, stock WiCAN's configuration |

    The reference is `stock-v4.13-partition-table.bin`, 3072 bytes, sha256
    `98d193a613ff7e9d14269ccfdb11e4bc652339d41d8b6f1aedea9fd7a9e2185e`, from
    the stock v4.13 full flash set. The application slot is 1,781,760 bytes.
  - `CONFIG_TWAI_ERRATA_FIX_LISTEN_ONLY_DOM=y`.
- **Required of the project:**
  - the console: ESP-IDF's pick-one "Channel for console output"
    (esp_system Kconfig), with members `CONFIG_ESP_CONSOLE_UART_DEFAULT`,
    `CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG`, `CONFIG_ESP_CONSOLE_UART_CUSTOM`
    and `CONFIG_ESP_CONSOLE_NONE` on the C3;
  - the secondary console: ESP-IDF's pick-one "Channel for console
    secondary output", with members `CONFIG_ESP_CONSOLE_SECONDARY_NONE`
    and `CONFIG_ESP_CONSOLE_SECONDARY_USB_SERIAL_JTAG`. A USB-Serial/JTAG
    primary forces it to none; a UART primary leaves it open, so it is
    required;
  - the watchdogs' behaviour on a hang: `CONFIG_BOOTLOADER_WDT_DISABLE_IN_USER_CODE`
    and `CONFIG_ESP_TASK_WDT_PANIC`;
  - Bluetooth on or off: `CONFIG_BT_ENABLED`.
- **CAN:** one port. Port 0 is the C3's TWAI, TX on GPIO0 and RX on GPIO3.
  Standby is GPIO6, wired to the MCP2561/2's STBY: high is standby, with
  the receiver and transmitter off, and low is normal. The transceiver's
  pull-up holds it in standby while the pin floats. No SPI CAN.
- **Offered:** LEDs `connected` (GPIO8), `active` (GPIO9) and `power`
  (GPIO7); the Bluetooth-enable input (GPIO5, low is enabled); the supply
  voltage input: ADC1 channel 4, with 16/116 of the supply on it, as stock
  WiCAN computes it (*added 2026-12-29, user, Q165*).
- **Console hardware:** the board's internal USB connector reaches the C3's
  USB-Serial/JTAG. Which console a project uses is project data.
- **Per-model values** (B5): the filesystem mount point `FS_MOUNT_POINT`,
  `/spiffs` (the `storage` partition); the hotspot address 192.168.80.1,
  which is also the gateway, with netmask 255.255.255.0.

## 3. `x2`: Autosport Labs ESP32-CAN-X2

Approved by the user on 2026-10-27, in the charge-interposer reviewer's
session.

- **Target** `esp32s3`, dual core. **Hardware name** `ESP32-CAN-X2`.
- **Fixed by the board:**
  - Flash: 8 MB, 80 MHz, QIO. As for `wican_v3`, ESP-IDF writes DIO into
    the image headers and the bootloader switches to quad itself; R21
    checks the size, not the mode.
  - Partition table: byte-identical to the one the X2 carries, PlatformIO's
    `default_8MB.csv`:

    | Name | Type | Offset | Size |
    |---|---|---|---|
    | `nvs` | data, nvs | 0x9000 | 20K |
    | `otadata` | data, ota | 0xe000 | 8K |
    | `app0` | app, ota_0 | 0x10000 | 0x330000 (3,342,336 bytes) |
    | `app1` | app, ota_1 | 0x340000 | 0x330000 (3,342,336 bytes) |
    | `spiffs` | data, spiffs | 0x670000 | 1536K, present but not mounted by the interposer |
    | `coredump` | data, coredump | 0x7f0000 | 64K |

    The reference is the charge interposer's baseline `partitions.bin`,
    3072 bytes, sha256
    `1d9cca96de0fe07ad7fc0648b9878ddecd9ce565e38b589ad20fea698ed4c80c`. The
    application slot is 3,342,336 bytes.
  - `CONFIG_TWAI_ERRATA_FIX_LISTEN_ONLY_DOM=y`: without it the S3's TWAI
    controller sends dominant bits in listen-only mode when it sees an
    error.
- **Required of the project:**
  - the console: ESP-IDF's pick-one "Channel for console output"
    (esp_system Kconfig), with members `CONFIG_ESP_CONSOLE_UART_DEFAULT`,
    `CONFIG_ESP_CONSOLE_USB_CDC`, `CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG`,
    `CONFIG_ESP_CONSOLE_UART_CUSTOM` and `CONFIG_ESP_CONSOLE_NONE` on the
    S3;
  - the secondary console: ESP-IDF's pick-one "Channel for console
    secondary output", with members `CONFIG_ESP_CONSOLE_SECONDARY_NONE`
    and `CONFIG_ESP_CONSOLE_SECONDARY_USB_SERIAL_JTAG`. A USB-Serial/JTAG
    primary forces it to none; any other primary leaves it open, so it is
    required;
  - the watchdogs' behaviour on a hang: `CONFIG_BOOTLOADER_WDT_DISABLE_IN_USER_CODE`
    and `CONFIG_ESP_TASK_WDT_PANIC`;
  - Bluetooth on or off: `CONFIG_BT_ENABLED`;
  - PSRAM on or off: `CONFIG_SPIRAM`. The module carries 8 MB of PSRAM;
    its mode is fixed here when a project first turns it on;
  - where a core dump goes: the `ESP_COREDUMP_TO_FLASH_OR_UART` choice
    (`CONFIG_ESP_COREDUMP_ENABLE_TO_FLASH`, `_TO_UART` or `_TO_NONE`),
    since the table has a `coredump` partition;
  - for an image that starts the network, one core or two:
    `CONFIG_FREERTOS_UNICORE`. If it is off, the other three options of B12
    too (*added 2026-12-29, user, Q165*).
- **CAN:** two ports. Port 0 is the S3's TWAI, TX on GPIO7 and RX on GPIO6.
  Port 1 is an MCP2515 on SPI2 (`SPI2_HOST`): CS GPIO10, SCK GPIO12, MISO
  GPIO13, MOSI GPIO11, INT GPIO3 (active low), with a 16 MHz crystal.
  These four SPI pins are SPI2's own IO MUX pins. The port moved from SPI3
  to SPI2 with `mcp2515_port`, in the charge interposer's port stage (b)
  (user, 2026-11-03, 2026-11-08 and 2026-12-02). The SPI clock is the driver's choice. Neither port has a standby line: both MCP2562
  transceivers have STBY hardwired, so `board_can_standby` returns "not
  supported" for both.
- **Offered:** LED `led1` (GPIO2).
- **Console hardware:** nothing is attached to UART0 (GPIO43/44); the USB
  connector reaches the S3's USB-Serial/JTAG. Which console a project uses
  is project data.

## 4. `wican_pro`: MeatPi WiCAN Pro

Approved by the user on 2026-12-10, in the charge-interposer reviewer's
session. The first user is the WiCAN jammer test image
(`shared/wican_test_images` W1), on the bench in the WiCAN OBD's place.
gen-inhibit builds for the Pro from its port on (user, 2026-12-28 and
2026-12-29).

The USB 5 V output switch and the USB switch's GPIO added 2026-12-10 (user,
option A for the Pro's USB).

- **Target** `esp32s3`, dual core, an ESP32-S3-WROOM-1-N16R8 module.
  **Hardware name** `WiCAN Pro`.
- **Fixed by the board:**
  - Flash: 16 MB, 80 MHz, QIO. As for `wican_v3` and `x2`, ESP-IDF writes
    DIO into the image headers and the bootloader switches to quad itself;
    R21 checks the size, not the mode.
  - Partition table: byte-identical to the one the bench's Pro carries as
    delivered, read off it at 0x8000 through its CH342F (implementor,
    2026-12-10):

    | Name | Type | Offset | Size |
    |---|---|---|---|
    | `nvs` | data, nvs | 0x9000 | 16K |
    | `otadata` | data, ota | 0xd000 | 8K |
    | `phy_init` | data, phy | 0xf000 | 4K |
    | `ota_0` | app | 0x10000 | 0x4ee000 (5,169,152 bytes) |
    | `ota_1` | app | 0x500000 | 0x4ee000 (5,169,152 bytes) |
    | `storage` | data, fat | 0x9ee000 | 6M, the stock firmware's settings |

    The reference is that read, 3072 bytes, sha256
    `0d08abf355882a26bc8c0aceb15844a90df8fddeaa944ee72b0ddf5254c02b0a`. The
    application slot is 5,169,152 bytes. The settings partitions are `nvs`
    and `storage`.
  - `CONFIG_TWAI_ERRATA_FIX_LISTEN_ONLY_DOM=y`, as for `x2`.
- **Required of the project:** as for `x2`, less the core dump choice: the
  table has no `coredump` partition. The module carries 8 MB of PSRAM.
- **CAN:** one port. Port 0 is the S3's TWAI, TX on GPIO2 and RX on GPIO1,
  through a TJA1044 transceiver. Standby is GPIO38: high is standby, low is
  normal. No SPI CAN.
- **Offered:**
  - the OBD co-processor's reset (GPIO41). The board carries a second chip
    for the other OBD buses. The published schematic sheet does not show
    whether it reaches the CAN pins of the OBD connector.
  - the USB switch's select line (`ESP_USB_EN`, GPIO11). The board's USB-C
    connector reaches the CH342F USB-to-UART bridge on UART0 while the line
    is low, which a pull-down holds while nothing drives it, and the S3's
    USB-Serial/JTAG while it is high. The CH342F takes its 5 V from the
    USB cable and its I/O supply from the board, so it is on USB only while
    the cable has its 5 V and the board has its 12 V (observed 2026-12-10;
    corrected 2026-12-11, user).
  - the supply voltage input: GPIO4, ADC1 channel 3, through a divider of
    620 k and 62 k, so the pin has 1/11 of the supply (from the schematic,
    not measured; *added 2026-12-29, user, Q165*).

  Not offered yet: the colour LED, which is behind an I2C driver (AW2023, SDA
  GPIO5, SCL GPIO6). There is no Bluetooth-enable input.
- **`POWER_DOWN`** is GPIO9. The published schematic sheet does not show what
  it does. No image drives it (*added 2026-12-29, user, Q165*).
- **The USB 5 V output switch** (`USB_5V_OUT_EN`, GPIO10) can put the
  board's own 5 V onto the USB cable. R267 pulls its enable up, so the
  switch is on unless GPIO10 or Q12 (gate `USB_ID`, from the USB-C
  controller) pulls it low. Every image built for `wican_pro` drives GPIO10
  low from the application's start, through the board layer's start-up
  call (user, 2026-12-10; wording 2026-12-11, user). Through the ROM and
  the bootloader, at each reset, GPIO10 is not driven.
- **Console hardware:** the USB-C connector, through the switch above; the
  CH342F side by default. Which console a project uses is project data.
- **Per-model values** (B5; *set 2026-12-29, user, Q165*): the filesystem
  mount point `FS_MOUNT_POINT`, `/fatfs` (the `storage` partition, FAT); the
  hotspot address 192.168.80.1, which is also the gateway, with netmask
  255.255.255.0, as for `wican_v3`.
