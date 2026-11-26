/* EA801K - Projeto 2: TraSOM IoT (Versão BLE Nativo - RP2350 / Pico 2 W)
Alunos: Lucas Alachev 236826 e Daniela Hayashi 258401

Objetivo: Sistema de captação e processamento de áudio com controle de Downlink/Uplink via BLE
          e monitoramento contínuo de corrente via sensor INA226 (I2C1, endereço 0x40).
Fluxo: Escuta DL -> 5x Streaming UL -> Janela DL Control -> Repete/Para.
*/

// ============================================================
// Inclusão de Bibliotecas Padrão C e SDK do Raspberry Pi Pico
// ============================================================
#include <stdio.h>              // Entrada e saída padrão (printf via USB/UART para debug)
#include <stdlib.h>             // Funções utilitárias gerais
#include <math.h>               // Funções matemáticas (cosf, sinf, sqrtf, log10f)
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
#define INA226_ADDR             0x40    // Endereço I2C do INA226 (A1=GND, A0=GND)
#define INA226_REG_CONFIG       0x00    // Registrador de Configuração (R/W)
#define INA226_REG_SHUNT_V      0x01    // Registrador de Tensão Shunt (LSB = 2,5 uV)
#define INA226_REG_BUS_V        0x02    // Registrador de Tensão de Barramento (LSB = 1,25 mV)
#define INA226_REG_POWER        0x03    // Registrador de Potência
#define INA226_REG_CURRENT      0x04    // Registrador de Corrente
#define INA226_REG_CALIB        0x05    // Registrador de Calibração (R/W)
#define INA226_REG_MANUF_ID     0xFE    // Manufacturer ID (esperado: 0x5449 = "TI")
#define INA226_REG_DIE_ID       0xFF    // Die ID (esperado: 0x2260 / 0x2261)

// Ajuste INA226_R_SHUNT conforme o resistor shunt da sua placa (ex: 0.1f = 100 mOhm, 0.002f = 2 mOhm)
#define INA226_R_SHUNT          0.1f        // Resistor shunt em Ohms (0,1 Ohm padrão de módulos INA226)
#define INA226_CURRENT_LSB      0.000025f   // 25 uA/bit (fundo de escala = 32768 * 25 uA = 819,2 mA)
#define INA226_I2C_TIMEOUT_US   2000        // Timeout de segurança de 2 ms por transação I2C
#define INA226_PRINT_INTERVAL_MS 200        // Intervalo mínimo (ms) entre prints no streaming (0 = todo ciclo)

static bool ina226_disponivel = false;      // Indica se o INA226 respondeu na inicialização
static uint32_t ultimo_print_ina_ms = 0;    // Controle de cadência dos prints no loop de streaming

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
// Índices 0..9: dígitos '0'..'9' | Índice 10: 'k' | Índice 11: '.'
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
bool ina226_write_reg(uint8_t reg, uint16_t value) {
    uint8_t buf[3] = {
        reg,
        (uint8_t)((value >> 8) & 0xFF),
        (uint8_t)(value & 0xFF)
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

// Lê corrente (mA) e tensão de barramento (V) do INA226 e imprime com marcação de etapa
void ina226_print_corrente(const char *etapa, bool forcar_print) {
    if (!ina226_disponivel) return;

    uint32_t agora_ms = to_ms_since_boot(get_absolute_time());
    if (!forcar_print && (agora_ms - ultimo_print_ina_ms < INA226_PRINT_INTERVAL_MS)) {
        return;
    }

    uint16_t raw_current = 0;
    uint16_t raw_bus = 0;

    if (ina226_read_reg(INA226_REG_CURRENT, &raw_current) &&
        ina226_read_reg(INA226_REG_BUS_V, &raw_bus)) {
        // Registrador Current (0x04) usa complemento de dois com sinal
        float corrente_ma = (float)((int16_t)raw_current) * INA226_CURRENT_LSB * 1000.0f;
        // Registrador Bus Voltage (0x02) tem LSB fixo de 1,25 mV
        float tensao_v = (float)raw_bus * 0.00125f;

        printf("[%8lu ms] [INA226 | %-18s] Corrente: %7.2f mA | Vbus: %6.3f V\n",
               (unsigned long)agora_ms, etapa, corrente_ma, tensao_v);
        ultimo_print_ina_ms = agora_ms;
    }
}

// ============================================================
// Funções do OLED e Periféricos
// ============================================================

// Envia 1 byte de comando de configuração ao controlador do display OLED via I2C
void oled_cmd(uint8_t cmd) {
    uint8_t buf[2] = {0x00, cmd};                           // Byte 0x00 indica modo comando (Co=0, D/C#=0)
    i2c_write_blocking(I2C_PORT, OLED_ADDR, buf, 2, false); // Transmissão síncrona via I2C
}

// Envia a sequência de comandos de inicialização do controlador do display OLED 128x128
void oled_init() {
    uint8_t init_cmds[] = {
        0xAE, 0xD5, 0x80, 0xA8, 0x7F, 0xD3, 0x00, 0x40,     // Display OFF, clock, multiplex 128 linhas, offset 0
        0x8D, 0x14, 0x20, 0x00, 0xA0, 0xC0, 0xDA, 0x12,     // Charge pump ON, modo horizontal, remap e scan dir
        0x81, 0xCF, 0xD9, 0xF1, 0xDB, 0x40, 0xA4, 0xA6, 0xAF // Contraste, pre-charge, VCOMH, modo normal, Display ON
    };
    for (size_t i = 0; i < sizeof(init_cmds); i++) oled_cmd(init_cmds[i]);
}

// Transfere todo o conteúdo do framebuffer (oled_buffer) da RAM para a memória GDDR do OLED
void oled_update() {
    for (uint8_t p = 0; p < OLED_PAGES; p++) {
        oled_cmd(0xB0 + p);                                 // Seleciona a página vertical atual (0 a 15)
        oled_cmd(0x00);                                     // Define nibble inferior do endereço de coluna (0)
        oled_cmd(0x10);                                     // Define nibble superior do endereço de coluna (0)
        uint8_t buf[129];                                   // 1 byte de controle + 128 bytes de pixels da página
        buf[0] = 0x40;                                      // Byte 0x40 indica envio de dados gráficos (D/C#=1)
        memcpy(&buf[1], &oled_buffer[p * OLED_WIDTH], OLED_WIDTH); // Copia linha de página do framebuffer
        i2c_write_blocking(I2C_PORT, OLED_ADDR, buf, 129, false);  // Envia os 128 bytes via I2C
    }
}

// Desenha uma barra vertical sólida no framebuffer a partir de base_y para cima
void draw_bar_custom(int x, int width, int height, int base_y, int max_height) {
    if (height > max_height) height = max_height;           // Satura altura no limite superior permitido
    if (height < 0) height = 0;                             // Impede alturas negativas
    for (int y = base_y - height; y <= base_y; y++) {       // Percorre verticalmente do topo da barra até a base
        for (int w = 0; w < width; w++) {                   // Preenche a largura especificada em pixels
            int px = x + w;
            if (px >= 0 && px < OLED_WIDTH && y >= 0 && y < OLED_HEIGHT) {
                // Calcula o byte da página (y / 8) e ativa o bit correspondente à linha (y % 8)
                oled_buffer[px + (y / 8) * OLED_WIDTH] |= (1 << (y % 8));
            }
        }
    }
}

// Renderiza um único caractere 3x5 pixels na posição (x, y) do framebuffer
void draw_char3x5(int x, int y, char c) {
    int idx = -1;
    if (c >= '0' && c <= '9') idx = c - '0';                // Mapeia dígitos numéricos para índices 0..9
    else if (c == 'k') idx = 10;                            // Mapeia 'k' (quilo-Hertz) para índice 10
    else if (c == '.') idx = 11;                            // Mapeia '.' (ponto decimal) para índice 11
    if (idx < 0) return;                                    // Ignora caracteres não suportados na tabela

    for (int col = 0; col < 3; col++) {                     // Percorre as 3 colunas do glifo
        uint8_t line = font3x5[idx][col];
        for (int row = 0; row < 5; row++) {                 // Percorre os 5 bits verticais da coluna
            if (line & (1 << row)) {                        // Se o pixel estiver aceso no bitmap:
                int px = x + col;
                int py = y + row;
                if (px >= 0 && px < OLED_WIDTH && py >= 0 && py < OLED_HEIGHT) {
                    oled_buffer[px + (py / 8) * OLED_WIDTH] |= (1 << (py % 8));
                }
            }
        }
    }
}

// Renderiza uma string ASCII usando a fonte 3x5 com espaçamento de 1 pixel entre caracteres
void draw_string3x5(int x, int y, const char *str) {
    while (*str) {
        draw_char3x5(x, y, *str);                           // Desenha o caractere atual
        x += 4;                                             // Avança 3 pixels da largura + 1 pixel de espaçamento
        str++;
    }
}

// Calcula a Transformada Rápida de Fourier (FFT) Radix-2 Cooley-Tukey in-place
void fft(complex_t *v, int n) {
    // Etapa 1: Permutação por reversão de bits (Bit-Reversal) para ordenar as entradas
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

    // Etapa 2: Cálculo iterativo das borboletas (Butterflies) em log2(n) estágios
    for (int len = 2; len <= n; len <<= 1) {
        float ang = -2.0f * M_PI / len;                     // Ângulo base do fator de rotação (twiddle factor)
        complex_t wlen = { cosf(ang), sinf(ang) };          // e^(-j * 2*pi / len)

        for (int i = 0; i < n; i += len) {
            complex_t w = { 1.0f, 0.0f };                   // Inicializa twiddle acumulado w = 1 + 0j
            for (int k = 0; k < len / 2; k++) {
                complex_t u = v[i + k];                     // Elemento par da borboleta
                // Produto complexo t = v[i + k + len/2] * w
                complex_t t = {
                    v[i + k + len / 2].real * w.real - v[i + k + len / 2].imag * w.imag,
                    v[i + k + len / 2].real * w.imag + v[i + k + len / 2].imag * w.real
                };

                // Combinação borboleta: X[k] = U + W*V e X[k + N/2] = U - W*V
                v[i + k].real = u.real + t.real;
                v[i + k].imag = u.imag + t.imag;

                v[i + k + len / 2].real = u.real - t.real;
                v[i + k + len / 2].imag = u.imag - t.imag;

                // Atualiza fator de rotação: w = w * wlen
                complex_t w_next = {
                    w.real * wlen.real - w.imag * wlen.imag,
                    w.real * wlen.imag + w.imag * wlen.real
                };
                w = w_next;
            }
        }
    }
}

// Configura os 3 pinos do LED RGB da BitDogLab como saídas digitais desligadas
void RGB_config() {
    gpio_init(LED_R_PIN); gpio_init(LED_G_PIN); gpio_init(LED_B_PIN);
    gpio_set_dir(LED_R_PIN, GPIO_OUT); gpio_set_dir(LED_G_PIN, GPIO_OUT); gpio_set_dir(LED_B_PIN, GPIO_OUT);
    gpio_put(LED_R_PIN, 0); gpio_put(LED_G_PIN, 0); gpio_put(LED_B_PIN, 0);
}

// Configura o ADC para amostragem contínua a 40 kHz e o DMA para transferência automática
void setup_adc_dma() {
    adc_init();                                             // Inicializa o periférico ADC
    adc_gpio_init(MIC_ADC_PIN);                             // Configura GP28 para função analógica (alta impedância)
    adc_select_input(MIC_ADC_CHANNEL);                      // Seleciona o canal 2 (microfone)
    // Habilita FIFO do ADC, ativa requisição DMA (DREQ), threshold = 1 amostra, sem erro/shift de 8 bits
    adc_fifo_setup(true, true, 1, false, false);

    // Calcula divisor de clock do ADC (clock base do ADC no Pico é 48 MHz)
    float clk_div = (48000000.0f / SAMPLE_RATE) - 1.0f;
    adc_set_clkdiv(clk_div);

    // Reserva e configura o canal 0 do DMA
    dma_chan = 0;
    if (dma_channel_is_claimed(dma_chan)) panic("Erro: DMA ocupado!");
    dma_channel_claim(dma_chan);

    dma_channel_config cfg = dma_channel_get_default_config(dma_chan);
    channel_config_set_transfer_data_size(&cfg, DMA_SIZE_16); // Cada amostra do ADC tem 12 bits (cabe em 16 bits)
    channel_config_set_read_increment(&cfg, false);           // Origem fixa: sempre lê o registrador FIFO do ADC
    channel_config_set_write_increment(&cfg, true);           // Destino incremental: avança no vetor adc_buffer
    channel_config_set_dreq(&cfg, DREQ_ADC);                  // Sincroniza velocidade do DMA com a taxa do ADC

    // Aplica configuração ao canal DMA sem iniciar ainda (trigger = false)
    dma_channel_configure(dma_chan, &cfg, adc_buffer, &adc_hw->fifo, N_FFT, false);
}

// ============================================================
// Callbacks e Camada BLE (Substitui UART Bluetooth Clássico)
// ============================================================

// Callback chamado pelo servidor ATT quando o cliente BLE solicita leitura de uma característica
static uint16_t att_read_callback(hci_con_handle_t connection_handle, uint16_t att_handle,
                                  uint16_t offset, uint8_t *buffer, uint16_t buffer_size) {
    UNUSED(connection_handle);
    UNUSED(att_handle);
    UNUSED(offset);
    UNUSED(buffer);
    UNUSED(buffer_size);
    return 0;                                               // Nenhuma característica usa leitura direta (usa Notify)
}

// Callback chamado pelo servidor ATT quando o cliente BLE escreve em um atributo GATT
static int att_write_callback(hci_con_handle_t connection_handle, uint16_t att_handle,
                              uint16_t transaction_mode, uint16_t offset,
                              uint8_t *buffer, uint16_t buffer_size) {
    UNUSED(transaction_mode);
    UNUSED(offset);

    // Caso 1: Escrita no descritor CCCD para ativar ou desativar notificações de Uplink
    if (att_handle == ATT_CHARACTERISTIC_12345678_1234_5678_1234_56789abcdef1_01_CLIENT_CONFIGURATION_HANDLE) {
        le_notification_enabled =
            (little_endian_read_16(buffer, 0) == GATT_CLIENT_CHARACTERISTICS_CONFIGURATION_NOTIFICATION);
        con_handle = connection_handle;
        printf("[BLE] Notificacoes Uplink %s.\n", le_notification_enabled ? "ATIVADAS" : "DESATIVADAS");
        return 0;
    }

    // Caso 2: Escrita de comandos de controle (Downlink) na característica RX
    if (att_handle == ATT_CHARACTERISTIC_12345678_1234_5678_1234_56789abcdef2_01_VALUE_HANDLE) {
        for (uint16_t i = 0; i < buffer_size; i++) {
            uint8_t next_head = (rx_head + 1) & RX_RING_MASK;
            if (next_head != rx_tail) {                     // Só insere se o ring buffer não estiver cheio
                rx_ring[rx_head] = buffer[i];
                rx_head = next_head;
            }
        }
        return 0;
    }

    return 0;
}

// Gerenciador central de eventos HCI e ATT da pilha BTstack
static void packet_handler(uint8_t packet_type, uint16_t channel, uint8_t *packet, uint16_t size) {
    UNUSED(channel);
    UNUSED(size);

    if (packet_type != HCI_EVENT_PACKET) return;            // Processa apenas pacotes de eventos HCI

    uint8_t event_type = hci_event_packet_get_type(packet);

    switch (event_type) {
        // Evento de mudança de estado da pilha Bluetooth
        case BTSTACK_EVENT_STATE:
            if (btstack_event_state_get_state(packet) == HCI_STATE_WORKING) {
                bd_addr_t local_addr;
                gap_local_bd_addr(local_addr);              // Obtém o endereço MAC Bluetooth do Pico 2 W
                printf("[BLE] Pronto! Anunciando como 'BitDogLab-BLE' (%s)\n", bd_addr_to_str(local_addr));
                gap_advertisements_enable(1);               // Inicia anúncio BLE para descoberta pelo cliente N3
            }
            break;

        // Meta-eventos Bluetooth Low Energy (conexão concluída, atualização de parâmetros, etc.)
        case HCI_EVENT_LE_META:
            if (hci_event_le_meta_get_subevent_code(packet) == HCI_SUBEVENT_LE_CONNECTION_COMPLETE) {
                con_handle = hci_subevent_le_connection_complete_get_connection_handle(packet);
                rx_head = 0;                                // Limpa índices do buffer circular RX na nova conexão
                rx_tail = 0;
                printf("[BLE] Borda N3 conectada!\n");
            }
            break;

        // Evento disparado quando o dispositivo central (Borda N3) desconecta
        case HCI_EVENT_DISCONNECTION_COMPLETE:
            con_handle = HCI_CON_HANDLE_INVALID;            // Invalida o handle da conexão
            le_notification_enabled = false;                // Desativa flag de notificações
            tx_pending = false;                             // Cancela qualquer envio pendente
            printf("[BLE] Borda N3 desconectada. Reiniciando advertising...\n");
            gap_advertisements_enable(1);                   // Volta a anunciar para permitir reconexão automática
            break;

        // Evento disparado pelo BTstack quando o buffer de rádio está livre para enviar notificação
        case ATT_EVENT_CAN_SEND_NOW:
            if (tx_pending && le_notification_enabled && con_handle != HCI_CON_HANDLE_INVALID) {
                att_server_notify(con_handle,
                                  ATT_CHARACTERISTIC_12345678_1234_5678_1234_56789abcdef1_01_VALUE_HANDLE,
                                  tx_chunk_ptr,
                                  tx_chunk_len);            // Envia o fragmento atual via GATT Notify
                tx_pending = false;                         // Libera trava para o próximo chunk
            }
            break;

        default:
            break;
    }
}

// Inicializa o hardware wireless CYW43 e configura toda a pilha BLE nativa do RP2350 (Pico 2 W)
void bluetooth_setup() {
    if (cyw43_arch_init()) {                                // Inicializa interface SPI/SDIO com o chip CYW43439
        panic("Erro ao inicializar arquitetura CYW43 para BLE!");
    }

    l2cap_init();                                           // Inicializa camada de enlace lógico L2CAP
    sm_init();                                              // Inicializa Security Manager (pareamento/segurança)

    // Inicializa servidor GATT/ATT com a tabela gerada a partir do arquivo .gatt
    att_server_init(profile_data, att_read_callback, att_write_callback);

    // Registra o callback packet_handler para eventos HCI e ATT
    hci_event_callback_registration.callback = &packet_handler;
    hci_add_event_handler(&hci_event_callback_registration);
    att_server_register_packet_handler(packet_handler);

    // Configura parâmetros de Advertising (intervalo mínimo e máximo de 0x0030 * 0.625ms = 30 ms)
    uint16_t adv_int_min = 0x0030;
    uint16_t adv_int_max = 0x0030;
    bd_addr_t null_addr;
    memset(null_addr, 0, 6);
    gap_advertisements_set_params(adv_int_min, adv_int_max, 0, 0, null_addr, 0x07, 0x00);
    gap_advertisements_set_data(adv_data_len, (uint8_t *)adv_data);
    gap_advertisements_enable(1);                           // Ativa transmissão dos pacotes de advertising

    hci_power_control(HCI_POWER_ON);                        // Liga o controlador Bluetooth HCI
}

// Empacota e envia via BLE Notify os 130 bytes do quadro espectral (2 bytes status + 128 bins)
void bluetooth_uplink(const float *mag, int size) {
    uint8_t packet[130];
    // Cabeçalho de sincronismo e status: 0xFFFF indica alerta espectral; 0x0000 indica operação normal
    packet[0] = (flag_erro == 1) ? 0xFF : 0x00;
    packet[1] = (flag_erro == 1) ? 0xFF : 0x00;

    // Comprime as 128 magnitudes para 1 byte cada usando raiz quadrada (faixa dinâmica de 0..65025 -> 0..255)
    for (int i = 0; i < size && i < 128; i++) {
        float val_sqrt = sqrtf(mag[i]);
        if (val_sqrt > 255.0f) val_sqrt = 255.0f;           // Satura no teto de uint8_t
        if (val_sqrt < 0.0f)   val_sqrt = 0.0f;
        packet[2 + i] = (uint8_t)val_sqrt;
    }

    // Aborta envio se não houver conexão ativa ou se o cliente não habilitou notificações
    if (!le_notification_enabled || con_handle == HCI_CON_HANDLE_INVALID) {
        return;
    }

    // Consulta o MTU negociado dentro de seção crítica do driver CYW43/lwIP
    cyw43_arch_lwip_begin();
    uint16_t mtu = att_server_get_mtu(con_handle);
    cyw43_arch_lwip_end();

    // Desconta 3 bytes do cabeçalho ATT Notification (1 byte Opcode + 2 bytes Attribute Handle)
    uint16_t max_payload = (mtu > 3) ? (mtu - 3) : 20;
    uint16_t offset = 0;

    // Loop de transmissão: envia em 1 pacote único (se MTU >= 133) ou fragmenta automaticamente
    while (offset < sizeof(packet)) {
        if (!le_notification_enabled || con_handle == HCI_CON_HANDLE_INVALID) {
            tx_pending = false;
            return;
        }

        uint16_t remaining = (uint16_t)(sizeof(packet) - offset);
        uint16_t chunk_len = (remaining > max_payload) ? max_payload : remaining;

        // Solicita permissão de envio assíncrono ao BTstack (disparará ATT_EVENT_CAN_SEND_NOW) -> Handshake
        cyw43_arch_lwip_begin();
        tx_chunk_ptr = &packet[offset];
        tx_chunk_len = chunk_len;
        tx_pending = true;
        att_server_request_can_send_now_event(con_handle);
        cyw43_arch_lwip_end();

        // Aguarda a conclusão do envio do fragmento atual com timeout de segurança de 250 ms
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

        offset += chunk_len;                                // Avança ponteiro para o próximo fragmento
    }
}

// ============================================================
// Processamento do Pacote de Downlink (DL) via BLE
// Formato do pacote DL (4 bytes): [0xAA, 0xBB, ID_SENSOR, CMD]
// Retorna: 1 (START/CONTINUAR), 0 (PARAR/ESCUTAR), ou -1 (Timeout/Nenhum)
// ============================================================
int aguardar_pacote_downlink(uint32_t timeout_ms) {
    uint32_t start_time = to_ms_since_boot(get_absolute_time());
    uint8_t rx_idx = 0;                                     // Estado atual da máquina de decodificação (0..3)
    uint8_t rx_buf[4];                                      // Buffer temporário para montar o pacote de 4 bytes

    while (to_ms_since_boot(get_absolute_time()) - start_time < timeout_ms) {
        if (rx_tail != rx_head) {                           // Verifica se há bytes disponíveis no ring buffer RX
            uint8_t byte = rx_ring[rx_tail];                // Lê o próximo byte da fila FIFO
            rx_tail = (rx_tail + 1) & RX_RING_MASK;         // Atualiza índice de leitura circular

            // Máquina de estados para sincronização e validação do quadro Downlink
            if (rx_idx == 0 && byte == 0xAA) {
                rx_buf[0] = byte; rx_idx = 1;               // Primeiro byte de sincronismo válido
            } else if (rx_idx == 1 && byte == 0xBB) {
                rx_buf[1] = byte; rx_idx = 2;               // Segundo byte de sincronismo válido
            } else if (rx_idx == 2) {
                rx_buf[2] = byte; rx_idx = 3;               // Captura ID do Sensor destinatário
            } else if (rx_idx == 3) {
                rx_buf[3] = byte; rx_idx = 0;               // Captura byte de comando (1 = START, 0 = STOP)

                if (rx_buf[2] == SENSOR_ID) {               // Confirma se o pacote é destinado a este sensor
                    return rx_buf[3];                       // Retorna comando válido ao loop principal
                }
            } else {
                rx_idx = 0;                                 // Byte fora de sincronia: reinicia máquina de estados
            }
        } else {
            sleep_ms(1);                                    // Aguarda 1 ms para liberar CPU enquanto fila está vazia
        }
    }
    return -1;                                              // Nenhum comando completo recebido dentro do timeout
}

// ============================================================
// MAIN - Loop Principal de Aquisição, DSP, Display e Controle
// ============================================================
int main() {
    stdio_init_all();                                       // Inicializa I/O padrão (USB CDC / UART)

    // Inicializa o pino do buzzer em nível lógico baixo (silencioso)
    gpio_init(BUZZER_PIN);
    gpio_set_dir(BUZZER_PIN, GPIO_OUT);
    gpio_put(BUZZER_PIN, 0);

    // Inicializa barramento I2C1 a 400 kHz (Fast Mode) compartilhado entre OLED (0x3C) e INA226 (0x40)
    i2c_init(I2C_PORT, 400 * 1000);
    gpio_set_function(OLED_SDA_PIN, GPIO_FUNC_I2C);
    gpio_set_function(OLED_SCL_PIN, GPIO_FUNC_I2C);
    gpio_pull_up(OLED_SDA_PIN);                             // Habilita resistores de pull-up internos no SDA
    gpio_pull_up(OLED_SCL_PIN);                             // Habilita resistores de pull-up internos no SCL

    // Inicializa periféricos de saída, sensor de corrente, captura de áudio e rádio BLE
    RGB_config();
    oled_init();
    ina226_init();
    setup_adc_dma();
    bluetooth_setup();

    // Print inicial de corrente após ativar todos os subsistemas
    ina226_print_corrente("INIT SISTEMA", true);

    complex_t fft_data[N_FFT];                              // Vetor complexo de entrada/saída da FFT (256 pontos)
    float mag[N_FFT / 2];                                   // Vetor de magnitudes do espectro unilateral (128 bins)

    int em_execucao = 0;                                    // Estado operacional: 0 = Escuta (Standby), 1 = Streaming
    int contador_uplink = 0;                                // Contador de pacotes UL enviados no ciclo atual (0..5)

    while (1) {
        // ------------------------------------------------------------
        // ESTADO 0: ESCUTA (STANDBY) - Aguarda comando START via DL
        // ------------------------------------------------------------
        if (!em_execucao) {
            gpio_put(LED_R_PIN, 0);
            gpio_put(LED_G_PIN, 0);
            gpio_put(LED_B_PIN, 1);                         // Acende LED Azul indicando estado de espera

            // Atualiza tela do OLED informando que está aguardando comando de início
            memset(oled_buffer, 0, sizeof(oled_buffer));
            draw_string3x5(10, 40, "ESCUTA DL...");
            draw_string3x5(10, 60, "AGUARDANDO START");
            oled_update();

            // Mede e imprime a corrente durante o modo de espera (1x por janela de 500 ms)
            ina226_print_corrente("STANDBY / ESCUTA", true);

            int cmd = aguardar_pacote_downlink(500);        // Escuta Downlink por até 500 ms
            if (cmd == 1) {                                 // Comando START (1) recebido
                em_execucao = 1;                            // Transita para o modo de streaming ativo
                contador_uplink = 0;
                gpio_put(LED_B_PIN, 0);                     // Apaga LED Azul
                ina226_print_corrente("START RECEBIDO", true);
            }
            continue;
        }

        // ------------------------------------------------------------
        // ESTADO 1: STREAMING UPLINK - Captura, FFT, OLED e Envio BLE
        // ------------------------------------------------------------
        // Dispara transferência DMA de 256 amostras do ADC para adc_buffer
        dma_channel_set_write_addr(dma_chan, adc_buffer, true);
        adc_run(true);                                      // Inicia conversão contínua do ADC a 40 kHz
        dma_channel_wait_for_finish_blocking(dma_chan);     // Aguarda conclusão das 256 transferências (~6,4 ms)
        adc_run(false);                                     // Para o ADC após completar o bloco
        adc_fifo_drain();                                   // Limpa eventuais amostras residuais na FIFO do ADC

        // Pré-processamento: remove nível DC (meia escala de 12 bits = 2048) e aplica janela de Hann
        for (int i = 0; i < N_FFT; i++) {
            float sample = (float)adc_buffer[i] - 2048.0f;
            float window = 0.5f * (1.0f - cosf(2.0f * M_PI * i / (N_FFT - 1))); // Janela de Hann (reduz vazamento espectral)
            fft_data[i].real = sample * window;
            fft_data[i].imag = 0.0f;
        }

        fft(fft_data, N_FFT);                               // Executa FFT de 256 pontos

        // Calcula o módulo (magnitude) dos 128 bins de frequência positiva (0 Hz a 20 kHz)
        for (int i = 0; i < N_FFT / 2; i++) {
            mag[i] = sqrtf(fft_data[i].real * fft_data[i].real +
                           fft_data[i].imag * fft_data[i].imag);
        }

        // Zera o bin de Nyquist (Bin 127 = 20 kHz) para evitar artefatos de borda
        mag[(N_FFT / 2) - 1] = 0.0f;

        // ------------------------------------------------------------
        // Renderização do Espectro de Frequências no Display OLED
        // ------------------------------------------------------------
        memset(oled_buffer, 0, sizeof(oled_buffer));        // Limpa framebuffer antes de desenhar novo quadro
        draw_string3x5(3,   0, ".3");                       // Rótulo ~300 Hz
        draw_string3x5(19,  0, "1k");                       // Rótulo 1 kHz
        draw_string3x5(47,  0, "2k");                       // Rótulo 2 kHz
        draw_string3x5(65,  0, "5k");                       // Rótulo 5 kHz
        draw_string3x5(83,  0, "10k");                      // Rótulo 10 kHz
        draw_string3x5(111, 0, "20k");                      // Rótulo 20 kHz

        // Desenha linha horizontal divisória na linha y = 15 abaixo dos rótulos
        for (int x = 0; x < OLED_WIDTH; x++) {
            oled_buffer[x + (15 / 8) * OLED_WIDTH] |= (1 << (15 % 8));
        }

        int base_y = 127;                                   // Base inferior do gráfico de barras
        int max_height = 110;                               // Altura máxima disponível para as barras

        // Região 1 (Baixas frequências): desenha 14 barras individuais (Bins 1 a 14: ~156 Hz a 2,18 kHz)
        int x_pos = 2;
        for (int b = 1; b <= 14; b++) {
            float bar_height = log10f(mag[b] + 1.0f) * BAR_GAIN; // Compressão logarítmica da amplitude
            draw_bar_custom(x_pos, 2, (int)bar_height, base_y, max_height);
            x_pos += 4;                                     // 2 px de barra + 2 px de espaçamento
        }

        // Região 2 (Médias e altas frequências): 14 barras agrupando blocos de 8 bins (Bins 15 a 126)
        for (int b = 0; b < 14; b++) {
            int bin_start = 15 + (b * 8);
            int bin_end   = bin_start + 7;
            if (bin_end >= N_FFT / 2) bin_end = (N_FFT / 2) - 1;

            // Encontra o valor de pico dentro do grupo de 8 bins (detector de envoltória)
            float max_val = 0.0f;
            for (int i = bin_start; i <= bin_end; i++) {
                if (mag[i] > max_val) max_val = mag[i];
            }

            float bar_height = log10f(max_val + 1.0f) * BAR_GAIN;
            draw_bar_custom(x_pos, 3, (int)bar_height, base_y, max_height);
            x_pos += 5;                                     // 3 px de barra + 2 px de espaçamento
            if (x_pos + 3 >= OLED_WIDTH) break;
        }

        oled_update();                                      // Envia quadro atualizado ao display OLED

        // Mede e imprime corrente após captura ADC/DMA, FFT e atualização do OLED
        ina226_print_corrente("DSP + OLED", false);

        // ------------------------------------------------------------
        // Detecção de Alerta Espectral (Faixa de 8 kHz a 9 kHz)
        // ------------------------------------------------------------
        int alerta_detectado = 0;
        for (int i = 50; i <= 57; i++) {                    // Bins 50..57 correspondem a ~7812 Hz..8906 Hz
            if (mag[i] > 5000.0f) {                         // Verifica se a amplitude ultrapassou o limiar
                alerta_detectado = 1;
                break;
            }
        }

        // Sinaliza visualmente no LED RGB e atualiza flag_erro para o pacote de Uplink
        if (alerta_detectado) {
            gpio_put(LED_R_PIN, 1);                         // LED Vermelho: alerta ativo
            gpio_put(LED_G_PIN, 0);
            flag_erro = 1;
        } else {
            gpio_put(LED_R_PIN, 0);
            gpio_put(LED_G_PIN, 1);                         // LED Verde: operação normal
            flag_erro = 0;
        }

        // Envia pacote espectral de 130 bytes para a Borda N3 via BLE Notify
        bluetooth_uplink(mag, N_FFT / 2);
        contador_uplink++;

        // Mede e imprime corrente logo após o envio via rádio BLE
        ina226_print_corrente("BLE UPLINK", false);

        // ------------------------------------------------------------
        // JANELA DE CONTROLE DOWNLINK (A cada 5 pacotes UL enviados)
        // ------------------------------------------------------------
        if (contador_uplink >= 5) {
            contador_uplink = 0;                            // Reinicia contador do ciclo de 5 pacotes

            // Imprime corrente na entrada da janela de controle Downlink
            ina226_print_corrente("JANELA CONTROLE DL", true);

            int cmd = aguardar_pacote_downlink(100);        // Escuta comandos da Borda por até 100 ms
            if (cmd == 0) {                                 // Comando STOP (0) recebido
                em_execucao = 0;                            // Interrompe streaming e retorna ao modo Escuta
                ina226_print_corrente("STOP RECEBIDO", true);
            }
        }
    }

    return 0;
}