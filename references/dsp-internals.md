# DSP internals: motores, presets e mapeamento de timbres

Este é o mapa interno do motor de áudio: qual console usa qual sintetizador, quais presets existem, como um
programa General MIDI vira timbre, como a bateria é mapeada, quantas vozes cabem e como escrever um preset
novo. A fonte executável é `scripts/music_agent/dsp.py` (geradores, presets e mix) e `schemas.py` (perfis de
hardware, programas GM padrão, mapa de bateria, prioridades).

## Console → motor → preset

| Estilo | Motor de render | Geradores usados | Seleção de timbre |
| :---- | :---- | :---- | :---- |
| `nes_8bit` | DSP 8-bit próprio | `render_pulse`, `render_triangle`, `render_noise`, `render_drum` | por papel: lead/arp = pulse com `nes_duty`; bass = triângulo; drums = LFSR |
| `gb_8bit` | DSP 8-bit próprio | `render_pulse`, `render_wave_channel`, `render_noise` | lead/arp = pulse; bass = wave; pad = wave serrada; drums = LFSR |
| `genesis_16bit` | DSP FM próprio | `render_fm`, `render_drum` | `GENESIS_FM_PRESET_BY_ROLE` |
| `snes_16bit` | DSP wavetable (render do `theme`; o MIDI exportado pode ir a FluidSynth/DAW) | `render_wavetable`, `render_drum`, `add_reverb` | `instrument_for(role, gm_program, style)` |
| `orchestral_theme` | DSP wavetable (idem) | `render_wavetable`, `render_drum`, `add_reverb` | `instrument_for()` |

O roteamento por nota acontece em `dsp.render_note(style, track, pitch, duration, velocity, sr)`: primeiro
drums/percussion, depois 8-bit por papel, depois Genesis FM por papel, por fim wavetable escolhido pelo GM.
FluidSynth é um helper opcional (`audio.render_with_fluidsynth()`) para o MIDI exportado — o `theme` usa
sempre o DSP, então a skill nunca falha por falta de banco de sons.

## Presets FM (YM2612) — `dsp._fm_preset`

Os presets são dicionários com `alg` (algoritmo), `ratios` (razão de cada operador), `index` (índice de
modulação), `levels` (volume por operador) e `decays` (decaída por operador). O algoritmo 0 é a série
0→1→2→3; consulte a tabela de algoritmos em [sintese-e-dsp.md](sintese-e-dsp.md).

| Preset | Alg | Ratios | Index | Caráter |
| :---- | :-: | :---- | :---- | :---- |
| `slap_bass` | 0 | 1, 2, 1, 0.5 | 3.4, 1.6, 0, 0 | slap metálico do Genesis; ataque forte, decaída média |
| `fm_brass` | 2 | 1, 2, 3, 1 | 2.2, 1.4, 0, 0 | metais FM brilhantes (`counter`/`strings` no Genesis) |
| `fm_lead` | 0 | 1, 2, 1, 1 | 4.2, 2.4, 0, 0 | lead cortante, índice alto |
| `fm_bell` | 5 | 1, 3.5, 7, 11 | 0, 0, 0, 0 | aditivo, sino cristalino (`harmony_arp`/`percussion`) |
| `fm_epiano` | 1 | 1, 2, 1, 1 | 1.4, 0, 0, 0 | piano elétrico suave |
| `fm_pad` | 4 | 1, 0.5, 2, 1 | 0.5, 0, 0, 0 | pad quente, modulação baixa |

Mapa papel → preset (`GENESIS_FM_PRESET_BY_ROLE`):

| Papel | Preset | Papel | Preset |
| :---- | :---- | :---- | :---- |
| `lead` | `fm_lead` | `pad` | `fm_pad` |
| `harmony_arp` | `fm_bell` | `counter` | `fm_brass` |
| `bass` | `slap_bass` | `strings` | `fm_brass` |
| `percussion` | `fm_bell` | — | — |

## Presets de wavetable/aditiva — `dsp.WAVETABLE_PRESETS`

Cada preset define `harmonics` (pares harmônica/amplitude), envelope ADSR (`attack`, `decay`, `sustain`,
`release`), opcionais `vibrato_hz`, `vibrato_cents`, `detune` (em cents), `pluck`, `noise`, `breath`.
A síntese descarta harmônicas acima de Nyquist (`h × freq >= sr/2`), o que faz o bandlimiting de graça.

| Preset | Harmônicas principais | Envelope / caráter | Uso típico |
| :---- | :---- | :---- | :---- |
| `strings` | 1, 2, 3, 4, 5, 7 | attack 0,18 s; sustain 0,85; vibrato 5,2 Hz; detune 6 cents | naipes de cordas SNES/temas |
| `flute` | 1, 2, 3 | attack 0,05; sustain 0,8; vibrato 5,8 Hz; `breath` 0,05 | melodia lead SNES |
| `harp` | 1, 2, 3, 4, 5 | `pluck`, decay 0,5; release 0,3 | arpejos (`harmony_arp`) |
| `musicbox` | 1, 3, 6, 9 | `pluck`, decay 0,35 | memória, intro, game over |
| `choir` | 1, 2, 3, 4, 6 | attack 0,22; sustain 0,8; vibrato 4,6 Hz | `pad`, coro |
| `brass` | 1..7 | attack 0,03; sustain 0,75 | fanfarras, metais |
| `horn` | 1, 2, 3, 4, 5 | attack 0,08; sustain 0,78 | contramelodia (`counter`) |
| `bass` | 1, 2, 3, 4 | attack 0,008; sustain 0,6 | baixo GM 32–39 |
| `piano` | 1..6 | `pluck`, decay 0,9 | temas acústicos |
| `guitar` | 1..5 | `pluck`, decay 0,55 | vila, acústico |
| `organ` | 1, 2, 3, 4, 6, 8 | sustain 0,95 | igreja, tensão |
| `timpani` | 1, 2, 3 | `pluck` + `noise` 0,12 | percussão orquestral |
| `saw_lead` | 1..8 | sustain 0,7; vibrato 5,5 Hz | lead de tema orquestral |
| `bell` | 1, 3, 5, 7, 11 | `pluck`, decay 0,9 | sinos, itens, êxtase |

## MIDI GM → timbre

`dsp.GM_TO_PRESET` aproxima famílias GM; `instrument_for(role, gm_program, style)` decide em três passos:
(1) `drums` → `"drums"`, `percussion` → `"timpani"`; (2) se o programa está no mapa e o papel é
lead/harmony_arp/counter, usa o preset mapeado; (3) se o preset mapeado é coerente com o papel (baixo,
cordas, coro, metais, trompa, harpa, piano, guitarra, órgão, tímpano), usa; caso contrário cai nos defaults
por papel.

| Programa GM | Preset | Programa GM | Preset |
| :-: | :---- | :-: | :---- |
| 0 | `piano` | 52–54 | `choir` |
| 4 | `piano` (epiano aproximado) | 56–59, 61–63 | `brass` |
| 11 | `musicbox` | 60 | `horn` |
| 13, 14 | `bell` | 64–75 | `flute` |
| 16, 19 | `organ` | 80–85 | `saw_lead` |
| 24, 25 | `guitar` | 88 | `bell` |
| 32–39 | `bass` | 90–94 | `choir` (pad_soft) |
| 40–45, 48–51, 55 | `strings` | 46 | `harp` |
| 47 | `timpani` | — | — |

Defaults por papel quando não há mapeamento (`instrument_for`): `lead` = `saw_lead` em `orchestral_theme` e
`flute` nos demais; `harmony_arp` = `harp`; `bass` = `bass`; `pad` = `choir`; `counter` = `horn`;
`strings` = `strings`; `percussion` = `timpani`; fallback = `strings`.

Programas padrão usados pelo Compositor por estilo (`schemas.DEFAULT_GM` e `DEFAULT_GM_GENESIS`):

| Papel | 16-bit/temas | Genesis |
| :---- | :-: | :-: |
| `lead` | 73 (flute) | 81 (lead synth) |
| `harmony_arp` | 46 (harp) | 14 (tubular bells) |
| `bass` | 33 (e-bass finger) | 36 (slap bass) |
| `pad` | 52 (choir aahs) | 89 (pad warm) |
| `counter` | 60 (french horn) | 62 (synth brass) |
| `strings` | 48 (string ensemble) | — |
| `percussion` | 47 (timpani) | — |

## Mapa de bateria (GM) — `schemas.DRUM_MAP`

| Nome | Nota | Nome | Nota |
| :---- | :-: | :---- | :-: |
| `kick` | 36 | `tom_low` | 41 |
| `kick2` | 35 | `tom_mid` | 47 |
| `rim` | 37 | `tom_high` | 50 |
| `snare` | 38 | `crash` | 49 |
| `clap` | 39 | `ride` | 51 |
| `hat` / `hat_closed` | 42 | `tambourine` | 54 |
| `hat_open` | 46 | `cowbell` | 56 |

Notas válidas: 35–59 (`VALID_DRUM_NOTES`). `render_drum(pitch, ...)` escolhe o som por faixa de pitch:

| Pitch | Som sintetizado |
| :---- | :---- |
| ≤ 37 | kick (sweep de 120→45 Hz + click de ruído) |
| 38–40 | snare (corpo 190 Hz + ruído branco; menos ruído no NES) |
| 41–44 | toms (frequência fixa por pitch) |
| 45–46 | open hat (ruído metálico longo) |
| 47–49 | crash |
| 50–51 | ride |
| ≥ 52 | hats/percussão metálica curta |

O validador `qa.sanitize_composition()` aproxima qualquer nota de bateria inválida para a mais próxima do
mapa; `validate` emite o aviso `invalid_drums` quando há notas fora de 35–59.

## Densidade de vozes e prioridade

O teto de vozes por estilo está em `STYLE_PROFILE["max_voices"]` (4 NES/GB, 7 Genesis, 8 SNES, 16
orquestral). O orçamento é aplicado em `qa.apply_voice_budget()`: quando a polifonia instantânea excede o
teto, notas de menor `ROLE_PRIORITY` e menor velocity são encurtadas ou removidas, com registro em
`fixes`. Prioridade (maior = mais importante):

| Papel | Prioridade | Papel | Prioridade |
| :---- | :-: | :---- | :-: |
| `drums` | 100 | `counter` | 60 |
| `lead` | 90 | `strings` | 55 |
| `bass` | 80 | `percussion` | 50 |
| `harmony_arp` | 70 | `pad` | 40 |

Regras práticas de densidade: em 8-bit, uma nota por canal (lead, arpejo, baixo, bateria) e nenhum acorde;
em SNES, acordes de até 3 notas em `pad`/`strings` cabem, mas junto com melodia + baixo + bateria já se
chega a 8 vozes; em orquestral, o teto é 16, e `qa` avisa quando a densidade passa de 14 notas/s
(`too_dense`).

Ganho de mixagem por papel (`dsp.ROLE_GAIN`): drums 0,95; lead 0,82; bass 0,78; harmony_arp 0,55; strings
0,55; percussion 0,55; counter 0,50; pad 0,48. O pan usa `constant_power_pan()` e o teto final é 0,89 com
`soft_clip` — ver [sintese-e-dsp.md](sintese-e-dsp.md).

## Loudness-alvo

| Uso | LUFS | True Peak | Onde configurar |
| :---- | :-: | :-: | :---- |
| Trilha no jogo (padrão) | −16 | −1,5 dBTP | `master --lufs -16`, `export_ogg(target_lufs=...)` |
| Álbum/streaming | −14 | −1,0 dBTP | `master --lufs -14` |
| Medição bruta (WAV de render) | sem normalização | — | `render` (headroom 0,89 de pico) |

O render DSP já sai com pico 0,89; `master`/`export_ogg` aplicam loudnorm em duas passadas para chegar ao
alvo. Não normalize duas vezes: se rodou `master`, não rode `master` de novo sem conferir a medição.

## Contrato de função para um novo preset

Para adicionar um instrumento, siga um dos três caminhos, sempre com funções **puras e determinísticas**
(mesma entrada → mesma saída, sem estado global):

### 1. Wavetable aditivo (SNES/orquestral)

```python
# dsp.WAVETABLE_PRESETS["meu_timbre"] = {...}
WAVETABLE_PRESETS["glasspad"] = {
    "harmonics": ((1, 1.0), (2, 0.4), (4, 0.2), (7, 0.1)),   # (harmônica, amplitude)
    "attack": 0.12, "decay": 0.3, "sustain": 0.7, "release": 0.25,
    "vibrato_hz": 4.8, "vibrato_cents": 5.0, "detune": 3.0,   # opcionais
}
```

Requisitos: amplitudes em 0–1; `attack`/`decay`/`release` em segundos; harmônicas inteiras ≥ 1 (as acima de
Nyquist são descartadas automaticamente); nada de random sem semente fixa.

### 2. FM (Genesis)

```python
# dsp._fm_preset: adicione uma entrada ao dicionário de presets
"fm_glass": dict(
    alg=2, ratios=(1.0, 2.0, 4.0, 1.0), index=(1.8, 1.0, 0.0, 0.0),
    levels=(1.0, 0.6, 0.4, 1.0), decays=(1.4, 2.2, 3.5, 0.8),
),
```

Requisitos: `alg` em 0–5 (`FM_ALGORITHMS`); quatro `ratios`, `index`, `levels`, `decays`; `decays` em
unidades de 1/s (quanto maior, mais rápido decai); depois registre o preset em
`GENESIS_FM_PRESET_BY_ROLE` ou em `GM_TO_PRESET`/`instrument_for` se ele vier de programa GM.

### 3. Gerador de função (novo sintetizador)

```python
def render_meu_oscilador(freq: float, duration: float, volume: float = 0.3,
                         sr: int = SR, *, velocity: float = 1.0) -> np.ndarray:
    """Contrato: float32 mono, comprimento int(sr * duration), pico <= 1.0, bordas com fade."""
    n = _n_samples(duration, sr)
    if freq <= 0:
        return np.zeros(n, dtype=np.float32)
    t = np.arange(n, dtype=np.float32) / float(sr)
    signal = ...                      # síntese
    signal = _fade_edges(signal, sr, 0.002, 0.004)
    return (signal * float(volume) * float(velocity)).astype(np.float32)
```

Regras do contrato:

1. Devolver `np.ndarray` **float32** de 1 canal; o mix converte para estéreo.
2. Respeitar `freq <= 0` devolvendo zeros (nunca lançar exceção no caminho de render).
3. Aplicar `_fade_edges` (anti-click) antes de retornar.
4. Não normalizar internamente para 1,0: o volume do papel é aplicado pelo mix.
5. Registrar o novo gerador em `dsp.render_note()` (decisão por estilo/papel) e documentá-lo aqui e em
   `assets/` se virar preset de biblioteca.
6. Cobrir com um teste offline: renderizar uma nota, checar `dtype`, comprimento, pico e ausência de NaN;
   `dsp.preview_waveform()` gera uma mini-waveform determinística para relatórios.

## Verificação rápida

```bash
python scripts/music.py selftest             # valida pipeline interno sem rede, com DSP
python scripts/music.py style-guide          # confere papéis, vozes e BPM por estilo
# --out é um DIRETÓRIO; o WAV fica em <out>/<slug>/<slug>.wav
python scripts/music.py render --blueprint scripts/music_agent/data/blueprints/example-genesis-street.json --out /tmp/render
```

## Fontes

- NESdev Wiki — APU — <https://www.nesdev.org/wiki/APU>
- Game Boy Sound Chip — <https://museum.enjoygamejapan.online/en/sounds/game-boy/>
- Yamaha YM2612 — <https://en.wikipedia.org/wiki/Yamaha_YM2612>
- SEGA FM DRIVE TECH MANUAL — <https://www.alyjameslab.com/ajlab_pdf/FMDRIVE_USER_MANUAL_1.2.pdf>
- Methods of SNES Songmaking — <https://samplemance.rs/snesguide/methods/>
- Nintendo S-SMP — <https://www.vgmpf.com/Wiki/index.php?title=Nintendo_S-SMP>
- General MIDI SoundFonts — <https://simplesoundbank.com/guides/general-midi-soundfonts/>
- MIDI Field Guide — <https://midi.community/samples/sources/>
