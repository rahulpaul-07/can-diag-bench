CC ?= gcc
CFLAGS ?= -std=c99 -Wall -Wextra -Wpedantic -Werror -O2

ifeq ($(OS),Windows_NT)
  LIB := build/e2e.dll
  TEST_BIN := build/test_e2e.exe
else
  LIB := build/libe2e.so
  TEST_BIN := build/test_e2e
endif

.PHONY: all test clean

all: $(LIB)

build:
	mkdir -p build

$(LIB): e2e.c e2e.h | build
	$(CC) $(CFLAGS) -shared -fPIC -o $@ e2e.c

$(TEST_BIN): test_e2e.c e2e.c e2e.h | build
	$(CC) $(CFLAGS) -o $@ test_e2e.c e2e.c

test: $(TEST_BIN)
	./$(TEST_BIN)

clean:
	rm -rf build
