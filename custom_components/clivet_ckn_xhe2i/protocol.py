"""Clivet CKN-XHE2i BMS registers (installation manual M06K40A18-00, Modbus section).

Every value is described once here: address, encoding, scale, unit and the range
the manual documents. A value outside its range is reported as "not available":
that is how an absent optional probe is recognised.

The manual does not state the scales. They are whole units (scale 1), confirmed
on a size 14.2 unit (setpoint 19 = 19 °C, temperatures, setpoints); the
diagnostics download contains every raw register to check other units.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum

# Values the unit returns for a probe or component that is not installed
# (seen in the field: 29999 for Tw and humidity, 0x8000 for pressures and CO2).
NOT_AVAILABLE = frozenset({29999, 0x8000})

# Two blocks, read with one FC03 request each.
CONTROL_ADDRESS, CONTROL_COUNT = 0, 7
STATUS_ADDRESS, STATUS_COUNT = 200, 37


class Mode(IntEnum):
    """Register 0 (setting) and 203 (current operation)."""

    STANDBY = 0
    COOLING = 1
    HEATING = 2
    OFF = 8


MODE_NAMES = {Mode.OFF: "off", Mode.STANDBY: "standby", Mode.COOLING: "cooling", Mode.HEATING: "heating"}

# Writable registers (FC06).
REG_MODE = 0
REG_SETPOINT = 1
REG_HUMIDITY_SETPOINT = 2
REG_AIRFLOW_SETPOINT = 3
REG_AUTO_TEMPERATURE = 4
REG_ECO = 5
REG_AIR_QUALITY_SETPOINT = 6

REG_OPERATION_MODE = 203
REG_STATUS_BITS = 204
REG_FAULT = 215
REG_SIZE = 202

SETPOINT_RANGE = (16.0, 28.0)

SIZES = {7: "7.1", 11: "10.1", 18: "14.2"}


@dataclass(frozen=True)
class Value:
    """A numeric register shown as a sensor."""

    key: str
    address: int
    signed: bool = False
    scale: float = 1.0
    minimum: float | None = None
    maximum: float | None = None

    def read(self, registers: dict[int, int]) -> float | None:
        raw = registers.get(self.address)
        if raw is None or raw in NOT_AVAILABLE:
            return None
        if self.signed and raw >= 0x8000:
            raw -= 0x10000
        value: float = raw * self.scale if self.scale != 1 else raw
        if (self.minimum is not None and value < self.minimum) or (
            self.maximum is not None and value > self.maximum
        ):
            return None
        return value


def temperature(key: str, address: int, high: float = 70.0) -> Value:
    return Value(key, address, signed=True, minimum=-25.0, maximum=high)


TEMPERATURES = (
    temperature("t1", 217),
    temperature("tc", 218),
    temperature("t2", 219),
    temperature("t3", 220),
    temperature("t4", 221),
    temperature("tp1", 222, high=150.0),
    temperature("tp2", 223, high=150.0),
    Value("tf1", 224, signed=True, minimum=0.0, maximum=140.0),
    Value("tf2", 225, signed=True, minimum=0.0, maximum=140.0),
    temperature("t2b", 226),
    temperature("tw", 227),
)

SETPOINTS = {
    "setpoint": Value("setpoint", REG_SETPOINT, minimum=SETPOINT_RANGE[0], maximum=SETPOINT_RANGE[1]),
    "humidity_setpoint": Value("humidity_setpoint", REG_HUMIDITY_SETPOINT, minimum=0, maximum=100),
    "airflow_setpoint": Value("airflow_setpoint", REG_AIRFLOW_SETPOINT, minimum=0, maximum=20000),
    "air_quality_setpoint": Value("air_quality_setpoint", REG_AIR_QUALITY_SETPOINT, minimum=0, maximum=2000),
}

# Status bits of register 204.
BITS = {
    "running": 0,
    "compressor_1": 1,
    "compressor_2": 2,
    "electric_heater": 3,
    "gas_or_water_coil": 4,
    "defrost": 5,
    "indoor_fan": 6,
    "humidifier": 7,
    "eco": 8,
    "fault": 9,
}

# Fault codes of register 215: the low byte counts 1, 2, 3... through the
# letters below, 20 codes each (A0 = 0x01, A1 = 0x02, ... E0 = 0x3D ...).
_FAULT_LETTERS = "ABCEFHLJNPRTU"
_FAULT_SUFFIXES = "0123456789ABCDEFHLPU"

# Descriptions from the alarm table of the manual (page 34).
FAULT_DESCRIPTIONS = {
    "E0": "Main board EPROM fault",
    "E1": "Main board phase error",
    "E2": "Communication error between main board and keypad",
    "E3": "T2 probe fault",
    "E4": "Tw probe fault",
    "E5": "T3 probe fault",
    "E6": "T1 probe fault",
    "E7": "T4 probe fault",
    "E8": "Power phase protection",
    "E9": "Compressor type error",
    "EB": "T2B probe fault",
    "ED": "Tp probe fault",
    "EP": "Fire alarm",
    "EU": "Room fan alarm",
    "H0": "IPM module communication error",
    "H1": "Low-voltage protection",
    "H4": "10 protection module interventions in 120 minutes",
    "H9": "Outdoor fan fault",
    "HE": "EXV disconnected",
    "F8": "Expulsion fan",
    "F9": "TF probe fault",
    "C0": "Heating elements high temperature",
    "C1": "Humidifier alarm",
    "C3": "Filter alarm",
    "C4": "Electric filter alarm",
    "C6": "URin probe fault",
    "C7": "URout probe fault",
    "C8": "Pf1 probe fault",
    "C9": "Pf2 probe fault",
    "CA": "CO2 probe fault",
    "P0": "High discharge temperature or high pressure",
    "P1": "Low pressure",
    "P4": "High current",
    "P6": "L0-L9 module fault",
    "P7": "T3 high temperature in cooling",
    "P9": "Outdoor DC fan protection",
    "PB": "Water coil anti-frost protection",
    "PL": "TF high temperature",
}


def fault_code(raw: int) -> str | None:
    """Display code of register 215 ("E2", "P1"...), or None without a fault."""
    index = (raw & 0xFF) - 1
    if index < 0:
        return None
    # 255 codes at most: the 13 letters cover them all (the last row stops at UE).
    letter, suffix = divmod(index, len(_FAULT_SUFFIXES))
    return _FAULT_LETTERS[letter] + _FAULT_SUFFIXES[suffix]


def mode_name(raw: int | None) -> str | None:
    try:
        return MODE_NAMES[Mode(raw)] if raw is not None else None
    except ValueError:
        return None
