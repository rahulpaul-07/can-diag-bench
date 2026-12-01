"""Tester-side communication diagnostics for periodic CAN frames.

For every frame of a monitored message the monitor checks, in order:

1. CRC        - is the frame intact?        no  -> CHECKSUM_ERROR (frame discarded)
2. Counter    - is it a new frame?           repeated -> COUNTER_FROZEN (discarded)
                                             jumped   -> FRAMES_LOST (frame accepted)
3. Range      - is each signal inside the DBC min/max?   no -> OUT_OF_RANGE
4. Stuck      - has a signal that always carries noise
                been bit-identical for N frames?          yes -> SIGNAL_STUCK

check_timeouts() reports TIMEOUT when no valid, new frame of a message has
arrived for timeout_factor x its cycle time. A discarded frame does not count
as a valid reception, so a corrupt or frozen stream also times out.
"""

from __future__ import annotations

from dataclasses import dataclass, field

E2E_SIGNALS = {"AliveCounter", "Checksum"}


@dataclass
class FaultRecord:
    kind: str
    message: str
    signal: str | None
    first_seen: float
    last_seen: float
    count: int = 1
    detail: str = ""


@dataclass
class _MessageState:
    name: str
    cycle: float
    last_valid_rx: float = 0.0
    last_counter: int | None = None
    timed_out: bool = False
    frames_ok: int = 0
    last_values: dict = field(default_factory=dict)
    run_length: dict = field(default_factory=dict)


class CommMonitor:
    def __init__(self, db, e2e, timeout_factor: float = 3.0, stuck_frames: int = 20,
                 watched_signals: tuple[str, ...] = ("PackCurrent",)):
        self.db = db
        self.e2e = e2e
        self.timeout_factor = timeout_factor
        self.stuck_frames = stuck_frames
        self.watched_signals = set(watched_signals)
        self.state = {
            m.frame_id: _MessageState(m.name, m.cycle_time / 1000.0)
            for m in db.messages
            if m.cycle_time
        }
        self._faults: dict[tuple, FaultRecord] = {}

    # ------------------------------------------------------------ results
    @property
    def faults(self) -> list[FaultRecord]:
        return sorted(self._faults.values(), key=lambda f: f.first_seen)

    def kinds(self) -> set[str]:
        return {f.kind for f in self._faults.values()}

    def reset_faults(self) -> None:
        self._faults.clear()

    def _record(self, kind: str, st: _MessageState, now: float, signal: str | None = None, detail: str = "") -> None:
        key = (kind, st.name, signal)
        rec = self._faults.get(key)
        if rec is None:
            self._faults[key] = FaultRecord(kind, st.name, signal, now, now, 1, detail)
        else:
            rec.count += 1
            rec.last_seen = now
            rec.detail = detail or rec.detail

    # ------------------------------------------------------------ checks
    def start(self, now: float) -> None:
        """Start the timeout clocks, so a message that never arrives is caught."""
        for st in self.state.values():
            st.last_valid_rx = now

    def on_frame(self, msg, now: float) -> None:
        st = self.state.get(msg.arbitration_id)
        if st is None:
            return
        data = bytes(msg.data)

        if len(data) != 8 or not self.e2e.check(msg.arbitration_id, data):
            self._record("CHECKSUM_ERROR", st, now)
            return

        dbc_msg = self.db.get_message_by_frame_id(msg.arbitration_id)
        values = dbc_msg.decode(data, decode_choices=False)
        counter = int(values["AliveCounter"])

        if st.last_counter is not None:
            delta = self.e2e.counter_delta(st.last_counter, counter)
            if delta == 0:
                self._record("COUNTER_FROZEN", st, now)
                return
            if delta > 1:
                detail = f"counter skipped {delta - 1} value(s)"
                if st.timed_out:
                    # A 4-bit counter wraps every 16 frames, so after a long
                    # gap the skip count is only the gap modulo 16.
                    detail += " after a timeout; real gap unknown (counter wraps every 16 frames)"
                self._record("FRAMES_LOST", st, now, detail=detail)
        st.last_counter = counter

        st.last_valid_rx = now
        st.timed_out = False
        st.frames_ok += 1

        for sig in dbc_msg.signals:
            if sig.name in E2E_SIGNALS:
                continue
            value = values[sig.name]
            if (sig.minimum is not None and value < sig.minimum) or (sig.maximum is not None and value > sig.maximum):
                self._record("OUT_OF_RANGE", st, now, sig.name, f"{value} {sig.unit or ''}".strip())

            if sig.name in self.watched_signals:
                if st.last_values.get(sig.name) == value:
                    st.run_length[sig.name] = st.run_length.get(sig.name, 1) + 1
                else:
                    st.run_length[sig.name] = 1
                st.last_values[sig.name] = value
                if st.run_length[sig.name] == self.stuck_frames:
                    self._record("SIGNAL_STUCK", st, now, sig.name, f"held at {value} for {self.stuck_frames} frames")

    def check_timeouts(self, now: float) -> None:
        for st in self.state.values():
            limit = self.timeout_factor * st.cycle
            if not st.timed_out and now - st.last_valid_rx > limit + 1e-9:
                st.timed_out = True
                self._record("TIMEOUT", st, now, detail=f"no valid frame for > {limit * 1000:.0f} ms")
