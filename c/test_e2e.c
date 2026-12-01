/* Plain C unit tests for e2e.c. Build and run with `make -C c test`. */
#include <stdio.h>
#include <string.h>

#include "e2e.h"

static int failures = 0;

#define CHECK(cond)                                                     \
    do {                                                                \
        if (!(cond)) {                                                  \
            printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond);      \
            failures++;                                                 \
        }                                                               \
    } while (0)

int main(void)
{
    /* Published check value for CRC-8/SAE-J1850: CRC of "123456789". */
    const uint8_t check_input[] = "123456789";
    CHECK(e2e_crc8_j1850(check_input, 9) == 0x4B);

    uint8_t frame[8] = {0x10, 0x1E, 0x00, 0xFF, 0x40, 0x46, 0x00, 0x00};
    e2e_protect(0x100, frame, 5);
    CHECK((frame[6] & 0x0F) == 5);
    CHECK(e2e_check(0x100, frame) == 1);

    /* Same bytes on a different ID must fail. */
    CHECK(e2e_check(0x101, frame) == 0);

    /* Every single-bit error in the protected bytes must be caught. */
    for (int byte = 0; byte < 8; byte++) {
        for (int bit = 0; bit < 8; bit++) {
            uint8_t copy[8];
            memcpy(copy, frame, sizeof copy);
            copy[byte] ^= (uint8_t)(1u << bit);
            CHECK(e2e_check(0x100, copy) == 0);
        }
    }

    CHECK(e2e_counter_delta(3, 4) == 1);
    CHECK(e2e_counter_delta(15, 0) == 1);
    CHECK(e2e_counter_delta(7, 7) == 0);
    CHECK(e2e_counter_delta(14, 2) == 4);

    if (failures == 0) {
        printf("all C tests passed\n");
        return 0;
    }
    printf("%d C test(s) failed\n", failures);
    return 1;
}
