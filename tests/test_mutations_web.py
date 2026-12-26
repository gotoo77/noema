import io
import re
from collections.abc import Callable
from datetime import UTC, datetime
from email.message import Message
from time import monotonic, sleep
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlencode

import pytest

from noema.lifecycle.manager import ModelManager
from noema.lifecycle.models import (
    ModelDescriptor,
    ModelOperation,
    ModelOperationStatus,
    ModelState,
    ProviderDescriptor,
    ProviderStatus,
    ProviderStatusState,
)
from noema.lifecycle.protocols import ModelEventCallback
from noema.models import ResourceCapabilities
from noema.web.app import ModelManagerWebApp, _handler_for

HOST = "127.0.0.1:8765"
ORIGIN = "http://127.0.0.1:8765"
FORM_TYPE = "application/x-www-form-urlencoded"


class RecordingProvider:
    def __init__(self) -> None:
        self.installed: list[str] = []
        self.removed: list[str] = []

    def descriptor(self) -> ProviderDescriptor:
        return ProviderDescriptor(
            id="fake",
            name="Fake",
            kind="local-model-runtime",
            location="http://127.0.0.1:11434",
            capabilities=ResourceCapabilities.from_names(
                supported=("model_inventory", "model_installation", "model_removal")
            ),
        )

    def provider_status(self) -> ProviderStatus:
        return ProviderStatus(provider_id="fake", state=ProviderStatusState.RUNNING)

    def list_installed(self) -> list[ModelDescriptor]:
        return [
            ModelDescriptor(
                id="fake:1",
                name="fake:1",
                provider_id="fake",
                state=ModelState.INSTALLED,
            )
        ]

    def install_model(
        self,
        model_id: str,
        *,
        on_event: ModelEventCallback | None = None,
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
        on_event: ModelEventCallback | None = None,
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


class NoReadStream:
    def read(self, _size: int = -1) -> bytes:
        raise AssertionError("body must not be read for a rejected request")


def _app(provider: RecordingProvider | None = None) -> tuple[ModelManagerWebApp, RecordingProvider]:
    actual = provider or RecordingProvider()
    return ModelManagerWebApp(ModelManager([actual])), actual


def _csrf_token(app: ModelManagerWebApp) -> str:
    tokens = re.findall(r"name='csrf_token' value='([^']+)'", app.index())
    assert tokens
    assert len(set(tokens)) == 1
    return tokens[0]


def _body(token: str, **values: str) -> bytes:
    data = {"provider_id": "fake", "model_id": "fake:2", "csrf_token": token}
    data.update(values)
    return urlencode(data).encode("utf-8")


def _headers(body: bytes, **overrides: object) -> Message:
    values: dict[str, object] = {
        "Host": HOST,
        "Origin": ORIGIN,
        "Sec-Fetch-Site": "same-origin",
        "Content-Type": FORM_TYPE,
        "Content-Length": str(len(body)),
    }
    values.update(overrides)
    message = Message()
    for name, value in values.items():
        if value is None:
            continue
        if isinstance(value, list):
            for item in value:
                message[name] = item
        else:
            message[name] = str(value)
    return message


def _post(
    app: ModelManagerWebApp,
    *,
    path: str = "/install",
    body: bytes = b"",
    headers: Message | None = None,
    server_address: object = ("127.0.0.1", 8765),
    peer: str = "127.0.0.1",
    rfile: NoReadStream | io.BytesIO | None = None,
) -> tuple[list[object], list[object], list[object]]:
    handler = object.__new__(_handler_for(app))
    handler.path = path
    handler.server = SimpleNamespace(server_address=server_address)
    handler.client_address = (peer, 12345)
    handler.headers = headers or _headers(body)
    handler.rfile = rfile if rfile is not None else io.BytesIO(body)
    handler.wfile = io.BytesIO()
    with (
        patch.object(handler, "send_error") as error,
        patch.object(handler, "send_response") as response,
        patch.object(handler, "send_header") as header,
        patch.object(handler, "end_headers"),
    ):
        handler.do_POST()
    return error.call_args_list, response.call_args_list, header.call_args_list


def _eventually(condition: Callable[[], bool]) -> bool:
    deadline = monotonic() + 2
    while monotonic() < deadline:
        if condition():
            return True
        sleep(0.01)
    return False


def test_forms_render_same_csrf_token_for_install_and_remove():
    app, _ = _app()
    tokens = re.findall(r"name='csrf_token' value='([^']+)'", app.index())
    assert len(tokens) == 2
    assert tokens[0] == tokens[1]
    assert len(tokens[0]) >= 32


@pytest.mark.parametrize(
    ("path", "attribute"),
    [("/install", "installed"), ("/remove", "removed")],
)
def test_legitimate_forms_are_accepted(path: str, attribute: str):
    app, provider = _app()
    body = _body(_csrf_token(app))
    errors, responses, headers = _post(
        app,
        path=path,
        body=body,
        headers=_headers(body, **{"Content-Type": f"{FORM_TYPE}; charset=UTF-8"}),
    )

    assert errors == []
    assert responses[0].args == (303,)  # type: ignore[attr-defined]
    assert ("Location", "/") in [call.args for call in headers]  # type: ignore[attr-defined]
    assert _eventually(
        lambda: (
            getattr(provider, attribute) == ["fake:2"]
            and app.last_operation is not None
            and app.last_operation.status is ModelOperationStatus.SUCCEEDED
        )
    )


@pytest.mark.parametrize(
    ("headers_kwargs", "expected"),
    [
        ({"Origin": "http://evil.test"}, 403),
        ({"Origin": "null"}, 403),
        ({"Origin": None}, 403),
        ({"Origin": "https://127.0.0.1:8765"}, 403),
        ({"Host": "evil.test:8765"}, 403),
        ({"Host": "localhost:8765"}, 403),
        ({"Host": "127.0.0.1:9999"}, 403),
        ({"Host": None}, 403),
        ({"Host": [HOST, "evil.test"]}, 403),
        ({"Origin": [ORIGIN, "http://evil.test"]}, 403),
        ({"Sec-Fetch-Site": "cross-site"}, 403),
        ({"Sec-Fetch-Site": "same-site"}, 403),
        ({"Sec-Fetch-Site": "none"}, 403),
        ({"Sec-Fetch-Site": None}, 403),
        ({"Sec-Fetch-Site": ["same-origin", "cross-site"]}, 403),
        ({"Content-Length": None}, 400),
        ({"Content-Length": "abc"}, 400),
        ({"Content-Length": "-1"}, 400),
        ({"Content-Length": "+10"}, 400),
        ({"Content-Length": " 10"}, 400),
        ({"Content-Length": [str(len(_body("x" * 43))), "1"]}, 400),
        ({"Content-Length": "4097"}, 413),
        ({"Content-Length": "9999"}, 413),
        ({"Content-Type": None}, 415),
        ({"Content-Type": "text/plain"}, 415),
        ({"Content-Type": "application/json"}, 415),
        ({"Content-Type": "multipart/form-data"}, 415),
        ({"Content-Type": [FORM_TYPE, "text/plain"]}, 415),
    ],
)
def test_invalid_headers_or_length_rejected_without_mutation(
    headers_kwargs: dict[str, object], expected: int
):
    app, provider = _app()
    body = _body(_csrf_token(app))
    errors, responses, _ = _post(
        app,
        body=body,
        headers=_headers(body, **headers_kwargs),
        rfile=NoReadStream(),
    )

    assert len(errors) == 1
    assert errors[0].args[0] == expected  # type: ignore[attr-defined]
    assert responses == []
    assert provider.installed == []
    assert provider.removed == []
    assert app.last_operation is None


@pytest.mark.parametrize(
    "server_address",
    [("0.0.0.0", 8765), ("127.0.0.1", 0), ("127.0.0.1", "8765"), "local.sock", ("::1", 8765)],
)
def test_non_local_server_binding_rejected_without_mutation(server_address: object):
    app, provider = _app()
    body = _body(_csrf_token(app))
    errors, responses, _ = _post(
        app,
        body=body,
        headers=_headers(body),
        server_address=server_address,
        rfile=NoReadStream(),
    )

    assert len(errors) == 1
    assert errors[0].args[0] == 403  # type: ignore[attr-defined]
    assert responses == []
    assert provider.installed == []
    assert provider.removed == []
    assert app.last_operation is None


@pytest.mark.parametrize("path", ["/install", "/remove"])
@pytest.mark.parametrize(
    "transfer_encoding",
    ["chunked", "identity", "", ["chunked", "identity"]],
    ids=["chunked", "identity", "empty", "duplicated"],
)
def test_transfer_encoding_rejected_before_reading_body_without_mutation(
    path: str, transfer_encoding: str | list[str]
):
    app, provider = _app()
    body = _body(_csrf_token(app))
    errors, responses, _ = _post(
        app,
        path=path,
        body=body,
        headers=_headers(body, **{"Transfer-Encoding": transfer_encoding}),
        rfile=NoReadStream(),
    )

    assert len(errors) == 1
    assert errors[0].args[0] == 400  # type: ignore[attr-defined]
    assert responses == []
    assert provider.installed == []
    assert provider.removed == []
    assert app.last_operation is None


def test_non_local_client_rejected_without_mutation():
    app, provider = _app()
    body = _body(_csrf_token(app))
    errors, responses, _ = _post(
        app,
        body=body,
        headers=_headers(body),
        peer="192.0.2.1",
        rfile=NoReadStream(),
    )

    assert len(errors) == 1
    assert errors[0].args[0] == 403  # type: ignore[attr-defined]
    assert responses == []
    assert provider.installed == []
    assert provider.removed == []
    assert app.last_operation is None


@pytest.mark.parametrize(
    ("body_factory", "expected"),
    [
        (lambda token: _body(token, csrf_token=""), 403),
        (lambda token: _body(token, csrf_token="wrong"), 403),
        (lambda token: _body(token, csrf_token=token + "x"), 403),
        (
            lambda token: _body(token).replace(
                b"csrf_token=",
                b"csrf_token=x&csrf_token=",
            ),
            403,
        ),
        (lambda token: _body(token, provider_id=""), 400),
        (lambda token: _body(token, model_id=""), 400),
        (
            lambda token: b"provider_id=fake&model_id=fake:2",
            403,
        ),
        (
            lambda token: _body(token) + b"&extra=1",
            400,
        ),
        (
            lambda token: _body(token) + b"&model_id=fake:3",
            400,
        ),
        (
            lambda token: _body(token) + b"&broken",
            400,
        ),
        (lambda token: b"\xff\xfe", 400),
    ],
)
def test_missing_or_invalid_token_and_fields_rejected_without_mutation(
    body_factory: Callable[[str], bytes], expected: int
):
    app, provider = _app()
    token = _csrf_token(app)
    body = body_factory(token)
    errors, responses, _ = _post(app, body=body, headers=_headers(body))

    assert len(errors) == 1
    assert errors[0].args[0] == expected  # type: ignore[attr-defined]
    assert responses == []
    assert provider.installed == []
    assert provider.removed == []
    assert app.last_operation is None


def test_token_from_another_app_is_rejected_without_mutation():
    app, provider = _app()
    other_app, _ = _app()
    body = _body(_csrf_token(other_app))
    errors, responses, _ = _post(app, body=body, headers=_headers(body))

    assert len(errors) == 1
    assert errors[0].args[0] == 403  # type: ignore[attr-defined]
    assert responses == []
    assert provider.installed == []
    assert provider.removed == []
    assert app.last_operation is None


def test_declared_length_longer_than_body_rejected_without_mutation():
    app, provider = _app()
    body = _body(_csrf_token(app))
    errors, responses, _ = _post(
        app,
        body=body,
        headers=_headers(body, **{"Content-Length": str(len(body) + 10)}),
    )

    assert len(errors) == 1
    assert errors[0].args[0] == 400  # type: ignore[attr-defined]
    assert responses == []
    assert provider.installed == []
    assert provider.removed == []
    assert app.last_operation is None


def test_unknown_path_rejected_without_mutation():
    app, provider = _app()
    body = _body(_csrf_token(app))
    errors, responses, _ = _post(
        app,
        path="/other",
        body=body,
        headers=_headers(body),
        rfile=NoReadStream(),
    )

    assert len(errors) == 1
    assert errors[0].args[0] == 404  # type: ignore[attr-defined]
    assert responses == []
    assert provider.installed == []
    assert provider.removed == []
    assert app.last_operation is None
