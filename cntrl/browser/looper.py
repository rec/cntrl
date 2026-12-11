"""The shared live looper's configuration and initial checked allocation."""

import struct

from . import midi_endpoints, models
from .binary_format import DocumentFormatError


def pack(show: models.Setup, target: models.Target) -> bytes:
    settings = show.page_settings.looper
    if settings is None:
        return b''
    channels, inputs, outputs = routing(settings, show, target)
    playback = pack_playback(settings)
    return (
        CONFIG.pack(
            b'CLOP', 2 if playback else 1, channels, inputs, outputs, settings.events
        )
        + playback
    )


def pack_playback(settings: models.LooperSettings) -> bytes:
    if settings.transpose or settings.output_channel:
        return PLAYBACK.pack(settings.transpose, settings.output_channel or 0)
    return b''


def unpack_playback(data: bytes, offset: int) -> dict[str, int]:
    if offset + PLAYBACK.size > len(data):
        raise DocumentFormatError('truncated MIDI playback settings')
    transpose, channel = PLAYBACK.unpack_from(data, offset)
    if transpose == -128 or channel > 16:
        raise DocumentFormatError('invalid MIDI playback settings')
    result = {'transpose': transpose}
    if channel:
        result['output_channel'] = channel
    return result


def available_inputs(show: models.Setup, target: models.Target) -> dict[str, int]:
    return {
        e.name: e.route
        for e in target.midi_endpoints
        if e.input
        and (e.transport != 'usb-device' or show.usb_device_midi)
        and (e.transport != 'usb-host' or show.usb_host_midi)
    }


def routing(
    settings: models.LooperSettings, show: models.Setup, target: models.Target
) -> tuple[int, int, int]:
    label = (
        'arpeggiator' if isinstance(settings, models.ArpeggiatorSettings) else 'looper'
    )
    incoming = available_inputs(show, target)
    outgoing = {
        e.name: e.route
        for e in target.midi_endpoints
        if e.output
        and midi_endpoints.enabled(e, show)
        and (e.port is None or show.trs_ports.get(e.name) in ('midi-a', 'midi-b'))
    }
    inputs = settings.inputs if settings.inputs is not None else list(incoming)
    outputs = settings.outputs or [target.default_midi_output]
    if not inputs:
        raise ValueError(f'page_settings.{label}: target has no MIDI inputs')
    for n in inputs:
        if n not in incoming:
            raise ValueError(f'page_settings.{label}: unavailable input {n!r}')
    for n in outputs:
        if n not in outgoing:
            raise ValueError(f'page_settings.{label}: unavailable output {n!r}')
    return (
        sum(1 << (c - 1) for c in settings.channels),
        sum(1 << incoming[n] for n in inputs),
        sum(1 << outgoing[n] for n in outputs),
    )


def section_end(data: bytes, offset: int) -> int:
    if data[offset : offset + 4] != b'CLOP':
        return offset
    if offset + CONFIG.size > len(data):
        raise DocumentFormatError('truncated MIDI looper configuration')
    _, version, channels, inputs, outputs, events = CONFIG.unpack_from(data, offset)
    if (
        version not in (1, 2)
        or not channels
        or not inputs
        or not outputs
        or not 1 <= events <= 65535
    ):
        raise DocumentFormatError('invalid MIDI looper configuration')
    end = offset + CONFIG.size
    if version == 2:
        unpack_playback(data, end)
        end += PLAYBACK.size
    return end


def unpack(data: bytes, offset: int, names: dict[int, str]) -> dict[str, object] | None:
    if section_end(data, offset) == offset:
        return None
    _, version, channels, inputs, outputs, events = CONFIG.unpack_from(data, offset)
    return dict(
        inputs=[n for i, n in names.items() if inputs & (1 << i)],
        outputs=[n for i, n in names.items() if outputs & (1 << i)],
        channels=[i + 1 for i in range(16) if channels & (1 << i)],
        events=events,
        **(
            unpack_playback(data, offset + CONFIG.size)
            if version == 2
            else {'transpose': 0}
        ),
    )


def estimate_ram(data: bytes) -> int:
    # Configuring an idle looper does not acquire capture or generation buffers.
    return 0


def estimate_arm_ram(data: bytes, *, capture_contexts: int | None = None) -> int:
    if not data:
        return 0
    # Initial storage: 32 timestamps (136 charged bytes), 96 MIDI bytes
    # (104), one checkpoint (16), and eight six-byte capture-held records
    # (56). Capture/decoder growth and playback admission use actual data;
    # this does not reserve the configured maximum or future edit storage.
    return 136 + 104 + 16 + 56


CONFIG = struct.Struct('<4s5H')
PLAYBACK = struct.Struct('<bB')
