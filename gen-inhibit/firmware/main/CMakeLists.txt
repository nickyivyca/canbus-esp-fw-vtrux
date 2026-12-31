# gen-inhibit's own firmware: app_main, the inhibitor and its hooks into the
# stock code (gi_wican.c, spec 3.3), port 0's setup among them. The stock
# WiCAN code is the component vtrux/wican; its CAN calls are vtrux/can_port's
# on port 0, backed by vtrux/twai_port (spec 3.3, port step 1b; can.c
# retired). Every software restart takes port 0 off the bus first through
# vtrux/restart_guard (spec 3, port step 1c), which sets its own link-time
# wrap. The diag frames are packed by vtrux/diag (shared/diag, stage (b))
# from gi_diag_table.c, generated from gen-inhibit/diag/vtrux-wican-diag.dbc.
# Those, vtrux/debug_logs and the board all come from main's
# idf_component.yml; a managed dependency of main is one of its requirements
# without being listed below.
#
# The decision logic is gen_inhibit_core.c and its layers: gi_signals.c,
# gi_intercept.c, gi_inhibit.c and gi_inhibit_module.c (gen_inhibit_core.h, "THE
# FILES"). On the device, gen_inhibit.c is the shared part's worker, gi_page.c the
# status page and gi_inhibit_dev.c the inhibit's requests (gm_worker.h; spec 3.4).
set(srcs "main.c" "gen_inhibit.c" "gi_page.c" "gen_inhibit_core.c" "gi_signals.c" "gi_intercept.c" "gi_inhibit.c"
         "gi_inhibit_module.c" "gi_inhibit_dev.c"
         "gi_diag_table.c" "gi_sched.c" "gi_wican.c" "gi_err_isr.c")

# ERROR-TIMING MEASUREMENT BUILD (spec 7 trip 6's W; user, 2026-12-10, Q58).
#
#   vtrux_tools.py build errtime      (-DGI_INSTRUMENT_ERRTIME=1)
#
# Records the time and the error code capture of every bus-error interrupt,
# and the time of each driver start and of the first frame received after
# it; read on GET /gi_errtime, never on CAN (gi_errtime_probe.h). The source
# is added to the component only here, so a build without the switch cannot
# link it. Its copy of twai_hal_get_events() takes the place of
# gi_err_isr.c's wrap (below), and the link also wraps twai_start() and
# twai_get_status_info().
#
# Never flash a build configured this way to the truck.
if(GI_INSTRUMENT_ERRTIME)
    list(APPEND srcs "gi_errtime_probe.c")
endif()

# THE BENCH MEASUREMENT BUILD (gen-inhibit reviewer, 2026-12-29), for the
# WiCAN Pro's bench plan.
#
#   vtrux_tools.py build pro_meas, or pro_uni_meas     (-DGI_INSTRUMENT_BENCH=1)
#
# GET /gi_bench: the supply voltage input, each task's core and the TWAI
# interrupt's. POST /gi_bench_erase: one flash sector's erase, measured, while
# armed too (gi_bench_probe.c). The source is in the component only here, so a
# build without the switch cannot link it. The link also wraps
# adc_cali_raw_to_voltage(), to see stock's samples.
#
# Never flash a build configured this way to the truck.
if(GI_INSTRUMENT_BENCH)
    list(APPEND srcs "gi_bench_probe.c")
endif()

# THE ENGINE MONITOR MODULE (spec 1 goal 2; engine-monitor/SPEC.md), only in the
# WiCAN Pro images built with it (firmware/CMakeLists.txt stops any other).
#
#   vtrux_tools.py build pro_engmon                    (-DGI_ENGINE_MONITOR=1)
#
# It can command a torque other than zero, so no other image compiles any of
# it: its sources are in the component only here, and gm_image.h, the image's
# list of modules (spec 3.4), has it only under the same switch.
if(GI_ENGINE_MONITOR)
    list(APPEND srcs "gi_engmon.c" "gi_engmon_dev.c" "gi_engmon_module.c" "gi_engmon_page.c" "gi_engmon_web.c"
                     "gi_engmon_diag.c" "gi_engmon_diag_table.c")
endif()
# hal and soc: the restart step's register reads are twai_port's now (T12),
# and the abort command with them (T8), which E3 confines to its one site;
# they stay listed so this component's graph is as it was.
set(requires   hal soc esp_timer esp_wifi nvs_flash fatfs vfs driver esp-tls esp_adc esp_eth log app_update esp_http_server spiffs freertos mqtt json)

# THE TWO TEST APPS ARE THE SHARED COMPONENTS' (port step 1c), built in by
# their own switches, which those components read themselves:
#
#   idf.py -B build-txabort -DTWAI_PORT_TXABORT_PROBE=1 build       (twai_port T13)
#   idf.py -B build-restart-test -DRESTART_GUARD_TEST=1 build       (restart_guard G5)
#
# The TX-abort probe is spec 5.2 item 9's measurement, for spec 12.4's C3-abort
# row; the restart test is for spec 12.4's "no error frames at a restart" row.
# This component only registers them (gi_wican.c) and calls the restart test's
# pre-install snapshot (gen_inhibit.c), so it takes the same switches as
# defines below. Never flash a build configured either way to the truck: the
# shared build tooling's build-switch check (shared/tools SPEC R20, rows in
# vtrux_checks.json) refuses a release image carrying their symbols.

idf_component_register(
    SRCS "${srcs}"
    REQUIRES "${requires}"
)

# MEASUREMENT-ONLY INSTRUMENT, OFF UNLESS ASKED FOR EXPLICITLY.
#
#   idf.py -B build-rxq -DGI_INSTRUMENT_RXQ=1 build
#
# Enables the RX-backlog instrument in gen_inhibit.c, which measures the one
# quantity neither device timing instrument can see: how many frames were waiting
# in the driver's queue when the worker dequeued one. Build it into a SEPARATE
# directory -- ESP-IDF names the image from the commit, so an instrument build
# and a shipping build of the same commit produce the same filename, and this
# project has already been caught once by a mislabelled image.
#
# Never flash a build configured this way to the truck.
if(GI_INSTRUMENT_RXQ)
    target_compile_definitions(${COMPONENT_LIB} PRIVATE GI_INSTRUMENT_RXQ=1)
    message(STATUS "gen_inhibit: RX backlog instrument ENABLED (measurement build)")
endif()

if(RESTART_GUARD_TEST)
    target_compile_definitions(${COMPONENT_LIB} PRIVATE RESTART_GUARD_TEST=1)
    message(STATUS "gen_inhibit: RESTART TEST build -- /gi_quiesce and its "
                   "crash trigger are registered")
endif()

if(TWAI_PORT_TXABORT_PROBE)
    target_compile_definitions(${COMPONENT_LIB} PRIVATE TWAI_PORT_TXABORT_PROBE=1)
    message(STATUS "gen_inhibit: TX ABORT probe registered (measurement build) "
                   "-- it writes the TWAI abort command register directly")
endif()

# ABORT-WINDOW MEASUREMENT BUILD.
#
#   idf.py -B build-abortwin -DGI_INSTRUMENT_ABORTWIN=1 build
#
# Counts how often gs_command_received() is entered with `held && aborting`,
# and how often the controller had ALSO freed the frame by then -- the window
# the pre-fix note_left_controller() defect needed. Read-only: it makes no
# scheduling decision. Unlike the TXABORT probe it adds no source file and
# touches no private header, so the guard lives inside gi_sched.c; what it adds
# is one twai_get_status_info() read inside an already-rare state.
#
# Never flash a build configured this way to the truck. E3 refuses it.
if(GI_INSTRUMENT_ABORTWIN)
    target_compile_definitions(${COMPONENT_LIB} PRIVATE GI_INSTRUMENT_ABORTWIN=1)
    message(STATUS "gen_inhibit: ABORT WINDOW counters ENABLED (measurement build)")
endif()

# SPEC 7 TRIP 6'S ERROR EVENTS, in every build (user, 2026-12-10, Q58, Q61
# and Q64). twai.c's call to twai_hal_get_events() is in another object file
# from the definition, so --wrap redirects it to gi_err_isr.c, which calls the
# real function and hands each interrupt's events and time to the trip's
# grouping; in the errtime builds, to the probe's copy instead. The `-u`
# pulls the wrap's object out of this component's archive: nothing else in
# gi_err_isr.c is called, and the linker reads the archive before the driver
# asks for the symbol.
target_link_libraries(${COMPONENT_LIB} INTERFACE
    "-Wl,--wrap=twai_hal_get_events" "-u __wrap_twai_hal_get_events")

# The error-timing probe, above. twai_port.c's calls to twai_start() and
# twai_get_status_info() are in another object file from the definition, so
# --wrap redirects them to gi_errtime_probe.c, which calls the real one
# first. Its twai_hal_get_events() wrapper does not call the real function:
# it is a pinned copy of it (gi_errtime_probe.c says why).
if(GI_INSTRUMENT_ERRTIME)
    target_compile_definitions(${COMPONENT_LIB} PRIVATE GI_INSTRUMENT_ERRTIME=1)
    target_link_libraries(${COMPONENT_LIB} INTERFACE
        "-Wl,--wrap=twai_start" "-Wl,--wrap=twai_get_status_info")
    message(STATUS "gen_inhibit: ERROR TIMING probe ENABLED (measurement build) -- "
                   "twai_hal_get_events(), twai_start() and "
                   "twai_get_status_info() are wrapped and /gi_errtime is "
                   "registered")
endif()

if(GI_INSTRUMENT_BENCH)
    target_compile_definitions(${COMPONENT_LIB} PRIVATE GI_INSTRUMENT_BENCH=1)
    target_link_libraries(${COMPONENT_LIB} INTERFACE
        "-Wl,--wrap=adc_cali_raw_to_voltage")
    message(STATUS "gen_inhibit: BENCH measurement build -- /gi_bench and "
                   "/gi_bench_erase are registered")
endif()

# FORCE-INHIBIT TEST BUILD (spec 6.5; user, 2026-12-13, Q87 to Q91).
#
#   vtrux_tools.py build forceinh     (-DGI_FORCE_INHIBIT=1)
#
# POST /gen_inhibit_force?on=1|0 (gi_wican.c), applied by the worker through
# the mode change's slot; while on, shift_lever_pos 4 does not latch the 6.1
# release (gi_inhibit.c); the page carries force_inhibit. Off at boot
# and at every key-on. Armed by hand: the variant sets no auto-arm. Every
# other build defines GI_FORCE_INHIBIT 0 (gi_types.h), and its code
# is compiled out there, so the prod image's code hash does not change.
if(GI_FORCE_INHIBIT)
    target_compile_definitions(${COMPONENT_LIB} PRIVATE GI_FORCE_INHIBIT=1)
    message(STATUS "gen_inhibit: FORCE-INHIBIT build (spec 6.5) -- "
                   "/gen_inhibit_force is registered; M mode does not release "
                   "while it is on")
endif()

# The engine monitor module, above. Every other build defines
# GI_ENGINE_MONITOR 0 (gi_types.h), and its code is compiled out there.
if(GI_ENGINE_MONITOR)
    target_compile_definitions(${COMPONENT_LIB} PRIVATE GI_ENGINE_MONITOR=1)
    if(EM_CAP_ZERO_RPM)
        target_compile_definitions(${COMPONENT_LIB} PRIVATE EM_CAP_ZERO_RPM=${EM_CAP_ZERO_RPM})
    endif()
    message(STATUS "gen_inhibit: with the ENGINE MONITOR module -- "
                   "/engine_monitor_arm and /engine_monitor_disarm are registered")
endif()

# AUTO-ARM BUILD, for spec 12.4's auto-arm row.
#
#   idf.py -B build-autoarm -DGEN_INHIBIT_AUTOARM=GEN_INHIBIT_INHIBIT build
#
# A plain `idf.py -D` sets a CMake cache variable, not a preprocessor macro,
# which is why gen_inhibit.c's own comment says the override has to come through
# target_compile_definitions. The value is an enum name from gen_inhibit.h and is
# compared at run time, not by the preprocessor, so the name works directly.
#
# This is the DEPLOYED configuration (relay power -> boot -> inhibiting, no human
# in the loop), not a measurement hack -- but it is not the current default, so it
# gets its own build directory for the same reason build-rxq does: two
# configurations of one commit produce the same image filename.
if(GEN_INHIBIT_AUTOARM)
    target_compile_definitions(${COMPONENT_LIB} PRIVATE
        GEN_INHIBIT_AUTOARM_MODE=${GEN_INHIBIT_AUTOARM})
    message(STATUS "gen_inhibit: AUTO-ARM build, mode ${GEN_INHIBIT_AUTOARM}")
endif()
