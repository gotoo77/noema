from __future__ import annotations

import io
import json
import re
import time
from typing import Any
from unittest.mock import patch
from urllib.parse import urlencode

import pytest

from noema.lifecycle.manager import ModelManager
from noema.lifecycle.models import (
    ModelDescriptor,
    ModelError,
    ModelOperation,
    ModelOperationStatus,
    ModelState,
    ProviderDescriptor,
    ProviderStatus,
    ProviderStatusState,
)
from noema.models import CapabilityState, ResourceCapabilities
from noema.providers import LlamaCppModelProvider, OllamaModelProvider
from noema.web import ModelManagerWebApp, render_index
from noema.web.app import _handler_for, main
from noema.web.diagnostics import render_diagnostics

OLLAMA_GET = "noema.providers.ollama_snapshot._get"


class FakeHTTPResponse:
    def __init__(self, body: dict[str, Any]) -> None:
        self._body = json.dumps(body).encode("utf-8")

    def __enter__(self) -> FakeHTTPResponse:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def read(self) -> bytes:
        return self._body


def _ollama_urlopen(request: object, timeout: float) -> FakeHTTPResponse:
    del timeout
    path = str(getattr(request, "full_url", ""))
    if path.endswith("/api/tags"):
        return FakeHTTPResponse(
            {
                "models": [
                    {
                        "name": "smollm2:360m",
                        "size": 725553792,
                        "details": {
                            "family": "llama",
                            "parameter_size": "361.82M",
                            "quantization_level": "F16",
                        },
                    }
                ]
            }
        )
    raise AssertionError(f"unexpected Ollama request: {path}")


def _llamacpp_urlopen(request: object, timeout: float) -> FakeHTTPResponse:
    del timeout
    path = str(getattr(request, "full_url", ""))
    if path.endswith("/health"):
        return FakeHTTPResponse({"status": "ok"})
    if path.endswith("/v1/models"):
        return FakeHTTPResponse(
            {
                "data": [
                    {
                        "id": "noema-smoke",
                        "meta": {
                            "n_ctx": 2048,
                            "n_ctx_train": 8192,
                            "size": 723767040,
                            "ftype": "F16",
                        },
                    }
                ]
            }
        )
    raise AssertionError(f"unexpected llama.cpp request: {path}")


def _section(page: str, provider_id: str) -> str:
    start = page.index(f"<section id='provider-{provider_id}'>")
    end = page.find("<section id='provider-", start + 1)
    return page[start:] if end == -1 else page[start:end]


def _descriptor(
    provider_id: str,
    name: str,
    *,
    installation: CapabilityState = CapabilityState.SUPPORTED,
    removal: CapabilityState = CapabilityState.SUPPORTED,
    catalog: CapabilityState = CapabilityState.UNSUPPORTED,
) -> ProviderDescriptor:
    return ProviderDescriptor(
        id=provider_id,
        name=name,
        kind="local-model-runtime",
        location=f"http://127.0.0.1:{11434 if provider_id == 'ollama' else 9931}",
        capabilities=ResourceCapabilities(
            {
                "model_inventory": CapabilityState.SUPPORTED,
                "model_inspection": CapabilityState.SUPPORTED,
                "model_installation": installation,
                "model_removal": removal,
                "remote_catalog": catalog,
                "operation_progress": CapabilityState.UNSUPPORTED,
            }
        ),
    )


class StubProvider:
    def __init__(
        self,
        provider_id: str,
        name: str,
        *,
        installation: CapabilityState = CapabilityState.SUPPORTED,
        removal: CapabilityState = CapabilityState.SUPPORTED,
        catalog: CapabilityState = CapabilityState.UNSUPPORTED,
        status: ProviderStatusState = ProviderStatusState.RUNNING,
        status_message: str | None = None,
        status_error: Exception | None = None,
        models: list[ModelDescriptor] | None = None,
        inventory_error: Exception | None = None,
        events: list[str] | None = None,
        delay_s: float = 0.0,
    ) -> None:
        self._descriptor = _descriptor(
            provider_id,
            name,
            installation=installation,
            removal=removal,
            catalog=catalog,
        )
        self._status = status
        self._status_message = status_message
        self._status_error = status_error
        self._models = models if models is not None else []
        self._inventory_error = inventory_error
        self._events = events
        self._delay_s = delay_s

    def _record(self, value: str) -> None:
        if self._events is not None:
            self._events.append(value)

    def descriptor(self) -> ProviderDescriptor:
        return self._descriptor

    def provider_status(self) -> ProviderStatus:
        self._record(f"{self._descriptor.id}:status:start")
        if self._delay_s:
            time.sleep(self._delay_s)
        try:
            if self._status_error is not None:
                raise self._status_error
            return ProviderStatus(
                provider_id=self._descriptor.id,
                state=self._status,
                message=self._status_message or f"{self._descriptor.name} status.",
                error=(
                    ModelError(code="stub_error", user_message="Stub status error.")
                    if self._status in {ProviderStatusState.DEGRADED, ProviderStatusState.UNKNOWN}
                    else None
                ),
            )
        finally:
            self._record(f"{self._descriptor.id}:status:end")

    def list_installed(self) -> list[ModelDescriptor]:
        self._record(f"{self._descriptor.id}:list_installed:start")
        if self._delay_s:
            time.sleep(self._delay_s)
        try:
            if self._inventory_error is not None:
                raise self._inventory_error
            return list(self._models)
        finally:
            self._record(f"{self._descriptor.id}:list_installed:end")

    def install_model(self, model_id: str, *, on_event: object = None) -> ModelOperation:
        del on_event
        self._record(f"{self._descriptor.id}:install:{model_id}")
        return ModelOperation(
            provider_id=self._descriptor.id,
            model_id=model_id,
            action="install",
            status=ModelOperationStatus.SUCCEEDED,
        )

    def remove_model(self, model_id: str, *, on_event: object = None) -> ModelOperation:
        del on_event
        self._record(f"{self._descriptor.id}:remove:{model_id}")
        return ModelOperation(
            provider_id=self._descriptor.id,
            model_id=model_id,
            action="remove",
            status=ModelOperationStatus.SUCCEEDED,
        )


def _model(provider_id: str, model_id: str, **kwargs: Any) -> ModelDescriptor:
    return ModelDescriptor(
        id=model_id,
        name=model_id,
        provider_id=provider_id,
        state=ModelState.INSTALLED,
        **kwargs,
    )


def test_main_registers_ollama_then_llamacpp_with_default_hosts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    def fake_serve(app: ModelManagerWebApp, *, host: str, port: int) -> None:
        captured.update(app=app, host=host, port=port)

    monkeypatch.setattr("noema.web.app.serve", fake_serve)

    assert main([]) == 0
    app = captured["app"]
    assert isinstance(app, ModelManagerWebApp)
    providers = app.manager.providers()
    assert [(p.id, p.name, p.location) for p in providers] == [
        ("ollama", "Ollama", "http://127.0.0.1:11434"),
        ("llamacpp", "llama.cpp", "http://127.0.0.1:9931"),
    ]
    assert captured["host"] == "127.0.0.1"
    assert captured["port"] == 8765


def test_main_accepts_custom_provider_hosts(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    def fake_serve(app: ModelManagerWebApp, *, host: str, port: int) -> None:
        del host, port
        captured["app"] = app

    monkeypatch.setattr("noema.web.app.serve", fake_serve)

    assert (
        main(
            [
                "--ollama-host",
                "http://127.0.0.1:12345",
                "--llamacpp-host",
                "http://127.0.0.1:54321",
            ]
        )
        == 0
    )
    app = captured["app"]
    assert isinstance(app, ModelManagerWebApp)
    assert [p.location for p in app.manager.providers()] == [
        "http://127.0.0.1:12345",
        "http://127.0.0.1:54321",
    ]


def test_render_index_shows_ollama_and_llamacpp_simultaneously(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("noema.providers.ollama.urlopen", _ollama_urlopen)
    monkeypatch.setattr("noema.providers.llamacpp.urlopen", _llamacpp_urlopen)

    manager = ModelManager([OllamaModelProvider(), LlamaCppModelProvider()])
    page = render_index(manager)

    assert "<nav aria-label='Providers'>" in page
    assert "<a href='#provider-ollama'>Ollama</a>" in page
    assert "<a href='#provider-llamacpp'>llama.cpp</a>" in page
    assert page.index("id='provider-ollama'") < page.index("id='provider-llamacpp'")

    ollama = _section(page, "ollama")
    llamacpp = _section(page, "llamacpp")

    assert "Ollama is reachable." in ollama
    assert "smollm2:360m" in ollama
    assert "action='/install'" in ollama
    assert "Uninstall" in ollama

    assert "llama.cpp is reachable." in llamacpp
    assert "noema-smoke" in llamacpp
    assert "<dt>Context</dt><dd>2048</dd>" in llamacpp
    assert "8192" not in llamacpp
    assert "<dt>Family</dt>" not in llamacpp
    assert "<dt>Parameters</dt>" not in llamacpp
    assert "<dt>Quantization</dt>" not in llamacpp
    assert "action='/install'" not in llamacpp
    assert "Install model" not in llamacpp
    assert "action='/remove'" not in llamacpp
    assert "Uninstall" not in llamacpp
    assert "Ollama" not in llamacpp
    assert "qwen3:4b" not in llamacpp
    assert "Model installation is not supported by this provider." in llamacpp


@pytest.mark.parametrize(
    ("installation", "removal"),
    [
        (CapabilityState.UNSUPPORTED, CapabilityState.UNSUPPORTED),
        (CapabilityState.UNKNOWN, CapabilityState.UNKNOWN),
        (CapabilityState.SUPPORTED, CapabilityState.UNSUPPORTED),
        (CapabilityState.UNSUPPORTED, CapabilityState.SUPPORTED),
        (CapabilityState.SUPPORTED, CapabilityState.SUPPORTED),
    ],
)
def test_forms_follow_strict_supported_capability(
    installation: CapabilityState,
    removal: CapabilityState,
) -> None:
    provider = StubProvider(
        "stub",
        "Stub",
        installation=installation,
        removal=removal,
        models=[_model("stub", "stub:1")],
    )

    page = render_index(ModelManager([provider]))
    section = _section(page, "stub")

    if installation is CapabilityState.SUPPORTED:
        assert "action='/install'" in section
        assert "Install model" in section
    else:
        assert "action='/install'" not in section
        assert "Install model" not in section
        if installation is CapabilityState.UNSUPPORTED:
            assert "Model installation is not supported by this provider." in section
        else:
            assert "Model installation availability is unknown for this provider." in section

    if removal is CapabilityState.SUPPORTED:
        assert "action='/remove'" in section
        assert "Uninstall" in section
    else:
        assert "action='/remove'" not in section
        assert "Uninstall" not in section


def test_remote_catalog_hint_and_placeholder_are_provider_neutral() -> None:
    provider = StubProvider(
        "manual",
        "Manual",
        installation=CapabilityState.SUPPORTED,
        removal=CapabilityState.SUPPORTED,
        catalog=CapabilityState.UNSUPPORTED,
    )

    page = render_index(ModelManager([provider]))
    section = _section(page, "manual")

    assert "Remote catalog unavailable for this provider." in section
    assert "Enter a model identifier manually." in section
    assert "Ollama" not in section
    assert "placeholder='model-id'" in section


def test_four_provider_states_and_empty_versus_unavailable_inventory() -> None:
    running = StubProvider(
        "run",
        "Run",
        status=ProviderStatusState.RUNNING,
        models=[_model("run", "run:1")],
    )
    degraded = StubProvider(
        "deg",
        "Degraded",
        status=ProviderStatusState.DEGRADED,
        status_message="Degraded status.",
        models=[],
    )
    unknown = StubProvider(
        "unk",
        "Unknown",
        status=ProviderStatusState.UNKNOWN,
        status_message="Unknown status.",
        inventory_error=RuntimeError("inventory boom raw detail"),
    )
    stopped = StubProvider(
        "stop",
        "Stopped",
        status=ProviderStatusState.STOPPED,
        status_message="Stopped status.",
        models=[],
    )

    page = render_index(ModelManager([running, degraded, unknown, stopped]))

    for provider_id, state in (
        ("run", "running"),
        ("deg", "degraded"),
        ("unk", "unknown"),
        ("stop", "stopped"),
    ):
        section = _section(page, provider_id)
        assert f"<dt>Status</dt><dd>{state}</dd>" in section

    assert "run:1" in _section(page, "run")
    degraded_section = _section(page, "deg")
    assert "No installed models reported." in degraded_section
    assert "Model inventory unavailable." not in degraded_section
    unknown_section = _section(page, "unk")
    assert "Model inventory unavailable." in unknown_section
    assert "No installed models reported." not in unknown_section
    assert "inventory boom raw detail" not in page
    assert "RuntimeError" not in page
    assert "No installed models reported." in _section(page, "stop")


def test_status_exception_is_isolated_and_hides_raw_detail() -> None:
    broken = StubProvider(
        "broken",
        "Broken",
        status_error=RuntimeError("status boom raw detail"),
        models=[_model("broken", "broken:1")],
    )
    healthy = StubProvider("healthy", "Healthy", models=[_model("healthy", "healthy:1")])

    page = render_index(ModelManager([broken, healthy]))

    broken_section = _section(page, "broken")
    assert "Provider status unavailable." in broken_section
    assert "status boom raw detail" not in page
    assert "RuntimeError" not in page
    assert "broken:1" in broken_section
    assert "<dt>Status</dt><dd>unknown</dd>" in broken_section
    healthy_section = _section(page, "healthy")
    assert "Healthy is reachable." in healthy_section or "Healthy status." in healthy_section
    assert "<dt>Status</dt><dd>running</dd>" in healthy_section
    assert "healthy:1" in healthy_section


def test_web_render_is_logically_independent_but_not_temporally_independent() -> None:
    events: list[str] = []
    delay_s = 0.1
    slow = StubProvider(
        "slow",
        "Slow",
        models=[_model("slow", "slow:1")],
        events=events,
        delay_s=delay_s,
    )
    fast = StubProvider(
        "fast",
        "Fast",
        models=[_model("fast", "fast:1")],
        events=events,
    )

    started = time.monotonic()
    page = render_index(ModelManager([slow, fast]))
    elapsed = time.monotonic() - started

    assert events == [
        "slow:status:start",
        "slow:status:end",
        "slow:list_installed:start",
        "slow:list_installed:end",
        "fast:status:start",
        "fast:status:end",
        "fast:list_installed:start",
        "fast:list_installed:end",
    ]
    assert elapsed >= delay_s * 2
    assert "slow:1" in _section(page, "slow")
    assert "fast:1" in _section(page, "fast")


def test_slow_failing_provider_does_not_hide_next_provider() -> None:
    slow_failing = StubProvider(
        "slow-fail",
        "Slow Failure",
        inventory_error=RuntimeError("slow inventory failure"),
        delay_s=0.05,
    )
    fast = StubProvider("fast-ok", "Fast OK", models=[_model("fast-ok", "fast:1")])

    page = render_index(ModelManager([slow_failing, fast]))

    slow_section = _section(page, "slow-fail")
    assert "Model inventory unavailable." in slow_section
    assert "No installed models reported." not in slow_section
    assert "slow inventory failure" not in page
    assert "fast:1" in _section(page, "fast-ok")
    assert "No installed models reported." not in _section(page, "fast-ok")


def test_unsupported_mutations_are_rejected_without_llamacpp_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def forbidden(request: object, timeout: float) -> FakeHTTPResponse:
        del request, timeout
        raise AssertionError("llama.cpp must not be called for unsupported mutations")

    monkeypatch.setattr("noema.providers.llamacpp.urlopen", forbidden)
    manager = ModelManager([LlamaCppModelProvider()])

    install = manager.install_model("llamacpp", "noema-smoke")
    remove = manager.remove_model("llamacpp", "noema-smoke")

    for operation, action in ((install, "install"), (remove, "remove")):
        assert operation.action == action
        assert operation.status is ModelOperationStatus.FAILED
        assert operation.error is not None
        assert operation.error.code == "unsupported_operation"
        assert operation.error.retryable is False


def test_diagnostics_keep_ollama_detail_and_generic_llamacpp_message() -> None:
    manager = ModelManager([OllamaModelProvider(), LlamaCppModelProvider()])
    with patch(OLLAMA_GET, side_effect=[{"version": "0.40.22"}, {"models": []}]):
        page = render_diagnostics(manager, css="")

    assert "Disponible" in page
    assert "Aucun mod\u00e8le charg\u00e9." in page
    assert "Diagnostic non disponible pour ce fournisseur." in page


def _csrf_token(app: ModelManagerWebApp) -> str:
    match = re.search(r"name='csrf_token' value='([^']+)'", app.index())
    assert match is not None
    return match.group(1)


def _post_install(
    app: ModelManagerWebApp,
    *,
    origin: str = "http://127.0.0.1:8765",
) -> tuple[Any, list[int]]:
    body = urlencode(
        {
            "provider_id": "llamacpp",
            "model_id": "noema-smoke",
            "csrf_token": _csrf_token(app),
        }
    ).encode("utf-8")
    handler = object.__new__(_handler_for(app))
    handler.path = "/install"
    handler.server = type("Server", (), {"server_address": ("127.0.0.1", 8765)})()
    handler.client_address = ("127.0.0.1", 50000)
    handler.headers = _Headers(
        {
            "Host": "127.0.0.1:8765",
            "Origin": origin,
            "Sec-Fetch-Site": "same-origin",
            "Content-Type": "application/x-www-form-urlencoded",
            "Content-Length": str(len(body)),
        }
    )
    handler.rfile = io.BytesIO(body)
    handler.wfile = io.BytesIO()
    responses: list[int] = []

    def send_response(code: int, message: object = None) -> None:
        del message
        responses.append(code)

    with (
        patch.object(handler, "send_response", send_response),
        patch.object(handler, "send_header"),
        patch.object(handler, "end_headers"),
        patch.object(handler, "send_error") as error,
    ):
        handler.do_POST()
    return error, responses


def _mixed_app(monkeypatch: pytest.MonkeyPatch) -> ModelManagerWebApp:
    monkeypatch.setattr("noema.providers.llamacpp.urlopen", _llamacpp_urlopen)
    return ModelManagerWebApp(
        ModelManager(
            [
                StubProvider("ollama", "Ollama", models=[_model("ollama", "smollm2:360m")]),
                LlamaCppModelProvider(),
            ]
        )
    )


def test_mutation_routes_keep_origin_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    app = _mixed_app(monkeypatch)

    error, responses = _post_install(app, origin="http://127.0.0.1:8766")

    assert error.call_count == 1
    assert error.call_args.args[0] == 403
    assert responses == []
    assert app.last_operation is None


def test_http_install_route_rejects_unsupported_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = _mixed_app(monkeypatch)

    error, responses = _post_install(app)

    assert error.call_count == 0
    assert responses == [303]
    deadline = time.monotonic() + 2
    operation = None
    while time.monotonic() < deadline:
        operation = app.last_operation
        if operation is not None and operation.status is not ModelOperationStatus.RUNNING:
            break
        time.sleep(0.01)
    assert operation is not None
    assert operation.status is ModelOperationStatus.FAILED
    assert operation.error is not None
    assert operation.error.code == "unsupported_operation"


class _Headers:
    def __init__(self, values: dict[str, str]) -> None:
        self._values = values

    def get(self, name: str, default: object = None) -> object:
        for key, value in self._values.items():
            if key.lower() == name.lower():
                return value
        return default

    def get_all(self, name: str) -> list[str] | None:
        for key, value in self._values.items():
            if key.lower() == name.lower():
                return [value]
        return None
