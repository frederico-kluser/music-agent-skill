# Unity — música em loop

O pacote `export --engine unity` entrega **WAV** (PCM com `smpl`), os stems e o
`loop.json`. OGG não é copiado de propósito: o importador padrão do Unity
re-codifica Vorbis e desloca/descarta os pontos de loop.

## O que o pacote contém

| Arquivo | Uso |
| :--- | :--- |
| `<slug>.wav` | PCM 16-bit com `smpl` (`loop_end` inclusivo) e cue markers |
| `stems/<slug>_<camada>.wav` | camadas para mixagem vertical |
| `<slug>.mid` | partitura editável (opcional) |
| `loop.json` | `loop_start_samples`, `loop_end_samples`, `loop_length_samples`, segundos, sample rate |
| `README-IMPORT.md` | este guia + dados da faixa |

## Importação

1. Copie o WAV para `Assets/Audio/BGM/`.
2. No Inspector do AudioClip: **Compression Format = PCM**, **Load Type =
   Decompress On Load**, **Preload Audio Data** ligado, **Force To Mono**
   desligado. Clique **Apply**.
3. `AudioSource.loop = true` para o tema. O suporte ao chunk `smpl` varia por
   versão/plataforma: teste no Editor **e** no build; se o loop não for
   aplicado, use a rota de runtime abaixo ou a rota de dois clipes.

## Runtime (portátil)

```csharp
var wav = clip; // AudioClip importado como PCM
// AudioSource com loop = true; o loop do smpl é aplicado quando suportado.
// Fallback determinístico: dois AudioSources com PlayScheduled.
```

Se precisar de intro + loop separados, gere as duas versões a partir do
blueprint (`intro_bars = 0` para o loop puro; a intro sai do WAV completo) e
agende com `AudioSettings.dspTime`. O export **não** produz `<slug>_intro.wav`
automaticamente: essa divisão é uma decisão do projeto.

## Stems

Todos os stems têm a mesma duração e os mesmos pontos de loop. Toque juntos com
o mesmo `PlayScheduled` e altere apenas o volume (`0` = mudo). Nunca pause um
stem isoladamente.

## One-shot

`loop = false`, sem tags. Use um `AudioSource` dedicado e `finished` para
retomar o BGM.

## Conferência

- [ ] Compressão PCM (nunca Vorbis em loop).
- [ ] `loop_end` inclusivo: use `loop_start_samples`/`loop_length_samples` do
      `loop.json`, não um recálculo com 44.1 kHz fixo.
- [ ] Stems iniciados no mesmo `dspTime`.
- [ ] Um ciclo duplo ouvido no Editor e no build.
