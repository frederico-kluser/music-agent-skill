# Changelog

Todas as mudanças notáveis de **music-agent-skill** são documentadas aqui.

O formato segue o [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/) e o projeto adere ao
[Versionamento Semântico](https://semver.org/lang/pt-BR/).

- Versões são tagueadas como `v<MAJOR>.<MINOR>.<PATCH>` a partir de `main`.
- As entradas são derivadas de [Commits Convencionais](https://www.conventionalcommits.org/pt-br/)
  no momento do release.
- Comparações: <https://github.com/frederico-kluser/music-agent-skill/compare/>

## [0.1.2](https://github.com/frederico-kluser/music-agent-skill/compare/v0.1.1...v0.1.2) (2026-12-07)


### Features

* implement roadmap hardening and portable delivery ([#8](https://github.com/frederico-kluser/music-agent-skill/issues/8)) ([287c82c](https://github.com/frederico-kluser/music-agent-skill/commit/287c82c379c3d932560e32841cff0d69c296b9ce))

## [0.1.1] - 2026-12-07

### Bug Fixes
- **ci:** pin dependencies by hash and add CodeQL analysis (#5) ([a766412](https://github.com/frederico-kluser/music-agent-skill/commit/a766412))

## [0.1.0] - 2026-12-07

Primeira versão pública da skill: pipeline completo de trilha sonora de games com OpenRouter
+ DSP local, crítico multimodal, Lyria 3 e export para engines.

### Added

- **Pipeline multi-agente**: `plan` (Director → MusicalBrief), `compose` (Compositor →
  CompositionBlueprint), `validate`, `render`, `critique`, revisão automática e `theme` de ponta a
  ponta, com orçamento (`--budget-usd`) e ledger de custos (`cost`).
- **Cinco motores DSP determinísticos** em NumPy: NES 2A03 (pulsos 12,5/25/50%, triângulo 4-bit,
  ruído LFSR 15-bit/93-step), Game Boy (wave RAM 4-bit, pan rígido), Sega Genesis YM2612 (FM 4-op,
  6 algoritmos, bateria DAC), SNES (amostras, 8 vozes, eco/reverb) e orquestral (cordas, metais,
  harpa, coro, tímpanos).
- **Validadores determinísticos**: escala modal (10 modos), monofonia de chip, expansão de arpejos
  de 32 avos, limites de canais/vozes por console, mapeamento de bateria GM, clipping de loop,
  suavização de emenda e relatório com nota 0–100 (`validate --fix`).
- **Geração neural Google Lyria 3** (`lyria-3-pro-preview` e `lyria-3-clip-preview`) via
  `/chat/completions` com SSE, acúmulo base64, deteção de formato por magic bytes, retries e
  sugestão de loop; suporte a concept art via `--image`.
- **Crítico multimodal**: trecho MP3 comprimido enviado ao Gemini com `input_audio` e
  `json_schema` estrito; normalização de sinónimos de chaves devolvidos pelo modelo; fallback
  para crítico por medição (offline) quando a API falha.
- **Loops prontos para engines**: chunk RIFF `smpl` + `cue ` no WAV, `LOOPSTART`/`LOOPLENGTH` em
  OGG Vorbis (verificados por parser próprio), deteção automática de loop por envelope de ataques,
  autocorrelação, similaridade espectral e zero crossing; *reverb-tail wrap-around* nos estilos com
  reverb.
- **Export por engine**: Godot 4, Unity, RPG Maker MV/MZ e Unreal Engine 5, com `README-IMPORT.md`
  e `loop.json` (amostras e segundos).
- **Masterização**: loudnorm em duas passadas (−16 LUFS / −1,5 dBTP) com fallback por pico;
  medição de pico/RMS/crest/clipping/centro espectral/correlação estéreo/seam click.
- **Modo 100% offline**: compositor determinístico (motivo, graus, acordes, baixo, bateria,
  camadas por arquétipo) e crítico por medição; mesmo seed = mesmo WAV.
- **Descoberta segura da chave** do sistema (env → `.env` → `~/.config/openrouter.env` →
  `~/.secrets`), validação, mascaramento e varrimento anti-segredo no autoteste.
- **CLI completa** com `--json`, exit codes documentados e erros `Erro: … — Solução: …`:
  `doctor`, `models`, `style-guide`, `prompt-library`, `plan`, `compose`, `validate`, `render`,
  `critique`, `neural`, `loop`, `master`, `export`, `theme`, `selftest`, `cost`, `version`.
- **Conteúdo**: `SKILL.md` (contrato para agentes), 13 documentos em `references/`, 18 prompts em
  `assets/prompts/library.json`, 3 blueprints de exemplo, 4 templates de engine, política de
  divulgação de IA (`assets/credits/AI-DISCLOSURE.md`).
- **Qualidade**: 94 testes (`tests/`), autoteste de 14 checks determinísticos, CI em matriz de 3
  sistemas operativos e Python 3.10/3.12/3.13.
- **Governança open-source**: licença MIT, README com badges, CONTRIBUTING, SECURITY, CODEOWNERS,
  templates de issue/PR, rulesets versionados (PR obrigatório, squash-only, tags imutáveis),
  OpenSSF Scorecard e hooks locais de commit/branch.

### Fixed (antes da primeira publicação)

- `plan` em modo texto falhava com `AttributeError` (`leitmotiv_intervals` → `leitmotif_intervals`).
- `render --json --engine` ignorava o export silenciosamente; agora exporta antes de imprimir o JSON.
- Orçamento: a verificação passou a ocorrer **antes** de cada chamada paga e o `BudgetError` nunca é
  convertido em fallback silencioso; `theme` termina com `status: budget_exceeded` sem gastar além do teto.
- `cost` somava zero (lia o custo no nível errado do ledgers); agora soma `usage.cost_usd`.
- `loop --start/--length` valida os limites do arquivo e `LOOPLENGTH` passou a contar `end - start + 1`
  (amostra final inclusiva), alinhando WAV `smpl` e tags OGG.
- JSON de entrada inválido passa a sair como exit 6 (dados), não 2 (uso).
- `selftest` ganhou o varrimento anti-segredo documentado (14 checks).

### Verified

- Catálogo live do OpenRouter (428 modelos) com os slugs do guia presentes.
- `theme` online completo: 3 chamadas, US$ 0,1546, 94,7 s, validação 100 e crítica 9/10 aprovada.
- Lyria 3 Clip: MP3 de 746 KB gerado em 8,7 s (o provedor devolve MP3 mesmo solicitando `pcm16`).
- Crítico multimodal: ~US$ 0,003–0,006 por audição com trecho MP3 de até 45 s.
