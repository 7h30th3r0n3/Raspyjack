/* Experimental, host-polled Scout link; never included in normal profiles. */
#include "scout_gpio_uart.h"
#include "profile.h"
#if NODE_SCOUT_GPIO_FLOW
#include "scout_flow/scout_poll_v2.h"
#include "scout_backlog.h"
#include "esp_system.h"
typedef qm_sp2_result core_result;
#define core_abort qm_sp2_abort
#define core_tick qm_sp2_tick
#define core_feed qm_sp2_feed
#define core_active qm_sp2_active
#define core_command qm_sp2_take_command
#define RESPONSE_BYTES(r) ((r).frame)
#define SCOUT_REQUEST_BYTES 24
#define SCOUT_REPLY_BYTES 31
#else
#include "scout_poll.h"
typedef qm_sp_result core_result;
#define core_abort qm_sp_abort
#define core_tick qm_sp_tick
#define core_feed qm_sp_feed
#define core_active qm_sp_active
#define core_command qm_sp_take_command
#define RESPONSE_BYTES(r) ((r).wire)
#define SCOUT_REQUEST_BYTES QM_SP_WIRE_BYTES
#define SCOUT_REPLY_BYTES QM_SP_WIRE_BYTES
#endif

#include "driver/gpio.h"
#include "driver/uart.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "esp_timer.h"

#define SCOUT_PORT UART_NUM_1
#define SCOUT_RX 6
#define SCOUT_TX 7
#if NODE_SCOUT_GPIO_FLOW
/* Explicit slow-link experiment; the frozen identity bench is unchanged. */
#define SCOUT_BAUD 38400
#else
#define SCOUT_BAUD 115200
#endif
#define SCOUT_RX_BYTES 512
#define SCOUT_TX_BYTES 256
#define SCOUT_TX_WAIT_MS 50

_Static_assert(SCOUT_REQUEST_BYTES == 24 && SCOUT_REPLY_BYTES <= 31, "One reply must fit the firmware UART ring");

static SemaphoreHandle_t mutex;
static bool ready, attached;
#if !NODE_SCOUT_GPIO_FLOW
static uint32_t generation;
#endif

static bool lock(void)
{
    return mutex && xSemaphoreTake(mutex, pdMS_TO_TICKS(10)) == pdTRUE;
}

static bool quiet(void)
{
    /* Reset detaches the UART output matrix before selecting input mode. No
     * host GPS or display pins are touched. Physical release may add one noisy
     * byte; this is only allowed at the explicit end-of-session boundary. */
    bool ok = gpio_reset_pin(SCOUT_TX) == ESP_OK;
    ok = (gpio_set_direction(SCOUT_TX, GPIO_MODE_INPUT) == ESP_OK) && ok;
    ok = (gpio_set_pull_mode(SCOUT_TX, GPIO_FLOATING) == ESP_OK) && ok;
    attached = false;
    return ok;
}

static int failed(void)
{
    core_abort();
    /* A partial write or timeout may leave an ambiguous reply. Disable this
     * adapter until reboot; do not answer another request or run its command. */
    ready = false;
    quiet();
    return SCOUT_UART_CLOSED;
}

void scout_gpio_uart_init(void)
{
    if (mutex) {
        return;
    }
    mutex = xSemaphoreCreateMutex();
    if (!mutex) {
        return;
    }
#if NODE_SCOUT_GPIO_FLOW
    qm_sp2_init();
    qm_sp2_set_reset_reason((uint8_t)esp_reset_reason());
#else
    qm_sp_init();
#endif
    if (!quiet()) {
        return;
    }
    uart_config_t config = {
        .baud_rate = SCOUT_BAUD,
        .data_bits = UART_DATA_8_BITS,
        .parity = UART_PARITY_DISABLE,
        .stop_bits = UART_STOP_BITS_1,
        .flow_ctrl = UART_HW_FLOWCTRL_DISABLE,
        .source_clk = UART_SCLK_DEFAULT,
    };
    if (uart_driver_install(SCOUT_PORT, SCOUT_RX_BYTES, SCOUT_TX_BYTES, 0, NULL, 0) != ESP_OK) {
        return;
    }
    if (uart_param_config(SCOUT_PORT, &config) != ESP_OK ||
        uart_set_pin(SCOUT_PORT, UART_PIN_NO_CHANGE, SCOUT_RX, UART_PIN_NO_CHANGE, UART_PIN_NO_CHANGE) != ESP_OK) {
        uart_driver_delete(SCOUT_PORT);
        quiet();
        return;
    }
    ready = true;
}

bool scout_gpio_uart_enqueue(const char *line, size_t length, uint32_t serialized_ms)
{
    if (!lock()) {
        return false;
    }
    /* No session means no GPIO consumer, including ordinary detached USB use.
     * Do not count those deliberate non-deliveries as dropped observations. */
    /* HELLO needs ACK + identity + HELLO; STOP needs one ACK. Background
     * observations/status cannot consume these four slots. One logical host
     * command at a time is required; repeated control floods still fail. */
    bool control = line && length >= 3 && line[0] == '@' && line[2] == ',' &&
                   (line[1] == 'A' || line[1] == 'H' || line[1] == 'I' || line[1] == 'Q');
    uint32_t now = (uint32_t)(esp_timer_get_time() / 1000);
    bool ok;
#if NODE_SCOUT_GPIO_FLOW
    control = scout_record_control(line, length);
    ok = !ready || !core_active() ||
         qm_sp2_enqueue((const uint8_t *)line, length, serialized_ms, now, control,
                        qm_sp2_generation(), UINT32_MAX) == QM_SP2_OK;
#else
    ok = !ready || !core_active() ||
              qm_sp_enqueue_reserved((const uint8_t *)line, length, serialized_ms, now, control ? 0 : 4);
#endif
    xSemaphoreGive(mutex);
    return ok;
}

bool scout_gpio_uart_epoch(uint32_t *epoch)
{
    if (!epoch || !lock()) {
        return false;
    }
#if NODE_SCOUT_GPIO_FLOW
    *epoch = ready && core_active() ? qm_sp2_generation() : 0;
    if (*epoch == UINT32_MAX) *epoch = 0; /* Reserved USB route; no generation wrap. */
#else
    *epoch = ready && core_active() ? generation : 0;
#endif
    xSemaphoreGive(mutex);
    return true;
}

int scout_gpio_uart_enqueue_epoch(const char *line, size_t length, uint32_t serialized_ms, uint32_t epoch,
                                  uint32_t native_uncertainty_ms)
{
    if (!lock()) {
        return SCOUT_ENQUEUE_BUSY;
    }
    int accepted = SCOUT_ENQUEUE_STALE;
#if NODE_SCOUT_GPIO_FLOW
    if (epoch && epoch != UINT32_MAX && ready && core_active()) {
        uint32_t now = (uint32_t)(esp_timer_get_time() / 1000);
        qm_sp2_accepted value = qm_sp2_enqueue((const uint8_t *)line, length, serialized_ms, now,
                                             scout_record_control(line, length), epoch, native_uncertainty_ms);
        accepted = value == QM_SP2_OK ? SCOUT_ENQUEUE_OK :
                   value == QM_SP2_FULL ? SCOUT_ENQUEUE_BUSY : SCOUT_ENQUEUE_STALE;
    }
#else
    (void)native_uncertainty_ms; /* The frozen identity bench has no observation-span field. */
    if (epoch && ready && core_active() && generation == epoch) {
        bool control = line && length >= 3 && line[0] == '@' && line[2] == ',' &&
                       (line[1] == 'A' || line[1] == 'H' || line[1] == 'I' || line[1] == 'Q');
        uint32_t now = (uint32_t)(esp_timer_get_time() / 1000);
        accepted = qm_sp_enqueue_reserved((const uint8_t *)line, length, serialized_ms, now,
                                         control ? 0 : 4) ? SCOUT_ENQUEUE_OK : SCOUT_ENQUEUE_BUSY;
    }
#endif
    xSemaphoreGive(mutex);
    return accepted;
}

static int result(core_result response)
{
    if (response.release_tx) {
        if (attached && uart_wait_tx_done(SCOUT_PORT, pdMS_TO_TICKS(SCOUT_TX_WAIT_MS)) != ESP_OK) {
            return failed();
        }
        if (!quiet()) {
            return failed();
        }
        return SCOUT_UART_CLOSED;
    }
    if (!response.emit) {
        return SCOUT_UART_IDLE;
    }
    if (response.length != SCOUT_REPLY_BYTES) {
        return failed();
    }
    if (!attached) {
        /* This branch is reachable only after the transport validated a bounded
         * host request. TX is never attached by boot, enqueue or idle polling. */
        if (uart_set_pin(SCOUT_PORT, SCOUT_TX, SCOUT_RX, UART_PIN_NO_CHANGE, UART_PIN_NO_CHANGE) != ESP_OK) {
            return failed();
        }
        attached = true;
    }
    if (uart_write_bytes(SCOUT_PORT, RESPONSE_BYTES(response), response.length) != (int)response.length ||
        uart_wait_tx_done(SCOUT_PORT, pdMS_TO_TICKS(SCOUT_TX_WAIT_MS)) != ESP_OK) {
        return failed();
    }
    /* Keep TX attached during the bounded lease. Detaching after each frame
     * can inject a release byte between replies on this physical path. */
    return SCOUT_UART_IDLE;
}

int scout_gpio_uart_poll(uint32_t now, char *command, size_t capacity, size_t *length)
{
    if (!command || !length || !lock()) {
        return SCOUT_UART_IDLE;
    }
    *length = 0;
    int state = SCOUT_UART_IDLE;
    if (!ready) {
        goto done;
    }
    state = result(core_tick(now));
    if (state == SCOUT_UART_CLOSED) {
        goto done;
    }
    /* One bounded wire frame per call. The host must wait for its entire reply
     * before sending another request; pipelining or blind retries are invalid. */
    for (size_t i = 0; i < SCOUT_REQUEST_BYTES; ++i) {
        char byte;
        int got = uart_read_bytes(SCOUT_PORT, &byte, 1, 0);
        if (got < 0) {
            state = failed();
            break;
        }
        if (!got) {
            break;
        }
#if !NODE_SCOUT_GPIO_FLOW
        bool was_active = core_active();
#endif
        core_result response = core_feed(byte, now);
#if !NODE_SCOUT_GPIO_FLOW
        if (!was_active && core_active()) {
            ++generation;
            if (!generation || generation == UINT32_MAX) {
                generation = 1;
            }
        }
#endif
        state = result(response);
        if (state == SCOUT_UART_CLOSED) {
            break;
        }
        if (response.emit) {
            if (core_command((uint8_t *)command, capacity, length)) {
                state = SCOUT_UART_COMMAND;
            }
            break;
        }
    }
done:
    xSemaphoreGive(mutex);
    return state;
}

bool scout_gpio_uart_abort(void)
{
    if (!mutex) {
        return true; /* Initialization never armed this GPIO adapter. */
    }
    if (!lock()) {
        return false;
    }
    result(core_abort());
    xSemaphoreGive(mutex);
    return true;
}
