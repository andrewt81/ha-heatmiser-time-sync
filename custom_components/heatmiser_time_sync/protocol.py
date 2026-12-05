"""Async client for the legacy Heatmiser Wi-Fi V3 protocol.

Derived from Alexander Thoukydides' GPL-3.0-or-later heatmiser-wifi project.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime
import struct

from .heating import HeatingState, active_extra, decode_heating, encode_program, format_program


class HeatmiserError(Exception):
    """Base Heatmiser communication error."""


class HeatmiserAuthError(HeatmiserError):
    """Raised when the thermostat rejects the PIN."""


class HeatmiserProtocolError(HeatmiserError):
    """Raised for an invalid thermostat response."""


@dataclass(frozen=True)
class SyncResult:
    """Clock values returned by one synchronisation."""

    before: datetime
    requested: datetime
    after: datetime
    model: str


def crc16(data: bytes) -> int:
    """Calculate the Heatmiser CRC-16/CCITT value."""
    lookup = (
        0x0000, 0x1021, 0x2042, 0x3063,
        0x4084, 0x50A5, 0x60C6, 0x70E7,
        0x8108, 0x9129, 0xA14A, 0xB16B,
        0xC18C, 0xD1AD, 0xE1CE, 0xF1EF,
    )
    value = 0xFFFF
    for octet in data:
        value = ((value << 4) & 0xFFFF) ^ lookup[(value >> 12) ^ (octet >> 4)]
        value = ((value << 4) & 0xFFFF) ^ lookup[(value >> 12) ^ (octet & 0x0F)]
    return value


def _command(opcode: int, pin: int, data: bytes = b"") -> bytes:
    body = bytes((opcode,)) + struct.pack("<HH", 7 + len(data), pin) + data
    return body + struct.pack("<H", crc16(body))


def _decode_response(packet: bytes) -> tuple[int, bytes]:
    if len(packet) < 5:
        raise HeatmiserProtocolError("Response is too short")
    length = struct.unpack_from("<H", packet, 1)[0]
    if length != len(packet):
        raise HeatmiserProtocolError("Response length mismatch")
    expected_crc = struct.unpack_from("<H", packet, len(packet) - 2)[0]
    if crc16(packet[:-2]) != expected_crc:
        raise HeatmiserProtocolError("Response CRC mismatch")
    return packet[0], packet[3:-2]


def _decode_datetime(dcb: bytes) -> tuple[datetime, str]:
    if len(dcb) < 48:
        raise HeatmiserProtocolError("Thermostat data block is too short")
    models = {0: "DT", 1: "DT-E", 2: "PRT", 3: "PRT-E", 4: "PRTHW", 5: "TM1"}
    model = models.get(dcb[4], f"unknown-{dcb[4]}")
    base = 44 if model in ("PRTHW", "TM1") else 41
    year, month, day, _weekday, hour, minute, second = dcb[base : base + 7]
    try:
        return datetime(2000 + year, month, day, hour, minute, second), model
    except ValueError as err:
        raise HeatmiserProtocolError("Invalid clock value in thermostat response") from err


def _datetime_payload(value: datetime) -> bytes:
    # Heatmiser uses Monday=1 ... Sunday=7.
    return bytes((value.year - 2000, value.month, value.day, value.isoweekday(),
                  value.hour, value.minute, value.second))


class HeatmiserClient:
    """Client for the thermostat clock and opt-in native heating controls."""

    def __init__(self, host: str, port: int, pin: str, timeout: float = 5.0) -> None:
        self.host = host
        self.port = port
        self.pin = int(pin)
        self.timeout = timeout
        self.lock = asyncio.Lock()

    async def _exchange(self, request: bytes) -> tuple[int, bytes]:
        writer: asyncio.StreamWriter | None = None
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(self.host, self.port), self.timeout
            )
            writer.write(request)
            await asyncio.wait_for(writer.drain(), self.timeout)
            header = await asyncio.wait_for(reader.readexactly(3), self.timeout)
            length = struct.unpack_from("<H", header, 1)[0]
            if length < 5:
                raise HeatmiserProtocolError("Invalid response length")
            remainder = await asyncio.wait_for(reader.readexactly(length - 3), self.timeout)
            return _decode_response(header + remainder)
        except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError) as err:
            raise HeatmiserError(f"Unable to communicate with {self.host}:{self.port}") from err
        finally:
            if writer is not None:
                writer.close()
                try:
                    await asyncio.wait_for(writer.wait_closed(), self.timeout)
                except (OSError, TimeoutError):
                    pass

    async def _read_dcb(self) -> bytes:
        opcode, data = await self._exchange(
            _command(0x93, self.pin, struct.pack("<HH", 0, 0xFFFF))
        )
        if opcode != 0x94 or len(data) < 4:
            raise HeatmiserProtocolError("Unexpected inquiry response")
        start, length = struct.unpack_from("<HH", data)
        if start != 0:
            raise HeatmiserProtocolError("Unexpected data block start address")
        if length == 0:
            raise HeatmiserAuthError("The thermostat rejected the PIN")
        dcb = data[4:]
        if len(dcb) != length:
            raise HeatmiserProtocolError("Thermostat data block length mismatch")
        return dcb

    async def read_clock(self) -> tuple[datetime, str]:
        """Read the current clock and model."""
        return _decode_datetime(await self._read_dcb())

    async def write_clock(self, value: datetime) -> tuple[datetime, str]:
        """Write the clock and return the clock echoed by the thermostat."""
        return _decode_datetime(await self._write_items([(43, _datetime_payload(value))]))

    async def _write_items(self, items: list[tuple[int, bytes]]) -> bytes:
        payload = bytes((len(items),)) + b"".join(
            struct.pack("<HB", address, len(value)) + value for address, value in items
        )
        opcode, data = await self._exchange(_command(0xA3, self.pin, payload))
        if opcode != 0x94 or len(data) < 4:
            raise HeatmiserProtocolError("Unexpected write response")
        start, length = struct.unpack_from("<HH", data)
        if start != 0:
            raise HeatmiserProtocolError("Unexpected write response start address")
        if length == 0:
            raise HeatmiserAuthError("The thermostat rejected the PIN")
        dcb = data[4:]
        if len(dcb) != length:
            raise HeatmiserProtocolError("Write response data block length mismatch")
        return dcb

    @staticmethod
    def _heating(dcb: bytes) -> HeatingState:
        try:
            return decode_heating(dcb)
        except ValueError as err:
            raise HeatmiserProtocolError(str(err)) from err

    async def read_heating(self) -> HeatingState:
        async with self.lock:
            return self._heating(await self._read_dcb())

    async def set_target(self, target: float) -> HeatingState:
        async with self.lock:
            state = self._heating(await self._read_dcb())
            if not state.enabled:
                raise ValueError("Thermostat is in standby or frost mode")
            if not state.limits[0] <= target <= state.limits[1] or int(target) != target:
                raise ValueError("Target must be a whole degree within the allowed range")
            return await self._write_target(int(target))

    async def _write_target(self, target: int) -> HeatingState:
        result = self._heating(await self._write_items([(18, bytes((target,)))]))
        if result.target != target:
            raise HeatmiserProtocolError("Thermostat did not confirm the requested target")
        return result

    async def update_schedule(self, options: dict, now: datetime, applied: datetime | None):
        """Check and apply one software-only change under the device lock."""
        async with self.lock:
            state = self._heating(await self._read_dcb())
            slot = active_extra(state, options, now)
            if slot is None or (applied is not None and slot[0] <= applied):
                return state, applied
            if not state.enabled or state.holiday or state.hold_minutes:
                return state, applied
            return (state if state.target == slot[1] else await self._write_target(slot[1])), slot[0]

    async def set_program(self, original: HeatingState, values: dict[str, str]) -> None:
        async with self.lock:
            current = self._heating(await self._read_dcb())
            if (current.model, current.celsius, current.days, current.programs) != (
                original.model, original.celsius, original.days, original.programs
            ):
                raise HeatmiserProtocolError("The program changed while editing")
            base = 47 if len(current.days) == 2 else 103
            items = []
            expected = list(current.programs)
            for index, day in enumerate(current.days):
                if values[day].strip() != format_program(current.programs[index]):
                    expected[index] = encode_program(values[day], current.limits)
                    items.append((base + 12 * index, expected[index]))
            if items:
                result = self._heating(await self._write_items(items))
                if result.days != current.days or any(
                    format_program(actual) != format_program(wanted)
                    for actual, wanted in zip(result.programs, expected, strict=True)
                ):
                    raise HeatmiserProtocolError("Thermostat did not confirm the requested program")

    async def sync_clock(self, now: datetime) -> SyncResult:
        """Read, update, and verify the thermostat clock."""
        async with self.lock:
            before, model = await self.read_clock()
            requested = now.replace(tzinfo=None, microsecond=0)
            after, returned_model = await self.write_clock(requested)
            return SyncResult(before, requested, after, returned_model or model)
