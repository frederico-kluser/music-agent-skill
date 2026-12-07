# MCP e DAWs: agentes dentro do tracker e do estúdio

O **Model Context Protocol (MCP)** permite que um agente de IA opere diretamente software musical — compor
notas num tracker de NES, ajustar instrumentos VST no REAPER ou montar cenas no Ableton Live. Para a
music-agent-skill, MCP é **opcional**: a CLI funciona sozinha (DSP próprio + OpenRouter; FluidSynth é
opcional). O MCP
entra quando o usuário quer entregar o resultado simbólico a um DAW/tracker real para edição fina, ou usar
ferramentas de análise específicas de cada software.

## Servidores MCP relevantes

| Servidor MCP | Software alvo | Caso de uso ideal | Ferramentas e particularidades |
| :---- | :---- | :---- | :---- |
| **btdt/FamiStudio-mcp** | FamiStudio 4.5.x | **NES 8-bit real** (`.fms`, `.wav`, `.nsf`) | Expõe **13 ferramentas** (`compile_song_spec`, `create_fms`, `validate_fms`, `export_audio`, `analyze_audio`, ...), detecta colisões de notas por tick e analisa afinação por autocorrelação. **Atenção:** o FamiStudio nomeia notas uma oitava acima do padrão (“C4” = 523,25 Hz) e o canal Triangle soa uma oitava abaixo do valor escrito |
| **tubone24/midi-mcp-server** | qualquer DAW / MIDI | composição MIDI com teoria embutida | Compila MIDI a partir de JSON e expõe **7 documentos de teoria musical como MCP Resources**: *harmony*, *chord-progressions*, *counterpoint*, *modes-scales*, *orchestration*, *rhythm-patterns*, *voice-leading*; roda em stdio, HTTP ou Cloudflare Workers |
| **bonfire-systems/reaper-mcp** | REAPER 7+ (via `python-reapy`) | **16-bit (C700 VST) e temas orquestrais** | Cerca de **60 ferramentas**: projetos, trilhas, `.RTrackTemplate`, MIDI, parâmetros de FX/VST, mixagem, automação, renderização de stems, masterização e análise de loudness/clipping |
| **ableton-mcp** (`mcp-server-ableton-live@2.0.1`) | Ableton Live 11/12 | produção completa em DAW | Instalado com `uvx mcp-server-ableton-live@2.0.1 install`; manipula Session View e Arrangement View (intro, buildup, drop, outro) e clips MIDI via Remote Script local |
| **abhishekjairath/sonic-pi-mcp** | Sonic Pi v4.x | live coding e prototipagem contínua | Executado via `npx -y sonic-pi-mcp`; envia blocos Ruby/OSC (`queue_segment`, `stop_all`) para o *queue runner* do Sonic Pi fazer crossfades contínuos. Para testar padrões no navegador sem instalação, o **Strudel** (<https://strudel.cc/>) também envia WebMIDI e OSC |

## Papel de cada um no pipeline

| Etapa da skill | FamiStudio-MCP | midi-mcp-server | reaper-mcp | ableton-mcp | sonic-pi-mcp |
| :---- | :-: | :-: | :-: | :-: | :-: |
| Brief/Blueprint (estágio 2) | — | teoria para o Compositor | — | — | rascunho de padrões |
| Render simbólico (estágio 3) | **exporta `.fms`/`.nsf`** | gera MIDI | render VST/stems | clips e cenas | protótipo rápido |
| Crítica (estágio 4) | `analyze_audio` | — | análise de loudness | — | — |
| Pós-produção (estágio 5) | valida `.fms` | — | masterização/stems | mix final | — |

Regra prática: **FamiStudio-MCP** para autenticidade NES; **midi-mcp-server** quando o valor está na teoria e
na geração de MIDI; **reaper-mcp** para 16-bit/orquestral com VSTs; **ableton-mcp** para produção musical em
DAW; **sonic-pi-mcp** para explorar ideias rapidamente.

## Configuração do cliente MCP

Em clientes gráficos (Cursor, Claude Desktop) o servidor é declarado em JSON `mcpServers`:

```json
{
  "mcpServers": {
    "reaper": {
      "command": "reaper-mcp-server",
      "args": []
    },
    "ableton": {
      "command": "uvx",
      "args": ["mcp-server-ableton-live@2.0.1"]
    },
    "midi": {
      "command": "uvx",
      "args": ["midi-mcp-server"]
    }
  }
}
```

Cada servidor roda localmente e conversa com o software alvo — não há credencial de nuvem nessas configurações.

### Ativação por software

1. **REAPER 7+** — abra o REAPER, vá em *Actions > Run ReaScript*, execute um script Python com
   `import reapy; reapy.config.enable_dist_api()` e reinicie o REAPER.
2. **Ableton Live 11/12** — rode `uvx mcp-server-ableton-live@2.0.1 install`, abra o Live e selecione
   **AbletonMCP** no menu *Control Surface* das configurações de MIDI (Input e Output em *None*).
3. **Sonic Pi v4.x** — cole o arquivo `sonic-pi-queue.rb` do repositório em um buffer e clique em *Run*,
   deixando-o ativo.
4. **FamiStudio** — instale o servidor MCP do repositório e mantenha o FamiStudio aberto; o `compile_song_spec`
   valida colisões de canal antes de exportar áudio.

### Com PydanticAI v2

Agentes Python com **PydanticAI v2 (2.79+)** usam a interface unificada `pydantic_ai.mcp.MCPToolset` (baseada
em FastMCP), gerenciada dentro de `async with agent:`. As antigas classes `MCPServerStdio` e `MCPServerSSE` da
v1 foram substituídas — consulte a referência da versão instalada para a assinatura exata de inicialização com
servidores stdio ou HTTP.

```python
# esboço (assinatura depende da versão instalada do pydantic-ai)
from pydantic_ai import Agent
from pydantic_ai.mcp import MCPToolset

reaper = MCPToolset.from_stdio(command="reaper-mcp-server", args=[])
agent = Agent("openrouter:anthropic/claude-sonnet-5.5", toolsets=[reaper])

async def main() -> None:
    async with agent:
        result = await agent.run("Liste as trilhas do projeto atual e ajuste o pan do baixo")
        print(result.output)
```

## Como o MCP se conecta ao fluxo da skill

O ponto de entrega natural é o **blueprint.json** do estágio 2:

1. `plan`/`compose` produzem o blueprint tipado (partitura JSON).
2. Um agente com MCP lê o blueprint e o traduz para a ferramenta do software:
   - **FamiStudio-MCP**: `compile_song_spec` com as notas por canal; valida colisões (`validate_fms`) e
     exporta `.fms`/`.nsf`/WAV.
   - **midi-mcp-server**: converte o blueprint em MIDI (TPQ 480, canais GM), útil para REAPER/Ableton.
   - **reaper-mcp**: insere as trilhas, aplica `.RTrackTemplate`, mixa, renderiza stems e mede loudness.
   - **ableton-mcp**: monta cenas (intro, buildup, drop, outro) para trilha adaptativa.
   - **sonic-pi-mcp**: prototipa o groove em ciclos antes de fixar a partitura.
3. O material volta ao pipeline como WAV/stems para a crítica e a masterização (`loop`, `master`, `export`).

A skill **não chama MCP por si só** — ela não depende de servidores externos nem de softwares pagos. O que ela
facilita é o formato: JSON/MIDI/WAV com metadados de loop, prontos para qualquer um desses fluxos.

## Cuidados práticos

- O software alvo precisa estar **aberto e com a API habilitada** (REAPER: reapy; Ableton: Remote Script;
  Sonic Pi: queue runner ativo; FamiStudio: instância viva).
- Servidores MCP rodam com as permissões do usuário e podem alterar projetos reais: use cópias/controle de
  versão antes de deixar um agente mixar automaticamente.
- Portas e caminhos variam por instalação; se o cliente não listar ferramentas, verifique o log do servidor
  (`--verbose`/stderr) antes de mudar o pipeline.
- Não commite configurações com segredos; aqui não há chaves de nuvem, mas o princípio vale.
- FamiStudio nomeia notas uma oitava acima do padrão e o Triangle soa uma oitava abaixo: valide a afinação
  (`analyze_audio`) antes de comparar com o JSON da skill.
- O MCP não substitui os validadores determinísticos: mesmo com tracker/DAW, rode `validate --blueprint`
  antes de exportar — o DAW não conhece as regras do seu chip por padrão.

## Fontes

- FamiStudio-mcp — CHANGELOG — <https://github.com/btdt/FamiStudio-mcp/blob/main/CHANGELOG.md>
- FamiStudio-mcp — USAGE — <https://github.com/btdt/FamiStudio-mcp/blob/main/docs/USAGE.md>
- midi-mcp-server — <https://github.com/tubone24/midi-mcp-server>
- MIDI MCP Server (LobeHub) — <https://lobehub.com/mcp/tubone24-midi-mcp-server>
- reaper-mcp — <https://github.com/bonfire-systems/reaper-mcp>
- AbletonMCP — <https://mcpservers.org/servers/ahujasid/ableton-mcp> e <https://abletonmcp.com/>
- sonic-pi-mcp — <https://github.com/abhishekjairath/sonic-pi-mcp>
- Strudel REPL — <https://strudel.cc/> e <https://strudel.cc/learn/input-output/>
- 10 MCP Servers That Do Things You'd Never Expect an AI to Do —
  <https://medium.com/@trends24/10-mcp-servers-that-do-things-youd-never-expect-an-ai-to-do-bae0307f6796>
- PydanticAI — tutorial v2 — <https://freakyjolly.com/pydantic-ai-tutorial/>
