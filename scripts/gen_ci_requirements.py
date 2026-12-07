#!/usr/bin/env python3
"""Gera os requirements do CI com hashes SHA-256 fixados (OpenSSF Pinned-Dependencies).

Uso:
    python scripts/gen_ci_requirements.py

Produz:
    requirements-ci.txt        numpy==2.2.6 (runtime; Python 3.10–3.13)
    requirements-lint-ci.txt   ruff==0.17.6 (job de lint)

O CI instala com ``pip install --require-hashes -r <arquivo>``.
"""

from __future__ import annotations

import json
import re
import sys
import urllib.request
from pathlib import Path

NUMPY_VERSION = "2.2.6"
RUFF_VERSION = "0.17.6"
ROOT = Path(__file__).resolve().parents[1]

NUMPY_PLATFORMS = (
    "win_amd64",
    "manylinux_2_17_x86_64",
    "manylinux2014_x86_64",
    "macosx_11_0_arm64",
    "macosx_10_9_x86_64",
    "macosx_10_13_x86_64",
)
NUMPY_TAGS = re.compile(r"cp3(10|11|12|13|14)-")
RUFF_PLATFORMS = ("win_amd64", "manylinux", "macosx")


def _pypi(project: str, version: str) -> dict:
    url = f"https://pypi.org/pypi/{project}/{version}/json"
    with urllib.request.urlopen(url, timeout=60) as response:  # noqa: S310 - URL fixa do PyPI
        return json.load(response)


def numpy_hashes(version: str) -> list[str]:
    data = _pypi("numpy", version)
    hashes: set[str] = set()
    for item in data.get("urls", []):
        filename = item["filename"]
        if filename.endswith(".tar.gz"):
            hashes.add(item["digests"]["sha256"])
            continue
        if not filename.endswith(".whl") or not NUMPY_TAGS.search(filename):
            continue
        if any(platform in filename for platform in NUMPY_PLATFORMS):
            hashes.add(item["digests"]["sha256"])
    return sorted(hashes)


def ruff_hashes(version: str) -> list[str]:
    data = _pypi("ruff", version)
    hashes: set[str] = set()
    for item in data.get("urls", []):
        filename = item["filename"]
        if filename.endswith(".tar.gz"):
            hashes.add(item["digests"]["sha256"])
        elif filename.endswith(".whl") and any(platform in filename for platform in RUFF_PLATFORMS):
            hashes.add(item["digests"]["sha256"])
    return sorted(hashes)


def render(header: list[str], package: str, version: str, hashes: list[str]) -> str:
    lines = [*header, f"{package}=={version} \\"]
    for index, digest in enumerate(hashes):
        suffix = "" if index == len(hashes) - 1 else " \\"
        lines.append(f"    --hash=sha256:{digest}{suffix}")
    return "\n".join(lines) + "\n"


def main() -> int:
    numpy = numpy_hashes(NUMPY_VERSION)
    ruff = ruff_hashes(RUFF_VERSION)
    if not numpy or not ruff:
        print("Erro: não foi possível obter hashes no PyPI — Solução: verifique rede/versões", file=sys.stderr)
        return 3
    (ROOT / "requirements-ci.txt").write_text(
        render(
            [
                "# Dependências do CI fixadas por hash (Pinned-Dependencies do OpenSSF Scorecard).",
                "# Gerar novamente: python scripts/gen_ci_requirements.py",
            ],
            "numpy",
            NUMPY_VERSION,
            numpy,
        ),
        encoding="utf-8",
    )
    (ROOT / "requirements-lint-ci.txt").write_text(
        render(
            [
                "# Ruff do job de lint fixado por hash.",
                "# Gerar novamente: python scripts/gen_ci_requirements.py",
            ],
            "ruff",
            RUFF_VERSION,
            ruff,
        ),
        encoding="utf-8",
    )
    print(f"requirements-ci.txt: numpy=={NUMPY_VERSION} ({len(numpy)} hashes)")
    print(f"requirements-lint-ci.txt: ruff=={RUFF_VERSION} ({len(ruff)} hashes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
