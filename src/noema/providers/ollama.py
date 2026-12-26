from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from http.client import HTTPException
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from noema.lifecycle.diagnostics import DiagnosticSnapshot
from noema.lifecycle.events import ModelEvent, ModelEventKind
from noema.lifecycle.models import (
    ModelDescriptor,
    ModelError,
    ModelOperation,
    ModelOperationStatus,
    ModelProgress,
    ModelState,
    ProviderDescriptor,
    ProviderStatus,
    ProviderStatusState,
)
from noema.lifecycle.protocols import ModelEventCallback
from noema.models import CapabilityState, ResourceCapabilities

OLLAMA_MODEL_NOT_FOUND_MESSAGE = (
    "Model not found in Ollama. This local provider can only install Ollama model identifiers."
)
OLLAMA_PULL_INCOMPLETE_MESSAGE = "Ollama did not confirm that the model pull succeeded."


class OllamaModelProvider:
    def __init__(
        self,
        *,
        host: str = "http://127.0.0.1:11434",
        timeout_s: float = 3600,
        diagnostic_history: Path | None = None,
        diagnostic_log: Path | None = None,
    ) -> None:
        self.host = host.rstrip("/")
        self.timeout_s = timeout_s
        # Lazy import keeps the standalone X04 module executable via python -m.
        from noema.providers.ollama_snapshot import load_history

        self._diagnostic_history = load_history(diagnostic_history, diagnostic_log)

    def diagnostic_snapshot(self) -> DiagnosticSnapshot | None:
        # X04 only supports an explicitly local IPv4 loopback endpoint.
        try:
            url = urlsplit(self.host)
            port = url.port if url.port is not None else 80
        except ValueError:
            return None
        if (
            url.scheme != "http"
            or url.hostname != "127.0.0.1"
            or url.username is not None
            or url.password is not None
            or url.path
            or url.query
            or url.fragment
            or not 1 <= port <= 65535
        ):
            return None
        from noema.providers.ollama_snapshot import collect_current

        return {"current": collect_current(port=port), "historical": self._diagnostic_history}

    def descriptor(self) -> ProviderDescriptor:
        return ProviderDescriptor(
            id="ollama",
            name="Ollama",
            kind="local-model-runtime",
            location=self.host,
            capabilities=ResourceCapabilities(
                {
                    "model_inventory": CapabilityState.SUPPORTED,
                    "model_inspection": CapabilityState.SUPPORTED,
                    "model_installation": CapabilityState.SUPPORTED,
                    "model_removal": CapabilityState.SUPPORTED,
                    "remote_catalog": CapabilityState.UNSUPPORTED,
                    "operation_progress": CapabilityState.SUPPORTED,
                }
            ),
        )

    def list_installed(self) -> list[ModelDescriptor]:
        body = self._json_request("GET", "/api/tags")
        return self._models_from_tags_body(body)

    def provider_status(self) -> ProviderStatus:
        try:
            models = self.list_installed()
        except HTTPError as exc:
            return self._provider_status_error(
                state=ProviderStatusState.DEGRADED,
                code="ollama_error",
                user_message="Ollama returned an HTTP error.",
                technical_detail=_technical_detail(exc),
                exc=exc,
            )
        except URLError as exc:
            return self._provider_status_error(
                state=ProviderStatusState.UNKNOWN,
                code="provider_unavailable",
                user_message=_unreachable_message(exc),
                technical_detail=repr(exc),
                exc=exc,
            )
        except TimeoutError as exc:
            return self._provider_status_error(
                state=ProviderStatusState.UNKNOWN,
                code="provider_unavailable",
                user_message="Ollama did not respond in time.",
                technical_detail=repr(exc),
                exc=exc,
            )
        except ConnectionRefusedError as exc:
            return self._provider_status_error(
                state=ProviderStatusState.UNKNOWN,
                code="provider_unavailable",
                user_message="Ollama refused the connection.",
                technical_detail=repr(exc),
                exc=exc,
            )
        except ConnectionError as exc:
            return self._provider_status_error(
                state=ProviderStatusState.UNKNOWN,
                code="provider_unavailable",
                user_message="Ollama connection was interrupted.",
                technical_detail=repr(exc),
                exc=exc,
            )
        except HTTPException as exc:
            return self._provider_status_error(
                state=ProviderStatusState.DEGRADED,
                code="ollama_error",
                user_message="Ollama returned an incomplete or invalid response.",
                technical_detail=repr(exc),
                exc=exc,
            )
        except OSError as exc:
            return self._provider_status_error(
                state=ProviderStatusState.UNKNOWN,
                code="provider_unavailable",
                user_message="Ollama connection failed.",
                technical_detail=repr(exc),
                exc=exc,
            )
        except ValueError as exc:
            return self._provider_status_error(
                state=ProviderStatusState.DEGRADED,
                code="ollama_error",
                user_message="Ollama returned an invalid response.",
                technical_detail=repr(exc),
                exc=exc,
            )
        storage_bytes = sum(model.size_bytes or 0 for model in models)
        return ProviderStatus(
            provider_id=self.descriptor().id,
            state=ProviderStatusState.RUNNING,
            message="Ollama is reachable.",
            model_count=len(models),
            storage_bytes=storage_bytes if storage_bytes else None,
        )

    def _provider_status_error(
        self,
        *,
        state: ProviderStatusState,
        code: str,
        user_message: str,
        technical_detail: str,
        exc: Exception,
    ) -> ProviderStatus:
        return ProviderStatus(
            provider_id=self.descriptor().id,
            state=state,
            message=user_message,
            error=ModelError(
                code=code,
                user_message=user_message,
                technical_detail=technical_detail,
                retryable=True,
                cause=_exception_cause(exc),
            ),
        )

    def _models_from_tags_body(self, body: dict[str, Any]) -> list[ModelDescriptor]:
        raw_models = body.get("models")
        if not isinstance(raw_models, list):
            raise ValueError("Ollama /api/tags response has no valid models list.")
        models: list[dict[str, Any]] = []
        for model in raw_models:
            if (
                not isinstance(model, dict)
                or not isinstance(model.get("name"), str)
                or not model["name"].strip()
            ):
                raise ValueError("Ollama /api/tags returned a malformed model entry.")
            models.append(model)
        return [self._descriptor_from_tag(model) for model in models]

    def inspect_model(self, model_id: str) -> ModelDescriptor:
        body = self._json_request("POST", "/api/show", {"model": model_id})
        details = body.get("details", {})
        model_info = body.get("model_info", {})
        return ModelDescriptor(
            id=model_id,
            name=model_id,
            provider_id=self.descriptor().id,
            state=ModelState.INSTALLED,
            family=_optional_str(details, "family"),
            parameter_size=_optional_str(details, "parameter_size"),
            quantization=_optional_str(details, "quantization_level"),
            context_window=_context_window(model_info),
            capabilities=ResourceCapabilities.from_names(
                supported=("chat", "local_execution"),
                unknown=("vision", "tools", "structured_output"),
            ),
            metadata=_json_object(body),
        )

    def install_model(
        self,
        model_id: str,
        *,
        on_event: ModelEventCallback | None = None,
    ) -> ModelOperation:
        started_at = datetime.now(UTC)
        operation = ModelOperation(
            provider_id=self.descriptor().id,
            model_id=model_id,
            action="install",
            status=ModelOperationStatus.RUNNING,
            started_at=started_at,
        )
        _emit(on_event, ModelEvent(ModelEventKind.OPERATION_STARTED, operation=operation))
        progress: ModelProgress | None = None
        terminal_success = False
        try:
            if self._is_installed(model_id):
                completed = ModelOperation(
                    provider_id=self.descriptor().id,
                    model_id=model_id,
                    action="install",
                    status=ModelOperationStatus.SUCCEEDED,
                    started_at=started_at,
                    ended_at=datetime.now(UTC),
                    metadata={"result": "already_installed"},
                )
                _emit(on_event, ModelEvent(ModelEventKind.OPERATION_COMPLETED, operation=completed))
                return completed
            for event in self._stream_json_request(
                "POST",
                "/api/pull",
                {"model": model_id, "stream": True},
            ):
                error_message = _error_message_from_ollama_event(event)
                if error_message is not None:
                    return self._failed_operation(
                        model_id=model_id,
                        action="install",
                        started_at=started_at,
                        exc=None,
                        user_message=error_message,
                        technical_detail=json.dumps(event),
                        retryable=False,
                        on_event=on_event,
                    )
                if terminal_success:
                    return self._failed_operation(
                        model_id=model_id,
                        action="install",
                        started_at=started_at,
                        exc=None,
                        user_message=OLLAMA_PULL_INCOMPLETE_MESSAGE,
                        technical_detail="Unexpected event after terminal success confirmation.",
                        retryable=True,
                        on_event=on_event,
                    )
                progress = _progress_from_ollama(event)
                _emit(on_event, ModelEvent(ModelEventKind.PROGRESS_UPDATED, progress=progress))
                if event.get("status") == "success":
                    terminal_success = True
        except (HTTPError, URLError, OSError) as exc:
            return self._failed_operation(
                model_id=model_id,
                action="install",
                started_at=started_at,
                exc=exc,
                retryable=True,
                on_event=on_event,
            )
        except ValueError as exc:
            return self._failed_operation(
                model_id=model_id,
                action="install",
                started_at=started_at,
                exc=exc,
                user_message=OLLAMA_PULL_INCOMPLETE_MESSAGE,
                technical_detail=repr(exc),
                retryable=True,
                on_event=on_event,
            )
        if not terminal_success:
            return self._failed_operation(
                model_id=model_id,
                action="install",
                started_at=started_at,
                exc=None,
                user_message=OLLAMA_PULL_INCOMPLETE_MESSAGE,
                technical_detail="Pull stream ended without a terminal success confirmation.",
                retryable=True,
                on_event=on_event,
            )
        completed = ModelOperation(
            provider_id=self.descriptor().id,
            model_id=model_id,
            action="install",
            status=ModelOperationStatus.SUCCEEDED,
            started_at=started_at,
            ended_at=datetime.now(UTC),
        )
        _emit(on_event, ModelEvent(ModelEventKind.OPERATION_COMPLETED, operation=completed))
        return completed

    def _is_installed(self, model_id: str) -> bool:
        return any(model.id == model_id for model in self.list_installed())

    def remove_model(
        self,
        model_id: str,
        *,
        on_event: ModelEventCallback | None = None,
    ) -> ModelOperation:
        started_at = datetime.now(UTC)
        operation = ModelOperation(
            provider_id=self.descriptor().id,
            model_id=model_id,
            action="remove",
            status=ModelOperationStatus.RUNNING,
            started_at=started_at,
        )
        _emit(on_event, ModelEvent(ModelEventKind.OPERATION_STARTED, operation=operation))
        try:
            self._json_request("DELETE", "/api/delete", {"model": model_id}, allow_empty=True)
        except (HTTPError, URLError, OSError, ValueError) as exc:
            return self._failed_operation(
                model_id=model_id,
                action="remove",
                started_at=started_at,
                exc=exc,
                retryable=False,
                on_event=on_event,
            )
        completed = ModelOperation(
            provider_id=self.descriptor().id,
            model_id=model_id,
            action="remove",
            status=ModelOperationStatus.SUCCEEDED,
            started_at=started_at,
            ended_at=datetime.now(UTC),
        )
        _emit(on_event, ModelEvent(ModelEventKind.OPERATION_COMPLETED, operation=completed))
        return completed

    def _json_request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        allow_empty: bool = False,
    ) -> dict[str, Any]:
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        request = Request(
            f"{self.host}{path}",
            data=data,
            headers={"Content-Type": "application/json"},
            method=method,
        )
        with urlopen(request, timeout=self.timeout_s) as response:
            raw = response.read().decode("utf-8")
        if not raw:
            if allow_empty:
                return {}
            raise ValueError("Ollama returned an empty response.")
        body = json.loads(raw)
        if not isinstance(body, dict):
            raise ValueError("Ollama returned a non-object JSON response.")
        return body

    def _stream_json_request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any],
    ) -> Iterator[dict[str, Any]]:
        request = Request(
            f"{self.host}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method=method,
        )
        with urlopen(request, timeout=self.timeout_s) as response:
            for raw_line in response:
                line = raw_line.decode("utf-8").strip()
                if not line:
                    continue
                event = json.loads(line)
                if not isinstance(event, dict):
                    raise ValueError("Ollama stream event must be a JSON object.")
                yield event

    def _descriptor_from_tag(self, model: dict[str, Any]) -> ModelDescriptor:
        details = model.get("details", {})
        return ModelDescriptor(
            id=str(model["name"]),
            name=str(model["name"]),
            provider_id=self.descriptor().id,
            state=ModelState.INSTALLED,
            family=_optional_str(details, "family"),
            parameter_size=_optional_str(details, "parameter_size"),
            quantization=_optional_str(details, "quantization_level"),
            size_bytes=_optional_int(model, "size"),
            digest=_optional_str(model, "digest"),
            modified_at=_optional_str(model, "modified_at"),
            capabilities=ResourceCapabilities.from_names(
                supported=("chat", "local_execution"),
                unknown=("vision", "tools", "structured_output"),
            ),
            metadata=_json_object(model),
        )

    def _failed_operation(
        self,
        *,
        model_id: str,
        action: str,
        started_at: datetime,
        exc: Exception | None,
        retryable: bool,
        on_event: ModelEventCallback | None,
        user_message: str | None = None,
        technical_detail: str | None = None,
    ) -> ModelOperation:
        detail = technical_detail or (_technical_detail(exc) if exc is not None else None)
        error = ModelError(
            code="ollama_error",
            user_message=user_message
            or (None if exc is None else _user_message_from_ollama_error(exc))
            or f"Ollama could not {action} model {model_id}.",
            technical_detail=detail,
            retryable=retryable,
            cause=exc.__class__.__name__ if exc is not None else None,
        )
        operation = ModelOperation(
            provider_id=self.descriptor().id,
            model_id=model_id,
            action=action,
            status=ModelOperationStatus.FAILED,
            error=error,
            started_at=started_at,
            ended_at=datetime.now(UTC),
        )
        _emit(
            on_event,
            ModelEvent(ModelEventKind.OPERATION_FAILED, operation=operation, error=error),
        )
        return operation


def _progress_from_ollama(event: dict[str, Any]) -> ModelProgress:
    return ModelProgress(
        message=str(event.get("status", "working")),
        completed_bytes=_optional_int(event, "completed"),
        total_bytes=_optional_int(event, "total"),
    )


def _error_message_from_ollama_event(event: dict[str, Any]) -> str | None:
    raw = event.get("error")
    if raw is None:
        return None
    return _readable_ollama_error(str(raw))


def _user_message_from_ollama_error(exc: Exception) -> str | None:
    if not isinstance(exc, HTTPError):
        return None
    try:
        raw = exc.read().decode("utf-8")
    except OSError:
        return None
    if not raw:
        return None
    try:
        body = json.loads(raw)
    except json.JSONDecodeError:
        return _readable_ollama_error(raw)
    if not isinstance(body, dict):
        return None
    raw_error = body.get("error")
    if raw_error is None:
        return None
    return _readable_ollama_error(str(raw_error))


def _readable_ollama_error(message: str) -> str:
    normalized = message.strip().rstrip(".")
    if "file does not exist" in normalized or "not found" in normalized.lower():
        return OLLAMA_MODEL_NOT_FOUND_MESSAGE
    return normalized + "."


def _technical_detail(exc: Exception) -> str:
    if isinstance(exc, HTTPError):
        return f"HTTP {exc.code}: {exc.reason}"
    return repr(exc)


def _unreachable_message(exc: URLError) -> str:
    reason = exc.reason
    if isinstance(reason, TimeoutError):
        return "Ollama did not respond in time."
    if isinstance(reason, ConnectionRefusedError):
        return "Ollama refused the connection."
    if isinstance(reason, ConnectionError):
        return "Ollama connection was interrupted."
    return "Ollama connection failed."


def _exception_cause(exc: Exception) -> str:
    if isinstance(exc, URLError) and isinstance(exc.reason, BaseException):
        return exc.reason.__class__.__name__
    return exc.__class__.__name__


def _optional_str(data: object, key: str) -> str | None:
    if not isinstance(data, dict):
        return None
    value = data.get(key)
    return str(value) if value is not None else None


def _optional_int(data: object, key: str) -> int | None:
    if not isinstance(data, dict):
        return None
    value = data.get(key)
    return value if isinstance(value, int) else None


def _context_window(data: object) -> int | None:
    if not isinstance(data, dict):
        return None
    for key, value in data.items():
        if str(key).endswith(".context_length") and isinstance(value, int):
            return value
    return None


def _json_object(data: object) -> dict[str, Any]:
    return data if isinstance(data, dict) else {}


def _emit(callback: ModelEventCallback | None, event: ModelEvent) -> None:
    if callback is not None:
        callback(event)
