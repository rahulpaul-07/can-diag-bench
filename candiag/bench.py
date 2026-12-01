"""Wires the simulated ECU, the monitor and the UDS client onto one CAN bus.

Time is simulated: advance() moves the clock by dt, lets the ECU act, then
delivers every frame on the bus to the tester side. Runs are therefore
deterministic and fast, which is what lets the test suite assert exact
results. Pass realtime=True to run() to pace the loop with the wall clock.
"""

from __future__ import annotations

import time
import uuid

import can
import cantools

from . import ids
from .e2e import get_backend
from .ecu import BmsEcu
from .monitor import CommMonitor
from .uds import UdsClient


class Bench:
    def __init__(self, interface: str = "virtual", channel: str | None = None, dbc=ids.DEFAULT_DBC,
                 seed: int = 1, dt: float = 0.01, e2e=None):
        # A unique virtual channel per bench keeps parallel tests isolated.
        channel = channel or f"bench-{uuid.uuid4().hex}"
        self.ecu_bus = can.Bus(interface=interface, channel=channel, receive_own_messages=False)
        self.tester_bus = can.Bus(interface=interface, channel=channel, receive_own_messages=False)
        self.db = cantools.database.load_file(str(dbc))
        self.e2e = e2e or get_backend()
        self.dt = dt
        self.now = 0.0
        self.frames_seen = 0

        self.ecu = BmsEcu(self.ecu_bus, self.db, self.e2e, seed=seed)
        self.monitor = CommMonitor(self.db, self.e2e)
        self.monitor.start(self.now)
        self.uds = UdsClient(self.tester_bus, self.advance)

    def advance(self) -> None:
        self.now = round(self.now + self.dt, 9)
        self.ecu.step(self.now)
        while (msg := self.tester_bus.recv(timeout=0)) is not None:
            self.frames_seen += 1
            if msg.arbitration_id == ids.DIAG_RESPONSE_ID:
                self.uds.inbox.append(msg)
            else:
                self.monitor.on_frame(msg, self.now)
        self.monitor.check_timeouts(self.now)

    def run(self, seconds: float, realtime: bool = False) -> None:
        for _ in range(round(seconds / self.dt)):
            self.advance()
            if realtime:
                time.sleep(self.dt)

    def close(self) -> None:
        self.ecu_bus.shutdown()
        self.tester_bus.shutdown()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
