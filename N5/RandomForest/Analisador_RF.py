from collections import deque
import os
from pathlib import Path
import pickle
import re
import time
import warnings
import numpy as np
from TreinarModelo import BIN_COLS, extrair_features

try:
  import joblib
except ImportError:
  joblib = None

warnings.filterwarnings("ignore", category=UserWarning)

# ================= CONFIGURAÇÕES =================
PRINTAR_SEM_PALMA = (
    True  # Mude para False para imprimir apenas quando houver palma
)
COOLDOWN_PACOTES = 5  # Evita disparar 2x na mesma palma (~350 ms)
INTERVALO_LEITURA = 0.02  # Verifica novas linhas a cada 20 ms
# =================================================

SCRIPT_DIR = Path(__file__).resolve().parent
REGEX_TIMESTAMP = re.compile(r"(\d{4}_\d{2}_\d{2}_\d{2}-\d{2}-\d{2})")


def encontrar_pasta_n4() -> Path:
  candidatos = [
      SCRIPT_DIR.parents[1] / "N4",  # TraSOM_BLE/N4
      SCRIPT_DIR.parent / "N4",
      SCRIPT_DIR / "N4",
      Path.cwd() / "N4",
  ]
  for pasta in candidatos:
    if pasta.is_dir():
      return pasta
  raise FileNotFoundError(
      "Pasta 'N4' não encontrada adjacente a 'N5'. Testados:"
      f" {[str(c) for c in candidatos]}"
  )


def carregar_modelo():
  pastas_busca = [
      SCRIPT_DIR,
      SCRIPT_DIR.parents[1],  # Raiz TraSOM_BLE, caso exista versão salva lá
      Path.cwd(),
  ]
  arquivos_modelo = []
  for pasta in pastas_busca:
    if pasta.is_dir():
      for ext in ("*.joblib", "*.pkl", "*.pickle"):
        arquivos_modelo.extend(pasta.glob(ext))

  if not arquivos_modelo:
    raise FileNotFoundError(
        f"Nenhum modelo (.joblib ou .pkl) encontrado em '{SCRIPT_DIR}'.\n"
        "Execute primeiro o 'TreinarModelo.py' para gerar"
        " 'modelo_palma_rf.joblib'."
    )

  caminho_modelo = max(arquivos_modelo, key=lambda p: p.stat().st_mtime)
  print(f"Carregando modelo: {caminho_modelo}")

  if caminho_modelo.suffix == ".joblib" and joblib is not None:
    return joblib.load(caminho_modelo)
  with open(caminho_modelo, "rb") as f:
    return pickle.load(f)


def obter_log_mais_novo(pasta_n4: Path) -> Path:
  # Filtra apenas os logs de pacotes FFT (ignora LOG_aplicacao_bt_*)
  logs = list(pasta_n4.glob("LOG_pacote_bt_*.txt"))
  if not logs:
    raise FileNotFoundError(
        f"Nenhum arquivo 'LOG_pacote_bt_*.txt' encontrado em: {pasta_n4}"
    )

  def chave_ordenacao(caminho: Path):
    match = REGEX_TIMESTAMP.search(caminho.name)
    ts_nome = match.group(1) if match else ""
    return (ts_nome, caminho.stat().st_mtime)

  return max(logs, key=chave_ordenacao)


def aguardar_cabecalho(f):
  """Aguarda a primeira linha completa (terminada em \\n) e mapeia os índices."""
  buf = ""
  while "\n" not in buf:
    pedaco = f.readline()
    if not pedaco:
      time.sleep(0.05)
      continue
    buf += pedaco

  colunas = [c.strip() for c in buf.strip().split(";")]
  idx_ts = colunas.index("Time stamp") if "Time stamp" in colunas else 0
  idx_medida = colunas.index("Medida") if "Medida" in colunas else 1
  idx_bins = [colunas.index(col) for col in BIN_COLS]
  return idx_ts, idx_medida, idx_bins


def parsear_linha(linha: str, idx_ts: int, idx_medida: int, idx_bins: list[int]):
  linha = linha.strip()
  if not linha or linha.startswith("Time stamp"):
    return None
  partes = linha.split(";")
  if len(partes) <= max(idx_bins):
    return None
  try:
    ts = partes[idx_ts]
    medida = partes[idx_medida]
    bins = np.array([float(partes[i]) for i in idx_bins], dtype=np.float32)
    return ts, medida, bins
  except ValueError:
    return None


def monitorar_tempo_real():
  pasta_n4 = encontrar_pasta_n4()
  modelo = carregar_modelo()
  tem_proba = hasattr(modelo, "predict_proba")

  log_atual = obter_log_mais_novo(pasta_n4)
  print(f"Pasta N4: {pasta_n4}")
  print(f"Monitorando log mais recente: {log_atual.name}")
  print("Aguardando pacotes em tempo real... (Ctrl+C para encerrar)\n")

  f = open(log_atual, "r", encoding="utf-8", errors="replace")
  idx_ts, idx_medida, idx_bins = aguardar_cabecalho(f)

  # Pré-aquece a janela móvel com os últimos 5 frames já gravados antes do EOF
  janela_bins = deque(maxlen=6)
  linhas_existentes = f.readlines()
  for l_antiga in linhas_existentes[-5:]:
    parsed = parsear_linha(l_antiga, idx_ts, idx_medida, idx_bins)
    if parsed is not None:
      janela_bins.append(parsed[2])

  buffer_texto = ""
  cooldown = 0
  ciclos_checagem = 0

  try:
    while True:
      # A cada ~1 segundo, verifica se surgiu um novo LOG_pacote_bt_*.txt em N4
      ciclos_checagem += 1
      if ciclos_checagem >= 50:
        ciclos_checagem = 0
        novo_log = obter_log_mais_novo(pasta_n4)
        if novo_log != log_atual:
          f.close()
          log_atual = novo_log
          print(
              f"\n>>> Novo log de pacotes detectado em N4: {log_atual.name}"
              " <<<\n"
          )
          f = open(log_atual, "r", encoding="utf-8", errors="replace")
          idx_ts, idx_medida, idx_bins = aguardar_cabecalho(f)
          janela_bins.clear()
          buffer_texto = ""
          cooldown = 0

      trecho = f.read()
      if not trecho:
        time.sleep(INTERVALO_LEITURA)
        continue

      buffer_texto += trecho
      while "\n" in buffer_texto:
        linha, buffer_texto = buffer_texto.split("\n", 1)
        parsed = parsear_linha(linha, idx_ts, idx_medida, idx_bins)
        if parsed is None:
          continue

        ts, medida, bins_frame = parsed
        janela_bins.append(bins_frame)

        matriz_janela = np.array(janela_bins, dtype=np.float32)
        features_atual = extrair_features(matriz_janela)[-1:]

        pred = int(modelo.predict(features_atual)[0])
        prob = (
            float(modelo.predict_proba(features_atual)[0][1])
            if tem_proba
            else float(pred)
        )

        if pred == 1:
          if cooldown == 0:
            print(
                f"[{ts}] Medida {medida:>5} | >>> PALMA DETECTADA! <<<"
                f" (confiança: {prob:.0%})"
            )
            cooldown = COOLDOWN_PACOTES
          else:
            cooldown -= 1
            if PRINTAR_SEM_PALMA:
              print(f"[{ts}] Medida {medida:>5} | Palma (cauda/debounce)")
        else:
          if cooldown > 0:
            cooldown -= 1
          if PRINTAR_SEM_PALMA:
            print(f"[{ts}] Medida {medida:>5} | Sem palma")

  except KeyboardInterrupt:
    print("\nMonitoramento encerrado.")
  finally:
    f.close()


if __name__ == "__main__":
  monitorar_tempo_real()