# Errata do documento de pesquisa (`guide.md`)

O `guide.md` é um documento de pesquisa local, **não distribuído no Git** (está
no `.gitignore`). Ele não é a especificação executável: em caso de divergência,
valem o contrato `schemas.py`, os testes e o `--help` da CLI. Esta errata
registra os pontos em que o documento não deve ser copiado literalmente.

## §5 — `apply_voice_budget` / monofonia

O pseudocódigo usa `max(0.0625, distância)` para encurtar uma nota. Se a nota
seguinte começa 0,03 semínima depois, o `max` ainda deixa sobreposição. A
implementação correta usa uma duração mínima como critério de descarte/
truncamento, não como piso que recria a sobreposição.

## §5 — expansão de arpejos

O pseudocódigo expande `chords_for_arp` sem consumir/limpar a lista; repetir o
saneamento duplicaria eventos. A implementação consome os blocos (idempotente) e
aceita `arp_step_beats` por pista (0.25 = semicolcheias).

## §4/§8 — pan e triângulo do Game Boy

O pseudocódigo do renderer deixa ganho 0,25 no lado que deveria estar mudo e usa
triângulo também no baixo do DMG. A implementação usa pan rígido nos níveis
corretos e canal Wave com 4 níveis de volume (0, 25%, 50%, 100%); o 2A03 é mono
(pan 0) e o triângulo não tem controle de volume.

## §8 — duração do tema de 96 BPM

O exemplo descreve “2 minutos” com 8+16+16+8 = 48 compassos em 3/4 a 96 BPM.
48 × 3 × 60/96 = **90 s**, não 120 s. Para dois minutos são necessários 64
compassos. A biblioteca foi corrigida para 90 s/48 compassos e explica a
aritmética.

## §8 — ponte modal de Ré dórico para Ré lídio

O contrato tem uma tônica e um modo **globais**; não há mapa de seções
modulantes. O exemplo não deve prometer uma ponte lídia simbólica. A variação
fica dentro do modo, ou é declarada como limitação/uso da via neural.

## §4/§5 — 6/8 e 7/8

`beats_per_bar = 6` com denominador implícito 4 vira 6/4, não 6/8. O contrato
atual tem `beat_unit`; MIDI, aritmética de duração e compositor usam
`beats_per_bar × 4 / beat_unit` semínimas por compasso.

## §4 — “5 canais” do NES

O 2A03 tem dois pulsos, triângulo, ruído e DPCM (5 canais físicos). O perfil
desta skill é deliberadamente **4 canais** (pulso 1, pulso 2, triângulo,
ruído) e não implementa DPCM. Isso é uma escolha documentada, não uma negação
do hardware.

## §5 — esquema Pydantic x dataclasses

O documento usa Pydantic; a implementação usa dataclasses + validação manual
para manter NumPy como única dependência. A equivalência que importa é o
contrato JSON (campos, limites, mensagens), não o framework.

## §6 — MCP/DAW

As receitas de MCP (FamiStudio, REAPER, Ableton, Sonic Pi) são integrações
externas opcionais, não uma dependência da skill. A skill não instala DAW nem
plugins em projetos de terceiros.

## §7 — OGG/Mutagen

O documento cita `mutagen` e `master_and_export_ogg`. A implementação usa
`audio.export_ogg` (FFmpeg + metadados Vorbis) e lê os comentários sem mutagen.
O `LOOPLENGTH` é uma contagem, não um índice final.

## Como usar o guia

Use-o para contexto musical/pesquisa; para executar, siga `SKILL.md`,
`references/arquitetura.md`, `references/loops-e-engines.md` e o `--help` da
CLI. Se encontrar outra divergência, abra uma issue com o trecho e o
comportamento real.
