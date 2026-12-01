/*
 * End-to-end protection for 8-byte CAN frames: an alive counter and a CRC.
 *
 * Frame layout used by this project:
 *   byte 6, low nibble  alive counter (0-15)
 *   byte 7              CRC-8 SAE J1850 over [id low, id high, bytes 0-6]
 *
 * Simplified and in the spirit of AUTOSAR E2E; not an implementation of any
 * AUTOSAR profile.
 */
#ifndef E2E_H
#define E2E_H

#include <stddef.h>
#include <stdint.h>

#define E2E_COUNTER_BYTE 6
#define E2E_CRC_BYTE 7

uint8_t e2e_crc8_j1850(const uint8_t *data, size_t len);

/* Writes the counter and the CRC into frame (8 bytes) in place. */
void e2e_protect(uint16_t can_id, uint8_t frame[8], uint8_t counter);

/* Returns 1 if the CRC in frame matches its contents, 0 otherwise. */
int e2e_check(uint16_t can_id, const uint8_t frame[8]);

/* How far the counter moved: 1 = next frame, 0 = repeated, >1 = frames lost. */
uint8_t e2e_counter_delta(uint8_t prev, uint8_t cur);

#endif
