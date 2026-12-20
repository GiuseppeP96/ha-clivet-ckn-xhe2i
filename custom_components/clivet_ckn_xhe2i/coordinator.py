"""Coordinator: the control and status blocks every cycle, writes with read-back."""
from __future__ import annotations

import asyncio
from datetime import timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .bus import BusError, BusResponseError, ModbusBus
from .const import (
    CONF_SLAVE,
    CONF_WRITE_ENABLED,
    DEFAULT_INTERVAL,
    DOMAIN,
    FAILURES_BEFORE_ISSUE,
    FAILURES_BEFORE_UNAVAILABLE,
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


def learned_store_key(entry_id: str) -> str:
    return f"{DOMAIN}_registers_{entry_id}"


BLOCKS = ((CONTROL_ADDRESS, CONTROL_COUNT), (STATUS_ADDRESS, STATUS_COUNT))
# Registers per request once a whole block has been refused.
CHUNK = 8
# Seconds before each read-back of a write: the unit applies it a little later
# than it acknowledges it (about 3 s in total).
CONFIRM_DELAYS = (0.2, 0.5, 1.0, 1.5)
# Times a write is sent when its value does not show (absolute values: harmless).
WRITE_ATTEMPTS = 3
# Readings after which what the unit refused is tried again (1 hour at 30 s).
RELEARN_EVERY = 120


class RegisterReader:
    """Reads the register blocks, adapting to what the unit accepts.

    A block is read with one request. If the unit refuses it (Modbus exception)
    the block is read in groups of CHUNK registers; a refused group is read
    register by register, and registers refused on their own are skipped (their
    entities stay unavailable).

    Some units do not answer at all for registers they do not implement. A
    missing reply is therefore handled like a refusal, but only once the unit
    has answered in the same reading: a unit that does not answer the first
    request is offline, and the reading fails. Silent registers cost a timeout
    each, so they stay skipped until the integration is reloaded; refused ones
    are tried again every RELEARN_EVERY readings. What is learned is kept only
    when the unit returned some registers in the same reading.
    """

    def __init__(self, bus: ModbusBus, slave: int, blocks: tuple[tuple[int, int], ...] = BLOCKS) -> None:
        self.bus = bus
        self.slave = slave
        self.blocks = blocks
        self.refused: set[int] = set()
        self.silent: set[int] = set()
        self.split_blocks: set[int] = set()
        self.last_refusal: str | None = None
        self._readings = 0
        self.changed = False  # what was learned changed in the last reading

    def learned(self) -> dict[str, list[int]]:
        return {
            "split_blocks": sorted(self.split_blocks),
            "silent": sorted(self.silent),
            "refused": sorted(self.refused),
        }

    def restore(self, learned: dict[str, list[int]]) -> None:
        self.split_blocks = set(learned.get("split_blocks", []))
        self.silent = set(learned.get("silent", []))
        self.refused = set(learned.get("refused", []))

    @staticmethod
    def _runs(start: int, count: int, skipped: set[int]) -> list[tuple[int, int]]:
        runs: list[tuple[int, int]] = []
        for address in range(start, start + count):
            if address in skipped:
                continue
            if runs and runs[-1][0] + runs[-1][1] == address and runs[-1][1] < CHUNK:
                runs[-1] = (runs[-1][0], runs[-1][1] + 1)
            else:
                runs.append((address, 1))
        return runs

    async def _read(self, registers: dict[int, int], address: int, count: int) -> None:
        words = await self.bus.read_registers(self.slave, address, count)
        registers.update(zip(range(address, address + count), words, strict=True))

    async def _try(self, registers: dict[int, int], address: int, count: int) -> str | None:
        """Read; return None on success, "refused" or "silent" when the unit did not give them.

        A missing reply raises (the unit is offline) unless the unit answered earlier
        in this reading.
        """
        try:
            await self._read(registers, address, count)
        except BusResponseError as err:
            self.last_refusal = str(err)
            return "refused"
        except BusError as err:
            if not registers:
                raise
            self.last_refusal = str(err)
            return "silent"
        return None

    async def async_read(self) -> dict[int, int]:
        self._readings += 1
        if self._readings % RELEARN_EVERY == 0:
            self.refused.clear()
            self.split_blocks.clear()
        refused, silent, split = set(self.refused), set(self.silent), set(self.split_blocks)
        registers: dict[int, int] = {}
        for start, count in self.blocks:
            if start not in split:
                if await self._try(registers, start, count) is None:
                    continue
                split.add(start)
            for address, size in self._runs(start, count, refused | silent):
                if await self._try(registers, address, size) is None:
                    continue
                for single in range(address, address + size):
                    outcome = await self._try(registers, single, 1)
                    if outcome == "refused":
                        refused.add(single)
                    elif outcome == "silent":
                        silent.add(single)
        if not registers:
            raise BusResponseError(f"every register refused ({self.last_refusal})")
        for start in sorted(split - self.split_blocks):
            _LOGGER.warning(
                "Unit %s does not give the registers from %s in one request (%s): reading them in smaller groups",
                self.slave, start, self.last_refusal,
            )
        if refused - self.refused:
            _LOGGER.warning("Unit %s refuses registers %s: they are skipped", self.slave, sorted(refused - self.refused))
        if silent - self.silent:
            _LOGGER.warning(
                "Unit %s does not answer for registers %s: they are skipped until the integration is reloaded",
                self.slave, sorted(silent - self.silent),
            )
        self.changed = (refused, silent, split) != (self.refused, self.silent, self.split_blocks)
        self.refused, self.silent, self.split_blocks = refused, silent, split
        return registers


async def async_test_unit(bus: ModbusBus, slave: int) -> dict[int, int]:
    """Read the control block (registers 0-6) once: enough to prove the unit answers."""
    return await RegisterReader(bus, slave, BLOCKS[:1]).async_read()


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
        self.reader = RegisterReader(bus, self.slave)
        # What the reader learns survives restarts: relearning silent registers
        # costs a timeout each. It is tied to the connection and address.
        self._store: Store[dict[str, Any]] = Store(hass, 1, learned_store_key(entry.entry_id))

    @property
    def size(self) -> str | None:
        """Unit size from the encoder setting (register 202)."""
        return SIZES.get(self.data.get(REG_SIZE, -1)) if self.data else None

    async def async_load_learned(self) -> None:
        """Reuse what was learned about this unit, unless address or connection changed."""
        stored = await self._store.async_load()
        if stored and stored.get("unit") == self.config_entry.unique_id:
            self.reader.restore(stored.get("learned", {}))

    def _save_learned(self) -> None:
        self._store.async_delay_save(
            lambda: {"unit": self.config_entry.unique_id, "learned": self.reader.learned()}, 5
        )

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
            registers = await self.reader.async_read()
            if self.reader.changed:
                self._save_learned()
        except BusError as err:
            self.failures += 1
            if self.failures >= FAILURES_BEFORE_ISSUE:
                self._set_link_issue(ISSUE_REFUSED if isinstance(err, BusResponseError) else ISSUE_NOT_RESPONDING)
            if self.data is not None and self.failures < FAILURES_BEFORE_UNAVAILABLE:
                _LOGGER.warning(
                    "%s: reading failed (%s/%s in a row), keeping the last values: %s",
                    self.config_entry.title, self.failures, FAILURES_BEFORE_UNAVAILABLE, err,
                )
                return self.data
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
        """Write one control register (0-6), confirm it by reading it back, publish it.

        Every control register holds an absolute value (mode, setpoint, on/off), so
        checking it again is harmless. The unit applies a write a little later than
        it acknowledges it, and behind a busy gateway the acknowledgement can be
        lost: a missing reply is not an error by itself, the read-back decides. The
        write is never sent twice. After any error the unit is read again, so the
        entities show its real state.
        """
        if not self.write_enabled:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="writes_disabled")
        placeholders = {"register": str(register)}
        try:
            await self._async_write_confirmed(register, value, placeholders)
        except HomeAssistantError:
            await self.async_request_refresh()
            raise

    async def _async_write_confirmed(self, register: int, value: int, placeholders: dict[str, str]) -> None:
        """Write, then read back until the value shows; write again if it does not.

        The control registers hold absolute values, so sending the same value again
        is harmless when the first write was applied after all.
        """
        lost: BusError | None = None
        for _ in range(WRITE_ATTEMPTS):
            try:
                await self.bus.write_register(self.slave, register, value)
            except BusResponseError as err:
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="write_refused",
                    translation_placeholders={**placeholders, "error": str(err)},
                ) from err
            except BusError as err:
                lost = err  # maybe applied: the read-back tells
            for delay in CONFIRM_DELAYS:
                await asyncio.sleep(delay)
                try:
                    readback = (await self.bus.read_registers(self.slave, register, 1))[0]
                except BusError as err:
                    lost = lost or err
                    continue
                if readback == value:
                    self.async_set_updated_data({**self.data, register: readback})
                    return
            _LOGGER.info("%s: register %s not yet %s, writing it again", self.config_entry.title, register, value)
        if lost is not None:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="write_failed",
                translation_placeholders={**placeholders, "error": str(lost)},
            ) from lost
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="not_confirmed",
            translation_placeholders=placeholders,
        )
