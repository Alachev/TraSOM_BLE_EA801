# N3_DL_UL.py - Borda Sincronizada DL/UL (Versão BLE via Bleak)
# Arquitetura: Pasta N3 acessando pasta irmã N4 via biblioteca OS

import asyncio
import struct
import time
from time import strftime
import os
from bleak import BleakClient, BleakScanner

# ============================================================
# CONFIGURAÇÃO DE DIRETÓRIOS E ARQUIVOS (N3 -> N4)
# ============================================================
dir_nivel3 = os.path.dirname(os.path.abspath(__file__))
dir_nivel4 = os.path.abspath(os.path.join(dir_nivel3, '../N4/'))

if not os.path.exists(dir_nivel4):
    os.makedirs(dir_nivel4)

arquivo_parametros = os.path.join(dir_nivel4, 'PARAMETROS.txt')

if not os.path.exists(arquivo_parametros):
    with open(arquivo_parametros, 'w') as f:
        f.write("0\n30\n")

for tmp_file in ['dados_gerencia.tmp', 'dados_aplicacao.tmp', 'dados_consumo.tmp']:
    tmp_path = os.path.join(dir_nivel4, tmp_file)
    if os.path.exists(tmp_path):
        os.remove(tmp_path)

# ============================================================
# CONFIGURAÇÕES DE BLE E FFT
# ============================================================
DEVICE_NAME = "BitDogLab-BLE"
TX_CHAR_UUID = "12345678-1234-5678-1234-56789abcdef1"  # Pico 2 W -> N3 (Uplink Notify)
RX_CHAR_UUID = "12345678-1234-5678-1234-56789abcdef2"  # N3 -> Pico 2 W (Downlink Write)
SENSOR_ID = 1

TAMANHO_PACOTE = 134  # 2 bytes header + 128 bytes FFT + 4 bytes INA226 (corrente + tensão)
NUM_BINS = 128
SAMPLE_RATE = 40000
N_FFT = 256

frequencias = [i * (SAMPLE_RATE / N_FFT) for i in range(NUM_BINS)]

# ============================================================
# VARIÁVEIS DE ESTADO
# ============================================================
condicao_start = 0
tempo_duracao_log = 30
medida_atual = 0

arquivo_LOG_pacote = ""
arquivo_LOG_gerencia = ""
arquivo_LOG_aplicacao = ""
arquivo_LOG_consumo = ""

client: BleakClient | None = None
sessao_ativa = False  # Controle único de criação de log por sessão
buffer_ble = bytearray()
rx_event: asyncio.Event | None = None


def encontrar_inicio_pacote(buffer: bytearray) -> int:
    pos_ff = buffer.find(b'\xff\xff')
    pos_00 = buffer.find(b'\x00\x00')
    posicoes_validas = [p for p in (pos_ff, pos_00) if p != -1]
    if not posicoes_validas:
        return -1
    return min(posicoes_validas)


def ler_parametros():
    global condicao_start, tempo_duracao_log
    if os.path.exists(arquivo_parametros):
        try:
            with open(arquivo_parametros, 'r') as f:
                lines = f.readlines()
                if len(lines) >= 1 and lines[0].strip():
                    condicao_start = int(lines[0].strip()[0])
                if len(lines) >= 2 and lines[1].strip():
                    tempo_duracao_log = int(lines[1].strip())
        except Exception as e:
            print(f"[AVISO] Erro ao ler PARAMETROS.txt: {e}")


def atualizar_parametros_off():
    try:
        with open(arquivo_parametros, 'w') as f:
            f.write(f"0\n{tempo_duracao_log}\n")
    except Exception as e:
        print(f"[ERRO] Falha ao atualizar PARAMETROS.txt: {e}")


def notification_handler(sender, data: bytearray):
    """Recebe os bytes de Uplink do sensor via BLE Notify e acorda o loop."""
    buffer_ble.extend(data)
    if rx_event is not None:
        rx_event.set()


def on_disconnect(disconnected_client: BleakClient):
    print("[N3 AVISO] Conexão BLE encerrada pelo sensor.")


async def conectar_bluetooth() -> bool:
    global client
    print(f"[N3] Procurando dispositivo BLE '{DEVICE_NAME}'...")
    try:
        device = await BleakScanner.find_device_by_name(DEVICE_NAME, timeout=5.0)
        if device is None:
            print(f"[N3 ERRO] Dispositivo '{DEVICE_NAME}' não encontrado.")
            client = None
            return False

        print(f"[N3] Conectando via BLE a {device.name} ({device.address})...")
        c = BleakClient(device, disconnected_callback=on_disconnect)
        await c.connect()
        await c.start_notify(TX_CHAR_UUID, notification_handler)

        await asyncio.sleep(0.2)

        client = c
        buffer_ble.clear()
        print("[N3] Conectado com sucesso ao Sensor BLE!")
        return True
    except Exception as e:
        print(f"[N3 ERRO] Falha ao conectar no BLE: {e}")
        client = None
        return False


async def desconectar_bluetooth():
    global client
    if client is not None:
        try:
            if client.is_connected:
                await client.stop_notify(TX_CHAR_UUID)
                await client.disconnect()
        except Exception:
            pass
        client = None


async def enviar_pacote_downlink(sensor_id: int, cmd_on_off: int):
    """Envia pacote DL [0xAA, 0xBB, ID_SENSOR, CMD_ON_OFF] via BLE Write."""
    global client
    if client is not None and client.is_connected:
        try:
            pkt = bytes([0xAA, 0xBB, sensor_id & 0xFF, 1 if cmd_on_off else 0])
            await client.write_gatt_char(RX_CHAR_UUID, pkt, response=True)
            print(f"[N3 DL] Enviado -> Sensor ID: {sensor_id} | Comando: {'START (1)' if cmd_on_off else 'STOP (0)'}")
        except Exception as e:
            print(f"[N3 ERRO DL] Falha no envio Downlink BLE: {e}")


def gravaLOG_Aplicacao(medida, status_str, peak_freq, peak_val, magnitudes):
    with open(os.path.join(dir_nivel4, 'dados_aplicacao.tmp'), 'a') as app_tmp:
        print(f"{medida};{peak_val:.1f};{peak_freq:.0f}", file=app_tmp)

    with open(arquivo_LOG_aplicacao, 'a') as app_def:
        print(f"{strftime('%d/%m/%Y %H:%M:%S')};{medida};{status_str};{peak_freq:.0f};{peak_val:.1f}", file=app_def)

    # LOG_pacote mantém apenas os 128 bins da FFT (sem os bytes de consumo)
    with open(arquivo_LOG_pacote, 'a') as log_pacote:
        mags_str = ";".join([f"{v:.1f}" for v in magnitudes])
        print(f"{strftime('%d/%m/%Y %H:%M:%S')};{medida};{status_str};{mags_str}", file=log_pacote)


def gravaLOG_Consumo(medida, tempo_decorrido_s, status_str, tensao_v, corrente_ma):
    potencia_mw = tensao_v * corrente_ma

    with open(os.path.join(dir_nivel4, 'dados_consumo.tmp'), 'a') as cons_tmp:
        print(f"{medida};{tempo_decorrido_s:.3f};{tensao_v:.3f};{corrente_ma:.2f};{potencia_mw:.2f}", file=cons_tmp)

    with open(arquivo_LOG_consumo, 'a') as log_cons:
        print(
            f"{strftime('%d/%m/%Y %H:%M:%S')};{tempo_decorrido_s:.3f};{medida};{status_str};"
            f"{tensao_v:.3f};{corrente_ma:.2f};{potencia_mw:.2f}",
            file=log_cons
        )


# ============================================================
# LOOP PRINCIPAL DO SCRIPT DA BORDA
# ============================================================
async def main():
    global condicao_start, medida_atual, client, sessao_ativa, rx_event
    global arquivo_LOG_pacote, arquivo_LOG_gerencia, arquivo_LOG_aplicacao, arquivo_LOG_consumo

    rx_event = asyncio.Event()
    tempo_inicio_teste = 0
    pacotes_ul_no_ciclo = 0

    while True:
        ler_parametros()

        if condicao_start == 1:
            # 1. ESTABELECE CONEXÃO BLE
            if client is None or not client.is_connected:
                client = None
                if not await conectar_bluetooth():
                    print("[N3] BLE inacessível. Tentando novamente em 3 segundos...")
                    await asyncio.sleep(3)
                    continue
                if sessao_ativa:
                    await enviar_pacote_downlink(SENSOR_ID, 1)

            # 2. INICIALIZAÇÃO ÚNICA DA SESSÃO E LOGS
            if not sessao_ativa:
                print("\n################## Iniciando Captura N3 BLE (DL/UL Sync) ##################")
                tempo_inicio_teste = time.time()
                timestamp_str = strftime("%Y_%m_%d_%H-%M-%S")

                arquivo_LOG_pacote = os.path.join(dir_nivel4, f"LOG_pacote_bt_{timestamp_str}.txt")
                arquivo_LOG_gerencia = os.path.join(dir_nivel4, f"LOG_gerencia_bt_{timestamp_str}.txt")
                arquivo_LOG_aplicacao = os.path.join(dir_nivel4, f"LOG_aplicacao_bt_{timestamp_str}.txt")
                arquivo_LOG_consumo = os.path.join(dir_nivel4, f"Log_Consumo_bt_{timestamp_str}.txt")

                with open(arquivo_LOG_pacote, 'w') as f:
                    bins_header = ";".join([f"Bin_{i}" for i in range(NUM_BINS)])
                    f.write(f"Time stamp;Medida;Status;{bins_header}\n")

                with open(arquivo_LOG_aplicacao, 'w') as f:
                    f.write("Time stamp;Medida;Status;Pico_Freq_Hz;Pico_Amplitude\n")

                with open(arquivo_LOG_consumo, 'w') as f:
                    f.write("Time stamp;Tempo_s;Medida;Status;Tensao_V;Corrente_mA;Potencia_mW\n")

                open(os.path.join(dir_nivel4, 'dados_aplicacao.tmp'), 'w').close()
                open(os.path.join(dir_nivel4, 'dados_gerencia.tmp'), 'w').close()
                open(os.path.join(dir_nivel4, 'dados_consumo.tmp'), 'w').close()

                await enviar_pacote_downlink(SENSOR_ID, 1)
                pacotes_ul_no_ciclo = 0
                medida_atual = 1
                sessao_ativa = True

            # 3. VERIFICAÇÃO DO TEMPO LIMITE DE EXECUÇÃO
            tempo_decorrido = time.time() - tempo_inicio_teste
            if tempo_decorrido >= tempo_duracao_log:
                print(f"\n################## Finalizado por Tempo ({tempo_duracao_log}s) ##################")
                await enviar_pacote_downlink(SENSOR_ID, 0)
                await desconectar_bluetooth()

                sessao_ativa = False
                medida_atual = 0
                atualizar_parametros_off()
                await asyncio.sleep(2)
                continue

            # 4. LEITURA CONTÍNUA DA TRANSMISSÃO BLE (UPLINK)
            try:
                if len(buffer_ble) < TAMANHO_PACOTE:
                    rx_event.clear()
                    await asyncio.wait_for(rx_event.wait(), timeout=0.5)

                while len(buffer_ble) >= TAMANHO_PACOTE:
                    pos_header = encontrar_inicio_pacote(buffer_ble)

                    if pos_header == -1:
                        if buffer_ble and buffer_ble[-1] in (0xFF, 0x00):
                            del buffer_ble[:-1]
                        else:
                            buffer_ble.clear()
                        break

                    if pos_header > 0:
                        del buffer_ble[:pos_header]

                    if len(buffer_ble) < TAMANHO_PACOTE:
                        break

                    pacote = bytes(buffer_ble[:TAMANHO_PACOTE])
                    del buffer_ble[:TAMANHO_PACOTE]

                    header_bytes = pacote[0:2]
                    bins_bytes = pacote[2:130]
                    consumo_bytes = pacote[130:134]

                    erro_detectado = (header_bytes == b'\xff\xff')
                    status_str = "ALERTA" if erro_detectado else "NORMAL"

                    # Reconstrói magnitudes espectrais (128 bins)
                    magnitudes = [float(b) ** 2 for b in bins_bytes]
                    peak_val = max(magnitudes)
                    peak_bin = magnitudes.index(peak_val)
                    peak_freq = frequencias[peak_bin]

                    # Decodifica corrente (0,1 mA) e tensão (1 mV) dos últimos 4 bytes
                    corr_deci_ma, volt_mv = struct.unpack('>hH', consumo_bytes)
                    corrente_ma = corr_deci_ma / 10.0
                    tensao_v = volt_mv / 1000.0

                    tempo_atual_s = time.time() - tempo_inicio_teste

                    gravaLOG_Aplicacao(medida_atual, status_str, peak_freq, peak_val, magnitudes)
                    gravaLOG_Consumo(medida_atual, tempo_atual_s, status_str, tensao_v, corrente_ma)

                    print(
                        f"[{strftime('%H:%M:%S')}] UL #{medida_atual:04d} ({pacotes_ul_no_ciclo + 1}/5) | "
                        f"Status: {status_str} | Pico: {peak_val:.1f} ({peak_freq:.0f} Hz) | "
                        f"V: {tensao_v:.3f} V | I: {corrente_ma:.2f} mA"
                    )

                    medida_atual += 1
                    pacotes_ul_no_ciclo += 1

                    # JANELA DE CONTROLE: Envia pacote DL a cada 5 Uplinks
                    if pacotes_ul_no_ciclo >= 5:
                        pacotes_ul_no_ciclo = 0
                        ler_parametros()
                        await enviar_pacote_downlink(SENSOR_ID, condicao_start)

            except asyncio.TimeoutError:
                pass
            except Exception as e:
                print(f"[N3 ERRO] Instabilidade BLE: {e}")
                await desconectar_bluetooth()

        else:
            # ESTADO STANDBY (PARAMETROS.txt = 0)
            if sessao_ativa or client is not None:
                if client is not None and client.is_connected:
                    await enviar_pacote_downlink(SENSOR_ID, 0)
                await desconectar_bluetooth()
                sessao_ativa = False
                medida_atual = 0
                pacotes_ul_no_ciclo = 0

            print("[N3] Standby (PARAMETROS.txt = 0). Aguardando comando START do N6...")
            await asyncio.sleep(2)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n[N3] Encerrado pelo usuário.")