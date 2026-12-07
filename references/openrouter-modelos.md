# Modelos, roteamento e custos no OpenRouter (dezembro de 2026)

A skill fala diretamente com `https://openrouter.ai/api/v1` via HTTP/JSON (cliente próprio em
`scripts/music_agent/openrouter.py`, sem SDK), o que garante compatibilidade com o contrato da OpenAI e
controle fino de custo. Este documento cobre os papéis do pipeline, os slugs verificados, os preços, o
roteamento (`:exacto`, `:floor`, `:nitro`, `:batch`), cache de prompt, BYOK, `provider.require_parameters`,
structured outputs, códigos de erro e orçamento.

A fonte executável é `catalog.py`: `ROLE_MODELS` (cadeia de preferência), `ROLE_REQUIREMENTS` (capacidades
exigidas), `STATIC_PRICING` (preços de referência offline) e `resolve_role()` (escolha + fallbacks). O
catálogo ao vivo é cacheado por **6 horas** em `<state-dir>/models.json`; se a rede falhar, a skill usa o
cache ou os preços estáticos, nessa ordem.

## Papéis do pipeline

| Papel | Apelidos aceitos | Modelos padrão (em ordem de preferência) | Requisito técnico |
| :---- | :---- | :---- | :---- |
| `director` | `diretor` | `anthropic/claude-sonnet-5.5` → `google/gemini-4-neon` → `openai/gpt-5-mini` → `deepseek/deepseek-v4.1-flash-1017` | structured outputs |
| `composer` | `compositor` | `anthropic/claude-sonnet-5.5` → `google/gemini-4-neon` → `deepseek/deepseek-v4.1-flash-1017` → `openai/gpt-5-mini` | structured outputs |
| `budget` | `economico` | `deepseek/deepseek-v4.1-flash-1017` → `openai/gpt-5-mini` → `google/gemini-3.8-flash` | structured outputs |
| `critic` | `critico` | `google/gemini-3.8-flash` → `google/gemini-3.1-pro-preview` → `google/gemini-4-neon` | áudio de entrada + structured outputs |
| `critic_pro` | — (sem apelido pt-BR) | `google/gemini-3.1-pro-preview` → `google/gemini-4-neon` → `google/gemini-3.8-flash` | áudio de entrada + structured outputs |
| `neural` | `lyria`, `lyria-pro` | `google/lyria-3-pro-preview` → `google/lyria-3-clip-preview` | áudio de saída |
| `neural_clip` | `lyria-clip` | `google/lyria-3-clip-preview` → `google/lyria-3-pro-preview` | áudio de saída |

Uso rápido:

```bash
python scripts/music.py models --role critic
python scripts/music.py models --json
python scripts/music.py models --role economico
```

`models` devolve, por papel, o modelo escolhido, a cadeia inteira com preços/contexto/capacidades e o campo
`source` (`catalog`, `static` ou `override`). O override de modelo é aceito pelos comandos que chamam o LLM
(`plan --model`, `compose --model`, `critique --model`; em `neural`, `--model` escolhe o gerador). No `theme`,
use `--model-director`, `--model-composer` e `--model-critic`. Um override vira uma cadeia de um único
elemento, sem fallback automático.

## Slugs verificados e preços (por 1M de tokens)

| Slug | Papel típico | Entrada | Saída | Contexto | Modalidades |
| :---- | :---- | :-: | :-: | :-: | :---- |
| `anthropic/claude-sonnet-5.5` | Diretor/Compositor | US$ 2,00 | US$ 10,00 | 1,0M | texto+imagem+arquivo |
| `anthropic/claude-opus-5` | Compositor premium | US$ 5,00 | US$ 25,00 | 1,0M | texto+imagem+arquivo |
| `google/gemini-4-neon` | Compositor/crítico premium | US$ 3,00 | US$ 15,00 | 1,05M | texto+imagem+arquivo+áudio+vídeo |
| `deepseek/deepseek-v4.1-flash-1017` | Orçamento | US$ 0,02 | US$ 0,20 | 1,05M | texto+imagem |
| `openai/gpt-5-mini` | Alternativa econômica | US$ 0,25 | US$ 2,00 | 400K | texto+imagem+arquivo |
| `google/gemini-3.8-flash` | Crítico padrão | US$ 0,75 | US$ 3,75 | 1,05M | texto+imagem+arquivo+áudio+vídeo |
| `google/gemini-3.1-pro-preview` | Crítico de máxima percepção | US$ 2,00 | US$ 12,00 | 1,05M | texto+imagem+arquivo+áudio+vídeo |
| `google/lyria-3-pro-preview` | Faixa neural completa | — | — | 1,05M | texto+imagem → texto+áudio |
| `google/lyria-3-clip-preview` | Clipe neural de 30 s | — | — | 1,05M | texto+imagem → texto+áudio |

Lyria não é cobrado por token: **US$ 0,08 por faixa** (`lyria-3-pro-preview`) e **US$ 0,04 por clipe de
30 s** (`lyria-3-clip-preview`). No catálogo, `pricing.prompt`/`pricing.completion` vêm zerados; o valor
fixo está em `STATIC_PRICING = {"google/lyria-3-pro-preview": (0.08, 0.08), ...}`, e o custo real aparece no
campo `usage.cost` quando o provedor o informa.

### Preços de cache (quando o provedor oferece)

| Slug | Leitura de cache (entrada) | Cache de áudio |
| :---- | :-: | :-: |
| `anthropic/claude-sonnet-5.5` | US$ 0,10/M (5% do preço) | — |
| `anthropic/claude-opus-5` | US$ 0,50/M | — |
| `google/gemini-4-neon` | US$ 0,15/M | US$ 0,15/M |
| `google/gemini-3.8-flash` | US$ 0,075/M | US$ 0,075/M |
| `google/gemini-3.1-pro-preview` | US$ 0,20/M | US$ 0,20/M |
| `deepseek/deepseek-v4.1-flash-1017` | US$ 0,001/M | — |

Observação: no Gemini 3.1 Pro, prompts acima de 200 mil tokens têm preço maior (US$ 4,00/US$ 18,00 por 1M).
Como as especificações de chip e regras de modo cabem folgadamente nesse limite, o pipeline não deve se
aproximar do gatilho.

## Prompt caching

As instruções de sistema do Diretor e do Compositor são longas e **estáveis** — especificações de hardware,
escalas modais, regras de arranjo. Manter esse prefixo idêntico entre tentativas é o que permite ao provedor
reaproveitar o cache de entrada: no Claude Sonnet 5.5 a leitura cai de US$ 2,00 para US$ 0,10 por milhão de
tokens. A pipeline envia o prompt de sistema como bloco com `cache_control: {"type": "ephemeral"}` quando o
modelo é da família `anthropic/` (`pipeline._system_message`); nos demais provedores, o cache é implícito no
prefixo repetido. O cliente acumula o custo real em `Usage` (`prompt_tokens`, `completion_tokens`,
`cost_usd`, `calls`), exposto por `cost` e pelo campo `usage` dos relatórios JSON.

Práticas aplicadas pela skill:

1. Prompt de sistema do papel escrito uma vez e reutilizado (sem data/hora no texto).
2. Feedback da revisão entra como mensagem **nova** no fim da conversa, não como edição do sistema.
3. O trecho grande (brief JSON) vai no final do prompt do Compositor; o que varia fica fora do prefixo
   cacheável.
4. O estado da execução é gravado no `--state-dir`, para que uma repetição não reenvie o que já foi gerado.

## Roteamento de provedores

O OpenRouter permite escolher o provedor por sufixo no slug ou por parâmetros no payload:

| Sufixo / opção | Efeito | Quando usar |
| :---- | :---- | :---- |
| `:exacto` | prefere provedores com maior confiabilidade em tool calling e JSON | chamadas estruturadas críticas |
| `:floor` | escolhe o provedor mais barato | gerações em lote, variações |
| `:nitro` | escolhe o provedor de menor latência | prototipagem interativa |
| `:batch` | usa a API assíncrona de lotes (`POST /api/v1/batches`) | dezenas de faixas de um RPG |
| `:free` (ou `openrouter/free`) | modelos gratuitos, com limites diários | desenvolvimento e testes |

A variante `:batch` custa cerca de metade do preço normal (o catálogo confirma, por exemplo,
`google/gemini-4-neon:batch` a US$ 1,50/US$ 7,50 e `anthropic/claude-sonnet-5.5:batch` a US$ 1,00/US$ 5,00).
O cliente **não** usa lote por padrão: `theme` chama a API síncrona porque o crítico precisa do áudio a cada
revisão. Para lotes, chame a API de batches externamente com as mesmas instruções.

Para structured outputs, o cliente envia `"provider": {"require_parameters": true}` na primeira tentativa —
isso impede que a requisição caia num provedor que não suporta `json_schema`/`strict`. É o equivalente
programático ao `:exacto`.

## Structured outputs: escada de resiliência

`OpenRouterClient.chat_structured()` tenta três estratégias, em ordem, com reparação de JSON entre elas:

1. `response_format = {"type": "json_schema", "json_schema": {"name": ..., "strict": true, "schema": ...}}`
   + `provider.require_parameters = true` (caminho ideal, usado por Diretor, Compositor e Crítico).
2. `response_format = {"type": "json_object"}` (para provedores que não aceitam schema estrito).
3. Sem `response_format`, com instrução explícita de JSON no prompt.

Se o conteúdo vier em markdown, `schemas.parse_json_content()` extrai o primeiro objeto JSON válido (aceita
bloco ```` ```json ````, texto puro e conteúdo em partes). Se o JSON violar o contrato local (escala, campos,
limites), o cliente envia uma mensagem de reparação com o erro e pede o JSON completo de novo (padrão: 2
reparações). Se ainda falhar, levanta `OpenRouterError` com dica para trocar de modelo.

Modelos com structured outputs verificados no catálogo: Sonnet 5.5, Opus 5, Gemini 4 Neon, Gemini 3.8 Flash,
Gemini 3.1 Pro, DeepSeek V4.1 Flash, GPT-5 Mini (o DeepSeek declara `strict_tool_schemas` e
`structured_outputs`; os Gemini declaram `structured_outputs` e `response_format`).

## BYOK (Bring Your Own Keys)

Se você já tem créditos diretos na OpenAI, Anthropic ou Google, o modo BYOK do OpenRouter encaminha a
chamada para o provedor original. No plano *pay-as-you-go* há franquia gratuita de volume equivalente de até
US$ 25.000/mês; acima disso o OpenRouter cobra 5% de taxa. Vantagens para música: mantém o faturamento no
provedor que você já audita e preserva as condições de uso do modelo.

```bash
# a chave do OpenRouter continua sendo a única credencial da skill
export OPENROUTER_API_KEY=sk-or-v1-...
# a chave do provedor é cadastrada no painel do OpenRouter (BYOK), não no .env da skill
```

A skill **não** gerencia chaves de terceiros: ela só usa `OPENROUTER_API_KEY` (ou `OPENROUTER_KEY`, ou
`OPENROUTER_KEY_FILE`, ou `.env`/`~/.config/openrouter.env`). A resolução de chave e a validação via
`GET /key` estão em `openrouter.resolve_api_key()`.

## Erros e o que fazer

| HTTP | Exceção (`openrouter.py`) | Exit code | Causa provável | Correção |
| :-: | :---- | :-: | :---- | :---- |
| 400 | `OpenRouterError` (genérico) | 5 | payload inválido, schema inconsistente | validar JSON local; ver `troubleshooting.md` |
| 401 | `AuthError` | 4 | chave inválida/revogada | recriar em openrouter.ai/keys |
| 402 | `BudgetError` | 4 | créditos insuficientes | adicionar saldo; usar `budget` |
| 403 | `AuthError` | 4 | orçamento/permissão da chave | checar limites da chave/organização |
| 404 | `NotFoundError` | 6 | slug inexistente ou roteamento sem provedor | `models --role` para ver slugs válidos |
| 413 | `PayloadError` | 6 | áudio base64 grande demais | crítico usa trecho MP3 comprimido |
| 429 | `NetworkError` (retryable) | 5 | rate limit | espera exponencial/Retry-After; trocar de modelo |
| 5xx (inclui 503) | `NetworkError` (retryable) | 5 | falha temporária do provedor | retry automático; tentar mais tarde |
| outros 4xx | `OpenRouterError` (genérico) | 5 | requisição recusada | inspecionar a mensagem do provider no stderr |

O cliente repete erros retryable até `max_retries` (padrão 3), com atraso
`min(20, 1.5 × 2^(tentativa−1) + 0.25 × tentativa)` segundos ou o valor de `Retry-After` limitado a 0,5–30 s.

## Orçamento e controle de custo

O pipeline aceita **um** teto, exposto por dois nomes equivalentes (alias do mesmo argumento global):

- `--max-cost` / `--budget-usd`: teto em dólares para a execução inteira, incluindo revisões e crítico.
  Aceito por qualquer subcomando (o argumento é herdado pelo parser de cada comando).

Internamente o teto vira `OpenRouterClient(budget_usd=...)`; após cada chamada, `usage.cost_usd` é somado e
`check_budget()` levanta `BudgetError` (exit 4) se o teto for ultrapassado. Dicas:

| Estratégia | Efeito prático |
| :---- | :---- |
| override de compositor para `deepseek/deepseek-v4.1-flash-1017` (`compose --model …`) | reduz o custo do compositor em ~60× |
| `--max-revisions 1` | corta o custo do crítico pela metade |
| usar `critic` (3.8 Flash) no loop e `critic_pro` só na aprovação final | equilibra percepção e preço |
| cache de prompt com prefixo estável | leitura de entrada até 20× mais barata no Sonnet |
| `:batch` para variações em lote | ~50% do preço |
| `models --role budget` | mostra a cadeia mais barata que cumpre o contrato |

O comando `cost` lê o ledger global (`<state-dir>/usage.jsonl`) e mostra `total_usd`, número de `entries`, as
últimas execuções em `recent` e o caminho do `ledger`; `--json` devolve o objeto para scripts. O detalhe por
execução (tokens e `cost_usd`) fica no `run.json` da pasta da faixa e no próprio `recent`.

## Fallback de modelos

`catalog.resolve_role(role)` devolve `chosen`, `fallbacks` e `chain`. A regra de escolha: percorre a cadeia
de `ROLE_MODELS`, marca cada slug como disponível se estiver no catálogo e cumprir os requisitos
(`structured_outputs`, `audio_input` ou `audio_output`), e escolhe o primeiro disponível. Os demais viram
`fallbacks`, usados quando a chamada falha por 404/429/5xx ou por ausência de capacidade.

Exemplo de decisão: se o catálogo não tiver `google/gemini-3.8-flash`, o crítico cai para
`google/gemini-3.1-pro-preview` (mais caro, mais percepção); sem nenhum Gemini com áudio, o fallback final é o
crítico offline determinístico (`audio.offline_critique`), que mede clipping, LUFS, seam click e centro
espectral, mas não julga melodia.

## Nota de manutenção

Os preços e slugs acima são o snapshot de dezembro de 2026. No catálogo consultado durante o
desenvolvimento, `openai/gpt-5-mini` aparece com `expiration_date = 2026-12-11` — se o slug sumir, a cadeia
resolve automaticamente para outro modelo, ou use `openai/gpt-4.1-mini` (US$ 0,40/US$ 1,60) como substituto
econômico explícito. Para conferir o estado atual sem gastar tokens, `models --json` usa o catálogo e os
preços estáticos: nenhuma chamada de chat é feita.

## Fontes

- OpenRouter — Claude Sonnet 5.5 — <https://openrouter.ai/anthropic/claude-sonnet-5.5>
- OpenRouter — Claude Opus 5 — <https://openrouter.ai/anthropic/claude-opus-5>
- OpenRouter — Gemini 4 Neon — <https://openrouter.ai/google/gemini-4-neon>
- OpenRouter — Gemini 3.8 Flash — <https://openrouter.ai/google/gemini-3.8-flash>
- OpenRouter — Gemini 3.1 Pro Preview — <https://openrouter.ai/google/gemini-3.1-pro-preview>
- OpenRouter — DeepSeek V4.1 Flash 1017 — <https://openrouter.ai/deepseek/deepseek-v4.1-flash-1017>
- OpenRouter — GPT-5 Mini — <https://openrouter.ai/openai/gpt-5-mini> e GPT-4.1 Mini —
  <https://openrouter.ai/openai/gpt-4.1-mini>
- OpenRouter — modelos de áudio — <https://openrouter.ai/pt-BR/collections/audio-models> e
  <https://openrouter.ai/collections/audio-models>
- OpenRouter — Models API — <https://openrouter.ai/docs/api_reference/models>
- OpenRouter — limites de API e erros 402/429 — <https://openrouter.ai/docs/api_reference/limits>
- OpenRouter — FAQ (limites de modelos gratuitos) — <https://openrouter.ai/docs/faq>
- OpenRouter — BYOK — <https://openrouter.ai/docs/guides/overview/auth/byok>
- OpenRouter — integração com SDK da OpenAI —
  <https://openrouter.ai/docs/guides/community/openai-sdk>
- OpenRouter — structured outputs via Instructor —
  <https://python.useinstructor.com/integrations/openrouter/>
- Gemini 4 Neon batch — <https://openrouter.ai/google/gemini-4-neon:batch>
- GPT-5 Mini batch — <https://openrouter.ai/openai/gpt-5-mini:batch>
