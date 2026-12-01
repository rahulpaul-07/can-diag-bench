"""Run the bench from the command line and print what the tester saw.

Examples:
    python scripts/run_bench.py                              # healthy bus, 10 s
    python scripts/run_bench.py --fault drop --fault-at 3 --fault-for 2
    python scripts/run_bench.py --fault stuck_signal --seconds 20
    python scripts/run_bench.py --fault over_temperature --seconds 60
    python scripts/run_bench.py --interface socketcan --channel vcan0 --realtime   # Linux only
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from candiag import Bench, ids  # noqa: E402
from candiag.ecu import COMM_FAULTS, PHYSICAL_FAULTS  # noqa: E402

DTC_NAMES = {
    ids.DTC_OVER_TEMPERATURE: "over temperature",
    ids.DTC_CELL_UNDERVOLTAGE: "cell undervoltage",
}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seconds", type=float, default=10.0)
    ap.add_argument("--fault", choices=sorted(COMM_FAULTS | PHYSICAL_FAULTS))
    ap.add_argument("--message", default="BMS_Status", help="message the fault applies to")
    ap.add_argument("--fault-at", type=float, default=2.0, help="when to inject (s)")
    ap.add_argument("--fault-for", type=float, default=None, help="how long it lasts (s); default: until the end")
    ap.add_argument("--interface", default="virtual")
    ap.add_argument("--channel", default=None)
    ap.add_argument("--realtime", action="store_true", help="pace the loop with the wall clock")
    ap.add_argument("--e2e", choices=["python", "c"], default=None,
                    help="E2E backend (default: $CANDIAG_E2E or python)")
    args = ap.parse_args()

    from candiag.e2e import get_backend

    with Bench(interface=args.interface, channel=args.channel, e2e=get_backend(args.e2e)) as bench:
        bench.run(min(args.fault_at, args.seconds) if args.fault else args.seconds, realtime=args.realtime)
        if args.fault:
            params = {"message": args.message} if args.fault in {"drop", "bad_checksum", "counter_freeze"} else {}
            bench.ecu.inject(args.fault, **params)
            print(f"t={bench.now:6.2f}s  injected {args.fault} {params or ''}")
            remaining = args.seconds - bench.now
            active = remaining if args.fault_for is None else min(args.fault_for, remaining)
            bench.run(active, realtime=args.realtime)
            if args.fault_for is not None:
                bench.ecu.clear()
                print(f"t={bench.now:6.2f}s  cleared {args.fault}")
                bench.run(max(0.0, args.seconds - bench.now), realtime=args.realtime)

        print(f"\nE2E backend: {bench.e2e.name}   frames on the bus: {bench.frames_seen}")
        print("\nCommunication faults seen by the tester:")
        if not bench.monitor.faults:
            print("  none")
        for f in bench.monitor.faults:
            where = f.message + (f".{f.signal}" if f.signal else "")
            print(f"  {f.first_seen:7.2f}s  {f.kind:<15} {where:<26} x{f.count:<4} {f.detail}")

        print("\nDTCs read over UDS (0x19 0x02):")
        dtcs = bench.uds.read_dtcs()
        if not dtcs:
            print("  none")
        for code, status in dtcs:
            bits = ((ids.STATUS_TEST_FAILED, "testFailed"), (ids.STATUS_CONFIRMED, "confirmed"))
            flags = [name for bit, name in bits if status & bit]
            print(f"  0x{code:06X}  {DTC_NAMES.get(code, '?'):<18} status 0x{status:02X} ({', '.join(flags)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
