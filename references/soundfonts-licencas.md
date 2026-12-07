# SoundFonts e licenças

O backend SoundFont é **opcional** e só é usado quando `--backend
fluidsynth|auto` é pedido para `snes_16bit`/`orchestral_theme`, com FluidSynth e
um banco fornecido pelo usuário (`--soundfont caminho.sf2` ou
`MUSIC_AGENT_SOUNDFONT`). A skill **não baixa nem redistribui samples**. O
render padrão é o DSP interno, que é uma aproximação própria — não é emulação
bit-exata de SPC700/S-DSP.

## Como o banco é registrado

O manifesto grava `backend.soundfont.sha256`, nome, tamanho e
`license="fornecida pelo usuário; verifique a licença da distribuição exata"`.
Isso identifica o arquivo usado, mas **não** certifica a licença.

## Checklist de licença (para o usuário verificar na fonte primária)

Para cada banco, confirme na página oficial da versão exata:

1. licença (texto e versão) e URL da fonte primária;
2. permissão de uso em obra comercial;
3. permissão (ou não) de redistribuir o banco dentro do jogo;
4. obrigações de atribuição e de compartilhamento (share-alike);
5. se o banco é derivado de ROM/samples de console (evite).

Tabelas de terceiros mudam; uma linha “MIT” de um banco não cobre
automaticamente outro banco ou outra versão. Registre a fonte e a data da
verificação no seu projeto.

Pontos de partida para a verificação (confirme a versão exata antes de usar):
<https://www.schristiancollins.com/generaluser.php>,
<https://freepats.zenvoid.org/>, <https://vis.versilstudios.com/vsco-community.html>.

## Bancos frequentemente citados (não verificados nesta skill)

| Banco | Uso típico | Ponto de atenção |
| :--- | :--- | :--- |
| GeneralUser GS | GM completo | licença própria; leia o README da distribuição |
| FluidR3 GM / MuseScore | GM | verificar versão e termos da distribuição exata |
| YaruChipFont / 8BitSf | chiptune | CC BY 4.0 em versões específicas; atribuição |
| VSCO 2 CE | orquestral | CC0 na edição comunitária; confirmar versão |
| FreePats | instrumentos variados | licenças por banco; checar cada pacote |
| OPL-3 FM | estética FM | CC BY-SA pode contaminar a obra; avalie |

Não use bancos extraídos de ROM de console ou de jogos comerciais.

## Instalação (opcional)

- Windows: `winget install FluidSynth.FluidSynth` (ou build oficial).
- Linux: pacote `fluidsynth` da distribuição.
- macOS: `brew install fluid-synth`.

Se o backend for pedido e faltar FluidSynth/banco, a CLI retorna dependência
ausente (exit 3) com dica; `--backend auto` cai no DSP interno e registra o
motivo no manifesto.
