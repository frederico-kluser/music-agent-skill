# music-agent-skill

**Agent skill que compõe, renderiza e masteriza músicas de games** combinando
LLMs (OpenRouter) com DSP local determinístico, validação musical e um crítico
que escuta o áudio. Funciona 100% offline (sem chave) e exporta WAV/OGG/MIDI
prontos para Godot, Unity, RPG Maker e Unreal.

[![CI](https://github.com/frederico-kluser/music-agent-skill/actions/workflows/ci.yml/badge.svg)](https://github.com/frederico-kluser/music-agent-skill/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/)

## Instalação

```bash
python -m pip install .            # console script: music-agent
# a partir do checkout, sem instalar:
python scripts/music.py --help
```

Requisito obrigatório: **Python 3.10+ e NumPy**. Opcionais: FFmpeg
(loudnorm/OGG), FluidSynth + SoundFont (backend de amostras), FFprobe.

O wheel inclui os recursos de runtime (`music_agent/data/`): biblioteca de 18
prompts, templates de engine e blueprints. O `guide.md` de pesquisa **não** é
distribuído no Git; o pacote não o inclui.

## Uso rápido

```bash
# diagnóstico (ambiente, recursos, chave, catálogo, ferramentas)
music-agent doctor
music-agent --offline doctor          # sem tocar na rede

# pipeline completo offline (sem chave/API)
music-agent --offline theme "vila calma em Ré dórico, SNES" \
  --out output/vila --stems --engine godot

# pipeline online com Claude + crítico Gemini (teto duro)
music-agent theme "chefe final em F# frígio dominante, NES 8-bit" \
  --style nes_8bit --max-revisions 2 --budget-usd 0.30 --stems
```

O `theme` grava `run.json` com status (`approved`, `review`, `invalid`,
`budget_exceeded`), custo observado/estimado, modelo efetivamente usado por
etapa, revisões e hashes dos arquivos. Os caminhos de áudio no manifesto são
relativos ao diretório da execução.

## O que cada comando faz

| Comando | Produz |
| :--- | :--- |
| `plan` | `MusicalBrief` (estilo, BPM, métrica, tônica/modo, cifras, forma, camadas) |
| `compose` | `CompositionBlueprint` validado/saneado |
| `validate` | relatório 0–100; `--fix --out novo.json` grava reparos |
| `render` | master WAV com `smpl`/cue, OGG com tags, MIDI, stems, medições |
| `critique` | `AudioCritique` (aprovado, nota, 3 eixos, correções) |
| `neural` | Lyria 3 via SSE; sidecar JSON com modelo/custo/loop |
| `loop` | detecta/applica loop sem recodificar o WAV |
| `master` | loudnorm 2 passadas + OGG com `LOOPSTART`/`LOOPLENGTH` |
| `export` | pacote por engine com `README-IMPORT.md` e `loop.json` |
| `theme` | pipeline completo + manifesto auditável |
| `models`, `cost`, `doctor`, `selftest`, `style-guide`, `prompt-library` | operação/diagnóstico |

Flags globais: `--json`, `--offline`, `--verbose`, `--sr`, `--budget-usd/--max-cost`,
`--timeout`, `--no-fallback`, `--force`, `--run-id`, `--stems`, `--engine`,
`--backend dsp|fluidsynth|auto`, `--soundfont`, `--seed`, `--style`, `--bpm`,
`--max-revisions`, `--no-critic`, `--dry-run`, `--allow-partial`.

## Pipeline

1. **Brief** — diretor LLM (ou parser offline) produz o contrato tipado.
2. **Composição** — compositor LLM escreve pistas/notas; validator local trava
   campos, escala, canais, métrica e forma. Se o modelo falhar, compositor
   determinístico assume (salvo `--no-fallback`).
3. **QA** — `qa.py` corrige aritmética, encaixe escala∩tessitura, monofonia,
   percussão, pan por hardware e orçamento de vozes. Blueprint com erro não
   renderiza.
4. **Render/crítica** — DSP local (ou SoundFont opcional) gera áudio; o crítico
   ouve um trecho com a emenda do loop. Reprovação gera nova composição; QA alto
   não substitui aprovação artística.
5. **Entrega** — emenda sem clique, loudnorm, OGG com tags, MIDI editável,
   stems, export e `run.json`.

## Preços

- Texto: USD por 1M de tokens (catálogo/cache; fallback estático documental).
- Lyria: USD por **geração** (0,08 Pro / 0,04 Clip na referência estática).
- `--budget-usd` é admitido **antes de cada POST**; custo desconhecido é
  estimado/reservado, nunca zero. Ao esgotar, a faixa é concluída offline e o
  status fica `budget_exceeded` (sem novas cobranças).

## Loops

- `smpl.loop.end` é inclusivo; `LOOPLENGTH` é contagem (`end-start+1`).
- `loop --apply wav` preserva o PCM e chunks desconhecidos.
- Em SNES/orquestral há **wrap-around**: o arquivo contém intro + duas passagens
  e o loop começa na segunda; o tamanho maior é intencional.
- Importe o WAV com loop detectado (Godot/Unity), o OGG com tags (RPG Maker) ou
  use cue markers (Unreal). MP3 em loop nunca.

Detalhes por engine na pasta de export e em
[`references/loops-e-engines.md`](references/loops-e-engines.md).

## Segurança e privacidade

A chave é descoberta em `OPENROUTER_API_KEY`/`.env`/config do usuário/`~/.secrets`
e validada via `GET /key`. Uma chave descoberta automaticamente só vai para
`openrouter.ai` em HTTPS; endpoints alternativos exigem credencial explícita.
Mensagens, manifests e resumos redigem chave, `Authorization` e base64. O
`selftest` inclui varredura anti-segredo. Sem chave, use `--offline`.

## Documentação

- [`SKILL.md`](SKILL.md) — contrato operacional para agentes.
- [`references/arquitetura.md`](references/arquitetura.md) — desenho e artefatos.
- [`references/loops-e-engines.md`](references/loops-e-engines.md) — metadados e matriz por engine.
- [`references/critico-multimodal.md`](references/critico-multimodal.md) — áudio de entrada e validação.
- [`references/openrouter-modelos.md`](references/openrouter-modelos.md) — papéis, cobrança, orçamento.
- [`references/troubleshooting.md`](references/troubleshooting.md) — exit codes e fallback.
- [`references/errata-guia.md`](references/errata-guia.md) — divergências do documento de pesquisa.
- [`assets/README.md`](assets/README.md) — recursos, blueprints e comandos.
- [`references/soundfonts-licencas.md`](references/soundfonts-licencas.md) e
  [`references/direitos-autorais.md`](references/direitos-autorais.md) — licenças e divulgação.

## Desenvolvimento

```bash
python -m unittest discover -s tests -v
python scripts/music.py --offline selftest --json
python scripts/music.py --offline doctor --json
```

O CI roda lint, matriz Python/OS, testes, autoteste, validação dos blueprints,
smoke do pipeline offline, build de wheel e checagem de Conventional Commits.

## Licença

MIT — veja [LICENSE](LICENSE). Conteúdo gerado por IA exige divulgação
adequada; leia [`assets/credits/AI-DISCLOSURE.md`](assets/credits/AI-DISCLOSURE.md).
