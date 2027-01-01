# shared/boards/wican_pro/

The board component for the MeatPi WiCAN Pro: an ESP32-S3-WROOM-1-N16R8
module (16 MB of flash, 8 MB of PSRAM) with one CAN port. Its spec is
`../SPEC.md`, the common rules (B1 to B12) and section 4.

## Who owns which file (SPEC B7)

| File | What | Owner |
|---|---|---|
| `board.c` | the B5 calls for this board, and the start-up call that drives GPIO10 low | the implementor of the project that needs the change |
| `include/board.h` | the B5 interface: the CAN port and its kind, TWAI pins, standby, the offered co-processor reset, USB switch and supply voltage input, the hardware name, the core constants, the per-model values | the same |
| `include/board_pins.h` | the pins (B6) | the same |
| `sdkconfig.board` | the ESP-IDF options the hardware fixes (B3.1) | the same |
| `partitions.csv` | the partition table, byte-identical to the one the bench's Pro carries as delivered | the same |
| `sdkconfig.bootloader` | the bootloader's own settings (B8) | the same |
| `bootloader.bin` | the board's one bootloader, built from `sdkconfig.board` and `sdkconfig.bootloader` (B8, B9) | the same |
| `CMakeLists.txt`, `idf_component.yml`, `README.md` | the component itself | the same |
| `board.json` | the checks' data (B4): target, flash size, the reference table's path, the settings required of the project, the hardware name | the tester of the project that needs the change |
| the reference partition table `.bin` | the table read off the bench's Pro: what `partitions.csv` must build to (B4, `shared/tools` R21) | the same |
| `vtrux_checks.json` | the component's build-switch table (`shared/tools` R20) | the same |

The charge interposer's implementor wrote the product files first, for the
WiCAN jammer test image (`shared/wican_test_images` W1). Writing a file
first does not make a project its owner.

**The partition table and flash settings** were read off the bench's Pro
as delivered, through its CH342F, on 2026-12-10: the table at 0x8000 (3072
bytes, sha256 `0d08abf3...4c02b0a`), which `partitions.csv` builds to byte
for byte; 16 MB of quad flash; the image header's 80 MHz.

## Taking it into a project

A project takes this component from git, at a tag of `shared/main` it pins
(SPEC B1, `shared/tools` R16 and R25), named `vtrux/wican_pro`:

    dependencies:
      vtrux/wican_pro:
        git: https://github.com/nickyivyca/canbus-esp-fw-vtrux.git
        path: shared/boards/wican_pro
        version: <tag>

It is then in `managed_components/vtrux__wican_pro/`, and `dependencies.lock`
records it as the project's one `shared/boards/*` component (B2). The name
is fixed: `sdkconfig.board` names the partition table by its path from the
project root, `managed_components/vtrux__wican_pro/partitions.csv`, so a
project whose dependency had another name, or that took the component from
a local folder (`override_path`), would not find it. So every build, dev
builds included, takes the board at a tag, and a board change is tried at a
tag, in a scratch repo if need be (B1).

The project's committed `sdkconfig` carries every option `sdkconfig.board`
names, with the board's value; a release build is checked for them
(`shared/tools` R29). The board also lists settings it leaves to the project
but every project must decide (SPEC section 4, "Required of the project"):
as for `x2`, less the core dump choice if the table has no `coredump`
partition. The project's spec sets them, and its release profile names them.

## Start-up

Every image that takes this component drives GPIO10 (`USB_5V_OUT_EN`) low
before `app_main`, so the board never drives the USB cable's 5 V (SPEC
section 4). `board.c` does it in a constructor, and `CMakeLists.txt` links
the component with `WHOLE_ARCHIVE`, so the constructor is in the image
whatever board calls the project makes. The project calls nothing for it.

## The bootloader (SPEC B8 to B11)

`bootloader.bin` is the one bootloader every image for this board runs on.
A USB load writes it at `0x0` unchanged (B10). It is built with ESP-IDF
v5.4.2 from two files in this folder (B9):
- `sdkconfig.board`: the target and the flash settings;
- `sdkconfig.bootloader`: rollback on, log level ERROR, no build date (a
  reproducible build), no RTC reserve, no anti-rollback, secure boot or
  flash encryption, and the console the bootloader starts. The console
  changes the bootloader's bytes; this board's is UART default at 115200
  baud, since UART0 reaches the board's USB through its CH342F (user,
  2026-12-12, Q83).

The build is `shared/tools`' bootloader command, from a tag's checkout:

    python -B -m vtrux_build bootloader wican_pro --tag <tag> --out <new folder>

Built on 2026-12-12, it is 19,808 bytes, sha256
`e8dff6f7abedab701d440595e5d5eb145d69f9741d0d9784c7bd7aec703713bb`.

## The interface

Project code includes `board.h` and asks for a port, never a pin:

- `board_can_ports()`: 1.
- `board_can_kind(0)`: `BOARD_CAN_TWAI`; any other port is
  `BOARD_CAN_NONE`. It and `board_can_ports()` are in IRAM and return
  constants, so the restart path may call them (`shared/can_port` C7,
  `shared/restart_guard` G3).
- `board_twai_pins(0, &p)`: TX GPIO2, RX GPIO1.
- `board_spi_can(0, &s)`: not supported; the board has no SPI CAN.
- `board_can_init(0)`: makes GPIO38, the TJA1044's STB, an output and
  drives it high (standby), as upstream WiCAN's `app_main` does.
- `board_can_standby(0, on)`: one write to `GPIO_OUT1_W1TS_REG` (on, high,
  standby) or `GPIO_OUT1_W1TC_REG` (off, low, normal). It is in IRAM, so the
  restart path may call it. It needs `board_can_init(0)` first.
- `board_obd_reset(hold)`: GPIO41, the OBD co-processor's NRST through
  R271. `true` drives it low and holds the co-processor in reset; `false`
  drives it high. The pin is set up as an output on first use, at the level
  asked for. `BOARD_HAS_OBD_RESET` is 1: a WiCAN with no co-processor has 0
  and no `board_obd_reset()`.
- `board_usb_select(to)`: GPIO11, the USB switch's select line
  `ESP_USB_EN`. `BOARD_USB_CH342F` drives it low (UART0 through the CH342F,
  also the board's default by its pull-down); `BOARD_USB_S3` drives it high
  (the S3's USB-Serial/JTAG). The pin is set up as an output on first use.
- `BOARD_SUPPLY_ADC_UNIT` and `BOARD_SUPPLY_ADC_CHANNEL`: the supply voltage
  input, ADC1 channel 3, which is GPIO4. `BOARD_SUPPLY_RATIO_NUM` /
  `BOARD_SUPPLY_RATIO_DEN`, 11 / 1: the supply is the pin's voltage times
  this. It is from the schematic (620 k and 62 k), not measured. The channel
  is set up by its user.
- `BOARD_HAS_WICAN_LEDS`: 0. The board has none of the WiCAN OBD's three
  LEDs, so there is no `board_led()`.
- `BOARD_CORE_NET` and `BOARD_CORE_CAN` (B12): 0 and 1, or both 0 in an
  image built for one core (`CONFIG_FREERTOS_UNICORE`).
- `board_hw_name()`: `"WiCAN Pro"`.

The per-model values that stock WiCAN code uses at compile time are macros in
`board.h` (B5, SPEC section 4 "Per-model values"), under the same names as
`wican_v3`'s:

- `FS_MOUNT_POINT`: `"/fatfs"`, the `storage` partition.
- `BOARD_FS_FAT`: 1, that partition is FAT. ESP-IDF's FAT has no long file
  names by default, and `config.json` is one, so a project that takes
  `vtrux/wican` must turn them on: `CONFIG_FATFS_LFN_HEAP` or
  `CONFIG_FATFS_LFN_STACK`.
- `BOARD_AP_IP_ADDR` and `BOARD_AP_NETMASK`: `"192.168.80.1"`, also the
  gateway, and `"255.255.255.0"`, the WiCAN OBD's.

`board_pins.h` holds the pins, under upstream WiCAN's names where it has
them (`TX_GPIO_NUM`, `RX_GPIO_NUM`, `CAN_STDBY_GPIO_NUM`, `OBD_RESET_PIN`)
and the schematic's net names otherwise. Only `board.c`, test equipment,
and the files on a project's list of files that still use pins include it
(B6, `shared/tools` R30).
