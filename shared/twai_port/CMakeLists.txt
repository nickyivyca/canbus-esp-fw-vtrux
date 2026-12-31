# vtrux/twai_port: the driver for the chip's built-in CAN controller (TWAI),
# behind vtrux/can_port (SPEC.md T1). A project takes it with vtrux/can_port
# and its board at the same shared/main tag, and lists all three itself, as
# it lists vtrux/debug_logs beside vtrux/wican.
#
# T8, T12 AND T14, THE REGISTER FILE: one per chip, naming the ESP-IDF version
# it was checked against. The C3's T8 and T12 are measured; its T14 is not.
# The S3's T8, T12 and T14 are measured (T19) and supported in every build.
# Any other chip builds the unsupported file.
if(IDF_TARGET STREQUAL "esp32c3")
    set(twai_port_ll "twai_port_ll_esp32c3.c")
elseif(IDF_TARGET STREQUAL "esp32s3")
    set(twai_port_ll "twai_port_ll_esp32s3.c")
else()
    set(twai_port_ll "twai_port_ll_unsupported.c")
endif()

set(twai_port_srcs "twai_port.c" "${twai_port_ll}")
set(twai_port_includes "include")
# The probe's components (esp_http_server, esp_timer and esp_app_format, and
# for the T19 app esp_system and esp_hw_support) are listed in every build,
# not only under the switches below. ESP-IDF reads each component's
# requirements in an early pass, a separate `cmake -P` that is given no -D
# cache variables (IDF v5.4.1 tools/cmake/component.cmake,
# __component_get_requirements), so a switch there changes nothing. It is
# only a library edge: the port itself calls only esp_timer (the switch's
# abort wait, T17), and the switches still decide whether the probe's
# sources are compiled.
set(twai_port_priv_requires log soc esp_rom
                            esp_http_server esp_timer esp_app_format
                            esp_system esp_hw_support)

# T13, THE TRANSMIT-ABORT PROBE: a measurement, never in a release image
# (shared/tools R20).
#
#   idf.py -B build-txabort -DTWAI_PORT_TXABORT_PROBE=1 build
#
# The source is added to the component only here, rather than compiled always
# and guarded inside with #if: a source that is not in the build cannot be
# linked by accident. It writes the abort command register directly, so a
# release image carrying it is refused by the build-switch check (rows in
# vtrux_checks.json). The project registers it from its URI hook (W8),
# passing its check of whether it owns the bus.
#
# Its no-acknowledge modes, m1-m3, read the controller through a register
# file of their own, one per chip and chosen as T8's is: the C3's and the
# S3's (T19) exist, and any other chip builds the unsupported one, where
# m1-m3 answer "not supported". It is not in T8's file because that file is
# in release images and its abort is the abort-if-awaiting only.
if(TWAI_PORT_TXABORT_PROBE)
    if(IDF_TARGET STREQUAL "esp32c3")
        set(twai_port_probe_ll "test_app/twai_port_probe_ll_esp32c3.c")
    elseif(IDF_TARGET STREQUAL "esp32s3")
        set(twai_port_probe_ll "test_app/twai_port_probe_ll_esp32s3.c")
    else()
        set(twai_port_probe_ll "test_app/twai_port_probe_ll_unsupported.c")
    endif()
    list(APPEND twai_port_srcs "test_app/twai_port_txabort_probe.c"
                               "test_app/twai_port_txabort_http.c"
                               "test_app/twai_port_unacked.c"
                               "test_app/twai_port_unacked_esp.c"
                               "${twai_port_probe_ll}")
    list(APPEND twai_port_includes "test_app/include")
endif()

# T19, THE S3 APP: the X2's serial commands over the probe, the kept-driver
# switch, reset mode and the restart stop (test_app/README.md). Only with
# both switches, on the S3: never in a release image (shared/tools R20).
#
#   idf.py -B build-s3probe -DTWAI_PORT_TXABORT_PROBE=1 -DTWAI_PORT_S3_PROBE=1 build
if(TWAI_PORT_TXABORT_PROBE AND TWAI_PORT_S3_PROBE AND IDF_TARGET STREQUAL "esp32s3")
    list(APPEND twai_port_srcs "test_app/twai_port_t19.c"
                               "test_app/twai_port_t19_parse.c"
                               "test_app/twai_port_t19_ll_esp32s3.c")
endif()

# hal: twai_ll.h for the C3's register file, and the TWAI types the public
# header's driver/twai.h brings in. soc and esp_rom: T12's clock and reset
# bits and its 2 us wait.
idf_component_register(SRCS ${twai_port_srcs}
                       INCLUDE_DIRS ${twai_port_includes}
                       REQUIRES can_port driver hal freertos esp_common
                       PRIV_REQUIRES ${twai_port_priv_requires})

if(TWAI_PORT_TXABORT_PROBE)
    message(STATUS "vtrux/twai_port: TX ABORT probe ENABLED (measurement build) "
                   "-- writes the TWAI abort command register directly")
endif()

# TWAI_PORT_HOST_SWITCH IS FOR HOST BUILDS ON THE T10 FAKE ONLY
# (twai_port_ll.h): no image may carry it.
if(TWAI_PORT_HOST_SWITCH)
    message(FATAL_ERROR "vtrux/twai_port: TWAI_PORT_HOST_SWITCH is for host "
                        "builds on the T10 fake only; an ESP-IDF build must not set it")
endif()

# T19, THE S3 MEASUREMENT BUILD: never in a release image (shared/tools R20).
#
#   idf.py -B build-s3probe -DTWAI_PORT_S3_PROBE=1 build
#
# It adds T19's stall record and its R20 mark to the S3 register file, and
# the T19 app with TWAI_PORT_TXABORT_PROBE. Until T19's measurement passed it
# was also the only build where the S3 file reported itself supported. The
# build-switch check refuses a release image with it (the tester's row in
# vtrux_checks.json).
if(TWAI_PORT_S3_PROBE)
    target_compile_definitions(${COMPONENT_LIB} PRIVATE TWAI_PORT_S3_PROBE=1)
    message(STATUS "vtrux/twai_port: S3 PROBE ENABLED (measurement build) "
                   "-- the S3 register file keeps the T19 stall record")
endif()

# T20, THE FORCED FALLBACK, A MEASUREMENT: never in a release image
# (shared/tools R20).
#
#   idf.py -B build-looptime -DTWAI_PORT_FORCE_FALLBACK=1 build
#
# twai_port.c's kept-driver switch takes armings from
# twai_port_force_fallback(n): an armed switch's wait runs to its bound and
# the real fallback follows (include/twai_port.h). PUBLIC, so the project's
# code sees the declarations; it adds the mark
# twai_port_force_fallback_build, which the build-switch check can refuse.
if(TWAI_PORT_FORCE_FALLBACK)
    target_compile_definitions(${COMPONENT_LIB} PUBLIC TWAI_PORT_FORCE_FALLBACK=1)
    message(STATUS "vtrux/twai_port: FORCED FALLBACK ENABLED (measurement build) "
                   "-- armed switches to listen-only fall back to a teardown")
endif()

# T23, AN ABORT IN THE ARBITRATION FIELD, A MEASUREMENT: never in a release
# image (shared/tools R20).
#
#   idf.py -B build-abortarb -DTWAI_PORT_ABORT_IN_ARBITRATION=1 build
#
# The first twai_port_abort_if_awaiting() for each frame waits for TS = 1
# before its command (twai_port_ll_arb.h). PUBLIC, so the project's code sees
# the counts' declaration (include/twai_port.h). It adds the mark
# twai_port_abort_arb_build, which the build-switch check can refuse. Only
# the C3 and the S3 have T8: twai_port_ll_unsupported.c stops the compile for
# any other chip.
if(TWAI_PORT_ABORT_IN_ARBITRATION)
    target_compile_definitions(${COMPONENT_LIB} PUBLIC TWAI_PORT_ABORT_IN_ARBITRATION=1)
    message(STATUS "vtrux/twai_port: ABORT IN ARBITRATION ENABLED (measurement build) "
                   "-- each frame's first abort waits for TS = 1, interrupts off")
endif()

# THE BOARD IS THE PROJECT'S (shared/boards B2, B5): the port takes its pins
# and standby line from the board's CAN port the project names, through
# board.h. As vtrux/wican does (its W9), it builds against the one component
# of the build that has include/board_pins.h. None, or more than one, stops
# the configure.
idf_build_get_property(twai_port_build_components BUILD_COMPONENTS)
set(twai_port_boards "")
foreach(c IN LISTS twai_port_build_components)
    idf_component_get_property(c_dir ${c} COMPONENT_DIR)
    if(EXISTS "${c_dir}/include/board_pins.h")
        list(APPEND twai_port_boards ${c})
    endif()
endforeach()
list(LENGTH twai_port_boards twai_port_board_count)
if(NOT twai_port_board_count EQUAL 1)
    message(FATAL_ERROR
        "vtrux/twai_port: the build has ${twai_port_board_count} board components "
        "(components with include/board_pins.h: '${twai_port_boards}'); it needs "
        "exactly one, the project's shared/boards dependency.")
endif()
idf_component_get_property(twai_port_board_lib ${twai_port_boards} COMPONENT_LIB)
target_link_libraries(${COMPONENT_LIB} PRIVATE ${twai_port_board_lib})
message(STATUS "vtrux/twai_port: register file ${twai_port_ll}, board ${twai_port_boards}")
