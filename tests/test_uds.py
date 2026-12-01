"""ECU diagnostics over UDS: data identifiers, DTCs and negative responses."""

import pytest

from candiag import ids
from candiag.ecu import DEBOUNCE_CYCLES
from candiag.uds import NegativeResponse


def test_read_software_version_single_frame(bench):
    assert bench.uds.read_did(ids.DID_SOFTWARE_VERSION) == bytes([1, 4, 0])


def test_read_serial_number_multi_frame(bench):
    # 3-byte header + 12-byte value = 15 bytes: needs first + consecutive frames.
    assert bench.uds.read_did(ids.DID_SERIAL_NUMBER) == b"BMS-SIM-0001"


def test_live_pack_voltage_matches_the_bus(bench):
    raw = bench.uds.read_did(ids.DID_PACK_VOLTAGE)
    volts = int.from_bytes(raw, "big") / 10
    assert volts == pytest.approx(bench.ecu.voltage, abs=0.05)


@pytest.mark.parametrize("request_bytes,nrc", [
    (bytes([0x22, 0x12, 0x34]), ids.NRC_REQUEST_OUT_OF_RANGE),       # unknown DID
    (bytes([0x22, 0xF1]), ids.NRC_INCORRECT_LENGTH),                  # truncated request
    (bytes([0x3E, 0x00]), ids.NRC_SERVICE_NOT_SUPPORTED),             # TesterPresent not implemented
    (bytes([0x19, 0x0A, 0xFF]), ids.NRC_SUBFUNCTION_NOT_SUPPORTED),   # unsupported 0x19 subfunction
    (bytes([0x14, 0x00, 0x01, 0x00]), ids.NRC_REQUEST_OUT_OF_RANGE),  # clearing one group only
])
def test_negative_responses(bench, request_bytes, nrc):
    with pytest.raises(NegativeResponse) as exc:
        bench.uds.request(request_bytes)
    assert exc.value.sid == request_bytes[0]
    assert exc.value.nrc == nrc


def test_no_dtcs_on_a_healthy_ecu(bench):
    assert bench.uds.dtc_count() == 0
    assert bench.uds.read_dtcs() == []


def test_over_temperature_sets_a_debounced_dtc(bench):
    bench.ecu.inject("over_temperature")
    # Run until the model first crosses the threshold, then check debouncing.
    while bench.ecu.temp <= 60.0:
        bench.run(0.1)
    bench.run(0.1 * (DEBOUNCE_CYCLES - 2))
    assert bench.uds.dtc_count() == 0, "DTC set before the debounce count was reached"
    bench.run(0.5)
    assert bench.uds.read_dtcs() == [
        (ids.DTC_OVER_TEMPERATURE, ids.STATUS_TEST_FAILED | ids.STATUS_CONFIRMED)
    ]


def test_dtc_stays_confirmed_after_the_fault_goes_until_cleared(bench):
    bench.ecu.inject("over_temperature")
    bench.run(40.0)
    bench.ecu.clear()
    bench.run(60.0)  # cools below the 55 degC clear threshold
    assert bench.ecu.temp < 55.0
    assert bench.uds.read_dtcs() == [(ids.DTC_OVER_TEMPERATURE, ids.STATUS_CONFIRMED)]

    bench.uds.clear_dtcs()
    assert bench.uds.dtc_count() == 0


def test_two_dtcs_are_reported_together(bench):
    bench.ecu.inject("over_temperature")
    bench.ecu.inject("cell_undervoltage")
    bench.run(40.0)
    assert {code for code, _ in bench.uds.read_dtcs()} == {
        ids.DTC_OVER_TEMPERATURE,
        ids.DTC_CELL_UNDERVOLTAGE,
    }
    # Two DTC records make the response 11 bytes, so this also exercises ISO-TP.
    assert bench.uds.dtc_count() == 2


def test_status_mask_filters_dtcs(bench):
    bench.ecu.inject("over_temperature")
    bench.run(40.0)
    bench.ecu.clear()
    bench.run(60.0)
    assert bench.uds.read_dtcs(mask=ids.STATUS_TEST_FAILED) == []
    assert bench.uds.dtc_count(mask=ids.STATUS_CONFIRMED) == 1


def test_long_response_wraps_the_isotp_sequence_number(bench):
    # The sequence number in consecutive frames is 4 bits: 1..15, then 0, 1...
    # A 6 + 15 * 7 = 111 byte response is the last one that never wraps, so
    # use a value long enough to wrap twice.
    bench.ecu.serial_number = bytes(range(250))
    assert bench.uds.read_did(ids.DID_SERIAL_NUMBER) == bytes(range(250))
