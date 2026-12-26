#include <stdio.h>
#include <string.h>

#include "driver/gpio.h"
#include "driver/usb_serial_jtag.h"
#include "esp_chip_info.h"
#include "esp_efuse.h"
#include "esp_efuse_table.h"
#include "esp_flash.h"
#include "esp_mac.h"
#include "esp_random.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "nvs.h"
#include "nvs_flash.h"
#include "soc/soc.h"
#if CONFIG_IDF_TARGET_ESP32C5 || CONFIG_IDF_TARGET_ESP32C6
#include "soc/lp_aon_reg.h"
#else
#include "soc/rtc_cntl_reg.h"
#endif
#if CONFIG_SPIRAM
#include "esp_psram.h"
#endif

#include "chip.h"
#include "identity.h"
#include "coordination.h"
#include "node.h"
#include "profile.h"

#define STATUS_MS 2000
#define HELLO_IDLE_MS 10000
#define HELLO_RUN_MS 30000

node_t node = {.lock = portMUX_INITIALIZER_UNLOCKED};

static char node_id[13];
static char legacy_node_id[13];
static char stored_cc[3] = "01";
static bool have_plan;
static volatile uint32_t last_host;
static volatile bool host_seen;
static proto_led_t led_cfg;
static bool button_on;
static wire_button_t button;
static unsigned flash_mb, psram_mb;
static const char *board = CHIP_NAME;
static coord_t coordination;
#if NODE_OBSERVATION_CLOCK
static observation_clock_t observation_clock;
static uint8_t observation_role;

static void reset_observation_clock(void)
{
    portENTER_CRITICAL(&node.lock);
    observation_clock_reset(&observation_clock);
    portEXIT_CRITICAL(&node.lock);
}

uint32_t node_observation_generation(void)
{
    portENTER_CRITICAL(&node.lock);
    uint32_t generation = observation_clock.session[0] && observation_role == node.role ?
                          observation_clock.generation : 0;
    portEXIT_CRITICAL(&node.lock);
    return generation;
}

int node_observation_line(char *out, size_t cap, uint32_t generation, uint32_t start, uint32_t end,
                          const char *native, size_t length)
{
    observation_clock_t state;
    portENTER_CRITICAL(&node.lock);
    state = observation_clock;
    if (observation_role != node.role) {
        state.session[0] = 0;
    }
    portEXIT_CRITICAL(&node.lock);
    return observation_clock_envelope(out, cap, &state, generation, start, end, native, length);
}
#endif

uint32_t node_ms(void)
{
    return (uint32_t)(esp_timer_get_time() / 1000);
}

void node_plan(proto_plan_t *out)
{
    portENTER_CRITICAL(&node.lock);
    *out = node.plan;
    portEXIT_CRITICAL(&node.lock);
}

void node_scan_plan(proto_plan_t *out, uint32_t *generation, uint32_t *plan_generation)
{
    portENTER_CRITICAL(&node.lock);
    *out = node.plan;
    *generation = node.gen;
    *plan_generation = node.plan_gen;
    portEXIT_CRITICAL(&node.lock);
}

bool node_wifi_allowed(void)
{
    portENTER_CRITICAL(&node.lock);
    bool allowed = node.role != ROLE_AIR || coord_wifi_allowed(&coordination, node_ms());
    portEXIT_CRITICAL(&node.lock);
    return allowed;
}

int node_coord_line(char *out, size_t cap, const char *token)
{
    coord_t state;
    proto_plan_t plan;
    unsigned role;
    bool running, idle;
    portENTER_CRITICAL(&node.lock);
    state = coordination;
    plan = node.plan;
    role = node.role;
    running = node.running;
    /* An in-flight batch of this exact generation already owns the current
     * plan. Only an older batch prevents a new plan's receipt. */
    idle = !node.wifi_active || node.wifi_generation == node.gen;
    portEXIT_CRITICAL(&node.lock);
    return coord_line(out, cap, &state, token, &plan, role, running, idle, node_ms());
}

bool node_scan_begin(uint32_t generation)
{
    portENTER_CRITICAL(&node.lock);
    bool allowed = !node.wifi_active && node.running && node.gen == generation &&
                   (node.role != ROLE_AIR || coord_wifi_allowed(&coordination, node_ms()));
    if (allowed) {
        node.wifi_active = true;
        node.wifi_generation = generation;
    }
    portEXIT_CRITICAL(&node.lock);
    return allowed;
}

void node_scan_end(void)
{
    portENTER_CRITICAL(&node.lock);
    node.wifi_active = false;
    portEXIT_CRITICAL(&node.lock);
}

void node_hello(proto_hello_t *h)
{
    esp_chip_info_t chip;
    esp_chip_info(&chip);
    proto_plan_t p;
    node_plan(&p);
    memset(h, 0, sizeof(*h));
    memcpy(h->id, node_id, sizeof(h->id));
    memcpy(h->legacy_id, legacy_node_id, sizeof(h->legacy_id));
    h->fw = NODE_FW;
    h->rev_major = chip.revision / 100;
    h->rev_minor = chip.revision % 100;
    h->flash_mb = flash_mb;
    h->psram_mb = psram_mb;
    h->board = board;
    h->caps = node.no_ble ? CHIP_CAPS "+espnow+coord1" : CHIP_CAPS "+ble+espnow+coord1";
#if NODE_OBSERVATION_CLOCK
    h->caps = node.no_ble ? CHIP_CAPS "+espnow+coord1+obsclock1" : CHIP_CAPS "+ble+espnow+coord1+obsclock1";
#endif
#if NODE_SCOUT_GPIO_FLOW
    h->caps = node.no_ble ? CHIP_CAPS "+espnow+gpio-flow2+coord1" : CHIP_CAPS "+ble+espnow+gpio-flow2+coord1";
#endif
    memcpy(h->country, p.country, 3);
    h->plan = p.version;
    h->running = node.running;
}

void node_status(proto_status_t *s)
{
    s->uptime = node_ms();
    s->sweeps = node.sweeps;
    s->last_sweep = node.last_sweep;
    s->networks = node.networks;
    s->devices = node.devices;
    s->dropped = node.dropped;
    s->plan = node.plan.version;
    s->heap = esp_get_free_heap_size();
    s->running = node.running;
}

static nvs_handle_t store(void)
{
    nvs_handle_t h = 0;
    return nvs_open("qm", NVS_READWRITE, &h) == ESP_OK ? h : 0;
}

bool node_save(const char *key, const void *d, size_t n)
{
    nvs_handle_t h = store();
    if (!h) {
        return false;
    }
    bool ok = nvs_set_blob(h, key, d, n) == ESP_OK && nvs_commit(h) == ESP_OK;
    nvs_close(h);
    return ok;
}

size_t node_load(const char *key, void *d, size_t cap)
{
    nvs_handle_t h = store();
    size_t n = cap;
    if (!h) {
        return 0;
    }
    if (nvs_get_blob(h, key, d, &n) != ESP_OK) {
        n = 0;
    }
    nvs_close(h);
    return n;
}

void node_erase(const char *key)
{
    nvs_handle_t h = store();
    if (h) {
        nvs_erase_key(h, key);
        nvs_commit(h);
        nvs_close(h);
    }
}

static void load(proto_led_t *led)
{
    memset(led, 0, sizeof(*led));
    nvs_handle_t h = store();
    if (!h) {
        return;
    }
    size_t n = sizeof(stored_cc);
    char cc[3];
    if (nvs_get_str(h, "cc", cc, &n) == ESP_OK && proto_country_ok(cc)) {
        memcpy(stored_cc, cc, 3);
    }
    uint8_t kind = 0, gpio = 0, al = 0;
    if (nvs_get_u8(h, "led_kind", &kind) == ESP_OK && kind <= LED_WS2812) {
        nvs_get_u8(h, "led_gpio", &gpio);
        nvs_get_u8(h, "led_low", &al);
        if (kind != LED_NONE && !proto_led_pin_ok(gpio)) {
            kind = LED_NONE;
            gpio = 0;
        }
        led->kind = kind;
        led->gpio = gpio;
        led->active_low = al;
    }
    nvs_close(h);
}

static void save_country(const char *cc)
{
    if (strcmp(cc, stored_cc) == 0) {
        return;
    }
    memcpy(stored_cc, cc, 3);
    nvs_handle_t h = store();
    if (h) {
        nvs_set_str(h, "cc", cc);
        nvs_commit(h);
        nvs_close(h);
    }
}

static bool save_led(const proto_led_t *l)
{
    nvs_handle_t h = store();
    if (!h) {
        return false;
    }
    bool ok = nvs_set_u8(h, "led_kind", l->kind) == ESP_OK && nvs_set_u8(h, "led_gpio", l->gpio) == ESP_OK &&
              nvs_set_u8(h, "led_low", l->active_low) == ESP_OK && nvs_commit(h) == ESP_OK;
    nvs_close(h);
    return ok;
}

static void set_plan(const proto_plan_t *p)
{
    portENTER_CRITICAL(&node.lock);
#if NODE_OBSERVATION_CLOCK
    observation_clock_reset(&observation_clock);
#endif
    node.plan = *p;
    node.plan_gen++;
    node.gen++;
    node.networks = node.devices = 0;
    portEXIT_CRITICAL(&node.lock);
}

static void start(void)
{
#if NODE_OBSERVATION_CLOCK
    reset_observation_clock();
#endif
    if (!have_plan) {
        proto_plan_t p;
        proto_default_plan(&p, stored_cc);
        set_plan(&p);
    } else {
        node.gen++;
        node.networks = node.devices = 0;
    }
    node.sweeps = 0;
    node.last_sweep = 0;
    node.running = true;
    if (node.role != ROLE_HUB) {
        ble_set(node.plan.ble);
        scan_wake();
    }
}

static void stop(void)
{
    node.running = false;
#if NODE_OBSERVATION_CLOCK
    reset_observation_clock();
#endif
    ble_set(false);
    scan_stop();
}

void node_run(bool on)
{
    if (on && !node.running) {
        start();
    } else if (!on && node.running) {
        stop();
    }
}

static void button_setup(void)
{
    if (NODE_SCOUT_BOARD) {
        button_on = false;
        return;
    }
    memset(&button, 0, sizeof(button));
    button_on = !(led_cfg.kind != LED_NONE && led_cfg.gpio == CHIP_BUTTON);
    if (button_on) {
        gpio_config_t io = {.pin_bit_mask = 1ULL << CHIP_BUTTON, .mode = GPIO_MODE_INPUT, .pull_up_en = 1};
        button_on = gpio_config(&io) == ESP_OK;
    }
}

static void button_poll(uint32_t now)
{
    if (!NODE_SCOUT_BOARD && button_on && wire_button(&button, gpio_get_level(CHIP_BUTTON), now)) {
        air_unpair();
        uplink_log("wireless: pairing cleared");
    }
}

static void restart(bool download)
{
    stop();
    uplink_flush(300);
    if (download) {
#if CONFIG_IDF_TARGET_ESP32C5
        REG_SET_FIELD(LP_AON_SYS_CFG_REG, LP_AON_FORCE_DOWNLOAD_BOOT, 1);
#elif CONFIG_IDF_TARGET_ESP32C6
        REG_SET_BIT(LP_AON_SYS_CFG_REG, LP_AON_FORCE_DOWNLOAD_BOOT);
#else
        REG_SET_BIT(RTC_CNTL_OPTION1_REG, RTC_CNTL_FORCE_DOWNLOAD_BOOT);
#endif
    }
    esp_restart();
}

static const char *hub_command(const proto_cmd_t *c, char *detail, size_t cap)
{
    uint8_t mac[6];
    const char *err;
    if (node.role != ROLE_HUB) {
        return "role";
    }
    if (strcmp(c->name, "PAIR") == 0) {
        unsigned s;
        if (!(err = wire_pair_args(c, &s)) && !(err = hub_pair(s))) {
            snprintf(detail, cap, "%u", s);
        }
        return err;
    }
    if (strcmp(c->name, "TO") == 0) {
        char line[WIRE_CMD_MAX];
        if (!(err = wire_to_args(c, mac, line, sizeof(line))) && !(err = hub_to(mac, line))) {
            wire_hexid(mac, detail);
        }
        return err;
    }
    if (c->argc != 1 || wire_id(c->argv[0], mac)) {
        return "node";
    }
    err = c->name[0] == 'A' ? hub_admit(mac) : hub_forget(mac);
    if (!err) {
        wire_hexid(mac, detail);
    }
    return err;
}

static void command(proto_cmd_t *c, bool remote)
{
    char detail[16] = "";
    const char *err = NULL;
    if (remote && !wire_remote_ok(c->name)) {
        err = "air";
    } else if (strcmp(c->name, "HELLO") == 0) {
        uplink_ack(c->name, true, "");
        uplink_hello();
        if (node.role == ROLE_HUB) {
            hub_report();
        }
        return;
    } else if (strcmp(c->name, "PLAN") == 0) {
        proto_plan_t p;
        if (node.role == ROLE_HUB) {
            err = "hub";
        } else if (!(err = proto_plan(c, &p))) {
#if !CONFIG_IDF_TARGET_ESP32C5
            if (p.ch5 != 1) {
                uplink_ack(c->name, false, "band");
                return;
            }
#endif
            set_plan(&p);
            have_plan = true;
            save_country(p.country);
            if (node.running) {
                ble_set(p.ble);
            }
            snprintf(detail, sizeof(detail), "%lu", (unsigned long)p.version);
        }
    }
#if NODE_OBSERVATION_CLOCK
    else if (strcmp(c->name, "CLOCK") == 0) {
        observation_sample_t sample;
        portENTER_CRITICAL(&node.lock);
        bool accepted = observation_clock_request(&observation_clock, c, node_ms(), &sample);
        if (accepted) {
            observation_role = node.role;
        }
        portEXIT_CRITICAL(&node.lock);
        if (accepted) {
            uplink_clock(&sample); /* The sample is frozen before any output queue. */
        } else {
            uplink_ack(c->name, false, "args");
        }
        return;
    }
#endif
    else if (strcmp(c->name, "COORD") == 0) {
        char token[17];
        portENTER_CRITICAL(&node.lock);
        err = coord_request(&coordination, c, node_ms(), node.plan.version, node.role == ROLE_AIR, token);
        portEXIT_CRITICAL(&node.lock);
        if (token[0]) {
            uplink_coord(token);
        }
        if (!err) {
            scan_wake();
        }
        return; /* @Q is the correlated result; no uncorrelated observation ACK. */
    } else if (strcmp(c->name, "START") == 0) {
        start();
    } else if (strcmp(c->name, "STOP") == 0) {
        stop();
    } else if (strcmp(c->name, "IDENT") == 0) {
        unsigned s;
        if (!(err = proto_ident(c, &s))) {
            led_ident(s);
            snprintf(detail, sizeof(detail), "%u", s);
        }
    } else if (strcmp(c->name, "LED") == 0) {
        proto_led_t l;
        if (!(err = proto_led(c, &l))) {
            if (save_led(&l)) {
                led_config(&l);
                led_cfg = l;
                button_setup();
            } else {
                err = "storage";
            }
        }
    } else if (strcmp(c->name, "HUB") == 0) {
#if NODE_OBSERVATION_CLOCK
        reset_observation_clock();
#endif
        uint8_t home, key[WIRE_KEY];
        if (!(err = wire_hub_args(c, &home, key)) && !(err = hub_begin(home, key))) {
            snprintf(detail, sizeof(detail), "%u", home);
        }
        memset(key, 0, sizeof(key));
    } else if (strcmp(c->name, "USB") == 0) {
#if NODE_OBSERVATION_CLOCK
        reset_observation_clock();
#endif
        if (node.role == ROLE_HUB) {
            node_run(false);
            hub_end();
        }
    } else if (strcmp(c->name, "UNPAIR") == 0) {
        air_unpair();
    } else if (strcmp(c->name, "AIR") == 0) {
#if NODE_OBSERVATION_CLOCK
        reset_observation_clock();
#endif
        if (node.role == ROLE_HUB) {
            node_run(false);
            hub_end();
        }
        uplink_ack(c->name, true, "");
        uplink_flush(300);
        air_begin();
        return;
    } else if (strcmp(c->name, "PAIR") == 0 || strcmp(c->name, "ADMIT") == 0 || strcmp(c->name, "FORGET") == 0 ||
               strcmp(c->name, "TO") == 0) {
        err = hub_command(c, detail, sizeof(detail));
    } else if (strcmp(c->name, "REBOOT") == 0 && remote) {
        uplink_ack(c->name, true, "");
        air_reboot();
        return;
    } else if (strcmp(c->name, "BOOTLOADER") == 0 || strcmp(c->name, "REBOOT") == 0) {
        uplink_ack(c->name, true, "");
        restart(c->name[0] == 'B');
        return;
    } else {
        err = "unknown";
    }
    uplink_ack(c->name, !err, err ? err : detail);
    if (!err && (strcmp(c->name, "HUB") == 0 || strcmp(c->name, "PAIR") == 0)) {
        hub_report();
    }
}

void node_line(const char *line, size_t n)
{
    proto_cmd_t c;
    proto_parse_t r = proto_parse(line, n, &c);
    if (r == PROTO_IGNORE) {
        return;
    }
    host_seen = true;
    last_host = node_ms();
    air_end();
    if (r == PROTO_BADSUM) {
        uplink_ack(c.name, false, "checksum");
        return;
    }
    command(&c, false);
}

void node_remote(const char *line, size_t n)
{
    proto_cmd_t c;
    if (proto_parse(line, n, &c) == PROTO_CMD) {
        command(&c, true);
    }
}

static int read_identity_mac(node_mac_field_t field, uint8_t *destination,
                             size_t length, void *context)
{
    (void)context;
    esp_mac_type_t type;
    switch (field) {
    case NODE_MAC_FACTORY:
        type = ESP_MAC_EFUSE_FACTORY;
        break;
    case NODE_MAC_EXTENSION:
        type = ESP_MAC_EFUSE_EXT;
        break;
    default:
        return ESP_ERR_INVALID_ARG;
    }
    if (esp_mac_addr_len_get(type) != length) {
        return ESP_ERR_INVALID_SIZE;
    }
    return esp_read_mac(destination, type);
}

static void identify(void)
{
    node_identity_t identity;
    int read_error = ESP_OK;
#if SOC_IEEE802154_SUPPORTED
    const bool ieee802154 = true;
#else
    const bool ieee802154 = false;
#endif
    node_identity_result_t result = node_identity_load(&identity, ieee802154,
                                                       read_identity_mac, NULL, &read_error);
    if (result != NODE_IDENTITY_OK) {
        ESP_ERROR_CHECK(read_error ? read_error : ESP_ERR_INVALID_MAC);
        /* ESP_ERROR_CHECK may be disabled in release configurations. Never
         * advertise a zero/partial identity if the factory read failed. */
        esp_system_abort("Cannot read node identity");
    }
    memcpy(node_id, identity.factory_id, sizeof(node_id));
    memcpy(legacy_node_id, identity.legacy_id, sizeof(legacy_node_id));
    uint32_t size = 0;
    if (esp_flash_get_physical_size(NULL, &size) == ESP_OK) {
        flash_mb = size >> 20;
    }
#if CONFIG_SPIRAM
    if (esp_psram_is_initialized()) {
        psram_mb = esp_psram_get_size() >> 20;
    }
#endif
#if CONFIG_IDF_TARGET_ESP32C5
    uint8_t in_package = 0;
    esp_efuse_read_field_blob(ESP_EFUSE_FLASH_CAP, &in_package, 3);
    if (flash_mb >= 8) {
        board = "c5-8mb";
    } else if (flash_mb == 4 && psram_mb == 0 && in_package) {
        board = "stamp-c5";
    }
#endif
}

static const char *crash_name(esp_reset_reason_t r)
{
    switch (r) {
    case ESP_RST_PANIC:
        return "panic";
    case ESP_RST_INT_WDT:
    case ESP_RST_TASK_WDT:
    case ESP_RST_WDT:
        return "watchdog";
    case ESP_RST_BROWNOUT:
        return "brownout";
    case ESP_RST_CPU_LOCKUP:
        return "lockup";
    default:
        return NULL;
    }
}

void app_main(void)
{
    coord_init(&coordination, esp_random());
#if NODE_OBSERVATION_CLOCK
    observation_clock_init(&observation_clock, coordination.boot);
#endif
    esp_err_t err = nvs_flash_init();
    if (err == ESP_ERR_NVS_NO_FREE_PAGES || err == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        nvs_flash_erase();
        err = nvs_flash_init();
    }
    ESP_ERROR_CHECK(err);
    identify();
    if (NODE_SCOUT_BOARD) {
        board = "scout-c5";
    }
    bool gpio_link = !NODE_SCOUT_BOARD && strcmp(board, "stamp-c5") == 0;
    proto_led_pins(NODE_SCOUT_BOARD ? 0 : gpio_link ? CHIP_LED_PINS & ~(CHIP_PINS(6, 7)) : CHIP_LED_PINS);
    load(&led_cfg);
    proto_plan_t p;
    proto_default_plan(&p, stored_cc);
    node.plan = p;
    uplink_init(psram_mb ? 8192 : 4096, gpio_link);
    hub_init();
    air_init(psram_mb ? 32768 : 16384);
    const char *crash = crash_name(esp_reset_reason());
    if (crash) {
        uplink_log("reset: %s", crash);
    }
    if (!NODE_SCOUT_BOARD) {
        led_init(&led_cfg);
    }
    if (!NODE_SCOUT_BOARD) {
        button_setup();
    }
    scan_init(stored_cc);
    uplink_hello();
    uplink_start();

    uint32_t last_status = 0, last_hello = node_ms(), unplugged = node_ms();
    for (;;) {
        vTaskDelay(pdMS_TO_TICKS(100));
        uint32_t host = last_host;
        uint32_t now = node_ms();
        button_poll(now);
        if (usb_serial_jtag_is_connected()) {
            unplugged = now;
        }
        if (!NODE_SCOUT_BOARD && !host_seen && node.role == ROLE_USB && now - unplugged >= NODE_AIR_AFTER_MS) {
            host_seen = true;
            air_begin();
        }
        if (node.running && node.role != ROLE_AIR && now - host >= NODE_HOST_TIMEOUT_MS) {
            stop();
            uplink_log("no host for %u s, stopped", NODE_HOST_TIMEOUT_MS / 1000);
        }
        bool quiet = node.role == ROLE_AIR && !air_linked();
        if (node.running && !quiet && now - last_status >= STATUS_MS) {
            last_status = now;
            uplink_status();
        }
        if (!quiet && now - last_hello >= (node.running ? HELLO_RUN_MS : HELLO_IDLE_MS)) {
            last_hello = now;
            uplink_hello();
        }
    }
}
