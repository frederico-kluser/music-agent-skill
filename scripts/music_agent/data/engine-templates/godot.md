# Godot 4 — importar música em loop

Este é o guia que o `export --engine godot` copia para o pacote. Os números
desta faixa estão na tabela **Dados desta faixa** no fim do README gerado e no
`loop.json`; use-os em vez de recalcular.

## O que o pacote contém

| Arquivo | Conteúdo |
| :--- | :--- |
| `<slug>.wav` | PCM 16-bit com chunk `smpl` (`loop_end` **inclusivo**) e cue markers |
| `<slug>.ogg` | Vorbis com `LOOPSTART` e `LOOPLENGTH` (contagem de amostras) |
| `<slug>.mid` | partitura editável em uma passagem |
| `stems/<slug>_<camada>.wav` | áudio por camada, mesmos frames e loop |
| `loop.json` | números exatos (amostras, segundos, sample rate, hashes) |
| `README-IMPORT.md` | este guia + dados da faixa |

## WAV (`smpl`)

1. Copie o WAV para o projeto.
2. No painel **Import**, escolha **Loop Mode = Detect From WAV** e clique **Reimport**.
3. O importador usa o primeiro loop do chunk `smpl`. O `loop_end` é inclusivo; a
   duração do loop é `loop_end - loop_start + 1` amostras (valor em `loop.json`).
4. Se a versão do Godot não aplicar o chunk, configure em runtime:

```gdscript
var wav := stream.duplicate() as AudioStreamWAV
wav.loop_mode = AudioStreamWAV.LOOP_FORWARD
wav.loop_begin = LOOP_START_SAMPLES
wav.loop_end = LOOP_END_SAMPLES      # inclusivo, como no smpl
```

## OGG (tags `LOOPSTART`/`LOOPLENGTH`)

O importador Godot 4 expõe **Loop** (bool) e **Loop Offset** em **segundos**:

```
Loop Offset (s) = LOOPSTART / sample_rate_do_arquivo
```

Não use 44.100 fixo: o `loop.json` traz `sample_rate` e `loop_start_seconds` já
calculados. `LOOPLENGTH` é uma **contagem** de amostras; quando o campo de
duração existir, use `LOOPLENGTH / sample_rate`.

## Camadas adaptativas

Os stems começam juntos e **nunca são reposicionados**. A engine só altera o
volume de cada camada; pausar/retomar uma camada dessincroniza.

```gdscript
@export var stems: Array[AudioStream] = []
var players: Array[AudioStreamPlayer] = []

func _ready() -> void:
    for stream in stems:
        var player := AudioStreamPlayer.new()
        player.stream = stream
        player.bus = "Music"
        player.volume_db = -80.0
        add_child(player)
        players.append(player)
    var t0 := AudioServer.get_time_since_last_mix()
    for player in players:
        player.play()
```

## One-shot

Vinheta/game over não tem tags de loop. Importe com Loop desligado e conecte
`finished` para devolver o controle ao BGM.

## Godot 4 com reverb (wrap-around)

Nos estilos SNES/orquestral, o pacote contém **intro + duas passagens do loop**
e o ponto de loop fica no início da segunda passagem. O arquivo é maior que um
loop de propósito: a cauda de reverb já está dentro do áudio. Use os valores de
`loop.json`; não corte o fim.

## Conferência

- [ ] WAV importado com `smpl` (ou loop configurado em runtime).
- [ ] OGG com Loop e offset em segundos vindos de `loop.json`.
- [ ] Nenhum MP3.
- [ ] Stems tocados juntos, só volume alterado.
- [ ] Loop testado por dois ciclos, sem clique.
