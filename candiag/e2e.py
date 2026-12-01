"""End-to-end (E2E) protection for 8-byte CAN frames: alive counter + CRC.

Two interchangeable backends with the same four functions:

* PythonE2E, the reference written in pure Python
* CE2E, the C library in c/ loaded with ctypes

Set CANDIAG_E2E=c to make the whole bench (ECU and tester) use the C code.
The tests check that both backends give identical answers.
"""

from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path

COUNTER_BYTE = 6  # low nibble of byte 6
CRC_BYTE = 7

CRC8_POLY = 0x1D
CRC8_INIT = 0xFF
CRC8_XOR_OUT = 0xFF


class PythonE2E:
    name = "python"

    @staticmethod
    def crc8_j1850(data: bytes) -> int:
        crc = CRC8_INIT
        for byte in data:
            crc ^= byte
            for _ in range(8):
                if crc & 0x80:
                    crc = ((crc << 1) ^ CRC8_POLY) & 0xFF
                else:
                    crc = (crc << 1) & 0xFF
        return crc ^ CRC8_XOR_OUT

    @classmethod
    def _frame_crc(cls, can_id: int, frame: bytes) -> int:
        # The frame ID is part of the CRC input, so the same bytes on the
        # wrong ID are rejected.
        return cls.crc8_j1850(bytes([can_id & 0xFF, (can_id >> 8) & 0xFF]) + bytes(frame[:CRC_BYTE]))

    @classmethod
    def protect(cls, can_id: int, frame: bytes, counter: int) -> bytes:
        out = bytearray(frame)
        out[COUNTER_BYTE] = (out[COUNTER_BYTE] & 0xF0) | (counter & 0x0F)
        out[CRC_BYTE] = cls._frame_crc(can_id, out)
        return bytes(out)

    @classmethod
    def check(cls, can_id: int, frame: bytes) -> bool:
        return cls._frame_crc(can_id, frame) == frame[CRC_BYTE]

    @staticmethod
    def counter_delta(prev: int, cur: int) -> int:
        """1 = next frame, 0 = repeated frame, >1 = that many minus one lost."""
        return (cur - prev) & 0x0F


def _default_c_library() -> Path:
    name = "e2e.dll" if sys.platform == "win32" else "libe2e.so"
    return Path(__file__).resolve().parent.parent / "c" / "build" / name


class CE2E:
    name = "c"

    def __init__(self, path: str | os.PathLike | None = None):
        path = Path(path or os.environ.get("CANDIAG_E2E_LIB") or _default_c_library())
        if not path.exists():
            raise FileNotFoundError(f"C library not built: {path} (run `make -C c`)")
        lib = ctypes.CDLL(str(path))

        lib.e2e_crc8_j1850.argtypes = [ctypes.POINTER(ctypes.c_uint8), ctypes.c_size_t]
        lib.e2e_crc8_j1850.restype = ctypes.c_uint8
        lib.e2e_protect.argtypes = [ctypes.c_uint16, ctypes.POINTER(ctypes.c_uint8), ctypes.c_uint8]
        lib.e2e_protect.restype = None
        lib.e2e_check.argtypes = [ctypes.c_uint16, ctypes.POINTER(ctypes.c_uint8)]
        lib.e2e_check.restype = ctypes.c_int
        lib.e2e_counter_delta.argtypes = [ctypes.c_uint8, ctypes.c_uint8]
        lib.e2e_counter_delta.restype = ctypes.c_uint8
        self._lib = lib

    @staticmethod
    def _buf(data: bytes):
        return (ctypes.c_uint8 * len(data)).from_buffer_copy(bytes(data))

    def crc8_j1850(self, data: bytes) -> int:
        return self._lib.e2e_crc8_j1850(self._buf(data), len(data))

    def protect(self, can_id: int, frame: bytes, counter: int) -> bytes:
        buf = self._buf(frame)
        self._lib.e2e_protect(can_id, buf, counter)
        return bytes(buf)

    def check(self, can_id: int, frame: bytes) -> bool:
        return bool(self._lib.e2e_check(can_id, self._buf(frame)))

    def counter_delta(self, prev: int, cur: int) -> int:
        return self._lib.e2e_counter_delta(prev, cur)


def get_backend(name: str | None = None):
    """Return the backend named by `name` or by $CANDIAG_E2E (default: python)."""
    name = (name or os.environ.get("CANDIAG_E2E") or "python").lower()
    if name == "python":
        return PythonE2E()
    if name == "c":
        return CE2E()
    raise ValueError(f"unknown E2E backend {name!r} (use 'python' or 'c')")
