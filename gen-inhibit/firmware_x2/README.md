# gen-inhibit/firmware_x2/

The inhibit on the Autosport Labs ESP32-CAN-X2: **a bench image, never for the
truck** (`../SPEC.md` 3.4, "What this must make possible"; reviewer, 2026-12-31).
It shows that the inhibit runs on another board through the same module
interface. Its name says so: `gen-inhibit_x2_bench`. `vtrux_checks.json` refuses
that name in a release image.

An ESP-IDF build root of its own. `../firmware/` chooses its board by the chip,
and the WiCAN Pro and the X2 are both ESP32-S3.

| File | What |
|---|---|
| `CMakeLists.txt` | the build root and the image's name |
| `sdkconfig.defaults` | the configuration: the board's part, the choices that the board leaves to the project, and the inhibit's. The full `sdkconfig` is made in the build folder |
| `main/CMakeLists.txt` | the sources: `../firmware/main/`'s own files, and the two below |
| `main/main_x2.c` | the start: the second CAN port off the bus, the inhibit, the web server, the hotspot |
| `main/wican.h`, `main/wican_x2.c` | what `gi_wican.c` uses of the stock WiCAN code, on `vtrux/web_ota` |
| `main/idf_component.yml`, `dependencies.lock` | the shared components, at the tag of `../firmware/main/idf_component.yml`. The two move together |
| `vtrux_build.json` | the one variant, `x2_man` |
| `vtrux_checks.json` | the row that refuses this image as a release |

**What is in it:** the inhibit with its requests and its status page, on CAN1, in
the modes that `../SPEC.md` 3 has. A firmware upload to `/upload/ota.bin`, refused
while armed.

**What is not:** the stock WiCAN code, so no settings, no storage partition, no
sleep, no LEDs, no supply voltage. No engine monitor and no charge interposer. CAN2 is
taken off the bus at the start and stays so.

## Build

In a shell exported for ESP-IDF v5.4.2:

    GI_X2_AP_PASSWORD=<8 to 63 characters> \
    python3.13 -B gen-inhibit/vtrux_tools.py build x2_man --project gen-inhibit/firmware_x2

**The environment gives the password of the hotspot.** The configure writes it into
a header in the build folder, and nothing prints it. The image contains it, so an
image is not published. The hotspot's name is made on the device.
