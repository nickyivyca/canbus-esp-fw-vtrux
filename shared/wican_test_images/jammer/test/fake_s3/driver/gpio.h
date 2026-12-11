/* Host fake of <driver/gpio.h> for the WiCAN Pro jammer's test: the X2
 * jammer's fakes (fake_idf.h), plus gpio_reset_pin(), which the wican_pro
 * board layer calls. Found before the X2 fake's own driver/gpio.h. NOT FOR
 * VEHICLE. */
#ifndef FAKE_S3_DRIVER_GPIO_H
#define FAKE_S3_DRIVER_GPIO_H
#include "fake_idf.h"
#include "fake_s3.h"
#endif
