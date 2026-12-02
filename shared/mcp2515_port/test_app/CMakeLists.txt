# The MCP2515 conformance measurement on the X2 (ESP32-S3), a standalone
# ESP-IDF test image (README.md). The x2 board component comes from this
# checkout's shared/boards/x2, for board_spi_can() only.
cmake_minimum_required(VERSION 3.16)
set(EXTRA_COMPONENT_DIRS "${CMAKE_CURRENT_LIST_DIR}/../../boards/x2")
include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(mcp2515_conformance)
