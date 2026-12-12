"""Compact replay history for one MIDI 1.0 input stream."""

from collections.abc import Iterator
from struct import Struct
from tempfile import SpooledTemporaryFile

from .replay import Event


class MidiHistory:
    """Spool timestamped input chunks. An empty chunk marks a disconnect."""

    header = Struct('<QI')

    def __init__(self) -> None:
        self.stream = SpooledTemporaryFile(max_size=256 * 1024, mode='w+b')

    def reset(self) -> None:
        self.record(0, b'')

    def record(self, time_us: int, data: bytes) -> None:
        self.stream.write(self.header.pack(time_us, len(data)))
        self.stream.write(data)

    def events(self, endpoint: str) -> Iterator[tuple[int, Event]]:
        framer = _Framer()
        message = bytearray()
        self.stream.seek(0)
        try:
            while header := self.stream.read(self.header.size):
                time_us, size = self.header.unpack(header)
                if not size:
                    framer = _Framer()
                    message.clear()
                    continue
                for byte in self.stream.read(size):
                    if byte < 0xF8:
                        if byte >= 0x80 and not (
                            byte == 0xF7 and framer.status == 0xF0
                        ):
                            message.clear()
                        if byte != 0xF7 or framer.status == 0xF0:
                            if byte >= 0x80 or framer.status:
                                message.append(byte)
                    if (status := framer.feed(byte)) is None:
                        continue
                    if status >= 0xF8:
                        data = [status]
                    else:
                        data = list(message)
                        if data[0] < 0x80:
                            data.insert(0, status)
                        message.clear()
                    yield (
                        time_us,
                        Event(
                            at=time_us / 1_000_000,
                            kind='midi',
                            target=endpoint,
                            data=data,
                        ),
                    )
        finally:
            self.stream.seek(0, 2)


class _Framer:
    def __init__(self) -> None:
        self.status = 0
        self.remaining = 0

    def feed(self, byte: int) -> int | None:
        if byte >= 0xF8:
            return byte
        if byte == 0xF7 and self.status == 0xF0:
            self.status = 0
            return 0xF0
        if byte >= 0x80:
            self.status = byte if byte <= 0xF3 else 0
            self.remaining = _data_size(byte)
            return byte if byte == 0xF6 else None
        if not self.status or self.status == 0xF0:
            return None
        if not self.remaining:
            self.remaining = _data_size(self.status)
        self.remaining -= 1
        if self.remaining:
            return None
        status = self.status
        if status >= 0xF0:
            self.status = 0
        return status


def _data_size(status: int) -> int:
    if status < 0xF0:
        return 1 if status >> 4 in (0xC, 0xD) else 2
    return 2 if status == 0xF2 else int(status in (0xF1, 0xF3))
