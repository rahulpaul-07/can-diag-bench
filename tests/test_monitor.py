"""Fault injection: each injected fault must be reported as exactly the
expected fault kinds, and a healthy bus must report nothing."""

import pytest

from candiag import Bench


def test_long_healthy_run_reports_nothing():
    # False-positive check: 10 simulated minutes, no faults. Frames go out at
    # t=0 and at t=600 s, so 6,001 BMS_Status + 3,001 BMS_Cells = 9,002.
    with Bench(seed=3) as b:
        b.run(600.0)
        assert b.monitor.faults == []
        assert sum(st.frames_ok for st in b.monitor.state.values()) == 9002


@pytest.mark.parametrize("kind,params,expected", [
    ("drop", {}, {"TIMEOUT", "FRAMES_LOST"}),
    ("bad_checksum", {}, {"CHECKSUM_ERROR", "TIMEOUT", "FRAMES_LOST"}),
    ("counter_freeze", {}, {"COUNTER_FROZEN", "TIMEOUT"}),
    ("stuck_signal", {"signal": "PackCurrent"}, {"SIGNAL_STUCK"}),
    ("out_of_range", {"value": 150}, {"OUT_OF_RANGE"}),
    ("over_temperature", {}, set()),  # a real fault, but the bus is healthy
])
def test_injected_fault_is_reported_exactly(bench, kind, params, expected):
    bench.ecu.inject(kind, **params)
    bench.run(3.0)
    bench.ecu.clear()
    bench.run(2.0)
    assert bench.monitor.kinds() == expected


def test_timeout_is_detected_within_three_cycles(bench):
    t0 = bench.now
    bench.ecu.inject("drop", message="BMS_Status")
    bench.run(1.0)
    timeout = next(f for f in bench.monitor.faults if f.kind == "TIMEOUT")
    # Last frame left at or before t0; the limit is 3 x 100 ms.
    assert timeout.first_seen - t0 <= 0.3 + 2 * bench.dt


def test_short_drop_is_caught_by_the_counter_not_the_timeout(bench):
    # Two missing BMS_Cells frames (200 ms cycle) stay under the 600 ms timeout.
    bench.ecu.inject("drop", message="BMS_Cells")
    bench.run(0.5)
    bench.ecu.clear()
    bench.run(1.0)
    assert bench.monitor.kinds() == {"FRAMES_LOST"}
    lost = bench.monitor.faults[0]
    assert lost.message == "BMS_Cells"
    assert "after a timeout" not in lost.detail


def test_e2e_cannot_see_a_stuck_signal(bench):
    # The frozen value is sent with a fresh counter and a valid CRC, so only
    # the plausibility check catches it. E2E protects transport, not meaning.
    bench.ecu.inject("stuck_signal", signal="PackCurrent")
    bench.run(3.0)
    stuck = [f for f in bench.monitor.faults if f.kind == "SIGNAL_STUCK"]
    assert len(stuck) == 1 and stuck[0].signal == "PackCurrent"
    assert not bench.monitor.kinds() & {"CHECKSUM_ERROR", "COUNTER_FROZEN", "FRAMES_LOST", "TIMEOUT"}


def test_corrupt_frames_are_discarded_not_decoded(bench):
    bench.ecu.inject("bad_checksum")
    bench.ecu.inject("out_of_range", value=150)
    bench.run(2.0)
    # The out-of-range value only travels in corrupt frames, so it must never
    # reach the range check.
    assert "OUT_OF_RANGE" not in bench.monitor.kinds()
    assert "CHECKSUM_ERROR" in bench.monitor.kinds()


def test_fault_on_one_message_does_not_blame_the_other(bench):
    bench.ecu.inject("drop", message="BMS_Cells")
    bench.run(2.0)
    assert {f.message for f in bench.monitor.faults} == {"BMS_Cells"}


def test_recovery_clears_the_timeout_state(bench):
    bench.ecu.inject("drop")
    bench.run(1.0)
    bench.ecu.clear()
    bench.run(1.0)
    assert not bench.monitor.state[0x100].timed_out
    lost = next(f for f in bench.monitor.faults if f.kind == "FRAMES_LOST")
    assert "after a timeout" in lost.detail
