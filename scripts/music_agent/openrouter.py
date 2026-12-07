"""Cliente do OpenRouter: chave, orçamento, retries, structured outputs e áudio.

Garantias que este módulo implementa:

* a descoberta de chave é **preguiçosa** e respeita a precedência: uma variável
  explícita nunca é substituída por um arquivo inferior, e fontes inferiores só
  são lidas se as anteriores não existirem/falharem;
* a chave nunca aparece em mensagens, logs, manifests ou resumos de payload;
* o orçamento é **admitido antes de cada POST** — não é um alarme depois da
  cobrança. Custo sem `usage.cost` é contabilizado como desconhecido/estimado,
  não como zero;
* reparação de JSON reenvia a conversa **atualizada** (resposta anterior + erro);
* erros terminais (401/403/402/404/413) não são mascarados por fallback nem por
  troca de estratégia;
* o stream neural só vira arquivo quando a mensagem de conclusão chegou e o
  áudio passou na validação de formato.
"""

from __future__ import annotations

import base64
import binascii
import json
import math
import os
import re
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator

from . import APP_TITLE, APP_URL, OPENROUTER_BASE, mask_secret
from .schemas import SchemaError, parse_json_content

_KEY_RE = re.compile(r"sk-or-v1-[A-Za-z0-9]{40,}")
_ASSIGN_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.+?)\s*$")
_BASE64_RE = re.compile(r"[A-Za-z0-9+/]{200,}={0,2}")
_BEARER_RE = re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]+")

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_DEPENDENCY = 3
EXIT_AUTH = 4
EXIT_NETWORK = 5
EXIT_DATA = 6

#: Origens HTTPS para as quais a chave descoberta pode ir.
TRUSTED_HOSTS = ("openrouter.ai", "api.openrouter.ai")

#: Tamanho máximo de imagem efetivamente enviada (data URI cresce ~33%).
MAX_IMAGE_BYTES = 8 * 1024 * 1024

#: Tamanho máximo de áudio aceito pelo crítico (base64 infla ~33%).
MAX_CRITIC_AUDIO_BYTES = 12 * 1024 * 1024

#: Requisições HTTP de um único chat_structured (orçamento explícito de POSTs).
STRUCTURED_MAX_POSTS = 7


# ---------------------------------------------------------------------------
# Erros
# ---------------------------------------------------------------------------


class OpenRouterError(RuntimeError):
    """Erro de API/cliente com metadados e dica de solução."""

    kind = "api"
    exit_code = EXIT_NETWORK

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        code: str | None = None,
        retryable: bool = False,
        hint: str = "",
        retry_after: float | None = None,
    ):
        super().__init__(message)
        self.status = status
        self.code = code
        self.retryable = retryable
        self.hint = hint
        self.retry_after = retry_after

    def user_message(self) -> str:
        text = f"Erro: {self}"
        if self.hint:
            text += f" — Solução: {self.hint}"
        return text


class AuthError(OpenRouterError):
    kind = "auth"
    exit_code = EXIT_AUTH


class BudgetError(OpenRouterError):
    kind = "budget"
    exit_code = EXIT_AUTH


class NotFoundError(OpenRouterError):
    kind = "not_found"
    exit_code = EXIT_DATA


class PayloadError(OpenRouterError):
    kind = "payload"
    exit_code = EXIT_DATA


class NetworkError(OpenRouterError):
    kind = "network"
    exit_code = EXIT_NETWORK


class AudioGenerationError(OpenRouterError):
    kind = "audio"
    exit_code = EXIT_DATA


class DryRunError(OpenRouterError):
    kind = "dry_run"
    exit_code = EXIT_OK


# ---------------------------------------------------------------------------
# Chave: descoberta preguiçosa e validação
# ---------------------------------------------------------------------------


@dataclass
class KeyInfo:
    key: str = field(repr=False)
    source: str = ""

    @property
    def masked(self) -> str:
        return mask_secret(self.key)

    def to_public(self) -> dict[str, str]:
        return {"masked": self.masked, "source": self.source}


def _read_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return values
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        match = _ASSIGN_RE.match(line)
        if not match:
            continue
        name, raw = match.group(1), match.group(2).strip()
        if raw[:1] in ("'", '"') and raw[-1:] == raw[:1]:
            raw = raw[1:-1]
        values[name] = raw
    return values


def _iter_candidate_sources() -> Iterator[tuple[str, str]]:
    """Gera ``(origem, chave)`` em ordem de prioridade, **sem** materializar tudo.

    Fontes explícitas (variáveis/caminho informado) vêm primeiro. Arquivos de
    configuração e varreduras de texto só são lidos se as anteriores não
    existirem — a chave explícita nunca é substituída por uma descoberta.
    """
    explicit: list[tuple[str, str]] = []
    for env_name in ("OPENROUTER_API_KEY", "OPENROUTER_KEY"):
        value = os.environ.get(env_name)
        if value:
            explicit.append((f"env:{env_name}", value))
    key_file = os.environ.get("OPENROUTER_KEY_FILE")
    file_missing = False
    if key_file:
        path = Path(key_file).expanduser()
        if path.is_file():
            text = path.read_text(encoding="utf-8", errors="ignore")
            match = _KEY_RE.search(text)
            if match:
                explicit.append((f"file:{path}", match.group(0)))
        else:
            file_missing = True
    for source, value in explicit:
        normalized = _normalize_key(value)
        if normalized:
            yield source, normalized
    if explicit or file_missing:
        return

    seen_paths: set[Path] = set()
    for directory in [Path.cwd(), *Path.cwd().parents]:
        dotenv = directory / ".env"
        if not dotenv.is_file() or dotenv in seen_paths:
            continue
        seen_paths.add(dotenv)
        values = _read_env_file(dotenv)
        for name in ("OPENROUTER_API_KEY", "OPENROUTER_KEY"):
            normalized = _normalize_key(values.get(name))
            if normalized:
                yield f"dotenv:{dotenv}", normalized
        if not any(values.get(name) for name in ("OPENROUTER_API_KEY", "OPENROUTER_KEY")):
            # Só procura ocorrências livres se o arquivo não declara a variável.
            for match in _KEY_RE.finditer(dotenv.read_text(encoding="utf-8", errors="ignore")):
                yield f"scan:{dotenv}", match.group(0)

    locations = [
        (Path.home() / ".config" / "openrouter.env", "config"),
        (Path.home() / ".config" / "openrouter-agent-skill" / "credentials.env", "config"),
        (Path.home() / ".openrouter.env", "config"),
        (Path.home() / ".secrets", "secrets"),
    ]
    for path, kind in locations:
        if not path.is_file() or path in seen_paths:
            continue
        seen_paths.add(path)
        values = _read_env_file(path)
        found_named = False
        for name in ("OPENROUTER_API_KEY", "OPENROUTER_KEY", "SOD_OPENROUTER_KEY"):
            normalized = _normalize_key(values.get(name))
            if normalized:
                found_named = True
                yield f"{kind}:{path.name}:{name}", normalized
        if found_named:
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for match in _KEY_RE.finditer(text):
            yield f"scan:{path.name}", match.group(0)


def _candidate_sources() -> list[tuple[str, str | None]]:
    """Compatibilidade/diagnóstico: lista materializada (não use para descoberta)."""
    return [(source, value) for source, value in _iter_candidate_sources()]


def _normalize_key(value: str | None) -> str | None:
    if not value:
        return None
    value = value.strip().strip("'\"")
    if not _KEY_RE.fullmatch(value):
        return None
    return value


@dataclass
class KeyResolution:
    info: KeyInfo | None
    tried: list[dict[str, Any]]
    problem: str = ""
    network_error: bool = False

    @property
    def ok(self) -> bool:
        return self.info is not None


def resolve_api_key(*, validate: bool = True, timeout: float = 10.0) -> KeyResolution:
    """Descobre a chave; com ``validate`` testa a primeira fonte até uma válida.

    Com ``validate=False`` só a primeira candidata é lida (não toca nas fontes
    inferiores). Com ``validate=True``, falha de credencial tenta a próxima fonte
    descoberta; falha de rede interrompe e é classificada como indisponibilidade,
    nunca como chave inválida.
    """
    tried: list[dict[str, Any]] = []
    explicit_seen = False
    try:
        for candidate_source, key in _iter_candidate_sources():
            if not explicit_seen:
                explicit_seen = candidate_source.startswith(("env:", "file:"))
            if not validate:
                return KeyResolution(KeyInfo(key=key, source=candidate_source), tried)
            try:
                info = _raw_get_key_info(key, timeout=timeout)
            except AuthError as exc:
                tried.append(
                    {"source": candidate_source, "masked": mask_secret(key), "ok": False, "error": str(exc)[:180]}
                )
                if explicit_seen:
                    return KeyResolution(
                        None,
                        tried,
                        "a credencial explícita foi recusada pelo OpenRouter; "
                        "a skill não procura chaves em arquivos inferiores",
                    )
                continue
            except NetworkError as exc:
                tried.append(
                    {"source": candidate_source, "masked": mask_secret(key), "ok": False, "error": str(exc)[:180]}
                )
                return KeyResolution(
                    None,
                    tried,
                    "não foi possível validar a chave OpenRouter (falha de rede/timeout); "
                    "a chave pode estar correta",
                    network_error=True,
                )
            tried.append(
                {
                    "source": candidate_source,
                    "masked": mask_secret(key),
                    "ok": True,
                    "is_free_tier": info.get("is_free_tier"),
                    "usage": info.get("usage"),
                }
            )
            return KeyResolution(KeyInfo(key=key, source=candidate_source), tried)
    except Exception as exc:  # leitura de arquivo/ambiente
        return KeyResolution(None, tried, f"falha ao descobrir a chave: {exc}")
    if tried:
        problem = (
            "nenhuma chave OpenRouter válida encontrada (viu variáveis de ambiente, .env, "
            "~/.config/openrouter.env e ~/.secrets)"
        )
    else:
        problem = "nenhuma chave OpenRouter encontrada"
    return KeyResolution(None, tried, problem)


def _redact_text(text: str, key: str | None = None) -> str:
    """Remove chave, cabeçalhos e blobs base64 de qualquer texto público."""
    value = str(text or "")
    if key:
        value = value.replace(key, "<redacted>")
    value = _KEY_RE.sub("<redacted>", value)
    value = _BEARER_RE.sub("Bearer <redacted>", value)
    value = _BASE64_RE.sub("<base64 omitido>", value)
    return value


def _raw_get_key_info(key: str, *, timeout: float = 10.0) -> dict[str, Any]:
    request = urllib.request.Request(
        f"{OPENROUTER_BASE}/key",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = _redact_text(exc.read().decode("utf-8", "replace")[:400], key)
        except Exception:
            # corpo de erro ilegível: a mensagem HTTP continua suficiente
            pass
        if exc.code in (401, 403):
            raise AuthError(
                f"chave inválida ou revogada (HTTP {exc.code})" + (f": {detail}" if detail else ""),
                status=exc.code,
                hint="crie outra em https://openrouter.ai/keys",
            ) from exc
        if exc.code == 429 or exc.code >= 500:
            raise NetworkError(
                f"OpenRouter indisponível ao validar a chave (HTTP {exc.code})",
                status=exc.code,
                retryable=True,
                hint="tente mais tarde; a chave pode estar correta",
            ) from exc
        raise OpenRouterError(
            f"falha ao validar chave (HTTP {exc.code})", status=exc.code
        ) from exc
    except (socket.timeout, TimeoutError) as exc:
        raise NetworkError(
            f"timeout ao validar a chave após {timeout:.0f}s",
            hint="verifique a conexão/DNS/proxy",
            retryable=True,
        ) from exc
    except Exception as exc:  # rede
        raise NetworkError(f"falha de rede ao validar a chave: {exc}", hint="verifique a conexão") from exc
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise NetworkError("resposta não-JSON ao validar a chave") from exc
    if not isinstance(payload, dict):
        raise NetworkError("resposta inesperada ao validar a chave")
    if payload.get("error"):
        error = payload.get("error") or {}
        code = error.get("code")
        if code in (401, 403):
            raise AuthError("chave recusada pelo OpenRouter", status=int(code), code=str(code))
        raise NetworkError(f"OpenRouter recusou a validação: {error}", retryable=False)
    data = payload.get("data", payload)
    if not isinstance(data, dict):
        raise NetworkError("resposta de /key sem objeto de dados")
    return data


# ---------------------------------------------------------------------------
# Métricas de uso
# ---------------------------------------------------------------------------


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0
    calls: int = 0
    unverified_calls: int = 0
    assumed_usd: float = 0.0
    estimated_cost_usd: float = 0.0
    overage_usd: float = 0.0

    def add(
        self,
        usage: dict[str, Any] | None,
        *,
        estimated_cost: float | None = None,
    ) -> None:
        usage = usage or {}
        self.prompt_tokens += int(usage.get("prompt_tokens") or 0)
        self.completion_tokens += int(usage.get("completion_tokens") or 0)
        self.total_tokens += int(usage.get("total_tokens") or 0)
        self.calls += 1
        cost = usage.get("cost")
        known = False
        if cost is not None:
            try:
                value = float(cost)
                if math.isfinite(value) and value >= 0:
                    self.cost_usd += value
                    known = True
            except (TypeError, ValueError):
                known = False
        if not known:
            self.unverified_calls += 1
            if estimated_cost is not None and math.isfinite(float(estimated_cost)):
                self.assumed_usd += float(estimated_cost)
        if estimated_cost is not None and math.isfinite(float(estimated_cost)):
            self.estimated_cost_usd += float(estimated_cost)

    @property
    def committed_usd(self) -> float:
        """Custo observado + estimativa reservada para chamadas sem custo informado."""
        return self.cost_usd + self.assumed_usd

    def to_dict(self) -> dict[str, Any]:
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "cost_usd": round(self.cost_usd, 8),
            "assumed_usd": round(self.assumed_usd, 8),
            "committed_usd": round(self.committed_usd, 8),
            "calls": self.calls,
            "unverified_calls": self.unverified_calls,
            "estimated_cost_usd": round(self.estimated_cost_usd, 8),
            "cost_known": self.unverified_calls == 0,
        }


# ---------------------------------------------------------------------------
# Cliente
# ---------------------------------------------------------------------------


class OpenRouterClient:
    """Cliente síncrono mínimo, sem SDK, com observabilidade de custo."""

    def __init__(
        self,
        key_info: KeyInfo | None = None,
        *,
        base_url: str | None = None,
        timeout: float = 120.0,
        max_retries: int = 3,
        dry_run: bool = False,
        budget_usd: float | None = None,
        verbose: bool = False,
        allow_insecure_base_url: bool = False,
        price_estimator: Callable[[dict[str, Any]], float | None] | None = None,
    ):
        self.base_url = (base_url or OPENROUTER_BASE).rstrip("/")
        self.key_info_data: KeyInfo | None = key_info
        self._auto_discovered = key_info is None and not dry_run
        if not dry_run and key_info is None:
            resolution = resolve_api_key(validate=True)
            if not resolution.ok:
                if resolution.network_error:
                    raise NetworkError(
                        resolution.problem,
                        hint="verifique a conexão/DNS/proxy; ou use --offline",
                    )
                raise AuthError(
                    resolution.problem,
                    hint="defina OPENROUTER_API_KEY ou salve a chave em ~/.config/openrouter.env",
                )
            self.key_info_data = resolution.info
        self._validate_endpoint_scope(allow_insecure_base_url=allow_insecure_base_url)
        if budget_usd is not None:
            if isinstance(budget_usd, bool) or not isinstance(budget_usd, (int, float)):
                raise BudgetError(f"orçamento inválido: {budget_usd!r}", exit_code=EXIT_USAGE)
            if not math.isfinite(float(budget_usd)) or float(budget_usd) < 0:
                raise BudgetError(
                    f"orçamento deve ser um número finito >= 0 (recebido {budget_usd!r})",
                    hint="use --budget-usd 0.50",
                )
            budget_usd = float(budget_usd)
        self.timeout = float(timeout)
        self.max_retries = max(1, int(max_retries))
        self.dry_run = bool(dry_run)
        self.budget_usd = budget_usd
        self.verbose = verbose
        self._price_estimator = price_estimator
        self.usage = Usage()
        self.last_meta: dict[str, Any] = {}
        self.blocked_reason = ""

    def _validate_endpoint_scope(self, *, allow_insecure_base_url: bool) -> None:
        """Chave descoberta automaticamente só vai para origem HTTPS de confiança."""
        parsed = urllib.parse.urlparse(self.base_url)
        local = parsed.hostname in ("127.0.0.1", "localhost", "::1")
        if allow_insecure_base_url or os.environ.get("MUSIC_AGENT_ALLOW_INSECURE_BASE_URL") == "1":
            return
        if parsed.scheme != "https":
            if local:
                return
            raise AuthError(
                f"base URL não-HTTPS recusada: {self.base_url}",
                hint="use https://openrouter.ai/api/v1; endpoints de teste devem passar a credencial explicitamente",
            )
        if self._auto_discovered and parsed.hostname not in TRUSTED_HOSTS:
            raise AuthError(
                f"a chave descoberta automaticamente não pode ser enviada para {parsed.hostname!r}",
                hint="passe uma credencial explícita para testes ou defina MUSIC_AGENT_ALLOW_INSECURE_BASE_URL=1",
            )

    # -- infraestrutura -----------------------------------------------------

    @property
    def key(self) -> str:
        if not self.key_info_data:
            raise AuthError("cliente sem chave", hint="defina OPENROUTER_API_KEY")
        return self.key_info_data.key

    def key_public(self) -> dict[str, Any]:
        return {
            "key": self.key_info_data.to_public() if self.key_info_data else None,
            "usage": self.usage.to_dict(),
        }

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.key}",
            "Content-Type": "application/json",
            "HTTP-Referer": APP_URL,
            "X-OpenRouter-Title": APP_TITLE,
            "X-OpenRouter-Categories": "creative,music",
        }

    def _log(self, message: str) -> None:
        if self.verbose:
            print(f"[openrouter] {_redact_text(message, self._maybe_key())}", file=os.sys.stderr)

    def _maybe_key(self) -> str | None:
        try:
            return self.key
        except AuthError:
            return None

    def redact(self, text: str) -> str:
        return _redact_text(text, self._maybe_key())

    # -- orçamento ----------------------------------------------------------

    def remaining_budget(self) -> float | None:
        if self.budget_usd is None:
            return None
        return max(0.0, float(self.budget_usd) - self.usage.committed_usd)

    def _estimate_payload(self, payload: dict[str, Any]) -> float | None:
        """Estimativa conservadora do custo máximo desta chamada, em USD.

        Modelos por geração usam o preço fixo. Modelos por token usam o texto
        serializado (aprox. 3,5 caracteres/token) + ``max_tokens`` no preço de
        saída, que é o limite superior. Preço desconhecido -> ``None`` (bloqueia
        chamada com teto).
        """
        if self.budget_usd is None:
            return None
        if self._price_estimator is not None:
            try:
                return self._price_estimator(payload)
            except Exception:
                return None
        model_id = str(payload.get("model") or "")
        from . import catalog

        cached = catalog.load_catalog_cache() or {}
        index = catalog.catalog_index(cached.get("models") or [])
        info = index.get(model_id)
        billing = catalog.model_billing(model_id, info)
        if billing["kind"] == "per_request":
            return float(billing["usd"])
        if billing["kind"] == "per_token":
            serialized = json.dumps(payload.get("messages") or [], ensure_ascii=False, default=str)
            prompt_tokens = int(math.ceil(len(serialized) / 3.5)) + 32
            completion_tokens = int(payload.get("max_tokens") or 1024) + 16
            estimate = catalog.estimate_text_cost(
                model_id,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                model=info,
            )
            return estimate
        return None

    def check_budget(self, estimated_cost: float | None = None) -> None:
        """Admite (ou recusa) a próxima chamada paga **antes** de enviá-la."""
        if self.budget_usd is None:
            return
        budget = float(self.budget_usd)
        if not math.isfinite(budget) or budget < 0:
            raise BudgetError(f"orçamento inválido: {budget!r}")
        remaining = self.remaining_budget() or 0.0
        if remaining <= 1e-12:
            raise BudgetError(
                f"orçamento de US$ {budget:.4f} já comprometido "
                f"(observado US$ {self.usage.cost_usd:.4f}, "
                f"estimado US$ {self.usage.assumed_usd:.4f})",
                hint="aumente --budget-usd ou reduza --max-revisions",
            )
        if estimated_cost is None:
            # Sem forma de delimitar o custo máximo: recusar é mais seguro do que
            # gastar e reclamar depois.
            raise BudgetError(
                "não é possível estimar o custo desta chamada com o catálogo de preços",
                hint="use um modelo conhecido, --dry-run ou remova --budget-usd para consultar preços",
            )
        if float(estimated_cost) > remaining + 1e-9:
            raise BudgetError(
                f"custo máximo estimado US$ {float(estimated_cost):.4f} > restante US$ {remaining:.4f}",
                hint="aumente --budget-usd ou escolha um modelo mais barato (models --role budget)",
            )

    def _record_usage(self, usage: dict[str, Any] | None, estimated_cost: float | None) -> None:
        self.usage.add(usage, estimated_cost=estimated_cost)
        if self.budget_usd is not None and self.usage.committed_usd > float(self.budget_usd) + 1e-9:
            self.usage.overage_usd = max(0.0, self.usage.committed_usd - float(self.budget_usd))
            self._log(
                f"custo observado/estimado excedeu o teto em US$ {self.usage.overage_usd:.4f}; "
                "novas chamadas serão recusadas"
            )

    # -- HTTP ---------------------------------------------------------------

    def _request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
        retries: int | None = None,
    ):
        url = path if path.startswith("http") else f"{self.base_url}{path}"
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        attempts = self.max_retries if retries is None else max(1, int(retries))
        last_error: Exception | None = None
        for attempt in range(1, attempts + 1):
            request = urllib.request.Request(url, data=body, headers=self._headers(), method=method)
            try:
                return urllib.request.urlopen(request, timeout=timeout or self.timeout)
            except urllib.error.HTTPError as exc:
                detail = ""
                try:
                    detail = exc.read().decode("utf-8", "replace")[:800]
                except Exception:
                    pass
                error = self._classify_http(exc.code, detail, exc.headers)
                if error.retryable and attempt < attempts:
                    delay = self._retry_delay(attempt, exc.headers)
                    self._log(f"HTTP {exc.code} (tentativa {attempt}/{attempts}); aguardando {delay:.1f}s")
                    time.sleep(delay)
                    last_error = error
                    continue
                raise error
            except (socket.timeout, TimeoutError):
                last_error = NetworkError(
                    f"timeout após {timeout or self.timeout:.0f}s", hint="aumente --timeout", retryable=True
                )
                if attempt < attempts:
                    time.sleep(self._retry_delay(attempt, None))
                    continue
                raise last_error
            except urllib.error.URLError as exc:
                last_error = NetworkError(
                    f"erro de rede: {exc.reason}", hint="verifique a conexão/DNS/proxy", retryable=True
                )
                if attempt < attempts:
                    time.sleep(self._retry_delay(attempt, None))
                    continue
                raise last_error
            except (ssl.SSLError, ConnectionError) as exc:  # pragma: no cover - raro
                last_error = NetworkError(f"conexão interrompida: {exc}", retryable=True)
                if attempt < attempts:
                    time.sleep(self._retry_delay(attempt, None))
                    continue
                raise last_error
        if last_error:
            raise last_error
        raise NetworkError("falha desconhecida na requisição")

    @staticmethod
    def _retry_delay(attempt: int, headers: Any) -> float:
        if headers is not None:
            retry_after = headers.get("Retry-After") or headers.get("retry-after")
            if retry_after:
                try:
                    return max(0.5, min(60.0, float(retry_after)))
                except (TypeError, ValueError):
                    pass
        return min(20.0, 1.5 * (2 ** (attempt - 1)) + 0.25 * attempt)

    def _classify_http(self, status: int, detail: str, headers: Any) -> OpenRouterError:
        message = detail
        code = None
        try:
            parsed = json.loads(detail)
            error = parsed.get("error") or {}
            message = error.get("message") or str(parsed)[:300]
            code = error.get("code")
        except (json.JSONDecodeError, AttributeError):
            message = detail[:300] or f"HTTP {status}"
        message = self.redact(str(message))
        retry_after = None
        if headers is not None:
            raw_retry = headers.get("Retry-After") or headers.get("retry-after")
            try:
                retry_after = float(raw_retry) if raw_retry is not None else None
            except (TypeError, ValueError):
                retry_after = None
        if status == 401:
            return AuthError(
                f"HTTP 401: {message}",
                status=status,
                code=code,
                hint="chave inválida/revogada; crie outra em https://openrouter.ai/keys",
            )
        if status == 402:
            return BudgetError(
                f"HTTP 402: {message}",
                status=status,
                code=code,
                hint="créditos insuficientes no OpenRouter; adicione saldo",
            )
        if status == 403:
            return AuthError(
                f"HTTP 403: {message}",
                status=status,
                code=code,
                hint="orçamento/permissão da chave; verifique os limites em openrouter.ai/settings/keys",
            )
        if status == 404:
            return NotFoundError(
                f"HTTP 404: {message}",
                status=status,
                code=code,
                hint="modelo/provider inexistente ou roteamento sem provider disponível",
            )
        if status == 413:
            return PayloadError(
                f"HTTP 413: {message}",
                status=status,
                code=code,
                hint="payload grande demais; o crítico usa um trecho MP3 comprimido",
            )
        if status == 429:
            return NetworkError(
                f"HTTP 429: {message}",
                status=status,
                code=code,
                retryable=True,
                retry_after=retry_after,
                hint="rate limit; aguarde ou troque de modelo",
            )
        if status >= 500:
            return NetworkError(
                f"HTTP {status}: {message}",
                status=status,
                code=code,
                retryable=True,
                retry_after=retry_after,
                hint="falha temporária do provider; tente novamente",
            )
        return OpenRouterError(f"HTTP {status}: {message}", status=status, code=code, hint="verifique o payload/modelo")

    def _classify_body_error(self, error: Any) -> OpenRouterError:
        if not isinstance(error, dict):
            return OpenRouterError(f"erro do provider: {self.redact(str(error))[:400]}")
        code = error.get("code")
        message = self.redact(str(error.get("message") or error)[:400])
        try:
            numeric = int(code) if code is not None else None
        except (TypeError, ValueError):
            numeric = None
        if numeric in (401, 403):
            return AuthError(f"erro do provider (HTTP {numeric}): {message}", status=numeric, code=str(code))
        if numeric == 402:
            return BudgetError(f"erro do provider (HTTP 402): {message}", status=numeric, code=str(code))
        if numeric == 404:
            return NotFoundError(f"erro do provider (HTTP 404): {message}", status=numeric, code=str(code))
        if numeric == 413:
            return PayloadError(f"erro do provider (HTTP 413): {message}", status=numeric, code=str(code))
        if numeric == 429:
            return NetworkError(
                f"erro do provider (HTTP 429): {message}", status=numeric, code=str(code), retryable=True
            )
        if numeric is not None and numeric >= 500:
            return NetworkError(
                f"erro do provider (HTTP {numeric}): {message}",
                status=numeric,
                code=str(code),
                retryable=True,
            )
        return OpenRouterError(f"erro do provider: {message}", status=numeric, code=str(code))

    def get_json(self, path: str, *, timeout: float | None = None) -> dict[str, Any]:
        response = self._request("GET", path, timeout=timeout, retries=2)
        with response:
            raw = response.read()
        try:
            return json.loads(raw.decode("utf-8", "replace"))
        except json.JSONDecodeError as exc:
            raise NetworkError(f"resposta não-JSON do OpenRouter: {exc}") from exc

    # -- informações de conta/catálogo --------------------------------------

    def key_info(self) -> dict[str, Any]:
        """Dados da conta para o autoteste (o atributo ficou em ``key_info_data``)."""
        data = self.get_json("/key")
        return data.get("data", data)

    def credits(self) -> dict[str, Any]:
        try:
            data = self.get_json("/credits")
            return {"available": True, **data.get("data", data)}
        except OpenRouterError as exc:
            return {"available": False, "error": self.redact(str(exc))}

    def models(self) -> list[dict[str, Any]]:
        data = self.get_json("/models")
        return list(data.get("data") or [])

    def model_endpoints(self, model: str) -> dict[str, Any]:
        encoded = urllib.parse.quote(model, safe="/")
        data = self.get_json(f"/models/{encoded}/endpoints")
        return data.get("data", data)

    # -- chat ---------------------------------------------------------------

    def chat(
        self,
        payload: dict[str, Any],
        *,
        timeout: float | None = None,
        retries: int | None = None,
        estimated_cost: float | None = None,
    ) -> dict[str, Any]:
        if self.dry_run:
            raise DryRunError("dry-run: requisição não enviada", hint=_summarize_payload(payload))
        estimate = estimated_cost if estimated_cost is not None else self._estimate_payload(payload)
        # Admissão financeira ANTES do POST.
        self.check_budget(estimate)
        started = time.time()
        response = self._request("POST", "/chat/completions", payload, timeout=timeout, retries=retries)
        with response:
            raw = response.read()
        try:
            data = json.loads(raw.decode("utf-8", "replace"))
        except json.JSONDecodeError as exc:
            raise NetworkError(f"resposta não-JSON: {exc}") from exc
        if isinstance(data, dict) and data.get("error"):
            raise self._classify_body_error(data["error"])
        usage = data.get("usage") or {}
        self._record_usage(usage, estimate)
        self.last_meta = {
            "model": data.get("model"),
            "provider": data.get("provider"),
            "usage": usage,
            "cost_usd": float(usage.get("cost") or 0.0) if _is_number(usage.get("cost")) else None,
            "cost_known": _is_number(usage.get("cost")),
            "estimated_cost_usd": estimate,
            "latency_seconds": round(time.time() - started, 2),
            "generation_id": str(data.get("id") or ""),
        }
        return data

    def chat_structured(
        self,
        model: str,
        messages: list[dict[str, Any]],
        schema: dict[str, Any],
        schema_name: str,
        *,
        max_tokens: int = 8192,
        temperature: float | None = None,
        validator: Callable[[dict[str, Any]], Any] | None = None,
        repair_attempts: int = 2,
        timeout: float = 240.0,
        extra_payload: dict[str, Any] | None = None,
        reasoning_effort: str | None = None,
        provider_require_parameters: bool = True,
    ) -> tuple[Any, dict[str, Any]]:
        """Pede JSON e devolve (validado, meta), com reparação e fallback de formato.

        Cada tentativa de reparação reenvia a conversa com a resposta anterior e
        o erro **daquela** tentativa. Erros terminais interrompem na hora; há um
        teto explícito de POSTs (``STRUCTURED_MAX_POSTS``).
        """
        strategies: list[dict[str, Any]] = [
            {
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {"name": schema_name, "strict": True, "schema": schema},
                },
                **({"provider": {"require_parameters": True}} if provider_require_parameters else {}),
            },
            {
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {"name": schema_name, "strict": True, "schema": schema},
                }
            },
            {"response_format": {"type": "json_object"}},
            {},
        ]
        original = list(messages)
        attempt_meta: list[dict[str, Any]] = []
        last_error: Exception | None = None
        posts = 0
        for strategy_index, strategy in enumerate(strategies):
            conversation = list(original)
            for repair in range(int(repair_attempts) + 1):
                if posts >= STRUCTURED_MAX_POSTS:
                    break
                payload: dict[str, Any] = {
                    "model": model,
                    "messages": conversation,
                    "max_tokens": int(max_tokens),
                }
                if temperature is not None:
                    payload["temperature"] = float(temperature)
                if reasoning_effort:
                    payload["reasoning"] = {"effort": reasoning_effort}
                payload.update(strategy)
                if extra_payload:
                    payload.update(extra_payload)
                estimate = self._estimate_payload(payload)
                posts += 1
                try:
                    data = self.chat(payload, timeout=timeout, retries=1, estimated_cost=estimate)
                except BudgetError:
                    raise
                except (AuthError, NotFoundError, PayloadError) as exc:
                    # Terminal: não trocar formato nem reparar.
                    attempt_meta.append(
                        {"strategy": strategy_index, "repair": repair, "error": self.redact(str(exc))[:200]}
                    )
                    raise
                except OpenRouterError as exc:
                    last_error = exc
                    attempt_meta.append(
                        {"strategy": strategy_index, "repair": repair, "error": self.redact(str(exc))[:200]}
                    )
                    if exc.retryable and repair < int(repair_attempts):
                        delay = exc.retry_after or min(10.0, 1.5 * (repair + 1))
                        time.sleep(min(30.0, delay))
                        continue
                    break
                content = (data.get("choices") or [{}])[0].get("message", {}).get("content")
                try:
                    parsed = parse_json_content(content)
                except SchemaError as exc:
                    last_error = exc
                    attempt_meta.append(
                        {"strategy": strategy_index, "repair": repair, "error": "JSON inválido/ausente"}
                    )
                    conversation = conversation + [
                        {"role": "assistant", "content": str(content or "")[:2000]},
                        {
                            "role": "user",
                            "content": (
                                "A resposta anterior não continha JSON válido. Corrija e responda "
                                "APENAS com um objeto JSON que respeite o schema, sem markdown."
                            ),
                        },
                    ]
                    continue
                if validator is not None:
                    try:
                        validated = validator(parsed)
                    except Exception as exc:  # validação local
                        last_error = exc
                        attempt_meta.append(
                            {
                                "strategy": strategy_index,
                                "repair": repair,
                                "error": f"schema: {self.redact(str(exc))[:240]}",
                            }
                        )
                        conversation = conversation + [
                            {"role": "assistant", "content": json.dumps(parsed, ensure_ascii=False)[:4000]},
                            {
                                "role": "user",
                                "content": (
                                    "O JSON anterior viola o contrato: "
                                    f"{self.redact(str(exc))[:600]}. Corrija apenas o necessário e "
                                    "devolva o JSON completo e válido, sem markdown."
                                ),
                            },
                        ]
                        continue
                    meta = dict(self.last_meta)
                    meta["attempts"] = attempt_meta
                    meta["strategy"] = strategy_index
                    meta["posts"] = posts
                    return validated, meta
                meta = dict(self.last_meta)
                meta["attempts"] = attempt_meta
                meta["strategy"] = strategy_index
                meta["posts"] = posts
                return parsed, meta
            if posts >= STRUCTURED_MAX_POSTS:
                break
        raise OpenRouterError(
            f"structured output falhou para {model}: {last_error}",
            hint="troque de modelo (use models --role) ou reduza o schema",
        )

    # -- geração musical (Lyria 3) ------------------------------------------

    def generate_music(
        self,
        prompt: str,
        model: str,
        out_stem: str | Path,
        *,
        image_path: str | Path | None = None,
        audio_format: str = "mp3",
        max_retries: int = 3,
        timeout: float = 300.0,
    ) -> dict[str, Any]:
        """Gera música via Lyria 3 (streaming SSE com áudio base64)."""
        if self.dry_run:
            raise DryRunError(
                "dry-run: geração neural não enviada",
                hint=f"model={model} prompt={prompt[:120]!r}",
            )
        content: Any = prompt
        if image_path:
            path = Path(image_path)
            if not path.is_file():
                raise PayloadError(f"imagem não encontrada: {path}")
            if path.stat().st_size > MAX_IMAGE_BYTES:
                raise PayloadError(
                    f"imagem grande demais ({path.stat().st_size} bytes > {MAX_IMAGE_BYTES})",
                    hint="reduza a concept art antes de enviar",
                )
            raw_image = path.read_bytes()
            image_format = detect_image_format(raw_image)
            if image_format is None:
                raise PayloadError(
                    "a imagem não é PNG/JPEG/WebP válida (assinatura de bytes não confere)",
                    hint="envie uma concept art real; a extensão sozinha não é aceita",
                )
            encoded = base64.b64encode(raw_image).decode("ascii")
            content = [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": f"data:image/{image_format};base64,{encoded}"}},
            ]
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": content}],
            "modalities": ["text", "audio"],
            "audio": {"format": audio_format},
            "stream": True,
        }
        stem = Path(out_stem)
        stem.parent.mkdir(parents=True, exist_ok=True)
        estimate = self._estimate_payload(payload)
        last_error: Exception | None = None
        attempts_meta: list[dict[str, Any]] = []
        for attempt in range(1, max(1, int(max_retries)) + 1):
            self.check_budget(estimate)
            started = time.time()
            usage: dict[str, Any] = {}
            usage_recorded = False
            try:
                response = self._request("POST", "/chat/completions", payload, timeout=timeout, retries=1)
                audio_chunks: list[str] = []
                text_chunks: list[str] = []
                saw_done = False
                finish_reason: str | None = None
                with response:
                    for raw_line in response:
                        line = raw_line.decode("utf-8", "replace").strip()
                        if not line or not line.startswith("data:"):
                            continue
                        data_str = line[5:].strip()
                        if data_str == "[DONE]":
                            saw_done = True
                            break
                        try:
                            chunk = json.loads(data_str)
                        except json.JSONDecodeError:
                            continue
                        if chunk.get("error"):
                            if chunk.get("usage"):
                                usage = chunk["usage"]
                            self._record_usage(usage, estimate)
                            usage_recorded = True
                            raise self._classify_body_error(chunk["error"])
                        if chunk.get("usage"):
                            usage = chunk["usage"]
                        choice = (chunk.get("choices") or [{}])[0]
                        if choice.get("finish_reason"):
                            finish_reason = str(choice["finish_reason"])
                        delta = choice.get("delta") or {}
                        if delta.get("content"):
                            text_chunks.append(str(delta["content"]))
                        audio_obj = delta.get("audio") or {}
                        if audio_obj.get("data"):
                            audio_chunks.append(str(audio_obj["data"]))
                        if audio_obj.get("transcript"):
                            text_chunks.append(str(audio_obj["transcript"]))
                if not usage_recorded:
                    self._record_usage(usage, estimate)
                    usage_recorded = True
                if not audio_chunks:
                    raise AudioGenerationError(
                        "resposta de áudio vazia do provedor (nenhum chunk de áudio)"
                    )
                if not saw_done and finish_reason not in ("stop", "length"):
                    raise AudioGenerationError(
                        "stream terminou sem mensagem de conclusão; áudio incompleto descartado"
                    )
                joined = "".join(audio_chunks).strip()
                if not joined:
                    raise AudioGenerationError("chunks de áudio vazios")
                try:
                    raw_audio = base64.b64decode(joined, validate=True)
                except (binascii.Error, ValueError) as exc:
                    raise AudioGenerationError(f"base64 de áudio inválido: {exc}") from exc
                if not raw_audio:
                    raise AudioGenerationError("áudio decodificado vazio")
                fmt = detect_audio_format(raw_audio)
                if fmt == "unknown":
                    if audio_format == "pcm16" and len(raw_audio) % 4 == 0:
                        fmt = "pcm16"
                    else:
                        raise AudioGenerationError(
                            "o provedor devolveu bytes sem formato de áudio reconhecível"
                        )
                temporary = stem.with_suffix(".part")
                if fmt == "pcm16":
                    out_file = stem.with_suffix(".wav")
                    write_pcm16_wav(temporary, raw_audio, sr=48000, channels=2)
                else:
                    out_file = stem.with_suffix("." + fmt)
                    temporary.write_bytes(raw_audio)
                os.replace(temporary, out_file)
                transcript = "".join(text_chunks).strip()
                if transcript and transcript != "<instrumental>":
                    try:
                        stem.with_suffix(".txt").write_text(transcript, encoding="utf-8")
                    except OSError:
                        # legenda é opcional; o áudio já foi validado e gravado
                        pass
                return {
                    "path": str(out_file),
                    "format": fmt,
                    "requested_format": audio_format,
                    "format_mismatch": fmt != audio_format and audio_format not in ("pcm16",),
                    "bytes": len(raw_audio),
                    "model": model,
                    "transcript": transcript[:500],
                    "usage": usage,
                    "cost_usd": float(usage.get("cost") or 0.0) if _is_number(usage.get("cost")) else None,
                    "cost_known": _is_number(usage.get("cost")),
                    "latency_seconds": round(time.time() - started, 2),
                    "attempts": attempts_meta + [{"attempt": attempt, "ok": True}],
                }
            except BudgetError:
                raise
            except OpenRouterError as exc:
                if not usage_recorded:
                    self._record_usage(usage if usage else {}, estimate)
                last_error = exc
                attempts_meta.append({"attempt": attempt, "error": self.redact(str(exc))[:200]})
                if not exc.retryable:
                    raise
                if attempt < max_retries:
                    delay = exc.retry_after or min(20.0, 2.5 * attempt)
                    self._log(
                        f"geração neural falhou (tentativa {attempt}/{max_retries}); aguardando {delay:.1f}s"
                    )
                    time.sleep(min(60.0, delay))
        raise AudioGenerationError(
            f"Lyria não devolveu áudio após {max_retries} tentativas: {last_error}",
            hint="modelos Lyria estão em preview com uptime instável; repita mais tarde ou use a via simbólica",
        )

    # -- crítico com entrada de áudio ---------------------------------------

    def critique_audio(
        self,
        model: str,
        audio_path: str | Path,
        prompt_text: str,
        schema: dict[str, Any],
        schema_name: str = "AudioCritique",
        *,
        max_tokens: int = 3000,
        validator: Callable[[dict[str, Any]], Any] | None = None,
        timeout: float | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        path = Path(audio_path)
        if not path.is_file():
            raise PayloadError(f"áudio do crítico não encontrado: {path}")
        size = path.stat().st_size
        if size > MAX_CRITIC_AUDIO_BYTES:
            raise PayloadError(
                f"áudio do crítico grande demais ({size} bytes > {MAX_CRITIC_AUDIO_BYTES})",
                hint="gere um trecho menor com make_critic_excerpt/FFmpeg",
            )
        raw = path.read_bytes()
        fmt = detect_audio_format(raw)
        if fmt in ("pcm16", "unknown"):
            raise PayloadError(
                "o crítico exige áudio empacotado (wav/mp3/ogg); rode master/excerpt antes",
            )
        content = [
            {"type": "text", "text": prompt_text},
            {
                "type": "input_audio",
                "input_audio": {
                    "data": base64.b64encode(raw).decode("ascii"),
                    "format": "wav" if fmt == "wav" else ("mp3" if fmt == "mp3" else fmt),
                },
            },
        ]
        messages = [{"role": "user", "content": content}]
        return self.chat_structured(
            model,
            messages,
            schema,
            schema_name,
            max_tokens=max_tokens,
            validator=validator,
            repair_attempts=2,
            timeout=float(timeout or self.timeout),
            provider_require_parameters=True,
        )

    def ping(self, model: str, max_tokens: int = 16) -> dict[str, Any]:
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": "Responda apenas: ok"}],
            "max_tokens": max_tokens,
        }
        data = self.chat(payload, timeout=60)
        text = (data.get("choices") or [{}])[0].get("message", {}).get("content")
        return {
            "model": data.get("model") or model,
            "response": str(text)[:80],
            "cost_usd": self.last_meta.get("cost_usd"),
            "cost_known": self.last_meta.get("cost_known"),
        }


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


# ---------------------------------------------------------------------------
# Áudio: detecção de formato e empacotamento PCM
# ---------------------------------------------------------------------------


def detect_image_format(raw: bytes) -> str | None:
    if raw[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if raw[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "webp"
    return None


def detect_audio_format(raw: bytes) -> str:
    """Detecta formato por assinatura; desconhecido **não** vira PCM16."""
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WAVE":
        return "wav"
    if raw[:4] == b"OggS":
        return "ogg"
    if raw[:4] == b"fLaC":
        return "flac"
    if raw[:3] == b"ID3":
        return "mp3"
    if len(raw) >= 2 and raw[0] == 0xFF and (raw[1] & 0xE0) == 0xE0:
        return "mp3"
    if raw[:4] == b"fLaC":
        return "flac"
    if len(raw) >= 4 and raw[:4] == b"caff":
        return "caf"
    return "unknown"


def write_pcm16_wav(path: Path, raw: bytes, *, sr: int = 48000, channels: int = 2) -> Path:
    if len(raw) % (2 * channels):
        raise AudioGenerationError("PCM16 desalinhado para os canais declarados")
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(2)
        handle.setframerate(sr)
        handle.writeframes(raw)
    return path


def _summarize_payload(payload: dict[str, Any]) -> str:
    clone = json.loads(json.dumps(payload, ensure_ascii=False, default=str))
    if "messages" in clone:
        for message in clone["messages"]:
            content = message.get("content")
            if isinstance(content, list):
                for part in content:
                    if part.get("type") == "input_audio":
                        part["input_audio"]["data"] = "<base64 omitido>"
                    if part.get("type") == "image_url":
                        part["image_url"]["url"] = "<base64 omitido>"
    text = json.dumps(clone, ensure_ascii=False, default=str)
    text = _redact_text(text)
    return text[:1200] + ("..." if len(text) > 1200 else "")


__all__ = [
    "AudioGenerationError",
    "AuthError",
    "BudgetError",
    "DryRunError",
    "KeyInfo",
    "KeyResolution",
    "NetworkError",
    "NotFoundError",
    "OpenRouterClient",
    "OpenRouterError",
    "PayloadError",
    "Usage",
    "detect_audio_format",
    "detect_image_format",
    "resolve_api_key",
    "write_pcm16_wav",
]
