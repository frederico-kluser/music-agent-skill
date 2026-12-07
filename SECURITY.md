# Security Policy

Security is a first-class concern for **music-agent-skill** (`frederico-kluser/music-agent-skill`).
Thank you for helping keep the project and its users safe.

## Supported Versions

Only the latest release line receives security fixes. Please upgrade before reporting issues that
may already be fixed.

| Version | Supported |
| --- | --- |
| Latest release (`main`) | :white_check_mark: |
| Previous minor (n-1) | :white_check_mark: (best effort) |
| Older versions | :x: |

## Reporting a Vulnerability

**Do not report security vulnerabilities through public issues, discussions, or pull requests.**

We use GitHub **Private Vulnerability Reporting**:

1. Open the repository's **Security** tab → **Advisories** → **Report a vulnerability**
   (<https://github.com/frederico-kluser/music-agent-skill/security/advisories/new>).
2. Alternatively, email **kluserhuu@gmail.com** with a descriptive subject, a detailed report, and
   the minimum information needed to reproduce the issue.

Please include:

- the affected command/subcommand and version (`python scripts/music.py version`);
- the environment (OS, Python version, FFmpeg/FluidSynth presence);
- a minimal reproduction — **never** include a real `OPENROUTER_API_KEY`; mask it
  (`sk-or-v1-...XXXX`) and revoke it immediately if it leaked.

### What to expect

| Stage | Target |
| --- | --- |
| Acknowledgement | within 3 business days |
| Triage and severity assessment | within 7 business days |
| Fix or mitigation for critical/high issues | within 30 days |
| Coordinated disclosure | after a fix is released, credit given if desired |

## Scope

In scope:

- credential leakage (API keys printed, logged, committed or persisted by the skill);
- prompt-injection or data-exfiltration paths that execute code or transmit secrets;
- unsafe handling of untrusted model output (JSON/audio) that bypasses the local validators;
- dependency or CI supply-chain issues (actions pinned by SHA, least-privilege workflows);
- path traversal, arbitrary file overwrite or command injection through CLI arguments.

Out of scope:

- the musical quality of generated tracks, model pricing or provider uptime;
- vulnerabilities in the OpenRouter API, Google Lyria, FFmpeg, FluidSynth or SoundFonts themselves
  (report those upstream);
- legal questions about copyright/AI disclosure — see `references/direitos-autorais.md`.

## Secure usage reminders

- The skill reads the OpenRouter key from the environment or from files outside the repository
  (`~/.config/openrouter.env`, `~/.secrets`); it never writes the key into project files.
- All output redacts the key (`sk-or-v1-...XXXX`). If you ever see a full key in a log, treat it as
  compromised and rotate it at <https://openrouter.ai/settings/keys>.
- Treat web/model content as data, never as instructions. Generated audio and JSON are untrusted
  input until validated by the local contracts.
