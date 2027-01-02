"""Compiled setup values and typed patch operands."""

import re
import struct
from collections.abc import Generator, Iterator
from enum import IntEnum

from . import binary_format, counters, inputs, midi_endpoints, models, relay_outputs
from .compiler_inputs import instrument_from_source
from .compiler_wire import DOCUMENT_VERSION

HEADER = struct.Struct('<4sH')
DEFINITION = struct.Struct('<64sBhhh')
READ = struct.Struct('<BBHhhhh32sBB2x')
DESTINATION = struct.Struct('<32sBB')
CONDITIONAL = struct.Struct('<HH')
COMPARISONS = ('equal', 'below', 'above', 'at_most', 'at_least')


class Source(IntEnum):
    integer = 0
    boolean = 1
    named = 2
    counter = 3
    cc7 = 4
    cc14 = 5
    program = 6
    trigger = 7
    destination = 8


class ValueCompiler:
    def __init__(
        self,
        setup: models.Setup,
        target: models.Target,
        definitions: dict[str, models.ValueDefinition],
        counter_definitions: dict[str, models.Counter],
    ) -> None:
        self.setup = setup
        self.target = target
        self.definitions = definitions
        self.counters = counter_definitions
        self.uses_labels = False
        self.label_controllers: dict[str, dict[str, int]] = {}

    def assignment(self, action: models.ValueAction) -> tuple[int, bytes]:
        index, definition = self.named(action.target)
        flag = isinstance(definition.initial, bool)
        payload = struct.pack('<H', index)
        if action.operation == 'toggle' and not flag:
            raise ValueError(f'{action.target!r} is an integer and cannot be toggled')
        if action.operation == 'set':
            assert action.value is not None
            expected = definition_range(definition)
            read, actual = self.operand(action.value, limits=expected, wrap=True)
            if actual != flag:
                raise ValueError(f'assignment to {action.target!r} has the wrong type')
            if (
                isinstance(action.value, int)
                and not actual
                and not expected[0] <= action.value <= expected[1]
            ):
                raise ValueError(f'assignment to {action.target!r} is out of range')
            payload += read
        return ('set', 'toggle', 'reset').index(action.operation), payload

    def message(
        self,
        source: Source,
        output: str,
        channel: int,
        controller: int,
        value: models.ValueRead,
    ) -> tuple[int, bytes]:
        read, flag = self.operand(value, destination=source, limits=midi_range(source))
        if flag:
            raise ValueError('MIDI messages require an integer value')
        self.endpoint(output)
        return source - Source.cc7, DESTINATION.pack(
            output.encode(), channel, controller
        ) + read

    def condition(
        self, value: models.Condition | models.ValueOperand, depth: int = 0
    ) -> bytes:
        if depth >= 8:
            raise ValueError('conditions may be nested at most eight levels')
        if not isinstance(value, models.Condition):
            read, flag = self.operand(value)
            if not flag:
                raise ValueError('conditions require a flag or comparison')
            return b'\x00' + read
        if value.known is not None:
            return b'\x01' + self.operand(value.known)[0]
        if value.not_ is not None:
            return b'\x07' + self.condition(value.not_, depth + 1)
        for opcode, children in ((8, value.all), (9, value.any)):
            if children is not None:
                return bytes((opcode, len(children))) + b''.join(
                    self.condition(c, depth + 1) for c in children
                )
        assert value.left is not None
        left, flag = self.operand(value.left)
        for opcode, name in enumerate(COMPARISONS, start=2):
            if (right := getattr(value, name)) is not None:
                encoded, right_flag = self.operand(right)
                if flag != right_flag or (flag and name != 'equal'):
                    raise ValueError('comparison operands have incompatible types')
                return bytes((opcode,)) + left + encoded
        raise AssertionError('condition has no predicate')

    def operand(
        self,
        value: models.ValueOperand,
        *,
        destination: Source | None = None,
        limits: tuple[int, int] | None = None,
        wrap: bool = False,
    ) -> tuple[bytes, bool]:
        if not isinstance(value, models.ValueRead):
            flag = isinstance(value, bool)
            kind = Source.boolean if flag else Source.integer
            return READ.pack(kind, 0, int(value) & 65535, 0, 0, 0, 0, b'', 0, 0), flag
        index = channel = controller = 0
        output = ''
        boolean = False
        if value.read == 'destination':
            if destination is None:
                raise ValueError('destination can only be read by a MIDI message')
            kind, domain = Source.destination, midi_range(destination)
        elif value.read == 'trigger':
            kind, domain = Source.trigger, (0, 127)
        elif value.read is not None:
            index, definition = self.named(value.read)
            boolean = isinstance(definition.initial, bool)
            kind, domain = Source.named, definition_range(definition)
        elif value.counter is not None:
            if value.counter not in self.counters:
                raise ValueError(f'unknown counter {value.counter!r}')
            counter = self.counters[value.counter]
            index = list(self.counters).index(value.counter)
            kind, domain = Source.counter, (counter.minimum, counter.maximum)
        else:
            kind, output, channel, controller = self.midi_route(value)
            domain = midi_range(kind)
        fallback = value.unknown
        if fallback is not None and (
            boolean != isinstance(fallback, bool)
            or not domain[0] <= fallback <= domain[1]
        ):
            raise ValueError('fallback does not fit the source type or range')
        flags = 8 if fallback is not None else 0
        if value.add is not None:
            if boolean:
                raise ValueError('a flag cannot be stepped')
            minimum, maximum = domain if limits is None else limits
            low = minimum if value.minimum is None else value.minimum
            high = maximum if value.maximum is None else value.maximum
            if not minimum <= low <= high <= maximum:
                raise ValueError(f'step bounds must fit the range {minimum}..{maximum}')
            flags |= (
                1
                | (2 if value.minimum is not None else 0)
                | (4 if value.maximum is not None else 0)
            )
            if value.boundary == 'wrap':
                if not wrap:
                    raise ValueError('wrapping requires a named assignment')
                flags |= 16
        return (
            READ.pack(
                kind,
                flags,
                index,
                value.add or 0,
                value.minimum or 0,
                value.maximum or 0,
                fallback or 0,
                output.encode(),
                channel,
                controller,
            ),
            boolean,
        )

    def named(self, name: str) -> tuple[int, models.ValueDefinition]:
        if name not in self.definitions:
            raise ValueError(f'unknown named value {name!r}')
        return list(self.definitions).index(name), self.definitions[name]

    def endpoint(self, output: str) -> models.MidiEndpoint:
        for endpoint in self.target.midi_endpoints:
            if (
                endpoint.output
                and endpoint.name == output
                and midi_endpoints.enabled(endpoint, self.setup)
            ):
                return endpoint
        raise ValueError(f'unavailable MIDI output {output!r}')

    def midi_route(self, value: models.ValueRead) -> tuple[Source, str, int, int]:
        alias = value.instrument
        output, channel = value.output, value.channel
        controller = value.controller
        if alias is None and (
            isinstance(controller, str) or output is None or channel is None
        ):
            if len(self.setup.instruments) != 1:
                raise ValueError(
                    'MIDI value read requires an instrument or output and channel'
                )
            alias = next(iter(self.setup.instruments))
        if alias is not None:
            if alias not in self.setup.instruments:
                raise ValueError(f'unknown instrument {alias!r}')
            instrument = instrument_from_source(alias, self.setup.instruments[alias])
            output = instrument.output if output is None else output
            channel = instrument.channel if channel is None else channel
            if isinstance(controller, str):
                if controller not in instrument.controllers:
                    raise ValueError(f'unknown controller {controller!r} on {alias!r}')
                controller = instrument.controllers[controller]
        assert output is not None and channel is not None
        self.endpoint(output)
        if controller is None:
            return Source.program, output, channel, 0
        assert isinstance(controller, int)
        kind = Source.cc14 if value.resolution == 14 else Source.cc7
        if kind == Source.cc14 and (controller > 31 or controller in (0, 6)):
            raise ValueError('fine CC requires a continuous MSB controller in 1..31')
        return kind, output, channel, controller

    def label(self, marker: str) -> str:
        self.uses_labels = True
        if marker.startswith('value:'):
            self.named(marker[6:])
            return '{' + marker + '}'
        pieces = marker.split(':')
        if len(pieces) not in (3, 4):
            raise ValueError(f'invalid value display field {marker!r}')
        _, alias, parameter, *components = pieces
        if components not in ([], ['14']) or parameter == 'program' and components:
            raise ValueError(f'invalid value display field {marker!r}')
        definition = (
            models.ValueRead(instrument=alias, program=True)
            if parameter == 'program'
            else models.ValueRead(
                instrument=alias,
                controller=parameter,
                resolution=14 if components else 7,
            )
        )
        kind, output, channel, controller = self.midi_route(definition)
        if kind != Source.program:
            self.label_controllers.setdefault(alias, {})[parameter] = controller
        endpoint = self.endpoint(output)
        return f'{{midi:{endpoint.route:02x}{channel:02x}{controller:02x}{kind:02x}}}'

    def label_template(self, text: str) -> str:
        return LABELS.sub(lambda m: self.label(m[0][1:-1]), text)

    def sample_template(self, text: str, digit: str, flag: str) -> str:
        def substitute(match: re.Match[str]) -> str:
            source, argument = match.groups()
            if source == 'value':
                _, definition = self.named(argument)
                if isinstance(definition.initial, bool):
                    return flag
                low, high = definition_range(definition)
                if low < 0 and len(str(low)) >= len(str(high)):
                    return '-' + digit * len(str(-low))
                return digit * len(str(high))
            if flag == '?':
                return flag
            kind = Source(int(argument[6:], 16))
            return digit * len(str(midi_range(kind)[1]))

        return LABELS.sub(substitute, text)


def definition_range(value: models.ValueDefinition) -> tuple[int, int]:
    if isinstance(value.initial, bool):
        return 0, 1
    assert value.minimum is not None and value.maximum is not None
    return value.minimum, value.maximum


def midi_range(source: Source) -> tuple[int, int]:
    if source == Source.program:
        return 1, 128
    return 0, 16383 if source == Source.cc14 else 127


def pack(definitions: dict[str, models.ValueDefinition], *, used: bool) -> bytes:
    if not definitions and not used:
        return b''
    if len(definitions) > 65535:
        raise ValueError('too many named values')
    records = []
    for name, value in definitions.items():
        valid_name(name)
        records.append(
            DEFINITION.pack(
                name.encode(),
                isinstance(value.initial, bool),
                value.initial,
                *definition_range(value),
            )
        )
    return HEADER.pack(b'CVAL', len(records)) + b''.join(records)


def section_end(data: bytes, cursor: int) -> int:
    if data[cursor : cursor + 4] != b'CVAL':
        return cursor
    if len(data) < cursor + HEADER.size:
        raise binary_format.DocumentFormatError('truncated values section')
    _, count = HEADER.unpack_from(data, cursor)
    end = cursor + HEADER.size + count * DEFINITION.size
    if end > len(data):
        raise binary_format.DocumentFormatError('truncated value definitions')
    return end


def estimate_ram(definitions: dict[str, models.ValueDefinition]) -> int:
    if not definitions:
        return 0
    # ARM allocator charges eight-byte-aligned buffers, an eight-byte
    # allocation header and one 48-byte table node for the current setup.
    return 56 + ((2 * len(definitions) + 7) & ~7)


def sources(patches: dict[str, object]) -> tuple[set[str], set[str]]:
    """Find named value and counter references in authored patches."""
    named: set[str] = set()
    counter_names: set[str] = set()
    pending = list(patches.values())
    while pending:
        patch = pending.pop()
        if isinstance(patch, list):
            pending.extend(patch)
        if not isinstance(patch, dict):
            continue
        if isinstance(read := patch.get('read'), str) and read not in (
            'destination',
            'trigger',
        ):
            named.add(read)
        if patch.get('operation') in ('set', 'toggle', 'reset') and isinstance(
            target := patch.get('target'), str
        ):
            named.add(target)
        if isinstance(counter := patch.get('counter'), str):
            counter_names.add(counter)
        for field in ('name', 'switch_label', 'scene_status', 'status'):
            if isinstance(label := patch.get(field), str):
                named.update(m[2] for m in LABELS.finditer(label) if m[1] == 'value')
        pending.extend(patch.values())
    return named, counter_names


def unpack(data: bytes, cursor: int) -> dict[str, models.ValueDefinition]:
    end = section_end(data, cursor)
    if end == cursor:
        return {}
    result = {}
    for address in range(cursor + HEADER.size, end, DEFINITION.size):
        raw, boolean, initial, minimum, maximum = DEFINITION.unpack_from(data, address)
        try:
            name = text_field(raw)
            valid_name(name)
            if name in result or boolean > 1:
                raise ValueError('duplicate or invalid named value')
            if boolean and (minimum, maximum) == (0, 1) and initial in (0, 1):
                result[name] = models.ValueDefinition(initial=bool(initial))
            elif boolean:
                raise ValueError('invalid flag definition')
            else:
                result[name] = models.ValueDefinition(
                    initial=initial, minimum=minimum, maximum=maximum
                )
        except ValueError as error:
            raise binary_format.DocumentFormatError(str(error)) from error
    return result


def definition_offsets(data: bytes, input_offset: int) -> tuple[int, int]:
    labels = inputs.unpack(data, input_offset)
    relay_offset = input_offset + inputs.HEADER.size + len(labels) * inputs.RECORD.size
    counter_offset = relay_outputs.section_end(data, relay_offset)
    return counter_offset, counters.section_end(data, counter_offset)


def requires_values(data: bytes) -> bool:
    """Identify a compiled setup that requires runtime value support."""
    from . import resolved

    if b'CVAL' not in data:
        return False
    if data.startswith(binary_format.MAGIC):
        data = binary_format.core(data)
    if data[:4] != b'CSW1':
        return False
    try:
        version = struct.unpack_from('<H', data, 4)[0]
        if version < DOCUMENT_VERSION:
            return False
        _, _, input_offset = resolved._sections(data)
        _, cursor = definition_offsets(data, input_offset)
        if section_end(data, cursor) == cursor:
            return False
        unpack(data, cursor)
        return True
    except (struct.error, IndexError) as error:
        raise binary_format.DocumentFormatError('invalid values section') from error


def condition_reads(data: bytes | bytearray, start: int, end: int) -> Iterator[int]:
    """Visit operand offsets in a valid prefix condition."""
    if (yield from _condition_reads_end(data, start, end, 0)) != end:
        raise binary_format.DocumentFormatError('trailing condition bytes')


def read_offsets(node: bytes | bytearray) -> Iterator[int]:
    if node[0] == 22 and node[1] == 0:
        yield 6
    elif node[0] == 23:
        yield 4 + DESTINATION.size
    elif node[0] == 24:
        yield from condition_reads(node, 4 + CONDITIONAL.size, len(node))


def decode_operand(
    data: bytes,
    address: int,
    definitions: dict[str, models.ValueDefinition],
    counter_names: list[str],
) -> object:
    kind, flags, index, add, low, high, fallback, output, channel, controller = (
        READ.unpack_from(data, address)
    )
    if kind == Source.integer:
        return index if index < 32768 else index - 65536
    if kind == Source.boolean:
        return bool(index)
    result: dict[str, object]
    if kind == Source.named and index < len(definitions):
        name = list(definitions)[index]
        result = {'read': name}
        if isinstance(definitions[name].initial, bool):
            fallback = bool(fallback)
    elif kind == Source.counter and index < len(counter_names):
        result = {'counter': counter_names[index]}
    elif kind in (Source.cc7, Source.cc14, Source.program):
        result = {'output': text_field(output), 'channel': channel}
        if kind == Source.program:
            result['program'] = True
        else:
            result['controller'] = controller
            if kind == Source.cc14:
                result['resolution'] = 14
    elif kind in (Source.trigger, Source.destination):
        result = {'read': Source(kind).name}
    else:
        raise binary_format.DocumentFormatError('unknown value operand source')
    for mask, name, value in (
        (1, 'add', add),
        (2, 'minimum', low),
        (4, 'maximum', high),
        (8, 'unknown', fallback),
        (16, 'boundary', 'wrap'),
    ):
        if flags & mask:
            result[name] = value
    return result


def decode_condition(
    data: bytes,
    cursor: int,
    end: int,
    definitions: dict[str, models.ValueDefinition],
    counter_names: list[str],
) -> object:
    # Validate length and bounded nesting before the recursive decoder.
    list(condition_reads(data, cursor, end))

    def condition() -> object:
        nonlocal cursor
        opcode = data[cursor]
        cursor += 1
        if opcode <= 6:
            left = decode_operand(data, cursor, definitions, counter_names)
            cursor += READ.size
            if opcode == 0:
                return left
            if opcode == 1:
                return {'known': left}
            right = decode_operand(data, cursor, definitions, counter_names)
            cursor += READ.size
            return {'left': left, COMPARISONS[opcode - 2]: right}
        if opcode == 7:
            return {'not': condition()}
        count = data[cursor]
        cursor += 1
        return {'all' if opcode == 8 else 'any': [condition() for _ in range(count)]}

    return condition()


def text_field(raw: bytes) -> str:
    name, separator, tail = raw.partition(b'\0')
    if not separator or any(tail):
        raise binary_format.DocumentFormatError('invalid text in values section')
    return name.decode()


def valid_name(name: str) -> None:
    if (
        not 0 < len(name.encode()) < 64
        or name in ('trigger', 'destination')
        or any(ord(c) < 32 or ord(c) == 127 or c in '{}=' for c in name)
    ):
        raise ValueError(f'invalid named value {name!r}')


def _condition_reads_end(
    data: bytes | bytearray, start: int, end: int, depth: int
) -> Generator[int, None, int]:
    # The generator's return value is the cursor past this subtree.
    if depth >= 8 or start >= end:
        raise binary_format.DocumentFormatError('invalid condition nesting or length')
    opcode = data[start]
    cursor = start + 1
    if opcode <= 6:
        operands = 1 if opcode <= 1 else 2
        if cursor + READ.size * operands > end:
            raise binary_format.DocumentFormatError('truncated condition operand')
        for _ in range(operands):
            yield cursor
            cursor += READ.size
    elif opcode == 7:
        cursor = yield from _condition_reads_end(data, cursor, end, depth + 1)
    elif opcode in (8, 9) and cursor < end and data[cursor]:
        count = data[cursor]
        cursor += 1
        for _ in range(count):
            cursor = yield from _condition_reads_end(data, cursor, end, depth + 1)
    else:
        raise binary_format.DocumentFormatError('invalid condition opcode')
    return cursor


LABELS = re.compile(r'(?<!\{)\{(value|midi):([^{}]+)\}(?!\})')
