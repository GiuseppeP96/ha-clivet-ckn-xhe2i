"""ECO and automatic temperature functions (created only when writes are enabled)."""
from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import ClivetConfigEntry, ClivetCoordinator
from .entity import ClivetEntity
from .protocol import REG_AUTO_TEMPERATURE, REG_ECO

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant, entry: ClivetConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    if coordinator.write_enabled:
        async_add_entities([
            FunctionSwitch(coordinator, "eco_mode", REG_ECO),
            FunctionSwitch(coordinator, "auto_temperature", REG_AUTO_TEMPERATURE),
        ])


class FunctionSwitch(ClivetEntity, SwitchEntity):
    def __init__(self, coordinator: ClivetCoordinator, key: str, register: int) -> None:
        super().__init__(coordinator, key)
        self.register = register

    @property
    def is_on(self) -> bool | None:
        raw = self.coordinator.data.get(self.register)
        return None if raw not in (0, 1) else raw == 1

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_write(self.register, 1)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_write(self.register, 0)
