"""Constants shared by the simulated ECU and the tester."""

from pathlib import Path

DEFAULT_DBC = Path(__file__).resolve().parent.parent / "dbc" / "bms.dbc"

# Physical addressing for diagnostics, as commonly used on 11-bit CAN.
DIAG_REQUEST_ID = 0x7E0   # tester -> ECU
DIAG_RESPONSE_ID = 0x7E8  # ECU -> tester

ISOTP_PADDING = 0xAA

# UDS service IDs (ISO 14229-1). A positive response is the SID + 0x40.
SID_READ_DTC_INFO = 0x19
SID_CLEAR_DTC = 0x14
SID_READ_DID = 0x22
NEGATIVE_RESPONSE = 0x7F

# Negative response codes used here.
NRC_SERVICE_NOT_SUPPORTED = 0x11
NRC_SUBFUNCTION_NOT_SUPPORTED = 0x12
NRC_INCORRECT_LENGTH = 0x13
NRC_REQUEST_OUT_OF_RANGE = 0x31

# DTC status bits (ISO 14229-1, subset).
STATUS_TEST_FAILED = 0x01
STATUS_CONFIRMED = 0x08
STATUS_AVAILABILITY_MASK = STATUS_TEST_FAILED | STATUS_CONFIRMED

# Invented 3-byte DTC codes for this bench.
DTC_OVER_TEMPERATURE = 0x910100
DTC_CELL_UNDERVOLTAGE = 0x910200

# Data identifiers served by the ECU.
DID_SOFTWARE_VERSION = 0xF195
DID_SERIAL_NUMBER = 0xF18C
DID_PACK_VOLTAGE = 0x0101
