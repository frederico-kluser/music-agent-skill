# Arquitetura

A skill combina raciocínio de LLM com verificações determinísticas locais. O
modelo nunca manda no formato final: o JSON é validado por contrato antes de
virar áudio.

## Fluxo

```
descrição da cena
   ↓  Director (LLM) / parser offline determinístico
MusicalBrief  (schemas.py; validação estrita)
   ↓  Composer (LLM) / compose_offline.py
CompositionBlueprint  (validação + QA + saneamento)
   ↓  dsp.py  (pistas → WAV/OGG/MIDI/stems)  ou FluidSynth (opcional)
áudio + metadados de loop (smpl, LOOPSTART/LOOPLENGTH, cue)
   ↓  crítico multimodal (trecho ≤ 45 s) / crítico por medição
AudioCritique  → revisão (até --max-revisions) → melhor tentativa
   ↓  masterização (loudnorm 2 passadas) + export por engine
run.json  (brief, revisões, custos, modelos efetivos, artefatos, hashes)
```

## Onde cada etapa vive

| Etapa | Módulo | Garantia |
| :--- | :--- | :--- |
| Brief | [`schemas.py`](../scripts/music_agent/schemas.py) | estrito para LLM; reparo explícito só com `validate --fix` |
| Parsing offline | [`prompts.py`](../scripts/music_agent/prompts.py) | respeita BPM, métrica, tonalidade, one-shot e duração explícitos |
| Composição offline | [`compose_offline.py`](../scripts/music_agent/compose_offline.py) | determinística; motivo em semitons; métrica real |
| QA | [`qa.py`](../scripts/music_agent/qa.py) | papéis/canais, escala ∩ tessitura, polifonia, pan, percussão |
| Render | [`dsp.py`](../scripts/music_agent/dsp.py) | frames inteiros; grade de loop única; stems somam a referência |
| MIDI | [`midiio.py`](../scripts/music_agent/midiio.py) | uma passagem editável; assinatura com denominador real |
| Pós-produção | [`audio.py`](../scripts/music_agent/audio.py) | loudnorm, OGG com tags, medições finitas |
| Export | [`engines.py`](../scripts/music_agent/engines.py) | inventário do `run.json`; nunca glob alfabético |
| Orquestração | [`pipeline.py`](../scripts/music_agent/pipeline.py) | identidade de execução; revisões imutáveis; orçamento antes do POST |

## Estrutura de uma execução

```
output/<slug>[-<run_id>]/
├── run.json                 # manifesto (status, custos, modelos efetivos, artefatos)
├── brief.json
├── blueprint.json           # melhor tentativa
├── critique.json
├── <slug>.wav               # master PCM16 com smpl/cue
├── <slug>_raw.wav           # referência pré-master
├── <slug>_reference.wav     # soma dos stems (quando houver stems)
├── <slug>.ogg               # só para loops, com LOOPSTART/LOOPLENGTH
├── <slug>.mid               # editável, uma passagem
├── <slug>_work.mid          # duas passagens, só quando o backend SoundFont usa
├── <slug>_stem_<camada>.wav # stems (se --stems)
├── revisions/rN/            # blueprint, crítica e áudio de cada tentativa
└── export/<engine>/         # README-IMPORT.md, loop.json e áudio
```

Os caminhos de áudio no manifesto são relativos ao diretório do run. O
`run_id` distingue execuções; sem `--force`, uma pasta ocupada não é
sobrescrita (o `theme` cria um diretório novo).

## Custos

- Modelos de texto: USD por 1M de tokens (entrada/saída).
- Lyria: USD por **geração** (faixa/clipe), não por token.
- O teto `--budget-usd/--max-cost` é admitido **antes de cada POST**; um custo
  máximo que não pode ser delimitado bloqueia a chamada.
- Custo sem `usage.cost` é registrado como desconhecido/estimado, nunca zero.
- `cost` lê o ledger global; o `run.json` registra observado, estimado e total
  comprometido.

## Fallback

- Rede/429/5xx/schema: tentativa de outro modelo compatível; se nada funcionar
  e `--no-fallback` não foi passado, compositor/crítico offline assumem e o
  manifesto registra a origem real.
- Autenticação (401/403), payload inválido (413) e orçamento (402) são
  terminais: não viram sucesso offline silencioso.
- `--offline` proíbe rede em qualquer etapa, inclusive autotestes live.

## Limites honestos

- O contrato tem **uma tônica e um modo globais**; não há mapa de seções
  modulantes. Uma ponte modal precisa ser aproximada dentro do modo ou
  registrada como limitação.
- O backend SoundFont é opcional e aproxima o timbre do banco do usuário; o DSP
  interno é a aproximação própria da skill. Nenhum dos dois é emulação
  bit-exata de SPC700/YM2612.
- O crítico ouve um trecho (com a emenda do loop incluída), não a faixa inteira.
