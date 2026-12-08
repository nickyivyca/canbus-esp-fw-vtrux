# jammer: dominant pulses on the WiCAN's CAN port, so a bench can drive
# another node on that segment into bus-off. TEST EQUIPMENT, NOT FOR VEHICLE
# (wican_test_images SPEC W3). An ESP-IDF v5.4.2 project (SPEC W6): main/ is
# its own component; the pulse engine is x2_test_images' jam_pulse, unchanged,
# from the same shared tag (SPEC W11), and so is that jammer's USB console
# file, built by path from main/CMakeLists.txt (the charge-interposer
# reviewer, 2026-12-05). The board is the dependency vtrux/wican_v3 at a
# shared/main tag (shared/boards SPEC B1, B2), whose sdkconfig.board values
# the committed sdkconfig carries.
cmake_minimum_required(VERSION 3.16)
set(EXTRA_COMPONENT_DIRS
    ${CMAKE_CURRENT_LIST_DIR}/../../x2_test_images/jammer/components/jam_pulse)
include($ENV{IDF_PATH}/tools/cmake/project.cmake)

# The build variant, a CMake option (shared/tools R20, R31; vtrux_build.json),
# as the X2 jammer's: jam_pulse's two test-only builds, each showing one of
# its stops at the deadline alone, never pinnable (SPEC W13):
#   none    the jammer, both stops
#   a_only  test only: stop (b) moved to deadline + 2 s
#   b_only  test only: no deadline timer
# The project name is the image's name, its .bin's name and its app
# descriptor's project_name. It says NOT_FOR_VEHICLE (SPEC W3), the boot
# banner prints it, and the image tools judge the variant from it. The names
# must match wican_image.json, and differ from every X2 image's.
set(WJAM_TEST_STOP "none" CACHE STRING "test-only stop variant: none, a_only or b_only")
if(WJAM_TEST_STOP STREQUAL "none")
    set(WJAM_PROJECT_NAME wican_jammer_NOT_FOR_VEHICLE)
elseif(WJAM_TEST_STOP STREQUAL "a_only")
    set(WJAM_PROJECT_NAME wican_jam_a_NOT_FOR_VEHICLE)
    idf_build_set_property(COMPILE_DEFINITIONS "JAM_TEST_STOP_A_ONLY" APPEND)
elseif(WJAM_TEST_STOP STREQUAL "b_only")
    set(WJAM_PROJECT_NAME wican_jam_b_NOT_FOR_VEHICLE)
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
