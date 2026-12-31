# THE INHIBIT ON THE ESP32-CAN-X2: a bench image, never for the truck (SPEC 3.4,
# "What this must make possible"; README.md beside this file).
#
#   python3.13 -B gen-inhibit/vtrux_tools.py build x2_man --project gen-inhibit/firmware_x2
#
# An IDF build root of its own, because ../firmware/ chooses its board by the
# chip, and the WiCAN Pro and the X2 are both ESP32-S3. The inhibit's sources are
# ../firmware/main/'s own files. The stock WiCAN code is not in this image.
cmake_minimum_required(VERSION 3.16)

# The committed configuration is sdkconfig.defaults. The full sdkconfig is made
# in the build folder at each configure, so nothing generated is in the tree.
set(IDF_TARGET esp32s3)
set(SDKCONFIG "${CMAKE_BINARY_DIR}/sdkconfig")
set(SDKCONFIG_DEFAULTS "${CMAKE_CURRENT_LIST_DIR}/sdkconfig.defaults")

include($ENV{IDF_PATH}/tools/cmake/project.cmake)

# The mark: `_x2_bench` in esp_app_desc.project_name, which vtrux_checks.json
# refuses in a release image (31 characters at most).
project(gen-inhibit_x2_bench)
