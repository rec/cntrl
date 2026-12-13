# Reduce C++ compilation time

CNTRL's Python tests compile and run C++ firmware code on the host. A cold
test run can spend minutes compiling those executables. The next step is to
reduce how much they rebuild after a small edit to shared firmware code.

## What changed already

- The run that prompted this work used plain pytest and had one worker.
  `pytest-xdist` was installed, but serial execution was the default.
  The checked-in [Justfile](../justfile) now owns the parallel local test
  command and provisions the pinned rasterizer before it starts workers.
  Its test recipe uses `loadfile`, which keeps cases from the same file
  together. The build migration was verified with `--dist=load`, which
  can spread parametrized C++ cases from one file across workers. Keep
  the scheduler and worker count fixed when comparing timings.
- Commit `08621210` moved native test and emulator builds to CMake and Ninja
  and removed the custom executable cache. The old cache hashed the
  compiler invocation and every header under the include directories,
  even headers a test did not use. Ninja now records compiler-discovered
  dependencies. CMake enables ccache when it is on `PATH`. Ninja can skip
  a build entirely, and ccache can reuse an object when compilation is
  requested in a different build directory.
  [Native build](../cntrl/firmware/native_build/CMakeLists.txt)
- Ordinary native tests reuse build directories under `build/native/`.
  Tests and emulator builds with generated inputs keep their build
  directories beside those inputs. The emulator's Git revision lives
  in a small generated C++ file. A revision change recompiles that file
  and relinks the emulator.
- On macOS, a focused test confirmed that editing an included header
  rebuilds its executable and editing an unused header leaves it alone.
  A no-op Ninja build and a ccache hit across two separate build directories
  were also verified. The full migration run had 2,439 passes, three skips,
  and four Language page screenshot mismatches. All four reproduced on
  the baseline and produced byte-identical screenshots with both build
  paths. The hosted Linux and Windows matrix was outside that verification.

## Which headers cause the most rebuilds

The December 13 survey counted changes since November 13 and read Ninja's
local dependency logs. The last column counts distinct C++ test object
paths out of 99 observed. It estimates the scope of invalidation.
Run-time and compile-time savings still need to be measured.

| Header | Commits in the sample | Commits changing at most 10 lines | Test objects that include it |
|---|---:|---:|---:|
| [`document.h`](../firmware/include/cntrl/document.h) | 62 | 32 | 53 |
| [`hardware.h`](../firmware/include/cntrl/hardware.h) | 35 | 32 | 59 |
| [`ui/messages.h`](../firmware/include/cntrl/ui/messages.h) | 25 | 10 | 57 |
| [`page_layout.h`](../firmware/include/cntrl/page_layout.h) | 22 | 16 | 60 |
| [`midi_bridge.h`](../firmware/include/cntrl/midi_bridge.h) | 9 | 5 | 77 |
| [`ui/pages.h`](../firmware/include/cntrl/ui/pages.h) | 68 | 28 | 7 |

The multistate change in `9f05b413` is a good example. It changed 20 lines
in `document.h`, mostly in graph validation. Tests that never load a
multistate still depend on that header. The USB packet validation edit
in `68611659` is another localized implementation change in a widely
included header. By comparison, adding a virtual method to `Hardware`
can change the dispatch table and requires recompiling its subclasses.
The low dependency count for `ui/pages.h` also shows why edit frequency
alone is a poor guide.

## Move substantial method bodies into source files

1. Start with `Document::load` and the private graph-validation
   methods it calls, including `switch_actions_valid` and `graph_valid`.
   Put their definitions in a shared firmware `.cpp` and leave the
   declarations and small accessors in `document.h`. Wire that source into
   the host tests, emulator, and pedal build. The class is already
   non-templated, and loading runs at setup boundaries.
2. Measure the result before moving other code. Once the source-file path
   works on both host and pedal, apply it to other substantial ordinary
   methods where the dependency counts justify it. For the generated
   message catalogue, keep the message identifiers and declarations in the
   header and generate the English strings, lookup tables, and applicable
   function definitions into a source file. Confirm that a wording-only
   edit recompiles the catalogue object. Changes to identifiers or the
   catalogue interface can still rebuild consumers.
3. Use **explicit instantiation of selected members** for large template
   methods. Start with `Routing<Policy>::service`. Leave its declaration
   in the header, move its definition into a `.cpp`, and explicitly
   instantiate that member for `BasicProcessing` and `AdvancedProcessing`.
   Make both policy definitions visible in the instantiation unit. Keep
   explicit instantiations focused on the extracted methods because
   instantiating the whole class can instantiate unused members with
   policy-specific requirements.
4. Evaluate the larger `AdvancedProcessing` member-function templates
   next. The observed concrete `Core` for these methods is `Streams`.
   Keep `PageHost` as a later candidate. Its pedal, emulator, and test
   platform types are defined in separate translation units, and each
   explicit instantiation would need the complete platform type there.

Keep compile-time definitions visible to their callers. Keep small generic
methods where they are. For code on the per-event MIDI and display paths,
check inlining and target performance before accepting an extraction.
Preserve the pedal's flash-placement annotations for moved methods.

## Template inventory

The source scan found 16 class and struct templates, including nested
templates. It found no hand-written full or partial class specializations
and no explicit class instantiations. The forms below are uses in the
source. They are separate from function-template instantiations and do
not count every compiler-generated type across build configurations.

| Template | Uses |
|---|---|
| `CheckedArray<T>` and `CheckedList<T>` | 39 and 52 distinct argument spellings, respectively. Their implementations are small. |
| `CheckedObject<T>` | `Credits`, `Level`, `Lfo`, and the current `Routing` specialization for each policy |
| `CheckedList<T>::Iterator<Constant>` | `false` and `true` for mutable and const iteration |
| `Routing<Policy>` | `BasicProcessing` (`BasicRouting`) and `AdvancedProcessing` (`Streams`) |
| `Routing<Policy>::MinimumLinks<T>` and `MinimumIndex<T>` | `Processing` and `Event` for each policy |
| `BasicProcessing::State<Core>` | `BasicRouting` |
| `AdvancedProcessing::State<Core>`, `GeneratedSink<Core>`, and `ProcessorOutput<Core>` | `Streams` |
| `ApplicationHardware<Platform>` and `PageHost<Platform>` | Separate pedal and emulator `Board` types. `PageHost` also uses the test `PagePlatform`. |
| `AssetCommands<Services>` | `AssetServices` on the pedal, `Services` and `HistoryAssets` in tests |
| `CpuLoad<ReadCycles>` | `cpu_cycles` on the pedal, `read_cycles` in tests |
| `SwitchGesture<Window>` | 20 ms and 50 ms in tests, and the configured pedal window, which defaults to 50 ms |

The checked containers are widely used and small. Leave their generic
implementations in headers. The largest methods, by physical body lines
including comments and blanks, are below.

| Method | Lines |
|---|---:|
| [`Routing::service`](../firmware/src/midi_routing.cpp) | 154 |
| [`PageHost::display`](../firmware/include/cntrl/ui/page_host.h#L524) | 120 |
| [`PageHost::page_button`](../firmware/include/cntrl/ui/page_host.h#L91) | 80 |
| [`Routing::select_external`](../firmware/include/cntrl/midi_routing.h#L215) | 75 |
| [`Routing::process_one`](../firmware/include/cntrl/midi_routing.h#L1240) | 69 |
| [`AssetCommands::command`](../firmware/include/cntrl/asset_commands.h#L36) | 68 |
| [`Routing::finish_load`](../firmware/include/cntrl/midi_routing.h#L139) | 52 |
| [`Routing::prepare_release`](../firmware/include/cntrl/midi_routing.h#L1048) | 49 |

The largest member-function templates on the ordinary
[`AdvancedProcessing` class](../firmware/include/cntrl/midi_processing.h) were
`reverse_group` (108), `process_step` (86), `decode_step` (76), and
`service_generators` (70).

## Verify each extraction

- Compare cold builds, unchanged builds, and rebuilds after a
  representative implementation edit with the same compiler, worker
  count, scheduler, and test selection. Record compiler invocations,
  ccache hits, linking, and wall time separately where possible.
- Use Ninja's dependency log and rebuild diagnostics. Confirm that an
  implementation-only edit rebuilds the extracted object and relinks
  the affected programs. A declaration change should still invalidate
  consumers.
- Exercise the focused native tests, build and run the emulator through
  its tests, and build the MC6 Pro image. Check the linked symbol and
  flash placement on the pedal build. For routing changes, exercise both
  policies and compare code size and MIDI service timing with the baseline.
  Record platform and hardware checks that remain outstanding.

## Implementation results

The host build compiles [`document.cpp`](../firmware/src/document.cpp),
[`messages.cpp`](../firmware/src/messages.cpp), and
[`midi_routing.cpp`](../firmware/src/midi_routing.cpp) into one static library
per compiler and flag configuration. The emulator's build definition applies
to both the library and its callers because it changes the layout of shared
types. Linux and Windows execution remains unverified locally.

The macOS sample ran 29 cases from `test_switch_state.py`,
`test_input_bindings.py`, and `test_binary_format.py` with Apple Clang 16,
four pytest workers, `--dist=load`, and ccache disabled. These are individual
wall-clock samples and include CMake configure and pytest startup.

| Checkout | Cold | Unchanged |
|---|---:|---:|
| Before the extractions | 37.21 s | 3.81 s |
| After the Document extraction | 28.64 s | 7.26 s |
| After all three extractions | 33.02 s | 5.00 s |

- Changing the timestamp of the old `document.h` rebuilt two caller objects
  and relinked two executables. Touching the extracted `document.cpp` rebuilt
  one loader object per flag configuration. The four programs in this
  sample relinked from the updated archives with no caller recompilation.
- Changing one English string and running `cntrl language build` updated
  `messages.cpp` and the English language pack. `messages.h` kept the same
  bytes and timestamp. Ninja selected only the catalogue object for
  recompilation in each flag configuration.
- Touching `midi_routing.cpp` rebuilt the routing object in each flag
  configuration and relinked the four programs without rebuilding their
  objects. Both policies use explicit instantiations of `service`. The four
  large `AdvancedProcessing` members use explicit instantiations for `Streams`.

The MC6 Pro compiles those routing definitions in the target translation unit
and instantiates only `Streams`. The separate ARM object exceeded the
instruction RAM budget. In the linked candidate, `Streams::service`
remained a 2,924-byte flash function. Flash code grew by 32 bytes and ITCM
usage fell by 80 bytes, leaving 4,216 bytes of ITCM headroom against the
4,096-byte requirement. The service disassembly matched after normalizing
addresses and their annotations.

The macOS suite reported 2,442 passes, three skips, and four Language page
screenshot failures reproduced on the baseline. One setup-creation test was
deselected because it attempted to sync owner contact to the connected pedal.

The first stress runs filled the baseline firmware's heap with retained queue
allocations. That blocked setup changes and the candidate upload's backup
check. After restarting the pedal, the comparison used a single USB-to-USB
route with 16 identity transforms. Each trial sent 144 short messages at
2 ms intervals to one USB endpoint. All 304 bytes returned exactly in each
trial, with no UART drops or allocation failures.

| MC6 Pro build | Maximum routing service per trial | Maximum interval between MIDI polls |
|---|---:|---:|
| Before routing extraction, `545f82ae` | 216, 227, 112 µs | 5.19–5.21 ms |
| After routing extraction, `8d101a77` | 248, 193, 137 µs | 6.05–6.08 ms |

Routing service times varied across the three trials on each build. The
candidate had longer gaps between MIDI polls even before the test messages
were sent. The diagnostics measure firmware execution and scheduling. Wire
latency remains unmeasured.
The flash verified the readable saved data. The original setup selection was
restored, and the temporary test setups were removed.

## Additional work beyond the prompt

None.
