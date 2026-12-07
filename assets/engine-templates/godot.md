# Godot 4 — importar música em loop da music-agent-skill

Este guia cobre a importação, em Godot 4 (4.2+), dos arquivos gerados pela skill: WAV PCM 16-bit com chunk `smpl` e OGG Vorbis com as tags `LOOPSTART`/`LOOPLENGTH`. Vale para temas normais, para stems de camadas adaptativas e para jingles one-shot.

## 1. O que a skill entrega

| Arquivo | Formato | Metadado de loop | Como o Godot lê |
| :--- | :--- | :--- | :--- |
| `<slug>.wav` | WAV PCM 16-bit, 44.1 kHz | chunk RIFF `smpl` com `loop_start`/`loop_end` em **amostras** | Nativo no importador: **Loop Mode = Detect From WAV** |
| `<slug>.ogg` | OGG Vorbis, 44.1 kHz | comentários Vorbis `LOOPSTART` e `LOOPLENGTH` em **amostras** | Campo **Loop Offset** do importador, em **segundos** |
| `<slug>_intro.wav` / stems | WAV PCM | sem loop (quando usado como camada) | Tocar uma vez e trocar para o loop |
| jingles (`vitoria`, `game_over`) | WAV/OGG | **sem** tag de loop (`loop_type: one_shot`) | Não marcar Loop |

O ponto de loop segue o modelo do guia: a introdução é tocada uma vez e o trecho de loop repete. `LOOPSTART = intro_bars × beats_per_bar × segundos_por_batida × sample_rate`; `LOOPLENGTH = loop_bars × beats_per_bar × segundos_por_batida × sample_rate`. Em faixas com reverb (SNES e orquestral) o export usa *reverb-tail wrap-around*: o arquivo contém intro + duas passadas de loop e o loop começa na segunda passada, então a cauda de reverb já está embutida — não é bug se o arquivo parecer mais longo que um loop.

### Arquivos que o `export` entrega

```bash
python scripts/music.py export --dir output/<slug> --engine godot
```

Cria `output/<slug>/export/godot/` com:

| Arquivo | Uso |
| :--- | :--- |
| `<slug>.wav` | WAV PCM com chunk `smpl` |
| `<slug>.ogg` | OGG Vorbis com `LOOPSTART`/`LOOPLENGTH` |
| `README-IMPORT.md` | este guia (cópia de `assets/engine-templates/godot.md`) |
| `loop.json` | números exatos de importação (`loop_start_samples`, `loop_length_samples`, `loop_start_seconds`, `godot_loop_offset_seconds`, ...) |

Use os valores de `loop.json` no import dock em vez de recalcular de cabeça — `godot_loop_offset_seconds` já é o `LOOPSTART / 44100` que o campo **Loop Offset** espera.

## 2. Checklist rápido (copie para o seu PR)

- [ ] Arquivos copiados para `res://audio/bgm/` (loops) e `res://audio/oneshots/` (jingles).
- [ ] WAV: import dock com **Loop Mode = Detect From WAV** e **Reimport**.
- [ ] OGG: import dock com **Loop** marcado e **Loop Offset** em segundos (`LOOPSTART / 44100.0`) e **Reimport**.
- [ ] Nenhum arquivo de loop importado como MP3 (padding quebra o loop).
- [ ] Barramento `Music` criado no Audio bus layout, com `Limiter` no master.
- [ ] Stems adaptativos iniciam no mesmo frame e nunca são reposicionados com `seek` durante o jogo.
- [ ] One-shots com Loop desligado e sinal `finished` conectado para devolver o controle ao BGM.

## 3. Passo a passo — WAV com chunk `smpl`

1. Copie `output/<slug>/<slug>.wav` para `res://audio/bgm/<slug>.wav` no painel FileSystem.
2. Selecione o arquivo; abra a aba **Import** (ao lado de Scene/Output).
3. Em **Loop Mode**, escolha **Detect From WAV** (o importador mostra "Detect From WAV"; outras opções são Disabled, Forward, Ping-Pong e Backward).
4. Deixe **Loop Begin** e **Loop End** vazios — com Detect From WAV eles vêm do chunk `smpl`. Se a sua versão do Godot não mostrar esses campos, é porque o modo é detectado automaticamente.
5. Clique em **Reimport** (botão no topo da aba Import). Sem esse clique as opções ficam salvas apenas no `.import`, sem recompilar o recurso.
6. Rode a cena e confirme que o áudio emenda sem silêncio nem estalo. Para conferir o loop, escute por 2 ciclos; se houver clique, veja a seção Pegadinhas.

Exemplo mínimo em GDScript (`res://scripts/music_service.gd` — um autoload):

```gdscript
extends Node
class_name MusicService

var current: AudioStreamPlayer

func _ready() -> void:
    current = AudioStreamPlayer.new()
    current.bus = "Music"
    add_child(current)

func play(clip: AudioStream) -> void:
    current.stream = clip
    current.volume_db = 0.0
    current.play()

# Troca de faixa com fade de 1,5 s sem cortar o loop atual
func crossfade_to(next: AudioStream, fade: float = 1.5) -> void:
    var player := AudioStreamPlayer.new()
    player.stream = next
    player.bus = "Music"
    player.volume_db = -40.0
    add_child(player)
    player.play()
    var previous := current
    var tween := create_tween().set_parallel(true)
    tween.tween_property(player, "volume_db", 0.0, fade)
    tween.tween_property(previous, "volume_db", -40.0, fade)
    await tween.finished
    previous.stop()
    previous.queue_free()
    current = player
```

Para forçar os pontos de loop em runtime (quando o WAV foi importado sem Detect From WAV):

```gdscript
const LOOP_START := 176400  # amostras: intro_bars * beats * (60/bpm) * 44100
const LOOP_LENGTH := 352800

func _ready() -> void:
    var wav := stream.duplicate() as AudioStreamWAV
    wav.loop_mode = AudioStreamWAV.LOOP_FORWARD
    wav.loop_begin = LOOP_START
    wav.loop_end = LOOP_START + LOOP_LENGTH
    $LoopPlayer.stream = wav
    $LoopPlayer.play()
```

> Dica: prefira configurar no importador. Duplicar (`.duplicate()`) cria uma cópia só da configuração; o áudio continua o mesmo, mas o `.import` fica intacto.

## 4. Passo a passo — OGG com `LOOPSTART`/`LOOPLENGTH`

O importador OGG do Godot 4 expõe **Loop** (bool) e **Loop Offset** (float, **em segundos**). Converta sempre:

```
Loop Offset (s) = LOOPSTART / 44100
Loop Length (s) = LOOPLENGTH / 44100     # usado se a versão mostrar o campo; senão, Loop = true basta
```

Exemplo real: `LOOPSTART=176400` → `Loop Offset = 4.0`; `LOOPLENGTH=352800` → loop de `8.0` s.

1. Copie `<slug>.ogg` para `res://audio/bgm/`.
2. Selecione o arquivo → aba **Import**.
3. Marque **Loop** e preencha **Loop Offset** com o valor acima.
4. **Reimport**.
5. No runtime, o `AudioStreamOggVorbis` já nasce com `loop = true`; se precisar ligar/desligar em código: `var s := stream as AudioStreamOggVorbis; s.loop = true`.

```gdscript
@onready var music: AudioStreamPlayer = $Music

func _ready() -> void:
    var ogg := load("res://audio/bgm/vila.ogg") as AudioStreamOggVorbis
    ogg.loop = true
    # ogg.loop_offset já vem do importador (segundos)
    music.stream = ogg
    music.bus = "Music"
    music.play()
```

> Pegadinha clássica: `LOOPSTART` está em amostras (ex.: 176400) e o campo **Loop Offset** está em segundos (4.0). Colocar 176400 no campo equivale a 49 horas de silêncio — a engine parece "não tocar".

## 5. Camadas adaptativas (exploration / tension / combat)

O export de stems gera um arquivo por camada, todos com a mesma duração e os mesmos pontos de loop. A regra é: **todos tocam juntos desde o início e a engine só altera o volume** (vertical layering aditivo). Assim não existe problema de sincronia.

```gdscript
extends Node
class_name LayeredMusic

@export var stems: Array[AudioStream] = []          # exploration, tension, combat
@export var fade_time := 0.8

var _players: Array[AudioStreamPlayer] = []
var _targets: Array[float] = []                     # volume linear 0..1 por camada

func _ready() -> void:
    for s in stems:
        var p := AudioStreamPlayer.new()
        p.stream = s
        p.bus = "Music"
        p.volume_db = -80.0
        add_child(p)
        _players.append(p)
        _targets.append(0.0)
    # Sincronia grosseira: play no mesmo frame. Para precisão, use um
    # AudioStreamPlayback por stem e compare AudioServer.get_time_since_last_mix().
    for p in _players:
        p.play()
    set_layer_active("exploration", 1.0)

func set_layer_active(layer_name: String, value: float) -> void:
    var idx := ["exploration", "tension", "combat"].find(layer_name)
    if idx < 0:
        push_error("Camada desconhecida: " + layer_name)
        return
    _targets[idx] = clampf(value, 0.0, 1.0)

func _process(delta: float) -> void:
    for i in _players.size():
        var cur := db_to_linear(_players[i].volume_db)
        var nxt := move_toward(cur, _targets[i], delta / fade_time)
        _players[i].volume_db = linear_to_db(maxf(nxt, 0.0001))
```

Regras práticas:

- Comece a `combat` só depois do último compasso da intro, para o jingle de transição não entrar no meio da introdução.
- Não pause camadas inativas: pausar e retomar dessincroniza. Volume a `-80 dB` = mudo na prática.
- Se o jogo tiver pausa real (`get_tree().paused`), use `process_mode = Node.PROCESS_MODE_ALWAYS` no nó de música e `AudioServer` para o fade.

## 6. One-shots (vitória, game over, item)

- Importe como WAV/OGG normal, **sem** Loop (Loop Mode = Disabled e, no OGG, Loop desmarcado).
- Use um `AudioStreamPlayer` dedicado, em um barramento `Music` ou `SFX`, e conecte `finished` para retomar o BGM.
- Exemplo:

```gdscript
func _on_boss_defeated() -> void:
    $Bgm.stop()
    $Victory.stream = load("res://audio/oneshots/vitoria.wav")
    $Victory.play()
    await $Victory.finished
    $Bgm.stream = load("res://audio/bgm/creditos.ogg")
    $Bgm.play()
```

## 7. Tabela de conferência

| Item | Valor esperado |
| :--- | :--- |
| WAV: Loop Mode | Detect From WAV |
| WAV: reimport feito | sim |
| OGG: Loop | marcado |
| OGG: Loop Offset | `LOOPSTART / 44100.0` (segundos) |
| Sample rate | 44100 Hz (ou reamostrar no importador para o do projeto) |
| One-shots | sem loop |
| Stems | mesma duração, iniciados juntos, volume a `-80 dB` quando inativos |

## 8. Pegadinhas

- **Esqueci o Reimport:** o `.import` é cache. Se o áudio não emenda, confira se a opção foi aplicada e clique em Reimport de novo.
- **Loop Offset em segundos:** o erro mais comum no OGG. Divida por 44100.
- **MP3:** o padding do MPEG quebra o loop. A skill nunca entrega MP3; não converta o loop para MP3.
- **Vorbis re-codificado:** se você reexportar o OGG (por exemplo, com `ffmpeg -c:a libvorbis` sem recalcular os valores), `LOOPSTART`/`LOOPLENGTH` antigos ficam inválidos — recalcule com base no novo sample rate.
- **Clipe no ponto de loop:** normalmente é loop configurado fora do arquivo (Detect From WAV não aplicado) ou arquivo cortado no fim pela pós-produção. Rode `python scripts/music.py loop --wav <arquivo> --detect` para auditar os pontos reais.
- **Stems dessincronizados:** se uma camada foi iniciada depois (ex.: após um `seek` ou `pause`), ela começa 1 amostra fora do lugar. Nunca reposicione stems; pare e reinicie todas juntas.
- **Barramento errado:** volume de `Music` separado de `SFX` evita que a trilha abafe diálogo. Adicione um `Limiter` no master para segurança.
- **Export para console:** Godot 4 em Web/Android/iOS respeita `smpl` no WAV; o OGG com Loop Offset também. Já em builds com compressão customizada, teste antes; em dúvida, distribua o WAV PCM.

## 9. Como auditar o loop antes de importar

```bash
# via skill (recomendado): detecta pontos e mostra as tags/chunks
python scripts/music.py loop --wav output/vila/vila.wav --detect
```

Checagem manual do chunk `smpl` (funciona em pwsh, bash e zsh; o payload do chunk tem 36 bytes de cabeçalho e o loop começa no byte 44 depois do nome):

```bash
python -c "import struct,sys;raw=open(sys.argv[1],'rb').read();i=raw.find(b'smpl');print('sem chunk smpl' if i<0 else 'loop_start=%d loop_end=%d' % struct.unpack('<II', raw[i+8+44:i+8+52]))" output/vila/vila.wav
```

Leitura dos valores: `loop_start` é a amostra da introdução e `loop_end` a amostra final do loop (o fim é exclusivo no chunk). Em amostras a 44100 Hz, `intro_s = loop_start / 44100`.

## 10. Ligações úteis

- [Mapa dos assets](../README.md)
- [Referência de loops e engines](../../references/loops-e-engines.md)
- [SoundFonts e licenças](../soundfonts/README.md)
- [Solução de problemas](../../references/troubleshooting.md)
