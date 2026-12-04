# The charge interposer's ESP-IDF project (port step 2a): the project root is
# charge-interposer/firmware/ (AGENTS.md "Project layout"), main/ is its one
# own component, and arduino-esp32 is a Component Manager dependency of main
# (port plan goal 1). The board is the dependency vtrux/x2 (shared/boards SPEC
# B1 and B2), whose sdkconfig.board values the committed sdkconfig carries.
cmake_minimum_required(VERSION 3.16)

# THE VARIANT IS A CMAKE BUILD OPTION (user, 2026-10-25; shared/tools R20).
# One build folder per variant, all from the one committed sdkconfig:
#   idf.py -B build/<variant> -D INTP_VARIANT=<variant> build
# main/CMakeLists.txt picks each variant's sources and switches. CACHE, so a
# build folder keeps the variant it was configured with until it is deleted.
#
# THE DEFAULT IS truck (user, 2026-11-03: route (B)). shared/tools `release`
# passes no -D, so a release build takes this default, and truck, the
# flight image, is the only image released (spec 8.2 and 8.3). The release
# profile's project_name rows (shared/tools R20) refuse a release named for
# any other variant. Dev builds pass -D INTP_VARIANT with their own -B
# folder, as above, and never rely on the default.
# The same seven are the dev-build variants of vtrux_build.json (shared/tools
# R31), each with its -D INTP_VARIANT; ../test_vtrux_tools.py reads the
# INTP_VARIANTS line below and checks the two agree, so keep it on one line.
set(INTP_VARIANTS bridge witness truck selftest diag s3probe looptime)
set(INTP_VARIANT "truck" CACHE STRING
    "the image to build: bridge, witness, truck, selftest, diag, s3probe or looptime (spec 8.2)")
if(NOT INTP_VARIANT IN_LIST INTP_VARIANTS)
    message(FATAL_ERROR "INTP_VARIANT '${INTP_VARIANT}' is not one of: ${INTP_VARIANTS}")
endif()

# s3probe, THE T19 MEASUREMENT IMAGE (shared/twai_port SPEC.md T19; the
# charge-interposer reviewer, 2026-11-27): a test image, never released. It
# sets shared/twai_port's two test-only switches, which the components'
# CMakeLists.txt read from here. shared/restart_guard is in every variant
# (the reviewer, 2026-11-28: the start of stage (b) step 3's adoption); it
# is a dependency of main, so no variant can leave it out.
if(INTP_VARIANT STREQUAL "s3probe")
    set(TWAI_PORT_TXABORT_PROBE 1)
    set(TWAI_PORT_S3_PROBE 1)
endif()

# witness, THE COMPLETION-ORDER WITNESS (shared/mcp2515_port M14): a bench
# image, never released. It sets shared/mcp2515_port's witness switch, which
# that component's CMakeLists.txt reads from here; main/CMakeLists.txt sets
# INTP_ORDER_WITNESS for the dump beside it, and main.cpp stops the build if
# the two disagree.
if(INTP_VARIANT STREQUAL "witness")
    set(MCP2515_PORT_ORDER_WITNESS 1)
endif()

# looptime, THE LOOP-TIME MEASUREMENT IMAGE (spec 2.3, the watchdog time T;
# the charge-interposer reviewer, 2026-12-02): a bench image, never
# released. The bridge with its passes timed; main/CMakeLists.txt sets its
# switch INTP_LOOP_TIME. It also sets shared/twai_port's test-only switch
# TWAI_PORT_FORCE_FALLBACK (shared/twai_port SPEC.md T20), which that
# component's CMakeLists.txt reads from here, so the serial command F<n> can
# force the vehicle port's fallback.
if(INTP_VARIANT STREQUAL "looptime")
    set(TWAI_PORT_FORCE_FALLBACK 1)
endif()

# COMPILE FLAGS GO IN RESPONSE FILES. arduino-esp32 brings about forty managed
# components, each adding an include folder and a -fdebug-prefix-map to every
# compile, and on Windows the command line passed the 32,767-character limit
# ("ninja: fatal: CreateProcess: The parameter is incorrect", 2026-11-03).
# The compiler reads the same flags from a file, so the image is unchanged.
set(CMAKE_NINJA_FORCE_RESPONSE_FILE ON)

include($ENV{IDF_PATH}/tools/cmake/project.cmake)

# THE VERSION IS ESP-IDF'S OWN (shared/tools R4). Nothing here sets
# PROJECT_VER, there is no version.txt and project() gets no VERSION, so
# ESP-IDF runs `git describe --always --tags --dirty` at configure and embeds
# it as esp_app_desc.version, the only place the commit enters the image. The
# project name is interposer_<variant> (spec 8.2), fixed per variant, with no
# commit; the longest, interposer_selftest, is 19 of project_name's 31.
project(interposer_${INTP_VARIANT})

# FIXED LINES ON THE ARDUINO COMPONENT, in every variant (user, 2026-10-25:
# the 2a -D review). arduino-esp32 has no Kconfig option for either, and
# unset, Serial is UART0 on GPIO43/44, where nothing is attached on the X2
# (the 2026-09-10 silence). main/CMakeLists.txt sets the same two on main.
# They are not build switches (shared/tools R20, ruling b).
idf_component_get_property(arduino_lib espressif__arduino-esp32 COMPONENT_LIB)
target_compile_definitions(${arduino_lib} PRIVATE
    ARDUINO_USB_MODE=1
    ARDUINO_USB_CDC_ON_BOOT=1)
