"""Length-delimited persistent documents; development formats are never releases."""

import struct
from enum import IntEnum
from zlib import crc32

from pydantic import BaseModel, Field


class DocumentFormatError(ValueError):
    """A persistent document uses invalid or unsupported wire records."""


class Kind(IntEnum):
    setup = 1
    bundle = 2
    songs = 3


class Record(BaseModel, frozen=True):
    tag: int = Field(ge=1, le=65535)
    required: bool = False
    data: bytes


class Document(BaseModel, frozen=True):
    kind: Kind
    records: list[Record]

    def pack(self) -> bytes:
        payload = b''.join(
            RECORD.pack(r.tag, int(r.required), len(r.data)) + r.data
            for r in self.records
        )
        if len(payload) > MAX_PAYLOAD:
            raise DocumentFormatError('persistent document exceeds format size limit')
        header = HEADER.pack(
            MAGIC, DEVELOPMENT_FORMAT, self.kind, HEADER.size, 0, len(payload), 0
        )
        result = header + payload
        # Validation also applies to hand-constructed documents.
        result = result[:16] + struct.pack('<I', crc32(result)) + result[20:]
        unpack(result, self.kind)
        return result


def unpack(data: bytes, kind: Kind) -> Document:
    if len(data) < HEADER.size:
        raise DocumentFormatError('truncated persistent document header')
    magic, version, actual_kind, header_size, flags, length, checksum = (
        HEADER.unpack_from(data)
    )
    if magic != MAGIC:
        raise DocumentFormatError('invalid persistent document magic')
    if version not in (0x802C, 0x802D, DEVELOPMENT_FORMAT):
        raise DocumentFormatError(
            f'unsupported persistent format {format_name(version)}'
        )
    if actual_kind != kind:
        raise DocumentFormatError('persistent document artifact kind mismatch')
    if header_size != HEADER.size or flags:
        raise DocumentFormatError('unsupported persistent document header')
    if length > MAX_PAYLOAD or length != len(data) - HEADER.size:
        raise DocumentFormatError('invalid persistent document length')
    if crc32(data[:16] + bytes(4) + data[20:]) != checksum:
        raise DocumentFormatError('persistent document checksum mismatch')
    records: list[Record] = []
    cursor = HEADER.size
    core_found = False
    while cursor < len(data):
        if len(records) >= MAX_RECORDS:
            raise DocumentFormatError('persistent document exceeds record count limit')
        if len(data) - cursor < RECORD.size:
            raise DocumentFormatError('truncated persistent record header')
        tag, flags, size = RECORD.unpack_from(data, cursor)
        cursor += RECORD.size
        if not tag or flags & ~REQUIRED or size > len(data) - cursor:
            raise DocumentFormatError('invalid persistent record')
        if tag == CORE:
            if core_found or flags != REQUIRED or records:
                raise DocumentFormatError(
                    'core must be the first, required, singleton record'
                )
            core_found = True
        elif tag == SOURCE and kind == Kind.setup:
            if flags or size != 32 or any(r.tag == SOURCE for r in records):
                raise DocumentFormatError('invalid source snapshot reference')
        elif tag == SETTING_OVERRIDES and kind == Kind.setup:
            if (
                flags
                or size != 8
                or any(r.tag == SETTING_OVERRIDES for r in records)
                or int.from_bytes(data[cursor : cursor + size], 'little') >> 34
                or int.from_bytes(data[cursor : cursor + size], 'little') & (1 << 27)
            ):
                raise DocumentFormatError('invalid device-global setting overrides')
        elif tag == PATCH_EDIT_ORIGINS and kind == Kind.setup:
            if flags or size < 8 or size % 4:
                raise DocumentFormatError('invalid local patch origins')
        elif tag == PATCH_LIST_RECIPE and kind == Kind.setup:
            if flags or size != 68 or data[cursor + size - 1]:
                raise DocumentFormatError('invalid automatic patch list recipe')
        elif tag == PATCH_LIST_PROGRAMS and kind == Kind.setup:
            if flags or size < 8 or any(r.tag == PATCH_LIST_PROGRAMS for r in records):
                raise DocumentFormatError('invalid automatic patch list program list')
        elif (
            tag
            in (
                SONG_FORMATTING,
                SONG_ARTWORK,
                SONG_TITLE_CONTRAST,
                SETLIST_ARTWORK,
                SETLIST_TITLE_CONTRAST,
                SCENE_ARTWORK,
                SCENE_TITLE_STYLE,
                SONG_APPEARANCE,
                SETLIST_APPEARANCE,
            )
            and kind == Kind.songs
        ):
            if flags or any(r.tag == tag for r in records):
                raise DocumentFormatError('invalid song presentation record')
            if tag in (SONG_APPEARANCE, SETLIST_APPEARANCE) and (not size or size % 74):
                raise DocumentFormatError('invalid saved appearance size')
            if (
                tag in (SONG_TITLE_CONTRAST, SETLIST_TITLE_CONTRAST, SCENE_TITLE_STYLE)
                and not size
            ):
                raise DocumentFormatError('empty song title contrast record')
        elif flags & REQUIRED:
            raise DocumentFormatError(f'unsupported required persistent record {tag}')
        records.append(
            Record(tag=tag, required=bool(flags), data=data[cursor : cursor + size])
        )
        cursor += size
    if not core_found:
        raise DocumentFormatError('missing persistent core record')
    return Document(kind=kind, records=records)


def wrap(data: bytes, kind: Kind = Kind.setup) -> bytes:
    if data.startswith(MAGIC):
        return unpack(data, kind).pack()
    return Document(
        kind=kind, records=[Record(tag=CORE, required=True, data=data)]
    ).pack()


def core(data: bytes, kind: Kind = Kind.setup) -> bytes:
    """Legacy importers use bare cores; new persistent files use the envelope."""
    return unpack(data, kind).records[0].data if data.startswith(MAGIC) else data


def core_offset(data: bytes, kind: Kind = Kind.setup) -> int:
    if not data.startswith(MAGIC):
        return 0
    unpack(data, kind)
    return HEADER.size + RECORD.size


def replace_core(data: bytes, replacement: bytes, kind: Kind = Kind.setup) -> bytes:
    if not data.startswith(MAGIC):
        return replacement
    document = unpack(data, kind)
    return Document(
        kind=kind,
        records=[
            Record(tag=CORE, required=True, data=replacement),
            *document.records[1:],
        ],
    ).pack()


def require_structural_edit(data: bytes, kind: Kind = Kind.setup) -> None:
    if has_opaque(data, kind):
        raise DocumentFormatError(
            'cannot remap references while opaque metadata is present'
        )


def has_opaque(data: bytes, kind: Kind = Kind.setup) -> bool:
    return data.startswith(MAGIC) and any(
        not (
            kind == Kind.setup
            and r.tag
            in (
                SOURCE,
                SETTING_OVERRIDES,
                PATCH_EDIT_ORIGINS,
                PATCH_LIST_RECIPE,
                PATCH_LIST_PROGRAMS,
            )
            or kind == Kind.songs
            and r.tag
            in (
                SONG_FORMATTING,
                SONG_ARTWORK,
                SONG_TITLE_CONTRAST,
                SETLIST_ARTWORK,
                SETLIST_TITLE_CONTRAST,
                SCENE_ARTWORK,
                SCENE_TITLE_STYLE,
                SONG_APPEARANCE,
                SETLIST_APPEARANCE,
            )
        )
        for r in unpack(data, kind).records[1:]
    )


def format_name(version: int) -> str:
    return f'd{version & 0x7FFF}' if version & 0x8000 else f'f{version}'


def identify(data: bytes) -> str:
    """Describe an archive entry without claiming its contents are valid."""
    if data.startswith(MAGIC) and len(data) >= HEADER.size:
        return format_name(HEADER.unpack_from(data)[1])
    if data.startswith(b'CSW1') and len(data) >= 6:
        return f'd{struct.unpack_from("<H", data, 4)[0]}'
    if data.startswith(b'CSTB') and len(data) >= 6:
        return f'bundle-{struct.unpack_from("<H", data, 4)[0]}'
    for magic, name in ARCHIVE_KINDS:
        if data.startswith(magic):
            return name
    return 'opaque'


MAGIC = b'CNBF'
DEVELOPMENT_FORMAT = 0x8000 | 46
HEADER = struct.Struct('<4sHHHHII')
RECORD = struct.Struct('<HHI')
CORE = 1
SOURCE = 2
PATCH_EDIT_ORIGINS = 6
SETTING_OVERRIDES = 3
SONG_FORMATTING = 4
SONG_ARTWORK = 5
SONG_TITLE_CONTRAST = 7
SETLIST_ARTWORK = 8
SETLIST_TITLE_CONTRAST = 9
SCENE_ARTWORK = 10
SCENE_TITLE_STYLE = 11
PATCH_LIST_RECIPE = 12
PATCH_LIST_PROGRAMS = 13
SONG_APPEARANCE = 14
SETLIST_APPEARANCE = 15
REQUIRED = 1
MAX_PAYLOAD = 16 * 1024 * 1024
MAX_RECORDS = 4096
SETUP_VERSIONS = (36, 38, 39, 40, 41, 42, 43, 44, 45, 46, 47, 48)
ARCHIVE_KINDS = (
    (b'MThd', 'SMF'),
    (b'CFN2', 'CFN2'),
    (b'CNSA', 'CNSA'),
    (b'CSG5', 'song-journal-5'),
    (b'CSG6', 'song-journal-6'),
    (b'CSG7', 'song-journal-7'),
    (b'CSG8', 'song-journal-8'),
    (b'CREV', 'revision-journal'),
    (b'CNST', 'setup-journal'),
    (b'CSEL', 'selection-journal'),
    (b'CDEP', 'activation-journal'),
)
