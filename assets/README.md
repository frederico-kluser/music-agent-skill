# Assets da music-agent-skill

Mapa dos assets estáticos que acompanham a skill: biblioteca de prompts de cena, blueprints de exemplo, templates de importação por engine, instruções de SoundFonts e modelo de divulgação de IA. Tudo aqui é **texto/JSON versionado** — nenhum binário (`.sf2`, `.wav`, `.ogg`) entra no repositório.

## 1. Árvore

```
assets/
├── README.md                        # este mapa
├── prompts/
│   └── library.json                 # 18 prompts prontos (simbólico + neural), pt-BR + inglês
├── blueprints/
│   ├── example-nes-boss.json        # NES 8-bit: 2 intro + 8 loop, F# frígio dominante, 152 BPM, 4 canais
│   ├── example-snes-village.json    # SNES 16-bit: 3 camadas, Ré dórico, 108 BPM, 6 tracks, 8 vozes
│   └── example-genesis-street.json  # Genesis FM: 6 tracks, Mi menor, 136 BPM, exploration/combat
├── engine-templates/
│   ├── godot.md                     # importação Godot 4 (WAV smpl + OGG Loop Offset)
│   ├── unity.md                     # importação Unity (PCM, smpl, dois AudioSource + PlayScheduled)
│   ├── rpgmaker.md                  # RPG Maker MV/MZ (OGG LOOPSTART/LOOPLENGTH, audio/bgm e audio/me)
│   └── unreal.md                    # Unreal 5 (cue markers, MetaSounds, Quartz)
├── soundfonts/
│   └── README.md                    # licenças, instalação do FluidSynth, fallback DSP, .gitignore
└── credits/
    └── AI-DISCLOSURE.md             # modelos pt-BR/EN para Steam (Pre-Generated e Live-Generated)
```

## 2. Como a CLI usa cada asset

A CLI (`python scripts/music.py`) lê os assets por caminho relativo à raiz do projeto:

| Comando | Asset consumido | O que acontece |
| :--- | :--- | :--- |
| `prompt-library` | `assets/prompts/library.json` | Lista a biblioteca; você escolhe um `id` para inspirar `plan`, `compose` ou `theme` |
| `validate --blueprint <arquivo>` | `assets/blueprints/*.json` (ou o seu) | Valida o schema, a escala modal, a monofonia 8-bit e os limites de hardware |
| `render --blueprint <arquivo>` | blueprint validado | Renderiza WAV (DSP 8-bit ou FluidSynth MIDI) com metadados de loop |
| `critique --wav <arquivo>` | WAV renderizado + brief | Envia o áudio ao Crítico Multimodal e devolve correções |
| `export --dir <saída> --engine <engine>` | `assets/engine-templates/<engine>.md` | Monta o pacote de entrega com os áudios e as instruções de importação da engine |
| `loop --wav <arquivo>` | WAV | Detecta/grava pontos de loop (chunk `smpl` e tags OGG) |
| `master --wav <arquivo> --ogg` | WAV | Loudnorm em 2 passadas, OGG Vorbis e `LOOPSTART`/`LOOPLENGTH` |
| `doctor` | `assets/soundfonts/README.md` (referência) | Diagnostica dependências (Python, FluidSynth, FFmpeg) e aponta o banco |
| `theme "<descrição>"` | tudo acima | Fluxo completo: brief → compose → validate → render → critério → master → export |

Saída padrão do fluxo `theme`: `output/<slug>/{<slug>.wav, <slug>.ogg, brief.json, blueprint.json, critique.json, run.json, stems/*}`.

O `export` copia o template da engine escolhida como `README-IMPORT.md` e grava um `loop.json` com os números exatos de importação (`loop_start_samples`, `loop_length_samples`, `loop_start_seconds`, `loop_length_seconds`, `godot_loop_offset_seconds`, `rpgmaker_loopstart`, `rpgmaker_looplength`, ...). Assim, quem importa não precisa recalcular nada no import dock.

Exemplo de uso dos assets de exemplo:

```bash
# listar a biblioteca de prompts
python scripts/music.py prompt-library

# validar e renderizar o chefe NES de exemplo
python scripts/music.py validate --blueprint assets/blueprints/example-nes-boss.json
python scripts/music.py render --blueprint assets/blueprints/example-nes-boss.json --out output/nes-boss.wav

# exportar para uma engine
python scripts/music.py export --dir output/nes-boss --engine godot
```

## 3. `prompts/library.json`

18 entradas, uma por cena/arquétipo. Cobre os quatro modelos do guia (chefe final 8-bit, vila 16-bit em camadas, fase cyberpunk FM e tema principal via concept art) mais menu, vitória, game over, masmorra, floresta, deserto, horror cósmico, mundo celestial, overworld, mercado/vila noturna, batalha final 16-bit, chefe de 2ª fase, créditos e pausa.

Campos de cada entrada:

| Campo | Tipo | Regra |
| :--- | :--- | :--- |
| `id` | string | kebab-case, único |
| `title` | string | pt-BR |
| `style` | enum | `nes_8bit`, `gb_8bit`, `genesis_16bit`, `snes_16bit`, `orchestral_theme` |
| `scene` | string | descrição narrativa pt-BR |
| `mode` | enum | `major`, `minor`, `dorian`, `phrygian`, `lydian`, `mixolydian`, `harmonic_minor`, `phrygian_dominant`, `locrian`, `pentatonic_minor` |
| `bpm` | int | 60–200 |
| `beats_per_bar` | int | 3–7 |
| `tags` | string[] | busca/filtro (ex.: `boss`, `8bit`, `one-shot`) |
| `symbolic_prompt` | string | pt-BR; sempre com BPM, modo, compasso, intro/loop, papéis de canal, arpejos, baixo e bateria |
| `neural_prompt` | string | **inglês**; instrumentação, energia, estrutura, instrumental, loopable (formato Lyria 3) |
| `notes` | string | pt-BR; justificativa musical da escolha de modo/BPM/textura |

Canções one-shot (`vitoria-one-shot`, `game-over-one-shot`) descrevem no `symbolic_prompt` que não há loop e que o arquivo não deve receber tags de repetição.

## 4. `blueprints/*.json` — CompositionBlueprint

O contrato tipado vive em `scripts/music_agent/schemas.py`; o JSON é o mesmo formato trocado com os LLMs via *structured outputs*. Estrutura:

```json
{
  "brief": {
    "title": "...", "style": "nes_8bit", "bpm": 152, "beats_per_bar": 4,
    "intro_bars": 2, "loop_bars": 8, "root_midi_pc": 6, "mode": "phrygian_dominant",
    "chord_progression": ["i", "bII", "iv", "i"],
    "leitmotif_intervals": [0, 1, 4, 7],
    "arrangement_notes": "...", "loop_type": "loop",
    "adaptive_layers": []
  },
  "tracks": [
    {
      "name": "pulse1_lead", "role": "lead", "layer": "exploration",
      "gm_program": 80, "nes_duty": 0.25, "pan": 0.0,
      "notes": [
        {"pitch": 66, "start_beat": 0.0, "duration_beats": 0.5, "velocity": 100}
      ],
      "chords_for_arp": []
    }
  ]
}
```

### 4.1 Brief

| Campo | Tipo | Limite |
| :--- | :--- | :--- |
| `style` | enum | os 5 estilos de console/tema |
| `bpm` | int | 60–200 (cada estilo tem faixa própria no `STYLE_PROFILE`) |
| `beats_per_bar` | int | 3–7 |
| `intro_bars` | int | 0–8 |
| `loop_bars` | int | 4–32 (ao menos 4) |
| `root_midi_pc` | int | 0–11 (C=0 … B=11) |
| `mode` | enum | os 10 modos gregos/escalas suportados |
| `loop_type` | enum | `loop` ou `one_shot` |
| `adaptive_layers` | string[] | só estilos em camadas (Genesis/SNES/orquestral); `[]` em 8-bit |
| `chord_progression` / `leitmotif_intervals` | string[] / int[] | progressão simbólica e motivo em semitons |

### 4.2 Track

| Campo | Tipo | Regra |
| :--- | :--- | :--- |
| `role` | enum | `lead`, `harmony_arp`, `bass`, `drums`, `pad`, `counter`, `strings`, `percussion` |
| `layer` | enum | `exploration`, `tension`, `combat` |
| `gm_program` | int | 0–127 (General MIDI) |
| `nes_duty` | float | 0.125, 0.25 ou 0.5 |
| `pan` | float | −1.0 a 1.0 |
| `notes` | NoteEvent[] | `pitch` 24–108, `start_beat ≥ 0`, `duration_beats > 0`, `velocity` 1–127 |
| `chords_for_arp` | ChordBlock[] | 2–4 pitches por bloco; o validador expande em arpejo monofônico de 0.125 de batida |

### 4.3 Regras de qualidade aplicadas aos exemplos

- Todas as notas melódicas pertencem à escala `root_midi_pc` + `mode` (bateria é isenta).
- Nenhuma nota passa de `(intro_bars + loop_bars) × beats_per_bar` batidas.
- Tracks 8-bit são **monofônicas** (sem sobreposição de notas), incluindo a bateria dos exemplos.
- No NES, o baixo (triângulo) fica entre 36 e 52 e a bateria usa apenas 36 (bumbo), 38 (caixa) e 42 (chimbal).
- Todos os compassos têm conteúdo em todas as tracks (sem lacunas).
- O SNES não passa de 8 vozes simultâneas (6 tracks com cordas em díades = no máximo 7 vozes).
- `chords_for_arp` cobre o timeline inteiro no chefe NES, de modo que a expansão preenche todos os compassos.

### 4.4 Resumo dos exemplos

| Arquivo | Estilo | BPM | Modo (root) | Estrutura | Tracks |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `example-nes-boss.json` | `nes_8bit` | 152 | F# frígio dominante (6) | 2 intro + 8 loop, 4/4 | 4 (lead, harmony_arp, bass, drums) |
| `example-snes-village.json` | `snes_16bit` | 108 | D dórico (2) | 2 intro + 8 loop, 4/4 | 6 (2 exploration, 2 tension, 2 combat) |
| `example-genesis-street.json` | `genesis_16bit` | 136 | E menor (4) | 2 intro + 8 loop, 4/4 | 6 (3 exploration, 3 combat) |

## 5. Modelo de loop (como ler os metadados)

```
segundos_por_batida = 60 / bpm
intro_beats = intro_bars × beats_per_bar
loop_beats  = loop_bars × beats_per_bar
total_beats = intro_beats + loop_beats

LOOPSTART  = arredondar(intro_beats × segundos_por_batida × sample_rate)
LOOPLENGTH = arredondar(loop_beats  × segundos_por_batida × sample_rate)
```

- WAV: chunk RIFF `smpl` com `loop_start`/`loop_end` em **amostras**.
- OGG: comentários `LOOPSTART`/`LOOPLENGTH` em **amostras**.
- Faixas com reverb (SNES/orquestral) usam *reverb-tail wrap-around*: renderiza intro + duas passadas de loop e o loop começa na segunda passada, com a cauda do eco já embutida.
- Jingles `one_shot` não recebem metadados de loop.
- Engines: Godot lê `smpl` nativo e usa Loop Offset em segundos no OGG; Unity exige PCM e usa dois `AudioSource` + `PlayScheduled`; RPG Maker lê `LOOPSTART`/`LOOPLENGTH` em OGG; Unreal ignora os dois e usa cue markers (`cue `)/MetaSounds. Detalhes em [`engine-templates/`](engine-templates/godot.md).

## 6. `engine-templates/`

Quatro guias operacionais curtos, um por engine, com checklist de importação, tabela de configuração, exemplos de código e pegadinhas:

- [`godot.md`](engine-templates/godot.md) — Loop Mode = Detect From WAV; OGG Loop Offset em segundos; stems com crossfade por volume; GDScript.
- [`unity.md`](engine-templates/unity.md) — Compression PCM; intro+loop com dois AudioSource e `PlayScheduled`; camadas e crossfade em C#.
- [`rpgmaker.md`](engine-templates/rpgmaker.md) — OGG com tags em `audio/bgm`, jingles em `audio/me`; chamadas de `AudioManager`; conversão e auditoria das tags.
- [`unreal.md`](engine-templates/unreal.md) — chunk `cue ` e script para embutir marcadores; SoundWave/MetaSounds/Sound Cue; Quartz por BPM.

## 7. `soundfonts/README.md`

Tabela de licenças (GeneralUser GS v2.0.3, FluidR3/MuseScore MIT, YaruChipFont, 8BitSf CC BY 4.0, VSCO 2 CC0, FreePats, OPL-3 CC BY-SA ⚠️, EVITAR Arachno/ROM), instalação do FluidSynth por SO, convenção do caminho `soundfonts/GeneralUser_GS.sf2`, por que não versionar binários, fallback DSP próprio para 8-bit e checklist de auditoria de licença.

## 8. `credits/AI-DISCLOSURE.md`

Modelos de texto para Steam (Pre-Generated AI Content e Live-Generated AI Content), página de loja, créditos in-game e auditoria interna, em pt-BR e inglês, com placeholders `{{...}}`, categorias da politica de janeiro de 2026, notas sobre o EU AI Act Art. 50/SynthID e sobre autoria humana (Lei 9.610/1998 e USCO).

## 9. Convenções para editar os assets

1. **JSON válido e UTF-8:** valide com `python -c "import json;json.load(open(r'assets/prompts/library.json', encoding='utf-8'))"` (e o mesmo para os blueprints).
2. **Blueprint novo:** copie um exemplo para `assets/blueprints/meu-tema.json`, ajuste o brief, rode `python scripts/music.py validate --blueprint assets/blueprints/meu-tema.json` antes de commitar.
3. **Prompt novo:** acrescente um objeto em `prompts/library.json`, mantenha `id` único e preencha todos os campos; `symbolic_prompt` em pt-BR e `neural_prompt` em inglês.
4. **Sem binários:** `.sf2`, `.sfz` e áudio ficam fora do git (ver `.gitignore` em `soundfonts/README.md`).
5. **pt-BR na documentação:** todo texto explicativo deste diretório é em português; isso vale para títulos, tabelas, notas de justificativa e mensagens de exemplo.
6. **Nomes semânticos:** `name` das tracks em snake_case curto (`pulse1_lead`, `timpano_combate`), `id` de prompt em kebab-case.
7. **Não edite a saída do composer:** se o LLM gerar um blueprint fora da escala, o fluxo é `validate --fix` (ou corrigir o brief/prompt), não mascarar o problema no JSON.

## 10. Ligações

- Guia completo do projeto: [`../guide.md`](../guide.md)
- Referências técnicas: [`../references/`](../references/)
- Contratos da CLI: [`../references/arquitetura.md`](../references/arquitetura.md)
- Licenças de banco: [`soundfonts/README.md`](soundfonts/README.md)
- Divulgação de IA: [`credits/AI-DISCLOSURE.md`](credits/AI-DISCLOSURE.md)
