"""Humidity, airflow and air quality setpoints (created only when writes are enabled).

They concern optional components (humidifier, constant airflow, air quality probe),
so they are disabled until the user enables them.
"""
from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.number import NumberEntity, NumberEntityDescription, NumberMode
from homeassistant.const import CONCENTRATION_PARTS_PER_MILLION, PERCENTAGE, UnitOfVolumeFlowRate
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import ClivetConfigEntry, ClivetCoordinator
from .entity import ClivetEntity
from .protocol import SETPOINTS, Value

PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class SetpointDescription(NumberEntityDescription):
    value: Value


DESCRIPTIONS = (
    SetpointDescription(key="humidity_setpoint", value=SETPOINTS["humidity_setpoint"],
                        native_min_value=0, native_max_value=100, native_step=1,
                        native_unit_of_measurement=PERCENTAGE, entity_registry_enabled_default=False),
    SetpointDescription(key="airflow_setpoint", value=SETPOINTS["airflow_setpoint"],
                        native_min_value=0, native_max_value=10000, native_step=10,
                        native_unit_of_measurement=UnitOfVolumeFlowRate.CUBIC_METERS_PER_HOUR,
                        entity_registry_enabled_default=False),
    SetpointDescription(key="air_quality_setpoint", value=SETPOINTS["air_quality_setpoint"],
                        native_min_value=0, native_max_value=2000, native_step=10,
                        native_unit_of_measurement=CONCENTRATION_PARTS_PER_MILLION,
                        entity_registry_enabled_default=False),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ClivetConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    if coordinator.write_enabled:
        async_add_entities(Setpoint(coordinator, description) for description in DESCRIPTIONS)


class Setpoint(ClivetEntity, NumberEntity):
    entity_description: SetpointDescription
    _attr_mode = NumberMode.BOX

    def __init__(self, coordinator: ClivetCoordinator, description: SetpointDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> float | None:
        return self.entity_description.value.read(self.coordinator.data)

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_write(
            self.entity_description.value.address, round(value / self.entity_description.value.scale)
        )
