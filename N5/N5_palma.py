# N5_detector_palmas.py - Detecção de Palmas em Tempo Real via Espectro FFT
# Arquitetura: Pasta N5 acessando pasta irmã N4 via biblioteca OS

import os
import sys
import glob
import time

# ============================================================
# CONFIGURAÇÃO DE DIRETÓRIOS (N5 -> N4)
# ============================================================
dir_nivel5 = os.path.dirname(os.path.abspath(__file__))
dir_nivel4 = os.path.abspath(os.path.join(dir_nivel5, '../N4/'))

PADRAO_LOG = "LOG_pacote_bt_*.txt"
NUM_BINS = 128

# ============================================================
# PARÂMETROS DO DETECTOR ESPECTRAL (fs = 40 kHz, N_FFT = 256)
# ============================================================
LIMIAR_E_AGUDA = 7000.0       # Energia somada em Bin_40..126 (~6,25 kHz a 19,7 kHz)
LIMIAR_FLUXO = 14000.0        # Salto positivo em Bin_25..126 (~3,9 kHz a 19,7 kHz)
LIMIAR_BINS_ATIVOS = 20       # Quantidade mínima de bins ativos em Bin_30..110
POTENCIA_MIN_BIN = 64.0       # Potência mínima por bin (8^2 = 64) para contar como ativo
QUADROS_DEBOUNCE = 3          # Bloqueio pós-palma (~220 ms) para evitar eco/duplicidade

INTERVALO_POLLING = 0.02      # 20 ms entre verificações de novas linhas no arquivo
INTERVALO_CHECK_NOVO_LOG = 0.5  # 500 ms para verificar se N3 abriu um novo log


def obter_log_mais_recente(diretorio: str) -> str | None:
    """Retorna o caminho do LOG_pacote_bt_*.txt mais recente na pasta N4."""
    if not os.path.exists(diretorio):
        return None
    arquivos = glob.glob(os.path.join(diretorio, PADRAO_LOG))
    if not arquivos:
        return None
    return max(arquivos, key=os.path.getmtime)


def analisar_quadro(bins: list[float], bins_anteriores: list[float]) -> tuple[bool, float, float, int]:
    """
    Aplica a técnica espectral combinada:
      1. Energia integrada na banda aguda (Bin_40..126)
      2. Fluxo espectral positivo nas médias/altas (Bin_25..126)
      3. Espalhamento em banda larga (contagem de bins >= 64 em Bin_30..110)
    """
    e_aguda = sum(bins[40:127])
    fluxo = sum(max(0.0, bins[k] - bins_anteriores[k]) for k in range(25, 127))
    bins_ativos = sum(1 for k in range(30, 111) if bins[k] >= POTENCIA_MIN_BIN)

    palma_detectada = (
        e_aguda > LIMIAR_E_AGUDA
        and fluxo > LIMIAR_FLUXO
        and bins_ativos >= LIMIAR_BINS_ATIVOS
    )
    return palma_detectada, e_aguda, fluxo, bins_ativos


def processar_linha(
    linha: str,
    bins_anteriores: list[float] | None,
    contador_debounce: int,
    total_palmas: int,
) -> tuple[list[float] | None, int, int]:
    """Faz o parse de uma linha bruta do log e imprime o resultado no terminal."""
    linha = linha.strip()
    if not linha or linha.startswith("Time stamp"):
        return bins_anteriores, contador_debounce, total_palmas

    partes = linha.split(";")
    # Esperado: Time stamp (0); Medida (1); Status (2); Bin_0..Bin_127 (3..130)
    if len(partes) < 3 + NUM_BINS:
        return bins_anteriores, contador_debounce, total_palmas

    try:
        timestamp = partes[0]
        medida = int(partes[1])
        bins = [float(v) for v in partes[3 : 3 + NUM_BINS]]
    except ValueError:
        return bins_anteriores, contador_debounce, total_palmas

    # Primeiro quadro da sessão serve apenas como referência para o fluxo espectral
    if bins_anteriores is None:
        print(f"[{timestamp}] Medida #{medida:04d} | REFERÊNCIA INICIAL | Aguardando próximo quadro...")
        return bins, contador_debounce, total_palmas

    if contador_debounce > 0:
        contador_debounce -= 1
        e_aguda = sum(bins[40:127])
        fluxo = sum(max(0.0, bins[k] - bins_anteriores[k]) for k in range(25, 127))
        bins_ativos = sum(1 for k in range(30, 111) if bins[k] >= POTENCIA_MIN_BIN)
        print(
            f"[{timestamp}] Medida #{medida:04d} | SEM PALMA (debounce) | "
            f"E_aguda={e_aguda:7.0f} | Flux={fluxo:7.0f} | Bins={bins_ativos:2d}"
        )
        return bins, contador_debounce, total_palmas

    detectou, e_aguda, fluxo, bins_ativos = analisar_quadro(bins, bins_anteriores)

    if detectou:
        total_palmas += 1
        contador_debounce = QUADROS_DEBOUNCE
        print(
            f"\033[1;32m[{timestamp}] Medida #{medida:04d} | >>> PALMA DETECTADA! (#{total_palmas}) <<< | "
            f"E_aguda={e_aguda:7.0f} | Flux={fluxo:7.0f} | Bins={bins_ativos:2d}\033[0m"
        )
    else:
        print(
            f"[{timestamp}] Medida #{medida:04d} | sem palma            | "
            f"E_aguda={e_aguda:7.0f} | Flux={fluxo:7.0f} | Bins={bins_ativos:2d}"
        )

    return bins, contador_debounce, total_palmas


def main():
    # Use --historico na linha de comando para processar um log já gravado desde a linha 1
    ler_desde_inicio = "--historico" in sys.argv

    print(f"[N5] Monitorando diretório irmão N4: {dir_nivel4}")
    if ler_desde_inicio:
        print("[N5] Modo --historico ativado: lendo o log atual desde o início.\n")
    else:
        print("[N5] Modo tempo real: aguardando novos dados brutos...\n")

    arquivo_atual = None
    f_log = None
    buffer_linha = ""
    bins_anteriores = None
    contador_debounce = 0
    total_palmas = 0
    ultimo_check_arquivo = 0.0

    try:
        while True:
            agora = time.time()

            # Verifica periodicamente se existe um arquivo de log mais recente na pasta N4
            if agora - ultimo_check_arquivo >= INTERVALO_CHECK_NOVO_LOG:
                ultimo_check_arquivo = agora
                mais_recente = obter_log_mais_recente(dir_nivel4)

                if mais_recente and mais_recente != arquivo_atual:
                    if f_log is not None:
                        f_log.close()

                    primeiro_abertura = (arquivo_atual is None)
                    arquivo_atual = mais_recente
                    f_log = open(arquivo_atual, "r", encoding="utf-8", errors="replace")

                    # Se um novo arquivo surgiu durante a execução (nova sessão do N3), lê desde o início.
                    # Se já existia ao abrir o N5, vai para o final (a menos que --historico seja passado).
                    if not primeiro_abertura or ler_desde_inicio:
                        f_log.seek(0, os.SEEK_SET)
                    else:
                        f_log.seek(0, os.SEEK_END)

                    buffer_linha = ""
                    bins_anteriores = None
                    contador_debounce = 0
                    total_palmas = 0
                    print(f"\n[N5] Acompanhando arquivo: {os.path.basename(arquivo_atual)}")

            if f_log is None:
                time.sleep(0.5)
                continue

            # Lê novos caracteres gravados pelo N3 sem quebrar linhas incompletas
            chunk = f_log.read()
            if chunk:
                buffer_linha += chunk
                while "\n" in buffer_linha:
                    linha, buffer_linha = buffer_linha.split("\n", 1)
                    bins_anteriores, contador_debounce, total_palmas = processar_linha(
                        linha, bins_anteriores, contador_debounce, total_palmas
                    )
            else:
                time.sleep(INTERVALO_POLLING)

    except KeyboardInterrupt:
        print(f"\n[N5] Encerrado pelo usuário. Total de palmas na sessão: {total_palmas}")
    finally:
        if f_log is not None:
            f_log.close()


if __name__ == "__main__":
    main()