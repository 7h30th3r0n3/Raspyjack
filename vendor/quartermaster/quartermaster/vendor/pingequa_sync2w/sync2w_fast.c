// SPDX-License-Identifier: MIT
/*
 * sync2w_fast.c — Single-file zero-dependency C accelerator for SYNC-2W v4 (/run/ttySCOUT0).
 * Hardware half-duplex (GPSPI2 Mode 1 + PCNT boundary + zero-contention static handshake + APB write barrier).
 * Build binary: cc -O2 -Wall -Wextra -Werror sync2w_fast.c -o sync2w_fast
 * Build shlib:  cc -O2 -Wall -Wextra -Werror -DSYNC2W_SHARED_LIB -shared -fPIC sync2w_fast.c -o libsync2w_fast.so
 */
#if defined(__APPLE__)
#define _DARWIN_C_SOURCE
#else
#define _GNU_SOURCE
#define _XOPEN_SOURCE 700
#endif

#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <poll.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <termios.h>
#include <time.h>
#include <unistd.h>
#ifdef __linux__
#include <sched.h>
#endif

#define SYNC2W_PROTO_VER             4u
#define SYNC2W_UPLINK_MAGIC          0xA5u
#define SYNC2W_DOWNLINK_MAGIC        0x5Au
#define SYNC2W_EXIT_MAGIC_SEQ        0x15u
#define SYNC2W_FRAME_BYTES           64u
#define SYNC2W_UPLINK_WIRE_BYTES     63u
#define SYNC2W_MAX_TX_PAYLOAD        56u
#define SYNC2W_DOWNLINK_WIRE_BYTES   63u
#define SYNC2W_MAX_DL_PAYLOAD        57u
#define SYNC2W_DL_TX_CHUNK           57u
#define SYNC2W_UPLINK_CLOCKS         505
#define SYNC2W_TOKEN_CLOCKS          16
#define SYNC2W_GRANT_CLOCKS          17
#define SYNC2W_DOWNLINK_CLOCKS       504
#define SYNC2W_FLAG_MORE_TX          0x01u
#define SYNC2W_FLAG_RX_FULL          0x02u
#define SYNC2W_FLAG_DL_ERR           0x04u
#define SYNC2W_FLAG_DL_DUP           0x08u

#define SYNC2W_TOK_ACK_NEXT          0u
#define SYNC2W_TOK_NACK_RETRY        1u
#define SYNC2W_TOK_REQ_DL_ACK        2u
#define SYNC2W_TOK_REQ_DL_NACK       3u
#define SYNC2W_TOK_EXIT_TO_UART      4u

#define SYNC2W_WAIT_READY_US         150000u
#define SYNC2W_HIGH_RECHECK_NS       2000ULL
#define SYNC2W_RESYNC_WAIT_MS        280u
#define SYNC2W_MAX_BAD_FRAMES        24u
#define SYNC2W_MAX_RX_FULL_WAITS     250u
#define SYNC2W_BURST_MAX_FRAMES      64
#define TX_PENDING_CAP               16384u
#define RX_RING_CAP                  65536u

#define GPIOMEM_MAP_BYTES            4096u
#define REG_GPFSEL0                  (0x00u / 4u)
#define REG_GPSET0                   (0x1Cu / 4u)
#define REG_GPCLR0                   (0x28u / 4u)
#define REG_GPLEV0                   (0x34u / 4u)
#define REG_GPPUD                    (0x94u / 4u)
#define REG_GPPUDCLK0                (0x98u / 4u)
#define DEFAULT_CLK_PIN              7
#define DEFAULT_MISO_PIN             22
#define PROTECTED_RST_PIN            23 /* C-01: EXT #3 ALWAYS INPUT */
#define GNSS_TX_PIN                  14
#define GNSS_RX_PIN                  15

typedef struct {
  uint8_t magic, version, flags, tx_seq, rx_ack_seq, payload_len, is_empty_fast, crc_ok;
} Sync2wUplinkMetaC;

typedef struct {
  const char *dev_dir, *dt_root, *proc_modules, *rfu_driver_dir, *ext_usb_gpio_fun, *ext_5v_out;
} Sync2wGuardPaths;

typedef struct {
  int rfu_conflict, ext_usb_present, ext_usb_val, ext_5v_val;
  char reason[512];
} Sync2wGuardResult;

typedef struct {
  uint64_t rx_bytes, tx_bytes, uplink_data_frames, uplink_ack_frames, uplink_empty_fast;
  uint64_t uplink_crc_retries, uplink_dup_frames, downlink_frames_ok, downlink_restarts;
  uint64_t downlink_retries, preempt_recoveries, handshakes;
  uint64_t uni_rx_bytes, uni_rx_ns;
} Sync2wStats;

uint16_t sync2w_crc16_ccitt(const uint8_t* data, size_t len) {
  uint16_t crc = 0xFFFFu;
  if (!data) return crc;
  for (size_t i = 0; i < len; ++i) {
    uint8_t x = (uint8_t)((crc >> 8u) ^ data[i]);
    x ^= (uint8_t)(x >> 4u);
    crc = (uint16_t)((crc << 8u) ^ ((uint16_t)x << 12u) ^ ((uint16_t)x << 5u) ^ (uint16_t)x);
  }
  return crc;
}

uint8_t sync2w_crc7_byte(uint8_t b) {
  uint8_t crc = 0u;
  for (int i = 0; i < 8; ++i) {
    crc <<= 1u;
    if (((b & 0x80u) ^ (crc & 0x80u)) != 0u) crc ^= 0x09u;
    b <<= 1u;
  }
  return (uint8_t)(crc & 0x7Fu);
}

void sync2w_encode_token(uint8_t op, uint8_t seq_lo5, uint8_t out_tok[2]) {
  if (!out_tok) return;
  uint8_t b0 = (uint8_t)(((op & 0x07u) << 5u) | (seq_lo5 & 0x1Fu));
  out_tok[0] = b0;
  out_tok[1] = (uint8_t)((sync2w_crc7_byte(b0) << 1u) | 0x01u);
}

size_t sync2w_encode_downlink(uint8_t dl_seq, const uint8_t* payload, size_t len,
                              uint8_t* out_buf, size_t out_cap) {
  if (!out_buf || len > SYNC2W_MAX_DL_PAYLOAD || (len > 0u && !payload) ||
      out_cap < SYNC2W_DOWNLINK_WIRE_BYTES) {
    return 0u;
  }
  memset(out_buf, 0, SYNC2W_DOWNLINK_WIRE_BYTES);
  out_buf[0] = SYNC2W_DOWNLINK_MAGIC;
  out_buf[1] = dl_seq;
  out_buf[2] = (uint8_t)len;
  if (len > 0u) memcpy(out_buf + 3, payload, len);
  uint16_t crc = sync2w_crc16_ccitt(out_buf, 60u);
  out_buf[60] = (uint8_t)(crc >> 8u);
  out_buf[61] = (uint8_t)(crc & 0xFFu);
  out_buf[62] = (uint8_t)(((uint8_t)(~dl_seq) << 1u) | 0x01u);
  return SYNC2W_DOWNLINK_WIRE_BYTES;
}

int sync2w_decode_uplink_len(const uint8_t* frame, size_t buf_len, Sync2wUplinkMetaC* out_meta) {
  if (!out_meta) return 0;
  memset(out_meta, 0, sizeof(*out_meta));
  if (!frame || buf_len < SYNC2W_UPLINK_WIRE_BYTES) return 0;
  out_meta->magic = frame[0];
  if (frame[0] != SYNC2W_UPLINK_MAGIC) return 0;
  out_meta->version = (uint8_t)((frame[1] >> 4u) & 0x0Fu);
  out_meta->flags = (uint8_t)(frame[1] & 0x0Fu);
  out_meta->tx_seq = frame[2];
  out_meta->rx_ack_seq = frame[3];
  out_meta->payload_len = frame[4];
  if (out_meta->version != SYNC2W_PROTO_VER ||
      out_meta->payload_len > SYNC2W_MAX_TX_PAYLOAD) {
    return 0;
  }
  const uint16_t got = (uint16_t)(((uint16_t)frame[61] << 8u) | (uint16_t)frame[62]);
  if (got != sync2w_crc16_ccitt(frame, 61u)) return 0;
  out_meta->crc_ok = 1u;
  return 1;
}

int sync2w_decode_uplink(const uint8_t frame[SYNC2W_FRAME_BYTES], Sync2wUplinkMetaC* out_meta) {
  return sync2w_decode_uplink_len(frame, SYNC2W_UPLINK_WIRE_BYTES, out_meta);
}

int sync2w_validate_pins(int clk_pin, int miso_pin, int allow_gnss_pins, char* err_buf, size_t err_cap) {
  const int pins[2] = {clk_pin, miso_pin};
  const char* names[2] = {"clk_pin", "miso_pin"};
  for (int i = 0; i < 2; ++i) {
    if (pins[i] < 0 || pins[i] > 27) {
      if (err_buf && err_cap) snprintf(err_buf, err_cap, "%s=%d out of range 0..27", names[i], pins[i]);
      return -1;
    }
    if (pins[i] == PROTECTED_RST_PIN) {
      if (err_buf && err_cap) snprintf(err_buf, err_cap, "C-01: %s=BCM23 is INPUT-only", names[i]);
      return -2;
    }
    if (!allow_gnss_pins && (pins[i] == GNSS_TX_PIN || pins[i] == GNSS_RX_PIN)) {
      if (err_buf && err_cap) snprintf(err_buf, err_cap, "%s=BCM%d collides with GNSS UART", names[i], pins[i]);
      return -3;
    }
  }
  if (clk_pin == miso_pin) {
    if (err_buf && err_cap) snprintf(err_buf, err_cap, "clk_pin and miso_pin must differ (BCM%d)", clk_pin);
    return -4;
  }
  return 0;
}

static int read_small_text_file(const char* path, char* buf, size_t cap) {
  if (!path || !buf || cap == 0u) return -1;
  int fd = open(path, O_RDONLY);
  if (fd < 0) return -1;
  ssize_t n = read(fd, buf, cap - 1u);
  close(fd);
  if (n < 0) return -1;
  for (ssize_t i = 0; i < n; ++i) if (buf[i] == '\0') buf[i] = ' ';
  buf[n] = '\0';
  return (int)n;
}

static int parse_strict_sysfs_uint(const char* path, int* out_val) {
  if (!path || !out_val) return -1;
  int fd = open(path, O_RDONLY);
  if (fd < 0) return -1;
  char buf[32];
  ssize_t rn = read(fd, buf, sizeof(buf));
  close(fd);
  if (rn <= 0 || rn >= (ssize_t)sizeof(buf)) return -1;
  for (ssize_t i = 0; i < rn; ++i) {
    if (buf[i] == '\0') return -1;
  }
  while (rn > 0 && (buf[rn - 1] == '\n' || buf[rn - 1] == '\r')) --rn;
  if (rn == 0) return -1;
  unsigned long acc = 0UL;
  for (ssize_t i = 0; i < rn; ++i) {
    if (buf[i] < '0' || buf[i] > '9') return -1;
    unsigned long digit = (unsigned long)(buf[i] - '0');
    if (acc > ((unsigned long)INT_MAX - digit) / 10UL) return -1;
    acc = acc * 10UL + digit;
  }
  *out_val = (int)acc;
  return 0;
}

static bool contains_ci(const char* hay, const char* needle) {
  if (!hay || !needle || !*needle) return false;
  const size_t nlen = strlen(needle);
  for (const char* p = hay; *p; ++p) {
    size_t k = 0;
    while (k < nlen && p[k]) {
      char a = (p[k] >= 'A' && p[k] <= 'Z') ? (char)(p[k] + 32) : p[k];
      char b = (needle[k] >= 'A' && needle[k] <= 'Z') ? (char)(needle[k] + 32) : needle[k];
      if (a != b) break;
      ++k;
    }
    if (k == nlen) return true;
  }
  return false;
}

static bool is_rfu_bound_entry(const char* dir_path, const char* name) {
  if (!dir_path || !name || name[0] == '.' || !strcmp(name, "bind") ||
      !strcmp(name, "unbind") || !strcmp(name, "uevent") || !strcmp(name, "module")) return false;
  char p[PATH_MAX];
  int n = snprintf(p, sizeof(p), "%s/%s", dir_path, name);
  struct stat st;
  return n > 0 && (size_t)n < sizeof(p) && lstat(p, &st) == 0 && (S_ISLNK(st.st_mode) || S_ISDIR(st.st_mode));
}

static int scan_dt_tree_for_rfu(const char* dir_path, int depth, char* hit_buf, size_t hit_cap) {
  if (!dir_path || depth > 8) return 0;
  DIR* d = opendir(dir_path);
  if (!d) return 0;
  int found = 0;
  struct dirent* ent;
  while ((ent = readdir(d)) != NULL) {
    if (!strcmp(ent->d_name, ".") || !strcmp(ent->d_name, "..")) continue;
    char child[PATH_MAX], sub[PATH_MAX], txt[256];
    int cn = snprintf(child, sizeof(child), "%s/%s", dir_path, ent->d_name);
    struct stat st;
    if (cn <= 0 || (size_t)cn >= sizeof(child) || lstat(child, &st) != 0 || !S_ISDIR(st.st_mode)) continue;
    bool matched = contains_ci(ent->d_name, "rpi-fw-uart") || contains_ci(ent->d_name, "fw-uart") ||
                   contains_ci(ent->d_name, "fw_uart");
    if (!matched) {
      int pn = snprintf(sub, sizeof(sub), "%s/compatible", child);
      if (pn > 0 && (size_t)pn < sizeof(sub) && read_small_text_file(sub, txt, sizeof(txt)) > 0)
        matched = contains_ci(txt, "rpi-fw-uart") || contains_ci(txt, "firmware-uart");
    }
    if (matched) {
      int sn = snprintf(sub, sizeof(sub), "%s/status", child);
      bool dis = sn > 0 && (size_t)sn < sizeof(sub) &&
                 read_small_text_file(sub, txt, sizeof(txt)) > 0 && contains_ci(txt, "disabled");
      if (!dis) {
        found = 1;
        if (hit_buf && hit_cap) snprintf(hit_buf, hit_cap, "dt:%.*s", (hit_cap > 4u) ? (int)(hit_cap - 4u) : 0, child);
        break;
      }
    }
    if (scan_dt_tree_for_rfu(child, depth + 1, hit_buf, hit_cap)) { found = 1; break; }
  }
  closedir(d);
  return found;
}

static void scan_guards_internal(const Sync2wGuardPaths* paths, Sync2wGuardResult* res) {
  memset(res, 0, sizeof(*res));
  res->ext_usb_val = res->ext_5v_val = -1;
  if (paths->dev_dir) {
    DIR* d = opendir(paths->dev_dir);
    if (d) {
      struct dirent* ent;
      while ((ent = readdir(d)) != NULL) {
        if (strncmp(ent->d_name, "ttyRFU", 6) == 0) {
          res->rfu_conflict = 1;
          snprintf(res->reason, sizeof(res->reason), "dev:%s/%s", paths->dev_dir, ent->d_name);
          break;
        }
      }
      closedir(d);
    }
  }
  if (!res->rfu_conflict && paths->dt_root && scan_dt_tree_for_rfu(paths->dt_root, 0, res->reason, sizeof(res->reason)))
    res->rfu_conflict = 1;
  if (!res->rfu_conflict && paths->proc_modules) {
    FILE* fp = fopen(paths->proc_modules, "r");
    if (fp) {
      bool at_bol = true;
      char line[256];
      while (fgets(line, sizeof(line), fp)) {
        if (at_bol && (!strncmp(line, "rpi_fw_uart", 11) || !strncmp(line, "rpi-fw-uart", 11))) {
          char sep = line[11];
          if (sep == ' ' || sep == '\t' || sep == '\n' || sep == '\r' || sep == '\0') {
            res->rfu_conflict = 1;
            snprintf(res->reason, sizeof(res->reason), "module:%.11s", line);
            break;
          }
        }
        at_bol = (strchr(line, '\n') != NULL);
      }
      fclose(fp);
    }
  }
  if (!res->rfu_conflict && paths->rfu_driver_dir) {
    DIR* d = opendir(paths->rfu_driver_dir);
    if (d) {
      struct dirent* ent;
      while ((ent = readdir(d)) != NULL) {
        if (is_rfu_bound_entry(paths->rfu_driver_dir, ent->d_name)) {
          res->rfu_conflict = 1;
          snprintf(res->reason, sizeof(res->reason), "driver:%s", ent->d_name);
          break;
        }
      }
      closedir(d);
    }
  }
  struct stat est;
  if (paths->ext_usb_gpio_fun && lstat(paths->ext_usb_gpio_fun, &est) == 0) {
    res->ext_usb_present = 1;
    if (parse_strict_sysfs_uint(paths->ext_usb_gpio_fun, &res->ext_usb_val) != 0) res->ext_usb_val = -1;
  }
  if (paths->ext_5v_out) {
    if (parse_strict_sysfs_uint(paths->ext_5v_out, &res->ext_5v_val) != 0) res->ext_5v_val = -1;
  }
}

static void attempt_unload_rfu_c(const Sync2wGuardPaths* paths) {
  if (paths->rfu_driver_dir) {
    char unbind_path[PATH_MAX];
    int un = snprintf(unbind_path, sizeof(unbind_path), "%s/unbind", paths->rfu_driver_dir);
    DIR* d = (un > 0 && (size_t)un < sizeof(unbind_path)) ? opendir(paths->rfu_driver_dir) : NULL;
    if (d) {
      struct dirent* ent;
      while ((ent = readdir(d)) != NULL) {
        if (!is_rfu_bound_entry(paths->rfu_driver_dir, ent->d_name)) continue;
        int fd = open(unbind_path, O_WRONLY);
        if (fd >= 0) { ssize_t wr = write(fd, ent->d_name, strlen(ent->d_name)); (void)wr; close(fd); }
      }
      closedir(d);
    }
  }
  pid_t pid = fork();
  if (pid == 0) {
    int nfd = open("/dev/null", O_RDWR);
    if (nfd >= 0) { dup2(nfd, STDOUT_FILENO); dup2(nfd, STDERR_FILENO); close(nfd); }
    char* const argv[] = {"rmmod", "rpi_fw_uart", NULL};
    execvp("rmmod", argv);
    _exit(127);
  } else if (pid > 0) {
    int status = 0;
    (void)waitpid(pid, &status, 0);
  }
}

int sync2w_check_guards(int clk_pin, int miso_pin, int unload_rfu, int enforce_ext_usb_zero,
                        int allow_gnss_pins, const Sync2wGuardPaths* custom_paths,
                        char* err_buf, size_t err_cap) {
  int pin_rc = sync2w_validate_pins(clk_pin, miso_pin, allow_gnss_pins, err_buf, err_cap);
  if (pin_rc != 0) return pin_rc;
  Sync2wGuardPaths defaults = {
      "/dev", "/proc/device-tree", "/proc/modules", "/sys/bus/platform/drivers/rpi-fw-uart",
      "/sys/class/leds/ext_usb_gpio_fun/brightness", "/sys/class/leds/ext_5v_out/brightness",
  };
  const Sync2wGuardPaths* p = custom_paths ? custom_paths : &defaults;
  Sync2wGuardResult res;
  scan_guards_internal(p, &res);
  if (res.rfu_conflict) {
    if (!unload_rfu) {
      if (err_buf && err_cap) snprintf(err_buf, err_cap, "BLOCKED: rpi-fw-uart conflict (%s)", res.reason);
      return -10;
    }
    attempt_unload_rfu_c(p);
    scan_guards_internal(p, &res);
    if (res.rfu_conflict) {
      if (err_buf && err_cap) snprintf(err_buf, err_cap, "BLOCKED: --unload-rfu failed (%s)", res.reason);
      return -11;
    }
  }
  if (res.ext_usb_present && res.ext_usb_val != 0) {
    if (enforce_ext_usb_zero && p->ext_usb_gpio_fun) {
      int fd = open(p->ext_usb_gpio_fun, O_WRONLY);
      if (fd >= 0) { ssize_t wr = write(fd, "0\n", 2); (void)wr; close(fd); }
      scan_guards_internal(p, &res);
    }
    if (res.ext_usb_val != 0) {
      if (err_buf && err_cap) snprintf(err_buf, err_cap, "BLOCKED (C-01): ext_usb_gpio_fun invalid/non-zero");
      return -12;
    }
  }
  return 0;
}

static inline uint32_t get_pin_fsel(volatile uint32_t* regs, int pin) {
  return (regs[REG_GPFSEL0 + (uint32_t)(pin / 10)] >> (uint32_t)((pin % 10) * 3)) & 7u;
}

static inline void set_pin_fsel(volatile uint32_t* regs, int pin, uint32_t mode) {
  const uint32_t r = REG_GPFSEL0 + (uint32_t)(pin / 10), s = (uint32_t)((pin % 10) * 3);
  regs[r] = (regs[r] & ~(7u << s)) | ((mode & 7u) << s);
}

int sync2w_gpiomem_setup_buffer(volatile uint32_t* regs, int clk_pin, int miso_pin, int* out_bcm23_corrected) {
  if (!regs) return -1;
  if (sync2w_validate_pins(clk_pin, miso_pin, 1, NULL, 0) != 0) return -2;
  if (out_bcm23_corrected) *out_bcm23_corrected = 0;
  if (get_pin_fsel(regs, PROTECTED_RST_PIN) != 0u) {
    set_pin_fsel(regs, PROTECTED_RST_PIN, 0u);
    if (out_bcm23_corrected) *out_bcm23_corrected = 1;
  }
  set_pin_fsel(regs, miso_pin, 0u);
  regs[REG_GPSET0] = (1u << (uint32_t)clk_pin);
  set_pin_fsel(regs, clk_pin, 1u);
  (void)regs[REG_GPLEV0];
  return 0;
}

#ifndef SYNC2W_SHARED_LIB

static volatile sig_atomic_t g_stop_requested = 0;
static void on_signal(int sig) { (void)sig; g_stop_requested = 1; }

static inline uint64_t now_ns(void) {
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return (uint64_t)ts.tv_sec * 1000000000ULL + (uint64_t)ts.tv_nsec;
}

static inline uint64_t busy_wait_until_ns(uint64_t target_ns) {
  uint64_t t = now_ns();
  while (t < target_ns) t = now_ns();
  return t;
}

static void sleep_us(uint32_t us) {
  struct timespec ts = {(time_t)(us / 1000000u), (long)((us % 1000000u) * 1000u)};
  nanosleep(&ts, NULL);
}

static void sleep_ms(uint32_t ms) { sleep_us(ms * 1000u); }

#ifdef __linux__
static void apply_linux_tuning(int cpu_arg, int rt_prio) {
  bool got_rt = false;
  if (rt_prio > 0) {
    struct sched_param sp = {0};
    sp.sched_priority = rt_prio;
    if (sched_setscheduler(0, SCHED_FIFO, &sp) == 0) got_rt = true;
    else fprintf(stderr, "sync2w_fast: SCHED_FIFO prio=%d unavailable (%s), keeping SCHED_OTHER\n", rt_prio, strerror(errno));
  }
  if (cpu_arg >= 0 || (cpu_arg == -2 && got_rt)) {
    int target = cpu_arg;
    if (target < 0) {
      long n = sysconf(_SC_NPROCESSORS_ONLN);
      if (n <= 0) n = sysconf(_SC_NPROCESSORS_CONF);
      target = (n > 1) ? (int)(n - 1) : 0;
    }
    cpu_set_t set;
    CPU_ZERO(&set);
    if (target >= 0 && target < CPU_SETSIZE) CPU_SET(target, &set);
    if (target < 0 || target >= CPU_SETSIZE || sched_setaffinity(0, sizeof(set), &set) != 0) {
      if (cpu_arg >= 0)
        fprintf(stderr, "sync2w_fast: warn: sched_setaffinity(cpu=%d) failed (%s), keeping default affinity\n",
                cpu_arg, strerror(errno));
    }
  }
}
#else
static void apply_linux_tuning(int cpu_arg, int rt_prio) { (void)cpu_arg; (void)rt_prio; }
#endif

typedef struct {
  int fd, clk_pin, miso_pin, bcm23_corrected;
  volatile uint32_t* regs;
  uint32_t clk_mask, miso_mask, half_period_ns;
  bool is_virtual;
  uint64_t (*now_hook_ns)(void* ctx);
  void (*wait_hook_ns)(void* ctx, uint64_t target_ns);
  void (*clk_hook)(void* ctx, bool clk_high, bool sdio_out_en, int sdio_out_val);
  void* hook_ctx;
} GpioMemCtx;

static void bcm2837_set_pull(volatile uint32_t* regs, int pin, uint32_t pud_mode) {
  /* BCM2835/2837 ARM Peripherals §6.1: 0=Off, 1=PullDown, 2=PullUp */
  regs[REG_GPPUD] = pud_mode;
  (void)regs[REG_GPLEV0];
  busy_wait_until_ns(now_ns() + 5000ULL);
  regs[REG_GPPUDCLK0] = (1u << (uint32_t)pin);
  (void)regs[REG_GPLEV0];
  busy_wait_until_ns(now_ns() + 5000ULL);
  regs[REG_GPPUD] = 0u;
  regs[REG_GPPUDCLK0] = 0u;
  (void)regs[REG_GPLEV0];
}

static int gpiomem_open(GpioMemCtx* g, const char* path, int clk_pin, int miso_pin, uint32_t half_ns) {
  if (!g || !path || clk_pin < 0 || clk_pin > 27 || miso_pin < 0 || miso_pin > 27) {
    fprintf(stderr, "sync2w_fast: invalid gpiomem pin range (clk=%d miso=%d)\n", clk_pin, miso_pin);
    return -1;
  }
  memset(g, 0, sizeof(*g));
  g->fd = -1;
  g->clk_pin = clk_pin;
  g->miso_pin = miso_pin;
  g->clk_mask = (1u << (uint32_t)clk_pin);
  g->miso_mask = (1u << (uint32_t)miso_pin);
  g->half_period_ns = half_ns;
  int flags = O_RDWR;
#ifdef O_SYNC
  flags |= O_SYNC;
#endif
  g->fd = open(path, flags);
  if (g->fd < 0) { fprintf(stderr, "sync2w_fast: open(%s) failed: %s\n", path, strerror(errno)); return -1; }
  void* map = mmap(NULL, GPIOMEM_MAP_BYTES, PROT_READ | PROT_WRITE, MAP_SHARED, g->fd, 0);
  if (map == MAP_FAILED) {
    fprintf(stderr, "sync2w_fast: mmap(%s) failed: %s\n", path, strerror(errno));
    close(g->fd);
    g->fd = -1;
    return -1;
  }
  g->regs = (volatile uint32_t*)map;
  if (sync2w_gpiomem_setup_buffer(g->regs, clk_pin, miso_pin, &g->bcm23_corrected) != 0) {
    munmap((void*)g->regs, GPIOMEM_MAP_BYTES);
    close(g->fd);
    g->regs = NULL;
    g->fd = -1;
    return -1;
  }
  /* Enable internal pull-up on BCM22 (SDIO) for zero-contention Turnaround A */
  bcm2837_set_pull(g->regs, miso_pin, 2u);
  if (g->bcm23_corrected) fprintf(stderr, "sync2w_fast: WARNING corrected BCM23 back to INPUT (C-01)\n");
  return 0;
}

static void gpiomem_close(GpioMemCtx* g) {
  if (g->regs) {
    set_pin_fsel(g->regs, g->miso_pin, 0u);
    set_pin_fsel(g->regs, g->clk_pin, 0u);
    set_pin_fsel(g->regs, PROTECTED_RST_PIN, 0u);
    (void)g->regs[REG_GPLEV0];
    munmap((void*)g->regs, GPIOMEM_MAP_BYTES);
    g->regs = NULL;
  }
  if (g->fd >= 0) { close(g->fd); g->fd = -1; }
}

static inline uint64_t gpio_now_ns(const GpioMemCtx* g) {
  return __builtin_expect(g->now_hook_ns != NULL, 0) ? g->now_hook_ns(g->hook_ctx) : now_ns();
}

static inline void gpio_wait_ns(const GpioMemCtx* g, uint64_t dt_ns) {
  const uint64_t target = gpio_now_ns(g) + dt_ns;
  if (__builtin_expect(g->wait_hook_ns != NULL, 0)) {
    g->wait_hook_ns(g->hook_ctx, target);
  } else {
    (void)busy_wait_until_ns(target);
  }
}

static inline uint64_t gpio_busy_wait_until_ns(const GpioMemCtx* g, uint64_t target_ns) {
  if (__builtin_expect(g->wait_hook_ns != NULL, 0)) {
    g->wait_hook_ns(g->hook_ctx, target_ns);
    return gpio_now_ns(g);
  }
  return busy_wait_until_ns(target_ns);
}

static inline int gpio_read_sdio(const GpioMemCtx* g) {
  return (g->regs[REG_GPLEV0] & g->miso_mask) ? 1 : 0;
}

static inline void gpio_set_clk(GpioMemCtx* g, bool high) {
  g->regs[high ? REG_GPSET0 : REG_GPCLR0] = g->clk_mask;
  (void)g->regs[REG_GPLEV0]; /* BCM2837 APB write-flush barrier */
  if (__builtin_expect(g->clk_hook != NULL, 0)) {
    const bool out_en = (get_pin_fsel(g->regs, g->miso_pin) == 1u);
    g->clk_hook(g->hook_ctx, high, out_en, gpio_read_sdio(g));
  }
}

static inline void gpio_set_sdio_out(GpioMemCtx* g, int bit_val) {
  g->regs[bit_val ? REG_GPSET0 : REG_GPCLR0] = g->miso_mask;
  if (__builtin_expect(g->is_virtual, 0)) {
    if (bit_val) g->regs[REG_GPLEV0] |= g->miso_mask;
    else g->regs[REG_GPLEV0] &= ~g->miso_mask;
  }
}

/* Wait for SDIO target level (0=TX_READY, 1=RX_READY); for target==1, re-verify after 2us (Correction #2) */
static bool gpio_wait_sdio_level(GpioMemCtx* g, int target, uint32_t timeout_us) {
  set_pin_fsel(g->regs, g->miso_pin, 0u);
  (void)g->regs[REG_GPLEV0];
  const uint64_t t0 = gpio_now_ns(g);
  const uint64_t spin_lim = t0 + 1500000ULL;
  const uint64_t deadline = t0 + (uint64_t)timeout_us * 1000ULL;
  while (1) {
    if (gpio_read_sdio(g) == target) {
      if (target == 1) {
        gpio_wait_ns(g, SYNC2W_HIGH_RECHECK_NS);
        if (gpio_read_sdio(g) != 1) continue;
      }
      return true;
    }
    const uint64_t now = gpio_now_ns(g);
    if (now >= deadline) return false;
    if (now >= spin_lim) {
      if (g->wait_hook_ns) g->wait_hook_ns(g->hook_ctx, now + 150000ULL);
      else sleep_us(150u);
    }
  }
}

/* Clock in `nbits` (505 for uplink, 17 for DL_GRANT) in SPI Mode 1 with APB write-flush barriers */
static int gpio_clock_rx_bits(GpioMemCtx* g, uint8_t* out_bytes, int nbits) {
  set_pin_fsel(g->regs, g->miso_pin, 0u);
  (void)g->regs[REG_GPLEV0];
  const size_t full_bytes = (size_t)(nbits / 8);
  memset(out_bytes, 0, full_bytes);
  const uint64_t half_ns = g->half_period_ns;
  int last_bit = 0;
  for (int b = 0; b < nbits; ++b) {
    gpio_set_clk(g, true);
    gpio_wait_ns(g, half_ns);
    const int val = gpio_read_sdio(g);
    gpio_set_clk(g, false);
    if (b < (int)(full_bytes * 8u)) {
      if (val) out_bytes[b >> 3] |= (uint8_t)(0x80u >> (b & 7));
    }
    last_bit = val;
    gpio_wait_ns(g, half_ns);
  }
  return last_bit;
}

/* Clock out `nbits` (16 for token, 504 for downlink) with Pre-Tri-State on final bit (=1) & APB barriers */
static void gpio_clock_tx_bits_pretristate(GpioMemCtx* g, const uint8_t* data, int nbits) {
  const uint64_t half_ns = g->half_period_ns;
  const int first_b = (data[0] & 0x80u) ? 1 : 0;
  gpio_set_sdio_out(g, first_b);
  set_pin_fsel(g->regs, g->miso_pin, 1u);
  (void)g->regs[REG_GPLEV0];

  for (int b = 0; b < nbits; ++b) {
    const int bit_val = (data[b >> 3] & (0x80u >> (b & 7))) ? 1 : 0;
    gpio_set_sdio_out(g, bit_val);
    gpio_set_clk(g, true);
    gpio_wait_ns(g, half_ns);
    if (b == nbits - 1) {
      /* Pre-Tri-State BEFORE falling edge of the final clock (zero dual-output overlap!) */
      set_pin_fsel(g->regs, g->miso_pin, 0u);
      (void)g->regs[REG_GPLEV0];
    }
    gpio_set_clk(g, false);
    gpio_wait_ns(g, half_ns);
  }
}

static bool gpio_bitbang_uart_tx(GpioMemCtx* g, const uint8_t* data, size_t len, uint32_t baud) {
  set_pin_fsel(g->regs, g->miso_pin, 0u);
  (void)g->regs[REG_GPLEV0];
  const uint64_t bit_ns = (1000000000ULL + baud / 2u) / baud, max_jitter_ns = bit_ns / 2u;
  gpio_set_clk(g, true);
  (void)gpio_busy_wait_until_ns(g, gpio_now_ns(g) + 2000000ULL);
  for (size_t i = 0; i < len; ++i) {
    uint8_t byte = data[i];
    uint64_t t_next = gpio_now_ns(g) + bit_ns;
    gpio_set_clk(g, false);
    if ((gpio_busy_wait_until_ns(g, t_next) - t_next) > max_jitter_ns) { gpio_set_clk(g, true); return false; }
    for (int b = 0; b < 8; ++b) {
      gpio_set_clk(g, ((byte >> b) & 1u) != 0u);
      t_next += bit_ns;
      if ((gpio_busy_wait_until_ns(g, t_next) - t_next) > max_jitter_ns) { gpio_set_clk(g, true); return false; }
    }
    gpio_set_clk(g, true);
    t_next += 3ULL * bit_ns;
    (void)gpio_busy_wait_until_ns(g, t_next);
  }
  return true;
}

typedef struct {
  GpioMemCtx* gpio;
  Sync2wStats stats;
  uint8_t next_dl_seq, last_tx_seq;
  bool has_last_tx_seq, last_chunk_saw_peer, connected;
  uint32_t consecutive_bad_frames;
  uint8_t rx_ring[RX_RING_CAP];
  size_t rx_head, rx_tail, rx_count, tx_pending_len;
  uint64_t pty_rx_dropped;
  uint8_t tx_pending[TX_PENDING_CAP];
} Sync2wEngineC;

static void engine_enqueue_rx(Sync2wEngineC* eng, const uint8_t* data, size_t len) {
  for (size_t i = 0; i < len; ++i) {
    if (eng->rx_count == RX_RING_CAP) {
      eng->rx_tail = (eng->rx_tail + 1u) & (RX_RING_CAP - 1u);
      eng->rx_count--;
      eng->pty_rx_dropped++;
    }
    eng->rx_ring[eng->rx_head] = data[i];
    eng->rx_head = (eng->rx_head + 1u) & (RX_RING_CAP - 1u);
    eng->rx_count++;
  }
}

static void engine_flush_pty(Sync2wEngineC* eng, int master_fd) {
  while (eng->rx_count > 0u && master_fd >= 0) {
    size_t contig = RX_RING_CAP - eng->rx_tail;
    if (contig > eng->rx_count) contig = eng->rx_count;
    if (contig > 4096u) contig = 4096u;
    ssize_t wr = write(master_fd, eng->rx_ring + eng->rx_tail, contig);
    if (wr > 0) {
      eng->rx_tail = (eng->rx_tail + (size_t)wr) & (RX_RING_CAP - 1u);
      eng->rx_count -= (size_t)wr;
    } else break;
  }
}

static void engine_sleep_ms(Sync2wEngineC* eng, uint32_t ms) {
  if (eng->gpio && eng->gpio->wait_hook_ns)
    gpio_wait_ns(eng->gpio, (uint64_t)ms * 1000000ULL);
  else
    sleep_ms(ms);
}

static void engine_note_bad_uplink(Sync2wEngineC* eng) {
  eng->consecutive_bad_frames++;
  if (eng->connected && eng->consecutive_bad_frames >= SYNC2W_MAX_BAD_FRAMES) {
    eng->connected = false;
    eng->consecutive_bad_frames = 0u;
  }
}

static void engine_wait_resync_idle(Sync2wEngineC* eng) {
  set_pin_fsel(eng->gpio->regs, eng->gpio->miso_pin, 0u);
  gpio_set_clk(eng->gpio, false);
  eng->stats.preempt_recoveries++;
  engine_sleep_ms(eng, SYNC2W_RESYNC_WAIT_MS);
}

/*
 * Single atomic 4-phase SYNC-2W v4 hardware transaction:
 *   Phase 1: Wait TX_READY(0) -> 505-clock Uplink RX (63B + BUSY=0)
 *   Phase 2: Wait RX_READY(1 + 2us) -> 16-clock CRC-7 Token TX (Pre-Tri-State)
 *   Phase 3 (if has_dl): Wait TX_READY(0) -> 17-clock DL_GRANT RX (2B + BUSY=0)
 *   Phase 4 (if has_dl && rx_ready): Wait RX_READY(1 + 2us) -> 504-clock Downlink TX (63B)
 */
static bool engine_run_cycle(Sync2wEngineC* eng, int master_fd,
                             bool has_dl, uint8_t dl_seq, const uint8_t* dl_payload, size_t dl_len,
                             bool is_exit, bool* out_more_tx, Sync2wUplinkMetaC* out_meta,
                             bool* out_dl_sent, bool* out_dl_rx_full) {
  if (out_more_tx) *out_more_tx = false;
  if (out_meta) memset(out_meta, 0, sizeof(*out_meta));
  if (out_dl_sent) *out_dl_sent = false;
  if (out_dl_rx_full) *out_dl_rx_full = false;

  if (!gpio_wait_sdio_level(eng->gpio, 0, SYNC2W_WAIT_READY_US)) {
    engine_note_bad_uplink(eng);
    return false;
  }

  uint8_t frame[SYNC2W_FRAME_BYTES];
  (void)gpio_clock_rx_bits(eng->gpio, frame, SYNC2W_UPLINK_CLOCKS);

  Sync2wUplinkMetaC meta;
  const bool ul_ok = (sync2w_decode_uplink_len(frame, SYNC2W_UPLINK_WIRE_BYTES, &meta) != 0);
  if (out_meta) *out_meta = meta;

  bool got_payload = false;
  if (ul_ok) {
    eng->consecutive_bad_frames = 0u;
    if (meta.payload_len > 0u) {
      if (eng->has_last_tx_seq && meta.tx_seq == eng->last_tx_seq) {
        eng->stats.uplink_dup_frames++;
      } else {
        eng->has_last_tx_seq = true;
        eng->last_tx_seq = meta.tx_seq;
        engine_enqueue_rx(eng, frame + 5, meta.payload_len);
        engine_flush_pty(eng, master_fd);
        eng->stats.uplink_data_frames++;
        eng->stats.rx_bytes += meta.payload_len;
        got_payload = true;
      }
    } else {
      eng->stats.uplink_empty_fast++;
      eng->stats.uplink_ack_frames++;
    }
    if (out_more_tx) *out_more_tx = ((meta.flags & SYNC2W_FLAG_MORE_TX) != 0u);
  } else {
    if (eng->connected) eng->stats.uplink_crc_retries++;
    engine_note_bad_uplink(eng);
  }

  if (!gpio_wait_sdio_level(eng->gpio, 1, SYNC2W_WAIT_READY_US)) {
    engine_wait_resync_idle(eng);
    return got_payload;
  }

  uint8_t tok[2];
  uint8_t op = ul_ok ? SYNC2W_TOK_ACK_NEXT : SYNC2W_TOK_NACK_RETRY;
  uint8_t seq_lo5 = ul_ok ? (uint8_t)(meta.tx_seq & 0x1Fu) : 0u;
  if (is_exit) {
    op = SYNC2W_TOK_EXIT_TO_UART;
    seq_lo5 = SYNC2W_EXIT_MAGIC_SEQ;
  } else if (has_dl) {
    op = ul_ok ? SYNC2W_TOK_REQ_DL_ACK : SYNC2W_TOK_REQ_DL_NACK;
  }
  sync2w_encode_token(op, seq_lo5, tok);
  gpio_clock_tx_bits_pretristate(eng->gpio, tok, SYNC2W_TOKEN_CLOCKS);

  if (is_exit || !has_dl) {
    return got_payload;
  }

  /* Phase 3: wait for 17-bit DL_GRANT */
  if (!gpio_wait_sdio_level(eng->gpio, 0, SYNC2W_WAIT_READY_US)) {
    engine_wait_resync_idle(eng);
    return got_payload;
  }
  uint8_t grant[4] = {0};
  (void)gpio_clock_rx_bits(eng->gpio, grant, SYNC2W_GRANT_CLOCKS);
  if ((grant[0] & 0xC0u) != 0x40u || grant[1] != (uint8_t)(~grant[0])) {
    eng->stats.downlink_retries++;
    engine_wait_resync_idle(eng);
    return got_payload;
  }
  if ((grant[0] & 0x20u) == 0u) {
    if (out_dl_rx_full) *out_dl_rx_full = true;
    return got_payload;
  }

  /* Phase 4: wait for 504-bit DL RX_READY (1 + 2us) and transmit 63B downlink frame */
  if (!gpio_wait_sdio_level(eng->gpio, 1, SYNC2W_WAIT_READY_US)) {
    engine_wait_resync_idle(eng);
    return got_payload;
  }
  uint8_t dl_wire[SYNC2W_DOWNLINK_WIRE_BYTES];
  if (sync2w_encode_downlink(dl_seq, dl_payload, dl_len, dl_wire, sizeof(dl_wire)) == 0u) {
    return got_payload;
  }
  gpio_clock_tx_bits_pretristate(eng->gpio, dl_wire, SYNC2W_DOWNLINK_CLOCKS);
  if (out_dl_sent) *out_dl_sent = true;
  return got_payload;
}

static bool engine_poll_uplink(Sync2wEngineC* eng, int master_fd, bool* out_more_tx, Sync2wUplinkMetaC* out_meta) {
  return engine_run_cycle(eng, master_fd, false, 0u, NULL, 0u, false, out_more_tx, out_meta, NULL, NULL);
}

static bool engine_send_dl_chunk(Sync2wEngineC* eng, int master_fd,
                                 const uint8_t* payload, size_t len, int max_retries) {
  if (len > SYNC2W_MAX_DL_PAYLOAD) return false;
  const uint8_t dl_seq = eng->next_dl_seq;
  eng->last_chunk_saw_peer = false;
  int err_attempt = 0;
  uint32_t rx_full_waits = 0u;

  while (err_attempt < max_retries) {
    Sync2wUplinkMetaC m1;
    bool more1 = false, dl_sent = false, dl_rx_full = false;
    (void)engine_run_cycle(eng, master_fd, true, dl_seq, payload, len, false,
                           &more1, &m1, &dl_sent, &dl_rx_full);
    if (m1.crc_ok) eng->last_chunk_saw_peer = true;
    if (dl_rx_full) {
      if (rx_full_waits < SYNC2W_MAX_RX_FULL_WAITS) {
        rx_full_waits++;
        engine_sleep_ms(eng, 4u);
        continue;
      }
      return false;
    }
    if (!dl_sent) {
      err_attempt++;
      eng->stats.downlink_retries++;
      continue;
    }

    /* Next Phase 1 uplink carries rx_ack_seq == dl_seq confirmation! */
    Sync2wUplinkMetaC m2;
    bool more2 = false;
    (void)engine_poll_uplink(eng, master_fd, &more2, &m2);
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
        engine_sleep_ms(eng, 4u);
        continue;
      }
    }
    err_attempt++;
    eng->stats.downlink_retries++;
  }
  return false;
}

static size_t engine_send_dl_progress(Sync2wEngineC* eng, int master_fd,
                                      const uint8_t* data, size_t len, bool* out_saw_peer) {
  size_t off = 0u;
  while (off < len) {
    size_t chunk = (len - off > SYNC2W_DL_TX_CHUNK) ? SYNC2W_DL_TX_CHUNK : (len - off);
    if (!engine_send_dl_chunk(eng, master_fd, data + off, chunk, 8)) {
      if (out_saw_peer) *out_saw_peer = eng->last_chunk_saw_peer;
      return off;
    }
    off += chunk;
  }
  if (out_saw_peer) *out_saw_peer = true;
  return off;
}

static void engine_send_exit(Sync2wEngineC* eng) {
  set_pin_fsel(eng->gpio->regs, eng->gpio->miso_pin, 0u);
  gpio_set_clk(eng->gpio, false);
  /* If peer is currently in SYNC-2W Phase 1 (SDIO==0), send EXIT_TO_UART token immediately */
  if (gpio_wait_sdio_level(eng->gpio, 0, 5000u)) {
    (void)engine_run_cycle(eng, -1, false, 0u, NULL, 0u, true, NULL, NULL, NULL, NULL);
  }
  gpio_set_clk(eng->gpio, true);
  eng->connected = false;
}

static bool engine_handshake(Sync2wEngineC* eng, bool reset_first) {
  static const uint8_t kEnterCmd[] = "\n#SYNC2W,1*7F\n";
  if (reset_first) {
    /* If C5 was left mid-frame from a crashed prior session, let 250ms resync land on Phase 1 first */
    if (gpio_read_sdio(eng->gpio) != 0) {
      gpio_set_clk(eng->gpio, false);
      engine_sleep_ms(eng, SYNC2W_RESYNC_WAIT_MS);
    }
    engine_send_exit(eng);
    engine_sleep_ms(eng, 30u);
  }
  for (int attempt = 0; attempt < 8 && !g_stop_requested; ++attempt) {
    eng->next_dl_seq = eng->last_tx_seq = 0u;
    eng->has_last_tx_seq = false;
    eng->consecutive_bad_frames = 0u;
    if (!gpio_bitbang_uart_tx(eng->gpio, kEnterCmd, sizeof(kEnterCmd) - 1u, 115200u)) {
      engine_sleep_ms(eng, 10u);
      continue;
    }
    engine_sleep_ms(eng, 10u);
    gpio_set_clk(eng->gpio, false);
    engine_sleep_ms(eng, 5u);
    if (engine_send_dl_chunk(eng, -1, NULL, 0u, 2)) {
      eng->connected = true;
      eng->consecutive_bad_frames = 0u;
      eng->stats.handshakes++;
      return true;
    }
    engine_send_exit(eng);
    engine_sleep_ms(eng, 30u);
  }
  return false;
}

typedef struct {
  int master_fd, slave_keepalive_fd;
  char slave_path[PATH_MAX], symlink_path[PATH_MAX];
} PtyBridgeC;

static void configure_raw_fd(int fd) {
  struct termios tio;
  if (tcgetattr(fd, &tio) == 0) {
    tio.c_iflag = tio.c_oflag = tio.c_lflag = 0;
    tio.c_cflag = CS8 | CREAD | CLOCAL;
    tio.c_cc[VMIN] = tio.c_cc[VTIME] = 0;
    tcsetattr(fd, TCSANOW, &tio);
  }
}

static int pty_open_bridge(PtyBridgeC* p, const char* symlink_path) {
  memset(p, 0, sizeof(*p));
  p->master_fd = p->slave_keepalive_fd = -1;
  int mfd = posix_openpt(O_RDWR | O_NOCTTY);
  if (mfd < 0) { perror("posix_openpt"); return -1; }
  char* sname = (grantpt(mfd) == 0 && unlockpt(mfd) == 0) ? ptsname(mfd) : NULL;
  if (!sname) { perror("grantpt/unlockpt/ptsname"); close(mfd); return -1; }
  int sfd = open(sname, O_RDWR | O_NOCTTY);
  if (sfd < 0) { perror("open(ptsname)"); close(mfd); return -1; }
  configure_raw_fd(sfd);
  configure_raw_fd(mfd);
  int fl = fcntl(mfd, F_GETFL, 0);
  if (fl >= 0) fcntl(mfd, F_SETFL, fl | O_NONBLOCK);
  (void)chmod(sname, 0660);
  char tmp_link[PATH_MAX];
  int tn = snprintf(tmp_link, sizeof(tmp_link), "%s.tmp.%ld", symlink_path, (long)getpid());
  if (tn <= 0 || (size_t)tn >= sizeof(tmp_link)) { close(sfd); close(mfd); return -1; }
  (void)unlink(tmp_link);
  if (symlink(sname, tmp_link) != 0 || rename(tmp_link, symlink_path) != 0) {
    perror("symlink/rename");
    (void)unlink(tmp_link);
    close(sfd);
    close(mfd);
    return -1;
  }
  p->master_fd = mfd;
  p->slave_keepalive_fd = sfd;
  snprintf(p->slave_path, sizeof(p->slave_path), "%s", sname);
  snprintf(p->symlink_path, sizeof(p->symlink_path), "%s", symlink_path);
  return 0;
}

static void pty_close_bridge(PtyBridgeC* p) {
  if (p->symlink_path[0] != '\0') {
    char target[PATH_MAX];
    ssize_t n = readlink(p->symlink_path, target, sizeof(target) - 1u);
    if (n > 0) { target[n] = '\0'; if (!strcmp(target, p->slave_path)) (void)unlink(p->symlink_path); }
  }
  if (p->slave_keepalive_fd >= 0) { close(p->slave_keepalive_fd); p->slave_keepalive_fd = -1; }
  if (p->master_fd >= 0) { close(p->master_fd); p->master_fd = -1; }
}

/* Closed-loop virtual ESP32-C5 SYNC-2W v4 hardware simulator for --self-test */
typedef struct {
  uint64_t sim_ns;
  volatile uint32_t* regs;
  uint32_t miso_mask;
  int phase; /* 0=UL_TX(505), 1=TOK_RX(16), 2=GRANT_TX(17), 3=DL_RX(504), 4=EXIT */
  int bit_idx;
  bool prev_clk, exited, rx_full_mode, grant_rx_ready, bad_ul_mode;
  uint8_t tx_buf[64], grant_buf[4], rx_buf[64];
  uint8_t tx_seq, rx_ack_seq, last_dl_len;
  uint8_t last_dl_payload[64];
  uint32_t rx_full_countdown, exit_tokens_seen, dl_ok_cnt;
} SelfTestSimV4;

static void simv4_set_sdio(SelfTestSimV4* s, int lvl) {
  if (lvl) s->regs[REG_GPLEV0] |= s->miso_mask;
  else s->regs[REG_GPLEV0] &= ~s->miso_mask;
}

static void simv4_build_ul(SelfTestSimV4* s, const uint8_t* payload, size_t plen, uint8_t flags) {
  memset(s->tx_buf, 0, sizeof(s->tx_buf));
  if (s->bad_ul_mode) {
    memset(s->tx_buf, 0xFF, 63u);
    return;
  }
  s->tx_buf[0] = SYNC2W_UPLINK_MAGIC;
  s->tx_buf[1] = (uint8_t)((SYNC2W_PROTO_VER << 4u) | (flags & 0x0Fu));
  s->tx_buf[2] = s->tx_seq;
  s->tx_buf[3] = s->rx_ack_seq;
  s->tx_buf[4] = (uint8_t)plen;
  if (plen > 0u && payload) memcpy(s->tx_buf + 5, payload, plen);
  uint16_t crc = sync2w_crc16_ccitt(s->tx_buf, 61u);
  s->tx_buf[61] = (uint8_t)(crc >> 8u);
  s->tx_buf[62] = (uint8_t)(crc & 0xFFu);
  s->tx_buf[63] = 0x00u;
}

static uint64_t simv4_now_ns(void* ctx) { return ((SelfTestSimV4*)ctx)->sim_ns; }
static void simv4_wait_ns(void* ctx, uint64_t target_ns) {
  SelfTestSimV4* s = (SelfTestSimV4*)ctx;
  if (target_ns > s->sim_ns) s->sim_ns = target_ns;
}

typedef struct {
  uint64_t sim_ns;
  uint64_t ts[160];
  uint8_t lvl[160];
  bool saw_sdio_out;
  size_t count;
} SelfTestBitbangCap;

static uint64_t bbcap_now_ns(void* ctx) { return ((SelfTestBitbangCap*)ctx)->sim_ns; }
static void bbcap_wait_ns(void* ctx, uint64_t target_ns) {
  SelfTestBitbangCap* c = (SelfTestBitbangCap*)ctx;
  if (target_ns > c->sim_ns) c->sim_ns = target_ns;
}
static void bbcap_clk_hook(void* ctx, bool clk_high, bool sdio_out_en, int sdio_out_val) {
  (void)sdio_out_val;
  SelfTestBitbangCap* c = (SelfTestBitbangCap*)ctx;
  if (sdio_out_en) c->saw_sdio_out = true;
  if (c->count < 160u) {
    c->ts[c->count] = c->sim_ns;
    c->lvl[c->count] = clk_high ? 1u : 0u;
  }
  c->count++;
}

static void simv4_clk_hook(void* ctx, bool clk_high, bool sdio_out_en, int sdio_out_val) {
  SelfTestSimV4* s = (SelfTestSimV4*)ctx;
  if (s->exited || clk_high == s->prev_clk) return;
  s->prev_clk = clk_high;

  if (clk_high) {
    /* Mode 1: shift slave TX bit onto SDIO on rising edge */
    if (s->phase == 0) {
      int bit = (s->bit_idx < 504) ? ((s->tx_buf[s->bit_idx >> 3] >> (7 - (s->bit_idx & 7))) & 1) : 0;
      simv4_set_sdio(s, bit);
    } else if (s->phase == 2) {
      int bit = (s->bit_idx < 16) ? ((s->grant_buf[s->bit_idx >> 3] >> (7 - (s->bit_idx & 7))) & 1) : 0;
      simv4_set_sdio(s, bit);
    }
    return;
  }

  /* Falling edge: sample host TX (when RX phase) & advance PCNT */
  if (s->phase == 1 || s->phase == 3) {
    int sampled = sdio_out_en ? sdio_out_val : 1; /* Pre-Tri-State on final bit pulls HIGH=1 */
    if (sampled) s->rx_buf[s->bit_idx >> 3] |= (uint8_t)(0x80u >> (s->bit_idx & 7));
  }
  s->bit_idx++;

  if (s->phase == 0 && s->bit_idx == SYNC2W_UPLINK_CLOCKS) {
    s->phase = 1; s->bit_idx = 0; memset(s->rx_buf, 0, sizeof(s->rx_buf));
    simv4_set_sdio(s, 1); /* RX_READY */
  } else if (s->phase == 1 && s->bit_idx == SYNC2W_TOKEN_CLOCKS) {
    uint8_t b0 = s->rx_buf[0], b1 = s->rx_buf[1];
    uint8_t exp_b1 = (uint8_t)((sync2w_crc7_byte(b0) << 1u) | 0x01u);
    uint8_t op = (uint8_t)(b0 >> 5u), seq_lo5 = (uint8_t)(b0 & 0x1Fu);
    if (b1 == exp_b1 && op == SYNC2W_TOK_EXIT_TO_UART && seq_lo5 == SYNC2W_EXIT_MAGIC_SEQ) {
      s->exit_tokens_seen++;
      s->exited = true;
      s->phase = 4;
      simv4_set_sdio(s, 1);
    } else if (b1 == exp_b1 && (op == SYNC2W_TOK_REQ_DL_ACK || op == SYNC2W_TOK_REQ_DL_NACK)) {
      if (op == SYNC2W_TOK_REQ_DL_ACK && s->tx_buf[4] > 0u) s->tx_seq++;
      bool rdy = true;
      if (s->rx_full_countdown > 0u) { s->rx_full_countdown--; rdy = false; }
      s->grant_rx_ready = rdy;
      s->grant_buf[0] = (uint8_t)(0x40u | (rdy ? 0x20u : 0x00u) | (s->tx_seq & 0x1Fu));
      s->grant_buf[1] = (uint8_t)(~s->grant_buf[0]);
      s->phase = 2; s->bit_idx = 0;
      simv4_set_sdio(s, 0); /* GRANT TX_READY */
    } else {
      if (b1 == exp_b1 && op == SYNC2W_TOK_ACK_NEXT && s->tx_buf[4] > 0u) {
        s->tx_seq++;
        simv4_build_ul(s, NULL, 0u, 0u);
      }
      s->phase = 0; s->bit_idx = 0;
      simv4_set_sdio(s, 0); /* UL TX_READY */
    }
  } else if (s->phase == 2 && s->bit_idx == SYNC2W_GRANT_CLOCKS) {
    if (s->grant_rx_ready) {
      s->phase = 3; s->bit_idx = 0; memset(s->rx_buf, 0, sizeof(s->rx_buf));
      simv4_set_sdio(s, 1); /* DL RX_READY */
    } else {
      simv4_build_ul(s, NULL, 0u, SYNC2W_FLAG_RX_FULL);
      s->phase = 0; s->bit_idx = 0;
      simv4_set_sdio(s, 0);
    }
  } else if (s->phase == 3 && s->bit_idx == SYNC2W_DOWNLINK_CLOCKS) {
    uint8_t dl_seq = s->rx_buf[1], plen = s->rx_buf[2];
    uint8_t exp_tail = (uint8_t)(((uint8_t)(~dl_seq) << 1u) | 0x01u);
    uint16_t got_crc = (uint16_t)(((uint16_t)s->rx_buf[60] << 8u) | s->rx_buf[61]);
    if (s->rx_buf[0] == SYNC2W_DOWNLINK_MAGIC && plen <= SYNC2W_MAX_DL_PAYLOAD &&
        s->rx_buf[62] == exp_tail && got_crc == sync2w_crc16_ccitt(s->rx_buf, 60u)) {
      s->rx_ack_seq = dl_seq;
      s->last_dl_len = plen;
      memcpy(s->last_dl_payload, s->rx_buf + 3, plen);
      s->dl_ok_cnt++;
      simv4_build_ul(s, NULL, 0u, 0u);
    } else {
      simv4_build_ul(s, NULL, 0u, SYNC2W_FLAG_DL_ERR);
    }
    s->phase = 0; s->bit_idx = 0;
    simv4_set_sdio(s, 0); /* UL TX_READY */
  }
}

#define ST_CHECK(cond, msg) \
  do { if (!(cond)) { fprintf(stderr, "SELF-TEST FAIL: %s\n", (msg)); return 1; } } while (0)

static int run_self_test(void) {
  ST_CHECK(sync2w_crc16_ccitt((const uint8_t*)"123456789", 9u) == 0x29B1u, "CRC16 vector 0x29B1");
  uint8_t tok[2];
  sync2w_encode_token(SYNC2W_TOK_REQ_DL_ACK, 0x13u, tok);
  ST_CHECK(tok[0] == ((2u << 5u) | 0x13u) && (tok[1] & 1u) == 1u &&
           tok[1] == (uint8_t)((sync2w_crc7_byte(tok[0]) << 1u) | 1u), "CRC-7 token encode mismatch");

  uint8_t dl[SYNC2W_DOWNLINK_WIRE_BYTES];
  size_t flen = sync2w_encode_downlink(0x42u, (const uint8_t*)"#HELLO\n", 7u, dl, sizeof(dl));
  ST_CHECK(flen == 63u && dl[0] == 0x5Au && dl[1] == 0x42u && dl[2] == 7u && (dl[62] & 1u) == 1u,
           "v4 63B downlink header/tail mismatch");
  ST_CHECK(sync2w_crc16_ccitt(dl, 60u) == (uint16_t)(((uint16_t)dl[60] << 8u) | dl[61]), "downlink CRC");

  uint8_t up[SYNC2W_FRAME_BYTES] = {0};
  Sync2wUplinkMetaC meta;
  /* Zero-filled / floating-low frame AND wrong magic with valid v4+CRC MUST be rejected */
  ST_CHECK(sync2w_decode_uplink(up, &meta) == 0, "all-zero frame was not rejected in v4");
  up[0] = 0x5Au;
  up[1] = (SYNC2W_PROTO_VER << 4u);
  uint16_t bmcrc = sync2w_crc16_ccitt(up, 61u);
  up[61] = (uint8_t)(bmcrc >> 8u);
  up[62] = (uint8_t)(bmcrc & 0xFFu);
  ST_CHECK(sync2w_decode_uplink(up, &meta) == 0, "non-0xA5 magic frame was not rejected in v4");
  memset(up, 0, sizeof(up));

  up[0] = 0xA5u;
  up[1] = (SYNC2W_PROTO_VER << 4u) | SYNC2W_FLAG_MORE_TX;
  up[2] = 0x17u;
  up[3] = 0x42u;
  up[4] = 5u;
  memcpy(up + 5, "HELLO", 5u);
  uint16_t ucrc = sync2w_crc16_ccitt(up, 61u);
  up[61] = (uint8_t)(ucrc >> 8u);
  up[62] = (uint8_t)(ucrc & 0xFFu);
  ST_CHECK(sync2w_decode_uplink_len(up, 63u, &meta) && meta.version == 4u &&
           meta.tx_seq == 0x17u && meta.rx_ack_seq == 0x42u && meta.payload_len == 5u,
           "valid v4 63B uplink decode failed");

  for (uint8_t bad_v = 1u; bad_v <= 3u; ++bad_v) {
    uint8_t up_old[SYNC2W_FRAME_BYTES];
    memcpy(up_old, up, sizeof(up_old));
    up_old[1] = (uint8_t)((bad_v << 4u) | SYNC2W_FLAG_MORE_TX);
    uint16_t ocrc = sync2w_crc16_ccitt(up_old, 61u);
    up_old[61] = (uint8_t)(ocrc >> 8u);
    up_old[62] = (uint8_t)(ocrc & 0xFFu);
    ST_CHECK(sync2w_decode_uplink(up_old, &meta) == 0, "legacy ver=1..3 uplink frame was not rejected");
  }
  up[7] ^= 0x01u;
  ST_CHECK(sync2w_decode_uplink(up, &meta) == 0, "corrupted v4 uplink unexpectedly passed");

  char err[256];
  ST_CHECK(sync2w_validate_pins(23, 22, 0, err, sizeof(err)) != 0, "BCM23 clk_pin was not blocked");
  ST_CHECK(sync2w_validate_pins(7, 23, 0, err, sizeof(err)) != 0, "BCM23 miso_pin was not blocked");
  ST_CHECK(sync2w_validate_pins(14, 22, 0, err, sizeof(err)) != 0, "BCM14 GNSS pin was not blocked");
  ST_CHECK(sync2w_validate_pins(7, 22, 0, err, sizeof(err)) == 0, "valid pins 7/22 rejected");

  uint32_t fake_regs[GPIOMEM_MAP_BYTES / 4u] = {0};
  fake_regs[REG_GPFSEL0 + 2u] = (1u << 9u) | (1u << 6u);
  int corrected = 0;
  ST_CHECK(sync2w_gpiomem_setup_buffer(fake_regs, 7, 22, &corrected) == 0 && corrected &&
           get_pin_fsel(fake_regs, 23) == 0u && get_pin_fsel(fake_regs, 22) == 0u &&
           get_pin_fsel(fake_regs, 7) == 1u && fake_regs[REG_GPSET0] == (1u << 7u),
           "gpiomem C-01 register state mismatch");

  /* Closed-loop v4 4-phase simulation */
  SelfTestSimV4 sim;
  memset(&sim, 0, sizeof(sim));
  sim.sim_ns = 1000000000ULL;
  sim.regs = fake_regs;
  sim.miso_mask = (1u << 22u);
  sim.tx_seq = 0x05u;
  sim.rx_ack_seq = 0xFFu;
  simv4_build_ul(&sim, (const uint8_t*)"PONG", 4u, 0u);
  simv4_set_sdio(&sim, 0); /* Phase 1 TX_READY */

  GpioMemCtx vctx;
  memset(&vctx, 0, sizeof(vctx));
  vctx.regs = fake_regs;
  vctx.clk_pin = 7;
  vctx.miso_pin = 22;
  vctx.clk_mask = (1u << 7u);
  vctx.miso_mask = (1u << 22u);
  vctx.half_period_ns = 400u;
  vctx.is_virtual = true;
  vctx.now_hook_ns = simv4_now_ns;
  vctx.wait_hook_ns = simv4_wait_ns;
  vctx.clk_hook = simv4_clk_hook;
  vctx.hook_ctx = &sim;

  Sync2wEngineC veng;
  memset(&veng, 0, sizeof(veng));
  veng.gpio = &vctx;
  veng.connected = true;

  bool more_out = true;
  Sync2wUplinkMetaC poll_meta;
  ST_CHECK(engine_poll_uplink(&veng, -1, &more_out, &poll_meta) &&
           veng.rx_count == 4u && memcmp(veng.rx_ring, "PONG", 4u) == 0 && !more_out &&
           sim.tx_seq == 0x06u && veng.connected && get_pin_fsel(fake_regs, 22) == 0u,
           "closed-loop v4 505+16 uplink cycle or Pre-Tri-State release failed");

  /* Downlink with RX_FULL grant backpressure (rx_ready=0 for 10 cycles then succeeds) */
  veng.next_dl_seq = 0x11u;
  sim.rx_full_countdown = 10u;
  ST_CHECK(engine_send_dl_chunk(&veng, -1, (const uint8_t*)"#CLOCK,1,2\n", 11u, 8) &&
           veng.connected && veng.last_chunk_saw_peer && veng.next_dl_seq == 0x12u &&
           sim.dl_ok_cnt == 1u && sim.last_dl_len == 11u &&
           memcmp(sim.last_dl_payload, "#CLOCK,1,2\n", 11u) == 0,
           "closed-loop v4 DL_GRANT RX_FULL backpressure + 504b downlink failed");

  /* Consecutive bad uplink frames disconnect guard */
  sim.bad_ul_mode = true;
  simv4_build_ul(&sim, NULL, 0u, 0u);
  for (uint32_t k = 0u; k < SYNC2W_MAX_BAD_FRAMES; ++k) {
    (void)engine_poll_uplink(&veng, -1, &more_out, &poll_meta);
  }
  ST_CHECK(!veng.connected, "24 consecutive 0xFF frames did not trigger disconnect");

  /* Clean EXIT_TO_UART token */
  sim.bad_ul_mode = false;
  simv4_build_ul(&sim, NULL, 0u, 0u);
  veng.connected = true;
  engine_send_exit(&veng);
  ST_CHECK(!veng.connected && sim.exited && sim.exit_tokens_seen == 1u,
           "v4 EXIT_TO_UART token did not cleanly exit peer");

  /* Verify gpio_bitbang_uart_tx 3-stop-bit inter-byte idle timing & BCM22=INPUT guard */
  SelfTestBitbangCap bbcap;
  memset(&bbcap, 0, sizeof(bbcap));
  bbcap.sim_ns = 2000000000ULL;
  fake_regs[REG_GPFSEL0 + 2u] |= (1u << 6u); /* Pre-dirty BCM22 OUTPUT to verify entry release */
  GpioMemCtx bbctx = vctx;
  bbctx.now_hook_ns = bbcap_now_ns;
  bbctx.wait_hook_ns = bbcap_wait_ns;
  bbctx.clk_hook = bbcap_clk_hook;
  bbctx.hook_ctx = &bbcap;
  static const uint8_t kBbMsg[] = "\n#SYNC2W,1*7F\n";
  const size_t kBbLen = sizeof(kBbMsg) - 1u;
  const uint64_t kBbBitNs = (1000000000ULL + 115200u / 2u) / 115200u;
  ST_CHECK(gpio_bitbang_uart_tx(&bbctx, kBbMsg, kBbLen, 115200u) && !bbcap.saw_sdio_out &&
           get_pin_fsel(fake_regs, 22) == 0u && fake_regs[REG_GPSET0] == (1u << 7u) &&
           bbcap.count == (1u + 10u * kBbLen),
           "gpio_bitbang_uart_tx framing or BCM22=INPUT release failed");
  for (size_t bi = 0; bi < kBbLen; ++bi) {
    const size_t stop_idx = 1u + bi * 10u + 9u;
    const uint64_t end_ns = (bi + 1u < kBbLen) ? bbcap.ts[1u + (bi + 1u) * 10u] : bbcap.sim_ns;
    ST_CHECK(bbcap.lvl[stop_idx] == 1u && (end_ns - bbcap.ts[stop_idx]) >= (3ULL * kBbBitNs),
             "gpio_bitbang_uart_tx stop-bit idle width < 3*bit_ns");
  }

  printf("sync2w_fast: SELF-TEST PASS\n");
  return 0;
}

static bool parse_long_strict(const char* arg, long min_v, long max_v, long* out_v) {
  if (!arg || !*arg || !out_v) return false;
  char* endp = NULL;
  errno = 0;
  long v = strtol(arg, &endp, 10);
  if (errno != 0 || endp == arg || *endp != '\0' || v < min_v || v > max_v) return false;
  *out_v = v;
  return true;
}

static void log_stats_line(const Sync2wEngineC* eng, uint64_t last_rx_bytes, double dt) {
  double rate = (double)(eng->stats.rx_bytes - last_rx_bytes) / (dt > 0.0001 ? dt : 0.0001);
  double uni_kbps = (eng->stats.uni_rx_ns > 0ULL)
                        ? (((double)eng->stats.uni_rx_bytes / ((double)eng->stats.uni_rx_ns / 1e9)) / 1024.0)
                        : 0.0;
  fprintf(stderr,
          "sync2w_fast: stats rx=%lluB (%.1f B/s) tx=%lluB frames=%llu empty=%llu "
          "crc_retry=%llu dl_ok=%llu dl_rst=%llu preempt=%llu handshakes=%llu pty_drop=%llu uni_kbps=%.2f\n",
          (unsigned long long)eng->stats.rx_bytes, rate, (unsigned long long)eng->stats.tx_bytes,
          (unsigned long long)eng->stats.uplink_data_frames, (unsigned long long)eng->stats.uplink_empty_fast,
          (unsigned long long)eng->stats.uplink_crc_retries, (unsigned long long)eng->stats.downlink_frames_ok,
          (unsigned long long)eng->stats.downlink_restarts, (unsigned long long)eng->stats.preempt_recoveries,
          (unsigned long long)eng->stats.handshakes, (unsigned long long)eng->pty_rx_dropped, uni_kbps);
}

int main(int argc, char** argv) {
  const char *pty_path = "/run/ttySCOUT0", *gpiomem_path = "/dev/gpiomem";
  int clk_pin = DEFAULT_CLK_PIN, miso_pin = DEFAULT_MISO_PIN, cpu_pin = -2, rt_prio = 0;
  uint32_t half_period_ns = 400u, idle_sleep_us = 2000u, stats_interval_s = 10u;
  int unload_rfu = 0, enforce_ext_usb_zero = 0, allow_gnss_pins = 0, check_only = 0;

  for (int i = 1; i < argc; ++i) {
    long v = 0;
    if (!strcmp(argv[i], "--self-test")) return run_self_test();
    else if (!strcmp(argv[i], "--pty") && i + 1 < argc) pty_path = argv[++i];
    else if (!strcmp(argv[i], "--gpiomem") && i + 1 < argc) gpiomem_path = argv[++i];
    else if (!strcmp(argv[i], "--clk-pin") && i + 1 < argc && parse_long_strict(argv[++i], 0, 27, &v)) clk_pin = (int)v;
    else if (!strcmp(argv[i], "--miso-pin") && i + 1 < argc && parse_long_strict(argv[++i], 0, 27, &v)) miso_pin = (int)v;
    else if (!strcmp(argv[i], "--half-period-ns") && i + 1 < argc && parse_long_strict(argv[++i], 150, 20000, &v)) half_period_ns = (uint32_t)v;
    else if (!strcmp(argv[i], "--idle-sleep-ms") && i + 1 < argc && parse_long_strict(argv[++i], 0, 100, &v)) idle_sleep_us = (uint32_t)(v * 1000L);
    else if (!strcmp(argv[i], "--idle-sleep-us") && i + 1 < argc && parse_long_strict(argv[++i], 0, 100000, &v)) idle_sleep_us = (uint32_t)v;
    else if (!strcmp(argv[i], "--stats-interval") && i + 1 < argc && parse_long_strict(argv[++i], 0, 3600, &v)) stats_interval_s = (uint32_t)v;
    else if (!strcmp(argv[i], "--cpu") && i + 1 < argc && parse_long_strict(argv[++i], -1, 255, &v)) cpu_pin = (int)v;
    else if (!strcmp(argv[i], "--rt-prio") && i + 1 < argc && parse_long_strict(argv[++i], 0, 99, &v)) rt_prio = (int)v;
    else if (!strcmp(argv[i], "--rt")) rt_prio = 50;
    else if (!strcmp(argv[i], "--unload-rfu")) unload_rfu = 1;
    else if (!strcmp(argv[i], "--enforce-ext-usb-zero")) enforce_ext_usb_zero = 1;
    else if (!strcmp(argv[i], "--allow-gnss-pins")) allow_gnss_pins = 1;
    else if (!strcmp(argv[i], "--check-only")) check_only = 1;
    else { fprintf(stderr, "sync2w_fast: invalid CLI option\n"); return 2; }
  }

  char err[512];
  if (sync2w_check_guards(clk_pin, miso_pin, unload_rfu, enforce_ext_usb_zero, allow_gnss_pins, NULL, err, sizeof(err)) != 0) {
    fprintf(stderr, "sync2w_fast: %s\n", err);
    return 1;
  }
  if (check_only) {
    printf("sync2w_fast: pre-flight guards PASS (clk=BCM%d miso=BCM%d BCM23=INPUT-protected)\n", clk_pin, miso_pin);
    return 0;
  }

  apply_linux_tuning(cpu_pin, rt_prio);
  signal(SIGINT, on_signal);
  signal(SIGTERM, on_signal);
  signal(SIGPIPE, SIG_IGN);

  GpioMemCtx gpio;
  if (gpiomem_open(&gpio, gpiomem_path, clk_pin, miso_pin, half_period_ns) != 0) return 1;
  Sync2wEngineC eng;
  memset(&eng, 0, sizeof(eng));
  eng.gpio = &gpio;
  if (!engine_handshake(&eng, true)) {
    fprintf(stderr, "sync2w_fast: SYNC-2W v4 handshake with ESP32-C5 failed\n");
    engine_send_exit(&eng);
    gpiomem_close(&gpio);
    return 2;
  }
  PtyBridgeC pty;
  if (pty_open_bridge(&pty, pty_path) != 0) { engine_send_exit(&eng); gpiomem_close(&gpio); return 3; }

  fprintf(stderr, "sync2w_fast: ready %s -> %s (backend=c-mmap v4 half_period=%uns clk=BCM%d miso=BCM%d)\n",
          pty.symlink_path, pty.slave_path, half_period_ns, clk_pin, miso_pin);

  uint64_t last_stats_ns = now_ns(), last_rx_bytes = 0u;
  uint32_t idle_streak = 0u;
  while (!g_stop_requested) {
    bool active = false;
    engine_flush_pty(&eng, pty.master_fd);
    if (!eng.connected) {
      if (!engine_handshake(&eng, true)) { sleep_ms(50u); continue; }
      idle_streak = 0u;
    }

    struct pollfd pfd = {pty.master_fd, POLLIN, 0};
    if (eng.tx_pending_len < TX_PENDING_CAP && poll(&pfd, 1, 0) > 0 && (pfd.revents & POLLIN)) {
      size_t room = (TX_PENDING_CAP - eng.tx_pending_len > 256u) ? 256u : (TX_PENDING_CAP - eng.tx_pending_len);
      ssize_t rn = read(pty.master_fd, eng.tx_pending + eng.tx_pending_len, room);
      if (rn > 0) eng.tx_pending_len += (size_t)rn;
    }

    if (eng.tx_pending_len > 0u) {
      active = true;
      idle_streak = 0u;
      size_t batch = (eng.tx_pending_len > 256u) ? 256u : eng.tx_pending_len;
      bool saw_peer = false;
      size_t sent = engine_send_dl_progress(&eng, pty.master_fd, eng.tx_pending, batch, &saw_peer);
      if (sent > 0u) {
        memmove(eng.tx_pending, eng.tx_pending + sent, eng.tx_pending_len - sent);
        eng.tx_pending_len -= sent;
      }
      if (sent < batch && !saw_peer) {
        eng.connected = false;
        if (engine_handshake(&eng, true) && eng.tx_pending_len > 0u) {
          size_t rem = (eng.tx_pending_len > 256u) ? 256u : eng.tx_pending_len;
          bool saw_peer2 = false;
          size_t sent2 = engine_send_dl_progress(&eng, pty.master_fd, eng.tx_pending, rem, &saw_peer2);
          if (sent2 > 0u) {
            memmove(eng.tx_pending, eng.tx_pending + sent2, eng.tx_pending_len - sent2);
            eng.tx_pending_len -= sent2;
          }
          if (sent2 < rem && !saw_peer2) { eng.connected = false; continue; }
        } else continue;
      }
    }

    uint64_t burst_t0_ns = 0ULL, burst_t1_ns = 0ULL;
    uint32_t burst_frames = 0u;
    size_t burst_payload_bytes = 0u;
    for (int burst = 0; burst < SYNC2W_BURST_MAX_FRAMES && eng.connected && !g_stop_requested; ++burst) {
      bool more = false;
      Sync2wUplinkMetaC meta;
      uint64_t t_pre = now_ns();
      if (engine_poll_uplink(&eng, pty.master_fd, &more, &meta)) {
        active = true;
        idle_streak = 0u;
        if (burst_frames == 0u) burst_t0_ns = t_pre;
        burst_frames++;
        burst_payload_bytes += meta.payload_len;
        burst_t1_ns = now_ns();
      }
      if (!more) break;
    }
    if (burst_frames >= 6u && burst_payload_bytes >= 300u && burst_t1_ns > burst_t0_ns) {
      eng.stats.uni_rx_bytes += (uint64_t)burst_payload_bytes;
      eng.stats.uni_rx_ns += (burst_t1_ns - burst_t0_ns);
    }

    if (!active && idle_sleep_us > 0u) {
      idle_streak++;
      if (idle_streak == 1u) {
        sleep_us(idle_sleep_us < 200u ? idle_sleep_us : 200u);
      } else {
        int wait_ms = (int)(idle_sleep_us / 1000u);
        if (idle_streak >= 6u && wait_ms < 20) wait_ms = 20;
        else if (wait_ms < 6) wait_ms = 6;
        pfd.fd = pty.master_fd;
        pfd.events = POLLIN;
        pfd.revents = 0;
        (void)poll(&pfd, 1, wait_ms);
      }
    }

    if (stats_interval_s > 0u) {
      uint64_t now = now_ns();
      if (now - last_stats_ns >= (uint64_t)stats_interval_s * 1000000000ULL) {
        log_stats_line(&eng, last_rx_bytes, (double)(now - last_stats_ns) / 1e9);
        last_rx_bytes = eng.stats.rx_bytes;
        last_stats_ns = now;
      }
    }
  }

  uint64_t end_ns = now_ns();
  log_stats_line(&eng, last_rx_bytes, (end_ns > last_stats_ns) ? ((double)(end_ns - last_stats_ns) / 1e9) : 0.001);
  fprintf(stderr, "sync2w_fast: exiting SYNC-2W cleanly...\n");
  engine_send_exit(&eng);
  pty_close_bridge(&pty);
  gpiomem_close(&gpio);
  return 0;
}

#endif /* !SYNC2W_SHARED_LIB */
