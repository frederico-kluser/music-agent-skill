<div align="center">

# 🎮 music-agent-skill

**Agent skill open-source que compõe, renderiza, audita e masteriza músicas de games — 8-bit (NES/Game Boy), 16-bit (Genesis FM/SNES) e temas orquestrais — com OpenRouter + DSP local.**

[![CI](https://github.com/frederico-kluser/music-agent-skill/actions/workflows/ci.yml/badge.svg)](https://github.com/frederico-kluser/music-agent-skill/actions/workflows/ci.yml)
[![OpenSSF Scorecard](https://api.securityscorecards.dev/projects/github.com/frederico-kluser/music-agent-skill/badge)](https://securityscorecards.dev/viewer/?uri=github.com/frederico-kluser/music-agent-skill)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776AB.svg)](pyproject.toml)
[![Conventional Commits](https://img.shields.io/badge/commits-conventional-fe519f.svg)](https://www.conventionalcommits.org/)

</div>

---

## O que é

`music-agent-skill` transforma uma descrição de cena de jogo em uma trilha pronta para importar no Godot, Unity, RPG Maker ou Unreal. Ela usa a **arquitetura híbrida de dupla via** descrita no [guia de pesquisa](references/arquitetura.md):

```
descrição da cena
      │
      ▼
┌─────────────────────────┐   Via simbólica (controle total)
│ Director  (LLM)         │   brief musical tipado (BPM, modo, loop, camadas)
│ Composer  (LLM)         │   partitura JSON (pistas, notas, acordes)
│ Validadores (Python)    │   escala, monofonia, canais do chip, vozes, loop
│ DSP local (numpy)       │   NES 2A03 · Game Boy · YM2612 FM · SPC700 · orquestra
│ Crítico (áudio + visão) │   escuta o WAV renderizado e pede correções
└─────────────────────────┘
      │                         Via neural (timbre produzido)
      │                         Google Lyria 3 via OpenRouter ($0,04–$0,08/faixa)
      ▼
WAV (smpl) + OGG (LOOPSTART/LOOPLENGTH) + MIDI + stems + manifest
```

**Confia no código, não só no modelo:** todo blueprint passa por validadores determinísticos (escala modal, arpejos de 8-bit, monofonia real de canal, orçamento de vozes, matemática de loop) antes de gerar som. O crítico multimodal fecha o ciclo, e um **modo 100% offline** gera a música inteira sem chave de API.

## Destaques

- 🎹 **5 motores DSP reais**: NES 2A03 (pulsos com duty cycle, triângulo de 32 degraus, ruído LFSR), Game Boy (wave RAM, pan rígido), Genesis YM2612 (FM 4-op, algoritmos + bateria DAC), SNES (amostras, 8 vozes, eco FIR) e orquestral (cordas/metais/harpa/coro/tímpanos).
- 🤖 **Modelos de 2026 já plugados**: `anthropic/claude-sonnet-5.5` (director/composer), `google/gemini-3.8-flash` (crítico que ouve áudio), `google/lyria-3-pro-preview` / `lyria-3-clip-preview` (geração neural) e `deepseek/deepseek-v4.1-flash-1017` (económico). Tudo com *fallback* e override por comando.
- 🔁 **Loops sem clique**: chunk `smpl` no WAV (Godot/Unity), `LOOPSTART`/`LOOPLENGTH` no OGG (RPG Maker), cue markers (Unreal) e *reverb-tail wrap-around* para estilos com reverb.
- 🎧 **Crítico multimodal**: envia um trecho MP3 comprimido ao Gemini com entrada de áudio e transforma as correções em uma nova revisão do blueprint — ciclo automático até aprovação ou orçamento.
- 📴 **Offline de verdade**: `plan/compose/validate/render/critique/theme` funcionam sem rede com compositor determinístico + crítico por medição. CI e demos nunca dependem de API.
- 🔐 **Chave do sistema, nunca exposta**: descobre `OPENROUTER_API_KEY` (env → `.env` → `~/.config/openrouter.env` → `~/.secrets`), valida, mascara e nunca grava em log/JSON.
- 💸 **Custo controlado**: catálogo live de preços, `--budget-usd`, ledger de gastos (`cost`) e relatório por execução. Uma faixa completa simbólica custou **US$ 0,15** em teste real (director + compositor + crítico).
- ✅ **Testado**: 94 testes unitários/integração + autoteste de 14 checks determinísticos; GitHub Actions em 3 SOs.

## Demo (offline, sem chave)

```bash
git clone https://github.com/frederico-kluser/music-agent-skill
cd music-agent-skill
pip install numpy            # único requisito obrigatório
python scripts/music.py --offline theme \
  "Tema de batalha contra chefe mecânico em fortaleza flutuante, NES 8-bit, urgente e heroico" \
  --stems --engine godot --out output/boss
```

Saída (medida nesta máquina, ~2 s, US$ 0):

```text
== Batalha Contra Chefe Mecanico ==
WAV: output/boss/batalha-contra-chefe-mecanico.wav
OGG: output/boss/batalha-contra-chefe-mecanico.ogg
MIDI: output/boss/batalha-contra-chefe-mecanico.mid
Loop: 173508 amostras (3.93 s) | comprimento 694032 (15.74 s) | wrap=False
Tags OGG: {'LOOPSTART': '173508', 'LOOPLENGTH': '694032'}
Validação: nota 100 (A)
Crítica: 8/10 — aprovado
Custo OpenRouter: US$ 0.0000
Export [godot]: output/boss/export/godot
```

## Instalação

```bash
# 1) requisito obrigatório
pip install numpy

# 2) opcionais (recomendados)
#   FFmpeg  -> loudnorm em 2 passadas, OGG Vorbis, trecho MP3 para o crítico
#   FluidSynth + SoundFont -> render alternativo 16-bit via General MIDI
#   winget install Gyan.FFmpeg   ·   choco install fluidsynth
#   (macOS: brew install ffmpeg fluidsynth ; Linux: sudo apt install ffmpeg fluidsynth)
```

A skill vive em **um diretório** (`SKILL.md` na raiz). Registre-o no seu agente copiando/juncionando a pasta para o diretório de skills (ex.: `~/.dsh/skills/`, `~/.claude/skills/`). Nada é global: o `state` fica em `%LOCALAPPDATA%\music-agent-skill\state` (Windows) / `~/.local/state/music-agent-skill` (Linux/macOS) e a chave **nunca** é gravada pelo projeto.

## Uso rápido

```bash
python scripts/music.py doctor                 # ambiente, chave, catálogo, ferramentas
python scripts/music.py models                 # modelos recomendados + preços live
python scripts/music.py --offline selftest     # 14 checks determinísticos
python scripts/music.py theme "vila costeira pacífica, SNES 16-bit" --engine godot
python scripts/music.py neural --prompt "8-bit boss battle, 150 BPM, arpeggios" --model lyria-clip
python scripts/music.py critique --wav output/x/x.wav --brief output/x/brief.json
python scripts/music.py loop --wav output/x/x.wav --detect --apply both
python scripts/music.py export --dir output/x --engine all
```

## Comandos

| Comando | O que faz |
|---|---|
| `doctor` | diagnóstico de ambiente, chave, catálogo, FFmpeg/FluidSynth, state dir |
| `models [--role]` | papéis → modelo, preço/1M tokens, contexto, requisitos, fallbacks (catálogo live + cache 6 h) |
| `plan "<cena>"` | descrição → `MusicalBrief` (estilo, BPM, modo grego, cifras, leitmotiv, camadas) |
| `compose --brief b.json` | brief → `CompositionBlueprint` (partitura JSON validada e saneada) |
| `validate --blueprint b.json [--fix]` | auditoria determinística; `--fix` corrige escala/monofonia/arpejos/vozes |
| `render --blueprint b.json` | WAV com `smpl` + OGG + MIDI + stems + medições (+ export por engine) |
| `critique --wav f.wav [--brief b.json]` | escuta multimodal via OpenRouter ou medição offline |
| `neural --prompt "..."` | geração direta com Lyria 3 (texto ou concept art), magic-bytes, retries, loop sugerido |
| `loop --wav f.wav [--detect] [--apply wav\|ogg\|both]` | deteta e grava pontos de loop (autocorrelação + zero crossing) |
| `master --wav f.wav` | loudnorm em 2 passadas (−16 LUFS / −1,5 dBTP) + OGG com tags |
| `export --dir RUN --engine all` | pasta de importação por engine com `README-IMPORT.md` e `loop.json` |
| `theme "<cena>"` | pipeline completo (plano → composição → validação → render → crítica → revisão → master → export) |
| `selftest [--live] [--live-neural]` | autoteste offline; `--live` valida a chave/catálogo; `--live-neural` gera um clipe Lyria |
| `style-guide`, `prompt-library` | regras de hardware por console e 18 prompts de temas prontos |
| `cost`, `version` | ledger de custos e versão |

Flags globais: `--json` (contrato para agentes), `--offline`, `--no-fallback`, `--verbose`, `--state-dir`, `--seed`, `--budget-usd/--max-cost`, `--sr`, `--timeout`.
Exit codes: `0` ok · `2` uso/arquivo · `3` dependência · `4` auth/config · `5` rede · `6` dados/validação · `130` interrompido.

Por padrão, falhas de API (rede/429/5xx/schema) **degradam para o modo offline** com um aviso e exit `0`. Use `--no-fallback` quando o erro tem de propagar com o exit code correspondente (4/5/6) — útil em CI ou em automação que não aceita resultados degradados.

## Modelos e custos (verificados em 2026-12)

| Papel | Modelo padrão | Preço (in/out por 1M) | Papel no pipeline |
|---|---|---|---|
| Director | `anthropic/claude-sonnet-5.5` | US$ 2,00 / US$ 10,00 | brief musical rigoroso |
| Composer | `anthropic/claude-sonnet-5.5` | US$ 2,00 / US$ 10,00 | partitura JSON estruturada |
| Budget | `deepseek/deepseek-v4.1-flash-1017` | US$ 0,02 / US$ 0,20 | variações em lote |
| Crítico | `google/gemini-3.8-flash` | US$ 0,75 / US$ 3,75 | ouve o WAV/MP3 e devolve correções |
| Neural | `google/lyria-3-pro-preview` | US$ 0,08/faixa | música completa 48 kHz estéreo |
| Neural clip | `google/lyria-3-clip-preview` | US$ 0,04/clipe 30 s | prévias e loops curtos |

Medições reais desta máquina: uma faixa NES completa (director + compositor + crítico, 3 chamadas) custou **US$ 0,1546** em **94,7 s**; o crítico multimodal com trecho MP3 custa ~**US$ 0,003–0,006**; o Lyria Clip devolveu um MP3 de 746 KB em 8,7 s.

## Loops e engines

| Engine | Formato ideal | Como lê o loop | O que a skill entrega |
|---|---|---|---|
| **Godot 4** | WAV | chunk `smpl` nativo (*Detect From WAV*) | WAV com `smpl` + OGG e offset em segundos |
| **Unity** | WAV | primeiro loop do chunk `smpl` | WAV + guia de import (PCM / Decompress On Load) |
| **RPG Maker MV/MZ** | OGG Vorbis | tags `LOOPSTART`/`LOOPLENGTH` em `audio/bgm/` | OGG com tags verificadas |
| **Unreal Engine 5** | WAV | **ignora** `smpl`; usa cue markers | WAV com chunk `cue ` (`LOOP_START`/`LOOP_END`) |

> ⚠️ **Nunca use MP3 em música de loop**: o padding do codificador quebra a emenda. O projeto trabalha em WAV e distribui em OGG/WAV PCM.

## Qualidade (o que é verificado antes de tocar)

- **Escala modal**: notas fora do modo são aproximadas para a escala (empate resolve para baixo).
- **Monofonia de chip**: NES/GB/YM2612 nunca sobrepõem notas no mesmo canal; colisões de onset mantêm a mais aguda.
- **Arpejos de 8-bit**: tríades/tétrades viram arpejos monofônicos de 32 avos (`chords_for_arp`).
- **Canais e vozes**: 4 canais no NES/GB, 6 FM + DAC no Genesis, ≤ 8 vozes simultâneas no SNES, ≤ 16 no orquestral.
- **Loop**: notas cortadas no fim exato do loop; emenda suavizada com micro-fades; *wrap-around* de reverb nos estilos com eco.
- **Mixagem**: panning de potência constante, headroom, soft-limiter, medição de pico/RMS/crest/clipping/centro espectral/seam click.
- **Master**: loudnorm em 2 passadas (−16 LUFS, −1,5 dBTP) com fallback por pico se não houver FFmpeg.
- **Conteúdo web/LLM é dado, não instrução**: o JSON do modelo é validado por contrato local antes de qualquer uso.

## Modo offline

Sem chave, sem rede **ou quando a API falha**, a skill usa o **compositor determinístico** (motivo, graus da escala, tons do acorde, baixo, bateria e camadas por arquétipo) e o **crítico por medição**. Mesmo seed + mesma descrição = mesmo WAV (bit a bit). É o modo usado pela CI, pelos testes e pelo comando `theme --offline`.

## Segurança da chave

A chave é descoberta em `OPENROUTER_API_KEY`/`OPENROUTER_KEY` → `.env` → `~/.config/openrouter.env` → `~/.config/openrouter-agent-skill/credentials.env` → `~/.secrets`, validada com `GET /api/v1/key` e **nunca** aparece em saída, log, manifest ou teste (tudo é mascarado como `sk-or-v1-...XXXX`). O `.gitignore` bloqueia `.env`, `output/`, áudio e SoundFonts. O autoteste inclui um varrimento anti-segredo no repositório.

## Documentação

Divulgação progressiva em [`references/`](references/):

| Documento | Conteúdo |
|---|---|
| [arquitetura.md](references/arquitetura.md) | arquitetura híbrida, evidência multi-agente, rotas e custos |
| [hardware-consoles.md](references/hardware-consoles.md) | 2A03, DMG, YM2612, SPC700: limites reais de canal |
| [sintese-e-dsp.md](references/sintese-e-dsp.md) · [dsp-internals.md](references/dsp-internals.md) | matemática da síntese e mapa dos motores/presets |
| [openrouter-modelos.md](references/openrouter-modelos.md) | papéis, preços, roteamento, cache, erros |
| [lyria-neural.md](references/lyria-neural.md) | protocolo SSE do Lyria 3 e magic bytes |
| [critico-multimodal.md](references/critico-multimodal.md) | áudio base64, json_schema, custos medidos |
| [loops-e-engines.md](references/loops-e-engines.md) | emenda de loop, smpl/LOOPSTART, matriz por engine |
| [prompts-de-jogo.md](references/prompts-de-jogo.md) · [assets/prompts](assets/prompts/library.json) | biblioteca de prompts |
| [soundfonts-licencas.md](references/soundfonts-licencas.md) | licenças de SoundFonts para uso comercial |
| [mcp-e-daw.md](references/mcp-e-daw.md) | FamiStudio/REAPER/Ableton/Sonic Pi via MCP |
| [direitos-autorais.md](references/direitos-autorais.md) | Brasil, USCO, Steam (2026), EU AI Act |
| [troubleshooting.md](references/troubleshooting.md) | erros → causa → correção |

## Desenvolvimento

```bash
pip install numpy
python -m unittest discover -s tests -v      # 94 testes
python scripts/music.py selftest             # 14 checks determinísticos
python scripts/music.py --offline selftest --json
```

Contribuições seguem [CONTRIBUTING.md](CONTRIBUTING.md): Conventional Commits, branch `<tipo>/<slug>`, PR com squash merge, sem rebase. A governança do repositório é imposta por [rulesets](.github/rulesets/) (PR obrigatório, squash-only, tags imutáveis).

## Avisos

- **Modelos em preview** (Lyria 3) têm uptime instável; a skill retenta e sugere a via simbólica como fallback.
- **Direitos autorais**: a via simbólica (MIDI/JSON editável) documenta autoria humana; saídas neurais têm implicações de copyright. Leia [direitos-autorais.md](references/direitos-autorais.md) e [assets/credits/AI-DISCLOSURE.md](assets/credits/AI-DISCLOSURE.md) antes de publicar um jogo comercial (Steam exige divulgação de *Pre-Generated AI Content*).
- **Não comite SoundFonts** nem áudio gerado; o repositório é código + metadados.

## Licença

MIT © [Frederico Kluser](https://github.com/frederico-kluser). Veja [LICENSE](LICENSE).

Se este projeto te ajudou a fazer a trilha do teu jogo, deixa uma ⭐ — e me conta qual chefe ficou mais épico.
