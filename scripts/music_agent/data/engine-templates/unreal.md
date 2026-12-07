# Unreal Engine 5 — cue markers, MetaSounds e Quartz

O Unreal ignora `smpl` e `LOOPSTART`/`LOOPLENGTH`. O pacote
`export --engine unreal` entrega WAV com **cue markers** (`LOOP_START` e
`LOOP_END`) e `loop.json`; o loop é definido no MetaSound/Quartz.

## O que o pacote contém

| Arquivo | Conteúdo |
| :--- | :--- |
| `<slug>.wav` | PCM 16-bit com `smpl` **e** chunk `cue ` (amostras e rótulos) |
| `stems/<slug>_<camada>.wav` | camadas com os mesmos cue markers |
| `loop.json` | `loop_start_samples`, `loop_end_samples`, `loop_length_samples`, sample rate |
| `README-IMPORT.md` | este guia + dados da faixa |

## Layout do chunk `cue `

Cada entrada tem 24 bytes:

| Campo | Valor na skill |
| :--- | :--- |
| `dwName` | id do marcador |
| `dwPosition` | `0` (posição na ordem de reprodução não é usada) |
| `fccChunk` | `data` |
| `dwChunkStart` | `0` |
| `dwBlockStart` | `0` |
| `dwSampleOffset` | **amostra** do marcador |

Os rótulos ficam em `LIST/adtl` (`labl`), não em um campo de texto do `cue`.
O parser para conferir:

```bash
python -c "import sys; from music_agent.wavio import read_metadata; m=read_metadata(sys.argv[1]); print([(c['id'], c['sample'], c.get('label')) for c in m['cue_points']])" arquivo.wav
```

## Importação

1. Importe o WAV como **Sound Wave** em `Content/Audio/BGM/`.
2. Em **Details → Cue Points**, confirme as amostras e os rótulos.
3. Deixe **Looping** desmarcado quando o loop for controlado por MetaSound.
4. Use **PCM** (codecs com priming podem deslocar o loop).

## MetaSound (loop de região)

Use dois **Wave Players**: `WP_Intro` (Loop=false) → `On Finished` → Trigger →
`WP_Loop` (Loop=true). Para faixas com wrap-around (SNES/orquestral), o WAV já
contém duas passagens e os cue points; use o loop no início da segunda passagem,
como no `loop.json`.

## Quartz

Use o BPM do brief (`brief.json`/`loop.json` têm o valor) para o relógio:

```cpp
FQuartzClockSettings settings;
settings.TimeSignature.TimeSignature = 4; // numerador do brief; confirme a versão
UQuartzClockHandle* clock = Quartz->CreateNewClock(this, FName("MusicClock"), settings, true);
```

## Conferência

- [ ] Cue points com `dwSampleOffset` corretos (amostras, não segundos).
- [ ] Rótulos `LOOP_START`/`LOOP_END` presentes.
- [ ] Loop configurado em **um** lugar (SoundWave ou MetaSound).
- [ ] Projeto no mesmo sample rate do `loop.json`; se reamostrar, revalide.
