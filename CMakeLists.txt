# Generated Cmake Pico project file

cmake_minimum_required(VERSION 3.13)

set(CMAKE_C_STANDARD 11)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)

# == DO NOT EDIT THE FOLLOWING LINES for the Raspberry Pi Pico VS Code Extension to work ==
if(WIN32)
    set(USERHOME $ENV{USERPROFILE})
else()
    set(USERHOME $ENV{HOME})
endif()
set(sdkVersion 2.3.1)
set(toolchainVersion RISCV_PICO_2_3_1_0)
set(picotoolVersion 2.3.1)
set(picoVscode ${USERHOME}/.pico-sdk/cmake/pico-vscode.cmake)
if (EXISTS ${picoVscode})
    include(${picoVscode})
endif()
# ====================================================================================
set(PICO_BOARD pico2_w CACHE STRING "Board type")

include(pico_sdk_import.cmake)

project(TraSOM_BLE C CXX ASM)

pico_sdk_init()

add_executable(TraSOM_BLE TraSOM_BLE.c)

pico_set_program_name(TraSOM_BLE "TraSOM_BLE")
pico_set_program_version(TraSOM_BLE "0.1")

# Habilita saida Serial via USB para depuracao no terminal
pico_enable_stdio_uart(TraSOM_BLE 0)
pico_enable_stdio_usb(TraSOM_BLE 1)

# Permite encontrar o btstack_config.h na raiz do projeto
target_include_directories(TraSOM_BLE PRIVATE
    ${CMAKE_CURRENT_LIST_DIR}
)

# Adiciona as bibliotecas padrao, Bluetooth (BTstack), CYW43 e perifericos (ADC, DMA, I2C)
target_link_libraries(TraSOM_BLE
    pico_stdlib
    pico_btstack_ble
    pico_btstack_cyw43
    pico_cyw43_arch_none
    hardware_adc
    hardware_spi
    hardware_i2c
    hardware_dma
    hardware_pio
    hardware_interp
    hardware_timer
    hardware_watchdog
    hardware_clocks
)

# Gera o header bitdoglab_ble.h a partir de bitdoglab_ble.gatt
pico_btstack_make_gatt_header(TraSOM_BLE PRIVATE
    "${CMAKE_CURRENT_LIST_DIR}/bitdoglab_ble.gatt"
)

pico_add_extra_outputs(TraSOM_BLE)