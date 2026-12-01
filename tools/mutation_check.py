"""Hand-written mutation check.

Each entry below breaks the code in one specific way. For every one, the test
suite must fail; a mutation that survives means a bug of that shape could slip
through unnoticed. Run from the repo root:

    python tools/mutation_check.py
"""

import pathlib
import subprocess
import sys

MUTATIONS = [
    # (file, original text, broken replacement, what it simulates)
    ("candiag/monitor.py", "if len(data) != 8 or not self.e2e.check(msg.arbitration_id, data):",
     "if len(data) != 8:", "tester skips the CRC check"),
    ("candiag/monitor.py", "            if delta == 0:\n",
     "            if delta == 99:\n", "tester ignores a frozen counter"),
    ("candiag/monitor.py", "if not st.timed_out and now - st.last_valid_rx > limit + 1e-9:",
     "if not st.timed_out and now - st.last_valid_rx > 2 * limit:", "timeout twice as slow"),
    ("candiag/monitor.py", "if st.run_length[sig.name] == self.stuck_frames:",
     "if st.run_length[sig.name] == self.stuck_frames * 10:", "stuck check never fires in time"),
    ("candiag/ecu.py", "DEBOUNCE_CYCLES = 5",
     "DEBOUNCE_CYCLES = 1", "DTC set without debouncing"),
    ("candiag/ecu.py", "self.dtc_status[code] &= ~ids.STATUS_TEST_FAILED",
     "self.dtc_status[code] = 0", "confirmed DTC lost when the fault goes away"),
    ("candiag/e2e.py", "return crc ^ CRC8_XOR_OUT",
     "return crc", "CRC final XOR missing"),
    ("candiag/e2e.py",
     "return cls.crc8_j1850(bytes([can_id & 0xFF, (can_id >> 8) & 0xFF]) + bytes(frame[:CRC_BYTE]))",
     "return cls.crc8_j1850(bytes(frame[:CRC_BYTE]))", "CRC does not cover the frame ID"),
    ("candiag/uds.py", "expected_seq = (expected_seq + 1) & 0x0F",
     "expected_seq = expected_seq + 1", "tester mishandles ISO-TP sequence wrap"),
    ("candiag/ecu.py", "seq = (seq + 1) & 0x0F",
     "seq = seq + 1", "ECU mishandles ISO-TP sequence wrap"),
]


def main() -> int:
    killed = 0
    for path, original, broken, description in MUTATIONS:
        file = pathlib.Path(path)
        source = file.read_text()
        if original not in source:
            print(f"ERROR   {path}: original text not found, update this script")
            return 2
        file.write_text(source.replace(original, broken, 1))
        try:
            result = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x"],
                                    capture_output=True, text=True, check=False)
        finally:
            file.write_text(source)
        caught = result.returncode != 0
        killed += caught
        print(f"{'KILLED  ' if caught else 'SURVIVED'} {description}")
    print(f"{killed}/{len(MUTATIONS)} mutations caught by the tests")
    return 0 if killed == len(MUTATIONS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
