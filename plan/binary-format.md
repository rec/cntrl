# First persistent format release

The first public format, f0, will freeze the schema and fixtures at its
release commit. Preserve released files and add converters between adjacent
versions. A converter must preserve user data, behavior, and provenance.
Keep original bytes available for recovery.

Before tagging f0, round-trip real retained backups on the pedal. Verify edit
and save timing, MIDI ordering, SD power-loss recovery, and interrupted-flash
recovery using a retained matching image. Check that rollback preserves new
recordings and their filename uniqueness.

See [Persistent binary formats](../doc/binary-format.md) for the envelope,
container registry and recovery commands.
