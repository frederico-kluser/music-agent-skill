# Unreal Engine 5 — loops, cue markers e Quartz para música da music-agent-skill

O Unreal **ignora** tanto o chunk RIFF `smpl` quanto as tags `LOOPSTART`/`LOOPLENGTH`. Para levar um tema da skill ao UE5 com loop perfeito e eventos rítmicos, o caminho é embutir **cue markers** no WAV (ou usar a rota de dois arquivos com MetaSounds/Quartz). Este guia cobre as duas rotas.

## 1. O que a skill entrega e o que o UE entende

| Metadado | Onde existe | O UE lê? |
| :--- | :--- | :--- |
| chunk `smpl` (loop_start/loop_end em amostras) | WAV | **Não** |
| `LOOPSTART`/`LOOPLENGTH` (comentários Vorbis) | OGG | **Não** |
| chunk `cue ` (marcadores em amostras) | WAV | **Sim** — viram *Cue Points* do SoundWave |
| BPM/estrutura (intro_bars, loop_bars) | JSON do blueprint / metadados da skill | Via nome do arquivo, manifest ou configuração do MetaSound |

Consequência prática: no UE você não "importa o loop" como no Godot/Unity/RPG Maker; você **define o loop na engine** (MetaSound, Sound Cue, Quartz) e usa os cue markers para ancorar eventos.

### Arquivos que o `export` entrega

```bash
python scripts/music.py export --dir output/<slug> --engine unreal
```

Cria `output/<slug>/export/unreal/` com:

| Arquivo | Uso |
| :--- | :--- |
| `<slug>.wav` | WAV PCM com chunk `smpl` **e** chunk `cue ` (`LOOP_START`/`LOOP_END`) |
| `README-IMPORT.md` | este guia (cópia de `assets/engine-templates/unreal.md`) |
| `loop.json` | `loop_start_samples`, `loop_length_samples`, `loop_start_seconds`, `loop_length_seconds` |

O render/master da skill grava automaticamente dois cue points — 1 = início do loop, 2 = fim do loop — com os rótulos `LOOP_START`/`LOOP_END`. O script da seção 3 só é necessário quando você quiser **acrescentar** marcadores de seção (ponte, virada, acento).

## 2. Escolha de rota

| Rota | Quando usar | Prós | Contras |
| :--- | :--- | :--- | :--- |
| **A. MetaSound + Wave Player** com loop explícito | Tema simples, loop de compasso inteiro | Fácil de montar, sample-accurate no início | Loop de região precisa de cuing ou arquivo já cortado |
| **B. Dois arquivos (intro + loop)** com MetaSound/Quartz | Faixas com intro longa e reverb | Determinístico, sem depender de cue chunk | Dois assets por tema |
| **C. Sound Cue + Looper** | Protótipo rápido, jogo legado | Rápido de testar | Loop de arquivo inteiro; menos controle |
| **D. Quartz (relógio musical)** | Eventos sincronizados com BPM (bateria, transições) | Precisão de amostra, tempo musical real | Mais complexo, assíncrono |

Recomendação: **A** para loops simples, **B** para temas com intro/eco (vila, créditos), **D** quando a música tiver que reagir a eventos no compasso.

## 3. Como embutir cue markers no WAV

O chunk `cue ` do RIFF tem 24 bytes por marcador:

| Campo | Tamanho | Valor |
| :--- | :--- | :--- |
| `dwName` | 4 | ID do marcador (1, 2, 3…) |
| `dwPosition` | 4 | Posição na ordem de reprodução (use 0) |
| `fccChunk` | 4 | `data` |
| `dwChunkStart` | 4 | 0 (relativo ao chunk `data`) |
| `dwBlockStart` | 4 | 0 |
| `dwSampleOffset` | 4 | **amostra** do marcador (não é tempo em segundos) |

Marcadores úteis para a skill:

- **1 — LoopStart:** `intro_bars × beats_per_bar × (60/bpm) × sample_rate`
- **2 — LoopEnd:** `LoopStart + loop_bars × beats_per_bar × (60/bpm) × sample_rate`
- **3+ — seções:** início da ponte, virada, acento de chefe, fim do loop.

Script Python para gravar os marcadores no fim do arquivo (não recodifica o áudio e preserva o chunk `smpl`):

```python
# uso: python add_cues.py entrada.wav saida.wav 196000 980000 588000
import struct
import sys

src, dst = sys.argv[1], sys.argv[2]
marks = [int(x) for x in sys.argv[3:]]          # amostras dos marcadores
raw = bytearray(open(src, "rb").read())
assert raw[:4] == b"RIFF" and raw[8:12] == b"WAVE", "nao e WAV"

payload = bytearray(struct.pack("<I", len(marks)))
for i, sample in enumerate(marks, start=1):
    payload += struct.pack("<II4sIII", i, 0, b"data", 0, 0, sample)
raw += b"cue " + struct.pack("<I", len(payload)) + payload
if len(payload) % 2:
    raw += b"\x00"                          # chunks RIFF alinham em 2 bytes
struct.pack_into("<I", raw, 4, len(raw) - 8)   # corrige o tamanho do RIFF
open(dst, "wb").write(bytes(raw))
print("cue points:", marks, "->", dst)
```

Confira os marcadores com um parser simples:

```bash
python -c "import struct,sys;r=open(sys.argv[1],'rb').read();i=r.find(b'cue ');n=struct.unpack('<I',r[i+8:i+12])[0];pts=[struct.unpack('<I',r[i+12+24*k+20:i+12+24*k+24])[0] for k in range(n)];print('cue points (amostras):',pts)" saida.wav
```

> O render/master da skill já grava o chunk `smpl` e os dois cue markers de loop no mesmo WAV. Use o script acima apenas para marcadores extras; ele preserva os chunks existentes e não recodifica o áudio.

## 4. Passo a passo — importar no UE5

1. Copie o WAV (com `smpl` + `cue`) para `Content/Audio/BGM/` (fora do Content Browser: arraste para a pasta no Explorer ou use **Import** no Content Browser).
2. No diálogo **Import**, escolha **Sound Wave** e confirme. Para música, desligue opções de normalização automática e mantenha o sample rate do arquivo (44.1 kHz).
3. Abra o **SoundWave** criado:
   - **Details → Cue Points**: os marcadores do chunk `cue` devem aparecer com tempos em segundos/amostras. Se a lista estiver vazia, o chunk não foi gravado — refaça a seção 3.
   - **Looping**: deixe desmarcado quando o loop for controlado por MetaSound/Quartz (marcar aqui repete o arquivo inteiro).
   - **Compression**: para loop, prefira PCM/sem compressão perceptível; se comprimir, valide o loop no PIE e no empacotado.
4. Crie o MetaSound (seção 5) ou o Sound Cue (seção 6).
5. Teste no PIE: toque 2 ciclos e confira se a emenda é inaudível e se os cue points disparam os eventos nas amostras esperadas.

## 5. MetaSounds — receita operacional

1. Content Browser → botão direito → **Sounds → MetaSound Source** (ou MetaSound Patch). Nomeie `MS_Vila`.
2. Abra o editor e monte o grafo:
   - **On Play** → **Trigger** → **Wave Player** → **Output**.
   - No **Wave Player**: `Wave Asset = SW_Vila` (o WAV), `Loop = true` (entrada booleana do nó), `Start Time = 0`.
3. Para loops de região (intro + loop), use **dois Wave Players**:
   - `WP_Intro` com `Loop = false` e o clipe `intro.wav`;
   - `WP_Loop` com `Loop = true` e o clipe `loop.wav`;
   - ligue `On Finished` do `WP_Intro` a um **Trigger** que inicia o `WP_Loop`. O MetaSound agenda o disparo no fim da amostra, sem gap de frame.
4. Para temas com cue points, ligue os **Cue Points** do SoundWave a um nó de evento (por exemplo, um **Trigger** que dispara um evento de gameplay) ou use-os como referência visual para dividir o áudio em trechos no MetaSound.
5. Para camadas adaptativas, crie um `Wave Player` por stem (exploration/tension/combat, todos com o mesmo tamanho), cada um com seu **Volume** controlado por um parâmetro (`float LayerCombat`); comece todos pelo mesmo **On Play** para manter a fase.
6. Em **Interfaces/Parameters**, exponha `BPM` e `Layer*` para o Blueprint ajustar em runtime.

> Os nomes de pinos variam entre 5.1 e 5.6 (ex.: `On Finished` pode estar no Wave Player ou em um nó separado). Confirme os pinos na versão instalada antes de fechar o asset; os conceitos (Wave Player + Loop + Trigger) são estáveis.

## 6. Sound Cue (protótipo rápido)

1. Content Browser → **Sounds → Sound Cue**.
2. Coloque o nó **Wave Player** com o WAV e conecte a um **Looper** e ao **Output**.
3. No **Looper**, deixe **Loop Indefinitely** marcado para o loop de arquivo inteiro e `Loop Count` em 0 (infinito).
4. Para temas com intro + loop, use dois **Wave Player** com **Delay** de `intro_length` s antes do loop — funciona, mas o agendamento não é sample-accurate como no MetaSound/Quartz; use só para protótipo.

## 7. Quartz — sincronizar eventos da música com o gameplay

O Quartz roda no relógio de áudio e entrega eventos quantizados (compasso, tempo, subdivisão). Use o BPM do brief do blueprint:

```
bpm = 152  →  1 batida = 60/152 = 0,3947 s
1 compasso 4/4 = 4 × 0,3947 = 1,5789 s
```

Esqueleto em C++ (confirme as assinaturas em `QuartzSubsystem.h` da sua versão; a API mudou entre 5.3 e 5.5):

```cpp
#include "QuartzSubsystem.h"
#include "QuartzClockHandle.h"

void AMyMusicManager::StartMusicClock()
{
    UQuartzSubsystem* Quartz = GetWorld()->GetSubsystem<UQuartzSubsystem>();
    if (!Quartz) { return; }

    FQuartzClockSettings ClockSettings;
    ClockSettings.TimeSignature.TimeSignature = 4;
    ClockSettings.TimeSignature.Quantization = EQuartzTimeSignatureQuantization::QuarterNote;

    // BPM lido do brief.json exportado pela skill
    ClockSettings.ClockSettings.BPM = 152.0f;

    UQuartzClockHandle* Clock = Quartz->CreateNewClock(
        this, FName("MusicClock"), ClockSettings, /*bOverrideSettingsIfClockExists=*/true);

    if (Clock)
    {
        Clock->StartClock(this, FName("MusicClock"));
        // depois: PlayQuantized(...) com EQuartzCommandQuantization::Bar
        // para disparar transições e camadas no compasso, sem quebrar a música.
    }
}
```

Implementação Blueprint equivalente: `Get Quartz Subsystem → Create Custom Clock (BPM) → Start Clock → Play Quantized (Quantization = Beat/Bar)`.

## 8. Rota B (recomendada para temas com intro/eco): dois arquivos

1. Gere a versão de loop puro (ajuste `intro_bars = 0` no blueprint e renderize; ou use o staging de stems do export).
2. Importe `intro.wav` e `loop.wav` como SoundWaves.
3. Monte o MetaSound com `WP_Intro` (Loop = false) → `On Finished` → Trigger → `WP_Loop` (Loop = true).
4. Se precisar de quantização, encadeie o disparo pelo relógio Quartz (seção 7) em vez do `On Finished`.
5. Vantagem: o loop não depende de chunk nenhum; funciona em qualquer versão do UE e em plataformas que re-codificam áudio.

## 9. Tabela de conferência

| Item | Valor esperado |
| :--- | :--- |
| WAV com chunk `smpl` | presente (vindo da skill) |
| WAV com chunk `cue ` | presente, amostras na ordem |
| SoundWave → Cue Points | mesmos valores do script |
| Loop no MetaSound | `Loop = true` no Wave Player |
| Intro + loop | dois Wave Players encadeados |
| BPM do Quartz | igual ao `brief.bpm` |
| Sample rate do projeto | 44.1 ou 48 kHz, sem resample escondido |
| Compressão | PCM / validada no empacotado |

## 10. Pegadinhas

- **Achar que o UE lê `smpl`/`LOOPSTART`:** não lê. Sem chunk `cue` ou lógica de MetaSound, ele toca o arquivo inteiro em loop (ou nada, se `Looping` estiver desmarcado).
- **Marcadores em segundos em vez de amostras:** o chunk `cue` usa `dwSampleOffset`. Calcule com o sample rate do WAV (44.100).
- **Resample na importação:** se o SoundWave for importado em 48 kHz, os cue points mantêm a posição em amostras do arquivo original? O importador reamostra e recalcula tempos — **valide no PIE**. Para evitar surpresa, mantenha o projeto em 44.1 kHz ou converta o WAV antes de gerar o `cue`.
- **`Looping` no SoundWave + Wave Player com Loop:** conflito de intenções. Deixe o loop em um lugar só.
- **Compressão com ataque:** codecs de áudio podem adicionar amostras no início (priming), deslocando o loop. Para música em loop, prefira PCM.
- **Cue points antigos após reimportar:** cue points ficam salvos no asset; se o WAV mudar, reimporte e reabra o MetaSound para revalidar.
- **MP3:** nunca use para loop; o padding quebra a emenda.
- **Bater com o eixo do jogo:** para música reativa, dirija transições pelo Quartz (compasso/tempo), não pelo "tempo desde que o áudio começou".

## 11. Ligações úteis

- [Mapa dos assets](../README.md)
- [Referência de loops e engines](../../references/loops-e-engines.md)
- [Solução de problemas](../../references/troubleshooting.md)
