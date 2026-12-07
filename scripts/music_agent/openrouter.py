"""Cliente do OpenRouter: chave do sistema, retries, structured outputs e áudio.

Regras de ouro implementadas aqui:

* a chave é descoberta no sistema (env -> .env -> ~/.config/openrouter.env ->
  ~/.secrets) e **nunca** é impressa nem gravada em ficheiros da skill;
* erros 429/5xx/timeout são retentados com backoff exponencial (e ``Retry-After``);
* structured outputs usam ``response_format=json_schema`` com fallback
  progressivo (json_object -> texto), porque nem todo provider aceita o mesmo;
* áudio do Lyria chega em SSE base64 e é decodificado uma única vez, com
  detecção de formato por *magic bytes* (o provedor devolve MP3 mesmo quando o
  pedido é PCM16 — comportamento verificado em 2026-12).
"""

from __future__ import annotations

import base64
import binascii
import json
import os
import re
import socket
import ssl
import time
import urllib.error
import urllib.request
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from . import APP_TITLE, APP_URL, OPENROUTER_BASE, mask_secret
from .schemas import SchemaError, parse_json_content

_KEY_RE = re.compile(r"sk-or-v1-[A-Za-z0-9]{40,}")
_ASSIGN_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.+?)\s*$")

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_DEPENDENCY = 3
EXIT_AUTH = 4
EXIT_NETWORK = 5
EXIT_DATA = 6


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
    ):
        super().__init__(message)
        self.status = status
        self.code = code
        self.retryable = retryable
        self.hint = hint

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
# Descoberta da chave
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


def _candidate_sources() -> list[tuple[str, str | None]]:
    """Lista (origem, chave) em ordem de prioridade, sem tocar na rede."""
    sources: list[tuple[str, str | None]] = []
    for env_name in ("OPENROUTER_API_KEY", "OPENROUTER_KEY"):
        if os.environ.get(env_name):
            sources.append((f"env:{env_name}", os.environ[env_name]))
    key_file = os.environ.get("OPENROUTER_KEY_FILE")
    if key_file and Path(key_file).expanduser().exists():
        text = Path(key_file).expanduser().read_text(encoding="utf-8", errors="ignore")
        match = _KEY_RE.search(text)
        sources.append((f"file:{key_file}", match.group(0) if match else None))

    cwd = Path.cwd()
    for directory in (cwd, *cwd.parents):
        dotenv = directory / ".env"
        if dotenv.exists():
            values = _read_env_file(dotenv)
            if values.get("OPENROUTER_API_KEY"):
                sources.append((f"dotenv:{dotenv}", values["OPENROUTER_API_KEY"]))
            break

    config_files = [
        Path.home() / ".config" / "openrouter.env",
        Path.home() / ".config" / "openrouter-agent-skill" / "credentials.env",
        Path.home() / ".secrets",
        Path.home() / ".openrouter.env",
    ]
    for path in config_files:
        if not path.exists() or not path.is_file():
            continue
        values = _read_env_file(path)
        for name in ("OPENROUTER_API_KEY", "OPENROUTER_KEY", "SOD_OPENROUTER_KEY"):
            if values.get(name):
                sources.append((f"config:{path.name}:{name}", values[name]))
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for match in _KEY_RE.finditer(text):
            sources.append((f"scan:{path.name}", match.group(0)))
    return sources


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


def resolve_api_key(*, validate: bool = True, timeout: float = 30.0) -> KeyResolution:
    """Descobre a chave do sistema; com ``validate`` testa cada candidata (grátis)."""
    tried: list[dict[str, Any]] = []
    saw_network_error = False
    seen: set[str] = set()
    tried_sources: list[tuple[str, str]] = []
    for source, raw in _candidate_sources():
        key = _normalize_key(raw)
        if not key or key in seen:
            continue
        seen.add(key)
        tried_sources.append((source, key))
        if not validate:
            return KeyResolution(KeyInfo(key=key, source=source), tried)

    if not validate and tried_sources:
        source, key = tried_sources[0]
        return KeyResolution(KeyInfo(key=key, source=source), tried)

    for source, key in tried_sources:
        try:
            info = _raw_get_key_info(key, timeout=timeout)
            entry = {
                "source": source,
                "masked": mask_secret(key),
                "ok": True,
                "is_free_tier": info.get("is_free_tier"),
                "usage": info.get("usage"),
            }
            tried.append(entry)
            return KeyResolution(KeyInfo(key=key, source=source), tried)
        except OpenRouterError as exc:
            if isinstance(exc, NetworkError):
                saw_network_error = True
            tried.append(
                {"source": source, "masked": mask_secret(key), "ok": False, "error": str(exc)[:180]}
            )

    if tried and saw_network_error and all(not item.get("ok") for item in tried):
        problem = (
            "não foi possível validar a chave OpenRouter (falha de rede/timeout); "
            "a chave pode estar correta"
        )
    elif tried:
        problem = (
            "nenhuma chave OpenRouter válida encontrada (viu OPENROUTER_API_KEY, .env, "
            "~/.config/openrouter.env e ~/.secrets)"
        )
    else:
        problem = "nenhuma chave OpenRouter encontrada"
    return KeyResolution(None, tried, problem, network_error=saw_network_error)


def _raw_get_key_info(key: str, *, timeout: float = 30.0) -> dict[str, Any]:
    request = urllib.request.Request(
        f"{OPENROUTER_BASE}/key",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            raise AuthError("chave inválida ou revogada", status=401, hint="crie outra em https://openrouter.ai/keys")
        raise OpenRouterError(f"falha ao validar chave (HTTP {exc.code})", status=exc.code)
    except Exception as exc:  # rede
        raise NetworkError(f"falha de rede ao validar a chave: {exc}", hint="verifique a conexão")
    return payload.get("data", payload)


# ---------------------------------------------------------------------------
# Cliente
# ---------------------------------------------------------------------------


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0
    calls: int = 0

    def add(self, usage: dict[str, Any] | None) -> None:
        usage = usage or {}
        self.prompt_tokens += int(usage.get("prompt_tokens") or 0)
        self.completion_tokens += int(usage.get("completion_tokens") or 0)
        self.total_tokens += int(usage.get("total_tokens") or 0)
        self.cost_usd += float(usage.get("cost") or 0.0)
        self.calls += 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "cost_usd": round(self.cost_usd, 6),
            "calls": self.calls,
        }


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
    ):
        self.base_url = (base_url or OPENROUTER_BASE).rstrip("/")
        self.key_info = key_info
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
            self.key_info = resolution.info
        self.timeout = float(timeout)
        self.max_retries = int(max_retries)
        self.dry_run = bool(dry_run)
        self.budget_usd = budget_usd
        self.verbose = verbose
        self.usage = Usage()
        self.last_meta: dict[str, Any] = {}

    # -- infraestrutura -----------------------------------------------------

    @property
    def key(self) -> str:
        if not self.key_info:
            raise AuthError("cliente sem chave", hint="defina OPENROUTER_API_KEY")
        return self.key_info.key

    def key_public(self) -> dict[str, Any]:
        return {"key": self.key_info.to_public() if self.key_info else None, "usage": self.usage.to_dict()}

    def _headers(self) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self.key}",
            "Content-Type": "application/json",
            "HTTP-Referer": APP_URL,
            "X-OpenRouter-Title": APP_TITLE,
            "X-OpenRouter-Categories": "creative,music",
        }
        return headers

    def _log(self, message: str) -> None:
        if self.verbose:
            print(f"[openrouter] {message}", file=os.sys.stderr)

    def check_budget(self) -> None:
        if self.budget_usd is not None and self.usage.cost_usd > float(self.budget_usd) + 1e-9:
            raise BudgetError(
                f"orçamento de US$ {self.budget_usd:.4f} excedido (gasto US$ {self.usage.cost_usd:.4f})",
                hint="aumente --budget-usd ou reduza --max-revisions",
            )

    def _request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
        stream: bool = False,
        retries: int | None = None,
    ):
        url = path if path.startswith("http") else f"{self.base_url}{path}"
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        attempts = self.max_retries if retries is None else int(retries)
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
                last_error = NetworkError(f"timeout após {timeout or self.timeout:.0f}s", hint="aumente --timeout")
                if attempt < attempts:
                    time.sleep(self._retry_delay(attempt, None))
                    continue
                raise last_error
            except urllib.error.URLError as exc:
                last_error = NetworkError(f"erro de rede: {exc.reason}", hint="verifique a conexão/DNS/proxy")
                if attempt < attempts:
                    time.sleep(self._retry_delay(attempt, None))
                    continue
                raise last_error
            except (ssl.SSLError, ConnectionError) as exc:  # pragma: no cover - raro
                last_error = NetworkError(f"conexão interrompida: {exc}")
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
                    return max(0.5, min(30.0, float(retry_after)))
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
        message = _KEY_RE.sub("<redacted>", message)
        if status == 401:
            return AuthError(f"HTTP 401: {message}", status=status, code=code,
                             hint="chave inválida/revogada; crie outra em https://openrouter.ai/keys")
        if status == 402:
            return BudgetError(f"HTTP 402: {message}", status=status, code=code,
                               hint="créditos insuficientes no OpenRouter; adicione saldo")
        if status == 403:
            return AuthError(f"HTTP 403: {message}", status=status, code=code,
                             hint="orçamento/permissão da chave; verifique os limites em openrouter.ai/settings/keys")
        if status == 404:
            return NotFoundError(f"HTTP 404: {message}", status=status, code=code,
                                 hint="modelo/provider inexistente ou roteamento sem provider disponível")
        if status == 413:
            return PayloadError(f"HTTP 413: {message}", status=status, code=code,
                                hint="payload grande demais; o crítico usa um trecho MP3 comprimido")
        if status == 429:
            return NetworkError(f"HTTP 429: {message}", status=status, code=code, retryable=True,
                                hint="rate limit; aguarde ou troque de modelo")
        if status >= 500:
            return NetworkError(f"HTTP {status}: {message}", status=status, code=code, retryable=True,
                                hint="falha temporária do provider; tente novamente")
        return OpenRouterError(f"HTTP {status}: {message}", status=status, code=code,
                               hint="verifique o payload/modelo")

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
        data = self.get_json("/key")
        return data.get("data", data)

    def credits(self) -> dict[str, Any]:
        try:
            data = self.get_json("/credits")
            return {"available": True, **data.get("data", data)}
        except OpenRouterError as exc:
            return {"available": False, "error": str(exc)}

    def models(self) -> list[dict[str, Any]]:
        data = self.get_json("/models")
        return list(data.get("data") or [])

    def model_endpoints(self, model: str) -> dict[str, Any]:
        encoded = urllib.request.quote(model, safe="/")
        data = self.get_json(f"/models/{encoded}/endpoints")
        return data.get("data", data)

    # -- chat ---------------------------------------------------------------

    def chat(self, payload: dict[str, Any], *, timeout: float | None = None, retries: int | None = None) -> dict[str, Any]:
        if self.dry_run:
            raise DryRunError("dry-run: requisição não enviada", hint=_summarize_payload(payload))
        # Verificar ANTES da chamada: nunca gastar além do teto por causa de um
        # retry/estratégia seguinte (o custo real só é conhecido depois).
        self.check_budget()
        started = time.time()
        response = self._request("POST", "/chat/completions", payload, timeout=timeout, retries=retries)
        with response:
            raw = response.read()
        try:
            data = json.loads(raw.decode("utf-8", "replace"))
        except json.JSONDecodeError as exc:
            raise NetworkError(f"resposta não-JSON: {exc}") from exc
        if isinstance(data, dict) and data.get("error"):
            error = data["error"]
            raise OpenRouterError(
                f"erro do provider: {error.get('message', error)}",
                code=error.get("code"),
                hint="verifique o modelo/esquema; o provider recusou a requisição",
            )
        usage = data.get("usage") or {}
        self.usage.add(usage)
        self.last_meta = {
            "model": data.get("model"),
            "provider": data.get("provider"),
            "usage": usage,
            "cost_usd": float(usage.get("cost") or 0.0),
            "latency_seconds": round(time.time() - started, 2),
            "generation_id": (data.get("id") or ""),
        }
        self.check_budget()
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
    ) -> tuple[Any, dict[str, Any]]:
        """Chama o modelo pedindo JSON estrutural e devolve (validado, meta).

        Estratégia progressiva: json_schema+strict -> json_object -> texto, com
        pedidos de reparação quando o JSON não passa no validador local.
        """
        strategies: list[dict[str, Any]] = [
            {
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {"name": schema_name, "strict": True, "schema": schema},
                },
                "provider": {"require_parameters": True},
            },
            {
                # Alguns providers de áudio recusam/ignoram require_parameters com
                # json_schema: tentamos o schema estrito sem a exigência de parâmetros.
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {"name": schema_name, "strict": True, "schema": schema},
                },
            },
            {"response_format": {"type": "json_object"}},
            {},
        ]
        messages = list(messages)
        last_error: Exception | None = None
        attempt_meta: list[dict[str, Any]] = []
        for strategy_index, strategy in enumerate(strategies):
            payload: dict[str, Any] = {
                "model": model,
                "messages": messages,
                "max_tokens": int(max_tokens),
            }
            if temperature is not None:
                payload["temperature"] = float(temperature)
            if reasoning_effort:
                payload["reasoning"] = {"effort": reasoning_effort}
            payload.update(strategy)
            if extra_payload:
                payload.update(extra_payload)
            for repair in range(repair_attempts + 1):
                try:
                    data = self.chat(payload, timeout=timeout)
                except BudgetError:
                    raise  # orçamento estourado: não tentar próxima estratégia
                except OpenRouterError as exc:
                    last_error = exc
                    attempt_meta.append({"strategy": strategy_index, "repair": repair, "error": str(exc)[:200]})
                    break  # próxima estratégia
                content = (data.get("choices") or [{}])[0].get("message", {}).get("content")
                try:
                    parsed = parse_json_content(content)
                except SchemaError as exc:
                    last_error = exc
                    attempt_meta.append(
                        {"strategy": strategy_index, "repair": repair, "error": "JSON inválido/ausente"}
                    )
                    messages = list(messages) + [
                        {"role": "assistant", "content": str(content or "")[:2000]},
                        {
                            "role": "user",
                            "content": (
                                "A resposta anterior não continha JSON válido. Responda novamente "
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
                            {"strategy": strategy_index, "repair": repair, "error": f"schema: {str(exc)[:200]}"}
                        )
                        messages = list(messages) + [
                            {"role": "assistant", "content": json.dumps(parsed, ensure_ascii=False)[:4000]},
                            {
                                "role": "user",
                                "content": (
                                    "O JSON anterior viola o contrato: "
                                    f"{str(exc)[:500]}. Corrija apenas o necessário e devolva o JSON "
                                    "completo e válido, sem markdown."
                                ),
                            },
                        ]
                        continue
                    meta = dict(self.last_meta)
                    meta["attempts"] = attempt_meta
                    meta["strategy"] = strategy_index
                    return validated, meta
                meta = dict(self.last_meta)
                meta["attempts"] = attempt_meta
                meta["strategy"] = strategy_index
                return parsed, meta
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
            if not path.exists():
                raise PayloadError(f"imagem não encontrada: {path}")
            encoded = base64.b64encode(path.read_bytes()).decode("ascii")
            suffix = path.suffix.lower().lstrip(".") or "png"
            mime = "jpeg" if suffix in ("jpg", "jpeg") else suffix
            content = [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": f"data:image/{mime};base64,{encoded}"}},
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
        last_error: Exception | None = None
        attempts_meta: list[dict[str, Any]] = []
        for attempt in range(1, int(max_retries) + 1):
            self.check_budget()
            started = time.time()
            try:
                response = self._request("POST", "/chat/completions", payload, timeout=timeout, retries=1)
                audio_chunks: list[str] = []
                text_chunks: list[str] = []
                usage: dict[str, Any] = {}
                with response:
                    for raw_line in response:
                        line = raw_line.decode("utf-8", "replace").strip()
                        if not line or not line.startswith("data:"):
                            continue
                        data_str = line[5:].strip()
                        if data_str == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data_str)
                        except json.JSONDecodeError:
                            continue
                        if chunk.get("error"):
                            error = chunk["error"]
                            raise OpenRouterError(
                                f"erro no stream de áudio: {error.get('message', error)}",
                                code=error.get("code"),
                            )
                        if chunk.get("usage"):
                            usage = chunk["usage"]
                        delta = (chunk.get("choices") or [{}])[0].get("delta") or {}
                        if delta.get("content"):
                            text_chunks.append(str(delta["content"]))
                        audio_obj = delta.get("audio") or {}
                        if audio_obj.get("data"):
                            audio_chunks.append(audio_obj["data"])
                        if audio_obj.get("transcript"):
                            text_chunks.append(str(audio_obj["transcript"]))
                if not audio_chunks:
                    raise AudioGenerationError("resposta de áudio vazia do provedor")
                try:
                    raw_audio = base64.b64decode("".join(audio_chunks))
                except (binascii.Error, ValueError) as exc:
                    raise AudioGenerationError(f"base64 de áudio inválido: {exc}") from exc
                fmt = detect_audio_format(raw_audio)
                if fmt == "pcm16":
                    out_file = stem.with_suffix(".wav")
                    write_pcm16_wav(out_file, raw_audio, sr=48000, channels=2)
                else:
                    out_file = stem.with_suffix("." + fmt)
                    out_file.write_bytes(raw_audio)
                transcript = "".join(text_chunks).strip()
                if transcript and transcript != "<instrumental>":
                    text_file = stem.with_suffix(".txt")
                    try:
                        text_file.write_text(transcript, encoding="utf-8")
                    except OSError:
                        pass
                self.usage.add(usage)
                self.check_budget()
                return {
                    "path": str(out_file),
                    "format": fmt,
                    "bytes": len(raw_audio),
                    "model": model,
                    "transcript": transcript[:500],
                    "usage": usage,
                    "cost_usd": float(usage.get("cost") or 0.0),
                    "latency_seconds": round(time.time() - started, 2),
                    "attempts": attempts_meta + [{"attempt": attempt, "ok": True}],
                }
            except OpenRouterError as exc:
                if isinstance(exc, BudgetError):
                    raise
                last_error = exc
                attempts_meta.append({"attempt": attempt, "error": str(exc)[:200]})
                if not exc.retryable and exc.kind not in ("network", "audio"):
                    raise
                if attempt < max_retries:
                    delay = min(20.0, 2.5 * attempt)
                    self._log(f"geração neural falhou (tentativa {attempt}/{max_retries}); aguardando {delay:.1f}s")
                    time.sleep(delay)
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
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        path = Path(audio_path)
        raw = path.read_bytes()
        fmt = detect_audio_format(raw)
        if fmt == "pcm16":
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
        extra = {"provider": {"require_parameters": True}}
        return self.chat_structured(
            model,
            messages,
            schema,
            schema_name,
            max_tokens=max_tokens,
            validator=None,
            repair_attempts=1,
            timeout=300.0,
            extra_payload=extra,
        )

    def ping(self, model: str, max_tokens: int = 16) -> dict[str, Any]:
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": "Responda apenas: ok"}],
            "max_tokens": max_tokens,
        }
        data = self.chat(payload, timeout=60)
        text = (data.get("choices") or [{}])[0].get("message", {}).get("content")
        return {"model": data.get("model") or model, "response": str(text)[:80], "cost_usd": self.last_meta.get("cost_usd")}


# ---------------------------------------------------------------------------
# Áudio: deteção de formato e empacotamento PCM
# ---------------------------------------------------------------------------


def detect_audio_format(raw: bytes) -> str:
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
    return "pcm16"


def write_pcm16_wav(path: Path, raw: bytes, *, sr: int = 48000, channels: int = 2) -> Path:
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
    return text[:1200] + ("..." if len(text) > 1200 else "")
