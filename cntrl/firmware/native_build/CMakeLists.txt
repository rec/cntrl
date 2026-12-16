cmake_minimum_required(VERSION 3.21)
# MSVC's Debug runtime checks conflict with the native targets' explicit /O1.
if(CMAKE_HOST_WIN32)
    set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type")
endif()
project(cntrl_native LANGUAGES CXX)

find_program(CCACHE ccache NO_CACHE)
if(CCACHE)
    set(CMAKE_CXX_COMPILER_LAUNCHER "${CCACHE}")
endif()

if(CNTRL_CORE_INCLUDE)
    set(target cntrl_core)
    set(CNTRL_SOURCES
        "${CNTRL_CORE_INCLUDE}/../src/document.cpp"
        "${CNTRL_CORE_INCLUDE}/../src/messages.cpp"
        "${CNTRL_CORE_INCLUDE}/../src/midi_routing.cpp")
    add_library(${target} STATIC ${CNTRL_SOURCES})
    set(CNTRL_INCLUDES "${CNTRL_CORE_INCLUDE}")
else()
    set(target native_program)
    add_executable(${target} ${CNTRL_SOURCES})
    if(CNTRL_CORE_DIRECTORY)
        target_link_libraries(${target} PRIVATE
            "${CNTRL_CORE_DIRECTORY}/${CMAKE_STATIC_LIBRARY_PREFIX}cntrl_core${CMAKE_STATIC_LIBRARY_SUFFIX}")
    endif()
endif()
if(CNTRL_REVISION)
    if(CNTRL_REVISION STREQUAL "unknown")
        set(revision_number 0)
    else()
        set(revision_number "0x${CNTRL_REVISION}")
    endif()
    configure_file(build_revision.cpp.in build_revision.cpp @ONLY)
    target_sources(native_program PRIVATE "${CMAKE_CURRENT_BINARY_DIR}/build_revision.cpp")
    target_compile_definitions(native_program PRIVATE CNTRL_FIRMWARE_REVISION)
endif()
set_target_properties(${target} PROPERTIES
    CXX_STANDARD 17
    CXX_STANDARD_REQUIRED YES
    CXX_EXTENSIONS NO
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}")
if(CNTRL_OUTPUT_DIRECTORY)
    if(MSVC)
        set(include_flag /I)
    else()
        set(include_flag -I)
    endif()
    foreach(directory IN LISTS CNTRL_INCLUDES)
        if(directory STREQUAL CNTRL_OUTPUT_DIRECTORY)
            # Keep generated-header includes stable across pytest temp directories.
            file(RELATIVE_PATH directory "${CMAKE_CURRENT_BINARY_DIR}" "${directory}")
        endif()
        target_compile_options(${target} PRIVATE "${include_flag}${directory}")
    endforeach()
else()
    target_include_directories(${target} PRIVATE ${CNTRL_INCLUDES})
endif()
target_compile_definitions(${target} PRIVATE ${CNTRL_DEFINITIONS})
set_source_files_properties(${CNTRL_SOURCES} PROPERTIES
    OBJECT_DEPENDS "${CMAKE_CXX_COMPILER}")

if(MSVC)
    target_compile_options(${target} PRIVATE
        /nologo /EHsc /W4 /WX /utf-8 /Zc:__cplusplus /UNDEBUG
        "$<$<NOT:$<CONFIG:Debug>>:/O1>")
    target_compile_definitions(${target} PRIVATE _CRT_SECURE_NO_WARNINGS NOMINMAX)
    if(NOT CNTRL_CORE_INCLUDE)
        target_sources(native_program PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/../windows-native.manifest")
    endif()
else()
    target_compile_options(${target} PRIVATE ${CNTRL_OPTIONS} -O1 -UNDEBUG)
    if(NOT CNTRL_CORE_INCLUDE)
        foreach(option IN LISTS CNTRL_OPTIONS)
            if(option MATCHES "^-fsanitize=")
                target_link_options(native_program PRIVATE "${option}")
            endif()
        endforeach()
    endif()
endif()
