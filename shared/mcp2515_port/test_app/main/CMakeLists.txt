# The image's board target and the conformance sequence (README.md).
idf_component_register(
    SRCS "test_app_main.c" "conformance.c"
    INCLUDE_DIRS "."
    REQUIRES esp_driver_spi esp_driver_gpio esp_driver_usb_serial_jtag
             esp_timer esp_app_format vfs x2)
