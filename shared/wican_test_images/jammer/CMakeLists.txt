# jammer: dominant pulses on the WiCAN's CAN port, so a bench can drive
# another node on that segment into bus-off. TEST EQUIPMENT, NOT FOR VEHICLE
# (wican_test_images SPEC W3). An ESP-IDF v5.4.2 project (SPEC W6): main/ is
# its own component; the pulse engine is x2_test_images' jam_pulse, unchanged,
# from the same shared tag (SPEC W11), and so is that jammer's USB console
# file, built by path from main/CMakeLists.txt (the charge-interposer
# reviewer, 2026-12-05).
#
# One source, one build per board (SPEC W1, amended 2026-12-10). The board
# is a CMake option, WJAM_BOARD (shared/tools R20, R31; vtrux_build.json):
#   wican_v3   the WiCAN OBD, ESP32-C3: sdkconfig, sdkconfig.defaults,
#              dependencies.lock, as before the Pro;
#   wican_pro  the WiCAN Pro, ESP32-S3: sdkconfig.wican_pro,
#              sdkconfig.defaults.wican_pro, dependencies.wican_pro.lock.
# Each board's build has its own configuration and its own lock, so each
# lock holds exactly one shared/boards component, the build's board
# (shared/boards SPEC B1, B2), at a shared/main tag, and each configuration
# carries that board's sdkconfig.board values. The board's target comes from
# its configuration; it is checked against the board below.
cmake_minimum_required(VERSION 3.16)

set(WJAM_BOARD "wican_v3" CACHE STRING "the board: wican_v3 (the WiCAN OBD) or wican_pro (the WiCAN Pro)")
if(WJAM_BOARD STREQUAL "wican_v3")
    set(WJAM_TARGET esp32c3)
    set(WJAM_SDKCONFIG sdkconfig)
    set(WJAM_DEFAULTS sdkconfig.defaults)
    set(WJAM_LOCK dependencies.lock)
elseif(WJAM_BOARD STREQUAL "wican_pro")
    set(WJAM_TARGET esp32s3)
    set(WJAM_SDKCONFIG sdkconfig.wican_pro)
    set(WJAM_DEFAULTS sdkconfig.defaults.wican_pro)
    set(WJAM_LOCK dependencies.wican_pro.lock)
else()
    message(FATAL_ERROR "WJAM_BOARD is '${WJAM_BOARD}': not wican_v3 or wican_pro")
endif()

# The board's own configuration, never another board's. A SDKCONFIG given
# on the command line must be the board's file.
set(WJAM_SDKCONFIG_PATH "${CMAKE_CURRENT_LIST_DIR}/${WJAM_SDKCONFIG}")
if(SDKCONFIG)
    get_filename_component(WJAM_GIVEN "${SDKCONFIG}" ABSOLUTE BASE_DIR "${CMAKE_CURRENT_LIST_DIR}")
    if(NOT WJAM_GIVEN STREQUAL WJAM_SDKCONFIG_PATH)
        message(FATAL_ERROR "SDKCONFIG is ${WJAM_GIVEN}, not ${WJAM_BOARD}'s ${WJAM_SDKCONFIG_PATH}")
    endif()
endif()
set(SDKCONFIG "${WJAM_SDKCONFIG_PATH}")
set(SDKCONFIG_DEFAULTS "${CMAKE_CURRENT_LIST_DIR}/${WJAM_DEFAULTS}")
# The board's target, given: ESP-IDF v5.4.2's guess reads the project's
# sdkconfig (the OBD's) before the board's defaults, so it would guess the
# OBD's target while the board's own configuration is not there yet
# (tools/cmake/targets.cmake). ESP-IDF then checks the board's configuration
# and the build folder's cache against it.
set(IDF_TARGET ${WJAM_TARGET})

set(EXTRA_COMPONENT_DIRS
    ${CMAKE_CURRENT_LIST_DIR}/../../x2_test_images/jammer/components/jam_pulse)
include($ENV{IDF_PATH}/tools/cmake/project.cmake)

if(NOT IDF_TARGET STREQUAL WJAM_TARGET)
    message(FATAL_ERROR "target ${IDF_TARGET}: ${WJAM_BOARD} is ${WJAM_TARGET}")
endif()
# The board's lock, relative to the project folder. ESP-IDF v5.4.2 reads
# the build property when it resolves the dependencies, and a variable of
# the same name when it adds them to each component's requirements
# (tools/cmake/build.cmake, component.cmake): both are set.
set(DEPENDENCIES_LOCK "${WJAM_LOCK}")
idf_build_set_property(DEPENDENCIES_LOCK "${WJAM_LOCK}")

# The build variant, a CMake option (shared/tools R20, R31; vtrux_build.json),
# as the X2 jammer's: jam_pulse's two test-only builds, each showing one of
# its stops at the deadline alone, never pinnable (SPEC W13):
#   none    the jammer, both stops
#   a_only  test only: stop (b) moved to deadline + 2 s
#   b_only  test only: no deadline timer
# The project name is the image's name, its .bin's name and its app
# descriptor's project_name. It says NOT_FOR_VEHICLE (SPEC W3), the boot
# banner prints it, and the image tools judge the board and the variant from
# it (SPEC W1; test_image_tools I2). The names must match wican_image.json,
# and differ from every X2 image's. The OBD's are the names they had before
# the Pro; the Pro's say wican_pro.
set(WJAM_TEST_STOP "none" CACHE STRING "test-only stop variant: none, a_only or b_only")
if(WJAM_BOARD STREQUAL "wican_v3")
    set(WJAM_NAME_none wican_jammer_NOT_FOR_VEHICLE)
    set(WJAM_NAME_a_only wican_jam_a_NOT_FOR_VEHICLE)
    set(WJAM_NAME_b_only wican_jam_b_NOT_FOR_VEHICLE)
else()
    set(WJAM_NAME_none wican_pro_jam_NOT_FOR_VEHICLE)
    set(WJAM_NAME_a_only wican_pro_jam_a_NOT_FOR_VEHICLE)
    set(WJAM_NAME_b_only wican_pro_jam_b_NOT_FOR_VEHICLE)
endif()
if(WJAM_TEST_STOP STREQUAL "none")
    set(WJAM_PROJECT_NAME ${WJAM_NAME_none})
elseif(WJAM_TEST_STOP STREQUAL "a_only")
    set(WJAM_PROJECT_NAME ${WJAM_NAME_a_only})
    idf_build_set_property(COMPILE_DEFINITIONS "JAM_TEST_STOP_A_ONLY" APPEND)
elseif(WJAM_TEST_STOP STREQUAL "b_only")
    set(WJAM_PROJECT_NAME ${WJAM_NAME_b_only})
    idf_build_set_property(COMPILE_DEFINITIONS "JAM_TEST_STOP_B_ONLY" APPEND)
else()
    message(FATAL_ERROR "WJAM_TEST_STOP is '${WJAM_TEST_STOP}': not none, a_only or b_only")
endif()
# ESP-IDF cuts project_name at 31 characters without an error
# (esp_app_format/CMakeLists.txt), which would make two variants read alike.
string(LENGTH "${WJAM_PROJECT_NAME}" WJAM_PROJECT_NAME_LEN)
if(WJAM_PROJECT_NAME_LEN GREATER 31)
    message(FATAL_ERROR "project name ${WJAM_PROJECT_NAME} is over 31 characters")
endif()
project(${WJAM_PROJECT_NAME})
