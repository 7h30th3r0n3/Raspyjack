#pragma once

#include "sdkconfig.h"

#ifdef CONFIG_QM_SCOUT_USB
#if !CONFIG_IDF_TARGET_ESP32C5
#error "The Scout USB profile requires ESP32-C5"
#endif
#define NODE_SCOUT_USB 1
#else
#define NODE_SCOUT_USB 0
#endif
