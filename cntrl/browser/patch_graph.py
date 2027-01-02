"""Compile the executable patch graph, including bindings and presentation metadata."""

import re
import struct
from collections.abc import Mapping
from functools import cached_property
from pathlib import Path
from typing import cast

from pydantic import BaseModel, ValidationError

from .. import source_files
from . import (
    banked,
    device_settings,
    display,
    graphics,
    inputs,
    midi_endpoints,
    midi_messages,
    models,
    page_settings,
    relay_outputs,
    values,
)
from .compiler_errors import (
    CompilationError,
    validation_errors,
)
from .compiler_inputs import (
    instrument_from_source,
    join_tables,
    resolve_controller,
)
from .compiler_wire import (
    BINDING_HOOKS_OFFSET,
    BINDING_RECORD_SIZE,
    BINDING_SHIFTED_OFFSET,
    GESTURE_EVENTS,
    GESTURE_TIMINGS,
    GESTURES,
    GRAPH,
    LOOPER_ACTIONS,
    NAMED,
    SHIFTED_ACTIONS,
    STATE_OPERATIONS,
    SWITCH,
    SWITCH_HOOKS,
    fixed_text,
    optional_byte,
    switch_mode,
)


def normalize_patch(value: object) -> models.Patch:
    """Parse a patch operation or a named patch reference."""
    return models.patch_adapter.validate_python(value)


def expand_instrument_patches(show: models.Setup) -> models.Setup:
    """Give local definitions unique graph keys before resolving any references."""
    definitions = dict(show.patches)
    for alias, raw in show.instruments.items():
        if not isinstance(raw, dict) or 'patches' not in raw:
            continue
        instrument = instrument_from_source(alias, raw)
        for name, patch in instrument.patches.items():
            path = f'instruments.{alias}.patches.{name}'
            key = f'{alias}.{name}'
            if key in definitions:
                raise CompilationError([f'{path}: duplicate patch name {key!r}'])
            try:
                value = normalize_patch(patch)
            except ValidationError as error:
                raise CompilationError(validation_errors(path, error)) from error
            definitions[key] = scoped_patch(
                value, alias, show.instruments, path
            ).model_dump(exclude_unset=True)
    return show.model_copy(update={'patches': definitions})


def scoped_patch(
    value: models.Patch, alias: str, instruments: Mapping[str, object], path: str
) -> models.Patch:
    """Qualify actions while leaving labels and program names alone."""

    instrument = routing_instrument(instruments, alias, path)

    def qualify(name: str) -> str:
        return f'{alias}.{name}' if name in instrument.patches else name

    def visit(item: object) -> object:
        if isinstance(item, list):
            return [visit(v) for v in item]
        if isinstance(item, dict):
            return {k: visit(v) for k, v in item.items()}
        if not isinstance(item, BaseModel):
            return item
        if (
            isinstance(item, models.ProgramChange)
            and item.instrument is not None
            and item.instrument != alias
        ):
            return scoped_patch(item, item.instrument, instruments, path)
        updates: dict[str, object] = {
            k: visit(v)
            for k in item.model_fields_set
            if k != 'scene'
            and isinstance(v := getattr(item, k), (BaseModel, dict, list))
        }
        if isinstance(item, models.Reference) and not item.document:
            updates['patch'] = qualify(item.patch)
        elif isinstance(item, models.Derived):
            updates['parent'] = qualify(item.parent)
        elif isinstance(item, models.Scene):
            updates['scene'] = {
                k: qualify(v) if isinstance(v, str) else visit(v)
                for k, v in item.scene.items()
            }
        elif isinstance(item, (models.OutputMessage, models.ProgramChange)):
            routes = (
                instruments
                if isinstance(item, models.ControlChange)
                and item.instrument is not None
                else {alias: instrument}
            )
            item = resolve_midi_routing(item, routes, path)
        return item.model_copy(update=updates)

    return cast(models.Patch, visit(value))


def binding_map_path(path: str) -> str:
    end = max(path.rfind('.bindings.'), path.rfind('.scene.'))
    return path[:end] if end >= 0 else ''


def display_template(
    text: str,
    properties: dict[str, str],
    path: str,
    value_compiler: values.ValueCompiler,
) -> str:
    if '\uf000' in text or any('\uf000' in v for v in properties.values()):
        raise CompilationError([f'{path}: reserved display character'])

    def expand(match: re.Match[str]) -> str:
        token = match[0]
        if token in ('{{', '}}'):
            return token[0]
        field = token[1:-1]
        if field == 'tempo':
            return '\uf000'
        if field.startswith('counters.'):
            return token
        if field.startswith(('value:', 'midi:')):
            try:
                return value_compiler.label(field)
            except ValueError as error:
                raise CompilationError([f'{path}: {error}']) from error
        if field in properties:
            return properties[field]
        raise CompilationError(
            [f'{path}: unknown or malformed template field {token!r}']
        )

    return re.sub(r'{{|}}|\{[^{}]+\}|\{', expand, text)


def routing_instrument(
    instruments: Mapping[str, object], alias: str, path: str
) -> models.Instrument:
    if alias not in instruments:
        raise CompilationError(
            [f'{path}.instrument: unknown or invalid instrument {alias!r}']
        )
    try:
        return instrument_from_source(alias, instruments[alias])
    except ValidationError as error:
        raise CompilationError(
            validation_errors(f'instruments.{alias}', error)
        ) from error


def resolve_patch_routing(
    value: models.Patch, show: models.Setup, path: str
) -> models.Patch:
    if isinstance(value, models.ProgramChange) and value.bindings:
        if value.instrument is None:
            # Infer the route on the entry message, keeping the binding scope implicit.
            return value
        return scoped_patch(value, value.instrument, show.instruments, path)
    return resolve_midi_routing(value, show.instruments, path)


def resolve_midi_routing[T: BaseModel](
    value: T, instruments: Mapping[str, object], path: str
) -> T:
    if isinstance(value, models.ControlChange):
        try:
            value = cast(T, resolve_controller(value, instruments, path))
        except ValueError as error:
            raise CompilationError([str(error)]) from error
    if isinstance(value, models.ProgramChange) and value.instrument is None:
        if len(instruments) != 1:
            raise CompilationError(
                [
                    f'{path}: program requires exactly one instrument '
                    'or an explicit instrument'
                ]
            )
        return value.model_copy(update={'instrument': next(iter(instruments))})
    if isinstance(value, models.OutputMessage):
        missing = []
        if value.output is None:
            missing.append('output')
        if isinstance(value, models.ChannelMessage) and value.channel is None:
            missing.append('channel')
        if missing:
            if len(instruments) != 1:
                raise CompilationError(
                    [
                        f'{path}: missing {", ".join(missing)} '
                        'requires exactly one instrument'
                    ]
                )
            instrument = routing_instrument(instruments, next(iter(instruments)), path)
            return value.model_copy(update={k: getattr(instrument, k) for k in missing})
    return value


def resolve_derivation(
    value: models.Patch,
    definitions: dict[str, object],
    path: str,
    parents: tuple[str, ...] = (),
) -> models.ConcretePatch:
    if isinstance(value, models.Sequence):
        return value.model_copy(
            update={
                'patches': [
                    resolve_derivation(p, definitions, path, parents)
                    for p in value.patches
                ]
            }
        )
    if not isinstance(value, models.Derived):
        return value
    key = value.parent
    if key in parents:
        raise CompilationError(
            [f'{path}: parent cycle: {" -> ".join((*parents, key))}']
        )
    if key not in definitions:
        raise CompilationError([f'{path}: unknown parent {key!r}'])
    try:
        parent = resolve_derivation(
            normalize_patch(definitions[key]), definitions, path, (*parents, key)
        )
        fields = parent.model_dump(exclude_unset=True) | (value.model_extra or {})
        if isinstance(fields.get('midi'), dict):
            fields['midi'] = (parent.midi or {}) | fields['midi']
        merged = type(parent).model_validate(fields)
    except ValidationError as error:
        raise CompilationError(validation_errors(path, error)) from error
    return resolve_derivation(merged, definitions, path, (*parents, key))


class PatchCompiler:
    """Resolve the single Patch graph once, before serializing executable nodes."""

    def __init__(
        self,
        show: models.Setup,
        profiles: dict[tuple[str, str], models.InstrumentProfile],
        entries: list[models.TablePatch],
        instruments: dict[str, models.Instrument],
        target: models.Target,
        errors: list[str],
        documents: dict[str, object],
        *,
        source_snapshots: dict[Path, bytes] | None = None,
    ) -> None:
        self.show, self.profiles, self.entries, self.instruments = (
            show,
            profiles,
            entries,
            instruments,
        )
        self.target, self.errors, self.documents = target, errors, documents
        self.source_snapshots = source_snapshots
        self.binding_images: list[str] = []
        self.counters = dict(show.counters)
        self.value_definitions = dict(show.values)
        self.value_compiler = values.ValueCompiler(
            show, target, self.value_definitions, self.counters
        )
        self.values: list[models.ConcretePatch] = []
        self.nodes: list[bytes] = []
        self.paths: list[str] = []
        self.labels: list[str] = []
        self.children: dict[int, list[int]] = {}
        self.named: dict[str, int] = {}
        self.multistates: dict[str, int] = {}
        self.inline_cycles: list[int] = []
        self.programs: dict[
            int, tuple[bytes, int, str | None, str | None, display.DisplayPatch]
        ] = {}
        self.browser: list[tuple[int, str, str]] = []
        self.derivations: dict[int, dict[str, object]] = {}
        self.program_metadata: dict[int, dict[str, object]] = {}
        self.program_names: dict[
            tuple[str, str, int, int | None], list[str | None]
        ] = {}
        self.binding_assignments: list[
            tuple[str, models.SwitchAssignment, int, int]
        ] = []

    def multistate_node(self, name: str, path: str) -> int:
        if name not in self.show.multistates:
            raise CompilationError([f'{path}: unknown multistate {name!r}'])
        if name not in self.multistates:
            self.multistates[name] = -1
            definition = self.show.multistates[name]
            steps = (
                definition
                if isinstance(definition, list)
                else list(definition.transitions.values())
            )
            node = self.add(
                models.Sequence(patches=steps),
                f'multistates.{name}',
                name,
            )
            if isinstance(definition, models.StateTransitions):
                if (
                    definition.source == 'looper'
                    and self.show.page_settings.looper is None
                ):
                    self.errors.append(
                        f'{path}: looper source requires page_settings.looper'
                    )
                states = models.SOURCE_STATES[definition.source]
                # Sequence children remain available for resource checks. The trailing
                # state IDs select just one of them when the trigger is dispatched.
                source = list(models.SOURCE_STATES).index(definition.source) + 1
                payload = self.nodes[node][4:] + bytes(
                    states.index(k) for k in definition.transitions
                )
                self.nodes[node] = (
                    struct.pack('<BBH', 5, source, len(payload)) + payload
                )
            self.multistates[name] = node
        index = self.multistates[name]
        if index < 0:
            raise CompilationError([f'{path}: recursive multistate {name!r}'])
        return index

    def switch_action(self, binding: models.SwitchBinding, path: str) -> int:
        if isinstance(binding.steps, str):
            return self.multistate_node(binding.steps, path + '.steps')
        if binding.steps is not None:
            index = self.add(models.Sequence(patches=binding.steps), path + '.steps')
            self.inline_cycles.append(index)
            return index
        assert binding.on is not None
        return self.add(binding.on, path + '.on')

    def parse(
        self,
        raw: object,
        path: str,
        name: str | None = None,
        *,
        default_instrument: str | None = None,
    ) -> int | None:
        if path.startswith('patch_lists.') and type(raw) is int:
            raw = {'program': raw}
        try:
            raw = models.infer_patch_type(raw)
        except ValueError as error:
            self.errors.append(f'{path}: {error}')
            return None
        if (
            isinstance(raw, dict)
            and 'name' in raw
            and raw.keys() <= {'name', 'instrument', 'bank'}
        ):
            self.errors.append(
                f'{path}: name is a label. Use program for an instrument program '
                'or patch for a named patch'
            )
            return None
        try:
            value = normalize_patch(raw)
        except ValidationError as error:
            self.errors.extend(validation_errors(path, error))
            return None
        if default_instrument is not None:
            value = scoped_patch(value, default_instrument, self.instruments, path)
        return self.add(value, path, name)

    def add(self, value: models.Patch, path: str, name: str | None = None) -> int:
        value = resolve_patch_routing(value, self.show, path)
        if isinstance(value, models.Derived):
            concrete = resolve_derivation(value, self.show.patches, path)
            index = self.add(concrete, path, name)
            metadata: dict[str, object] = {
                '_derived': {'parent': value.parent, **(value.model_extra or {})}
            }
            entry = index
            while self.nodes[entry][0] in (10, 12):
                entry = self.children[entry][0]
            if entry in self.programs:
                metadata['_derived_program'] = self.nodes[entry][4:].hex()
            self.derivations[index] = metadata
            return index
        for key in ('name', 'display_name'):
            if (text := getattr(value, key)) is not None:
                fixed_text(
                    text, 64, self.target, path + '.' + key, self.errors, unicode=True
                )
        index = len(self.nodes)
        self.nodes.append(b'')
        self.values.append(value)
        self.paths.append(path)
        if isinstance(value, models.Scene):
            default_label = 'scene'
        elif isinstance(value, models.Sequence):
            default_label = 'sequence'
        elif isinstance(value, models.Reference):
            default_label = 'reference'
        elif isinstance(
            value,
            (
                models.Brightness,
                models.UsbMidiInterface,
                models.GlobalSetting,
                models.Navigation,
                models.Shift,
            ),
        ):
            default_label = 'state'
        elif isinstance(
            value,
            (
                models.StockFirmware,
                models.PlayMidiFile,
                models.RecordMidiFile,
                models.FinishMidiFile,
                models.MidiRecorder,
                models.MidiLooperAction,
                models.MidiStream,
                models.Relay,
                models.Keyboard,
                models.ScrollCounter,
                models.TapTempo,
                models.Conditional,
                models.ValueAction,
            ),
        ):
            default_label = value.operation
        else:
            default_label = value.type
        self.labels.append(value.display_name or value.name or name or default_label)
        if value.midi is not None:
            child = self.add(
                value.model_copy(update={'midi': None}), path + '.entry', name
            )
            self.nodes[index] = struct.pack('<BBHH', 12, 0, 2, child)
            self.children[index] = [child]
            return index
        if isinstance(value, models.Scene) and value.bindings is not None:
            raise CompilationError([f'{path}: use scene to assign Scene switches'])
        if (
            isinstance(value, models.Scene)
            or value.bindings is not None
            or value.navigation is not None
        ):
            if not self.target.max_switches:
                self.errors.append(f'{path}.bindings: target has no switch engine')
            if isinstance(value, models.Scene):
                entry = models.Sequence(patches=value.patches)
            else:
                entry = value.model_copy(
                    update={
                        'bindings': None,
                        'binding_view': None,
                        'navigation': None,
                        'scene_status': None,
                    }
                )
            child = self.add(
                entry,
                path + '.entry',
                self.labels[index] if isinstance(value, models.Scene) else name,
            )
            cleanup = (
                self.add(value.cleanup, path + '.cleanup')
                if isinstance(value, models.Scene) and value.cleanup is not None
                else None
            )
            payload = self.compile_bindings(value, child, path, cleanup)
            inheritance = list(models.Inherits).index(value.inherits)
            self.nodes[index] = (
                struct.pack('<BBH', 10, inheritance, len(payload)) + payload
            )
            self.children[index] = [child]
            return index
        flags = 0
        if isinstance(value, models.Banked):
            local = {}
            templates = {}
            for key, raw in value.patches.items():
                context = f'{path}.patches.{key}'
                try:
                    page = resolve_derivation(
                        normalize_patch(raw), self.show.patches, context
                    )
                except ValidationError as error:
                    self.errors.extend(validation_errors(context, error))
                    continue
                page = page.model_copy(
                    update={
                        'style': page.style or value.style,
                        'binding_view': page.binding_view or value.binding_view,
                    }
                )
                child = self.add(page, context)
                if self.nodes[child][0] != 10:
                    self.errors.append(f'{context}: bank preset pages need bindings')
                local[key] = child
                templates[key] = page
            empty: dict[str | None, int] = {}
            for number in range(value.bank_count):
                bank = value.banks.get(number, {})
                if all(
                    p in bank
                    for p in range(value.page_counts.get(number, value.page_count))
                ):
                    continue
                key = bank[min(bank)] if bank else None
                if key not in empty and (key is None or key in templates):
                    empty[key] = self.add(
                        banked.empty_page(value, templates.get(key), self.target),
                        f'{path}.empty.{number}',
                    )
            self.children[index] = list(local.values()) + list(empty.values())
            flags = value.page_count
            kind, payload = 17, b''
            try:
                payload = banked.definition(value, local, empty, self.show, self.target)
            except ValueError as error:
                self.errors.append(f'{path}: {error}')
        elif isinstance(value, models.CounterMessage):
            if value.counter not in self.counters:
                self.errors.append(f'{path}: unknown counter {value.counter!r}')
            if value.output not in self.target.outputs:
                self.errors.append(f'{path}: unavailable output {value.output!r}')
            assert value.output is not None and value.channel is not None
            kind, payload = (
                16,
                struct.pack(
                    '<H32sBBB',
                    list(self.counters).index(value.counter)
                    if value.counter in self.counters
                    else 0,
                    fixed_text(
                        value.output, 32, self.target, path + '.output', self.errors
                    ),
                    value.channel,
                    ('none', 'increase', 'decrease').index(value.change),
                    value.wrap,
                ),
            )
        elif isinstance(value, models.ScrollCounter):
            if value.counter not in self.counters:
                self.errors.append(f'{path}: unknown counter {value.counter!r}')
            kind, payload = (
                14,
                struct.pack(
                    '<HB',
                    list(self.counters).index(value.counter)
                    if value.counter in self.counters
                    else 0,
                    value.direction == 'backward',
                ),
            )
        elif isinstance(value, models.MidiStream):
            reference = value.stream
            if reference.startswith('system/'):
                valid = reference[7:] in (self.show.midi or {})
            else:
                valid = any(reference in (p.midi or {}) for p in self.values)
                valid = valid or any(
                    reference
                    in (
                        resolve_derivation(
                            normalize_patch(p), self.show.patches, path
                        ).midi
                        or {}
                    )
                    for p in self.show.patches.values()
                )
            if not valid:
                self.errors.append(f'{path}.stream: unknown MIDI stream {reference!r}')
            kind, payload = (
                13,
                struct.pack(
                    '<72sB',
                    fixed_text(
                        reference, 72, self.target, path + '.stream', self.errors
                    ),
                    value.enabled,
                ),
            )
        elif isinstance(value, models.Keyboard):
            if 'usb-hid-keyboard' not in self.target.functions:
                self.errors.append(f'{path}: USB HID keyboard unavailable on target')
            keys = bytes(sorted(set(value.keys))).ljust(6, b'\0')
            kind, payload = 20, bytes((value.action == 'press', value.modifiers)) + keys
        elif isinstance(value, models.Relay):
            if value.relay not in self.target.relay_outputs:
                self.errors.append(f'{path}.relay: unsupported contact {value.relay!r}')
            kind, payload = (
                11,
                struct.pack(
                    '<32sBI',
                    fixed_text(
                        value.relay, 32, self.target, path + '.relay', self.errors
                    ),
                    relay_outputs.ACTIONS.index(value.action),
                    round((value.duration or 0) * 1000),
                ),
            )
        elif isinstance(value, models.Delay):
            kind, payload = 7, struct.pack('<I', round(value.duration * 1000))
        elif isinstance(value, models.MidiRecorder):
            kind = 21
            payload = (
                bytes((value.switches, (None, 'left', 'right').index(value.extend)))
                + self.midi_playback(value, path)
                + self.midi_recording(value, path)
            )
        elif isinstance(value, models.PlayMidiFile):
            kind, payload = 8, self.midi_playback(value, path)
        elif isinstance(value, models.MidiLooperAction):
            if self.show.page_settings.looper is None:
                self.errors.append(f'{path}: MIDI looper requires shared configuration')
            kind, payload = (
                15,
                struct.pack(
                    '<B96s',
                    LOOPER_ACTIONS.index(value.action),
                    value.filename.encode('ascii'),
                ),
            )
        elif isinstance(value, models.RecordMidiFile):
            kind, payload = 9, self.midi_recording(value, path)
        elif isinstance(value, models.FinishMidiFile):
            kind, flags, payload = 9, 1, b''
        elif isinstance(value, models.ProgramChange):
            if isinstance(value.program, models.ValueRead):
                kind, flags, payload = self.value_message(value, value.program, path)
            else:
                kind, payload = 1, self.program(value, index, path)
        elif isinstance(value, models.ChannelProgramChange) and isinstance(
            value.program, models.ValueRead
        ):
            kind, flags, payload = self.value_message(value, value.program, path)
        elif isinstance(value, models.ControlChange) and isinstance(
            value.value, models.ValueRead
        ):
            kind, flags, payload = self.value_message(value, value.value, path)
        elif isinstance(value, models.ValueAction):
            try:
                flags, payload = self.value_compiler.assignment(value)
            except ValueError as error:
                raise CompilationError([f'{path}: {error}']) from error
            kind = 22
        elif isinstance(value, models.Conditional):
            try:
                condition = self.value_compiler.condition(value.condition)
            except ValueError as error:
                raise CompilationError([f'{path}.condition: {error}']) from error
            then = self.add(value.then, path + '.then')
            otherwise = (
                self.add(value.else_, path + '.else')
                if value.else_ is not None
                else 65535
            )
            self.children[index] = [c for c in (then, otherwise) if c != 65535]
            kind, payload = 24, values.CONDITIONAL.pack(then, otherwise) + condition
        elif isinstance(value, models.Sequence):
            kind = 5
            children = [
                self.add(p, f'{path}.patches[{i}]') for i, p in enumerate(value.patches)
            ]
            self.children[index] = children
            payload = struct.pack('<H', len(children)) + b''.join(
                struct.pack('<H', c) for c in children
            )
        elif isinstance(value, models.Reference):
            kind = 6
            setup_names = sorted(self.documents, key=str.lower)
            setup_index = next(
                (
                    i
                    for i, n in enumerate(setup_names)
                    if value.document and n.lower() == value.document.lower()
                ),
                65535,
            )
            payload = struct.pack(
                '<H64s',
                setup_index,
                fixed_text(
                    value.patch,
                    64,
                    self.target,
                    path + '.patch',
                    self.errors,
                    unicode=True,
                ),
            )
        elif isinstance(value, models.StockFirmware):
            kind = 4
            try:
                mask = inputs.button_mask(value.exit_buttons, self.target)
            except ValueError as error:
                self.errors.append(f'{path}: {error}')
                mask = 0
            payload = bytes((mask,))
            if 'stock-firmware' not in self.target.functions:
                self.errors.append(f'{path}: stock firmware unavailable on target')
        elif isinstance(value, models.GlobalSetting):
            kind = 18
            try:
                field = device_settings.field_id(value.setting, self.target)
                encoded = (
                    0
                    if value.value is None
                    else device_settings.encode_value(field, value.value, self.target)
                )
                payload = struct.pack('<BBI', field, int(value.value is None), encoded)
            except ValueError as error:
                self.errors.append(f'{path}: {error}')
                payload = bytes(6)
        elif isinstance(
            value,
            (
                models.Brightness,
                models.UsbMidiInterface,
                models.Navigation,
                models.Shift,
                models.TapTempo,
            ),
        ):
            if isinstance(value, models.Shift) and not self.target.max_switches:
                self.errors.append(f'{path}: shift requires target switch support')
            kind = 3
            payload = struct.pack(
                '<BI',
                STATE_OPERATIONS[value.operation],
                int(getattr(value, 'value', 0)),
            )
        else:
            kind = 2
            assert value.output is not None
            if value.output not in self.target.outputs:
                self.errors.append(
                    f'{path}.output: unavailable output {value.output!r}'
                )
            if (
                (isinstance(value, models.ControlChange) and value.resolution == 14)
                or isinstance(value, models.Rpn)
                or (isinstance(value, models.Nrpn) and value.resolution == 7)
            ):
                flags = 10
                data = midi_messages.encode(value)
            elif isinstance(value, models.Nrpn):
                assert value.channel is not None
                flags = 4
                data = b''.join(
                    bytes((0xB0 | (value.channel - 1), c, v))
                    for c, v in (
                        (99, value.parameter >> 7),
                        (98, value.parameter & 127),
                        (6, value.value >> 7),
                        (38, value.value & 127),
                    )
                )
            else:
                flags = {'control-change': 0, 'pitch-bend': 2, 'sysex': 9}.get(
                    value.type, 1
                )
                data = midi_messages.encode(value)
            payload = (
                struct.pack(
                    '<32s',
                    fixed_text(
                        value.output, 32, self.target, path + '.output', self.errors
                    ),
                )
                + data
            )
        if len(payload) > 65535 or index >= 65535:
            self.errors.append(f'{path}: patch exceeds document storage capacity')
        self.nodes[index] = (
            struct.pack('<BBH', kind, flags, min(len(payload), 65535)) + payload
        )
        return index

    def value_message(
        self,
        patch: models.ControlChange
        | models.ProgramChange
        | models.ChannelProgramChange,
        read: models.ValueRead,
        path: str,
    ) -> tuple[int, int, bytes]:
        kind = values.Source.program
        controller = 0
        if isinstance(patch, models.ControlChange):
            kind = values.Source.cc7 if patch.resolution == 7 else values.Source.cc14
            controller = patch.controller_number
        if isinstance(patch, models.ProgramChange):
            if any(v is not None for v in (patch.bank, patch.volume, patch.pan)):
                raise CompilationError(
                    [f'{path}: a dynamic program cannot specify bank, volume or pan']
                )
            assert patch.instrument is not None
            instrument = routing_instrument(
                self.show.instruments, patch.instrument, path
            )
            output, channel = instrument.output, instrument.channel
        else:
            assert patch.output is not None and patch.channel is not None
            output, channel = patch.output, patch.channel
        try:
            flags, payload = self.value_compiler.message(
                kind, output, channel, controller, read
            )
        except ValueError as error:
            raise CompilationError([f'{path}: {error}']) from error
        return 23, flags, payload

    def midi_playback(self, value: models.MidiPlaybackSettings, path: str) -> bytes:
        outputs = (
            value.outputs
            if value.outputs is not None
            else [self.target.default_midi_output]
        )
        routes = {
            e.name: e.route
            for e in self.target.midi_endpoints
            if midi_endpoints.enabled(e, self.show)
        }
        for output in outputs:
            if output not in routes:
                self.errors.append(f'{path}: unavailable MIDI file output {output!r}')
        return struct.pack(
            '<96sHIIIdBb',
            value.filename.encode('ascii'),
            sum(1 << routes[n] for n in outputs if n in routes),
            value.loops,
            value.pre_delay,
            value.post_delay,
            value.speed,
            int(value.reverse) | (value.output_channel or 0) << 1,
            value.transpose,
        )

    def midi_recording(self, value: models.MidiRecordingSettings, path: str) -> bytes:
        routes = {e.name: e.route for e in self.target.midi_endpoints if e.input}
        input_names = value.inputs if value.inputs is not None else list(routes)
        if not input_names:
            self.errors.append(f'{path}: target has no MIDI recording inputs')
        for name in input_names:
            if name not in routes:
                self.errors.append(f'{path}: unavailable MIDI recording input {name!r}')
        return struct.pack(
            '<HH',
            sum(1 << (c - 1) for c in value.channels),
            sum(1 << routes[n] for n in input_names if n in routes),
        )

    def recorder_switches(
        self, anchor: str, recorder: models.MidiRecorder
    ) -> list[str]:
        buttons = self.target.buttons
        if anchor not in buttons:
            raise ValueError(f'{anchor!r} is not a physical recorder switch')
        columns = (len(buttons) + 1) // 2
        row, window = divmod(buttons.index(anchor), columns)
        if window >= len(self.target.displays):
            raise ValueError(f'{anchor!r} has no display window')
        if recorder.switches > 2 and 0 < window < len(self.target.displays) - 1:
            if recorder.extend is None:
                raise ValueError(f'{anchor!r} requires extend = "left" or "right"')
        direction = (
            -1
            if (
                recorder.extend == 'left'
                or (recorder.extend is None and window == len(self.target.displays) - 1)
            )
            else 1
        )
        switches = []
        for i in range(recorder.switches):
            column = window + direction * (i // 2)
            index = column + (row ^ (i % 2)) * columns
            if not 0 <= column < min(
                columns, len(self.target.displays)
            ) or index >= len(buttons):
                raise ValueError(
                    f'{anchor!r} cannot reach switch {i + 1} in window {column + 1}'
                )
            switches.append(buttons[index])
        return switches

    def encode_trigger(
        self, trigger: models.MidiTrigger | None, path: str, previous: list[bytes]
    ) -> bytes:
        if trigger is None:
            return bytes((255, 0, 0, 0, 0))
        endpoint = next(
            (
                e
                for e in self.target.midi_endpoints
                if e.input and e.name == trigger.input
            ),
            None,
        )
        if endpoint is None:
            self.errors.append(f'{path}: unavailable MIDI input {trigger.input!r}')
            return bytes((255, 0, 0, 0, 0))
        status = {'note-on': 0x90, 'note-off': 0x80, 'control-change': 0xB0}[
            trigger.message
        ]
        encoded = bytes(
            (
                endpoint.route,
                status + trigger.channel - 1,
                trigger.number,
                255 if trigger.value is None else trigger.value,
                trigger.consume,
            )
        )
        if any(
            t[:3] == encoded[:3] and (t[3] == 255 or encoded[3] in (255, t[3]))
            for t in previous
        ):
            self.errors.append(
                f'{path}: overlaps another MIDI trigger in this binding map'
            )
        return encoded

    def compile_bindings(
        self, value: models.ConcretePatch, child: int, path: str, cleanup: int | None
    ) -> bytes:
        records: list[bytes] = []
        triggers: list[bytes] = []
        visuals: list[bytes] = []
        scene_properties = {
            'name': value.name or self.labels[child],
            'display_name': self.labels[child],
        }
        expressions: dict[str, models.ExpressionAssignment] = {}
        scene = isinstance(value, models.Scene)
        assignments = (
            value.scene if isinstance(value, models.Scene) else value.bindings or {}
        )
        scene_buttons = (
            {v.casefold(): k for k, v in self.target.button_labels.items()}
            | {b.casefold(): b for b in self.target.buttons}
            if scene
            else {}
        )
        status_text = value.scene_status
        binding_view = value.binding_view
        if binding_view is None and any(
            isinstance(v, models.SwitchBinding) and v.style and v.style.image
            for v in (value.bindings or {}).values()
        ):
            binding_view = models.BindingView(status=' ')
        navigation = (
            inputs.navigation_masks(
                value.navigation, self.target, inputs.NAVIGATION[2:]
            )
            if value.navigation
            else b''
        )

        def add_action(
            patch: models.Patch | None,
            suffix: str,
            context: str,
            assignment: models.SwitchAssignment,
        ) -> int:
            node = self.add(patch, context + suffix) if patch is not None else 65535
            if node != 65535:
                self.binding_assignments.append((context, assignment, node, 65535))
            return node

        def gestures(
            gesture: models.SwitchGestures | None,
            suffix: str,
            context: str,
            assignment: models.SwitchAssignment,
        ) -> bytes:
            if gesture is None:
                return GESTURES.pack(*([65535] * len(GESTURE_EVENTS)), 0, 0, 0, 0)
            return GESTURES.pack(
                *(
                    add_action(
                        getattr(gesture, e), f'{suffix}.{e}', context, assignment
                    )
                    for e in GESTURE_EVENTS
                ),
                *(round(getattr(gesture, t) * 1000) for t in GESTURE_TIMINGS),
            )

        expanded = []
        for key, raw in assignments.items():
            recorder = None
            switches = [key]
            if scene and isinstance(raw, str) and raw in self.show.patches:
                context = f'{path}.scene.{key}'
                try:
                    subject = resolve_derivation(
                        normalize_patch(self.show.patches[raw]),
                        self.show.patches,
                        context,
                    )
                except ValidationError as error:
                    self.errors.extend(validation_errors(context, error))
                    continue
                if isinstance(subject, models.MidiRecorder):
                    anchor = scene_buttons.get(key.casefold(), key)
                    try:
                        switches = self.recorder_switches(anchor, subject)
                    except ValueError as error:
                        self.errors.append(f'{context}: {error}')
                        continue
                    switches[0] = key
                    recorder = self.add(subject, context)
            expanded.extend((s, raw, recorder) for s in switches)

        for key, raw, recorder in expanded:
            binding = models.parse_binding(raw)
            context = f'{path}.{"scene" if scene else "bindings"}.{key}'
            if isinstance(binding, models.ExpressionAssignment):
                expressions[key] = binding
                continue
            switch = (
                key
                if key in self.target.buttons
                else scene_buttons.get(key.casefold(), key)
            )
            try:
                button = inputs.index(switch, self.show, self.target)
            except ValueError as error:
                self.errors.append(f'{context}: {error}')
                continue
            if scene and any(r[0] == button for r in records):
                self.errors.append(f'{context}: switch {switch!r} is already assigned')
                continue
            action = (
                binding
                if isinstance(binding, models.SwitchBinding)
                else models.SwitchBinding(on=binding)
            )
            assignment = models.SwitchAssignment(
                button=switch, **action.model_dump(exclude_unset=True)
            )
            triggers.append(
                self.encode_trigger(action.trigger, context + '.trigger', triggers)
            )
            on = (
                recorder
                if recorder is not None
                else self.switch_action(action, context)
            )
            off = (
                self.add(action.off, context + '.off')
                if action.off is not None
                else 65535
            )
            if recorder is None:
                self.binding_assignments.append((context, assignment, on, off))

            subject = self.values[on]
            if isinstance(subject, models.Reference) and not subject.document:
                if definition := self.show.patches.get(subject.patch):
                    subject = resolve_derivation(
                        normalize_patch(definition), self.show.patches, context
                    )
            if scene and status_text is None:
                status_text = subject.scene_status
            properties = {
                'name': getattr(action.on, 'name', None)
                or subject.name
                or getattr(action.on, 'patch', key),
                'display_name': getattr(action.on, 'display_name', None)
                or subject.display_name
                or subject.name
                or getattr(action.on, 'patch', key),
            }
            scene_properties.update({f'{key}.{k}': v for k, v in properties.items()})
            authored_label = action.switch_label
            if authored_label is None and action.name is None:
                authored_label = (
                    getattr(action.on, 'switch_label', None) or subject.switch_label
                )
            legacy_label = (
                action.name
                or getattr(action.on, 'display_name', None)
                or getattr(action.on, 'name', None)
                or getattr(action.on, 'patch', None)
                or key
            )
            label = (
                display_template(
                    authored_label,
                    properties,
                    context + '.switch_label',
                    self.value_compiler,
                )
                if authored_label is not None
                else legacy_label
            )
            records.append(
                SWITCH.pack(
                    button,
                    switch_mode(action),
                    on,
                    off,
                    fixed_text(
                        label,
                        64,
                        self.target,
                        context + '.name',
                        self.errors,
                        unicode=True,
                    ),
                    65534 if label != legacy_label else 65535,
                )
                + gestures(action.gestures, '.gestures', context, assignment)
                + SWITCH_HOOKS.pack(
                    add_action(
                        action.enter.action if action.enter else None,
                        '.enter.action',
                        context,
                        assignment,
                    ),
                    add_action(action.exit, '.exit', context, assignment),
                    action.enter.override if action.enter else False,
                )
                + (
                    struct.pack(
                        '<HH',
                        add_action(
                            action.shifted.on, '.shifted.on', context, assignment
                        ),
                        add_action(
                            action.shifted.off, '.shifted.off', context, assignment
                        ),
                    )
                    + gestures(
                        action.shifted.gestures,
                        '.shifted.gestures',
                        context,
                        assignment,
                    )
                    if action.shifted
                    else SHIFTED_ACTIONS.pack(
                        *([65535] * (2 + len(GESTURE_EVENTS))), 0, 0, 0, 0
                    )
                )
            )
            if view := binding_view:
                short = f'{key}: {label}' if view.show_labels else label
                visuals.append(
                    self.binding_graphics(short, action.style, view, view.maximum_size)
                    + self.binding_graphics(
                        action.display_name or label,
                        value.style,
                        view,
                        view.detail_size,
                    )
                    + fixed_text(
                        action.display_name or label,
                        64,
                        self.target,
                        context + '.display_name',
                        self.errors,
                        unicode=True,
                    ).ljust(64, b'\0')
                )
        settings = self.show.page_settings.model_copy(
            update={'expression': expressions}
        )
        expression = page_settings.pack_expression(
            self.show.model_copy(update={'page_settings': settings}),
            self.target,
            midi_endpoints.ports(self.target.midi_endpoints),
        )
        visual = b''
        status = (
            fixed_text(
                display_template(
                    status_text,
                    scene_properties,
                    path + '.scene_status',
                    self.value_compiler,
                ),
                64,
                self.target,
                path + '.scene_status',
                self.errors,
                unicode=True,
            ).ljust(64, b'\0')
            if status_text is not None
            else b''
        )
        if view := binding_view:
            if len(records) > 6:
                raise ValueError(
                    f'{path}.binding_view: at most six switches are supported'
                )
            display_status = self.value_compiler.label_template(view.status)
            visual = (
                self.binding_graphics(
                    self.labels[child], value.style, view, view.detail_size
                )
                + self.binding_graphics(
                    display_status,
                    display.merge_style(value.style, view.status_style),
                    view,
                    view.status_size,
                )
                + bytes([int(view.align == 'switch') | int(view.show_labels) << 1])
                + fixed_text(
                    display_status,
                    64,
                    self.target,
                    path + '.binding_view.status',
                    self.errors,
                    unicode=True,
                ).ljust(64, b'\0')
                + b''.join(visuals)
            )
        trigger_data = b''.join(triggers) if any(t[0] != 255 for t in triggers) else b''
        return (
            struct.pack(
                '<H64sBB',
                child,
                fixed_text(
                    self.labels[child],
                    64,
                    self.target,
                    path + '.display_name',
                    self.errors,
                    unicode=True,
                ),
                len(records),
                (4 if navigation else 0)
                | (8 if status else 0)
                | (16 if scene else 0)
                | (64 if cleanup is not None else 0)
                | (128 if trigger_data else 0)
                | (
                    32
                    if isinstance(value, models.Scene) and not value.song_navigation
                    else 0
                )
                | (
                    1
                    if binding_view is not None
                    else 2
                    if value.style is not None
                    else 0
                ),
            )
            + (expression or bytes(4 * page_settings.EXPRESSION.size))
            + b''.join(records)
            + (
                visual
                if binding_view is not None
                else self.binding_graphics(' ', value.style, models.BindingView(), 16)
                if value.style is not None
                else b''
            )
            + trigger_data
            + (struct.pack('<H', cleanup) if cleanup is not None else b'')
            + status
            + navigation
        )

    def binding_graphics(
        self,
        text: str,
        style: models.Style | None,
        view: models.BindingView,
        maximum: int,
    ) -> bytes:
        from ..fonts import assets
        from ..fonts.outline import GLYPH

        authored = style
        style = display.merge_style(
            models.Style(
                font_name=view.font_name,
                foreground_color='white',
                background_color='black',
            ),
            style,
        )
        embedded = next(
            (f for f in self.target.fonts if f.name == style.font_name and f.id != 255),
            None,
        )
        if embedded is None:
            raise ValueError('binding views require an embedded controller font')
        assert style.font_name is not None
        if style.font_name not in self.target.font_sources:
            raise ValueError(
                f'binding view font lacks exported glyphs: {style.font_name}'
            )
        data = source_files.read(
            Path(self.target.font_sources[style.font_name]), self.source_snapshots
        )
        face = assets.decode(data, style.font_name, 0)
        entries = assets.entries(data)
        samples = [
            re.sub(
                r'\{counters\.([^}]+)\}',
                lambda m, d=d: d * len(str(self.counters[m[1]].maximum)),
                text.replace('{bank:03d}', '999')
                .replace('{page}', '4')
                .replace('\uf000', d * 3),
            )
            for d in '0123456789'
        ]
        if values.LABELS.search(text):
            samples = [
                self.value_compiler.sample_template(t, n, flag)
                for t, n in zip(samples, '0123456789', strict=True)
                for flag in ('true', 'false', '?')
            ]
        used = {c for t in samples for c in t}

        def vertical_bounds(size: int) -> tuple[int, int]:
            # Embedded glyph positions use cap height minus the stored glyph top.
            fields, index, _ = entries[size]
            glyph_count, _, _ = struct.unpack('<HHH', bytes(fields[7:13]))
            glyphs = [
                GLYPH.unpack_from(index, i * GLYPH.size) for i in range(glyph_count)
            ]
            top = min(
                [
                    0,
                    *(
                        fields[14] - g[4]
                        for g in glyphs
                        if chr(g[0]) in used and g[1] and g[2]
                    ),
                ]
            )
            bottom = max(
                [
                    1,
                    *(
                        fields[14] - g[4] + g[2]
                        for g in glyphs
                        if chr(g[0]) in used and g[1] and g[2]
                    ),
                ]
            )
            return top, bottom

        size = next(
            (
                s
                for s in sorted(face.sizes, reverse=True)
                if s <= max(maximum, min(face.sizes))
                and vertical_bounds(s)[1] - vertical_bounds(s)[0]
                <= self.target.display_height // 3 - 4
                and max(graphics.bounds(t, face.sizes[s])[1] for t in samples)
                <= self.target.display_width - 8
            ),
            None,
        )
        if size is None:
            raise ValueError(f'binding text does not fit: {text!r}')
        foreground, background = graphics.colors(style, 0)
        top, bottom = vertical_bounds(size)
        packed = graphics.SCREEN.pack(
            embedded.id,
            size,
            0,
            8
            | sum(
                1 << i
                for i, n in enumerate(
                    ('foreground_color', 'background_color', 'font_name')
                )
                if authored is not None and getattr(authored, n) is not None
            )
            | (4 if 'font_name' in view.model_fields_set else 0),
            foreground,
            background,
            bottom - top,
            -top,
        )
        if style.image:
            if style.image not in self.binding_images:
                self.binding_images.append(style.image)
            packed = packed[:12] + struct.pack(
                '<I', self.binding_images.index(style.image) + 1
            )
        return packed

    def program(self, patch: models.ProgramChange, index: int, path: str) -> bytes:
        if (
            patch.instrument is None
            or (instrument := self.instruments.get(patch.instrument)) is None
        ):
            self.errors.append(
                f'{path}.instrument: unknown or invalid instrument {patch.instrument!r}'
            )
            return b'\0' * 11
        profile = self.profiles.get((instrument.instrument, instrument.profile))
        if profile is None:
            self.errors.append(f'{path}.instrument: unknown or invalid profile')
            return b'\0' * 11
        if instrument.output not in self.target.outputs:
            self.errors.append(
                f'{path}.instrument: unavailable output {instrument.output!r}'
            )
        program, bank = patch.program, patch.bank
        assert not isinstance(program, models.ValueRead)
        matched = None
        if isinstance(program, str):
            try:
                pattern = re.compile(program)
            except re.error as error:
                self.errors.append(f'{path}.program: invalid regex: {error}')
                return b'\0' * 11
            matches = [
                e
                for e in self.entries
                if e.instrument == instrument.instrument
                and e.profile == instrument.profile
                and (bank is None or e.bank == bank)
                and e.name is not None
                and pattern.search(e.name)
            ]
            if not matches:
                self.errors.append(f'{path}.program: no patch matches {program!r}')
                return b'\0' * 11
            if len(matches) > 1 and not self.show.take_first_match:
                self.errors.append(
                    f'{path}.program: multiple matches for {program!r}: '
                    + ', '.join(
                        f'{e.name} (PC {e.program}, bank {e.bank})' for e in matches
                    )
                )
                return b'\0' * 11
            matched = matches[0]
            program, bank = matched.program, matched.bank
        else:
            matched = next(
                (
                    e
                    for e in self.entries
                    if (e.instrument, e.profile, e.program, e.bank)
                    == (instrument.instrument, instrument.profile, program, bank)
                ),
                None,
            )
        mapping = profile.banks.get(bank) if bank is not None else None
        if bank is not None and mapping is None:
            self.errors.append(
                f'{path}.bank: bank {bank} has no mapping in this profile'
            )
        if bank is not None and bank >= 0xFFFFFFFF:
            self.errors.append(f'{path}.bank: exceeds storage capacity')
        name = matched.name if matched and matched.name else patch.name
        program_name = matched.display_name if matched else None
        identity = (instrument.instrument, instrument.profile, program, bank)
        names = [name, program_name]
        if identity in self.program_names and self.program_names[identity] != names:
            self.errors.append(f'{path}: conflicting program names for {identity}')
        self.program_names[identity] = names
        self.program_metadata[index] = {
            k: v
            for k, v in {
                'program': program,
                'bank': bank,
                'name': name,
                'display_name': program_name,
                'names': matched.names if matched and matched.names else None,
                'style': matched.style.model_dump(exclude_none=True)
                if matched and matched.style
                else None,
                'tags': matched.tags if matched else [],
            }.items()
            if v is not None
        }

        if (
            matched
            and matched.name
            and patch.name is not None
            and patch.name != matched.name
        ):
            self.errors.append(
                f'{path}.name: name differs from synthesizer name {matched.name!r}; '
                'use display_name to override it'
            )
        label = (
            patch.display_name
            or program_name
            or name
            or (f'PC {program}' if bank is None else f'Bank {bank} / PC {program}')
        )
        if patch.display_name or program_name or name:
            self.labels[index] = label
        elif self.labels[index] == patch.type:
            self.labels[index] = label
        values = (
            list(self.instruments).index(patch.instrument),
            program - 1,
            optional_byte(mapping.msb if mapping else None),
            optional_byte(mapping.lsb if mapping else None),
            optional_byte(patch.volume),
            optional_byte(patch.pan + 64 if patch.pan is not None else None),
        )
        record = struct.pack(
            '<HHBBBBB3x64s',
            values[0],
            0,
            *values[1:],
            fixed_text(
                label,
                64,
                self.target,
                path + '.display_name',
                self.errors,
                unicode=True,
            ),
        )
        view = display.DisplayPatch(
            context=path,
            values={
                'patch_list.name': '',
                'display_name': label,
                'name': name,
                'program': program,
                'bank': bank,
                'volume': patch.volume,
                'pan': patch.pan,
                'instrument': patch.instrument,
                **(
                    {f'names.{k}': v for k, v in matched.names.items()}
                    if matched
                    else {}
                ),
            },
            style=patch.style,
            program_style=matched.style if matched else None,
            tags=patch.tags,
            program_tags=matched.tags if matched else [],
        )
        logical_bank = 0xFFFFFFFF if bank is None else min(bank, 0xFFFFFFFF)
        self.programs[index] = record, logical_bank, name, program_name, view
        return struct.pack('<HBBBBBI', *values, logical_bank)

    def inherited_tags(self, index: int, seen: set[int] | None = None) -> list[str]:
        seen = set() if seen is None else seen
        if index in seen:
            return []
        seen.add(index)
        inherited = [
            c
            for i in self.reachable_children(index)
            for c in self.inherited_tags(i, seen)
        ]
        if index in self.programs:
            inherited += self.programs[index][4].program_tags
        return list(dict.fromkeys(inherited + self.values[index].tags))

    def presentation(
        self, index: int, seen: set[int] | None = None
    ) -> tuple[int, models.Presentation]:
        seen = set() if seen is None else seen
        value = self.values[index]
        if self.nodes[index][0] in (10, 12) and index not in seen:
            seen.add(index)
            return self.presentation(
                struct.unpack_from('<H', self.nodes[index], 4)[0], seen
            )
        if (
            index not in seen
            and isinstance(value, models.Reference)
            and not value.document
            and value.patch in self.named
        ):
            seen.add(index)
            target, presentation = self.presentation(self.named[value.patch], seen)
            fields = presentation.model_dump()
            fields.update(
                {
                    k: v
                    for k, v in value.model_dump(exclude_unset=True).items()
                    if k in models.Presentation.model_fields
                }
            )
            if value.style is not None:
                fields['style'] = display.merge_style(
                    presentation.style, value.style
                ).model_dump(exclude_none=True)
            return target, models.Presentation.model_validate(fields)
        fields = {k: getattr(value, k) for k in models.Presentation.model_fields}
        if isinstance(value, models.Sequence):
            fields['tags'] = self.inherited_tags(index)
        elif isinstance(value, models.Reference) and value.document:
            source = self.companions.get(value.document.casefold())
            if source is not None and isinstance(
                target := source.patches.get(value.patch), (dict, str)
            ):
                if isinstance(target, str):
                    target = {'patch': target}
                if 'parent' in target:
                    target = resolve_derivation(
                        normalize_patch(target),
                        source.patches,
                        f'patches.{value.patch}',
                    ).model_dump(exclude_unset=True)
                for k in models.Presentation.model_fields:
                    if k not in value.model_fields_set and k in target:
                        fields[k] = target[k]
                self.labels[index] = str(
                    target.get('display_name') or target.get('name') or value.patch
                )
        return index, models.Presentation.model_validate(fields)

    @cached_property
    def companions(self) -> dict[str, models.Setup]:
        documents: dict[str, models.Setup] = {}
        for key, raw in self.documents.items():
            try:
                documents[key.casefold()] = expand_instrument_patches(
                    models.Setup.model_validate(raw)
                )
            except ValidationError as error:
                self.errors.extend(validation_errors(key, error))
        return documents

    def dependency_leaves(
        self, index: int
    ) -> list[tuple[models.Patch, str, models.Setup]]:
        """Resolve local and companion dependencies before any send."""
        leaves: list[tuple[models.Patch, str, models.Setup]] = []
        documents = {'': self.show, **self.companions}
        pending: list[tuple[models.Patch, str, str, list[tuple[str, str]]]] = [
            (self.values[index], self.paths[index], '', [])
        ]
        while pending:
            value, path, document, chain = pending.pop()
            current = documents[document]
            if isinstance(value, models.Derived):
                value = resolve_derivation(value, current.patches, path)
            if (
                isinstance(value, (models.Sequence, models.Reference))
                and value.bindings is not None
            ):
                leaves.append((value, path, current))
            if isinstance(value, models.Sequence):
                pending.extend(
                    (p, f'{path}.patches[{i}]', document, chain)
                    for i, p in reversed(list(enumerate(value.patches)))
                )
                continue
            if not isinstance(value, models.Reference):
                if isinstance(value, models.Conditional):
                    if value.else_ is not None:
                        pending.append((value.else_, f'{path}.else', document, chain))
                    pending.append((value.then, f'{path}.then', document, chain))
                value = resolve_patch_routing(value, current, path)
                leaves.append((value, path, current))
                continue
            destination = value.document.casefold() if value.document else document
            if destination not in documents:
                self.errors.append(
                    f'{path}.document: setup {value.document!r} does not exist; '
                    'supply its companion document'
                )
                continue
            source = documents[destination]
            if source == self.show:
                destination = ''
            token = destination, value.patch
            if token in chain:
                self.errors.append(
                    'reference cycle: '
                    + ' -> '.join(
                        f'{d + ":" if d else ""}patches.{k}' for d, k in chain + [token]
                    )
                )
                continue
            if value.patch not in source.patches:
                self.errors.append(
                    f'{path}: patch {value.patch!r} does not exist in '
                    f'{destination or "this setup"}'
                )
                continue
            try:
                child = normalize_patch(source.patches[value.patch])
            except ValidationError as error:
                self.errors.extend(
                    validation_errors(
                        f'{destination + ":" if destination else ""}'
                        f'patches.{value.patch}',
                        error,
                    )
                )
                continue
            pending.append(
                (
                    child,
                    f'{destination + ":" if destination else ""}patches.{value.patch}',
                    destination,
                    chain + [token],
                )
            )
        return leaves

    def source_context(
        self, source: models.Setup, contexts: list['PatchCompiler']
    ) -> 'PatchCompiler':
        if found := next((c for c in contexts if c.show == source), None):
            return found
        profiles = dict(self.profiles)
        entries = self.entries
        source_profiles: dict[tuple[str, str], models.InstrumentProfile] = {}
        if source.definitions:
            source_profiles.update(
                {(s.instrument, s.name): s for s in source.definitions.profiles}
            )
            entries = join_tables(
                [
                    {'patches': [e.model_dump() for e in self.entries]},
                    {'patches': [p.model_dump() for p in source.definitions.programs]},
                ],
                self.errors,
            )
        entries = join_tables(
            [
                {'patches': [e.model_dump() for e in entries]},
                {'instruments': source.instruments},
            ],
            self.errors,
            profiles=source_profiles,
        )
        profiles.update(source_profiles)
        instruments: dict[str, models.Instrument] = {}
        for key, raw in source.instruments.items():
            try:
                instrument = instrument_from_source(key, raw)
                instruments[key] = instrument
                if instrument.profile == 'default':
                    profiles.setdefault(
                        (instrument.instrument, instrument.profile),
                        models.InstrumentProfile(
                            instrument=instrument.instrument, name='default'
                        ),
                    )
            except ValidationError as error:
                self.errors.extend(validation_errors(f'instruments.{key}', error))
        result = PatchCompiler(
            source,
            profiles,
            entries,
            instruments,
            self.target,
            self.errors,
            self.documents,
        )
        contexts.append(result)
        return result

    def cycle_pattern(
        self,
        leaves: list[tuple[models.Patch, str, models.Setup]],
        resolved: dict[int, tuple['PatchCompiler', int]],
    ) -> dict[tuple[str, int, int], int] | None:
        pattern: dict[tuple[str, int, int], int] = {}

        def program_change(route: tuple[str, int], program: int) -> None:
            for key in tuple(pattern):
                if key[:2] == route and key[2] not in (0, 32):
                    del pattern[key]
            pattern[(*route, 128)] = program
            for selector, bank in ((0, 130), (32, 131)):
                if (*route, selector) in pattern:
                    pattern[(*route, bank)] = pattern[(*route, selector)]

        for value, path, setup in leaves:
            if isinstance(value, models.Delay):
                continue
            if isinstance(value, models.ProgramChange):
                context, index = resolved[id(value)]
                if index not in context.programs or value.instrument is None:
                    return None
                instrument = routing_instrument(
                    setup.instruments, value.instrument, path
                )
                route = instrument.output, instrument.channel
                program = context.programs[index][0]
                for control, expected in ((0, program[5]), (32, program[6])):
                    if expected != 255:
                        pattern[(*route, control)] = expected
                program_change(route, program[4])
                for control, expected in ((7, program[7]), (10, program[8])):
                    if expected != 255:
                        pattern[(*route, control)] = expected
                continue
            if not isinstance(value, models.ChannelMessage):
                return None
            assert value.output is not None and value.channel is not None
            route = value.output, value.channel
            if isinstance(value, models.ControlChange):
                controller = value.controller_number
                if (
                    isinstance(value.value, models.ValueRead)
                    or controller in (6, 38)
                    or controller >= 96
                ):
                    return None
                if value.resolution == 14:
                    pattern[(*route, controller)] = value.value >> 7
                    pattern[(*route, controller + 32)] = value.value & 127
                else:
                    pattern[(*route, controller)] = value.value
            elif isinstance(value, models.ChannelProgramChange):
                if isinstance(value.program, models.ValueRead):
                    return None
                program_change(route, value.program - 1)
            elif isinstance(value, models.PitchBend):
                pattern[(*route, 129)] = value.value + 8192
            elif isinstance(value, models.Nrpn):
                base = 16640 if value.resolution == 7 else 256
                pattern[(*route, base + value.parameter)] = value.value
            elif isinstance(value, models.Rpn):
                pattern[(*route, 33024 + value.parameter)] = value.value
            else:
                return None
        return pattern or None

    def validate(
        self,
        assignments: list[tuple[str, models.SwitchAssignment, int, int]],
        scene_roots: list[int],
    ) -> None:
        assignments = assignments + self.binding_assignments
        leaves = [self.dependency_leaves(i) for i in range(len(self.nodes))]
        for root, _, path in self.browser:
            if any(isinstance(v, models.Shift) for v, _, _ in leaves[root]):
                self.errors.append(
                    f'{path}: shift operations require a switch assignment'
                )
        contexts: list[PatchCompiler] = [self]
        resolved: dict[int, tuple[PatchCompiler, int]] = {}
        for dependencies in leaves:
            for value, path, source in dependencies:
                context = self.source_context(source, contexts)
                index = next(
                    (i for i, p in enumerate(context.values) if p == value), None
                )
                if index is None:
                    index = context.add(value, path)
                resolved[id(value)] = context, index

        def trigger_site(value: models.Patch) -> tuple[PatchCompiler, int] | None:
            context, index = resolved[id(value)]
            data = context.nodes[index]
            while data[0] in (10, 12):
                index = struct.unpack_from('<H', data, 4)[0]
                data = context.nodes[index]
            if any(data[o] == values.Source.trigger for o in values.read_offsets(data)):
                return context, index
            return None

        allowed_triggers: list[models.Patch] = []
        requirement = 'a trigger value requires a MIDI-only CC switch'
        for root in [*(i for i, _, _ in self.browser), *scene_roots]:
            if any(trigger_site(v) is not None for v, _, _ in leaves[root]):
                self.errors.append(f'{self.paths[root]}: {requirement}')
        for key, assignment, on, off in assignments:
            for value, path, _ in leaves[on] + ([] if off == 65535 else leaves[off]):
                if (site := trigger_site(value)) is None:
                    continue
                if (
                    assignment.button is None
                    and assignment.trigger is not None
                    and assignment.trigger.message == 'control-change'
                ):
                    if site[0] is self:
                        allowed_triggers.append(self.values[site[1]])
                else:
                    self.errors.append(f'{path}: {requirement} ({key})')
        for i, data in enumerate(self.nodes):
            if (
                any(data[o] == values.Source.trigger for o in values.read_offsets(data))
                and self.values[i] not in allowed_triggers
            ):
                diagnostic = f'{self.paths[i]}: {requirement}'
                if not any(d.startswith(diagnostic) for d in self.errors):
                    self.errors.append(diagnostic)
        for on in (*self.multistates.values(), *self.inline_cycles):
            if self.nodes[on][1]:
                continue  # Different states may run the same action.
            steps = [leaves[i] for i in self.children[on]]
            actions = [[v for v, _, _ in step] for step in steps]
            patterns = [self.cycle_pattern(s, resolved) for s in steps]
            observable = all(p is not None for p in patterns)
            for i, pattern in enumerate(patterns):
                for j, previous in enumerate(patterns[:i]):
                    if actions[i] == actions[j]:
                        reason = 'duplicate resolved actions'
                    elif (
                        observable
                        and pattern is not None
                        and previous is not None
                        and all(
                            pattern[k] == previous[k]
                            for k in pattern.keys() & previous.keys()
                        )
                    ):
                        reason = 'observable MIDI states can match simultaneously'
                    else:
                        continue
                    self.errors.append(
                        f'{self.paths[on]}: steps {j + 1} and {i + 1} have {reason}'
                    )
        ownership: list[tuple[str, str, set[tuple[str, int, int]]]] = []
        for key, assignment, on, off in assignments:
            resources: set[tuple[str, int, int]] = set()
            for value, path, source in leaves[on] + (
                [] if off == 65535 else leaves[off]
            ):
                if (
                    assignment.mode != 'press'
                    or assignment.gestures is not None
                    or assignment.enter is not None
                    or assignment.exit is not None
                    or assignment.shifted is not None
                ) and (
                    isinstance(value, (models.StockFirmware, models.Banked))
                    or getattr(value, 'bindings', None) is not None
                    or isinstance(value, models.Navigation)
                    and value.operation
                    in ('back', 'next-song-step', 'previous-song-step')
                ):
                    self.errors.append(
                        f'switches.{key}: {path} leaves the switch context; '
                        'only press assignments support this operation'
                    )
                if isinstance(value, models.ProgramChange):
                    if value.instrument is None:
                        continue
                    raw = source.instruments.get(value.instrument)
                    try:
                        instrument = instrument_from_source(value.instrument, raw)
                    except ValidationError:
                        continue
                    resources.add((instrument.output, instrument.channel, 128))
                    context, index = resolved[id(value)]
                    if program := context.programs.get(index):
                        for controller, offset in ((0, 5), (32, 6), (7, 7), (10, 8)):
                            if program[0][offset] != 255:
                                resources.add(
                                    (instrument.output, instrument.channel, controller)
                                )
                elif isinstance(value, models.PlayMidiFile):
                    resources.update(
                        (o, 0, -1)
                        for o in (
                            value.outputs
                            if value.outputs is not None
                            else [self.target.default_midi_output]
                        )
                    )
                elif isinstance(value, models.OutputMessage):
                    output = value.output
                    assert output is not None
                    if isinstance(
                        value,
                        (
                            models.ControlChange,
                            models.ChannelProgramChange,
                            models.PitchBend,
                            models.Nrpn,
                            models.Rpn,
                        ),
                    ):
                        channel = value.channel
                        assert channel is not None
                        if isinstance(value, models.ControlChange):
                            controller = value.controller_number
                            resources.add((output, channel, controller))
                            if value.resolution == 14:
                                resources.add((output, channel, controller + 32))
                        elif isinstance(value, models.ChannelProgramChange):
                            resources.add((output, channel, 128))
                        elif isinstance(value, models.PitchBend):
                            resources.add((output, channel, 129))
                        else:
                            controls = (
                                (99, 98, 6, 38)
                                if isinstance(value, models.Nrpn)
                                and value.resolution == 14
                                else (99, 98, 6, 38, 101, 100)
                            )
                            resources.update((output, channel, c) for c in controls)
                    else:
                        resources.add((output, 0, -1))
            for previous, mode, other in ownership:
                if binding_map_path(key) != binding_map_path(previous):
                    continue
                if key == previous or assignment.mode == mode == 'press':
                    continue
                if any(
                    o == p and (c == 0 or d == 0)
                    for o, c, r in resources
                    for p, d, s in other
                ):
                    self.errors.append(
                        f'switches.{key}: MIDI ownership conflicts '
                        f'with switches.{previous}'
                    )
            ownership.append((key, assignment.mode, resources))

    def reachable_children(self, index: int) -> list[int]:
        value = self.values[index]
        if (
            isinstance(value, models.Reference)
            and not value.document
            and value.patch in self.named
        ):
            return [self.named[value.patch]]
        return self.children.get(index, [])

    def inline_references(self) -> None:
        contexts: list[PatchCompiler] = [self]
        imported: dict[tuple[int, int], int] = {}
        reference_names: dict[tuple[int, int], str] = {}
        counter_names: dict[tuple[int, str], str] = {}
        value_names: dict[tuple[int, str], str] = {}

        def import_definition[T: (models.Counter, models.ValueDefinition)](
            definitions: dict[str, T],
            source: dict[str, T],
            names: dict[tuple[int, str], str],
            context: PatchCompiler,
            index: int,
        ) -> str:
            source_name = list(source)[index]
            identity = contexts.index(context), source_name
            if identity not in names:
                name = source_name
                if name in definitions:
                    name = f'inline_{identity[0]}_{len(definitions)}'
                    while name in definitions:
                        name = '_' + name
                names[identity] = name
                definitions[name] = source[source_name]
            return names[identity]

        def reference(
            context: PatchCompiler, value: models.Reference
        ) -> tuple[PatchCompiler, int]:
            if value.document:
                source = self.companions[value.document.casefold()]
                context = self.source_context(source, contexts)
            if value.patch not in context.named:
                node = context.parse(
                    context.show.patches[value.patch],
                    f'patches.{value.patch}',
                    value.patch,
                )
                assert node is not None
                context.named[value.patch] = node
            return context, context.named[value.patch]

        def import_instrument(context: PatchCompiler, source_alias: str) -> str:
            instrument = context.instruments[source_alias]
            profile = context.profiles[instrument.instrument, instrument.profile]
            alias = next(
                (
                    a
                    for a, i in self.instruments.items()
                    if i == instrument
                    and self.profiles[i.instrument, i.profile] == profile
                ),
                None,
            )
            if alias is None:
                alias = source_alias
                if alias in self.instruments:
                    number = len(self.instruments)
                    while (alias := f'inline_{number}') in self.instruments:
                        number += 1
                if (
                    existing := self.profiles.get(
                        (instrument.instrument, instrument.profile)
                    )
                ) is not None and existing != profile:
                    number = 0
                    while (
                        instrument.instrument,
                        name := f'inline_{number}',
                    ) in self.profiles:
                        number += 1
                    profile = profile.model_copy(update={'name': name})
                    instrument = instrument.model_copy(update={'profile': name})
                self.profiles[instrument.instrument, instrument.profile] = profile
                self.instruments[alias] = instrument
            return alias

        def import_node(context: PatchCompiler, node: int) -> int:
            if context is self:
                return node
            key = contexts.index(context), node
            if key in imported:
                return imported[key]
            destination = len(self.nodes)
            if destination >= 65535:
                raise CompilationError(['inlined patches exceed node capacity'])
            imported[key] = destination
            self.nodes.append(b'')
            self.values.append(context.values[node])
            self.paths.append(context.paths[node])
            self.labels.append(context.labels[node])
            self.value_compiler.uses_labels |= context.value_compiler.uses_labels
            data = bytearray(context.nodes[node])

            def rebind_label(text: str) -> str:
                def marker(match: re.Match[str]) -> str:
                    source, field = match.groups()
                    if source == 'midi':
                        alias, sep, parameter = field.partition(':')
                        if alias not in context.instruments or not sep:
                            return match[0]
                        renamed = import_instrument(context, alias)
                        controls = context.value_compiler.label_controllers.get(
                            alias, {}
                        )
                        if controls:
                            self.value_compiler.label_controllers.setdefault(
                                renamed, {}
                            ).update(controls)
                        return '{midi:' + renamed + ':' + parameter + '}'
                    if field not in context.value_definitions:
                        return match[0]
                    name = import_definition(
                        self.value_definitions,
                        context.value_definitions,
                        value_names,
                        context,
                        list(context.value_definitions).index(field),
                    )
                    return '{value:' + name + '}'

                return values.LABELS.sub(marker, text)

            def rebind_scope() -> models.ConcretePatch:
                scope = context.values[node].model_dump(
                    exclude_unset=True, exclude_none=True, by_alias=True
                )
                document = contexts.index(context)
                pending = [scope]
                while pending:
                    item = pending.pop()
                    if isinstance(item, list):
                        pending.extend(item)
                    if not isinstance(item, dict):
                        continue
                    for field in ('name', 'switch_label', 'scene_status', 'status'):
                        if isinstance(label := item.get(field), str):
                            item[field] = rebind_label(label)
                    if item.get('operation') in (
                        'set',
                        'toggle',
                        'reset',
                    ) and isinstance(target := item.get('target'), str):
                        item['target'] = value_names.get((document, target), target)
                    for field, names in (
                        ('read', value_names),
                        ('counter', counter_names),
                    ):
                        if isinstance(name := item.get(field), str):
                            item[field] = names.get((document, name), name)
                    pending.extend(item.values())
                result = normalize_patch(scope)
                assert not isinstance(result, models.Derived)
                return result

            def import_label(offset: int) -> None:
                source = data[offset : offset + 64].split(b'\0')[0].decode()
                if '{value:' in source:
                    data[offset : offset + 64] = fixed_text(
                        rebind_label(source),
                        64,
                        self.target,
                        context.paths[node],
                        self.errors,
                        unicode=True,
                    ).ljust(64, b'\0')

            if data[0] in (14, 16):
                name = import_definition(
                    self.counters,
                    context.counters,
                    counter_names,
                    context,
                    struct.unpack_from('<H', data, 4)[0],
                )
                self.values[destination] = context.values[node].model_copy(
                    update={'counter': name}
                )
                struct.pack_into('<H', data, 4, list(self.counters).index(name))
            if data[0] == 22:
                name = import_definition(
                    self.value_definitions,
                    context.value_definitions,
                    value_names,
                    context,
                    struct.unpack_from('<H', data, 4)[0],
                )
                struct.pack_into(
                    '<H', data, 4, list(self.value_definitions).index(name)
                )
            for offset in values.read_offsets(data):
                source_kind, _, index = struct.unpack_from('<BBH', data, offset)
                if source_kind == values.Source.named:
                    name = import_definition(
                        self.value_definitions,
                        context.value_definitions,
                        value_names,
                        context,
                        index,
                    )
                    struct.pack_into(
                        '<H', data, offset + 2, list(self.value_definitions).index(name)
                    )
                elif source_kind == values.Source.counter:
                    name = import_definition(
                        self.counters,
                        context.counters,
                        counter_names,
                        context,
                        index,
                    )
                    struct.pack_into(
                        '<H', data, offset + 2, list(self.counters).index(name)
                    )
            if data[0] == 1:
                source_alias = list(context.instruments)[
                    struct.unpack_from('<H', data, 4)[0]
                ]
                alias = import_instrument(context, source_alias)
                struct.pack_into('<H', data, 4, list(self.instruments).index(alias))
                self.program_metadata[destination] = context.program_metadata[node]
            if data[0] == 6:
                value = context.values[node]
                assert isinstance(value, models.Reference)
                source, target = reference(context, value)
                child = import_node(source, target)
                identity = contexts.index(source), target
                if identity not in reference_names:
                    name = value.patch
                    if name in self.named and self.named[name] != child:
                        name = f'inline_{identity[0]}_{target}'
                        while name in self.named:
                            name = '_' + name
                    reference_names[identity] = name
                    self.named[name] = child
                name = reference_names[identity]
                data = bytearray(
                    struct.pack('<BBHH64s', 6, 0, 66, 65535, name.encode('utf-8'))
                )
                self.values[destination] = value.model_copy(
                    update={'patch': name, 'document': None}
                )
            else:
                offsets = []
                if data[0] == 5:
                    offsets = list(
                        range(6, 6 + 2 * struct.unpack_from('<H', data, 4)[0], 2)
                    )
                elif data[0] == 12:
                    offsets = [4]
                elif data[0] == 24:
                    offsets = [4, 6]
                elif data[0] == 10:
                    offsets = [4] + [
                        224 + i * BINDING_RECORD_SIZE + j
                        for i in range(data[70])
                        for j in (
                            *range(2, 6, 2),
                            *range(72, 72 + len(GESTURE_EVENTS) * 2, 2),
                            BINDING_HOOKS_OFFSET,
                            BINDING_HOOKS_OFFSET + 2,
                            *range(
                                BINDING_SHIFTED_OFFSET,
                                BINDING_SHIFTED_OFFSET + 2 * (2 + len(GESTURE_EVENTS)),
                                2,
                            ),
                        )
                    ]
                    if data[71] & 64:
                        end = len(data) - (2 if data[71] & 4 else 0)
                        offsets.append(end - (64 if data[71] & 8 else 0) - 2)
                    count, style = data[70], data[71] & 3
                    visual = 224 + count * BINDING_RECORD_SIZE
                    if context.value_compiler.uses_labels:
                        for i in range(count):
                            import_label(224 + i * BINDING_RECORD_SIZE + 6)
                        if style == 1:
                            import_label(visual + 33)
                            for i in range(count):
                                import_label(visual + 97 + i * 96 + 32)
                        if data[71] & 8:
                            import_label(len(data) - (2 if data[71] & 4 else 0) - 64)
                    graphics_offsets = [visual] if style else []
                    if style == 1:
                        graphics_offsets += [visual + 16]
                        graphics_offsets += [
                            visual + 97 + i * 96 + shift
                            for i in range(count)
                            for shift in (0, 16)
                        ]
                    for address in graphics_offsets:
                        image = struct.unpack_from('<I', data, address + 12)[0]
                        if image:
                            name = context.binding_images[image - 1]
                            if name not in self.binding_images:
                                self.binding_images.append(name)
                            struct.pack_into(
                                '<I',
                                data,
                                address + 12,
                                self.binding_images.index(name) + 1,
                            )
                for offset in offsets:
                    child = struct.unpack_from('<H', data, offset)[0]
                    if child != 65535:
                        struct.pack_into(
                            '<H', data, offset, import_node(context, child)
                        )
                if data[0] in (5, 12, 24):
                    self.children[destination] = [
                        struct.unpack_from('<H', data, o)[0]
                        for o in offsets
                        if struct.unpack_from('<H', data, o)[0] != 65535
                    ]
                if data[0] == 10 and (
                    context.value_definitions or context.value_compiler.uses_labels
                ):
                    self.values[destination] = rebind_scope()
            self.nodes[destination] = bytes(data)
            return destination

        def leaves(context: PatchCompiler, node: int) -> list[int]:
            data = context.nodes[node]
            if data[0] == 6:
                value = context.values[node]
                assert isinstance(value, models.Reference)
                return leaves(*reference(context, value))
            if data[0] == 5:
                return [
                    i
                    for child in context.children[node]
                    for i in leaves(context, child)
                ]
            return [import_node(context, node)]

        for index, value in enumerate(list(self.values)):
            if (
                not isinstance(value, models.Reference)
                or not value.document
                or self.nodes[index][0] != 6
            ):
                continue
            children = leaves(*reference(self, value))
            payload = struct.pack('<H', len(children)) + b''.join(
                struct.pack('<H', c) for c in children
            )
            self.nodes[index] = struct.pack('<BBH', 5, 0, len(payload)) + payload
            self.children[index] = children

    def display_metadata(self) -> dict[str, object]:
        multistates = {i: k for k, i in self.multistates.items()}
        return {
            str(i): {
                k: v
                for k, v in p.model_dump(exclude_unset=True, exclude_none=True).items()
                if k in models.Presentation.model_fields and k != 'bindings'
            }
            | (
                {'pickup': 'none'}
                if 'pickup' in p.model_fields_set and p.pickup is None
                else {}
            )
            | (
                {
                    'bindings': {
                        k: models.parse_binding(v).model_dump(exclude_none=True)
                        for k, v in p.bindings.items()
                    }
                }
                if p.bindings is not None and self.nodes[i][0] == 10
                else {}
            )
            | (
                {
                    'scene': {
                        k: v
                        if isinstance(v, str)
                        else v.model_dump(exclude_unset=True, exclude_none=True)
                        for k, v in p.scene.items()
                    }
                }
                if isinstance(p, models.Scene) and self.nodes[i][0] == 10
                else {}
            )
            | (
                {'_program': self.program_metadata[i]}
                if i in self.program_metadata
                else {}
            )
            | (
                {'_implicit_instrument': True}
                if isinstance(p, models.ProgramChange)
                and p.bindings
                and p.instrument is None
                else {}
            )
            | self.derivations.get(i, {})
            | ({'_multistate': multistates[i]} if i in multistates else {})
            | (
                {'_document': p.document}
                if isinstance(p, models.Reference) and p.document
                else {}
            )
            for i, p in enumerate(self.values)
        }

    def pack(
        self, roots: list[int], switches: list[bytes], triggers: list[bytes]
    ) -> bytes:
        trigger_data = (
            b'CTRG' + b''.join(triggers) if any(t[0] != 255 for t in triggers) else b''
        )
        prefix = (
            GRAPH.size
            + len(self.nodes) * 4
            + len(roots) * 2
            + len(switches) * SWITCH.size
            + len(self.named) * NAMED.size
            + len(trigger_data)
        )
        offsets: list[int] = []
        for n in self.nodes:
            offsets.append(prefix)
            prefix += len(n)
        return (
            GRAPH.pack(
                b'CPAT',
                prefix,
                len(self.nodes),
                len(switches),
                len(roots),
                len(self.named),
            )
            + b''.join(struct.pack('<I', o) for o in offsets)
            + b''.join(struct.pack('<H', r) for r in roots)
            + b''.join(switches)
            + b''.join(NAMED.pack(k.encode('utf-8'), v) for k, v in self.named.items())
            + trigger_data
            + b''.join(self.nodes)
        )
