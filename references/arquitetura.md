# Arquitetura híbrida da music-agent-skill

Esta skill compõe, valida, renderiza e masteriza temas musicais de videogame em cinco estilos de hardware
(`nes_8bit`, `gb_8bit`, `genesis_16bit`, `snes_16bit`, `orchestral_theme`) usando uma **arquitetura híbrida
de dupla via**: um caminho **simbólico multi-agente** (LLMs via OpenRouter escrevem uma partitura tipada em
JSON/MIDI que é validada e renderizada localmente) e um caminho **neural** (o Google Lyria 3 gera áudio
estéreo de 48 kHz via OpenRouter, ou o ACE-Step v1.5 roda localmente). Nos dois casos, um **crítico
multimodal** escuta o WAV renderizado e devolve correções objetivas.

O princípio que organiza tudo: **o LLM propõe, o código decide**. Nenhum áudio é gerado sem passar por
`schemas.py` (contrato) e `qa.py` (guardrails determinísticos), e nenhuma trilha é entregue sem metadados de
loop validados por `wavio.py`/`audio.py`.

## Por que não usar um único prompt

Um único LLM tentando compor uma trilha completa precisa equilibrar direção narrativa, harmonia, rítmica,
restrições físicas do chip e formatação técnica de uma só vez. A literatura de composição simbólica mostra
que essa carga única falha de formas previsíveis:

| Evidência | Resultado reportado | Consequência para a skill |
| :---- | :---- | :---- |
| **ComposerX** (HKUST/M-A-P), 6 agentes colaborativos | Peças de 1.005,9 caracteres ABC contra 337,6–366,3 em agente único; 98,2% de sucesso na primeira tentativa com GPT-4-Turbo; preferência humana em 57%–77% dos pares | Dividir o trabalho em Diretor + Compositor + Crítico, como faz o estágio 2 do pipeline |
| **ComposerX** — limites | Só 32,2% percebidas como humanas no teste de Turing (humanas: 55,4%); 18,4% de "bons casos" por especialistas | Necessidade de validador e de edição humana; a skill não promete trilha final sem revisão |
| **CoComposer** | 100% de confiabilidade de compilação e mais complexidade de produção com revisão dedicada de ritmo/formato; sistemas neurais dedicados (MusicFX) lideram fruição acústica (7,37 contra 6,75) | O símbolo vence em interpretabilidade/editabilidade; o neural vence em timbre — daí a dupla via |
| **ABC-Eval** | LLMs dominam sintaxe simbólica básica (>90%), mas falham em raciocínio musical de longo alcance sozinhos | `qa.py` corrige aritmética rítmica, escala e polifonia antes do render |
| **HMU-Bench** (38 tipos de tarefa, 1.029 pares) | Modelos líderes vão muito melhor em notação simbólica textual (GPT-6 Astra 3,964/3,945; Gemini 3.7 Flash 3,840/3,864) do que em áudio bruto (Gemini 3.1 Pro 1,176/1,122; Gemini 3.7 Flash 1,159/1,028) | O raciocínio composicional fica no texto; a escuta de áudio serve só à validação holística |
| **MusICA-MetaBench** | Salto expressivo de percepção musical no Gemini 3.1 Pro | O crítico pode optar por `google/gemini-3.1-pro-preview` quando a percepção importa mais que custo |

## Os cinco estágios

O fluxo do comando `theme` (e de qualquer pipeline manual equivalente) executa cinco estágios sequenciais com
malha de revisão entre o 4º e o 2º:

| # | Estágio | Entrada | Saída | Módulo responsável |
| :-: | :---- | :---- | :---- | :---- |
| 1 | **Entrada criativa** | Descrição textual da cena (bioma, emoção, intensidade, console-alvo) ou concept art | Texto normalizado + `style` (`--style`) | `cli.py`, `prompts.py` |
| 2 | **Orquestração multi-agente** | Descrição + arquétipos de cena | `MusicalBrief` e `CompositionBlueprint` tipados (JSON) | `openrouter.py`, `schemas.py`, `pipeline.py` |
| 3 | **Bifurcação de renderização** | Blueprint sanitizado | WAV + pontos de loop (simbólico) **ou** WAV/MP3 neural | `qa.py`, `dsp.py`, `midiio.py`, `audio.py` |
| 4 | **Crítica multimodal** | WAV renderizado em base64 | `AudioCritique` (nota, feedbacks e `actionable_fixes`) | `openrouter.py`, `pipeline.py` |
| 5 | **Pós-produção e entrega** | WAV aprovado + pontos de loop | WAV com chunk `smpl`, OGG com `LOOPSTART`/`LOOPLENGTH`, pastas de engine | `audio.py`, `engines.py` |

### Estágio 1 — entrada criativa

A descrição em português vira um pedido estruturado. `style` é normalizado por `schemas.normalize_style()`,
que aceita apelidos (`nes`, `2a03`, `famicom`, `gb`, `dmg`, `megadrive`, `ym2612`, `snes`, `spc700`,
`orchestral`). Sem `--style`, o Diretor decide com base na cena; o padrão de segurança é `nes_8bit`.

### Estágio 2 — orquestração multi-agente no OpenRouter

Dois agentes, dois contratos:

1. **Diretor Musical** devolve `MusicalBrief`: título, estilo, BPM (60–200), compasso (3–7), `intro_bars`
   (0–8), `loop_bars` (4–32 em loop; 2–8 em `one_shot`), tônica (`root_midi_pc`), modo grego, progressão de
   cifras, motivo (`leitmotif_intervals`) e `arrangement_notes`.
2. **Compositor** devolve `CompositionBlueprint`: lista de `TrackScore`, cada uma com papel (`lead`,
   `harmony_arp`, `bass`, `drums`, `pad`, `counter`, `strings`, `percussion`), camada (`exploration`,
   `tension`, `combat`), programa General MIDI, duty do NES, pan e notas.

O contrato completo está em [dsp-internals.md](dsp-internals.md) e [hardware-consoles.md](hardware-consoles.md).
A saída do LLM nunca entra direto no sintetizador: `schemas.validate_blueprint()` normaliza, limita e reporta
avisos; `qa.sanitize_composition()` aplica as correções.

### Estágio 3 — bifurcação de renderização

| Condição | Rota | Resultado |
| :---- | :---- | :---- |
| `style in ("nes_8bit", "gb_8bit")` | DSP próprio em NumPy (`dsp.render_composition`) | WAV estéreo + loop por amostra exata |
| `style in ("genesis_16bit", "snes_16bit", "orchestral_theme")` | DSP wavetable/FM próprio + MIDI exportado | WAV renderizado localmente; `<slug>.mid` para reuso em DAW/FluidSynth |
| SoundFont/FluidSynth presentes | `audio.render_with_fluidsynth()` (helper opcional, não usado pelo `theme`) | permite renderizar o MIDI exportado com timbres General MIDI |
| `--offline` | `compose_offline` + DSP; crítica por medição | mesma saída, sem chamada de API |
| `neural` / trecho neural no `theme` | Lyria 3 via OpenRouter | Áudio estéreo 48 kHz (MP3 na prática) |
| `neural` com `--offline` | erro de uso (exit 2): a geração neural exige rede | use a via simbólica ou um motor local (ACE-Step) fora da skill |

### Estágio 4 — crítica multimodal

O WAV vira um trecho MP3 de até 45 s, codificado em base64 e enviado ao crítico Gemini com
`{"type": "input_audio", ...}` e um `json_schema` estrito (`CRITIQUE_SCHEMA` em `schemas.py`). O ciclo é
fechado: se `approved` for falso e a validação determinística ainda estiver abaixo de A (`score < 88`), o
feedback volta ao compositor como texto (até `--max-revisions` tentativas). Detalhes em
[critico-multimodal.md](critico-multimodal.md).

### Estágio 5 — pós-produção

Normalização `loudnorm` em duas passadas (-16 LUFS, -1,5 dBTP), gravação do chunk RIFF `smpl` no WAV e das
tags `LOOPSTART`/`LOOPLENGTH` no OGG, e organização da pasta de export por engine. Ver
[loops-e-engines.md](loops-e-engines.md).

## Comparativo das quatro rotas de renderização

| Dimensão | DSP/tracker próprio | MIDI + SoundFont/FluidSynth | Lyria 3 (via OpenRouter) | ACE-Step v1.5 (local) |
| :---- | :---- | :---- | :---- | :---- |
| **Autenticidade 8/16-bit** | Máxima (regras reais de 2A03, DMG e YM2612) | Alta (SNES/GM dos anos 90) | Média (estética retrô aproximada) | Média (rascunhos; artefato metálico relatado) |
| **Controle de loop e stems** | Total (amostra exata, 1 arquivo por canal) | Total (stems, reverb wrap-around) | Indireto (requer PyMusicLooper) | Médio (repainting) |
| **Custo por faixa** | US$ 0,002–0,04 em tokens de texto | US$ 0,005–0,06 em tokens de texto | US$ 0,04 (30 s) ou US$ 0,08 (faixa) | Zero em API (GPU < 4 GB VRAM) |
| **Entrada por imagem** | Indireta (Diretor com visão gera o brief) | Indireta | Nativa (texto + imagem) | Indireta |
| **Editabilidade** | Total (JSON, MIDI, `.fms`, `.fur`) | Total (MIDI e piano roll) | Baixa (áudio estéreo mixado) | Média |
| **Segurança autoral** | Muito alta com edição humana | Alta com SoundFonts MIT/CC0 | API paga; SynthID reportado | MIT (código e pesos) |

## Alocação de papéis e modelos

O estúdio enxuto concentra orçamento de raciocínio no Diretor e no Compositor; usa modelo barato para
variações em lote; e aciona o Gemini com entrada de áudio apenas na crítica. Slugs, preços e justificativas
completos em [openrouter-modelos.md](openrouter-modelos.md).

| Papel | Modelo padrão | Alternativa econômica | Alternativa premium |
| :---- | :---- | :---- | :---- |
| Diretor Musical | `anthropic/claude-sonnet-5.5` | `deepseek/deepseek-v4.1-flash-1017` | `anthropic/claude-opus-5` |
| Compositor | `anthropic/claude-sonnet-5.5` | `openai/gpt-5-mini` / `gpt-4.1-mini` | `google/gemini-4-neon` |
| Crítico multimodal | `google/gemini-3.8-flash` | `google/gemini-4-neon` | `google/gemini-3.1-pro-preview` |
| Gerador neural | `google/lyria-3-pro-preview` | `google/lyria-3-clip-preview` | ACE-Step v1.5 local |

O comando `models --role critic` lista os modelos compatíveis com o papel; `models` sem filtro devolve a
tabela dos sete papéis (director, composer, budget, critic, critic_pro, neural, neural_clip) com preços e
fallbacks. O modelo pode ser forçado por comando (`--model` em `plan`, `compose`, `critique` e `neural`); no
`theme`, os overrides por papel são `--model-director`, `--model-composer` e `--model-critic` — útil para
reproduzir um resultado com o mesmo modelo.

## Custos estimados de uma faixa

Valores calculados diretamente sobre os preços de tabela de dezembro de 2026 (entrada de 4–6 mil tokens e
saída de 3–5 mil tokens por composição, conforme o guia):

| Cenário | Cálculo aproximado | Custo por faixa |
| :---- | :---- | :---- |
| Composição simbólica com `deepseek-v4.1-flash-1017` | 6k × US$ 0,02/M + 5k × US$ 0,20/M | ≈ US$ 0,001 |
| Composição simbólica com `claude-sonnet-5.5` | 6k × US$ 2/M + 5k × US$ 10/M | ≈ US$ 0,062 |
| Composição simbólica com `gemini-4-neon` | 6k × US$ 3/M + 5k × US$ 15/M | ≈ US$ 0,093 |
| Crítica multimodal (trecho, modelo 3.8 Flash) | medição do pipeline | ≈ US$ 0,0024 (WAV 2 s) / 0,0029 (MP3) |
| Lyria 3 Clip (30 s) | preço fixo | US$ 0,04 |
| Lyria 3 Pro (faixa completa) | preço fixo | US$ 0,08 |
| ACE-Step v1.5 local | GPU própria | US$ 0,00 de API |

`--max-cost` (alias global `--budget-usd`) define um teto em dólares para a execução; ao ultrapassar o teto a
A CLI nunca ultrapassa o teto de orçamento: as chamadas param no limite e a execução termina com `status: budget_exceeded` (fluxo degradado para o compositor offline, sem novas chamadas). Com `--no-fallback` o erro de orçamento propaga com exit 4 (ver [troubleshooting.md](troubleshooting.md)). O comando `cost`
soma o gasto acumulado lendo o ledger `<state-dir>/usage.jsonl`.

## Artefatos produzidos

O comando `theme` escreve uma pasta por faixa, com nomes derivados do slug do título
(`schemas.slugify()`):

```text
output/<slug>/
├── <slug>.wav            # master (PCM 16-bit, chunk smpl + cue markers)
├── <slug>_raw.wav        # render antes do loudnorm
├── <slug>_normalized.wav # saída intermédia do loudnorm (pode ser removida)
├── <slug>.ogg            # OGG Vorbis com LOOPSTART/LOOPLENGTH
├── <slug>.mid            # MIDI [Intro + Loop1 + Loop2]
├── brief.json            # MusicalBrief aprovado pelo Diretor
├── blueprint.json        # CompositionBlueprint sanitizado
├── critique.json         # AudioCritique da última revisão
├── run.json              # registro da execução (estágios, tentativas, custo)
├── README.md             # resumo legível da execução
├── <slug>_stem_<layer>.wav   # só com --stems
├── <slug>_stem_<layer>.mid   # só com --stems
└── export/<engine>/      # só com --engine
```

Os stems só existem para estilos com `layer_mode = "layered"` (`genesis_16bit`, `snes_16bit`,
`orchestral_theme`) e quando `--stems` é passado; ficam na própria pasta da faixa, com o prefixo
`<slug>_stem_`. Estilos 8-bit são monofônicos e não têm camadas: a pista exploration é a faixa inteira.
`--engine godot|unity|rpgmaker|unreal|all` dispara o export junto do `theme`.

## Comandos por estágio

A CLI permite rodar o pipeline inteiro ou cada estágio isoladamente (não há flags além das listadas aqui):

```bash
# Pipeline completo (5 estágios + crítica + master)
python scripts/music.py theme "vila costeira pacífica com ruínas, 16-bit, camadas adaptativas" \
  --style snes_16bit --engine godot --max-revisions 3 --budget-usd 0.50 --stems

# Estágio a estágio
python scripts/music.py plan "chefe final 8-bit na tempestade" --style nes_8bit --out brief.json
python scripts/music.py compose --brief brief.json --out blueprint.json
python scripts/music.py validate --blueprint blueprint.json --fix
# nota: --out é SEMPRE um diretório (recebe output/<slug>/)
python scripts/music.py render --blueprint blueprint.json --out /tmp/tema --sr 44100 --stems
python scripts/music.py critique --wav /tmp/tema/*.wav --brief brief.json
python scripts/music.py loop --wav /tmp/tema/*.wav --detect
python scripts/music.py master --wav /tmp/tema/*.wav --lufs -16   # já gera OGG por padrão
python scripts/music.py export --dir /tmp/tema --engine all
```

Com `--json`, todos os comandos imprimem um único objeto JSON em stdout (logs em stderr), o que permite
encadear estágios em scripts. `--offline` proíbe qualquer chamada de rede: a composição usa o catálogo
local e a crítica é substituída por métricas objetivas. `--seed` torna a geração reprodutível nos estágios
que aceitam semente.

## Decisões de projeto registradas

- **Dupla via obrigatória por design**, não por limitação: o simbólico dá controle e autoria documentável; o
  neural dá timbre e velocidade de rascunho.
- **Crítico escuta o áudio real renderizado**, não o JSON — o objetivo é pegar problemas que o validador
  determinístico não vê (equilíbrio, gancho, transição de loop).
- **DSP próprio como motor universal**: o render não depende de FluidSynth nem de SoundFont; se eles
  existirem, ficam disponíveis como helper para retrabalhar o MIDI exportado, sem alterar o caminho padrão.
- **Nenhuma dependência de MCP é obrigatória**: os servidores MCP de DAW/tracker são opcionais e ampliam o
  fluxo, conforme [mcp-e-daw.md](mcp-e-daw.md).
- **Modo offline de primeira classe**: a skill é testável sem chave de API, e `selftest` valida isso.

## Leitura relacionada

- [hardware-consoles.md](hardware-consoles.md) — limites físicos por console e regras de arranjo.
- [openrouter-modelos.md](openrouter-modelos.md) — catálogo, roteamento e orçamento.
- [lyria-neural.md](lyria-neural.md) — protocolo real da via neural.
- [critico-multimodal.md](critico-multimodal.md) — rubric e ciclo de revisão.
- [loops-e-engines.md](loops-e-engines.md) — entrega para Godot, Unity, RPG Maker e Unreal.
- [troubleshooting.md](troubleshooting.md) — exit codes e diagnóstico.

## Fontes

- ComposerX: Multi-Agent Symbolic Music Composition with LLMs — <https://arxiv.org/html/2404.18081v1> e
  <https://github.com/lllindsey0615/ComposerX>
- CoComposer: LLM Multi-agent Collaborative Music Composition —
  <https://www.researchgate.net/publication/395214110_CoComposer_LLM_Multi-agent_Collaborative_Music_Composition>
- ABC-Eval: Benchmarking LLMs on Symbolic Music — <https://arxiv.org/html/2509.23350v1>
- HMU-Bench: Hierarchical Music Understanding Benchmark —
  <https://www.researchgate.net/publication/415749771_HMU-Bench_Hierarchical_Music_Understanding_Benchmark_for_Omni_Models>
- Music I Care About (MusICA-MetaBench) — <https://arxiv.org/html/2607.06015v1>
- OpenRouter — modelos, coleções e documentação de áudio: <https://openrouter.ai/pt-BR/collections>,
  <https://openrouter.ai/pt-BR/collections/audio-models>,
  <https://openrouter.ai/docs/guides/overview/multimodal/audio>
