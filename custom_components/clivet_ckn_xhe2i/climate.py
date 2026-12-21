"""The unit as a climate entity: mode, setpoint, ECO preset, return temperature and humidity."""
from __future__ import annotations

from typing import Any

from homeassistant.components.climate import (
    PRESET_ECO,
    PRESET_NONE,
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import ClivetConfigEntry, ClivetCoordinator
from .entity import ClivetEntity
from .protocol import (
    BITS,
    REG_ECO,
    REG_MODE,
    REG_OPERATION_MODE,
    REG_SETPOINT,
    REG_STATUS_BITS,
    SETPOINT_RANGE,
    SETPOINTS,
    TEMPERATURES,
    Mode,
    Value,
    mode_name,
)

PARALLEL_UPDATES = 1

TO_HVAC = {Mode.OFF: HVACMode.OFF, Mode.STANDBY: HVACMode.OFF, Mode.COOLING: HVACMode.COOL, Mode.HEATING: HVACMode.HEAT}
FROM_HVAC = {HVACMode.OFF: Mode.OFF, HVACMode.COOL: Mode.COOLING, HVACMode.HEAT: Mode.HEATING}
RETURN_TEMPERATURE = next(v for v in TEMPERATURES if v.key == "t1")
RETURN_HUMIDITY = Value("humidity_return", 230, minimum=0, maximum=100)


async def async_setup_entry(
    hass: HomeAssistant, entry: ClivetConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    async_add_entities([ClivetClimate(entry.runtime_data)])


class ClivetClimate(ClivetEntity, ClimateEntity):
    _attr_name = None  # the device name
    _attr_hvac_modes = [HVACMode.OFF, HVACMode.COOL, HVACMode.HEAT]
    _attr_supported_features = ClimateEntityFeature.TARGET_TEMPERATURE | ClimateEntityFeature.PRESET_MODE
    # ECO (register 5) as a preset; the ECO switch writes the same register.
    _attr_preset_modes = [PRESET_NONE, PRESET_ECO]
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_min_temp, _attr_max_temp = SETPOINT_RANGE
    _attr_target_temperature_step = SETPOINTS["setpoint"].scale

    def __init__(self, coordinator: ClivetCoordinator) -> None:
        super().__init__(coordinator, "climate")
        self._attr_translation_key = None

    def _mode(self, register: int) -> Mode | None:
        try:
            return Mode(self.coordinator.data[register])
        except (KeyError, ValueError):
            return None

    @property
    def hvac_mode(self) -> HVACMode | None:
        mode = self._mode(REG_MODE)
        return None if mode is None else TO_HVAC[mode]

    @property
    def hvac_action(self) -> HVACAction | None:
        bits = self.coordinator.data.get(REG_STATUS_BITS)
        if bits is None:
            return None
        if not bits >> BITS["running"] & 1:
            return HVACAction.OFF
        if bits >> BITS["defrost"] & 1:
            return HVACAction.DEFROSTING
        if bits & (1 << BITS["compressor_1"] | 1 << BITS["compressor_2"]
                   | 1 << BITS["electric_heater"] | 1 << BITS["gas_or_water_coil"]):
            return HVACAction.COOLING if self._mode(REG_OPERATION_MODE) is Mode.COOLING else HVACAction.HEATING
        if bits >> BITS["indoor_fan"] & 1:
            return HVACAction.FAN
        return HVACAction.IDLE

    @property
    def current_temperature(self) -> float | None:
        return RETURN_TEMPERATURE.read(self.coordinator.data)

    @property
    def current_humidity(self) -> float | None:
        return RETURN_HUMIDITY.read(self.coordinator.data)

    @property
    def target_temperature(self) -> float | None:
        return SETPOINTS["setpoint"].read(self.coordinator.data)

    @property
    def preset_mode(self) -> str | None:
        return {0: PRESET_NONE, 1: PRESET_ECO}.get(self.coordinator.data.get(REG_ECO, -1))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"mode_setting": mode_name(self.coordinator.data.get(REG_MODE))}

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        await self.coordinator.async_write(REG_MODE, int(FROM_HVAC[hvac_mode]))

    async def async_set_temperature(self, **kwargs: Any) -> None:
        # Home Assistant already rejects values outside min_temp/max_temp.
        value = float(kwargs[ATTR_TEMPERATURE])
        await self.coordinator.async_write(REG_SETPOINT, round(value / SETPOINTS["setpoint"].scale))

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        await self.coordinator.async_write(REG_ECO, int(preset_mode == PRESET_ECO))
