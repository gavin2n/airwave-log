cmake_minimum_required(VERSION 3.16)
project(airwave_dsp_core VERSION 0.1.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

option(BUILD_TESTING "Build airwave_dsp_core unit tests" ON)
option(AIRWAVE_USE_LIQUID_DSP "Enable optional liquid-dsp (MIT) backend shim when installed" ON)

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
