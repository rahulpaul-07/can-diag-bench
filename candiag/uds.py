"""A minimal UDS tester client over ISO-TP on CAN (normal addressing).

Supports single-frame requests and single- or multi-frame responses: on a
first frame it sends one flow-control frame (continue, block size 0,
STmin 0) and then collects the consecutive frames.
"""

from __future__ import annotations

from collections import deque

import can

from . import ids


class UdsError(Exception):
    pass


class NegativeResponse(UdsError):
    def __init__(self, sid: int, nrc: int):
        super().__init__(f"negative response to 0x{sid:02X}: NRC 0x{nrc:02X}")
        self.sid = sid
        self.nrc = nrc


class UdsClient:
    def __init__(self, bus: can.BusABC, advance, max_steps: int = 100):
        """`advance()` moves the bench forward one step and fills `inbox`."""
        self.bus = bus
        self.advance = advance
        self.max_steps = max_steps
        self.inbox: deque[can.Message] = deque()

    def _send(self, data: bytes) -> None:
        frame = bytes(data) + bytes([ids.ISOTP_PADDING] * (8 - len(data)))
        self.bus.send(can.Message(arbitration_id=ids.DIAG_REQUEST_ID, data=frame, is_extended_id=False))

    def _next_frame(self) -> bytes:
        for _ in range(self.max_steps):
            if self.inbox:
                return bytes(self.inbox.popleft().data)
            self.advance()
        raise UdsError("timeout waiting for a response frame")

    def request(self, payload: bytes) -> bytes:
        if not 1 <= len(payload) <= 7:
            raise ValueError("only single-frame requests are supported (1-7 bytes)")
        self.inbox.clear()
        self._send(bytes([len(payload)]) + payload)

        first = self._next_frame()
        frame_type = first[0] >> 4
        if frame_type == 0x0:
            response = first[1 : 1 + (first[0] & 0x0F)]
        elif frame_type == 0x1:
            length = ((first[0] & 0x0F) << 8) | first[1]
            response = bytearray(first[2:8])
            self._send(bytes([0x30, 0x00, 0x00]))  # flow control: continue to send
            expected_seq = 1
            while len(response) < length:
                cf = self._next_frame()
                if cf[0] >> 4 != 0x2 or cf[0] & 0x0F != expected_seq:
                    raise UdsError(f"unexpected consecutive frame {cf.hex()}")
                response += cf[1:8]
                expected_seq = (expected_seq + 1) & 0x0F
            response = bytes(response[:length])
        else:
            raise UdsError(f"unexpected frame type in {first.hex()}")

        if response[0] == ids.NEGATIVE_RESPONSE:
            raise NegativeResponse(response[1], response[2])
        if response[0] != payload[0] + 0x40:
            raise UdsError(f"response SID 0x{response[0]:02X} does not match request 0x{payload[0]:02X}")
        return response

    # ------------------------------------------------------------ helpers
    def read_did(self, did: int) -> bytes:
        resp = self.request(bytes([ids.SID_READ_DID, did >> 8, did & 0xFF]))
        return resp[3:]

    def dtc_count(self, mask: int = ids.STATUS_AVAILABILITY_MASK) -> int:
        resp = self.request(bytes([ids.SID_READ_DTC_INFO, 0x01, mask]))
        return (resp[4] << 8) | resp[5]

    def read_dtcs(self, mask: int = ids.STATUS_AVAILABILITY_MASK) -> list[tuple[int, int]]:
        resp = self.request(bytes([ids.SID_READ_DTC_INFO, 0x02, mask]))
        records = resp[3:]
        return [(int.from_bytes(records[i : i + 3], "big"), records[i + 3]) for i in range(0, len(records), 4)]

    def clear_dtcs(self) -> None:
        self.request(bytes([ids.SID_CLEAR_DTC, 0xFF, 0xFF, 0xFF]))
