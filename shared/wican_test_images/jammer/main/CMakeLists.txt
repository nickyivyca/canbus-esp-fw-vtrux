# The WiCAN jammer's own component. TEST EQUIPMENT, NOT FOR VEHICLE
# (wican_test_images SPEC W3). No TWAI driver: the TWAI controller is never
# started in this image (SPEC W12); the image tools check the ELF for it. No
# file system and no NVS (SPEC W10).
#
# One source, one build per board (SPEC W1). The board's own files are
# chosen by the build's target, which is the board's (the top
# CMakeLists.txt checks the two agree): ESP-IDF also reads this file in a
# script of its own, before the project's options are known, and
# IDF_TARGET is known there.
#  - esp32c3, the WiCAN OBD: wjam_board_wican_v3.c, and the X2 jammer's
#    console_usj.c, from the same shared tag, unchanged and built by path
#    (the charge-interposer reviewer, 2026-12-05). A change to it goes to
#    x2_test_images, to its owner;
#  - esp32s3, the WiCAN Pro: wjam_board_wican_pro.c and console_uart.c,
#    UART0 through the CH342F (SPEC W12).
# The X2 jammer's main/ folder is a private include folder on both, for
# console_usj.h only.
set(X2_JAMMER_MAIN ${CMAKE_CURRENT_LIST_DIR}/../../../x2_test_images/jammer/main)
if(IDF_TARGET STREQUAL "esp32c3")
    set(WJAM_BOARD_SRCS "wjam_board_wican_v3.c" "${X2_JAMMER_MAIN}/console_usj.c")
    set(WJAM_CONSOLE_REQ esp_driver_usb_serial_jtag)
elseif(IDF_TARGET STREQUAL "esp32s3")
    set(WJAM_BOARD_SRCS "wjam_board_wican_pro.c" "console_uart.c")
    set(WJAM_CONSOLE_REQ esp_driver_uart)
else()
    message(FATAL_ERROR "target ${IDF_TARGET}: the jammer builds for esp32c3 (wican_v3) or esp32s3 (wican_pro) only")
endif()
idf_component_register(
    SRCS "wican_jammer.c" ${WJAM_BOARD_SRCS}
    INCLUDE_DIRS "."
    PRIV_INCLUDE_DIRS "${X2_JAMMER_MAIN}"
    PRIV_REQUIRES jam_pulse esp_driver_gpio ${WJAM_CONSOLE_REQ}
                  esp_app_format esp_timer)
