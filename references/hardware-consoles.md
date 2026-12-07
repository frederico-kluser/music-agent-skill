# Hardware dos consoles e regras de arranjo

A identidade emocional de uma trilha de videogame nasce das limitações de silício do chip de áudio. Música
"estilo 8-bit" gerada sem restrições soa artificial porque o modelo aplica hábitos de pop moderno — acordes
de seis notas, *filter sweeps* suaves, reverbs longos — que jamais existiram nos consoles da época. Este
documento traduz cada chip em parâmetros que o **Compositor** (LLM) e os **validadores** (`qa.py`) usam.

A fonte única no código é `scripts/music_agent/schemas.py` (`STYLE_PROFILE`, `DEFAULT_GM`,
`DEFAULT_GM_GENESIS`, `DRUM_MAP`, `NOTE_RANGES`). Mapa de presets e timbres em
[dsp-internals.md](dsp-internals.md); matemática dos geradores em [sintese-e-dsp.md](sintese-e-dsp.md).

## Perfis de hardware no código

| Estilo | Chip | Pistas máx. | Vozes máx. | Monofônico | Pan rígido | Reverb | Lowpass pós | BPM |
| :---- | :---- | :-: | :-: | :-: | :-: | :-: | :-: | :---- |
| `nes_8bit` | Ricoh 2A03 APU | 4 | 4 | sim | não | não | 14 kHz | 60–190 |
| `gb_8bit` | Sharp LR35902 APU | 4 | 4 | sim | sim | não | 12 kHz | 60–185 |
| `genesis_16bit` | Yamaha YM2612 (6 FM) + PSG SN76489 | 7 | 7 | sim | não | não | 16 kHz | 80–200 |
| `snes_16bit` | Sony SPC700 + S-DSP (8 vozes) | 8 | 8 | não | não | sim | 11 kHz | 70–175 |
| `orchestral_theme` | amostras/SoundFont ou DSP | 12 | 16 | não | não | sim | 18 kHz | 50–190 |

`max_voices` é o teto de **notas simultâneas** em qualquer instante; `max_tracks` é o teto de pistas. Nos
chips 8-bit os dois coincidem porque cada canal toca uma nota de cada vez. O `bpm_range` é a faixa em que o
estilo soa autêntico — o schema aceita 60–200 para todos, mas `qa.py` avisa quando o arranjo foge do perfil.

## NES / Famicom — Ricoh 2A03

Cinco canais monofônicos, sem filtros, sem reverb e sem acordes reais num único canal:

| Canal | Onda | Controle | Papel típico na skill |
| :---- | :---- | :---- | :---- |
| **Pulse 1** | pulso (quadrada com duty) | duty 12,5% / 25% / 50% / 75%; 16 níveis de volume; sweep de frequência | Melodia principal (`lead`), duty 0.25 |
| **Pulse 2** | pulso | idem; frequentemente usado como eco/segunda voz | Arpejos de acorde (`harmony_arp`), duty 0.125; eco atrasado |
| **Triangle** | triangular quantizado | **32 degraus de 4 bits**; volume fixo (só liga/desliga, sem fade-out) | Baixo (`bass`); soa uma oitava abaixo do valor escrito no registrador |
| **Noise** | LFSR | 16 frequências fixas; modo branco (LFSR 15 bits, 32.767 passos) ou periódico metálico (93 passos) | Percussão (`drums`): caixa, chimbal, viradas |
| **DPCM** | 1 bit | amostras delta curtas; canal opcional | Percussão lo-fi — **não modelado** pelo motor padrão da skill |

Detalhes que mudam o arranjo:

- Como não existem acordes num canal, tríades e tétrades viram **arpejos rápidos** (semínima/colcheia
  subdividida até 1/32 de batida). O validador `qa.expand_chiptune_arpeggio()` faz a expansão a partir de
  `chords_for_arp` com passo padrão de 0,125 batida (1/32 de compasso 4/4).
- O **eco de 8 bits** é simulado repetindo a melodia no Pulse 2 atrasada em uma colcheia e com volume
  reduzido — nunca com um delay de áudio real.
- Quando o **bumbo grave** entra, o baixo (Triangle) deve ser interrompido brevemente para o bumbo "existir".
- O volume do triângulo é fixo: não peça *diminuendo* no baixo; expresse dinâmica por densidade rítmica.
- O motor da skill modela 4 canais (pulse1, pulse2, triangle, noise). DPCM é uma extensão futura: use
  `drums` no noise.

Faixas de registro usadas pelo validador (`qa._role_range`): `bass` 36–60, `lead` 45–96, `harmony_arp`
43–96. Fora disso o blueprint recebe aviso `out_of_range`.

## Game Boy (DMG-01) — Sharp LR35902

Quatro canais, com duas diferenças decisivas em relação ao NES: o triângulo é substituído por uma **tabela de
onda programável** e a saída tem **panning estéreo rígido** por canal.

| Canal | Onda | Particularidade | Papel na skill |
| :---- | :---- | :---- | :---- |
| **Pulse 1** | pulso com *sweep* automático | varredura de frequência por hardware | `lead`, duty 0.25 |
| **Pulse 2** | pulso | sem sweep | `harmony_arp`, duty 0.125; arpejos e eco |
| **Wave RAM** | amostra de 32 amostras × 4 bits | volumes apenas mudo / 100% / 50% / 25% | `bass` (mais nasal e zumbido que o triângulo do NES) |
| **Noise** | LFSR de 15 bits ou 7 bits metálico | 15 bits = branco; 7 bits = "zumbido" metálico | `drums` |

O panning rígido (esquerda, centro, direita) é o recurso de amplitude mais barato e mais característico do
Game Boy. No validador, `profile["hard_pan"] = True` força cada pista a um valor discreto:

```python
# qa.sanitize_composition(): pan rígido do Game Boy, na ordem das pistas válidas
pans = (-1.0, 1.0, 0.0, -1.0)
track.pan = pans[min(len(valid_tracks), len(pans) - 1)]
```

Ou seja: lead à esquerda, arpejo à direita, baixo ao centro e bateria à esquerda. Pan intermediário (ex.:
`-0.4`) gera aviso `soft_pan_on_gb`, porque no hardware não existe.

## Sega Genesis / Mega Drive — YM2612 + SN76489

O salto de geração é a **síntese FM**: seis canais de quatro operadores combinados em oito algoritmos, mais
um PSG herdado (ondas quadradas e ruído) e a possibilidade de o canal 6 virar **DAC PCM de 8 bits**.

| Recurso | Especificação | Uso musical |
| :---- | :---- | :---- |
| 6 canais FM | 4 operadores por canal; 8 algoritmos de roteamento | leads, baixos, pads, metais, sinos |
| Algoritmos | definem quais operadores modulam e quais são carreadores; feedback e múltiplos afinam o timbre | timbres metálicos e "brass" vêm de algoritmos com modulação |
| Canal 6 | alterna FM ↔ DAC PCM 8 bits | bumbo e caixa amostrados |
| PSG SN76489 | 3 ondas quadradas + 1 ruído | apoio de baixo, arpejos e percussão seca |
| Saída | estéreo, sem reverb de hardware | o "eco" da era vinha de delay externo; não invente reverb longo |

Estética que o Compositor deve perseguir no Genesis: linhas sincopadas de *slap bass* metálico, acordes de
metais FM brilhantes, sinos cristalinos e bateria seca com ataque agressivo. Programas GM padrão usados pelo
motor (`DEFAULT_GM_GENESIS`):

| Papel | Programa GM | Timbre |
| :---- | :-: | :---- |
| `bass` | 36 | Slap Bass 1 |
| `lead` | 81 | Lead 2 (sawtooth) — mapeado para lead FM |
| `harmony_arp` | 14 | Tubular Bells |
| `pad` | 89 | Pad 3 (polysynth) |
| `counter` | 62 | Synth Brass 1 |
| `drums` | — | canal 10 GM → DAC/ruído |

O perfil `genesis_16bit` aceita até 7 pistas (6 FM + DAC), é monofônico por pista e usa `channel_map =
("fm1", ..., "fm6", "dac")`.

## Super Nintendo — SPC700 + S-DSP

Aqui a síntese dá lugar à reprodução de amostras: oito vozes de samples de 16 bits comprimidos em **BRR**
dentro de **64 KB de RAM**, a 32 kHz, com pontos de loop múltiplos de 16 amostras. Todo áudio atravessa
obrigatoriamente um **filtro de interpolação Gaussiana** (arredonda os agudos) e pode receber o **eco FIR de
8 taps** embutido (até 0,24 s de atraso).

| Recurso | Efeito no arranjo |
| :---- | :---- |
| 8 vozes | até 8 notas simultâneas no total; acordes cheios consomem o orçamento rápido |
| BRR / 64 KB | timbres curtos e reutilizados; samples longos roubam memória e vozes |
| 32 kHz | agudos limitados; nada de hats brilhantes de 20 kHz |
| Gaussiana | som "aveludado" — o lowpass de 11 kHz na pós-produção reforça isso |
| Eco FIR 8 taps | reverb obrigatório no estilo; no render MIDI use o *reverb-tail wrap-around* |

Para reproduzir esse caráter em MIDI + FluidSynth, restrinja o arranjo a no máximo oito vozes simultâneas
com timbres enxutos do GeneralUser GS (cordas, harpa, flauta, coro, trompa, baixo elétrico), habilite reverb
e aplique um passa-baixas suave em torno de 11 kHz na pós-produção. Programas GM padrão (`DEFAULT_GM`):

| Papel | Programa | Timbre | Papel | Programa | Timbre |
| :---- | :-: | :---- | :---- | :-: | :---- |
| `lead` | 73 | Flute | `counter` | 60 | French Horn |
| `harmony_arp` | 46 | Harp | `strings` | 48 | String Ensemble 1 |
| `bass` | 33 | Electric Bass (finger) | `pad` | 52 | Choir Aahs |
| `drums` | — | canal 10 GM | `percussion` | 47 | Timpani |

O perfil `snes_16bit` é o único 8/16-bit com `reverb = True`, `monophonic = False` e camadas adaptativas
(`exploration` / `tension` / `combat`).

## Regras de arranjo para o agente

Resumo operacional que deve entrar no prompt do Compositor e ser verificado pelo validador:

| Regra | NES | GB | Genesis | SNES |
| :---- | :-- | :-- | :------- | :--- |
| Máximo de pistas | 4 | 4 | 7 | 8 |
| Um papel por canal (sem repetir) | **sim** (`duplicate_channel` = erro) | **sim** | sim | não |
| Notas sobrepostas na mesma pista | **erro** | **erro** | **erro** | aviso |
| Acordes reais | proibidos → arpejo | proibidos → arpejo | permitidos via FM | permitidos |
| Duty permitido | 0.125 / 0.25 / 0.5 | idem | não se aplica | não se aplica |
| Pan | centro (ignorado) | −1 / 0 / 1 | estéreo suave | estéreo suave |
| Reverb de hardware | não | não | não | **sim** (eco FIR) |
| Faixa de `bass` | 36–60 | 36–60 | 28–58 | 28–60 |

A sequência de correções de `qa.sanitize_composition()` é: (1) expandir arpejos, (2) cortar pistas e
reatribuir papéis, (3) normalizar notas (escala, registro, monofonia, pan), (4) aplicar orçamento de vozes,
(5) coerir camadas. Depois disso, `qa.validate_composition()` produz uma lista de `Issue` com severidade
`error`/`warn`/`info` e códigos estáveis — os mais comuns por console estão na tabela acima. O relatório de
`validate` também calcula `score` (100 − 15×erros − 3×avisos, mínimo 0) e conceito A–F.

### Exemplo de bloco de regras enviado ao Compositor

```text
REGRAS OBRIGATÓRIAS DE HARDWARE:
- Para nes_8bit: máximo 4 pistas (lead duty=0.25, harmony_arp usando chords_for_arp com duty=0.125,
  bass no registro 36-52, drums com 36=kick, 38=snare, 42=hat). Todas as pistas melódicas monofônicas.
- Para gb_8bit: igual ao NES, mas atribua pan rígido (-1.0, 0.0 ou 1.0) entre pistas.
- Para snes_16bit / orchestral_theme: até 6 pistas GM coerentes divididas nas layers
  'exploration', 'tension' e 'combat' para vertical layering.
- Para genesis_16bit: priorize slap bass (gm_program=36), synth brass (62), lead FM (81) e bateria seca.
- Preencha TODOS os compassos de 0 até (intro_bars + loop_bars) * beats_per_bar sem lacunas vazias.
```

## Comparativo rápido

| Característica | NES 2A03 | Game Boy DMG | Genesis YM2612 | SNES S-DSP |
| :---- | :---- | :---- | :---- | :---- |
| Tipo de síntese | pulso + triângulo + LFSR | pulso + wavetable + LFSR | FM 4-op + PSG | amostras BRR |
| Canais | 5 (4 modelados) | 4 | 6 FM + PSG + DAC | 8 vozes |
| Polifonia por canal | 1 nota | 1 nota | 1 nota (FM) | 1 nota/voz |
| Volume | 16 níveis (pulso) | 4 níveis (wave) | envelope FM | envelope por voz |
| Estéreo | não (mono) | pan rígido L/C/R | estéreo | estéreo + eco |
| Filtro/efeito | nenhum | nenhum | nenhum | Gaussiana + FIR |
| Timbre-assinatura | arpejo, eco de pulse | nasal, pan rígido | metal, brass, sino | aveludado, eco longo |

## Nota de completude

O guia descreve os cinco canais do 2A03, os quatro do DMG, os seis FM do YM2612 com DAC no canal 6 e as oito
vozes BRR do SNES. Detalhes de registradores (varredura do pulse do Game Boy, roteamento interno dos oito
algoritmos FM, formato de bloco BRR, taxa de atualização do LFSR) não estão no guia; as explicações acima
sobre esses pontos foram complementadas com conhecimento técnico consolidado de emulação de chips e não
alteram os contratos do código.

## Fontes

- NES Sound Chip: The 2A03's 5 Channels — <https://ripples-music.com/blog/game-console-sound-chips>
- 2A03 (soundchip) — Battle of the Bits Lyceum — <https://battleofthebits.com/lyceum/View/2a03%20(soundchip)>
- NESdev Wiki — APU — <https://www.nesdev.org/wiki/APU>
- Furnace — documentação do sistema NES — <https://tildearrow.org/furnace/doc/v0.6.6/7-systems/nes.html>
- Game Boy Sound Chip: 4 Channels Explained —
  <https://museum.enjoygamejapan.online/en/sounds/game-boy/>
- gbdev/pandocs — Audio Registers Reference —
  <https://deepwiki.com/gbdev/pandocs/5.1-audio-registers-reference>
- Game Boy Sound Operation (gist) — <https://gist.github.com/drhelius/3652407>
- Yamaha YM2612 — <https://en.wikipedia.org/wiki/Yamaha_YM2612>
- SEGA FM DRIVE TECH MANUAL — <https://www.alyjameslab.com/ajlab_pdf/FMDRIVE_USER_MANUAL_1.2.pdf>
- Nintendo S-SMP — Video Game Music Preservation Foundation —
  <https://www.vgmpf.com/Wiki/index.php?title=Nintendo_S-SMP>
- Methods of SNES Songmaking — <https://samplemance.rs/snesguide/methods/>
- KoniSynth — docs/engines/snes.md —
  <https://github.com/k0n1m4k1/KoniSynth/blob/main/docs/engines/snes.md>
