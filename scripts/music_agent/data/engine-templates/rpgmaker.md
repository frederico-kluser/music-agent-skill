# RPG Maker MV / MZ — BGM em loop e ME one-shot

O RPG Maker MV/MZ lê **OGG Vorbis** e usa `LOOPSTART`/`LOOPLENGTH` (em
amostras). O pacote do `export` já separa BGM de ME e inclui `loop.json` com os
números exatos.

## O que o pacote contém

| Arquivo | Onde colocar | Tratamento |
| :--- | :--- | :--- |
| `audio/bgm/<slug>.ogg` | `audio/bgm/` | loop com `LOOPSTART` + `LOOPLENGTH` |
| `audio/me/<slug>.ogg` | `audio/me/` | one-shot **sem** tags de loop |
| `stems/` | — | camadas para mistura manual (MV/MZ não faz camadas nativas) |
| `loop.json` | — | `rpgmaker_loopstart`, `rpgmaker_looplength`, sample rate, status |
| `README-IMPORT.md` | — | este guia + dados da faixa |

Se o FFmpeg não estiver instalado, um one-shot é entregue como
`audio/me/<slug>.wav` e o pacote fica `partial`: converta para OGG antes de
distribuir. Para loop sem OGG o pacote é `failed` (não há áudio que o motor
aceite como BGM) e o aviso indica o comando para gerar o OGG.

## Como gerar/reparar manualmente

```bash
# pacote completo a partir de uma execução
music-agent export --dir output/<run_id> --engine rpgmaker

# se o OGG não existe, masterize com FFmpeg e tags
music-agent master --wav output/<run_id>/<slug>.wav

# auditar/ajustar um loop em amostras
music-agent loop --wav <arquivo>.wav --start 0 --length 96000 --apply both --json
```

`master` usa loudnorm em duas passadas e grava as tags no OGG sem um segundo
loudnorm. O OGG é gerado por padrão; `--no-ogg` desliga a exportação OGG.

## Números do loop

`loop.json` é a fonte da verdade:

- `loop_start_samples`: início do trecho repetido (após a intro).
- `loop_length_samples`: **contagem** de amostras, não índice final.
- `loop_end_samples`: índice final **inclusivo**.
- `loop_start_seconds` / `loop_length_seconds`: úteis para conferência.

`LOOPSTART` = `loop_start_samples`; `LOOPLENGTH` = `loop_length_samples`.
Não recalcule com `beats_per_bar` fixo: 6/8 e 7/8 mudam a unidade (o brief tem
`beat_unit` e o `loop.json` já traz o resultado do render).

## Um loop por arquivo

O motor usa o primeiro par `LOOPSTART`/`LOOPLENGTH`. Entregue um arquivo por
tema; não concatene loops.

## Conferência

- [ ] Loop em `audio/bgm/` com as duas tags e sample rate do `loop.json`.
- [ ] Jingles em `audio/me/` sem `LOOPSTART`/`LOOPLENGTH`.
- [ ] OGG não recodificado depois da gravação das tags.
- [ ] Build de distribuição testado (criptografia preserva as tags, mas muda o
      caminho/extensão).
