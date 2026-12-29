/*
 * What this component takes from the project's board (SPEC.md W9, W20 to W22;
 * shared/boards B5, B12). Private to the component.
 *
 * W20: every task that the component starts is pinned to BOARD_CORE_NET, with
 * xTaskCreatePinnedToCore(). On a chip with one core this changes nothing.
 *
 * W22: the LEDs. The stock files set an LED through wican_led(), never by its
 * pin. On a board that has the WiCAN OBD's three LEDs it is board_led(), which
 * sets the pin up on its first use; on one that has none it does nothing.
 * `level` is the pin's level, as the stock code gives it: the connected and
 * active LEDs are lit at 0.
 */
#ifndef WICAN_BOARD_H
#define WICAN_BOARD_H

#include <stdint.h>
#include "board.h"

#if !defined(BOARD_CORE_NET) || !defined(BOARD_HAS_WICAN_LEDS) || !defined(BOARD_FS_FAT)
#error "the board's board.h must define BOARD_CORE_NET, BOARD_HAS_WICAN_LEDS and BOARD_FS_FAT (shared/boards B5, B12)"
#endif

#if BOARD_HAS_WICAN_LEDS
#define WICAN_LED_CONNECTED     BOARD_LED_CONNECTED
#define WICAN_LED_ACTIVE        BOARD_LED_ACTIVE
#define WICAN_LED_POWER         BOARD_LED_POWER
#else
#define WICAN_LED_CONNECTED     0
#define WICAN_LED_ACTIVE        1
#define WICAN_LED_POWER         2
#endif

/* Set one of the three LEDs above. */
static inline void wican_led(uint8_t led, uint32_t level)
{
#if BOARD_HAS_WICAN_LEDS
    (void)board_led((board_led_t)led, level != 0);
#else
    (void)led;
    (void)level;
#endif
}

#endif
