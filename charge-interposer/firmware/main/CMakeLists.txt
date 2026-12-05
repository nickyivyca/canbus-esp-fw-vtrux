# main: the interposer's own code (port plan layers 3 and 4), built as one of
# five variants (spec 8.2), the s3probe test image or the looptime
# measurement image, chosen by the top CMakeLists.txt's INTP_VARIANT.
#
# Each variant has exactly one *_main.cpp: two would each define setup() and
# loop(), and the link fails. The bridge's four images, bridge, witness,
# truck and looptime, are the same sources, differing only by one switch
# each.
#
# EVERY VARIANT has app_task.cpp, the entry point (app_main) that runs the
# variant's setup() and loop() in a task of their own, and board_io.cpp,
# time and the USB console through ESP-IDF (spec 9, "The interposer builds
# on ESP-IDF v5.4.2 with no Arduino component").
#
# THE VEHICLE PORT is the shared vtrux/twai_port behind vtrux/can_port (spec
# 2.4, port step 2b), both dependencies of main (idf_component.yml):
# vehicle_port.cpp sets it up and registers it, and port_view.cpp is how the
# bridge reaches a port through can_port by its index. THE CHARGER PORT is
# the shared vtrux/mcp2515_port behind vtrux/can_port (spec 2.4, port stage
# (b)), a dependency of main: charger_port.h sets it up and registers it.
#
# EVERY VARIANT reads the partition table in ESP-IDF's core startup stage,
# boot_partitions.c (spec 9, the X2 settings, core dumps; user, 2026-11-18).
# Nothing references it, so the -u below keeps it in the link.
#
# THE STATUS FRAMES (spec 8.2, schema 5; user, 2026-11-23) are packed by
# vtrux/diag (shared/diag, idf_component.yml) from intp_diag_table.c, the
# table its generator makes from diag/vtrux-interposer-diag.dbc
# (charge-interposer/diag_table.py writes and checks it). Only the bridge's
# four images send them.
set(vehicle vehicle_port.cpp port_view.cpp)
set(ports ${vehicle})
set(common boot_partitions.c app_task.cpp board_io.cpp)
if(INTP_VARIANT STREQUAL "bridge" OR INTP_VARIANT STREQUAL "witness"
   OR INTP_VARIANT STREQUAL "truck" OR INTP_VARIANT STREQUAL "looptime")
    set(srcs main.cpp machine.cpp intp_diag_table.c ${ports} ${common})
elseif(INTP_VARIANT STREQUAL "selftest")
    set(srcs selftest_main.cpp ${ports} ${common})
elseif(INTP_VARIANT STREQUAL "diag")
    set(srcs diag_main.cpp ${ports} ${common})
elseif(INTP_VARIANT STREQUAL "s3probe")
    # The T19 measurement image (s3probe_main.cpp): shared/twai_port's T19
    # app on board port 0, and nothing of the bridge.
    set(srcs s3probe_main.cpp ${common})
endif()

idf_component_register(SRCS ${srcs}
                       INCLUDE_DIRS ".")

target_link_libraries(${COMPONENT_LIB} INTERFACE
    "-u intp_boot_partitions_include")

target_compile_options(${COMPONENT_LIB} PRIVATE -Wall -Wextra)

# The two switches a variant sets (shared/tools R20; the tester's table):
# witness: the completion-order witness's dump, a bench image that keeps
# serial (the witness itself is shared/mcp2515_port's, switched on by the
# top CMakeLists.txt);
# truck: the flight image, with this firmware's serial output compiled out
# (spec 8.3);
# looptime: the bridge loop's pass times on serial (main.cpp, loop_time.h;
# spec 2.3's watchdog time T), a bench image that keeps serial.
if(INTP_VARIANT STREQUAL "witness")
    target_compile_definitions(${COMPONENT_LIB} PRIVATE INTP_ORDER_WITNESS=1)
elseif(INTP_VARIANT STREQUAL "truck")
    target_compile_definitions(${COMPONENT_LIB} PRIVATE INTP_NO_SERIAL=1)
elseif(INTP_VARIANT STREQUAL "looptime")
    target_compile_definitions(${COMPONENT_LIB} PRIVATE INTP_LOOP_TIME=1)
endif()
