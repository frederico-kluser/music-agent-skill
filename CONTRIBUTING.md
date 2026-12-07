# Contributing to music-agent-skill

Obrigado pelo interesse em contribuir! Este documento explica o fluxo, as convenções e a barra de
qualidade de qualquer mudança em `frederico-kluser/music-agent-skill`.

Este projeto é regido por um [Código de Conduta](CODE_OF_CONDUCT.md). Ao participar, aceita cumpri-lo.

## Começar

1. **Fork** do repositório e clone o seu fork:

   ```bash
   git clone https://github.com/<seu-usuario>/music-agent-skill.git
   cd music-agent-skill
   git remote add upstream https://github.com/frederico-kluser/music-agent-skill.git
   ```

2. **Ambiente** — Python 3.10+ e NumPy (único requisito obrigatório; o resto é opcional):

   ```bash
   python -m venv .venv
   # Windows: .\.venv\Scripts\Activate.ps1
   # Linux/macOS: source .venv/bin/activate
   pip install -e ".[dev]"
   ```

   Opcionais úteis: `ffmpeg` (loudnorm/OGG), `fluidsynth` + SoundFont (render General MIDI).
   Não commite SoundFonts, áudio gerado, `output/` nem chaves.

3. **Baseline verde** antes de mudar nada:

   ```bash
   python -m unittest discover -s tests -v
   python scripts/music.py selftest
   python scripts/music.py --offline theme "teste" --out /tmp/tema
   ```

## Submeter uma mudança

- **Nunca faça push direto para `main`** — os rulesets bloqueiam; tudo entra por PR.
- Branch `<tipo>/<slug>` com tipos fechados: `feat`, `fix`, `docs`, `style`, `refactor`, `perf`,
  `test`, `build`, `ci`, `chore`, `revert`, `hotfix`, `release`. Ex.: `feat/snes-reverb-wrap`.
- **Commits Convencionais** (`tipo(escopo)!: descrição`, imperativo, ≤ 72 chars) e um PR por tema.
- Sincronize com `git fetch origin && git merge origin/main` — **rebase é proibido**.
- O merge é **squash** (`gh pr merge --squash --delete-branch`).

## Barra de qualidade

| Área | Exigência |
| --- | --- |
| Testes | `python -m unittest discover -s tests` verde; novos comportamentos precisam de teste |
| Autoteste | `python scripts/music.py selftest` com 14/14 PASS |
| Determinismo | modo offline não pode depender de rede/hora; mesmo seed = mesmo WAV |
| Contratos | mudanças de schema atualizam `schemas.py`, os JSON Schemas e `references/` |
| Segurança | nenhuma chave em código/log/JSON; `selftest` inclui varrimento anti-segredo |
| Docs | mudanças de CLI atualizam `README.md`, `SKILL.md` e `references/troubleshooting.md` |
| Acessibilidade | saída humana legível e `--json` estável para agentes |

## Onde contribuir

- **Motores DSP**: novos presets/instrumentos em `scripts/music_agent/dsp.py` (documente em
  `references/dsp-internals.md`).
- **Validadores**: novas regras de chip/teoria em `qa.py` com teste e mensagem acionável.
- **Loop/engines**: suporte a novas engines em `engines.py` + template em `assets/engine-templates/`.
- **Prompts**: novos temas em `assets/prompts/library.json` (simbólico pt-BR + neural em inglês).
- **Referências**: correções factuais (preços, modelos, APIs) com link para a fonte.

## Reportar bugs

Use o template de issue. Inclua: comando exato, saída (com a chave mascarada), `python scripts/music.py
doctor --json`, versão do Python/OS e se tem FFmpeg/FluidSynth. Para vulnerabilidades, siga
[SECURITY.md](SECURITY.md) (nunca em issue pública).

## Licença

Ao contribuir, concorda que a sua contribuição é licenciada sob a [licença MIT](LICENSE) do projeto.
