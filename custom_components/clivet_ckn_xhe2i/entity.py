"""Base entity: every entity belongs to the device of its unit."""
from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import ClivetCoordinator


class ClivetEntity(CoordinatorEntity[ClivetCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: ClivetCoordinator, key: str) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        size = coordinator.size
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="Clivet",
            model=f"CKN-XHE2i {size}" if size else "CKN-XHE2i",
            model_id="CKN-XHE2i",
            serial_number=f"Modbus {coordinator.slave}",
        )
