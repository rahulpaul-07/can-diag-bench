"""A simulated battery management ECU on a CAN bus.

It does three things every time step() is called with the current time:

1. Updates a simple battery model (current, voltage, temperature, cells).
2. Answers diagnostic requests (UDS over ISO-TP) from the tester.
3. Sends its periodic frames when they are due, E2E-protected.

Faults can be injected with inject(). Communication faults change what goes
on the bus; physical faults change the battery model, which the ECU's own
monitors then detect and store as DTCs.
"""

from __future__ import annotations

import math
import random

import can

from . import ids

COMM_FAULTS = {"drop", "bad_checksum", "counter_freeze", "stuck_signal", "out_of_range"}
PHYSICAL_FAULTS = {"over_temperature", "cell_undervoltage"}

DEBOUNCE_CYCLES = 5  # consecutive failing checks before a DTC is set


class BmsEcu:
    def __init__(self, bus: can.BusABC, db, e2e, seed: int = 1):
        self.bus = bus
        self.db = db
        self.e2e = e2e
        self.rng = random.Random(seed)

        self.periodic = [db.get_message_by_name(n) for n in ("BMS_Status", "BMS_Cells")]
        self.next_due = {m.frame_id: 0.0 for m in self.periodic}
        self.counters = {m.frame_id: 0 for m in self.periodic}
        self.faults: dict[str, dict] = {}

        # Battery model state.
        self.t_model = 0.0
        self.current = 0.0
        self.voltage = 768.0
        self.soc = 80.0
        self.temp = 30.0
        self.cell_min = 3.70
        self.cell_max = 3.80

        # Diagnostics state.
        self.dtc_status: dict[int, int] = {
            ids.DTC_OVER_TEMPERATURE: 0,
            ids.DTC_CELL_UNDERVOLTAGE: 0,
        }
        self._debounce = {code: 0 for code in self.dtc_status}
        self._pending_cf: list[bytes] = []  # consecutive frames waiting for flow control
        self.software_version = bytes([1, 4, 0])
        self.serial_number = b"BMS-SIM-0001"

    # ------------------------------------------------------------ faults
    def inject(self, kind: str, **params) -> None:
        if kind not in COMM_FAULTS | PHYSICAL_FAULTS:
            raise ValueError(f"unknown fault {kind!r}")
        if kind == "stuck_signal":
            params.setdefault("signal", "PackCurrent")
            params["value"] = None  # frozen at the next transmitted value
        self.faults[kind] = params

    def clear(self, kind: str | None = None) -> None:
        if kind is None:
            self.faults.clear()
        else:
            self.faults.pop(kind, None)

    # ------------------------------------------------------------ main loop
    def step(self, now: float) -> None:
        self._serve_diagnostics()
        for msg in self.periodic:
            # Small epsilon so float time steps do not skip a due frame.
            while now + 1e-9 >= self.next_due[msg.frame_id]:
                due = self.next_due[msg.frame_id]
                if msg.name == "BMS_Status":
                    self._update_model(due, msg.cycle_time / 1000.0)
                    self._run_monitors()
                self._transmit(msg)
                self.next_due[msg.frame_id] = due + msg.cycle_time / 1000.0

    # ------------------------------------------------------------ model
    def _update_model(self, t: float, dt: float) -> None:
        self.t_model = t
        self.current = 40.0 * math.sin(2 * math.pi * t / 20.0) + self.rng.gauss(0, 0.8)
        self.voltage = 768.0 - 0.05 * self.current + self.rng.gauss(0, 0.2)
        # 200 Ah pack: SoC falls when discharging (positive current).
        self.soc = min(100.0, max(0.0, self.soc - self.current * dt / 3600.0 / 200.0 * 100.0))

        target_temp = 72.0 if "over_temperature" in self.faults else 30.0 + 0.1 * abs(self.current)
        self.temp += (target_temp - self.temp) * 0.05

        target_min = 2.60 if "cell_undervoltage" in self.faults else 3.70
        self.cell_min += (target_min - self.cell_min) * 0.2
        self.cell_min += self.rng.gauss(0, 0.002)
        self.cell_max = 3.80 + self.rng.gauss(0, 0.002)

    def _run_monitors(self) -> None:
        # Set threshold and a lower clear threshold (hysteresis), so a value
        # sitting on the limit does not toggle the DTC every cycle.
        self._debounce_check(ids.DTC_OVER_TEMPERATURE, failed=self.temp > 60.0, passed=self.temp < 55.0)
        self._debounce_check(ids.DTC_CELL_UNDERVOLTAGE, failed=self.cell_min < 2.80, passed=self.cell_min > 3.00)

    def _debounce_check(self, code: int, failed: bool, passed: bool) -> None:
        if failed:
            self._debounce[code] = min(self._debounce[code] + 1, DEBOUNCE_CYCLES)
            if self._debounce[code] >= DEBOUNCE_CYCLES:
                self.dtc_status[code] |= ids.STATUS_TEST_FAILED | ids.STATUS_CONFIRMED
        elif passed:
            self._debounce[code] = 0
            # testFailed clears when the condition is gone; confirmed stays
            # stored until a tester clears it.
            self.dtc_status[code] &= ~ids.STATUS_TEST_FAILED

    # ------------------------------------------------------------ periodic frames
    def _signal_values(self, msg) -> dict:
        if msg.name == "BMS_Status":
            values = {
                "PackVoltage": round(self.voltage, 1),
                "PackCurrent": round(self.current, 1),
                "StateOfCharge": round(self.soc * 2) / 2,
                "MaxCellTemp": round(self.temp),
            }
        else:
            values = {
                "MinCellVoltage": round(self.cell_min, 3),
                "MaxCellVoltage": round(self.cell_max, 3),
            }

        stuck = self.faults.get("stuck_signal")
        if stuck is not None and stuck["signal"] in values:
            if stuck["value"] is None:
                stuck["value"] = values[stuck["signal"]]
            values[stuck["signal"]] = stuck["value"]

        oor = self.faults.get("out_of_range")
        if oor is not None and msg.name == "BMS_Status":
            values["MaxCellTemp"] = oor.get("value", 150)  # a sensor glitch, not a real temperature

        values.update(AliveCounter=0, Checksum=0)  # filled in by E2E protection
        return values

    def _targets(self, kind: str, msg) -> bool:
        fault = self.faults.get(kind)
        return fault is not None and fault.get("message", "BMS_Status") == msg.name

    def _transmit(self, msg) -> None:
        data = msg.encode(self._signal_values(msg), strict=False)
        counter = self.counters[msg.frame_id]
        frame = self.e2e.protect(msg.frame_id, data, counter)

        if not self._targets("counter_freeze", msg):
            self.counters[msg.frame_id] = (counter + 1) & 0x0F
        if self._targets("bad_checksum", msg):
            frame = frame[:7] + bytes([frame[7] ^ 0xFF])
        if self._targets("drop", msg):
            return  # frame lost on the bus; the counter has still moved on

        self.bus.send(can.Message(arbitration_id=msg.frame_id, data=frame, is_extended_id=False))

    # ------------------------------------------------------------ diagnostics
    def _send_diag(self, data: bytes) -> None:
        frame = bytes(data) + bytes([ids.ISOTP_PADDING] * (8 - len(data)))
        self.bus.send(can.Message(arbitration_id=ids.DIAG_RESPONSE_ID, data=frame, is_extended_id=False))

    def _serve_diagnostics(self) -> None:
        while (rx := self.bus.recv(timeout=0)) is not None:
            if rx.arbitration_id != ids.DIAG_REQUEST_ID or len(rx.data) == 0:
                continue
            frame_type = rx.data[0] >> 4
            if frame_type == 0x0:  # single frame
                length = rx.data[0] & 0x0F
                if 1 <= length <= 7:
                    self._respond(self._handle(bytes(rx.data[1 : 1 + length])))
            elif frame_type == 0x3 and self._pending_cf:  # flow control
                if rx.data[0] & 0x0F == 0:  # continue to send
                    for cf in self._pending_cf:
                        self._send_diag(cf)
                    self._pending_cf = []

    def _respond(self, payload: bytes) -> None:
        """Send a UDS response with ISO-TP: one frame if it fits, else first + consecutive frames."""
        if len(payload) <= 7:
            self._send_diag(bytes([len(payload)]) + payload)
            return
        length = len(payload)
        self._send_diag(bytes([0x10 | (length >> 8), length & 0xFF]) + payload[:6])
        rest = payload[6:]
        self._pending_cf = []
        seq = 1
        for i in range(0, len(rest), 7):
            self._pending_cf.append(bytes([0x20 | seq]) + rest[i : i + 7])
            seq = (seq + 1) & 0x0F

    @staticmethod
    def _negative(sid: int, nrc: int) -> bytes:
        return bytes([ids.NEGATIVE_RESPONSE, sid, nrc])

    def _handle(self, req: bytes) -> bytes:
        sid = req[0]
        if sid == ids.SID_READ_DID:
            return self._read_did(req)
        if sid == ids.SID_READ_DTC_INFO:
            return self._read_dtc_info(req)
        if sid == ids.SID_CLEAR_DTC:
            return self._clear_dtc(req)
        return self._negative(sid, ids.NRC_SERVICE_NOT_SUPPORTED)

    def _read_did(self, req: bytes) -> bytes:
        if len(req) != 3:
            return self._negative(req[0], ids.NRC_INCORRECT_LENGTH)
        did = (req[1] << 8) | req[2]
        if did == ids.DID_SOFTWARE_VERSION:
            value = self.software_version
        elif did == ids.DID_SERIAL_NUMBER:
            value = self.serial_number
        elif did == ids.DID_PACK_VOLTAGE:
            raw = round(self.voltage * 10)
            value = bytes([raw >> 8, raw & 0xFF])
        else:
            return self._negative(req[0], ids.NRC_REQUEST_OUT_OF_RANGE)
        return bytes([req[0] + 0x40, req[1], req[2]]) + value

    def _read_dtc_info(self, req: bytes) -> bytes:
        if len(req) != 3:
            return self._negative(req[0], ids.NRC_INCORRECT_LENGTH)
        subfunction, mask = req[1], req[2]
        matching = [(code, st) for code, st in sorted(self.dtc_status.items()) if st & mask]
        if subfunction == 0x01:  # reportNumberOfDTCByStatusMask
            count = len(matching)
            return bytes([0x59, 0x01, ids.STATUS_AVAILABILITY_MASK, 0x01, count >> 8, count & 0xFF])
        if subfunction == 0x02:  # reportDTCByStatusMask
            out = bytearray([0x59, 0x02, ids.STATUS_AVAILABILITY_MASK])
            for code, st in matching:
                out += code.to_bytes(3, "big") + bytes([st])
            return bytes(out)
        return self._negative(req[0], ids.NRC_SUBFUNCTION_NOT_SUPPORTED)

    def _clear_dtc(self, req: bytes) -> bytes:
        if len(req) != 4:
            return self._negative(req[0], ids.NRC_INCORRECT_LENGTH)
        group = int.from_bytes(req[1:4], "big")
        if group != 0xFFFFFF:  # only "all groups" is supported
            return self._negative(req[0], ids.NRC_REQUEST_OUT_OF_RANGE)
        for code in self.dtc_status:
            self.dtc_status[code] = 0
            self._debounce[code] = 0
        return bytes([0x54])
