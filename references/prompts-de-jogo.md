# Biblioteca de prompts e direção musical

Prompts vagos produzem trilhas genéricas. A qualidade de uma faixa gerada por agente depende de três coisas:
o Diretor receber contexto suficiente para decidir **estrutura** (modo, BPM, compasso, camadas), o Compositor
receber **regras de hardware explícitas** e o Crítico receber a **intenção** para comparar com o resultado.

Todos os prompts vivem em `scripts/music_agent/prompts.py`: `DIRECTOR_INSTRUCTIONS`,
`composer_instructions(style)`, `CRITIC_PROMPT`/`critic_prompt()`, `repair_prompt()` e
`load_prompt_library()`. A biblioteca é um recurso **empacotado** em
`scripts/music_agent/data/prompts/library.json` (18 entradas); não há fallback embutido de 4 entradas —
um pacote sem a biblioteca falha de forma explícita.

## Camadas de prompt

| Camada | Função | Onde está | Estabilidade |
| :---- | :---- | :---- | :---- |
| **Sistema do Diretor** | converter cena → `MusicalBrief` | `DIRECTOR_INSTRUCTIONS` | fixa (prefixo cacheável) |
| **Sistema do Compositor** | converter brief → `CompositionBlueprint` | `composer_instructions(style)` | fixa por estilo |
| **Prompt do Crítico** | rubric de escuta + contexto do brief + medições | `critic_prompt(style, brief, measured)` | semiestável |
| **Reparação** | devolver erros de validação e fixes ao Compositor | `repair_prompt(issues, critique)` | dinâmica |
| **Biblioteca** | prompts prontos por cena/arquétipo | `scripts/music_agent/data/prompts/library.json` | empacotado |
| **Comando de entrada** | descrição livre do usuário | `theme "<descrição>"` | livre |

O Diretor **não** escreve notas; ele decide estilo, modo, BPM, compasso, intro/loop, tônica, progressão e
motivo. O Compositor **não** decide a estética; ele preenche a grade respeitando o hardware. Essa separação é
o que a evidência de ComposerX/CoComposer recomenda.

## Regras de decisão do Diretor

O prompt do Diretor (`DIRECTOR_INSTRUCTIONS`) codifica nove decisões objetivas:

| # | Dimensão | Regra |
| :-: | :---- | :---- |
| 1 | **Estilo** | exatamente um de `nes_8bit`, `gb_8bit`, `genesis_16bit`, `snes_16bit`, `orchestral_theme`; se a cena cita console, respeite; senão, escolha pelo arquétipo |
| 2 | **Modo** | Lídio = celestial/mágico; Jônio = vila/menu/heroico; Mixolídio = aventura/estrada; Dórico = floresta/masmorra; Eólio = batalha/ruínas/drama; Frígio dominante = deserto/chefe; Lócrio = horror; Menor harmônica = derrota; Pentatônica menor = riffs diretos |
| 3 | **BPM** | batalha 132–156, chefe 140–172, vila/menu 100–124, overworld 120–138, masmorra 95–122, horror 60–85, tema orquestral 80–110; limite global 60–200 |
| 4 | **Estrutura** | `loop_type='loop'`, `intro_bars=2`, `loop_bars=8` (8-bit/GB) ou 16 (16-bit/temas); vitória/game over/item → `one_shot` com `loop_bars` 2–8; respeite `beats_per_bar/beat_unit` e barras explícitas |
| 5 | **Camadas** | `snes_16bit`, `genesis_16bit` e `orchestral_theme` preenchem `adaptive_layers` com `exploration`, `tension`, `combat`; 8-bit deixa vazio |
| 6 | **Progressão** | cifras romanas relativas ao modo (`i, VI, III, VII` em menor; `I, V, vi, IV` em maior), acidentes `b/#` quando a cor pedir |
| 7 | **Leitmotiv** | 3 a 6 intervalos em semitons relativos à tônica (ex.: `[0, 4, 7, 12]`), cantável |
| 8 | **Autoral** | nunca citar compositores vivos, franquias ou jogos específicos |
| 9 | **Notas de arranjo** | 2–4 frases objetivas sobre instrumentação, textura rítmica e intenção emocional |

Consequência prática: uma descrição de duas linhas já é suficiente para o Diretor — ele não precisa que o
usuário saiba teoria musical. O usuário descreve a **cena**; o Diretor traduz para parâmetros.

## Regras do Compositor por estilo

O prompt do Compositor é montado por estilo (`composer_instructions(style)`) e repete o perfil de hardware
como regra dura. Resumo do que é injetado:

| Estilo | Pistas | Regras-chave injetadas no prompt |
| :---- | :-: | :---- |
| `nes_8bit` | 4 | lead duty 0.25; arpejo duty 0.125 com `chords_for_arp`; baixo 36–52 (triângulo soa oitava abaixo); drums 36/38/42; tudo monofônico; sem reverb; baixo em colcheias e bateria seca |
| `gb_8bit` | 4 | igual ao NES, mas baixo no canal Wave e pan **rígido** −1/0/+1; melodia à esquerda, arpejo à direita, baixo ao centro; sem reverb; densidade moderada |
| `genesis_16bit` | 7 | 6 FM monofônicos + DAC de bateria; baixo slap (36), lead FM (81), counter brass (62), arp bells (14), pad (89); síncopes de slap, metais brilhantes, bateria seca; pan suave (−0,5 a 0,5) |
| `snes_16bit` | 8 | máximo de 8 vozes simultâneas no total; GM enxuto: harpa 46, flauta 73, cordas 48, coro 52, trompa 60, baixo 32–38, tímpano 47; camadas de 8 compassos; sem extremos agudos |
| `orchestral_theme` | 12 | até 16 vozes; contraponto real (melodia, contramelodia, baixo, pad); camadas de 8–16 compassos; progressões funcionais e cadências; motivo de 4–8 notas |

Além disso, o núcleo comum exige: preencher **todos** os compassos sem lacunas; `start_beat`/`duration_beats`
em batidas; velocity 1–127 (padrão 90–110); apenas notas da escala do brief; terminar a frase do loop de modo
que a emenda funcione.

## Os quatro modelos do guia

### 1. Chefe final 8-bit (NES 2A03 — via simbólica)

```text
"Tema de batalha contra o Guardião de Ferro no topo de uma torre em tempestade. Estilo NES 8-bit estrito
(Ricoh 2A03), 156 BPM, compasso 4/4, modo Fá# Frígio Dominante. Intro dramática de 2 compassos com golpe de
bateria e escala descendente, seguida por loop de 16 compassos de alta adrenalina. Pulse 1 (duty 25%) em
melodia heroica e cortante com síncopes; Pulse 2 (duty 12,5%) em arpejos rápidos de semicolcheias simulando
acordes menores e diminutos; Triangle em baixo contínuo de colcheias pulsantes; Noise em caixa seca nos
tempos 2 e 4 e viradas a cada 4 compassos."
```

Por que funciona: fixa console, BPM, compasso, modo, estrutura (intro/loop), papel de cada canal e duty.

### 2. Vila e exploração 16-bit com camadas adaptativas (SNES SPC700 — simbólica)

```text
"Tema de uma vila costeira pacífica que guarda ruínas antigas no subsolo. Estilo SNES 16-bit (SPC700),
108 BPM, 4/4, Ré Dórico com passagens lídias na ponte. Divida explicitamente em três camadas sincronizadas
de 8 compassos para crossfade na engine: camada 'exploration' com harpa dedilhada e baixo quente; camada
'tension' adicionando cordas em pizzicato e contramelodia de flauta; camada 'combat' adicionando tímpanos e
trompas no contratempo. Polifonia máxima total de 8 vozes."
```

Por que funciona: define as três camadas nomeadas (mesmos nomes do código), o tamanho sincronizado e o teto de
vozes.

### 3. Fase cyberpunk 16-bit FM (Mega Drive YM2612 — simbólica ou Lyria 3)

```text
"16-bit Sega Genesis YM2612 FM synthesis action stage theme at 136 BPM in E Minor. Aggressive FM slap bass
playing funky syncopated 16th-note grooves, punchy brassy FM synth leads, shimmering bell arpeggios, crisp
lo-fi 8-bit DAC drum kit with gated snare feel. High energy, nocturnal neon street vibe like early 90s
beat-em-ups. Instrumental only, no vocals, tight rhythmic structure suitable for looping."
```

Por que funciona: é um prompt **neural** (inglês, descritivo), mas também serve de referência para o
simbólico — lista os timbres FM que o motor já tem como presets.

### 4. Tema principal a partir de concept art (Lyria 3 Pro via OpenRouter)

```text
"Compose a 2-minute instrumental main theme inspired by the attached game concept art. 96 BPM, 3/4
waltz-like feel in C Lydian transitioning to A Minor. Structure: [Intro - 8 bars] solo music box and soft
atmospheric pad; [Section A - 16 bars] intimate cello and acoustic guitar carrying a memorable 4-note
leitmotif; [Section B - 16 bars] full warm chamber strings, French horn countermelody, and subtle timpani
swell; [Bridge - 8 bars] quiet harp reflection returning cleanly to the opening energy. No vocals, studio
acoustic clarity."
```

Por que funciona: usa a imagem como âncora, estrutura por seções e compassos, transição tonal explícita e
motivo cantável de 4 notas. Enviado com `--image` (data URI), conforme [lyria-neural.md](lyria-neural.md).

## Arquétipos de cena → modo, BPM, textura e camadas

Tabela canônica (`schemas.MODE_ARCHETYPES`, exposta por `style-guide` e usada pelo Diretor/`plan --offline`):

| Arquétipo de cena | Modo | BPM | Assinatura e textura | Vertical layering |
| :---- | :---- | :-: | :---- | :---- |
| Mundo celestial / magia / voo | **Lídio** | 90–115 | 4/4 ou 3/4; arpejos cintilantes, harpa/sino, melodia flutuante | exploration: pad + arpejo; tension: melodia; combat: percussão leve |
| Vila inicial / menu heroico | **Jônio/Maior** | 100–124 | 4/4 ou 6/8; baixo saltitante, contraponto leve, motivo memorável | exploration: violão/harpa + baixo; tension: flauta/pulse (dia) ou caixa de música (noite) |
| Overworld / estrada / aventura | **Mixolídio** | 120–138 | 4/4; ritmo propulsivo, fanfarra de metais/pulse, energia otimista | exploration: tema a pé; combat: + percussão marcial e dobra de metais |
| Floresta antiga / masmorra / cyberpunk | **Dórico** | 95–122 | 4/4; melancólico e resoluto, *ostinato* no baixo, acorde IV maior | exploration: ostinato + pad; tension: + melodia; combat: + bateria FM/eletrônica |
| Batalha épica / ruínas / drama | **Eólio/Menor** | 132–156 | 4/4; i–VI–VII–i, semicolcheias no baixo, contramelodia | exploration: base + baixo; tension: + cordas/arpejo; combat: + lead e bateria cheia |
| Deserto / catacumba / chefe sinistro | **Frígio** ou **Frígio dominante** | 140–172 | 4/4 ou 7/8; tensão imediata do intervalo b2, cromatismo agressivo | fase 1: ritmo base; fase 2: dobra de oitava + arpejo + bateria dobrada |
| Horror cósmico / abismo | **Lócrio** | 60–85 | livre ou 5/4; trítonos, notas longas, ruído atmosférico | exploration: drone grave; tension: dissonâncias agudas conforme o inimigo se aproxima |
| Vitória / game over / item | Maior (vitória) / Menor harmônica (derrota) | 120–145 | curto, 2 a 4 compassos, *one-shot* sem loop | arquivo avulso sem tags de loop |

## Progressões e leitmotiv por modo

O `offline_brief()` e o Diretor usam progressões padrão por modo:

| Modo | Progressão padrão | Leitmotiv sugerido (semitons) |
| :---- | :---- | :---- |
| `major` | I – V – vi – IV | `[0, 4, 7, 12]` |
| `minor` | i – VI – III – VII | `[0, 3, 7, 10]` |
| `dorian` | i – IV – VII – i | `[0, 3, 7, 9]` |
| `phrygian` | i – bII – i – bVII | `[0, 1, 5, 7]` |
| `lydian` | I – II – vi – IV | `[0, 6, 7, 12]` |
| `mixolydian` | I – bVII – IV – I | `[0, 4, 7, 10]` |
| `harmonic_minor` | i – V – i – iv | `[0, 3, 7, 11]` |
| `phrygian_dominant` | i – bII – bVII – i | `[0, 1, 7, 8]` |
| `locrian` | i – bV – bII – i | `[0, 1, 6, 7]` |
| `pentatonic_minor` | i – iv – i – VII | `[0, 3, 5, 10]` |

O motivo deve ter **3 a 6 intervalos** e ser cantável. Três padrões de desenvolvimento que funcionam em jogos:

1. **Transposição** — repetir o motivo subindo um grau da escala (bar 1 → bar 5).
2. **Inversão** — espelhar os intervalos na ponte, mantendo o ritmo.
3. **Fragmentação** — usar só as 2 primeiras notas no combate (urgência) e o motivo completo na exploração.

## Heurísticas offline (sem API)

Com `--offline` (ou sem chave), `prompts.offline_brief()` gera um brief determinístico por palavras-chave:

| Sinal na descrição | Estilo detectado | Sinal na descrição | Modo detectado |
| :---- | :---- | :---- | :---- |
| “game boy”, “portátil”, “dmg” | `gb_8bit` | “celestial”, “mágico”, “voo” | `lydian` |
| “mega drive”, “genesis”, “ym2612”, “fm” | `genesis_16bit` | “horror”, “abismo”, “cósmico” | `locrian` |
| “snes”, “super nintendo”, “spc700” | `snes_16bit` | “deserto”, “catacumba”, “chefe” | `phrygian_dominant` |
| “orquestral”, “sinfônico”, “cinematográfico” | `orchestral_theme` | “vila”, “menu”, “heroico” | `major` |
| “8-bit”, “nes”, “famicom”, “chiptune” | `nes_8bit` | “aventura”, “estrada”, “overworld” | `mixolydian` |
| — | (fallback `nes_8bit`) | “masmorra”, “mistério”, “floresta” | `dorian` |
| — | — | “batalha”, “épico”, “combate” | `minor` |
| — | — | “derrota”, “game over” | `harmonic_minor` |

O BPM offline vem de `mood_bpm(mode, seed)` dentro da faixa típica do modo; tônica e título são derivados da
descrição de forma estável (mesma descrição + `--seed` → mesmo resultado). Isso torna `--offline` útil para
testes de regressão e para trabalhar sem chave.

## Boas práticas de prompt

1. **Diga o console e a era**: “NES 8-bit estrito (Ricoh 2A03)” vale mais que “retro”.
2. **Fixe BPM, compasso e modo**: são as três decisões que mais mudam o resultado.
3. **Estruture em compassos**: “intro de 2, loop de 16” evita que o modelo invente seções.
4. **Nomeie os canais/papéis**: “Pulse 1 lead, Pulse 2 arpejo, Triangle baixo, Noise caixa”.
5. **Descreva a emoção como consequência da textura**: “melancólico mas maravilhoso” precisa de “cordas
   suaves, harpa, melodia flutuante” para virar som.
6. **Peça o que o hardware faz**: arpejos, baixo pulsante, bateria seca, síncopes — não “acordes ricos”.
7. **Defina o uso na engine**: loop, one-shot, camadas de combate, crossfade de 8 compassos.
8. **Prompt neural em inglês**, com estrutura por seções e “instrumental only, no vocals”.
9. **Uma intenção por faixa**: não misture tema de chefe com vila na mesma descrição.
10. **Reaproveite o leitmotiv**: a mesma `leitmotif_intervals` em faixas diferentes cria identidade de trilha.

## Anti-padrões

| Anti-padrão | Por que falha | Correção |
| :---- | :---- | :---- |
| “Faça uma música épica de jogo” | sem estilo/BPM/modo, o Diretor escolhe no escuro | cite console, emoção, cena e intensidade |
| “Como Zelda/Mario/Mega Man” | imita obra protegida; risco autoral | descreva a textura que você quer (“aventura heroica com fanfarra”) |
| “Acordes de 6 notas no NES” | impossível no chip | peça arpejos e `chords_for_arp` |
| “Reverb longo no 8-bit” | não existia no hardware | use eco de pulse e ambiência por arranjo |
| “Preencha com o que achar melhor” | gera lacunas e notas fora da escala | exija todos os compassos e a escala do brief |
| Duas intenções conflitantes (“calmo e frenético”) | o modelo escolhe uma e ignora a outra | separe em camadas exploration/combat |
| Prompt neural com nomes de artistas vivos | similaridade e violação autoral | descreva instrumentação e energia |
| “Loop de 4 compassos de chefe” | curto demais, cansa | 8–16 compassos para loop principal |

## Leitmotiv: a assinatura da trilha

O `leitmotif_intervals` é a espinha dorsal da identidade musical do jogo. Diretrizes:

- **3 a 6 intervalos**, começando em 0 (a tônica), com amplitudes entre −12 e +12 semitons.
- Prefira graus da escala (0, 2, 4, 5, 7, 9, 11) — cromatismos só quando o modo pedir.
- O motivo deve caber em um compasso em tempo moderado: cantarolar sem pensar.
- Use o mesmo motivo em faixas diferentes com **instrumentação e ritmo diferentes** (vila = harpa; chefe =
  lead distorcido; game over = caixa de música lenta).
- O Crítico recebe o motivo no prompt — ele avalia se o áudio realmente o apresenta.

## CLI: biblioteca e guia de estilo

```bash
python scripts/music.py style-guide
python scripts/music.py style-guide --json
python scripts/music.py prompt-library
python scripts/music.py prompt-library --json
python scripts/music.py plan "vila costeira com ruínas antigas, 16-bit" --style snes_16bit --offline
```

- `style-guide` imprime, por estilo, chip, pistas/vozes máximas, monofonia, pan, reverb, papéis e modo de
  camadas (`--style` filtra um estilo).
- `prompt-library` imprime as entradas empacotadas em `music_agent/data/prompts/library.json`
  (18 prompts; `--id` seleciona um).
- `plan` com `--offline` usa `offline_brief()`; online, usa o Diretor do OpenRouter.

Formato de cada entrada da biblioteca (lida por `load_prompt_library()`):

```json
{
  "id": "nes-boss-final",
  "title": "Chefe final 8-bit (NES 2A03)",
  "style": "nes_8bit",
  "scene": "Batalha contra o Guardião de Ferro no topo de uma torre em tempestade",
  "mode": "phrygian_dominant",
  "bpm": 156,
  "beats_per_bar": 4,
  "beat_unit": 4,
  "intro_bars": 2,
  "loop_bars": 16,
  "loop_type": "loop",
  "tags": ["boss", "8bit", "urgente"],
  "symbolic_prompt": "Tema de batalha NES 8-bit estrito, 156 BPM, 4/4, Fá# Frígio dominante...",
  "neural_prompt": "Strict NES 2A03 chiptune boss battle theme at 156 BPM, 4/4, F# Phrygian dominant...",
  "notes": "justificativa musical"
}
```

Se o recurso empacotado não existir ou estiver inválido, `prompt-library`/`doctor` falham com
diagnóstico explícito (exit 3). O wheel correto inclui `music_agent/data/`.

## Fontes

- EVERY Scale EXPLAINED (using Nintendo Music) — <https://www.youtube.com/watch?v=iym8mA_gawo>
- How to Make AI Game Music for Any Level: Prompts and Looping —
  <https://www.musegen.ai/blog/ai-game-level-music>
- Application and evaluation of affective adaptive generative music —
  <https://summit.sfu.ca/_flysystem/fedora/2022-11/etd21917.pdf>
- OpenRouter — Lyria 3 Pro (prompt de música) — <https://openrouter.ai/google/lyria-3-pro-preview>
- What Is Google Lyria 3 Pro? — <https://www.mindstudio.ai/blog/what-is-google-lyria-3-pro-ai-music-generator>
