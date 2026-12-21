CC ?= cc
CFLAGS ?= -O1 -g
CFLAGS += -std=c11 -Wall -Wextra -Werror -fsanitize=address,undefined -I../main
SRC = test_main.c ../main/proto.c ../main/seen.c ../main/wire.c ../main/enow.c
OUT ?= build/node-tests
IDENTITY_OUT ?= build/identity-tests
CLOCK_OUT ?= build/observation-clock-tests

test: $(OUT) $(IDENTITY_OUT) $(CLOCK_OUT)
	$(OUT)
	$(IDENTITY_OUT)
	$(CLOCK_OUT)

$(OUT): $(SRC) ../main/proto.h ../main/seen.h ../main/wire.h ../main/enow.h
	mkdir -p $(dir $@)
	$(CC) $(CFLAGS) -o $@ $(SRC)

$(IDENTITY_OUT): test_identity.c ../main/identity.c ../main/identity.h
	mkdir -p $(dir $@)
	$(CC) $(CFLAGS) -o $@ test_identity.c ../main/identity.c

$(CLOCK_OUT): test_observation_clock.c ../main/observation_clock.c ../main/observation_clock.h ../main/proto.c ../main/wire.c
	mkdir -p $(dir $@)
	$(CC) $(CFLAGS) -o $@ test_observation_clock.c ../main/observation_clock.c ../main/proto.c ../main/wire.c

.PHONY: test
