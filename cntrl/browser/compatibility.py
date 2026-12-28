"""Compatibility of the running host with a pedal's document transfers."""

import re

from pydantic import BaseModel

from . import binary_format, compiler_wire
from .binary_format import Kind


class Compatibility(BaseModel, frozen=True):
    revision: str
    setup_version: int
    storage: int
    kinds: list[int]
    features: list[str]

    @classmethod
    def assess(cls, status: str, formats: str) -> 'Compatibility':
        ready = status.split()
        if (
            len(ready) < 5
            or ready[:2] != ['CNTRL', 'READY']
            or not ready[2].isdecimal()
        ):
            raise ValueError(f'Cannot determine setup schema from {status!r}')
        fields = dict(v.split('=', 1) for v in ready[5:] if '=' in v)
        revision = fields.get('git', '')
        storage, kinds = parse_formats(formats)
        if fields.get('persistent_format', str(storage)) != str(storage):
            raise ValueError('CNTRL STATUS and CNTRL FORMAT disagree about storage')
        return cls(
            revision=revision
            if re.fullmatch('[0-9a-f]{7}', revision) and revision != '0000000'
            else 'unknown',
            setup_version=int(ready[2]),
            storage=storage,
            kinds=kinds,
            features=[f for f in STATE_FEATURES if fields.get(f) == '1'],
        )

    def problems(self, *kinds: Kind, features: tuple[str, ...] = ()) -> list[str]:
        problems = []
        if kinds and self.setup_version != compiler_wire.DOCUMENT_VERSION:
            problems.append(
                f'setup schema {self.setup_version}, '
                f'expected {compiler_wire.DOCUMENT_VERSION}'
            )
        if kinds and self.storage != binary_format.DEVELOPMENT_FORMAT:
            expected = binary_format.format_name(binary_format.DEVELOPMENT_FORMAT)
            actual = binary_format.format_name(self.storage)
            problems.append(f'storage {actual}, expected {expected}')
        for kind in kinds:
            if kind not in self.kinds:
                problems.append(f'no {kind.name} transfer support')
        for feature in features:
            if feature not in self.features:
                problems.append(f'missing {feature}')
        return problems

    def summary(self) -> str:
        issues = self.problems(*Kind, features=STATE_FEATURES)
        result = 'incompatible (' + ', '.join(issues) + ')' if issues else 'compatible'
        return (
            f'{self.revision}  |  setup {self.setup_version}  |  '
            f'storage {binary_format.format_name(self.storage)}\n'
            f'  State transfer formats: {result}'
        )


def parse_formats(response: str) -> tuple[int, list[int]]:
    fields = response.split()
    if (
        len(fields) < 4
        or fields[:2] != ['CNTRL', 'FORMAT']
        or not all(v.isdecimal() for v in fields[2:])
    ):
        raise ValueError(f'Invalid CNTRL FORMAT response {response!r}')
    return int(fields[2]), [int(v) for v in fields[3:]]


STATE_FEATURES = ('device_globals', 'language', 'name_and_contact')
