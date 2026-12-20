"""Diagnostics: every raw register, to confirm scales against the unit display."""
from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .coordinator import ClivetConfigEntry

TO_REDACT = {
    "host", "serial_port", "unique_id", "title", "name",
    "mqtt_host", "mqtt_username", "mqtt_password", "mqtt_ca", "mqtt_cert", "mqtt_key",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ClivetConfigEntry
) -> dict[str, Any]:
    coordinator = entry.runtime_data
    return {
        "entry": async_redact_data(dict(entry.data), TO_REDACT),
        "options": async_redact_data(dict(entry.options), TO_REDACT),
        "size": coordinator.size,
        "write_enabled": coordinator.write_enabled,
        "last_update_success": coordinator.last_update_success,
        "consecutive_failures": coordinator.failures,
        # Blocks the unit did not give in one request, registers it refuses or does not
        # answer for on their own, and the last exception or missing reply.
        "split_blocks": sorted(coordinator.reader.split_blocks),
        "refused_registers": sorted(coordinator.reader.refused),
        "silent_registers": sorted(coordinator.reader.silent),
        "last_refusal": coordinator.reader.last_refusal,
        # register number -> raw value, signed value and hex, for comparison with the display
        "registers": {
            str(register): {"raw": raw, "signed": raw - 0x10000 if raw >= 0x8000 else raw, "hex": f"0x{raw:04X}"}
            for register, raw in sorted(coordinator.data.items())
        },
    }
