# N6_Consumo.py - Monitor Passivo de Tensão, Corrente, Potência e Consumo (Ah)
# Arquitetura: Leitura passiva dos arquivos Log_Consumo_*.txt em N4/ (sem controle sobre N3)

import os
import re
import time
from datetime import datetime
import tkinter as tk
from tkinter import ttk, filedialog
import matplotlib
matplotlib.use('TkAgg')
from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg

# ============================================================
# PALETA DE CORES & TEMA (DARK DASHBOARD - PADRÃO N6)
# ============================================================
COLOR_BG = "#0F172A"        # Fundo principal (Dark Slate)
COLOR_CARD = "#1E293B"      # Fundo dos painéis/cards
COLOR_BORDER = "#334155"    # Bordas sutis
COLOR_TEXT_MAIN = "#F8FAFC" # Texto principal
COLOR_TEXT_MUTED = "#94A3B8"# Texto secundário
COLOR_ACCENT = "#38BDF8"    # Ciano vibrante (Tensão / Destaque)
COLOR_CURRENT = "#22C55E"   # Verde esmeralda (Corrente)
COLOR_POWER = "#F59E0B"     # Âmbar (Potência)
COLOR_ALERT = "#F43F5E"     # Rosa/Vermelho alerta
COLOR_SUCCESS = "#22C55E"   # Verde ativo
COLOR_BTN_BG = "#0284C7"    # Azul botão

# ============================================================
# LOCALIZAÇÃO DA PASTA N4 (SOMENTE LEITURA DE .TXT)
# ============================================================
dir_script = os.path.dirname(os.path.abspath(__file__))


def localizar_dir_n4() -> str:
    candidatos = [
        os.path.abspath(os.path.join(dir_script, '../N4')),
        os.path.abspath(os.path.join(dir_script, 'N4')),
        os.path.abspath(os.path.join(os.getcwd(), '../N4')),
        os.path.abspath(os.path.join(os.getcwd(), 'N4')),
    ]
    # Prioriza a pasta N4 que possua arquivos .txt criados mais recentemente
    melhor_pasta = None
    maior_ctime = -1.0

    for caminho in candidatos:
        if not os.path.isdir(caminho):
            continue
        try:
            with os.scandir(caminho) as entries:
                for entry in entries:
                    if entry.is_file() and entry.name.lower().endswith(".txt"):
                        ctime = entry.stat().st_ctime
                        if ctime > maior_ctime:
                            maior_ctime = ctime
                            melhor_pasta = caminho
        except OSError:
            continue

    if melhor_pasta:
        return melhor_pasta

    for caminho in candidatos:
        if os.path.isdir(caminho):
            return caminho

    padrao = candidatos[0]
    os.makedirs(padrao, exist_ok=True)
    return padrao


dir_nivel4 = localizar_dir_n4()
print(f"[N6 Consumo] Pasta N4 monitorada: {dir_nivel4}")

JANELA_PONTOS_GRAFICO = 200  # Quantidade máxima de pontos na janela deslizante

# ============================================================
# ESTADO DA SESSÃO DE TELEMETRIA
# ============================================================
arquivo_log_atual = ""
posicao_leitura = 0
ultimo_update_arquivo = 0.0
modo_auto_sessao = True

tempos_plot = []
tensoes_plot = []
correntes_plot = []

qtd_amostras = 0
soma_tensao_v = 0.0
soma_corrente_ma = 0.0
soma_potencia_mw = 0.0
consumo_ah = 0.0

tempo_anterior_s = None
corrente_anterior_a = None
status_alerta_atual = False


def extrair_timestamp_nome_txt(caminho: str) -> float:
    """Extrai o timestamp AAAA_MM_DD_HH-MM-SS do nome do arquivo .txt."""
    nome = os.path.basename(caminho)
    match = re.search(r'(\d{4}_\d{2}_\d{2}_\d{2}-\d{2}-\d{2})', nome)
    if match:
        try:
            return datetime.strptime(match.group(1), "%Y_%m_%d_%H-%M-%S").timestamp()
        except ValueError:
            pass
    return 0.0


def chave_ordenacao_txt(caminho: str) -> tuple:
    """
    Ordena os arquivos .txt pelo timestamp no nome e pela data de criação (ctime).
    Não utiliza mtime para evitar que logs antigos abertos/salvos bloqueiem novas sessões.
    """
    ts_nome = extrair_timestamp_nome_txt(caminho)
    try:
        ctime = os.path.getctime(caminho)
    except OSError:
        ctime = 0.0
    return (ts_nome, ctime, os.path.basename(caminho))


def listar_logs_consumo_txt() -> list[str]:
    """Retorna todos os arquivos Log_Consumo_*.txt em N4 ordenados do mais antigo ao mais recente."""
    if not os.path.isdir(dir_nivel4):
        return []

    candidatos = []
    try:
        with os.scandir(dir_nivel4) as entries:
            for entry in entries:
                if not entry.is_file():
                    continue
                nome_lower = entry.name.lower()
                if "consumo" in nome_lower and nome_lower.endswith(".txt"):
                    candidatos.append(entry.path)
    except OSError:
        return []

    candidatos.sort(key=chave_ordenacao_txt)
    return candidatos


def obter_ultimo_log_pacote_txt() -> str | None:
    """Verifica o LOG_pacote_*.txt mais recente em N4 para diagnóstico de sincronismo."""
    if not os.path.isdir(dir_nivel4):
        return None
    pacotes = []
    try:
        with os.scandir(dir_nivel4) as entries:
            for entry in entries:
                if not entry.is_file():
                    continue
                nome_lower = entry.name.lower()
                if "pacote" in nome_lower and nome_lower.endswith(".txt"):
                    pacotes.append(entry.path)
    except OSError:
        return None
    if not pacotes:
        return None
    pacotes.sort(key=chave_ordenacao_txt)
    return pacotes[-1]


def limpar_interface_sessao(nome_arquivo: str = ""):
    """Zera visualmente os cards e as curvas ao abrir um novo .txt."""
    lbl_v_atual.config(text="-- V")
    lbl_v_media.config(text="Média da sessão: -- V")

    lbl_i_atual.config(text="-- mA", fg=COLOR_CURRENT)
    lbl_i_media.config(text="Média da sessão: -- mA")

    lbl_p_atual.config(text="-- mW")
    lbl_p_media.config(text="Média: -- mW | Atual: -- W")

    lbl_consumo_ah.config(text="0.000000 Ah")
    lbl_consumo_mah.config(text="0.000 mAh | Amostras: 0")

    linha_v.set_data([], [])
    linha_i.set_data([], [])
    linha_i.set_color(COLOR_CURRENT)
    ax_v.set_xlim(0, 1)
    ax_v.set_ylim(0, 6.0)
    ax_i.set_ylim(0, 500.0)
    canvas.draw_idle()

    if nome_arquivo:
        lbl_arq_ativo.config(text=f"Log ativo (.txt): {os.path.basename(nome_arquivo)}")
        lbl_status_led.config(text="● NOVA SESSÃO .TXT (LENDO...)", fg=COLOR_ACCENT)


def resetar_estatisticas(novo_arquivo: str):
    global arquivo_log_atual, posicao_leitura, ultimo_update_arquivo
    global tempos_plot, tensoes_plot, correntes_plot
    global qtd_amostras, soma_tensao_v, soma_corrente_ma, soma_potencia_mw, consumo_ah
    global tempo_anterior_s, corrente_anterior_a, status_alerta_atual

    arquivo_log_atual = novo_arquivo
    posicao_leitura = 0
    ultimo_update_arquivo = time.time()

    tempos_plot = []
    tensoes_plot = []
    correntes_plot = []

    qtd_amostras = 0
    soma_tensao_v = 0.0
    soma_corrente_ma = 0.0
    soma_potencia_mw = 0.0
    consumo_ah = 0.0

    tempo_anterior_s = None
    corrente_anterior_a = None
    status_alerta_atual = False

    print(f"[N6 Consumo] Abrindo arquivo .txt: {novo_arquivo}")
    limpar_interface_sessao(novo_arquivo)


def processar_novas_linhas() -> bool:
    """Abre sempre o Log_Consumo_*.txt mais recente e lê incrementalmente novas linhas completas."""
    global posicao_leitura, ultimo_update_arquivo
    global qtd_amostras, soma_tensao_v, soma_corrente_ma, soma_potencia_mw, consumo_ah
    global tempo_anterior_s, corrente_anterior_a, status_alerta_atual

    arquivos_txt = listar_logs_consumo_txt()
    atualizar_combo_logs(arquivos_txt)

    if not arquivos_txt:
        return False

    alvo = arquivos_txt[-1] if modo_auto_sessao else arquivo_log_atual
    if not alvo or not os.path.exists(alvo):
        alvo = arquivos_txt[-1]

    if alvo != arquivo_log_atual:
        resetar_estatisticas(alvo)

    try:
        if os.path.getsize(arquivo_log_atual) < posicao_leitura:
            resetar_estatisticas(arquivo_log_atual)
    except OSError:
        return False

    novas_leituras = False
    try:
        with open(arquivo_log_atual, 'rb') as f:
            f.seek(posicao_leitura)
            bloco = f.read()

        if not bloco:
            return False

        ultimo_nl = bloco.rfind(b'\n')
        if ultimo_nl == -1:
            return False

        bloco_completo = bloco[:ultimo_nl + 1]
        posicao_leitura += len(bloco_completo)

        texto = bloco_completo.decode('utf-8', errors='ignore')
        for linha in texto.splitlines():
            linha = linha.strip()
            if not linha or linha.lower().startswith("time stamp"):
                continue

            colunas = linha.split(';')
            # Formato: Time stamp;Tempo_s;Medida;Status;Tensao_V;Corrente_mA;Potencia_mW
            if len(colunas) >= 6:
                try:
                    tempo_s = float(colunas[1].replace(',', '.'))
                    status_str = colunas[3].strip().upper()
                    tensao_v = float(colunas[4].replace(',', '.'))
                    corrente_ma = float(colunas[5].replace(',', '.'))
                except ValueError:
                    continue

                if tempo_anterior_s is not None and tempo_s < tempo_anterior_s:
                    tempos_plot.clear()
                    tensoes_plot.clear()
                    correntes_plot.clear()
                    qtd_amostras = 0
                    soma_tensao_v = 0.0
                    soma_corrente_ma = 0.0
                    soma_potencia_mw = 0.0
                    consumo_ah = 0.0
                    tempo_anterior_s = None
                    corrente_anterior_a = None

                # Potência instantânea pelo produto V * I
                potencia_mw = tensao_v * corrente_ma
                corrente_a = corrente_ma / 1000.0

                # Integração trapezoidal do consumo em Ampère-hora (Ah)
                if tempo_anterior_s is not None and corrente_anterior_a is not None:
                    dt_s = tempo_s - tempo_anterior_s
                    if 0.0 < dt_s < 60.0:
                        consumo_ah += ((corrente_a + corrente_anterior_a) * 0.5) * (dt_s / 3600.0)

                tempo_anterior_s = tempo_s
                corrente_anterior_a = corrente_a

                qtd_amostras += 1
                soma_tensao_v += tensao_v
                soma_corrente_ma += corrente_ma
                soma_potencia_mw += potencia_mw
                status_alerta_atual = (status_str == "ALERTA")

                tempos_plot.append(tempo_s)
                tensoes_plot.append(tensao_v)
                correntes_plot.append(corrente_ma)

                if len(tempos_plot) > JANELA_PONTOS_GRAFICO:
                    tempos_plot.pop(0)
                    tensoes_plot.pop(0)
                    correntes_plot.pop(0)

                novas_leituras = True

        if novas_leituras:
            ultimo_update_arquivo = time.time()

    except Exception as e:
        print(f"[N6 Consumo AVISO] Erro na leitura do .txt: {e}")

    return novas_leituras


# ============================================================
# CONSTRUÇÃO DA INTERFACE GRÁFICA (Tkinter)
# ============================================================
janela = tk.Tk()
janela.title("TraSOM - Monitoramento de Consumo Elétrico (INA226)")
janela.geometry("1240x790")
janela.configure(bg=COLOR_BG)

# --- PAINEL LATERAL ESQUERDO ---
frame_left = tk.Frame(janela, bg=COLOR_CARD, highlightbackground=COLOR_BORDER, highlightthickness=1, width=360)
frame_left.pack(side=tk.LEFT, fill=tk.Y, padx=15, pady=15)
frame_left.pack_propagate(False)

lbl_titulo = tk.Label(frame_left, text="TraSOM IoT", font=("Segoe UI", 16, "bold"), fg=COLOR_TEXT_MAIN, bg=COLOR_CARD)
lbl_titulo.pack(anchor="w", padx=15, pady=(12, 2))

lbl_sub = tk.Label(
    frame_left, text="Telemetria de Consumo • INA226 (Passivo)",
    font=("Segoe UI", 9), fg=COLOR_TEXT_MUTED, bg=COLOR_CARD
)
lbl_sub.pack(anchor="w", padx=15, pady=(0, 8))

# Status Badge Passivo (Sem controle sobre o N3)
card_status = tk.Frame(frame_left, bg=COLOR_BG, highlightbackground=COLOR_BORDER, highlightthickness=1)
card_status.pack(fill=tk.X, padx=15, pady=4)

lbl_status_led = tk.Label(
    card_status, text="● AGUARDANDO LOG_CONSUMO (.TXT)...",
    font=("Segoe UI", 9, "bold"), fg=COLOR_TEXT_MUTED, bg=COLOR_BG, pady=6
)
lbl_status_led.pack()

# Seletor passivo de pasta N4 e arquivos .txt
frame_sessao = tk.Frame(frame_left, bg=COLOR_CARD)
frame_sessao.pack(fill=tk.X, padx=15, pady=(6, 2))

lbl_pasta_n4 = tk.Label(
    frame_sessao, text=f"N4: {dir_nivel4}",
    font=("Segoe UI", 7), fg=COLOR_TEXT_MUTED, bg=COLOR_CARD, anchor="w"
)
lbl_pasta_n4.pack(fill=tk.X)


def escolher_pasta_n4():
    global dir_nivel4, arquivo_log_atual, modo_auto_sessao
    nova_pasta = filedialog.askdirectory(initialdir=dir_nivel4, title="Selecione a pasta N4 dos arquivos .txt")
    if nova_pasta and os.path.isdir(nova_pasta):
        dir_nivel4 = os.path.abspath(nova_pasta)
        arquivo_log_atual = ""
        modo_auto_sessao = True
        var_auto.set(True)
        lbl_pasta_n4.config(text=f"N4: {dir_nivel4}")
        limpar_interface_sessao()


btn_pasta = tk.Button(
    frame_sessao, text="Selecionar Pasta N4...", font=("Segoe UI", 8, "bold"),
    bg=COLOR_BTN_BG, fg=COLOR_TEXT_MAIN, bd=0, relief=tk.FLAT, pady=4,
    cursor="hand2", command=escolher_pasta_n4
)
btn_pasta.pack(fill=tk.X, pady=(3, 5))

combo_logs = ttk.Combobox(frame_sessao, state="readonly", font=("Segoe UI", 8))
combo_logs.pack(fill=tk.X, pady=(0, 3))

var_auto = tk.BooleanVar(value=True)


def on_toggle_auto():
    global modo_auto_sessao
    modo_auto_sessao = var_auto.get()
    if modo_auto_sessao:
        logs = listar_logs_consumo_txt()
        if logs and logs[-1] != arquivo_log_atual:
            resetar_estatisticas(logs[-1])


def on_selecionar_log(event=None):
    global modo_auto_sessao
    selecionado = combo_logs.get()
    if not selecionado:
        return
    caminho_completo = os.path.join(dir_nivel4, selecionado)
    if os.path.exists(caminho_completo):
        logs = listar_logs_consumo_txt()
        modo_auto_sessao = bool(logs and caminho_completo == logs[-1])
        var_auto.set(modo_auto_sessao)
        if caminho_completo != arquivo_log_atual:
            resetar_estatisticas(caminho_completo)


combo_logs.bind("<<ComboboxSelected>>", on_selecionar_log)

chk_auto = tk.Checkbutton(
    frame_sessao, text="Abrir sempre o .txt mais recente",
    variable=var_auto, command=on_toggle_auto,
    font=("Segoe UI", 8), fg=COLOR_TEXT_MAIN, bg=COLOR_CARD,
    selectcolor=COLOR_BG, activebackground=COLOR_CARD, activeforeground=COLOR_TEXT_MAIN
)
chk_auto.pack(anchor="w")

lbl_arq_ativo = tk.Label(
    frame_left, text="Log ativo (.txt): nenhum encontrado",
    font=("Segoe UI", 8), fg=COLOR_TEXT_MUTED, bg=COLOR_CARD
)
lbl_arq_ativo.pack(anchor="w", padx=15, pady=(2, 6))

# Card 1: Tensão (Atual e Média)
card_tensao = tk.Frame(frame_left, bg=COLOR_BG, highlightbackground=COLOR_BORDER, highlightthickness=1)
card_tensao.pack(fill=tk.X, padx=15, pady=4)
tk.Label(card_tensao, text="Tensão de Barramento (Vbus)", font=("Segoe UI", 8), fg=COLOR_TEXT_MUTED, bg=COLOR_BG).pack(anchor="w", padx=10, pady=(5, 0))
lbl_v_atual = tk.Label(card_tensao, text="-- V", font=("Segoe UI", 18, "bold"), fg=COLOR_ACCENT, bg=COLOR_BG)
lbl_v_atual.pack(anchor="w", padx=10)
lbl_v_media = tk.Label(card_tensao, text="Média da sessão: -- V", font=("Segoe UI", 8), fg=COLOR_TEXT_MUTED, bg=COLOR_BG)
lbl_v_media.pack(anchor="w", padx=10, pady=(0, 5))

# Card 2: Corrente (Atual e Média)
card_corrente = tk.Frame(frame_left, bg=COLOR_BG, highlightbackground=COLOR_BORDER, highlightthickness=1)
card_corrente.pack(fill=tk.X, padx=15, pady=4)
tk.Label(card_corrente, text="Corrente Consumida (I)", font=("Segoe UI", 8), fg=COLOR_TEXT_MUTED, bg=COLOR_BG).pack(anchor="w", padx=10, pady=(5, 0))
lbl_i_atual = tk.Label(card_corrente, text="-- mA", font=("Segoe UI", 18, "bold"), fg=COLOR_CURRENT, bg=COLOR_BG)
lbl_i_atual.pack(anchor="w", padx=10)
lbl_i_media = tk.Label(card_corrente, text="Média da sessão: -- mA", font=("Segoe UI", 8), fg=COLOR_TEXT_MUTED, bg=COLOR_BG)
lbl_i_media.pack(anchor="w", padx=10, pady=(0, 5))

# Card 3: Potência Total pelo Produto (P = V * I)
card_potencia = tk.Frame(frame_left, bg=COLOR_BG, highlightbackground=COLOR_BORDER, highlightthickness=1)
card_potencia.pack(fill=tk.X, padx=15, pady=4)
tk.Label(card_potencia, text="Potência Total pelo Produto (P = V × I)", font=("Segoe UI", 8), fg=COLOR_TEXT_MUTED, bg=COLOR_BG).pack(anchor="w", padx=10, pady=(5, 0))
lbl_p_atual = tk.Label(card_potencia, text="-- mW", font=("Segoe UI", 17, "bold"), fg=COLOR_POWER, bg=COLOR_BG)
lbl_p_atual.pack(anchor="w", padx=10)
lbl_p_media = tk.Label(card_potencia, text="Média: -- mW | Atual: -- W", font=("Segoe UI", 8), fg=COLOR_TEXT_MUTED, bg=COLOR_BG)
lbl_p_media.pack(anchor="w", padx=10, pady=(0, 5))

# Card 4: Consumo Acumulado em Ah
card_ah = tk.Frame(frame_left, bg=COLOR_BG, highlightbackground=COLOR_BORDER, highlightthickness=1)
card_ah.pack(fill=tk.X, padx=15, pady=4)
tk.Label(card_ah, text="Consumo Acumulado (Ah)", font=("Segoe UI", 8), fg=COLOR_TEXT_MUTED, bg=COLOR_BG).pack(anchor="w", padx=10, pady=(5, 0))
lbl_consumo_ah = tk.Label(card_ah, text="0.000000 Ah", font=("Segoe UI", 16, "bold"), fg=COLOR_TEXT_MAIN, bg=COLOR_BG)
lbl_consumo_ah.pack(anchor="w", padx=10)
lbl_consumo_mah = tk.Label(card_ah, text="0.000 mAh | Amostras: 0", font=("Segoe UI", 8), fg=COLOR_TEXT_MUTED, bg=COLOR_BG)
lbl_consumo_mah.pack(anchor="w", padx=10, pady=(0, 5))

# --- ÁREA GRÁFICA MATPLOTLIB (CURVAS DE TENSÃO E CORRENTE EM TEMPO REAL) ---
frame_right = tk.Frame(janela, bg=COLOR_CARD, highlightbackground=COLOR_BORDER, highlightthickness=1)
frame_right.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True, padx=(0, 15), pady=15)

fig = Figure(figsize=(7.5, 5.5), dpi=100, facecolor=COLOR_CARD)
ax_v = fig.add_subplot(211, facecolor=COLOR_CARD)
ax_i = fig.add_subplot(212, facecolor=COLOR_CARD, sharex=ax_v)

linha_v, = ax_v.plot([], [], color=COLOR_ACCENT, linewidth=2.0, marker='o', markersize=3, label="Tensão (V)")
linha_i, = ax_i.plot([], [], color=COLOR_CURRENT, linewidth=2.0, marker='o', markersize=3, label="Corrente (mA)")

ax_v.set_title("CURVAS DE TENSÃO E CORRENTE EM TEMPO REAL (INA226)", fontsize=11, fontweight='bold', color=COLOR_TEXT_MAIN, pad=12)
ax_v.set_ylabel("Tensão (V)", fontsize=9, color=COLOR_ACCENT, fontweight='bold')
ax_v.set_ylim(0, 6.0)
ax_v.tick_params(colors=COLOR_TEXT_MUTED, labelsize=8)
ax_v.grid(True, linestyle='--', alpha=0.18, color=COLOR_TEXT_MUTED)
for spine in ax_v.spines.values():
    spine.set_color(COLOR_BORDER)

ax_i.set_xlabel("Tempo da Sessão (s)", fontsize=9, color=COLOR_TEXT_MUTED)
ax_i.set_ylabel("Corrente (mA)", fontsize=9, color=COLOR_CURRENT, fontweight='bold')
ax_i.set_ylim(0, 500.0)
ax_i.tick_params(colors=COLOR_TEXT_MUTED, labelsize=8)
ax_i.grid(True, linestyle='--', alpha=0.18, color=COLOR_TEXT_MUTED)
for spine in ax_i.spines.values():
    spine.set_color(COLOR_BORDER)

fig.tight_layout(pad=2.0)

canvas = FigureCanvasTkAgg(fig, master=frame_right)
canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True, padx=10, pady=10)


def atualizar_combo_logs(arquivos_txt: list[str]):
    nomes = [os.path.basename(p) for p in reversed(arquivos_txt)]
    if list(combo_logs["values"]) != nomes:
        combo_logs["values"] = nomes
    if arquivo_log_atual:
        nome_atual = os.path.basename(arquivo_log_atual)
        if combo_logs.get() != nome_atual and nome_atual in nomes:
            combo_logs.set(nome_atual)


# ============================================================
# LOOP DE ATUALIZAÇÃO PASSIVA E RENDERIZAÇÃO DOS GRÁFICOS
# ============================================================
def atualizar_monitor_job():
    novos_dados = processar_novas_linhas()

    if arquivo_log_atual:
        lbl_arq_ativo.config(text=f"Log ativo (.txt): {os.path.basename(arquivo_log_atual)}")

        # Verifica se N3 está criando LOG_pacote_*.txt mais novo sem criar Log_Consumo_*.txt
        ultimo_pacote = obter_ultimo_log_pacote_txt()
        aviso_n3_desatualizado = False
        if ultimo_pacote:
            ts_pacote = chave_ordenacao_txt(ultimo_pacote)
            ts_consumo = chave_ordenacao_txt(arquivo_log_atual)
            if (ts_pacote[0] > ts_consumo[0] + 3.0) or (ts_pacote[1] > ts_consumo[1] + 3.0):
                aviso_n3_desatualizado = True

        if aviso_n3_desatualizado:
            lbl_status_led.config(text="● N3 SEM LOG_CONSUMO (USE O NOVO N3.PY)", fg=COLOR_ALERT)
        elif qtd_amostras == 0:
            lbl_status_led.config(text="● NOVA SESSÃO .TXT (AGUARDANDO DADOS)", fg=COLOR_ACCENT)
        elif time.time() - ultimo_update_arquivo <= 2.5:
            lbl_status_led.config(text="● RECEBENDO DADOS .TXT (PASSIVO)", fg=COLOR_SUCCESS)
        else:
            lbl_status_led.config(text="● SESSÃO .TXT CONCLUÍDA / PAUSA", fg=COLOR_POWER)

    if novos_dados and qtd_amostras > 0:
        v_atual = tensoes_plot[-1]
        i_atual = correntes_plot[-1]
        p_atual_mw = v_atual * i_atual
        p_atual_w = p_atual_mw / 1000.0

        v_media = soma_tensao_v / qtd_amostras
        i_media = soma_corrente_ma / qtd_amostras
        p_media_mw = soma_potencia_mw / qtd_amostras

        lbl_v_atual.config(text=f"{v_atual:.3f} V")
        lbl_v_media.config(text=f"Média da sessão: {v_media:.3f} V")

        cor_i = COLOR_ALERT if status_alerta_atual else COLOR_CURRENT
        lbl_i_atual.config(text=f"{i_atual:.2f} mA", fg=cor_i)
        lbl_i_media.config(text=f"Média da sessão: {i_media:.2f} mA")

        lbl_p_atual.config(text=f"{p_atual_mw:.2f} mW")
        lbl_p_media.config(text=f"Média: {p_media_mw:.2f} mW | Atual: {p_atual_w:.4f} W")

        lbl_consumo_ah.config(text=f"{consumo_ah:.6f} Ah")
        lbl_consumo_mah.config(text=f"{consumo_ah * 1000.0:.3f} mAh | Amostras: {qtd_amostras}")

        linha_v.set_data(tempos_plot, tensoes_plot)
        linha_i.set_data(tempos_plot, correntes_plot)
        linha_i.set_color(cor_i)

        if len(tempos_plot) >= 2:
            x_min, x_max = tempos_plot[0], tempos_plot[-1]
            if x_max > x_min:
                ax_v.set_xlim(x_min, x_max)
        elif len(tempos_plot) == 1:
            ax_v.set_xlim(max(0.0, tempos_plot[0] - 0.5), tempos_plot[0] + 0.5)

        v_min, v_max = min(tensoes_plot), max(tensoes_plot)
        margem_v = max(0.15, (v_max - v_min) * 0.15)
        ax_v.set_ylim(max(0.0, v_min - margem_v), v_max + margem_v)

        i_min, i_max = min(correntes_plot), max(correntes_plot)
        margem_i = max(10.0, (i_max - i_min) * 0.15)
        ax_i.set_ylim(min(0.0, i_min - margem_i), i_max + margem_i)

        canvas.draw_idle()

    janela.after(150, atualizar_monitor_job)


def ao_fechar():
    janela.destroy()


janela.after(150, atualizar_monitor_job)
janela.protocol("WM_DELETE_WINDOW", ao_fechar)
janela.mainloop()