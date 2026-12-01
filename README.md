# can-diag-bench

A software test bench for CAN communication and ECU diagnostics. A simulated
battery management ECU sends its frames on a CAN bus. A tester listens,
checks every frame, reads fault codes over UDS, and has to name each fault
that gets injected.

Everything runs in software on python-can's virtual bus, so it works the same
on Windows, macOS, Linux and in CI. On Linux the same code also runs on a
SocketCAN interface such as `vcan0`.

```
            ┌──────────────── one CAN bus (virtual or SocketCAN) ────────────────┐
            │                                                                     │
  ┌─────────┴──────────┐   0x100 BMS_Status  every 100 ms            ┌───────────┴───────────┐
  │  Simulated BMS ECU │   0x101 BMS_Cells   every 200 ms  ───────▶  │  Tester               │
  │  - battery model   │   (alive counter + CRC-8 in every frame)    │  - CommMonitor        │
  │  - DTC monitors    │                                             │    CRC, counter,      │
  │  - UDS server      │   0x7E0 request  ◀──── UDS over ISO-TP ───▶ │    timeout, range,    │
  │  - fault injection │   0x7E8 response                            │    stuck signal       │
  └────────────────────┘                                             │  - UDS client         │
                                                                     └───────────────────────┘
```

## What it checks

**Communication faults** (does the data arrive intact and on time?):

| Injected fault        | What happens on the bus                         | What the tester reports                       |
|-----------------------|-------------------------------------------------|-----------------------------------------------|
| `drop`                | frames stop arriving                            | `TIMEOUT`, then `FRAMES_LOST` on recovery     |
| short `drop`          | 2 frames missing, under the timeout             | `FRAMES_LOST` only (the counter catches it)   |
| `bad_checksum`        | CRC byte corrupted                              | `CHECKSUM_ERROR`, frames discarded, `TIMEOUT` |
| `counter_freeze`      | the same counter value is repeated              | `COUNTER_FROZEN`, frames discarded, `TIMEOUT` |
| `stuck_signal`        | PackCurrent frozen, counter and CRC still valid | `SIGNAL_STUCK` only                           |
| `out_of_range`        | MaxCellTemp = 150 degC, outside the DBC range   | `OUT_OF_RANGE`                                |

**ECU diagnostics** (does the ECU detect and store real faults?):

| Injected fault       | ECU behaviour                                              | Read over UDS                     |
|----------------------|------------------------------------------------------------|-----------------------------------|
| `over_temperature`   | DTC set after 5 consecutive cycles above 60 degC           | `0x910100`, testFailed + confirmed |
| `cell_undervoltage`  | DTC set after 5 consecutive cycles below 2.80 V            | `0x910200`, testFailed + confirmed |
| fault removed        | testFailed clears below 55 degC / above 3.00 V; confirmed stays until a tester clears it |  |

UDS services: `0x22` ReadDataByIdentifier (software version, serial number,
live pack voltage), `0x19` ReadDTCInformation (subfunctions `0x01` count and
`0x02` list, filtered by status mask), `0x14` ClearDiagnosticInformation, and
negative responses `0x11`, `0x12`, `0x13`, `0x31` for bad requests.

Two results worth knowing:

* **E2E protection cannot see a stuck signal.** A frozen sensor value goes out
  with a fresh counter and a valid CRC. Only a plausibility check on the value
  itself catches it. E2E protects the transport, not the meaning.
* **A 4-bit counter cannot count long gaps.** It wraps every 16 frames, so
  after a 3-second drop (30 frames) it reports 14 missing. The timeout is what
  catches long gaps; the counter catches short ones. The report says so
  instead of printing a wrong number as fact.

## Tests

```
53 pytest tests     DBC layout, E2E, every fault above, UDS, ISO-TP multi-frame
C unit tests        make -C c test (CRC check value, every single-bit error, counter)
mutation check      python tools/mutation_check.py: 10 deliberate bugs, all caught
```

* **Exact fault sets.** Each injected fault must produce exactly the expected
  set of reports: nothing missing, nothing extra.
* **False positives.** A 10-minute healthy run (9,002 frames) must report
  nothing.
* **Timing.** A timeout must be reported within 3 cycle times.
* **Two implementations of the E2E code.** The CRC and counter logic exist in
  C (`c/e2e.c`) and in Python. The C library is loaded with `ctypes` and
  checked against the Python version on 2,000 random frames. CI also runs the
  whole suite with `CANDIAG_E2E=c`, so the ECU and the tester use the C code
  end to end.
* **Simulated clock.** Time is simulated, so every run is deterministic and the
  full suite takes about a second.

The mutation check found a real gap during development: no test sent a UDS
response long enough to wrap the ISO-TP sequence number, so breaking the
wrap-around went unnoticed. `test_long_response_wraps_the_isotp_sequence_number`
was added for it.

CI (GitHub Actions) runs four jobs:

* tests on Python 3.10 to 3.13
* the C unit tests plus the full suite on the C library
* the mutation check
* ruff

## Run it

```bash
pip install -r requirements-dev.txt
pytest                                    # Python E2E backend

make -C c test && make -C c               # C unit tests, then build the library
CANDIAG_E2E=c pytest                      # whole suite on the C library
                                          # (Windows PowerShell: $env:CANDIAG_E2E="c"; pytest)

python scripts/run_bench.py --fault drop --fault-at 3 --fault-for 2
python scripts/run_bench.py --fault over_temperature --seconds 60
```

On Windows, building the C library needs a gcc (for example MinGW-w64 or
MSYS2); the Makefile builds `e2e.dll` there. Without it, the C tests are
skipped and everything else runs.

On Linux with a real or virtual SocketCAN interface:

```bash
sudo modprobe vcan && sudo ip link add dev vcan0 type vcan && sudo ip link set up vcan0
python scripts/run_bench.py --interface socketcan --channel vcan0 --realtime --seconds 20
candump vcan0          # from can-utils, in another terminal, to watch the frames
```

## Layout

```
dbc/bms.dbc             message and signal definitions, cycle times
c/e2e.c, e2e.h          CRC-8 SAE J1850 + alive counter in C99
c/test_e2e.c            C unit tests
candiag/e2e.py          Python reference + ctypes loader for the C library
candiag/ecu.py          simulated ECU: model, DTC monitors, UDS server, faults
candiag/monitor.py      tester-side communication checks
candiag/uds.py          UDS client over ISO-TP
candiag/bench.py        wires them onto one bus with a simulated clock
scripts/run_bench.py    command-line runner
tools/mutation_check.py the 10 deliberate bugs
docs/WALKTHROUGH.md     how every part works, from the CAN frame up
```

## What this is not

* **No hardware.** No real ECU or CAN transceiver, and no hardware-in-the-loop.
  It has only run on python-can's virtual bus. The SocketCAN path uses the
  same python-can API but has not been tested on a real interface.
* **Classical CAN only.** Up to 8 bytes per frame, 11-bit IDs. No CAN FD, LIN,
  automotive Ethernet or XCP.
* **Small ISO-TP.** Requests are single-frame only. Responses can be
  multi-frame, but with block size 0 and no STmin, and with no timeouts
  inside a transfer.
* **Small UDS subset.** No sessions, security access or routine control.
* **Not AUTOSAR.** The E2E scheme follows the AUTOSAR idea (counter + CRC over
  the data and the frame ID) but is not any AUTOSAR E2E profile.
* **Invented values.** The battery model is a toy, and the DTC codes and
  thresholds are made up for this bench.
