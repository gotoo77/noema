from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from threading import Event
from time import monotonic, sleep

from noema import (
    CapabilityState,
    ModelDescriptor,
    ModelError,
    ModelEvent,
    ModelEventKind,
    ModelManager,
    ModelOperation,
    ModelOperationStatus,
    ModelProgress,
    ModelState,
    ProviderDescriptor,
    ProviderStatus,
    ProviderStatusState,
    ResourceCapabilities,
)
from noema.providers import OllamaModelProvider
from noema.web import ModelManagerWebApp, render_index


class FakeLifecycleProvider:
    def __init__(self) -> None:
        self.installed = [
            ModelDescriptor(
                id="fake:1",
                name="Fake 1",
                provider_id="fake",
                state=ModelState.INSTALLED,
                parameter_size="1B",
                size_bytes=1024,
            )
        ]
        self.installed_ids: list[str] = []
        self.removed_ids: list[str] = []

    def descriptor(self) -> ProviderDescriptor:
        return ProviderDescriptor(
            id="fake",
            name="Fake Provider",
            kind="test",
            capabilities=ResourceCapabilities.from_names(
                supported=("model_inventory", "model_installation", "model_removal")
            ),
        )

    def list_installed(self) -> list[ModelDescriptor]:
        return self.installed

    def provider_status(self) -> ProviderStatus:
        return ProviderStatus(
            provider_id="fake",
            state=ProviderStatusState.RUNNING,
            message="Fake provider is running.",
            model_count=len(self.installed),
            storage_bytes=sum(model.size_bytes or 0 for model in self.installed),
        )

    def inspect_model(self, model_id: str) -> ModelDescriptor:
        return ModelDescriptor(id=model_id, name=model_id, provider_id="fake")

    def install_model(self, model_id: str, *, on_event=None) -> ModelOperation:  # type: ignore[no-untyped-def]
        self.installed_ids.append(model_id)
        progress = ModelProgress("done", completed_bytes=10, total_bytes=10)
        if on_event is not None:
            on_event(ModelEvent(ModelEventKind.PROGRESS_UPDATED, progress=progress))
        return ModelOperation(
            provider_id="fake",
            model_id=model_id,
            action="install",
            status=ModelOperationStatus.SUCCEEDED,
            progress=progress,
            ended_at=datetime.now(UTC),
        )

    def remove_model(self, model_id: str, *, on_event=None) -> ModelOperation:  # type: ignore[no-untyped-def]
        del on_event
        self.removed_ids.append(model_id)
        return ModelOperation(
            provider_id="fake",
            model_id=model_id,
            action="remove",
            status=ModelOperationStatus.SUCCEEDED,
            ended_at=datetime.now(UTC),
        )


class InventoryOnlyProvider:
    def descriptor(self) -> ProviderDescriptor:
        return ProviderDescriptor(id="inventory", name="Inventory Only", kind="test")

    def list_installed(self) -> list[ModelDescriptor]:
        return []


class ManualInstallProvider(FakeLifecycleProvider):
    def descriptor(self) -> ProviderDescriptor:
        return ProviderDescriptor(
            id="manual",
            name="Manual Provider",
            kind="test",
            capabilities=ResourceCapabilities.from_names(
                supported=("model_inventory", "model_installation"),
                unsupported=("remote_catalog",),
            ),
        )

    def list_available(self) -> list[ModelDescriptor]:
        raise AssertionError("unsupported catalog should not be queried")


class CatalogProvider(FakeLifecycleProvider):
    def descriptor(self) -> ProviderDescriptor:
        return ProviderDescriptor(
            id="catalog",
            name="Catalog Provider",
            kind="test",
            capabilities=ResourceCapabilities.from_names(
                supported=("model_inventory", "model_installation", "remote_catalog")
            ),
        )

    def list_available(self) -> list[ModelDescriptor]:
        return [
            ModelDescriptor(
                id="qwen3:4b",
                name="Qwen3 4B",
                provider_id="catalog",
                state=ModelState.AVAILABLE,
            ),
            ModelDescriptor(
                id="gemma3:4b",
                name="Gemma3 4B",
                provider_id="catalog",
                state=ModelState.AVAILABLE,
            ),
        ]


class AsyncProgressProvider(FakeLifecycleProvider):
    def __init__(self) -> None:
        super().__init__()
        self.allow_progress = Event()
        self.allow_finish = Event()

    def install_model(self, model_id: str, *, on_event=None) -> ModelOperation:  # type: ignore[no-untyped-def]
        self.allow_progress.wait(timeout=2)
        progress = ModelProgress("downloading", completed_bytes=50, total_bytes=100)
        if on_event is not None:
            on_event(ModelEvent(ModelEventKind.PROGRESS_UPDATED, progress=progress))
        self.allow_finish.wait(timeout=2)
        return ModelOperation(
            provider_id="fake",
            model_id=model_id,
            action="install",
            status=ModelOperationStatus.SUCCEEDED,
            ended_at=datetime.now(UTC),
        )


class BrokenProvider(FakeLifecycleProvider):
    def install_model(self, model_id: str, *, on_event=None) -> ModelOperation:  # type: ignore[no-untyped-def]
        del model_id, on_event
        raise RuntimeError("boom")


class FakeHTTPResponse:
    def __init__(self, body: object | None = None, lines: list[object] | None = None) -> None:
        self.body = body
        self.lines = lines or []

    def __enter__(self) -> FakeHTTPResponse:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def read(self) -> bytes:
        if self.body is None:
            return b""
        return json.dumps(self.body).encode("utf-8")

    def __iter__(self) -> Iterator[bytes]:
        return iter(json.dumps(line).encode("utf-8") + b"\n" for line in self.lines)


def _request_path(request: object) -> str:
    return str(getattr(request, "selector", ""))


def test_model_manager_routes_to_provider() -> None:
    provider = FakeLifecycleProvider()
    events: list[ModelEvent] = []
    manager = ModelManager([provider])

    assert manager.providers()[0].id == "fake"
    assert manager.list_installed("fake")[0].name == "Fake 1"
    operation = manager.install_model("fake", "new:1", on_event=events.append)
    removed = manager.remove_model("fake", "fake:1")

    assert operation.status is ModelOperationStatus.SUCCEEDED
    assert operation.progress is not None
    assert operation.progress.percent == 100
    assert removed.status is ModelOperationStatus.SUCCEEDED
    assert provider.installed_ids == ["new:1"]
    assert provider.removed_ids == ["fake:1"]
    assert events[0].kind is ModelEventKind.PROGRESS_UPDATED
    assert manager.provider_status("fake").model_count == 1


def test_model_manager_fallback_provider_status() -> None:
    manager = ModelManager([InventoryOnlyProvider()])

    status = manager.provider_status("inventory")

    assert status.provider_id == "inventory"
    assert status.state is ProviderStatusState.RUNNING


def test_model_manager_reports_unsupported_operations() -> None:
    manager = ModelManager([InventoryOnlyProvider()])

    operation = manager.install_model("inventory", "demo")

    assert operation.status is ModelOperationStatus.FAILED
    assert operation.error is not None
    assert operation.error.code == "unsupported_operation"


def test_model_manager_normalizes_provider_exceptions() -> None:
    manager = ModelManager([BrokenProvider()])

    operation = manager.install_model("fake", "demo")

    assert operation.status is ModelOperationStatus.FAILED
    assert operation.error is not None
    assert operation.error.code == "provider_exception"


def test_ollama_provider_lists_installed_models(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    def fake_urlopen(request: object, timeout: float) -> FakeHTTPResponse:
        del request, timeout
        return FakeHTTPResponse(
            {
                "models": [
                    {
                        "name": "qwen3:4b",
                        "size": 2_500_000_000,
                        "digest": "abc",
                        "modified_at": "2026-01-01T00:00:00Z",
                        "details": {
                            "family": "qwen",
                            "parameter_size": "4B",
                            "quantization_level": "Q4_K_M",
                        },
                    }
                ]
            }
        )

    monkeypatch.setattr("noema.providers.ollama.urlopen", fake_urlopen)
    provider = OllamaModelProvider()

    models = provider.list_installed()

    assert models[0].id == "qwen3:4b"
    assert models[0].provider_id == "ollama"
    assert models[0].state is ModelState.INSTALLED
    assert models[0].family == "qwen"
    assert models[0].capabilities.state("chat") is CapabilityState.SUPPORTED


def test_ollama_provider_status_uses_inventory(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    def fake_urlopen(request: object, timeout: float) -> FakeHTTPResponse:
        del request, timeout
        return FakeHTTPResponse(
            {
                "models": [
                    {"name": "a", "size": 100},
                    {"name": "b", "size": 200},
                ]
            }
        )

    monkeypatch.setattr("noema.providers.ollama.urlopen", fake_urlopen)

    status = OllamaModelProvider().provider_status()

    assert status.state is ProviderStatusState.RUNNING
    assert status.model_count == 2
    assert status.storage_bytes == 300


def test_ollama_provider_inspects_model(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    def fake_urlopen(request: object, timeout: float) -> FakeHTTPResponse:
        del request, timeout
        return FakeHTTPResponse(
            {
                "details": {
                    "family": "llama",
                    "parameter_size": "7B",
                    "quantization_level": "Q4_0",
                },
                "model_info": {"llama.context_length": 4096},
            }
        )

    monkeypatch.setattr("noema.providers.ollama.urlopen", fake_urlopen)

    model = OllamaModelProvider().inspect_model("llama3:latest")

    assert model.context_window == 4096
    assert model.parameter_size == "7B"


def test_ollama_provider_install_emits_progress(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    def fake_urlopen(request: object, timeout: float) -> FakeHTTPResponse:
        del timeout
        if _request_path(request) == "/api/tags":
            return FakeHTTPResponse({"models": []})
        return FakeHTTPResponse(
            lines=[
                {"status": "pulling manifest"},
                {"status": "downloading", "completed": 50, "total": 100},
                {"status": "success"},
            ]
        )

    events: list[ModelEvent] = []
    monkeypatch.setattr("noema.providers.ollama.urlopen", fake_urlopen)

    operation = OllamaModelProvider().install_model("qwen3:4b", on_event=events.append)

    assert operation.status is ModelOperationStatus.SUCCEEDED
    assert operation.progress is None
    assert [event.kind for event in events] == [
        ModelEventKind.OPERATION_STARTED,
        ModelEventKind.PROGRESS_UPDATED,
        ModelEventKind.PROGRESS_UPDATED,
        ModelEventKind.PROGRESS_UPDATED,
        ModelEventKind.OPERATION_COMPLETED,
    ]


def test_ollama_provider_install_reports_already_installed(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    requested_paths: list[str] = []

    def fake_urlopen(request: object, timeout: float) -> FakeHTTPResponse:
        del timeout
        path = _request_path(request)
        requested_paths.append(path)
        if path == "/api/tags":
            return FakeHTTPResponse({"models": [{"name": "smollm2:360m"}]})
        raise AssertionError("already installed model should not be pulled")

    events: list[ModelEvent] = []
    monkeypatch.setattr("noema.providers.ollama.urlopen", fake_urlopen)

    operation = OllamaModelProvider().install_model("smollm2:360m", on_event=events.append)

    assert operation.status is ModelOperationStatus.SUCCEEDED
    assert operation.metadata["result"] == "already_installed"
    assert operation.progress is None
    assert requested_paths == ["/api/tags"]
    assert [event.kind for event in events] == [
        ModelEventKind.OPERATION_STARTED,
        ModelEventKind.OPERATION_COMPLETED,
    ]


def test_ollama_provider_install_fails_on_provider_error_event(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    def fake_urlopen(request: object, timeout: float) -> FakeHTTPResponse:
        del timeout
        if _request_path(request) == "/api/tags":
            return FakeHTTPResponse({"models": []})
        return FakeHTTPResponse(
            lines=[
                {"status": "pulling manifest"},
                {"error": "pull model manifest: file does not exist"},
            ]
        )

    monkeypatch.setattr("noema.providers.ollama.urlopen", fake_urlopen)

    operation = OllamaModelProvider().install_model("ppouetzozo")

    assert operation.status is ModelOperationStatus.FAILED
    assert operation.error is not None
    assert operation.error.user_message == (
        "Model not found in Ollama. This local provider can only install Ollama model identifiers."
    )
    assert operation.progress is None


def test_web_index_uses_manager_data() -> None:
    manager = ModelManager([FakeLifecycleProvider()])
    operation = ModelOperation(
        provider_id="fake",
        model_id="fake:1",
        action="install",
        status=ModelOperationStatus.FAILED,
        error=ModelError(code="x", user_message="Readable failure"),
    )

    html = render_index(manager, last_operation=operation)

    assert "Noema Resource Manager" in html
    assert "Resources" in html
    assert "Models" in html
    assert "Noema Model Manager" not in html
    assert "Fake Provider" in html
    assert "Fake 1" in html
    assert "Readable failure" in html
    assert "/install" in html
    assert "/remove" in html
    assert "Uninstall" in html
    assert "Remove</button>" not in html


def test_web_operation_failure_hides_active_progress_and_raw_details() -> None:
    manager = ModelManager([FakeLifecycleProvider()])
    operation = ModelOperation(
        provider_id="fake",
        model_id="ppouetzozo",
        action="install",
        status=ModelOperationStatus.FAILED,
        progress=ModelProgress("working"),
        error=ModelError(
            code="ollama_error",
            user_message=(
                "Model not found in Ollama. "
                "This local provider can only install Ollama model identifiers."
            ),
            technical_detail='{"error": "pull model manifest: file does not exist"}',
        ),
    )

    html = render_index(manager, last_operation=operation)

    assert "Install failed" in html
    assert "ppouetzozo" in html
    assert "Failed" in html
    assert "Model not found in Ollama." in html
    assert "This local provider can only install Ollama model identifiers." in html
    assert "working" not in html
    assert "Traceback" not in html
    assert "pull model manifest" not in html
    assert '{"error"' not in html


def test_web_ollama_not_found_message_is_provider_scoped() -> None:
    manager = ModelManager([FakeLifecycleProvider()])
    operation = ModelOperation(
        provider_id="ollama",
        model_id="gpt-5.5",
        action="install",
        status=ModelOperationStatus.FAILED,
        error=ModelError(
            code="ollama_error",
            user_message=(
                "Model not found in Ollama. "
                "This local provider can only install Ollama model identifiers."
            ),
        ),
    )

    html = render_index(manager, last_operation=operation)

    assert "Install failed" in html
    assert "gpt-5.5" in html
    assert "Model not found in Ollama." in html
    assert "This local provider can only install Ollama model identifiers." in html
    assert "OpenAI" not in html


def test_web_operation_success_hides_active_progress() -> None:
    manager = ModelManager([FakeLifecycleProvider()])
    operation = ModelOperation(
        provider_id="fake",
        model_id="qwen3:4b",
        action="install",
        status=ModelOperationStatus.SUCCEEDED,
        progress=ModelProgress("success", completed_bytes=100, total_bytes=100),
    )

    html = render_index(manager, last_operation=operation)

    assert "Model installed" in html
    assert "qwen3:4b" in html
    assert "Succeeded" not in html
    assert "success" not in html
    assert "Working" not in html


def test_web_operation_reports_already_installed_result() -> None:
    manager = ModelManager([FakeLifecycleProvider()])
    operation = ModelOperation(
        provider_id="fake",
        model_id="smollm2:360m",
        action="install",
        status=ModelOperationStatus.SUCCEEDED,
        metadata={"result": "already_installed"},
    )

    html = render_index(manager, last_operation=operation)

    assert "Model already installed" in html
    assert "smollm2:360m" in html
    assert "Model installed" not in html
    assert "Succeeded" not in html


def test_web_operation_running_shows_progress_without_success() -> None:
    manager = ModelManager([FakeLifecycleProvider()])
    operation = ModelOperation(
        provider_id="fake",
        model_id="qwen3:4b",
        action="install",
        status=ModelOperationStatus.RUNNING,
        progress=ModelProgress("downloading", completed_bytes=50, total_bytes=100),
    )

    html = render_index(manager, last_operation=operation)

    assert "Installing model" in html
    assert "Working" in html
    assert "50%" in html
    assert "50.0 B / 100.0 B" in html
    assert "Succeeded" not in html


def test_web_remove_operation_uses_uninstall_language() -> None:
    manager = ModelManager([FakeLifecycleProvider()])
    operation = ModelOperation(
        provider_id="fake",
        model_id="qwen3:4b",
        action="remove",
        status=ModelOperationStatus.RUNNING,
        progress=ModelProgress("Connecting to provider..."),
    )

    html = render_index(manager, last_operation=operation)

    assert "Uninstalling model" in html
    assert "Uninstall" in html
    assert "Remove" not in html


def test_web_install_form_explains_missing_remote_catalog() -> None:
    manager = ModelManager([ManualInstallProvider()])

    html = render_index(manager)

    assert "Install model" in html
    assert "Remote catalog unavailable for this provider." in html
    assert "Enter a model identifier manually." in html
    assert "Enter an Ollama model identifier manually." not in html
    assert "Search model..." not in html


def test_web_install_form_uses_provider_catalog_when_supported() -> None:
    manager = ModelManager([CatalogProvider()])

    html = render_index(manager)

    assert "Search model..." in html
    assert "Available Models" in html
    assert "Qwen3 4B" in html
    assert "qwen3:4b" in html
    assert "Gemma3 4B" in html
    assert "gemma3:4b" in html
    assert "Remote catalog unavailable" not in html


def test_web_app_install_shows_immediate_feedback_then_progress() -> None:
    provider = AsyncProgressProvider()
    app = ModelManagerWebApp(ModelManager([provider]))

    app.install("fake", "smollm2:360m")

    html = app.index()
    assert "Installing model" in html
    assert "smollm2:360m" in html
    assert "Working" in html
    assert "Connecting to provider..." in html
    assert "disabled" in html

    provider.allow_progress.set()
    assert _eventually(lambda: "50%" in app.index())
    assert "50.0 B / 100.0 B" in app.index()

    provider.allow_finish.set()
    assert _eventually(lambda: "Model installed" in app.index())
    html = app.index()
    assert "Succeeded" not in html
    assert "Working" not in html


def _eventually(condition: Callable[[], bool]) -> bool:
    deadline = monotonic() + 2
    while monotonic() < deadline:
        if condition():
            return True
        sleep(0.01)
    return False
