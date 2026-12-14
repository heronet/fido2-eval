cmake_minimum_required(VERSION 3.20.0)

option(WITH_FIDO "Enable maintenance approval over USB HID" OFF)
get_filename_component(repo "${CMAKE_CURRENT_SOURCE_DIR}/../.." ABSOLUTE)
set(fw "${repo}/firmware")
set(KCONFIG_ROOT "${fw}/Kconfig")

set(CONF_FILE "${repo}/board.conf" "${fw}/configs/blackpill_h523ce_cdc.conf"
    "${CMAKE_CURRENT_SOURCE_DIR}/prj.conf")
set(DTC_OVERLAY_FILE "${fw}/overlays/blackpill_h523ce_cdc.overlay"
    "${CMAKE_CURRENT_SOURCE_DIR}/bme280.overlay")
if(WITH_FIDO)
  list(APPEND CONF_FILE "${CMAKE_CURRENT_SOURCE_DIR}/fido.conf" "${fw}/configs/settings.conf")
  list(APPEND DTC_OVERLAY_FILE "${fw}/overlays/hid.overlay")
else()
  list(APPEND CONF_FILE "${fw}/configs/baseline.conf")
endif()

find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
project(retrofit_monitor)
target_include_directories(app PRIVATE "${fw}/src")
target_sources(app PRIVATE src/main.c src/monitor.c "${fw}/src/usb.c")
