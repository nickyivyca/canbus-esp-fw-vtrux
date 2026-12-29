# vtrux/wican: the stock WiCAN code as one component (SPEC.md W1). A project
# takes it at a pinned tag through the Component Manager, with vtrux/can_port,
# whose stock calls on port 0 are the CAN functions this component's files
# call (W3), and supplies app_main (W4). The HTTP server's start, the OTA
# upload, the reboot endpoint, Wi-Fi bring-up and the health gate are
# vtrux/web_ota's since 2026-12-04 (W1; shared/web_ota N1), which the project
# takes at the same tag and this component requires.
set(srcs "wican.c" "comm_server.c" "config_server.c" "slcan.c" "wc_uart.c" "elm327.c" "mqtt.c" "sleep_mode.c" "autopid.c" "expression_parser.c" "wc_mdns.c" "wc_timer.c" "dev_status.c" "hw_config.c")
# Not built, as in stock: ftp.c, gvret.c, realdash.c, led.c and
# homepage_full.html (W1).
set(requires   hal soc esp_timer esp_wifi nvs_flash fatfs vfs driver esp-tls esp_adc esp_eth log app_update esp_http_server spiffs freertos mqtt json debug_logs can_port web_ota)

# THE SWITCHES (W6, W7) are CMake options of this component, on by default, as
# upstream. A project sets one off in its top-level CMakeLists.txt, before
# project(), as a cache variable, e.g.
#
#   set(WICAN_SLCAN_COMMANDS OFF CACHE BOOL "...")
#
# so `idf.py -D<switch>=ON` still overrides it.
#
# WICAN_SLCAN_COMMANDS (W6): off, no call to the SLCAN command parser is
# compiled, on any channel: wican.c's send task refuses each inbound buffer
# that would have reached it, counts it through the bus owner's
# command_refused() and logs at most once in 5 s. Receive-only monitoring is
# not affected.
#
# The four feature switches (W7). Four protocols of the stock firmware change
# bus state on their own: RealDash, ELM327 (its boot enable, ATSP and the
# receive flush), AutoPID (through ELM327's ATSP) and MQTT (its boot enable and
# the can_enable() before a transmit). Off takes the feature's source out of
# the component and its call sites in wican.c, mqtt.c and config_server.c,
# which are under #if on the same switch, out of the build. realdash.c is not
# in the stock build at all; RealDash's code here is its boot branch in
# wican.c. AutoPID calls elm327_process_cmd() and mqtt_publish() directly, so
# it needs both; wican_features.h stops a build that asks for it without them.
#
# WICAN_FEATURE_STATION (W19): on, as upstream, the stored wifi_mode
# "APStation" also brings up the station. Off, wican_wifi_start() asks
# vtrux/web_ota for the access point only, whatever wifi_mode says, and the
# station is never enabled. No source file leaves the build for it.
if(NOT DEFINED WICAN_SLCAN_COMMANDS)
    set(WICAN_SLCAN_COMMANDS ON)
endif()
if(NOT DEFINED WICAN_FEATURE_MQTT)
    set(WICAN_FEATURE_MQTT ON)
endif()
if(NOT DEFINED WICAN_FEATURE_ELM327)
    set(WICAN_FEATURE_ELM327 ON)
endif()
if(NOT DEFINED WICAN_FEATURE_AUTOPID)
    set(WICAN_FEATURE_AUTOPID ON)
endif()
if(NOT DEFINED WICAN_FEATURE_REALDASH)
    set(WICAN_FEATURE_REALDASH ON)
endif()
if(NOT DEFINED WICAN_FEATURE_STATION)
    set(WICAN_FEATURE_STATION ON)
endif()
if(NOT WICAN_FEATURE_MQTT)
    list(REMOVE_ITEM srcs "mqtt.c")
endif()
if(NOT WICAN_FEATURE_ELM327)
    list(REMOVE_ITEM srcs "elm327.c")
endif()
if(NOT WICAN_FEATURE_AUTOPID)
    list(REMOVE_ITEM srcs "autopid.c")
endif()

# THE CAN FUNCTIONS ARE vtrux/can_port's (W3, port step 1b): can.h is its
# header, and its stock calls run on port 0's backend, which the project
# registers. Until 1b the project's main component defined them, and this
# component had PRIV_REQUIRES main to link them.
idf_component_register(
    SRCS "${srcs}"
    INCLUDE_DIRS "."
    REQUIRES "${requires}"
    EMBED_FILES "homepage.html"
)

# THE BOARD IS THE PROJECT'S (W9; shared/boards B2, B6). This component names
# no board: it builds against the project's one board dependency, the one
# component of the build that has include/board_pins.h, for board.h
# and board_hw_name(); its pins are not used here (W10, W22). None, or more
# than one, stops the configure.
idf_build_get_property(wican_build_components BUILD_COMPONENTS)
set(wican_boards "")
foreach(c IN LISTS wican_build_components)
    idf_component_get_property(c_dir ${c} COMPONENT_DIR)
    if(EXISTS "${c_dir}/include/board_pins.h")
        list(APPEND wican_boards ${c})
    endif()
endforeach()
list(LENGTH wican_boards wican_board_count)
if(NOT wican_board_count EQUAL 1)
    message(FATAL_ERROR
        "vtrux/wican: the build has ${wican_board_count} board components "
        "(components with include/board_pins.h: '${wican_boards}'); it needs "
        "exactly one, the project's shared/boards dependency (SPEC.md W9).")
endif()
idf_component_get_property(wican_board_lib ${wican_boards} COMPONENT_LIB)
target_link_libraries(${COMPONENT_LIB} PUBLIC ${wican_board_lib})

# The switches reach the C code as 1 or 0, never undefined: wican_features.h
# refuses to compile without them, so an #if cannot read a missing definition
# as off.
foreach(sw WICAN_SLCAN_COMMANDS WICAN_FEATURE_MQTT WICAN_FEATURE_ELM327
           WICAN_FEATURE_AUTOPID WICAN_FEATURE_REALDASH WICAN_FEATURE_STATION)
    if(${sw})
        target_compile_definitions(${COMPONENT_LIB} PRIVATE ${sw}=1)
    else()
        target_compile_definitions(${COMPONENT_LIB} PRIVATE ${sw}=0)
    endif()
endforeach()
message(STATUS "vtrux/wican: SLCAN_COMMANDS=${WICAN_SLCAN_COMMANDS} "
               "MQTT=${WICAN_FEATURE_MQTT} ELM327=${WICAN_FEATURE_ELM327} "
               "AUTOPID=${WICAN_FEATURE_AUTOPID} "
               "REALDASH=${WICAN_FEATURE_REALDASH} "
               "STATION=${WICAN_FEATURE_STATION}, board ${wican_boards}")

# The rollback rehearsal's fault hook, OTA_HEALTH_FAULT_INJECT (W7), moved with
# ota_health.c to vtrux/web_ota (shared/web_ota N10), whose CMakeLists.txt
# forwards it.
