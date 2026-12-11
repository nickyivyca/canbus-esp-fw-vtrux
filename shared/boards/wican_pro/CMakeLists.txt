# wican_pro: MeatPi WiCAN Pro (shared/boards/SPEC.md section 4).
# board.h's own includes (esp_err.h, hal/gpio_types.h, hal/spi_types.h) are
# public; board.c's GPIO driver, attributes and registers are not.
# WHOLE_ARCHIVE: board.c's start-up constructor (GPIO10 low, section 4) is
# linked into every image that takes this component, whatever it calls.
idf_component_register(SRCS "board.c"
                       INCLUDE_DIRS "include"
                       REQUIRES esp_common hal
                       PRIV_REQUIRES esp_driver_gpio soc
                       WHOLE_ARCHIVE)
