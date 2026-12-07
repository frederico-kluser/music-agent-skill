# Assets e recursos da music-agent-skill

Os **recursos de runtime** agora vivem dentro do pacote instalado, para que o
console script funcione fora do checkout:

```
scripts/music_agent/data/
├── prompts/library.json        # 18 prompts de cena
├── engine-templates/*.md       # Godot, Unity, RPG Maker, Unreal
└── blueprints/*.json           # exemplos validáveis
```

A pasta `assets/` deste repositório guarda apenas material de documentação:
créditos, divulgação de IA e notas de SoundFonts. O wheel inclui
`music_agent/data/`; não inclui `assets/`, `references/` nem `guide.md`.

## Comandos que realmente existem

Use `music-agent` (instalado) ou `python scripts/music.py` (checkout). O
`--out` do `render`/`theme` é **diretório**, não arquivo.

```bash
# 1. validar um exemplo (sem rede)
music-agent validate --blueprint scripts/music_agent/data/blueprints/example-nes-boss.json --json

# 2. gerar um tema completo offline (diretório de saída próprio)
music-agent --offline theme "vila calma em Ré dórico, SNES" --out output/vila --stems --engine godot

# 3. re-renderizar um blueprint
music-agent --offline render --blueprint output/vila/blueprint.json --out output/render --sr 44100

# 4. masterizar um WAV que já tem loop (OGG com tags por padrão)
music-agent master --wav output/render/vila.wav

# 5. auditar/detectar loop e gravar metadados sem recodificar
music-agent loop --wav output/render/vila.wav --detect --json
music-agent loop --wav output/render/vila.wav --start 0 --length 96000 --apply both --json

# 6. exportar a execução para uma engine
music-agent export --dir output/vila --engine all --json
```

O `theme` grava `output/<slug>/run.json` (ou o nome único
`<slug>-<run_id>` quando o destino já existe). Os caminhos de áudio no manifesto
são **relativos ao diretório da execução**: leia `run.json` e junte `run_dir` em
vez de adivinhar nomes/globs.

## Flags que mudam o comportamento

| Flag | Efeito |
| :--- | :--- |
| `--out DIR` | diretório de saída; se já existir e não estiver vazio, exige `--force` |
| `--force` | permite reutilizar um diretório de saída (sobrescreve) |
| `--stems` | grava um WAV/MIDI por camada |
| `--engine NOME` | exporta ao final (godot, unity, rpgmaker, unreal, all) |
| `--backend dsp\|fluidsynth\|auto` | SoundFont apenas para SNES/orquestral, se disponível |
| `--soundfont ARQUIVO` | banco local; a skill não baixa samples |
| `--no-fallback` | erro terminal em vez de compositor/crítico offline |
| `--budget-usd/--max-cost` | teto duro por execução; chamadas são admitidas antes do POST |
| `--max-revisions N` | tentativas após a primeira composição (total = N + 1) |

## Blueprints de exemplo

| Arquivo | Estilo | Uso |
| :--- | :--- | :--- |
| `example-nes-boss.json` | NES 2A03 | chefe em frígio dominante, arpejo em semicolcheias |
| `example-genesis-street.json` | Genesis FM + DAC | 5 FM + bateria |
| `example-snes-village.json` | SNES | vila dorica com camadas |

Valide com `validate` (sem `--fix`, o JSON de entrada não é alterado; com
`--fix --out`, os reparos são gravados em um novo arquivo).
