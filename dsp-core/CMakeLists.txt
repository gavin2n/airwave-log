cmake_minimum_required(VERSION 3.16)
project(airwave_dsp_core VERSION 0.1.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

option(BUILD_TESTING "Build airwave_dsp_core unit tests" ON)
option(AIRWAVE_USE_LIQUID_DSP "Enable optional liquid-dsp (MIT) backend shim when installed" ON)
option(AIRWAVE_USE_RUST_RF "Enable optional Rust rf-decoders-rs backend shim when built" ON)

add_library(airwave_dsp_core STATIC
    src/iq_source.cpp
    src/fft_engine.cpp
    src/demodulator.cpp
    src/scanner.cpp
    src/telemetry_decoders.cpp
    src/pipeline.cpp
    src/geofence.cpp
    src/dsp_backend.cpp
)

if(AIRWAVE_USE_LIQUID_DSP)
    find_package(PkgConfig QUIET)
    if(PkgConfig_FOUND)
        pkg_check_modules(LIQUID QUIET liquid)
    endif()
    if(LIQUID_FOUND)
        message(STATUS "Airwave DSP: enabling liquid-dsp backend shim (${LIQUID_VERSION})")
        target_compile_definitions(airwave_dsp_core PRIVATE AIRWAVE_HAS_LIQUID_DSP=1)
        target_include_directories(airwave_dsp_core PRIVATE ${LIQUID_INCLUDE_DIRS})
        target_link_libraries(airwave_dsp_core PUBLIC ${LIQUID_LIBRARIES})
    else()
        message(STATUS "Airwave DSP: liquid-dsp not found, using built-in adapters")
    endif()
endif()

if(AIRWAVE_USE_RUST_RF)
    set(RUST_RF_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../rf-decoders-rs")
    if(ANDROID)
        if(ANDROID_ABI STREQUAL "arm64-v8a")
            set(RUST_RF_TRIPLE "aarch64-linux-android")
        elseif(ANDROID_ABI STREQUAL "x86_64")
            set(RUST_RF_TRIPLE "x86_64-linux-android")
        else()
            set(RUST_RF_TRIPLE "")
        endif()
        set(RUST_RF_LIB "${RUST_RF_DIR}/target/${RUST_RF_TRIPLE}/release/libairwave_rf_decoders.a")
        if(NOT RUST_RF_TRIPLE STREQUAL "" AND EXISTS "${RUST_RF_LIB}" AND EXISTS "${RUST_RF_DIR}/include/airwave_rf_rs.h")
            message(STATUS "Airwave DSP (Android ${ANDROID_ABI}): enabling Rust RF static shim (${RUST_RF_LIB})")
            target_compile_definitions(airwave_dsp_core PRIVATE AIRWAVE_HAS_RUST_RF=1)
            target_include_directories(airwave_dsp_core PRIVATE "${RUST_RF_DIR}/include")
            target_link_libraries(airwave_dsp_core PUBLIC "${RUST_RF_LIB}")
        else()
            message(STATUS "Airwave DSP (Android ${ANDROID_ABI}): Rust RF staticlib not built, using built-in adapters")
        endif()
    else()
        set(RUST_RF_SO "${RUST_RF_DIR}/target/release/libairwave_rf_decoders.so")
        if(EXISTS "${RUST_RF_SO}" AND EXISTS "${RUST_RF_DIR}/include/airwave_rf_rs.h")
            message(STATUS "Airwave DSP: enabling Rust RF packet decoder shim (${RUST_RF_SO})")
            target_compile_definitions(airwave_dsp_core PRIVATE AIRWAVE_HAS_RUST_RF=1)
            target_include_directories(airwave_dsp_core PRIVATE "${RUST_RF_DIR}/include")
            target_link_libraries(airwave_dsp_core PUBLIC "${RUST_RF_SO}")
            set_target_properties(airwave_dsp_core PROPERTIES BUILD_RPATH "${RUST_RF_DIR}/target/release")
        else()
            message(STATUS "Airwave DSP: Rust RF decoder library not built, using built-in adapters")
        endif()
    endif()
endif()

target_include_directories(airwave_dsp_core
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}/include
)

target_compile_options(airwave_dsp_core
    PRIVATE
        -Wall
        -Wextra
        -Wpedantic
)

if(BUILD_TESTING)
    enable_testing()
    add_executable(airwave_dsp_tests tests/test_dsp_core.cpp)
    target_link_libraries(airwave_dsp_tests PRIVATE airwave_dsp_core)
    target_compile_options(airwave_dsp_tests PRIVATE -Wall -Wextra)
    add_test(NAME airwave_dsp_tests COMMAND airwave_dsp_tests)

    add_executable(airwave_rtltcp_probe tools/rtltcp_probe.cpp)
    target_link_libraries(airwave_rtltcp_probe PRIVATE airwave_dsp_core)
    target_compile_options(airwave_rtltcp_probe PRIVATE -Wall -Wextra)
endif()
