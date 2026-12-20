"""Clivet CKN-XHE2i roof-top heat pump over Modbus RTU."""
from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigEntryNotReady
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .bus import acquire_bus, release_bus
from .cloud_mqtt import EntityMirror, async_withdraw, settings_from_options
from .const import DOMAIN
from .coordinator import ClivetConfigEntry, ClivetCoordinator, learned_store_key

PLATFORMS = [Platform.BINARY_SENSOR, Platform.CLIMATE, Platform.NUMBER, Platform.SENSOR, Platform.SWITCH]


async def async_setup_entry(hass: HomeAssistant, entry: ClivetConfigEntry) -> bool:
    data = dict(entry.data)
    bus = acquire_bus(hass, data)
    coordinator = ClivetCoordinator(hass, entry, bus)
    await coordinator.async_load_learned()
    try:
        await coordinator.async_config_entry_first_refresh()
    except ConfigEntryNotReady:
        release_bus(hass, data)
        raise
    entry.async_on_unload(lambda: release_bus(hass, data))
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    if (mqtt_settings := settings_from_options(entry.options)) is not None:
        mirror = EntityMirror(hass, entry, DOMAIN, mqtt_settings)
        await mirror.async_start()
        entry.async_on_unload(mirror.async_stop)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ClivetConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Forget what was learned about the unit; delete the mirrored entities from the remote Home Assistant."""
    await Store[dict[str, Any]](hass, 1, learned_store_key(entry.entry_id)).async_remove()
    if (settings := settings_from_options(entry.options)) is not None:
        await async_withdraw(hass, entry.entry_id, DOMAIN, settings)
