import random

import pytest

from candiag.e2e import CE2E, PythonE2E, get_backend

BACKENDS = [PythonE2E()]
try:
    BACKENDS.append(CE2E())
except FileNotFoundError:
    pass


@pytest.fixture(params=BACKENDS, ids=lambda b: b.name)
def e2e(request):
    return request.param


def test_crc_matches_published_check_value(e2e):
    # CRC-8/SAE-J1850 of ASCII "123456789" is 0x4B.
    assert e2e.crc8_j1850(b"123456789") == 0x4B


def test_protect_then_check_passes(e2e):
    frame = e2e.protect(0x100, bytes([0x10, 0x1E, 0, 0xFF, 0x40, 0x46, 0, 0]), counter=5)
    assert frame[6] & 0x0F == 5
    assert e2e.check(0x100, frame)


def test_same_bytes_on_another_id_fail(e2e):
    frame = e2e.protect(0x100, bytes(8), counter=1)
    assert not e2e.check(0x101, frame)


def test_every_single_bit_error_is_detected(e2e):
    rng = random.Random(7)
    for _ in range(50):
        frame = e2e.protect(0x100, bytes(rng.randrange(256) for _ in range(8)), rng.randrange(16))
        for bit in range(64):
            corrupt = bytearray(frame)
            corrupt[bit // 8] ^= 1 << (bit % 8)
            assert not e2e.check(0x100, bytes(corrupt)), f"bit {bit} flip not detected"


@pytest.mark.parametrize("prev,cur,expected", [(3, 4, 1), (15, 0, 1), (7, 7, 0), (14, 2, 4), (0, 15, 15)])
def test_counter_delta(e2e, prev, cur, expected):
    assert e2e.counter_delta(prev, cur) == expected


@pytest.mark.skipif(len(BACKENDS) < 2, reason="C library not built (run `make -C c`)")
def test_c_matches_python_reference():
    py, c = BACKENDS
    rng = random.Random(42)
    for _ in range(2000):
        can_id = rng.randrange(0x800)
        data = bytes(rng.randrange(256) for _ in range(8))
        counter = rng.randrange(16)
        assert c.crc8_j1850(data) == py.crc8_j1850(data)
        assert c.protect(can_id, data, counter) == py.protect(can_id, data, counter)
        assert c.check(can_id, data) == py.check(can_id, data)
    for prev in range(16):
        for cur in range(16):
            assert c.counter_delta(prev, cur) == py.counter_delta(prev, cur)


def test_unknown_backend_is_rejected():
    with pytest.raises(ValueError):
        get_backend("rust")
