"""Setup and instrument-table formats, separate from hardware catalogues."""

import re
from enum import StrEnum, auto
from fractions import Fraction
from functools import cached_property
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    AliasChoices,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Discriminator,
    Field,
    StrictStr,
    Tag,
    TypeAdapter,
    field_serializer,
    field_validator,
    model_validator,
)
from reccy.configuration import units

from ..animation.asset import Geometry
from ..fonts.catalogue import UI_FONTS


def millisecond_resolution(value: float) -> float:
    if value != round(value * 1000) / 1000:
        raise ValueError('duration must be a whole number of milliseconds')
    return value


def arpeggiator_fraction(value: str) -> Fraction:
    try:
        return Fraction(value)
    except ZeroDivisionError:
        raise ValueError(
            'arpeggiator fractions require a nonzero denominator'
        ) from None


def integer_as_text(value: object) -> object:
    return str(value) if type(value) is int else value


def parse_tags(value: object) -> object:
    if isinstance(value, str):
        return [t.strip() for t in re.split('[,:]', value) if t.strip()]
    return value


def parse_pickup(value: object) -> object:
    if isinstance(value, str) and value in ('none', 'None'):
        return None
    return value


def parse_page_type(value: object) -> object:
    return 'browser' if value == 'patch-chooser' else value


def patch_list_key(key: str, parent: list[str | int]) -> str:
    if not parent:
        return {
            'patch_cycles': 'patch_lists',
            'max_patch_cycles': 'max_patch_lists',
        }.get(key, key)
    if parent == ['scrolling'] and key == 'cycles':
        return 'patch_lists'
    if len(parent) == 3 and parent[0] == 'patch_views' and parent[2] == 'line_styles':
        return patch_list_field(key)
    return key


def patch_list_field(name: str) -> str:
    return 'patch_list.name' if name == 'patch_cycle.name' else name


def normalize_patch_list_fields(value: dict[str, object]) -> dict[str, object]:
    result = normalize_patch_list_keys(value, [])
    if isinstance(scrolling := result.get('scrolling'), dict):
        result['scrolling'] = normalize_patch_list_keys(scrolling, ['scrolling'])
    if isinstance(views := result.get('patch_views'), dict):
        result['patch_views'] = {
            n: normalize_patch_view(p) if isinstance(p, dict) else p
            for n, p in views.items()
        }
    if isinstance(inheritance := result.get('inheritance'), dict) and isinstance(
        removals := inheritance.get('remove'), list
    ):
        result['inheritance'] = inheritance | {
            'remove': [
                [patch_list_key(k, p[:i]) for i, k in enumerate(p)]
                if isinstance(p, list) and all(isinstance(k, str) for k in p)
                else p
                for p in removals
            ]
        }
    return result


def normalize_patch_list_keys(
    value: dict[str, object], parent: list[str | int]
) -> dict[str, object]:
    result: dict[str, object] = {}
    for k, v in value.items():
        name = patch_list_key(k, parent)
        if name in result:
            raise ValueError(f'{name}: both old and new patch list keys supplied')
        result[name] = v
    return result


def normalize_patch_view(value: dict[str, object]) -> dict[str, object]:
    result = dict(value)
    if isinstance(fields := value.get('fields'), list):
        result['fields'] = [
            patch_list_field(f) if isinstance(f, str) else f for f in fields
        ]
    if isinstance(styles := value.get('line_styles'), dict):
        result['line_styles'] = normalize_patch_list_keys(
            styles, ['patch_views', '', 'line_styles']
        )
    return result


def parse_movies(value: object) -> object:
    if isinstance(value, str):
        if not value:
            return []
        entries: list[str] = []
        for entry in value.split(':'):
            if (
                entries
                and re.fullmatch('[A-Za-z]', entries[-1])
                and entry.startswith(('/', '\\'))
            ):
                entries[-1] += ':' + entry
            else:
                entries.append(entry)
        return entries
    return value


def infer_patch_type(value: object) -> object:
    if isinstance(value, str):
        return {'patch': value}
    if isinstance(value, dict) and value.get('operation') in (
        'next-patch-cycle',
        'previous-patch-cycle',
    ):
        return value | {'operation': value['operation'].removesuffix('cycle') + 'list'}
    if not isinstance(value, dict) or any(
        k in value
        for k in (
            'type',
            'parent',
            'patch',
            'patches',
            'operation',
            'duration',
            'scene',
        )
    ):
        return value
    if ('bindings' in value or 'midi' in value) and not any(
        k in value for k in (*IMPLIED_MIDI_TYPES, 'note', 'value')
    ):
        return value | {'patches': []}
    types = {t for k, t in IMPLIED_MIDI_TYPES.items() if k in value}
    if 'note' in value:
        types.add('polyphonic-key-pressure' if 'pressure' in value else 'note-on')
        types.discard('channel-pressure')
    if not types and 'value' in value:
        types.add('pitch-bend')
    if len(types) > 1:
        raise ValueError('ambiguous patch fields; specify type explicitly')
    if types:
        return value | {'type': next(iter(types))}
    return value


def parse_binding(value: object) -> 'Patch | SwitchBinding | ExpressionAssignment':
    if isinstance(value, (SwitchBinding, ExpressionAssignment)):
        return value
    if isinstance(value, dict):
        if 'on' in value or 'steps' in value:
            return SwitchBinding.model_validate(value)
        if (
            'controller' in value
            and 'value' not in value
            and not any(
                k in value
                for k in ('type', 'parent', 'patch', 'patches', 'operation', 'duration')
            )
        ):
            return ExpressionAssignment.model_validate(value)
    return patch_adapter.validate_python(value)


class Bank(BaseModel, frozen=True):
    msb: Annotated[int, Field(strict=True, ge=0, le=127)] | None = None
    lsb: Annotated[int, Field(strict=True, ge=0, le=127)] | None = None

    @model_validator(mode='after')
    def require_component(self) -> 'Bank':
        if self.msb is None and self.lsb is None:
            raise ValueError('bank mapping needs msb or lsb')
        return self

    model_config = ConfigDict(extra='forbid')


class InstrumentProfile(BaseModel, frozen=True):
    instrument: str
    name: str
    banks: dict[int, Bank] = Field(default_factory=dict)
    sysex: list[str] = Field(default_factory=list)

    model_config = ConfigDict(extra='forbid')


class Instrument(BaseModel, frozen=True):
    instrument: str
    patches: dict[str, object] = Field(default_factory=dict)
    controllers: dict[
        Annotated[str, Field(min_length=1)],
        Annotated[int, Field(strict=True, ge=0, le=127)],
    ] = Field(default_factory=dict)
    profile: str = 'default'
    channel: Annotated[int, Field(strict=True, ge=1, le=16)]
    output: str

    model_config = ConfigDict(extra='forbid')


class Style(BaseModel, frozen=True):
    image: str | None = None
    background_color: str | None = None
    foreground_color: str | None = None
    font_name: str | None = None
    horizontal_scale: (
        Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False)] | None
    ) = None

    @model_validator(mode='before')
    @classmethod
    def artwork_field(cls, value: object) -> object:
        if isinstance(value, dict) and 'icon' in value:
            raise ValueError('rename style.icon to style.image')
        return value

    model_config = ConfigDict(extra='forbid')


class BindingView(BaseModel, frozen=True):
    font_name: str = 'Arimo'
    maximum_size: Annotated[int, Field(strict=True, ge=8, le=48)] = 18
    detail_size: Annotated[int, Field(strict=True, ge=8, le=48)] = 18
    status_size: Annotated[int, Field(strict=True, ge=8, le=48)] = 18
    status_style: Style | None = None
    align: Literal['switch', 'left'] = 'switch'
    show_labels: bool = False
    status: Annotated[str, Field(max_length=63)] = ''

    model_config = ConfigDict(extra='forbid')


class Inherits(StrEnum):
    none = auto()
    switch = auto()
    expression = auto()
    both = auto()


class BindingScope(BaseModel, frozen=True):
    bindings: dict[str, object] | None = None

    @field_validator('bindings')
    @classmethod
    def control_bindings(
        cls, value: dict[str, object] | None
    ) -> dict[str, object] | None:
        return (
            None if value is None else {k: parse_binding(v) for k, v in value.items()}
        )

    model_config = ConfigDict(extra='forbid')


class PageNavigation(BaseModel, frozen=True):
    page_forward: str | None = None
    page_back: str | None = None

    model_config = ConfigDict(extra='forbid')


class Presentation(BindingScope, frozen=True):
    fast_switches: Annotated[str, Field(strict=True)] | None = None
    navigation: PageNavigation | None = None
    pickup: Annotated[
        Annotated[bool, Field(strict=True)] | None, BeforeValidator(parse_pickup)
    ] = None
    name: str | None = None
    display_name: str | None = None
    switch_label: str | None = None
    scene_status: str | None = None
    style: Style | None = None
    seed: Annotated[int, Field(strict=True)] | None = None
    tags: Annotated[list[str], BeforeValidator(parse_tags)] = Field(
        default_factory=list
    )
    bindings: dict[str, object] | None = None
    inherits: Inherits = Inherits.expression
    binding_view: BindingView | None = None
    midi: dict[str, object] | None = None

    @field_serializer('binding_view', when_used='unless-none')
    def serialize_binding_view(self, value: BindingView) -> dict[str, object]:
        return value.model_dump(exclude_unset=True, exclude_none=True)

    model_config = ConfigDict(extra='forbid')


class MidiStream(Presentation, frozen=True):
    operation: Literal['midi-stream']
    stream: Annotated[str, Field(min_length=1, max_length=70)]
    enabled: Annotated[bool, Field(strict=True)]


class ValueDefinition(BaseModel, frozen=True):
    initial: (
        Annotated[bool, Field(strict=True)]
        | Annotated[int, Field(strict=True, ge=-32768, le=32767)]
    )
    minimum: Annotated[int, Field(strict=True, ge=-32768, le=32767)] | None = None
    maximum: Annotated[int, Field(strict=True, ge=-32768, le=32767)] | None = None

    @model_validator(mode='after')
    def limits(self) -> 'ValueDefinition':
        if isinstance(self.initial, bool):
            if self.minimum is not None or self.maximum is not None:
                raise ValueError('flags do not have integer bounds')
        elif (
            self.minimum is None
            or self.maximum is None
            or not self.minimum <= self.initial <= self.maximum
        ):
            raise ValueError('integer values require minimum <= initial <= maximum')
        return self

    model_config = ConfigDict(extra='forbid')


class ValueRead(BaseModel, frozen=True):
    read: Annotated[str, Field(strict=True, min_length=1)] | None = None
    counter: Annotated[str, Field(strict=True, min_length=1)] | None = None
    instrument: Annotated[str, Field(strict=True, min_length=1)] | None = None
    output: Annotated[str, Field(strict=True, min_length=1)] | None = None
    channel: Annotated[int, Field(strict=True, ge=1, le=16)] | None = None
    controller: Annotated[int, Field(strict=True, ge=0, le=127)] | StrictStr | None = (
        None
    )
    program: Annotated[bool, Field(strict=True)] | None = None
    resolution: Literal[7, 14] = 7
    add: Annotated[int, Field(strict=True, ge=-32768, le=32767)] | None = None
    minimum: Annotated[int, Field(strict=True, ge=-32768, le=32767)] | None = None
    maximum: Annotated[int, Field(strict=True, ge=-32768, le=32767)] | None = None
    unknown: (
        Annotated[bool, Field(strict=True)]
        | Annotated[int, Field(strict=True, ge=-32768, le=32767)]
        | None
    ) = None
    boundary: Literal['clamp', 'wrap'] = 'clamp'

    @model_validator(mode='after')
    def source(self) -> 'ValueRead':
        midi = self.controller is not None or self.program is not None
        if sum((self.read is not None, self.counter is not None, midi)) != 1:
            raise ValueError('a value read requires exactly one source')
        if self.controller is not None and self.program is not None:
            raise ValueError('a MIDI read selects one controller or the program')
        if self.program is False:
            raise ValueError('set program to true to read the MIDI program')
        if not midi and any(
            v is not None for v in (self.instrument, self.output, self.channel)
        ):
            raise ValueError('a MIDI route requires a controller or program')
        if self.resolution == 14 and self.controller is None:
            raise ValueError('14-bit resolution requires a MIDI controller')
        if self.add is None and (
            self.minimum is not None
            or self.maximum is not None
            or self.boundary == 'wrap'
        ):
            raise ValueError('step limits and boundary require add')
        if (
            self.minimum is not None
            and self.maximum is not None
            and self.minimum > self.maximum
        ):
            raise ValueError('minimum exceeds maximum')
        return self

    model_config = ConfigDict(extra='forbid')


ValueOperand = (
    Annotated[bool, Field(strict=True)]
    | Annotated[int, Field(strict=True, ge=-32768, le=32767)]
    | ValueRead
)


class Condition(BaseModel, frozen=True):
    left: ValueOperand | None = None
    equal: ValueOperand | None = None
    below: ValueOperand | None = None
    above: ValueOperand | None = None
    at_most: ValueOperand | None = None
    at_least: ValueOperand | None = None
    known: ValueOperand | None = None
    not_: Annotated['Condition | ValueOperand | None', Field(alias='not')] = None
    all: (
        Annotated[list['Condition | ValueOperand'], Field(min_length=1, max_length=255)]
        | None
    ) = None
    any: (
        Annotated[list['Condition | ValueOperand'], Field(min_length=1, max_length=255)]
        | None
    ) = None

    @model_validator(mode='after')
    def predicate(self) -> 'Condition':
        comparisons = ('equal', 'below', 'above', 'at_most', 'at_least')
        if (
            sum(
                getattr(self, k) is not None
                for k in (*comparisons, 'known', 'not_', 'all', 'any')
            )
            != 1
        ):
            raise ValueError('a condition requires exactly one predicate')
        if (self.left is not None) != any(
            getattr(self, k) is not None for k in comparisons
        ):
            raise ValueError('comparisons require a left operand')
        return self

    model_config = ConfigDict(
        extra='forbid', populate_by_name=True, serialize_by_alias=True
    )


class ProgramChange(Presentation, frozen=True):
    type: Literal['program-change']
    instrument: str | None = None
    program: Annotated[int, Field(strict=True, ge=1, le=128)] | StrictStr | ValueRead
    volume: Annotated[int, Field(strict=True, ge=0, le=127)] | None = None
    pan: Annotated[int, Field(strict=True, ge=-64, le=63)] | None = None
    bank: Annotated[int, Field(strict=True, ge=0)] | None = None


class OutputMessage(Presentation, frozen=True):
    type: str
    output: str | None = None


class ChannelMessage(OutputMessage, frozen=True):
    channel: Annotated[int, Field(strict=True, ge=1, le=16)] | None = None


class ControlChange(ChannelMessage, frozen=True):
    type: Literal['control-change']
    instrument: str | None = None
    controller: Annotated[int, Field(strict=True, ge=0, le=127)] | StrictStr
    value: Annotated[int, Field(strict=True, ge=0, le=16383)] | ValueRead = 0
    resolution: Literal[7, 14] = Field(default=7, exclude_if=lambda v: v == 7)

    @model_validator(mode='after')
    def native_resolution(self) -> 'ControlChange':
        if self.resolution == 7 and isinstance(self.value, int) and self.value > 127:
            raise ValueError('7-bit CC value exceeds 127')
        if (
            self.resolution == 14
            and isinstance(self.controller, int)
            and (self.controller > 31 or self.controller in (0, 6))
        ):
            raise ValueError('fine CC requires a continuous MSB controller in 1..31')
        return self

    @property
    def controller_number(self) -> int:
        if isinstance(self.controller, str):
            raise ValueError(f'Unresolved MIDI controller {self.controller!r}')
        return self.controller


class PitchBend(ChannelMessage, frozen=True):
    type: Literal['pitch-bend']
    value: Annotated[int, Field(strict=True, ge=-8192, le=8191)] = 0


class Nrpn(ChannelMessage, frozen=True):
    type: Literal['nrpn']
    parameter: Annotated[int, Field(strict=True, ge=0, le=16383)]
    value: Annotated[int, Field(strict=True, ge=0, le=16383)]
    resolution: Literal[7, 14] = Field(default=14, exclude_if=lambda v: v == 14)

    @model_validator(mode='after')
    def native_resolution(self) -> 'Nrpn':
        if self.resolution == 7 and self.value > 127:
            raise ValueError('7-bit NRPN value exceeds 127')
        return self


class Rpn(ChannelMessage, frozen=True):
    type: Literal['rpn']
    parameter: Literal[1] = 1
    value: Annotated[int, Field(strict=True, ge=0, le=16383)]


class SysEx(OutputMessage, frozen=True):
    type: Literal['sysex']
    data: list[Annotated[int, Field(strict=True, ge=0, le=127)]]


class ChannelProgramChange(ChannelMessage, frozen=True):
    type: Literal['program-change']
    program: Annotated[int, Field(strict=True, ge=1, le=128)] | ValueRead


def program_address(value: object) -> str:
    if isinstance(value, dict):
        return 'channel' if 'output' in value or 'channel' in value else 'instrument'
    return 'instrument' if isinstance(value, ProgramChange) else 'channel'


class Note(ChannelMessage, frozen=True):
    type: Literal['note-on', 'note-off']
    note: Annotated[int, Field(strict=True, ge=0, le=127)]
    velocity: Annotated[int, Field(strict=True, ge=0, le=127)]


class ChannelPressure(ChannelMessage, frozen=True):
    type: Literal['channel-pressure']
    pressure: Annotated[int, Field(strict=True, ge=0, le=127)]


class PolyphonicKeyPressure(ChannelMessage, frozen=True):
    type: Literal['polyphonic-key-pressure']
    note: Annotated[int, Field(strict=True, ge=0, le=127)]
    pressure: Annotated[int, Field(strict=True, ge=0, le=127)]


class SongPositionPointer(OutputMessage, frozen=True):
    type: Literal['song-position-pointer']
    position: Annotated[int, Field(strict=True, ge=0, le=16383)]


class SongSelect(OutputMessage, frozen=True):
    type: Literal['song-select']
    song: Annotated[int, Field(strict=True, ge=0, le=127)]


class SystemMessage(OutputMessage, frozen=True):
    type: Literal[
        'tune-request',
        'timing-clock',
        'start',
        'continue',
        'stop',
        'active-sensing',
        'system-reset',
    ]


class Counter(BaseModel, frozen=True):
    type: Literal['program-change', 'control-change']
    output: str
    channel: Annotated[int, Field(strict=True, ge=1, le=16)]
    controller: Annotated[int, Field(strict=True, ge=0, le=127)] | None = None
    initial: Annotated[int, Field(strict=True)]
    minimum: Annotated[int, Field(strict=True)]
    maximum: Annotated[int, Field(strict=True)]
    step: Annotated[int, Field(strict=True, ge=-32767, le=32767)] = 1
    boundary: Literal['wrap', 'bounce'] = 'wrap'

    @model_validator(mode='after')
    def limits(self) -> 'Counter':
        low, high = (1, 128) if self.type == 'program-change' else (0, 127)
        if not low <= self.minimum <= self.initial <= self.maximum <= high:
            raise ValueError(
                f'counter limits and initial must be ordered within {low}..{high}'
            )
        if not self.step:
            raise ValueError('counter step must be nonzero')
        if (self.type == 'control-change') != (self.controller is not None):
            raise ValueError(
                'controller is required for CC and forbidden for PC counters'
            )
        return self

    model_config = ConfigDict(extra='forbid')


class ScrollCounter(Presentation, frozen=True):
    operation: Literal['scroll-counter']
    counter: str
    direction: Literal['forward', 'backward'] = 'forward'


class ValueAction(Presentation, frozen=True):
    operation: Literal['set', 'toggle', 'reset']
    target: Annotated[str, Field(strict=True, min_length=1)]
    value: ValueOperand | None = None

    @model_validator(mode='after')
    def assignment(self) -> 'ValueAction':
        if (self.operation == 'set') != (self.value is not None):
            raise ValueError('set requires a value and toggle and reset forbid one')
        return self


class Conditional(Presentation, frozen=True):
    operation: Literal['if']
    condition: Condition | ValueOperand
    then: 'Patch'
    else_: Annotated['Patch | None', Field(alias='else')] = None

    model_config = ConfigDict(
        extra='forbid', populate_by_name=True, serialize_by_alias=True
    )


class CounterMessage(ChannelMessage, frozen=True):
    type: Literal['counter-message']
    counter: str
    change: Literal['none', 'increase', 'decrease'] = 'none'
    wrap: bool = True


class Brightness(Presentation, frozen=True):
    operation: Literal['brightness']
    value: Annotated[int, Field(strict=True, ge=0, le=255)]


class UsbMidiInterface(Presentation, frozen=True):
    operation: Literal['usb-midi-interface']
    value: Annotated[bool, Field(strict=True)]


class GlobalSetting(Presentation, frozen=True):
    operation: Literal['global-setting']
    setting: Annotated[str, Field(strict=True, min_length=1)]
    value: bool | int | float | str | list[str] | None = None


class Navigation(Presentation, frozen=True):
    operation: Literal[
        'next-patch',
        'previous-patch',
        'next-patch-list',
        'previous-patch-list',
        'activate-selection',
        'undo',
        'back',
        'next-song-step',
        'previous-song-step',
        'next-bank',
        'previous-bank',
        'next-bank-page',
        'previous-bank-page',
    ]


class Shift(Presentation, frozen=True):
    operation: Literal['shift', 'unshift']


class Relay(Presentation, frozen=True):
    operation: Literal['relay']
    relay: str
    action: Literal['engage', 'disengage', 'toggle', 'pulse']
    duration: (
        Annotated[
            float,
            Field(strict=True, ge=0.001, le=65.535),
            units.unit_validator('second'),
            AfterValidator(millisecond_resolution),
        ]
        | None
    ) = None

    @model_validator(mode='after')
    def pulse_duration(self) -> 'Relay':
        if (self.action == 'pulse') != (self.duration is not None):
            raise ValueError(
                'duration is required for pulse and forbidden for other relay actions'
            )
        return self


class Keyboard(Presentation, frozen=True):
    operation: Literal['keyboard']
    action: Literal['press', 'release']
    keys: Annotated[
        list[Annotated[int, Field(strict=True, ge=4, le=115)]],
        Field(min_length=1, max_length=6),
    ]
    modifiers: Annotated[int, Field(strict=True, ge=0, le=255)] = 0


class MidiFilenameError(ValueError):
    """A MIDI file name cannot be represented on the pedal."""


class MidiPlaybackSettings(Presentation, frozen=True):
    filename: Annotated[str, Field(max_length=95)] = ''
    outputs: Annotated[list[str], Field(min_length=1)] | None = None
    loops: Annotated[int, Field(strict=True, ge=0, le=4294967295)] = 1
    pre_delay: Annotated[
        int, Field(strict=True, ge=0, le=4294967295), units.unit_validator('second')
    ] = 0
    post_delay: Annotated[
        int, Field(strict=True, ge=0, le=4294967295), units.unit_validator('second')
    ] = 0
    speed: Annotated[float, Field(gt=0, allow_inf_nan=False)] = 1.0
    reverse: bool = False
    transpose: Annotated[int, Field(strict=True, ge=-127, le=127)] = 0
    output_channel: Annotated[int, Field(strict=True, ge=1, le=16)] | None = None

    @field_validator('filename')
    @classmethod
    def basename(cls, value: str) -> str:
        if value in ('.', '..') or any(
            c in '/\\' or not 32 <= ord(c) <= 126 for c in value
        ):
            raise MidiFilenameError('filename must be an ASCII basename')
        return value

    @field_validator('outputs')
    @classmethod
    def unique_outputs(cls, value: list[str] | None) -> list[str] | None:
        if value is not None and len(value) != len(set(value)):
            raise ValueError('duplicate MIDI output')
        return value


class PlayMidiFile(MidiPlaybackSettings, frozen=True):
    operation: Literal['play-midi-file']


class TapTempo(Presentation, frozen=True):
    operation: Literal['tap-tempo']
    switch_label: str | None = 'Tempo {tempo}'


class MidiLooperAction(Presentation, frozen=True):
    operation: Literal['midi-looper']
    action: Literal[
        'record',
        'play-stop',
        'undo',
        'clear',
        'save',
        'load',
        'direction',
        'finish-take',
    ]
    filename: Annotated[
        str, Field(max_length=95), AfterValidator(PlayMidiFile.basename)
    ] = ''

    @model_validator(mode='after')
    def load_filename(self) -> 'MidiLooperAction':
        if bool(self.filename) != (self.action == 'load'):
            raise ValueError(
                'filename is required for load and forbidden for other looper actions'
            )
        return self


class MidiRecordingSettings(Presentation, frozen=True):
    channels: Annotated[
        list[Annotated[int, Field(strict=True, ge=1, le=16)]], Field(min_length=1)
    ] = Field(default_factory=lambda: list(range(1, 17)))
    inputs: Annotated[list[str], Field(min_length=1)] | None = None

    @model_validator(mode='after')
    def unique_filters(self) -> 'MidiRecordingSettings':
        if len(self.channels) != len(set(self.channels)) or (
            self.inputs is not None and len(self.inputs) != len(set(self.inputs))
        ):
            raise ValueError('duplicate MIDI recording filter')
        return self


class RecordMidiFile(MidiRecordingSettings, frozen=True):
    operation: Literal['record-midi-file']


class FinishMidiFile(Presentation, frozen=True):
    operation: Literal['finish-midi-file']


class MidiRecorder(MidiPlaybackSettings, MidiRecordingSettings, frozen=True):
    operation: Literal['midi-recorder']
    switches: Annotated[int, Field(strict=True, ge=1, le=6)] = 1
    extend: Literal['left', 'right'] | None = None


class StockFirmware(Presentation, frozen=True):
    operation: Literal['stock-firmware']
    exit_buttons: str | None = None

    @field_validator('exit_buttons')
    @classmethod
    def button_pair(cls, value: str | None) -> str | None:
        if value is None:
            return None
        buttons = value.split('+')
        if (
            len(buttons) != 2
            or any(
                not b or len(b) > 31 or any(not 32 <= ord(c) <= 126 for c in b)
                for b in buttons
            )
            or buttons[0] == buttons[1]
        ):
            raise ValueError(
                'exit_buttons must be two distinct input identifiers joined by +'
            )
        return '+'.join(sorted(buttons))


class Sequence(Presentation, frozen=True):
    patches: list['Patch']


class Scene(Sequence, frozen=True):
    scene: dict[str, 'StrictStr | SwitchBinding']
    patches: list['Patch'] = Field(default_factory=list)
    song_navigation: Annotated[bool, Field(strict=True)] = True
    cleanup: 'Patch | None' = None


class Reference(Presentation, frozen=True):
    patch: str
    document: str | None = None


class Delay(Presentation, frozen=True):
    type: Literal['delay'] = 'delay'
    duration: Annotated[
        float,
        Field(strict=True, ge=0.001, le=65.535),
        units.unit_validator('second'),
        AfterValidator(millisecond_resolution),
    ]


class Banked(Presentation, frozen=True):
    type: Literal['banked'] = 'banked'
    patches: dict[str, object] = Field(default_factory=dict)
    banks: dict[
        Annotated[int, Field(ge=0, le=127)],
        dict[Annotated[int, Field(ge=0, le=3)], str],
    ] = Field(default_factory=dict)
    bank_count: Annotated[int, Field(strict=True, ge=1, le=128)]
    page_count: Annotated[int, Field(strict=True, ge=1, le=4)] = 1
    page_counts: dict[
        Annotated[int, Field(ge=0, le=127)],
        Annotated[int, Field(strict=True, ge=1, le=4)],
    ] = Field(default_factory=dict)
    initial_bank: Annotated[int, Field(strict=True, ge=0, le=127)] = 0
    chords: dict[str, list[str]] = Field(default_factory=dict)


class Derived(BaseModel, frozen=True):
    parent: str
    type: Literal['derived'] = 'derived'
    # Overrides are checked against the parent's concrete patch type at compile time.
    model_config = ConfigDict(extra='allow')


ConcretePatch = (
    Delay
    | Reference
    | Sequence
    | Scene
    | Annotated[
        Brightness
        | UsbMidiInterface
        | GlobalSetting
        | Navigation
        | Shift
        | StockFirmware
        | PlayMidiFile
        | RecordMidiFile
        | FinishMidiFile
        | MidiRecorder
        | TapTempo
        | MidiLooperAction
        | MidiStream
        | Relay
        | Keyboard
        | ScrollCounter
        | ValueAction
        | Conditional,
        Field(discriminator='operation'),
    ]
    | Annotated[
        Annotated[
            Annotated[ProgramChange, Tag('instrument')]
            | Annotated[ChannelProgramChange, Tag('channel')],
            Discriminator(program_address),
        ]
        | ControlChange
        | CounterMessage
        | Banked
        | PitchBend
        | Nrpn
        | Rpn
        | SysEx
        | Note
        | ChannelPressure
        | PolyphonicKeyPressure
        | SongPositionPointer
        | SongSelect
        | SystemMessage,
        Field(discriminator='type'),
    ]
)
Patch = Annotated[Derived | ConcretePatch, BeforeValidator(infer_patch_type)]


class TablePatch(BaseModel, frozen=True):
    instrument: str
    profile: str = 'default'
    program: Annotated[int, Field(strict=True, ge=1, le=128)]
    bank: Annotated[int, Field(strict=True, ge=0)] | None = None
    name: str | None = None
    display_name: str | None = None
    names: dict[str, str] = Field(default_factory=dict)
    range: str | None = None
    description: str | None = None
    style: Style | None = None
    tags: Annotated[list[str], BeforeValidator(parse_tags)] = Field(
        default_factory=list
    )

    model_config = ConfigDict(extra='forbid')


class ProgramTagSlot(BaseModel, frozen=True):
    program: Annotated[int, Field(strict=True, ge=1, le=128)]
    bank: Annotated[int, Field(strict=True, ge=0)] | None = None

    model_config = ConfigDict(extra='forbid')


class ProgramTagReference(BaseModel, frozen=True):
    name: Annotated[str, Field(min_length=1)]
    slots: Annotated[list[ProgramTagSlot], Field(min_length=1)]

    model_config = ConfigDict(extra='forbid')


class Definitions(BaseModel, frozen=True):
    profiles: list[InstrumentProfile]
    programs: list[TablePatch] = Field(default_factory=list)

    model_config = ConfigDict(extra='forbid')


class PatchView(BaseModel, frozen=True):
    fields: list[str] = Field(
        default_factory=lambda: ['patch_list.name', 'display_name']
    )
    style: Style | None = None
    line_styles: dict[str, Style] = Field(default_factory=dict)

    @model_validator(mode='after')
    def unique_fields(self) -> 'PatchView':
        if len(self.fields) != len(set(self.fields)):
            raise ValueError('duplicate page field')
        if any(n not in self.fields for n in self.line_styles):
            raise ValueError('line_styles must refer to fields on this page')
        return self

    model_config = ConfigDict(extra='forbid')


class Display(BaseModel, frozen=True):
    view: str = 'patch'
    pad: (
        Annotated[int, Field(strict=True, ge=0, le=255), units.unit_validator('pixel')]
        | None
    ) = None
    style: Style | None = None

    model_config = ConfigDict(extra='forbid')


class Displays(BaseModel, frozen=True):
    next: Display = Field(default_factory=Display)
    sent: Display = Field(default_factory=Display)
    undo: Display = Field(default_factory=Display)

    model_config = ConfigDict(extra='forbid')


class Parameter(BaseModel, frozen=True):
    value: str | int | float | bool | None = None
    style: Style | None = None

    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)


class FontMetrics(BaseModel, frozen=True):
    line_height: units.Pixels
    top: units.Pixels = 0
    glyphs: str = ''
    runs: dict[str, list[int]] = Field(default_factory=dict)
    characters: dict[str, list[int]] = Field(default_factory=dict)

    @cached_property
    def data(self) -> bytes:
        return bytes.fromhex(self.glyphs)


class FontFace(BaseModel, frozen=True):
    horizontal_scale: Annotated[
        float, Field(strict=True, gt=0, allow_inf_nan=False)
    ] = 1.0
    name: str
    id: int
    sizes: dict[units.Pixels, FontMetrics]
    asset: int = 0


class SwitchGestures(BaseModel, frozen=True):
    release: Patch | None = None
    long_press: Patch | None = None
    long_release: Patch | None = None
    double_tap: Patch | None = None
    double_release: Patch | None = None
    repeat: Patch | None = None
    long_double_tap: Patch | None = None
    long_double_release: Patch | None = None
    triple_tap: Patch | None = None
    triple_release: Patch | None = None
    long_triple_tap: Patch | None = None
    long_triple_release: Patch | None = None
    debounce: Annotated[
        float,
        Field(strict=True, ge=0.001, le=1),
        units.unit_validator('second'),
        AfterValidator(millisecond_resolution),
    ] = 0.02
    long_delay: Annotated[
        float,
        Field(strict=True, ge=0.001, le=65.535),
        units.unit_validator('second'),
        AfterValidator(millisecond_resolution),
    ] = 0.5
    double_delay: Annotated[
        float,
        Field(strict=True, ge=0.001, le=65.535),
        units.unit_validator('second'),
        AfterValidator(millisecond_resolution),
    ] = 0.3
    repeat_interval: Annotated[
        float,
        Field(strict=True, ge=0.001, le=65.535),
        units.unit_validator('second'),
        AfterValidator(millisecond_resolution),
    ] = 0.1

    @model_validator(mode='after')
    def paired_events(self) -> 'SwitchGestures':
        if (
            self.long_release is not None
            and self.long_press is None
            and self.repeat is None
        ):
            raise ValueError('long_release requires long_press or repeat')
        if self.double_release is not None and self.double_tap is None:
            raise ValueError('double_release requires double_tap')
        if self.long_double_release is not None and self.long_double_tap is None:
            raise ValueError('long_double_release requires long_double_tap')
        if self.triple_release is not None and self.triple_tap is None:
            raise ValueError('triple_release requires triple_tap')
        if self.long_triple_release is not None and self.long_triple_tap is None:
            raise ValueError('long_triple_release requires long_triple_tap')
        if (
            min(self.long_delay, self.double_delay, self.repeat_interval)
            < self.debounce
        ):
            raise ValueError('gesture timings must be at least debounce')
        return self

    model_config = ConfigDict(extra='forbid')


class SwitchEnter(BaseModel, frozen=True):
    action: Patch
    override: Annotated[bool, Field(strict=True)] = False

    model_config = ConfigDict(extra='forbid')


class ShiftedActions(BaseModel, frozen=True):
    on: Patch
    off: Patch | None = None
    gestures: SwitchGestures | None = None

    model_config = ConfigDict(extra='forbid')


class MidiTrigger(BaseModel, frozen=True):
    input: str
    channel: Annotated[int, Field(strict=True, ge=1, le=16)]
    message: Literal['note-on', 'note-off', 'control-change']
    number: Annotated[int, Field(strict=True, ge=0, le=127)]
    value: Annotated[int, Field(strict=True, ge=0, le=127)] | None = None
    consume: bool = False

    @model_validator(mode='after')
    def release_forwarding(self) -> 'MidiTrigger':
        if self.consume and self.message == 'note-off':
            raise ValueError('Note Off triggers must forward the release')
        return self

    model_config = ConfigDict(extra='forbid')


class SwitchBinding(BaseModel, frozen=True):
    name: str | None = None
    switch_label: str | None = None
    display_name: str | None = None
    style: Style | None = None
    mode: Literal['press', 'momentary', 'cycle'] = 'press'
    on: Patch | None = None
    off: Patch | None = None
    steps: Annotated[list[Patch], Field(min_length=2)] | StrictStr | None = None
    advance: Literal['press', 'release', 'both'] | None = None
    trigger: MidiTrigger | None = None
    gestures: SwitchGestures | None = None
    enter: SwitchEnter | None = None
    exit: Patch | None = None
    shifted: ShiftedActions | None = None

    @model_validator(mode='after')
    def cleanup(self) -> 'SwitchBinding':
        if self.trigger is not None and (
            self.mode not in ('press', 'cycle')
            or self.gestures is not None
            or self.shifted is not None
        ):
            raise ValueError(
                'MIDI triggers require a press or cycle '
                'without gestures or shifted actions'
            )
        if self.mode == 'cycle':
            if self.steps is None:
                raise ValueError('cycle switches require at least two steps')
            if any(
                v is not None for v in (self.on, self.off, self.gestures, self.shifted)
            ):
                raise ValueError(
                    'cycle switches forbid on, off, gestures, and shifted actions'
                )
            return self
        if self.on is None:
            raise ValueError('switch binding requires on')
        if self.steps is not None or self.advance is not None:
            raise ValueError('steps and advance require cycle mode')
        for actions in (self, self.shifted):
            if actions is None:
                continue
            if actions.gestures is not None and self.mode != 'press':
                raise ValueError('gestures require press mode')
            if self.mode == 'press' and actions.off is not None:
                raise ValueError('press switches forbid off')
            if self.mode != 'press' and actions.off is None:
                raise ValueError('momentary switches require off')
        return self

    model_config = ConfigDict(extra='forbid')


class SwitchAssignment(SwitchBinding, frozen=True):
    button: Annotated[str, Field(min_length=1, max_length=31)] | None = None

    @model_validator(mode='after')
    def button_or_trigger(self) -> 'SwitchAssignment':
        if self.button is None and (
            self.trigger is None
            or self.mode != 'press'
            or self.enter is not None
            or self.exit is not None
        ):
            raise ValueError(
                'a switch without a button requires a MIDI trigger, press mode '
                'and no hooks'
            )
        return self


class TargetPulse(BaseModel, frozen=True):
    delay: Annotated[
        float,
        Field(strict=True, ge=0, le=65.535),
        units.unit_validator('second'),
        AfterValidator(millisecond_resolution),
    ] = 2.0
    period: Annotated[
        float,
        Field(strict=True, ge=0.002, le=65.535),
        units.unit_validator('second'),
        AfterValidator(millisecond_resolution),
    ] = 4.0
    minimum: Annotated[int, Field(strict=True, ge=0, le=128)] = 64
    maximum: Annotated[int, Field(strict=True, ge=1, le=128)] = 128

    @model_validator(mode='after')
    def ordered_limits(self) -> 'TargetPulse':
        if self.minimum > self.maximum:
            raise ValueError('minimum must not exceed maximum')
        return self

    model_config = ConfigDict(extra='forbid')


class NavigationSettings(PageNavigation, frozen=True):
    song_forward: str | None = None
    song_backward: str | None = None
    hold_delay: Annotated[
        float,
        Field(strict=True, ge=0.001, le=65.535),
        units.unit_validator('second'),
        AfterValidator(millisecond_resolution),
    ] = 1.5
    repeat_interval: Annotated[
        float,
        Field(strict=True, ge=0.001, le=65.535),
        units.unit_validator('second'),
        AfterValidator(millisecond_resolution),
    ] = 1.0

    model_config = ConfigDict(extra='forbid')


class ExpressionAssignment(BaseModel, frozen=True):
    instrument: str | None = None
    output: str | None = None
    mirror_output: str | None = None
    channel: Annotated[int, Field(strict=True, ge=1, le=16)] | None = None
    controller: Annotated[int, Field(strict=True, ge=0, le=127)] | StrictStr
    minimum: Annotated[int, Field(strict=True, ge=0, le=127)] = 0
    maximum: Annotated[int, Field(strict=True, ge=0, le=127)] = 127
    reverse: bool = Field(default=False, strict=True)
    curve: Literal['linear', 'slow', 'fast'] = 'linear'

    @model_validator(mode='after')
    def ordered_range(self) -> 'ExpressionAssignment':
        if self.instrument is None and (self.output is None or self.channel is None):
            raise ValueError(
                'expression requires an instrument or an output and channel'
            )
        if self.instrument is None and isinstance(self.controller, str):
            raise ValueError('a named expression controller requires an instrument')
        if self.maximum < self.minimum:
            raise ValueError(
                'minimum exceeds maximum; use reverse for toe-to-heel control'
            )
        return self

    model_config = ConfigDict(extra='forbid')


class LooperSettings(BaseModel, frozen=True):
    inputs: Annotated[list[str], Field(min_length=1)] | None = None
    outputs: Annotated[list[str], Field(min_length=1)] | None = None
    channels: Annotated[
        list[Annotated[int, Field(strict=True, ge=1, le=16)]], Field(min_length=1)
    ] = Field(default_factory=lambda: list(range(1, 17)))
    events: Annotated[int, Field(strict=True, ge=1, le=65535)] = 512
    transpose: Annotated[int, Field(strict=True, ge=-127, le=127)] = 0
    output_channel: Annotated[int, Field(strict=True, ge=1, le=16)] | None = None

    @model_validator(mode='after')
    def unique_filters(self) -> 'LooperSettings':
        for v in (self.inputs, self.outputs, self.channels):
            if v is not None and len(v) != len(set(v)):
                raise ValueError('duplicate MIDI looper filter')
        return self

    model_config = ConfigDict(extra='forbid')


class ArpeggiatorSelection(BaseModel, frozen=True):
    kind: Literal['ascending', 'descending', 'choice', 'shuffle', 'outside_in'] = (
        'ascending'
    )

    model_config = ConfigDict(extra='forbid')


class ArpeggiatorPlayed(BaseModel, frozen=True):
    kind: Literal['played'] = 'played'
    direction: Literal['forward', 'reverse'] = 'forward'

    model_config = ConfigDict(extra='forbid')


class ArpeggiatorAlternating(BaseModel, frozen=True):
    kind: Literal['alternating'] = 'alternating'
    repeat_begin: bool = False
    repeat_end: bool = False

    model_config = ConfigDict(extra='forbid')


ArpeggiatorRatio = Annotated[
    str, BeforeValidator(integer_as_text, json_schema_input_type=str | int)
]


class ArpeggiatorWalk(BaseModel, frozen=True):
    kind: Literal['walk'] = 'walk'
    cycle: bool = False
    prob_up: ArpeggiatorRatio = '1/2'
    prob_down: ArpeggiatorRatio = '1/2'

    @model_validator(mode='after')
    def valid_selection(self) -> 'ArpeggiatorWalk':
        up = arpeggiator_fraction(self.prob_up)
        down = arpeggiator_fraction(self.prob_down)
        if up < 0 or down < 0 or up + down > 1:
            raise ValueError(
                'walk probabilities must be nonnegative and sum to at most one'
            )
        return self

    model_config = ConfigDict(extra='forbid')


class ArpeggiatorMod(BaseModel, frozen=True):
    kind: Literal['mod'] = 'mod'
    modulus: Annotated[int, Field(strict=True, ge=2, le=4096)] = 2

    model_config = ConfigDict(extra='forbid')


class ArpeggiatorRhythm(BaseModel, frozen=True):
    kind: Literal['grid'] = 'grid'
    step: str = '1/4 beat'

    @field_validator('step', mode='before', json_schema_input_type=str | int)
    @classmethod
    def integer_step(cls, value: object) -> object:
        return f'{value} beat' if type(value) is int else value

    @field_validator('step')
    @classmethod
    def valid_step(cls, value: str) -> str:
        if (
            not value.endswith(' beat')
            or not 0 < arpeggiator_fraction(value[:-5]) <= 64
        ):
            raise ValueError(
                'arpeggiator step must be a positive duration up to 64 beats'
            )
        return value

    model_config = ConfigDict(extra='forbid')


class ArpeggiatorSettings(LooperSettings, frozen=True):
    events: Annotated[int, Field(strict=True, ge=1, le=65535)] = 128
    mode: Literal['poly', 'mono'] = 'poly'
    selection: Annotated[
        ArpeggiatorSelection
        | ArpeggiatorPlayed
        | ArpeggiatorAlternating
        | ArpeggiatorWalk
        | ArpeggiatorMod,
        Field(discriminator='kind'),
    ] = Field(default_factory=ArpeggiatorSelection)
    rhythm: ArpeggiatorRhythm = Field(default_factory=ArpeggiatorRhythm)
    gate: ArpeggiatorRatio = '4/5'
    seed: Annotated[int, Field(strict=True, ge=1, le=4294967295)] = 42

    @field_validator('gate')
    @classmethod
    def valid_gate(cls, value: str) -> str:
        if not 0 < arpeggiator_fraction(value) <= 1:
            raise ValueError(
                'arpeggiator gate must be greater than zero and at most one'
            )
        return value

    model_config = ConfigDict(extra='forbid')


class ContactStyle(BaseModel, frozen=True):
    image: str | None = None
    background_color: str | None = None
    foreground_color: str | None = None
    font_name: str | None = None

    model_config = ConfigDict(extra='forbid')


MemonDuration = Annotated[
    float,
    Field(ge=0, le=65.535),
    units.unit_validator('second'),
    AfterValidator(millisecond_resolution),
]
MemonInterval = Annotated[int, Field(strict=True, ge=-127, le=127)]
DEFAULT_MEMON_START_DELAY = 2.0
DEFAULT_MEMON_ROUND_DELAY = 1.0


class MemonStyle(BaseModel, frozen=True):
    font: str = 'AtkinsonNextSemiBold'
    foreground_color: str = 'white'
    background_color: str = 'black'
    tile_colors: list[str] = Field(
        default_factory=lambda: ['0x884DFF', '0xFF7A1A', '0x00B8A0', '0xFFF1D6'],
        min_length=4,
        max_length=4,
    )
    color_offset: Annotated[int, Field(strict=True, ge=0, le=255)] = 64

    model_config = ConfigDict(extra='forbid')


class Memon(BaseModel, frozen=True):
    channel: Annotated[int, Field(strict=True, ge=1, le=16)] = 1
    device: str = 'din'
    notes: list[MemonInterval] = Field(
        default_factory=lambda: [0, 4, 7, 10], min_length=4, max_length=4
    )
    note_offset: Annotated[int, Field(strict=True, ge=0, le=127)] = 60
    velocity: Annotated[int, Field(strict=True, ge=1, le=127)] = 100
    start_delay: MemonDuration = DEFAULT_MEMON_START_DELAY
    round_delay: MemonDuration = DEFAULT_MEMON_ROUND_DELAY
    note_duration: MemonDuration = 0.5
    gap_duration: MemonDuration = 0.5
    error_duration: MemonDuration = 4.0
    error_chord: list[MemonInterval] = Field(default_factory=list, max_length=4)
    timeout: MemonDuration = 5.0
    show_remaining_time: bool = True
    repeat_requests: bool = False
    timed: bool = True
    cooperative: bool = False
    mono: bool = True
    style: MemonStyle = Field(default_factory=MemonStyle)

    @model_validator(mode='after')
    def playable_notes(self) -> 'Memon':
        if not self.note_duration or not self.error_duration:
            raise ValueError('Memon note and error durations must be positive')
        if any(
            not 0 <= self.note_offset + n <= 127 for n in self.notes + self.error_chord
        ):
            raise ValueError('Memon notes plus note_offset must be in 0..127')
        return self

    model_config = ConfigDict(extra='forbid')


class PageSettings(BaseModel, frozen=True):
    memon: Memon | None = None
    contact_style: ContactStyle | None = None
    arpeggiator: ArpeggiatorSettings | None = None
    looper: LooperSettings | None = None
    expression: dict[str, ExpressionAssignment] = Field(default_factory=dict)
    clock_outputs: list[str] = Field(default_factory=list)
    clock_bpms: Annotated[
        list[Annotated[int, Field(strict=True, ge=20, le=600)]],
        Field(min_length=1, max_length=4),
    ] = Field(default_factory=lambda: [120])
    autoselect_clock: Annotated[bool, Field(strict=True)] = True
    refresh_interval: Annotated[
        float,
        Field(strict=True, ge=0.001, le=65.535),
        units.unit_validator('second'),
        AfterValidator(millisecond_resolution),
    ] = 1.0
    clock_timeout: Annotated[
        float,
        Field(strict=True, ge=0.001, le=65.535),
        units.unit_validator('second'),
        AfterValidator(millisecond_resolution),
    ] = 0.250
    clocks_per_quarter: Annotated[int, Field(strict=True, ge=1, le=960)] = 24
    clock_average_beats: Annotated[int, Field(strict=True, ge=1, le=16)] = 1
    tap_intervals: Annotated[int, Field(strict=True, ge=1, le=8)] = 4
    minimum_taps: Annotated[int, Field(strict=True, ge=2, le=9)] = 2
    minimum_interval: Annotated[
        float,
        Field(strict=True, ge=0.001, le=65.535),
        units.unit_validator('second'),
        AfterValidator(millisecond_resolution),
    ] = 0.1
    reset_gap: Annotated[
        float,
        Field(strict=True, ge=0.001, le=65.535),
        units.unit_validator('second'),
        AfterValidator(millisecond_resolution),
    ] = 3.0
    flash_fraction: Annotated[
        float,
        Field(strict=True, ge=0.001, le=1, multiple_of=0.001),
        units.unit_validator('dimensionless'),
    ] = 0.4
    flasher_diameter: Annotated[
        int, Field(strict=True, ge=1, le=128), units.unit_validator('pixel')
    ] = 40
    annulus: Annotated[
        int, Field(strict=True, ge=1, le=64), units.unit_validator('pixel')
    ] = 5
    title_height: Annotated[
        int, Field(strict=True, ge=8, le=128), units.unit_validator('pixel')
    ] = 12
    tempo_height: Annotated[
        int, Field(strict=True, ge=8, le=128), units.unit_validator('pixel')
    ] = 40
    padding: Annotated[
        int, Field(strict=True, ge=0, le=64), units.unit_validator('pixel')
    ] = 2
    tempo_font: str = 'CourierPrime'
    status_font: str = 'TamzenBold7x13'
    title_font: str = 'AtkinsonNextSemiBold'

    @field_validator('tempo_font', 'status_font', 'title_font')
    @classmethod
    def canonical_ui_font(cls, value: str) -> str:
        if value not in UI_FONTS:
            raise ValueError('unknown canonical UI font family')
        return value

    off_color: str = '0x600000'
    on_color: str = '0xFF0000'
    ring_color: str = 'black'
    background_color: str = '0xFFF085'
    digits: Annotated[int, Field(strict=True, ge=1, le=4)] = 3
    decimals: Annotated[int, Field(strict=True, ge=0, le=2)] = 2

    @model_validator(mode='after')
    def feasible_taps(self) -> 'PageSettings':
        if self.minimum_taps > self.tap_intervals + 1:
            raise ValueError('minimum_taps exceeds tap_intervals + 1')
        if self.minimum_interval > self.reset_gap:
            raise ValueError('minimum_interval exceeds reset_gap')
        return self

    model_config = ConfigDict(extra='forbid')


TrsMode = Literal['off', 'midi-a', 'midi-b', 'expression', 'aux']


class Scrolling(BaseModel, frozen=True):
    horizontal_duration: Annotated[
        float,
        Field(strict=True, ge=0.001, le=65.535),
        units.unit_validator('second'),
        AfterValidator(millisecond_resolution),
    ] = 0.5
    vertical_duration: Annotated[
        float,
        Field(strict=True, ge=0.001, le=65.535),
        units.unit_validator('second'),
        AfterValidator(millisecond_resolution),
    ] = 0.2
    send: Literal['right', 'left', 'up', 'down'] = 'right'
    patches: Literal['right', 'left', 'up', 'down'] = 'right'
    patch_lists: Literal['right', 'left', 'up', 'down'] = 'right'

    model_config = ConfigDict(extra='forbid')


class Page(BaseModel, frozen=True):
    type: Annotated[
        Literal[
            'browser',
            'time',
            'contact',
            'status',
            'cable-test',
            'panic',
            'midi-monitor',
            'arpeggiator',
            'banked',
            'pong',
            'memon',
            'doom',
            'language',
            'calibrate',
            'None',
            'setups',
            'songs-and-setlists',
            'switches',
            'settings',
        ],
        BeforeValidator(parse_page_type),
    ] = 'browser'
    ram2_bytes: units.Bytes = Field(default=0, ge=0, le=4294967295)
    min_displays: Annotated[int, Field(strict=True, ge=0, le=255)] = 1
    give_up_displays: list[str] = Field(default_factory=list, max_length=255)
    patch: str | None = None

    @model_validator(mode='after')
    def display_allocation(self) -> 'Page':
        if len(set(self.give_up_displays)) != len(self.give_up_displays):
            raise ValueError('give_up_displays must contain each display once')
        if self.type == 'None':
            if 'min_displays' in self.model_fields_set and self.min_displays:
                raise ValueError('None must have zero minimum displays')
            object.__setattr__(self, 'min_displays', 0)
        elif self.type in ('banked', 'pong', 'memon'):
            object.__setattr__(self, 'min_displays', 3)
        elif self.type in ('language', 'time'):
            object.__setattr__(self, 'min_displays', 2)
        elif self.type != 'browser':
            object.__setattr__(self, 'min_displays', 1)
        return self

    def maximum_displays(self, available: int) -> int:
        if self.type == 'None':
            return 0
        return (
            available
            if self.type == 'browser'
            else min(
                3
                if self.type in ('banked', 'pong', 'memon')
                else 2
                if self.type in ('language', 'time')
                else 1,
                available,
            )
        )

    model_config = ConfigDict(extra='forbid')


class PageRegion(BaseModel, frozen=True):
    pages: list[str] = Field(min_length=1, max_length=255)

    model_config = ConfigDict(extra='forbid')


class PageLayout(BaseModel, frozen=True):
    order: list[str] = Field(default_factory=list, max_length=255)
    left_wins: Annotated[bool, Field(strict=True)] = False
    focus: str | None = None

    model_config = ConfigDict(extra='forbid')


class PatchList(BaseModel, frozen=True):
    patches: list[object]
    instrument: Annotated[str, Field(min_length=1)] | None = None
    seed: Annotated[int, Field(strict=True)] | None = None

    model_config = ConfigDict(extra='forbid')


class AutomaticPatchList(BaseModel, frozen=True):
    instrument: Annotated[str, Field(min_length=1)]
    tag: Annotated[str, Field(min_length=1)] | None = None
    seed: Annotated[int, Field(strict=True)] | None = None

    model_config = ConfigDict(extra='forbid')


class StateTransitions(BaseModel, frozen=True):
    source: Literal['looper', 'recorder']
    transitions: Annotated[dict[str, Patch], Field(min_length=1)]

    @model_validator(mode='after')
    def known_states(self) -> 'StateTransitions':
        for state in self.transitions:
            if state not in SOURCE_STATES[self.source]:
                raise ValueError(f'unknown {self.source} state {state!r}')
        return self

    model_config = ConfigDict(extra='forbid')


class ProgramScene(BaseModel, frozen=True):
    input: str
    channel: Annotated[int, Field(strict=True, ge=1, le=16)]
    program: Annotated[int, Field(strict=True, ge=1, le=128)]
    scene: str

    model_config = ConfigDict(extra='forbid')


class Setup(BindingScope, frozen=True):
    bindings: dict[str, object] = Field(default_factory=dict)
    program_scenes: list[ProgramScene] = Field(default_factory=list)
    regions: dict[str, PageRegion] = Field(default_factory=dict, max_length=255)
    layout: PageLayout | None = None
    pickup: Annotated[
        Annotated[bool, Field(strict=True)] | None, BeforeValidator(parse_pickup)
    ] = None
    pickup_pairing_ms: Annotated[
        int, Field(strict=True, ge=0, le=65535), units.unit_validator('millisecond')
    ] = 2
    loop_stop_reset_controls: Annotated[bool, Field(strict=True)] = False
    loop_stop_neutral_values: list[
        Annotated[ControlChange | Nrpn | Rpn, Field(discriminator='type')]
    ] = Field(default_factory=list, max_length=65535)

    @field_validator('loop_stop_neutral_values')
    @classmethod
    def neutral_values(
        cls, values: list[ControlChange | Nrpn | Rpn]
    ) -> list[ControlChange | Nrpn | Rpn]:
        addresses: set[tuple[object, ...]] = set()
        for v in values:
            if v.output is None or v.channel is None:
                raise ValueError('loop neutral values require output and channel')
            if isinstance(v, ControlChange):
                if isinstance(v.value, ValueRead):
                    raise ValueError('loop neutral values require literal values')
                controller = v.controller_number
                if controller in NON_NEUTRAL_CONTROLS:
                    raise ValueError('loop neutral values require continuous controls')
                parts = [controller]
                if v.resolution == 14:
                    parts.append(controller + 32)
                keys = [(v.output, v.channel, v.type, p) for p in parts]
            else:
                keys = [(v.output, v.channel, v.type, v.parameter)]
            if any(k in addresses for k in keys):
                raise ValueError('overlapping loop neutral parameters')
            addresses.update(keys)
        return values

    midi: dict[str, object] | None = None
    # Validate entries independently so one malformed patch cannot hide others.
    instruments: dict[str, object] = Field(default_factory=dict)
    patches: dict[str, object] = Field(default_factory=dict)
    patch_lists: dict[str, object] = Field(default_factory=dict)
    definitions: Definitions | None = None
    fonts: dict[str, str] = Field(default_factory=dict)
    seed: Annotated[int, Field(strict=True)] | None = 23
    fill_in_styles: Annotated[bool, Field(strict=True)] = True
    inline_patches: Annotated[bool, Field(strict=True)] = True
    background_color: str = '0xFFF8D8'
    foreground_brightness_limit: Annotated[
        float, Field(strict=True, gt=0, le=1), units.unit_validator('dimensionless')
    ] = 0.5
    target_pulse: TargetPulse = Field(default_factory=TargetPulse)
    navigation: NavigationSettings = Field(default_factory=NavigationSettings)
    page_settings: PageSettings = Field(default_factory=PageSettings)
    pages: dict[str, Page] = Field(
        default_factory=lambda: {
            **{
                t: Page(type=t)
                for t in (
                    'contact',
                    'status',
                    'cable-test',
                    'panic',
                    'midi-monitor',
                    'arpeggiator',
                    'time',
                    'language',
                    'setups',
                    'songs-and-setlists',
                    'switches',
                    'settings',
                )
            },
            'calibration': Page(type='calibrate'),
            'pong': Page(type='pong'),
            'memon': Page(type='memon'),
            'browser': Page(min_displays=0),
        },
        max_length=255,
    )
    take_first_match: Annotated[bool, Field(strict=True)] = False
    fast_debounce: Annotated[bool, Field(strict=True)] = True
    fast_switches: Annotated[str, Field(strict=True)] = 'A'
    brightness: Annotated[int, Field(strict=True, ge=0, le=255)] = 192
    frame_buffers: Annotated[
        int,
        Field(
            strict=True,
            ge=0,
            le=2,
            description=(
                'Full-display buffers: 0 disables scrolling; '
                '1 trades rendering work for RAM.'
            ),
        ),
    ] = 1
    use_animations: Annotated[
        bool,
        Field(
            strict=True,
            description=(
                'Enable scrolling and movie playback; target_pulse remains independent.'
            ),
        ),
    ] = True
    scrolling: Scrolling = Field(default_factory=Scrolling)
    splash_movie: Annotated[
        list[Annotated[str, Field(strict=True, min_length=1)]],
        BeforeValidator(parse_movies),
        Field(strict=True, max_length=65535),
    ] = Field(default_factory=list)
    idle_movie: Annotated[
        list[Annotated[str, Field(strict=True, min_length=1)]],
        BeforeValidator(parse_movies),
        Field(strict=True, max_length=65535),
    ] = Field(default_factory=list)
    animation_color_cycle: Annotated[bool, Field(strict=True)] = False
    trs_ports: dict[str, TrsMode] = Field(default_factory=dict)
    auxiliary_switches: dict[str, Literal['independent', 'combined']] = Field(
        default_factory=dict
    )
    relays: dict[str, Annotated[bool, Field(strict=True)]] = Field(default_factory=dict)
    is_midi_interface: Annotated[bool, Field(strict=True)] = False
    usb_device_midi: Annotated[bool, Field(strict=True)] = True
    usb_host_midi: Annotated[bool, Field(strict=True)] = True
    forward_device_to_host: Annotated[bool, Field(strict=True)] = True
    screensaver_timeout: Annotated[
        int,
        Field(
            strict=True,
            ge=0,
            le=2147483,
            description='Idle seconds; 0 disables the screensaver.',
        ),
        units.unit_validator('second', exact=True),
    ] = 0
    style: Style | None = None
    pad: (
        Annotated[int, Field(strict=True, ge=0, le=255), units.unit_validator('pixel')]
        | None
    ) = 4
    contrast: Annotated[
        float,
        Field(ge=0, le=1, allow_inf_nan=False),
        units.unit_validator('dimensionless'),
    ] = 0.6
    displays: Displays = Field(default_factory=Displays)
    patch_views: dict[str, PatchView] = Field(
        default_factory=lambda: {'patch': PatchView()}
    )
    tags: Annotated[list[str], BeforeValidator(parse_tags)] = Field(
        default_factory=list
    )
    tag_styles: dict[str, Style] = Field(default_factory=dict)
    parameters: dict[str, Parameter] = Field(default_factory=dict)
    counters: dict[str, Counter] = Field(default_factory=dict)
    values: dict[str, ValueDefinition] = Field(default_factory=dict)
    switches: dict[str, object] = Field(default_factory=dict)
    multistates: dict[
        str, Annotated[list[Patch], Field(min_length=2)] | StateTransitions
    ] = Field(default_factory=dict)

    @model_validator(mode='before')
    @classmethod
    def normalize_patch_lists(cls, value: object) -> object:
        return normalize_patch_list_fields(value) if isinstance(value, dict) else value

    model_config = ConfigDict(extra='forbid')


class TargetControls(BaseModel, frozen=True):
    settings_shortcut: bool = False
    previous: str | None = None
    next: str | None = None
    confirm: str | None = None
    previous_section: str | None = None
    next_section: str | None = None
    back: str | None = None
    next_page: str | None = None
    previous_page: str | None = None
    reverse_page: str | None = None
    tap: str | None = None
    app_actions: dict[
        str,
        Literal[
            'previous-patch',
            'next-patch',
            'activate-selection',
            'previous-group',
            'next-group',
            'undo',
        ],
    ] = Field(default_factory=dict)

    model_config = ConfigDict(extra='forbid')


class TargetMemory(BaseModel, frozen=True):
    capacity: units.Bytes = Field(gt=0, le=4294967295)
    runtime: units.Bytes = Field(ge=0, le=4294967295)

    @model_validator(mode='after')
    def available(self) -> 'TargetMemory':
        if self.runtime >= self.capacity:
            raise ValueError('runtime memory use exhausts target memory')
        return self

    model_config = ConfigDict(extra='forbid')


class TargetDisplay(BaseModel, frozen=True):
    id: str = Field(min_length=1, max_length=31, pattern=r'^[\x20-\x7e]+$')
    label: str
    width: units.Pixels = Field(gt=0, le=65535)
    height: units.Pixels = Field(gt=0, le=65535)
    gap: units.Pixels = Field(default=0, ge=0, le=65535)
    corner_radius: units.Pixels = Field(default=0, ge=0, le=65535)

    model_config = ConfigDict(extra='forbid')


class MidiEndpoint(BaseModel, frozen=True):
    name: Annotated[str, Field(min_length=1, max_length=31)]
    label: Annotated[str, Field(min_length=1, max_length=31)]
    route: Annotated[int, Field(strict=True, ge=0, le=15)]
    transport: Literal['physical', 'usb-device', 'usb-host'] = 'physical'
    input: bool = False
    output: bool = True
    port: Annotated[int, Field(strict=True, ge=0, le=3)] | None = None

    @field_validator('name', 'label')
    @classmethod
    def ascii_text(cls, value: str) -> str:
        if any(not 32 <= ord(c) <= 126 for c in value):
            raise ValueError('MIDI endpoint names and labels must be printable ASCII')
        return value


class Target(BaseModel, frozen=True):
    memory: TargetMemory
    functions: list[str] = Field(default_factory=list)
    buttons: list[Annotated[str, Field(min_length=1, max_length=31)]] = Field(
        default_factory=list, max_length=8
    )
    button_labels: dict[
        str, Annotated[str, Field(min_length=1, max_length=31, pattern=r'^[ -~]+$')]
    ] = Field(default_factory=dict)
    compiled_button_ids: dict[
        str, Annotated[str, Field(min_length=1, max_length=31, pattern=r'^[ -~]+$')]
    ] = Field(default_factory=dict)

    @field_validator('buttons')
    @classmethod
    def input_identifiers(cls, value: list[str]) -> list[str]:
        if len(value) != len(set(value)) or any(
            '+' in b or any(not 32 <= ord(c) <= 126 for c in b) for b in value
        ):
            raise ValueError(
                'input identifiers must be unique printable ASCII without +'
            )
        return value

    controls: TargetControls = Field(default_factory=TargetControls)
    scan_interval: Annotated[
        float,
        Field(gt=0, le=65.535),
        units.unit_validator('second'),
        AfterValidator(millisecond_resolution),
    ] = 0.001
    usb_block_size: units.Bytes = Field(default=4096, ge=1, le=65535)
    max_switches: Annotated[int, Field(strict=True, ge=0, le=5)] = 5
    displays: list[TargetDisplay] = Field(min_length=1, max_length=255)
    compiled_display_ids: dict[
        str, Annotated[str, Field(min_length=1, max_length=31, pattern=r'^[ -~]+$')]
    ] = Field(default_factory=dict)
    fonts: list[FontFace]
    ui_fonts: list[str]

    @field_validator('ui_fonts')
    @classmethod
    def ui_font_families(cls, value: list[str]) -> list[str]:
        if 'Arimo' not in value:
            raise ValueError(
                'Arimo UI font is required for management and error screens'
            )
        if len(value) != len(set(value)) or any(n not in UI_FONTS for n in value):
            raise ValueError('UI fonts must name distinct canonical font families')
        return value

    font_sources: dict[str, str] = Field(default_factory=dict)
    animation: Geometry | None = None
    animation_display_streams: list[Annotated[int, Field(strict=True, ge=0)]] = Field(
        default_factory=list
    )
    midi_endpoints: list[MidiEndpoint] = Field(max_length=16)
    default_midi_output: str
    trs_ports: dict[str, list[TrsMode]] = Field(default_factory=dict)
    relay_outputs: Annotated[
        list[Annotated[str, Field(min_length=1, max_length=31, pattern=r'^[ -~]+$')]],
        Field(max_length=32),
    ] = Field(default_factory=list)

    @field_validator('relay_outputs')
    @classmethod
    def distinct_relays(cls, value: list[str]) -> list[str]:
        if len(value) != len(set(value)):
            raise ValueError('relay output names must be unique')
        return value

    max_instruments: int = Field(gt=0, le=65535)
    max_patch_lists: int = Field(
        gt=0,
        le=65535,
        validation_alias=AliasChoices('max_patch_lists', 'max_patch_cycles'),
    )
    max_patches: int = Field(gt=0, le=65535)
    history_depth: int = Field(gt=0)
    characters: str

    @property
    def outputs(self) -> list[str]:
        return [e.name for e in self.midi_endpoints if e.output]

    @model_validator(mode='after')
    def unique_midi_endpoints(self) -> 'Target':
        if len({e.name for e in self.midi_endpoints}) != len(
            self.midi_endpoints
        ) or len({e.route for e in self.midi_endpoints}) != len(self.midi_endpoints):
            raise ValueError('MIDI endpoint names and routes must be unique')
        if sorted(e.route for e in self.midi_endpoints) != list(
            range(len(self.midi_endpoints))
        ):
            raise ValueError(
                'MIDI routes must cover 0 through endpoint count minus one'
            )
        outputs = {e.name for e in self.midi_endpoints if e.output}
        if self.default_midi_output not in outputs:
            raise ValueError('MIDI outputs must refer to declared output endpoints')
        return self

    @property
    def display_width(self) -> int:
        return min(d.width for d in self.displays)

    @property
    def display_height(self) -> int:
        return min(d.height for d in self.displays)

    @model_validator(mode='after')
    def distinct_displays(self) -> 'Target':
        if len({d.id for d in self.displays}) != len(self.displays):
            raise ValueError('display IDs must be unique')
        if self.compiled_display_ids.keys() - {d.id for d in self.displays}:
            raise ValueError('compiled display IDs must refer to declared displays')
        if len(
            {self.compiled_display_ids.get(d.id, d.id) for d in self.displays}
        ) != len(self.displays):
            raise ValueError('compiled display IDs must be unique')
        if self.animation_display_streams and (
            self.animation is None
            or len(self.animation_display_streams) != len(self.displays)
            or max(self.animation_display_streams) >= len(self.animation.streams)
        ):
            raise ValueError(
                'animation display streams must map every display to a stream'
            )
        return self

    @model_validator(mode='after')
    def declared_controls(self) -> 'Target':
        if self.button_labels.keys() - set(self.buttons):
            raise ValueError('button labels must refer to declared input IDs')
        if self.compiled_button_ids.keys() - set(self.buttons):
            raise ValueError('compiled button IDs must refer to declared input IDs')
        compiled = [self.compiled_button_ids.get(b, b) for b in self.buttons]
        self.input_identifiers(compiled)
        bindings = self.controls.model_dump(
            exclude_none=True, exclude={'app_actions', 'settings_shortcut'}
        )
        if (set(bindings.values()) | set(self.controls.app_actions)) - set(
            self.buttons
        ):
            raise ValueError('control bindings must refer to declared input IDs')
        if self.controls.settings_shortcut and (
            self.controls.confirm is None
            or self.controls.back is None
            or self.controls.confirm == self.controls.back
        ):
            raise ValueError(
                'the Settings shortcut needs distinct confirm and back switches'
            )
        return self

    model_config = ConfigDict(extra='forbid')


NON_NEUTRAL_CONTROLS = {
    0,
    6,
    32,
    38,
    *range(64, 70),
    84,
    88,
    *range(96, 102),
    *range(120, 128),
}


IMPLIED_MIDI_TYPES = {
    'program': 'program-change',
    'controller': 'control-change',
    'parameter': 'nrpn',
    'data': 'sysex',
    'pressure': 'channel-pressure',
    'position': 'song-position-pointer',
    'song': 'song-select',
}


# Source IDs start at 1. State IDs start at 0 and match MidiRecorderControls.
SOURCE_STATES = {
    'looper': (
        'empty',
        'armed',
        'recording',
        'closing',
        'playing',
        'overdub_armed',
        'overdubbing',
        'preparing',
        'stopped',
        'launching',
        'undo_pending',
        'loading',
        'saving',
    ),
    'recorder': ('ready', 'recording', 'failed'),
}

Sequence.model_rebuild()
patch_adapter = TypeAdapter(Patch)
