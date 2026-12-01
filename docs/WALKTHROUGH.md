# Walkthrough: how this bench works, from the CAN frame up

Each section builds on the one before. The byte values are real frames
captured from the bench, so you can reproduce them.

---

## 1. The problem

A battery management ECU (electronic control unit) measures a battery pack
and tells the rest of the system about it. Other units act on what it says:
they limit charging if it says the pack is hot. So two questions matter:

1. **Is the data arriving correctly?** Is it on time, intact, new and
   plausible? This is *communication diagnostics*, done by the receiver.
2. **Is the ECU noticing real faults and storing them?** This is *ECU
   diagnostics*: fault codes (DTCs) that a tester reads out over a
   diagnostic protocol (UDS).

A test engineer needs a way to cause each kind of fault on purpose and check
that the right thing is reported. That is what this bench does, entirely in
software.

---

## 2. A CAN frame

CAN is a shared two-wire bus. Every unit sees every frame. A classical CAN
frame carries:

* an **identifier**: 11 bits here, for example `0x100`. It says what the data
  is, not who sent it. A lower ID wins arbitration when two units transmit at
  once, so it also sets priority.
* up to **8 data bytes**.

The bus itself already has a hardware CRC and acknowledgement, so a frame
corrupted *on the wire* is rejected by the controllers. Why add our own
checks? Because faults also happen *outside* the wire, in the sender's
software, a gateway, or a buggy buffer copy. The bus CRC cannot see those.
Section 6 is about that.

A real status frame from the bench:

```
ID 0x100   data f6 1d 85 00 a0 46 0b 98
```

On its own, that is just 8 bytes. To read it you need the DBC file.

---

## 3. DBC: turning bytes into values

`dbc/bms.dbc` is the agreement between sender and receiver about where each
signal sits and how to scale it:

```
SG_ PackVoltage : 0|16@1+ (0.1,0) [0|1000] "V"
```

Read it as: starts at bit 0, 16 bits long, `@1` = little-endian (Intel byte
order), `+` = unsigned, physical = raw x 0.1 + 0, valid range 0 to 1000 V.

Decoding the frame above by hand:

| Signal        | Bytes            | Raw              | Formula         | Value   |
|---------------|------------------|------------------|-----------------|---------|
| PackVoltage   | `f6 1d`          | 0x1DF6 = 7670    | 7670 x 0.1      | 767.0 V |
| PackCurrent   | `85 00`          | 0x0085 = 133     | 133 x 0.1       | 13.3 A  |
| StateOfCharge | `a0`             | 160              | 160 x 0.5       | 80.0 %  |
| MaxCellTemp   | `46`             | 70               | 70 x 1 - 40     | 30 degC |
| AliveCounter  | `0b`, low 4 bits | 11               |                 | 11      |
| Checksum      | `98`             | 152              |                 | 152     |

Little-endian means the *low* byte comes first: `f6 1d` is 0x1DF6, not
0xF61D. The offset of -40 on temperature lets an unsigned byte (0-255) cover
-40 to 215 degC. PackCurrent is signed (`@1-`), so it can go negative when
charging.

`cantools` does this decoding in the code. `tests/test_dbc.py` checks that
the layout has no overlapping signals, and that the counter and checksum sit
exactly where the E2E code writes them.

The DBC also stores each message's **cycle time** (`GenMsgCycleTime`):
BMS_Status every 100 ms, BMS_Cells every 200 ms. The tester needs those for
the timeout check.

---

## 4. Timeout: is data arriving at all?

If BMS_Status is due every 100 ms and nothing has come for a while, the
sender is dead, disconnected or overloaded. Waiting only one cycle would be
too nervous, because normal jitter would trigger false alarms. So the
monitor waits **3 x the cycle time** (300 ms here). That factor is a design
choice: a smaller factor detects faster, a larger one gives fewer false
alarms.

`test_timeout_is_detected_within_three_cycles` checks the limit.

One subtle rule: only a **valid, new** frame resets the timer. A frame that
fails the CRC or repeats the last counter does not count. So a stream of
garbage also ends in TIMEOUT, which is right: no usable data arrived.

---

## 5. Alive counter: is each frame new, and did any go missing?

The sender puts a 4-bit counter in every frame: 0, 1, 2 ... 15, 0, 1 ... The
receiver computes how far it moved:

```
delta = (current - previous) mod 16
delta = 1   normal, next frame
delta = 0   same frame again: the sender is stuck repeating old data
delta > 1   (delta - 1) frames were lost in between
```

Why mod 16? After 15 comes 0, and (0 - 15) mod 16 = 1, so the wrap looks
normal.

The limit of a 4-bit counter is that it cannot tell 2 lost frames from 18:
both give delta = 3. So:

* **Short gaps** (fewer than 16 frames) are counted exactly by the counter,
  even when they are too short for a timeout.
  `test_short_drop_is_caught_by_the_counter_not_the_timeout` loses 2
  BMS_Cells frames: no timeout, but FRAMES_LOST.
* **Long gaps** are caught by the timeout. After a timeout the counter's skip
  count is meaningless, and the report says so.

The two checks cover each other's blind spots.

---

## 6. CRC: is the frame intact?

The sender computes an 8-bit CRC over the data and writes it into byte 7.
The receiver recomputes it. If they differ, the frame is corrupt and is
**discarded before decoding**, because decoding garbage could produce a
plausible-looking wrong value.

**What a CRC is, in one step.** Treat the bytes as one long binary number
and divide it by a fixed polynomial (here 0x1D, "CRC-8 SAE J1850") using XOR
instead of subtraction. The remainder is the CRC. Flipping any bit changes
the remainder. With this polynomial, every single-bit error is guaranteed to
change it. `test_every_single_bit_error_is_detected` flips each of the 64
bits in 50 random frames, and none slips through.

The loop in `c/e2e.c`:

```c
crc ^= data[i];                 // bring in the next byte
for (bit = 0; bit < 8; bit++)   // long division, one bit at a time
    crc = (crc & 0x80) ? (crc << 1) ^ 0x1D : (crc << 1);
```

It starts from 0xFF and XORs the result with 0xFF at the end. Those are part
of the J1850 definition. The test vector `"123456789"` -> `0x4B` is the
published check value. If you get that, your CRC is the standard one.

**Why the frame ID is in the CRC input.** If a software bug sent the right
bytes under the wrong ID, a data-only CRC would still pass. Including the ID
makes `test_same_bytes_on_another_id_fail` true. AUTOSAR E2E uses a "Data
ID" for the same reason.

Counter plus CRC together are called **E2E (end-to-end) protection**.

---

## 7. What E2E cannot see

Inject `stuck_signal`: the ECU keeps sending PackCurrent = 22.5 A forever, as
a frozen sensor would. Each frame still has a fresh counter and a correct
CRC, because the sender built them correctly around a wrong value. E2E
reports nothing.

Only a check on the **value itself** finds this. Real current always has a
little noise, so 20 bit-identical readings in a row are not plausible. The
monitor flags SIGNAL_STUCK. `test_e2e_cannot_see_a_stuck_signal` proves both
halves.

The catch: this check only suits signals that always move. A current that
is genuinely zero at idle would trip it. That is why it applies only to
signals listed in `watched_signals`.

**Range check.** The DBC gives each signal a valid range. MaxCellTemp = 150
degC is outside -40 to 125, so it is a sensor or software fault, not a hot
battery. That is OUT_OF_RANGE.

---

## 8. ECU diagnostics: DTCs, debouncing, hysteresis

Now the ECU's own job. Each 100 ms cycle it checks "temperature > 60 degC?"
and "lowest cell < 2.80 V?".

**Debouncing.** One reading over the limit might be noise. The ECU only sets
the fault after **5 consecutive** failing checks. `test_over_temperature_sets_a_debounced_dtc`
checks that the DTC is *not* set after 4 failing cycles and *is* set once
the 5th has run.

**Hysteresis.** The fault sets above 60 degC but clears only below 55 degC.
With one threshold, a temperature sitting at 60.0 would flip the fault on and
off every cycle. Two thresholds leave a dead band between them.

**Status bits.** Each DTC has a status byte. This bench uses two bits:

* bit 0 **testFailed**: failing right now. It clears when the condition goes.
* bit 3 **confirmed**: it failed at some point. It stays until a tester
  clears it.

That is why `test_dtc_stays_confirmed_after_the_fault_goes_until_cleared`
expects status `0x08` (confirmed only) after cooling, and `0x09` while hot.
A workshop needs the history, not just the present state.

---

## 9. UDS: how a tester talks to the ECU

UDS (ISO 14229) is a request/response protocol. Every request starts with a
service ID (SID). A positive response starts with SID + 0x40. A negative one
is `7F <SID> <NRC>`, where NRC is the reason.

| Request     | Meaning                                    | Positive response              |
|-------------|--------------------------------------------|--------------------------------|
| `22 F1 95`  | read data identifier 0xF195 (SW version)   | `62 F1 95 01 04 00`            |
| `19 02 09`  | list DTCs whose status matches mask 0x09   | `59 02 09 91 01 00 09 ...`     |
| `19 01 09`  | count them                                 | `59 01 09 01 00 01`            |
| `14 FF FF FF` | clear all DTCs                           | `54`                           |
| `22 12 34`  | unknown identifier                         | `7F 22 31` requestOutOfRange   |
| `3E 00`     | service the ECU does not implement         | `7F 3E 11` serviceNotSupported |

A test bench has to check the negative paths as well as the happy ones.
`test_negative_responses` covers 5 of them.

---

## 10. ISO-TP: fitting longer messages into 8-byte frames

A UDS message can be longer than one CAN frame. ISO-TP (ISO 15765-2) splits
it up. The first nibble of byte 0 says what kind of frame it is.

Reading the 12-character serial number, as captured from the bench:

```
tester -> 0x7E0   03 22 f1 8c aa aa aa aa     single frame (0), length 3: "22 F1 8C"
ECU    -> 0x7E8   10 0f 62 f1 8c 42 4d 53     first frame (1), total length 0x00F = 15
tester -> 0x7E0   30 00 00 aa aa aa aa aa     flow control (3): continue, no block limit, no delay
ECU    -> 0x7E8   21 2d 53 49 4d 2d 30 30     consecutive frame (2), sequence 1
ECU    -> 0x7E8   22 30 31 aa aa aa aa aa     consecutive frame (2), sequence 2
```

Joined together: `62 F1 8C` + `42 4D 53 2D 53 49 4D 2D 30 30 30 31` =
positive response, DID F18C, "BMS-SIM-0001". The `aa` bytes are padding to
fill 8 bytes.

The flow-control frame lets the receiver tell the sender how fast to go.
The sequence number is 4 bits, so after 15 it wraps to 0. The mutation check
showed that no test covered that wrap. A 250-byte response now does.

---

## 11. Simulated time, and why it counts as software-in-the-loop

The ECU code and the tester code run against each other with nothing real
underneath. That is software-in-the-loop (SIL) testing: the software under
test runs in closed loop with a simulated environment. Hardware-in-the-loop
(HIL) is the next step: the same tests run against a real ECU, with a
simulator providing its sensor inputs over a real bus.

The clock is simulated too. `Bench.advance()` moves time forward 10 ms, lets
the ECU act, then hands every frame to the tester. Nothing depends on the
real clock, so:

* every run gives exactly the same result, which lets tests assert exact
  timings;
* 10 simulated minutes take a fraction of a second.

`--realtime` paces the same loop with the wall clock, for watching it live
or running it on `vcan0`.

---

## 12. How the tests are built

* **Exact sets, not "contains".** Each injected fault must produce *exactly*
  its expected set of reports. Checking only that the expected fault appears
  would hide a monitor that also raises false alarms.
* **A negative control.** A 10-minute healthy run must report nothing. A
  detector that always fires would pass every fault test without it.
* **Two implementations.** The C code is checked against the Python code, and
  the full suite runs on each. If one has a bug, they disagree.
* **Mutation check.** `tools/mutation_check.py` breaks the code in 10 specific
  ways and confirms that some test fails each time. It answers "would my
  tests notice if this were wrong?", which passing tests alone cannot.

---

## 13. Questions to expect in an interview

**Why add a CRC when CAN already has one?** The bus CRC only covers the
wire. Corruption in software, gateways or memory before transmission is
invisible to it. E2E checks the data from the sending application to the
receiving one.

**What happens with an 8-bit CRC if two bits flip?** Many 2-bit errors are
still caught, but with only 256 possible values some error patterns will
match by chance. Longer CRCs (CRC-16, CRC-32) are used where the risk is
higher.

**Why 3 x cycle time for the timeout?** It trades detection speed against
false alarms from jitter. It would be tuned from measured bus timing on a
real system.

**What is the difference between testFailed and confirmed?** Failing now vs.
has failed and not yet been cleared.

**What would you change for a real ECU?** Use a hardware interface, a real
DBC, real E2E profiles, full ISO-TP timing (block size, STmin, timeouts), UDS
sessions and security access, then run the same tests on a HIL rig.

**What is XCP?** A protocol for measurement and calibration: reading and
writing ECU memory while it runs. This bench does not implement it.
