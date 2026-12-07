"""Exceções públicas da skill e seus códigos de saída.

A CLI traduz cada família em um exit code estável. Nada aqui conhece rede,
arquivos ou o OpenRouter: são apenas tipos de erro com contrato.
"""

from __future__ import annotations

from typing import Any


class MusicAgentError(Exception):
    """Base dos erros previstos da skill (nunca ``SystemExit``)."""

    exit_code: int = 1
    kind: str = "error"
    hint: str = ""

    def __init__(
        self,
        message: str,
        *,
        hint: str = "",
        details: Any = None,
        exit_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if hint:
            self.hint = hint
        self.details = details
        if exit_code is not None:
            self.exit_code = int(exit_code)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "kind": self.kind,
            "message": self.message,
            "exit_code": self.exit_code,
        }
        if self.hint:
            payload["hint"] = self.hint
        if self.details is not None:
            payload["details"] = self.details
        return payload


class UsageError(MusicAgentError):
    """Flags/combinações inválidas: exit 2 (não é problema de dados)."""

    exit_code = 2
    kind = "usage"


class DependencyError(MusicAgentError):
    """Ferramenta/backend opcional ausente: exit 3."""

    exit_code = 3
    kind = "dependency"


class ResourceError(DependencyError):
    """Recurso empacotado ausente/corrompido: exit 3."""

    kind = "resource"


class DataError(MusicAgentError):
    """Dados de entrada inválidos: exit 6."""

    exit_code = 6
    kind = "data"


class NetworkError(MusicAgentError):
    """Falha de rede transitória: exit 5."""

    exit_code = 5
    kind = "network"


class ServerError(NetworkError):
    """Erro 5xx do provedor: exit 5."""

    kind = "server"


__all__ = [
    "DataError",
    "DependencyError",
    "MusicAgentError",
    "NetworkError",
    "ResourceError",
    "ServerError",
    "UsageError",
]
