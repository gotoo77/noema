from __future__ import annotations

import json
from collections.abc import Callable
from http.client import BadStatusLine, IncompleteRead, RemoteDisconnected
from urllib.error import HTTPError, URLError

import pytest

from noema.lifecycle.diagnostics import DiagnosticReporter
from noema.lifecycle.manager import ModelManager
from noema.lifecycle.models import ModelOperationStatus, ModelState, ProviderStatusState
from noema.lifecycle.protocols import (
    ModelCatalog,
    ModelInspector,
    ModelInstaller,
    ModelInventory,
    ModelRemover,
    ProviderStatusReporter,
)
from noema.models import CapabilityState
from noema.providers import LlamaCppModelProvider, OllamaModelProvider

MODEL_BODY = {
    "object": "list",
    "data": [
        {
            "id": "noema-probe",
            "object": "model",
            "owned_by": "llamacpp",
            "created": 1735142223,
            "architecture": {
                "input_modalities": ["text"],
                "output_modalities": ["text"],
            },
            "meta": {
                "vocab_type": 2,
                "n_vocab": 128256,
                "n_ctx": 8192,
                "n_ctx_train": 131072,
                "n_embd": 2560,
                "n_params": 4000000000,
                "size": 2497293931,
                "ftype": 15,
            },
        }
    ],
}
PROPS_BODY = {
    "model_path": "/models/noema-probe.gguf",
    "model_alias": "noema-probe",
    "default_generation_settings": {"params": {}, "n_ctx": 4096},
    "total_slots": 4,
    "build_info": "b123-abc",
    "modalities": {"vision": False, "video": False, "audio": False},
    "is_sleeping": False,
}


class FakeResponse:
    def __init__(self, body: bytes = b"", exc: Exception | None = None) -> None:
        self.body = body
        self.exc = exc

    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def read(self) -> bytes:
        if self.exc is not None:
            raise self.exc
        return self.body


def _respond(body: object) -> Callable[[str, str], FakeResponse]:
    raw = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")

    def handler(method: str, path: str) -> FakeResponse:
        del method, path
        return FakeResponse(body=raw)

    return handler


def _raise(exc: Exception) -> Callable[[str, str], FakeResponse]:
    def handler(method: str, path: str) -> FakeResponse:
        del method, path
        raise exc

    return handler


def _read_raise(exc: Exception) -> Callable[[str, str], FakeResponse]:
    def handler(method: str, path: str) -> FakeResponse:
        del method, path
        return FakeResponse(exc=exc)

    return handler


class Recorder:
    def __init__(self, handler: Callable[[str, str], FakeResponse]) -> None:
        self.handler = handler
        self.requests: list[tuple[str, str, float]] = []

    def __call__(self, request: object, timeout: float) -> FakeResponse:
        method = str(request.get_method())  # type: ignore[attr-defined]
        path = str(request.selector)  # type: ignore[attr-defined]
        self.requests.append((method, path, timeout))
        return self.handler(method, path)


def test_descriptor_declares_read_only_capabilities() -> None:
    provider = LlamaCppModelProvider()

    assert provider.host == "http://127.0.0.1:9931"
    assert provider.timeout_s == 5.0
    descriptor = provider.descriptor()
    assert descriptor.id == "llamacpp"
    assert descriptor.name == "llama.cpp"
    assert descriptor.kind == "local-model-runtime"
    assert descriptor.location == provider.host
    assert descriptor.capabilities.state("model_inventory") is CapabilityState.SUPPORTED
    assert descriptor.capabilities.state("model_inspection") is CapabilityState.SUPPORTED
    assert descriptor.capabilities.state("model_installation") is CapabilityState.UNSUPPORTED
    assert descriptor.capabilities.state("model_removal") is CapabilityState.UNSUPPORTED
    assert descriptor.capabilities.state("remote_catalog") is CapabilityState.UNSUPPORTED
    assert descriptor.capabilities.state("operation_progress") is CapabilityState.UNSUPPORTED
    assert isinstance(provider, ProviderStatusReporter)
    assert isinstance(provider, ModelInventory)
    assert isinstance(provider, ModelInspector)
    assert not isinstance(provider, ModelCatalog)
    assert not isinstance(provider, ModelInstaller)
    assert not isinstance(provider, ModelRemover)
    assert not isinstance(provider, DiagnosticReporter)


def test_provider_status_ok_uses_health_only(monkeypatch: pytest.MonkeyPatch) -> None:
    recorder = Recorder(_respond({"status": "ok"}))
    monkeypatch.setattr("noema.providers.llamacpp.urlopen", recorder)
    provider = LlamaCppModelProvider(timeout_s=1.5)

    status = provider.provider_status()

    assert status.provider_id == "llamacpp"
    assert status.state is ProviderStatusState.RUNNING
    assert status.message == "llama.cpp is reachable."
    assert status.error is None
    assert status.model_count is None
    assert status.storage_bytes is None
    assert recorder.requests == [("GET", "/health", 1.5)]


@pytest.mark.parametrize(
    ("code", "reason", "expected_message"),
    [
        (503, "Service Unavailable", "llama.cpp is loading the model."),
        (500, "Server Error", "llama.cpp returned an HTTP error."),
    ],
)
def test_provider_status_http_errors_are_degraded(
    monkeypatch: pytest.MonkeyPatch,
    code: int,
    reason: str,
    expected_message: str,
) -> None:
    recorder = Recorder(_raise(HTTPError("http://127.0.0.1:9931/health", code, reason, {}, None)))
    monkeypatch.setattr("noema.providers.llamacpp.urlopen", recorder)
    provider = LlamaCppModelProvider()

    status = provider.provider_status()

    assert status.state is ProviderStatusState.DEGRADED
    assert status.state is not ProviderStatusState.STOPPED
    assert status.message == expected_message
    assert status.error is not None
    assert status.error.code == "llamacpp_error"
    assert status.error.user_message == expected_message
    assert status.error.cause == "HTTPError"
    assert status.error.technical_detail == f"HTTP {code}: {reason}"
    assert recorder.requests == [("GET", "/health", 5.0)]


@pytest.mark.parametrize(
    ("handler", "expected_cause", "expected_message", "detail_fragment"),
    [
        (
            _respond(b""),
            "ValueError",
            "llama.cpp returned an invalid response.",
            "empty response",
        ),
        (
            _respond(b"[]"),
            "ValueError",
            "llama.cpp returned an invalid response.",
            "non-object JSON",
        ),
        (
            _respond(b"{broken"),
            "JSONDecodeError",
            "llama.cpp returned an invalid response.",
            "JSONDecodeError",
        ),
        (
            _respond(b"\xff"),
            "UnicodeDecodeError",
            "llama.cpp returned an invalid response.",
            "UnicodeDecodeError",
        ),
        (
            _respond({"status": "loading"}),
            "ValueError",
            "llama.cpp returned an invalid response.",
            "did not report status ok",
        ),
        (
            _read_raise(IncompleteRead(b"abc", 10)),
            "IncompleteRead",
            "llama.cpp returned an incomplete or invalid response.",
            "IncompleteRead",
        ),
        (
            _raise(BadStatusLine("bad status")),
            "BadStatusLine",
            "llama.cpp returned an incomplete or invalid response.",
            "BadStatusLine",
        ),
    ],
    ids=[
        "empty-body",
        "non-object-json",
        "invalid-json",
        "invalid-utf8",
        "health-not-ok",
        "incomplete-read",
        "bad-status-line",
    ],
)
def test_provider_status_invalid_responses_are_degraded(
    monkeypatch: pytest.MonkeyPatch,
    handler: Callable[[str, str], FakeResponse],
    expected_cause: str,
    expected_message: str,
    detail_fragment: str,
) -> None:
    recorder = Recorder(handler)
    monkeypatch.setattr("noema.providers.llamacpp.urlopen", recorder)
    provider = LlamaCppModelProvider()

    status = provider.provider_status()

    assert status.state is ProviderStatusState.DEGRADED
    assert status.message == expected_message
    assert status.error is not None
    assert status.error.code == "llamacpp_error"
    assert status.error.user_message == expected_message
    assert status.error.cause == expected_cause
    assert status.error.technical_detail is not None
    assert detail_fragment in status.error.technical_detail


@pytest.mark.parametrize(
    ("handler", "expected_cause", "expected_message", "detail_fragment"),
    [
        (
            _raise(URLError(ConnectionRefusedError("refused"))),
            "ConnectionRefusedError",
            "llama.cpp refused the connection.",
            "ConnectionRefusedError",
        ),
        (
            _raise(URLError(TimeoutError("connect timed out"))),
            "TimeoutError",
            "llama.cpp did not respond in time.",
            "TimeoutError",
        ),
        (
            _raise(TimeoutError("direct timeout")),
            "TimeoutError",
            "llama.cpp did not respond in time.",
            "direct timeout",
        ),
        (
            _read_raise(TimeoutError("read timeout")),
            "TimeoutError",
            "llama.cpp did not respond in time.",
            "read timeout",
        ),
        (
            _raise(ConnectionRefusedError("refused")),
            "ConnectionRefusedError",
            "llama.cpp refused the connection.",
            "refused",
        ),
        (
            _raise(ConnectionResetError("reset")),
            "ConnectionResetError",
            "llama.cpp connection was interrupted.",
            "reset",
        ),
        (
            _raise(URLError(ConnectionResetError("wrapped reset"))),
            "ConnectionResetError",
            "llama.cpp connection was interrupted.",
            "ConnectionResetError",
        ),
        (
            _raise(RemoteDisconnected("closed")),
            "RemoteDisconnected",
            "llama.cpp connection was interrupted.",
            "closed",
        ),
        (
            _raise(URLError("generic failure")),
            "URLError",
            "llama.cpp connection failed.",
            "generic failure",
        ),
        (
            _raise(OSError("network error")),
            "OSError",
            "llama.cpp connection failed.",
            "network error",
        ),
    ],
    ids=[
        "url-error-refused",
        "url-error-timeout",
        "timeout-direct",
        "read-timeout",
        "refused-direct",
        "connection-reset",
        "url-error-connection-reset",
        "remote-disconnected",
        "url-error-generic",
        "os-error",
    ],
)
def test_provider_status_transport_errors_are_unknown(
    monkeypatch: pytest.MonkeyPatch,
    handler: Callable[[str, str], FakeResponse],
    expected_cause: str,
    expected_message: str,
    detail_fragment: str,
) -> None:
    recorder = Recorder(handler)
    monkeypatch.setattr("noema.providers.llamacpp.urlopen", recorder)
    provider = LlamaCppModelProvider()

    status = provider.provider_status()

    assert status.state is ProviderStatusState.UNKNOWN
    assert status.message == expected_message
    assert status.error is not None
    assert status.error.code == "provider_unavailable"
    assert status.error.user_message == expected_message
    assert status.error.cause == expected_cause
    assert status.error.technical_detail is not None
    assert detail_fragment in status.error.technical_detail


def test_list_installed_maps_single_model_without_raw_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorder = Recorder(_respond(MODEL_BODY))
    monkeypatch.setattr("noema.providers.llamacpp.urlopen", recorder)

    models = LlamaCppModelProvider().list_installed()

    assert len(models) == 1
    model = models[0]
    assert model.id == "noema-probe"
    assert model.name == "noema-probe"
    assert model.provider_id == "llamacpp"
    assert model.state is ModelState.INSTALLED
    assert model.context_window == 8192
    assert model.size_bytes == 2497293931
    assert model.family is None
    assert model.parameter_size is None
    assert model.quantization is None
    assert model.digest is None
    assert model.modified_at is None
    assert model.metadata == {}
    assert model.capabilities.states == {}
    assert recorder.requests == [("GET", "/v1/models", 5.0)]


def test_list_installed_valid_empty_inventory(monkeypatch: pytest.MonkeyPatch) -> None:
    recorder = Recorder(_respond({"object": "list", "data": []}))
    monkeypatch.setattr("noema.providers.llamacpp.urlopen", recorder)

    assert LlamaCppModelProvider().list_installed() == []
    assert recorder.requests == [("GET", "/v1/models", 5.0)]


def test_list_installed_rejects_multiple_models_in_single_model_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    body = {
        "object": "list",
        "data": [
            {"id": "first"},
            {"id": "second"},
        ],
    }
    monkeypatch.setattr("noema.providers.llamacpp.urlopen", Recorder(_respond(body)))

    with pytest.raises(ValueError, match="more than one model in single-model mode"):
        LlamaCppModelProvider().list_installed()


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"data": None},
        {"data": {}},
        {"data": [1]},
        {"data": [{"name": "missing-id"}]},
        {"data": [{"id": ""}]},
        {"data": [{"id": "   "}]},
        {"data": [{"id": 5}]},
    ],
    ids=[
        "missing-data",
        "null-data",
        "object-data",
        "non-object-entry",
        "missing-id",
        "empty-id",
        "blank-id",
        "non-string-id",
    ],
)
def test_list_installed_rejects_malformed_responses(
    monkeypatch: pytest.MonkeyPatch,
    body: dict[str, object],
) -> None:
    monkeypatch.setattr("noema.providers.llamacpp.urlopen", Recorder(_respond(body)))

    with pytest.raises(ValueError):
        LlamaCppModelProvider().list_installed()


@pytest.mark.parametrize(
    ("meta", "expected_context", "expected_size"),
    [
        (None, None, None),
        ("invalid", None, None),
        ({"n_ctx_train": 131072}, None, None),
        ({"n_ctx": "8192", "size": True}, None, None),
        ({"n_ctx": 0, "size": -1}, None, None),
        ({"n_ctx": 4096, "n_ctx_train": 131072, "size": 123}, 4096, 123),
    ],
    ids=[
        "missing-meta",
        "non-object-meta",
        "training-context-only",
        "invalid-types",
        "non-positive-values",
        "valid-effective-context",
    ],
)
def test_list_installed_optional_meta_fields(
    monkeypatch: pytest.MonkeyPatch,
    meta: object,
    expected_context: int | None,
    expected_size: int | None,
) -> None:
    body = {"data": [{"id": "model-a", "meta": meta}]}
    monkeypatch.setattr("noema.providers.llamacpp.urlopen", Recorder(_respond(body)))

    model = LlamaCppModelProvider().list_installed()[0]

    assert model.context_window == expected_context
    assert model.size_bytes == expected_size


def test_inspect_model_checks_identity_and_prefers_props_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(method: str, path: str) -> FakeResponse:
        del method
        if path == "/v1/models":
            return FakeResponse(json.dumps(MODEL_BODY).encode("utf-8"))
        if path == "/props":
            return FakeResponse(json.dumps(PROPS_BODY).encode("utf-8"))
        raise AssertionError(f"unexpected path: {path}")

    recorder = Recorder(handler)
    monkeypatch.setattr("noema.providers.llamacpp.urlopen", recorder)

    model = LlamaCppModelProvider().inspect_model("noema-probe")

    assert model.id == "noema-probe"
    assert model.context_window == 4096
    assert model.size_bytes == 2497293931
    assert model.metadata == {}
    assert recorder.requests == [
        ("GET", "/v1/models", 5.0),
        ("GET", "/props", 5.0),
    ]


@pytest.mark.parametrize(
    "props",
    [
        {"model_alias": "other-model", "default_generation_settings": {"n_ctx": 4096}},
        {"model_path": "/models/other.gguf", "default_generation_settings": {"n_ctx": 4096}},
        {"model_alias": 42},
    ],
    ids=["wrong-alias", "missing-alias", "non-string-alias"],
)
def test_inspect_model_rejects_props_identity_mismatch(
    monkeypatch: pytest.MonkeyPatch,
    props: dict[str, object],
) -> None:
    def handler(method: str, path: str) -> FakeResponse:
        del method
        if path == "/v1/models":
            return FakeResponse(json.dumps(MODEL_BODY).encode("utf-8"))
        if path == "/props":
            return FakeResponse(json.dumps(props).encode("utf-8"))
        raise AssertionError(f"unexpected path: {path}")

    monkeypatch.setattr("noema.providers.llamacpp.urlopen", Recorder(handler))

    with pytest.raises(ValueError, match="identity does not match"):
        LlamaCppModelProvider().inspect_model("noema-probe")


def test_inspect_model_accepts_model_path_identity_when_alias_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model_id = "/models/noema-probe.gguf"
    model_body = {"data": [{"id": model_id, "meta": {"size": 100}}]}
    props = {
        "model_path": model_id,
        "default_generation_settings": {"n_ctx": 2048},
    }

    def handler(method: str, path: str) -> FakeResponse:
        del method
        if path == "/v1/models":
            return FakeResponse(json.dumps(model_body).encode("utf-8"))
        if path == "/props":
            return FakeResponse(json.dumps(props).encode("utf-8"))
        raise AssertionError(f"unexpected path: {path}")

    monkeypatch.setattr("noema.providers.llamacpp.urlopen", Recorder(handler))

    model = LlamaCppModelProvider().inspect_model(model_id)

    assert model.id == model_id
    assert model.context_window == 2048
    assert model.size_bytes == 100


@pytest.mark.parametrize("raw", [b"", b"[]", b"{broken", b"\xff"])
def test_inspect_model_rejects_invalid_props_response(
    monkeypatch: pytest.MonkeyPatch,
    raw: bytes,
) -> None:
    def handler(method: str, path: str) -> FakeResponse:
        del method
        if path == "/v1/models":
            return FakeResponse(json.dumps(MODEL_BODY).encode("utf-8"))
        if path == "/props":
            return FakeResponse(raw)
        raise AssertionError(f"unexpected path: {path}")

    monkeypatch.setattr("noema.providers.llamacpp.urlopen", Recorder(handler))

    with pytest.raises(ValueError):
        LlamaCppModelProvider().inspect_model("noema-probe")


@pytest.mark.parametrize("body", [{"object": "list", "data": []}, {"data": [{"id": "other"}]}])
def test_inspect_model_unknown_model_does_not_call_props(
    monkeypatch: pytest.MonkeyPatch,
    body: dict[str, object],
) -> None:
    recorder = Recorder(_respond(body))
    monkeypatch.setattr("noema.providers.llamacpp.urlopen", recorder)

    with pytest.raises(ValueError, match=r"Model not found in llama\.cpp: noema-probe"):
        LlamaCppModelProvider().inspect_model("noema-probe")
    assert recorder.requests == [("GET", "/v1/models", 5.0)]


@pytest.mark.parametrize(
    "props",
    [
        {"model_alias": "noema-probe"},
        {"model_alias": "noema-probe", "default_generation_settings": None},
        {"model_alias": "noema-probe", "default_generation_settings": {"n_ctx": "bad"}},
    ],
    ids=["missing-context", "null-settings", "invalid-context"],
)
def test_inspect_model_missing_props_context_never_uses_training_context(
    monkeypatch: pytest.MonkeyPatch,
    props: dict[str, object],
) -> None:
    body = {
        "data": [
            {
                "id": "noema-probe",
                "meta": {"n_ctx_train": 131072, "size": 100},
            }
        ]
    }

    def handler(method: str, path: str) -> FakeResponse:
        del method
        if path == "/v1/models":
            return FakeResponse(json.dumps(body).encode("utf-8"))
        if path == "/props":
            return FakeResponse(json.dumps(props).encode("utf-8"))
        raise AssertionError(f"unexpected path: {path}")

    monkeypatch.setattr("noema.providers.llamacpp.urlopen", Recorder(handler))

    model = LlamaCppModelProvider().inspect_model("noema-probe")
    assert model.context_window is None
    assert model.size_bytes == 100


def test_unsupported_operations_never_call_llamacpp(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def forbidden(request: object, timeout: float) -> FakeResponse:
        del request, timeout
        raise AssertionError("llama.cpp must not be called for unsupported operations")

    monkeypatch.setattr("noema.providers.llamacpp.urlopen", forbidden)
    manager = ModelManager([LlamaCppModelProvider()])

    with pytest.raises(ValueError, match="does not support model catalog"):
        manager.list_available("llamacpp")

    for action in ("install", "remove"):
        operation = getattr(manager, f"{action}_model")("llamacpp", "demo:test")
        assert operation.status is ModelOperationStatus.FAILED
        assert operation.error is not None
        assert operation.error.code == "unsupported_operation"

    assert manager.diagnostic_snapshot("llamacpp") is None


def test_coexistence_with_ollama_in_model_manager(monkeypatch: pytest.MonkeyPatch) -> None:
    def llama_handler(method: str, path: str) -> FakeResponse:
        del method
        if path == "/health":
            return FakeResponse(b'{"status": "ok"}')
        if path == "/v1/models":
            return FakeResponse(json.dumps(MODEL_BODY).encode("utf-8"))
        if path == "/props":
            return FakeResponse(json.dumps(PROPS_BODY).encode("utf-8"))
        raise AssertionError(f"unexpected llama.cpp path: {path}")

    def ollama_handler(method: str, path: str) -> FakeResponse:
        del method
        if path == "/api/tags":
            return FakeResponse(b'{"models": [{"name": "qwen3:4b", "size": 1024}]}')
        raise AssertionError(f"unexpected Ollama path: {path}")

    monkeypatch.setattr("noema.providers.llamacpp.urlopen", Recorder(llama_handler))
    monkeypatch.setattr("noema.providers.ollama.urlopen", Recorder(ollama_handler))
    manager = ModelManager([OllamaModelProvider(), LlamaCppModelProvider()])

    assert [provider.id for provider in manager.providers()] == ["ollama", "llamacpp"]
    assert manager.provider_status("ollama").state is ProviderStatusState.RUNNING
    assert manager.provider_status("llamacpp").state is ProviderStatusState.RUNNING
    assert [model.id for model in manager.list_installed("ollama")] == ["qwen3:4b"]
    assert [model.id for model in manager.list_installed("llamacpp")] == ["noema-probe"]
    inspected = manager.inspect_model("llamacpp", "noema-probe")
    assert inspected is not None
    assert inspected.context_window == 4096


def test_read_only_surface_only_uses_allowed_get_endpoints(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(method: str, path: str) -> FakeResponse:
        del method
        if path == "/health":
            return FakeResponse(b'{"status": "ok"}')
        if path == "/v1/models":
            return FakeResponse(json.dumps(MODEL_BODY).encode("utf-8"))
        if path == "/props":
            return FakeResponse(json.dumps(PROPS_BODY).encode("utf-8"))
        raise AssertionError(f"unexpected path: {path}")

    recorder = Recorder(handler)
    monkeypatch.setattr("noema.providers.llamacpp.urlopen", recorder)
    provider = LlamaCppModelProvider()

    provider.descriptor()
    provider.provider_status()
    provider.list_installed()
    provider.inspect_model("noema-probe")

    paths = [path for _, path, _ in recorder.requests]
    assert set(paths) <= {"/health", "/v1/models", "/props"}
    assert all(method == "GET" for method, _, _ in recorder.requests)
    for forbidden in (
        "/models/load",
        "/models/unload",
        "/models",
        "/completion",
        "/v1/chat/completions",
    ):
        assert forbidden not in paths
