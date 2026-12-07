# Solução de problemas

## Exit codes

| Exit | Significado |
| :-: | :--- |
| 0 | sucesso (inclui `--dry-run`) |
| 2 | uso inválido, arquivo não encontrado, diretório de saída ocupado |
| 3 | dependência/recurso ausente (NumPy, FFmpeg quando exigido, SoundFont, dados do pacote) |
| 4 | autenticação ou orçamento (401/402/403) |
| 5 | rede/rate limit/timeout após tentativas |
| 6 | dados inválidos: JSON, schema, blueprint reprovado, crítica reprovada |
| 130 | interrompido |

Em `--json`, stdout tem um único objeto com `ok`, `error.kind` e `exit_code`;
logs vão para stderr. Texto e JSON usam o **mesmo** exit code para a mesma
falha.

## Orçamento

- `--budget-usd 0` bloqueia qualquer chamada paga.
- Custo sem `usage.cost` é estimado/reservado; não é zero.
- Um teto que não permite delimitar o custo máximo bloqueia antes do POST.
- Ao esgotar no meio do `theme`, a faixa é concluída offline e o status fica
  `budget_exceeded`; não há chamadas posteriores.
- `cost` mostra observado, estimado e comprometido separadamente.

## Fallback

- Erros de rede/429/5xx/schema tentam outro modelo compatível; se todos falham,
  o compositor/crítico offline assume com aviso.
- `--no-fallback` desliga isso e propaga o erro original.
- 401/403/402/404/413 não são mascarados por troca de formato/modelo.
- `--offline` proíbe rede inclusive em autotestes live.

## WAV/OGG

- `loop --apply wav` não recodifica; se o hash PCM mudou, é bug (reporte).
- `smpl.loop.end` é inclusivo; `LOOPLENGTH` é contagem.
- `loop --apply ogg` precisa de FFmpeg e só marca como aplicado se as tags
  existirem.
- OGG com loop não deve ser reencodado depois; recalcule as tags.
- MP3 em loop: não use.

## Render vazio ou mudo

- Rode `validate --blueprint arquivo.json --json`; um erro impede o render.
- Estilos 8-bit têm 4 canais; o compositor não converte uma pista `strings` em
  percussão — ela é descartada com correção registrada.
- Se o destino já existe, passe `--force` ou escolha outro `--out`.

## Wheel/instalação

- `prompt-library --json` deve retornar 18; se retornar menos, o wheel não
  contém `music_agent/data/` (reinstale a versão corrigida).
- `doctor` mostra `package-data` e `skill-docs`; a ausência de docs é normal no
  console script instalado.
- O `guide.md` não é distribuído no Git; referências a ele são documentais.

## Autoteste

```bash
music-agent --offline selftest --json     # 16 checks offline
music-agent --offline doctor --json
```

`--live-key`, `--live-structure` e `--live-neural` exigem rede/credencial e não
podem ser combinados com `--offline`. Uma subchecagem solicitada que falha
reprova o autoteste; `skip` não é `pass`.
