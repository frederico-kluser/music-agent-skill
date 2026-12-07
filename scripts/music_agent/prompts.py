"""Prompts dos agentes, guia de estilo e heurísticas offline.

Todo o texto de instrução dos LLMs vive aqui (director, compositor, crítico,
reparação). O mesmo módulo expõe as heurísticas determinísticas usadas por
``plan --offline`` e pelo compositor offline, para que a skill funcione sem API.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from . import ASSETS_DIR
from .schemas import (
    MODE_ARCHETYPES,
    MODE_PORTUGUESE,
    STYLE_PROFILE,
    MusicalBrief,
    normalize_style,
)

# ---------------------------------------------------------------------------
# Director
# ---------------------------------------------------------------------------

DIRECTOR_INSTRUCTIONS = (
    "Você é um Diretor Musical veterano de videogames (era NES/SNES/Mega Drive e indies modernos). "
    "Sua tarefa é converter a descrição de uma cena de jogo em um MusicalBrief rigoroso e executável. "
    "Regras de decisão:\n"
    "1) ESTILO (campo style): use exatamente um de nes_8bit, gb_8bit, genesis_16bit, snes_16bit, "
    "orchestral_theme. Se a descrição citar console, respeite; se não citar, escolha pelo arquétipo: "
    "chefe/batalha/ação acelerada e retrô -> nes_8bit; portátil/minimalista -> gb_8bit; "
    "fase ágil de 1990 com baixo funky -> genesis_16bit; vila/exploração/RPG de 16 bits -> snes_16bit; "
    "tema principal/cinematográfico -> orchestral_theme.\n"
    "2) MODO (campo mode): Lídio = celestial/mágico/voo; Jônio (major) = vila/menu/heroico/luz; "
    "Mixolídio = aventura/estrada/otimismo; Dórico = floresta/masmorra/mistério resoluto; "
    "Eólio (minor) = batalha épica/ruínas/drama; Frígio dominante = deserto/chefe/tensão imediata; "
    "Lócrio = horror cósmico/abismo; Menor harmônica = derrota/game over; Pentatônica menor = riffs diretos.\n"
    "3) BPM: batalha 132-156, chefe 140-172, vila/menu 100-124, overworld 120-138, masmorra 95-122, "
    "horror 60-85, tema orquestral 80-110. Respeite os limites 60-200.\n"
    "4) ESTRUTURA: loop_type='loop' com intro_bars=2 e loop_bars=8 (8-bit/GB) ou 16 (16-bit/temas). "
    "Para vitória/game over/item, loop_type='one_shot' com loop_bars entre 2 e 4.\n"
    "5) CAMADAS: para snes_16bit, genesis_16bit e orchestral_theme preencha adaptive_layers com "
    "'exploration','tension' e 'combat' (vertical layering). Para 8-bit deixe a lista vazia.\n"
    "6) PROGRESSÃO: use cifras romanas relativas ao modo (ex.: i, VI, III, VII em menor; I, V, vi, IV em "
    "maior), uma por ciclo de compassos. Use acidentes b/# quando a cor harmónica pedir.\n"
    "7) LEITMOTIV: 3 a 6 intervalos em semitons relativos à tônica (ex.: [0, 4, 7, 12]) que definam "
    "uma assinatura melódica cantável.\n"
    "8) AUTORAL: nunca cite nomes de compositores vivos, franquias comerciais ou jogos específicos; "
    "descreva textura, instrumentação e emoção em termos originais.\n"
    "9) arrangement_notes: 2-4 frases objetivas sobre instrumentação, textura rítmica e intenção emocional.\n"
    "Responda EXCLUSIVAMENTE com um objeto JSON válido que respeite o schema fornecido, sem markdown."
)


def composer_instructions(style: str) -> str:
    style = normalize_style(style)
    profile = STYLE_PROFILE[style]
    common = (
        "Você é um compositor especialista em trilhas simbólicas para games, com notação JSON estrita. "
        "Gere um CompositionBlueprint completo que siga o MusicalBrief e seja renderizável pelo chip alvo. "
        "REGRAS GERAIS:\n"
        "- Preencha TODOS os compassos, de 0 até (intro_bars + loop_bars) * beats_per_bar. "
        "Não deixe lacunas vazias; a intro deve estabelecer o motivo.\n"
        "- Todas as notas usam start_beat/duration_beats em batidas (0.0 = compasso 1, tempo 1). "
        "Velocity 1..127 (padrão 90-110).\n"
        "- Use apenas notas da escala do brief (root_midi_pc + mode). Para acordes de 8-bit, "
        "preencha chords_for_arp (2 a 4 notas) em vez de notas simultâneas.\n"
        f"- Este estilo tem no máximo {profile['max_tracks']} pistas e {profile['max_voices']} vozes "
        f"simultâneas ({profile['chip']}).\n"
        "- Termine a frase do loop de forma que a emenda com o início funcione (última nota não deve "
        "morrer antes do fim).\n"
        "Responda EXCLUSIVAMENTE com um objeto JSON válido que respeite o schema, sem markdown."
    )
    if style == "nes_8bit":
        return common + (
            "\nREGRAS DE HARDWARE (NES / Ricoh 2A03 — 8-bit):\n"
            "- Exatamente 4 pistas: 'lead' (duty 0.25), 'harmony_arp' (duty 0.125, use chords_for_arp com "
            "arpejos rápidos), 'bass' (notas 36-52, o triângulo soa uma oitava abaixo), 'drums' "
            "(36=kick, 38=snare, 42=hat).\n"
            "- TODAS as pistas são MONOFÔNICAS: nunca duas notas sobrepostas na mesma pista.\n"
            "- Não existem acordes reais: converta harmonia em arpejos de 32 avos (0.125 batida).\n"
            "- Nada de reverb, filtros ou notas longas sustentadas na melodia: use ataques rítmicos.\n"
            "- O baixo em colcheias pulsantes e a bateria seca (kick nos tempos 1 e 3, snare em 2 e 4).\n"
            "- duty cycles permitidos: 0.125 (cortante/arpejo), 0.25 (melodia), 0.5 (oco)."
        )
    if style == "gb_8bit":
        return common + (
            "\nREGRAS DE HARDWARE (Game Boy DMG — 8-bit portátil):\n"
            "- Exatamente 4 pistas: 'lead' (pulse, duty 0.25), 'harmony_arp' (pulse, duty 0.125), "
            "'bass' (canal Wave, notas 36-52), 'drums' (ruído LFSR: 36/38/42).\n"
            "- Pistas monofônicas. Pan RÍGIDO por pista: -1.0, 0.0 ou 1.0 (nada de valores intermédios).\n"
            "- O canal Wave do baixo tem timbre nasal; use notas curtas e groove.\n"
            "- Aproveite o panning para dar largura: melodia à esquerda, arpejo à direita, baixo ao centro.\n"
            "- Sem reverb; densidade moderada (o alto-falante do portátil é pequeno)."
        )
    if style == "genesis_16bit":
        return common + (
            "\nREGRAS DE HARDWARE (Mega Drive / Genesis — YM2612 FM + PSG):\n"
            "- Até 7 pistas: 6 canais FM monofônicos + 1 canal de bateria DAC. Papéis típicos: "
            "'bass' (slap bass, gm_program=36), 'lead' (FM lead, 81), 'counter' (brass, 62), "
            "'harmony_arp' (bells, 14), 'pad' (89), 'drums'.\n"
            "- Cada pista FM é monofônica: nunca sobreponha notas na mesma pista.\n"
            "- Privilegie linhas sincopadas de slap bass, acordes de metais FM brilhantes, sinos "
            "cristalinos e bateria seca com ataque agressivo.\n"
            "- Use camadas exploration/tension/combat para crossfade na engine.\n"
            "- Panning suave é permitido (-0.5 a 0.5), mas o centro domina."
        )
    if style == "snes_16bit":
        return common + (
            "\nREGRAS DE HARDWARE (SNES — SPC700 + S-DSP, 16-bit por amostras):\n"
            "- Até 8 pistas, mas no máximo 8 vozes SIMULTÂNEAS no total (o chip tem 8 vozes).\n"
            "- Use timbres enxutos de General MIDI: harpa (46), flauta (73), cordas (48), coro (52), "
            "trompa (60), baixo (32-38) e tímpano (47).\n"
            "- Respeite vertical layering: 'exploration' (base), 'tension' (entra melodia), "
            "'combat' (entra percussão/tímpanos). Camadas sincronizadas de 8 compassos.\n"
            "- O chip tem eco FIR e filtro gaussiano: notas médias, sem extremos agudos.\n"
            "- Prefira texturas suaves e melódicas; nada de distorção ou ataques de trance."
        )
    return common + (
        "\nREGRAS PARA TEMA ORQUESTRAL:\n"
        "- Até 12 pistas e 16 vozes simultâneas. Use cordas, metais, madeiras, harpa, coro, tímpanos "
        "e percussão de concerto.\n"
        "- Escreva contraponto real: melodia principal, contramelodia, baixo e pad, com dinâmicas.\n"
        "- Vertical layering obrigatório: exploration/tension/combat com 8 a 16 compassos por camada.\n"
        "- Use progressões funcionais claras e cadências; evite notas fora da escala salvo "
        "appoggiaturas curtas (que o validador ajusta).\n"
        "- Tema principal deve ter motivo de 4 a 8 notas memorável e desenvolvimento por sequência."
    )


CRITIC_PROMPT = (
    "Você é um crítico musical sênior especializado em trilhas de videogame. "
    "Escute atentamente o áudio renderizado e avalie com rigor técnico:\n"
    "(1) MELODIA: tem gancho memorável, contorno cantável, desenvolvimento coerente com o leitmotiv?\n"
    "(2) HARMONIA E CHIP: o equilíbrio entre baixo/harmonia/melodia respeita o console-alvo (limites de "
    "canais, timbres, ausência de acordes impossíveis)? A mixagem tem headroom e clareza?\n"
    "(3) RITMO E LOOP: o groove é estável, a transição para o início do loop é fluida (sem clique, sem "
    "corte de reverb), a duração do loop faz sentido para a cena?\n"
    "As chaves do JSON DEVEM ser exatamente: approved (bool), score_1_to_10 (int 1-10), "
    "melody_feedback (string), harmony_and_chip_feedback (string), rhythm_and_loop_feedback (string), "
    "actionable_fixes (array de strings). Não traduza nem renomeie as chaves.\n"
    "Responda EXCLUSIVAMENTE com um objeto JSON válido que respeite o schema AudioCritique, sem markdown. "
    "approved=true só se a faixa está realmente pronta para entrar num jogo. "
    "actionable_fixes deve listar correções concretas (ex.: 'reduza o baixo em 3 dB', "
    "'a melodia desaparece no compasso 5', 'adicione um fill antes do loop')."
)


def critic_prompt(style: str, brief_dict: dict[str, Any] | None = None, measured: dict[str, Any] | None = None) -> str:
    profile = STYLE_PROFILE.get(normalize_style(style))
    parts = [CRITIC_PROMPT]
    if profile:
        parts.append(
            f"\nContexto: estilo={profile['label']} ({profile['chip']}), "
            f"máximo {profile['max_voices']} vozes simultâneas."
        )
    if brief_dict:
        parts.append(
            "\nBrief: "
            + json.dumps(
                {
                    key: brief_dict.get(key)
                    for key in (
                        "title",
                        "style",
                        "bpm",
                        "mode",
                        "root_midi_pc",
                        "intro_bars",
                        "loop_bars",
                        "chord_progression",
                        "leitmotif_intervals",
                        "arrangement_notes",
                    )
                },
                ensure_ascii=False,
            )
        )
    if measured:
        parts.append(
            "\nMedições objetivas do arquivo:"
            + json.dumps(
                {
                    key: measured.get(key)
                    for key in (
                        "peak_dbfs",
                        "rms_dbfs",
                        "crest_factor_db",
                        "clipping_samples",
                        "spectral_centroid_hz",
                        "seam_click",
                        "duration_seconds",
                    )
                },
                ensure_ascii=False,
            )
        )
    return "".join(parts)


def repair_prompt(issues: list[dict[str, str]], critique: dict[str, Any] | None = None) -> str:
    lines = ["A versão anterior do CompositionBlueprint violou o contrato técnico. Corrija os problemas:"]
    for issue in issues[:20]:
        lines.append(f"- [{issue.get('severity')}] {issue.get('path')}: {issue.get('message')}")
    lines.append(
        "Mantenha a intenção musical do brief; corrija apenas o necessário. "
        "Devolva o blueprint COMPLETO em JSON válido, sem markdown."
    )
    if critique:
        fixes = critique.get("actionable_fixes") or []
        if fixes:
            lines.append("Crítica de áudio a incorporar: " + "; ".join(str(fix) for fix in fixes[:8]))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Guia de estilo (CLI)
# ---------------------------------------------------------------------------

ROLE_GUIDE: dict[str, str] = {
    "lead": "melodia principal (pulse 1 no NES/GB; FM lead no Genesis; flauta/cordas no SNES)",
    "harmony_arp": "arpejos rápidos que simulam acordes (pulse 2; sinos no FM; harpa no SNES)",
    "bass": "fundamento grave (triangle no NES; wave no GB; slap bass FM; baixo GM no SNES)",
    "drums": "percussão (noise no NES/GB; DAC no Genesis; tímpanos/bateria no SNES orquestral)",
    "pad": "sustentação harmónica (wave no GB; pad FM; coro/cordas no SNES)",
    "counter": "contramelodia / resposta à melodia",
    "strings": "nappe de cordas (temas e 16-bit)",
    "percussion": "percussão orquestral (tímpanos, pratos)",
}


def style_guide_text(style: str | None = None) -> str:
    styles = [normalize_style(style)] if style else list(STYLE_PROFILE)
    blocks: list[str] = []
    for item in styles:
        profile = STYLE_PROFILE[item]
        blocks.append(
            f"=== {item} — {profile['label']} ===\n"
            f"Chip: {profile['chip']}\n"
            f"Pistas máx: {profile['max_tracks']} | vozes simultâneas máx: {profile['max_voices']} | "
            f"monofônico: {'sim' if profile['monophonic'] else 'não'} | pan rígido: "
            f"{'sim' if profile['hard_pan'] else 'não'} | reverb: {'sim' if profile['reverb'] else 'não'}\n"
            f"BPM típico: {profile['bpm_range'][0]}-{profile['bpm_range'][1]} | "
            f"duty cycles: {', '.join(str(d) for d in profile['duties'])}\n"
            f"Papéis: {', '.join(profile['roles'])}\n"
            f"Camadas: {'vertical layering (exploration/tension/combat)' if profile['layer_mode'] == 'layered' else 'single layer'}"
        )
    return "\n\n".join(blocks)


# ---------------------------------------------------------------------------
# Heurísticas offline (sem API)
# ---------------------------------------------------------------------------

_STYLE_HINTS: list[tuple[tuple[str, ...], str]] = [
    (("game boy", "gameboy", "portátil", "portatil", "dmg"), "gb_8bit"),
    (("mega drive", "megadrive", "genesis", "ym2612", "fm", "16-bit fm"), "genesis_16bit"),
    (("snes", "super nintendo", "spc700", "super nes"), "snes_16bit"),
    (("orquestr", "orchestr", "sinfôn", "sinfon", "cinematogr", "orchestra"), "orchestral_theme"),
    (("8-bit", "8 bits", "8bit", "nes", "famicom", "pixel", "chiptune", "chip"), "nes_8bit"),
]

_MODE_HINTS: list[tuple[tuple[str, ...], str]] = [
    (("celestial", "celeste", "mágic", "magic", "voo", "flutua", "santuar", "santuário"), "lydian"),
    (("horror", "abismo", "cósmico", "cosmico", "tenebr", "medo", "assombra"), "locrian"),
    (("deserto", "catacumba", "chefe", "boss", "sinistr", "tirano", "ameaça"), "phrygian_dominant"),
    (("vila", "aldeia", "menu", "heroic", "heroico", "alegre", "luz", "cidade", "casa"), "major"),
    (("aventura", "estrada", "overworld", "campo", "jornada", "explora"), "mixolydian"),
    (("floresta", "masmorra", "mistério", "misterio", "melanc", "ruína", "ruina", "noite"), "dorian"),
    (("batalha", "épic", "epic", "drama", "combate", "luta", "guerra"), "minor"),
    (("derrota", "game over", "triste", "luto", "morte"), "harmonic_minor"),
    (("vitória", "vitoria", "triunfo", "conquista"), "major"),
    (("cyberpunk", "neon", "futur", "tecnolog", "digital"), "minor"),
]

_MODE_BPM: dict[str, tuple[int, int]] = {
    "major": (100, 124),
    "minor": (132, 156),
    "dorian": (95, 122),
    "phrygian": (120, 150),
    "lydian": (90, 115),
    "mixolydian": (120, 138),
    "harmonic_minor": (80, 110),
    "phrygian_dominant": (140, 172),
    "locrian": (60, 85),
    "pentatonic_minor": (110, 140),
}

MODE_PROGRESSIONS: dict[str, list[str]] = {
    "major": ["I", "V", "vi", "IV"],
    "minor": ["i", "VI", "III", "VII"],
    "dorian": ["i", "IV", "VII", "i"],
    "phrygian": ["i", "bII", "i", "bVII"],
    "lydian": ["I", "II", "vi", "IV"],
    "mixolydian": ["I", "bVII", "IV", "I"],
    "harmonic_minor": ["i", "V", "i", "iv"],
    "phrygian_dominant": ["i", "bII", "bVII", "i"],
    "locrian": ["i", "bV", "bII", "i"],
    "pentatonic_minor": ["i", "iv", "i", "VII"],
}

_TITLE_STOPWORDS = {
    "tema", "de", "da", "do", "das", "dos", "uma", "um", "em", "no", "na", "para", "com", "e",
    "o", "a", "os", "as", "que", "por", "sobre", "estilo", "musica", "música", "faixa",
}


def detect_style(description: str, fallback: str = "nes_8bit") -> str:
    text = (description or "").lower()
    for hints, style in _STYLE_HINTS:
        if any(hint in text for hint in hints):
            return style
    return fallback


def detect_mode(description: str, fallback: str = "minor") -> str:
    text = (description or "").lower()
    for hints, mode in _MODE_HINTS:
        if any(hint in text for hint in hints):
            return mode
    return fallback


def mood_bpm(mode: str, seed: int = 0) -> int:
    low, high = _MODE_BPM.get(mode, (100, 130))
    span = max(1, high - low)
    return int(low + (seed * 37) % (span + 1))


def title_from_description(description: str, style: str) -> str:
    words = [
        word
        for word in re.findall(r"[A-Za-zÀ-ÿ0-9]{3,}", description or "")
        if word.lower() not in _TITLE_STOPWORDS
    ]
    if not words:
        words = [STYLE_PROFILE[normalize_style(style)]["label"].split(" — ")[0]]
    return " ".join(words[:4]).title()


def offline_brief(description: str, style: str | None = None, *, seed: int | None = None) -> MusicalBrief:
    """Brief determinístico a partir da descrição (plan --offline)."""
    style_value = normalize_style(style) if style else detect_style(description)
    mode = detect_mode(description)
    profile = STYLE_PROFILE[style_value]
    layered = profile["layer_mode"] == "layered"
    seed_value = seed if seed is not None else (sum(ord(char) for char in description or "x") % 997)
    bpm = mood_bpm(mode, seed_value)
    if style_value in ("nes_8bit", "gb_8bit") and bpm < 110:
        bpm = 120 + seed_value % 30
    loop_bars = 16 if layered else 8
    title = title_from_description(description, style_value)
    layers = ["exploration", "tension", "combat"] if layered else []
    root = (seed_value * 5) % 12
    leitmotif_pool = {
        "major": [0, 4, 7, 12],
        "minor": [0, 3, 7, 10],
        "dorian": [0, 3, 7, 9],
        "phrygian": [0, 1, 5, 7],
        "lydian": [0, 6, 7, 12],
        "mixolydian": [0, 4, 7, 10],
        "harmonic_minor": [0, 3, 7, 11],
        "phrygian_dominant": [0, 1, 7, 8],
        "locrian": [0, 1, 6, 7],
        "pentatonic_minor": [0, 3, 5, 10],
    }
    return MusicalBrief(
        title=title,
        style=style_value,
        bpm=bpm,
        beats_per_bar=4,
        intro_bars=2,
        loop_bars=loop_bars,
        root_midi_pc=root,
        mode=mode,
        chord_progression=MODE_PROGRESSIONS.get(mode, ["i", "VI", "III", "VII"]),
        leitmotif_intervals=leitmotif_pool.get(mode, [0, 3, 7, 10]),
        arrangement_notes=(
            f"Offline: estilo {profile['label']}, modo {MODE_PORTUGUESE.get(mode, mode)}, "
            f"{bpm} BPM, intro de {2} compassos e loop de {loop_bars}. "
            "Partitura determinística gerada pela skill (sem LLM)."
        ),
        loop_type="loop",
        adaptive_layers=layers,
    )


def inferred_scene_table() -> list[dict[str, str]]:
    return [dict(item) for item in MODE_ARCHETYPES]


# ---------------------------------------------------------------------------
# Biblioteca de prompts (assets/prompts/library.json)
# ---------------------------------------------------------------------------

_FALLBACK_LIBRARY: list[dict[str, Any]] = [
    {
        "id": "nes-boss-final",
        "title": "Chefe final 8-bit (NES 2A03)",
        "style": "nes_8bit",
        "scene": "Batalha contra o Guardião de Ferro no topo de uma torre em tempestade",
        "mode": "phrygian_dominant",
        "bpm": 156,
        "beats_per_bar": 4,
        "tags": ["boss", "8bit", "urgente"],
        "symbolic_prompt": (
            "Tema de batalha NES 8-bit estrito, 156 BPM, 4/4, Fá# Frígio dominante. "
            "Intro de 2 compassos com golpe de bateria e escala descendente; loop de 16 compassos. "
            "Pulse 1 duty 25% em melodia heroica e cortante com síncopes; Pulse 2 duty 12,5% em arpejos "
            "rápidos de semicolcheias; Triangle em baixo de colcheias pulsantes; Noise em caixa seca nos "
            "tempos 2 e 4 com viradas a cada 4 compassos."
        ),
        "neural_prompt": (
            "Strict NES 2A03 chiptune boss battle theme at 156 BPM, 4/4, F# Phrygian dominant. "
            "Heroic piercing square-wave lead, rapid 32nd-note arpeggios, relentless triangle bass, "
            "dry noise-channel drums with fills every 4 bars, no reverb, loopable, instrumental."
        ),
    },
    {
        "id": "snes-village",
        "title": "Vila e exploração 16-bit em camadas (SNES SPC700)",
        "style": "snes_16bit",
        "scene": "Vila costeira pacífica que guarda ruínas antigas no subsolo",
        "mode": "dorian",
        "bpm": 108,
        "beats_per_bar": 4,
        "tags": ["village", "exploration", "layers"],
        "symbolic_prompt": (
            "Tema SNES 16-bit, 108 BPM, 4/4, Ré Dórico com passagens lídias na ponte. Três camadas "
            "sincronizadas de 8 compassos: exploration com harpa dedilhada e baixo quente; tension "
            "somando pizzicato e contramelodia de flauta; combat somando tímpanos e trompas no "
            "contratempo. Polifonia máxima total de 8 vozes."
        ),
        "neural_prompt": (
            "Warm 16-bit SNES JRPG coastal village theme at 108 BPM in D Dorian with Lydian bridge. "
            "Plucked harp, warm bass, soft sampled strings, flute countermelody, gentle timpani in the "
            "combat layer, 90s soft hardware echo, instrumental, loopable."
        ),
    },
    {
        "id": "genesis-cyberpunk",
        "title": "Fase cyberpunk 16-bit FM (Mega Drive YM2612)",
        "style": "genesis_16bit",
        "scene": "Rua neon noturna de uma metrópole cyberpunk",
        "mode": "minor",
        "bpm": 136,
        "beats_per_bar": 4,
        "tags": ["action", "fm", "cyberpunk"],
        "symbolic_prompt": (
            "Tema de fase Sega Genesis YM2612 FM, 136 BPM, Mi menor. Slap bass FM agressivo em "
            "semicolcheias sincopadas, lead de metais FM brilhante, sinos cintilantes, bateria DAC "
            "seca com sensação de snare com gate. Energia alta, ruas neon noturnas, instrumental, loop."
        ),
        "neural_prompt": (
            "16-bit Sega Genesis YM2612 FM synthesis action stage theme at 136 BPM in E minor. "
            "Aggressive funky syncopated FM slap bass, punchy brassy FM lead, shimmering bell arpeggios, "
            "crisp lo-fi 8-bit DAC drums with gated snare, nocturnal neon vibe, instrumental, loopable."
        ),
    },
    {
        "id": "orchestral-main-theme",
        "title": "Tema principal a partir de concept art (Lyria 3 Pro)",
        "style": "orchestral_theme",
        "scene": "Tema principal cinematográfico inspirado em concept art",
        "mode": "lydian",
        "bpm": 96,
        "beats_per_bar": 4,
        "tags": ["main-theme", "concept-art", "orchestral"],
        "symbolic_prompt": (
            "Tema principal instrumental de 2 minutos, 96 BPM, sensação de valsa em 3/4, Dó Lídio "
            "transitando para Lá menor. Estrutura: intro de 8 compassos com caixinha de música e pad; "
            "secção A de 16 compassos com cello e violão carregando um leitmotiv de 4 notas; secção B "
            "de 16 compassos com cordas de câmara, trompa em contramelodia e tímpano; ponte de 8 "
            "compassos com harpa. Sem vocais."
        ),
        "neural_prompt": (
            "Compose a 2-minute instrumental main theme inspired by game concept art. 96 BPM, 3/4 "
            "waltz-like feel in C Lydian transitioning to A minor. [Intro - 8 bars] solo music box and "
            "soft atmospheric pad; [Section A - 16 bars] intimate cello and acoustic guitar carrying a "
            "memorable 4-note leitmotif; [Section B - 16 bars] full warm chamber strings, French horn "
            "countermelody, subtle timpani swell; [Bridge - 8 bars] quiet harp reflection. No vocals."
        ),
    },
]


def load_prompt_library(style: str | None = None) -> list[dict[str, Any]]:
    """Lê ``assets/prompts/library.json`` com fallback embutido."""
    library: list[dict[str, Any]] = []
    path = Path(ASSETS_DIR) / "prompts" / "library.json"
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            prompts = data.get("prompts") if isinstance(data, dict) else data
            if isinstance(prompts, list) and prompts:
                library = [item for item in prompts if isinstance(item, dict)]
        except (OSError, json.JSONDecodeError):
            library = []
    if not library:
        library = [dict(item) for item in _FALLBACK_LIBRARY]
    if style:
        wanted = normalize_style(style)
        filtered = [item for item in library if normalize_style(str(item.get("style"))) == wanted]
        if filtered:
            library = filtered
    return library
