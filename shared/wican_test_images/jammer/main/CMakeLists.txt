# The WiCAN jammer's own component. TEST EQUIPMENT, NOT FOR VEHICLE
# (wican_test_images SPEC W3). No TWAI driver: the TWAI controller is never
# started in this image (SPEC W12); the image tools check the ELF for it. No
# file system and no NVS (SPEC W10).
#
# console_usj.c is the X2 jammer's, from the same shared tag, unchanged and
# built by path (the charge-interposer reviewer, 2026-12-05). A change to it
# goes to x2_test_images, to its owner. Its folder is a private include
# folder, for console_usj.h only.
set(X2_JAMMER_MAIN ${CMAKE_CURRENT_LIST_DIR}/../../../x2_test_images/jammer/main)
idf_component_register(
    SRCS "wican_jammer.c" "${X2_JAMMER_MAIN}/console_usj.c"
    INCLUDE_DIRS "."
    PRIV_INCLUDE_DIRS "${X2_JAMMER_MAIN}"
    PRIV_REQUIRES jam_pulse esp_driver_gpio esp_driver_usb_serial_jtag
                  esp_app_format esp_timer)
