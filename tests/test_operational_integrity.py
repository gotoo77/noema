from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from unittest.mock import patch

import pytest

from noema.lifecycle.events import ModelEvent, ModelEventKind
from noema.lifecycle.manager import ModelManager
from noema.lifecycle.models import (
    ModelDescriptor,
    ModelOperation,
    ModelOperationStatus,
    ProviderDescriptor,
)
from noema.models import ResourceCapabilities
from noema.providers.ollama import (
    OLLAMA_MODEL_NOT_FOUND_MESSAGE,
    OLLAMA_PULL_INCOMPLETE_MESSAGE,
    OllamaModelProvider,
)
from noema.web.app import ModelManagerWebApp


class FakeHTTPResponse:
    def __init__(self, body: bytes = b"", lines: list[bytes] | None = None) -> None:
        self.body = body
        self.lines = lines or []

    def __enter__(self) -> FakeHTTPResponse:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def read(self) -> bytes:
        return self.body

    def __iter__(self) -> Iterator[bytes]:
        return iter(self.lines)


class SynchronousThread:
    def __init__(self, *, target: object, args: tuple[object, ...], daemon: bool) -> None:
        del daemon
        assert callable(target)
        self._target = target
        self._args = args

    def start(self) -> None:
        self._target(*self._args)


class RecordingProvider:
    def __init__(self) -> None:
        self.installed: list[str] = []
        self.removed: list[str] = []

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
        return []

    def install_model(
        self,
        model_id: str,
        *,
        on_event: object = None,
    ) -> ModelOperation:
        del on_event
        self.installed.append(model_id)
        return ModelOperation(
            provider_id="fake",
            model_id=model_id,
            action="install",
            status=ModelOperationStatus.SUCCEEDED,
            ended_at=datetime.now(UTC),
        )

    def remove_model(
        self,
        model_id: str,
        *,
        on_event: object = None,
    ) -> ModelOperation:
        del on_event
        self.removed.append(model_id)
        return ModelOperation(
            provider_id="fake",
            model_id=model_id,
            action="remove",
            status=ModelOperationStatus.SUCCEEDED,
            ended_at=datetime.now(UTC),
        )


def _request_path(request: object) -> str:
    return str(getattr(request, "selector", ""))


def _install_urlopen(pull_lines: list[bytes], paths: list[str]) -> object:
    def fake_urlopen(request: object, timeout: float) -> FakeHTTPResponse:
        del timeout
        path = _request_path(request)
        paths.append(path)
        if path == "/api/tags":
            return FakeHTTPResponse(body=b'{"models": []}')
        if path == "/api/pull":
            return FakeHTTPResponse(lines=pull_lines)
        raise AssertionError(f"unexpected request path: {path}")

    return fake_urlopen


@pytest.mark.parametrize(
    ("pull_lines", "expected_status", "expected_message"),
    [
        (
            [b'{"status": "pulling manifest"}\n', b'{"status": "success"}\n'],
            ModelOperationStatus.SUCCEEDED,
            None,
        ),
        ([], ModelOperationStatus.FAILED, OLLAMA_PULL_INCOMPLETE_MESSAGE),
        (
            [
                b'{"status": "pulling manifest"}\n',
                b'{"status": "downloading", "completed": 50, "total": 100}\n',
            ],
            ModelOperationStatus.FAILED,
            OLLAMA_PULL_INCOMPLETE_MESSAGE,
        ),
        (
            [
                b'{"status": "pulling manifest"}\n',
                b'{"error": "pull model manifest: file does not exist"}\n',
            ],
            ModelOperationStatus.FAILED,
            OLLAMA_MODEL_NOT_FOUND_MESSAGE,
        ),
        (
            [b'{"status": "success"}\n', b'{"status": "downloading"}\n'],
            ModelOperationStatus.FAILED,
            OLLAMA_PULL_INCOMPLETE_MESSAGE,
        ),
        (
            [b'{"status": "success"}\n', b'{"status": "pulling manifest"}\n'],
            ModelOperationStatus.FAILED,
            OLLAMA_PULL_INCOMPLETE_MESSAGE,
        ),
        (
            [b'{"status": "success"}\n', b"[1, 2]\n"],
            ModelOperationStatus.FAILED,
            OLLAMA_PULL_INCOMPLETE_MESSAGE,
        ),
        (
            [b'{"status": "success"}\n', b'{"status": "success"}\n'],
            ModelOperationStatus.FAILED,
            OLLAMA_PULL_INCOMPLETE_MESSAGE,
        ),
        (
            [b'{"status": "success"}\n', b'{"status": "verifying sha256 digest"}\n'],
            ModelOperationStatus.FAILED,
            OLLAMA_PULL_INCOMPLETE_MESSAGE,
        ),
        (
            [b'{"status": "success"}\n', b'{"error": "disk full"}\n'],
            ModelOperationStatus.FAILED,
            "disk full.",
        ),
        (
            [b'{"status": "success"}\n', b"{broken\n"],
            ModelOperationStatus.FAILED,
            OLLAMA_PULL_INCOMPLETE_MESSAGE,
        ),
        (
            [b"[1, 2]\n", b'{"status": "success"}\n'],
            ModelOperationStatus.FAILED,
            OLLAMA_PULL_INCOMPLETE_MESSAGE,
        ),
        (
            [b'{"status": "pulling manifest"}\n', b"[1, 2]\n"],
            ModelOperationStatus.FAILED,
            OLLAMA_PULL_INCOMPLETE_MESSAGE,
        ),
    ],
    ids=[
        "progress-then-success",
        "empty",
        "truncated",
        "provider-error",
        "success-then-downloading",
        "success-then-pulling-manifest",
        "success-then-non-object",
        "success-then-success",
        "success-then-unexpected-event",
        "success-then-provider-error",
        "success-then-malformed-json",
        "non-object-before-success",
        "non-object-only",
    ],
)
def test_install_requires_terminal_success_confirmation(
    monkeypatch: pytest.MonkeyPatch,
    pull_lines: list[bytes],
    expected_status: ModelOperationStatus,
    expected_message: str | None,
) -> None:
    paths: list[str] = []
    monkeypatch.setattr("noema.providers.ollama.urlopen", _install_urlopen(pull_lines, paths))
    events: list[ModelEvent] = []

    operation = OllamaModelProvider().install_model("demo:test", on_event=events.append)

    assert operation.status is expected_status
    assert paths == ["/api/tags", "/api/pull"]
    if expected_message is None:
        assert operation.error is None
        assert events[-1].kind is ModelEventKind.OPERATION_COMPLETED
    else:
        assert operation.error is not None
        assert operation.error.code == "ollama_error"
        assert operation.error.user_message == expected_message
        assert operation.progress is None
        assert events[-1].kind is ModelEventKind.OPERATION_FAILED
        assert all(event.kind is not ModelEventKind.OPERATION_COMPLETED for event in events)


def test_blank_lines_around_terminal_success_are_allowed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paths: list[str] = []
    pull_lines = [
        b"\n",
        b'{"status": "pulling manifest"}\n',
        b"  \n",
        b'{"status": "success"}\n',
        b"\n",
        b" \t \n",
    ]
    monkeypatch.setattr("noema.providers.ollama.urlopen", _install_urlopen(pull_lines, paths))

    operation = OllamaModelProvider().install_model("demo:test")

    assert operation.status is ModelOperationStatus.SUCCEEDED
    assert operation.error is None
    assert paths == ["/api/tags", "/api/pull"]


@pytest.mark.parametrize(
    ("action", "attribute"),
    [("install", "installed"), ("remove", "removed")],
)
def test_unknown_provider_is_terminal_failure_and_releases_lock(
    action: str,
    attribute: str,
) -> None:
    provider = RecordingProvider()
    app = ModelManagerWebApp(ModelManager([provider]))

    with patch("noema.web.app.Thread", SynchronousThread):
        getattr(app, action)("missing", "first")

        operation = app.last_operation
        assert operation is not None
        assert operation.status is ModelOperationStatus.FAILED
        assert operation.action == action
        assert operation.model_id == "first"
        assert operation.error is not None
        assert operation.error.code == "provider_exception"
        assert operation.error.cause == "ValueError"
        assert operation.error.technical_detail is not None
        assert "Unknown model provider: missing" in operation.error.technical_detail
        assert operation.error.user_message == f"Provider missing failed during model {action}."
        assert getattr(provider, attribute) == []
        html = app.index()
        expected_title = "Install failed" if action == "install" else "Uninstall failed"
        assert expected_title in html
        assert "Connecting to provider..." not in html

        getattr(app, action)("fake", "next")
        assert getattr(provider, attribute) == ["next"]
        assert app.last_operation is not None
        assert app.last_operation.status is ModelOperationStatus.SUCCEEDED
        assert app.last_operation.model_id == "next"


@pytest.mark.parametrize(
    ("action", "method_name", "attribute"),
    [
        ("install", "install_model", "installed"),
        ("remove", "remove_model", "removed"),
    ],
)
def test_worker_exception_is_terminal_failure_and_releases_lock(
    action: str,
    method_name: str,
    attribute: str,
) -> None:
    provider = RecordingProvider()
    app = ModelManagerWebApp(ModelManager([provider]))

    with patch("noema.web.app.Thread", SynchronousThread):
        with patch.object(
            app.manager,
            method_name,
            side_effect=RuntimeError("worker boom"),
        ):
            getattr(app, action)("fake", "first")

        operation = app.last_operation
        assert operation is not None
        assert operation.status is ModelOperationStatus.FAILED
        assert operation.action == action
        assert operation.model_id == "first"
        assert operation.error is not None
        assert operation.error.code == "provider_exception"
        assert operation.error.cause == "RuntimeError"
        assert operation.error.technical_detail is not None
        assert "worker boom" in operation.error.technical_detail
        assert operation.error.user_message == f"Provider fake failed during model {action}."
        assert getattr(provider, attribute) == []

        getattr(app, action)("fake", "next")
        assert getattr(provider, attribute) == ["next"]
        assert app.last_operation is not None
        assert app.last_operation.status is ModelOperationStatus.SUCCEEDED
        assert app.last_operation.model_id == "next"
