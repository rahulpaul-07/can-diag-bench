#include "e2e.h"

#define CRC8_POLY 0x1Du
#define CRC8_INIT 0xFFu
#define CRC8_XOR_OUT 0xFFu

uint8_t e2e_crc8_j1850(const uint8_t *data, size_t len)
{
    uint8_t crc = CRC8_INIT;
    for (size_t i = 0; i < len; i++) {
        crc ^= data[i];
        for (int bit = 0; bit < 8; bit++) {
            if (crc & 0x80u) {
                crc = (uint8_t)((crc << 1) ^ CRC8_POLY);
            } else {
                crc = (uint8_t)(crc << 1);
            }
        }
    }
    return (uint8_t)(crc ^ CRC8_XOR_OUT);
}

/* The CRC covers the frame ID too, so a frame sent on the wrong ID fails. */
static uint8_t frame_crc(uint16_t can_id, const uint8_t frame[8])
{
    uint8_t buf[2 + E2E_CRC_BYTE];
    buf[0] = (uint8_t)(can_id & 0xFFu);
    buf[1] = (uint8_t)(can_id >> 8);
    for (int i = 0; i < E2E_CRC_BYTE; i++) {
        buf[2 + i] = frame[i];
    }
    return e2e_crc8_j1850(buf, sizeof buf);
}

void e2e_protect(uint16_t can_id, uint8_t frame[8], uint8_t counter)
{
    frame[E2E_COUNTER_BYTE] =
        (uint8_t)((frame[E2E_COUNTER_BYTE] & 0xF0u) | (counter & 0x0Fu));
    frame[E2E_CRC_BYTE] = frame_crc(can_id, frame);
}

int e2e_check(uint16_t can_id, const uint8_t frame[8])
{
    return frame_crc(can_id, frame) == frame[E2E_CRC_BYTE];
}

uint8_t e2e_counter_delta(uint8_t prev, uint8_t cur)
{
    return (uint8_t)((cur - prev) & 0x0Fu);
}
