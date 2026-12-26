cmake_minimum_required(VERSION 3.22.1)
project(airwavelog_jni LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

option(ENABLE_LIBRTLSDR "Link vendored librtlsdr + libusb when present under third_party/" OFF)

set(DSP_CORE_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../../dsp-core")
add_subdirectory(${DSP_CORE_DIR} ${CMAKE_CURRENT_BINARY_DIR}/dsp-core-build EXCLUDE_FROM_ALL)

add_library(airwavelog_jni SHARED
    src/main/cpp/jni_bridge.cpp
)

target_link_libraries(airwavelog_jni
    PRIVATE
        airwave_dsp_core
        log
        android
)

if(ENABLE_LIBRTLSDR)
    target_compile_definitions(airwavelog_jni PRIVATE HAS_LIBRTLSDR=1)
    # Vendored third_party/librtlsdr + libusb can be linked here for direct USB-OTG builds.
endif()
