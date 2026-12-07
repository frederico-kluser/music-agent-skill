# Unity — importar música em loop da music-agent-skill

Guia operacional para Unity 2021 LTS+ (funciona em 2022/6 também). Cobre WAV com chunk `smpl`, alternância por dois `AudioSource` com `PlayScheduled`, camadas adaptativas e jingles one-shot.

## 1. O que a skill entrega

| Arquivo | Conteúdo | Como o Unity trata |
| :--- | :--- | :--- |
| `<slug>.wav` | WAV PCM 16-bit 44.1 kHz com chunk `smpl` (`loop_start`/`loop_end` em amostras) | O importador lê o **primeiro loop do chunk** quando a compressão é PCM (recurso real, mas não documentado oficialmente — teste no seu runtime) |
| `<slug>.ogg` | OGG Vorbis com `LOOPSTART`/`LOOPLENGTH` | O Unity **não** usa essas tags para loop; se for usar OGG, o loop precisa ser tratado em código |
| `<slug>_intro.wav` | WAV PCM sem loop | Tocar uma vez e agendar o loop com `PlayScheduled` |
| jingles (`vitoria`, `game_over`) | WAV/OGG sem loop | `loop = false`; usar como one-shot |

Regra de ouro: **não use a compressão padrão (Vorbis) em música de loop**. O importador de áudio padrão re-codifica o áudio e apaga/desloca os pontos de loop do chunk `smpl` (o guia dedica uma linha da matriz de importação a isso). Ajuste a compressão antes de testar qualquer coisa.

### Arquivos que o `export` entrega

```bash
python scripts/music.py export --dir output/<slug> --engine unity
```

Cria `output/<slug>/export/unity/` com:

| Arquivo | Uso |
| :--- | :--- |
| `<slug>.wav` | WAV PCM com chunk `smpl` |
| `README-IMPORT.md` | este guia (cópia de `assets/engine-templates/unity.md`) |
| `loop.json` | `loop_start_samples`, `loop_length_samples`, `loop_start_seconds`, `loop_length_seconds`, `unity_loop_start_samples` |

O `export` não copia OGG para o Unity de propósito: a importação padrão de OGG re-codifica em Vorbis e o loop não é confiável.

## 2. Checklist rápido

- [ ] WAV copiado para `Assets/Audio/BGM/`.
- [ ] No Inspector do clipe: **Compression Format = PCM**.
- [ ] **Load Type = Decompress On Load** (música curta/média) — para faixas muito longas, avalie Streaming, mas confirme que o loop continua perfeito.
- [ ] **Preload Audio Data** marcado.
- [ ] **Force To Mono** desmarcado.
- [ ] Loop do `AudioSource` configurado conforme a rota escolhida (smpl nativo, intro+loop ou camada).
- [ ] Nenhum loop convertido para MP3.
- [ ] Teste de 2 ciclos completo sem clique.

## 3. Passo a passo — WAV com `smpl`

1. Copie `output/<slug>/<slug>.wav` para `Assets/Audio/BGM/<slug>.wav`.
2. Selecione o arquivo no Project window e abra o **Inspector**.
3. Em **Audio Clip**:
   - **Load Type**: `Decompress On Load`.
   - **Compression Format**: `PCM`.
   - **Preload Audio Data**: ligado.
   - **Load In Background**: desligado para loops curtos (evita atraso no primeiro frame).
   - **Force To Mono**: desligado.
4. Clique em **Apply**.
5. Coloque um `AudioSource` na cena com o clipe, **Loop = true** e dê `Play()`. Escute 2 ciclos; o wrap deve ser inaudível.
6. Verifique os dados do clipe para confirmar a importação:

```csharp
using UnityEngine;

public class ClipInfo : MonoBehaviour
{
    [SerializeField] AudioClip clip;

    void Start()
    {
        Debug.Log($"clip={clip.name} canais={clip.channels} freq={clip.frequency} " +
                  $"duracao={clip.length:F3}s amostras={clip.samples} loop={clip.loadState}");
        // Se a duração em segundos bater com (intro_bars+loop_bars)*beats*60/bpm
        // e o AudioSource.loop emendar sem clique, o smpl foi respeitado.
    }
}
```

Se o runtime **não** honrar o `smpl` (depende da plataforma/versão), use a rota da seção 4 — ela é determinística e não depende do importador.

## 4. Rota portátil — intro e loop em dois `AudioSource` com `PlayScheduled`

O export da skill também consegue separar o trecho de introdução do trecho de loop (ou você pode ajustar `intro_bars` para 0 e gerar a versão "só loop"). Com dois clipes, o agendamento por `AudioSettings.dspTime` elimina o gap de frame entre a introdução e o loop:

```csharp
using UnityEngine;

[RequireComponent(typeof(AudioSource))]
public class IntroLoopPlayer : MonoBehaviour
{
    [SerializeField] AudioClip intro;   // sem loop
    [SerializeField] AudioClip loop;    // trecho de loop, loop = true
    [SerializeField] float startDelay = 0.1f;

    AudioSource introSource;
    AudioSource loopSource;

    void Awake()
    {
        var sources = GetComponents<AudioSource>();
        if (sources.Length >= 2) { introSource = sources[0]; loopSource = sources[1]; }
        else
        {
            introSource = gameObject.AddComponent<AudioSource>();
            loopSource = gameObject.AddComponent<AudioSource>();
        }
        introSource.playOnAwake = false;
        loopSource.playOnAwake = false;
        loopSource.loop = true;
    }

    public void Play()
    {
        double t0 = AudioSettings.dspTime + startDelay;
        introSource.clip = intro;
        loopSource.clip = loop;
        introSource.PlayScheduled(t0);
        // o loop entra exatamente no fim da intro (mesma taxa de amostragem)
        loopSource.PlayScheduled(t0 + intro.length);
    }

    public void Stop()
    {
        introSource.Stop();
        loopSource.Stop();
    }
}
```

Como funciona: `PlayScheduled` agenda a reprodução no relógio DSP, com resolução de amostra. O loop começa no instante exato em que a introdução termina e continua sem depender do `Update()`.

## 5. Camadas adaptativas (exploration / tension / combat)

O export de stems entrega um WAV por camada, com a mesma duração. **Todos os stems tocam juntos desde o início; a engine só altera o volume.** Assim não existem problemas de sincronia entre camadas.

```csharp
using UnityEngine;

public class LayeredMusic : MonoBehaviour
{
    [SerializeField] AudioSource exploration;
    [SerializeField] AudioSource tension;
    [SerializeField] AudioSource combat;
    [SerializeField] float fadeSeconds = 0.8f;

    readonly float[] target = new float[3];
    float[] pending = new float[3];

    void Start()
    {
        foreach (var source in new[] { exploration, tension, combat })
        {
            source.loop = true;
            source.playOnAwake = false;
            source.volume = 0f;
        }

        // Sincronia por amostra: os três começam no mesmo dspTime
        double t0 = AudioSettings.dspTime + 0.1;
        exploration.PlayScheduled(t0);
        tension.PlayScheduled(t0);
        combat.PlayScheduled(t0);

        SetLayer(0, 1f);   // exploration audível
    }

    public void SetLayer(int index, float value) => target[index] = Mathf.Clamp01(value);

    void Update()
    {
        float step = fadeSeconds > 0f ? Time.unscaledDeltaTime / fadeSeconds : 1f;
        var sources = new[] { exploration, tension, combat };
        for (int i = 0; i < sources.Length; i++)
            sources[i].volume = Mathf.MoveTowards(sources[i].volume, target[i], step);
    }
}
```

Dicas:

- Nunca use `Pause()`/`UnPause()` em um stem só: eles param de tocar em sincronia. Volume 0 é o "mudo" correto.
- `Time.unscaledDeltaTime` mantém o fade funcionando com `Time.timeScale = 0` (menu de pausa).
- Na transição para combate, comece o fade **no início do loop** (ou pelo menos na fronteira do compasso), não no meio de uma frase.
- Use um Audio Mixer com grupos `Music` e `SFX` e um `Limiter` no Master.

## 6. Crossfade entre faixas com dois `AudioSource`

A técnica recomendada pelo guia: dois `AudioSource` com `PlayScheduled` para alternar faixas com cauda de reverb sem corte.

```csharp
using System.Collections;
using UnityEngine;

public class CrossfadeMusic : MonoBehaviour
{
    [SerializeField] AudioSource primary;
    [SerializeField] AudioSource secondary;
    [SerializeField] float fadeSeconds = 1.5f;

    public void CrossfadeTo(AudioClip next)
    {
        secondary.clip = next;
        secondary.volume = 0f;
        secondary.PlayScheduled(AudioSettings.dspTime);
        StartCoroutine(Fade(primary, secondary, fadeSeconds));
    }

    IEnumerator Fade(AudioSource from, AudioSource to, float seconds)
    {
        float elapsed = 0f;
        while (elapsed < seconds)
        {
            elapsed += Time.unscaledDeltaTime;
            float t = Mathf.Clamp01(elapsed / seconds);
            from.volume = 1f - t;
            to.volume = t;
            yield return null;
        }
        from.Stop();
        (primary, secondary) = (secondary, primary);
    }
}
```

Se as duas faixas estão em compassos diferentes, comece o crossfade na fronteira do compasso (`60/bpm × beats_per_bar` s) para as batidas não se cruzarem.

## 7. One-shots (vitória, game over, item)

```csharp
using System.Collections;
using UnityEngine;

public class JinglePlayer : MonoBehaviour
{
    [SerializeField] AudioSource music;
    [SerializeField] AudioSource jingle;

    public IEnumerator PlayVictoryAndReturn(AudioClip victory, AudioClip credits)
    {
        music.Stop();
        jingle.clip = victory;
        jingle.loop = false;
        jingle.Play();
        yield return new WaitWhile(() => jingle.isPlaying);
        music.clip = credits;
        music.loop = true;
        music.Play();
    }
}
```

Regras: no Inspector, o clipe do jingle entra com `Compression Format = PCM` e **Loop desmarcado**; ele nunca recebe pontos de loop. Para game over, o jingle toca uma vez e a cena volta ao menu sem reiniciar a música de fundo.

## 8. Tabela de conferência

| Item | Valor esperado |
| :--- | :--- |
| Compression Format | PCM (nunca Vorbis para loop) |
| Load Type | Decompress On Load |
| Preload Audio Data | ligado |
| Loop do `AudioSource` | ligado só nas faixas de loop |
| One-shots | loop desligado |
| Stems | iniciados no mesmo `dspTime`, volume 0 quando inativos |
| Sample rate | 44100 Hz (mantenha o mesmo do projeto) |

## 9. Pegadinhas

- **Vorbis apaga/desloca o loop:** é o motivo de o guia exigir PCM ou Decompress On Load. Se o clique aparecer só na build e não no Editor, confira a plataforma: cada build target tem configuração de compressão própria (Override for Platform).
- **`AudioSource.loop = true` com clipe importado em Vorbis:** o Unity re-codifica e o loop nativo do `smpl` deixa de bater. PCM resolve.
- **`PlayScheduled` com `dspTime` copiado para variável antiga:** recalcule `AudioSettings.dspTime` imediatamente antes de agendar, e use margem de ~0,1 s.
- **Misturar `Play()` e `PlayScheduled()` nos stems:** o `Play()` começa no próximo frame; os stems ficam desalinhados por 1 a 2 frames. Use `PlayScheduled` nos três com o mesmo `t0`.
- **Reimportar e esquecer o Apply:** o Inspector de Audio Clip só aplica com o botão Apply.
- **Clipe estéreo importado como mono** (Force To Mono ligado): perde a imagem estéreo do Game Boy e das camadas com pan.
- **Música em Streaming + loop:** em algumas plataformas o Streaming recompõe blocos e o ponto de loop desliza. Para loop, prefira Decompress On Load.
- **MP3:** padding do MPEG quebra o loop; nunca converta os loops da skill para MP3.

## 10. Ligações úteis

- [Mapa dos assets](../README.md)
- [Referência de loops e engines](../../references/loops-e-engines.md)
- [Solução de problemas](../../references/troubleshooting.md)
