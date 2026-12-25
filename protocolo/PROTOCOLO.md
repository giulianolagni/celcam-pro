# Protocolo CelCam Pro v1

Contrato único entre o app Android (servidor) e o app Desktop (cliente). Versão do protocolo: **1**.

O **celular é o servidor** e a **fonte única de verdade** do estado. O PC conecta, recebe estado e vídeo, e envia comandos. O PC nunca altera seu estado local de forma otimista: ele só reflete o que chega em `estado_sync`.

| Canal | Porta TCP | Conteúdo |
|---|---|---|
| Vídeo | `5544` | H.264 ou HEVC (H.265) Annex-B emoldurado (binário), sentido celular -> PC |
| Controle | `5545` | NDJSON bidirecional |
| Áudio | `5546` | PCM 16-bit LE, 48 kHz, mono, emoldurado (binário), sentido celular -> PC. **Opcional** |

- Todos os sockets usam `TCP_NODELAY` (nos dois lados).
- Descoberta Wi-Fi: mDNS/NSD, tipo de serviço `_celcam._tcp.`, porta anunciada `5545` (controle), com atributo TXT `video=5544` e `proto=1`.
- USB: o PC executa `adb forward tcp:5544 tcp:5544`, `adb forward tcp:5545 tcp:5545` e (se usar áudio) `adb forward tcp:5546 tcp:5546` e conecta em `127.0.0.1`.
- Ordem de conexão do cliente: conectar o controle (5545) e depois o vídeo (5544) e, opcionalmente, o áudio (5546). Um cliente por canal; uma nova conexão de vídeo, controle ou áudio substitui a anterior.
- Toda a comunicação binária e textual é UTF-8 / big-endian (rede), **exceto as amostras PCM do payload de áudio, que são little-endian** (formato nativo do Android/PCM_16BIT).
- O áudio é **opcional e nunca afeta o vídeo**: sem permissão de microfone, com o áudio desativado ou com a porta 5546 indisponível, vídeo e controle seguem normais.

---

## 1. Canal de vídeo (porta 5544)

Fluxo contínuo de frames. Cada frame é:

```
Offset  Tam  Tipo            Campo
0       4    uint32 BE       tamanho_payload (bytes do payload, sem contar o cabeçalho)
4       1    uint8           tipo
5       8    int64 BE        timestamp_us
13      2    uint16 BE       rotacao_graus
15      N    bytes           payload (N = tamanho_payload)
```

Cabeçalho = **15 bytes** fixos. Tamanho total do frame = `15 + tamanho_payload`.

### Campos
- `tamanho_payload`: 0 < N <= 16 777 216 (16 MiB). Valor fora disso = erro de protocolo (fechar conexão).
- `tipo`:
  - `0` = configuração (NAL units com start codes): em H.264 `SPS/PPS` (`00 00 00 01 [SPS] 00 00 00 01 [PPS]`); em HEVC `VPS/SPS/PPS` (`00 00 00 01 [VPS] 00 00 00 01 [SPS] 00 00 00 01 [PPS]`)
  - `1` = IDR (quadro-chave)
  - `2` = P-FRAME (quadro não-chave)
- `timestamp_us`: microssegundos, relógio monotônico do celular (`presentationTimeUs` do `MediaCodec`). Base arbitrária, apenas crescente. Frames tipo 0 repetem o timestamp do IDR seguinte (ou 0 se enviado isoladamente).
- `rotacao_graus`: rotação **horária**, em graus, que o PC deve aplicar ao frame decodificado para exibi-lo em pé. Valores válidos: `0`, `90`, `180`, `270`. Mudanças de orientação do aparelho atualizam apenas esse metadado (o stream não é recodificado).
- `payload`: bitstream **Annex-B** (start codes `00 00 00 01`), H.264 (perfil Baseline ou Main) ou HEVC/H.265 (perfil Main), conforme `estado_sync.video.codec`, sempre sem B-frames. Um payload tipo 1 ou 2 contém exatamente um access unit. O cabeçalho de 15 bytes é o mesmo nos dois codecs; o cliente pode identificar o codec pelas NAL units do frame tipo `0`, já que as portas 5544 e 5545 não são sincronizadas entre si.

### Regras
1. Ao conectar um novo cliente de vídeo, o servidor envia imediatamente um frame tipo `0` (configuração do codec em cache) e pede um IDR ao encoder; o primeiro frame de imagem enviado a esse cliente deve ser tipo `1`. Frames P anteriores ao primeiro IDR não são enviados.
2. A configuração (`SPS/PPS` ou `VPS/SPS/PPS`) também é reenviada (tipo `0`) antes de cada IDR após reconfiguração do encoder (mudança de resolução, FPS, bitrate ou codec).
3. O cliente deve acumular bytes e fazer o parse de forma robusta a fragmentação TCP (um frame pode chegar em vários `recv`, e vários frames em um `recv`).
4. Se o cliente for lento, o servidor descarta frames P pendentes e envia um novo IDR em vez de acumular latência.
5. Não há mensagens do cliente para o servidor neste canal.

### Exemplo (hexadecimal)
Frame IDR de 3 bytes de payload, timestamp 1 000 000 us, rotação 90:

```
00 00 00 03                      tamanho_payload = 3
01                               tipo = IDR
00 00 00 00 00 0F 42 40          timestamp_us = 1000000
00 5A                            rotacao_graus = 90
65 88 84                         payload
```

---

## 1.1 Canal de áudio (porta 5546)

Fluxo contínuo de pacotes de áudio, celular -> PC, capturado do microfone do celular (`AudioRecord`, fonte `VOICE_COMMUNICATION`). Formato fixo do PCM: **16-bit signed, little-endian, 48 000 Hz, 1 canal (mono)**. Cada pacote carrega **20 ms** de áudio = 960 amostras = **1920 bytes** de payload.

Cada pacote é:

```
Offset  Tam  Tipo            Campo
0       4    bytes           magic = 43 43 41 55 ("CCAU", ASCII)
4       8    int64 BE        timestamp_us
12      4    uint32 BE       tamanho_payload (bytes de PCM, sem contar o cabeçalho)
16      N    bytes           payload (PCM s16le; N = tamanho_payload)
```

Cabeçalho = **16 bytes** fixos. Tamanho total do pacote = `16 + tamanho_payload` (pacote padrão: 16 + 1920 = **1936 bytes**).

### Campos
- `magic`: sempre `0x43 0x43 0x41 0x55`. Outro valor = erro de protocolo (fechar a conexão de áudio).
- `timestamp_us`: microssegundos do **início** das amostras do pacote, relógio monotônico do celular (base arbitrária, apenas crescente). Os timestamps de pacotes consecutivos diferem de `tamanho_payload / 2 / 48000` s (20 000 us nos pacotes padrão).
- `tamanho_payload`: `0 < N <= 65 536` e **par** (amostras de 2 bytes). Fora disso = erro de protocolo. O servidor atual sempre envia `1920`; o cliente deve aceitar qualquer `N` válido.

### Regras
1. O áudio só flui com `estado_sync.audio.ativo = true`. Com `ativo = false` o servidor não envia pacotes (a conexão pode ficar aberta e ociosa).
2. Com `audio.mudo = true` (e `ativo = true`) o servidor continua enviando pacotes de **silêncio** (PCM zerado, mesma cadência de 20 ms) e libera o microfone, para o cliente manter o relógio de reprodução.
3. Quando o cliente é lento, o servidor descarta os pacotes **mais antigos** da fila (limite ~0,5 s) em vez de acumular latência.
4. O cliente deve acumular bytes e fazer o parse de forma robusta a fragmentação TCP.
5. Não há mensagens do cliente para o servidor neste canal.

### Exemplo (hexadecimal)
Pacote com 4 bytes de PCM (2 amostras), timestamp 1 000 000 us:

```
43 43 41 55                      magic = "CCAU"
00 00 00 00 00 0F 42 40          timestamp_us = 1000000
00 00 00 04                      tamanho_payload = 4
00 00 FF 7F                      PCM s16le: amostras 0 e 32767
```

---

## 2. Canal de controle (porta 5545)

- Codificação: **NDJSON**. Cada mensagem é um objeto JSON em **uma única linha** UTF-8 terminada em `\n`. O JSON não pode conter `\n` literal (use serialização compacta). `\r\n` deve ser tolerado na leitura.
- Todo objeto tem o campo obrigatório `"tipo"` (string) que identifica a mensagem.
- Linhas vazias são ignoradas. Linhas inválidas ou com `tipo` desconhecido são ignoradas pelo receptor e (opcionalmente) respondidas com `erro`; nunca fecham a conexão.
- Campos desconhecidos devem ser ignorados (compatibilidade futura).
- Comandos com campos opcionais são **parciais**: só os campos presentes são alterados.
- O servidor processa comandos em ordem e, **após aplicar qualquer alteração** (vinda do PC, do toque no celular ou de mudança de bateria/temperatura), emite um novo `estado_sync` completo. Não há ACK por comando; o `estado_sync` é a confirmação.
- Esquema formal: `protocolo/comandos.schema.json` (JSON Schema 2020-12).

### 2.0 Autenticação por PIN (v1.6.0)

O celular exibe um **PIN de 6 dígitos** (e um QR Code). Conexões que **não** são de loopback exigem o handshake abaixo.

**Mensagens**
```json
{"tipo":"autenticar","pin":"042917"}
{"tipo":"autenticacao_ok"}
{"tipo":"erro","codigo":"pin_invalido","mensagem":"PIN inválido","comando":"autenticar"}
{"tipo":"erro","codigo":"autenticacao_obrigatoria","mensagem":"envie autenticar antes de qualquer comando"}
```
- `pin`: **string** de exatamente 6 dígitos ASCII `0-9` (`^[0-9]{6}$`); zeros à esquerda são preservados (nunca enviar número JSON). Qualquer outro formato (número, tamanho diferente, ausente) é tratado como `pin_invalido`.
- `erro` usa o formato da seção 2.1; os códigos novos são `pin_invalido` e `autenticacao_obrigatoria`. Esses erros **não** são seguidos de `estado_sync` (a conexão é fechada).

**Ordem do handshake (controle 5545)**
1. O cliente conecta em 5545 e **envia `autenticar` como primeira mensagem**. O servidor não envia nada antes disso (nem `estado_sync`).
2. PIN correto: o servidor responde `autenticacao_ok` e, em seguida, o `estado_sync` inicial (`seq` = 1) — só então comandos são aceitos.
3. A **primeira mensagem** decide: se não for `autenticar`, o servidor responde `erro` `autenticacao_obrigatoria` (com `comando` = `tipo` recebido) e **fecha a conexão**. PIN errado/malformado: `erro` `pin_invalido` e **fecha a conexão** (sem nova tentativa na mesma conexão; o cliente deve parar de reconectar com o mesmo PIN).
4. **Timeout de 5 s** sem nenhuma mensagem válida: `erro` `autenticacao_obrigatoria` e fecha a conexão.
5. Depois de autenticada, uma nova `autenticar` na mesma sessão é inofensiva e responde `autenticacao_ok`.

**Liberação de 5544 e 5546**: vídeo e áudio **não têm handshake próprio**. Uma conexão em 5544/5546 só é aceita se o **IP de origem** for o da sessão de controle autenticada em 5545; caso contrário o servidor a fecha imediatamente, sem enviar dados. A liberação vale **enquanto essa sessão de controle estiver aberta** e termina quando ela fecha ou é substituída (conexões de vídeo/áudio já abertas seguem o ciclo normal). O cliente deve autenticar em 5545 **antes** de abrir 5544/5546 (a ordem de conexão já existente).

**Isenções e compatibilidade**
- **Loopback** (`127.0.0.1`, incluindo `adb forward`) é isento: sem handshake, comportamento idêntico ao protocolo sem PIN. Se um cliente enviar `autenticar` mesmo assim, recebe `autenticacao_ok`.
- **Sessão autenticada nunca é derrubada por cliente não autenticado**: a regra "nova conexão substitui a anterior" só vale depois de autenticar. Intrusos são recusados (`erro` + fechamento) sem afetar a sessão ativa; um cliente com PIN correto substitui a sessão anterior.
- **Clientes antigos** (sem `autenticar`) continuam funcionando em loopback; via Wi-Fi recebem `autenticacao_obrigatoria` e são desconectados. **Servidor antigo** ignora `autenticar` (tipo desconhecido) e envia `estado_sync` sem `autenticacao_ok`: o cliente pode tratar o `estado_sync` como sucesso implícito.
- O `estado_sync` e o `seq` não mudam; `autenticacao_ok` não conta no `seq`.

**QR Code / URI de pareamento**: `celcam://conectar?ip=<IP>&porta=5545&pin=<PIN>` (ex.: `celcam://conectar?ip=192.168.0.23&porta=5545&pin=042917`). `porta` é a do controle; vídeo e áudio usam 5544 e 5546 no mesmo IP. `pin` mantém os 6 dígitos como texto.

**Simulador** (`scripts/simulador_celular.py --pin 042917`): exige o handshake nas três portas **inclusive em loopback** (exceção só do simulador, para exercitar o fluxo em testes). Sem `--pin` não há autenticação.

### 2.1 Mensagens do celular para o PC

#### `estado_sync` (estado completo)
Enviado (a) imediatamente após a conexão do controle, (b) a cada alteração de qualquer campo e (c) no máximo a cada 5 s para telemetria (bateria/temperatura). `seq` é um contador inteiro crescente por conexão, iniciado em 1.

Campos:

| Campo | Tipo | Descrição |
|---|---|---|
| `tipo` | `"estado_sync"` | |
| `versao_protocolo` | int | `1` |
| `seq` | int >= 1 | contador crescente |
| `cameras` | array de `Camera` | todas as câmeras/lentes disponíveis (ver abaixo) |
| `camera_ativa` | string | `id` de uma das `cameras` |
| `flash` | objeto | `{ligado: bool, nivel: int, maximo: int}`. `nivel` em `1..maximo`; `maximo` = 1 se o aparelho só liga/desliga; `maximo` = 0 e `ligado` = false se a câmera ativa não tem flash |
| `ring_light` | objeto | `{ligado: bool, brilho: int 10..100, espessura: int 1..100, temperatura: "quente"\|"neutra"\|"fria", kelvin: int}`. Quente = 3200, neutra = 5000, fria = 6500 (`kelvin` é derivado) |
| `espelho` | objeto | `{horizontal: bool, vertical: bool}` — aplicado pelo PC na imagem exibida/enviada à webcam virtual e pelo celular no preview local; o stream de vídeo **não** é espelhado |
| `grid` | string | `"desligado"` \| `"tercos"` \| `"mira_tercos"` (somente visual) |
| `video` | objeto | `{largura: int, altura: int, fps: int, bitrate_kbps: int, codec?: "h264"\|"hevc", codecs_suportados?: [..]}` — valores efetivos do encoder (sem aplicar rotação; ex.: 1920x1080 mesmo com celular em retrato). `codec` é o codec em uso no canal de vídeo (ausente = `"h264"`, servidor antigo); `codecs_suportados` é uma lista não vazia do que o aparelho codifica e sempre inclui `"h264"` (ausente = `["h264"]`). Os dois são **opcionais na leitura**; o servidor atual **sempre** emite |
| `orientacao` | objeto | `{modo: "automatico"\|"paisagem"\|"retrato", enquadramento: "fit"\|"fill", rotacao_graus: 0\|90\|180\|270}` — `rotacao_graus` é o valor corrente enviado nos frames |
| `dim` | objeto | `{ligado: bool, timer_s: 0\|30\|60}` — `0` = sem timer (desligado) |
| `foco` | objeto | `{modo: "continuo"\|"travado"\|"ponto"\|"manual", distancia_dioptrias?: number, max_dioptrias?: number, suportado_manual?: bool}` — `"ponto"` = foco em ponto escolhido (AF/AE regiões); `"travado"` = AF/AE lock; `"manual"` = `CONTROL_AF_MODE_OFF` + `LENS_FOCUS_DISTANCE`. `distancia_dioptrias` (>= 0, `0.0` = infinito) é a última distância manual; `max_dioptrias` (>= 0, `0.0` = foco fixo) é o limite da lente (foco mais próximo). Só `modo` é obrigatório: os demais são **opcionais na leitura** (ausente = sem foco manual); o servidor atual **sempre** emite. Ao trocar/inverter câmera, `modo` volta a `"continuo"` e `distancia_dioptrias` a `0.0` |
| `processamento` | objeto | `{estabilizacao: "desligada"\|"ois"\|"eis", estabilizacao_modos: [..], reducao_ruido: "desligada"\|"rapida"\|"alta", reducao_ruido_modos: [..], hdr: bool, hdr_suportado: bool}` — processamento de imagem da câmera ativa. `"ois"` = estabilização óptica, `"eis"` = eletrônica; `*_modos` lista o que a câmera suporta. Ao trocar/inverter câmera: `estabilizacao` = `"desligada"`, `reducao_ruido` = `"rapida"` (ou `"desligada"` se não houver) e `hdr` = `false`. **Opcional na leitura** (ausente = sem suporte); o servidor atual **sempre** emite |
| `exposicao` | objeto | `{ev: int, min_ev: int, max_ev: int, passo: number}` — compensação de exposição (`CONTROL_AE_EXPOSURE_COMPENSATION`). `ev` é o índice de compensação em **passos** (inteiro), com `min_ev <= ev <= max_ev`; `passo` é o tamanho de cada passo em EV (`CONTROL_AE_COMPENSATION_STEP`, ex.: `0.3333`, `0.5`, `1.0`), então o valor em EV é `ev * passo` (ex.: `ev=3`, `passo=0.3333` = `+1.0 EV`). `min_ev == max_ev` (tipicamente `0`, `0`, `0.0`) significa que a câmera ativa **não suporta** compensação. Reseta para `ev = 0` ao trocar de câmera e é mantido em `foco_auto`. **Opcional na leitura** (clientes devem tolerar a ausência, versões antigas do servidor); o servidor atual **sempre** emite |
| `zoom` | objeto | `{atual: number, min: number, max: number}` — zoom contínuo da câmera ativa (`CONTROL_ZOOM_RATIO` na API 30+, `SCALER_CROP_REGION` na API 26–29), em razão (`1.0` = sem zoom digital adicional sobre a lente). **Opcional na leitura**: ausente/malformado = `1.0..1.0` (sem suporte); `min == max` significa que a câmera ativa **não suporta** zoom contínuo. Reseta para `1.0` ao trocar/inverter câmera (o zoom nativo da lente fica em `Camera.zoom`) |
| `balanco_branco` | objeto | `{modo: "auto"\|"travado"\|"manual", kelvin: int, min_kelvin: int, max_kelvin: int, suportado_manual: bool}` — balanço de branco da câmera ativa. `"travado"` = AWB lock (`CONTROL_AWB_LOCK`), disponível em qualquer câmera; `"manual"` = `CONTROL_AWB_MODE_OFF` + `COLOR_CORRECTION_MODE_TRANSFORM_MATRIX` com ganhos derivados de `kelvin` (temperatura de cor da luz da cena; faixa padrão `2500..10000`, referência de ajuste e não medida colorimétrica). `kelvin` é o último valor manual escolhido (só tem efeito em `"manual"`). `suportado_manual = false` (sem `MANUAL_POST_PROCESSING`) vem com `kelvin = min_kelvin = max_kelvin = 0`. Reseta para `"auto"` ao trocar/inverter câmera (o `kelvin` é lembrado). **Opcional na leitura**: ausente = sem suporte; o servidor atual **sempre** emite |
| `exposicao_manual` | objeto | `{ae_travado: bool, modo: "auto"\|"manual", iso: int, min_iso: int, max_iso: int, obturador_ns: int, min_obturador_ns: int, max_obturador_ns: int, suportado_manual: bool}` — exposição manual da câmera ativa (independente de `exposicao`, a compensação de EV, que só atua no AE automático). `ae_travado` = AE lock (`CONTROL_AE_LOCK`), disponível em qualquer câmera e só válido com `modo = "auto"`. `modo = "manual"` = `CONTROL_AE_MODE_OFF` + `SENSOR_SENSITIVITY` (`iso`) + `SENSOR_EXPOSURE_TIME` (`obturador_ns`, em nanossegundos; ex.: `1/60 s` = `16666667`). `max_obturador_ns` é limitado à duração do quadro do FPS efetivo (`1e9 / video.fps`) para não derrubar o FPS e é reajustado quando o FPS muda. `iso`/`obturador_ns` são os últimos valores manuais (só têm efeito em `"manual"`). `suportado_manual = false` (sem `MANUAL_SENSOR`) vem com ISO e obturador zerados. Reseta para `modo = "auto"` e `ae_travado = false` ao trocar/inverter câmera (`iso` e `obturador_ns` são lembrados, ajustados à faixa). **Opcional na leitura**: ausente = sem suporte; o servidor atual **sempre** emite |
| `audio` | objeto | `{ativo: bool, mudo: bool, taxa_hz: int, canais: int}` — captura do microfone do celular enviada pelo canal de áudio (porta 5546, seção 1.1). `ativo` = captura e envio ligados; `mudo` = envia silêncio (microfone liberado); `taxa_hz` = `48000` e `canais` = `1` (formato fixo do PCM). Padrão: `ativo = false`, `mudo = false`. Só vai a `ativo = true` com a permissão `RECORD_AUDIO` concedida no celular. **Opcional na leitura**: ausente = servidor sem suporte a áudio |
| `dispositivo` | objeto | `{bateria_pct: int 0..100, carregando: bool, temperatura_c: number, conexao: "usb"\|"wifi"\|"desconhecida", alerta_termico?: "normal"\|"quente"\|"critico", protecao_termica?: bool}`. `alerta_termico` avisa superaquecimento do celular (histerese no servidor: `quente` >= 42 °C, `critico` >= 45 °C, volta a `normal` só abaixo de 40 °C). Com `protecao_termica` ligada (padrão `true`), o servidor reduz o FPS (15, ou o menor suportado) e a resolução em um degrau enquanto o alerta for `critico` e restaura o vídeo original ao voltar a `normal`. Os dois campos são **opcionais na leitura** (servidor antigo) |

Objeto `Camera`:

| Campo | Tipo | Descrição |
|---|---|---|
| `id` | string | identificador estável usado em `trocar_camera` (ex.: `"tras_ultra_wide"`) |
| `rotulo` | string | texto para a UI (ex.: `"Traseira Ultra-Wide 0.6x"`) |
| `posicao` | `"traseira"` \| `"frontal"` | |
| `tipo_lente` | `"ultra_wide"` \| `"principal"` \| `"tele"` \| `"aberta"` \| `"fechada"` \| `"outra"` | `aberta`/`fechada` só para frontais |
| `zoom` | number | razão de zoom (`CONTROL_ZOOM_RATIO`) aplicada ao selecionar o perfil |
| `tem_flash` | bool | |
| `nivel_maximo_flash` | int | 0 se não tem flash |
| `resolucoes` | array de `{largura, altura}` | suportadas para encoder (480p/720p/1080p/4K filtradas) |
| `fps` | array de int | subconjunto de `[24, 30, 60]` suportado |

Exemplo (Galaxy S24, câmera principal ativa; quebrado em linhas aqui só para leitura — na rede é **uma linha**):

```json
{"tipo":"estado_sync","versao_protocolo":1,"seq":1,
 "cameras":[
  {"id":"tras_ultra_wide","rotulo":"Traseira Ultra-Wide 0.6x","posicao":"traseira","tipo_lente":"ultra_wide","zoom":0.6,"tem_flash":true,"nivel_maximo_flash":5,"resolucoes":[{"largura":640,"altura":480},{"largura":1280,"altura":720},{"largura":1920,"altura":1080},{"largura":3840,"altura":2160}],"fps":[24,30,60]},
  {"id":"tras_principal","rotulo":"Traseira Principal 1x","posicao":"traseira","tipo_lente":"principal","zoom":1.0,"tem_flash":true,"nivel_maximo_flash":5,"resolucoes":[{"largura":640,"altura":480},{"largura":1280,"altura":720},{"largura":1920,"altura":1080},{"largura":3840,"altura":2160}],"fps":[24,30,60]},
  {"id":"tras_tele","rotulo":"Traseira Telefoto 3x","posicao":"traseira","tipo_lente":"tele","zoom":3.0,"tem_flash":true,"nivel_maximo_flash":5,"resolucoes":[{"largura":640,"altura":480},{"largura":1280,"altura":720},{"largura":1920,"altura":1080}],"fps":[24,30,60]},
  {"id":"frontal_aberta","rotulo":"Frontal Aberta (Wide)","posicao":"frontal","tipo_lente":"aberta","zoom":1.0,"tem_flash":false,"nivel_maximo_flash":0,"resolucoes":[{"largura":1280,"altura":720},{"largura":1920,"altura":1080}],"fps":[24,30]},
  {"id":"frontal_fechada","rotulo":"Frontal Fechada (Padrão)","posicao":"frontal","tipo_lente":"fechada","zoom":1.25,"tem_flash":false,"nivel_maximo_flash":0,"resolucoes":[{"largura":1280,"altura":720},{"largura":1920,"altura":1080}],"fps":[24,30]}
 ],
 "camera_ativa":"tras_principal",
 "flash":{"ligado":false,"nivel":1,"maximo":5},
 "ring_light":{"ligado":false,"brilho":80,"espessura":40,"temperatura":"neutra","kelvin":5000},
 "espelho":{"horizontal":false,"vertical":false},
 "grid":"desligado",
 "video":{"largura":1920,"altura":1080,"fps":30,"bitrate_kbps":5000,"codec":"h264","codecs_suportados":["h264","hevc"]},
 "orientacao":{"modo":"automatico","enquadramento":"fit","rotacao_graus":0},
 "dim":{"ligado":false,"timer_s":0},
 "foco":{"modo":"continuo","distancia_dioptrias":0.0,"max_dioptrias":10.0,"suportado_manual":true},
 "processamento":{"estabilizacao":"desligada","estabilizacao_modos":["desligada","ois","eis"],"reducao_ruido":"rapida","reducao_ruido_modos":["desligada","rapida","alta"],"hdr":false,"hdr_suportado":true},
 "exposicao":{"ev":0,"min_ev":-12,"max_ev":12,"passo":0.3333},
 "zoom":{"atual":1.0,"min":1.0,"max":8.0},
 "balanco_branco":{"modo":"auto","kelvin":5000,"min_kelvin":2500,"max_kelvin":10000,"suportado_manual":true},
 "exposicao_manual":{"ae_travado":false,"modo":"auto","iso":400,"min_iso":50,"max_iso":3200,"obturador_ns":16666667,"min_obturador_ns":62500,"max_obturador_ns":33333333,"suportado_manual":true},
 "audio":{"ativo":false,"mudo":false,"taxa_hz":48000,"canais":1},
 "dispositivo":{"bateria_pct":87,"carregando":true,"temperatura_c":33.5,"conexao":"usb"}}
```

#### `evento_foco`
Emitido quando um foco por ponto é aplicado (por toque no celular **ou** por `foco_ponto` do PC), para que o PC desenhe o anel de confirmação.

```json
{"tipo":"evento_foco","x":0.62,"y":0.40,"origem":"celular","resultado":"focado"}
```
- `x`, `y`: normalizados 0.0..1.0 no mesmo referencial de `foco_ponto` (ver 2.2).
- `origem`: `"pc"` \| `"celular"`.
- `resultado`: `"iniciado"` \| `"focado"` \| `"falhou"`.

#### `erro`
```json
{"tipo":"erro","codigo":"camera_indisponivel","mensagem":"Falha ao abrir a câmera tras_tele","comando":"trocar_camera"}
```
- `codigo`: string curta (`comando_invalido`, `valor_fora_da_faixa`, `camera_indisponivel`, `nao_suportado`, `interno`, `pin_invalido`, `autenticacao_obrigatoria`).
- `comando` (opcional): `tipo` do comando que originou o erro.
Após um erro, o servidor também emite `estado_sync` refletindo o estado real.

#### `pong`
Resposta a `ping`: `{"tipo":"pong","t":1700000000123}` (`t` ecoa o valor recebido).

### 2.2 Comandos do PC para o celular

Referencial de coordenadas de `foco_ponto` e `evento_foco`: imagem **como o usuário a vê**, ou seja, após aplicar `rotacao_graus` e o espelhamento de `estado_sync`, **antes** do ajuste Fit/Fill/letterbox do PC. Origem `(0,0)` no canto superior esquerdo, `(1,1)` no inferior direito. O PC deve descontar letterbox/pillarbox (e o recorte do Fill) antes de enviar. O celular (`MapeadorFoco`) converte para o sensor considerando espelhamento, rotação, `SENSOR_ORIENTATION` e `SCALER_CROP_REGION`.

| Comando | Campos | Efeito |
|---|---|---|
| `trocar_camera` | `camera_id` (string, obrigatório) | Seleciona a câmera/lente pelo `id` de `cameras` |
| `inverter_camera` | — | Alterna traseira <-> frontal (volta à última lente usada em cada lado; padrão: `tras_principal` / `frontal_fechada`) |
| `config_flash` | `ligado` (bool), `nivel` (int 1..maximo) — ambos opcionais | Liga/desliga torch e ajusta `FLASH_STRENGTH_LEVEL` (API 35+; abaixo disso apenas liga/desliga) |
| `config_ring_light` | `ligado` (bool), `brilho` (10..100), `espessura` (1..100), `temperatura` (`"quente"`\|`"neutra"`\|`"fria"`) — opcionais | Ligar desliga o Dim Screen automaticamente |
| `config_video` | `largura`, `altura` (int, par suportado em `resolucoes`), `fps` (24\|30\|60), `bitrate_kbps` (2000\|5000\|10000\|18000\|30000\|45000), `codec` (`"h264"`\|`"hevc"`) — opcionais | Reconfigura o encoder; `largura` e `altura` devem vir juntas. `codec` deve estar em `video.codecs_suportados`. 30000 e 45000 kbps atendem 4K60 |
| `config_orientacao` | `modo` (`"automatico"`\|`"paisagem"`\|`"retrato"`), `enquadramento` (`"fit"`\|`"fill"`) — opcionais | |
| `alternar_espelho` | `eixo` (`"horizontal"`\|`"vertical"`, obrigatório) | Inverte o estado do eixo |
| `alternar_grid` | `modo` (`"desligado"`\|`"tercos"`\|`"mira_tercos"`, opcional) | Com `modo`: define; sem `modo`: cicla desligado -> tercos -> mira_tercos -> desligado |
| `config_dim` | `ligado` (bool), `timer_s` (0\|30\|60) — opcionais | Ligar Dim Screen desliga o Ring Light |
| `foco_ponto` | `x`, `y` (number 0.0..1.0, obrigatórios) | Foco/exposição no ponto; `foco.modo` vira `"ponto"` |
| `foco_auto` | — | Volta a AF contínuo (`CONTROL_AF_MODE_CONTINUOUS_VIDEO`), destravando AF/AE |
| `foco_travar` | `travar` (bool, opcional, padrão `true`) | Trava/destrava AF e AE no estado atual; `foco.modo` vira `"travado"` / `"continuo"` |
| `config_processamento` | `estabilizacao` (`"desligada"`\|`"ois"`\|`"eis"`), `reducao_ruido` (`"desligada"`\|`"rapida"`\|`"alta"`), `hdr` (bool) — todos opcionais | Comando parcial. Só vale o que estiver em `processamento.estabilizacao_modos` / `reducao_ruido_modos`; `hdr: true` exige `hdr_suportado`. O HDR atua com exposição e balanço de branco automáticos |
| `config_foco_manual` | `distancia_dioptrias` (number, obrigatório) | Foco manual na distância dada, na faixa `0.0..foco.max_dioptrias` (`0.0` = infinito); `foco.modo` vira `"manual"`. `foco_auto` volta ao AF contínuo |
| `config_bitrate` | `bitrate_kbps` (int, obrigatório, 500..50000) | Ajuste fino de bitrate para o ABR do PC: aplicado **ao vivo** no encoder (`PARAMETER_KEY_VIDEO_BITRATE`), sem reiniciar o encoder nem a sessão; `video.bitrate_kbps` do `estado_sync` reflete o valor (que pode não ser um dos 6 degraus de `config_video`). Fora da faixa: `valor_fora_da_faixa` |
| `config_exposicao` | `ev` (int, obrigatório) | Define a compensação de exposição em **passos** (`CONTROL_AE_EXPOSURE_COMPENSATION`), na faixa `exposicao.min_ev..exposicao.max_ev` do `estado_sync`. `0` = sem compensação (reset). Aplica-se também aos requests de foco por ponto e AF/AE travado (com AE travado o efeito visível só ocorre ao destravar) |
| `config_zoom` | `zoom` (number, obrigatório) | Define o zoom contínuo (razão), na faixa `zoom.min..zoom.max` do `estado_sync`. `1.0` = reset. Aplicado como `CONTROL_ZOOM_RATIO` (API 30+) ou `SCALER_CROP_REGION` centralizado (API 26–29); o foco por ponto continua coerente com o recorte |
| `config_balanco_branco` | `modo` (`"auto"`\|`"travado"`\|`"manual"`, obrigatório), `kelvin` (int, opcional) | Define o balanço de branco. `"travado"` congela o AWB atual (AWB lock); `"manual"` usa `kelvin` na faixa `balanco_branco.min_kelvin..max_kelvin`. `kelvin` pode vir com qualquer `modo` (é lembrado) |
| `config_exposicao_manual` | `ae_travado` (bool), `modo` (`"auto"`\|`"manual"`), `iso` (int), `obturador_ns` (int, nanossegundos) — todos opcionais | Comando parcial. `modo: "manual"` solta o AE lock; `ae_travado: true` só vale com o modo resultante `"auto"`. `iso` e `obturador_ns` são guardados e só têm efeito em `"manual"`; as faixas vêm de `exposicao_manual.min_iso..max_iso` e `min_obturador_ns..max_obturador_ns` |
| `config_protecao_termica` | `ativa` (bool, obrigatório) | Liga/desliga a proteção térmica automática (`dispositivo.protecao_termica`); `dispositivo.alerta_termico` continua sendo informado com a proteção desligada |
| `config_audio` | `ativo` (bool), `mudo` (bool) — ambos opcionais | Comando parcial. `ativo` liga/desliga a captura do microfone e o envio pelo canal de áudio (5546); `mudo` envia silêncio e libera o microfone, sem derrubar o canal. `mudo` é lembrado com `ativo = false`. Ligar o áudio exige a permissão `RECORD_AUDIO` já concedida no celular (o PC não consegue pedi-la): sem ela o servidor mantém `ativo = false` e responde `erro` `nao_suportado` |
| `ping` | `t` (int, opcional) | Resposta: `pong` |

Exemplos (cada um em uma linha, terminado por `\n`):

```json
{"tipo":"trocar_camera","camera_id":"tras_ultra_wide"}
{"tipo":"inverter_camera"}
{"tipo":"config_flash","ligado":true,"nivel":3}
{"tipo":"config_ring_light","ligado":true,"brilho":90,"espessura":50,"temperatura":"quente"}
{"tipo":"config_video","largura":1280,"altura":720,"fps":60,"bitrate_kbps":10000}
{"tipo":"config_video","largura":3840,"altura":2160,"fps":60,"bitrate_kbps":45000,"codec":"hevc"}
{"tipo":"config_orientacao","modo":"paisagem","enquadramento":"fill"}
{"tipo":"alternar_espelho","eixo":"horizontal"}
{"tipo":"alternar_grid","modo":"mira_tercos"}
{"tipo":"alternar_grid"}
{"tipo":"config_dim","ligado":true,"timer_s":30}
{"tipo":"foco_ponto","x":0.5,"y":0.35}
{"tipo":"foco_auto"}
{"tipo":"foco_travar","travar":true}
{"tipo":"config_processamento","estabilizacao":"eis","hdr":true}
{"tipo":"config_processamento","reducao_ruido":"alta"}
{"tipo":"config_foco_manual","distancia_dioptrias":4.0}
{"tipo":"config_bitrate","bitrate_kbps":3500}
{"tipo":"config_exposicao","ev":3}
{"tipo":"config_zoom","zoom":2.5}
{"tipo":"config_balanco_branco","modo":"manual","kelvin":4500}
{"tipo":"config_balanco_branco","modo":"travado"}
{"tipo":"config_exposicao_manual","modo":"manual","iso":400,"obturador_ns":16666667}
{"tipo":"config_exposicao_manual","ae_travado":true}
{"tipo":"config_protecao_termica","ativa":false}
{"tipo":"config_audio","ativo":true}
{"tipo":"config_audio","mudo":true}
{"tipo":"ping","t":1700000000123}
```

### 2.3 Validação e erros
- Valores fora da faixa: o servidor ignora o campo inválido, emite `erro` com `valor_fora_da_faixa` e um `estado_sync`.
- `trocar_camera` com `camera_id` inexistente: `erro` `camera_indisponivel`.
- `config_flash` em câmera sem flash: `erro` `nao_suportado`.
- `config_video` com `codec`: valor que não é string (inclusive `null`): `erro` `comando_invalido`; codec desconhecido: `erro` `valor_fora_da_faixa`; `"hevc"` ausente de `video.codecs_suportados`: `erro` `nao_suportado`. Nos três casos o codec atual é mantido e os demais campos válidos são aplicados. Se o encoder HEVC ou o modo 4K60 falhar no hardware, o servidor faz fallback automático (para H.264 e/ou para uma resolução/FPS suportados) e emite o `estado_sync` com os valores efetivos. Em todos os casos o servidor também emite `estado_sync`.
- `config_exposicao` em câmera sem compensação de exposição (`min_ev == max_ev`): `erro` `nao_suportado` (checado antes da faixa). `ev` fora de `min_ev..max_ev`: `erro` `valor_fora_da_faixa` (o `ev` atual é mantido). `ev` ausente ou não inteiro (ex.: `1.5`, texto): `erro` `comando_invalido`. Em todos os casos o servidor também emite `estado_sync`.
- `config_zoom` em câmera sem zoom contínuo (`zoom.min == zoom.max`): `erro` `nao_suportado` (checado antes da faixa). `zoom` fora de `min..max`: `erro` `valor_fora_da_faixa` (o zoom atual é mantido). `zoom` ausente, não numérico ou não finito: `erro` `comando_invalido`. Em todos os casos o servidor também emite `estado_sync`.
- `config_balanco_branco`: o campo obrigatório `modo` ausente é `erro` `comando_invalido` e com valor desconhecido (ou não string) é `erro` `valor_fora_da_faixa`; nos dois casos o comando é descartado. Em seguida, `modo: "manual"` ou qualquer `kelvin` em câmera sem balanço manual (`suportado_manual = false`): `erro` `nao_suportado` (checado antes da faixa; o `"travado"` e o `"auto"` sem `kelvin` valem em qualquer câmera). `kelvin` fora de `min_kelvin..max_kelvin`: `erro` `valor_fora_da_faixa` (o `kelvin` atual é mantido, o `modo` é aplicado). `kelvin` que não é inteiro (ex.: `4500.5`, texto): `erro` `comando_invalido` (o campo é descartado, o `modo` é aplicado). Em todos os casos o servidor também emite `estado_sync`.
- `config_exposicao_manual`: `modo: "manual"`, `iso` ou `obturador_ns` em câmera sem exposição manual (`suportado_manual = false`): `erro` `nao_suportado` e **nada** é aplicado (checado antes da faixa; `ae_travado` isolado vale em qualquer câmera). `iso`/`obturador_ns` fora das faixas de `exposicao_manual`: `erro` `valor_fora_da_faixa` (o valor atual é mantido; os demais campos do comando são aplicados). `ae_travado: true` com o modo resultante `"manual"`: `erro` `comando_invalido` (o lock não é aplicado). Campo de tipo errado (ex.: `iso: 1.5`, `obturador_ns: "rapido"`, `ae_travado: "sim"`): `erro` `comando_invalido` (o campo é descartado, os demais são aplicados); `modo` desconhecido: `erro` `valor_fora_da_faixa`. Em todos os casos o servidor também emite `estado_sync`.
- `config_audio`: campo de tipo errado (ex.: `ativo: "sim"`, `mudo: 1`): `erro` `comando_invalido` (o campo é descartado, o outro é aplicado). `ativo: true` sem a permissão `RECORD_AUDIO` no celular, ou quando o sistema recusa abrir o microfone: `erro` `nao_suportado` e `audio.ativo` volta/permanece `false`; a captura nunca derruba vídeo nem controle. Servidor sem suporte a áudio (sem o bloco `audio` no `estado_sync`): `erro` `nao_suportado`. Em todos os casos o servidor também emite `estado_sync`.
- `config_processamento`: cada campo é avaliado de forma independente (o inválido mantém o valor anterior, os válidos são aplicados). `estabilizacao`/`reducao_ruido` fora do enum: `erro` `valor_fora_da_faixa`; modo válido fora da lista suportada, ou `hdr: true` com `hdr_suportado = false`: `erro` `nao_suportado`; `hdr` não booleano: `erro` `comando_invalido`. Com várias falhas é emitido um único `erro`, na precedência `nao_suportado` > `valor_fora_da_faixa` > `comando_invalido`. Em todos os casos o servidor também emite `estado_sync`.
- `config_foco_manual`: `distancia_dioptrias` ausente, não numérico ou não finito: `erro` `comando_invalido`; câmera sem foco manual (`suportado_manual = false`): `erro` `nao_suportado` (checado antes da faixa); fora de `0.0..max_dioptrias`: `erro` `valor_fora_da_faixa` (foco atual mantido). Em todos os casos o servidor também emite `estado_sync`.
- `config_ring_light` só tem efeito visual no celular; `ligado:true` pode ser aceito com qualquer câmera, mas a UI do app o oferece com a frontal.

### 2.4 Resumo de prioridades (regras de domínio)
1. Ring Light ligado => Dim Screen desligado e brilho da tela elevado (e vice-versa: ligar Dim desliga o Ring Light). O `estado_sync` já reflete a regra.
2. O grid é puramente visual: nunca é gravado no stream de vídeo nem na webcam virtual.
3. Espelhamento nunca altera o vídeo transmitido (H.264 ou HEVC).
