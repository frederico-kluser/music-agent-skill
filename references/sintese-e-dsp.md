# Síntese e DSP: a matemática por trás do áudio

Toda a via simbólica termina em amostras `float32` produzidas localmente. Este documento descreve as fórmulas
usadas pelos geradores (pulso, triângulo quantizado, ruído LFSR, FM, wavetable), o tratamento de envelope,
quantização, anti-click, bandlimiting, mixagem, reverb e loudness, e o mapeamento para os módulos do código.

O guia define implementações de referência (Módulo 3, `retro_synth.py`); a skill organiza o mesmo
comportamento em `scripts/music_agent/dsp.py` (geradores e renderer), `wavio.py` (escrita/leitura de WAV,
`smpl`, `cue `), `audio.py` (masterização, FFmpeg, OGG) e `midiio.py` (MIDI para FluidSynth). A API pública
real de `dsp.py` é: `midi_to_hz`, `render_pulse`, `render_triangle`, `render_wave_channel`, `render_noise`,
`render_fm`, `render_wavetable`, `render_drum`, `render_note`, `render_composition`, `add_reverb`,
`lowpass_fft`, `dc_block`, `normalize_peak`, `soft_clip`, `constant_power_pan`, `instrument_for` e
`preview_waveform`. Os exemplos abaixo mostram a matemática e a forma como essas funções a implementam.

## Frequência e fase

Toda nota MIDI se converte em hertz pela fórmula temperada:

```python
def midi_to_hz(midi_note: int) -> float:
    return 440.0 * (2.0 ** ((midi_note - 69) / 12.0))
```

A fase de um oscilador em tempo discreto é `phase = (t * f) % 1.0`, com `t = arange(n) / sr`. A escolha do
`sr` importa: 44.100 Hz cobre até 22,05 kHz (acima do que os chips em item cobrem e suficiente para evitar
suavizar o ataque), e 48.000 Hz é usado para material neural. O motor usa `SR_DEFAULT = 44100` em
`schemas.py`; `render --sr` e `--sr` de exportação aceitam o valor solicitado.

## Pulso (Pulse 1 e Pulse 2)

A onda é quadrada com ciclo de trabalho (duty) controlado — no 2A03 são quatro valores: 12,5% (cortante,
ideal para arpejos), 25% (cheio, melodia principal), 50% (oco, clarinete) e 75% (acusticamente equivalente a
25% invertido). A forma idealizada:

```python
phase = (t * freq) % 1.0
wave = np.where(phase < duty, 1.0, -1.0)
```

No código real (`dsp.render_pulse`) a fase é acumulada em radianos, o envelope exponencial é **quantizado
em 16 níveis** (como o hardware) e há vibrato opcional:

```python
# assinatura real em dsp.py
def render_pulse(freq: float, duration: float, duty: float = 0.25, volume: float = 0.28,
                 sr: int = SR, *, vibrato_hz: float = 0.0, vibrato_depth: float = 0.0,
                 decay: float = 1.6, volume_levels: int = 16) -> np.ndarray:
    ...
    phase = np.mod(2.0 * math.pi * freq * t / (2.0 * math.pi), 1.0)
    wave = np.where(phase < duty, 1.0, -1.0)
    env = np.exp(-decay * t / max(duration, 1e-4))
    env = np.round(env * (volume_levels - 1)) / (volume_levels - 1)   # 16 degraus
    return _fade_edges(wave * env * volume, sr, 0.0008, 0.004)
```

Observações de engenharia:

- **Duty contínuo** é uma aproximação. O validador só aceita 0,125 / 0,25 / 0,5 (`profile["duties"]`);
  valores diferentes geram aviso `bad_duty` e são corrigidos para 0,25 em `qa.sanitize_composition()`.
- A onda quadrada ideal **aliasa** (suas harmônicas ímpares passam de Nyquist). Para uso final, prefira
  síntese aditiva limitada a Nyquist ou correção PolyBLEP; o protótipo do guia usa a forma idealizada porque
  a estética lo-fi tolera o *aliasing* — o pós-filtro de 14 kHz do perfil NES suaviza parte dele.
- O 2A03 tem 16 níveis de volume e *sweep* de frequência; os dois são opcionais no motor. O envelope
  exponencial de `synth_pulse` é uma aproximação musical do decaimento por hardware.

## Triângulo quantizado (2A03)

O canal de triângulo do NES tem volume **fixo** (só liga/desliga) e 32 degraus de 4 bits. A implementação
real (`dsp.render_triangle`) constrói a tabela normalizada e aplica fade de bordas:

```python
steps = np.array([15 - i for i in range(16)] + [i for i in range(16)], dtype=np.float32)
steps = (steps / 7.5) - 1.0                       # 32 degraus em [-1, 1], quantizados
idx = np.floor(np.mod(t * freq, 1.0) * 32).astype(np.int32) % len(steps)
out = steps[idx] * volume
return _fade_edges(out, sr, 0.001, 0.002)          # anti-click de 1–2 ms
```

Consequências musicais: sem *fade-out* real, sem dinâmica. O envelope de volume do arranjo deve vir da
densidade rítmica, não de automação de volume. O guia usa o triângulo como baixo e, para o bumbo grave,
usa um triângulo curto de ~95 Hz.

## Ruído LFSR (Noise)

O canal de ruído é um registrador de deslocamento com realimentação linear. Duas configurações importam:

| Modo | Feedback | Período | Som |
| :---- | :---- | :-: | :---- |
| Branco | bit 0 XOR bit 1 | 32.767 passos (LFSR 15 bits) | caixa, ruído largo |
| Metálico / periódico | bit 0 XOR bit 6 | 93 passos | chimbal, percussão metálica |

```python
# dsp._lfsr_sequence(short_mode) -> sequência de -1/+1 com 65.536 amostras
bit = (lfsr ^ (lfsr >> (6 if short_mode else 1))) & 1
lfsr = (lfsr >> 1) | (bit << 14)

# dsp.render_noise usa sample-and-hold na taxa pedida + envelope exponencial
positions = np.floor(np.arange(n) / sr * rate_hz).astype(np.int64)
signal = sequence[positions % len(sequence)]
env = np.exp(-decay * t / max(duration, 1e-4))
return _fade_edges(signal * env, sr, 0.0005, 0.004) * volume
```

`rate_hz` é o **clock do LFSR** (no hardware, selecionado por registrador), não a frequência fundamental. No
protótipo o bumbo usa triângulo curto (não ruído), a caixa usa branco a ~7,5 kHz e o chimbal usa o modo
metálico a ~15 kHz. A decaída `exp(-14 t/T)` é a aproximação de envelope usada pelo motor.

## Wavetable (Game Boy Wave RAM)

O DMG substitui o triângulo por uma tabela de 32 amostras de 4 bits. A síntese é uma leitura de tabela com
incremento de fase, em `dsp.render_wave_channel(freq, duration, waveform, volume, sr, volume_steps=4)`:

```python
table = _wave_table(waveform)                  # table triangular/serrada/senoidal, 32 amostras
idx = np.floor(np.mod(t * freq, 1.0) * len(table)).astype(np.int32)
out = table[idx] * volume
# volume_steps=4 quantiza o volume em mudo / 100% / 50% / 25%
```

Já `dsp.render_wavetable` cobre os timbres de SNES/orquestral com síntese **aditiva**: tabela de harmónicos
com amplitudes, ADSR, vibrato em cents, detune opcional e componentes de ruído (`noise` para tímpanos,
`breath` para flauta).

No arranjo, isso vira o papel `bass` do estilo `gb_8bit`: mais nasal e "zumbido" que o triângulo do NES.
A quantização de volume em quatro degraus (mudo, 100%, 50%, 25%) deve ser respeitada quando o preset imitar
o hardware; o motor pode usar volume contínuo para stems, mas o estilo perde autenticidade.

## FM de 4 operadores (YM2612)

A síntese FM (modulação de frequência) usa um operador modulador cuja saída desloca a fase do operador
seguinte. Em forma discreta, para dois operadores:

```text
saída(t) = A(t) · sin(2π f t + I(t) · sin(2π f_m t + φ))
```

Os quatro operadores do YM2612 se combinam em oito algoritmos: cada algoritmo define quem modula quem e
quem chega à saída (carreadores). O motor modela seis algoritmos simplificados em `dsp.FM_ALGORITHMS`
(ids 0–5), como pares `(modulador, alvo)` mais a lista de carreadores:

| Algoritmo | Conexões | Carreadores | Timbre típico |
| :-: | :---- | :---- | :---- |
| 0 | 0→1→2→3 | 3 | série clássica (lead, baixo) |
| 1 | 0→2, 1→2, 2→3 | 3 | dois moduladores no mesmo alvo |
| 2 | 0→3, 1→2 | 2 e 3 | dois pares independentes (brass) |
| 3 | 0→3, 1→3 | 3 | moduladores somados (metais) |
| 4 | 0→1 | 1, 2, 3 | um modulador + três carreadores (pad) |
| 5 | — | 0, 1, 2, 3 | aditivo (sinos) |

O índice de modulação `I(t)` e a razão `f_m / f` determinam o timbre: razões inteiras soam harmônicas
(metais, baixos), razões não inteiras soam metálicas (sinos). O envelope é aplicado por operador, e o
*feedback* de um operador sobre si mesmo adiciona ruído/brilho — não modelado no motor padrão.

No motor da skill, o estilo `genesis_16bit` mapeia papéis para presets FM (`bass` slap metálico, `lead`
brass, `harmony_arp` bells, `pad` quente, `counter` synth brass). A tabela de timbres está em
[dsp-internals.md](dsp-internals.md). O guia não detalha a matemática dos oito algoritmos; a descrição acima
complementa com conhecimento técnico consolidado de síntese FM.

## Envelopes e quantização

| Elemento | Regra no motor | Efeito |
| :---- | :---- | :---- |
| Envelope de nota | exponencial `exp(-k·t/T)`, `k` por família | decaída natural sem precisar de ADSR completo |
| Volume 8-bit | quantizar em 16 níveis (pulso) ou 4 (wave) | degraus audíveis = estética |
| Graus do triângulo | 32 degraus de 4 bits | "escadinha" característica |
| Velocity MIDI | escala linear `velocity / 127` antes do envelope | dinâmica entre notas |
| Duração | `duration_beat × 60/BPM` | a grade é sempre em batidas, não em segundos |
| Corte de loop | `min(duration, total_beats − start_beat)` | nenhuma nota vaza do fim da faixa |

A regra de ouro: **a partitura é em batidas; o DSP converte para segundos** com `sec_per_beat = 60/BPM`.
Isso mantém BPM, loop e stems matematicamente consistentes.

## Anti-click

Cliques aparecem em três pontos: início/fim de nota sem rampa, corte de amostra no loop e troca de buffer.
Mitigações implementadas/previstas:

1. **Fade de 2 ms** no final de ondas que terminam abruptamente (`synth_triangle_4bit`).
2. **Fade-in/out curto** (1–2 ms) em qualquer segmento colado no mix quando o gerador não termina em zero.
3. **Ponto de loop em zero-crossing** ou com crossfade de poucos samples ao detectar loop
   (`loop --detect`); para reverb, usar wrap-around em vez de corte.
4. **Normalização final** para pico 0,89 antes da escrita, evitando clipping digital.

## Bandlimiting e filtros de pós-produção

Cada perfil tem um lowpass de pós-produção que aproxima o filtro natural do console:

| Estilo | Lowpass | Por quê |
| :---- | :-: | :---- |
| `nes_8bit` | 14 kHz | remove *aliasing* do pulso idealizado |
| `gb_8bit` | 12 kHz | alto-falante portátil e DAC simples |
| `genesis_16bit` | 16 kHz | DAC de 8 bits e saída limpa |
| `snes_16bit` | 11 kHz | interpolação Gaussiana + BRR a 32 kHz |
| `orchestral_theme` | 18 kHz | material de SoundFont, mais aberto |

Para geradores próprios, duas técnicas evitam *aliasing* de verdade: **síntese aditiva** (somar harmônicas
ímpares até Nyquist) e **PolyBLEP** (correção polinomial nas descontinuidades). O DSP aceita as duas; a
escolha fica registrada no preset.

## Mixagem e pan

O renderer soma pistas em um buffer estéreo `(n, 2)`. O ganho por papel é fixo em `dsp.ROLE_GAIN`:

| Papel | Ganho | Papel | Ganho |
| :---- | :-: | :---- | :-: |
| `drums` | 0,95 | `pad` | 0,48 |
| `lead` | 0,82 | `counter` | 0,50 |
| `bass` | 0,78 | `strings` | 0,55 |
| `harmony_arp` | 0,55 | `percussion` | 0,55 |

O pan é aplicado por `dsp.constant_power_pan(pan)`, que devolve os ganhos esquerdo/direito em lei de potência
constante (−3 dB no centro). Para o Game Boy, `qa.sanitize_composition()` já fixou `pan` em −1, 0 ou +1 —
o pan rígido, sem posições intermediárias. O MIDI exporta o pan como CC10 (`round((pan + 1) * 63.5)`). No
fim do render, `render_composition()` aplica `dc_block()`, `normalize_peak(ceiling=0.89)` e
`soft_clip(drive=1.15)` antes de normalizar de novo — ou seja, teto de pico 0,89 com saturação suave em vez
de clipping digital.

## Reverb

- **8-bit**: não existe reverb de hardware. O "eco" é musical: repetir a melodia no Pulse 2 atrasada uma
  colcheia e com volume menor.
- **SNES/orquestral**: o eco FIR de 8 taps do S-DSP tem até 0,24 s de atraso. Em MIDI, o FluidSynth liga
  reverb (`-R 1 -C 1`); em DSP, a reverb é aplicada por convolução/atraso.
- **Loop com reverb**: a cauda precisa "derramar" sobre o começo. Renderiza-se `[Intro + Loop1 + Loop2]`,
  aponta-se `LOOPSTART` para o início do Loop2 e mantém-se a cauda da Passada 1 dentro do loop. Detalhes em
  [loops-e-engines.md](loops-e-engines.md).

## Loudness (LUFS)

A masterização usa `ffmpeg loudnorm` em **duas passadas** (a segunda com `linear=true`), medindo na primeira
e aplicando os valores medidos na segunda:

```text
loudnorm=I=-16:TP=-1.5:LRA=11                       # passada 1 (medição, JSON no stderr)
loudnorm=I=-16:TP=-1.5:LRA=11:linear=true:measured_I=...:measured_TP=...:
         measured_LRA=...:measured_thresh=...:offset=...   # passada 2
```

Alvos: **−16 LUFS / −1,5 dBTP** para trilha dentro do jogo; **−14 LUFS / −1,0 dBTP** para álbum em
plataformas de streaming. Sempre fixe `-ar 44100` (ou 48000), porque o filtro reamostra internamente para
192 kHz quando a taxa não é informada. O comando `master --wav tema.wav --lufs -16` executa esse fluxo e já
exporta o OGG (`--no-ogg` desativa).

## Mapa conceito → código

| Conceito | Função/módulo | Observações |
| :---- | :---- | :---- |
| Frequência MIDI → Hz | `dsp.midi_to_hz()` | temperamento igual, A4 = 440 |
| Pulso | `dsp.render_pulse()` | duty do `TrackScore.nes_duty`, 16 níveis de volume |
| Triângulo 4 bits | `dsp.render_triangle()` | baixo 8-bit, 32 degraus, fade 1–2 ms |
| Wave RAM (GB) | `dsp.render_wave_channel()` | 32 amostras, 4 níveis de volume |
| Ruído LFSR | `dsp.render_noise()` | branco (15 bits) ou metálico (93 passos) |
| FM 4-op | `dsp.render_fm()` | presets `slap_bass`, `fm_brass`, `fm_lead`, `fm_bell`, `fm_epiano`, `fm_pad` |
| Wavetable/aditiva | `dsp.render_wavetable()` / `dsp.instrument_for()` | strings, flute, harp, musicbox, choir, brass, horn, piano, guitar, organ, timpani, saw_lead, bell |
| Bateria | `dsp.render_drum()` | família por **nota GM** (36/38/42/46/47/49); percussão afinada é papel `percussion` |
| Nota isolada | `dsp.render_note()` | decide estilo → gerador correto |
| Render completo | `dsp.render_composition()` | estéreo float32, `wrap`, referência pré-master e stems por camada |
| Reverb | `dsp.add_reverb()` | IR sintética; SNES 0,32 s / orquestral 0,9 s |
| Mistura/pan | `dsp.ROLE_GAIN` / `constant_power_pan()` | ganho por papel |
| Filtro/lowpass | `dsp.lowpass_fft()` | lowpass do perfil do estilo |
| Master/limpeza | `normalize_peak`, `soft_clip`, `dc_block` | teto 0,89 + saturação suave |
| MIDI | `midiio.midi_bytes()` / `midiio.write_midi()` | TPQ 480, uma passagem editável, `beat_unit` real, EOT após a grade |
| FluidSynth (helper opcional) | `audio.render_with_fluidsynth()` | render do MIDI exportado, reverb/chorus |
| WAV + `smpl` | `wavio.write_wav(..., loop_start, loop_end)` | `loop_end` inclusivo; `cue_markers=True` para Unreal |
| Leitura e metadados | `wavio.read_wav()` / `wav_info()` / `loop_seconds()` | alimenta `loop` e `critique` |
| Master LUFS + OGG | `audio.loudnorm_two_pass()` + `audio.export_ogg(..., normalize=False)` | 2 passadas; OGG do master sem segundo loudnorm |
| Validação musical | `qa.*` | escala, monofonia, vozes, densidade |

## Armadilhas numéricas

- `np.arange(n) / sr` em `float32` perde precisão em faixas longas; para fases, prefira acumular em
  `float64` e converter no fim.
- `np.exp(-k*t/T)` com `T` muito pequeno satura em zero: garanta `max(duration, 1e-4)`.
- Somas de pistas podem estourar `float32` se muitas notas se sobrepõem; o orçamento de vozes do chip evita,
  e a normalização por pico protege a escrita.
- Nunca arredonde `start_beat` para amostras antes de mixar: arredonde só no índice final
  (`round(start_beat * sec_per_beat * sr)`), como no protótipo.

## Fontes

- NESdev Wiki — APU (registradores e comportamento do 2A03) — <https://www.nesdev.org/wiki/APU>
- 2a03 (soundchip) — Battle of the Bits Lyceum —
  <https://battleofthebits.com/lyceum/View/2a03%20(soundchip)>
- Game Boy Sound Chip — <https://museum.enjoygamejapan.online/en/sounds/game-boy/>
- gbdev/pandocs — Audio Registers Reference —
  <https://deepwiki.com/gbdev/pandocs/5.1-audio-registers-reference>
- Yamaha YM2612 — <https://en.wikipedia.org/wiki/Yamaha_YM2612>
- Furnace — sistemas e chips emulados — <https://github.com/tildearrow/furnace>
- Two-pass loudness normalization with FFmpeg loudnorm —
  <https://dev.to/masonwritescode/two-pass-loudness-normalization-with-ffmpeg-loudnorm-the-right-way-1nm3>
- FFmpeg: normalização de loudness — <https://superuser.com/questions/1705712/is-ffmpeg-usable-with-audio-loudness-normalization>
- Sega FM Drive Tech Manual — <https://www.alyjameslab.com/ajlab_pdf/FMDRIVE_USER_MANUAL_1.2.pdf>
