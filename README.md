# TraSOM BLE - Niveis 3 a 6

Este repositorio reune o firmware do sensor TraSOM para BitDogLab V7/Raspberry Pi Pico 2 W e os modulos de borda, registro e interface do projeto MoT (Management of Things). O sistema acompanha sinais acusticos de maquinas rotativas, calcula o espectro localmente e envia estado e magnitudes por BLE.

## Arquitetura MoT

| Nivel | Papel neste projeto | Implementacao |
|---|---|---|
| 1 | No sensor: aquisicao ADC/DMA, FFT, OLED e LED de alerta | `TraSOM_BLE.c` (firmware C) |
| 2 | Comunicacao bidirecional | BLE do CYW43439, servico GATT no firmware |
| 3 | Aplicacao de borda: conexao BLE, recepcao, interpretacao e controle | `N3/N3.py` |
| 4 | Persistencia dos parametros e logs | `N4/PARAMETROS.txt`, `N4/LOG_*.txt` e temporarios |
| 5 | Abstracao/consumo dos dados registrados | `N5/N5_palma` (artefato presente; nao ha fonte Python visivel nesta copia) |
| 6 | Interface grafica, acionamento e parametrizacao do N3 | `N6/N6.py` |

O firmware anuncia `BitDogLab-BLE`. O UUID `12345678-1234-5678-1234-56789abcdef0` identifica o servico de aplicacao, nao uma caracteristica de dados. Dentro desse servico, a caracteristica Uplink (`...def1`) envia notificacoes do firmware para N3; a caracteristica Downlink (`...def2`) recebe escritas de N3 com comandos para o firmware. O quadro Uplink tem 130 bytes: estado em dois bytes (`00 00` normal ou `FF FF` alerta), seguido por 128 magnitudes de 8 bits. A fragmentacao depende do MTU ATT negociado; N3 acumula notificacoes e extrai quadros completos de 130 bytes.

## Estrutura de diretorios

```text
TraSOM_BLE.c              firmware do sensor
bitdoglab_ble.gatt        definicao do servico e caracteristicas GATT
btstack_config.h          configuracao estatica da BTstack
CMakeLists.txt            build Pico SDK e geracao do cabecalho GATT
N3/N3.py                  cliente BLE e processo de borda
N4/PARAMETROS.txt         estado da captura e duracao em segundos
N4/LOG_pacote_*.txt       bins espectrais por pacote
N4/LOG_aplicacao_*.txt    estado e pico de cada pacote
N4/dados_*.tmp            arquivos temporarios lidos pelo N6
N5/N5_palma              artefato do Nivel 5
N6/N6.py                  dashboard Tkinter/Matplotlib
RELATORIOS/               relatorios dos projetos
```

N3 e N6 calculam os caminhos de N4/N3 relativos a localizacao dos scripts; execute-os dentro do repositorio para preservar essa organizacao. N6 procura por `N3_DL_UL.py` e, se nao existir, executa o primeiro `.py` encontrado em N3. Nesta copia, esse arquivo e `N3.py`.

## Pre-requisitos

- Python 3.10 ou superior recomendado, sistema operacional com suporte BLE e adaptador Bluetooth Low Energy ativo.
- `bleak` para o cliente BLE do N3.
- `matplotlib` para o grafico embutido no N6.
- `tkinter`, normalmente incluido no Python para Windows. Em Linux pode ser necessario instalar o pacote Tk da distribuicao.
- Os demais imports (`asyncio`, `time`, `os`, `glob`, `subprocess`, `threading`, `sys`) pertencem a biblioteca padrao.

Instale as dependencias externas:

```bash
python -m pip install bleak matplotlib
```

No Windows, `py -m pip install bleak matplotlib` tambem pode ser usado. A construcao e gravacao do firmware sao etapas separadas, feitas com Pico SDK/CMake e a extensao Raspberry Pi Pico no VS Code; os scripts Python nao compilam o firmware.

## Execucao pelo dashboard (Nivel 6)

1. Grave no Pico 2 W o firmware BLE compilado para `pico2_w` e ligue a placa dentro do alcance Bluetooth do computador. O dispositivo anuncia `BitDogLab-BLE`.
2. Instale as dependencias acima e abra um terminal na raiz do repositorio.
3. Inicie a interface:

   ```bash
   python N6/N6.py
   ```

4. Informe **Tempo do Log (s)**. O valor inicial vem da segunda linha de `N4/PARAMETROS.txt` (o N6 cria o arquivo com `0` e `30` se ele nao existir). A primeira linha e o estado: `0` standby e `1` captura ativa.
5. Clique em **EXECUTAR E ATIVAR N3 (+4s)**. O N6 inicia `N3.py` como subprocesso, espera aproximadamente quatro segundos e grava estado `1` e a duracao em `PARAMETROS.txt`. Se o N3 ja estiver ativo, o botao apenas atualiza os parametros. **LIGAR / DESLIGAR N3** alterna o estado.
6. N3 procura o dispositivo pelo nome `BitDogLab-BLE`, conecta, habilita notificacoes na Uplink e escreve o comando Downlink `AA BB 01 01` para iniciar. A cada cinco quadros recebidos consulta os parametros e envia `AA BB 01 00` para parar ou o comando de continuidade. Ao atingir a duracao configurada, envia STOP, desconecta e retorna o estado a `0`.
7. O N6 consulta periodicamente o log de pacotes mais recente, mostra contador, pico e estado, e atualiza o grafico. Ao fechar a janela, grava estado `0` e encerra o subprocesso N3.

Tambem e possivel iniciar `python N3/N3.py` diretamente, sem dashboard. Defina `N4/PARAMETROS.txt` como duas linhas, por exemplo `1` e `60`, para ativar por 60 segundos; use `0` na primeira linha para standby. O codigo nao exige pareamento manual: N3 descobre e conecta ao sensor anunciado.

## Arquivos de log

- **Log Pacote** (`LOG_pacote_bt_<data>.txt`): cabecalho `Time stamp;Medida;Status;Bin_0...Bin_127`; cada registro contem 128 magnitudes reconstruidas pelo quadrado dos bytes recebidos. A frequencia central do bin `i` e `i x 40.000/256 Hz`, com espacamento de 156,25 Hz.
- **Log Aplicacao** (`LOG_aplicacao_bt_<data>.txt`): `Time stamp;Medida;Status;Pico_Freq_Hz;Pico_Amplitude`. A amplitude registrada corresponde ao quadrado do byte comprimido do pico.
- `dados_aplicacao.tmp` e temporario no formato `medida;pico;frequencia`. `dados_gerencia.tmp` e criado/limpo pelo N3, mas nao recebe registros no codigo atual, está ali para implementações futuras que sejam interessantes reduzir o acesso ao arquivo para evitar conflitos de acesso.

## Observacoes de implementacao

N3 define `TAMANHO_PACOTE = 130`, compativel com `bluetooth_uplink()` no firmware. Os bins sao transmitidos como raiz quadrada comprimida; N3 eleva cada byte ao quadrado para registrar e exibir uma magnitude aproximada. O fluxo de controle usa buffer de notificacoes e escrita GATT com resposta. O N6 suaviza a atualizacao visual por EMA; essa suavizacao afeta apenas a apresentacao.
