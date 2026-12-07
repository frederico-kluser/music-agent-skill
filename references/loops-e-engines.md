# Loops, metadados e engines

## Convenção única

- `start_beat`/`duration_beats` são **semínimas**.
- Um compasso tem `beats_per_bar × 4 / beat_unit` semínimas (4/4 = 4; 6/8 = 3;
  7/8 = 3,5).
- `smpl.loop.end` é **inclusivo**.
- `LOOPLENGTH` do OGG é uma **contagem**: `end - start + 1`.
- O ponto de loop é calculado em frames inteiros por
  [`timing.py`](../scripts/music_agent/timing.py); WAV, OGG, MIDI e `loop.json`
  usam a mesma região.

## Fórmulas

```
sec_por_seminima = 60 / bpm
quarters_por_compasso = beats_per_bar * 4 / beat_unit
loop_start_frames = round(intro_bars * quarters_por_compasso * sec_por_seminima * sr)
loop_length_frames = round(loop_bars * quarters_por_compasso * sec_por_seminima * sr)
loop_end = loop_start + loop_length - 1       # inclusivo
LOOPSTART = loop_start_frames
LOOPLENGTH = loop_length_frames
```

Exemplo: 96 BPM, 3/4, intro 8, loop 40, 44,1 kHz →
`quarters_por_compasso = 3`; `loop_start = 8×3×0,625×44100 = 661.500`;
`loop_length = 40×3×0,625×44100 = 3.307.500`.

## Marcar um loop não recodifica

`loop --apply wav` chama `wavio.mark_loop_metadata`: preserva `fmt `, `data`,
canais, bits, sample rate e chunks desconhecidos; remove/recria apenas
`smpl`, `cue ` e `LIST adtl`. O hash do payload PCM não muda.

`loop --apply ogg` reencoda o OGG **do WAV** com `LOOPSTART`/`LOOPLENGTH` (tags
Vorbis exigem nova codificação). Só marca como aplicado se o arquivo existir e
as tags conferirem.

## OGG

`export_ogg(...)` usa FFmpeg + `-metadata LOOPSTART=...` e
`-metadata LOOPLENGTH=...`; a leitura é feita sem mutagen
(`read_vorbis_comments`).

## Detecção de loop (faixas neurais)

`audio.detect_loop` usa autocorrelação do envelope de ataques + similaridade
espectral + zero crossing. Retorna:

- `candidates`: candidatos com `score`, `start`, `end` (inclusivo),
  `length_samples`, `seam`, `reliable`;
- `best`: o melhor **confiável**, ou `None`.

Áudio curto/silencioso/sem ataque não recebe tag automática. A janela espectral
é sempre de 4096 frames (com padding), para não comparar FFTs de tamanhos
diferentes perto do fim do arquivo.

## Wrap-around (reverb)

Em SNES/orquestral com loop, o render guarda `[intro + loop1 + loop2]` e coloca
o ponto de loop no início da passada 2. O arquivo é maior que um loop de
propósito: a cauda de reverb está dentro do áudio. Não corte o fim nem “corrija”
o tamanho.

## Matriz por engine

| Engine | Arquivo | Metadado | Como lê |
| :--- | :--- | :--- | :--- |
| Godot 4 | WAV | `smpl` | Loop Mode = Detect From WAV |
| Godot 4 | OGG | `LOOPSTART/LOOPLENGTH` | Loop Offset em segundos |
| Unity | WAV | `smpl` | primeiro loop do chunk (PCM; teste na versão) |
| RPG Maker MV/MZ | OGG loop | tags | `audio/bgm` |
| RPG Maker MV/MZ | OGG one-shot | sem tags | `audio/me` |
| Unreal 5 | WAV | `cue ` (`dwSampleOffset`) | Cue Points do SoundWave |

O pacote `export` copia áudio e gera `README-IMPORT.md` + `loop.json` a partir
do `run.json` da execução atual. `--engine all` retorna status por engine
(`ok`/`partial`/`failed`); a CLI usa exit 6 para pacote incompleto, salvo
`--allow-partial`.

## Erros comuns

- `LOOPSTART` em segundos (é amostras).
- `LOOPLENGTH` como índice final em vez de contagem.
- Reencodar OGG depois de gravar as tags.
- MP3 em loop (padding quebra a emenda).
- Usar `44.100` fixo quando o projeto/render está em outro sample rate.
