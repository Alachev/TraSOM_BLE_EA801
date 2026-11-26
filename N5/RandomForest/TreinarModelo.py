from pathlib import Path
import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import classification_report
from sklearn.model_selection import train_test_split

BIN_COLS = [f"Bin_{i}" for i in range(1, 127)]  # Ignora Bin_0 (DC) e Bin_127 (0.0)


def extrair_features(matriz_bins: np.ndarray) -> np.ndarray:
  """Recebe matriz (N_frames, 126) correspondente aos Bins 1..126

  e retorna matriz de 263 atributos espectrais + temporais.
  """
  eps = 1e-6
  # 1. Escala logarítmica e espectro normalizado (invariante à distância)
  log_bins = np.log1p(matriz_bins)
  energia_total = np.sum(matriz_bins, axis=1, keepdims=True) + eps
  norm_bins = matriz_bins / energia_total

  # 2. Energias por banda acústica (índices ajustados pois começamos no Bin_1)
  e_graves = np.sum(matriz_bins[:, 0:5], axis=1)  # Bin_1..5   (156 - 781 Hz)
  e_medios = np.sum(matriz_bins[:, 5:25], axis=1)  # Bin_6..25  (937 - 3906 Hz)
  e_agudos = np.sum(matriz_bins[:, 25:64], axis=1)  # Bin_26..64 (4.0 - 10.0 kHz)
  e_ultra = np.sum(
      matriz_bins[:, 64:], axis=1
  )  # Bin_65..126 (10.1 - 19.7 kHz)

  # 3. Razões espectrais e centroide
  razao_palma_grave = (e_medios + e_agudos) / (e_graves + eps)
  razao_agudo_medio = e_agudos / (e_medios + eps)

  freqs = np.arange(1, 127) * 156.25
  centroide = np.sum(matriz_bins * freqs, axis=1) / energia_total.ravel()

  # Planicidade espectral nas bandas médias/agudas (impulso = espectro plano/largo)
  sub_banda = matriz_bins[:, 5:64] + eps
  flatness = np.exp(np.mean(np.log(sub_banda), axis=1)) / np.mean(
      sub_banda, axis=1
  )

  # 4. Fluxo espectral temporal (salto súbito em relação aos 5 frames anteriores)
  e_impulso = np.log1p(e_medios + e_agudos)
  df_imp = pd.Series(e_impulso)
  baseline_movel = (
      df_imp.shift(1).rolling(window=5, min_periods=1).median().bfill().values
  )
  fluxo_salto = e_impulso - baseline_movel
  delta_1 = np.diff(e_impulso, prepend=e_impulso[0])

  resumo = np.column_stack([
      np.log1p(energia_total.ravel()),
      np.log1p(e_graves),
      np.log1p(e_medios),
      np.log1p(e_agudos),
      np.log1p(e_ultra),
      razao_palma_grave,
      razao_agudo_medio,
      centroide,
      flatness,
      fluxo_salto,
      delta_1,
  ])

  return np.hstack([resumo, norm_bins, log_bins])


if __name__ == "__main__":
  SCRIPT_DIR = Path(__file__).resolve().parent
  df = pd.read_csv(SCRIPT_DIR / "dataset_palmas_rotulado.csv", sep=";")
  X_raw = df[BIN_COLS].values.astype(np.float32)
  y = df["Label"].values.astype(int)

  X = extrair_features(X_raw)

  X_train, X_test, y_train, y_test = train_test_split(
      X, y, test_size=0.25, random_state=42, stratify=y
  )

  modelo = RandomForestClassifier(
      n_estimators=150,
      max_depth=12,
      min_samples_leaf=3,
      class_weight="balanced",
      n_jobs=-1,
      random_state=42,
  )
  modelo.fit(X_train, y_train)

  y_pred = modelo.predict(X_test)
  print(classification_report(y_test, y_pred, target_names=["Normal", "Palma"]))

  caminho_modelo = SCRIPT_DIR / "modelo_palma_rf.joblib"
  joblib.dump(modelo, caminho_modelo)
  print(f"Modelo salvo em: {caminho_modelo}")