# Crítico multimodal

O crítico recebe um **trecho** de áudio (não a faixa inteira) e devolve o
contrato `AudioCritique`:

```json
{
  "approved": false,
  "score_1_to_10": 4,
  "melody_feedback": "…",
  "harmony_and_chip_feedback": "…",
  "rhythm_and_loop_feedback": "…",
  "actionable_fixes": ["…"]
}
```

## Entrada de áudio

O cliente monta:

```json
{"type": "input_audio", "input_audio": {"data": "<base64>", "format": "mp3"}}
```

- `max_tokens` padrão: **3000**.
- Formatos: WAV/MP3/OGG/FLAC detectados por assinatura de bytes. Bytes
  desconhecidos **não** são tratados como PCM16 e não são enviados como áudio.
- Tamanho máximo do arquivo do crítico: 12 MB; o pipeline gera um trecho menor.
- provider `require_parameters` só na primeira estratégia; se o provedor recusar,
  o cliente tenta json_object/texto **sem** repetir o mesmo payload.

## Trecho com a emenda do loop

`audio.make_critic_excerpt` gera até 45 s:

- faixa com loop: `[cauda do loop][início do loop]`, para o crítico ouvir o
  retorno que o jogador ouvirá;
- one-shot: início da faixa.

Sem FFmpeg, grava um WAV PCM curto (≤ 45 s) em vez de enviar o arquivo inteiro.

## Validação estrita

`pipeline._critique_validator` exige:

- `approved` **booleano** (uma string `"false"` não vira aprovação);
- `score_1_to_10` inteiro 1..10;
- os três eixos de texto não vazios;
- `actionable_fixes` como lista de textos.

Sinônimos de chave (ex.: `melody_critique`) são aceitos, mas tipos errados
geram reparação/erro. A decisão de revisão é `not approved`; uma nota alta de QA
não substitui uma recusa do crítico.

## Custos

O áudio de entrada consome tokens do provedor; o preço por audição depende do
modelo e do tamanho do trecho. O cliente mede o custo informado em
`usage.cost` e, quando ele não vem, registra como custo **desconhecido**
(estimativa reservada), nunca como zero. Use `--budget-usd` para limitar.

## Limites

- O crítico pode errar em estilos muito sintéticos; ele opina sobre o áudio que
  recebeu, não sobre a partitura.
- Não há garantia de que o modelo “ouviu” detalhes além do trecho enviado.
- O trecho é mono/22,05 kHz quando convertido para MP3; detalhes de brilho e
  graves podem ser atenuados.
