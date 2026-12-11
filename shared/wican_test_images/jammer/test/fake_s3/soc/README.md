# fake_s3/soc/ -- TEST EQUIPMENT, NOT FOR VEHICLE

`soc.h` and `gpio_reg.h`: the host fakes of the two ESP-IDF headers the
wican_pro board layer includes for its standby register write; both
include `../fake_s3.h`.
