cmake_minimum_required(VERSION 3.21)

# Pytest workers can ask for the same program in different fixture directories.
file(LOCK "${BUILD_DIRECTORY}/build.lock" TIMEOUT 180)

execute_process(
    COMMAND "${CMAKE_COMMAND}" -S "${CMAKE_CURRENT_LIST_DIR}" -B "${BUILD_DIRECTORY}" -G Ninja
        "-DCMAKE_CXX_COMPILER=${COMPILER}"
        "-DCMAKE_MAKE_PROGRAM=${NINJA}"
        "-DCNTRL_SOURCES=${SOURCES}"
        "-DCNTRL_INCLUDES=${INCLUDES}"
        "-DCNTRL_DEFINITIONS=${DEFINITIONS}"
        "-DCNTRL_OPTIONS=${OPTIONS}"
        "-DCNTRL_REVISION=${REVISION}"
        "-DCNTRL_OUTPUT_DIRECTORY=${OUTPUT_DIRECTORY}"
    TIMEOUT 60
    COMMAND_ERROR_IS_FATAL ANY)
execute_process(
    COMMAND "${CMAKE_COMMAND}" --build "${BUILD_DIRECTORY}"
    TIMEOUT 180
    COMMAND_ERROR_IS_FATAL ANY)

file(COPY_FILE "${BUILD_DIRECTORY}/${PROGRAM}" "${OUTPUT}" ONLY_IF_DIFFERENT)
