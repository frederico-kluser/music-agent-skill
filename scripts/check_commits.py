#!/usr/bin/env python3
"""Valida mensagens de commit de um PR/push (Conventional Commits).

Diferente do heredoc antigo, este script **falha quando não consegue determinar
o intervalo** (clone raso, fetch negado, ref inexistente). Um intervalo
realmente vazio é aceito apenas após `git log` bem-sucedido.

Uso:
    python scripts/check_commits.py --event pull_request --base main
    python scripts/check_commits.py --event push --before <sha>
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys

HEADER = re.compile(
    r"^(feat|fix|docs|style|refactor|perf|test|build|ci|chore|revert)(\([^)]*\))?!?: .+"
)
SKIP = re.compile(r'^(Merge |Revert "|Reapply "|fixup!|squash!|Initial commit)')
MAX_LENGTH = 72
ZERO_SHA = "0" * 40


def run_git(args: list[str], *, check: bool = True) -> subprocess.CompletedProcess:
    result = subprocess.run(
        ["git", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if check and result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()[:800]
        raise RuntimeError(f"git {' '.join(args)} falhou: {detail}")
    return result


def determine_range(event: str, base: str | None, before: str | None) -> str:
    if event == "pull_request":
        if not base:
            raise RuntimeError("evento pull_request sem base (github.base_ref)")
        fetch = run_git(
            ["fetch", "--quiet", "origin", f"+refs/heads/{base}:refs/remotes/origin/{base}"],
            check=False,
        )
        if fetch.returncode != 0:
            detail = (fetch.stderr or fetch.stdout or "").strip()[:500]
            raise RuntimeError(f"não foi possível buscar origin/{base}: {detail}")
        return f"origin/{base}..HEAD"
    if before and set(before) != {"0"}:
        return f"{before}..HEAD"
    # Sem before utilizável: compara com o primeiro pai disponível, mas falha se
    # não houver histórico suficiente.
    count = run_git(["rev-list", "--count", "HEAD"], check=False)
    if count.returncode != 0:
        raise RuntimeError("repositório sem histórico verificável")
    if int((count.stdout or "0").strip() or 0) < 2:
        raise RuntimeError("histórico raso demais para calcular o intervalo do push")
    return "HEAD~1..HEAD"


def validate_messages(messages: list[str]) -> list[str]:
    problems: list[str] = []
    for raw in messages:
        line = raw.strip()
        if not line or SKIP.match(line):
            continue
        message = re.sub(r"\s+\(#\d+\)$", "", line)
        if not HEADER.match(message):
            problems.append(f"fora de Conventional Commits: {line}")
        elif len(message) > MAX_LENGTH:
            problems.append(f"mensagem com {len(message)} > {MAX_LENGTH} chars: {line}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Valida commits convencionais em um intervalo")
    parser.add_argument("--event", default="push", choices=["push", "pull_request"])
    parser.add_argument("--base", default=None)
    parser.add_argument("--before", default=None)
    args = parser.parse_args(argv)
    try:
        revision = determine_range(args.event, args.base, args.before)
        log = run_git(["log", "--pretty=tformat:%s", revision])
    except RuntimeError as exc:
        print(f"Erro: {exc} — Solução: garanta fetch-depth: 0 e refs válidas no checkout.", file=sys.stderr)
        return 1
    messages = (log.stdout or "").splitlines()
    problems = validate_messages(messages)
    for problem in problems:
        print(f"Erro: {problem} — Solução: reescreva a mensagem no formato tipo(escopo): descrição.", file=sys.stderr)
    if problems:
        return 1
    print(f"Commits convencionais OK ({len(messages)} mensagem(ns) no intervalo {revision}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
