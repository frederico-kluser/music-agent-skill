# Direitos autorais, licenças comerciais e políticas de loja

Publicar um jogo comercial com trilha criada por agentes de IA exige atenção simultânea a três camadas:
legislação de direitos autorais, regras de divulgação das lojas digitais e contratos com terceiros. Este
documento resume o estado em dezembro de 2026 e — o mais importante para a skill — **que evidências o
pipeline produz** para demonstrar autoria humana.

> Aviso: este é um resumo técnico de referências públicas, não aconselhamento jurídico. Para um lançamento
> comercial, valide com advogado especializado na sua jurisdição.

## Brasil: Lei 9.610/1998, art. 11 e o PL 2.338/2023

- O **art. 11 da Lei de Direitos Autorais (Lei nº 9.610/1998)** restringe a condição de autor à **pessoa
  física criadora** da obra intelectual. O INPI reitera que algoritmos não têm personalidade jurídica
  autoral. O **PL nº 2.338/2023** não alterou essa posição.
- A interpretação corrente dos **arts. 7º e 11** reconhece proteção quando existe **contribuição criativa
  humana efetiva e substancial**: seleção artística, reescrita de melodias, rearranjo harmônico,
  instrumentação, edição musical e decisões de produção.
- O risco de uma trilha puramente gerada por prompt sem edição é duplo: a obra pode não ser protegida (não há
  titularidade exclusiva a invocar) e o autor humano não consegue provar o que criou.

| Situação | Proteção autoral no Brasil (leitura corrente) | O que a skill registra |
| :---- | :---- | :---- |
| Prompt → áudio neural direto, sem edição | frágil / provavelmente sem proteção | `run.json` com modelo, prompt e custo — documenta o processo, não a autoria criativa |
| Prompt → JSON/MIDI → edição humana → render | reconhecida quando a contribuição humana é substancial e documentada | `brief.json`, `blueprint.json`, versões, diffs e stems |
| Composição simbólica com escolhas humanas de arranjo | mais forte: permite demonstrar decisões criativas | todos os artefatos acima + histórico de revisões |

## Estados Unidos: U.S. Copyright Office (USCO)

O USCO adota diretriz convergente: obras geradas **puramente por prompt**, entregues sem intervenção criativa
humana, **não recebem proteção** de copyright e ficam expostas a cópia por terceiros sem exclusividade
jurídica. O entendimento também reconhece proteção quando a obra **incorpora autoria humana significativa** —
seleção, arranjo, modificação e integração criativa do material gerado. Na prática, o registro deve declarar
o que é humano e o que é gerado; material de IA não pode ser reivindicado como exclusivo.

## Steam: política de divulgação (janeiro de 2026)

A Valve aceita jogos com conteúdo assistido por IA desde janeiro de 2024. Em meados de 2026, cerca de **um em
cada três lançamentos** na plataforma já trazia alguma divulgação de IA (análise da Game Growth Advisor). Em
**janeiro de 2026**, o **Steamworks Content Survey** foi reformulado para exigir divulgação apenas do
conteúdo **efetivamente consumido** pelos jogadores — ferramentas de produtividade de código saíram do
escopo.

Para trilhas sonoras, as duas categorias que importam:

| Categoria | Quando se aplica | Obrigação |
| :---- | :---- | :---- |
| **Pre-Generated AI Content** | a música foi produzida com auxílio de IA e faz parte da build final **ou** de materiais de loja (trailers) | **divulgação obrigatória** no questionário — mesmo que um compositor humano tenha editado ou rearranjado depois |
| **Live-Generated AI Content** | o jogo chama a API durante a partida para compor música dinamicamente | declarar o recurso, descrever os **guardrails** contra conteúdo ilegal e faturar os custos de API por métodos suportados pela Steam |

Caso a IA sirva apenas para gerar **placeholders temporários**, removidos integralmente antes do lançamento
(sem arquivos ocultos no pacote), não há obrigação de declarar. Playtests internos e protótipos
não consumidos também não entram. A divulgação deve ser **clara e específica** — descrições vagas geram
interpretação negativa dos jogadores.

Exemplo de texto de divulgação (adaptado do guia):

```text
"Alguns temas de exploração e batalha foram prototipados com agentes de IA simbólicos (MIDI) e
posteriormente editados, instrumentados e masterizados manualmente pela nossa equipe.
O jogo não gera áudio por IA durante a execução."
```

Para conteúdo live-generated, acrescente: quais modelos/provedores são chamados, que filtros/guardrails
existem, o que acontece se a API falhar e como o custo é pago.

## União Europeia: EU AI Act, art. 50

O **Art. 50 do EU AI Act** (em vigor desde **2 de agosto de 2026**) exige transparência legível por máquina
em áudios sintéticos gerados por IA. O requisito está alinhado ao uso de marcas d'água como o **SynthID**
reportado no Lyria 3: áudio neural carrega marca detectável, e a divulgação deve refletir isso. Jogos
distribuídos na UE precisam que a informação seja clara para o jogador e, quando aplicável, detectável por
máquina.

## Vantagem da via simbólica para documentar autoria

A via simbólica (MIDI, FamiStudio, REAPER, JSON de blueprint) traz uma vantagem decisiva: ao abrir os arquivos
gerados pelos agentes, retrabalhar motivos, ajustar expressividade, mixar manualmente e preservar o histórico
de versões, o desenvolvedor **documenta de forma verificável a autoria humana** da trilha. O pipeline já
produz esse rastro:

| Artefato | O que prova | Onde fica |
| :---- | :---- | :---- |
| `brief.json` | decisões de direção (modo, BPM, estrutura, motivo) | `output/<slug>/` |
| `blueprint.json` | a partitura simbólica exata que foi renderizada | `output/<slug>/` |
| `run.json` | modelos usados, estágios, tentativas, custo | `output/<slug>/` |
| `critique.json` | iterações de revisão e correções aplicadas | `output/<slug>/` |
| stems WAV | material separado por camada, editável | `output/<slug>/stems/` |
| histórico Git | quem mudou o quê e quando | repositório do jogo |

Boa prática: versione **os JSONs e os MIDI** junto do projeto (são texto e leves), e guarde o WAV/OGG como
artefato de build. Um `CHANGELOG-AUDIO.md` com “gerado por X, editado por Y em Z” fecha a auditoria.

## Checklist pré-lançamento de conformidade musical

1. **Auditoria em três faixas de autoria** — planilha classificando cada música como (a) 100% gerada por IA
   (ex.: saída direta do Lyria 3), (b) assistida por IA com edição humana substancial (ex.: MIDI do OpenRouter
   retrabalhado no FamiStudio/REAPER) ou (c) 100% composta por humanos.
2. **Verificação da cadeia de licenças** — confirmar que nenhum SoundFont não-comercial (Arachno) ou extraído
   de ROM entrou na renderização e que os termos de uso de cada modelo (OpenRouter/Google, licença MIT do
   ACE-Step) cobrem distribuição comercial. Ver [soundfonts-licencas.md](soundfonts-licencas.md).
3. **Filtro contra imitação** — nunca incluir nomes de compositores vivos ou franquias comerciais nos prompts,
   reduzindo o risco de similaridade melódica e violação autoral. A regra 8 do prompt do Diretor já proíbe.
4. **Divulgação clara e específica na Steam** — descrever o uso de forma transparente e objetiva, cobrindo
   tanto Pre-Generated quanto Live-Generated quando aplicável.
5. **Proteção contratual com freelancers e publishers** — listar em anexo (*schedule*) os ativos com
   assistência de IA e atualizar cláusulas de cessão e indenização de PI para não prometer titularidade
   exclusiva sobre trechos sem proteção autoral plena.

## Cláusulas contratuais recomendadas

Ao contratar compositor freelancer, publicar com publisher ou vender a trilha:

| Cláusula | O que deve dizer |
| :---- | :---- |
| **Anexo de ativos de IA** | lista de faixas/elementos gerados ou assistidos por IA, com modelo, versão, data e grau de edição humana |
| **Cessão de direitos** | cessão do que for protegível; declaração explícita de que trechos sem proteção autoral não são objeto de exclusividade |
| **Declaração de originalidade** | o contratado declara não ter usado material de terceiros sem licença; prompts sem nomes de franquias/artistas |
| **Indenização de PI** | responsabilidade por reclamações de terceiros decorrentes de material gerado por IA |
| **Divulgação** | obrigação de o contratado informar o uso de IA para que o publisher/loja seja corretamente declarado |
| **Aprovação da loja** | responsabilidade de atualizar o Steamworks Content Survey a cada novo conteúdo com IA |
| **Auditoria** | direito de revisar os arquivos-fonte (MIDI/JSON/projeto DAW) para comprovar autoria e edições |

## Matriz de risco por rota de produção

| Rota | Risco autoral | Risco de similaridade | Facilidade de divulgação | Recomendação |
| :---- | :---- | :---- | :---- | :---- |
| DSP/tracker simbólico com edição humana | **baixo** (autoria demonstrável) | baixo (regras de hardware e modo) | fácil (documentar edição) | padrão para faixas principais |
| MIDI + SoundFont com edição humana | baixo | baixo/médio | fácil | bom para 16-bit e temas |
| Lyria 3 + edição/mixagem humana | médio (SynthID, conteúdo pré-gerado) | médio (modelo pode ecoar estilos) | declarar Pre-Generated | prévias, rascunhos, faixas secundárias |
| Lyria 3 puro, sem edição | **alto** (pouca proteção) | médio/alto | declarar | evitar em material principal de loja |
| Live-generated em runtime | médio/alto (guardrails e custos) | médio | declarar Live-Generated | só com guardrails e orçamento |

## Ligação com a CLI

- `theme` grava todos os artefatos de auditoria na pasta da faixa; use `--stems` para ter material editável
  separado.
- `run.json` inclui os slugs de modelo efetivamente usados (não só os pedidos), o que sustenta a declaração de
  modelos na loja.
- `critique.json` guarda as revisões — bom anexo para demonstrar edição humana iterativa.
- A via neural pode ser registrada com `neural --json`, que devolve modelo, custo e formato detectado.
- `export --engine ...` gera o README de importação; para a Steam, o texto de divulgação deve ser escrito à
  parte (não há geração automática de texto jurídico).

## Fontes

- AI-Generated Game Assets: Copyright, Ownership & Platform —
  <https://blog.promise.legal/ai-generated-assets-game-ip-disclosure/>
- Steam AI Disclosure Rules for Game Developers —
  <https://store.algosyntax.com/blog/steam-ai-disclosure-rules/>
- Steam and AI-Generated Content: Disclosure Rules Explained —
  <https://ai-game.dev/blog/steam-ai-generated-content-disclosure>
- AI-Generated Game Content: Copyright, Steam Disclosure & Risk (Game Growth Advisor) —
  <https://gamegrowthadvisor.com/blog/2026-10-06-ai-generated-game-content-copyright-disclosure-risk-2026/>
- IA e direitos autorais: 3 cuidados com a propriedade intelectual (Migalhas) —
  <https://www.migalhas.com.br/depeso/468841/ia-e-direitos-autorais-3-cuidados-com-a-propriedade-intelectual>
- Direitos autorais e inteligência artificial: quem é o autor da obra? (Projuris) —
  <https://www.projuris.com.br/blog/direitos-autorais-inteligencia-artificial/>
- Direito autoral de obra criada com IA (SIJUR) — <https://www.sijur.com.br/direito-autoral-obra-criada-com-ia/>
- Direito autoral e IA: quem é o autor da obra (Lucas Karam) —
  <https://lucaskaram.com.br/direito-autoral-e-ia/>
- U.S. Copyright Office — autoria humana significativa (Rimon Law) —
  <https://www.rimonlaw.com/u-s-copyright-office-will-accept-ai-generated-work-for-registration-when-and-if-it-embodies-meaningful-human-authorship/>
- Google Lyria 3 Pro (SynthID) — <https://aimusicapi.ai/en/blog/google-lyria-3-pro>
