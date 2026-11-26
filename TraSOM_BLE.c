/* EA801K - Projeto 2: TraSOM IoT (Versão BLE Nativo - RP2350 / Pico 2 W)
Alunos: Lucas Alachev 236826 e Daniela Hayashi 258401

Objetivo: Sistema de captação e processamento de áudio com controle de Downlink/Uplink via BLE
          e envio de telemetria de tensão/corrente (INA226, I2C1, 0x40) nos últimos 4 bytes do payload.
Fluxo: Escuta DL -> 5x Streaming UL -> Janela DL Control -> Repete/Para.
*/

// ============================================================
// Inclusão de Bibliotecas Padrão C e SDK do Raspberry Pi Pico
// ============================================================
#include <stdio.h>              // Entrada e saída padrão (printf via USB/UART para debug)
#include <stdlib.h>             // Funções utilitárias gerais
#include <math.h>               // Funções matemáticas (cosf, sinf, sqrtf, log10f, roundf)
#include <string.h>             // Manipulação de memória e strings (memcpy, memset)
#include <stdbool.h>            // Suporte ao tipo booleano (bool, true, false)

#include "pico/stdlib.h"        // Funções essenciais do Pico SDK (GPIO, timers, sleep_ms)
#include "pico/cyw43_arch.h"    // Driver do chip wireless CYW43439 (Wi-Fi/BLE no Pico 2 W)
#include "hardware/adc.h"       // Controle do Conversor Analógico-Digital (ADC)
#include "hardware/dma.h"       // Controle de Acesso Direto à Memória (DMA)
#include "hardware/i2c.h"       // Controle da interface de comunicação I2C
#include "btstack.h"            // Pilha Bluetooth Low Energy (BTstack)

// Header gerado automaticamente pelo CMake a partir da definição GATT em bitdoglab_ble.gatt
#include "bitdoglab_ble.h"

// Garante a definição da constante PI em ponto flutuante de precisão simples
#ifndef M_PI
#define M_PI 3.14159265358979323846f
#endif

// ============================================================
// Configurações de Hardware e Protocolo (BitDogLab V7)
// ============================================================
#define SENSOR_ID 1             // ID único deste nó sensor no protocolo de comunicação

#define MIC_ADC_PIN 28          // Pino GPIO conectado ao microfone analógico (GP28)
#define MIC_ADC_CHANNEL 2       // Canal interno do ADC correspondente ao GP28 (ADC2)
#define BUZZER_PIN 21           // Pino GPIO do buzzer (GP21)
#define I2C_PORT i2c1           // Instância de hardware I2C utilizada pelo OLED e pelo INA226
#define OLED_SDA_PIN 2          // Pino de dados (SDA) do barramento I2C1 (GP2)
#define OLED_SCL_PIN 3          // Pino de clock (SCL) do barramento I2C1 (GP3)
#define OLED_ADDR 0x3C          // Endereço escravo I2C do controlador do display OLED
#define LED_G_PIN 11            // Pino GPIO do canal Verde do LED RGB
#define LED_B_PIN 12            // Pino GPIO do canal Azul do LED RGB
#define LED_R_PIN 13            // Pino GPIO do canal Vermelho do LED RGB

// ============================================================
// Configurações do Sensor de Corrente INA226 (Barramento I2C1)
// ============================================================
#define INA226_ADDR              0x40        // Endereço I2C do INA226 (A1=GND, A0=GND)
#define INA226_REG_CONFIG        0x00        // Registrador de Configuração (R/W)
#define INA226_REG_SHUNT_V       0x01        // Registrador de Tensão Shunt (LSB = 2,5 uV)
#define INA226_REG_BUS_V         0x02        // Registrador de Tensão de Barramento (LSB = 1,25 mV)
#define INA226_REG_POWER         0x03        // Registrador de Potência
#define INA226_REG_CURRENT       0x04        // Registrador de Corrente
#define INA226_REG_CALIB         0x05        // Registrador de Calibração (R/W)
#define INA226_REG_MANUF_ID      0xFE        // Manufacturer ID (esperado: 0x5449 = "TI")
#define INA226_REG_DIE_ID        0xFF        // Die ID (esperado: 0x2260 / 0x2261)

#define INA226_R_SHUNT           0.1f        // Resistor shunt em Ohms (0,1 Ohm padrão)
#define INA226_CURRENT_LSB       0.000025f   // 25 uA/bit (fundo de escala = 819,2 mA)
#define INA226_I2C_TIMEOUT_US    2000        // Timeout de segurança de 2 ms por transação I2C
#define INA226_PRINT_INTERVAL_MS 200         // Intervalo mínimo (ms) entre prints no terminal

static bool ina226_disponivel = false;       // Indica se o INA226 respondeu na inicialização
static uint32_t ultimo_print_ina_ms = 0;     // Controle de cadência dos prints no loop de streaming
static float ultima_corrente_ma = 0.0f;      // Última corrente válida lida (mA)
static float ultima_tensao_v = 0.0f;         // Última tensão válida lida (V)

#define SAMPLE_RATE 40000       // Taxa de amostragem do áudio: 40 kHz (Nyquist = 20 kHz)
#define N_FFT 256               // Número de pontos da FFT (resolução = 40000/256 = 156,25 Hz/bin)
#define BAR_GAIN 14.0f          // Fator de escala vertical (em dB/log10) das barras no OLED
#define CRITICAL_BIN 54         // Bin de referência na faixa crítica (~8,4 kHz)

volatile int flag_erro = 0;     // Flag global: 1 indica anomalia/alerta detectado no espectro, 0 normal

// Estrutura que representa um número complexo para o cálculo da FFT
typedef struct {
    float real;                 // Parte real da amostra/coeficiente espectral
    float imag;                 // Parte imaginária da amostra/coeficiente espectral
} complex_t;

// Dimensões e organização de memória do display OLED monocromático
#define OLED_WIDTH  128                     // Largura do display em pixels
#define OLED_HEIGHT 128                     // Altura do display em pixels
#define OLED_PAGES  (OLED_HEIGHT / 8)       // Total de páginas verticais (16 páginas de 8 bits cada)

uint8_t oled_buffer[OLED_WIDTH * OLED_HEIGHT / 8]; // Framebuffer de 2048 bytes espelhado na RAM
int dma_chan;                                      // Número do canal DMA alocado para o ADC
uint16_t adc_buffer[N_FFT];                        // Buffer que recebe as 256 amostras brutas (12 bits) do ADC

// Fonte bitmap minimalista de 3x5 pixels (3 colunas de 5 bits por caractere)
static const uint8_t font3x5[][3] = {
    {0x1F, 0x11, 0x1F}, {0x00, 0x1F, 0x00}, {0x1D, 0x15, 0x17},
    {0x15, 0x15, 0x1F}, {0x07, 0x04, 0x1F}, {0x17, 0x15, 0x1D},
    {0x1F, 0x15, 0x1D}, {0x01, 0x01, 0x1F}, {0x1F, 0x15, 0x1F},
    {0x17, 0x15, 0x1F}, {0x1F, 0x04, 0x1A}, {0x10, 0x00, 0x00}
};

// ============================================================
// Variáveis de Controle do BLE (BTstack)
// ============================================================
static btstack_packet_callback_registration_t hci_event_callback_registration; // Registro de callbacks HCI
static volatile hci_con_handle_t con_handle = HCI_CON_HANDLE_INVALID;          // Handle da conexão BLE ativa
static volatile bool le_notification_enabled = false;                          // Estado do CCCD (notificações ativas)

// Controle de fluxo para envio fragmentado (chunks) dos pacotes Uplink via BLE Notify
static volatile bool tx_pending = false;        // Indica se há um chunk aguardando envio no stack BLE
static const uint8_t *tx_chunk_ptr = NULL;      // Ponteiro para o início do fragmento atual a enviar
static uint16_t tx_chunk_len = 0;               // Tamanho em bytes do fragmento atual

// Buffer circular (FIFO) para armazenar bytes recebidos assincronamente via Downlink BLE
#define RX_RING_SIZE 64                         // Tamanho do ring buffer (deve ser potência de 2)
#define RX_RING_MASK (RX_RING_SIZE - 1)         // Máscara binária (0x3F) para wrap-around rápido
static volatile uint8_t rx_ring[RX_RING_SIZE];  // Array de armazenamento circular
static volatile uint8_t rx_head = 0;            // Índice de escrita (atualizado pelo callback BLE)
static volatile uint8_t rx_tail = 0;            // Índice de leitura (consumido pelo loop principal)

// Payload de Advertising BLE no formato LTV (Length, Type, Value)
static const uint8_t adv_data[] = {
    0x02, BLUETOOTH_DATA_TYPE_FLAGS, 0x06,                  // Flags: LE General Discoverable + BR/EDR Not Supported
    0x0E, BLUETOOTH_DATA_TYPE_COMPLETE_LOCAL_NAME,          // Nome completo do dispositivo (13 chars + 1 byte tipo = 14)
    'B', 'i', 't', 'D', 'o', 'g', 'L', 'a', 'b', '-', 'B', 'L', 'E'
};
static const uint8_t adv_data_len = sizeof(adv_data);       // Comprimento total do pacote de advertising

// ============================================================
// Funções do Sensor INA226 (I2C1 - Endereço 0x40)
// ============================================================

// Escreve uma palavra de 16 bits (MSB primeiro) em um registrador do INA226
bool ina226_write_reg(uint8_t endereco, uint16_t valor) {
    uint8_t buf[3] = {
        endereco,
        (uint8_t)((valor >> 8) & 0xFF),
        (uint8_t)(valor & 0xFF)
    };
    int ret = i2c_write_timeout_us(I2C_PORT, INA226_ADDR, buf, 3, false, INA226_I2C_TIMEOUT_US);
    return (ret == 3);
}

// Lê uma palavra de 16 bits (MSB primeiro) de um registrador do INA226
bool ina226_read_reg(uint8_t endereco, uint16_t *valor) {
    uint8_t apontador[1] = { endereco };
    int ret = i2c_write_timeout_us(I2C_PORT, INA226_ADDR, apontador, 1, true, INA226_I2C_TIMEOUT_US);
    if (ret != 1) return false;

    uint8_t rx[2] = {0, 0};
    ret = i2c_read_timeout_us(I2C_PORT, INA226_ADDR, rx, 2, false, INA226_I2C_TIMEOUT_US);
    if (ret != 2) return false;

    *valor = ((uint16_t)rx[0] << 8) | (uint16_t)rx[1];
    return true;
}

// Inicializa e calibra o INA226 sem comprometer o barramento caso o sensor esteja ausente
bool ina226_init() {
    uint16_t manuf_id = 0;
    uint16_t die_id = 0;

    if (!ina226_read_reg(INA226_REG_MANUF_ID, &manuf_id) ||
        !ina226_read_reg(INA226_REG_DIE_ID, &die_id)) {
        printf("[INA226] Aviso: sensor nao encontrado no I2C1 (0x40). Fluxo principal segue ativo.\n");
        ina226_disponivel = false;
        return false;
    }

    // Configuração: 0x4127 -> AVG=1 amostra, VBUSCT=1,1ms, VSHCT=1,1ms, Modo Contínuo Shunt+Bus
    if (!ina226_write_reg(INA226_REG_CONFIG, 0x4127)) {
        printf("[INA226] Erro ao escrever registrador de configuracao.\n");
        ina226_disponivel = false;
        return false;
    }

    // Calcula e grava o registrador de calibração: CAL = 0.00512 / (Current_LSB * R_SHUNT)
    uint16_t cal = (uint16_t)(0.00512f / (INA226_CURRENT_LSB * INA226_R_SHUNT));
    if (!ina226_write_reg(INA226_REG_CALIB, cal)) {
        printf("[INA226] Erro ao escrever registrador de calibracao.\n");
        ina226_disponivel = false;
        return false;
    }

    ina226_disponivel = true;
    printf("[INA226] Inicializado no I2C1 (0x40) | ManufID=0x%04X | DieID=0x%04X | CAL=%u\n",
           manuf_id, die_id, cal);
    return true;
}

// Lê corrente (mA) e tensão de barramento (V) do INA226
bool ina226_ler_medidas(float *corrente_ma, float *tensao_v) {
    if (!ina226_disponivel) {
        *corrente_ma = 0.0f;
        *tensao_v = 0.0f;
        return false;
    }

    uint16_t raw_current = 0;
    uint16_t raw_bus = 0;

    if (ina226_read_reg(INA226_REG_CURRENT, &raw_current) &&
        ina226_read_reg(INA226_REG_BUS_V, &raw_bus)) {
        ultima_corrente_ma = (float)((int16_t)raw_current) * INA226_CURRENT_LSB * 1000.0f;
        ultima_tensao_v = (float)raw_bus * 0.00125f;
        *corrente_ma = ultima_corrente_ma;
        *tensao_v = ultima_tensao_v;
        return true;
    }

    *corrente_ma = ultima_corrente_ma;
    *tensao_v = ultima_tensao_v;
    return false;
}

// Lê e imprime no terminal serial com marcação de etapa
void ina226_print_corrente(const char *etapa, bool forcar_print) {
    if (!ina226_disponivel) return;

    uint32_t agora_ms = to_ms_since_boot(get_absolute_time());
    if (!forcar_print && (agora_ms - ultimo_print_ina_ms < INA226_PRINT_INTERVAL_MS)) {
        return;
    }

    float corrente_ma = 0.0f;
    float tensao_v = 0.0f;
    if (ina226_ler_medidas(&corrente_ma, &tensao_v)) {
        printf("[%8lu ms] [INA226 | %-18s] Corrente: %7.2f mA | Vbus: %6.3f V\n",
               (unsigned long)agora_ms, etapa, corrente_ma, tensao_v);
        ultimo_print_ina_ms = agora_ms;
    }
}

// ============================================================
// Funções do OLED e Periféricos
// ============================================================

void oled_cmd(uint8_t cmd) {
    uint8_t buf[2] = {0x00, cmd};
    i2c_write_blocking(I2C_PORT, OLED_ADDR, buf, 2, false);
}

void oled_init() {
    uint8_t init_cmds[] = {
        0xAE, 0xD5, 0x80, 0xA8, 0x7F, 0xD3, 0x00, 0x40,
        0x8D, 0x14, 0x20, 0x00, 0xA0, 0xC0, 0xDA, 0x12,
        0x81, 0xCF, 0xD9, 0xF1, 0xDB, 0x40, 0xA4, 0xA6, 0xAF
    };
    for (size_t i = 0; i < sizeof(init_cmds); i++) oled_cmd(init_cmds[i]);
}

void oled_update() {
    for (uint8_t p = 0; p < OLED_PAGES; p++) {
        oled_cmd(0xB0 + p);
        oled_cmd(0x00);
        oled_cmd(0x10);
        uint8_t buf[129];
        buf[0] = 0x40;
        memcpy(&buf[1], &oled_buffer[p * OLED_WIDTH], OLED_WIDTH);
        i2c_write_blocking(I2C_PORT, OLED_ADDR, buf, 129, false);
    }
}

void draw_bar_custom(int x, int width, int height, int base_y, int max_height) {
    if (height > max_height) height = max_height;
    if (height < 0) height = 0;
    for (int y = base_y - height; y <= base_y; y++) {
        for (int w = 0; w < width; w++) {
            int px = x + w;
            if (px >= 0 && px < OLED_WIDTH && y >= 0 && y < OLED_HEIGHT) {
                oled_buffer[px + (y / 8) * OLED_WIDTH] |= (1 << (y % 8));
            }
        }
    }
}

void draw_char3x5(int x, int y, char c) {
    int idx = -1;
    if (c >= '0' && c <= '9') idx = c - '0';
    else if (c == 'k') idx = 10;
    else if (c == '.') idx = 11;
    if (idx < 0) return;

    for (int col = 0; col < 3; col++) {
        uint8_t line = font3x5[idx][col];
        for (int row = 0; row < 5; row++) {
            if (line & (1 << row)) {
                int px = x + col;
                int py = y + row;
                if (px >= 0 && px < OLED_WIDTH && py >= 0 && py < OLED_HEIGHT) {
                    oled_buffer[px + (py / 8) * OLED_WIDTH] |= (1 << (py % 8));
                }
            }
        }
    }
}

void draw_string3x5(int x, int y, const char *str) {
    while (*str) {
        draw_char3x5(x, y, *str);
        x += 4;
        str++;
    }
}

void fft(complex_t *v, int n) {
    int j = 0;
    for (int i = 0; i < n - 1; i++) {
        if (i < j) {
            complex_t temp = v[i];
            v[i] = v[j];
            v[j] = temp;
        }
        int k = n >> 1;
        while (k <= j) {
            j -= k;
            k >>= 1;
        }
        j += k;
    }

    for (int len = 2; len <= n; len <<= 1) {
        float ang = -2.0f * M_PI / len;
        complex_t wlen = { cosf(ang), sinf(ang) };

        for (int i = 0; i < n; i += len) {
            complex_t w = { 1.0f, 0.0f };
            for (int k = 0; k < len / 2; k++) {
                complex_t u = v[i + k];
                complex_t t = {
                    v[i + k + len / 2].real * w.real - v[i + k + len / 2].imag * w.imag,
                    v[i + k + len / 2].real * w.imag + v[i + k + len / 2].imag * w.real
                };

                v[i + k].real = u.real + t.real;
                v[i + k].imag = u.imag + t.imag;

                v[i + k + len / 2].real = u.real - t.real;
                v[i + k + len / 2].imag = u.imag - t.imag;

                complex_t w_next = {
                    w.real * wlen.real - w.imag * wlen.imag,
                    w.real * wlen.imag + w.imag * wlen.real
                };
                w = w_next;
            }
        }
    }
}

void RGB_config() {
    gpio_init(LED_R_PIN); gpio_init(LED_G_PIN); gpio_init(LED_B_PIN);
    gpio_set_dir(LED_R_PIN, GPIO_OUT); gpio_set_dir(LED_G_PIN, GPIO_OUT); gpio_set_dir(LED_B_PIN, GPIO_OUT);
    gpio_put(LED_R_PIN, 0); gpio_put(LED_G_PIN, 0); gpio_put(LED_B_PIN, 0);
}

void setup_adc_dma() {
    adc_init();
    adc_gpio_init(MIC_ADC_PIN);
    adc_select_input(MIC_ADC_CHANNEL);
    adc_fifo_setup(true, true, 1, false, false);

    float clk_div = (48000000.0f / SAMPLE_RATE) - 1.0f;
    adc_set_clkdiv(clk_div);

    dma_chan = 0;
    if (dma_channel_is_claimed(dma_chan)) panic("Erro: DMA ocupado!");
    dma_channel_claim(dma_chan);

    dma_channel_config cfg = dma_channel_get_default_config(dma_chan);
    channel_config_set_transfer_data_size(&cfg, DMA_SIZE_16);
    channel_config_set_read_increment(&cfg, false);
    channel_config_set_write_increment(&cfg, true);
    channel_config_set_dreq(&cfg, DREQ_ADC);

    dma_channel_configure(dma_chan, &cfg, adc_buffer, &adc_hw->fifo, N_FFT, false);
}

// ============================================================
// Callbacks e Camada BLE
// ============================================================

static uint16_t att_read_callback(hci_con_handle_t connection_handle, uint16_t att_handle,
                                  uint16_t offset, uint8_t *buffer, uint16_t buffer_size) {
    UNUSED(connection_handle);
    UNUSED(att_handle);
    UNUSED(offset);
    UNUSED(buffer);
    UNUSED(buffer_size);
    return 0;
}

static int att_write_callback(hci_con_handle_t connection_handle, uint16_t att_handle,
                              uint16_t transaction_mode, uint16_t offset,
                              uint8_t *buffer, uint16_t buffer_size) {
    UNUSED(transaction_mode);
    UNUSED(offset);

    if (att_handle == ATT_CHARACTERISTIC_12345678_1234_5678_1234_56789abcdef1_01_CLIENT_CONFIGURATION_HANDLE) {
        le_notification_enabled =
            (little_endian_read_16(buffer, 0) == GATT_CLIENT_CHARACTERISTICS_CONFIGURATION_NOTIFICATION);
        con_handle = connection_handle;
        printf("[BLE] Notificacoes Uplink %s.\n", le_notification_enabled ? "ATIVADAS" : "DESATIVADAS");
        return 0;
    }

    if (att_handle == ATT_CHARACTERISTIC_12345678_1234_5678_1234_56789abcdef2_01_VALUE_HANDLE) {
        for (uint16_t i = 0; i < buffer_size; i++) {
            uint8_t next_head = (rx_head + 1) & RX_RING_MASK;
            if (next_head != rx_tail) {
                rx_ring[rx_head] = buffer[i];
                rx_head = next_head;
            }
        }
        return 0;
    }

    return 0;
}

static void packet_handler(uint8_t packet_type, uint16_t channel, uint8_t *packet, uint16_t size) {
    UNUSED(channel);
    UNUSED(size);

    if (packet_type != HCI_EVENT_PACKET) return;

    uint8_t event_type = hci_event_packet_get_type(packet);

    switch (event_type) {
        case BTSTACK_EVENT_STATE:
            if (btstack_event_state_get_state(packet) == HCI_STATE_WORKING) {
                bd_addr_t local_addr;
                gap_local_bd_addr(local_addr);
                printf("[BLE] Pronto! Anunciando como 'BitDogLab-BLE' (%s)\n", bd_addr_to_str(local_addr));
                gap_advertisements_enable(1);
            }
            break;

        case HCI_EVENT_LE_META:
            if (hci_event_le_meta_get_subevent_code(packet) == HCI_SUBEVENT_LE_CONNECTION_COMPLETE) {
                con_handle = hci_subevent_le_connection_complete_get_connection_handle(packet);
                rx_head = 0;
                rx_tail = 0;
                printf("[BLE] Borda N3 conectada!\n");
            }
            break;

        case HCI_EVENT_DISCONNECTION_COMPLETE:
            con_handle = HCI_CON_HANDLE_INVALID;
            le_notification_enabled = false;
            tx_pending = false;
            printf("[BLE] Borda N3 desconectada. Reiniciando advertising...\n");
            gap_advertisements_enable(1);
            break;

        case ATT_EVENT_CAN_SEND_NOW:
            if (tx_pending && le_notification_enabled && con_handle != HCI_CON_HANDLE_INVALID) {
                att_server_notify(con_handle,
                                  ATT_CHARACTERISTIC_12345678_1234_5678_1234_56789abcdef1_01_VALUE_HANDLE,
                                  tx_chunk_ptr,
                                  tx_chunk_len);
                tx_pending = false;
            }
            break;

        default:
            break;
    }
}

void bluetooth_setup() {
    if (cyw43_arch_init()) {
        panic("Erro ao inicializar arquitetura CYW43 para BLE!");
    }

    l2cap_init();
    sm_init();
    att_server_init(profile_data, att_read_callback, att_write_callback);

    hci_event_callback_registration.callback = &packet_handler;
    hci_add_event_handler(&hci_event_callback_registration);
    att_server_register_packet_handler(packet_handler);

    uint16_t adv_int_min = 0x0030;
    uint16_t adv_int_max = 0x0030;
    bd_addr_t null_addr;
    memset(null_addr, 0, 6);
    gap_advertisements_set_params(adv_int_min, adv_int_max, 0, 0, null_addr, 0x07, 0x00);
    gap_advertisements_set_data(adv_data_len, (uint8_t *)adv_data);
    gap_advertisements_enable(1);

    hci_power_control(HCI_POWER_ON);
}

// ============================================================
// Empacota e envia via BLE Notify os 134 bytes do quadro:
// [0..1]   : Status (0xFFFF alerta / 0x0000 normal)
// [2..129] : 128 bins da FFT (uint8)
// [130..131]: Corrente em 0,1 mA (int16 Big-Endian)
// [132..133]: Tensão Vbus em 1 mV (uint16 Big-Endian)
// ============================================================
void bluetooth_uplink(const float *mag, int size) {
    uint8_t packet[134];

    // Cabeçalho de sincronismo e status
    packet[0] = (flag_erro == 1) ? 0xFF : 0x00;
    packet[1] = (flag_erro == 1) ? 0xFF : 0x00;

    // 128 bins espectrais comprimidos por raiz quadrada
    for (int i = 0; i < size && i < 128; i++) {
        float val_sqrt = sqrtf(mag[i]);
        if (val_sqrt > 255.0f) val_sqrt = 255.0f;
        if (val_sqrt < 0.0f)   val_sqrt = 0.0f;
        packet[2 + i] = (uint8_t)val_sqrt;
    }

    // Lê os valores instantâneos de corrente e tensão do INA226 e anexa nos últimos 4 bytes
    float corrente_ma = 0.0f;
    float tensao_v = 0.0f;
    ina226_ler_medidas(&corrente_ma, &tensao_v);

    float corr_escalada = roundf(corrente_ma * 10.0f);
    if (corr_escalada > 32767.0f)  corr_escalada = 32767.0f;
    if (corr_escalada < -32768.0f) corr_escalada = -32768.0f;
    int16_t corr_deci_ma = (int16_t)corr_escalada;

    float volt_escalada = roundf(tensao_v * 1000.0f);
    if (volt_escalada > 65535.0f) volt_escalada = 65535.0f;
    if (volt_escalada < 0.0f)     volt_escalada = 0.0f;
    uint16_t volt_mv = (uint16_t)volt_escalada;

    packet[130] = (uint8_t)((corr_deci_ma >> 8) & 0xFF);
    packet[131] = (uint8_t)(corr_deci_ma & 0xFF);
    packet[132] = (uint8_t)((volt_mv >> 8) & 0xFF);
    packet[133] = (uint8_t)(volt_mv & 0xFF);

    if (!le_notification_enabled || con_handle == HCI_CON_HANDLE_INVALID) {
        return;
    }

    cyw43_arch_lwip_begin();
    uint16_t mtu = att_server_get_mtu(con_handle);
    cyw43_arch_lwip_end();

    uint16_t max_payload = (mtu > 3) ? (mtu - 3) : 20;
    uint16_t offset = 0;

    while (offset < sizeof(packet)) {
        if (!le_notification_enabled || con_handle == HCI_CON_HANDLE_INVALID) {
            tx_pending = false;
            return;
        }

        uint16_t remaining = (uint16_t)(sizeof(packet) - offset);
        uint16_t chunk_len = (remaining > max_payload) ? max_payload : remaining;

        cyw43_arch_lwip_begin();
        tx_chunk_ptr = &packet[offset];
        tx_chunk_len = chunk_len;
        tx_pending = true;
        att_server_request_can_send_now_event(con_handle);
        cyw43_arch_lwip_end();

        uint32_t wait_start = to_ms_since_boot(get_absolute_time());
        while (tx_pending) {
            if (!le_notification_enabled || con_handle == HCI_CON_HANDLE_INVALID) {
                tx_pending = false;
                return;
            }
            if (to_ms_since_boot(get_absolute_time()) - wait_start > 250) {
                tx_pending = false;
                return;
            }
            sleep_ms(1);
        }

        offset += chunk_len;
    }
}

// ============================================================
// Processamento do Pacote de Downlink (DL) via BLE
// ============================================================
int aguardar_pacote_downlink(uint32_t timeout_ms) {
    uint32_t start_time = to_ms_since_boot(get_absolute_time());
    uint8_t rx_idx = 0;
    uint8_t rx_buf[4];

    while (to_ms_since_boot(get_absolute_time()) - start_time < timeout_ms) {
        if (rx_tail != rx_head) {
            uint8_t byte = rx_ring[rx_tail];
            rx_tail = (rx_tail + 1) & RX_RING_MASK;

            if (rx_idx == 0 && byte == 0xAA) {
                rx_buf[0] = byte; rx_idx = 1;
            } else if (rx_idx == 1 && byte == 0xBB) {
                rx_buf[1] = byte; rx_idx = 2;
            } else if (rx_idx == 2) {
                rx_buf[2] = byte; rx_idx = 3;
            } else if (rx_idx == 3) {
                rx_buf[3] = byte; rx_idx = 0;
                if (rx_buf[2] == SENSOR_ID) {
                    return rx_buf[3];
                }
            } else {
                rx_idx = 0;
            }
        } else {
            sleep_ms(1);
        }
    }
    return -1;
}

// ============================================================
// MAIN - Loop Principal de Aquisição, DSP, Display e Controle
// ============================================================
int main() {
    stdio_init_all();

    gpio_init(BUZZER_PIN);
    gpio_set_dir(BUZZER_PIN, GPIO_OUT);
    gpio_put(BUZZER_PIN, 0);

    // Barramento I2C1 a 400 kHz compartilhado entre OLED (0x3C) e INA226 (0x40)
    i2c_init(I2C_PORT, 400 * 1000);
    gpio_set_function(OLED_SDA_PIN, GPIO_FUNC_I2C);
    gpio_set_function(OLED_SCL_PIN, GPIO_FUNC_I2C);
    gpio_pull_up(OLED_SDA_PIN);
    gpio_pull_up(OLED_SCL_PIN);

    RGB_config();
    oled_init();
    ina226_init();
    setup_adc_dma();
    bluetooth_setup();

    ina226_print_corrente("INIT SISTEMA", true);

    complex_t fft_data[N_FFT];
    float mag[N_FFT / 2];

    int em_execucao = 0;
    int contador_uplink = 0;

    while (1) {
        if (!em_execucao) {
            gpio_put(LED_R_PIN, 0);
            gpio_put(LED_G_PIN, 0);
            gpio_put(LED_B_PIN, 1);

            memset(oled_buffer, 0, sizeof(oled_buffer));
            draw_string3x5(10, 40, "ESCUTA DL...");
            draw_string3x5(10, 60, "AGUARDANDO START");
            oled_update();

            ina226_print_corrente("STANDBY / ESCUTA", true);

            int cmd = aguardar_pacote_downlink(500);
            if (cmd == 1) {
                em_execucao = 1;
                contador_uplink = 0;
                gpio_put(LED_B_PIN, 0);
                ina226_print_corrente("START RECEBIDO", true);
            }
            continue;
        }

        dma_channel_set_write_addr(dma_chan, adc_buffer, true);
        adc_run(true);
        dma_channel_wait_for_finish_blocking(dma_chan);
        adc_run(false);
        adc_fifo_drain();

        for (int i = 0; i < N_FFT; i++) {
            float sample = (float)adc_buffer[i] - 2048.0f;
            float window = 0.5f * (1.0f - cosf(2.0f * M_PI * i / (N_FFT - 1)));
            fft_data[i].real = sample * window;
            fft_data[i].imag = 0.0f;
        }

        fft(fft_data, N_FFT);

        for (int i = 0; i < N_FFT / 2; i++) {
            mag[i] = sqrtf(fft_data[i].real * fft_data[i].real +
                           fft_data[i].imag * fft_data[i].imag);
        }

        mag[(N_FFT / 2) - 1] = 0.0f;

        memset(oled_buffer, 0, sizeof(oled_buffer));
        draw_string3x5(3,   0, ".3");
        draw_string3x5(19,  0, "1k");
        draw_string3x5(47,  0, "2k");
        draw_string3x5(65,  0, "5k");
        draw_string3x5(83,  0, "10k");
        draw_string3x5(111, 0, "20k");

        for (int x = 0; x < OLED_WIDTH; x++) {
            oled_buffer[x + (15 / 8) * OLED_WIDTH] |= (1 << (15 % 8));
        }

        int base_y = 127;
        int max_height = 110;

        int x_pos = 2;
        for (int b = 1; b <= 14; b++) {
            float bar_height = log10f(mag[b] + 1.0f) * BAR_GAIN;
            draw_bar_custom(x_pos, 2, (int)bar_height, base_y, max_height);
            x_pos += 4;
        }

        for (int b = 0; b < 14; b++) {
            int bin_start = 15 + (b * 8);
            int bin_end   = bin_start + 7;
            if (bin_end >= N_FFT / 2) bin_end = (N_FFT / 2) - 1;

            float max_val = 0.0f;
            for (int i = bin_start; i <= bin_end; i++) {
                if (mag[i] > max_val) max_val = mag[i];
            }

            float bar_height = log10f(max_val + 1.0f) * BAR_GAIN;
            draw_bar_custom(x_pos, 3, (int)bar_height, base_y, max_height);
            x_pos += 5;
            if (x_pos + 3 >= OLED_WIDTH) break;
        }

        oled_update();
        ina226_print_corrente("DSP + OLED", false);

        int alerta_detectado = 0;
        for (int i = 50; i <= 57; i++) {
            if (mag[i] > 5000.0f) {
                alerta_detectado = 1;
                break;
            }
        }

        if (alerta_detectado) {
            gpio_put(LED_R_PIN, 1);
            gpio_put(LED_G_PIN, 0);
            flag_erro = 1;
        } else {
            gpio_put(LED_R_PIN, 0);
            gpio_put(LED_G_PIN, 1);
            flag_erro = 0;
        }

        bluetooth_uplink(mag, N_FFT / 2);
        contador_uplink++;
        ina226_print_corrente("BLE UPLINK", false);

        if (contador_uplink >= 5) {
            contador_uplink = 0;
            ina226_print_corrente("JANELA CONTROLE DL", true);

            int cmd = aguardar_pacote_downlink(100);
            if (cmd == 0) {
                em_execucao = 0;
                ina226_print_corrente("STOP RECEBIDO", true);
            }
        }
    }

    return 0;
}