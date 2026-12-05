"""Native program tests using simulated device frames, not live thermostats."""

import asyncio
from datetime import datetime
import struct
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from custom_components.heatmiser_time_sync.config_flow import HeatmiserOptionsFlow
from custom_components.heatmiser_time_sync.heating import (
    active_extra, decode_heating, encode_program, render_program, split_program,
)
from custom_components.heatmiser_time_sync.protocol import (
    HeatmiserClient,
    HeatmiserProtocolError,
)


def block(model, weekly, program):
    offset = {(2, False): 48, (3, True): 72, (4, False): 51, (4, True): 107}[model, weekly]
    dcb = bytearray(offset + len(program) + (32 if model == 4 else 0))
    struct.pack_into("<H", dcb, 0, len(dcb))
    dcb[4], dcb[6], dcb[16], dcb[18], dcb[21], dcb[40] = model, 3, weekly, 21, 1, 1
    struct.pack_into("<H", dcb, 37, 203)
    dcb[offset : offset + len(program)] = program
    return bytes(dcb)


def response(dcb):
    return 0x94, struct.pack("<HH", 0, len(dcb)) + dcb


@pytest.mark.parametrize(("model", "weekly", "address"), [
    (2, False, 47), (3, True, 103), (4, False, 47), (4, True, 103),
])
def test_program_write_changes_only_selected_heating_day(model, weekly, address):
    day_count = 7 if weekly else 2
    old = encode_program("06:30 = 20", (5, 35))
    new = encode_program("07:00 = 21", (5, 35))
    before = block(model, weekly, old * day_count)
    after = block(model, weekly, new + old * (day_count - 1))
    client = HeatmiserClient("test", 8068, "0000")
    client._exchange = AsyncMock(side_effect=[response(before), response(before), response(after)])
    state = asyncio.run(client.read_heating())
    assert (state.temperature, state.target, state.differential, state.heating) == (
        20.3, 21, 1.5, True
    )
    values = dict.fromkeys(state.days, "06:30 = 20")
    values[state.days[0]] = "07:00 = 21"
    asyncio.run(client.set_program(state, values))
    packet = client._exchange.await_args.args[0]
    assert packet[0] == 0xA3
    assert packet[5:-2] == b"\x01" + struct.pack("<HB", address, 12) + new


def test_concurrent_device_edit_is_not_overwritten():
    old = encode_program("06:30 = 20", (5, 35))
    new = encode_program("07:00 = 21", (5, 35))
    state = decode_heating(block(2, False, old * 2))
    client = HeatmiserClient("test", 8068, "0000")
    client._exchange = AsyncMock(return_value=response(block(2, False, new * 2)))
    with pytest.raises(HeatmiserProtocolError, match="changed while editing"):
        asyncio.run(client.set_program(state, dict.fromkeys(state.days, "08:00 = 22")))
    assert client._exchange.await_count == 1


@pytest.mark.parametrize("text", ["", "25:00 = 21", "06:00 = 36", "08:00 = 21\n06:00 = 22"])
def test_invalid_program(text):
    with pytest.raises(ValueError):
        encode_program(text, (5, 35))


def test_manual_target_uses_only_target_register():
    program = encode_program("06:30 = 20", (5, 35)) * 2
    before = block(2, False, program)
    after = bytearray(before)
    after[18] = 22
    client = HeatmiserClient("test", 8068, "0000")
    client._exchange = AsyncMock(side_effect=[response(before), response(after)])
    assert asyncio.run(client.set_target(22)).target == 22
    assert client._exchange.await_args.args[0][5:-2] == b"\x01\x12\x00\x01\x16"


def test_program_editor_prefills_and_preserves_existing_options():
    program = encode_program("06:30 = 20", (5, 35)) * 2
    state = decode_heating(block(2, False, program))
    client = SimpleNamespace(read_heating=AsyncMock(return_value=state), set_program=AsyncMock())
    options = {"enable_climate": True, "sync_interval": 6}
    entry = SimpleNamespace(options=options, runtime_data=SimpleNamespace(client=client))

    class Flow(HeatmiserOptionsFlow):
        config_entry = entry

    async def exercise():
        flow = Flow()
        assert (await flow.async_step_init())["menu_options"] == ["settings", "program"]
        form = await flow.async_step_program()
        assert form["data_schema"]({}) == dict.fromkeys(state.days, "06:30 = 20")
        values = {"weekday": "07:00 = 21", "weekend": "06:30 = 20"}
        result = await flow.async_step_program(values)
        assert result["data"] == options
        client.set_program.assert_awaited_once_with(state, values)

    asyncio.run(exercise())


def test_eight_ordered_periods_round_trip():
    raw = "\n".join(f"{'+ ' if hour % 2 else ''}{hour:02}:00 = 20" for hour in range(6, 14))
    native, extra = split_program(raw, (5, 35))
    assert len(native.splitlines()) == len(extra.splitlines()) == 4
    assert render_program(encode_program(native, (5, 35)), extra) == raw
    with pytest.raises(ValueError):
        split_program(raw + "\n+ 14:00 = 21", (5, 35))
    with pytest.raises(ValueError):
        split_program("06:00 = 21\n+ 06:00 = 22", (5, 35))


def test_latest_native_or_extra_across_midnight_and_weekend():
    native = encode_program("06:00 = 20\n18:00 = 21", (5, 35))
    state = decode_heating(block(2, False, native * 2))
    options = {
        "celsius": True, "days": list(state.days),
        "periods": {"weekday": "22:00 = 18", "weekend": "09:00 = 19"},
    }
    assert active_extra(state, options, datetime(2026, 12, 5, 2)) == (
        datetime(2026, 12, 4, 22), 18
    )
    assert active_extra(state, options, datetime(2026, 12, 5, 7)) is None
    assert active_extra(state, options, datetime(2026, 12, 5, 9))[1] == 19
    assert active_extra(state, {**options, "celsius": False}, datetime(2026, 12, 5, 9)) is None


@pytest.mark.parametrize("blocked", [None, 21, 23, 30, 31])
def test_extra_writes_once_and_respects_device_modes(blocked):
    native = encode_program("06:00 = 20\n18:00 = 21", (5, 35))
    before = bytearray(block(2, False, native * 2))
    after = bytearray(before)
    after[18] = 18
    if blocked is not None:
        before[blocked] = 0 if blocked == 21 else 1
    options = {
        "celsius": True, "days": ["weekday", "weekend"],
        "periods": {"weekend": "09:00 = 18"},
    }
    client = HeatmiserClient("test", 8068, "0000")
    client._exchange = AsyncMock(side_effect=[response(before), response(after), response(before)])
    now = datetime(2026, 12, 5, 9, 20)
    result, applied = asyncio.run(client.update_schedule(options, now, None))
    if blocked is not None:
        assert applied is None
        assert client._exchange.await_count == 1
    else:
        assert result.target == 18 and applied == datetime(2026, 12, 5, 9)
        assert client._exchange.await_args.args[0][5:-2] == b"\x01\x12\x00\x01\x12"
        asyncio.run(client.update_schedule(options, now, applied))
        assert client._exchange.await_count == 3
