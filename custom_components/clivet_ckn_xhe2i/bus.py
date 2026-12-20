"""Unit access on a Modbus line shared with every other device on the same port."""
from __future__ import annotations

import asyncio
from collections.abc import Mapping
import logging
from typing import Any

from pymodbus.client import AsyncModbusSerialClient, AsyncModbusTcpClient
from pymodbus.framer import FramerType

from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant

from .const import (
    CONF_BAUDRATE,
    CONF_PARITY,
    CONF_SERIAL_PORT,
    CONF_TRANSPORT,
    DOMAIN,
    TRANSPORT_RTU_TCP,
    TRANSPORT_SERIAL,
)
from .modbus_line import ModbusLine, acquire_line, apply_timeout, release_line

_LOGGER = logging.getLogger(__name__)

# Idle time between two requests on the line.
_MIN_GAP = 0.02
# Seconds to wait for the unit: through a TCP gateway shared with other devices
# it may answer late. Applied to every request, also on a line opened by another
# integration with a shorter timeout.
TIMEOUT = 3.0
# Attempts for a read that gets no reply, and the pause between them. Writes are
# repeated by the coordinator, which first checks whether they were applied.
READ_ATTEMPTS = 3
RETRY_DELAY = 0.5


class BusError(Exception):
    """Communication failure: no connection or no answer."""


class BusResponseError(BusError):
    """The unit answered with a Modbus exception (wrong address, value refused, BMS not enabled)."""


def _make_client(data: Mapping[str, Any]) -> AsyncModbusSerialClient | AsyncModbusTcpClient:
    """Retries are disabled: a write is never repeated without the user knowing.

    The timeout is 3 s: through a TCP gateway the unit may answer late.
    """
    if data[CONF_TRANSPORT] == TRANSPORT_SERIAL:
        return AsyncModbusSerialClient(
            port=data[CONF_SERIAL_PORT], baudrate=data[CONF_BAUDRATE],
            bytesize=8, parity=data.get(CONF_PARITY, "N"), stopbits=1, timeout=TIMEOUT, retries=0,
        )
    kwargs: dict[str, Any] = {
        "host": data[CONF_HOST], "port": data[CONF_PORT], "timeout": TIMEOUT, "retries": 0,
    }
    if data[CONF_TRANSPORT] == TRANSPORT_RTU_TCP:
        kwargs["framer"] = FramerType.RTU
    return AsyncModbusTcpClient(**kwargs)


class ModbusBus:
    """Requests to one unit; the shared line serializes them with other devices."""

    def __init__(self, line: ModbusLine) -> None:
        self.line = line

    @classmethod
    def standalone(cls, data: Mapping[str, Any]) -> ModbusBus:
        """A bus that is not shared, for the connection test of the config flow."""
        return cls(ModbusLine(lambda: _make_client(data)))

    async def _call(self, method: str, slave: int, address: int, **kwargs: Any) -> Any:
        loop = asyncio.get_running_loop()
        line = self.line
        async with line.lock:
            try:
                if line.last_end is not None:
                    delay = _MIN_GAP - (loop.time() - line.last_end)
                    if delay > 0:
                        await asyncio.sleep(delay)
                client = line.get_client()
                apply_timeout(client, TIMEOUT)
                if not client.connected and not await client.connect():
                    raise BusError("Could not connect")
                response = await getattr(client, method)(address, device_id=slave, **kwargs)
                if response is None:
                    raise BusError("no response")
            except asyncio.CancelledError:
                line.discard()
                raise
            except Exception as err:
                line.discard()
                raise BusError(f"{method} {address}: {err}") from err
            finally:
                line.last_end = loop.time()
        if response.isError():
            raise BusResponseError(f"{method} {address}: {response}")
        return response

    async def read_registers(self, slave: int, address: int, count: int) -> list[int]:
        """Read `count` holding registers with FC03; a read without reply is tried again."""
        for attempt in range(READ_ATTEMPTS):
            try:
                response = await self._call("read_holding_registers", slave, address, count=count)
                break
            except BusResponseError:
                raise
            except BusError:
                if attempt == READ_ATTEMPTS - 1:
                    raise
                await asyncio.sleep(RETRY_DELAY)
        registers: list[int] = list(response.registers)
        if len(registers) < count:
            raise BusResponseError(f"read {address}: short response")
        return registers[:count]

    async def write_register(self, slave: int, address: int, value: int) -> None:
        """Write one holding register with FC06."""
        await self._call("write_register", slave, address, value=value)

    def close(self) -> None:
        self.line.discard()


def acquire_bus(hass: HomeAssistant, data: Mapping[str, Any]) -> ModbusBus:
    return ModbusBus(acquire_line(hass, DOMAIN, data, lambda: _make_client(data)))


def release_bus(hass: HomeAssistant, data: Mapping[str, Any]) -> None:
    release_line(hass, DOMAIN, data)
