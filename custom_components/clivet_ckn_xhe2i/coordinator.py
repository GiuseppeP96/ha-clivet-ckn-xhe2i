"""Coordinator: the control and status blocks every cycle, writes with read-back."""
from __future__ import annotations

from datetime import timedelta
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .bus import BusError, BusResponseError, ModbusBus
from .const import (
    CONF_SLAVE,
    CONF_WRITE_ENABLED,
    DEFAULT_INTERVAL,
    DOMAIN,
    FAILURES_BEFORE_ISSUE,
    ISSUE_FAULT,
    ISSUE_NOT_RESPONDING,
    ISSUE_REFUSED,
    OPT_INTERVAL,
)
from .protocol import (
    CONTROL_ADDRESS,
    CONTROL_COUNT,
    FAULT_DESCRIPTIONS,
    REG_FAULT,
    REG_SIZE,
    SIZES,
    STATUS_ADDRESS,
    STATUS_COUNT,
    fault_code,
)

_LOGGER = logging.getLogger(__name__)

type ClivetConfigEntry = ConfigEntry[ClivetCoordinator]


async def async_read_registers(bus: ModbusBus, slave: int) -> dict[int, int]:
    """Both register blocks, keyed by register number."""
    registers: dict[int, int] = {}
    for address, count in ((CONTROL_ADDRESS, CONTROL_COUNT), (STATUS_ADDRESS, STATUS_COUNT)):
        words = await bus.read_registers(slave, address, count)
        registers.update(zip(range(address, address + count), words, strict=True))
    return registers


class ClivetCoordinator(DataUpdateCoordinator[dict[int, int]]):
    """Register number -> raw 16-bit value."""

    config_entry: ClivetConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ClivetConfigEntry, bus: ModbusBus) -> None:
        super().__init__(
            hass, _LOGGER, name=entry.title, config_entry=entry,
            update_interval=timedelta(seconds=entry.options.get(OPT_INTERVAL, DEFAULT_INTERVAL)),
        )
        self.bus = bus
        self.slave = int(entry.data[CONF_SLAVE])
        self.write_enabled = bool(entry.data.get(CONF_WRITE_ENABLED, False))
        self.failures = 0

    @property
    def size(self) -> str | None:
        """Unit size from the encoder setting (register 202)."""
        return SIZES.get(self.data.get(REG_SIZE, -1)) if self.data else None

    # --- repair issues -------------------------------------------------------------

    def _issue_id(self, kind: str) -> str:
        return f"{kind}_{self.config_entry.entry_id}"

    def _create_issue(self, kind: str, **placeholders: str) -> None:
        ir.async_create_issue(
            self.hass, DOMAIN, self._issue_id(kind),
            is_fixable=False, severity=ir.IssueSeverity.WARNING, translation_key=kind,
            translation_placeholders={"name": self.config_entry.title, "slave": str(self.slave), **placeholders},
        )

    def _set_link_issue(self, kind: str | None) -> None:
        for other in (ISSUE_NOT_RESPONDING, ISSUE_REFUSED):
            if other != kind:
                ir.async_delete_issue(self.hass, DOMAIN, self._issue_id(other))
        if kind is not None:
            self._create_issue(kind)

    def _update_fault_issue(self, registers: dict[int, int]) -> None:
        code = fault_code(registers.get(REG_FAULT, 0))
        if code is None:
            ir.async_delete_issue(self.hass, DOMAIN, self._issue_id(ISSUE_FAULT))
            return
        self._create_issue(ISSUE_FAULT, code=code, description=FAULT_DESCRIPTIONS.get(code, "-"))

    # --- reading -------------------------------------------------------------------

    async def _async_update_data(self) -> dict[int, int]:
        try:
            registers = await async_read_registers(self.bus, self.slave)
        except BusError as err:
            self.failures += 1
            if self.failures >= FAILURES_BEFORE_ISSUE:
                self._set_link_issue(ISSUE_REFUSED if isinstance(err, BusResponseError) else ISSUE_NOT_RESPONDING)
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="read_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        if self.failures:
            self.failures = 0
            self._set_link_issue(None)
        self._update_fault_issue(registers)
        return registers

    # --- writing -------------------------------------------------------------------

    async def async_write(self, register: int, value: int) -> None:
        """Write one control register (0-6), confirm it by reading it back, publish it."""
        if not self.write_enabled:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="writes_disabled")
        placeholders = {"register": str(register)}
        try:
            await self.bus.write_register(self.slave, register, value)
            readback = (await self.bus.read_registers(self.slave, register, 1))[0]
        except BusResponseError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="write_refused",
                translation_placeholders={**placeholders, "error": str(err)},
            ) from err
        except BusError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="write_failed",
                translation_placeholders={**placeholders, "error": str(err)},
            ) from err
        if readback != value:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="not_confirmed",
                translation_placeholders=placeholders,
            )
        self.async_set_updated_data({**self.data, register: readback})
