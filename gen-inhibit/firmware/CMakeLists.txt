# The following lines of boilerplate have to be in your project's
# CMakeLists in this exact order for cmake to work correctly
cmake_minimum_required(VERSION 3.5)

# THE BOARD (spec 2; user, 2026-12-29, Q155 and Q166). One source and one
# project for two boards, as a CMake option (shared/tools R20, R31;
# vtrux_build.json):
#   wican_v3   the WiCAN OBD, ESP32-C3, the default: sdkconfig and
#              dependencies.lock, the names they had before the Pro;
#   wican_pro  the WiCAN Pro, ESP32-S3: sdkconfig.wican_pro and
#              dependencies.wican_pro.lock.
# Each board has its own lock, so each lock holds one shared/boards component,
# the build's board (shared/boards B1, B2): main/idf_component.yml takes each
# board by the build's target. Dev builds only for the Pro: no release build
# is made for it yet (spec 12.3 item 3).
set(GI_BOARD "wican_v3" CACHE STRING "the board: wican_v3 (the WiCAN OBD) or wican_pro (the WiCAN Pro)")
if(GI_BOARD STREQUAL "wican_v3")
    set(GI_TARGET esp32c3)
    set(GI_SDKCONFIG sdkconfig)
    set(GI_LOCK dependencies.lock)
elseif(GI_BOARD STREQUAL "wican_pro")
    set(GI_TARGET esp32s3)
    set(GI_SDKCONFIG sdkconfig.wican_pro)
    set(GI_LOCK dependencies.wican_pro.lock)
else()
    message(FATAL_ERROR "GI_BOARD is '${GI_BOARD}': not wican_v3 or wican_pro")
endif()
# The board's configuration, unless the command line gives one (README.md, a
# dev build at info level), and its target, given: ESP-IDF v5.4.2's own guess
# reads the project's sdkconfig, the OBD's (tools/cmake/targets.cmake).
# ESP-IDF checks the configuration and the build folder against it.
if(NOT SDKCONFIG)
    set(SDKCONFIG "${CMAKE_CURRENT_LIST_DIR}/${GI_SDKCONFIG}")
    # The Pro's file is generated from its options file (README.md). The OBD's
    # is stock's, changed by hand since, and has none.
    if(GI_BOARD STREQUAL "wican_pro")
        set(SDKCONFIG_DEFAULTS "${CMAKE_CURRENT_LIST_DIR}/sdkconfig.defaults.wican_pro")
    endif()
endif()
set(IDF_TARGET ${GI_TARGET})

# ONE CORE ON THE PRO, a dev build (shared/boards B12): for the measurement
# beside the two-core image (spec 12.4, "the network does not delay the
# worker"), and as a fallback. sdkconfig.one_core is layered over the
# board's configuration, below.
if(GI_ONE_CORE AND NOT GI_BOARD STREQUAL "wican_pro")
    message(FATAL_ERROR "GI_ONE_CORE is for GI_BOARD=wican_pro: ${GI_BOARD} has one core")
endif()

# THE ENGINE MONITOR MODULE, a shipping variant of the Pro (spec 1 goal 2, user
# Q167; engine-monitor/SPEC.md M1.2). It can command a torque other than zero, so
# no WiCAN OBD image may have it. EM_CAP_ZERO_RPM is its cap's zero point (M6.3):
# 2100 unless given, or 2300; gi_engmon.h refuses any other.
if(GI_ENGINE_MONITOR AND NOT GI_BOARD STREQUAL "wican_pro")
    message(FATAL_ERROR "GI_ENGINE_MONITOR is for GI_BOARD=wican_pro (spec 1 goal 2), not ${GI_BOARD}")
endif()
if(EM_CAP_ZERO_RPM AND NOT GI_ENGINE_MONITOR)
    message(FATAL_ERROR "EM_CAP_ZERO_RPM is GI_ENGINE_MONITOR's")
endif()

# LOG LEVELS (spec 12.3 item 3, shared/tools R28; port step 1a2). The board's
# committed configuration (sdkconfig, or the Pro's sdkconfig.wican_pro, below
# "the committed sdkconfig") has the release levels: ESP-IDF default and maximum none,
# bootloader error. Release and bench builds take it as it is. A test-only
# build keeps info, so the rollback rehearsal reads its log lines: with one of
# the project table's test-only switches on (vtrux_checks.json, the nine
# below), the build uses its own sdkconfig in its build directory, layered
# from the committed sdkconfig and then sdkconfig.log_info. The Pro's one-core
# build is made the same way, with sdkconfig.one_core. It is deleted here
# at every configure and made afresh, so it follows the committed file, and a
# menuconfig change to it does not last. Release builds refuse an sdkconfig
# that is not committed (shared/tools R8), so none takes this path. A dev
# build that wants info layers the same two files on the command line
# (README.md). This must come before the include below, which reads SDKCONFIG.
# Every switch tested here is a build option of this project (shared/tools
# R20), so it must be in the project's table. vtrux/twai_port's
# TWAI_PORT_S3_PROBE and TWAI_PORT_FORCE_FALLBACK are not tested here: they
# stay twai_port's switches alone, listed in its own table, and their C3
# images (variants s3probe and forcefb, only for the refusal proof) take the
# release levels.
set(GI_LAYERS "")
if(GI_ONE_CORE)
    list(APPEND GI_LAYERS sdkconfig.one_core)
endif()
if(GI_INSTRUMENT_BENCH)
    list(APPEND GI_LAYERS sdkconfig.bench)      # FreeRTOS's task list, this build only
endif()
if(OTA_HEALTH_FAULT_INJECT OR RESTART_GUARD_TEST OR TWAI_PORT_TXABORT_PROBE
   OR GI_INSTRUMENT_RXQ OR GI_INSTRUMENT_ABORTWIN OR GI_INSTRUMENT_ERRTIME
   OR GI_FORCE_INHIBIT OR GI_INSTRUMENT_BENCH
   OR TWAI_PORT_ABORT_IN_ARBITRATION)
    list(APPEND GI_LAYERS sdkconfig.log_info)
endif()
if(GI_LAYERS)
    set(SDKCONFIG "${CMAKE_BINARY_DIR}/sdkconfig")
    set(SDKCONFIG_DEFAULTS "${CMAKE_CURRENT_LIST_DIR}/${GI_SDKCONFIG}")
    foreach(layer IN LISTS GI_LAYERS)
        list(APPEND SDKCONFIG_DEFAULTS "${CMAKE_CURRENT_LIST_DIR}/${layer}")
    endforeach()
    file(REMOVE "${SDKCONFIG}")
    message(STATUS "sdkconfig ${SDKCONFIG}, layered from ${GI_SDKCONFIG} and "
                   "${GI_LAYERS} (log_info: a test-only build, info-level logging)")
endif()

include($ENV{IDF_PATH}/tools/cmake/project.cmake)

# The board's lock, relative to the project folder. ESP-IDF v5.4.2 reads the
# build property when it resolves the dependencies, and a variable of the same
# name when it adds them to each component's requirements (tools/cmake/
# build.cmake, component.cmake): both are set.
set(DEPENDENCIES_LOCK "${GI_LOCK}")
idf_build_set_property(DEPENDENCIES_LOCK "${GI_LOCK}")

# THE BOARD IS THE DEPENDENCY (shared/boards SPEC B1 and B2; port step 1a).
# Stock WiCAN picked its hardware here with HARDWARE_VER and passed the model
# numbers and the hardware name down as -D definitions. Here the board comes
# in as the build's one shared/boards/* dependency, vtrux/wican_v3 or
# vtrux/wican_pro in main/idf_component.yml: the pins and per-model values come
# from the board's headers, the hardware name from board_hw_name(), and the
# model numbers project_hardware_rev holds are in the stock code's hw_config.h
# (vtrux/wican). The partition table is the board's, through sdkconfig.

# THE VERSION IS ESP-IDF'S OWN (spec 12.3 item 3, port step 0c; shared/tools
# R4). Nothing here sets PROJECT_VER, there is no version.txt and project()
# below gets no VERSION, so ESP-IDF runs `git describe --always --tags --dirty`
# at configure and embeds it as esp_app_desc.version. That is the only place
# the commit enters the image; the project name below carries none. Both are
# labels (shared/tools R6): the image is named by its image hash, which 0x7F3
# carries (spec 10).

set(PROJECT_PREF "wican-fw")

# The image name's model part: "obd" for the WiCAN OBD, as stock names its OBD
# builds, and "pro" for the WiCAN Pro, so that neither image can be taken for
# the other (spec 12.3 item 3, Q166). It comes from GI_BOARD, not from the
# board component: project() below runs before the Component Manager fetches
# it, and the name is this product's label, which the build checks and
# records read (shared/tools R6). The stock start-up (vtrux/wican's wican.c)
# reads "usb" or "hv210" in it to set project_hardware_rev; any other name
# gives WICAN_V300.
if(GI_BOARD STREQUAL "wican_pro")
    set(HW_PREF "pro")
else()
    set(HW_PREF "obd")
endif()

# STOCK FEATURES, OFF IN THIS PRODUCT (spec 3.2, 3.3 and 12.3 item 3, user
# 2026-10-16 and 2026-10-29). They are the shared stock code's switches,
# CMake options of vtrux/wican that default ON (shared/wican W6, W7);
# gen-inhibit's build turns all five OFF here, and W19's station switch below,
# so their code is not compiled
# into this product: the SLCAN command parser on every channel, and the four
# features that changed bus state from outside gen_inhibit. CACHE, so
# `idf.py -D<switch>=ON` still overrides it. That also means a build directory
# once configured ON stays ON until it is deleted. A release build's image
# carrying a stock feature's code is refused by the shared build tooling's
# build-switch check (shared/tools SPEC R20, rows in vtrux_checks.json), which
# judges the image, not the flag.
set(WICAN_SLCAN_COMMANDS   OFF CACHE BOOL "the SLCAN command parser, every channel (slcan.c); off in gen-inhibit, spec 3.2")
set(WICAN_FEATURE_MQTT     OFF CACHE BOOL "MQTT CAN logging and transmit (mqtt.c); off in gen-inhibit, spec 3.2")
set(WICAN_FEATURE_ELM327   OFF CACHE BOOL "ELM327 command path (elm327.c); off in gen-inhibit, spec 3.2")
set(WICAN_FEATURE_AUTOPID  OFF CACHE BOOL "AutoPID (autopid.c), needs ELM327 and MQTT; off in gen-inhibit, spec 3.2")
set(WICAN_FEATURE_REALDASH OFF CACHE BOOL "RealDash boot branch (wican.c); off in gen-inhibit, spec 3.2")
# Station mode (shared/wican W19, from tag 2026.12.08.2): OFF, the Wi-Fi start
# brings up the access point only, whatever the stored wifi_mode says (spec 8,
# "wifi_mode stays AP, permanently"; user 2026-12-08, Q39).
set(WICAN_FEATURE_STATION  OFF CACHE BOOL "station mode, APStation (wican.c); off in gen-inhibit, spec 8")

# Form the project binary name
#
# THE ARM STATE IS IN THE NAME (user, 2026-10-04). Before this, a shipping build and
# an auto-arm build at the same commit produced the SAME filename --
# `wican-fw_obd_<sha>.bin` in `build/` and in `build-autoarm/` -- and E3 passed with
# every row identical on both, because no check could tell them apart. Two images
# that must never be swapped, separated only by a directory name.
#
# BOTH STATES ARE SPELLED OUT, not just the auto-arm one. If only auto-arm carried a
# suffix then a bare name would mean either "manual" or "built before this change",
# which is the same marker-by-absence that lets a silent failure read as a pass. An
# unsuffixed image is now distinguishable from both.
#
# The name also lands in `esp_app_desc.project_name` inside the image, so it is a
# STATIC discriminator readable without flashing -- which the runtime marker
# (0x7F1 diag_flags bit3) is not. `build_output.py`'s project-name row reads it.
#
# WHY "_auto"/"_man" AND NOT "_autoarm"/"_manual". Until port step 0c the name
# also carried the commit, and with a dirty one ("<sha>-dirty", 13) the
# 31-character budget below left exactly 5 for this suffix. The name no longer
# carries a commit (spec 12.3 item 3, shared/tools R4), but the short forms stay:
# the build checks and the records already read them.
if(GEN_INHIBIT_AUTOARM)
    set(GI_ARM_SUFFIX "_auto")
else()
    set(GI_ARM_SUFFIX "_man")
endif()

# THE FAULT INJECTION IS IN THE NAME TOO, and for a sharper reason than the arm
# state. `git_version` over HTTP is the commit, so a rollback-rehearsal build and
# a good build AT THE SAME COMMIT report the same one. Their image hashes differ,
# and 0x7F3 carries the hash's first four bytes (spec 10), but a hash says which
# variant it is only once it is looked up in a record. The only static
# discriminator that survives into the image and reads as a variant is
# esp_app_desc.project_name; the only runtime one is the `FAULT INJECT:` console
# line, which requires a serial capture to be running at the right moment to be
# seen at all.
#
# THIS ONE IS MARKED BY ABSENCE AND THE ARM STATE IS NOT, which contradicts the
# block above unless the difference is stated. Both arm states are legitimate
# things to deploy, so a bare name is ambiguous between two live options; a
# fault-injected image must never ship, so absence means "an ordinary build" and
# is ambiguous between nothing.
#
# Only the name is set here. The switch itself, the define that ota_health.c's
# hook reads, is vtrux/web_ota's since the move (shared/web_ota SPEC.md N10,
# under shared/wican W7's rules): its CMakeLists.txt forwards the same cache
# variable.
if(OTA_HEALTH_FAULT_INJECT)
    set(GI_FAULT_SUFFIX "_flt")
else()
    set(GI_FAULT_SUFFIX "")
endif()
# THE RESTART TEST BUILD IS IN THE NAME TOO (spec 12.4, "no error frames at a
# restart": its crash trigger and record reader are never in a prod build), for
# the fault build's reason: at the same commit it and the normal manual image
# would otherwise share a filename, a project_name and a git_version, and the
# test build's own symbols and strings are the only other thing that tells them
# apart. Marked by absence, like "_flt", and for the same reason. The switch
# is vtrux/restart_guard's (G5, port step 1c); the suffix is this product's.
if(RESTART_GUARD_TEST)
    set(GI_TEST_SUFFIX "_rt")
else()
    set(GI_TEST_SUFFIX "")
endif()
# AND ONE CORE ON THE PRO, by absence too: two cores is the Pro's layout
# (shared/boards B12), and a measurement compares the two images.
if(GI_ONE_CORE)
    set(GI_CORE_SUFFIX "_uni")
else()
    set(GI_CORE_SUFFIX "")
endif()
# AND THE ENGINE MONITOR MODULE: an image that can command a torque other than
# zero must not be taken for one that cannot (spec 1 goal 2).
if(GI_ENGINE_MONITOR)
    set(GI_EM_SUFFIX "_em")
else()
    set(GI_EM_SUFFIX "")
endif()
# With the other zero point of its torque cap (engine monitor spec M6.3) it drives
# the engine harder at the same speed, so its name says that too. By absence: an
# image with no such mark has the default, 2100 rpm.
if(GI_ENGINE_MONITOR AND EM_CAP_ZERO_RPM AND NOT EM_CAP_ZERO_RPM EQUAL 2100)
    set(GI_EM_SUFFIX "_em_z23")
endif()
# AND THE ABORT IN THE ARBITRATION FIELD (spec 12.4; user, 2026-12-30, Q199),
# by absence, for the fault build's reason: its CAN worker turns interrupts off
# for up to 1 ms, so it must not be taken for the image it tests. The switch is
# vtrux/twai_port's (T23), which reads it itself and passes the define on to
# main/, whose status page has the figures; the suffix is this product's.
if(TWAI_PORT_ABORT_IN_ARBITRATION)
    set(GI_ARB_SUFFIX "_arb")
else()
    set(GI_ARB_SUFFIX "")
endif()
set(PRJ_BIN "${PROJECT_PREF}_${HW_PREF}${GI_ARM_SUFFIX}${GI_EM_SUFFIX}${GI_CORE_SUFFIX}${GI_FAULT_SUFFIX}${GI_TEST_SUFFIX}${GI_ARB_SUFFIX}")

#
# esp_app_desc.project_name is a 32-byte field -- 31 characters plus the NUL -- and
# `components/esp_app_format/esp_app_desc.c:70` enforces it with a _Static_assert, so
# an over-long name is a COMPILE error rather than a truncation. That is the right
# failure, but it arrives as an assert about a struct field, which is not where
# anyone would look for it. So check it here, where the name is built, and say what
# to do.
#
# The name holds no commit (spec 12.3 item 3), so nothing in a build's tree
# changes its length: the longest today is "wican-fw_pro" (12) with "_auto",
# "_em", "_uni", "_flt" and "_rt", 31. With "_arb" too it would be 35, and with
# "_z23" the same, mixes that no variant has. The check is kept for a mix that
# takes the name over 31, which should produce this message instead of a static
# assert about a struct field.
#
string(LENGTH "${PRJ_BIN}" PRJ_BIN_LEN)
if(PRJ_BIN_LEN GREATER 31)
    message(FATAL_ERROR
        "project name '${PRJ_BIN}' is ${PRJ_BIN_LEN} characters; "
        "esp_app_desc.project_name holds 31 plus a NUL.\n"
        "  It is PROJECT_PREF, HW_PREF and this build configuration's "
        "GI_ARM_SUFFIX, GI_EM_SUFFIX, GI_CORE_SUFFIX, GI_FAULT_SUFFIX, GI_TEST_SUFFIX "
        "and GI_ARB_SUFFIX "
        "(CMakeLists.txt): "
        "shorten a suffix.\n"
        "  Left unchecked this surfaces as a _Static_assert in "
        "components/esp_app_format/esp_app_desc.c, which does not point here.")
endif()

project("${PRJ_BIN}")
