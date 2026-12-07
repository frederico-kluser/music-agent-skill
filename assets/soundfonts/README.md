# SoundFonts — licenças, instalação e uso na music-agent-skill

Esta pasta **não versiona binários**. Ela documenta quais bancos SoundFont (`.sf2`/`.sfz`) podem ser usados em jogos comerciais, como instalar o FluidSynth, onde apontar o arquivo e por que a skill funciona mesmo sem nenhum banco instalado.

## 1. Por que os binários ficam fora do repositório

- **Tamanho:** os bancos úteis vão de 6,7 MB (8BitSf) a 206 MB (MuseScore General) e chegam a ~3 GB no VSCO 2 CE. Entupiriam o histórico do Git e estourariam o limite de arquivo do GitHub.
- **Licença:** a licença do GeneralUser GS permite usar o som renderizado em músicas comerciais, mas o autor recomenda **não distribuir o `.sf2` dentro do jogo**. Já OPL-3 FM é CC BY-SA 4.0 (cláusula *ShareAlike* gera atrito jurídico com publicadoras).
- **Cadeia de suprimentos:** baixar binário de agregador não auditado é risco; o banco correto vem do site oficial do autor.
- **Fallback:** a skill sintetiza NES/Game Boy em DSP próprio (NumPy), sem SoundFont. Para 8-bit, nenhum banco é obrigatório.
- **Boas práticas:** cada desenvolvedor baixa o banco localmente, valida a licença e mantém o arquivo no `.gitignore`.

```gitignore
# SoundFonts não vão para o repositório; veja assets/soundfonts/README.md
assets/soundfonts/*.sf2
assets/soundfonts/*.sf3
assets/soundfonts/*.sfz
soundfonts/*.sf2
soundfonts/*.sf3
soundfonts/*.sfz
!assets/soundfonts/README.md
```

## 2. Tabela de licenças (auditada — use apenas a coluna "OK comercial")

| Banco | Uso ideal | Tamanho | Licença | Observações para jogo comercial |
| :--- | :--- | :--- | :--- | :--- |
| **GeneralUser GS v2.0.3** (S. Christian Collins) | 16-bit GM/GS anos 90, RPGs e temas gerais | 32 MB | GeneralUser GS License v2.0 | **OK** para músicas comerciais renderizadas (WAV/OGG). O autor não rastreia a origem de cada sample, então **não redistribua o `.sf2` dentro do jogo**: renderize offline e distribua o áudio. |
| **FluidR3 GM** / **MuseScore General** | Orquestra geral e MIDI limpo | 148 MB / 206 MB | **MIT** | **OK**, inclusive redistribuição do banco (mantenha o aviso MIT). É a opção mais segura para 16-bit. |
| **YaruChipFont** (yaru.itch.io) | Melodias e baixos 8-bit | 13 MB | Livre para músicas vendidas | **OK** para músicas vendidas. **Não tem bateria** e usa números de programa próprios (ex.: *Slapped GB Square* = programa 2; *Slapped NS Triangle* = programa 36), então confira o mapeamento antes de usar MIDI GM. |
| **8BitSf Fixed Soundfont** (Musical Artifacts) | Timbres NES 8-bit via MIDI | 6,73 MB | **CC BY 4.0** | **OK com crédito**: cite `@RoyTheRailfannerIndustries` nos créditos. |
| **VSCO 2 Community Edition** (`.sfz`) | Temas orquestrais épicos / RPG | ~3 GB | **CC0** (domínio público) | **OK sem crédito e sem royalties.** Use em sampler SFZ (Plogue sforzando no REAPER, por exemplo). |
| **FreePats** (Upright Piano KW, Classical Guitar, FSBS Electric Guitar) | Temas acústicos, vilas e menus | 6,3 MB a 129 MB | **CC0** | **OK.** Exceção: **Salamander Grand Piano** é CC BY 3.0 e pede crédito a Alexander Holm. |
| **OPL-3 FM 128M** (Sound Blaster 16) | 16-bit FM clássico DOS/arcade | 113–129 MB | **CC BY-SA 4.0** ⚠️ | **Atenção:** a cláusula *ShareAlike* cria atrito com publicadoras comerciais. Prefira síntese FM no Furnace ou bancos MIT/CC0. |
| **EVITAR: Arachno SoundFont / SF2 extraídos de ROMs** | — | 136 MB / variável | Não comercial / infração | **Nunca** use em jogo comercial ou monetizado: samples vêm de consoles/compositores protegidos. |

> Regra de bolso do guia: qualquer banco anunciado como "SNES SoundFont", "EarthBound/Mega Man SoundFont" em agregadores públicos contém samples extraídos de ROMs protegidas e **não pode** entrar em projeto comercial.

## 3. Onde cada banco encaixa nos estilos da skill

| `style` | Rota padrão | Banco recomendado |
| :--- | :--- | :--- |
| `nes_8bit` | DSP 8-bit próprio da skill | Opcional: YaruChipFont ou 8BitSf via MIDI |
| `gb_8bit` | DSP 8-bit próprio da skill | Opcional: YaruChipFont |
| `genesis_16bit` | Síntese FM da skill / Furnace | Evite OPL-3 por causa do ShareAlike; prefira FM próprio |
| `snes_16bit` | MIDI + FluidSynth | GeneralUser GS (leve) ou FluidR3/MuseScore (MIT) |
| `orchestral_theme` | MIDI + FluidSynth / SFZ | FluidR3/MuseScore, VSCO 2 CE, FreePats |

Mapeamento de papéis usado pela skill (programas General MIDI): harpa 46, flauta 73, cordas 48, coro 52, trompa 60, baixo 32/33, tímpano 47 (pista de percussão), bateria no canal 10 com 36=bumbo, 38=caixa, 42=chimbal. O arquivo de exemplo [`example-snes-village.json`](../blueprints/example-snes-village.json) usa exatamente essa paleta.

## 4. Instalar o FluidSynth

### Windows (PowerShell)

```powershell
choco install fluidsynth -y
# alternativa: baixar binário 64-bit assinado das Releases do GitHub,
# extrair em C:\tools\fluidsynth e adicionar C:\tools\fluidsynth\bin ao PATH
fluidsynth --version
```

### macOS (Homebrew)

```bash
brew install fluidsynth ffmpeg abcmidi uv
```

### Linux (Ubuntu/Debian)

```bash
sudo apt update
sudo apt install -y fluidsynth fluid-soundfont-gm ffmpeg abcmidi libportaudio2
# o FluidR3 GM padrão do Ubuntu fica em /usr/share/sounds/sf2/FluidR3_GM.sf2
```

Em Arch: `sudo pacman -S fluidsynth ffmpeg`; em Fedora: `sudo dnf install fluidsynth ffmpeg`. O `libportaudio2` é necessário para pré-visualizar loops no terminal com o PyMusicLooper.

### Teste rápido com um MIDI qualquer

```bash
fluidsynth -ni -T wav -F teste.wav -r 44100 -g 0.8 -R 1 -C 1 \
  soundfonts/GeneralUser_GS.sf2 song.mid
```

`-ni` = sem interface gráfica, `-T wav` = saída WAV, `-r 44100` = sample rate, `-g 0.8` = ganho, `-R 1 -C 1` = reverb e chorus ligados (o guia liga esses flags para estilo SNES/orquestral).

## 5. Onde colocar o arquivo

A busca de SoundFont da CLI (`find_soundfont`) tenta, nesta ordem:

1. o caminho explícito passado ao comando, quando houver;
2. a variável de ambiente **`MUSIC_AGENT_SOUNDFONT`** (ex.: `C:\tools\sf2\GeneralUser_GS.sf2`);
3. arquivos `*.sf2`/`*.sf3` em **`assets/soundfonts/`**;
4. arquivos `*.sf2` em **`soundfonts/`** na raiz do projeto (convenção do guia);
5. caminhos comuns do sistema (ex.: `/usr/share/sounds/sf2/FluidR3_GM.sf2`).

Layout recomendado (o binário fica fora do Git):

```
music-agent-skill/
├── assets/
│   └── soundfonts/
│       ├── README.md              # este arquivo (versionado)
│       └── GeneralUser_GS.sf2     # baixado localmente (gitignored)
├── scripts/
└── soundfonts/                    # alternativa aceita (também gitignored)
    └── GeneralUser_GS.sf2
```

- O comando `doctor` mostra `SoundFont licenciado em assets/soundfonts/` quando não encontra nenhum banco (o banco é **opcional**; sem ele a via 8-bit continua funcionando).
- Se preferir manter o banco em outro diretório, use `MUSIC_AGENT_SOUNDFONT` em vez de mudar o nome do arquivo.
- Não aponte a CLI para pasta sincronizada de nuvem pública sem verificar a licença do banco.

## 6. Como a skill usa o SoundFont

1. A **via 8-bit** (NES/Game Boy) sintetiza tudo em DSP próprio: pulso com duty 12,5/25/50%, triângulo 4-bit quantizado, ruído LFSR e DPCM — ou seja, **não precisa de SoundFont**.
2. A **via 16-bit/orquestral** renderiza MIDI multitrack via FluidSynth usando o banco apontado.
3. Se o FluidSynth ou o banco não existirem, a via simbólica 8-bit continua funcionando; a renderização com banco fica indisponível e o `doctor` deve indicar a dependência ausente (contrato de erros da CLI: exit code 3 = dependência ausente). Ver [troubleshooting](../../references/troubleshooting.md).
4. O mesmo banco pode ser usado manualmente no REAPER/FamiStudio/Furnace quando o projeto for para DAW.

## 7. Checklist de auditoria de licença (antes do build comercial)

- [ ] Cada `.sf2`/`.sfz` usado tem licença documentada nesta tabela (ou outra com permissão comercial explícita).
- [ ] O banco **não** é Arachno, não veio de ROM comercial e não foi baixado de agregador sem fonte.
- [ ] O `.sf2` **não** está dentro do pacote do jogo (o GeneralUser GS pede renderização offline).
- [ ] Créditos obrigatórios incluídos: 8BitSf (`@RoyTheRailfannerIndustries`) e Salamander Piano (Alexander Holm).
- [ ] Aviso MIT preservado se o FluidR3/MuseScore for redistribuído.
- [ ] Nenhum arquivo binário entrou no git (`git status` limpo, `.gitignore` válido).
- [ ] O áudio em loop foi renderizado do WAV para OGG/WAV sem MP3 no meio.

## 8. Ligações úteis

- [Mapa dos assets](../README.md)
- [Referência de SoundFonts e licenças](../../references/soundfonts-licencas.md)
- [Checklist de direitos autorais](../../references/direitos-autorais.md)
- [Modelo de divulgação de IA](../credits/AI-DISCLOSURE.md)
