import os
import sys
import time
import glob
import subprocess
import threading
import tkinter as tk
from tkinter import ttk, messagebox
import matplotlib
matplotlib.use('TkAgg')
from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg

# ============================================================
# PALETA DE CORES & TEMA (DARK DASHBOARD)
# ============================================================
COLOR_BG = "#0F172A"       # Fundo principal (Dark Slate)
COLOR_CARD = "#1E293B"     # Fundo dos painéis/cards
COLOR_BORDER = "#334155"   # Bordas sutis
COLOR_TEXT_MAIN = "#F8FAFC"# Texto principal
COLOR_TEXT_MUTED = "#94A3B8"# Texto secundário
COLOR_ACCENT = "#38BDF8"   # Ciano vibrante (Normal)
COLOR_ALERT = "#F43F5E"    # Rosa/Vermelho alerta
COLOR_SUCCESS = "#22C55E"  # Verde ligado
COLOR_BTN_BG = "#0284C7"   # Azul botão
COLOR_BTN_HOVER = "#0369A1"

# ============================================================
# MAPEAMENTO DE DIRETÓRIOS (N6 -> N4 e N3)
# ============================================================
dir_nivel6 = os.path.dirname(os.path.abspath(__file__))
dir_nivel4 = os.path.abspath(os.path.join(dir_nivel6, '../N4/'))
dir_nivel3 = os.path.abspath(os.path.join(dir_nivel6, '../N3/'))

for d in [dir_nivel4, dir_nivel3]:
    if not os.path.exists(d):
        os.makedirs(d)

arquivo_parametros = os.path.join(dir_nivel4, 'PARAMETROS.txt')
if not os.path.exists(arquivo_parametros):
    with open(arquivo_parametros, 'w') as f:
        f.write("0\n30\n")

processo_n3 = None

# ============================================================
# VARIÁVEIS DE INTERPOLAÇÃO (FLUIDEZ DO HISTOGRAMA)
# ============================================================
NUM_BINS = 128
SAMPLE_RATE = 40000
N_FFT = 256
frequencias = [i * (SAMPLE_RATE / N_FFT) for i in range(NUM_BINS)]

target_mags = [0.0] * NUM_BINS     # Dados reais lidos do log
displayed_mags = [0.0] * NUM_BINS  # Dados renderizados no gráfico (suavizados)
status_alerta_atual = False
SMOOTHING_FACTOR = 0.35            # Fator de suavização EMA

# ============================================================
# FUNÇÕES DE ARQUIVO E GERENCIAMENTO DE PROCESSO
# ============================================================
def ler_parametros():
    estado, tempo = 0, 30
    if os.path.exists(arquivo_parametros):
        try:
            with open(arquivo_parametros, 'r') as f:
                lines = f.readlines()
                if len(lines) >= 1 and lines[0].strip():
                    estado = int(lines[0].strip()[0])
                if len(lines) >= 2 and lines[1].strip():
                    tempo = int(lines[1].strip())
        except Exception as e:
            print(f"[N6 ERRO] Leitura de parâmetros: {e}")
    return estado, tempo

def escrever_parametros(estado, tempo=None):
    _, tempo_atual = ler_parametros()
    if tempo is None:
        tempo = tempo_atual
    try:
        with open(arquivo_parametros, 'w') as f:
            f.write(f"{int(estado)}\n{int(tempo)}\n")
    except Exception as e:
        print(f"[N6 ERRO] Escrita de parâmetros: {e}")

def ler_ultima_linha_log(caminho_arquivo):
    """Lê eficientemente apenas a última linha do log de pacotes."""
    try:
        with open(caminho_arquivo, 'rb') as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            if size == 0:
                return None
            
            buffer = bytearray()
            pos = size - 1
            while pos >= 0:
                f.seek(pos)
                char = f.read(1)
                if char == b'\n' and len(buffer) > 0:
                    break
                buffer.extend(char)
                pos -= 1
            
            return buffer[::-1].decode('utf-8', errors='ignore').strip()
    except Exception:
        return None

def localizar_script_n3():
    # Busca prioritariamente pelo N3_DL_UL.py
    script_especifico = os.path.join(dir_nivel3, "N3_DL_UL.py")
    if os.path.exists(script_especifico):
        return script_especifico
    
    scripts_n3 = glob.glob(os.path.join(dir_nivel3, "*.py"))
    return scripts_n3[0] if scripts_n3 else None

def iniciar_e_acionar_n3():
    global processo_n3
    script_n3 = localizar_script_n3()

    if not script_n3:
        messagebox.showerror("Erro", f"Nenhum script N3 foi encontrado em:\n{dir_nivel3}")
        return

    # PREVINE EXECUÇÃO DE MÚLTIPLOS SUBPROCESSOS N3 CONCORRENTES
    if processo_n3 is not None and processo_n3.poll() is None:
        print("[N6] N3 já está em execução. Atualizando apenas PARAMETROS.txt para 1...")
        tempo_val = entry_tempo.get().strip()
        tempo = int(tempo_val) if tempo_val.isdigit() else 30
        escrever_parametros(1, tempo)
        atualizar_interface_botoes()
        return

    def thread_start():
        global processo_n3
        lbl_status_led.config(text="● INICIALIZANDO", fg="#F59E0B")
        btn_start_full.config(state=tk.DISABLED)

        try:
            processo_n3 = subprocess.Popen([sys.executable, script_n3])
            print(f"[N6] Subprocesso N3 iniciado: {script_n3}")
        except Exception as e:
            lbl_status_led.config(text="● ERRO AO INICIAR", fg=COLOR_ALERT)
            btn_start_full.config(state=tk.NORMAL)
            return

        time.sleep(4)

        tempo_val = entry_tempo.get().strip()
        tempo = int(tempo_val) if tempo_val.isdigit() else 30
        escrever_parametros(1, tempo)

        lbl_status_led.config(text="● EM EXECUÇÃO", fg=COLOR_SUCCESS)
        btn_start_full.config(state=tk.NORMAL)
        atualizar_interface_botoes()

    threading.Thread(target=thread_start, daemon=True).start()

def alternar_estado_n3():
    estado, _ = ler_parametros()
    novo_estado = 1 if estado == 0 else 0
    tempo_val = entry_tempo.get().strip()
    tempo = int(tempo_val) if tempo_val.isdigit() else 30
    escrever_parametros(novo_estado, tempo)
    atualizar_interface_botoes()

def atualizar_interface_botoes():
    estado, _ = ler_parametros()
    if estado == 1:
        btn_toggle.config(text="DESLIGAR N3", bg=COLOR_ALERT)
        lbl_status_led.config(text="● SISTEMA ATIVO", fg=COLOR_SUCCESS)
    else:
        btn_toggle.config(text="LIGAR N3", bg=COLOR_SUCCESS)
        lbl_status_led.config(text="● STANDBY / DESLIGADO", fg=COLOR_TEXT_MUTED)

# ============================================================
# CONSTRUÇÃO DA INTERFACE GRÁFICA (Tkinter)
# ============================================================
janela = tk.Tk()
janela.title("TraSOM - Painel de Controle e Espectrograma FFT")
janela.geometry("1180x720")
janela.configure(bg=COLOR_BG)

# --- PAINEL LATERAL ESQUERDO ---
frame_left = tk.Frame(janela, bg=COLOR_CARD, highlightbackground=COLOR_BORDER, highlightthickness=1, width=320)
frame_left.pack(side=tk.LEFT, fill=tk.Y, padx=15, pady=15)
frame_left.pack_propagate(False)

lbl_titulo = tk.Label(frame_left, text="TraSOM IoT", font=("Segoe UI", 16, "bold"), fg=COLOR_TEXT_MAIN, bg=COLOR_CARD)
lbl_titulo.pack(anchor="w", padx=15, pady=(15, 2))

lbl_sub = tk.Label(frame_left, text="Análise de Vibração & Ruído", font=("Segoe UI", 9), fg=COLOR_TEXT_MUTED, bg=COLOR_CARD)
lbl_sub.pack(anchor="w", padx=15, pady=(0, 15))

# Status Badge Card
card_status = tk.Frame(frame_left, bg=COLOR_BG, highlightbackground=COLOR_BORDER, highlightthickness=1)
card_status.pack(fill=tk.X, padx=15, pady=5)

lbl_status_led = tk.Label(card_status, text="● CARREGANDO...", font=("Segoe UI", 10, "bold"), fg=COLOR_TEXT_MUTED, bg=COLOR_BG, pady=8)
lbl_status_led.pack()

# Input Tempo Card
card_input = tk.Frame(frame_left, bg=COLOR_CARD)
card_input.pack(fill=tk.X, padx=15, pady=10)

tk.Label(card_input, text="Tempo do Log (s):", font=("Segoe UI", 9, "bold"), fg=COLOR_TEXT_MAIN, bg=COLOR_CARD).pack(side=tk.LEFT)
entry_tempo = tk.Entry(card_input, font=("Segoe UI", 10), bg=COLOR_BG, fg=COLOR_TEXT_MAIN, insertbackground=COLOR_TEXT_MAIN, bd=1, relief=tk.FLAT, width=8, justify="center")
entry_tempo.pack(side=tk.RIGHT)
_, t_init = ler_parametros()
entry_tempo.insert(0, str(t_init))

# Botões de Ação
btn_start_full = tk.Button(
    frame_left, text="▶ EXECUTAR E ATIVAR N3 (+4s)", font=("Segoe UI", 9, "bold"),
    bg=COLOR_BTN_BG, fg=COLOR_TEXT_MAIN, activebackground=COLOR_BTN_HOVER, activeforeground=COLOR_TEXT_MAIN,
    bd=0, relief=tk.FLAT, pady=10, cursor="hand2", command=iniciar_e_acionar_n3
)
btn_start_full.pack(fill=tk.X, padx=15, pady=(10, 5))

btn_toggle = tk.Button(
    frame_left, text="LIGAR / DESLIGAR N3", font=("Segoe UI", 9, "bold"),
    bg=COLOR_SUCCESS, fg=COLOR_TEXT_MAIN, bd=0, relief=tk.FLAT, pady=10, cursor="hand2", command=alternar_estado_n3
)
btn_toggle.pack(fill=tk.X, padx=15, pady=5)

# Metrics Cards
tk.Label(frame_left, text="MÉTRICAS EM TEMPO REAL", font=("Segoe UI", 8, "bold"), fg=COLOR_TEXT_MUTED, bg=COLOR_CARD).pack(anchor="w", padx=15, pady=(20, 5))

card_pacotes = tk.Frame(frame_left, bg=COLOR_BG, highlightbackground=COLOR_BORDER, highlightthickness=1)
card_pacotes.pack(fill=tk.X, padx=15, pady=5)
tk.Label(card_pacotes, text="Pacotes Processados", font=("Segoe UI", 8), fg=COLOR_TEXT_MUTED, bg=COLOR_BG).pack(anchor="w", padx=10, pady=(5, 0))
lbl_qtd_pacotes = tk.Label(card_pacotes, text="0", font=("Segoe UI", 22, "bold"), fg=COLOR_ACCENT, bg=COLOR_BG)
lbl_qtd_pacotes.pack(anchor="w", padx=10, pady=(0, 5))

card_pico = tk.Frame(frame_left, bg=COLOR_BG, highlightbackground=COLOR_BORDER, highlightthickness=1)
card_pico.pack(fill=tk.X, padx=15, pady=5)
tk.Label(card_pico, text="Frequência Crítica / Pico", font=("Segoe UI", 8), fg=COLOR_TEXT_MUTED, bg=COLOR_BG).pack(anchor="w", padx=10, pady=(5, 0))
lbl_info_pico = tk.Label(card_pico, text="-- Hz", font=("Segoe UI", 16, "bold"), fg=COLOR_TEXT_MAIN, bg=COLOR_BG)
lbl_info_pico.pack(anchor="w", padx=10)
lbl_info_amp = tk.Label(card_pico, text="Amp: --", font=("Segoe UI", 9), fg=COLOR_TEXT_MUTED, bg=COLOR_BG)
lbl_info_amp.pack(anchor="w", padx=10, pady=(0, 5))

# --- AREA GRÁFICA MATPLOTLIB (DARK THEME) ---
frame_right = tk.Frame(janela, bg=COLOR_CARD, highlightbackground=COLOR_BORDER, highlightthickness=1)
frame_right.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True, padx=(0, 15), pady=15)

fig = Figure(figsize=(7, 5), dpi=100, facecolor=COLOR_CARD)
ax = fig.add_subplot(111, facecolor=COLOR_CARD)

largura_barra = (SAMPLE_RATE / N_FFT) * 0.82
barras = ax.bar(frequencias, displayed_mags, width=largura_barra, color=COLOR_ACCENT, edgecolor="none", alpha=0.9)

ax.set_title("ESPECTRO DE FREQUÊNCIA DA FFT (0 - 20 kHz)", fontsize=11, fontweight='bold', color=COLOR_TEXT_MAIN, pad=15)
ax.set_xlabel("Frequência (Hz)", fontsize=9, color=COLOR_TEXT_MUTED)
ax.set_ylabel("Amplitude Reconstruída", fontsize=9, color=COLOR_TEXT_MUTED)
ax.set_xlim(-100, 20100)
ax.set_ylim(0, 65535)

ax.tick_params(colors=COLOR_TEXT_MUTED, labelsize=8)
for spine in ax.spines.values():
    spine.set_color(COLOR_BORDER)
ax.grid(True, linestyle='--', alpha=0.15, color=COLOR_TEXT_MUTED, axis='y')

canvas = FigureCanvasTkAgg(fig, master=frame_right)
canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

# ============================================================
# MOTORES DE LEITURA & ANIMAÇÃO SUAVE (35 FPS)
# ============================================================
def ler_dados_log_job():
    global target_mags, status_alerta_atual
    try:
        arquivos_log = sorted(glob.glob(os.path.join(dir_nivel4, "LOG_pacote_*.txt")), key=os.path.getmtime)
        if arquivos_log:
            ultima_linha = ler_ultima_linha_log(arquivos_log[-1])
            if ultima_linha:
                colunas = ultima_linha.split(';')
                if len(colunas) >= 131:
                    lbl_qtd_pacotes.config(text=str(colunas[1]))
                    status_alerta_atual = (colunas[2] == "ALERTA")
                    
                    target_mags = [float(v) for v in colunas[3:131]]
                    
                    peak_val = max(target_mags)
                    peak_bin = target_mags.index(peak_val)
                    peak_freq = frequencias[peak_bin]
                    
                    lbl_info_pico.config(text=f"{peak_freq:.0f} Hz", fg=COLOR_ALERT if status_alerta_atual else COLOR_TEXT_MAIN)
                    lbl_info_amp.config(text=f"Amplitude: {peak_val:.1f}")
    except Exception:
        pass

    atualizar_interface_botoes()
    janela.after(150, ler_dados_log_job)

def animacao_grafico_loop():
    global displayed_mags
    
    for i in range(NUM_BINS):
        displayed_mags[i] += (target_mags[i] - displayed_mags[i]) * SMOOTHING_FACTOR

    cor_atual = COLOR_ALERT if status_alerta_atual else COLOR_ACCENT
    for bar, h in zip(barras, displayed_mags):
        bar.set_height(h)
        bar.set_color(cor_atual)

    canvas.draw_idle()
    janela.after(28, animacao_grafico_loop)

# ============================================================
# ENCERRAMENTO SEGURO DA APLICAÇÃO
# ============================================================
def ao_fechar():
    global processo_n3
    print("\n[N6] Encerrando aplicação N6...")
    
    escrever_parametros(0)

    if processo_n3 is not None and processo_n3.poll() is None:
        try:
            print("[N6] Finalizando processo N3...")
            processo_n3.terminate()
            processo_n3.wait(timeout=2)
        except Exception:
            try:
                processo_n3.kill()
            except Exception:
                pass

    janela.destroy()

# Inicialização
atualizar_interface_botoes()
janela.after(150, ler_dados_log_job)
janela.after(28, animacao_grafico_loop)

janela.protocol("WM_DELETE_WINDOW", ao_fechar)
janela.mainloop()