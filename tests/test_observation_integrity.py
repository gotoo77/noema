from __future__ import annotations

from http.client import BadStatusLine, HTTPException, IncompleteRead, RemoteDisconnected
from urllib.error import HTTPError, URLError

import pytest

from noema.lifecycle.manager import ModelManager
from noema.lifecycle.models import (
    ModelDescriptor,
    ModelOperationStatus,
    ProviderDescriptor,
    ProviderStatusState,
)
from noema.providers.ollama import OllamaModelProvider
from noema.web.app import ModelManagerWebApp
from noema.web.diagnostics import render_diagnostics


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


def _respond(body: bytes) -> object:
    def fake_urlopen(request: object, timeout: float) -> FakeResponse:
        del request, timeout
        return FakeResponse(body)

    return fake_urlopen


def _read_raise(exc: Exception) -> object:
    def fake_urlopen(request: object, timeout: float) -> FakeResponse:
        del request, timeout
        return FakeResponse(exc=exc)

    return fake_urlopen


def _raise(exc: Exception) -> object:
    def fake_urlopen(request: object, timeout: float) -> FakeResponse:
        del request, timeout
        raise exc

    return fake_urlopen


class _DescriptorProvider:
    def __init__(self, provider_id: str = "fake", name: str = "Fake Provider") -> None:
        self.provider_id = provider_id
        self.name = name

    def descriptor(self) -> ProviderDescriptor:
        return ProviderDescriptor(id=self.provider_id, name=self.name, kind="test")


class _InventoryProvider(_DescriptorProvider):
    def list_installed(self) -> list[ModelDescriptor]:
        return []


class _InventoryFailureProvider(_DescriptorProvider):
    def list_installed(self) -> list[ModelDescriptor]:
        raise RuntimeError("inventory boom raw detail")


class _StatusFailureProvider(_InventoryProvider):
    def provider_status(self) -> object:
        raise RuntimeError("status boom raw detail")


class _DiagnosticFailureProvider(_DescriptorProvider):
    def diagnostic_snapshot(self) -> object:
        raise RuntimeError("diagnostic boom raw detail")


class _CatalogFailureProvider(_InventoryProvider):
    def descriptor(self) -> ProviderDescriptor:
        descriptor = super().descriptor()
        return ProviderDescriptor(
            id=descriptor.id,
            name=descriptor.name,
            kind=descriptor.kind,
            capabilities=descriptor.capabilities.from_names(
                supported=("model_installation", "remote_catalog")
            ),
        )

    def list_available(self) -> list[ModelDescriptor]:
        raise RuntimeError("catalog boom raw detail")


def test_valid_empty_inventory_is_not_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("noema.providers.ollama.urlopen", _respond(b'{"models": []}'))
    provider = OllamaModelProvider()

    assert provider.list_installed() == []
    status = provider.provider_status()
    assert status.state is ProviderStatusState.RUNNING
    assert status.message == "Ollama is reachable."
    assert status.model_count == 0
    assert status.error is None


def test_valid_non_empty_inventory_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "noema.providers.ollama.urlopen",
        _respond(b'{"models": [{"name": "qwen3:4b", "size": 1024, "digest": "abc"}]}'),
    )
    provider = OllamaModelProvider()

    models = provider.list_installed()
    assert [model.id for model in models] == ["qwen3:4b"]
    status = provider.provider_status()
    assert status.state is ProviderStatusState.RUNNING
    assert status.model_count == 1
    assert status.storage_bytes == 1024
    assert status.error is None


@pytest.mark.parametrize(
    (
        "fake_urlopen",
        "expected_state",
        "expected_code",
        "expected_message",
        "detail_fragment",
        "expected_cause",
    ),
    [
        (
            _respond(b""),
            ProviderStatusState.DEGRADED,
            "ollama_error",
            "Ollama returned an invalid response.",
            "empty response",
            "ValueError",
        ),
        (
            _respond(b"[]"),
            ProviderStatusState.DEGRADED,
            "ollama_error",
            "Ollama returned an invalid response.",
            "non-object JSON",
            "ValueError",
        ),
        (
            _respond(b"{}"),
            ProviderStatusState.DEGRADED,
            "ollama_error",
            "Ollama returned an invalid response.",
            "no valid models list",
            "ValueError",
        ),
        (
            _respond(b'{"models": "bad"}'),
            ProviderStatusState.DEGRADED,
            "ollama_error",
            "Ollama returned an invalid response.",
            "no valid models list",
            "ValueError",
        ),
        (
            _respond(b'{"models": [{"name": "ok:1"}, {"bad": 1}]}'),
            ProviderStatusState.DEGRADED,
            "ollama_error",
            "Ollama returned an invalid response.",
            "malformed model entry",
            "ValueError",
        ),
        (
            _respond(b'{"models": [{"name": "   "}]}'),
            ProviderStatusState.DEGRADED,
            "ollama_error",
            "Ollama returned an invalid response.",
            "malformed model entry",
            "ValueError",
        ),
        (
            _respond(b"{broken"),
            ProviderStatusState.DEGRADED,
            "ollama_error",
            "Ollama returned an invalid response.",
            "JSONDecodeError",
            "JSONDecodeError",
        ),
        (
            _respond(b"\xff"),
            ProviderStatusState.DEGRADED,
            "ollama_error",
            "Ollama returned an invalid response.",
            "UnicodeDecodeError",
            "UnicodeDecodeError",
        ),
        (
            _raise(HTTPError("http://127.0.0.1:11434/api/tags", 500, "Server Error", {}, None)),
            ProviderStatusState.DEGRADED,
            "ollama_error",
            "Ollama returned an HTTP error.",
            "HTTP 500",
            "HTTPError",
        ),
        (
            _raise(URLError(ConnectionRefusedError("refused"))),
            ProviderStatusState.UNKNOWN,
            "provider_unavailable",
            "Ollama refused the connection.",
            "ConnectionRefusedError",
            "ConnectionRefusedError",
        ),
        (
            _raise(URLError(TimeoutError("connect timed out"))),
            ProviderStatusState.UNKNOWN,
            "provider_unavailable",
            "Ollama did not respond in time.",
            "TimeoutError",
            "TimeoutError",
        ),
        (
            _raise(TimeoutError("direct timeout")),
            ProviderStatusState.UNKNOWN,
            "provider_unavailable",
            "Ollama did not respond in time.",
            "direct timeout",
            "TimeoutError",
        ),
        (
            _read_raise(TimeoutError("The read operation timed out")),
            ProviderStatusState.UNKNOWN,
            "provider_unavailable",
            "Ollama did not respond in time.",
            "read operation timed out",
            "TimeoutError",
        ),
        (
            _raise(ConnectionRefusedError("refused")),
            ProviderStatusState.UNKNOWN,
            "provider_unavailable",
            "Ollama refused the connection.",
            "refused",
            "ConnectionRefusedError",
        ),
        (
            _raise(URLError(ConnectionResetError("wrapped reset"))),
            ProviderStatusState.UNKNOWN,
            "provider_unavailable",
            "Ollama connection was interrupted.",
            "ConnectionResetError",
            "ConnectionResetError",
        ),
        (
            _raise(URLError("generic failure")),
            ProviderStatusState.UNKNOWN,
            "provider_unavailable",
            "Ollama connection failed.",
            "generic failure",
            "URLError",
        ),
        (
            _raise(ConnectionResetError("reset")),
            ProviderStatusState.UNKNOWN,
            "provider_unavailable",
            "Ollama connection was interrupted.",
            "reset",
            "ConnectionResetError",
        ),
        (
            _raise(RemoteDisconnected("closed")),
            ProviderStatusState.UNKNOWN,
            "provider_unavailable",
            "Ollama connection was interrupted.",
            "closed",
            "RemoteDisconnected",
        ),
        (
            _read_raise(IncompleteRead(b"abc", 10)),
            ProviderStatusState.DEGRADED,
            "ollama_error",
            "Ollama returned an incomplete or invalid response.",
            "IncompleteRead",
            "IncompleteRead",
        ),
        (
            _raise(BadStatusLine("bad status")),
            ProviderStatusState.DEGRADED,
            "ollama_error",
            "Ollama returned an incomplete or invalid response.",
            "BadStatusLine",
            "BadStatusLine",
        ),
        (
            _raise(OSError("network error")),
            ProviderStatusState.UNKNOWN,
            "provider_unavailable",
            "Ollama connection failed.",
            "network error",
            "OSError",
        ),
    ],
    ids=[
        "empty-body",
        "non-object-json",
        "missing-models",
        "models-not-list",
        "malformed-entry",
        "empty-name",
        "invalid-json",
        "invalid-utf8",
        "http-500",
        "connection-refused-url",
        "timeout-encapsulated",
        "timeout-direct",
        "read-timeout",
        "connection-refused-direct",
        "connection-reset-url-encapsulated",
        "urlerror-generic-reason",
        "connection-reset",
        "remote-disconnected",
        "incomplete-read",
        "bad-status-line",
        "os-error",
    ],
)
def test_provider_observation_errors_are_distinct_from_empty(
    monkeypatch: pytest.MonkeyPatch,
    fake_urlopen: object,
    expected_state: ProviderStatusState,
    expected_code: str,
    expected_message: str,
    detail_fragment: str,
    expected_cause: str,
) -> None:
    monkeypatch.setattr("noema.providers.ollama.urlopen", fake_urlopen)
    provider = OllamaModelProvider()

    with pytest.raises((HTTPError, URLError, OSError, ValueError, HTTPException)):
        provider.list_installed()

    status = provider.provider_status()
    assert status.state is expected_state
    assert status.state is not ProviderStatusState.RUNNING
    assert status.model_count is None
    assert status.message == expected_message
    assert status.error is not None
    assert status.error.code == expected_code
    assert status.error.user_message == expected_message
    assert status.error.cause == expected_cause
    assert status.error.technical_detail is not None
    assert detail_fragment in status.error.technical_detail


@pytest.mark.parametrize("raw", [b"", b"[]", b"{broken", b"\xff"])
def test_inspect_model_rejects_invalid_or_empty_responses(
    monkeypatch: pytest.MonkeyPatch,
    raw: bytes,
) -> None:
    monkeypatch.setattr("noema.providers.ollama.urlopen", _respond(raw))

    with pytest.raises(ValueError):
        OllamaModelProvider().inspect_model("demo:test")


def test_remove_model_allows_empty_success_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("noema.providers.ollama.urlopen", _respond(b""))
    operation = OllamaModelProvider().remove_model("demo:test")
    assert operation.status is ModelOperationStatus.SUCCEEDED
    assert operation.error is None


def test_remove_model_rejects_non_object_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("noema.providers.ollama.urlopen", _respond(b"[]"))
    operation = OllamaModelProvider().remove_model("demo:test")
    assert operation.status is ModelOperationStatus.FAILED
    assert operation.error is not None
    assert operation.error.code == "ollama_error"
    assert operation.error.cause == "ValueError"


def test_manager_normalizes_provider_status_exception() -> None:
    manager = ModelManager([_StatusFailureProvider()])
    status = manager.provider_status("fake")

    assert status.state is ProviderStatusState.UNKNOWN
    assert status.message == "Provider status unavailable."
    assert status.error is not None
    assert status.error.code == "provider_exception"
    assert status.error.cause == "RuntimeError"
    assert status.error.technical_detail is not None
    assert "status boom raw detail" in status.error.technical_detail


def test_manager_and_view_normalize_diagnostic_exception() -> None:
    manager = ModelManager([_DiagnosticFailureProvider()])

    assert manager.diagnostic_snapshot("fake") is None
    page = render_diagnostics(manager, css="")
    assert "Diagnostic non disponible pour ce fournisseur." in page
    assert "diagnostic boom raw detail" not in page
    assert "RuntimeError" not in page


def test_render_diagnostics_survives_manager_exception(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager = ModelManager([_DescriptorProvider()])

    def broken_snapshot(provider_id: str) -> object:
        del provider_id
        raise RuntimeError("diagnostics manager raw detail")

    monkeypatch.setattr(manager, "diagnostic_snapshot", broken_snapshot)
    page = render_diagnostics(manager, css="")
    assert "Diagnostic non disponible pour ce fournisseur." in page
    assert "diagnostics manager raw detail" not in page
    assert "RuntimeError" not in page


def test_manager_does_not_fabricate_empty_inventory_on_exception() -> None:
    manager = ModelManager([_InventoryFailureProvider()])
    with pytest.raises(RuntimeError, match="inventory boom raw detail"):
        manager.list_installed("fake")


def test_provider_without_inventory_is_not_empty() -> None:
    manager = ModelManager([_DescriptorProvider()])
    with pytest.raises(ValueError, match="does not support model inventory"):
        manager.list_installed("fake")

    page = ModelManagerWebApp(manager).index()
    assert "Model inventory unavailable." in page
    assert "No installed models reported." not in page


def test_web_index_does_not_leak_inventory_exception_or_claim_empty() -> None:
    app = ModelManagerWebApp(ModelManager([_InventoryFailureProvider()]))
    page = app.index()

    assert "Model inventory unavailable." in page
    assert "No installed models reported." not in page
    assert "inventory boom raw detail" not in page
    assert "RuntimeError" not in page
    assert "inventory failed" not in page


def test_web_index_survives_status_reporter_exception_without_raw_detail() -> None:
    app = ModelManagerWebApp(ModelManager([_StatusFailureProvider()]))
    page = app.index()

    assert "Provider status unavailable." in page
    assert "status boom raw detail" not in page
    assert "RuntimeError" not in page
    assert "provider_exception" not in page
    assert "No installed models reported." in page


def test_web_index_survives_manager_status_exception(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = ModelManagerWebApp(ModelManager([_InventoryProvider()]))

    def broken_status(provider_id: str) -> object:
        del provider_id
        raise RuntimeError("manager status raw detail")

    monkeypatch.setattr(app.manager, "provider_status", broken_status)
    page = app.index()

    assert "Provider status unavailable." in page
    assert "manager status raw detail" not in page
    assert "RuntimeError" not in page
    assert "No installed models reported." in page


def test_web_index_does_not_present_catalog_failure_as_empty() -> None:
    app = ModelManagerWebApp(ModelManager([_CatalogFailureProvider()]))
    page = app.index()

    assert "Available models unavailable." in page
    assert "No available models reported by this provider." not in page
    assert "catalog boom raw detail" not in page
    assert "RuntimeError" not in page
