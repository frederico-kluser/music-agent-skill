# Loops sem costura e integração com game engines

Uma composição inspirada que dá um estalo (*click*) ou corta abruptamente o eco ao voltar ao início destrói a
imersão do jogador. Três práticas eliminam esses defeitos na raiz: **nunca usar MP3 em loop**, aplicar
***reverb-tail wrap-around*** quando houver eco e **normalizar com FFmpeg loudnorm em duas passadas**. Este
documento cobre as três e a matriz de importação por engine.

No código, a cadeia é: `dsp.render_composition()` (calcula `loop_start`/`loop_end` e o wrap) →
`wavio.write_wav()` (grava `smpl` e, opcionalmente, `cue `) → `audio.master_and_export_ogg()` (loudnorm,
OGG e tags `LOOPSTART`/`LOOPLENGTH`) → `engines.py` (organiza a pasta de export por engine).

## Por que o loop é o problema central

Um loop perfeito precisa que a amostra imediatamente anterior ao ponto de retorno "case" com a amostra
seguinte ao ponto de início: mesma fase, mesma amplitude, mesma energia espectral. Em música de jogo isso
raramente é verdade sem preparação, porque:

1. A cauda de reverb/eco do fim do loop continua soando quando o início toca de novo.
2. O último compasso pode terminar com um ataque (kick, snare) que cairia no compasso 1 do loop.
3. Formatos com *padding* (MP3) deslocam o áudio em relação ao cabeçalho.
4. Cada engine lê os metadados de loop de um jeito — e descarta silenciosamente o que não entende.

A arquitetura da skill ataca os quatro: o loop é definido em **amostras** (não em ms), a cauda é renderizada
dentro do loop, o master é WAV/OGG e cada engine recebe o formato e o metadado que sabe ler.

## Proibição de MP3 para loops

O padrão MPEG-1 Layer 3 trabalha em quadros fixos de 1.152 amostras, e codificadores como o LAME acrescentam
atraso e preenchimento de silêncio no começo e no fim do arquivo. O resultado é um *gap* e um clique na
emenda, mesmo que o WAV original fosse perfeito.

| Formato | Loop perfeito? | Uso recomendado |
| :---- | :---- | :---- |
| **WAV PCM 16-bit** | Sim (amostra exata) | master, Godot/Unity com `smpl`, Unreal com `cue ` |
| **OGG Vorbis** | Sim (*gapless* nativo) | distribuição, RPG Maker MV/MZ (tags), Godot com *Loop Offset* |
| **MP3** | **Não** | nunca para loops; só referência/preview informal |
| **FLAC** | Sim | arquivo de preservação, não necessário no build |

Regra prática: **trabalhe em WAV, distribua em OGG Vorbis ou WAV PCM**. O comando `master --wav tema.wav
--lufs -16` gera o WAV masterizado e o OGG por padrão; se o WAV tiver loop, as tags do OGG são preenchidas a
partir dele. Na CLI implementada, o desligamento do OGG é `--no-ogg` (a flag `--ogg` do contrato de produto
não existe nesta versão).

## Anatomia de um arquivo loopável

A partitura separa `intro_bars` (tocada uma vez) de `loop_bars` (repetida para sempre). Em amostras:

```text
sec_per_beat  = 60 / bpm
intro_samples = intro_bars × beats_per_bar × sec_per_beat × sr
loop_samples  = loop_bars  × beats_per_bar × sec_per_beat × sr
```

Sem reverb, o arquivo tem `[Intro + Loop]`, `LOOPSTART = intro_samples` e `LOOPLENGTH = loop_samples`. Com
reverb/eco (SNES e orquestral), usa-se o wrap-around:

```text
Arquivo:   [ Intro ][ Loop Passagem 1 ][ Loop Passagem 2 ]
LOOPSTART = intro_samples + loop_samples        (início da Passagem 2)
LOOPLENGTH = loop_samples
```

A Passagem 1 existe apenas para gerar a cauda que "derrama" sobre o início da Passagem 2. Quem importar e
respeitar `LOOPSTART` ouve a intro, entra na Passagem 1 e, a partir daí, repete a Passagem 2 com o eco já
integrado. `dsp.render_composition()` faz isso automaticamente: quando `wrap=True`, renderiza
`[Intro + Loop1 + Loop2]` e devolve `loop_start = intro_frames + loop_frames`; `loop_end` é sempre o último
índice de amostra (inclusivo).

Para render por MIDI (FluidSynth/DAW), `midiio.midi_bytes(..., repeat_loop_twice=True)` gera o mesmo
`[Intro + Loop1 + Loop2]` em ticks (TPQ 480) para o renderizador preservar a cauda. As notas do loop são
duplicadas deslocadas de `loop_bars × beats_per_bar` batidas, e depois o áudio é cortado no mesmo esquema.

## Metadados de loop: `smpl`, `cue ` e `LOOPSTART`

### WAV — chunk RIFF `smpl`

O padrão WAV define um chunk `smpl` com uma lista de loops. O motor grava um loop único:

| Campo | Valor usado | Observação |
| :---- | :---- | :---- |
| `manufacturer` | 0 | não usado |
| `product` | 0 | não usado |
| `sample_period` | `round(1e9 / sr)` ns | 22.676 ns em 44,1 kHz |
| `MIDI unity note` | 60 | convenção |
| `num sample loops` | 1 | apenas o loop principal |
| `start` | índice inicial | é o `LOOPSTART` |
| `end` | índice final **inclusivo** | Godot espera o último sample do loop |

`wavio.write_wav(path, samples, sr, loop_start, loop_end)` grava PCM 16-bit, alinha os chunks a 2 bytes
(obrigatório pelo RIFF) e acrescenta o `smpl`. O leitor devolve os metadados em `read_wav()` →
`(audio, sr, meta)`, e `wav_info()`/`loop_seconds()` expõem o loop em segundos para a CLI e para o crítico.

### WAV — cue markers (Unreal Engine)

A Unreal **ignora** `smpl` e `LOOPSTART`. O caminho é embutir **cue markers** no WAV, que o MetaSounds lê com
precisão de amostra. `wavio.write_wav(..., cue_markers=True)` acrescenta o chunk `cue ` com dois pontos e o
`LIST/adtl/labl` correspondente:

```text
cue point 1 -> "LOOP_START"  (posição de start)
cue point 2 -> "LOOP_END"    (posição de end)
```

### OGG — tags `LOOPSTART` e `LOOPLENGTH`

O RPG Maker MV/MZ lê nativamente as tags Vorbis `LOOPSTART` e `LOOPLENGTH` (em **samples**) nos comentários
do arquivo. `audio.master_and_export_ogg()` grava as duas após o loudnorm:

```python
ogg = OggVorbis(out_ogg)
ogg["LOOPSTART"] = [str(loop_start)]
ogg["LOOPLENGTH"] = [str(loop_len)]
ogg.save()
```

O Godot 4 não lê essas tags diretamente: no import de OGG é preciso marcar *Loop* e preencher **Loop
Offset** em segundos, calculado como `LOOPSTART / sample_rate` (por exemplo, 4,0 s para 176.400 amostras a
44,1 kHz). A CLI imprime exatamente esse valor ao final de `theme`/`render`.

## Reverb-tail wrap-around na prática

Passo a passo do que o pipeline faz quando o estilo tem `reverb = True` (`snes_16bit`, `orchestral_theme`):

1. Renderiza `intro + 2 × loop` (o dobro do loop).
2. Aplica a reverb no buffer inteiro (IR sintética do DSP; no helper FluidSynth o equivalente é `-R 1`).
3. Define `loop_start = intro_samples + loop_samples` e `loop_end = len(buffer) − 1`.
4. Grava o WAV com `smpl` apontando para esse intervalo.
5. No OGG, grava `LOOPSTART`/`LOOPLENGTH` equivalentes.

Erros comuns: cortar o buffer no fim da Passagem 1 (come a cauda), aplicar reverb depois de cortar (a cauda
não existe), ou definir `LOOPLENGTH` como um loop inteiro quando o buffer tem dois (o jogador ouve o eco no
lugar errado). Para `one_shot` (vitória, game over, item), não há loop: `loop_type = "one_shot"`, sem
`smpl`/tags e sem wrap.

## Normalização FFmpeg loudnorm (duas passadas)

Uma passada única de `loudnorm` comprime dinamicamente em tempo real e faz a música "bombear". A skill usa
duas passadas, com `linear=true` na segunda:

```bash
# 1) medir (JSON no stderr)
ffmpeg -y -hide_banner -i tema.wav \
  -af "loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json" -f null -

# 2) aplicar com os valores medidos, fixando -ar
ffmpeg -y -hide_banner -i tema.wav \
  -af "loudnorm=I=-16:TP=-1.5:LRA=11:linear=true:measured_I=...:measured_TP=...:\
measured_LRA=...:measured_thresh=...:offset=..." \
  -ar 44100 -c:a libvorbis -q:a 6 tema.ogg
```

| Alvo | `I` | `TP` | Quando usar |
| :---- | :-: | :-: | :---- |
| Trilha dentro do jogo | −16 LUFS | −1,5 dBTP | padrão da skill; deixa headroom para SFX e diálogo |
| Álbum em streaming | −14 LUFS | −1,0 dBTP | publicação da OST em plataformas |

O parâmetro `--lufs` de `master` seleciona o alvo. **Sempre fixe `-ar 44100` (ou 48000)**, porque o filtro
`loudnorm` reamostra internamente para 192 kHz quando a taxa de saída é omitida.

## PyMusicLooper para faixas neurais

Em faixas geradas pela via neural (Lyria 3, ACE-Step) os limites exatos dos compassos não são conhecidos. O
**PyMusicLooper** analisa similaridade de áudio para descobrir cortes imperceptíveis, testar e gravar
metadados:

```bash
# 1) descobrir e ouvir interativamente os melhores pontos (-i recomendado)
pymusiclooper -i play --path output/snes_overworld_lyria.wav

# 2) gravar LOOPSTART/LOOPLENGTH ou chunk WAV smpl numa cópia do arquivo
pymusiclooper -i tag --path output/snes_overworld_lyria.wav --tag-offset

# 3) separar intro, loop e outro em arquivos distintos
pymusiclooper -i split-audio --path output/snes_overworld_lyria.wav --min-duration-multiplier 0.65
```

O comando `loop` da skill cobre o caso determinístico e sistematiza a gravação dos metadados:

```bash
python scripts/music.py loop --wav tema.wav --detect
python scripts/music.py loop --wav tema.wav --start 176400 --length 352800
python scripts/music.py loop --wav tema.wav --start 176400 --length 352800 --apply both
python scripts/music.py loop --wav tema.wav --detect --apply ogg
```

- `--detect` procura automaticamente o melhor par start/length no WAV.
- `--start N --length N` define manualmente, em **amostras** (mesma unidade do `smpl` e das tags do OGG).
- `--apply wav|ogg|both` grava o metadado no(s) arquivo(s); sem `--apply`, apenas imprime os valores
  detectados (com `--json` para uso em scripts).
- O resultado da detecção também é impresso em segundos (`LOOPSTART / sample_rate`), que é o valor a colar
  no *Loop Offset* do import dock do Godot.

## Matriz de importação por game engine

Cada motor trata metadados de loop de modo diferente. Deixar uma opção incorreta na tela de importação faz a
engine descartar os pontos de repetição silenciosamente.

| Engine | Formato ideal | Como lê o loop | Configuração obrigatória |
| :---- | :---- | :---- | :---- |
| **Godot 4** | WAV (`smpl`) ou OGG | lê o chunk `smpl` do WAV nativamente | WAV: manter *Loop Mode* em **Detect From WAV**. OGG: marcar **Loop** no *Import dock*, preencher **Loop Offset** com `LOOPSTART / sample_rate` em segundos, clicar *Reimport* |
| **Unity** | WAV (`smpl`) ou dois AudioSource | lê o **primeiro loop** do chunk `smpl` (recurso real, não documentado oficialmente) | a importação padrão *Vorbis* reencoda e apaga/desloca o loop: usar **PCM** ou *Decompress On Load*. Para caudas longas, dois AudioSource com `PlayScheduled(AudioSettings.dspTime + duracao)` |
| **RPG Maker MV/MZ** | OGG Vorbis | lê nativamente `LOOPSTART` e `LOOPLENGTH` (em samples) nos comentários Vorbis | copiar faixas em loop para `audio/bgm` (funciona sem plugin); vinhetas sem loop em `audio/me` ou `audio/se` |
| **Unreal Engine** | WAV (`cue `) | **ignora** `smpl` e `LOOPSTART`/`LOOPLENGTH` | embutir **cue markers** no WAV e usar MetaSounds/Quartz para acionar a grade e os loops |

Resumo de formatos por engine: Godot → WAV+`smpl` **ou** OGG+`LOOPSTART`; Unity → WAV+`smpl`; RPG Maker →
OGG+tags; Unreal → WAV+`cue `. Os passos detalhados (com trechos de GDScript, C# e Blueprint) ficam em
`assets/engine-templates/{godot,unity,rpgmaker,unreal}.md`.

## Pasta de export

O comando `export` materializa a variante de importação de uma pasta de faixa (`run_dir`) em
`export/<engine>/`:

```bash
python scripts/music.py export --dir output/tema --engine godot
python scripts/music.py export --dir output/tema --engine all
```

- `--engine godot|unity|rpgmaker|unreal|all` escolhe o destino; `all` prepara as quatro variantes.
- Cada pasta recebe o **README-IMPORT.md** (template de `assets/engine-templates/<engine>.md`, com fallback
  embutido) e o **loop.json** com os mesmos números em amostras e em segundos, para colar na engine sem
  calcular nada.
- Arquivos copiados por engine (`engines.export_engine`):

| Engine | Arquivos copiados | Destino |
| :---- | :---- | :---- |
| `godot` | WAV + OGG | `export/godot/<slug>.wav` e `.ogg` |
| `unity` | WAV | `export/unity/<slug>.wav` |
| `rpgmaker` | OGG | `export/rpgmaker/audio/bgm/<slug>.ogg` |
| `unreal` | WAV | `export/unreal/<slug>.wav` (já com `cue ` se renderizado para Unreal) |

- O loop.json inclui `loop_start_samples`, `loop_length_samples`, `loop_start_seconds`,
  `loop_length_seconds` (lidos via `wavio.loop_seconds()`) e os valores `rpgmaker.loopstart` /
  `rpgmaker.looplength`. Se o WAV não tiver `smpl`, os campos de loop ficam vazios — sinal de que o master
  foi feito sem pontos de loop.
- O export **não** injeta metadados: ele copia o que já foi gerado. Para Unreal, o WAV precisa ter sido
  gravado com `cue_markers=True`; para RPG Maker, o OGG precisa ter as tags (rodar `loop --apply ogg` antes).
- Um WAV sempre é exigido para exportar; sem FFmpeg instalado, o OGG do Godot pode não existir — a pasta do
  RPG Maker fica incompleta e o README continua sendo gerado.

Layout típico de uma faixa pronta:

```text
output/<slug>/
├── <slug>.wav        # master PCM com smpl e cue markers
├── <slug>_raw.wav    # render antes do loudnorm
├── <slug>.ogg        # OGG Vorbis com LOOPSTART/LOOPLENGTH
├── <slug>.mid        # MIDI [Intro + Loop1 + Loop2]
├── brief.json
├── blueprint.json
├── critique.json
├── run.json
├── README.md
├── <slug>_stem_<layer>.wav (e .mid)  # estilos em camadas + --stems
└── export/<engine>/  # --engine no theme ou export dedicado
```

## Checklist de loop antes de exportar

- [ ] O loop foi renderizado em WAV (nunca MP3) e o arquivo final é WAV/OGG.
- [ ] `LOOPSTART`/`LOOPLENGTH` existem e batem com os valores impressos por `loop`/`theme`.
- [ ] Em estilos com reverb, `LOOPSTART` aponta para o **início da Passagem 2** (wrap).
- [ ] A emenda foi ouvida em loop contínuo (pelo menos 3 voltas) sem clique e sem corte de cauda.
- [ ] O loudnorm rodou em duas passadas e o alvo (`--lufs`) foi respeitado.
- [ ] A engine de destino recebeu o formato que ela entende (`smpl`, `LOOPSTART`/`LOOPLENGTH` ou `cue `).
- [ ] Faixas `one_shot` estão sem metadados de loop.
- [ ] O arquivo importado na engine foi reimportado após qualquer alteração (Godot: *Reimport*).

## Fontes

- Creating loopable audio with .mp3 encoding — <https://www.reddit.com/r/GameAudio/comments/1s1kynz/creating_loopable_audio_with_mp3_encoding/>
- Gapless looping MP3 tracks — CompuPhase — <https://www.compuphase.com/mp3/mp3loops.htm>
- MP3 loops with an audible gap (FMOD QA) —
  <https://qa.fmod.com/t/mp3-loops-with-an-audible-gap-the-equivalent-wav-doesnt/21931>
- How Game Engines Handle Loop Points in Audio Files —
  <https://www.austinhaynesmusic.com/game-engine-loop-points>
- Two-pass loudness normalization with FFmpeg loudnorm —
  <https://dev.to/masonwritescode/two-pass-loudness-normalization-with-ffmpeg-loudnorm-the-right-way-1nm3>
- PyMusicLooper — <https://github.com/arkrow/PyMusicLooper> e
  <https://github.com/arkrow/PyMusicLooper/releases>
- How to set the loop point of OGG music in RPG Maker MZ and Godot 4 —
  <https://itch.io/devlog/1818287/how-to-set-the-loop-point-of-ogg-music-in-rpg-maker-mz-and-godot-4.amp>
- Looping game music in Unity without cutting off the reverb tail —
  <https://discussions.unity.com/t/looping-game-music-in-unity-without-cutting-off-the-reverb-tail-and-a-free-demo-tool-i-made-for-it/1739072>
- Music Timing System: How To Cue & Loop Clips Accurately In Unity —
  <https://www.youtube.com/watch?v=3yKcrig3bU0>
- Every engine handles music loop points differently —
  <https://www.reddit.com/r/gamedev/comments/1v5yapz/every_engine_handles_music_loop_points/>
