"""Setup, sensors, optional components, fault code, climate, commands, diagnostics, bus."""
from __future__ import annotations

import asyncio

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.components.diagnostics import (
    get_diagnostics_for_config_entry,
)

from custom_components.clivet_ckn_xhe2i.bus import BusError, BusResponseError, ModbusBus
from custom_components.clivet_ckn_xhe2i.const import DOMAIN
from custom_components.clivet_ckn_xhe2i.modbus_line import REGISTRY_KEY
from custom_components.clivet_ckn_xhe2i.protocol import Value, fault_code, mode_name

from .conftest import FakeModbus, make_entry

CLIMATE = "climate.clivet"


async def _call(hass: HomeAssistant, domain: str, service: str, entity_id: str, **data: object) -> None:
    await hass.services.async_call(domain, service, {"entity_id": entity_id, **data}, blocking=True)


def test_protocol() -> None:
    assert fault_code(0) is None
    assert fault_code(0x01) == "A0"
    assert fault_code(0x3F) == "E2"
    assert fault_code(0x4F) == "EP"
    assert fault_code(0x65) == "H0"
    assert fault_code(0xB6) == "P1"
    assert fault_code(0x1234) == "CB"  # only the low byte counts
    assert fault_code(0xFF) == "UE"
    assert mode_name(8) == "off" and mode_name(0) == "standby" and mode_name(7) is None and mode_name(None) is None
    temperature = Value("t", 1, signed=True, minimum=-25, maximum=70)
    assert temperature.read({1: 0xFFF6}) == -10
    assert temperature.read({1: 0x8000}) is None
    assert temperature.read({}) is None
    # "Not installed" codes seen in the field, whatever the range.
    assert Value("x", 1).read({1: 29999}) is None and Value("x", 1).read({1: 0x8000}) is None


async def test_setup_and_sensors(hass: HomeAssistant, modbus: FakeModbus) -> None:
    entry = make_entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get("sensor.clivet_temperature_t1").state == "26"
    assert hass.states.get("sensor.clivet_temperature_t2b").state == "-25"
    assert hass.states.get("sensor.clivet_operating_mode").state == "cooling"
    assert hass.states.get("sensor.clivet_fault_code").state == "OK"
    assert hass.states.get("sensor.clivet_compressor_a_current").state == "6"
    # Absent probes and components report out-of-range values: no sensor.
    for missing in ("temperature_tw", "temperature_tf1", "temperature_tc", "co2", "return_humidity",
                    "pressure_pfin", "airflow", "compressor_b_current", "humidifier_output"):
        assert hass.states.get(f"sensor.clivet_{missing}") is None, missing
    registry = er.async_get(hass)
    assert registry.async_get("sensor.clivet_exv_steps").entity_category is EntityCategory.DIAGNOSTIC
    assert hass.states.get("binary_sensor.clivet_unit_running").state == "on"
    assert hass.states.get("binary_sensor.clivet_eco_active").state == "on"
    assert hass.states.get("binary_sensor.clivet_defrost").state == "off"
    assert registry.async_get("binary_sensor.clivet_compressor_2").disabled_by is er.RegistryEntryDisabler.INTEGRATION
    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, entry.entry_id), entry.entry_id)
    assert device.model == "CKN-XHE2i 10.1" and device.manufacturer == "Clivet"
    # Read-only: no command entities.
    assert not hass.states.async_all("switch") and not hass.states.async_all("number")
    assert [c for c in modbus.calls if c[0] == "read"][:2] == [("read", 0, 7), ("read", 200, 37)]


async def test_optional_component_appears_and_goes(hass: HomeAssistant, modbus: FakeModbus) -> None:
    entry = make_entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    modbus.memory[232] = 640  # a CO2 probe starts answering
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get("sensor.clivet_co2").state == "640"
    modbus.memory[232] = 0xFFFF
    await entry.runtime_data.async_refresh()
    assert hass.states.get("sensor.clivet_co2").state == "unavailable"


async def test_climate_read_only(hass: HomeAssistant, modbus: FakeModbus) -> None:
    entry = make_entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    state = hass.states.get(CLIMATE)
    assert state.state == "cool"
    assert state.attributes["temperature"] == 24 and state.attributes["current_temperature"] == 26
    assert state.attributes["hvac_action"] == "cooling" and state.attributes["mode_setting"] == "cooling"
    assert "current_humidity" not in state.attributes or state.attributes["current_humidity"] is None
    with pytest.raises(ServiceValidationError) as err:
        await _call(hass, "climate", "set_temperature", CLIMATE, temperature=22)
    assert err.value.translation_key == "writes_disabled"
    assert not [c for c in modbus.calls if c[0] == "write"]


@pytest.mark.parametrize(
    ("bits", "mode", "action"),
    [
        (0, 1, "off"),
        (0b10_0001, 2, "defrosting"),
        (0b1001, 2, "heating"),
        (0b100_0001, 1, "fan"),
        (0b1, 0, "idle"),
    ],
)
async def test_hvac_action(hass: HomeAssistant, modbus: FakeModbus, bits: int, mode: int, action: str) -> None:
    modbus.memory[204], modbus.memory[203] = bits, mode
    entry = make_entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    assert hass.states.get(CLIMATE).attributes["hvac_action"] == action


async def test_standby_and_unknown_mode(hass: HomeAssistant, modbus: FakeModbus) -> None:
    modbus.memory[0] = 0
    entry = make_entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    state = hass.states.get(CLIMATE)
    assert state.state == "off" and state.attributes["mode_setting"] == "standby"
    modbus.memory[0], modbus.memory[204] = 5, 0xFFFF
    modbus.memory[1] = 99
    await entry.runtime_data.async_refresh()
    state = hass.states.get(CLIMATE)
    assert state.state == "unknown" and state.attributes["temperature"] is None


async def test_commands(hass: HomeAssistant, modbus: FakeModbus) -> None:
    modbus.memory[230] = 48  # return humidity present
    entry = make_entry(hass, write_enabled=True)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(CLIMATE).attributes["current_humidity"] == 48
    await _call(hass, "climate", "set_hvac_mode", CLIMATE, hvac_mode="heat")
    await _call(hass, "climate", "set_temperature", CLIMATE, temperature=21)
    assert modbus.memory[0] == 2 and modbus.memory[1] == 21
    assert hass.states.get(CLIMATE).state == "heat"
    await _call(hass, "climate", "set_hvac_mode", CLIMATE, hvac_mode="off")
    assert modbus.memory[0] == 8
    # ECO as a preset of the climate entity, on the same register as the ECO switch.
    assert hass.states.get(CLIMATE).attributes["preset_modes"] == ["none", "eco"]
    await _call(hass, "climate", "set_preset_mode", CLIMATE, preset_mode="eco")
    assert modbus.memory[5] == 1 and hass.states.get(CLIMATE).attributes["preset_mode"] == "eco"
    await _call(hass, "climate", "set_preset_mode", CLIMATE, preset_mode="none")
    assert modbus.memory[5] == 0 and hass.states.get(CLIMATE).attributes["preset_mode"] == "none"
    modbus.memory[5] = 7  # unexpected value: no preset shown
    await entry.runtime_data.async_refresh()
    assert hass.states.get(CLIMATE).attributes["preset_mode"] is None
    with pytest.raises(ServiceValidationError):
        await _call(hass, "climate", "set_temperature", CLIMATE, temperature=30)

    await _call(hass, "switch", "turn_off", "switch.clivet_eco_mode")
    await _call(hass, "switch", "turn_on", "switch.clivet_auto_temperature")
    assert modbus.memory[5] == 0 and modbus.memory[4] == 1
    assert hass.states.get("switch.clivet_eco_mode").state == "off"

    registry = er.async_get(hass)
    number = registry.async_get("number.clivet_humidity_setpoint")
    assert number.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    registry.async_update_entity(number.entity_id, disabled_by=None)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("number.clivet_humidity_setpoint").state == "50"
    await _call(hass, "number", "set_value", "number.clivet_humidity_setpoint", value=55)
    assert modbus.memory[2] == 55


async def test_command_errors(hass: HomeAssistant, modbus: FakeModbus) -> None:
    entry = make_entry(hass, write_enabled=True)
    await hass.config_entries.async_setup(entry.entry_id)
    modbus.refuse_writes = True
    with pytest.raises(HomeAssistantError) as err:
        await _call(hass, "switch", "turn_on", "switch.clivet_auto_temperature")
    assert err.value.translation_key == "write_refused"
    modbus.refuse_writes = False
    modbus.ignore_writes = True
    with pytest.raises(HomeAssistantError) as err:
        await _call(hass, "switch", "turn_on", "switch.clivet_auto_temperature")
    assert err.value.translation_key == "not_confirmed"
    modbus.ignore_writes = False
    modbus.mode = "raise"
    with pytest.raises(HomeAssistantError) as err:
        await _call(hass, "switch", "turn_on", "switch.clivet_auto_temperature")
    assert err.value.translation_key == "write_failed"
    modbus.mode = "ok"
    modbus.memory[4] = 7  # neither on nor off
    await entry.runtime_data.async_refresh()
    assert hass.states.get("switch.clivet_auto_temperature").state == "unknown"


async def test_fault_code_and_issue(hass: HomeAssistant, modbus: FakeModbus) -> None:
    entry = make_entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    issues = ir.async_get(hass)
    modbus.memory[215], modbus.memory[204] = 0x3F, 0b10_0000_0001
    await entry.runtime_data.async_refresh()
    state = hass.states.get("sensor.clivet_fault_code")
    assert state.state == "E2" and state.attributes["description"].startswith("Communication error")
    assert hass.states.get("binary_sensor.clivet_fault").state == "on"
    issue = issues.async_get_issue(DOMAIN, f"unit_fault_{entry.entry_id}")
    assert issue is not None and issue.translation_placeholders["code"] == "E2"
    modbus.memory[215] = 0xA0  # a code without a description in the manual
    await entry.runtime_data.async_refresh()
    assert issues.async_get_issue(DOMAIN, f"unit_fault_{entry.entry_id}").translation_placeholders["description"] == "-"
    modbus.memory[215] = 0
    await entry.runtime_data.async_refresh()
    assert issues.async_get_issue(DOMAIN, f"unit_fault_{entry.entry_id}") is None


async def test_setup_retry_and_link_issues(hass: HomeAssistant, modbus: FakeModbus) -> None:
    modbus.mode = "down"
    entry = make_entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert not hass.data[REGISTRY_KEY]
    modbus.mode = "ok"
    await hass.config_entries.async_reload(entry.entry_id)
    coordinator = entry.runtime_data
    issues = ir.async_get(hass)
    modbus.mode = "raise"
    for _ in range(5):
        await coordinator.async_refresh()
    assert issues.async_get_issue(DOMAIN, f"not_responding_{entry.entry_id}") is not None
    assert hass.states.get(CLIMATE).state == "unavailable"
    modbus.mode = "refuse"
    await coordinator.async_refresh()
    assert issues.async_get_issue(DOMAIN, f"read_refused_{entry.entry_id}") is not None
    modbus.mode = "ok"
    await coordinator.async_refresh()
    assert issues.async_get_issue(DOMAIN, f"read_refused_{entry.entry_id}") is None


async def test_a_lost_reading_keeps_the_last_values(hass: HomeAssistant, modbus: FakeModbus) -> None:
    entry = make_entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    coordinator = entry.runtime_data
    before = hass.states.get(CLIMATE).state
    modbus.mode = "raise"
    for _ in range(2):
        await coordinator.async_refresh()
        assert hass.states.get(CLIMATE).state == before
    modbus.mode = "ok"
    await coordinator.async_refresh()
    assert coordinator.failures == 0
    modbus.mode = "raise"
    for _ in range(3):
        await coordinator.async_refresh()
    assert hass.states.get(CLIMATE).state == "unavailable"


async def test_diagnostics_and_unload(hass: HomeAssistant, hass_client, modbus: FakeModbus) -> None:
    entry = make_entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    diag = await get_diagnostics_for_config_entry(hass, hass_client, entry)
    assert diag["entry"]["host"] == "**REDACTED**" and diag["size"] == "10.1"
    assert diag["registers"]["226"] == {"raw": 0xFFE7, "signed": -25, "hex": "0xFFE7"}
    assert len(diag["registers"]) == 7 + 37
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert not hass.data[REGISTRY_KEY] and modbus.closed
    await hass.config_entries.async_remove(entry.entry_id)


async def test_bus(modbus: FakeModbus) -> None:
    bus = ModbusBus.standalone({"transport": "rtu_tcp", "host": "h", "port": 4196})
    assert await bus.read_registers(1, 0, 2) == [1, 24]
    for mode, error in (("raise", BusError), ("none", BusError), ("down", BusError),
                        ("refuse", BusResponseError), ("short", BusResponseError)):
        modbus.mode = mode
        with pytest.raises(error):
            await bus.read_registers(1, 0, 2)
    bus.close()


async def test_cancelled_request_discards_client(modbus: FakeModbus) -> None:
    started = asyncio.Event()

    async def hang(*args: object, **kwargs: object) -> None:
        started.set()
        await asyncio.Event().wait()

    modbus.read_holding_registers = hang  # type: ignore[method-assign]
    bus = ModbusBus.standalone({"transport": "tcp", "host": "h", "port": 502})
    task = asyncio.create_task(bus.read_registers(1, 0, 2))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert bus.line.client is None


async def test_line_is_shared_across_integrations(hass: HomeAssistant) -> None:
    from unittest.mock import patch

    from custom_components.clivet_ckn_xhe2i import bus as bus_module
    from custom_components.clivet_ckn_xhe2i.modbus_line import ModbusLine, acquire_line, line_key, release_line

    data = {"transport": "serial", "serial_port": "/dev/ttyUSB0"}
    first = acquire_line(hass, "modbus_energy_meter", data, lambda: None)
    second = acquire_line(hass, DOMAIN, data, lambda: None)
    assert first is second and first.refs == 2
    release_line(hass, "modbus_energy_meter", data)
    release_line(hass, DOMAIN, data)
    release_line(hass, DOMAIN, data)
    assert not hass.data[REGISTRY_KEY]
    assert line_key({"transport": "tcp", "host": "H", "port": 5}) == ("tcp", "h", 5)

    class Broken:
        def close(self) -> None:
            raise OSError("boom")

    line = ModbusLine(Broken())
    assert line.get_client() is not None
    line.discard()
    ModbusLine(lambda: None).discard()
    with patch.object(bus_module, "AsyncModbusSerialClient") as serial:
        bus_module._make_client({"transport": "serial", "serial_port": "/dev/ttyUSB0", "baudrate": 9600})
    assert serial.call_args.kwargs["parity"] == "N"
    with patch.object(bus_module, "AsyncModbusTcpClient") as tcp:
        bus_module._make_client({"transport": "rtu_tcp", "host": "h", "port": 1})
    assert "framer" in tcp.call_args.kwargs


async def test_long_reads_refused(hass: HomeAssistant, hass_client, modbus: FakeModbus, caplog: pytest.LogCaptureFixture) -> None:
    modbus.max_count = 10
    entry = make_entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get("sensor.clivet_temperature_t1").state == "26"
    assert "in smaller groups" in caplog.text
    reader = entry.runtime_data.reader
    assert reader.split_blocks == {200} and not reader.refused  # 7 registers fit in 10
    modbus.calls.clear()
    await entry.runtime_data.async_refresh()
    reads = [c for c in modbus.calls if c[0] == "read"]
    assert all(count <= 8 for _, _, count in reads) and len(reads) == 1 + 5  # 7 and 37 registers in groups of 8
    diag = await get_diagnostics_for_config_entry(hass, hass_client, entry)
    assert diag["split_blocks"] == [200] and diag["refused_registers"] == []


async def test_single_registers_refused(hass: HomeAssistant, modbus: FakeModbus) -> None:
    modbus.bad_addresses = {236, 217}
    entry = make_entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    reader = entry.runtime_data.reader
    assert reader.refused == {217, 236}
    assert hass.states.get("sensor.clivet_temperature_t1") is None  # refused: never created
    assert hass.states.get("sensor.clivet_temperature_t2").state == "12"
    assert hass.states.get(CLIMATE).attributes["current_temperature"] is None
    modbus.calls.clear()
    await entry.runtime_data.async_refresh()
    reads = [c for c in modbus.calls if c[0] == "read"]
    assert not any(address in (217, 236) for _, address, _ in reads)


async def test_everything_refused(hass: HomeAssistant, modbus: FakeModbus) -> None:
    modbus.bad_addresses = set(range(0, 7)) | set(range(200, 237))
    entry = make_entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_refusals_are_relearned(hass: HomeAssistant, modbus: FakeModbus) -> None:
    from custom_components.clivet_ckn_xhe2i import coordinator as coordinator_module

    modbus.bad_addresses = {236}
    entry = make_entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    reader = entry.runtime_data.reader
    assert reader.refused == {236}
    modbus.bad_addresses = set()
    reader._readings = coordinator_module.RELEARN_EVERY - 1
    await entry.runtime_data.async_refresh()
    assert not reader.refused and not reader.split_blocks


async def test_unit_silent_for_unimplemented_registers(hass: HomeAssistant, hass_client, modbus: FakeModbus) -> None:
    """Like the field unit: whole status block refused, no reply at all from 216 on."""
    modbus.max_count = 8
    modbus.silent_addresses = set(range(216, 237))
    entry = make_entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.LOADED
    reader = entry.runtime_data.reader
    assert reader.silent == set(range(216, 237)) and not reader.refused
    assert hass.states.get("sensor.clivet_operating_mode").state == "cooling"
    assert hass.states.get("sensor.clivet_compressor_a_current").state == "6"
    assert hass.states.get("sensor.clivet_temperature_t1") is None
    # Learned once: the next reading only asks for what the unit gives.
    modbus.calls.clear()
    await entry.runtime_data.async_refresh()
    reads = [c for c in modbus.calls if c[0] == "read"]
    assert not any(set(range(a, a + n)) & set(range(216, 237)) for _, a, n in reads)
    # Kept even when refusals are relearned.
    from custom_components.clivet_ckn_xhe2i import coordinator as coordinator_module

    reader._readings = coordinator_module.RELEARN_EVERY - 1
    await entry.runtime_data.async_refresh()
    assert reader.silent == set(range(216, 237))
    diag = await get_diagnostics_for_config_entry(hass, hass_client, entry)
    assert diag["silent_registers"] == list(range(216, 237))


async def test_offline_unit_is_not_learned(hass: HomeAssistant, modbus: FakeModbus) -> None:
    modbus.silent_addresses = set(range(0, 237))
    entry = make_entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY


def test_apply_timeout() -> None:
    from custom_components.clivet_ckn_xhe2i.modbus_line import apply_timeout

    class Params:
        timeout_connect = 1.0

    class Ctx:
        comm_params = Params()

    class Client:
        ctx = Ctx()

    client = Client()
    apply_timeout(client, 3.0)
    assert client.ctx.comm_params.timeout_connect == 3.0
    apply_timeout(object(), 3.0)  # clients without those attributes are left alone


async def test_a_missed_reply_is_read_again(hass: HomeAssistant, modbus: FakeModbus) -> None:
    """A gateway busy with other devices misses a reply now and then: not unavailable."""
    entry = make_entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    modbus.missed_replies = 1
    await entry.runtime_data.async_refresh()
    assert entry.runtime_data.last_update_success
    assert hass.states.get(CLIMATE).state == "off" or hass.states.get(CLIMATE).state == "cool"
    modbus.missed_replies = 3  # three times in a row: the reading fails, the last values stay
    await entry.runtime_data.async_refresh()
    assert entry.runtime_data.failures == 1 and entry.runtime_data.last_update_success


async def test_write_applied_late_or_without_reply(hass: HomeAssistant, modbus: FakeModbus) -> None:
    """As in the field: the command works, but the unit is slow to show it or its reply is lost."""
    entry = make_entry(hass, write_enabled=True)
    await hass.config_entries.async_setup(entry.entry_id)
    modbus.write_lag_reads = 2
    await _call(hass, "climate", "set_temperature", CLIMATE, temperature=22)
    assert hass.states.get(CLIMATE).attributes["temperature"] == 22
    modbus.write_lag_reads = 0
    modbus.lose_write_reply = True
    await _call(hass, "climate", "set_hvac_mode", CLIMATE, hvac_mode="heat")
    assert hass.states.get(CLIMATE).state == "heat"
    assert len([c for c in modbus.calls if c == ("write", 0, 2)]) == 1  # applied: not sent again


async def test_failed_write_shows_the_real_state(hass: HomeAssistant, modbus: FakeModbus) -> None:
    entry = make_entry(hass, write_enabled=True)
    await hass.config_entries.async_setup(entry.entry_id)
    modbus.ignore_writes = True
    modbus.lose_write_reply = True
    with pytest.raises(HomeAssistantError) as err:
        await _call(hass, "climate", "set_temperature", CLIMATE, temperature=22)
    assert err.value.translation_key == "write_failed"  # no reply and not applied
    await hass.async_block_till_done()
    assert hass.states.get(CLIMATE).attributes["temperature"] == 24  # re-read, unchanged


async def test_learned_registers_survive_a_restart(hass: HomeAssistant, modbus: FakeModbus, hass_storage: dict) -> None:
    """Relearning silent registers costs a timeout each: at the next start they are skipped at once."""
    from pytest_homeassistant_custom_component.common import async_fire_time_changed
    from homeassistant.util import dt as dt_util
    from datetime import timedelta

    modbus.max_count = 8
    modbus.silent_addresses = {216}
    entry = make_entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=10))  # delayed save
    await hass.async_block_till_done()
    key = f"{DOMAIN}_registers_{entry.entry_id}"
    assert hass_storage[key]["data"]["learned"] == {"split_blocks": [200], "silent": [216], "refused": []}

    await hass.config_entries.async_unload(entry.entry_id)
    modbus.calls.clear()
    await hass.config_entries.async_setup(entry.entry_id)
    reads = [c for c in modbus.calls if c[0] == "read"]
    assert ("read", 200, 37) not in reads  # the block is not tried whole again
    assert not any(a <= 216 < a + n for _, a, n in reads)  # nor the silent register
    assert entry.runtime_data.reader.silent == {216}

    # Learned for another address: ignored.
    await hass.config_entries.async_unload(entry.entry_id)
    hass_storage[key]["data"]["unit"] = "tcp:192.0.2.1:502:99"
    modbus.silent_addresses = set()
    await hass.config_entries.async_setup(entry.entry_id)
    assert not entry.runtime_data.reader.silent

    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert key not in hass_storage


async def test_lost_write_is_sent_again(hass: HomeAssistant, modbus: FakeModbus) -> None:
    """On a lossy line a write may never reach the unit: it is sent again until the value shows."""
    entry = make_entry(hass, write_enabled=True)
    await hass.config_entries.async_setup(entry.entry_id)
    original = modbus.write_register
    lost = {"left": 2}

    async def lossy(address: int, *, value: int, device_id: int) -> object:
        if lost["left"]:
            lost["left"] -= 1
            modbus.calls.append(("write", address, value))
            return None  # lost on the way: not applied, no reply
        return await original(address, value=value, device_id=device_id)

    modbus.write_register = lossy  # type: ignore[method-assign]
    await _call(hass, "switch", "turn_off", "switch.clivet_eco_mode")
    assert modbus.memory[5] == 0
    assert len([c for c in modbus.calls if c == ("write", 5, 0)]) == 3


async def test_discharge_above_70_tc_disabled_fan_percent(hass: HomeAssistant, modbus: FakeModbus) -> None:
    modbus.memory[222], modbus.memory[218], modbus.memory[210] = 82, 0, 75
    entry = make_entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.clivet_temperature_tp1").state == "82"  # beyond the 70 °C of the manual
    registry = er.async_get(hass)
    assert registry.async_get("sensor.clivet_temperature_tc").disabled_by is er.RegistryEntryDisabler.INTEGRATION
    fan = hass.states.get("sensor.clivet_outdoor_fan_speed")
    assert fan.state == "75" and fan.attributes["unit_of_measurement"] == "%"
