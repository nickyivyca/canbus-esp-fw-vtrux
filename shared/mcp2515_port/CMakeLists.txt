# vtrux/mcp2515_port: the driver for an MCP2515 CAN controller on SPI,
# behind vtrux/can_port (SPEC.md M1). A project takes it with vtrux/can_port
# and its board at the same shared/main tag, and lists all three itself.
#
# mcp2515_port.c is the port (M2 to M11, M13), on spi_master and GPIO;
# mcp2515_port_restart.c is M12's restart stop, in IRAM, at register level.
# vtrux/can_port finds this component by include/mcp2515_port.h and calls the
# restart stop for an SPI port (C7).
set(mcp2515_port_srcs "mcp2515_port.c" "mcp2515_port_restart.c")

# driver: driver/twai.h for can_port's frame type, and spi_master and GPIO.
# heap: the rings, allocated at setup. esp_timer: M8's resolve time. esp_rom,
# soc and esp_hw_support: the restart stop's pins, delays, cycle count and
# the S3's stall of the other core.
idf_component_register(SRCS ${mcp2515_port_srcs}
                       INCLUDE_DIRS "include"
                       REQUIRES can_port driver freertos esp_common
                       PRIV_REQUIRES heap esp_timer esp_rom soc esp_hw_support)

# THE BENCH DIAGNOSTICS (M14): each compiled in only by its build switch,
# never into a release image (shared/tools R20).
#
#   idf.py -B build-witness -DMCP2515_PORT_ORDER_WITNESS=1 build
#
# The completion-order witness: 8 KB of .bss at 512 entries, and 5 KB of
# per-identifier tables at 256 identifiers. PUBLIC, so the project sees the
# header's witness calls. MCP2515_PORT_TX_TRACE, the transmit trace, is for
# host builds: its 65,536 passes are 1 MB.
if(MCP2515_PORT_ORDER_WITNESS)
    target_compile_definitions(${COMPONENT_LIB} PUBLIC MCP2515_PORT_ORDER_WITNESS=1)
    message(STATUS "vtrux/mcp2515_port: ORDER WITNESS ENABLED (bench build)")
endif()
if(MCP2515_PORT_TX_TRACE)
    target_compile_definitions(${COMPONENT_LIB} PUBLIC MCP2515_PORT_TX_TRACE=1)
    message(STATUS "vtrux/mcp2515_port: TX TRACE ENABLED (bench build)")
endif()

# THE BOARD IS THE PROJECT'S (shared/boards B2, B5): the port takes its SPI
# host, pins and crystal from the board's SPI CAN port the project names,
# through board.h. As vtrux/twai_port does, it builds against the one
# component of the build that has include/board_pins.h. None, or more than
# one, stops the configure.
idf_build_get_property(mcp2515_port_build_components BUILD_COMPONENTS)
set(mcp2515_port_boards "")
foreach(c IN LISTS mcp2515_port_build_components)
    idf_component_get_property(c_dir ${c} COMPONENT_DIR)
    if(EXISTS "${c_dir}/include/board_pins.h")
        list(APPEND mcp2515_port_boards ${c})
    endif()
endforeach()
list(LENGTH mcp2515_port_boards mcp2515_port_board_count)
if(NOT mcp2515_port_board_count EQUAL 1)
    message(FATAL_ERROR
        "vtrux/mcp2515_port: the build has ${mcp2515_port_board_count} board components "
        "(components with include/board_pins.h: '${mcp2515_port_boards}'); it needs "
        "exactly one, the project's shared/boards dependency.")
endif()
idf_component_get_property(mcp2515_port_board_lib ${mcp2515_port_boards} COMPONENT_LIB)
target_link_libraries(${COMPONENT_LIB} PRIVATE ${mcp2515_port_board_lib})
message(STATUS "vtrux/mcp2515_port: board ${mcp2515_port_boards}")
