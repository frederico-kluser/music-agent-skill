# RPG Maker MV / MZ — música em loop da music-agent-skill

RPG Maker MV e MZ leem nativamente **OGG Vorbis** e usam as tags `LOOPSTART`/`LOOPLENGTH` (em amostras) para saber onde o tema começa a repetir. Este guia mostra onde colocar cada arquivo, como gerar/verificar as tags e como chamar BGM e ME nos eventos.

## 1. O que a skill entrega

| Arquivo | Onde colocar | Como o motor trata |
| :--- | :--- | :--- |
| `<slug>.ogg` com `LOOPSTART`/`LOOPLENGTH` | `audio/bgm/` | Toca a intro uma vez e repete o trecho de loop; sem as tags, repete o arquivo inteiro |
| `<slug>.ogg` de jingle (vitória, game over) | `audio/me/` | Toca uma vez como *Music Effect*; interrompe a BGM e a retoma no fim |
| Efeitos e stings curtos | `audio/se/` | One-shot de efeito sonoro |
| WAV | — | **Não use**: MV/MZ não tocam WAV como BGM |

Formato aceito: **OGG Vorbis** (44.1 kHz). M4A também é aceito, mas as tags de loop só funcionam em OGG; para música em loop entregue sempre OGG.

### Arquivos que o `export` entrega

```bash
python scripts/music.py export --dir output/<slug> --engine rpgmaker
```

Cria `output/<slug>/export/rpgmaker/` com:

| Arquivo | Uso |
| :--- | :--- |
| `audio/bgm/<slug>.ogg` | cópia pronta para colar em `audio/bgm/` do projeto |
| `README-IMPORT.md` | este guia (cópia de `assets/engine-templates/rpgmaker.md`) |
| `loop.json` | `rpgmaker_loopstart` e `rpgmaker_looplength` (amostras), além de `loop_start_seconds`/`loop_length_seconds` |

## 2. Estrutura de pastas

```
MeuJogo/
├── audio/
│   ├── bgm/   vila.ogg, chefe.ogg, overworld.ogg, creditos.ogg
│   ├── me/    vitoria.ogg, game_over.ogg, item.ogg
│   └── se/    porta.ogg, moeda.ogg
└── data/      (não mexa nos áudios daqui)
```

Se o projeto usar criptografia de áudio, o arquivo final ganha outra extensão (`.rpgmvo` no MV e `.ogg_` no MZ), mas o conteúdo continua sendo OGG com as mesmas tags — o jogo só desofusca na leitura. O export do RPG Maker gera os arquivos automaticamente a partir de `audio/bgm` e `audio/me`.

## 3. Checklist rápido

- [ ] Loop em `audio/bgm/<nome>.ogg` com `LOOPSTART`/`LOOPLENGTH` corretos.
- [ ] Jingles em `audio/me/<nome>.ogg` **sem** tags de loop.
- [ ] Arquivo convertido para OGG **antes** de contar as amostras (a conversão pode mudar o sample rate/duração).
- [ ] Tags conferidas com o script da seção 5.
- [ ] Nome do arquivo sem espaços e com o mesmo padrão de maiúsculas usado no evento.
- [ ] Se criptografar, rode o build de distribuição e teste o loop no build (não só no editor).

## 4. Como gerar o OGG com as tags certas

Ordem correta: renderizar WAV → masterizar/exportar OGG → **calcular e gravar as tags** em amostras. Se você re-codificar o OGG depois de gravar as tags, elas ficam presas a posições antigas e o loop desanda.

O caminho mais curto é usar a própria skill (ela calcula `LOOPSTART`/`LOOPLENGTH` a partir do brief):

```bash
# renderiza e já grava os metadados de loop no WAV (chunk smpl)
python scripts/music.py render --blueprint assets/blueprints/example-snes-village.json --out output/vila/vila.wav

# masteriza com loudnorm em 2 passadas e grava LOOPSTART/LOOPLENGTH no OGG
python scripts/music.py master --wav output/vila/vila.wav --ogg

# audita os pontos detectados
python scripts/music.py loop --wav output/vila/vila.wav --detect
```

Conversão manual (se você já tem o WAV sem metadados): o `ffmpeg` converte, mas não sabe onde fica o loop. Calcule a partir do brief:

```
segundos_por_batida = 60 / bpm
LOOPSTART  = intro_bars * beats_per_bar * segundos_por_batida * 44100
LOOPLENGTH = loop_bars  * beats_per_bar * segundos_por_batida * 44100
```

Exemplo do `example-snes-village.json`: `bpm=108`, `beats_per_bar=4`, `intro_bars=2`, `loop_bars=8` → `LOOPSTART = 8 × (60/108) × 44100 = 196.000` amostras e `LOOPLENGTH = 32 × (60/108) × 44100 = 784.000` amostras. Sempre confira o valor que a CLI gravou com o comando `loop --detect` — o arredondamento dela é o que vale.

Grave as tags com um script de uma linha (a CLI já faz isso; este é o fallback manual):

```bash
python -c "from mutagen.oggvorbis import OggVorbis; p='audio/bgm/vila.ogg'; o=OggVorbis(p); o['LOOPSTART']=['196000']; o['LOOPLENGTH']=['784000']; o.save(); print(dict(o.tags))"
```

Para faixas neurais (sem brief exato), use o PyMusicLooper para descobrir os pontos antes de gravar as tags:

```bash
uv tool install pymusiclooper --python "3.13"
pymusiclooper -i play --path "output/snes_overworld_lyria.wav"
pymusiclooper -i tag --path "output/snes_overworld_lyria.wav" --tag-offset
```

## 5. Como conferir as tags

```bash
python -c "from mutagen.oggvorbis import OggVorbis; import sys; o=OggVorbis(sys.argv[1]); print({k:o[k] for k in ('LOOPSTART','LOOPLENGTH') if k in o}); print('duracao:', o.info.length, 's')" audio/bgm/vila.ogg
```

- `LOOPSTART` é o deslocamento absoluto em amostras desde o início do arquivo (intro).
- `LOOPLENGTH` é o tamanho do loop em amostras.
- O motor toca `[0, LOOPSTART/44100)` uma vez e depois repete `[LOOPSTART/44100, (LOOPSTART+LOOPLENGTH)/44100)`.
- Se aparecer `duracao` muito diferente de `(intro_bars+loop_bars)*beats*60/bpm`, algum tratamento alterou o áudio depois da gravação das tags.

## 6. Chamadas de BGM e ME nos eventos

Use a caixa **Script** do evento (ou um *Common Event*):

```js
// BGM em loop (o motor consulta LOOPSTART/LOOPLENGTH automaticamente)
AudioManager.playBgm({ name: 'vila', volume: 90, pitch: 100, pan: 0 });

// Troca de tema com fade
AudioManager.fadeOutBgm(1.5);
setTimeout(function () {
    AudioManager.playBgm({ name: 'chefe', volume: 100, pitch: 100, pan: 0 });
    AudioManager.fadeInBgm(1.5);
}, 1500);

// Jingle de vitória como ME (interrompe a BGM e retoma no fim)
AudioManager.playMe({ name: 'vitoria', volume: 100, pitch: 100, pan: 0 });

// Jingle de game over (chamado no evento de derrota)
AudioManager.stopBgm();
AudioManager.playMe({ name: 'game_over', volume: 100, pitch: 100, pan: 0 });
```

Atalhos equivalentes em eventos:

- **Tocar BGM**: Mostrar Texto → Comandos de Áudio → Reproduzir BGM (ou o comando de script acima).
- **Fade na BGM**: Comando de Áudio → Fadeout da BGM (controla duração e volume).
- **Tocar ME**: Comando de Áudio → Reproduzir ME. Use ME, não BGM, para vitória/game over, porque o ME retoma a BGM anterior automaticamente.

### Troca adaptativa (exploration → combat) sem plugin

O MV/MZ não fazem camadas verticais nativas. O caminho seguro é **misturar cada camada como uma faixa completa** no render (por exemplo, `vila_exploracao.ogg` e `vila_combate.ogg`, mixando exploration com stem de combat ligado) e trocar nos eventos com fade:

```js
// quando o jogador entra em combate
AudioManager.fadeOutBgm(0.8);
setTimeout(function () {
    AudioManager.playBgm({ name: 'vila_combate', volume: 95, pitch: 100, pan: 0 });
    AudioManager.fadeInBgm(0.8);
}, 800);

// quando volta a explorar
AudioManager.fadeOutBgm(0.8);
setTimeout(function () {
    AudioManager.playBgm({ name: 'vila_exploracao', volume: 90, pitch: 100, pan: 0 });
    AudioManager.fadeInBgm(0.8);
}, 800);
```

Para camadas sincronizadas de verdade (stems tocando juntos), é necessário um plugin que crie buffers WebAudio independentes; a skill não instala plugin em projeto de terceiros, então prefira a versão misturada. Use **BGS** para ambiência contínua (vento, água) e **ME** só para vinhetas curtas.

## 7. One-shots (regra prática)

| Situação | Handler | Pasta | Loop |
| :--- | :--- | :--- | :--- |
| Vitória em batalha | `AudioManager.playMe` | `audio/me/` | sem tags |
| Game over | `AudioManager.playMe` | `audio/me/` | sem tags |
| Item/level up curto | `AudioManager.playMe` | `audio/me/` | sem tags |
| Tema de exploração | `AudioManager.playBgm` | `audio/bgm/` | com tags |
| Tema de batalha | `AudioManager.playBgm` | `audio/bgm/` | com tags |
| Créditos | `AudioManager.playBgm` | `audio/bgm/` | com tags (ou one-shot longo sem tags) |

Nunca coloque um jingle de vitória em `audio/bgm`: ele reiniciaria em loop e nunca devolveria a BGM de exploração.

## 8. Tabela de conferência

| Item | Valor esperado |
| :--- | :--- |
| Formato | OGG Vorbis 44.1 kHz |
| Pasta de loop | `audio/bgm/` |
| Pasta de jingle | `audio/me/` |
| Loop | `LOOPSTART` + `LOOPLENGTH` em amostras |
| Jingle | sem `LOOPSTART`/`LOOPLENGTH` |
| Nome do arquivo | minúsculo, sem espaços, igual ao usado no evento |
| Build | testar loop depois do build (criptografia) |

## 9. Pegadinhas

- **`LOOPSTART` em milissegundos ou em segundos:** a tag é em **amostras**. Um valor 44.100× maior que o esperado é o erro clássico.
- **Recodificar depois de gravar a tag:** `ffmpeg`/conversor descarta os comentários Vorbis. Recalcule e regrave as tags ao final.
- **WAV em `audio/bgm`:** o RPG Maker MV/MZ não reconhece WAV como BGM; converta para OGG.
- **Mais de um loop no arquivo:** o motor usa apenas o primeiro `LOOPSTART`/`LOOPLENGTH`. Para música em loop, entregue um arquivo por tema.
- **LOOPLENGTH ausente:** alguns builds repetem do `LOOPSTART` até o fim do arquivo; se `LOOPLENGTH` não existir, o trecho final de reverb vira parte do loop e pode estalar. A skill grava as duas tags.
- **Criptografia:** depois de ativar a opção de criptografar áudio, recompile o jogo e teste — o arquivo criptografado preserva as tags, mas o caminho/extensão muda (`.rpgmvo`/`.ogg_`).
- **Nome com maiúsculas:** no Windows funciona, mas em Android/iOS/Linux o teste falha. Padronize tudo em minúsculas.
- **Volume do ME:** um ME em 100 de volume abafa a BGM que retorna; nivele os jingles com loudnorm (alvo do guia: −16 LUFS, true peak −1,5 dBTP) para não estourar.

## 10. Ligações úteis

- [Mapa dos assets](../README.md)
- [Referência de loops e engines](../../references/loops-e-engines.md)
- [Referência de direitos autorais e divulgação](../../references/direitos-autorais.md)
- [Solução de problemas](../../references/troubleshooting.md)
