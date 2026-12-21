#pragma once

#include "sdkconfig.h"

#if defined(CONFIG_QM_SCOUT_USB) && defined(CONFIG_QM_SCOUT_GPIO)
#error "Choose one Scout host transport profile"
#endif

#ifdef CONFIG_QM_SCOUT_USB
#if !CONFIG_IDF_TARGET_ESP32C5
#error "The Scout USB profile requires ESP32-C5"
#endif
#define NODE_SCOUT_USB 1
#else
#define NODE_SCOUT_USB 0
#endif

#ifdef CONFIG_QM_SCOUT_GPIO
#if !CONFIG_IDF_TARGET_ESP32C5
#error "The Scout GPIO profile requires ESP32-C5"
#endif
#define NODE_SCOUT_GPIO 1
#else
#define NODE_SCOUT_GPIO 0
#endif

#define NODE_SCOUT_BOARD (NODE_SCOUT_USB || NODE_SCOUT_GPIO)

#ifdef CONFIG_QM_SCOUT_GPIO_POLL_BENCH
#if !NODE_SCOUT_GPIO
#error "The Scout polling bench requires the separate GPIO profile"
#endif
#define NODE_SCOUT_GPIO_POLL_BENCH 1
#else
#define NODE_SCOUT_GPIO_POLL_BENCH 0
#endif

#ifdef CONFIG_QM_SCOUT_GPIO_FLOW
#if !NODE_SCOUT_GPIO_POLL_BENCH
#error "The experimental Scout flow profile requires the guarded polling transport"
#endif
#define NODE_SCOUT_GPIO_FLOW 1
#else
#define NODE_SCOUT_GPIO_FLOW 0
#endif

/* FLOW2 already has its own timing envelope. Keep its transport unchanged. */
#define NODE_OBSERVATION_CLOCK (!NODE_SCOUT_GPIO_POLL_BENCH)
