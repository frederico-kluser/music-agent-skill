# Modelos, preços e roteamento (OpenRouter)

## Duas unidades de cobrança

- **Texto**: USD por 1M de tokens (entrada e saída), informado pelo catálogo.
- **Lyria**: USD por **geração** (faixa/clipe), não por token. O comando
  `models` mostra `US$ 0.08/request` (Pro) e `US$ 0.04/request` (Clip) quando a
  fonte é estática; o catálogo live pode trazer `pricing.request`.

`pricing_1m` só devolve preços de token. `model_billing` devolve
`kind=per_request|per_token|unknown`; nunca misture as colunas.

## Papéis padrão

| Papel | Cadeia (preferência) | Requisito |
| :--- | :--- | :--- |
| director | claude-sonnet-5.5 → gemini-4-neon → gpt-5-mini → deepseek-v4.1-flash | structured outputs |
| composer | claude-sonnet-5.5 → gemini-4-neon → deepseek-v4.1-flash → gpt-5-mini | structured outputs |
| budget | deepseek-v4.1-flash → gpt-5-mini → gemini-3.8-flash | structured outputs |
| critic | gemini-3.8-flash → gemini-3.1-pro-preview → gemini-4-neon | áudio de entrada + structured outputs |
| critic_pro | gemini-3.1-pro-preview → gemini-4-neon → gemini-3.8-flash | idem |
| neural | lyria-3-pro-preview → lyria-3-clip-preview | saída de áudio |
| neural_clip | lyria-3-clip-preview → lyria-3-pro-preview | saída de áudio |

O catálogo é cacheado por 6 h (`models --refresh`). Sem catálogo, a resolução é
`static`: o manifesto registra `source=static` e o modelo efetivamente usado
vem da resposta, não da preferência.

## Status por candidato

`resolve_role` devolve `capable`, `missing_capability`, `not_in_catalog` ou
`unknown`. Só `capable` é escolhido automaticamente; um override explícito é
tentado mesmo fora do catálogo (e falha como erro terminal se não existir).
Fallback só percorre candidatos compatíveis e dentro do orçamento.

## Structured outputs

Estratégias em ordem: `json_schema` + `provider.require_parameters`, depois
`json_schema` sem a exigência, `json_object` e texto. Cada reparação reenvia a
conversa **atualizada** (resposta anterior + erro). Erros terminais não trocam
de estratégia; há teto explícito de POSTs por chamada estruturada.

## Orçamento

`--budget-usd/--max-cost` é admitido antes de cada POST, inclusive retries,
reparações, fallback e crítico. Estimativa de texto usa o payload serializado +
`max_tokens`; áudio usa o preço por geração. Preço desconhecido com teto →
bloqueio. Custo sem `usage.cost` é contabilizado como desconhecido/estimado.

## Erros

| HTTP | Exceção | Exit | Ação |
| :-: | :--- | :-: | :--- |
| 400 | `OpenRouterError` | 5 | validar payload/schema |
| 401/403 | `AuthError` | 4 | recriar/permissões da chave |
| 402 | `BudgetError` | 4 | saldo/teto |
| 404 | `NotFoundError` | 6 | slug/provider |
| 413 | `PayloadError` | 6 | reducer trecho/imagem |
| 429/5xx | `NetworkError` | 5 | retry com Retry-After/backoff |
| 200 com `error` | classificado | 4/5/6 | erro do provider, com segredo redigido |

## Privacidade

A chave descoberta automaticamente só é enviada para `openrouter.ai` em HTTPS.
Um endpoint alternativo exige credencial explícita/configuração
`MUSIC_AGENT_ALLOW_INSECURE_BASE_URL=1` para testes. Erros HTTP/JSON/SSE são
redigidos; base64 e cabeçalhos de autorização nunca aparecem em resumos.
