"""Status bits of register 204."""
from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import ClivetConfigEntry, ClivetCoordinator
from .entity import ClivetEntity
from .protocol import BITS, REG_STATUS_BITS

PARALLEL_UPDATES = 0

RUNNING = BinarySensorDeviceClass.RUNNING
DIAG = EntityCategory.DIAGNOSTIC


@dataclass(frozen=True, kw_only=True)
class BitDescription(BinarySensorEntityDescription):
    bit: int


DESCRIPTIONS = (
    BitDescription(key="running", bit=BITS["running"], device_class=RUNNING),
    BitDescription(key="fault", bit=BITS["fault"], device_class=BinarySensorDeviceClass.PROBLEM),
    BitDescription(key="defrost", bit=BITS["defrost"]),
    BitDescription(key="eco", bit=BITS["eco"]),
    BitDescription(key="compressor_1", bit=BITS["compressor_1"], device_class=RUNNING, entity_category=DIAG),
    BitDescription(key="indoor_fan", bit=BITS["indoor_fan"], device_class=RUNNING, entity_category=DIAG),
    # Optional components: disabled until the user enables them.
    BitDescription(key="compressor_2", bit=BITS["compressor_2"], device_class=RUNNING,
                   entity_category=DIAG, entity_registry_enabled_default=False),
    BitDescription(key="electric_heater", bit=BITS["electric_heater"], device_class=RUNNING,
                   entity_category=DIAG, entity_registry_enabled_default=False),
    BitDescription(key="gas_or_water_coil", bit=BITS["gas_or_water_coil"], device_class=RUNNING,
                   entity_category=DIAG, entity_registry_enabled_default=False),
    BitDescription(key="humidifier", bit=BITS["humidifier"], device_class=RUNNING,
                   entity_category=DIAG, entity_registry_enabled_default=False),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ClivetConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(StatusBit(coordinator, description) for description in DESCRIPTIONS)


class StatusBit(ClivetEntity, BinarySensorEntity):
    entity_description: BitDescription

    def __init__(self, coordinator: ClivetCoordinator, description: BitDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool | None:
        raw = self.coordinator.data.get(REG_STATUS_BITS)
        return None if raw is None else bool(raw >> self.entity_description.bit & 1)
