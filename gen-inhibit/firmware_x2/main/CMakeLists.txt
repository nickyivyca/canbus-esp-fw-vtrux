# The inhibit's own sources, from ../../firmware/main/, and the X2's two files:
# main_x2.c starts the board, wican_x2.c stands in for the stock code's hooks.
set(GI ../../firmware/main)
idf_component_register(
    SRCS "main_x2.c" "wican_x2.c"
         "${GI}/gen_inhibit.c" "${GI}/gi_page.c" "${GI}/gen_inhibit_core.c"
         "${GI}/gi_signals.c" "${GI}/gi_intercept.c" "${GI}/gi_inhibit.c"
         "${GI}/gi_inhibit_module.c" "${GI}/gi_inhibit_dev.c"
         "${GI}/gi_diag_table.c" "${GI}/gi_sched.c" "${GI}/gi_wican.c" "${GI}/gi_err_isr.c"
    INCLUDE_DIRS "." "${GI}"
    REQUIRES hal soc driver esp_timer esp_wifi nvs_flash app_update bootloader_support
             esp_http_server freertos log esp_netif esp_event esp_app_format
)

# The mark of this root's image, for ../vtrux_checks.json (shared/tools R20).
target_compile_definitions(${COMPONENT_LIB} PRIVATE GI_X2_BENCH=1)

# Spec 7 trip 6's error events: see ../../firmware/main/CMakeLists.txt.
target_link_libraries(${COMPONENT_LIB} INTERFACE
    "-Wl,--wrap=twai_hal_get_events" "-u __wrap_twai_hal_get_events")

# THE ENVIRONMENT GIVES THE HOTSPOT'S PASSWORD, at configure. It goes into a
# header in the build folder. It is not on a compiler's command line, so no build
# log has it, and nothing prints it. The name is made on the device, from its MAC.
if(NOT CMAKE_BUILD_EARLY_EXPANSION)
    string(LENGTH "$ENV{GI_X2_AP_PASSWORD}" GI_X2_AP_LEN)
    if(GI_X2_AP_LEN LESS 8 OR GI_X2_AP_LEN GREATER 63)
        message(FATAL_ERROR "set GI_X2_AP_PASSWORD, 8 to 63 characters, for the bench "
                            "image's hotspot (firmware_x2/README.md)")
    endif()
    if("$ENV{GI_X2_AP_PASSWORD}" MATCHES "[\"\\\\]")
        message(FATAL_ERROR "GI_X2_AP_PASSWORD has a quote or a backslash")
    endif()
    file(WRITE "${CMAKE_CURRENT_BINARY_DIR}/gi_x2_ap.h.new"
         "#define GI_X2_AP_PASSWORD \"$ENV{GI_X2_AP_PASSWORD}\"\n")
    file(COPY_FILE "${CMAKE_CURRENT_BINARY_DIR}/gi_x2_ap.h.new"
         "${CMAKE_CURRENT_BINARY_DIR}/gi_x2_ap.h" ONLY_IF_DIFFERENT)
    file(REMOVE "${CMAKE_CURRENT_BINARY_DIR}/gi_x2_ap.h.new")
    target_include_directories(${COMPONENT_LIB} PRIVATE "${CMAKE_CURRENT_BINARY_DIR}")
endif()
