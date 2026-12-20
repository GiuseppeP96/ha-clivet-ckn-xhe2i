"""Integration constants."""

DOMAIN = "clivet_ckn_xhe2i"

CONF_SLAVE = "slave"
CONF_TRANSPORT = "transport"
CONF_SERIAL_PORT = "serial_port"
CONF_BAUDRATE = "baudrate"
CONF_PARITY = "parity"
CONF_WRITE_ENABLED = "write_enabled"

TRANSPORT_SERIAL = "serial"
TRANSPORT_TCP = "tcp"
TRANSPORT_RTU_TCP = "rtu_tcp"
TRANSPORTS = (TRANSPORT_SERIAL, TRANSPORT_TCP, TRANSPORT_RTU_TCP)

# The unit only speaks 9600 8N1 (manual, Modbus section 3).
DEFAULT_BAUDRATE = 9600
DEFAULT_PORT = 502

OPT_INTERVAL = "interval"
DEFAULT_INTERVAL = 30

# A shared RS485 line loses a reading now and then: keep the last values
# until this many readings in a row have failed.
FAILURES_BEFORE_UNAVAILABLE = 3
FAILURES_BEFORE_ISSUE = 5
ISSUE_NOT_RESPONDING = "not_responding"
ISSUE_REFUSED = "read_refused"
ISSUE_FAULT = "unit_fault"
