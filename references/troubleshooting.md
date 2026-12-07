# Troubleshooting: erros, exit codes e diagnóstico

Esta referência cobre o contrato de erros da CLI, os códigos de saída, os problemas mais comuns (API, JSON,
áudio, dependências, loop, engine) e o fluxo de diagnóstico com `doctor` e `selftest`. A regra geral: **cada
comando falha com um exit code estável e uma dica de solução em stderr**; com `--json`, o erro também pode ser
inspecionado por scripts.

## Contrato de exit codes

| Código | Significado | Quando acontece |
| :-: | :---- | :---- |
| **0** | sucesso | comando concluído |
| **2** | erro de uso | comando/flag desconhecida, argumento obrigatório ausente, valor inválido |
| **3** | dependência ausente | `doctor` reprovou um check obrigatório (Python, numpy, state-dir, skill-root); falta uma dependência que o comando não consegue dispensar |
| **4** | autenticação/configuração | 401 (chave inválida), 402 (sem créditos), 403 (orçamento/permissão), chave ausente |
| **5** | rede/API temporária | timeouts, DNS/proxy, 429 (rate limit), 5xx, stream interrompido |
| **6** | validação de dados | JSON inválido do LLM, schema violado, 404 (modelo/rota), 413 (payload), blueprint inválido, `selftest` com falha |
| **130** | interrompido | `Ctrl+C` / SIGINT durante a execução |

Mapa direto das exceções de `openrouter.py`:

| Exceção | `kind` | Exit code |
| :---- | :---- | :-: |
| `AuthError` | `auth` | 4 |
| `BudgetError` | `budget` | 4 |
| `NetworkError` | `network` | 5 |
| `NotFoundError` | `not_found` | 6 |
| `PayloadError` | `payload` | 6 |
| `AudioGenerationError` | `audio` | 6 |
| `OpenRouterError` (genérico) | `api` | 5 |
| `DryRunError` | `dry_run` | 0 |

`OpenRouterError.user_message()` compõe “Erro: … — Solução: …”; o `--verbose` mostra detalhes adicionais em
stderr, mas o stdout continua reservado ao resultado/JSON.

**Fallback x erro:** por predefinição, falhas recuperáveis de `plan`/`compose`/`critique` (rede, 429, 5xx,
schema) degradam para a via offline com aviso e exit `0` — a faixa ainda é entregue. Para automação/CI que
exige falha explícita, use `--no-fallback`: o erro propaga com exit `4` (auth/orçamento), `5` (rede) ou `6`
(schema/dados). O limite de orçamento é **sempre** duro: não há chamadas além do teto, mesmo com fallback.

## Onde fica o estado

| Item | Linux | macOS | Windows |
| :---- | :---- | :---- | :---- |
| **state dir** (cache de catálogo, `usage.jsonl`, temporários) | `$XDG_STATE_HOME/music-agent-skill` (ou `~/.local/state/music-agent-skill`) | `~/Library/Application Support/music-agent-skill/state` | `%LOCALAPPDATA%\music-agent-skill\state` |
| **config dir** (`openrouter.env`, credenciais) | `~/.config/music-agent-skill` | `~/Library/Application Support/music-agent-skill` | `%APPDATA%\music-agent-skill` |

Variáveis de override: `MUSIC_AGENT_STATE_DIR`, `MUSIC_AGENT_CONFIG_DIR`, `MUSIC_AGENT_SOUNDFONT`,
`OPENROUTER_API_KEY`, `OPENROUTER_KEY`, `OPENROUTER_KEY_FILE`, `OPENROUTER_APP_URL`, `OPENROUTER_APP_TITLE`,
`OPENROUTER_BASE_URL`. O global `--state-dir` sobrescreve o diretório de estado da execução (útil para CI e
para reprodutibilidade).

Arquivos relevantes: `<state>/models.json` (catálogo cacheado por 6 h), `<state>/usage.jsonl` (ledger de
custos lido por `cost`), `<state>/tmp/` (diretórios de trabalho).

## Diagnóstico rápido

```bash
python scripts/music.py version
python scripts/music.py doctor
python scripts/music.py doctor --json
python scripts/music.py selftest
python scripts/music.py selftest --live
python scripts/music.py selftest --live-neural
python scripts/music.py cost
```

- **`version`** — versão da skill e do pacote (`__version__`, hoje `0.1.0`).
- **`doctor`** — inspeção do ambiente: versão do Python (`python_ok()` exige ≥ 3.10), `numpy`, `ffmpeg`,
  `fluidsynth`, SoundFont localizado, chave do OpenRouter (mascarada, nunca o valor completo; validada via
  `GET /key` quando online, apenas resolvida com `--offline`), catálogo em cache, prompt library, pastas de
  estado/config graváveis e a árvore da skill. Sai com **3** se um check obrigatório falhar e com **0** caso
  contrário (avisos não derrubam a execução).
- **`selftest`** — 13 verificações offline do pipeline, em diretório temporário; imprime PASS/FAIL por
  checagem e devolve exit 0 se todas passarem; qualquer falha gera exit **6** (dados).
- **`selftest --live`** — valida chave (`GET /key`), catálogo live e uma chamada de structured output
  (consome alguns milhares de tokens).
- **`selftest --live-neural`** — além do live, gera um clipe Lyria de 30 s (≈ US$ 0,04) e tenta detectar o
  loop; use `--verbose` para ver o detalhe de cada etapa.
- **`cost`** — lê `<state>/usage.jsonl` e devolve `entries`, `total_usd`, `recent` e o caminho do ledger.

### O que o selftest cobre

| Check | Verifica |
| :---- | :---- |
| `schemas` | constantes, escalas, prioridade, serialização do blueprint |
| `qa` | snap de escala, monofonia, arpejos, orçamento de vozes |
| `offline-composer` | `offline_brief` e composição determinística sem rede |
| `dsp` | render de pulso/triângulo/ruído/FM, dtype e comprimento |
| `wav-smpl-cue` | escrita/leitura de `smpl` e `cue ` no WAV |
| `midi` | SMF tipo 1, TPQ 480, canais GM |
| `loop-detection` | detecção de candidatos em WAV sintético |
| `master-ogg` | loudnorm/OGG (pula se FFmpeg ausente, sem falhar o offline) |
| `render-files` | pipeline de render em disco + metadados |
| `api-plumbing` | montagem de payload, redação de segredos, classificação de erros |
| `catalog` | papéis e preços estáticos |
| `prompt-library` | `load_prompt_library()` e fallback embutido |
| `paths` | diretórios da skill/assets/references e permissões |
| `live` (opcional) | chave, catálogo e structured output reais |

## Erros de API

| Sintoma | Exit | Causa provável | Correção |
| :---- | :-: | :---- | :---- |
| `HTTP 401` (chave inválida/revogada) | 4 | chave errada, expirada, com espaço/quebra de linha | recriar em openrouter.ai/keys; conferir `OPENROUTER_API_KEY`; a chave tem prefixo `sk-or-v1-` |
| `HTTP 402` (créditos insuficientes) | 4 | saldo zerado ou teto *in-flight* | adicionar créditos no painel; usar compositor barato (`compose --model deepseek/deepseek-v4.1-flash-1017`); reduzir revisões |
| `HTTP 403` (orçamento/permissão) | 4 | limite da chave/organização | revisar limites em openrouter.ai/settings/keys; usar outra chave |
| `orçamento de US$ … excedido` | 4 | `--max-cost`/`--budget-usd` estourado | aumentar o teto ou reduzir `--max-revisions`; verificar `cost` |
| `HTTP 404` (modelo/provider) | 6 | slug inexistente, preview renomeado, sem provedor para os parâmetros | `models --role <papel>`; remover sufixo inválido; tentar override `--model` no comando que falhou |
| `HTTP 413` (payload) | 6 | áudio base64 grande demais no crítico | crítico envia trecho MP3 (≤45 s); rodar `master`/excerpt antes |
| `HTTP 429` (rate limit) | 5 | muitas requisições por minuto/dia | o cliente já repete com Retry-After; espere; troque de modelo; modelos `:free` têm limite diário |
| `HTTP 5xx` (inclui 503, provider) | 5 | falha temporária | retry automático; se persistir, troque de modelo/provider |
| `timeout após N s` | 5 | rede lenta ou modelo travado | aumentar timeout; Lyria exige >120 s (padrão 300 s) |
| `resposta não-JSON` | 5 | proxy/captive portal devolvendo HTML | verificar rede/proxy; testar `doctor` |

Sobre `429`/`402`: consulte também `GET /key` e o ledger (`cost`) para distinguir limite de ritmo de saldo.

## Erros de dados (JSON e schema)

O LLM pode devolver JSON inválido. O cliente tenta, em ordem: `json_schema`+`strict` com
`provider.require_parameters` → `json_object` → texto com instrução, e entre tentativas pede **reparação**
(normalmente 2). Se ainda falhar:

| Mensagem | Significado | Correção |
| :---- | :---- | :---- |
| `conteúdo vazio do LLM` | resposta sem texto (filtro/limite) | trocar de modelo; checar `finish_reason`/usage |
| `não foi possível extrair JSON válido do conteúdo` | texto sem objeto JSON | reduzir o schema, usar modelo com structured outputs, rodar de novo |
| `blueprint inválido` + lista de erros | validação local reprovou (escala, monofonia, fim do loop…) | corrigir com `validate --blueprint X --fix` ou devolver o reparo ao Compositor |
| `composição vazia após sanitização` | todas as notas foram removidas | conferir `brief` (intro/loop, BPM), notas fora da escala/registro, tracks vazias |
| `brief sem título` | campo `title` vazio | título é sanitizado para “Tema sem título”, mas falha se ainda vazio |
| `papel desconhecido: …` | `models --role` com papel inválido | use `director`, `composer`, `budget`, `critic`, `critic_pro`, `neural`, `neural_clip` |

Erros de validação comuns e o código estável reportado por `qa.validate_composition()`:

| Código | Severidade | Correção |
| :---- | :-: | :---- |
| `out_of_scale` | erro | usar somente notas do modo/tônica do brief |
| `overlap` | erro (monofônico) | encurtar notas antes do próximo onset |
| `beyond_loop` | erro | manter notas dentro de `(intro_bars+loop_bars)×beats_per_bar` |
| `polyphony` | erro | respeitar `max_voices` do chip |
| `too_many_tracks` | erro | respeitar `max_tracks` (NES/GB 4; Genesis 7; SNES 8) |
| `duplicate_channel` | erro | um papel por canal nos 8-bit |
| `missing_channel` | erro | incluir `lead` e `bass` nos 8-bit |
| `bad_duty` / `soft_pan_on_gb` | aviso | duty 0.125/0.25/0.5; pan −1/0/+1 |
| `out_of_range` / `invalid_drums` | aviso | respeitar faixas por papel e o mapa GM 35–59 |
| `empty_bar` / `loop_ends_early` / `loop_starts_with_silence` | aviso | preencher todos os compassos e fechar a frase do loop |
| `too_sparse` / `too_dense` | aviso | densidade entre ~8 notas e ≤14 notas/s |

`qa.score_issues()` resume: `score = 100 − 15×erros − 3×avisos` (mínimo 0), conceito A–F. Use
`validate --blueprint <arquivo> --fix` para aplicar as correções determinísticas antes de reclamar com o LLM.

## Erros de áudio

| Sintoma | Causa | Correção |
| :---- | :---- | :---- |
| **áudio vazio do Lyria** (`AudioGenerationError`) | preview instável, stream sem `audio`, base64 corrompido | o cliente repete até `--max-retries`; depois tente outro horário, `neural --model lyria-clip` ou a via simbólica |
| **formato inesperado do Lyria** (`.mp3` quando pediu outro) | comportamento verificado do provedor | não é erro: o cliente detecta magic bytes e salva a extensão correta; converta com FFmpeg se precisar de WAV |
| **clique no loop** | emenda sem zero-crossing, filtro/limite sem cauda, MP3 no meio | WAV/OGG (nunca MP3), `loop --detect --apply both`, *reverb wrap-around* (`render` com wrap), `seam_click` < 0,25 |
| **silêncio no render** | blueprint vazio, todas as notas removidas, `bpm`/`loop_bars` zerados | rodar `validate`; conferir `notes` no JSON; ver `music_stats` no relatório |
| **clipping** | mixagem sem headroom, normalização dupla | render já limita a 0,89; refazer `master`; checar `clipping_samples` no crítico offline |
| **DC offset** | offset de síntese não removido | `dc_block()` no render completo; use o render do pipeline, não buffers parciais |
| **volume baixo/sem LUFS** | WAV cru (sem master) ou alvo errado | `master --wav --lufs -16`; conferir duas passadas do loudnorm |
| **sem `smpl` no WAV** | render/export sem pontos de loop, ou arquivo foi recodificado | gerar loop no render (`theme`/`render`), rodar `loop --apply wav`; importar com *Detect From WAV* no Godot |
| **LOOPSTART ausente no OGG** | OGG gerado sem `loop --apply ogg`/`master` com pontos | `loop --wav tema.wav --apply ogg`; conferir `read_vorbis_comments` |
| **loop ignorado na engine** | metadado não suportado pela engine (Unity/Vorbis, Unreal/smpl) | seguir a matriz de [loops-e-engines.md](loops-e-engines.md): PCM no Unity, cue markers no Unreal |

O crítico offline (`critique --wav --offline`) devolve `measured` com `seam_click`, `clipping_samples`,
`peak_dbfs`, `rms_dbfs`, `crest_factor_db`, `dc_offset`, `spectral_centroid_hz` e `duration_seconds`. Use como
primeira linha de diagnóstico antes de gastar tokens no crítico multimodal.

## Dependências ausentes

| Dependência | Sintoma | Correção |
| :---- | :---- | :---- |
| **Python < 3.10** | `python_ok()` falso no `doctor` | instalar Python 3.12/3.13 e recriar a venv |
| **numpy** | erro de import logo no início (sem numpy não há DSP) | `pip install -U numpy` na venv da skill |
| **ffmpeg** | sem loudnorm/OGG; master/export degradam | Windows `winget install Gyan.FFmpeg`; macOS `brew install ffmpeg`; Linux `sudo apt install ffmpeg` |
| **fluidsynth** | o helper de render MIDI fica indisponível; o `theme` continua no DSP | instalar FluidSynth; opcional — o render padrão não depende dele |
| **SoundFont `.sf2`** | mesmos timbres sintéticos; aviso no relatório | baixar GeneralUser GS/FluidR3 e apontar `MUSIC_AGENT_SOUNDFONT` (ver [soundfonts-licencas.md](soundfonts-licencas.md)) |
| **PyMusicLooper** | só necessário para o fluxo manual de detecção externa | `uv tool install pymusiclooper --python "3.13"` |
| **chave OpenRouter** | exit 4 com dica de chave | `--offline` funciona; online exige `OPENROUTER_API_KEY` |

A skill **degrada com elegância**: sem FFmpeg não gera OGG nem aplica loudnorm (o WAV sai cru com aviso);
sem FluidSynth usa DSP; sem chave e com `--offline` usa o compositor determinístico. O que **não** funciona
sem dependência é o DSP (numpy) — e o `doctor` sinaliza isso com exit 3. Comandos de áudio não abortam por
FFmpeg/FluidSynth ausente; eles avisam e entregam a melhor variante possível.

## Sem chave de API: modo offline

```bash
export OPENROUTER_API_KEY=            # vazio/ausente
python scripts/music.py plan "masmorra úmida e melancólica" --offline
python scripts/music.py theme "chefe mecânico em fortaleza flutuante" --style nes_8bit --offline
python scripts/music.py critique --wav output/tema/tema.wav --offline
```

No modo offline: o Diretor é substituído por `prompts.offline_brief()` (heurísticas de estilo/modo/BPM), o
Compositor por `compose_offline` e a crítica por `audio.offline_critique()`. A geração neural fica
indisponível: `neural --offline` falha com erro de uso (exit 2, “geração neural exige rede”). Tudo o mais —
DSP, WAV/`smpl`, MIDI, loop, loudness — continua funcionando. É o modo ideal para CI e para testar sem gastar.

## Loop e engine: diagnóstico por sintoma

1. **O loop está no lugar certo?** `loop --wav tema.wav --detect --json` mostra candidatos com `score`,
   `seam` e segundos. O melhor deve ter `seam` baixo.
2. **O metadado foi gravado?** `wavio.read_wav()`/`loop_seconds()` no relatório; para OGG,
   `read_vorbis_comments()` mostra `LOOPSTART`/`LOOPLENGTH`.
3. **A engine leu?** Godot: *Loop Mode = Detect From WAV*; Unity: PCM; RPG Maker: OGG em `audio/bgm`;
   Unreal: cue markers (ver matriz).
4. **Ainda dá clique?** Use wrap-around (estilos com reverb), aplique fade curto na borda, nunca MP3.
5. **Loop muito curto/longo?** Ajuste `loop_bars` no brief (8–16 é o intervalo típico de trilha) e regenere.

## Custo e orçamento

- `cost` lê o ledger global; `--max-cost` (alias `--budget-usd`) limita qualquer execução.
- O ledger registra `theme`, `plan`, `compose`, `critique`, `neural`, `models` e `selftest --live` (cada linha tem `usage.cost_usd`; o total é a soma desses campos).
- Se um `theme` estourou o orçamento, o `run.json` da pasta registra `usage` e o status — audite antes de
  repetir com o mesmo modelo caro.

## FAQ

**1. Preciso de chave do OpenRouter para tudo?** Não. Só para os estágios com LLM (direção, composição,
crítica); DSP, MIDI, loop e master funcionam offline.

**2. Preciso de FluidSynth/SoundFont?** Não. É opcional; o DSP wavetable cobre SNES/orquestral.

**3. O áudio do Lyria veio `.mp3` mesmo pedindo PCM16. É bug?** Não — é o provedor. A skill detecta por magic
bytes e renomeia/empacota corretamente.

**4. Posso usar MP3 como master de loop?** Não. Padding de MP3 quebra a emenda; use WAV e distribua OGG.

**5. O `validate --fix` altera meu JSON original?** Ele normaliza o blueprint; mantenha uma cópia ou use
`--json`/`--out` para gravar a versão corrigida separadamente.

**6. Por que o validador removeu minhas notas?** Notas fora da escala, fora do registro do papel, sobrepostas
em canal monofônico ou além do fim do loop. O relatório lista os `fixes` aplicados.

**7. O crítico reprovou mas eu gostei da faixa.** O crítico é um sinal, não um juiz: `approved`/score ≥ 8
liberam o fluxo, mas a decisão final é humana. Use `actionable_fixes` como checklist.

**8. Onde ficam os custos?** `<state>/usage.jsonl`, lido por `cost`; `run.json` guarda o uso por execução.

**9. Como reproduzir a mesma faixa?** `--seed` (estágios determinísticos/offline) + override de modelo fixo + o mesmo
`brief.json`; a via neural não é bit-a-bit reprodutível.

**10. A porteira 429 não passa.** Espere o Retry-After, reduza paralelismo, troque de modelo ou use `:floor`;
modelos `:free` têm limite diário baixo.

## Fontes

- OpenRouter — limites e erros 402/429 — <https://openrouter.ai/docs/api_reference/limits>
- OpenRouter — FAQ — <https://openrouter.ai/docs/faq>
- OpenRouter — documentação de áudio — <https://openrouter.ai/docs/guides/overview/multimodal/audio>
- Lyria 3 Pro Preview (uptime/latência de preview) — <https://openrouter.ai/google/lyria-3-pro-preview>
- FFmpeg loudnorm (duas passadas) —
  <https://dev.to/masonwritescode/two-pass-loudness-normalization-with-ffmpeg-loudnorm-the-right-way-1nm3>
- PyMusicLooper — <https://github.com/arkrow/PyMusicLooper>
- How Game Engines Handle Loop Points in Audio Files —
  <https://www.austinhaynesmusic.com/game-engine-loop-points>
- FluidSynth — <https://www.fluidsynth.org/wiki/Download/>
