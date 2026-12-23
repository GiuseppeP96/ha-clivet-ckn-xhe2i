"""Fixtures: a fake Modbus client and a fake MQTT broker, against a real Home Assistant core."""
from __future__ import annotations

import asyncio
from collections.abc import Generator
import pathlib
import sys
from typing import Any
from unittest.mock import patch

import aiomqtt
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from custom_components.clivet_ckn_xhe2i import cloud_mqtt  # noqa: E402
from custom_components.clivet_ckn_xhe2i.const import DOMAIN  # noqa: E402

pytest_plugins = "pytest_homeassistant_custom_component"

TCP = {"host": "192.0.2.1", "port": 502}
DATA = {"name": "Clivet", "slave": 3, "transport": "tcp", "write_enabled": False, **TCP}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: Any) -> Generator[None]:
    yield


class Response:
    def __init__(self, registers: list[int] | None = None, error: bool = False) -> None:
        self.registers = registers or []
        self._error = error

    def isError(self) -> bool:
        return self._error


def default_registers() -> dict[int, int]:
    """A unit in cooling, compressor 1 and indoor fan running, without optional components."""
    regs = {i: 0 for i in range(0, 7)} | {i: 0 for i in range(200, 237)}
    regs.update({
        0: 1, 1: 24, 2: 50, 3: 1800, 4: 0, 5: 1, 6: 800,
        200: 1, 202: 11, 203: 1, 204: 0b1_0100_0011,  # running, compressor 1, indoor fan, ECO
        205: 6, 207: 58, 209: 240, 210: 650, 211: 60, 214: 35,
        217: 26, 219: 12, 220: 38, 221: 31, 222: 65, 227: 0x8000,  # T1 26, T2 12, T3 38, T4 31, TP1 65
        224: 0x8000, 225: 0x8000, 226: 0xFFE7,  # TF absent, T2B -25
        230: 29999, 231: 29999, 232: 0x8000, 228: 0x8000, 229: 0x8000,  # as on the field unit
        212: 0xFFFF, 216: 0xFFFF, 206: 0xFFFF, 208: 0xFFFF,
        213: 0xFFFF, 234: 0xFFFF, 235: 0xFFFF, 218: 0x8000, 223: 0x8000,
    })
    return regs


class FakeModbus:
    """Holding registers of a CKN-XHE2i; `mode` selects a failure."""

    def __init__(self) -> None:
        self.memory = default_registers()
        self.mode = "ok"  # ok | refuse | down | raise | none | short
        self.refuse_writes = False
        self.ignore_writes = False
        self.max_count: int | None = None  # longer reads are refused
        self.bad_addresses: set[int] = set()  # reads touching them are refused
        self.silent_addresses: set[int] = set()  # reads touching them get no reply
        self.missed_replies = 0  # the next reads get no reply, then the unit answers again
        self.lose_write_reply = False  # a write is applied but its reply never arrives
        self.write_lag_reads = 0  # a written value shows only after this many reads
        self._pending: tuple[int, int, int] | None = None
        self._connected = False
        self.calls: list[tuple[str, int, int]] = []
        self.closed = 0

    @property
    def connected(self) -> bool:
        return self._connected and self.mode != "down"

    async def connect(self) -> bool:
        if self.mode == "down":
            return False
        self._connected = True
        return True

    def close(self) -> None:
        self._connected = False
        self.closed += 1

    def _fail(self) -> Response | None:
        if self.mode == "raise":
            raise OSError("line broken")
        if self.mode == "none":
            return None
        return Response(error=True)

    async def read_holding_registers(self, address: int, *, count: int, device_id: int) -> Response | None:
        self.calls.append(("read", address, count))
        if self.mode not in ("ok", "short"):
            return self._fail()
        if self.silent_addresses & set(range(address, address + count)):
            return None
        if self.missed_replies:
            self.missed_replies -= 1
            return None
        if (self.max_count is not None and count > self.max_count) or (
            self.bad_addresses & set(range(address, address + count))
        ):
            return Response(error=True)
        if self._pending is not None:
            target, value, left = self._pending
            if left <= 0:
                self.memory[target] = value
                self._pending = None
            else:
                self._pending = (target, value, left - 1)
        words = [self.memory.get(address + i, 0) for i in range(count)]
        return Response(words[:-1] if self.mode == "short" else words)

    async def write_register(self, address: int, *, value: int, device_id: int) -> Response | None:
        self.calls.append(("write", address, value))
        if self.mode != "ok":
            return self._fail()
        if self.refuse_writes:
            return Response(error=True)
        if not self.ignore_writes:
            if self.write_lag_reads:
                self._pending = (address, value, self.write_lag_reads)
            else:
                self.memory[address] = value
        if self.lose_write_reply:
            return None
        return Response([value])


@pytest.fixture
def modbus() -> Generator[FakeModbus]:
    fake = FakeModbus()
    with (
        patch("custom_components.clivet_ckn_xhe2i.bus.RETRY_DELAY", 0),
        patch("custom_components.clivet_ckn_xhe2i.coordinator.CONFIRM_DELAYS", (0, 0, 0, 0)),
        patch("custom_components.clivet_ckn_xhe2i.bus.AsyncModbusTcpClient", return_value=fake),
        patch("custom_components.clivet_ckn_xhe2i.bus.AsyncModbusSerialClient", return_value=fake),
    ):
        yield fake


class FakeTopic:
    def __init__(self, value: str) -> None:
        self.value = value


class FakeMessage:
    def __init__(self, topic: str, payload: Any, retain: bool) -> None:
        self.topic = FakeTopic(topic)
        self.payload = payload
        self.retain = retain


class Broker:
    """Shared state of the fake broker."""

    def __init__(self) -> None:
        self.retained: dict[str, Any] = {}
        self.published: list[tuple[str, Any, bool]] = []
        self.subscriptions: list[str] = []
        self.clients: list[FakeMqttClient] = []
        self.refuse = False
        self.down = False
        self.fail_publishes = 0  # acknowledgements that do not arrive in time

    @property
    def last(self) -> FakeMqttClient:
        return self.clients[-1]

    def config(self, topic_part: str) -> list[str]:
        return [t for t in self.retained if t.endswith("/config") and topic_part in t]

    async def send(self, topic: str, payload: Any, retain: bool = False) -> None:
        await self.last.incoming.put(FakeMessage(topic, payload, retain))


class FakeMqttClient:
    broker: Broker

    def __init__(self, hostname: str, port: int, **kwargs: Any) -> None:
        self.hostname, self.port, self.kwargs = hostname, port, kwargs
        self.incoming: asyncio.Queue[FakeMessage | None] = asyncio.Queue()
        self.open = False
        self.broker.clients.append(self)

    async def __aenter__(self) -> FakeMqttClient:
        if self.broker.refuse:
            raise aiomqtt.MqttCodeError(5, "not authorized")
        if self.broker.down:
            raise aiomqtt.MqttError("connection refused")
        self.open = True
        return self

    async def __aexit__(self, *args: Any) -> None:
        self.open = False

    async def publish(self, topic: str, payload: Any = None, qos: int = 0, retain: bool = False,
                      timeout: float | None = None) -> None:
        if not self.open:
            raise aiomqtt.MqttError("not connected")
        if self.broker.fail_publishes:
            self.broker.fail_publishes -= 1
            raise aiomqtt.MqttError("Operation timed out")
        self.broker.published.append((topic, payload, retain))
        if retain:
            if payload in (b"", ""):
                self.broker.retained.pop(topic, None)
            else:
                self.broker.retained[topic] = payload

    async def subscribe(self, topic: str, qos: int = 0) -> None:
        self.broker.subscriptions.append(topic)

    def drop(self) -> None:
        """Simulate a lost connection."""
        self.incoming.put_nowait(None)

    @property
    def messages(self) -> FakeMqttClient:
        return self

    def __aiter__(self) -> FakeMqttClient:
        return self

    async def __anext__(self) -> FakeMessage:
        message = await self.incoming.get()
        if message is None:
            raise aiomqtt.MqttError("connection lost")
        return message


@pytest.fixture
def broker() -> Generator[Broker]:
    state = Broker()
    client = type("BoundFakeMqttClient", (FakeMqttClient,), {"broker": state})
    with (
        patch.object(cloud_mqtt.aiomqtt, "Client", client),
        patch.object(cloud_mqtt, "RECONNECT_DELAY", (0.01, 0.02)),
    ):
        yield state


MQTT_OPTIONS = {"mqtt_enabled": True, "mqtt_host": "broker.example"}


def make_entry(hass: Any, options: dict[str, Any] | None = None, **data: Any) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN, title=data.get("name", "Clivet"), unique_id=f"tcp:192.0.2.1:502:{data.get('slave', 3)}",
        data={**DATA, **data}, options=options or {},
    )
    entry.add_to_hass(hass)
    return entry


async def settle(hass: Any) -> None:
    """Let the MQTT background tasks run."""
    for _ in range(5):
        await asyncio.sleep(0)
        await hass.async_block_till_done()
