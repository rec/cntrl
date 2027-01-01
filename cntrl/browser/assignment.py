"""Read a project property or assign one shell argument to it."""

import re
from collections.abc import Iterable
from pathlib import Path
from typing import Literal

import tomlkit
from pydantic import BaseModel
from tomlkit.exceptions import ParseError

from . import global_config
from .state import ProjectError


class Assignment(BaseModel, frozen=True):
    path: list[str]
    value: str | None = None
    operator: Literal['=', '+=', '-='] | None = None
    offline: bool = False
    folder: Path = Path('.')
    port: Path | None = None
    help: bool = False
    verbose: bool = False


def parse(arguments: list[str]) -> Assignment | None:
    options: dict[str, object] = {}
    words: list[str] = []
    remaining = iter(enumerate(arguments))
    for index, argument in remaining:
        option, separator, attached = argument.partition('=')
        if option in ('--folder', '--port'):
            parameter = attached if separator else next(remaining, (-1, ''))[1]
            if not parameter:
                raise ProjectError(f'{option} needs a path.')
            options[option[2:]] = Path(parameter)
        elif argument in ('--offline', '--verbose', '--no-verbose', '--help', '-h'):
            key = 'help' if argument == '-h' else argument.removeprefix('--')
            options[key.removeprefix('no-')] = key != 'no-verbose'
        else:
            if not words:
                root = re.split(r'\.|[+-]?=', argument, maxsplit=1)[0].casefold()
                if argument == 'factory' and arguments[index + 1 : index + 2] in (
                    ['enable'],
                    ['disable'],
                ):
                    firmware = 'stock' if arguments[index + 1] == 'enable' else 'cntrl'
                    raise ProjectError(f'Use cntrl device.default_firmware={firmware}.')
                if argument == 'global' and arguments[index + 1 : index + 2] in (
                    ['set'],
                    ['list'],
                    ['clear'],
                ):
                    raise ProjectError(
                        'Use cntrl device, device.FIELD=VALUE or '
                        'device.FIELD=inherit. Save text with device.contact_sync.'
                    )
                if root not in ROOTS:
                    return None
                if argument in ('setup', 'project') and len(arguments) > 1:
                    following = arguments[index + 1 :]
                    if (
                        argument == 'setup'
                        and following[:1] == ['history']
                        and (len(following) == 2 or following[2:3] == ['list'])
                    ):
                        raise ProjectError(
                            'Use cntrl device.history to list State revisions.'
                        )
                    if (
                        argument == 'setup'
                        and following
                        and following[0] in ('list', 'set')
                    ):
                        replacement = (
                            'setup'
                            if following[0] == 'list'
                            else 'setup.current[=NAME]'
                        )
                        raise ProjectError(
                            f'Use cntrl {replacement} instead of setup {following[0]}.'
                        )
                    if argument == 'project' and following and following[0] in RETIRED:
                        raise ProjectError(
                            f'Use cntrl {RETIRED[following[0]]} '
                            f'instead of project {following[0]}.'
                        )
                    if following and following[0] and following[0][0].isalpha():
                        return None
            words.append(argument)
    if not words:
        return None
    name, separator, value = words.pop(0).partition('=')
    if not separator and words:
        if not words[0].startswith(('=', '+=', '-=')):
            raise ProjectError('Expected PATH or an assignment such as PATH = VALUE.')
        suffix, separator, value = words.pop(0).partition('=')
        name += suffix
    operator = separator or None
    if separator and name.endswith(('+', '-')):
        operator = name[-1] + separator
        name = name[:-1].rstrip()
    if separator and not value and words:
        value = words.pop(0)
    if words or separator and not value:
        raise ProjectError('Expected one value. Quote values containing spaces.')
    if options.get('offline') and 'port' in options:
        raise ProjectError('Choose either --offline or --port.')
    return Assignment.model_validate(
        options
        | {
            'path': components(name),
            'value': value if separator else None,
            'operator': operator,
        }
    )


def components(name: str) -> list[str]:
    parts = []
    while name:
        match = COMPONENT.match(name)
        if not match:
            raise ProjectError(f'Invalid path component: {name!r}')
        part = match[1]
        if part.startswith(('"', "'")):
            part = tomlkit.parse('key = ' + part).unwrap()['key']
        if not part or '=' in part or match[0] == name and name.endswith('.'):
            raise ProjectError('Expected a nonempty name without "=".')
        parts.append(part)
        name = name[match.end() :]
    if not parts:
        raise ProjectError('Expected a property path.')
    return parts


def match_name(
    name: str, keys: Iterable[str], friendly: bool, *, create: bool = False
) -> str:
    choices = list(keys)
    if name in choices:
        return name
    if friendly:
        matches = [k for k in choices if k.casefold() == name.casefold()]
        if len(matches) == 1:
            return matches[0]
        if matches:
            raise ProjectError(
                f'Ambiguous name {name!r}. Choose from {", ".join(matches)}.'
            )
    if create:
        return name
    raise ProjectError(f'Unknown name {name!r}.')


def case_friendly() -> bool:
    path = global_config.user_path()
    if not path.exists():
        return True
    enabled = tomlkit.parse(path.read_text()).unwrap().get('case_friendly', True)
    if not isinstance(enabled, bool):
        raise ProjectError(f'{path}: case_friendly must be true or false.')
    return enabled


def parse_value(raw: str, previous: object) -> object:
    if isinstance(previous, str) and not raw.startswith(("'", '"')):
        return raw
    try:
        table = tomlkit.parse('value = ' + raw).unwrap()
    except ParseError as error:
        if raw.startswith(('[', '{', '"', "'")):
            raise ProjectError(f'Invalid TOML value: {error}') from error
        return raw
    if table.keys() != {'value'}:
        raise ProjectError('Expected exactly one value.')
    return table['value']


ROOTS = ('setup', 'instr', 'patch', 'song', 'setlist', 'device', 'project')
RETIRED = {
    'add': 'project.configs.setup.NAME += FILE',
    'info': 'project',
    'select': 'setup.current=NAME',
    'switch': 'setup.current.switch.A=PATCH',
    'scroll': 'setup.current.scrolling.horizontal_duration="250 ms"',
    'edit': 'instr.keys.channel=2 or ROOT.NAME.FIELD=VALUE',
}
COMPONENT = re.compile(r"""("(?:[^"\\]|\\.)*"|'[^']*'|[^.'"]+)(?:\.|$)""")
