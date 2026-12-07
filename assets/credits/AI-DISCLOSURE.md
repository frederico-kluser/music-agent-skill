# Divulgação de conteúdo gerado por IA — modelos para Steam e lojas

Modelo de texto, em **português e inglês**, para declarar o uso de IA na trilha sonora de um jogo. Cobre as duas categorias da Steam (Pre-Generated AI Content e Live-Generated AI Content), a página da loja, os créditos in-game e a auditoria interna recomendada pelo guia.

> ⚠️ **Aviso:** isto é um modelo operacional de redação, não aconselhamento jurídico. As políticas de loja e a legislação mudam; valide com a Steamworks, com o EU AI Act e com um advogado antes do lançamento. Os fatos abaixo seguem o guia do projeto (política da Steam de janeiro de 2026, Lei nº 9.610/1998, USCO e Art. 50 do EU AI Act).

## 1. O que declarar (resumo da política)

A Steamworks Content Survey, reformulada em janeiro de 2026, concentra a exigência naquilo que o jogador efetivamente consome — ferramentas de produtividade e de código ficam fora do escopo.

| Situação | Categoria | Declara? |
| :--- | :--- | :--- |
| Música de IA presente na build final ou em materiais de loja (trailers, screenshots) | **Pre-Generated AI Content** | **Sim, obrigatório** — mesmo que um compositor humano tenha editado/rearranjado depois |
| IA usada só para placeholders temporários, removidos integralmente antes do lançamento (sem arquivo oculto no pacote) | — | Não |
| Jogo que chama a API de IA em tempo de execução para compor música dinamicamente | **Live-Generated AI Content** | **Sim** — declare o recurso, os guardrails contra conteúdo ilegal e como os custos de API são cobrados por meios aceitos pela Steam |

Impacto adicional para a União Europeia: o **Art. 50 do EU AI Act** (em vigor desde 2 de agosto de 2026) exige transparência legível por máquina em áudios sintéticos gerados por IA. A marca-d'água **SynthID**, reportada nas saídas do Lyria 3, é o tipo de mecanismo alinhado a esse requisito — não remova marcas-d'água nem metadados de proveniência.

## 2. Placeholders

Substitua todos os `{{...}}` antes de publicar; deixar placeholder no texto final é erro de divulgação.

| Placeholder | Significado | Exemplo |
| :--- | :--- | :--- |
| `{{GAME_NAME}}` | Nome comercial do jogo | `Bruma Eterna` |
| `{{STUDIO_NAME}}` | Estúdio/equipe | `Ondokai Games` |
| `{{CONTACT_EMAIL}}` | Contato de imprensa/suporte | `contato@studio.example` |
| `{{RELEASE_DATE}}` | Data de lançamento | `2027-03-14` |
| `{{AI_TOOLS}}` | Ferramentas/modelos usados | `agentes de LLM via OpenRouter, Google Lyria 3` |
| `{{AI_ROUTE}}` | Rota técnica resumida | `partituras simbólicas (MIDI) com edição humana` |
| `{{AI_TRACKS}}` | Faixas afetadas | `tema de vila, batalha final e créditos` |
| `{{HUMAN_WORK}}` | Trabalho humano feito depois | `seleção de temas, reescrita de melodias, instrumentação e masterização` |
| `{{API_PROVIDER}}` | Provedor da API em runtime | `OpenRouter` |
| `{{MODERATION_LAYER}}` | Guardrails de conteúdo | `filtros de moderação do provedor e prompts fechados sem nomes/franquias` |
| `{{CURRENCY}}` / `{{COST_FREQUENCY}}` | Forma de custeio da API | `créditos pré-pagos`, `custo absorvido pelo estúdio` |

## 3. Template — Pre-Generated AI Content (música na build final)

### 3.1 Resposta curta para o Steamworks Content Survey (inglês)

```
{{GAME_NAME}} contains music generated with artificial intelligence tools ({{AI_TOOLS}}) during development.
The affected audio is pre-generated: it was produced before release, is shipped inside the game build and/or used in
store materials, and does not change at runtime. A human composer/music director curated the prompts, edited and
rearranged the resulting material ({{HUMAN_WORK}}) before mastering the final tracks.
The game does not generate music or other content with AI while the player is running it.
Affected tracks: {{AI_TRACKS}}.
```

### 3.2 Resposta curta em português (para uso interno, mídia ou loja BR)

```
{{GAME_NAME}} contém músicas geradas com ferramentas de inteligência artificial ({{AI_TOOLS}}) durante o
desenvolvimento. O áudio afetado é pré-gerado: foi produzido antes do lançamento, está na build final e/ou em
materiais de loja e não muda em tempo de execução. Um compositor/diretor musical humano curou os prompts, editou e
rearranjou o material resultante ({{HUMAN_WORK}}) antes da masterização. O jogo não gera música nem outro conteúdo
por IA enquanto o jogador está jogando. Faixas afetadas: {{AI_TRACKS}}.
```

### 3.3 Texto de loja (mais descritivo, jogador final)

**Português:**

```
Sobre o uso de IA na trilha sonora
Alguns temas de {{GAME_NAME}} ({{AI_TRACKS}}) foram prototipados com agentes de IA simbólicos e modelos neurais
({{AI_TOOLS}}) e posteriormente editados, instrumentados e masterizados manualmente pela nossa equipe
({{HUMAN_WORK}}). O jogo não gera áudio por IA durante a execução: toda a música é pré-renderizada e distribuída
como arquivo de áudio, com os mesmos loops e misturas que você ouve no jogo.
Dúvidas sobre a trilha: {{CONTACT_EMAIL}}.
```

**Inglês:**

```
About AI use in the soundtrack
Some of {{GAME_NAME}}'s themes ({{AI_TRACKS}}) were prototyped with symbolic AI agents and neural music models
({{AI_TOOLS}}) and were later edited, arranged, instrumented and mastered by our team ({{HUMAN_WORK}}).
The game does not generate audio with AI at runtime: all music is pre-rendered and shipped as audio files, with
the same loops and mixes you hear in-game.
Soundtrack questions: {{CONTACT_EMAIL}}.
```

## 4. Template — Live-Generated AI Content (música gerada em runtime)

Use **apenas** se o jogo chamar a API durante a partida. Este é o caso mais sensível: além da declaração, a Steam exige descrição dos guardrails e um meio aceito de cobrar eventuais custos de API.

**Inglês (Steamworks):**

```
{{GAME_NAME}} includes a live-generated AI content feature: dynamic music is requested from {{API_PROVIDER}}
({{AI_TOOLS}}) while the game is running, based on in-game events.
Guardrails: (1) requests are templated and reviewed — players cannot type free-form prompts; (2) only fictional
game-world references are used, never real people, living composers or protected franchises; (3) outputs pass
through provider moderation before playback; (4) generated audio is never persisted to the player's save data.
API costs are pre-paid by {{STUDIO_NAME}} with {{CURRENCY}} and are not charged to players through unsupported
payment methods. The feature can be disabled in the settings menu, in which case the game falls back to the
pre-recorded soundtrack.
```

**Português (página da loja / FAQ):**

```
{{GAME_NAME}} inclui geração de conteúdo por IA em tempo real: músicas dinâmicas são solicitadas a
{{API_PROVIDER}} ({{AI_TOOLS}}) durante a partida, a partir de eventos do jogo.
Guardrails: (1) as requisições são modelos fechados, sem campo de texto livre para o jogador; (2) o conteúdo usa
apenas referências fictícias do universo do jogo, nunca pessoas reais, compositores vivos ou franquias protegidas;
(3) as respostas passam pela moderação do provedor antes de tocar; (4) o áudio gerado não é gravado nos saves do
jogador. Os custos de API são pré-pagos por {{STUDIO_NAME}} e não são repassados por meios de pagamento não
suportados pela loja. O recurso pode ser desativado nas configurações; nesse caso o jogo usa a trilha pré-gravada.
```

## 5. Texto para o caso híbrido (via simbólica com edição humana)

Quando a rota principal é a **simbólica** (LLM gera JSON/MIDI, DSP local renderiza, humano edita), a declaração pode ser mais específica e forte — exatamente o exemplo do guia:

```
Alguns temas de exploração e batalha foram prototipados com agentes de IA simbólicos (MIDI) e posteriormente
editados, instrumentados e masterizados manualmente pela nossa equipe. O jogo não gera áudio por IA durante a
execução.
```

```
Some exploration and battle themes were prototyped with symbolic AI agents (MIDI) and later edited, instrumented
and mastered by our team. The game does not generate audio with AI at runtime.
```

Por que isso importa: no Brasil, o art. 11 da Lei nº 9.610/1998 limita a condição de autor à pessoa física criadora; nos EUA, o USCO não protege obras geradas puramente por prompt. Manter histórico de prompts, versões, projetos de DAW e o diff das edições humanas documenta a **contribuição criativa humana efetiva** — e é a melhor defesa de titularidade do que você efetivamente criou.

## 6. Créditos in-game (tela de créditos)

**Português:**

```
Trilha sonora
Composição e direção musical: {{HUMAN_WORK}}
Ferramentas de IA utilizadas no protótipo: {{AI_TOOLS}}
Músicas pré-geradas com edição humana ({{AI_TRACKS}}).
```

**Inglês:**

```
Soundtrack
Music composition and direction: {{HUMAN_WORK}}
AI tools used for prototyping: {{AI_TOOLS}}
Pre-generated music with human editing ({{AI_TRACKS}}).
```

Se usar bancos com crédito obrigatório, acrescente a linha correspondente (ex.: `8BitSf por @RoyTheRailfannerIndustries`; `Salamander Grand Piano por Alexander Holm`). Ver [licenças de SoundFonts](../soundfonts/README.md).

## 7. Auditoria interna antes do lançamento

Mantenha uma planilha (fora do build do jogo) classificando **cada** música:

| Coluna | Conteúdo |
| :--- | :--- |
| `track_id` | Nome/arquivo da faixa |
| `origem` | (a) 100% IA, (b) assistida por IA com edição humana substancial, (c) 100% humana |
| `ferramentas` | Modelos, versões e data |
| `prompts_md5` | Hash dos prompts/briefs usados |
| `edicoes_humanas` | O que foi reescrito, rearranjado, instrumentado, mixado |
| `arquivos_entregues` | WAV/OGG da build, com LOOPSTART/LOOPLENGTH |
| `declarado_na_steam` | sim/não + texto usado |

Checklist do guia:

- [ ] Auditoria em três faixas de autoria (a/b/c) preenchida e revisada.
- [ ] Cadeia de licenças fechada: nenhum SoundFont não comercial (Arachno) ou extraído de ROM entrou na renderização; termos do provedor/modelo cobrem distribuição comercial.
- [ ] Filtro contra imitação: nenhum prompt cita compositores vivos ou franquias comerciais.
- [ ] Declaração clara e específica na Steam (Pre-Generated e/ou Live-Generated) com os textos deste modelo.
- [ ] Revisão contratual: anexos com ativos assistidos por IA em contratos de freelancer/publisher, com cláusulas de cessão e indenização de PI.
- [ ] EU AI Act Art. 50: transparência legível por máquina preservada (marcas-d'água/synthID), sem remoção de metadados de proveniência.
- [ ] Se houver recurso Live-Generated: guardrails descritos, fallback offline e cobrança de API por meio aceito pela loja.
- [ ] Revisão final de que nenhum texto publicável ainda contém `{{...}}`.

## 8. Ligações úteis

- [Mapa dos assets](../README.md)
- [Referência de direitos autorais](../../references/direitos-autorais.md)
- [Referência de modelos e custos do OpenRouter](../../references/openrouter-modelos.md)
- [Licenças de SoundFonts](../soundfonts/README.md)
