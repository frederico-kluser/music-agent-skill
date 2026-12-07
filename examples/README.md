# Examples

Exemplos mínimos de uso da `music-agent-skill`.

## `generate_theme.py` — via programática (biblioteca)

```bash
python examples/generate_theme.py            # offline: sem chave, sem rede, US$ 0
python examples/generate_theme.py --online   # OpenRouter: director + compositor + crítico
```

O script constrói um `RunOptions` e chama `pipeline.theme(...)`, exatamente como a CLI faz.
É a forma recomendada de integrar a skill em outro agente/script Python.

## Via CLI (o caminho normal)

```bash
# faixa completa offline, com stems e export para Godot
python scripts/music.py --offline theme "chefe final 8-bit urgente" --stems --engine godot

# via neural (Lyria 3), com concept art
python scripts/music.py neural --prompt "harp-led main theme, 96 BPM, C Lydian" --image concept.png

# auditar um blueprint e corrigir automaticamente
python scripts/music.py validate --blueprint scripts/music_agent/data/blueprints/example-nes-boss.json --fix --out /tmp/corrigido.json

# renderizar um blueprint de exemplo
python scripts/music.py render --blueprint scripts/music_agent/data/blueprints/example-snes-village.json --out /tmp/vila --stems
```

## Usar um blueprint como ponto de partida

Os três blueprints em [`../scripts/music_agent/data/blueprints/`](../scripts/music_agent/data/blueprints/) são válidos e passam no
`validate` com nota 97–100. Copie um, ajuste as notas e renderize — é a forma mais rápida de
compor manualmente com a garantia dos validadores.
