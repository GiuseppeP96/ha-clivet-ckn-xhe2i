"""Temperatures, humidity, air quality, pressures, airflow and diagnostics of the unit."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfElectricCurrent,
    UnitOfFrequency,
    UnitOfPressure,
    UnitOfRatio,
    UnitOfTemperature,
    UnitOfVolumeFlowRate,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import ClivetConfigEntry, ClivetCoordinator
from .entity import ClivetEntity
from .protocol import (
    FAULT_DESCRIPTIONS,
    MODE_NAMES,
    REG_FAULT,
    REG_OPERATION_MODE,
    TEMPERATURES,
    Value,
    fault_code,
    mode_name,
)

PARALLEL_UPDATES = 0

M3H = UnitOfVolumeFlowRate.CUBIC_METERS_PER_HOUR


@dataclass(frozen=True, kw_only=True)
class ValueDescription(SensorEntityDescription):
    value: Value
    # Created only once the unit reports a valid value (absent probe or component).
    optional: bool = False


def _describe(value: Value, unit: str | None, device_class: SensorDeviceClass | None = None, *,
              diagnostic: bool = False, optional: bool = False, precision: int | None = 0,
              enabled: bool = True) -> ValueDescription:
    return ValueDescription(
        key=value.key, value=value, optional=optional, entity_registry_enabled_default=enabled,
        native_unit_of_measurement=unit, device_class=device_class,
        state_class=SensorStateClass.MEASUREMENT, suggested_display_precision=precision,
        entity_category=EntityCategory.DIAGNOSTIC if diagnostic else None,
    )


def _percent(key: str, address: int, **kwargs: Any) -> ValueDescription:
    return _describe(Value(key, address, minimum=0, maximum=100), PERCENTAGE, **kwargs)


# Ranges from the manual; where it gives none (airflow, currents, frequencies, valve
# and fan speed) the limits are plausibility bounds well above what sizes 7.1-14.2
# reach, so that the "no value" codes of absent components are not shown.
DESCRIPTIONS: tuple[ValueDescription, ...] = (
    *(
        # Tc is the keypad probe: it reads 0 when that probe is not enabled.
        _describe(value, UnitOfTemperature.CELSIUS, SensorDeviceClass.TEMPERATURE, optional=True, precision=0,
                  enabled=value.key != "tc")
        for value in TEMPERATURES
    ),
    _describe(Value("humidity_return", 230, minimum=0, maximum=100), PERCENTAGE,
              SensorDeviceClass.HUMIDITY, optional=True),
    _describe(Value("humidity_outdoor", 231, minimum=0, maximum=100), PERCENTAGE,
              SensorDeviceClass.HUMIDITY, optional=True),
    _describe(Value("co2", 232, minimum=0, maximum=2000), UnitOfRatio.PARTS_PER_MILLION,
              SensorDeviceClass.CO2, optional=True),
    _describe(Value("pressure_in", 228, minimum=0, maximum=2000), UnitOfPressure.PA,
              SensorDeviceClass.PRESSURE, optional=True),
    _describe(Value("pressure_out", 229, minimum=0, maximum=2000), UnitOfPressure.PA,
              SensorDeviceClass.PRESSURE, optional=True),
    _describe(Value("airflow", 212, minimum=0, maximum=20000), M3H, SensorDeviceClass.VOLUME_FLOW_RATE,
              optional=True, enabled=False),  # 0 without the constant airflow option
    _describe(Value("airflow_target", 216, minimum=0, maximum=20000), M3H, SensorDeviceClass.VOLUME_FLOW_RATE,
              diagnostic=True, optional=True),
    _describe(Value("compressor_a_current", 205, minimum=0, maximum=100), UnitOfElectricCurrent.AMPERE,
              SensorDeviceClass.CURRENT, diagnostic=True, precision=1),
    _describe(Value("compressor_b_current", 206, minimum=0, maximum=100), UnitOfElectricCurrent.AMPERE,
              SensorDeviceClass.CURRENT, diagnostic=True, optional=True, precision=1),
    _describe(Value("compressor_a_frequency", 207, minimum=0, maximum=200), UnitOfFrequency.HERTZ,
              SensorDeviceClass.FREQUENCY, diagnostic=True),
    _describe(Value("compressor_b_frequency", 208, minimum=0, maximum=200), UnitOfFrequency.HERTZ,
              SensorDeviceClass.FREQUENCY, diagnostic=True, optional=True),
    _describe(Value("exv_steps", 209, minimum=0, maximum=5000), None, diagnostic=True),
    _percent("outdoor_fan_speed", 210, diagnostic=True),
    _percent("supply_fan_output", 211, diagnostic=True),
    _percent("exhaust_fan_output", 213, diagnostic=True, optional=True),
    _percent("damper_output", 214, diagnostic=True),
    _percent("auxiliary_heating_output", 234, diagnostic=True, optional=True),
    _percent("humidifier_output", 235, diagnostic=True, optional=True),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ClivetConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities([OperationModeSensor(coordinator), FaultCodeSensor(coordinator)])
    added: set[str] = set()

    @callback
    def discover() -> None:
        """Add a value sensor when its component is present (it reports a valid value)."""
        new = [
            ValueSensor(coordinator, description) for description in DESCRIPTIONS
            if description.key not in added
            and (not description.optional or description.value.read(coordinator.data) is not None)
        ]
        added.update(sensor.entity_description.key for sensor in new)
        if new:
            async_add_entities(new)

    discover()
    entry.async_on_unload(coordinator.async_add_listener(discover))


class ValueSensor(ClivetEntity, SensorEntity):
    entity_description: ValueDescription

    def __init__(self, coordinator: ClivetCoordinator, description: ValueDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> float | None:
        return self.entity_description.value.read(self.coordinator.data)

    @property
    def available(self) -> bool:
        return super().available and self.native_value is not None


class OperationModeSensor(ClivetEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = list(MODE_NAMES.values())

    def __init__(self, coordinator: ClivetCoordinator) -> None:
        super().__init__(coordinator, "operation_mode")

    @property
    def native_value(self) -> str | None:
        return mode_name(self.coordinator.data.get(REG_OPERATION_MODE))


class FaultCodeSensor(ClivetEntity, SensorEntity):
    """The code shown on the unit display, "OK" without a fault."""

    def __init__(self, coordinator: ClivetCoordinator) -> None:
        super().__init__(coordinator, "fault_code")

    @property
    def native_value(self) -> str:
        return fault_code(self.coordinator.data.get(REG_FAULT, 0)) or "OK"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        code = fault_code(self.coordinator.data.get(REG_FAULT, 0))
        return {"description": FAULT_DESCRIPTIONS.get(code) if code else None}
