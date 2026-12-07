# Crítico multimodal: ouvir o WAV renderizado

O último estágio de qualidade da via simbólica é um **crítico multimodal com entrada de áudio**: o WAV
renderizado é codificado em base64 e enviado a um modelo Gemini no OpenRouter, que escuta a faixa e devolve
uma crítica estruturada em JSON. É o único ponto do pipeline que “ouve” o resultado — os validadores
determinísticos só conhecem a partitura.

No código: `OpenRouterClient.critique_audio()` monta o payload de áudio e delega ao `chat_structured()`; a
rubric e o schema estão em `schemas.CRITIQUE_SCHEMA`; o ciclo de revisão fica no pipeline; o fallback sem API
é `audio.offline_critique()`.

## Por que um crítico que ouve

Os benchmarks mostram um divisor claro: LLMs são muito melhores analisando **símbolos** do que **áudio bruto**
(HMU-Bench: GPT-6 Astra 3,964/3,945 e Gemini 3.7 Flash 3,840/3,864 em notação, contra 1,176/1,122 e
1,159/1,028 em áudio). Isso não invalida o crítico multimodal — reposiciona o papel dele: ele não julga
teoria, julga **o resultado acústico** (equilíbrio de mixagem, gancho melódico, fluidez da emenda do loop,
estridência, clipping perceptível). O raciocínio composicional continua no Diretor/Compositor simbólicos.

## Protocolo de entrada de áudio

O payload usa o formato de áudio do OpenRouter no campo `content` (multimodal):

```json
{
  "model": "google/gemini-3.8-flash",
  "messages": [{
    "role": "user",
    "content": [
      {"type": "text", "text": "Ouça atentamente esta trilha renderizada..."},
      {"type": "input_audio",
       "input_audio": {"data": "<base64 do arquivo>", "format": "wav"}}
    ]
  }],
  "provider": {"require_parameters": true}
}
```

Detalhes implementados em `critique_audio()`:

- O arquivo é lido em binário e codificado **diretamente** em base64 (sem cabeçalho data URI).
- O `format` é decidido pela detecção de magic bytes: `wav`, `mp3`, `ogg` ou `flac`. PCM16 cru é rejeitado com
  `PayloadError` (“o crítico exige áudio empacotado”), porque o modelo precisa de container.
- `max_tokens` padrão é **900** (a crítica é curta); `timeout` de 300 s; `repair_attempts = 1`.
- Envia-se `provider.require_parameters = true` para não cair em provedor sem entrada de áudio.
- A resposta passa pela mesma escada de structured outputs do resto da skill: `json_schema` estrito →
  `json_object` → texto, com uma reparação se o JSON violar o schema.

## Schema e rubric

O contrato é `CRITIQUE_SCHEMA` (`schemas.py`), com `additionalProperties: false` e todos os campos
obrigatórios:

| Campo | Tipo | O que significa |
| :---- | :---- | :---- |
| `approved` | boolean | `true` se a trilha está pronta para uso em jogo |
| `score_1_to_10` | integer | nota geral da escuta |
| `melody_feedback` | string | gancho, fraseado, memorabilidade |
| `harmony_and_chip_feedback` | string | equilíbrio baixo/harmonia/bateria e autenticidade de chip |
| `rhythm_and_loop_feedback` | string | groove, transição para o loop, fluidez da emenda |
| `actionable_fixes` | array de string | correções objetivas e acionáveis |

A rubric pedida no prompt do crítico (do guia) tem três eixos:

1. **Melodia** — gancho memorável? A frase principal se sustenta sem letra?
2. **Equilíbrio e chip** — baixo, harmonia e bateria respeitam o estilo escolhido? O timbre parece o console
   declarado?
3. **Ritmo e loop** — a transição para o loop é fluida? O groove sobrevive à repetição?

Além da rubric, o prompt injeta o contexto do brief (`title`, `style`, `bpm`, `mode`, tônica, compassos,
progressão, `leitmotif_intervals` e `arrangement_notes`) e as **medições objetivas** do arquivo (pico, RMS,
crest, clipping, centro espectral, `seam_click`, duração), para que o crítico compare o resultado com a
**intenção** e com os números, não com um padrão genérico. O schema é estrito para que o pipeline use o
resultado sem parsing frágil.

## Prompt de crítica

```text
Ouça atentamente esta trilha renderizada para o tema '{title}' (estilo={style}, {bpm} BPM, modo={mode}).
Avalie: (1) se a melodia tem gancho memorável, (2) se o equilíbrio entre baixo/harmonia/bateria
respeita o estilo escolhido, (3) se a transição para o loop é fluida.
Responda EXCLUSIVAMENTE com um JSON válido contendo as chaves:
approved (bool), score_1_to_10 (int), melody_feedback (str),
harmony_and_chip_feedback (str), rhythm_and_loop_feedback (str), actionable_fixes (list[str]).
```

Duas variações úteis no pipeline:

- **Crítico de aprovação final** (`critic_pro`): mesma rubric, modelo de maior percepção, usado só quando a
  versão já passou pelo ciclo.
- **Crítico de regressão**: envia o WAV antigo e o novo e pede para apontar se a revisão piorou algum eixo
  (feito com duas chamadas separadas para manter o schema).

## Custo medido e escolha de modelo

Medição do pipeline com o crítico padrão `google/gemini-3.8-flash`:

| Entrada | Duração | Custo medido |
| :---- | :-: | :-: |
| WAV (mono 44,1 kHz, PCM16) | 2 s | ≈ **US$ 0,0024** |
| MP3 do mesmo trecho | 2 s | ≈ **US$ 0,0029** |
| Trecho de 45 s comprimido em MP3 96 kbps mono 22,05 kHz | 45 s | fração de centavo (ver `make_critic_excerpt`) |

O MP3 de trecho às vezes custa **mais** que o WAV curto porque o provedor cobra por tokens de áudio emitidos
pela transcodificação interna — não porque o arquivo seja maior. A regra é: **enviar o menor áudio que
permita julgar**. O pipeline envia **sempre** um trecho de até 45 s (`<slug>_critic.mp3`), nunca a faixa
inteira; nos estilos com wrap-around, esse trecho cobre a intro e o começo da passagem de loop.

| Modelo | Entrada | Saída | Áudio (entrada) | Cache de áudio | Perfil |
| :---- | :-: | :-: | :-: | :-: | :---- |
| `google/gemini-3.8-flash` | US$ 0,75/M | US$ 3,75/M | US$ 0,75/M | US$ 0,075/M | padrão: barato, rápido, bom equilíbrio |
| `google/gemini-4-neon` | US$ 3,00/M | US$ 15,00/M | US$ 3,00/M | US$ 0,15/M | alternativa com multimodal forte e 0,00% de erro de structured output |
| `google/gemini-3.1-pro-preview` | US$ 2,00/M | US$ 12,00/M | US$ 2,00/M | US$ 0,20/M | máxima percepção musical (MusICA-MetaBench); mais lento/caro |

Como a crítica acontece a cada revisão, o custo do crítico multiplica por `--max-revisions`. O padrão da skill
é usar o 3.8 Flash no ciclo e reservar o 3.1 Pro para a aprovação final. Um teto de `--max-cost`/`--budget-usd`
protege contra loops longos.

## Limite de payload (413)

O base64 aumenta o tamanho do arquivo em ~33%. WAVs longos estouram o limite do provedor e retornam HTTP 413,
que a skill classifica como `PayloadError` (exit 6) com a dica “o crítico usa um trecho MP3 comprimido”. O
contorno é `audio.make_critic_excerpt()`:

```bash
# trecho de até 45 s, mono, 22,05 kHz, 96 kbps -> payload pequeno
ffmpeg -y -i tema.wav -t 45 -ac 1 -ar 22050 -b:a 96k trecho.mp3
```

`make_critic_excerpt(wav_path, out_mp3, max_seconds=45.0, bitrate="96k", sample_rate=22050)` executa esses
parâmetros via FFmpeg e devolve o próprio WAV se o FFmpeg não estiver disponível. No pipeline real, a
`critique()` chama `make_critic_excerpt()` **sempre** (arquivo `<stem>_critic.mp3` ao lado do WAV) antes de
enviar; o 413 continua tratado como `PayloadError`, mas com o trecho de 45 s ele fica improvável. Se o
crítico multimodal falhar por rede/schema, o pipeline cai para `offline_critique()` e acrescenta um
`actionable_fixes` avisando que o crédito foi perdido.

## Ciclo de revisão

```text
  ┌────────────┐   brief    ┌────────────┐  blueprint  ┌─────────┐   wav   ┌────────────┐
  │  Diretor   │──────────▶│ Compositor │───────────▶│ Renderer │───────▶│ Crítico    │
  └────────────┘            └────────────┘             └─────────┘         └─────┬──────┘
                                   ▲                                           │
                                   │              feedback JSON (fixes)        │
                                   └───────────────────────────────────────────┘
                          aprovado OU score ≥ 8 → masterização e export
```

No pipeline padrão (`pipeline.theme`): até `--max-revisions` tentativas; interrompe quando o crítico aprova
(`approved == true`) **ou** a validação determinística do blueprint atinge `score >= 88` (conceito A) **ou** as
tentativas se esgotam. Caso contrário, o dict da crítica volta para o Compositor junto com os erros de
validação (`repair_prompt()`), a descrição original e o brief. Cada tentativa regrava `critique.json`,
`blueprint.json` e acumula custo no `run.json`.

Boas práticas do ciclo:

- Limite revisões (2–3). Depois disso, o modelo tende a repetir os mesmos erros de validação.
- Envie o feedback **objetivo** (`actionable_fixes`) em primeiro plano; os textos descritivos são contexto.
- Se a nota cair entre revisões, o pipeline mantém o melhor resultado já renderizado.
- Nunca aprove com base apenas no crítico: rode `validate` no blueprint final para garantir contrato.

## Crítico offline (sem chave de API)

`critique --offline` (ou `--offline` global, ou ausência de `OPENROUTER_API_KEY`) usa
`audio.offline_critique()`, que mede o WAV com NumPy e devolve o mesmo formato de `AudioCritique`, com
`source = "offline"` e `model = "deterministic-meter"`:

| Métrica | Limite | Efeito na nota |
| :---- | :---- | :---- |
| amostras em clipping | > 0 | −2 e fix “reduza o ganho mestre” |
| pico (dBFS) | > −0,5 | −1 e fix de headroom |
| RMS (dBFS) | < −30 | −1 e fix “normalize para ~−16 LUFS” |
| crest factor | < 6 dB | −1 e fix “dinâmica comprimida demais” |
| seam click na emenda | > 0,25 | −2 e fix de LOOPSTART/reverb wrap |
| DC offset | > 0,01 | −1 e fix “remova o DC offset” |

A nota parte de 8, e `approved` exige `score >= 7` **sem nenhum fix**. Ele não julga melodia — declara isso
explicitamente no `melody_feedback` — mas é excelente para pegar regressões mecânicas e custa zero.

## Comando `critique`

```bash
python scripts/music.py critique --wav output/tema/tema.wav --brief output/tema/brief.json
python scripts/music.py critique --wav output/tema/tema.wav --offline
python scripts/music.py critique --wav output/tema/tema.wav --json
```

| Flag | Efeito |
| :---- | :---- |
| `--wav` | arquivo a avaliar (obrigatório) |
| `--brief` | brief JSON para o crítico comparar intenção × resultado |
| `--offline` | força o crítico determinístico local |
| `--json` / `--verbose` | saída estruturada / detalhes no stderr |

Com `--json`, o objeto inclui `approved`, `score_1_to_10`, os três feedbacks, `actionable_fixes`, `source`,
`model` e `measured` (métricas objetivas anexadas pelo pipeline, úteis para auditoria).

## Fontes

- OpenRouter — documentação de áudio (entrada multimodal) —
  <https://openrouter.ai/docs/guides/overview/multimodal/audio>
- OpenRouter — visão geral multimodal —
  <https://openrouter.ai/docs/guides/overview/multimodal/overview>
- OpenRouter — Gemini 3.8 Flash — <https://openrouter.ai/google/gemini-3.8-flash>
- OpenRouter — Gemini 3.1 Pro Preview — <https://openrouter.ai/google/gemini-3.1-pro-preview>
- OpenRouter — Gemini 4 Neon — <https://openrouter.ai/google/gemini-4-neon>
- OpenRouter — limites e erros de API (413/429) — <https://openrouter.ai/docs/api_reference/limits>
- Music I Care About (MusICA-MetaBench) — <https://arxiv.org/html/2607.06015v1>
- HMU-Bench — <https://www.researchgate.net/publication/415749771_HMU-Bench_Hierarchical_Music_Understanding_Benchmark_for_Omni_Models>
- Audio Cog (exemplos de skill com entrada de áudio) —
  <https://www.typingmind.com/skills/tokenrhythm-audio-cog>
