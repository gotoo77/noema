from __future__ import annotations

import json
from dataclasses import replace
from http.client import HTTPException
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from noema.lifecycle.models import (
    ModelDescriptor,
    ModelError,
    ModelState,
    ProviderDescriptor,
    ProviderStatus,
    ProviderStatusState,
)
from noema.models import CapabilityState, ResourceCapabilities

DEFAULT_HOST = "http://127.0.0.1:9931"
DEFAULT_TIMEOUT_S = 5.0
_HEALTH_PATH = "/health"
_MODELS_PATH = "/v1/models"
_PROPS_PATH = "/props"
_PROVIDER_ID = "llamacpp"


class LlamaCppModelProvider:
    def __init__(
        self,
        *,
        host: str = DEFAULT_HOST,
        timeout_s: float = DEFAULT_TIMEOUT_S,
    ) -> None:
        self.host = host.rstrip("/")
        self.timeout_s = timeout_s

    def descriptor(self) -> ProviderDescriptor:
        return ProviderDescriptor(
            id=_PROVIDER_ID,
            name="llama.cpp",
            kind="local-model-runtime",
            location=self.host,
            capabilities=ResourceCapabilities(
                {
                    "model_inventory": CapabilityState.SUPPORTED,
                    "model_inspection": CapabilityState.SUPPORTED,
                    "model_installation": CapabilityState.UNSUPPORTED,
                    "model_removal": CapabilityState.UNSUPPORTED,
                    "remote_catalog": CapabilityState.UNSUPPORTED,
                    "operation_progress": CapabilityState.UNSUPPORTED,
                }
            ),
        )

    def provider_status(self) -> ProviderStatus:
        try:
            body = self._json_request(_HEALTH_PATH)
            if body.get("status") != "ok":
                raise ValueError("llama.cpp /health did not report status ok.")
        except HTTPError as exc:
            user_message = (
                "llama.cpp is loading the model."
                if exc.code == 503
                else "llama.cpp returned an HTTP error."
            )
            return self._provider_status_error(
                state=ProviderStatusState.DEGRADED,
                code="llamacpp_error",
                user_message=user_message,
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
                user_message="llama.cpp did not respond in time.",
                technical_detail=repr(exc),
                exc=exc,
            )
        except ConnectionRefusedError as exc:
            return self._provider_status_error(
                state=ProviderStatusState.UNKNOWN,
                code="provider_unavailable",
                user_message="llama.cpp refused the connection.",
                technical_detail=repr(exc),
                exc=exc,
            )
        except ConnectionError as exc:
            return self._provider_status_error(
                state=ProviderStatusState.UNKNOWN,
                code="provider_unavailable",
                user_message="llama.cpp connection was interrupted.",
                technical_detail=repr(exc),
                exc=exc,
            )
        except HTTPException as exc:
            return self._provider_status_error(
                state=ProviderStatusState.DEGRADED,
                code="llamacpp_error",
                user_message="llama.cpp returned an incomplete or invalid response.",
                technical_detail=f"{exc.__class__.__name__}: {exc}",
                exc=exc,
            )
        except OSError as exc:
            return self._provider_status_error(
                state=ProviderStatusState.UNKNOWN,
                code="provider_unavailable",
                user_message="llama.cpp connection failed.",
                technical_detail=repr(exc),
                exc=exc,
            )
        except ValueError as exc:
            return self._provider_status_error(
                state=ProviderStatusState.DEGRADED,
                code="llamacpp_error",
                user_message="llama.cpp returned an invalid response.",
                technical_detail=f"{exc.__class__.__name__}: {exc}",
                exc=exc,
            )
        return ProviderStatus(
            provider_id=self.descriptor().id,
            state=ProviderStatusState.RUNNING,
            message="llama.cpp is reachable.",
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

    def list_installed(self) -> list[ModelDescriptor]:
        body = self._json_request(_MODELS_PATH)
        return self._models_from_body(body)

    def _models_from_body(self, body: dict[str, Any]) -> list[ModelDescriptor]:
        data = body.get("data")
        if not isinstance(data, list):
            raise ValueError("llama.cpp /v1/models response has no valid data list.")
        if len(data) > 1:
            raise ValueError(
                "llama.cpp /v1/models returned more than one model in single-model mode."
            )
        if not data:
            return []
        item = data[0]
        if not isinstance(item, dict):
            raise ValueError("llama.cpp /v1/models returned a malformed model entry.")
        model_id = item.get("id")
        if not isinstance(model_id, str) or not model_id.strip():
            raise ValueError("llama.cpp /v1/models returned a malformed model entry.")
        return [self._descriptor_from_model(item, model_id)]

    def _descriptor_from_model(self, item: dict[str, Any], model_id: str) -> ModelDescriptor:
        meta = item.get("meta")
        meta_dict = meta if isinstance(meta, dict) else {}
        return ModelDescriptor(
            id=model_id,
            name=model_id,
            provider_id=self.descriptor().id,
            state=ModelState.INSTALLED,
            context_window=_optional_positive_int(meta_dict, "n_ctx"),
            size_bytes=_optional_non_negative_int(meta_dict, "size"),
        )

    def inspect_model(self, model_id: str) -> ModelDescriptor:
        models = self.list_installed()
        match = next((model for model in models if model.id == model_id), None)
        if match is None:
            raise ValueError(f"Model not found in llama.cpp: {model_id}")
        props = self._json_request(_PROPS_PATH)
        if not _props_matches_model(props, model_id):
            raise ValueError("llama.cpp /props model identity does not match /v1/models.")
        configured_context = _props_context_window(props)
        if configured_context is not None:
            return replace(match, context_window=configured_context)
        return match

    def _json_request(self, path: str) -> dict[str, Any]:
        request = Request(
            f"{self.host}{path}",
            headers={"Accept": "application/json"},
            method="GET",
        )
        with urlopen(request, timeout=self.timeout_s) as response:
            raw = response.read().decode("utf-8")
        if not raw:
            raise ValueError("llama.cpp returned an empty response.")
        body = json.loads(raw)
        if not isinstance(body, dict):
            raise ValueError("llama.cpp returned a non-object JSON response.")
        return body


def _technical_detail(exc: HTTPError) -> str:
    return f"HTTP {exc.code}: {exc.reason}"


def _unreachable_message(exc: URLError) -> str:
    reason = exc.reason
    if isinstance(reason, TimeoutError):
        return "llama.cpp did not respond in time."
    if isinstance(reason, ConnectionRefusedError):
        return "llama.cpp refused the connection."
    if isinstance(reason, ConnectionError):
        return "llama.cpp connection was interrupted."
    return "llama.cpp connection failed."


def _exception_cause(exc: Exception) -> str:
    if isinstance(exc, URLError) and isinstance(exc.reason, BaseException):
        return exc.reason.__class__.__name__
    return exc.__class__.__name__


def _props_matches_model(props: dict[str, Any], model_id: str) -> bool:
    alias = props.get("model_alias")
    if isinstance(alias, str) and alias:
        return alias == model_id
    if alias is not None:
        return False
    path = props.get("model_path")
    return isinstance(path, str) and path == model_id


def _props_context_window(props: dict[str, Any]) -> int | None:
    settings = props.get("default_generation_settings")
    if not isinstance(settings, dict):
        return None
    return _optional_positive_int(settings, "n_ctx")


def _optional_non_negative_int(data: dict[str, Any], key: str) -> int | None:
    value = data.get(key)
    return value if type(value) is int and value >= 0 else None


def _optional_positive_int(data: dict[str, Any], key: str) -> int | None:
    value = data.get(key)
    return value if type(value) is int and value > 0 else None
