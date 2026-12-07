# SoundFonts e licenças para uso comercial

A via simbólica 16-bit e orquestral é renderizada no `theme` pelo **DSP wavetable próprio** da skill (sempre
disponível, zero dependências). O MIDI também é exportado (`<slug>.mid`) e pode ser renderizado com
**FluidSynth + SoundFont** (opcional, timbres mais ricos) num DAW ou pelo helper
`audio.render_with_fluidsynth()`. Este documento cobre os bancos auditados, suas licenças, a instalação das
ferramentas por sistema operacional e como a skill localiza o `.sf2`.

## Bancos auditados

| SoundFont / banco | Uso ideal | Tamanho | Licença | Observações para jogos comerciais |
| :---- | :---- | :---- | :---- | :---- |
| **GeneralUser GS v2.0.3** (S. Christian Collins) | 16-bit GM/GS anos 90, RPGs e temas gerais | 32 MB | GeneralUser GS License v2.0 | Livre para **músicas comerciais renderizadas** (WAV/OGG). Não redistribua o `.sf2` dentro do jogo: o autor não rastreia a origem de cada sample individual |
| **FluidR3 GM** / **MuseScore General** | orquestra geral e MIDI limpo | 148 MB / 206 MB | **MIT** | Totalmente aberta e segura inclusive para redistribuição (mantendo o aviso MIT) |
| **YaruChipFont** (yaru.itch.io) | melodias e baixos 8-bit | 13 MB | livre para músicas vendidas | Não inclui bateria; usa números de programa próprios (ex.: *Slapped GB Square* = 2; *Slapped NS Triangle* = 36) |
| **8BitSf Fixed Soundfont** (Musical Artifacts) | timbres estilo NES via MIDI | 6,73 MB | **CC BY 4.0** | Uso comercial permitido mediante crédito (@RoyTheRailfannerIndustries) |
| **VSCO 2 Community Edition** (`.sfz`) | temas orquestrais épicos / RPG | ~3 GB | **CC0** (domínio público) | Sem royalties e sem obrigação de crédito; usar em sampler SFZ gratuito (Plogue sforzando no REAPER) |
| **FreePats** (Upright Piano KW, Classical Guitar, FSBS Electric Guitar) | temas acústicos, vilas e menus | 6,3 MB–129 MB | **CC0** (Salamander Piano: CC BY 3.0) | Ótimo complemento orgânico; o Salamander Grand Piano pede crédito a Alexander Holm |
| **OPL-3 FM 128M** (Sound Blaster 16) | 16-bit FM clássico (DOS/arcade) | 113–129 MB | **CC BY-SA 4.0** | **Atenção:** a cláusula *ShareAlike* gera atrito jurídico com publishers comerciais. Prefira a síntese FM do DSP ou bancos MIT/CC0 |
| **EVITAR: Arachno SoundFont / SF2 de ROMs** | — | 136 MB / variável | não-comercial / infração | Nunca usar em jogos comerciais ou monetizados; samples extraídos de ROMs protegidas |

Regra de ouro: um banco “virtual instrument” de licença aberta (MIT/CC0) é seguro para **renderizar** a
trilha; sempre que a licença for CC BY, inclua o crédito nos créditos do jogo; quando for CC BY-SA, avalie com
cuidado — a obra derivada pode herdar a mesma licença.

## Como a skill usa SoundFonts (opcional)

1. **Somente nos estilos com amostras** (`snes_16bit`, `orchestral_theme`). `nes_8bit`/`gb_8bit` usam o DSP
   próprio; `genesis_16bit` usa FM no DSP. O `theme` renderiza sempre com DSP — o SoundFont é usado pelo
   helper de FluidSynth sobre o MIDI exportado, fora do pipeline padrão.
2. `audio.find_soundfont()` procura, nesta ordem:
   - o caminho explícito passado pelo pipeline;
   - a variável de ambiente `MUSIC_AGENT_SOUNDFONT`;
   - `assets/soundfonts/*.sf2` e `*.sf3` do repositório;
   - `./soundfonts/*.sf2` no diretório atual;
   - caminhos comuns do sistema (`/usr/share/sounds/sf2/FluidR3_GM.sf2`,
     `/usr/share/sounds/sf2/default-GM.sf2`, `/usr/local/share/fluidsynth/FluidR3_GM.sf2`).
3. Se encontrado e o FluidSynth estiver no `PATH`, `audio.render_with_fluidsynth()` (quando chamado por um
   script/DAW) renderiza o MIDI gerado por `midiio` com reverb/chorus opcionais:
   ```bash
   fluidsynth -ni -T wav -F tema.wav -r 44100 -g 0.8 -R 1 -C 1 GeneralUser_GS.sf2 tema.mid
   ```
4. O `doctor` reporta o SoundFont encontrado e a presença do FluidSynth, mas **nada no pipeline depende
   disso**: o render do `theme` é sempre DSP. A ausência de SoundFont não é erro; é apenas menos timbre na
   hora de retrabalhar o MIDI.

O repositório **não** versiona binários de SoundFont. O README em `assets/soundfonts/` explica onde baixar e
como apontar o arquivo; coloque os `.sf2` localmente em `assets/soundfonts/` ou em `./soundfonts/`. A variável
`MUSIC_AGENT_SOUNDFONT` é lida por `audio.find_soundfont()`, que também aceita um caminho explícito quando
chamado por script.

## Instalação por sistema operacional

### Windows (PowerShell)

```powershell
# FluidSynth
choco install fluidsynth
# ou: baixe os binários assinados de 64 bits na página de releases do FluidSynth,
# extraia em C:\tools\fluidsynth e adicione C:\tools\fluidsynth\bin ao PATH

# FFmpeg (necessário para loudnorm e OGG)
winget install Gyan.FFmpeg
# ou: choco install ffmpeg

# uv (recomendado para o PyMusicLooper isolado)
# instalar pelo instalador oficial da Astral

# abcMIDI (opcional, notação ABC)
# baixe o pacote no SourceForge e inclua abc2midi.exe no PATH
```

Para apontar o banco sem depender de PATH:

```powershell
$env:MUSIC_AGENT_SOUNDFONT = "C:\tools\soundfonts\GeneralUser_GS_v2.0.3.sf2"
```

### macOS (Homebrew)

```bash
brew install fluidsynth ffmpeg abcmidi uv
export MUSIC_AGENT_SOUNDFONT="$HOME/soundfonts/GeneralUser_GS_v2.0.3.sf2"
```

### Linux (Ubuntu/Debian)

```bash
sudo apt update
sudo apt install -y fluidsynth fluid-soundfont-gm ffmpeg abcmidi libportaudio2
# Ubuntu: SoundFont padrão em /usr/share/sounds/sf2/FluidR3_GM.sf2
```

Em outras distribuições:

```bash
sudo pacman -S fluidsynth ffmpeg     # Arch
sudo dnf install fluidsynth ffmpeg    # Fedora
```

O pacote `libportaudio2` é necessário para pré-visualizar loops no terminal com o PyMusicLooper. O PyMusicLooper
deve ser instalado isolado (`uv tool install pymusiclooper --python "3.13"`) para evitar conflitos; ele suporta
Python 3.10–3.14.

## Matriz licença × uso

| Uso | GeneralUser | FluidR3/MuseScore | YaruChip | 8BitSf | VSCO 2 | OPL-3 | Arachno/ROM |
| :---- | :-: | :-: | :-: | :-: | :-: | :-: | :-: |
| Renderizar trilha comercial | ✔ | ✔ | ✔ | ✔ (crédito) | ✔ | ⚠ | ✘ |
| Redistribuir o `.sf2` no jogo | ✘ | ✔ | ✘ | ✔ (CC BY) | ✔ | ⚠ (SA) | ✘ |
| Publicar em streaming | ✔ | ✔ | ✔ | ✔ | ✔ | ⚠ | ✘ |
| Modificar o banco | ✘ | ✔ | ✘ | ✔ (crédito) | ✔ | ⚠ (SA) | ✘ |
| Precisa de crédito | não | manter MIT | não obrigatório | **sim** | não | conforme CC | — |

⚠ = possível, mas exige revisão jurídica (ShareAlike / restrições do autor). ✘ = não usar.

## Checklist de licenças antes de exportar

- [ ] Nenhum `.sf2` veio de ROM ou de agregador sem licença clara (Arachno e “SNES SoundFont” de fã são ✘).
- [ ] O banco usado está na tabela acima e a licença cobre **renderização comercial**.
- [ ] Créditos do jogo incluem 8BitSf (CC BY 4.0), Salamander Piano (CC BY 3.0) e MIT do FluidR3/MuseScore,
      quando aplicável.
- [ ] O `.sf2` **não** está commitado no repositório público nem dentro do pacote do jogo (salvo licença que
      permita redistribuição explícita).
- [ ] O caminho do SoundFont está documentado (`MUSIC_AGENT_SOUNDFONT` ou pasta local) para builds reproduzíveis.
- [ ] Se o projeto usa OPL-3 (CC BY-SA), há decisão jurídica registrada sobre a cláusula ShareAlike.

## Por que não commitar binários

SoundFonts são grandes (de 6 MB a centenas de MB), mudam de versão e têm licenças próprias. Um repositório de
skill deve ser leve e redistribuível: mantenha apenas o README e as instruções, e trate os bancos como
dependências locais — do mesmo jeito que você não commita um modelo de GPU de vários GB. O download fica a
cargo do usuário, com a licença auditada.

## Fontes

- General MIDI SoundFonts: The Best GM, GS and SC-55 Banks —
  <https://simplesoundbank.com/guides/general-midi-soundfonts/>
- The Best Free SoundFonts (SF2 and SFZ) — <https://simplesoundbank.com/guides/best-free-soundfonts/>
- GeneralUser GS — licença — <https://github.com/TheGammaSqueeze/jelos_generaluser-gs/blob/main/LICENSE.txt>
- S. Christian Collins — SoundFonts — <https://www.schristiancollins.com/soundfonts/>
- 8BitSf Fixed Soundfont — Musical Artifacts — <https://musical-artifacts.com/artifacts/8149>
- OPL-3 FM 128M — GitHub — <https://github.com/Mindwerks/opl3-soundfont/blob/master/OPL-3_FM_128M.sf2>
- OPL-3 FM 128M — Musical Artifacts — <https://musical-artifacts.com/artifacts/15>
- SoundFonts CC BY-SA 4.0 e trilhas comerciais —
  <https://www.reddit.com/r/gamedev/comments/1paij0j/if_i_make_a_soundtrack_using_a_soundfont_under_a/>
- É legal usar SoundFonts de Mega Man X/EarthBound? —
  <https://www.reddit.com/r/gamedev/comments/5tqohj/is_it_legal_if_i_use_megaman_x_and_earthbound/>
- FluidSynth — download e wiki — <https://www.fluidsynth.org/wiki/Download/> e
  <https://www.fluidsynth.org/download/>
- FluidSynth — manual — <https://linuxcommandlibrary.com/man/fluidsynth>
- abcmidi — Homebrew — <https://formulae.brew.sh/formula/abcmidi> e
  <https://sourceforge.net/projects/abcmidi/>
