# Roadmap corretivo · music-agent-skill

**Status de implementação:** os 23 nós foram implementados e publicados na
**v0.1.2** ([PR #8](https://github.com/frederico-kluser/music-agent-skill/pull/8),
[release v0.1.2](https://github.com/frederico-kluser/music-agent-skill/releases/tag/v0.1.2)).
A suíte passou de 94 para **113 testes** e o autoteste offline de 14 para
**16 checks**; wheel, docs e CI (Linux/Windows/macOS, Python 3.10/3.12/3.13)
foram validados. Este documento permanece como registro da auditoria e do
critério de aceite de cada nó.

**Por onde começar:** os nós **R01, R02, R03, R11 e R17** são críticos e não têm pré-requisitos. Eles tratam de credenciais, cobranças, entradas inválidas e preservação dos arquivos do usuário. R03 desbloqueia R04, que impede o render de uma partitura reprovada. Afinar o compositor não corrige um `export` que copia a música anterior.

**Base da revisão:** `4b148eb8432b96f5f14f7d6eadc60bcae667eb1a` (versão declarada `0.1.1`), em 06/12/2026, horário de São Paulo. Guia confrontado: cópia local de `guide.md`, SHA-256 `a46644f137503bb744cdf2ab284ca577a4d3d4f20f804a3fcb5289732f6f38ac`. O guia não é distribuído no Git; por isso as referências a ele usam seção e linha, e as referências ao código são links relativos ao repositório.

**Alcance da evidência.** Rodei a suíte existente (**94 testes passaram**) e o autoteste offline (**14 passaram**) em Windows, Python 3.12.10, NumPy 2.2.6, com FFmpeg 9.0.2. Os casos abaixo são lacunas que esses resultados não detectam. **R** = reproduzido com entradas locais, fixtures ou transporte simulado; **I** = confirmado por inspeção do caminho de código ou confronto de documentos. Não houve chamadas pagas, audição humana, execução em hardware de console nem certificação dos importadores de engines. Os **testes pedidos** em cada nó são regressões a implementar, não resultados já obtidos.

## Como executar o DAG

Uma seta `A → B` significa que **B depende de A**. A tabela é a lista canônica de dependências imediatas. **P0** = risco de cobrança indevida, perda/exposição de dados ou falso sucesso que aceita um artefato inválido; **P1** = resultado musical, entrega ou diagnóstico incorreto; **P2** = defeito de distribuição, documentação ou manutenção sem bloqueio imediato do render local. Prioridade não substitui dependência. Nós no mesmo nível só devem editar simultaneamente áreas distintas; vários tocam o pipeline.

| ID | Correção | Prioridade | Depende de |
|---|---|---|---|
| R01 | Vincular credenciais ao destino e ocultar segredos nos erros | P0 | — |
| R02 | Autorizar gasto antes de cada tentativa e reconciliar o custo | P0 | — |
| R03 | Validar estruturas, números e limites antes de compor/renderizar | P0 | — |
| R04 | Fazer QA bloquear de fato, em texto e JSON | P0 | R03 |
| R05 | Reparar JSON, rotear fallback e preservar erros terminais | P1 | R01, R02, R03 |
| R06 | Validar mídia e finalização do stream neural | P1 | R01, R02 |
| R07 | Tornar os autotestes live verificáveis e o offline inviolável | P0 | R05, R06 |
| R08 | Preservar compasso, forma curta e instruções explícitas da cena | P1 | R03 |
| R09 | Corrigir graus, acordes, registro e leitmotiv | P1 | R03 |
| R10 | Corrigir canais, percussão, pan e timbres anunciados | P1 | R04 |
| R11 | Marcar WAV sem recodificar nem perder chunks | P0 | — |
| R12 | Unificar a convenção de loop e não aplicar falsos candidatos | P1 | R11 |
| R13 | Fazer o MIDI editável descrever a mesma execução do WAV | P1 | R08 |
| R14 | Fazer os stems recomporem o arranjo sem saturação | P1 | R10, R12 |
| R15 | Medir e masterizar o sinal realmente entregue | P1 | — |
| R16 | Conectar o backend opcional de SoundFont à renderização | P1 | R12, R13, R14 |
| R17 | Isolar execuções, preservar revisões e suas origens | P0 | — |
| R18 | Fazer a reprovação do crítico produzir uma revisão útil | P1 | R04, R05, R12, R15, R17 |
| R19 | Exportar os artefatos da execução certa para cada engine | P1 | R08, R12, R14, R17 |
| R20 | Distribuir recursos junto com o comando instalado | P2 | — |
| R21 | Corrigir falsos verdes e versões divergentes na entrega | P2 | — |
| R22 | Corrigir receitas e exemplos técnicos que não se reproduzem | P2 | R07, R08, R19, R20 |
| R23 | Corrigir orientações comerciais sem fonte ou sem lastro | P2 | R17 |

```mermaid
flowchart TD
  R01["01 · Credenciais"] --> R05["05 · Respostas e roteamento"]
  R02["02 · Orçamento"] --> R05
  R03["03 · Entrada"] --> R05
  R01 --> R06["06 · Mídia neural"]
  R02 --> R06
  R05 --> R07["07 · Autotestes"]
  R06 --> R07
  R03 --> R04["04 · Bloqueio de QA"]
  R03 --> R08["08 · Compasso e forma"]
  R03 --> R09["09 · Harmonia"]
  R04 --> R10["10 · Canais e timbres"]
  R11["11 · Integridade WAV"] --> R12["12 · Loop"]
  R08 --> R13["13 · MIDI"]
  R10 --> R14["14 · Stems"]
  R12 --> R14
  R12 --> R16["16 · SoundFont"]
  R13 --> R16
  R14 --> R16
  R04 --> R18["18 · Revisão musical"]
  R05 --> R18
  R12 --> R18
  R15["15 · Master e medição"] --> R18
  R17["17 · Identidade da execução"] --> R18
  R08 --> R19["19 · Export por engine"]
  R12 --> R19
  R14 --> R19
  R17 --> R19
  R07 --> R22["22 · Receitas reproduzíveis"]
  R08 --> R22
  R19 --> R22
  R20["20 · Distribuição"] --> R22
  R21["21 · Verificações de entrega"]
  R17 --> R23["23 · Direitos e proveniência"]
```

### Prompt-mestre para o agente executor

> Implemente **somente o nó indicado pelo mantenedor**. Leia sua evidência, o contrato público afetado e as dependências na tabela. Confira se a falha ainda existe no HEAD de trabalho; se já foi corrigida, mostre o teste que a impede, sem reimplementar. Caso contrário, fixe a entrada mínima em uma regressão que falhe pelo motivo descrito, aplique a menor correção suficiente e prove os critérios de aceite. Não troque de framework, não acesse chaves reais, não chame serviços pagos nem publique nada. Use transporte falso para a API, diretórios e estado temporários para arquivos, e um leitor independente para testar formatos binários. Rode o teste específico e a suíte; relate o antes/depois, artefatos e limites não verificados. Não marque um nó como concluído por uma melhora de score ou por um comando que apenas terminou com exit 0.

## Contratos de agente e OpenRouter

### R01 — Credencial só para o destino autorizado

**Evidência (I/R):** a [descoberta](scripts/music_agent/openrouter.py#L152-L192) busca também ocorrências livres em arquivos de configuração e lê fontes de menor prioridade mesmo tendo uma candidata explícita. O [endpoint](scripts/music_agent/__init__.py#L21-L23) é configurável; a [validação](scripts/music_agent/openrouter.py#L269-L283) e o [cliente autenticado](scripts/music_agent/openrouter.py#L356-L403) não exigem a mesma origem HTTPS de confiança para usar a chave descoberta. O tratamento HTTP mascara segredos, mas [erros no corpo JSON](scripts/music_agent/openrouter.py#L531-L539) e [erros SSE](scripts/music_agent/openrouter.py#L725-L739) deixaram uma sentinela fictícia inteira na mensagem da exceção. **Não foi observada exposição de nenhuma chave real.**

- **Prompt:** Restrinja o escopo da credencial descoberta automaticamente ao serviço autorizado, inclusive em redirecionamentos. Um endpoint alternativo de teste deve receber transporte/credencial próprios. Honre fontes explícitas antes de procurar outras e centralize a remoção de dados sensíveis em mensagens, logs e manifestos.
- **Aceite:** nenhuma credencial de usuário segue para origem diferente por configuração implícita; um valor comentado não substitui uma chave nomeada. Chave-canário, cabeçalho de autorização e dados base64 não reaparecem nas superfícies públicas, inclusive com `--verbose` e em falhas de stream.
- **Testes:** só com canários e transporte em memória: fonte explícita sem ler as inferiores, arquivo comentado, `.env` filho sem chave e pai válido, origem permitida, origem alternativa e redirecionamento entre origens. Resposta 200 com `error.code=401` não valida a conta, nem falha 503 prova chave revogada. Conferir cabeçalhos e ausência dos canários em stdout, stderr, exceções e arquivos gerados.

### R02 — Orçamento não pode ser um alarme posterior à cobrança

**Evidência (R):** com teto `0` e transporte que informa US$ 0,04, [chat](scripts/music_agent/openrouter.py#L519-L551) faz **1 POST** e só então lança `BudgetError`; no limite exato, [check_budget](scripts/music_agent/openrouter.py#L379-L384) também libera a tentativa. No [stream](scripts/music_agent/openrouter.py#L731-L769), uso conhecido de uma tentativa sem áudio é descartado; sem `usage.cost`, [Usage.add](scripts/music_agent/openrouter.py#L291-L305) registra zero. O [dry-run](scripts/music_agent/pipeline.py#L822-L846) usa constantes, e a [tabela](scripts/music_agent/catalog.py#L94-L105) coloca preços por **faixa** nas colunas por milhão de **tokens**. É diferente do teto prometido no [contrato](SKILL.md#L160-L165).

- **Prompt:** Faça a admissão financeira **antes de cada POST**, inclusive retries, reparos, fallback, crítico e autoteste pago. Diferencie preço por geração e por token; reserve um limite superior justificável ou, em modo de teto estrito, recuse a operação quando não for possível garanti-lo. Registre por tentativa custo informado, estimativa ou desconhecido, sem somar duas vezes. Preserve cobranças conhecidas em saídas com erro.
- **Aceite:** teto zero, esgotado, inválido ou menor que o custo mínimo de um clipe não envia geração paga. Resposta sem custo não é “gratuita”; timeout ambíguo não autoriza automaticamente novo gasto. Estimativa, custo observado e limite da conta são conceitos separados. `--no-fallback` devolve erro de orçamento; degradação permitida não gera outra cobrança e é identificada no manifesto.
- **Testes:** contador de POSTs com tetos `0`, `0.039`, `0.04` e tarifa fixa `0.04`; custo variável sem limite verificável; duas tentativas de `0.04` sob teto `0.05`; resposta sem `usage`; interrupção após o provedor informar custo. Conferir itens do ledger, total, estimativa do dry-run e número de pedidos. Não testar com dinheiro.

### R03 — Uma fronteira de dados estrita, antes de qualquer alocação

**Evidência (I/R):** [load_json](scripts/music_agent/pipeline.py#L96-L103) aceita extensões numéricas do parser Python; [construtores e conversões](scripts/music_agent/schemas.py#L405-L484) convertem antes de validar a estrutura dos eventos. [validate_brief](scripts/music_agent/schemas.py#L715-L826) preenche um objeto vazio, e [_brief_validator](scripts/music_agent/pipeline.py#L128-L132) descarta os avisos, aceitando-o como brief do diretor. O [override `--bpm`](scripts/music_agent/pipeline.py#L258-L267) é aplicado depois dos limites. `--sr`, `--timeout`, número de tentativas e orçamento também não têm limites coerentes de entrada em todos os comandos.

- **Prompt:** Separe validação estrutural, validação musical e reparação explícita. Rejeite campos obrigatórios ausentes em resultado do LLM, tipos incompatíveis, números não finitos e pedidos inviáveis antes de rede, FFT ou criação de saída. Defina limites documentados para taxa, eventos, expansão de acordes, duração e frames totais; mantenha compatibilidade com os três blueprints válidos.
- **Aceite:** `validate` audita o que recebeu, não um substituto inventado; `--fix` informa cada transformação recuperável. Um `null`, booleano numérico, `NaN`, infinito, array no lugar de nota ou tempo fora do limite tem diagnóstico com caminho do campo. Flags inválidas dão exit 2; dados inválidos, exit 6. Nenhum JSON emitido tem `NaN`/`Infinity`.
- **Testes:** tabela de entradas inválidas em brief, nota, acorde e CLI; provar rejeição de `plan --offline --bpm 999` e `--sr` fora dos limites sem alocar um buffer grande. Injetar `{}` como saída da API; não permitir que vire um tema padrão aprovado. Revalidar os exemplos publicados.

### R04 — A nota de QA precisa impedir a produção incorreta

**Evidência (R):** sobre um NES contendo apenas baixo, [validate](scripts/music_agent/cli.py#L490-L529) sinalizou `missing_channel`, nota 82, **exit 6 em texto e 0 com `--json`**. [render_command](scripts/music_agent/pipeline.py#L855-L892) recebeu o mesmo erro e mesmo assim gravou a faixa com status `rendered`; a CLI retornou `ok: true` e `validation.ok: false`. A [CI](.github/workflows/ci.yml#L89-L93) usa justamente o modo JSON. [O saneador](scripts/music_agent/qa.py#L419-L459) também pode recolocar uma nota fora da escala ao limitar a tessitura *depois* do encaixe modal; baixo 35 em Ré maior termina em 36 (Dó natural), inclusive após uma segunda passagem.

- **Prompt:** Faça a decisão de QA ser única em CLI, compositor e render. Só renderize/exporte quando não restarem erros; nunca “conserte” uma pista obrigatória ausente atribuindo um papel incompatível. Para notas melódicas, escolha a altura permitida na interseção entre modo e tessitura. Conserve no relatório as correções que realmente mudaram a partitura.
- **Aceite:** texto e JSON retornam o mesmo exit code, independentemente da nota numérica. Erro não reparável não cria/substitui WAV, MIDI, OGG nem manifesto de sucesso. Reparação é idempotente; não há nota fora do modo depois dela. A expansão pendente de `chords_for_arp` conta no exame da partitura que tocará.
- **Testes:** NES sem lead; Ré maior + baixo 35; acorde expandido em conflito com notas existentes; blueprint com erro na última pista. Para cada um comparar `validate`, `validate --fix`, `render` e seus equivalentes `--json`, estado dos arquivos e `fix(fix(x)) == fix(x)`.

### R05 — Reparação, roteamento e fallback devem mudar a próxima chamada certa

**Evidência (R/I):** em [chat_structured](scripts/music_agent/openrouter.py#L592-L665), o reparo constrói novas `messages`, mas o `payload` da mesma estratégia conserva a lista antiga: as duas chamadas do probe receberam **1 e 1** mensagens. Um 401 simulado causou **4 tentativas** e virou erro genérico exit 5. [resolve_role](scripts/music_agent/catalog.py#L201-L245) pode escolher candidato marcado indisponível; [plan](scripts/music_agent/pipeline.py#L272-L314) usa apenas `chosen`, embora a [referência](references/openrouter-modelos.md#L188-L193) anuncie fallback entre modelos. No [crítico](scripts/music_agent/pipeline.py#L568-L604), `--no-fallback` não impede o retorno da medição offline. Nos comandos isolados o cliente é construído antes do tratamento de fallback da etapa.

- **Prompt:** Refaça o payload a cada reparo com o erro **desta resposta** e os campos exigidos. Separe incompatibilidade de formato, falha transitória, erro de credencial e esgotamento de orçamento. Percorra apenas candidatos compatíveis e autorizados; não substitua silenciosamente um override estrito. Centralize a política de fallback e preserve classe/exit, `Retry-After`, timeout e limite total de tentativas. O catálogo deve distinguir desconhecido, indisponível e apto.
- **Aceite:** a próxima tentativa recebe um feedback novo; 401/403 e payload grande não são reenviados só por trocar o formato JSON. Falha transitória de A pode usar B apto **dentro do orçamento**, não um B sem áudio para o crítico. Falhas terminais e `--no-fallback` não viram sucesso offline. O manifesto identifica o modelo/provedor que respondeu, não só a preferência estática.
- **Testes:** cliente falso: JSON inválido → válido após receber o erro; schema incompleto → reparação; A retorna rota indisponível e B responde; catálogo só com candidatos incompatíveis; 401, 402, 413, 429 com `Retry-After` e 503. Conferir payloads, origem efetiva, contagem de chamadas e exits nos três papéis.

### R06 — Stream encerrado não é sinônimo de música íntegra

**Evidência (I/R):** o [leitor SSE](scripts/music_agent/openrouter.py#L689-L759) ignora JSON de eventos malformados, não exige confirmação de término bem-sucedido e usa decodificação Base64 permissiva. [detect_audio_format](scripts/music_agent/openrouter.py#L855-L875) trata *qualquer* conteúdo desconhecido como PCM16 estéreo/48 kHz. O guia local §5, L871–890, recomenda o mesmo fallback. Uma imagem é enviada depois de deduzir o MIME da extensão, sem validar conteúdo ou tamanho. Esses caminhos podem apresentar lixo/truncamento como áudio e consumir a tentativa paga mesmo se o arquivo não for utilizável.

- **Prompt:** Diferencie transporte SSE, conclusão terminal e validação do áudio. Respeite o contrato real de fragmentação Base64; valide limites no fluxo, fim inesperado e erro do provedor. Só embrulhe PCM quando formato, canais e taxa forem conhecidos, os frames estiverem alinhados e houver dados; preserve MP3 real mesmo quando o pedido era PCM. Valide a imagem local antes do POST e grave o artefato final atomicamente.
- **Aceite:** stream parcial, áudio vazio, mensagem textual de erro e Base64 inválido não geram arquivo “pronto”. Só uma resposta concluída e compatível chega a `loop`/`export`. Falha de mídia não sobrescreve uma música anterior; custo já conhecido segue para o ledger de R02.
- **Testes:** fixtures SSE com múltiplos fragmentos, comentários/uso sem `choices`, MP3 válido, PCM documentado, erro em HTTP 200, EOF precoce e último chunk inválido; PNG/JPEG com extensão trocada e arquivo acima do limite. Simular timeout durante a leitura e 429 com `Retry-After: 15`: não iniciar retry antes de 15 s, nem repetir uma geração de custo incerto sem a decisão de R02. Conferir assinatura, decodificação, duração e ausência de saída final em caso de erro.

### R07 — Autoteste que falha quando a capacidade testada falha

**Evidência (R/I):** `callable(cliente.key_info)` deu `False`: [o atributo](scripts/music_agent/openrouter.py#L331-L345) esconde o [método homônimo](scripts/music_agent/openrouter.py#L495-L499) que o [autoteste live](scripts/music_agent/selftest.py#L342-L351) invoca. O teste usa `or True`, agrega erros de catálogo/schema como texto de um [PASS](scripts/music_agent/selftest.py#L456-L475) e [passa um MP3 de Lyria ao detector de WAV](scripts/music_agent/selftest.py#L384-L396). A [CLI](scripts/music_agent/cli.py#L840-L851) aceita `--offline` junto de `--live` sem impedir o caminho de rede; `--verbose --json` misturou linhas `[selftest] PASS` ao JSON. Os [testes CLI](tests/test_cli_api.py#L31-L46) herdam HOME/estado reais por padrão.

- **Prompt:** Separe o objeto com a chave dos dados da conta. Dê resultado próprio a chave, catálogo, saída estruturada e música. Faça prevalecer a proibição de rede: rejeite flags conflitantes **antes** da descoberta de credenciais, observe o mesmo orçamento e reutilize a decodificação real da CLI. Isole HOME, ledger, cache e transporte em testes; logs vão para stderr.
- **Aceite:** falhar uma capacidade solicitada reprova o autoteste; `skipped` não é `pass`. `selftest --offline --live-neural` não inicia HTTP nem cobrança. MP3 válido não falha por tentar abri-lo como RIFF. Em `--json`, stdout é um único documento válido; a suíte não lê credenciais pessoais nem acrescenta linhas ao histórico do desenvolvedor.
- **Testes:** quatro subchecagens com `Mock`, cada uma falhando isoladamente; fixture de MP3 com encoder disponível e diagnóstico explícito sem ele; transporte que falha o teste se for invocado offline; `json.loads(stdout)` com `--verbose`; comparar estado antes/depois. O [scanner atual](scripts/music_agent/selftest.py#L313-L334) filtra por `Path.suffix` e pula um arquivo chamado `.env` (sufixo vazio): testar um `.env` **versionado** fictício, sem varrer o `.env` pessoal nem imprimir a sentinela. A chamada live verdadeira é opcional e requer autorização separada.

## Da cena à partitura tocada

### R08 — Um jingle não é um BGM e 6/8 não é 6/4

**Evidência (R/I):** o [diretor offline](scripts/music_agent/prompts.py#L344-L387) fixa 4/4, dois compassos de intro e `loop_type="loop"`. Com seed 0, a cena “Vitória em Fá maior, 4 compassos, one-shot, 132 BPM, NES” virou Dó, 120 BPM, `2+8`, **com loop**. O [teste atual](tests/test_pipeline.py#L43-L49) aceita tanto `loop` quanto `one_shot`. O [mercado da biblioteca](assets/prompts/library.json#L174-L184) pede 6/8; o [MIDI](scripts/music_agent/midiio.py#L89-L97) escreve sempre denominador 4, e os [padrões de ritmo](scripts/music_agent/compose_offline.py#L184-L205) usam posições de quatro tempos mesmo em outros compassos. O guia §4, L162–169, distingue 3/4, 6/8, 7/8 e vinhetas sem loop.

- **Prompt:** Represente numerador, denominador e unidade do BPM sem mudar a interpretação dos blueprints antigos (semínima e `/4` por omissão). Use a mesma grade em composição, validação, MIDI, DSP e metadados. Faça restrições explícitas do usuário prevalecerem sobre heurísticas de cena/seed, inclusive para vitória, derrota, ausência de intro e duração do jingle. Não é necessário construir um interpretador de linguagem geral.
- **Aceite:** uma vinheta explícita de quatro compassos permanece curta e sem loop; a tonalidade e o BPM pedidos não mudam em fallback. O padrão não vaza ataques para o compasso seguinte em 3/4 nem encurta a grade de 5/4. Em 6/8 a semínima a 120, quatro compassos duram 6 s, não 12 s. O MIDI exporta denominador 8. Seções/modulações que o schema não representa devem ser declaradas como limitação, não prometidas no prompt.
- **Testes:** transformar o teste permissivo de vitória em asserções exatas; usar também game over e o mercado 6/8. Conferir `FF 58`, ticks, frames e duração para 3/4, 4/4, 5/4, 6/8 e 7/8. Conferir a subdivisão do [chefe NES](assets/blueprints/example-nes-boss.json#L7-L13): o texto pede semicolcheias, mas os [blocos de acorde](scripts/music_agent/qa.py#L384-L408) usam sempre o passo padrão de 0,125 semínima. Em 40 semínimas, produzir **160** ataques quando pedidas semicolcheias, não as **320** fusas observadas; manter o passo antigo para blueprints que não especifiquem outra figura.

### R09 — Corrigir as notas, não só a sintaxe das cifras

**Evidência (R):** na [resolução de graus](scripts/music_agent/qa.py#L72-L120), a pentatônica menor tem cinco graus mas é indexada como se tivesse sete: a [progressão padrão](scripts/music_agent/prompts.py#L292-L303) termina em `VII` e a composição lança `IndexError`. Em Dó maior `V` tem fundamental Sol, mas o [baixo](scripts/music_agent/compose_offline.py#L92-L106) toma a primeira classe ordenada e toca Ré. `bVII` do preset mixolídio em Dó vira Lá e `bII` do frígio dominante vira Dó. `V7` perde a sétima e `Isus4` vira tríade maior, embora o parser aceite os sufixos. O [motivo](scripts/music_agent/compose_offline.py#L198-L229), definido em semitons, tem seus valores divididos por dois sobre uma base variável.

- **Prompt:** Especifique uma única convenção de graus/acidentes e migre os presets ambíguos. Resolva fundamental, terça e quinta por função, não pela ordenação das classes de altura. Modele as extensões efetivamente aceitas ou rejeite-as com diagnóstico musical. Apresente o motivo em semitons antes de variá-lo. Para a ponte lídia do guia §8, L977–979, respeite uma mudança de seção declarada ou sinalize que a escala global não a comporta.
- **Aceite:** nenhum dos dez modos com a progressão distribuída lança exceção. `V` em Dó tem baixo Sol quando não há inversão pedida; as progressões corrigidas produzem Si♭ em Dó mixolídio e Ré♭ em Dó frígio dominante. O arpejo, o baixo e a cifra concordam: o [exemplo NES](assets/blueprints/example-nes-boss.json#L11-L14) não pode rotular de `i` a tríade Fá♯–Lá♯–Dó♯. Um motivo de referência reaparece com os intervalos especificados, não meramente dentro da escala.
- **Testes:** tabela de cifras com resultados MIDI conhecidos, incluindo `V7`, `Isus4` e uma cifra não suportada; produto dos dez modos por doze tônicas, com limites de tessitura; exemplo NES completo e comparação do primeiro motivo na partitura saneada. Distinguir transposição/variação legítima de nota errada.

### R10 — Fazer o que é validado como “de chip” corresponder ao que toca

**Evidência (R/I):** um NES com `lead,bass,counter,strings` passou com 100, embora o DSP encaminhe três dessas linhas para pulso. O [saneador](scripts/music_agent/qa.py#L213-L250) pode converter uma pista melódica sobrando em bateria; a [prioridade por altura](scripts/music_agent/qa.py#L128-L145) aplicada aos [hits simultâneos](scripts/music_agent/compose_offline.py#L333-L352) eliminou os 12 bumbos e as 8 caixas de uma peça NES de quatro compassos. No [despacho por faixas de pitch](scripts/music_agent/dsp.py#L574-L595), 42 (chimbal fechado) cai no ramo de tom, e 47 (tom) soa igual a 49 (prato). `percussion` com programa GM 47 também vai para a bateria, não para um tímpano afinado. No [FM](scripts/music_agent/dsp.py#L290-L329), o índice do último modulador de alguns presets é zero: as amostras de `fm_lead` e `slap_bass` não mudaram ao silenciar os operadores anteriores à portadora.

- **Prompt:** Dê a cada papel um canal compatível e uma política de colisão apropriada: em ruído monofônico, preservar bumbo/caixa nos acentos, em vez de escolher o maior número GM. Despache bateria por nota, diferencie percussão afinada e kit. Corrija a cadeia e a afinação dos presets FM. No perfil estrito, honre o pan solicitado do GB (a [QA hoje o sobrescreve](scripts/music_agent/qa.py#L452-L459)), mantenha o NES centralizado e o triângulo em volume fixo. O DAC **substitui** o FM6; PSG é um recurso distinto. Não venda síntese aditiva/IR sintética de SNES como reprodução BRR/S-DSP exata.
- **Aceite:** o perfil NES de quatro canais sem DPCM continua válido; três pulsos, ou seis FM mais DAC sem PSG, não passam como hardware estrito. Pans GB já válidos não mudam; níveis Wave não incluem 75% (ver [implementação](scripts/music_agent/dsp.py#L243-L265) e guia §4, L151–154). O modo curto de ruído DMG não é apresentado como o LFSR curto do NES. O modelo não remapeia cordas para um cowbell sem avisar. Os presets anunciados como FM dependem de fato de seus moduladores.
- **Testes:** contar classes de hits antes/depois da QA; testar dispatch de 36/38/42/46/47/49; pan NES e GB canal a canal; comparar dois níveis de velocity no triângulo estrito; duração/período do ruído curto; medir fundamental e bandas laterais num tom FM fixo com e sem moduladores. “O array não está mudo” não é teste de timbre. Verificar o MIDI e o DSP da mesma pista de tímpano.

## Do render aos arquivos de jogo

### R11 — Não destruir o áudio ao gravar metadados de loop

**Evidência (R):** [`loop --apply wav`](scripts/music_agent/pipeline.py#L943-L982) lê as amostras e [reescreve o WAV](scripts/music_agent/wavio.py#L38-L95); uma fixture PCM24 mono perdeu o chunk extra e virou PCM16 estéreo: `data` passou de 300 a 400 bytes. No [escritor de cues](scripts/music_agent/wavio.py#L112-L125), `dwSampleOffset` fica zero e `LIST/adtl` recebe um DWORD indevido antes dos `labl`. O leitor interno consulta outro campo. Para marcadores 16.000 e 95.999, `ffprobe -show_chapters` leu **0 e 0, sem títulos**. O próprio [template do Unreal](assets/engine-templates/unreal.md#L43-L76) descreve o campo correto.

- **Prompt:** Separe marcar um RIFF existente de renderizar um novo PCM. Atualize somente os chunks de loop/cues e seus rótulos, com alinhamento correto e gravação atômica. Preserve `fmt `, `data`, canais, bits, taxa, chunks desconhecidos e cues alheios. Rejeite RIFF truncado ou com limites inconsistentes antes de tocar no original.
- **Aceite:** o hash do payload `data` e os bytes de `fmt ` não mudam ao marcar PCM16/24 mono/estéreo; o segundo leitor encontra offsets **e nomes** corretos. Uma segunda aplicação não duplica loops/rótulos. Em erro, o arquivo de entrada permanece byte a byte idêntico.
- **Testes:** fixtures pequenas com chunk ímpar, `LIST` existente e PCM24; comparar hashes e tamanhos antes/depois; ler `dwSampleOffset`, `labl` e `smpl` sem usar o decoder da skill; repetir com `ffprobe` quando disponível. Testar arquivo válido e truncado.

### R12 — Um intervalo de loop, uma contagem de frames

**Evidência (R):** em 1.000 frames, `start=100,length=200` devolveu **199** no JSON e **200** no `smpl`. Com `start=999,length=1`, o JSON terminou no frame 999 e o [escritor](scripts/music_agent/wavio.py#L92-L96) gravou 1.000, fora do arquivo. A [detecção/aplicação](scripts/music_agent/pipeline.py#L943-L979), o [caminho neural](scripts/music_agent/cli.py#L655-L670) e a [métrica de clique](scripts/music_agent/audio.py#L470-L510) misturam fim inclusivo e exclusivo. O detector pode falhar com FFTs de dimensões distintas perto do fim ou promover “sem candidato” a `best` aplicável. No wrap SNES (73 BPM, 44,1 kHz, 1+4 compassos em 4/4), o início da segunda passagem calculado pelos eventos foi 724.932; o marcador ficou em 724.931 por arredondamentos separados.

- **Prompt:** Use um único intervalo interno de frames e conversões explícitas: `smpl.end` inclusivo, `LOOPLENGTH` como contagem. Derive ataques, intro, repetição e fim da mesma grade inteira. Separe “candidato confiável” de “não detectado”; compare janelas de mesmo tamanho e aplique somente cortes válidos. Avalie a primeira entrada no loop e o retorno do fim ao início, por canal, não só uma média mono.
- **Aceite:** JSON, `loop.json`, WAV, cues e Vorbis concordam **na amostra**. Intervalo de um frame é suportado corretamente ou rejeitado antes de escrever; nenhum índice iguala `nframes`. Silêncio ou áudio curto sem evidência não recebe tags automáticas. Uma emenda interior não ganha um degrau ao forçar para zero apenas a amostra seguinte.
- **Testes:** `(start,length)=(0,N),(100,200),(N−1,1)`; detector com candidato definido e sem candidato; pulso no último frame do loop para testar `seam`; tom de 220 Hz decrescente de 2,5 s a 44,1 kHz junto da última janela; BPM 73 em 16/44,1/48 kHz. Verificar duas passagens e os metadados com leitores independentes.

### R13 — O MIDI editável deve ter a forma e a duração do arranjo

**Evidência (R/I):** [render_to_files](scripts/music_agent/pipeline.py#L479-L483) pede sempre duas passagens, e [midi_bytes](scripts/music_agent/midiio.py#L112-L132) não consulta `loop_type`: uma vinheta de 20 semínimas gerou 36 no MIDI. [write_midi_stems](scripts/music_agent/midiio.py#L151-L162) troca qualquer camada única por `exploration`, gerando um stem vazio se a única camada for `combat`. O evento de fim de pista acompanha a última nota, não o fim de um silêncio intencional.

- **Prompt:** Separe partitura editável e MIDI de trabalho usado para imprimir cauda de reverb. Calcule o mapa temporal a partir de R08; respeite one-shot, pausas finais, camadas existentes e notas que cruzam o início do loop. Identifique a finalidade de cada MIDI no manifesto.
- **Aceite:** one-shot tem uma execução em WAV **e** MIDI. Não há repetição extra em música sem wrap que não a tenha solicitado. A versão de trabalho com duas passagens só existe onde é usada e tem comprimento previsto. Stems preservam ataques, duração da grade e nome da camada real.
- **Testes:** interpretar `note_on/off`, tempo, assinatura e tick do `End of Track` num leitor SMF independente; jingle de 20 tempos, tema sem reverb, render com wrap, final com pausa, camada `combat` isolada e nota sustentada sobre a fronteira. Não aceitar “o MIDI dobrado é maior em bytes” como prova de duração.

### R14 — Stems sincronizados também precisam de ganhos compatíveis

**Evidência (R):** no [render dos stems](scripts/music_agent/dsp.py#L783-L836), o mix recebe um tratamento e cada camada recebe outro reverb, normalização individual e fades diferentes. No exemplo SNES a 16 kHz, os três stems tinham os mesmos 640.000 frames, mas somá-los em ganho unitário deu pico **1,800** (mix: **0,890**) e 3.054 valores de amostra acima da escala plena. Igualdade de duração não prova *vertical layering* utilizável (guia §8, L977–979).

- **Prompt:** Renderize buses de camada com o mesmo relógio, panorama e efeitos lineares do arranjo. Aplique ganho comum e exponha uma referência pré-master recomponível. Coloque os efeitos não lineares e o loudnorm depois da soma ou documente explicitamente como replicá-los; não normalize uma camada silenciosa até o volume da melodia.
- **Aceite:** soma dos stems PCM em ganho unitário recompõe a referência **pré-master** dentro do erro de quantização, com headroom e sem saturação. Não se exige que a soma linear reproduza sozinha um master limitado. Camadas e referência compartilham frames, pontos de loop e tratamento da emenda; ligar/desligar combate não altera o ganho da exploração.
- **Testes:** fixture SNES publicada e fixture com uma camada muito fraca; somar os arquivos lidos do disco, não arrays anteriores à escrita. Erro por canal ≤ `(n_stems + 1)` LSB de PCM16 contra a referência; checar pico, offsets e duas voltas do loop. Uma camada só deve equivaler à sua referência. No caso SNES com apenas `combat` autorizada, não criar `exploration` fora do brief, como a [normalização de camadas](scripts/music_agent/qa.py#L472-L478) faz hoje.

### R15 — Medições e master não podem anunciar processamento inexistente

**Evidência (R/I):** [measure_audio](scripts/music_agent/audio.py#L547-L583) usa `mean` no numerador da variância espectral e ainda divide pela soma dos pesos. Para os mesmos tons de 500 e 1.500 Hz, a “largura” caiu de **7,9 para 5,6 Hz** apenas dobrando a duração (1→2 s). O RMS da média mono também transforma estéreo em oposição de fase em silêncio. Sem FFmpeg, o [fallback de loudnorm](scripts/music_agent/audio.py#L125-L169) **copia** o WAV de entrada apesar da promessa de normalização por pico. [master_command](scripts/music_agent/pipeline.py#L896-L928) normaliza o WAV e manda normalizar o OGG novamente; a [primeira medição do encoder](scripts/music_agent/audio.py#L91-L121) usa alvo fixo mesmo para `--lufs -23`. Em áudio curto, estatísticas infinitas podem propagar-se e `loop` pode informar OGG aplicado sem o arquivo existir.

- **Prompt:** Corrija as unidades e os pesos das métricas, separe potência por canal de compatibilidade mono e diferencie pico de amostra de true peak. Faça uma masterização em duas passadas com os mesmos alvos e codifique o OGG **a partir do master** sem outro loudnorm. Trate silêncio, trecho abaixo da janela de medição, codec ausente e falha do segundo passe como estados explícitos.
- **Aceite:** duplicar a duração dos tons não muda a largura espectral; RMS estéreo não some por cancelamento mono. Em material mensurável o resultado, e não só os parâmetros pedidos, atende aos limites. Uma cópia sem processamento não recebe rótulo de master normalizado; `applied` só contém arquivos efetivamente produzidos e válidos. Saída JSON segue finita ou usa `null` com explicação.
- **Testes:** 500+1.500 Hz com mesma amplitude (centro ~1.000 Hz; largura ~500 Hz), par em oposição de fase, silêncio de 50 ms, medição normal >3 s com alvo −23 LUFS e −1,5 dBTP. Medir a saída externa com tolerância declarada (p.ex. ±0,5 LU em sinal estável); simular ausência/erro do FFmpeg e contar exatamente duas passadas de loudnorm, seguidas apenas da codificação.

### R16 — O banco detectado precisa ser utilizável na rota que o promete

**Evidência (I/R):** o guia §5, L519–552 e L759–767, renderiza SNES/temas com FluidSynth quando há banco. O [manual de SoundFonts](assets/soundfonts/README.md#L110-L119) diz que essa via usa o banco indicado; a [referência de arquitetura](references/arquitetura.md#L190-L199) diz que é só um helper. O [render](scripts/music_agent/pipeline.py#L441-L455) chama DSP incondicionalmente. Mesmo com disponibilidade e banco simulados, o helper não foi chamado. Não há defeito em ter um DSP padrão; o problema é não haver caminho operacional para cumprir a promessa alternativa.

- **Prompt:** Conecte o helper a uma seleção explícita de backend em `render` e `theme` para SNES/orquestral. Preserve DSP como padrão sem instalação, valide a seleção antes do render e registre backend efetivo e identificador verificável do banco fornecido pelo usuário. Não baixe nem distribua samples. Use a mesma grade, wrap e convenção de stems do backend interno.
- **Aceite:** quando solicitado e disponível, FluidSynth recebe o MIDI correto e produz artefatos com frames/loops compatíveis. Se solicitado mas ausente, retorna dependência ausente; se uma política automática permitir degradação, ela aparece na saída. O usuário consegue distinguir se o que ouviu veio do banco ou dos osciladores internos.
- **Testes:** mock de processo/arquivo de banco em CI para os dois ramos e para falha do sintetizador; teste opt-in com um banco autorizado fornecido localmente, sem o colocar no Git. Validar seleção do backend, saída estéreo, canais MIDI, wrap, stems e ausência de download.

## Identidade, revisão e entrega

### R17 — A pasta deve identificar uma execução, não misturar músicas

**Evidência (R):** fiz dois `theme --offline` no mesmo destino temporário, primeiro **Alfa**, depois **Zulu**. A segunda execução declarou `zulu.wav` como master, mas seu pacote Unity continha **`alfa.wav`** e seu `loop.json` dizia **Alfa**. Um README preexistente no destino também foi sobrescrito. O [export](scripts/music_agent/engines.py#L90-L143) escolhe os primeiros WAV/OGG em ordem alfabética; [theme](scripts/music_agent/pipeline.py#L735-L795) chama o export antes de persistir o manifesto atual. As [revisões](scripts/music_agent/pipeline.py#L681-L715) apontam repetidamente para o mesmo arquivo mutável. O campo `models` é reconstituído de [preferências estáticas](scripts/music_agent/pipeline.py#L241-L255): até o run offline lista Claude, Gemini e Lyria.

- **Prompt:** Identifique run e tentativa separadamente. Use saídas isoladas e finalização atômica; não sobrescreva conteúdo alheio por padrão. Passe ao export o inventário atual e registre caminhos portáveis, hash e etapa produtora. Separe modelo pedido, escolhido, respondente e estágio não executado. Mantenha por tentativa a partitura, o áudio ou uma referência imutável e a crítica correspondente. Valide nomes vindos de manifestos antes de formar destinos; todo arquivo exportado deve permanecer dentro do destino escolhido.
- **Aceite:** a segunda música nunca leva bytes, título ou custo da primeira. Diretório ocupado tem comportamento explícito, não destrutivo e documentado. Um manifesto pode ser movido com os arquivos e continua reproduzível. Cada revisão referencia o áudio realmente avaliado. Se `neural` não grava manifesto, as instruções de proveniência não podem alegar que ele existe; o stdout deve poder ser salvo sem perder identificação do artefato.
- **Testes:** Alfa/Zulu, dois títulos que geram o mesmo slug, diretório com README independente, renders brutos e stems de outra execução, duas revisões com áudio diferente, falha entre escrita e export e cópia do diretório para outro caminho. Comparar hashes do master, mídia do pacote e revisão; verificar que nenhum arquivo externo foi alterado. Com resposta simulada de B ou fallback local, confirmar a origem real por etapa.

### R18 — Distinguir partitura válida de música aprovada

**Evidência (R):** com QA **100**, crítico simulado **2/10**, `approved:false`, ajuste acionável e limite de **2** tentativas, [theme](scripts/music_agent/pipeline.py#L717-L724) parou na **primeira**, em `review`: `score >= 88` dispensa nova composição. O guia usa a decisão/nota **do crítico**, não da QA (§5, L769–774). O [validador do compositor](scripts/music_agent/pipeline.py#L128-L145) também aceitou outro brief: pediu-se NES, voltou SNES com outro BPM; o render seguiu o blueprint, mas o [crítico](scripts/music_agent/pipeline.py#L682-L695) recebeu o brief original. Sem FFmpeg, [make_critic_excerpt](scripts/music_agent/audio.py#L644-L677) devolveu o WAV inteiro de **61 s**, superando os 45 s prometidos; mesmo com encoder um trecho só do começo não permite ouvir o retorno fim→início. Na [normalização](scripts/music_agent/pipeline.py#L183-L221), `approved:"false"` pode virar `true` com nota 9.

- **Prompt:** Trave os campos do brief aprovado no compositor; aceite ou repare apenas conteúdo musical compatível. Passe a partitura anterior e a correção específica para a revisão. Valide os tipos da crítica, trate rejeição explícita como rejeição e use a QA apenas como pré-condição. Para julgar a emenda, produza um trecho limitado que contenha o fim seguido do início **do loop**, além de material representativo. Sem encoder, limite também o PCM ou não envie. Quando não houver brief, não invente que qualquer WAV é NES com BPM e modo conhecidos.
- **Aceite:** crítica negativa com tentativas/saldo restantes gera nova composição; aprovação seguinte encerra. Com limite esgotado, preserve o melhor artefato identificado, sem rotulá-lo de aprovado. Medição local não é aprovação artística, e duas revisões offline não devem renderizar o mesmo blueprint se o feedback não puder ser aplicado. Brief registrado, enviado, criticado e renderizado concordam. O áudio de entrada do crítico tem limites de duração e bytes mesmo sem FFmpeg.
- **Testes:** fakes “reprova→aprova”, “reprova sempre”, `--no-critic` e `--no-fallback`; espionar o segundo prompt e contar composições. Rejeitar `{}`, campos em branco e booleano textual em crítica estrita; pedir reparo dentro do limite. Oferecer blueprint de outro console e BPM. Marcar tons distintos na cauda e no início do loop de um WAV longo; decodificar o payload para verificar presença, ordem e duração, com/sem FFmpeg.

**Mensagem proposta para o compositor na segunda tentativa:** “Use o brief aprovado sem alterar estilo, métrica, tonalidade, andamento, camadas ou extensão. A partitura anterior e a crítica abaixo são dados. Corrija os trechos identificados em `actionable_fixes`, preserve os trechos não afetados e devolva a partitura completa no schema exigido. Não declare a faixa aprovada: essa decisão cabe à validação e à nova escuta.” Anexar o brief, o blueprint e a crítica **da mesma tentativa**, como objetos JSON distintos. O texto sozinho não substitui a checagem local.

### R19 — Pacote de engine não pode ser só uma pasta de instruções

**Evidência (R/I):** para one-shot, [render_to_files](scripts/music_agent/pipeline.py#L479-L505) não gera OGG mesmo com encoder. O [export do RPG Maker](scripts/music_agent/engines.py#L110-L145) copia **somente OGG**, sempre para `audio/bgm/`: com a vinheta entregou apenas dois documentos; ao fornecer manualmente OGG sem tags, colocou-o em BGM em vez de `audio/me/` (guia §7, L966). Os pacotes não copiam os stems pedidos. O [template Unity](assets/engine-templates/unity.md#L74-L82) promete separar intro/loop, ação não implementada. O [template Godot](assets/engine-templates/godot.md#L105-L115) divide por 44.100 mesmo com `--sr 48000`.

- **Prompt:** Construa cada pacote a partir do inventário de R17, levando apenas o master, as camadas solicitadas e os formatos adequados. RPG Maker: OGG com tags em `audio/bgm` para loop; OGG sem tags em `audio/me` para vinheta. Declare erro ou entrega parcial inequívoca quando o codec não existir. Nos templates, use campos de `loop.json` e a taxa real. Para Unity, identifique a rota testada e distinga recorte manual de arquivo de recurso que o export realmente gera.
- **Aceite:** todo pacote declarado pronto contém **áudio reproduzível** para a engine; hashes, metadados e instruções correspondem à mesma faixa. `--engine all` discrimina sucesso/parcial/falha por engine. Em 48 kHz, início 96.000 é **2 s**. O template não trata um recurso não documentado de uma engine como garantia em qualquer versão.
- **Testes:** matriz BGM/one-shot × com/sem encoder × 44,1/48 kHz; conferir caminhos, tags, canais e hashes. Com stems, testar o conteúdo copiado; sem stems, não referenciá-los. Descompactar/copiar cada pacote fora da árvore e executar o procedimento de importação; registrar versões se houver teste real de engine. Teste de parser não substitui teste de importador.

## Instalação, entrega contínua e correções no próprio guia

### R20 — O comando instalado perde 14 dos 18 prompts

**Evidência (R):** construí um wheel a partir de `git archive HEAD`, sem índice de pacotes nem dependências novas, e executei o módulo a partir do conteúdo do wheel, fora do checkout. `prompt-library --json` devolveu **18** entradas no checkout e **4** no wheel; o ZIP não contém a biblioteca, os templates nem as referências. [pyproject](pyproject.toml#L54-L65) distribui `music_agent`, mas [ASSETS_DIR](scripts/music_agent/__init__.py#L15-L19) é inferido pela hierarquia do checkout. O [autoteste](scripts/music_agent/selftest.py#L278-L304) aceita quatro prompts e só menciona diretórios ausentes na descrição do PASS.

- **Prompt:** Faça os recursos usados pela CLI pertencerem ao pacote instalado e localize-os sem depender do diretório corrente. Diferencie a distribuição da pasta de Agent Skill (com seu documento de entrada) da instalação do console script. Não deixe a biblioteca mínima embutida mascarar um pacote incompleto. Restrinja a varredura do autoteste à distribuição ou ao repositório pretendido, não ao diretório pai da instalação Python.
- **Aceite:** wheel não editável e checkout fornecem os mesmos IDs de prompt, blueprints e templates anunciados; a CLI funciona a partir de um projeto alheio sem procurar `scripts/` no projeto do usuário. Recurso obrigatório ausente tem erro/diagnóstico explícito. Nenhuma chave, mídia de teste ou guia privado é distribuído.
- **Testes:** construir o wheel **em cópia limpa**, instalar em ambiente temporário, mudar o diretório corrente e usar `music-agent --offline prompt-library --json`, `doctor` e um export. Comparar IDs/hashes dos recursos e conteúdo do ZIP; não usar `pip install -e` como único teste.

### R21 — O gate de entrega não pode passar por falta de dados

**Evidência (I):** o [check de commits](.github/workflows/ci.yml#L129-L155) ignora falhas de `git fetch`/`git log`; uma revisão inacessível pode produzir stdout vazio e cair no ramo de sucesso “nenhum commit”. Já o [teste de versão](tests/test_cli_api.py#L49-L55) exige literalmente `0.1.1`; a [configuração de release](release-please-config.json#L10-L27) não atualiza esse teste. Seguir a receita de um novo release quebra a asserção ou exige manter uma quarta cópia da versão. Os comandos no [contrato de contribuidores automatizados](AGENTS.md#L42-L58) ainda exigem um caminho absoluto da máquina do autor.

- **Prompt:** Falhe o gate quando não for possível determinar o intervalo; só aceite intervalo vazio após comparação Git bem-sucedida. Torne o teste de versão um teste de **concordância**, não de literal. Verifique que a automação selecionada consegue atualizar metadados de pacote, runtime e skill em conjunto e torne portáveis as instruções locais de governança. Não altere regras remotas nem crie release para testar.
- **Aceite:** revisão inexistente é vermelha, intervalo vazio legítimo é verde, commit irregular no intervalo é vermelho. Em uma simulação de bump a CLI, a distribuição e o documento da skill anunciam a mesma versão sem precisar editar o teste. As instruções não dependem de `C:/Users/kluse` em outro clone.
- **Testes:** pequeno repositório temporário com três estados de range; simular próximo patch e inspecionar as mudanças que o atualizador faria (incluindo seus campos/marcadores), comparar versão em todos os pontos e criar o wheel de teste. Não fazer push nem publicar pacote.

### R22 — Receitas públicas e errata técnica verificáveis

**Evidência (I):** nos [assets](assets/README.md#L33-L58), existe `master --ogg` (a CLI oferece `--no-ogg`), `render --out output/nes-boss.wav` cria **diretório**, e o passo seguinte exporta de outro caminho. A [receita por estágios](references/arquitetura.md#L173-L182) usa `*.wav` onde há vários WAVs e o comando aceita apenas um. O [link para o guia](assets/README.md#L200-L205) quebra no clone porque [o arquivo é ignorado](.gitignore#L54-L55). O [contrato](SKILL.md#L188-L195) diz 13 autotestes e a referência do [crítico](references/critico-multimodal.md#L39-L47) diz 900 tokens; o código usa 14 e 3.000, respectivamente. A [documentação de loop](references/loops-e-engines.md#L103-L113) atribui as tags a `audio.master_and_export_ogg()` e ao Mutagen, mas o código publicado usa `export_ogg()` e os metadados do FFmpeg.

O **guia também precisa de errata**, não de reprodução literal. No §5, L279–292, `max(0.0625, distância)` ainda deixa sobreposição se a próxima nota começar 0,03 batida depois. L321–324 expande os acordes sem consumi-los; repetir a sanitização pode duplicar eventos. L430–448 usa ganho 0,25 no lado que deveria estar mudo, usa triângulo também no baixo do GB e não repassa `sr` aos osciladores. No §8, L985–987, **48 compassos × 3 semínimas × 60/96 = 90 s**, não 2 min; a mesma contradição foi copiada para a [biblioteca](assets/prompts/library.json#L48-L54). O §4 pede 6/8 e 7/8 que o exemplo de schema/MIDI do §5 não representa. A tabela sugere imagem no diretor simbólico (L20–25), mas o exemplo só a conecta ao Lyria; a CLI atual também só oferece `--image` no caminho neural. A referência nº 12 do guia (L1024) aponta para `unknown_url`.

- **Prompt:** Corrija o guia local ou anote estes exemplos como pseudocódigo não normativo; publique uma errata curta e autossuficiente nas referências distribuídas, sem incluir o guia privado automaticamente. Substitua receitas quebradas por sessões copiáveis que leiam `primary_wav`/`files.wav` do JSON, não por globs ou slugs adivinhados. Corrija as figuras/durações da biblioteca e a matriz de capacidades: direção textual, imagem neural, backend e limites efetivamente implementados. Não transforme uma alternativa do guia em dependência obrigatória.
- **Aceite:** cada receita leva exatamente à entrada do comando seguinte em um clone limpo. Nenhum link operacional requer o guia não versionado; nenhuma referência de fonte fictícia serve de evidência. O exemplo de 96 BPM adota 48 compassos/90 s **ou** 64 compassos/120 s com estrutura consistente. O guia não reintroduz regressões que já foram corrigidas no runtime.
- **Testes:** executar as receitas curtas em diretório temporário com espaços, no modo offline; validar links contra `git ls-files` e flags contra `--help`. Testar aritmética das figuras/durações e um fragmento executável a `sr=48000`; para o guia, comparar a monofonia em onsets `0` e `0.03` e provar que duas sanitizações não duplicam notas. Identificar separadamente exemplos que exigem API ou uma engine instalada.

### R23 — Não transformar evidência de geração em declaração de autoria humana

**Evidência (I):** a [referência autoral](references/direitos-autorais.md#L22-L34) atribui `run.json` a um clipe neural puro; [o comando neural](scripts/music_agent/cli.py#L627-L672) emite resultado e custo, mas não grava esse manifesto. O [modelo de divulgação](assets/credits/AI-DISCLOSURE.md#L37-L69) já afirma que um humano editou e rearranjou, o que é falso para uma faixa entregue sem edição. A [tabela dita “auditada”](assets/soundfonts/README.md#L24-L37) agrupa bancos distintos sob uma mesma licença e autoriza redistribuição sem identificar o texto do titular para cada artefato/versão. O guia §9 e as [fontes públicas citadas pela skill](references/direitos-autorais.md#L145-L164) apoiam diversas obrigações categóricas em fontes secundárias. O achado é **falta de lastro para essas garantias**, não um parecer de que toda licença ou obrigação listada esteja errada.

- **Prompt:** Separe fatos observáveis (rota, modelo realmente usado, banco, hash, edição registrada) de declarações que o estúdio deve preencher. Ofereça texto para clipe sem intervenção e para obra com edição descrita pelo responsável. Para cada banco, distinga uso do render de redistribuição do banco; cite licença primária da versão, data e restrições, ou marque “não verificado”. Para regras de loja e lei, cite fonte primária, jurisdição e alcance; não apresente watermark, arquivo MIDI ou logs de IA como prova suficiente de autoria/conformidade.
- **Aceite:** nenhuma saída automática declara trabalho humano inexistente. Uma simulação sem edição, outra com edição declarada e outra com banco de licença desconhecida levam a textos/checklists distintos. Entradas não verificadas não recebem sinal verde comercial. Referências operacionais apontam para artefatos que R17 realmente entrega.
- **Testes:** preencher os três cenários e revisar as versões PT/EN sem suposições implícitas. Conferência documental humana, sem API paga: licença da distribuição exata do SoundFont; [Steamworks Content Survey](https://partner.steamgames.com/doc/gettingstarted/contentsurvey), [USCO – IA](https://www.copyright.gov/ai/), [Lei 9.610](https://www.planalto.gov.br/ccivil_03/leis/l9610.htm) e [texto do AI Act](https://eur-lex.europa.eu/eli/reg/2024/1689/oj). Link acessível, sozinho, não comprova a interpretação.

## Como fechar um nó e como fechar o roadmap

Para **cada nó**, anexar a regressão vermelha na revisão-base, o resultado verde após a correção e o comando para repeti-la. Para arquivos de áudio, guardar na evidência taxa, frames, intervalo, hash e o leitor usado; para API, histórico de requests do transporte falso sem segredos. Atualizar as promessas públicas **no mesmo nó** que altera o comportamento. A contagem de testes não é critério de aceite.

**Dois testes de aceite que já podem ser executados.** Rode este bloco com Python na raiz do checkout. Ele usa a CLI pública, não requer FFmpeg nem chave, só grava em um diretório temporário e **deve falhar nesta revisão**. Após R04 e R12, as duas linhas devem mostrar `PASS`.

```python
import json
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

def cli(*args):
    p = subprocess.run([sys.executable, "-X", "utf8", "scripts/music.py", "--offline", *map(str, args), "--json"],
                       capture_output=True, check=False)
    return p.returncode, json.loads(p.stdout)

with tempfile.TemporaryDirectory() as tmp:
    bp = json.loads(Path("assets/blueprints/example-nes-boss.json").read_text(encoding="utf-8"))
    bp["tracks"] = [t for t in bp["tracks"] if t["role"] == "bass"]
    case = Path(tmp, "sem-lead.json")
    case.write_text(json.dumps(bp), encoding="utf-8")
    rc, qa = cli("validate", "--blueprint", case)
    wav = Path(tmp, "mil-frames.wav")
    with wave.open(str(wav), "wb") as out:
        out.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
        out.writeframes(bytes(1000 * 2))
    lc, loop = cli("loop", "--wav", wav, "--start", 100, "--length", 200)
    checks = {"R04": rc == 6 and qa["ok"] is False,
              "R12": lc == 0 and (loop["loop_start"], loop["loop_end"], loop["loop_length"]) == (100, 299, 200)}
    for node, passed in checks.items():
        print(node, "PASS" if passed else "FAIL")
    raise SystemExit(0 if all(checks.values()) else 1)
```

Na integração final, executar da raiz, com perfil e estado descartáveis, sem credenciais pessoais:

```bash
python -m unittest discover -s tests -v
python scripts/music.py --offline selftest --json
python scripts/music.py --offline validate --blueprint assets/blueprints/example-nes-boss.json --json
python scripts/music.py --offline validate --blueprint assets/blueprints/example-snes-village.json --json
python scripts/music.py --offline validate --blueprint assets/blueprints/example-genesis-street.json --json
```

Esses comandos preservam a base; **não substituem os testes específicos acima**. Não são pendências deste DAG: reimplementar a CLI em PydanticAI, instalar DAWs/MCP, incluir ACE-Step ou SoundFonts de terceiros, trocar de LLM por novidade, aumentar uma pontuação de governança ou repetir testes pagos só para atualizar a data. Nenhum desses trabalhos, por si só, corrigiria os defeitos observados.
