# fake_s3/driver/ -- TEST EQUIPMENT, NOT FOR VEHICLE

`gpio.h` and `uart.h`: the host fakes of `<driver/gpio.h>` and
`<driver/uart.h>`, the X2 fakes' `fake_idf.h` plus `../fake_s3.h`
(`gpio_reset_pin()`, the UART driver's calls).
