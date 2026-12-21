set(node_sources "main.c" "uplink.c" "scan.c" "ble.c" "led.c" "proto.c" "seen.c" "wire.c" "radio.c" "hub.c" "air.c" "enow.c" "identity.c" "coordination.c")
if(NOT CONFIG_QM_SCOUT_GPIO_POLL_BENCH)
    list(APPEND node_sources "observation_clock.c")
endif()
if(CONFIG_QM_SCOUT_GPIO_POLL_BENCH)
    list(APPEND node_sources "scout_gpio_uart.c")
    if(NOT CONFIG_QM_SCOUT_GPIO_FLOW)
        list(APPEND node_sources "poll_transport.cpp" "scout_poll.cpp")
    endif()
endif()
if(CONFIG_QM_SCOUT_GPIO_FLOW)
    list(APPEND node_sources "scout_backlog.c" "scout_flow/compact.cpp" "scout_flow/wire.cpp"
         "scout_flow/engine.cpp" "scout_flow/scout_poll_v2.cpp")
endif()
idf_component_register(
    SRCS ${node_sources}
    INCLUDE_DIRS "."
    PRIV_REQUIRES esp_wifi esp_event nvs_flash bt esp_driver_uart esp_driver_usb_serial_jtag
                  esp_driver_gpio esp_driver_rmt spi_flash esp_timer esp_psram efuse mbedtls esp_ringbuf esp_app_format)
