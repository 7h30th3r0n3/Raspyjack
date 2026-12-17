#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

enum { SCOUT_UART_IDLE, SCOUT_UART_COMMAND, SCOUT_UART_CLOSED };

/* Experimental single-host bench link. These functions are task-context only. */
void scout_gpio_uart_init(void);
bool scout_gpio_uart_enqueue(const char *line, size_t length, uint32_t serialized_ms);
int scout_gpio_uart_poll(uint32_t now, char *command, size_t capacity, size_t *length);
/* False means the caller must retry before allowing another host to dispatch. */
bool scout_gpio_uart_abort(void);

/* Flow-profile queue ownership. Epoch zero means no GPIO host. A failed
 * snapshot is contention, not an inactive session. Old epochs never enqueue. */
enum { SCOUT_ENQUEUE_STALE = -1, SCOUT_ENQUEUE_BUSY = 0, SCOUT_ENQUEUE_OK = 1 };
bool scout_gpio_uart_epoch(uint32_t *epoch);
int scout_gpio_uart_enqueue_epoch(const char *line, size_t length, uint32_t serialized_ms, uint32_t epoch,
                                  uint32_t native_uncertainty_ms);
