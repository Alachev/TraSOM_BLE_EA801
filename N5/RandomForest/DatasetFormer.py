from pathlib import Path
import pandas as pd
import numpy as np

SCRIPT_DIR = Path(__file__).resolve().parent

def encontrar_log(nome_arquivo: str) -> Path:
    candidatos = [SCRIPT_DIR / nome_arquivo, Path.cwd() / nome_arquivo]
    candidatos.extend(parent / nome_arquivo for parent in list(SCRIPT_DIR.parents)[:3])

    for caminho in candidatos:
        if caminho.exists():
            return caminho

    raiz = SCRIPT_DIR.parents[1] if len(SCRIPT_DIR.parents) >= 2 else SCRIPT_DIR
    encontrados = list(raiz.rglob(nome_arquivo))
    if encontrados:
        return encontrados[0]

    raise FileNotFoundError(
        f"Arquivo '{nome_arquivo}' não encontrado em '{SCRIPT_DIR}' nem nas pastas pai."
    )

# 1. Localizar e carregar os dois logs (Palmas e Som Ambiente)
arq_palmas = encontrar_log('LOG_pacote_bt_2026_11_21_14-42-25_Palmas.txt')
arq_amb = encontrar_log('LOG_pacote_bt_2026_11_21_14-45-12_Som_ambiente.txt')

df_palmas = pd.read_csv(arq_palmas, sep=';')
df_amb = pd.read_csv(arq_amb, sep=';')

bins_all = [f'Bin_{i}' for i in range(128)]
bins_grave = [f'Bin_{i}' for i in range(0, 16)]
bins_media = [f'Bin_{i}' for i in range(16, 48)]
bins_alta = [f'Bin_{i}' for i in range(48, 128)]

def preparar_dataframe(df: pd.DataFrame, origem: str) -> pd.DataFrame:
    out = df.copy()  # Mantém Time stamp, Medida, Status e Bin_0..Bin_127
    out['origem'] = origem
    out['E_total'] = df[bins_all].sum(axis=1)
    out['E_grave'] = df[bins_grave].sum(axis=1)
    out['E_media'] = df[bins_media].sum(axis=1)
    out['E_alta'] = df[bins_alta].sum(axis=1)
    out['ratio_alta'] = out['E_alta'] / (out['E_total'] + 1e-6)
    out['bins_ativos'] = (df[bins_all] > 100).sum(axis=1)
    out['fluxo_alta'] = out['E_alta'].diff().fillna(0).clip(lower=0)
    return out

feat_amb = preparar_dataframe(df_amb, 'AMBIENTE')
feat_palmas = preparar_dataframe(df_palmas, 'PALMAS')

# 2. Definir limiares baseados no teto do Som Ambiente
limiar_e_alta = feat_amb['E_alta'].max() * 1.15
limiar_bins = feat_amb['bins_ativos'].max() + 4

# 3. Classificar cada linha
feat_amb['Categoria'] = 'AMBIENTE'
feat_palmas['Categoria'] = 'SILENCIO'

is_pico = (
    (feat_palmas['E_alta'] > limiar_e_alta)
    & (feat_palmas['bins_ativos'] >= limiar_bins)
    & (feat_palmas['fluxo_alta'] > 0)
)
feat_palmas.loc[is_pico, 'Categoria'] = 'PALMA_PICO'

p99_alta = feat_amb['E_alta'].quantile(0.99)
for idx in feat_palmas[is_pico].index:
    for offset in [1, 2]:
        if idx + offset < len(feat_palmas):
            if (
                feat_palmas.loc[idx + offset, 'Categoria'] == 'SILENCIO'
                and feat_palmas.loc[idx + offset, 'E_alta'] > p99_alta
            ):
                feat_palmas.loc[idx + offset, 'Categoria'] = 'PALMA_CAUDA'

# 4. Unir os dois arquivos e gravar Label como inteiro (0 = Não-Palma, 1 = Palma)
dataset = pd.concat([feat_amb, feat_palmas], ignore_index=True)
dataset['Label'] = dataset['Categoria'].isin(['PALMA_PICO', 'PALMA_CAUDA']).astype(int)
dataset['Status'] = np.where(dataset['Label'] == 1, 'PALMA', 'NORMAL')

saida_csv = SCRIPT_DIR / 'dataset_palmas_rotulado.csv'
dataset.to_csv(saida_csv, sep=';', index=False)

print(f"Dataset salvo em: {saida_csv} | Total de linhas: {len(dataset)}")
print("\nContagem por arquivo de origem e Label (0 = Não-Palma, 1 = Palma):")
print(pd.crosstab(dataset['origem'], dataset['Label']))