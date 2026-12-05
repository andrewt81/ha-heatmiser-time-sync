"""Heating fields and native comfort programs for Heatmiser V3."""

from dataclasses import dataclass
import re
import struct

MODELS = {2: "PRT", 3: "PRT-E", 4: "PRTHW"}
WEEK = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
WEEK_SPLIT = ("weekday", "weekend")
SLOT = re.compile(r"([01][0-9]|2[0-3]):([0-5][0-9])\s*=\s*([0-9]{1,2})", re.ASCII)


@dataclass(frozen=True)
class HeatingState:
    model: str
    celsius: bool
    temperature: float | None
    target: int
    differential: float
    enabled: bool
    heating: bool
    days: tuple[str, ...]
    programs: tuple[bytes, ...]

    @property
    def limits(self) -> tuple[int, int]:
        return (5, 35) if self.celsius else (41, 95)


def decode_heating(dcb: bytes) -> HeatingState:
    if len(dcb) < 51 or struct.unpack_from("<H", dcb)[0] != len(dcb):
        raise ValueError("Invalid heating data block length")
    if dcb[4] not in MODELS or dcb[5] not in (0, 1) or dcb[16] not in (0, 1):
        raise ValueError("Unsupported Heatmiser model, unit or program mode")
    days = WEEK if dcb[16] else WEEK_SPLIT
    base = 51 if dcb[4] == 4 else 48
    if days == WEEK:
        base += 56 if dcb[4] == 4 else 24
    if len(dcb) < base + 12 * len(days):
        raise ValueError("Truncated heating program")
    # In combined modes the floor probe limits heating; use the air probe.
    address = {0: 37, 1: 33, 2: 35, 3: 37, 4: 33}.get(dcb[13])
    raw = struct.unpack_from("<H", dcb, address)[0] if address is not None else 0xFFFF
    return HeatingState(
        MODELS[dcb[4]], dcb[5] == 0, None if raw == 0xFFFF else raw / 10,
        dcb[18], dcb[6] / 2, bool(dcb[21] and not dcb[23]), bool(dcb[40]), days,
        tuple(dcb[base + 12 * i : base + 12 * (i + 1)] for i in range(len(days))),
    )


def format_program(data: bytes) -> str:
    return "\n".join(
        f"{hour:02}:{minute:02} = {target}"
        for hour, minute, target in struct.iter_unpack("BBB", data)
        if hour < 24
    )


def encode_program(value: str, limits: tuple[int, int]) -> bytes:
    lines = [line.strip() for line in value.splitlines() if line.strip()]
    if not 1 <= len(lines) <= 4:
        raise ValueError("Expected one to four heating periods")
    result = bytearray()
    previous = (-1, -1)
    for line in lines:
        match = SLOT.fullmatch(line)
        if not match:
            raise ValueError("Expected HH:MM = temperature")
        hour, minute, target = map(int, match.groups())
        if (hour, minute) <= previous or not limits[0] <= target <= limits[1]:
            raise ValueError("Invalid temperature or period ordering")
        result.extend((hour, minute, target))
        previous = (hour, minute)
    return bytes(result) + bytes((24, 0, limits[0])) * (4 - len(lines))
