# Via neural: Google Lyria 3 via OpenRouter (e alternativas locais)

A via neural gera áudio estéreo de 48 kHz diretamente de texto ou de uma imagem de *concept art*, sem passar
por partitura. Na skill, o cliente é `OpenRouterClient.generate_music()` em
`scripts/music_agent/openrouter.py`; o comando é `neural` e o trecho neural do `theme`. Este documento
descreve o protocolo real, o comportamento verificado do provedor, timeouts/retries, custos e as alternativas
locais open-source.

## Modelos e preços

| Slug | O que gera | Preço | Uso na skill |
| :---- | :---- | :---- | :---- |
| `google/lyria-3-pro-preview` | faixa completa (até ~3 min) | **US$ 0,08 por faixa** (fixo) | `neural --model lyria-pro`; tema principal, créditos |
| `google/lyria-3-clip-preview` | clipe de 30 s | **US$ 0,04 por clipe** (fixo) | `neural --model lyria-clip`; prévias, vinhetas, loops recortados |

Ambos declaram no catálogo contexto de 1.048.576 tokens e modalidades `text+image → text+audio`, provedor
único (Google AI Studio) e suporte a `response_format`, `seed`, `temperature`, `top_p` e `max_tokens`.
O `seed` não é enviado pelo cliente atual — a geração não é bit-a-bit reproduzível.

Papéis do catálogo: `neural` (Pro → Clip) e `neural_clip` (Clip → Pro), com apelidos `lyria`, `lyria-pro` e
`lyria-clip` aceitos por `models --role`.

## Protocolo real: chat completions com streaming

A geração usa o **mesmo endpoint** de chat, não um endpoint dedicado:

```http
POST https://openrouter.ai/api/v1/chat/completions
Authorization: Bearer sk-or-v1-...
Content-Type: application/json
HTTP-Referer: <app_url>
X-OpenRouter-Title: <app_title>
X-OpenRouter-Categories: creative,music

{
  "model": "google/lyria-3-pro-preview",
  "messages": [{"role": "user", "content": "<prompt>"}],
  "modalities": ["text", "audio"],
  "audio": {"format": "mp3"},
  "stream": true
}
```

Pontos que não podem ser esquecidos:

- `modalities: ["text", "audio"]` é **obrigatório** para o modelo devolver áudio.
- `stream: true` é obrigatório na prática: o áudio chega em pedaços.
- `audio.format` é uma sugestão. O padrão da skill é `"mp3"`; nada garante que o provedor respeite um formato
  alternativo (ver “Comportamento real verificado”).
- O `content` pode ser string (texto) ou lista `[{type: text}, {type: image_url, ...}]` (texto + imagem).

### Leitura do stream SSE

O cliente lê linha a linha (`resp` em modo stream), aceita linhas `data: ...`, ignora linhas em branco e para
em `data: [DONE]`. Para cada chunk:

```python
chunk = json.loads(data_str)
delta = (chunk.get("choices") or [{}])[0].get("delta") or {}
audio = delta.get("audio") or {}
if audio.get("data"):
    audio_chunks.append(audio["data"])          # base64, concatenar na ordem
if delta.get("content"):
    text_chunks.append(delta["content"])
if audio.get("transcript"):
    text_chunks.append(audio["transcript"])
if chunk.get("usage"):
    usage = chunk["usage"]
```

O áudio é **a concatenação das strings base64** (na ordem em que chegaram), decodificada **uma única vez** no
final:

```python
raw_audio = base64.b64decode("".join(audio_chunks))
```

Decodificar cada chunk separadamente corrompe o arquivo. Se `audio_chunks` estiver vazio, o cliente levanta
`AudioGenerationError("resposta de áudio vazia do provedor")` — e repete, porque Lyria está em preview.

## Comportamento real verificado

Mesmo pedindo `audio.format = "pcm16"`, o provedor pode devolver **MP3 com tag ID3**. Foi exatamente isso
que a sondagem do workspace registrou: `_probe/lyria_pcm16.bin` (requisitado como PCM16) e
`_probe/lyria_mp3.bin` começam ambos com os bytes `49 44 33` (`ID3`), e não com `RIFF`. Conclusão prática:
**nunca confie no formato pedido — detecte pelos magic bytes**.

`openrouter.detect_audio_format()` faz a detecção:

| Início do arquivo | Formato detectado | Ação do cliente |
| :---- | :---- | :---- |
| `RIFF....WAVE` | `wav` | grava `<stem>.wav` como recebido |
| `OggS` | `ogg` | grava `<stem>.ogg` |
| `fLaC` | `flac` | grava `<stem>.flac` |
| `ID3` ou `0xFF Ex` (frame MPEG) | `mp3` | grava `<stem>.mp3` |
| qualquer outro | `pcm16` | empacota WAV: 48 kHz, 2 canais, 16-bit (`write_pcm16_wav`) |

O retorno de `generate_music()` inclui `path`, `format`, `bytes`, `model`, `transcript`, `usage`,
`cost_usd`, `latency_seconds` e `attempts`. Quando o modelo devolve texto/transcript (e não
`<instrumental>`), ele é salvo em `<stem>.txt`.

## Concept art: imagem como entrada

Se `--image <caminho>` for passado, a imagem é lida, codificada em base64 e enviada como data URI:

```json
{"type": "image_url",
 "image_url": {"url": "data:image/png;base64,<...>"}}
```

O cliente normaliza o MIME para `image/jpeg` quando a extensão é `.jpg`/`.jpeg` e usa a extensão nos demais
casos. Formatos suportados na prática: PNG, JPEG e WebP — o catálogo declara `image` como modalidade de
entrada. Imagens grandes aumentam o payload; prefira PNG/JPEG de até ~2 MB. `image` + prompt estruturado é o
caminho do “Tema Principal a partir de Concept Art” (ver [prompts-de-jogo.md](prompts-de-jogo.md)).

## Timeouts, retries e instabilidade de preview

O Lyria 3 Pro roda em provedor único (Google AI Studio), com latência ponta-a-ponta mediana de **35,73 s** e
*uptime* de preview oscilante — **39,84%** registrado no painel do provedor em dezembro de 2026. Por isso:

- `generate_music()` usa `timeout = 300 s` por tentativa (bem acima dos 120 s mínimos recomendados).
- `max_retries` padrão **3**, com espera `min(20 s, 2,5 × tentativa)` entre tentativas.
- Erros de rede, 429/5xx e falha de áudio são retryable; 401/402/403/404/413 não são (falha imediata).
- A mensagem final sugere repetir mais tarde **ou usar a via simbólica** — que não depende de preview.
- `--max-retries` do comando `neural` controla o número de tentativas.
- `selftest --live-neural` é o teste específico da via neural: gera um clipe de 30 s em
  `google/lyria-3-clip-preview` e detecta loop no resultado (≈ US$ 0,04 por execução).

Erros comuns: stream fecha sem `audio` (preview instável), `base64` inválido, provedor devolve só texto
(instrumental não gerado) e 404 quando o slug de preview muda de nome. O último caso raramente é retryable —
confira `models --role neural`.

## Prompt para Lyria: o que funciona

O prompt neural é em **inglês** e descreve gênero, BPM, modo tonal, instrumentação, textura e estrutura de
seções com compassos. O guia usa este exemplo (tema SNES):

```text
16-bit SNES JRPG overworld adventure theme at 128 BPM in D Mixolydian.
Warm sampled orchestral strings, crisp brass melody, harp arpeggios, melodic fretless bass,
and classic 90s soft hardware echo reverb. Instrumental only, no vocals, loopable energy.
```

Regras:

1. Diga o estilo de console **e a era** (“16-bit SNES JRPG”, “NES chiptune”), não só “retro”.
2. Fixe BPM e modo (“in D Mixolydian”, “in E Minor”).
3. Liste instrumentos concretos, do mais importante ao menos.
4. Descreva a textura do hardware (“soft hardware echo”, “crisp lo-fi DAC drum kit”, “gated snare”).
5. Peça “Instrumental only, no vocals” e “loopable energy” quando for trilha.
6. Para concept art, diga que a composição é inspirada na arte anexada e descreva a estrutura em compassos.
7. Evite nomes de compositores vivos, franquias e artistas — reduz risco autoral e imitação.

## SynthID e transparência

Guias da API reportam que o áudio do Lyria 3 carrega a marca d'água **SynthID** do Google. Isso importa para
a política de transparência de lojas e para o EU AI Act (ver [direitos-autorais.md](direitos-autorais.md)):
o áudio neural é identificável como sintético por ferramentas compatíveis. Trate a via neural como “conteúdo
pré-gerado por IA” na divulgação da Steam, salvo edição humana substancial que mude a natureza da obra.

## Alternativas neurais locais (GPU própria)

| Modelo | Licença | Hardware | Uso indicado | Cuidado |
| :---- | :---- | :---- | :---- | :---- |
| **ACE-Step v1.5** | MIT (código e pesos) | GPU doméstica com < 4 GB VRAM | rascunhos, faixas de 10 s a 10 min, *repainting* e extração de stems | artefato metálico recorrente reportado pela IT-Jim; use pós-processamento ou apenas protótipo |
| **ACE-Step v1-3.5B** | Apache 2.0 | ~8 GB VRAM via diffusers | versão maior, mais qualidade | mais lenta |
| **Stable Audio Open** | Stability AI Community License | GPU média | SFX, percussões, loops de até 47 s | uso comercial gratuito para estúdios com receita anual < US$ 1 milhão |
| **Stable Audio 3.0** (pesos abertos, 2026) | idem | GPU média/grande | faixas mais longas | checar termos da licença comunitária |

O ACE-Step desacopla um LLM planejador de um Diffusion Transformer destilado em 4–8 passos, e é a alternativa
de custo zero por faixa. A skill **não integra** o ACE-Step no pipeline: `neural` (e o trecho neural do
`theme`) exige rede e, com `--offline`, falha com erro de uso (exit 2) sugerindo a via simbólica. O ACE-Step é
o caminho para quem quiser rodar a geração musical localmente, fora da skill, e depois trazer o áudio para a
crítica/masterização.

## Comando `neural`

```bash
# Clipe de 30 s para prévia
python scripts/music.py neural \
  --prompt "8-bit NES boss battle theme at 156 BPM in F# Phrygian dominant, urgent arpeggios, heroic lead" \
  --model lyria-clip --out output/preview --max-retries 3

# Faixa completa a partir de concept art
python scripts/music.py neural \
  --prompt "Compose a 2-minute instrumental main theme inspired by the attached concept art..." \
  --model lyria-pro --image assets/concept-art/vale.png --out output/main-theme

# Com JSON para scripts (custo, formato detectado, tentativas)
python scripts/music.py neural --prompt "..." --model lyria-clip --json
```

| Flag | Efeito |
| :---- | :---- |
| `--prompt` | texto do pedido (obrigatório) |
| `--model` com `lyria-pro` ou `lyria-clip` | escolhe o slug via papel `neural`/`neural_clip` |
| `--image` | caminho da concept art (opcional) |
| `--out` | *stem* de saída; a extensão final é decidida pelos magic bytes |
| `--max-retries` | tentativas em caso de falha de áudio/rede |

Saída típica de `--json`: `{"path": "output/main-theme.mp3", "format": "mp3", "bytes": 746302, "model":
"google/lyria-3-clip-preview", "usage": {...}, "cost_usd": 0.04, "latency_seconds": 41.2}`. A extensão do
arquivo segue o formato **detectado** (`.mp3`, `.wav`, `.ogg` ou `.flac`), não o formato pedido em
`audio.format` — é o comportamento verificado descrito acima.

## Limitações que o pipeline contorna

| Limitação | Contorno na skill |
| :---- | :---- |
| sem grade de compassos | `loop --detect` (autocorrelação + similaridade espectral) ou PyMusicLooper |
| formato real diferente do pedido | detecção por magic bytes + empacotamento PCM16 |
| sem stems | extração local (ACE-Step) ou via simbólica para stems; neural é estéreo mixado |
| pouca editabilidade | tratar como camada de referência/rascunho; refazer o tema na via simbólica quando precisar de controle |
| preview instável | retries, timeout alto, `selftest --live-neural`, fallback para simbólico |
| marca d'água SynthID | divulgação de conteúdo pré-gerado por IA |

## Fontes

- Lyria 3 Pro Preview — API Pricing & Providers — <https://openrouter.ai/google/lyria-3-pro-preview>
- Lyria 3 Pro Preview — Gemini API — <https://aistudio.google.com/docs/models/lyria-3-pro-preview>
- Modelos de geração de áudio — <https://openrouter.ai/pt-BR/collections/audio-models>
- OpenRouter Audio — <https://openrouter.ai/docs/guides/overview/multimodal/audio>
- Google Lyria 3 Pro — guia de desenvolvedor — <https://aimusicapi.ai/en/blog/google-lyria-3-pro>
- What Is Google Lyria 3 Pro? — <https://www.mindstudio.ai/blog/what-is-google-lyria-3-pro-ai-music-generator>
- ACE-Step 1.5 (arXiv) — <https://arxiv.org/html/2602.00744v1>
- ACE-Step v1-3.5B — Hugging Face — <https://huggingface.co/ACE-Music/ACE-Step-v1-3.5B>
- Best Open-Source AI Music Generators 2026 (IT-JIM) —
  <https://www.it-jim.com/blog/best-open-source-ai-music-generator/>
- Best Open-Source AI Music Models (2026) — <https://boppy.me/blog/best-open-source-ai-music-models>
- Deploy Open-Source AI Music Generation on GPU Cloud —
  <https://www.spheron.network/blog/deploy-open-source-ai-music-generation-gpu-cloud-2026/>
