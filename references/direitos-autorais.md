# Direitos autorais, divulgação de IA e proveniência

Este texto é orientação operacional, **não parecer jurídico**. Regras de loja e
lei mudam; confirme a fonte primária e a data.

## O que a skill pode provar

O `run.json` registra, por execução:

- modelo/provedor efetivamente usado por etapa (`models.*.effective`);
- se houve compositor offline e por quê;
- arquivos e hashes SHA-256 dos artefatos;
- backend DSP/SoundFont e identidade (hash) do banco fornecido;
- críticas e revisões, com a origem de cada áudio.

O comando `neural` grava um sidecar JSON (`<áudio>.json`) com prompt, modelo,
formato, custo e loop detectado. O que a skill **não** prova é autoria humana:
se você não editou/compôs nada, não declare que editou.

## Divulgação de IA

Use [`assets/credits/AI-DISCLOSURE.md`](../assets/credits/AI-DISCLOSURE.md) como
modelo. Há duas variantes:

- **sem edição humana**: descreva ferramenta/modelo, prompts e data;
- **com edição humana**: descreva exatamente o que foi editado/composto e por
  quem, com evidências do seu fluxo (projeto de DAW, MIDI, commits).

Preencha a pesquisa de conteúdo da loja com a verdade do seu caso; não copie uma
declaração de “editado por humano” se isso não aconteceu.

## Fontes primárias úteis

- Brasil: Lei 9.610/1998 — <https://www.planalto.gov.br/ccivil_03/leis/l9610.htm>
- EU AI Act (Regulamento UE 2024/1689) — <https://eur-lex.europa.eu/eli/reg/2024/1689/oj>
- US Copyright Office, IA — <https://www.copyright.gov/ai/>
- Steamworks Content Survey — <https://partner.steamgames.com/doc/gettingstarted/contentsurvey>

A leitura da fonte não substitui interpretação jurídica para o seu caso. A skill
não emite certificado de conformidade, autoria ou originalidade.

## Prática recomendada

1. Guarde prompts, modelos, datas e o `run.json` de cada faixa.
2. Se editar, salve o projeto de DAW/MIDI e descreva a edição.
3. Para bancos de terceiros, guarde a licença da versão exata e a fonte.
4. Não use samples de ROM/jogos comerciais.
5. Revise a declaração com o responsável legal antes de publicar.
