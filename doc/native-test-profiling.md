# Profiling native tests

Show the slowest test phases with `uv run --no-sync pytest -q --durations=25`.
To time sections of the native browser test, run:

```sh
uv run --no-sync pytest -q test/test_shared_native.py -k test_browser --basetemp build/browser-profile
build/browser-profile/native-programs0/test/test_browser firmware/test/show.golden firmware/test/display.golden --profile
```

On Windows, append `.exe` to the native executable name. On macOS, use
`sample PID 12 -file OUTPUT` for a statistical profile.

## Interrupted-write qualification

The regular suite checks structural and representative payload boundaries.
Run the byte-by-byte recovery check explicitly:

```sh
uv run --no-sync pytest -q -s test/qualification_interrupted_writes.py
```

## Parallel test execution

```sh
uv run --no-sync pytest -q -n 4 --dist=loadscope --durations=10
uv run --no-sync pytest -q -n 0 --durations=10
```

Use the same checkout and compiler settings for both runs. Warm the native
build caches first if you want to measure execution time separately from builds.
