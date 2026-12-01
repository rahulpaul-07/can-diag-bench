import pytest

from candiag import Bench


@pytest.fixture
def bench():
    with Bench(seed=1) as b:
        b.run(5.0)  # warm up so every message has been seen
        assert b.monitor.faults == [], "bench must start fault-free"
        yield b
