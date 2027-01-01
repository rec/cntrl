"""Select named programs for automatically populated patch lists."""

import struct

from . import (
    binary_format,
    models,
)
from .compiler_wire import fixed_text

RECIPE = struct.Struct('<HH64s')
PROGRAM_LIST_HEADER = struct.Struct('<4H')
PROGRAM_RECORD = struct.Struct('<H82sIHH')


def programs(
    entries: list[models.TablePatch], instrument: models.Instrument
) -> list[models.TablePatch]:
    return sorted(
        (
            e
            for e in entries
            if e.name
            and (e.instrument, e.profile) == (instrument.instrument, instrument.profile)
        ),
        key=lambda e: (-1 if e.bank is None else e.bank, e.program),
    )


def select(
    program_list: list[models.TablePatch], selector: models.AutomaticPatchList
) -> list[models.TablePatch]:
    return [e for e in program_list if selector.tag is None or selector.tag in e.tags]


def recipes(data: bytes, aliases: list[str], count: int) -> dict[int, dict[str, str]]:
    if not data.startswith(binary_format.MAGIC):
        return {}
    result: dict[int, dict[str, str]] = {}
    for record in binary_format.unpack(data, binary_format.Kind.setup).records:
        if record.tag != binary_format.PATCH_LIST_RECIPE:
            continue
        list_index, instrument, tag = RECIPE.unpack(record.data)
        if list_index >= count or instrument >= len(aliases) or list_index in result:
            raise binary_format.DocumentFormatError(
                'invalid automatic patch list recipe'
            )
        value = {'instrument': aliases[instrument]}
        if name := tag.split(b'\0', 1)[0].decode():
            value['tag'] = name
        result[list_index] = value
    return result


def patch_list_program_nodes(data: bytes) -> set[int] | None:
    if not data.startswith(binary_format.MAGIC):
        return None
    for record in binary_format.unpack(data, binary_format.Kind.setup).records:
        if record.tag != binary_format.PATCH_LIST_PROGRAMS:
            continue
        count, tags, _, _ = PROGRAM_LIST_HEADER.unpack_from(record.data)
        cursor = PROGRAM_LIST_HEADER.size + tags * 64
        nodes = set()
        for _ in range(count):
            if cursor + PROGRAM_RECORD.size > len(record.data):
                raise binary_format.DocumentFormatError(
                    'truncated automatic patch list program list'
                )
            node, _, _, tags, labels = PROGRAM_RECORD.unpack_from(record.data, cursor)
            nodes.add(node)
            cursor += PROGRAM_RECORD.size + tags * 2 + labels
        if cursor != len(record.data):
            raise binary_format.DocumentFormatError(
                'invalid automatic patch list program list length'
            )
        return nodes
    return None


def pack_patch_list_programs(
    nodes: list[tuple[int, models.TablePatch]],
    records: list[bytes],
    banks: list[int],
    names: list[bytes],
    start: int,
    target: models.Target,
    errors: list[str],
) -> bytes:
    tags = sorted(
        {t for _, e in nodes for t in e.tags}, key=lambda t: (t.casefold(), t)
    )
    if len(nodes) > 65535 or len(tags) > 65535:
        errors.append('automatic patch list program list exceeds format capacity')
        return b''
    ids = {t: i for i, t in enumerate(tags)}
    data = bytearray(
        PROGRAM_LIST_HEADER.pack(
            len(nodes), len(tags), target.max_patches, target.max_patch_lists
        )
    )
    for tag in tags:
        data.extend(
            fixed_text(tag, 64, target, 'program tag', errors, unicode=True).ljust(
                64, b'\0'
            )
        )
    for i, (node, entry) in enumerate(nodes, start):
        labels = b''.join(names[i * 3 : i * 3 + 3])
        tag_ids = sorted({ids[t] for t in entry.tags})
        if node > 65535 or len(labels) > 65535:
            errors.append('automatic patch list programme exceeds format capacity')
            break
        data.extend(
            PROGRAM_RECORD.pack(node, records[i], banks[i], len(tag_ids), len(labels))
        )
        data.extend(struct.pack(f'<{len(tag_ids)}H', *tag_ids))
        data.extend(labels)
    return bytes(data)
