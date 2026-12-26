#include <stdarg.h>
#include <stdio.h>
#include <string.h>

#include "driver/gpio.h"
#include "driver/uart.h"
#include "driver/usb_serial_jtag.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/ringbuf.h"
#include "freertos/semphr.h"
#include "freertos/task.h"

#include "chip.h"
#include "coordination.h"
#include "node.h"
#include "profile.h"
#if NODE_SCOUT_GPIO_POLL_BENCH
#include "scout_gpio_uart.h"
#endif

#define QUEUE_LEN 128
#define RX_BUF 512
#define UART_PORT UART_NUM_0
#define UART_TX CHIP_UART_TX
#define UART_RX CHIP_UART_RX
#define BAUD 921600
#define GPIO_PORT UART_NUM_1
#define GPIO_RX 6
#define GPIO_TX 7
#define GPIO_BAUD 115200
#define HOST_RETRY_MS 500
#define DETAIL_MAX 32
#define LOG_MAX 64
#define RAW_POLL_MS 10

enum { PORT_USB, PORT_UART, PORT_GPIO, PORTS, PORT_UNKNOWN = -1, PORT_SCOUT = -2 };

typedef struct {
    char kind;
    uint32_t t;
#if NODE_OBSERVATION_CLOCK
    uint32_t clock_generation, observation_start, observation_end;
#endif
#if NODE_SCOUT_GPIO_FLOW
    uint32_t epoch, uncertainty;
#endif
    union {
        proto_wifi_t w;
        proto_ble_t b;
        struct {
            char cmd[17];
            char detail[DETAIL_MAX + 1];
            bool ok;
        } a;
        char text[LOG_MAX + 1];
        char coord_token[17];
#if NODE_OBSERVATION_CLOCK
        observation_sample_t clock;
#endif
        wire_cluster_t c;
        wire_node_t n;
        wire_joiner_t j;
    };
} rec_t;

static QueueHandle_t queue;
#if !NODE_SCOUT_GPIO_FLOW
static RingbufHandle_t raw;
#endif
static uint32_t seq;
static volatile int host_port = PORT_UNKNOWN;
static volatile bool writing;
static bool gpio_link;
static TaskHandle_t receiver;
#if NODE_SCOUT_GPIO_FLOW
static QueueHandle_t control_queue;
static SemaphoreHandle_t backlog_lock;
static scout_backlog_t backlog, control_backlog;
#define USB_EPOCH UINT32_MAX
#endif

static int port_write(int port, const char *s, size_t n)
{
    if (port == PORT_USB) {
        if (!usb_serial_jtag_is_connected()) {
            return -1;
        }
        return usb_serial_jtag_write_bytes(s, n, 0) == (int)n;
    }
    if (NODE_SCOUT_BOARD) {
        return -1;
    }
    uart_port_t uart = UART_PORT;
    if (port == PORT_GPIO) {
        if (!gpio_link) {
            return -1;
        }
        uart = GPIO_PORT;
    }
    size_t room = 0;
    if (uart_get_tx_buffer_free_size(uart, &room) != ESP_OK || room < n) {
        return 0;
    }
    return uart_write_bytes(uart, s, n) == (int)n;
}

static void broadcast(const char *s, int n)
{
    if (n <= 0) {
        return;
    }
    for (int port = 0; port < PORTS; port++) {
        uint32_t start = node_ms();
        while (port_write(port, s, n) == 0 && port == host_port &&
               (node.running || node_ms() - start < HOST_RETRY_MS)) {
            vTaskDelay(1);
        }
    }
}

#if !NODE_SCOUT_GPIO_FLOW
static void emit(const char *s, int n)
{
#if NODE_SCOUT_GPIO_POLL_BENCH
    if (n > 0 && !scout_gpio_uart_enqueue(s, (size_t)n, node_ms())) {
        __atomic_add_fetch(&node.dropped, 1, __ATOMIC_RELAXED);
    }
#endif
    broadcast(s, n);
}

static void deliver(const char *line, int n)
{
    if (node.role == ROLE_AIR) {
        if (n > 0) {
            air_line(line, n);
        }
    } else {
        emit(line, n);
    }
}

static void write_rec(const rec_t *r)
{
    char line[PROTO_LINE_MAX + 1];
    int n = -1;
    switch (r->kind) {
    case 'W':
        n = proto_wifi(line, sizeof(line), seq++, node_ms() - r->t, &r->w);
#if NODE_OBSERVATION_CLOCK
        if (n > 0 && r->clock_generation) {
            char timed[PROTO_LINE_MAX + 1];
            int m = node_observation_line(timed, sizeof(timed), r->clock_generation,
                                          r->observation_start, r->observation_end, line, (size_t)n);
            if (m < 0) {
                __atomic_add_fetch(&node.dropped, 1, __ATOMIC_RELAXED);
                return;
            }
            if (m > 0) {
                memcpy(line, timed, (size_t)m + 1);
                n = m;
            }
        }
#endif
        break;
    case 'B':
        n = proto_ble(line, sizeof(line), seq++, node_ms() - r->t, &r->b);
        break;
    case 'A':
        n = proto_ack(line, sizeof(line), seq++, r->a.cmd, r->a.ok, r->a.detail);
        break;
    case 'L':
        n = proto_log(line, sizeof(line), seq++, r->text);
        break;
    case 'S': {
        proto_status_t s;
        node_status(&s);
        n = proto_status(line, sizeof(line), seq++, &s);
        break;
    }
    case 'Q':
        n = node_coord_line(line, sizeof(line), r->coord_token);
        break;
#if NODE_OBSERVATION_CLOCK
    case 'T':
        n = observation_clock_reply(line, sizeof(line), &r->clock);
        break;
#endif
    case 'H': {
        proto_hello_t h;
        node_hello(&h);
        /* Keep identity metadata and HELLO together in one queued record.
         * Neither frame consumes the observation sequence counter. */
        n = proto_identity(line, sizeof(line), &h);
        if (n > 0) {
            deliver(line, n);
        }
        n = proto_hello(line, sizeof(line), &h);
        break;
    }
    case 'C':
        n = wire_cluster_line(line, sizeof(line), seq++, &r->c);
        break;
    case 'N':
        n = wire_node_line(line, sizeof(line), seq++, &r->n);
        break;
    case 'J':
        n = wire_join_line(line, sizeof(line), seq++, &r->j);
        break;
    }
    deliver(line, n);
}

static void drain_raw(void)
{
    size_t n;
    char *s;
    while (raw && (s = xRingbufferReceive(raw, &n, 0))) {
        emit(s, n);
        vRingbufferReturnItem(raw, s);
    }
}

static void tx_task(void *arg)
{
    rec_t r;
    for (;;) {
        bool hub = node.role == ROLE_HUB;
        if (xQueueReceive(queue, &r, hub ? pdMS_TO_TICKS(RAW_POLL_MS) : portMAX_DELAY)) {
            writing = true;
            write_rec(&r);
        }
        if (hub) {
            writing = true;
            drain_raw();
        }
        writing = false;
    }
}
#else
typedef struct {
    char line[2][PROTO_LINE_MAX + 1];
    int length[2];
    unsigned count, next;
    uint32_t at, epoch, uncertainty;
} pending_t;

static void prepare(pending_t *p, const rec_t *r)
{
    memset(p, 0, sizeof(*p));
    p->at = node_ms();
    p->epoch = r->epoch;
    p->uncertainty = r->uncertainty;
    p->count = 1;
    char *line = p->line[0];
    int n = -1;
    switch (r->kind) {
    case 'W': n = proto_wifi(line, PROTO_LINE_MAX + 1, seq++, p->at - r->t, &r->w); break;
    case 'B': n = proto_ble(line, PROTO_LINE_MAX + 1, seq++, p->at - r->t, &r->b); break;
    case 'A': n = proto_ack(line, PROTO_LINE_MAX + 1, seq++, r->a.cmd, r->a.ok, r->a.detail); break;
    case 'L': n = proto_log(line, PROTO_LINE_MAX + 1, seq++, r->text); break;
    case 'S': {
        proto_status_t s;
        node_status(&s);
        n = proto_status(line, PROTO_LINE_MAX + 1, seq++, &s);
        break;
    }
    case 'Q': n = node_coord_line(line, PROTO_LINE_MAX + 1, r->coord_token); break;
    case 'H': {
        proto_hello_t h;
        node_hello(&h);
        n = proto_identity(line, PROTO_LINE_MAX + 1, &h);
        p->length[1] = proto_hello(p->line[1], PROTO_LINE_MAX + 1, &h);
        p->count = 2;
        break;
    }
    case 'C': n = wire_cluster_line(line, PROTO_LINE_MAX + 1, seq++, &r->c); break;
    case 'N': n = wire_node_line(line, PROTO_LINE_MAX + 1, seq++, &r->n); break;
    case 'J': n = wire_join_line(line, PROTO_LINE_MAX + 1, seq++, &r->j); break;
    }
    p->length[0] = n;
}

/* Both the native age and the envelope use this exact serialization instant.
 * Retrying a busy queue never changes the original record or broadcasts it
 * twice. An ended session discards its own pending output visibly. */
static bool send_flow(const char *line, int n, uint32_t at, uint32_t epoch, uint32_t uncertainty)
{
    if (n <= 0) {
        __atomic_add_fetch(&node.dropped, 1, __ATOMIC_RELAXED);
        return true;
    }
    char aged[PROTO_LINE_MAX + 1];
    uint32_t now = node_ms();
    int m = scout_record_age(aged, sizeof(aged), line, (size_t)n, now - at);
    if (m < 0) {
        __atomic_add_fetch(&node.dropped, 1, __ATOMIC_RELAXED);
        return true;
    }
    if (epoch != USB_EPOCH) {
        int accepted = scout_gpio_uart_enqueue_epoch(aged, (size_t)m, now, epoch, uncertainty);
        if (accepted == SCOUT_ENQUEUE_BUSY) {
            return false;
        }
        if (accepted == SCOUT_ENQUEUE_STALE) {
            __atomic_add_fetch(&node.dropped, 1, __ATOMIC_RELAXED);
            return true;
        }
    }
    if (node.role == ROLE_AIR) {
        air_line(aged, m);
    } else {
        broadcast(aged, m);
    }
    return true;
}

static void send_pending(pending_t *p)
{
    while (p->next < p->count && send_flow(p->line[p->next], p->length[p->next], p->at, p->epoch, p->uncertainty)) {
        ++p->next;
    }
}

static bool flow_waiting(void)
{
    xSemaphoreTake(backlog_lock, portMAX_DELAY);
    bool waiting = backlog.used != 0 || control_backlog.used != 0;
    xSemaphoreGive(backlog_lock);
    return waiting;
}

static void drain_flow(void)
{
    static unsigned control_burst;
    scout_record_t record;
    xSemaphoreTake(backlog_lock, portMAX_DELAY);
    scout_backlog_t *selected = control_backlog.used && (control_burst < 4 || !backlog.used)
                                    ? &control_backlog : &backlog;
    bool have = scout_backlog_peek(selected, &record);
    xSemaphoreGive(backlog_lock);
    if (!have || !send_flow(record.line, (int)record.size, record.at, record.epoch, UINT32_MAX)) {
        return;
    }
    xSemaphoreTake(backlog_lock, portMAX_DELAY);
    scout_backlog_pop(selected, record.ticket);
    xSemaphoreGive(backlog_lock);
    if (selected == &control_backlog) {
        if (control_burst < 4) ++control_burst;
    } else {
        control_burst = 0;
    }
}

static void tx_task(void *arg)
{
    /* This FLOW-only worker is the sole owner. Retained lines must survive
     * queue backpressure; static storage keeps both 512-byte buffers off its
     * stack while the nested codec validates a record's exact reconstruction. */
    static pending_t control, observation;
    rec_t r;
    for (;;) {
        writing = true;
        if (control.next == control.count && xQueueReceive(control_queue, &r, 0)) {
            prepare(&control, &r);
        }
        send_pending(&control);
        if (observation.next == observation.count && xQueueReceive(queue, &r, 0)) {
            prepare(&observation, &r);
        }
        send_pending(&observation);
        /* One retained raw head per turn lets local controls run between
         * records. The wire core controls priority at its own record boundary. */
        drain_flow();
        writing = control.next < control.count || observation.next < observation.count;
        vTaskDelay(pdMS_TO_TICKS(RAW_POLL_MS));
    }
}
#endif

typedef struct {
    char buf[PROTO_LINE_MAX + 1];
    size_t len;
    bool skip;
} rx_line_t;

static void rx_bytes(int port, rx_line_t *l, const uint8_t *b, int n)
{
    for (int i = 0; i < n; i++) {
        char c = b[i];
        if (c == '\n' || c == '\r') {
            if (!l->skip && l->len) {
                if (l->buf[0] == '#') {
                    host_port = port;
                }
                node_line(l->buf, l->len);
            }
            l->len = 0;
            l->skip = false;
        } else if (l->len < PROTO_LINE_MAX) {
            l->buf[l->len++] = c;
        } else {
            l->skip = true;
        }
    }
}

#if NODE_SCOUT_GPIO_POLL_BENCH
static bool scout_command_ok(const char *line, size_t n)
{
    if (!line || n < 7 || n > PROTO_LINE_MAX || line[n - 1] != '\n' || line[n - 4] != '*') {
        return false;
    }
    for (size_t i = 0; i + 1 < n; ++i) {
        if ((unsigned char)line[i] < 32 || (unsigned char)line[i] > 126) {
            return false;
        }
    }
    if (memchr(line, '*', n) != line + n - 4) {
        return false;
    }
    proto_cmd_t c;
    if (proto_parse(line, n, &c) != PROTO_CMD || c.argc > PROTO_ARGS_MAX) {
        return false;
    }
    if (strcmp(c.name, "TO") == 0) {
        if (c.argc >= 2 && strcmp(c.argv[1], "COORD") == 0) {
            proto_cmd_t remote = c;
            remote.argc -= 2;
            for (int i = 0; i < remote.argc; ++i) {
                remote.argv[i] = c.argv[i + 2];
            }
            return coord_args(&remote);
        }
        return c.argc >= 2 && (strcmp(c.argv[1], "HELLO") == 0 || strcmp(c.argv[1], "PLAN") == 0);
    }
    if (strcmp(c.name, "COORD") == 0) {
        return coord_args(&c);
    }
    static const char *const allowed[] = {"HELLO", "PLAN", "START", "STOP", "HUB", "USB", "PAIR", "ADMIT", "FORGET"};
    for (size_t i = 0; i < sizeof(allowed) / sizeof(allowed[0]); ++i) {
        if (strcmp(c.name, allowed[i]) == 0) {
            return true;
        }
    }
    return false;
}

static bool scout_usb_takeover(void)
{
    /* Stop the old GPIO owner's radio immediately, even if the bounded mutex
     * attempt must be retried. Existing USB-owned scanning is left intact. */
    if (host_port == PORT_SCOUT) {
        node_run(false);
        host_port = PORT_UNKNOWN;
    }
    return scout_gpio_uart_abort();
}
#endif

static void rx_task(void *arg)
{
    static rx_line_t lines[PORTS];
    uint8_t b[64];
#if NODE_SCOUT_GPIO_POLL_BENCH
    int usb_pending = 0;
#endif
    for (;;) {
        int got = 0, n;
#if NODE_SCOUT_GPIO_POLL_BENCH
        if (usb_pending <= 0) {
            usb_pending = usb_serial_jtag_read_bytes(b, sizeof(b), 0);
        }
        n = usb_pending;
#else
        n = usb_serial_jtag_read_bytes(b, sizeof(b), 0);
#endif
        if (n > 0) {
#if NODE_SCOUT_GPIO_POLL_BENCH
            if (!scout_usb_takeover()) {
                /* Retain these USB bytes without dispatch or GPIO polling
                 * until the previous transport is synchronously disarmed. */
                vTaskDelay(1);
                continue;
            }
            usb_pending = 0;
#endif
            rx_bytes(PORT_USB, &lines[PORT_USB], b, n);
            got += n;
        }
        n = NODE_SCOUT_BOARD ? 0 : uart_read_bytes(UART_PORT, b, sizeof(b), 0);
        if (n > 0) {
            rx_bytes(PORT_UART, &lines[PORT_UART], b, n);
            got += n;
        }
        if (gpio_link) {
            n = uart_read_bytes(GPIO_PORT, b, sizeof(b), 0);
            if (n > 0) {
                rx_bytes(PORT_GPIO, &lines[PORT_GPIO], b, n);
                got += n;
            }
        }
#if NODE_SCOUT_GPIO_POLL_BENCH
        char command[PROTO_LINE_MAX + 1];
        size_t length;
        int state = scout_gpio_uart_poll(node_ms(), command, PROTO_LINE_MAX, &length);
        if (state == SCOUT_UART_COMMAND) {
            if (scout_command_ok(command, length)) {
                host_port = PORT_SCOUT;
                node_line(command, length);
            } else {
                uplink_ack("GPIO", false, "bench-command");
            }
            got++;
        } else if (state == SCOUT_UART_CLOSED && host_port == PORT_SCOUT) {
            node_run(false);
            host_port = PORT_UNKNOWN;
        }
#endif
        if (!got) {
            vTaskDelay(pdMS_TO_TICKS(10));
        }
    }
}

static void gpio_init(size_t tx_buf, const uart_config_t *cfg)
{
    uart_config_t gpio = *cfg;
    gpio.baud_rate = GPIO_BAUD;
    if (uart_driver_install(GPIO_PORT, RX_BUF, tx_buf, 0, NULL, 0) != ESP_OK) {
        return;
    }
    if (uart_param_config(GPIO_PORT, &gpio) != ESP_OK ||
        uart_set_pin(GPIO_PORT, GPIO_TX, GPIO_RX, UART_PIN_NO_CHANGE, UART_PIN_NO_CHANGE) != ESP_OK) {
        uart_driver_delete(GPIO_PORT);
        return;
    }
    gpio_set_pull_mode(GPIO_RX, GPIO_PULLUP_ONLY);
    gpio_link = true;
}

void uplink_init(size_t tx_buf, bool gpio)
{
    usb_serial_jtag_driver_config_t usb = {.tx_buffer_size = tx_buf, .rx_buffer_size = RX_BUF};
    ESP_ERROR_CHECK(usb_serial_jtag_driver_install(&usb));
    uart_config_t cfg = {
        .baud_rate = BAUD,
        .data_bits = UART_DATA_8_BITS,
        .parity = UART_PARITY_DISABLE,
        .stop_bits = UART_STOP_BITS_1,
        .flow_ctrl = UART_HW_FLOWCTRL_DISABLE,
        .source_clk = UART_SCLK_DEFAULT,
    };
    if (!NODE_SCOUT_BOARD) {
        ESP_ERROR_CHECK(uart_driver_install(UART_PORT, RX_BUF, tx_buf, 0, NULL, 0));
        ESP_ERROR_CHECK(uart_param_config(UART_PORT, &cfg));
        ESP_ERROR_CHECK(uart_set_pin(UART_PORT, UART_TX, UART_RX, UART_PIN_NO_CHANGE, UART_PIN_NO_CHANGE));
    }
    if (gpio && !NODE_SCOUT_BOARD) {
        gpio_init(tx_buf, &cfg);
    }
#if NODE_SCOUT_GPIO_POLL_BENCH
    scout_gpio_uart_init();
#endif
    queue = xQueueCreate(QUEUE_LEN, sizeof(rec_t));
#if !NODE_SCOUT_GPIO_FLOW
    raw = xRingbufferCreate(tx_buf, RINGBUF_TYPE_NOSPLIT);
    assert(queue && raw);
#else
    assert(queue);
#endif
#if NODE_SCOUT_GPIO_FLOW
    control_queue = xQueueCreate(16, sizeof(rec_t));
    backlog_lock = xSemaphoreCreateMutex();
    scout_backlog_init(&backlog);
    scout_backlog_init(&control_backlog);
    assert(control_queue && backlog_lock);
#endif
    ESP_ERROR_CHECK(xTaskCreate(tx_task, "uplink", 4096, NULL, 5, NULL) == pdPASS ? ESP_OK : ESP_ERR_NO_MEM);
}

void uplink_start(void)
{
    if (!receiver) {
        ESP_ERROR_CHECK(xTaskCreate(rx_task, "cmd", 6144, NULL, 6, &receiver) == pdPASS ? ESP_OK : ESP_ERR_NO_MEM);
    }
}

static bool put(const rec_t *r, TickType_t wait)
{
#if NODE_SCOUT_GPIO_FLOW
    rec_t owned = *r;
    if (!uplink_raw_epoch(&owned.epoch)) {
        __atomic_add_fetch(&node.dropped, 1, __ATOMIC_RELAXED);
        return false;
    }
    QueueHandle_t target = r->kind == 'A' || r->kind == 'H' || r->kind == 'Q' ? control_queue : queue;
    if (xQueueSend(target, &owned, wait) == pdTRUE) {
#else
    if (xQueueSend(queue, r, wait) == pdTRUE) {
#endif
        return true;
    }
    __atomic_add_fetch(&node.dropped, 1, __ATOMIC_RELAXED);
    return false;
}

bool uplink_wifi(const proto_wifi_t *w, uint32_t t, TickType_t wait)
{
    rec_t r = {.kind = 'W', .t = t, .w = *w};
#if NODE_SCOUT_GPIO_FLOW
    r.uncertainty = UINT32_MAX; /* Callers without an explicit scan interval stay unplaced. */
#endif
    return put(&r, wait);
}

#if NODE_OBSERVATION_CLOCK
bool uplink_wifi_observation(const proto_wifi_t *w, uint32_t start, uint32_t end,
                             uint32_t generation, bool known, TickType_t wait)
{
    uint32_t span = end - start;
    rec_t r = {.kind = 'W', .t = start + span / 2, .w = *w,
               .observation_start = start, .observation_end = end,
               .clock_generation = known && span < UINT32_C(0x80000000) ? generation : 0};
    return put(&r, wait);
}

void uplink_clock(const observation_sample_t *sample)
{
    rec_t r = {.kind = 'T', .clock = *sample};
    /* A correlated sample should not wait behind a full observation batch.
     * Keep the existing capacity and every admitted observation intact. */
    if (xQueueSendToFront(queue, &r, 0) == pdTRUE) {
        if (node.role == ROLE_AIR) {
            air_clock_queued();
        }
    } else {
        __atomic_add_fetch(&node.dropped, 1, __ATOMIC_RELAXED);
    }
}
#endif

#if NODE_SCOUT_GPIO_FLOW
bool uplink_wifi_interval(const proto_wifi_t *w, uint32_t start, uint32_t end, TickType_t wait)
{
    uint32_t span = end - start;
    rec_t r = {.kind = 'W', .t = start + span / 2, .w = *w};
    r.uncertainty = span < UINT32_MAX / 2 ? span / 2 + (span & 1u) + 1u : UINT32_MAX;
    return put(&r, wait);
}
#endif

bool uplink_ble(const proto_ble_t *b, uint32_t t, TickType_t wait)
{
    rec_t r = {.kind = 'B', .t = t, .b = *b};
#if NODE_SCOUT_GPIO_FLOW
    r.uncertainty = UINT32_MAX; /* NimBLE callback time has no bounded controller receive age. */
#endif
    return put(&r, wait);
}

void uplink_ack(const char *cmd, bool ok, const char *detail)
{
    rec_t r = {.kind = 'A'};
    snprintf(r.a.cmd, sizeof(r.a.cmd), "%s", cmd);
    snprintf(r.a.detail, sizeof(r.a.detail), "%s", detail ? detail : "");
    r.a.ok = ok;
    put(&r, pdMS_TO_TICKS(100));
}

void uplink_log(const char *fmt, ...)
{
    rec_t r = {.kind = 'L'};
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(r.text, sizeof(r.text), fmt, ap);
    va_end(ap);
    put(&r, pdMS_TO_TICKS(100));
}

void uplink_hello(void)
{
    rec_t r = {.kind = 'H'};
    put(&r, pdMS_TO_TICKS(100));
}

void uplink_status(void)
{
    rec_t r = {.kind = 'S'};
    put(&r, pdMS_TO_TICKS(100));
}

void uplink_coord(const char *token)
{
    rec_t r = {.kind = 'Q'};
    snprintf(r.coord_token, sizeof(r.coord_token), "%s", token);
    put(&r, pdMS_TO_TICKS(100));
}

void uplink_flush(uint32_t ms)
{
    uint32_t start = node_ms();
    UBaseType_t raw_left = 0;
    do {
#if !NODE_SCOUT_GPIO_FLOW
        vRingbufferGetInfo(raw, NULL, NULL, NULL, NULL, &raw_left);
#endif
        if (!uxQueueMessagesWaiting(queue) && !raw_left && !writing
#if NODE_SCOUT_GPIO_FLOW
            && !uxQueueMessagesWaiting(control_queue) && !flow_waiting()
#endif
        ) {
            break;
        }
        vTaskDelay(1);
    } while (node_ms() - start < ms);
    if (!NODE_SCOUT_BOARD) {
        uart_wait_tx_done(UART_PORT, pdMS_TO_TICKS(50));
    }
    if (gpio_link) {
        uart_wait_tx_done(GPIO_PORT, pdMS_TO_TICKS(50));
    }
    usb_serial_jtag_wait_tx_done(pdMS_TO_TICKS(50));
    vTaskDelay(pdMS_TO_TICKS(20));
}

void uplink_raw(const char *line, size_t n)
{
#if NODE_SCOUT_GPIO_FLOW
    /* Compatibility path for peers without reliable native batch ACKs. */
    uint32_t epoch;
    bool ok = uplink_raw_epoch(&epoch);
    if (ok) {
        xSemaphoreTake(backlog_lock, portMAX_DELAY);
        scout_backlog_t *target = scout_record_control(line, n) ? &control_backlog : &backlog;
        ok = scout_backlog_push_one(target, line, n, node_ms(), epoch);
        xSemaphoreGive(backlog_lock);
    }
    if (!ok) {
        __atomic_add_fetch(&node.dropped, 1, __ATOMIC_RELAXED);
    }
#else
    if (xRingbufferSend(raw, line, n, 0) != pdTRUE) {
        __atomic_add_fetch(&node.dropped, 1, __ATOMIC_RELAXED);
    }
#endif
}

bool uplink_raw_fits(size_t need)
{
#if NODE_SCOUT_GPIO_FLOW
    xSemaphoreTake(backlog_lock, portMAX_DELAY);
    bool fits = need <= scout_backlog_space(&backlog);
    xSemaphoreGive(backlog_lock);
    return fits;
#else
    UBaseType_t waiting = 0;
    vRingbufferGetInfo(raw, NULL, NULL, NULL, NULL, &waiting);
    return !waiting || need <= xRingbufferGetCurFreeSize(raw);
#endif
}

#if NODE_SCOUT_GPIO_FLOW
bool uplink_raw_epoch(uint32_t *epoch)
{
    if (host_port != PORT_SCOUT) {
        *epoch = USB_EPOCH;
        return true;
    }
    return scout_gpio_uart_epoch(epoch) && *epoch != 0;
}

bool uplink_raw_accept(scout_visit_fn visit, void *source, uint32_t epoch)
{
    uint32_t current;
    if (!uplink_raw_epoch(&current) || current != epoch) {
        return false;
    }
    xSemaphoreTake(backlog_lock, portMAX_DELAY);
    /* The immutable radio frame is already retained by the caller. Visit it
     * twice under this lock instead of allocating two additional8KB copies. */
    bool accepted = scout_backlog_accept(&backlog, &control_backlog, visit, source);
    xSemaphoreGive(backlog_lock);
    return accepted;
}
#endif

void uplink_cluster(const wire_cluster_t *c)
{
    rec_t r = {.kind = 'C', .c = *c};
    put(&r, pdMS_TO_TICKS(100));
}

void uplink_node(const wire_node_t *n)
{
    rec_t r = {.kind = 'N', .n = *n};
    put(&r, pdMS_TO_TICKS(100));
}

void uplink_join(const wire_joiner_t *j)
{
    rec_t r = {.kind = 'J', .j = *j};
    put(&r, pdMS_TO_TICKS(100));
}
