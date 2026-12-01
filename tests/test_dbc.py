import cantools
import pytest

from candiag.e2e import COUNTER_BYTE, CRC_BYTE
from candiag.ids import DEFAULT_DBC


@pytest.fixture(scope="module")
def db():
    return cantools.database.load_file(str(DEFAULT_DBC))


def test_messages_and_cycle_times(db):
    assert {(m.name, m.frame_id, m.cycle_time) for m in db.messages} == {
        ("BMS_Status", 0x100, 100),
        ("BMS_Cells", 0x101, 200),
    }


def test_e2e_signals_sit_where_the_e2e_code_writes(db):
    # If someone moves these in the DBC, the CRC and counter would be written
    # over real signals. This test makes that mistake fail loudly.
    for msg in db.messages:
        counter = msg.get_signal_by_name("AliveCounter")
        checksum = msg.get_signal_by_name("Checksum")
        assert (counter.start, counter.length) == (COUNTER_BYTE * 8, 4)
        assert (checksum.start, checksum.length) == (CRC_BYTE * 8, 8)


def test_no_signals_overlap(db):
    for msg in db.messages:
        used = set()
        for sig in msg.signals:
            bits = set(range(sig.start, sig.start + sig.length))  # all signals are little-endian
            assert not used & bits, f"{msg.name}.{sig.name} overlaps another signal"
            used |= bits


@pytest.mark.parametrize("values", [
    {"PackVoltage": 768.4, "PackCurrent": -123.4, "StateOfCharge": 80.5, "MaxCellTemp": 31},
    {"PackVoltage": 0.0, "PackCurrent": 1000.0, "StateOfCharge": 0.0, "MaxCellTemp": -40},
    {"PackVoltage": 1000.0, "PackCurrent": -1000.0, "StateOfCharge": 100.0, "MaxCellTemp": 125},
])
def test_status_round_trip_including_limits(db, values):
    msg = db.get_message_by_name("BMS_Status")
    decoded = msg.decode(msg.encode({**values, "AliveCounter": 9, "Checksum": 0}))
    for name, value in values.items():
        assert decoded[name] == pytest.approx(value)
    assert decoded["AliveCounter"] == 9
