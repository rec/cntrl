# Reduce executable code footprint

Measure executable bytes independently of embedded fonts, constant data, debug
information and the original firmware carried in the combined image. Keep all
existing pedal features while evaluating compiler size optimizations.

## SD-card formatting code

The cntrl firmware does not call the SD-card formatter. The SDK's `SDClass`
virtual method table retains `SDClass::format`, which references the FAT16/FAT32
and exFAT formatters. Startup mounts an existing filesystem and returns failure
if mounting fails; there is no automatic formatting fallback.

The previously inspected build at `9b27cc3` contains these executable bytes:

| Formatting component | Bytes |
| --- | ---: |
| FAT16/FAT32 formatter, callback and local printing helper | 1,248 |
| exFAT formatter and local printing helper | 1,436 |
| `SDClass::format` | 108 |
| Total identified formatting code | 2,792 |

This is about 2.73 KiB, plus formatting-specific strings. An actual removal and
comparison build is needed to establish the exact total saving. Shared helpers,
string pooling and alignment can change the difference.

The pedal must never format, repartition or create a filesystem on an SD card.
Establishing card communication and mounting an existing filesystem remain
necessary. Ordinary application file and directory creation is separate.
Consider replacing the Arduino `SDClass` wrapper with direct `SdFs` use, while
preserving mounting and timestamp handling. Verify absence of formatting symbols
in the resulting image. This investigation does not establish what the original
Morningstar firmware does.

## Link-time optimization

Keep production `-Os` without LTO until a comparison build links and passes
size and timing checks. The earlier LTO build overflowed DTCM and reported
USB string-descriptor and linker-symbol type mismatches. A shortened
diagnostic image suggested about 13 KiB of potential executable savings.
Preserve font and instruction placement when revisiting it.

Reproduce the compiler matrix with
`uv run python -m cntrl.maker.morningstar.mc.code_footprint --output build/code-footprint`.
Choose a fresh output directory.
