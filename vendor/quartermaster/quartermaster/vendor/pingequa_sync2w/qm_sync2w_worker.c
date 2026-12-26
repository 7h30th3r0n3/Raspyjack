// SPDX-License-Identifier: GPL-3.0-only
/*
 * qm_sync2w_worker.c — Constrained private SYNC-2W v4 worker for Quartermaster.
 *
 * Wraps the vendored MIT sync2w_fast.c codec/guard primitives with
 * -DSYNC2W_SHARED_LIB so the upstream public PTY daemon, driver-unloading
 * flags, mux-writing flags and automatic session reconnect loop are excluded at
 * compile time. Only "--worker" (private stdin/stdout JSON pipe) and
 * "--self-test" (offline protocol/safety verification) are accepted.
 */
#define SYNC2W_SHARED_LIB
#include "sync2w_fast.c"
#include <sys/file.h>

#define QM_MAX_OPAQUE       240u
#define QM_MAX_MESSAGE      4096u
#define QM_MAX_OUTPUT       65536u
#define QM_HALF_PERIOD_NS   400u
#define QM_LOCK_PATH        "/run/lock/quartermaster-scout-sync2w.lock"

static volatile sig_atomic_t g_qm_stop = 0;

static void qm_on_signal(int sig) {
  (void)sig;
  g_qm_stop = 1;
}

static inline uint64_t qm_now_ns(void) {
  struct timespec ts;
#if defined(__APPLE__) && defined(CLOCK_UPTIME_RAW)
  clock_gettime(CLOCK_UPTIME_RAW, &ts);
#else
  clock_gettime(CLOCK_MONOTONIC, &ts);
#endif
  return (uint64_t)ts.tv_sec * 1000000000ULL + (uint64_t)ts.tv_nsec;
}

static inline double qm_monotonic_sec_floor_us(uint64_t ns) {
  uint64_t sec = ns / 1000000000ULL;
  uint64_t usec = (ns % 1000000000ULL) / 1000ULL;
  return (double)sec + (double)usec * 1e-6;
}

static inline uint64_t qm_busy_wait_until_ns(uint64_t target_ns) {
  uint64_t t = qm_now_ns();
  while (t < target_ns) t = qm_now_ns();
  return t;
}

static void qm_sleep_us(uint32_t us) {
  struct timespec ts = {(time_t)(us / 1000000u), (long)((us % 1000000u) * 1000u)};
  nanosleep(&ts, NULL);
}

typedef struct {
  int fd, clk_pin, miso_pin;
  bool owned;
  volatile uint32_t* regs;
  uint32_t clk_mask, miso_mask, half_period_ns;
  uint64_t (*now_hook_ns)(void* ctx);
  void (*wait_hook_ns)(void* ctx, uint64_t target_ns);
  void (*clk_hook)(void* ctx, bool clk_high, bool sdio_out_en, int sdio_out_val);
  void* hook_ctx;
} QmGpioCtx;

static inline uint64_t qm_gpio_now(QmGpioCtx* g) {
  return g->now_hook_ns ? g->now_hook_ns(g->hook_ctx) : qm_now_ns();
}

static inline void qm_gpio_wait_ns(QmGpioCtx* g, uint64_t dur_ns) {
  uint64_t target = qm_gpio_now(g) + dur_ns;
  if (g->wait_hook_ns) {
    g->wait_hook_ns(g->hook_ctx, target);
  } else if (dur_ns >= 200000ULL) {
    qm_sleep_us((uint32_t)(dur_ns / 1000ULL));
  } else {
    (void)qm_busy_wait_until_ns(target);
  }
}

static inline uint64_t qm_gpio_busy_until(QmGpioCtx* g, uint64_t target_ns) {
  if (g->wait_hook_ns) {
    g->wait_hook_ns(g->hook_ctx, target_ns);
    return qm_gpio_now(g);
  }
  return qm_busy_wait_until_ns(target_ns);
}

static inline int qm_gpio_read_sdio(QmGpioCtx* g) {
  return (g->regs[REG_GPLEV0] & g->miso_mask) ? 1 : 0;
}

static inline void qm_gpio_set_clk(QmGpioCtx* g, bool high) {
  if (high) g->regs[REG_GPSET0] = g->clk_mask;
  else g->regs[REG_GPCLR0] = g->clk_mask;
  (void)g->regs[REG_GPLEV0];
  if (g->clk_hook) {
    bool out_en = get_pin_fsel(g->regs, g->miso_pin) == 1u;
    int out_val = (g->regs[REG_GPLEV0] & g->miso_mask) ? 1 : 0;
    g->clk_hook(g->hook_ctx, high, out_en, out_val);
  }
}

static inline void qm_gpio_set_sdio_out(QmGpioCtx* g, int val) {
  if (val) g->regs[REG_GPSET0] = g->miso_mask;
  else g->regs[REG_GPCLR0] = g->miso_mask;
  (void)g->regs[REG_GPLEV0];
  set_pin_fsel(g->regs, g->miso_pin, 1u);
  (void)g->regs[REG_GPLEV0];
}

static void qm_bcm2837_set_pull(QmGpioCtx* g, int pin, uint32_t pud_mode) {
  g->regs[REG_GPPUD] = pud_mode;
  (void)g->regs[REG_GPLEV0];
  qm_gpio_wait_ns(g, 5000ULL);
  g->regs[REG_GPPUDCLK0] = (1u << (uint32_t)pin);
  (void)g->regs[REG_GPLEV0];
  qm_gpio_wait_ns(g, 5000ULL);
  g->regs[REG_GPPUD] = 0u;
  g->regs[REG_GPPUDCLK0] = 0u;
  (void)g->regs[REG_GPLEV0];
}

static int qm_pin_owner_acquire_buffer(QmGpioCtx* g, volatile uint32_t* regs) {
  g->regs = regs;
  g->clk_pin = DEFAULT_CLK_PIN;
  g->miso_pin = DEFAULT_MISO_PIN;
  g->clk_mask = (1u << (uint32_t)DEFAULT_CLK_PIN);
  g->miso_mask = (1u << (uint32_t)DEFAULT_MISO_PIN);
  if (!g->half_period_ns) g->half_period_ns = QM_HALF_PERIOD_NS;
  /* Never change pin functions when refusing another owner's connection. */
  if (get_pin_fsel(regs, 7) != 0u || get_pin_fsel(regs, 22) != 0u || get_pin_fsel(regs, 23) != 0u) {
    return -1;
  }
  g->owned = true;
  int dummy_corrected = 0;
  if (sync2w_gpiomem_setup_buffer(regs, DEFAULT_CLK_PIN, DEFAULT_MISO_PIN, &dummy_corrected) != 0) {
    return -1;
  }
  qm_bcm2837_set_pull(g, DEFAULT_MISO_PIN, 2u);
  return 0;
}

static int qm_pin_owner_acquire(QmGpioCtx* g, const char* gpiomem_path) {
  memset(g, 0, sizeof(*g));
  g->fd = -1;
  g->half_period_ns = QM_HALF_PERIOD_NS;
  int flags = O_RDWR | O_NOFOLLOW | O_CLOEXEC;
#ifdef O_SYNC
  flags |= O_SYNC;
#endif
  g->fd = open(gpiomem_path, flags);
  if (g->fd < 0) return -1;
  struct stat st;
  if (fstat(g->fd, &st) != 0 || !S_ISCHR(st.st_mode)) {
    close(g->fd);
    g->fd = -1;
    return -1;
  }
  void* map = mmap(NULL, GPIOMEM_MAP_BYTES, PROT_READ | PROT_WRITE, MAP_SHARED, g->fd, 0);
  if (map == MAP_FAILED) {
    close(g->fd);
    g->fd = -1;
    return -1;
  }
  if (qm_pin_owner_acquire_buffer(g, (volatile uint32_t*)map) != 0) {
    return -1;
  }
  return 0;
}

static void qm_pin_owner_close(QmGpioCtx* g, bool unmap_mem) {
  if (g->regs) {
    if (g->owned) {
      set_pin_fsel(g->regs, DEFAULT_MISO_PIN, 0u);
      set_pin_fsel(g->regs, DEFAULT_CLK_PIN, 0u);
      set_pin_fsel(g->regs, PROTECTED_RST_PIN, 0u);
      (void)g->regs[REG_GPLEV0];
      g->owned = false;
    }
    if (unmap_mem) {
      munmap((void*)g->regs, GPIOMEM_MAP_BYTES);
    }
    g->regs = NULL;
  }
  if (g->fd >= 0) {
    close(g->fd);
    g->fd = -1;
  }
}

static bool qm_wait_sdio_level_ex(QmGpioCtx* g, int target, uint32_t timeout_us, bool ignore_stop) {
  set_pin_fsel(g->regs, g->miso_pin, 0u);
  (void)g->regs[REG_GPLEV0];
  uint64_t start = qm_gpio_now(g);
  uint64_t deadline = start + (uint64_t)timeout_us * 1000ULL;
  while (ignore_stop || !g_qm_stop) {
    if (qm_gpio_read_sdio(g) == target) {
      if (target == 1) {
        qm_gpio_wait_ns(g, SYNC2W_HIGH_RECHECK_NS);
        if (qm_gpio_read_sdio(g) != 1) continue;
      }
      return true;
    }
    uint64_t now = qm_gpio_now(g);
    if (now >= deadline) return false;
    if (!g->wait_hook_ns && now - start > 1500000ULL) {
      qm_sleep_us(150u);
    } else {
      qm_gpio_wait_ns(g, 1000ULL);
    }
  }
  return false;
}

static bool qm_wait_sdio_level(QmGpioCtx* g, int target, uint32_t timeout_us) {
  return qm_wait_sdio_level_ex(g, target, timeout_us, false);
}

static void qm_clock_rx_bits(QmGpioCtx* g, int n_clocks, uint8_t* out_bytes, size_t out_cap) {
  set_pin_fsel(g->regs, g->miso_pin, 0u);
  (void)g->regs[REG_GPLEV0];
  const size_t full_bytes = (size_t)(n_clocks / 8);
  memset(out_bytes, 0, full_bytes < out_cap ? full_bytes : out_cap);
  const uint64_t hp = g->half_period_ns;
  uint64_t t_next = qm_gpio_now(g);
  for (int i = 0; i < n_clocks; ++i) {
    qm_gpio_set_clk(g, true);
    t_next += hp;
    t_next = qm_gpio_busy_until(g, t_next);
    int bit = qm_gpio_read_sdio(g);
    qm_gpio_set_clk(g, false);
    if (i < (int)(full_bytes * 8u)) {
      size_t b_idx = (size_t)(i >> 3);
      if (bit && b_idx < out_cap) {
        out_bytes[b_idx] |= (uint8_t)(0x80u >> (i & 7));
      }
    }
    t_next += hp;
    t_next = qm_gpio_busy_until(g, t_next);
  }
}

static void qm_clock_tx_bits_pretristate(QmGpioCtx* g, const uint8_t* data, int n_clocks) {
  const uint64_t hp = g->half_period_ns;
  int first_bit = (data[0] >> 7) & 1;
  qm_gpio_set_sdio_out(g, first_bit);
  uint64_t t_next = qm_gpio_now(g);
  for (int i = 0; i < n_clocks; ++i) {
    int bit = (data[i >> 3] >> (7 - (i & 7))) & 1;
    if (g->clk_hook) g->regs[REG_GPLEV0] = (g->regs[REG_GPLEV0] & ~g->miso_mask) | (bit ? g->miso_mask : 0u);
    if (bit) g->regs[REG_GPSET0] = g->miso_mask;
    else g->regs[REG_GPCLR0] = g->miso_mask;
    (void)g->regs[REG_GPLEV0];
    qm_gpio_set_clk(g, true);
    t_next += hp;
    t_next = qm_gpio_busy_until(g, t_next);
    if (i == n_clocks - 1) {
      set_pin_fsel(g->regs, g->miso_pin, 0u);
      (void)g->regs[REG_GPLEV0];
    }
    qm_gpio_set_clk(g, false);
    t_next += hp;
    t_next = qm_gpio_busy_until(g, t_next);
  }
}

static bool qm_bitbang_uart_tx(QmGpioCtx* g, const uint8_t* data, size_t len, uint32_t baud) {
  if (baud == 0u) return false;
  const uint64_t bit_ns = 1000000000ULL / (uint64_t)baud;
  set_pin_fsel(g->regs, g->miso_pin, 0u);
  qm_gpio_set_clk(g, true);
  qm_gpio_wait_ns(g, 2000000ULL);
  for (size_t idx = 0; idx < len; ++idx) {
    uint8_t b = data[idx];
    uint64_t t_next = qm_gpio_now(g);
    qm_gpio_set_clk(g, false);
    t_next += bit_ns;
    (void)qm_gpio_busy_until(g, t_next);
    for (int bit = 0; bit < 8; ++bit) {
      qm_gpio_set_clk(g, ((b >> bit) & 1u) != 0u);
      t_next += bit_ns;
      (void)qm_gpio_busy_until(g, t_next);
    }
    qm_gpio_set_clk(g, true);
    t_next += 3ULL * bit_ns;
    (void)qm_gpio_busy_until(g, t_next);
  }
  return true;
}

typedef void (*QmUplinkFn)(void* user, const uint8_t* data, size_t len);

typedef struct {
  QmGpioCtx* gpio;
  Sync2wStats stats;
  uint8_t next_dl_seq, last_tx_seq;
  bool has_last_tx_seq, last_chunk_saw_peer, connected;
  uint32_t consecutive_bad_frames;
} QmEngine;

static void qm_engine_note_bad(QmEngine* eng) {
  eng->consecutive_bad_frames++;
  if (eng->connected && eng->consecutive_bad_frames >= SYNC2W_MAX_BAD_FRAMES) {
    eng->connected = false;
    eng->consecutive_bad_frames = 0u;
  }
}

static void qm_engine_wait_resync(QmEngine* eng) {
  set_pin_fsel(eng->gpio->regs, eng->gpio->miso_pin, 0u);
  qm_gpio_set_clk(eng->gpio, false);
  eng->stats.preempt_recoveries++;
  qm_gpio_wait_ns(eng->gpio, (uint64_t)SYNC2W_RESYNC_WAIT_MS * 1000000ULL);
}

static size_t qm_engine_run_cycle(QmEngine* eng, bool has_dl, uint8_t dl_seq,
                                  const uint8_t* dl_payload, size_t dl_len, bool is_exit,
                                  uint8_t* out_payload, bool* out_more_tx, Sync2wUplinkMetaC* out_meta,
                                  bool* out_dl_sent, bool* out_dl_rx_full) {
  if (out_more_tx) *out_more_tx = false;
  if (out_meta) memset(out_meta, 0, sizeof(*out_meta));
  if (out_dl_sent) *out_dl_sent = false;
  if (out_dl_rx_full) *out_dl_rx_full = false;

  qm_gpio_set_clk(eng->gpio, false);
  if (!qm_wait_sdio_level_ex(eng->gpio, 0, SYNC2W_WAIT_READY_US, is_exit)) {
    qm_engine_note_bad(eng);
    return 0u;
  }
  uint8_t ul_raw[64];
  qm_clock_rx_bits(eng->gpio, SYNC2W_UPLINK_CLOCKS, ul_raw, sizeof(ul_raw));
  Sync2wUplinkMetaC meta;
  const bool ul_ok = (sync2w_decode_uplink_len(ul_raw, SYNC2W_UPLINK_WIRE_BYTES, &meta) != 0);
  if (out_meta) *out_meta = meta;

  size_t got_len = 0u;
  uint8_t tok_op = ul_ok ? SYNC2W_TOK_ACK_NEXT : SYNC2W_TOK_NACK_RETRY;
  uint8_t tok_seq5 = ul_ok ? (uint8_t)(meta.tx_seq & 0x1Fu) : 0u;
  if (ul_ok) {
    eng->consecutive_bad_frames = 0u;
    if (out_more_tx) *out_more_tx = (meta.flags & SYNC2W_FLAG_MORE_TX) != 0u;
    if (meta.payload_len > 0u) {
      if (eng->has_last_tx_seq && meta.tx_seq == eng->last_tx_seq) {
        eng->stats.uplink_dup_frames++;
      } else {
        eng->has_last_tx_seq = true;
        eng->last_tx_seq = meta.tx_seq;
        memcpy(out_payload, ul_raw + 5u, meta.payload_len);
        got_len = meta.payload_len;
        eng->stats.rx_bytes += meta.payload_len;
        eng->stats.uplink_data_frames++;
      }
    } else {
      eng->stats.uplink_empty_fast++;
      eng->stats.uplink_ack_frames++;
    }
    tok_op = has_dl ? SYNC2W_TOK_REQ_DL_ACK : SYNC2W_TOK_ACK_NEXT;
  } else {
    if (eng->connected) eng->stats.uplink_crc_retries++;
    qm_engine_note_bad(eng);
    tok_op = has_dl ? SYNC2W_TOK_REQ_DL_NACK : SYNC2W_TOK_NACK_RETRY;
  }
  if (is_exit) {
    tok_op = SYNC2W_TOK_EXIT_TO_UART;
    tok_seq5 = SYNC2W_EXIT_MAGIC_SEQ;
  }

  if (!qm_wait_sdio_level_ex(eng->gpio, 1, SYNC2W_WAIT_READY_US, is_exit)) {
    qm_engine_wait_resync(eng);
    return got_len;
  }
  uint8_t tok_bytes[2];
  sync2w_encode_token(tok_op, tok_seq5, tok_bytes);
  qm_clock_tx_bits_pretristate(eng->gpio, tok_bytes, SYNC2W_TOKEN_CLOCKS);
  if (is_exit || !has_dl) return got_len;

  if (!qm_wait_sdio_level(eng->gpio, 0, SYNC2W_WAIT_READY_US)) {
    qm_engine_wait_resync(eng);
    return got_len;
  }
  uint8_t grant[3];
  qm_clock_rx_bits(eng->gpio, SYNC2W_GRANT_CLOCKS, grant, sizeof(grant));
  uint8_t g0 = grant[0], g1 = grant[1];
  if (((g0 ^ g1) & 0xFFu) != 0xFFu || (g0 & 0xC0u) != 0x40u) {
    eng->stats.downlink_restarts++;
    qm_engine_wait_resync(eng);
    return got_len;
  }
  if (((g0 >> 5) & 1u) == 0u) {
    if (out_dl_rx_full) *out_dl_rx_full = true;
    return got_len;
  }

  if (!qm_wait_sdio_level(eng->gpio, 1, SYNC2W_WAIT_READY_US)) {
    eng->stats.downlink_restarts++;
    qm_engine_wait_resync(eng);
    return got_len;
  }
  uint8_t dl_wire[SYNC2W_DOWNLINK_WIRE_BYTES];
  if (sync2w_encode_downlink(dl_seq, dl_payload, dl_len, dl_wire, sizeof(dl_wire)) == 0u) {
    return got_len;
  }
  qm_clock_tx_bits_pretristate(eng->gpio, dl_wire, SYNC2W_DOWNLINK_CLOCKS);
  if (out_dl_sent) *out_dl_sent = true;
  return got_len;
}

static size_t qm_engine_poll_uplink(QmEngine* eng, uint8_t* out_payload, bool* out_more, Sync2wUplinkMetaC* out_meta) {
  return qm_engine_run_cycle(eng, false, 0u, NULL, 0u, false, out_payload, out_more, out_meta, NULL, NULL);
}

static bool qm_engine_send_dl_chunk(QmEngine* eng, const uint8_t* payload, size_t len,
                                    int max_retries, QmUplinkFn on_uplink, void* user) {
  if (len > SYNC2W_MAX_DL_PAYLOAD) return false;
  const uint8_t dl_seq = eng->next_dl_seq;
  eng->last_chunk_saw_peer = false;
  int err_attempt = 0;
  uint32_t rx_full_waits = 0u;
  uint8_t ul_buf[64];

  while (err_attempt < max_retries && !g_qm_stop) {
    Sync2wUplinkMetaC m1;
    bool more1 = false, dl_sent = false, dl_rx_full = false;
    size_t n1 = qm_engine_run_cycle(eng, true, dl_seq, payload, len, false,
                                    ul_buf, &more1, &m1, &dl_sent, &dl_rx_full);
    if (n1 > 0u && on_uplink) on_uplink(user, ul_buf, n1);
    if (m1.crc_ok) eng->last_chunk_saw_peer = true;
    if (dl_rx_full) {
      if (rx_full_waits < SYNC2W_MAX_RX_FULL_WAITS) {
        rx_full_waits++;
        qm_gpio_wait_ns(eng->gpio, 4000000ULL);
        continue;
      }
      return false;
    }
    if (!dl_sent) {
      err_attempt++;
      eng->stats.downlink_retries++;
      continue;
    }

    Sync2wUplinkMetaC m2;
    bool more2 = false;
    size_t n2 = qm_engine_poll_uplink(eng, ul_buf, &more2, &m2);
    if (n2 > 0u && on_uplink) on_uplink(user, ul_buf, n2);
    if (m2.crc_ok) {
      eng->last_chunk_saw_peer = true;
      if (m2.rx_ack_seq == dl_seq && (m2.flags & SYNC2W_FLAG_DL_ERR) == 0u) {
        eng->next_dl_seq = (uint8_t)(dl_seq + 1u);
        eng->stats.downlink_frames_ok++;
        eng->stats.tx_bytes += len;
        return true;
      }
      if ((m2.flags & SYNC2W_FLAG_RX_FULL) != 0u && (m2.flags & SYNC2W_FLAG_DL_ERR) == 0u &&
           rx_full_waits < SYNC2W_MAX_RX_FULL_WAITS) {
        rx_full_waits++;
        qm_gpio_wait_ns(eng->gpio, 4000000ULL);
        continue;
      }
    }
    err_attempt++;
    eng->stats.downlink_retries++;
  }
  return false;
}

static bool qm_engine_send_dl_bytes(QmEngine* eng, const uint8_t* data, size_t len,
                                    QmUplinkFn on_uplink, void* user) {
  size_t off = 0u;
  while (off < len) {
    size_t chunk = (len - off > SYNC2W_DL_TX_CHUNK) ? SYNC2W_DL_TX_CHUNK : (len - off);
    if (!qm_engine_send_dl_chunk(eng, data + off, chunk, 8, on_uplink, user)) {
      return false;
    }
    off += chunk;
  }
  return true;
}

static void qm_engine_send_exit(QmEngine* eng) {
  set_pin_fsel(eng->gpio->regs, eng->gpio->miso_pin, 0u);
  qm_gpio_set_clk(eng->gpio, false);
  uint8_t dummy[64];
  if (qm_wait_sdio_level_ex(eng->gpio, 0, 5000u, true)) {
    (void)qm_engine_run_cycle(eng, false, 0u, NULL, 0u, true, dummy, NULL, NULL, NULL, NULL);
  }
  qm_gpio_set_clk(eng->gpio, true);
  eng->connected = false;
}

/* Bound to max_handshake_attempts = 2, matching Python Sync2wHostEngine. */
static bool qm_engine_handshake(QmEngine* eng) {
  static const uint8_t kEnterCmd[] = "\n#SYNC2W,1*7F\n";
  if (qm_gpio_read_sdio(eng->gpio) != 0) {
    qm_gpio_set_clk(eng->gpio, false);
    qm_gpio_wait_ns(eng->gpio, (uint64_t)SYNC2W_RESYNC_WAIT_MS * 1000000ULL);
  }
  qm_engine_send_exit(eng);
  qm_gpio_wait_ns(eng->gpio, 30000000ULL);

  for (int attempt = 0; attempt < 2 && !g_qm_stop; ++attempt) {
    eng->next_dl_seq = eng->last_tx_seq = 0u;
    eng->has_last_tx_seq = false;
    eng->consecutive_bad_frames = 0u;
    if (!qm_bitbang_uart_tx(eng->gpio, kEnterCmd, sizeof(kEnterCmd) - 1u, 115200u)) {
      qm_gpio_wait_ns(eng->gpio, 10000000ULL);
      continue;
    }
    qm_gpio_wait_ns(eng->gpio, 10000000ULL);
    qm_gpio_set_clk(eng->gpio, false);
    qm_gpio_wait_ns(eng->gpio, 5000000ULL);
    if (qm_engine_send_dl_chunk(eng, NULL, 0u, 2, NULL, NULL)) {
      eng->connected = true;
      eng->consecutive_bad_frames = 0u;
      eng->stats.handshakes++;
      return true;
    }
    qm_engine_send_exit(eng);
    qm_gpio_wait_ns(eng->gpio, 30000000ULL);
  }
  return false;
}

/* Base64 helpers (strict RFC 4648 validation, matching base64.b64decode(validate=True)). */
static size_t qm_b64_encode(const uint8_t* src, size_t len, char* dst) {
  static const char kTbl[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
  size_t o = 0u;
  for (size_t i = 0u; i < len; i += 3u) {
    uint32_t v = (uint32_t)src[i] << 16;
    if (i + 1u < len) v |= (uint32_t)src[i + 1u] << 8;
    if (i + 2u < len) v |= (uint32_t)src[i + 2u];
    dst[o++] = kTbl[(v >> 18) & 0x3Fu];
    dst[o++] = kTbl[(v >> 12) & 0x3Fu];
    dst[o++] = (i + 1u < len) ? kTbl[(v >> 6) & 0x3Fu] : '=';
    dst[o++] = (i + 2u < len) ? kTbl[v & 0x3Fu] : '=';
  }
  dst[o] = '\0';
  return o;
}

static int qm_b64_val(char c) {
  if (c >= 'A' && c <= 'Z') return c - 'A';
  if (c >= 'a' && c <= 'z') return c - 'a' + 26;
  if (c >= '0' && c <= '9') return c - '0' + 52;
  if (c == '+') return 62;
  if (c == '/') return 63;
  return -1;
}

static bool qm_b64_decode(const char* src, size_t slen, uint8_t* dst, size_t dst_cap, size_t* out_len) {
  if (slen == 0u || (slen & 3u) != 0u) return false;
  size_t o = 0u;
  for (size_t i = 0u; i < slen; i += 4u) {
    int a = qm_b64_val(src[i]), b = qm_b64_val(src[i + 1u]);
    if (a < 0 || b < 0) return false;
    bool pad2 = (src[i + 2u] == '='), pad3 = (src[i + 3u] == '=');
    if ((pad2 || pad3) && (i + 4u != slen)) return false;
    if (pad2 && !pad3) return false;
    int c = pad2 ? 0 : qm_b64_val(src[i + 2u]);
    int d = pad3 ? 0 : qm_b64_val(src[i + 3u]);
    if (c < 0 || d < 0) return false;
    if (pad2 && (b & 0x0F) != 0) return false;
    if (!pad2 && pad3 && (c & 0x03) != 0) return false;
    uint32_t v = ((uint32_t)a << 18) | ((uint32_t)b << 12) | ((uint32_t)c << 6) | (uint32_t)d;
    if (o >= dst_cap) return false;
    dst[o++] = (uint8_t)((v >> 16) & 0xFFu);
    if (!pad2) {
      if (o >= dst_cap) return false;
      dst[o++] = (uint8_t)((v >> 8) & 0xFFu);
    }
    if (!pad3) {
      if (o >= dst_cap) return false;
      dst[o++] = (uint8_t)(v & 0xFFu);
    }
  }
  *out_len = o;
  return true;
}

static int qm_hex_upper(uint8_t c) {
  if (c >= '0' && c <= '9') return c - '0';
  if (c >= 'A' && c <= 'F') return c - 'A' + 10;
  return -1;
}

static bool qm_is_lower_hex_nonzero(const uint8_t* s, size_t n) {
  bool nonzero = false;
  for (size_t i = 0u; i < n; ++i) {
    uint8_t c = s[i];
    if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) return false;
    if (c != '0') nonzero = true;
  }
  return nonzero;
}

static bool qm_is_hex_exact(const uint8_t* s, size_t n, bool lower_only) {
  for (size_t i = 0u; i < n; ++i) {
    uint8_t c = s[i];
    bool ok = (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') || (!lower_only && c >= 'A' && c <= 'F');
    if (!ok) return false;
  }
  return true;
}

static bool qm_is_u32_dec(const uint8_t* p, size_t len) {
  if (len == 0u || len > 10u) return false;
  uint64_t val = 0ULL;
  for (size_t i = 0u; i < len; ++i) {
    if (p[i] < '0' || p[i] > '9') return false;
    val = val * 10ULL + (uint64_t)(p[i] - '0');
  }
  return val <= 0xFFFFFFFFULL;
}

static bool qm_validate_coord_fields(const uint8_t* p, size_t len) {
  const uint8_t* fields[7];
  size_t flens[7];
  size_t count = 0u, start = 0u;
  for (size_t i = 0u; i <= len; ++i) {
    if (i == len || p[i] == ',') {
      if (count >= 7u) return false;
      fields[count] = p + start;
      flens[count] = i - start;
      count++;
      start = i + 1u;
    }
  }
  if (count != 6u || flens[0] != 5u || memcmp(fields[0], "COORD", 5u) != 0) return false;
  if (flens[1] != 16u || !qm_is_hex_exact(fields[1], 16u, false)) return false;
  if (flens[2] != 8u || !qm_is_hex_exact(fields[2], 8u, false)) return false;
  if (flens[3] != 8u || !qm_is_hex_exact(fields[3], 8u, false)) return false;
  if (!qm_is_u32_dec(fields[4], flens[4]) || !qm_is_u32_dec(fields[5], flens[5])) return false;
  return true;
}

/* Exact C equivalent of quartermaster.nodes.observation_timing.companion_command. */
static bool qm_validate_companion_command(const uint8_t* line, size_t len) {
  if (!line || len < 5u || len > QM_MAX_OPAQUE) return false;
  if (line[0] != '#' || line[len - 1u] != '\n' || line[len - 4u] != '*') return false;
  int hi = qm_hex_upper(line[len - 3u]), lo = qm_hex_upper(line[len - 2u]);
  if (hi < 0 || lo < 0) return false;

  const uint8_t* body = line + 1u;
  size_t blen = len - 5u;
  if (blen == 0u) return false;
  uint8_t x = 0u;
  for (size_t i = 0u; i < blen; ++i) {
    if (body[i] < 0x20u || body[i] > 0x7Eu || body[i] == '*') return false;
    x ^= body[i];
  }
  if (x != (uint8_t)((hi << 4) | lo)) return false;

  /* Check CLOCK or TO,<mac12>,CLOCK,<s16>,<t16> first */
  if (blen == 39u && memcmp(body, "CLOCK,", 6u) == 0 && body[22] == ',') {
    return qm_is_lower_hex_nonzero(body + 6u, 16u) && qm_is_lower_hex_nonzero(body + 23u, 16u);
  }
  if (blen == 55u && memcmp(body, "TO,", 3u) == 0 && body[15] == ',' &&
      memcmp(body + 16u, "CLOCK,", 6u) == 0 && body[38] == ',') {
    return qm_is_hex_exact(body + 3u, 12u, true) &&
           qm_is_lower_hex_nonzero(body + 22u, 16u) &&
           qm_is_lower_hex_nonzero(body + 39u, 16u);
  }

  size_t cmd_len = 0u;
  while (cmd_len < blen && body[cmd_len] != ',') {
    if (body[cmd_len] < 'A' || body[cmd_len] > 'Z') return false;
    cmd_len++;
  }
  if (cmd_len == 0u) return false;

  static const char* const kAllowed[] = {
    "HELLO", "PLAN", "START", "STOP", "HUB", "USB", "PAIR", "ADMIT", "FORGET", "TO", "COORD"
  };
  bool matched = false;
  for (size_t i = 0u; i < sizeof(kAllowed) / sizeof(kAllowed[0]); ++i) {
    if (strlen(kAllowed[i]) == cmd_len && memcmp(body, kAllowed[i], cmd_len) == 0) {
      matched = true;
      break;
    }
  }
  if (!matched) return false;

  if (cmd_len == 5u && memcmp(body, "COORD", 5u) == 0) {
    return qm_validate_coord_fields(body, blen);
  }

  if (cmd_len == 2u && memcmp(body, "TO", 2u) == 0) {
    if (blen < 17u || body[2] != ',' || body[15] != ',') return false;
    if (!qm_is_hex_exact(body + 3u, 12u, false)) return false;
    const uint8_t* sub = body + 16u;
    size_t rlen = blen - 16u, slen = 0u;
    while (slen < rlen && sub[slen] != ',') slen++;
    if (slen == 5u && memcmp(sub, "COORD", 5u) == 0) {
      return qm_validate_coord_fields(sub, rlen);
    }
    if (!((slen == 5u && memcmp(sub, "HELLO", 5u) == 0) ||
          (slen == 4u && memcmp(sub, "PLAN", 4u) == 0))) {
      return false;
    }
  }
  return true;
}

/* Read-only host preflight matching scout_companion_transport.preflight(cardputer=True). */
static ssize_t qm_read_exact_file(const char* path, uint8_t* buf, size_t cap) {
  int fd = open(path, O_RDONLY | O_CLOEXEC);
  if (fd < 0) return -1;
  ssize_t total = 0;
  while ((size_t)total < cap) {
    ssize_t n = read(fd, buf + total, cap - (size_t)total);
    if (n < 0) { close(fd); return -1; }
    if (n == 0) break;
    total += n;
  }
  uint8_t extra = 0;
  if (read(fd, &extra, 1) != 0) { close(fd); return -1; }
  close(fd);
  return total;
}

static void qm_trim_ws(char* s) {
  size_t len = strlen(s);
  while (len > 0u && (s[len - 1u] == '\n' || s[len - 1u] == '\r' || s[len - 1u] == ' ' || s[len - 1u] == '\t')) {
    s[--len] = '\0';
  }
}

static int qm_check_gpio_led(const char* root, const char* name, bool* out_on) {
  char p_drv[PATH_MAX], p_exp[PATH_MAX], r_drv[PATH_MAX], r_exp[PATH_MAX], p_file[PATH_MAX];
  snprintf(p_drv, sizeof(p_drv), "%s/sys/class/leds/%s/device/driver", root, name);
  snprintf(p_exp, sizeof(p_exp), "%s/sys/bus/platform/drivers/leds-gpio", root);
  struct stat st;
  if (lstat(p_drv, &st) != 0 || !S_ISLNK(st.st_mode)) return -1;
  if (stat(p_exp, &st) != 0 || !S_ISDIR(st.st_mode)) return -1;
  if (!realpath(p_drv, r_drv) || !realpath(p_exp, r_exp) || strcmp(r_drv, r_exp) != 0) return -1;

  uint8_t raw[256];
  snprintf(p_file, sizeof(p_file), "%s/sys/class/leds/%s/max_brightness", root, name);
  ssize_t n = qm_read_exact_file(p_file, raw, sizeof(raw) - 1u);
  if (n <= 0) return -1;
  raw[n] = '\0';
  qm_trim_ws((char*)raw);
  if (strcmp((char*)raw, "1") != 0) return -1;

  /* Trigger lists on Pi OS with multiple USB Wi-Fi phys easily exceed 255 bytes. */
  uint8_t trig_buf[8192];
  snprintf(p_file, sizeof(p_file), "%s/sys/class/leds/%s/trigger", root, name);
  n = qm_read_exact_file(p_file, trig_buf, sizeof(trig_buf) - 1u);
  if (n <= 0) return -1;
  trig_buf[n] = '\0';
  int bracket_tokens = 0;
  bool none_active = false;
  char* save = NULL;
  for (char* tok = strtok_r((char*)trig_buf, " \t\r\n", &save); tok != NULL;
       tok = strtok_r(NULL, " \t\r\n", &save)) {
    size_t tlen = strlen(tok);
    if (tok[0] == '[' || (tlen > 0u && tok[tlen - 1u] == ']')) {
      bracket_tokens++;
      if (strcmp(tok, "[none]") == 0) none_active = true;
    }
  }
  if (bracket_tokens != 1 || !none_active) return -1;

  snprintf(p_file, sizeof(p_file), "%s/sys/class/leds/%s/brightness", root, name);
  n = qm_read_exact_file(p_file, raw, sizeof(raw) - 1u);
  if (n <= 0) return -1;
  raw[n] = '\0';
  qm_trim_ws((char*)raw);
  if (strcmp((char*)raw, "0") == 0) {
    *out_on = false;
    return 0;
  }
  if (strcmp((char*)raw, "1") == 0 || strcmp((char*)raw, "255") == 0) {
    *out_on = true;
    return 0;
  }
  return -1;
}

static bool qm_dt_status_disabled(const char* dir_path) {
  struct stat st;
  if (stat(dir_path, &st) != 0 || !S_ISDIR(st.st_mode)) return false;
  char p_status[PATH_MAX];
  snprintf(p_status, sizeof(p_status), "%s/status", dir_path);
  uint8_t buf[64];
  ssize_t n = qm_read_exact_file(p_status, buf, sizeof(buf));
  if (n <= 0) return false;
  while (n > 0 && buf[n - 1] == '\0') n--;
  return n == 8 && memcmp(buf, "disabled", 8u) == 0;
}

static bool qm_bytes_contains(const uint8_t* hay, size_t hlen, const char* needle) {
  size_t nlen = strlen(needle);
  if (nlen == 0u || hlen < nlen) return false;
  for (size_t i = 0u; i + nlen <= hlen; ++i) {
    if (memcmp(hay + i, needle, nlen) == 0) return true;
  }
  return false;
}

/* Fail-closed recursive scan matching scout_companion_transport.preflight(). */
static int qm_scan_dt_rfu(const char* dir_path, int depth) {
  if (depth > 32) return -1;
  DIR* d = opendir(dir_path);
  if (!d) return -1;
  struct dirent* ent;
  while ((ent = readdir(d)) != NULL) {
    if (strcmp(ent->d_name, ".") == 0 || strcmp(ent->d_name, "..") == 0) continue;
    char child[PATH_MAX];
    int wn = snprintf(child, sizeof(child), "%s/%s", dir_path, ent->d_name);
    if (wn <= 0 || (size_t)wn >= sizeof(child)) { closedir(d); return -1; }
    struct stat st;
    if (lstat(child, &st) != 0) { closedir(d); return -1; }
    if (S_ISDIR(st.st_mode)) {
      if (qm_scan_dt_rfu(child, depth + 1) != 0) { closedir(d); return -1; }
    } else if (S_ISREG(st.st_mode) && strcmp(ent->d_name, "compatible") == 0) {
      uint8_t cbuf[1024];
      ssize_t cn = qm_read_exact_file(child, cbuf, sizeof(cbuf));
      if (cn < 0) { closedir(d); return -1; }
      for (ssize_t i = 0; i < cn; ++i) {
        if (cbuf[i] == '_') cbuf[i] = '-';
      }
      if (qm_bytes_contains(cbuf, (size_t)cn, "firmware-uart") ||
          qm_bytes_contains(cbuf, (size_t)cn, "fw-uart")) {
        if (!qm_dt_status_disabled(dir_path)) { closedir(d); return -1; }
      }
    }
  }
  closedir(d);
  return 0;
}

static int qm_preflight(const char* root_in) {
  const char* root = (root_in && strcmp(root_in, "/") != 0) ? root_in : "";
  char path[PATH_MAX];
  uint8_t buf[256];

  static const char kModel[] = "Raspberry Pi Compute Module 0 Rev 1.0";
  snprintf(path, sizeof(path), "%s/proc/device-tree/model", root);
  ssize_t n = qm_read_exact_file(path, buf, sizeof(buf));
  if (n != (ssize_t)(sizeof(kModel)) || memcmp(buf, kModel, sizeof(kModel)) != 0) return -1;

  bool usb_on = true, pwr_on = false;
  if (qm_check_gpio_led(root, "ext_usb_gpio_fun", &usb_on) != 0 || usb_on) return -1;
  if (qm_check_gpio_led(root, "ext_5v_out", &pwr_on) != 0 || !pwr_on) return -1;

  /* 1. /dev must be readable and contain no ttyRFU* device. */
  snprintf(path, sizeof(path), "%s/dev", root);
  DIR* dev_d = opendir(path);
  if (!dev_d) return -1;
  struct dirent* ent;
  while ((ent = readdir(dev_d)) != NULL) {
    if (strncmp(ent->d_name, "ttyRFU", 6u) == 0) {
      closedir(dev_d);
      return -1;
    }
  }
  closedir(dev_d);

  /* 2. /proc/modules must be readable and contain no line with rpi + uart + fw. */
  snprintf(path, sizeof(path), "%s/proc/modules", root);
  FILE* mf = fopen(path, "r");
  if (!mf) return -1;
  char line[512];
  while (fgets(line, sizeof(line), mf) != NULL) {
    if (strstr(line, "rpi") && strstr(line, "uart") && strstr(line, "fw")) {
      fclose(mf);
      return -1;
    }
  }
  if (ferror(mf)) { fclose(mf); return -1; }
  fclose(mf);

  /* 3. Device tree scan: any firmware-uart / fw-uart compatible node must be explicitly disabled. */
  snprintf(path, sizeof(path), "%s/proc/device-tree", root);
  if (qm_scan_dt_rfu(path, 0) != 0) return -1;

  /* 4. Platform driver bindings: no bound devices under rpi_fw-uart / rpi-fw-uart / rpi_fw_uart. */
  const char* rfu_names[] = {"rpi_fw-uart", "rpi-fw-uart", "rpi_fw_uart"};
  for (size_t i = 0u; i < 3u; ++i) {
    snprintf(path, sizeof(path), "%s/sys/bus/platform/drivers/%s", root, rfu_names[i]);
    struct stat dst;
    if (stat(path, &dst) == 0 && S_ISDIR(dst.st_mode)) {
      DIR* dd = opendir(path);
      if (!dd) return -1;
      while ((ent = readdir(dd)) != NULL) {
        if (strcmp(ent->d_name, ".") == 0 || strcmp(ent->d_name, "..") == 0 ||
            strcmp(ent->d_name, "module") == 0 || strcmp(ent->d_name, "subsystem") == 0) {
          continue;
        }
        char item[PATH_MAX + 256];
        int in = snprintf(item, sizeof(item), "%s/%s", path, ent->d_name);
        if (in < 0 || (size_t)in >= sizeof(item)) {
          closedir(dd);
          return -1;
        }
        struct stat ist;
        if (lstat(item, &ist) == 0 && S_ISLNK(ist.st_mode)) {
          closedir(dd);
          return -1;
        }
      }
      closedir(dd);
    }
  }

  snprintf(path, sizeof(path), "%s/proc/device-tree/soc/gpio@7e200000/spi0_cs_pins/brcm,pins", root);
  n = qm_read_exact_file(path, buf, sizeof(buf));
  if (n <= 0 || (n % 4) != 0) return -1;
  for (ssize_t i = 0; i < n; i += 4) {
    uint32_t pin = ((uint32_t)buf[i] << 24) | ((uint32_t)buf[i + 1] << 16) |
                   ((uint32_t)buf[i + 2] << 8) | (uint32_t)buf[i + 3];
    if (pin == 7u) return -1;
  }

  snprintf(path, sizeof(path), "%s/proc/device-tree/soc/spi@7e204000/spidev@1", root);
  if (!qm_dt_status_disabled(path)) return -1;
  snprintf(path, sizeof(path), "%s/proc/device-tree/gpio-spi-cs", root);
  if (!qm_dt_status_disabled(path)) return -1;

  struct stat st;
  snprintf(path, sizeof(path), "%s/sys/bus/spi/devices/spi0.1", root);
  if (lstat(path, &st) == 0 || errno != ENOENT) return -1;
  return 0;
}

typedef struct {
  uint8_t pending[QM_MAX_OPAQUE + 4u];
  size_t len;
  bool has_started;
  uint64_t started_ns;
  bool failed;
  uint8_t out_buf[QM_MAX_OUTPUT];
  size_t out_len;
  uint64_t (*now_fn)(void* ctx);
  void* now_ctx;
} QmWorkerIo;

static uint64_t qm_io_now(QmWorkerIo* io) {
  return io->now_fn ? io->now_fn(io->now_ctx) : qm_now_ns();
}

static bool qm_io_queue_raw(QmWorkerIo* io, const char* s, size_t n) {
  if (io->failed || io->out_len + n > QM_MAX_OUTPUT) {
    io->failed = true;
    return false;
  }
  memcpy(io->out_buf + io->out_len, s, n);
  io->out_len += n;
  return true;
}

static bool qm_record_feed(QmWorkerIo* io, const uint8_t* data, size_t dlen) {
  if (io->failed || dlen > 64u) {
    io->failed = true;
    return false;
  }
  for (size_t i = 0u; i < dlen; ++i) {
    if (!io->has_started) {
      io->started_ns = qm_io_now(io);
      io->has_started = true;
    }
    if (io->len >= QM_MAX_OPAQUE) {
      io->failed = true;
      return false;
    }
    uint8_t byte = data[i];
    io->pending[io->len++] = byte;
    if (byte == '\n') {
      uint64_t at_ns = io->started_ns;
      size_t line_len = io->len;
      io->len = 0u;
      io->has_started = false;
      if (io->pending[0] == '@') {
        char b64[((QM_MAX_OPAQUE + 2u) / 3u) * 4u + 4u];
        qm_b64_encode(io->pending, line_len, b64);
        char msg[512];
        int mn = snprintf(msg, sizeof(msg), "{\"kind\":\"record\",\"line\":\"%s\",\"at\":%.6f}\n",
                          b64, qm_monotonic_sec_floor_us(at_ns));
        if (mn <= 0 || (size_t)mn >= sizeof(msg) || !qm_io_queue_raw(io, msg, (size_t)mn)) {
          io->failed = true;
          return false;
        }
      }
    }
  }
  if (io->has_started && qm_io_now(io) - io->started_ns > 2000000000ULL) {
    io->failed = true;
    return false;
  }
  return true;
}

static void qm_on_uplink_cb(void* user, const uint8_t* data, size_t len) {
  (void)qm_record_feed((QmWorkerIo*)user, data, len);
}

typedef struct {
  bool has_verified;
  uint64_t verified_ns;
} QmLinkProof;

static bool qm_link_proof_update(QmLinkProof* lp, QmEngine* eng, const Sync2wUplinkMetaC* frame, QmWorkerIo* io) {
  if (!eng->connected || io->failed) return false;
  uint64_t now = qm_io_now(io);
  if (frame && frame->crc_ok && !frame->is_empty_fast) {
    lp->verified_ns = now;
    lp->has_verified = true;
  }
  if (!lp->has_verified || now - lp->verified_ns >= 1000000000ULL) {
    if (!qm_engine_send_dl_chunk(eng, NULL, 0u, 2, qm_on_uplink_cb, io) || !eng->connected || io->failed) {
      return false;
    }
    lp->verified_ns = qm_io_now(io);
    lp->has_verified = true;
  }
  return true;
}

/* Parse strict {"id":<pos_int>,"line":"<b64>"} command written by CompanionPort.write(). */
static bool qm_parse_command_json(const char* raw, size_t len, uint64_t* out_id,
                                  uint8_t* out_line, size_t line_cap, size_t* out_line_len) {
  const char* p = raw;
  const char* end = raw + len;
  while (p < end && (*p == ' ' || *p == '\t')) p++;
  if (p >= end || *p++ != '{') return false;

  bool got_id = false, got_line = false;
  while (p < end) {
    while (p < end && (*p == ' ' || *p == '\t')) p++;
    if (p >= end || *p++ != '"') return false;
    const char* k0 = p;
    while (p < end && *p != '"') p++;
    if (p >= end) return false;
    size_t klen = (size_t)(p - k0);
    p++;
    while (p < end && (*p == ' ' || *p == '\t')) p++;
    if (p >= end || *p++ != ':') return false;
    while (p < end && (*p == ' ' || *p == '\t')) p++;

    if (klen == 2u && memcmp(k0, "id", 2u) == 0 && !got_id) {
      if (p >= end || *p < '0' || *p > '9') return false;
      uint64_t val = 0ULL;
      while (p < end && *p >= '0' && *p <= '9') {
        uint64_t d = (uint64_t)(*p - '0');
        if (val > (UINT64_MAX - d) / 10ULL) return false;
        val = val * 10ULL + d;
        p++;
      }
      if (val == 0ULL) return false;
      *out_id = val;
      got_id = true;
    } else if (klen == 4u && memcmp(k0, "line", 4u) == 0 && !got_line) {
      if (p >= end || *p++ != '"') return false;
      const char* v0 = p;
      while (p < end && *p != '"') {
        if (*p == '\\') return false;
        p++;
      }
      if (p >= end) return false;
      if (!qm_b64_decode(v0, (size_t)(p - v0), out_line, line_cap, out_line_len)) return false;
      p++;
      got_line = true;
    } else {
      return false;
    }

    while (p < end && (*p == ' ' || *p == '\t')) p++;
    if (p < end && *p == ',') {
      p++;
      continue;
    }
    if (p < end && *p == '}') {
      p++;
      break;
    }
    return false;
  }
  while (p < end && (*p == ' ' || *p == '\t' || *p == '\r')) p++;
  return p == end && got_id && got_line;
}

static bool qm_flush_stdout(QmWorkerIo* io) {
  while (io->out_len > 0u) {
    ssize_t wr = write(STDOUT_FILENO, io->out_buf, io->out_len);
    if (wr > 0) {
      memmove(io->out_buf, io->out_buf + wr, io->out_len - (size_t)wr);
      io->out_len -= (size_t)wr;
    } else if (wr < 0 && (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR)) {
      break;
    } else {
      return false;
    }
  }
  return true;
}

static bool qm_queue_status(QmWorkerIo* io, const Sync2wStats* s, uint64_t valid_ns) {
  char msg[1024];
  int n = snprintf(
      msg, sizeof(msg),
      "{\"kind\":\"status\",\"counters\":{"
      "\"rx_bytes\":%llu,\"tx_bytes\":%llu,\"uplink_data_frames\":%llu,"
      "\"uplink_ack_frames\":%llu,\"uplink_empty_fast\":%llu,\"uplink_crc_retries\":%llu,"
      "\"uplink_dup_frames\":%llu,\"downlink_frames_ok\":%llu,\"downlink_restarts\":%llu,"
      "\"downlink_retries\":%llu,\"preempt_recoveries\":%llu,\"handshakes\":%llu,"
      "\"uni_rx_bytes\":%llu,\"uni_rx_ns\":%llu},\"at\":%.6f}\n",
      (unsigned long long)s->rx_bytes, (unsigned long long)s->tx_bytes,
      (unsigned long long)s->uplink_data_frames, (unsigned long long)s->uplink_ack_frames,
      (unsigned long long)s->uplink_empty_fast, (unsigned long long)s->uplink_crc_retries,
      (unsigned long long)s->uplink_dup_frames, (unsigned long long)s->downlink_frames_ok,
      (unsigned long long)s->downlink_restarts, (unsigned long long)s->downlink_retries,
      (unsigned long long)s->preempt_recoveries, (unsigned long long)s->handshakes,
      (unsigned long long)s->uni_rx_bytes, (unsigned long long)s->uni_rx_ns,
      qm_monotonic_sec_floor_us(valid_ns));
  return n > 0 && (size_t)n < sizeof(msg) && qm_io_queue_raw(io, msg, (size_t)n);
}

static int qm_run_worker(void) {
  if (qm_preflight("/") != 0) return 1;

  int lock_fd = open(QM_LOCK_PATH, O_CREAT | O_RDWR | O_NOFOLLOW | O_CLOEXEC, 0600);
  if (lock_fd < 0) return 1;
  struct stat st;
  if (fstat(lock_fd, &st) != 0 || !S_ISREG(st.st_mode) || st.st_uid != getuid() ||
      (st.st_mode & 0077) != 0 || st.st_nlink != 1 || flock(lock_fd, LOCK_EX | LOCK_NB) != 0) {
    close(lock_fd);
    return 1;
  }

  struct sigaction sa;
  memset(&sa, 0, sizeof(sa));
  sa.sa_handler = qm_on_signal;
  sigaction(SIGTERM, &sa, NULL);
  sigaction(SIGINT, &sa, NULL);
  signal(SIGPIPE, SIG_IGN);

  int in_fl = fcntl(STDIN_FILENO, F_GETFL, 0);
  int out_fl = fcntl(STDOUT_FILENO, F_GETFL, 0);
  if (in_fl < 0 || out_fl < 0 ||
      fcntl(STDIN_FILENO, F_SETFL, in_fl | O_NONBLOCK) != 0 ||
      fcntl(STDOUT_FILENO, F_SETFL, out_fl | O_NONBLOCK) != 0) {
    close(lock_fd);
    return 1;
  }

  QmGpioCtx gpio;
  memset(&gpio, 0, sizeof(gpio));
  gpio.fd = -1;
  QmEngine eng;
  memset(&eng, 0, sizeof(eng));
  bool engine_active = false;
  int rc = 1;

  do {
    if (qm_preflight("/") != 0) break;
    if (qm_pin_owner_acquire(&gpio, "/dev/gpiomem") != 0) break;
    eng.gpio = &gpio;
    engine_active = true;
    if (!qm_engine_handshake(&eng)) break;

    /* Drain any retained prior-session bytes and require 100 ms of quiet CRC frames. */
    uint64_t deadline_ns = qm_now_ns() + 2000000000ULL;
    bool has_quiet = false;
    uint64_t quiet_ns = 0ULL;
    bool drained_idle = false;
    uint8_t ul_buf[64];
    while (!g_qm_stop && qm_now_ns() < deadline_ns) {
      bool more = false;
      Sync2wUplinkMetaC meta;
      size_t n = qm_engine_poll_uplink(&eng, ul_buf, &more, &meta);
      if (!eng.connected) break;
      if (meta.crc_ok && n == 0u && !more) {
        if (!has_quiet) {
          quiet_ns = qm_now_ns();
          has_quiet = true;
        }
        if (qm_now_ns() - quiet_ns >= 100000000ULL) {
          drained_idle = true;
          break;
        }
      } else {
        has_quiet = false;
      }
      qm_sleep_us(2000u);
    }
    if (!drained_idle || g_qm_stop) break;

    static QmWorkerIo io;
    memset(&io, 0, sizeof(io));
    QmLinkProof proof = {false, 0ULL};
    if (!qm_link_proof_update(&proof, &eng, NULL, &io)) break;
    if (!qm_io_queue_raw(&io, "{\"kind\":\"ready\"}\n", 17u)) break;

    char incoming[QM_MAX_MESSAGE + 4u];
    size_t in_len = 0u;
    uint64_t status_ns = qm_now_ns();
    bool clean_stop = false;
    bool loop_failed = false;

    while (!g_qm_stop) {
      if (!qm_flush_stdout(&io)) {
        loop_failed = true;
        break;
      }

      struct pollfd pfd = {STDIN_FILENO, POLLIN, 0};
      if (poll(&pfd, 1, 0) > 0 && (pfd.revents & (POLLIN | POLLHUP))) {
        ssize_t rn = read(STDIN_FILENO, incoming + in_len, QM_MAX_MESSAGE + 1u - in_len);
        if (rn == 0) {
          clean_stop = true;
          break;
        }
        if (rn < 0) {
          if (errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR) {
            loop_failed = true;
            break;
          }
        } else {
          in_len += (size_t)rn;
          if (in_len > QM_MAX_MESSAGE) {
            loop_failed = true;
            break;
          }
          char* nl = memchr(incoming, '\n', in_len);
          if (nl != NULL) {
            size_t msg_len = (size_t)(nl - incoming);
            if (msg_len + 1u != in_len) {
              loop_failed = true;
              break; /* Only one worker command may be outstanding. */
            }
            uint64_t cmd_id = 0ULL;
            uint8_t cmd_line[QM_MAX_OPAQUE + 4u];
            size_t cmd_len = 0u;
            if (!qm_parse_command_json(incoming, msg_len, &cmd_id, cmd_line, QM_MAX_OPAQUE, &cmd_len)) {
              loop_failed = true;
              break;
            }
            in_len = 0u;
            if (!qm_validate_companion_command(cmd_line, cmd_len)) {
              loop_failed = true;
              break;
            }
            if (!qm_engine_send_dl_bytes(&eng, cmd_line, cmd_len, qm_on_uplink_cb, &io) || io.failed) {
              if (!g_qm_stop || io.failed) loop_failed = true;
              break;
            }
            char wmsg[96];
            int wn = snprintf(wmsg, sizeof(wmsg), "{\"kind\":\"written\",\"id\":%llu}\n",
                              (unsigned long long)cmd_id);
            if (wn <= 0 || !qm_io_queue_raw(&io, wmsg, (size_t)wn)) {
              loop_failed = true;
              break;
            }
          }
        }
      }

      bool any_more = false;
      Sync2wUplinkMetaC last_meta;
      memset(&last_meta, 0, sizeof(last_meta));
      bool got_frame = false;
      uint64_t burst_t0 = 0ULL, burst_t1 = 0ULL;
      uint32_t burst_frames = 0u;
      size_t burst_bytes = 0u;

      for (int b = 0; b < SYNC2W_BURST_MAX_FRAMES && eng.connected && !g_qm_stop; ++b) {
        bool more = false;
        Sync2wUplinkMetaC meta;
        uint64_t t_pre = qm_now_ns();
        size_t n = qm_engine_poll_uplink(&eng, ul_buf, &more, &meta);
        got_frame = true;
        last_meta = meta;
        any_more = more;
        if (n > 0u) {
          if (burst_frames == 0u) burst_t0 = t_pre;
          burst_frames++;
          burst_bytes += n;
          burst_t1 = qm_now_ns();
          if (!qm_record_feed(&io, ul_buf, n)) break;
        } else if (!qm_record_feed(&io, ul_buf, 0u)) {
          break;
        }
        if (!more) break;
      }
      if (burst_frames >= 6u && burst_bytes >= 300u && burst_t1 > burst_t0) {
        eng.stats.uni_rx_bytes += (uint64_t)burst_bytes;
        eng.stats.uni_rx_ns += (burst_t1 - burst_t0);
      }
      if (io.failed) {
        loop_failed = true;
        break;
      }
      if (!g_qm_stop && !qm_link_proof_update(&proof, &eng, got_frame ? &last_meta : NULL, &io)) {
        if (!g_qm_stop || io.failed) loop_failed = true;
        break;
      }

      uint64_t now = qm_now_ns();
      if (now - status_ns >= 1000000000ULL) {
        if (!qm_queue_status(&io, &eng.stats, proof.verified_ns)) {
          loop_failed = true;
          break;
        }
        status_ns = now;
      }
      if (!qm_flush_stdout(&io)) {
        loop_failed = true;
        break;
      }
      if (!any_more && !g_qm_stop) {
        pfd.fd = STDIN_FILENO;
        pfd.events = POLLIN;
        pfd.revents = 0;
        (void)poll(&pfd, 1, 2);
      }
    }
    if ((clean_stop || g_qm_stop) && !loop_failed && !io.failed) rc = 0;
  } while (0);

  if (engine_active) {
    qm_engine_send_exit(&eng);
  }
  qm_pin_owner_close(&gpio, true);
  close(lock_fd);
  return rc;
}

/* Offline virtual ESP32-C5 SYNC-2W v4 simulator for --self-test */
typedef struct {
  uint64_t sim_ns;
  volatile uint32_t* regs;
  uint32_t miso_mask;
  int phase;
  int bit_idx;
  bool prev_clk, exited;
  uint8_t tx_buf[64], grant_buf[4], rx_buf[64];
  uint8_t tx_seq, rx_ack_seq, last_dl_len;
  uint8_t last_dl_payload[64];
  uint8_t pending_reply[256];
  size_t pending_reply_len, pending_reply_off;
} QmSelfTestSim;

static uint64_t qm_sim_now(void* ctx) { return ((QmSelfTestSim*)ctx)->sim_ns; }

static void qm_sim_wait(void* ctx, uint64_t target_ns) {
  QmSelfTestSim* s = (QmSelfTestSim*)ctx;
  if (target_ns > s->sim_ns) s->sim_ns = target_ns;
}

static void qm_sim_set_sdio(QmSelfTestSim* s, int lvl) {
  if (lvl) s->regs[REG_GPLEV0] |= s->miso_mask;
  else s->regs[REG_GPLEV0] &= ~s->miso_mask;
}

static void qm_sim_arm_ul(QmSelfTestSim* s) {
  memset(s->tx_buf, 0, sizeof(s->tx_buf));
  size_t rem = s->pending_reply_len - s->pending_reply_off;
  size_t chunk = rem > SYNC2W_MAX_TX_PAYLOAD ? SYNC2W_MAX_TX_PAYLOAD : rem;
  uint8_t flags = (rem > chunk) ? SYNC2W_FLAG_MORE_TX : 0u;
  s->tx_buf[0] = SYNC2W_UPLINK_MAGIC;
  s->tx_buf[1] = (uint8_t)((SYNC2W_PROTO_VER << 4) | (flags & 0x0Fu));
  s->tx_buf[2] = s->tx_seq;
  s->tx_buf[3] = s->rx_ack_seq;
  s->tx_buf[4] = (uint8_t)chunk;
  if (chunk > 0u) memcpy(s->tx_buf + 5u, s->pending_reply + s->pending_reply_off, chunk);
  uint16_t crc = sync2w_crc16_ccitt(s->tx_buf, 61u);
  s->tx_buf[61] = (uint8_t)(crc >> 8);
  s->tx_buf[62] = (uint8_t)(crc & 0xFFu);
  s->tx_buf[63] = 0x00u;
}

static void qm_sim_clk_hook(void* ctx, bool clk_high, bool sdio_out_en, int sdio_out_val) {
  QmSelfTestSim* s = (QmSelfTestSim*)ctx;
  s->sim_ns += 50ULL;
  if (s->exited || clk_high == s->prev_clk) return;
  s->prev_clk = clk_high;

  if (clk_high) {
    if (s->phase == 0) {
      int bit = (s->bit_idx < 504) ? ((s->tx_buf[s->bit_idx >> 3] >> (7 - (s->bit_idx & 7))) & 1) : 0;
      qm_sim_set_sdio(s, bit);
    } else if (s->phase == 2) {
      int bit = (s->bit_idx < 16) ? ((s->grant_buf[s->bit_idx >> 3] >> (7 - (s->bit_idx & 7))) & 1) : 0;
      qm_sim_set_sdio(s, bit);
    }
    return;
  }

  if (s->phase == 1 || s->phase == 3) {
    int sample = sdio_out_en ? sdio_out_val : 1;
    if (sample) s->rx_buf[s->bit_idx >> 3] |= (uint8_t)(0x80u >> (s->bit_idx & 7));
  }
  s->bit_idx++;

  if (s->phase == 0 && s->bit_idx == SYNC2W_UPLINK_CLOCKS) {
    s->phase = 1;
    s->bit_idx = 0;
    memset(s->rx_buf, 0, sizeof(s->rx_buf));
    qm_sim_set_sdio(s, 1);
  } else if (s->phase == 1 && s->bit_idx == SYNC2W_TOKEN_CLOCKS) {
    uint8_t b0 = s->rx_buf[0], b1 = s->rx_buf[1];
    uint8_t exp_b1 = (uint8_t)((sync2w_crc7_byte(b0) << 1u) | 0x01u);
    uint8_t op = (b0 >> 5u) & 0x07u, seq5 = b0 & 0x1Fu;
    bool valid = (b1 == exp_b1);
    if (valid && op == SYNC2W_TOK_EXIT_TO_UART && seq5 == SYNC2W_EXIT_MAGIC_SEQ) {
      s->exited = true;
      s->phase = 4;
      qm_sim_set_sdio(s, 1);
      return;
    }
    if (valid && (op == SYNC2W_TOK_ACK_NEXT || op == SYNC2W_TOK_REQ_DL_ACK) && seq5 == (s->tx_seq & 0x1Fu)) {
      size_t chunk = s->tx_buf[4];
      if (chunk > 0u) {
        s->pending_reply_off += chunk;
        s->tx_seq++;
      }
    }
    if (valid && (op == SYNC2W_TOK_REQ_DL_ACK || op == SYNC2W_TOK_REQ_DL_NACK)) {
      s->grant_buf[0] = (uint8_t)(0x40u | (1u << 5u) | (s->tx_seq & 0x1Fu));
      s->grant_buf[1] = (uint8_t)(~s->grant_buf[0]);
      s->grant_buf[2] = 0x00u;
      s->phase = 2;
      s->bit_idx = 0;
      qm_sim_set_sdio(s, 0);
    } else {
      qm_sim_arm_ul(s);
      s->phase = 0;
      s->bit_idx = 0;
      qm_sim_set_sdio(s, 0);
    }
  } else if (s->phase == 2 && s->bit_idx == SYNC2W_GRANT_CLOCKS) {
    s->phase = 3;
    s->bit_idx = 0;
    memset(s->rx_buf, 0, sizeof(s->rx_buf));
    qm_sim_set_sdio(s, 1);
  } else if (s->phase == 3 && s->bit_idx == SYNC2W_DOWNLINK_CLOCKS) {
    uint8_t seq = s->rx_buf[1], plen = s->rx_buf[2];
    uint16_t got_crc = (uint16_t)(((uint16_t)s->rx_buf[60] << 8u) | s->rx_buf[61]);
    uint8_t tail = (uint8_t)((((uint8_t)(~seq)) << 1u) | 0x01u);
    if (s->rx_buf[0] == SYNC2W_DOWNLINK_MAGIC && plen <= SYNC2W_MAX_DL_PAYLOAD &&
        got_crc == sync2w_crc16_ccitt(s->rx_buf, 60u) && s->rx_buf[62] == tail) {
      s->rx_ack_seq = seq;
      s->last_dl_len = plen;
      memcpy(s->last_dl_payload, s->rx_buf + 3u, plen);
    }
    qm_sim_arm_ul(s);
    s->phase = 0;
    s->bit_idx = 0;
    qm_sim_set_sdio(s, 0);
  }
}

static int qm_run_self_test(void) {
  /* 1. Command allowlist parity (including 6-field COORD and TO,<mac12>,COORD) */
  const char* ok_hello = "#HELLO*42\n";
  const char* ok_clock = "#CLOCK,0000000000000001,0000000000000002*4B\n";
  const char* ok_coord = "#COORD,0123456789abcdef,00000001,00000002,100,200*7F\n";
  const char* ok_to_coord = "#TO,0123456789ab,COORD,0123456789abcdef,00000001,00000002,100,200*66\n";
  const char* bad_zero = "#CLOCK,0000000000000000,0000000000000002*4A\n";
  const char* bad_cmd = "#SYNC2W,1*7F\n";
  const char* bad_coord = "#COORD,garbage*0C\n";
  const char* bad_to_coord = "#TO,0123456789ab,COORD*4C\n";
  if (!qm_validate_companion_command((const uint8_t*)ok_hello, strlen(ok_hello))) return 10;
  if (!qm_validate_companion_command((const uint8_t*)ok_clock, strlen(ok_clock))) return 11;
  if (!qm_validate_companion_command((const uint8_t*)ok_coord, strlen(ok_coord))) return 111;
  if (!qm_validate_companion_command((const uint8_t*)ok_to_coord, strlen(ok_to_coord))) return 112;
  if (qm_validate_companion_command((const uint8_t*)bad_zero, strlen(bad_zero))) return 12;
  if (qm_validate_companion_command((const uint8_t*)bad_cmd, strlen(bad_cmd))) return 13;
  if (qm_validate_companion_command((const uint8_t*)bad_coord, strlen(bad_coord))) return 113;
  if (qm_validate_companion_command((const uint8_t*)bad_to_coord, strlen(bad_to_coord))) return 114;

  /* 2. Strict JSON + Base64 command parsing */
  const char* jcmd = "{\"id\":7,\"line\":\"I0hFTExPKjQyCg==\"}";
  uint64_t cid = 0ULL;
  uint8_t decoded[64];
  size_t dlen = 0u;
  if (!qm_parse_command_json(jcmd, strlen(jcmd), &cid, decoded, sizeof(decoded), &dlen)) return 14;
  if (cid != 7ULL || dlen != strlen(ok_hello) || memcmp(decoded, ok_hello, dlen) != 0) return 15;
  if (qm_parse_command_json("{\"id\":0,\"line\":\"I0hFTExPKjQyCg==\"}", 34u, &cid, decoded, sizeof(decoded), &dlen)) return 16;

  /* 3. Busy pin refusal leaves all pin functions untouched, including BCM23 (C-01) */
  static uint32_t regs[GPIOMEM_MAP_BYTES / 4u];
  memset(regs, 0, sizeof(regs));
  set_pin_fsel(regs, 22, 1u);
  QmGpioCtx busy_gpio;
  memset(&busy_gpio, 0, sizeof(busy_gpio));
  busy_gpio.fd = -1;
  if (qm_pin_owner_acquire_buffer(&busy_gpio, regs) == 0) return 17;
  if (busy_gpio.owned || get_pin_fsel(regs, 22) != 1u || get_pin_fsel(regs, 23) != 0u) return 18;

  /* 4. Closed-loop SYNC-2W v4 transaction, RecordBuffer framing, LinkProof and BCM23=INPUT release */
  memset(regs, 0, sizeof(regs));
  QmGpioCtx gpio;
  memset(&gpio, 0, sizeof(gpio));
  gpio.fd = -1;
  if (qm_pin_owner_acquire_buffer(&gpio, regs) != 0) return 19;
  if (get_pin_fsel(regs, 23) != 0u) return 20;

  static QmSelfTestSim sim;
  memset(&sim, 0, sizeof(sim));
  sim.sim_ns = 1000000000ULL;
  sim.regs = regs;
  sim.miso_mask = (1u << (uint32_t)DEFAULT_MISO_PIN);
  sim.rx_ack_seq = 0xFFu;
  qm_gpio_set_clk(&gpio, false);
  sim.prev_clk = false;
  const char* sample_up = "BOOT notice\n@I,44bd8ddb4668,44bd8ddb4668*05\n";
  sim.pending_reply_len = strlen(sample_up);
  memcpy(sim.pending_reply, sample_up, sim.pending_reply_len);
  qm_sim_arm_ul(&sim);
  qm_sim_set_sdio(&sim, 0);

  gpio.now_hook_ns = qm_sim_now;
  gpio.wait_hook_ns = qm_sim_wait;
  gpio.clk_hook = qm_sim_clk_hook;
  gpio.hook_ctx = &sim;

  QmEngine eng;
  memset(&eng, 0, sizeof(eng));
  eng.gpio = &gpio;
  eng.connected = true;

  static QmWorkerIo io;
  memset(&io, 0, sizeof(io));
  io.now_fn = qm_sim_now;
  io.now_ctx = &sim;

  if (!qm_engine_send_dl_bytes(&eng, (const uint8_t*)ok_hello, strlen(ok_hello), qm_on_uplink_cb, &io)) return 21;
  if (io.failed || sim.last_dl_len != strlen(ok_hello) ||
      memcmp(sim.last_dl_payload, ok_hello, sim.last_dl_len) != 0) return 22;
  io.out_buf[io.out_len] = '\0';
  if (strstr((const char*)io.out_buf, "\"kind\":\"record\"") == NULL) return 23;
  if (strstr((const char*)io.out_buf, "BOOT") != NULL) return 24;

  QmLinkProof lp = {false, 0ULL};
  if (!qm_link_proof_update(&lp, &eng, NULL, &io)) return 25;

  /* 5. Empty ACK frame must not clobber last_tx_seq for a subsequent same-seq data frame */
  uint8_t ul_buf[64];
  bool more = false;
  Sync2wUplinkMetaC meta;
  if (qm_engine_poll_uplink(&eng, ul_buf, &more, &meta) != 0u || !meta.crc_ok) return 28;
  const char* next_up = "@A,1,HELLO,ok,*69\n";
  sim.pending_reply_off = 0u;
  sim.pending_reply_len = strlen(next_up);
  memcpy(sim.pending_reply, next_up, sim.pending_reply_len);
  qm_sim_arm_ul(&sim);
  size_t got2 = qm_engine_poll_uplink(&eng, ul_buf, &more, &meta);
  if (got2 != strlen(next_up) || memcmp(ul_buf, next_up, got2) != 0) return 29;

  /* 6. EXIT_TO_UART must still be sent even when g_qm_stop=1 (SIGTERM shutdown path) */
  g_qm_stop = 1;
  qm_engine_send_exit(&eng);
  g_qm_stop = 0;
  if (!sim.exited) return 26;
  set_pin_fsel(regs, PROTECTED_RST_PIN, 1u);
  qm_pin_owner_close(&gpio, false);
  if (get_pin_fsel(regs, 7) != 0u || get_pin_fsel(regs, 22) != 0u || get_pin_fsel(regs, 23) != 0u) return 27;

  /* 7. Preflight self-test: >512B LED trigger passes; rpi_fw-uart module & enabled fw-uart DT fail closed */
  char pf_tmpl[] = "/tmp/qm-s2w-pf-XXXXXX";
  char* pf_root = mkdtemp(pf_tmpl);
  if (!pf_root) return 30;
  int pf_rc = 0;
  do {
    char p[PATH_MAX], p2[PATH_MAX];
    const char* dirs[] = {
      "dev", "proc", "proc/device-tree", "proc/device-tree/soc",
      "proc/device-tree/soc/gpio@7e200000", "proc/device-tree/soc/gpio@7e200000/spi0_cs_pins",
      "proc/device-tree/soc/spi@7e204000", "proc/device-tree/soc/spi@7e204000/spidev@1",
      "proc/device-tree/gpio-spi-cs", "proc/device-tree/soc/serial@7e000000",
      "sys", "sys/bus", "sys/bus/platform", "sys/bus/platform/drivers",
      "sys/bus/platform/drivers/leds-gpio", "sys/class", "sys/class/leds",
      "sys/class/leds/ext_usb_gpio_fun", "sys/class/leds/ext_usb_gpio_fun/device",
      "sys/class/leds/ext_5v_out", "sys/class/leds/ext_5v_out/device",
    };
    for (size_t i = 0u; i < sizeof(dirs) / sizeof(dirs[0]); ++i) {
      snprintf(p, sizeof(p), "%s/%s", pf_root, dirs[i]);
      if (mkdir(p, 0755) != 0) { pf_rc = 31; break; }
    }
    if (pf_rc) break;
    snprintf(p, sizeof(p), "%s/sys/bus/platform/drivers/leds-gpio", pf_root);
    snprintf(p2, sizeof(p2), "%s/sys/class/leds/ext_usb_gpio_fun/device/driver", pf_root);
    if (symlink(p, p2) != 0) { pf_rc = 32; break; }
    snprintf(p2, sizeof(p2), "%s/sys/class/leds/ext_5v_out/device/driver", pf_root);
    if (symlink(p, p2) != 0) { pf_rc = 32; break; }

    char long_trig[700];
    size_t tpos = 0u;
    tpos += (size_t)snprintf(long_trig + tpos, sizeof(long_trig) - tpos, "[none]");
    for (int k = 0; k < 40 && tpos + 20u < sizeof(long_trig); ++k) {
      tpos += (size_t)snprintf(long_trig + tpos, sizeof(long_trig) - tpos, " phy%drx phy%dtx", k, k);
    }
    tpos += (size_t)snprintf(long_trig + tpos, sizeof(long_trig) - tpos, "\n");

    struct { const char* rel; const void* data; size_t len; } files[] = {
      {"proc/device-tree/model", "Raspberry Pi Compute Module 0 Rev 1.0", 38u},
      {"proc/modules", "snd_bcm2835 1 0 - Live 0\n", 25u},
      {"proc/device-tree/soc/gpio@7e200000/spi0_cs_pins/brcm,pins", "\x00\x00\x00\x08", 4u},
      {"proc/device-tree/soc/spi@7e204000/spidev@1/status", "disabled", 9u},
      {"proc/device-tree/gpio-spi-cs/status", "disabled", 9u},
      {"sys/class/leds/ext_usb_gpio_fun/max_brightness", "1\n", 2u},
      {"sys/class/leds/ext_usb_gpio_fun/trigger", long_trig, tpos},
      {"sys/class/leds/ext_usb_gpio_fun/brightness", "0\n", 2u},
      {"sys/class/leds/ext_5v_out/max_brightness", "1\n", 2u},
      {"sys/class/leds/ext_5v_out/trigger", long_trig, tpos},
      {"sys/class/leds/ext_5v_out/brightness", "255\n", 4u},
    };
    for (size_t i = 0u; i < sizeof(files) / sizeof(files[0]); ++i) {
      snprintf(p, sizeof(p), "%s/%s", pf_root, files[i].rel);
      FILE* fp = fopen(p, "wb");
      if (!fp || fwrite(files[i].data, 1u, files[i].len, fp) != files[i].len || fclose(fp) != 0) {
        pf_rc = 33;
        break;
      }
    }
    if (pf_rc) break;
    if (qm_preflight(pf_root) != 0) { pf_rc = 34; break; }

    /* Must reject rpi_fw-uart in /proc/modules */
    snprintf(p, sizeof(p), "%s/proc/modules", pf_root);
    FILE* fp = fopen(p, "wb");
    if (!fp) { pf_rc = 35; break; }
    fputs("rpi_fw-uart 1 0 - Live 0\n", fp);
    fclose(fp);
    if (qm_preflight(pf_root) == 0) { pf_rc = 36; break; }
    fp = fopen(p, "wb");
    if (!fp) { pf_rc = 35; break; }
    fputs("snd_bcm2835 1 0 - Live 0\n", fp);
    fclose(fp);

    /* Must reject enabled fw-uart DT node */
    snprintf(p, sizeof(p), "%s/proc/device-tree/soc/serial@7e000000/compatible", pf_root);
    fp = fopen(p, "wb");
    if (!fp) { pf_rc = 37; break; }
    fwrite("rpi,fw-uart", 1u, 12u, fp);
    fclose(fp);
    if (qm_preflight(pf_root) == 0) { pf_rc = 38; break; }
  } while (0);

  /* Best-effort cleanup of temp self-test tree */
  const char* cleanup_files[] = {
    "proc/device-tree/soc/serial@7e000000/compatible",
    "proc/device-tree/model", "proc/modules",
    "proc/device-tree/soc/gpio@7e200000/spi0_cs_pins/brcm,pins",
    "proc/device-tree/soc/spi@7e204000/spidev@1/status",
    "proc/device-tree/gpio-spi-cs/status",
    "sys/class/leds/ext_usb_gpio_fun/max_brightness",
    "sys/class/leds/ext_usb_gpio_fun/trigger",
    "sys/class/leds/ext_usb_gpio_fun/brightness",
    "sys/class/leds/ext_usb_gpio_fun/device/driver",
    "sys/class/leds/ext_5v_out/max_brightness",
    "sys/class/leds/ext_5v_out/trigger",
    "sys/class/leds/ext_5v_out/brightness",
    "sys/class/leds/ext_5v_out/device/driver",
  };
  for (size_t i = 0u; i < sizeof(cleanup_files) / sizeof(cleanup_files[0]); ++i) {
    char p[PATH_MAX];
    snprintf(p, sizeof(p), "%s/%s", pf_root, cleanup_files[i]);
    (void)unlink(p);
  }
  const char* cleanup_dirs[] = {
    "sys/class/leds/ext_5v_out/device", "sys/class/leds/ext_5v_out",
    "sys/class/leds/ext_usb_gpio_fun/device", "sys/class/leds/ext_usb_gpio_fun",
    "sys/class/leds", "sys/class", "sys/bus/platform/drivers/leds-gpio",
    "sys/bus/platform/drivers", "sys/bus/platform", "sys/bus", "sys",
    "proc/device-tree/soc/serial@7e000000", "proc/device-tree/gpio-spi-cs",
    "proc/device-tree/soc/spi@7e204000/spidev@1", "proc/device-tree/soc/spi@7e204000",
    "proc/device-tree/soc/gpio@7e200000/spi0_cs_pins", "proc/device-tree/soc/gpio@7e200000",
    "proc/device-tree/soc", "proc/device-tree", "proc", "dev",
  };
  for (size_t i = 0u; i < sizeof(cleanup_dirs) / sizeof(cleanup_dirs[0]); ++i) {
    char p[PATH_MAX];
    snprintf(p, sizeof(p), "%s/%s", pf_root, cleanup_dirs[i]);
    (void)rmdir(p);
  }
  (void)rmdir(pf_root);
  if (pf_rc != 0) return pf_rc;

  printf("qm_sync2w_worker: SELF-TEST PASS (SYNC-2W v4 constrained worker, BCM23=INPUT)\n");
  return 0;
}

int main(int argc, char** argv) {
  if (argc == 2 && strcmp(argv[1], "--self-test") == 0) {
    return qm_run_self_test();
  }
  if (argc == 2 && strcmp(argv[1], "--worker") == 0) {
    return qm_run_worker();
  }
  fprintf(stderr, "This is a private Quartermaster worker\n");
  return 2;
}
