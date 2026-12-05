"""Heating fields and native comfort programs for Heatmiser V3."""

from dataclasses import dataclass
from datetime import datetime, timedelta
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
    hold_minutes: int = 0
    holiday: bool = False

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
        struct.unpack_from("<H", dcb, 31)[0],
        bool(dcb[30]),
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


def split_program(value: str, limits: tuple[int, int]) -> tuple[str, str]:
    """Split a chronological program into native lines and '+' software lines."""
    native, extra = [], []
    previous = ""
    for line in (line.strip() for line in value.splitlines() if line.strip()):
        is_extra = line.startswith("+")
        line = line[1:].strip() if is_extra else line
        if not SLOT.fullmatch(line) or line[:5] <= previous:
            raise ValueError("Periods must use unique times in ascending order")
        previous = line[:5]
        (extra if is_extra else native).append(line)
    if extra:
        encode_program("\n".join(native), limits)
        encode_program("\n".join(extra), limits)
    return "\n".join(native), "\n".join(extra)


def render_program(native: bytes, extra: str) -> str:
    """Render native and additional lines in chronological order."""
    lines = format_program(native).splitlines() + ["+ " + line for line in extra.splitlines()]
    return "\n".join(sorted(lines, key=lambda line: line.removeprefix("+ ")))


def active_extra(
    state: HeatingState, options: dict, now: datetime
) -> tuple[datetime, int] | None:
    """Return the last change across both schedules, only if managed by HA."""
    if not options or options.get("celsius") != state.celsius or options.get("days") != list(
        state.days
    ):
        return None
    today = now.date()
    minute = now.hour * 60 + now.minute
    for offset in range(8):
        date = today - timedelta(days=offset)
        index = date.weekday() if state.days == WEEK else int(date.weekday() >= 5)
        cutoff = minute if offset == 0 else 1439
        slots = {}
        extras = options["periods"].get(state.days[index], "")
        if extras:
            for h, m, target in struct.iter_unpack("BBB", encode_program(extras, state.limits)):
                if h * 60 + m <= cutoff:
                    slots[h * 60 + m] = target
        # Native changes take precedence if a time is edited on the device.
        for h, m, _target in struct.iter_unpack("BBB", state.programs[index]):
            if h * 60 + m <= cutoff:
                slots[h * 60 + m] = None
        if slots:
            last = max(slots)
            if slots[last] is not None:
                return datetime(date.year, date.month, date.day, *divmod(last, 60)), slots[last]
            return None
    return None
