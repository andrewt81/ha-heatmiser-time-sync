"""Expose the native heating state and its current temperature target."""

import asyncio
from datetime import timedelta

from homeassistant.components.climate import ClimateEntity, ClimateEntityFeature
from homeassistant.components.climate.const import HVACAction, HVACMode
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from .const import CONF_EXTRA_PROGRAM
from .entity import HeatmiserEntity
from .heating import active_extra
from .protocol import HeatmiserError

SCAN_INTERVAL = timedelta(seconds=60)


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([HeatmiserClimate(entry)], update_before_add=True)


class HeatmiserClimate(HeatmiserEntity, ClimateEntity):
    """Control the setpoint; the device retains control of the relay."""

    _attr_name = None
    _attr_supported_features = ClimateEntityFeature.TARGET_TEMPERATURE
    _attr_target_temperature_step = 1
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_available = False
    _attr_hvac_modes = []

    def __init__(self, entry):
        super().__init__(entry)
        self._attr_unique_id = f"{entry.entry_id}_climate"
        self._extra_program = entry.options.get(CONF_EXTRA_PROGRAM, {})
        self._applied = None
        self._control_lock = asyncio.Lock()

    def _apply(self, state):
        self._attr_available = True
        self._attr_temperature_unit = (
            UnitOfTemperature.CELSIUS if state.celsius else UnitOfTemperature.FAHRENHEIT
        )
        self._attr_min_temp, self._attr_max_temp = state.limits
        self._attr_current_temperature = state.temperature
        self._attr_target_temperature = state.target
        self._attr_hvac_mode = HVACMode.HEAT if state.enabled else HVACMode.OFF
        self._attr_hvac_modes = [self._attr_hvac_mode]
        self._attr_hvac_action = (
            HVACAction.HEATING if state.heating else
            HVACAction.IDLE if state.enabled else HVACAction.OFF
        )
        self._attr_extra_state_attributes = {
            "switching_differential": state.differential,
            "program_mode": "7" if len(state.days) == 7 else "5+2",
        }

    async def async_update(self):
        async with self._control_lock:
            try:
                if self._extra_program:
                    state, self._applied = await self.manager.client.update_schedule(
                        self._extra_program, dt_util.now(), self._applied
                    )
                else:
                    state = await self.manager.client.read_heating()
                self._apply(state)
            except HeatmiserError:
                self._attr_available = False

    async def async_set_hvac_mode(self, hvac_mode):
        if hvac_mode != self.hvac_mode:
            raise HomeAssistantError("Change the operating mode on the physical thermostat")

    async def async_set_temperature(self, **kwargs):
        if ATTR_TEMPERATURE not in kwargs:
            return
        async with self._control_lock:
            try:
                state = await self.manager.client.set_target(kwargs[ATTR_TEMPERATURE])
                self._apply(state)
                if slot := active_extra(state, self._extra_program, dt_util.now()):
                    self._applied = max(self._applied, slot[0]) if self._applied else slot[0]
            except (HeatmiserError, ValueError) as err:
                raise HomeAssistantError(str(err)) from err
        self.async_write_ha_state()
