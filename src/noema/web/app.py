from __future__ import annotations

import argparse
import hmac
import html
import secrets
from dataclasses import replace
from datetime import UTC, datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Lock, Thread
from urllib.parse import parse_qs

from noema.lifecycle.events import ModelEvent, ModelEventKind
from noema.lifecycle.manager import ModelManager
from noema.lifecycle.models import (
    ModelDescriptor,
    ModelError,
    ModelOperation,
    ModelOperationStatus,
    ModelProgress,
    ProviderDescriptor,
    ProviderStatus,
    ProviderStatusState,
)
from noema.models import CapabilityState
from noema.providers import LlamaCppModelProvider, OllamaModelProvider
from noema.web.diagnostics import render_diagnostics
from noema.web.receipt import render_latest_receipt, render_receipt

# Threat model for POST /install and POST /remove: local-browser CSRF/origin
# protection, not general authentication. Requests must come from a loopback
# client to a 127.0.0.1 server, carry the exact Host/Origin, be same-origin
# according to Sec-Fetch-Site, and include the per-process CSRF token rendered
# in the forms. Headers missing, duplicated or contradictory are rejected.
# Local processes able to read the page or talk to the loopback port are not
# authenticated by this mechanism.
# Local mutation forms contain only provider_id, model_id and a CSRF token.
# 4 KiB bounds memory before reading while leaving ample room for long Ollama tags.
_MAX_MUTATION_BODY_BYTES = 4096
_FORM_CONTENT_TYPE = "application/x-www-form-urlencoded"
_EXPECTED_FORM_FIELDS = frozenset({"provider_id", "model_id"})


class ModelManagerWebApp:
    def __init__(self, manager: ModelManager) -> None:
        self.manager = manager
        self.last_operation: ModelOperation | None = None
        self._lock = Lock()
        self._csrf_token = secrets.token_urlsafe(32)

    def index(self) -> str:
        with self._lock:
            last_operation = self.last_operation
        return render_index(
            self.manager,
            last_operation=last_operation,
            csrf_token=self._csrf_token,
        )

    def diagnostics(self) -> str:
        return render_diagnostics(self.manager, css=_CSS)

    def csrf_token_matches(self, value: str) -> bool:
        return hmac.compare_digest(value.encode("utf-8"), self._csrf_token.encode("utf-8"))

    def install(self, provider_id: str, model_id: str) -> None:
        if model_id.strip():
            self._start_operation(provider_id, model_id.strip(), "install")

    def remove(self, provider_id: str, model_id: str) -> None:
        if model_id.strip():
            self._start_operation(provider_id, model_id.strip(), "remove")

    def _start_operation(self, provider_id: str, model_id: str, action: str) -> None:
        with self._lock:
            if self.last_operation is not None and _operation_is_active(self.last_operation):
                return
            self.last_operation = _starting_operation(provider_id, model_id, action)
        thread = Thread(
            target=self._run_operation,
            args=(provider_id, model_id, action),
            daemon=True,
        )
        thread.start()

    def _run_operation(self, provider_id: str, model_id: str, action: str) -> None:
        def on_event(event: ModelEvent) -> None:
            self._apply_event(provider_id, model_id, action, event)

        try:
            if action == "install":
                operation = self.manager.install_model(provider_id, model_id, on_event=on_event)
            else:
                operation = self.manager.remove_model(provider_id, model_id, on_event=on_event)
        except Exception as exc:
            operation = ModelOperation(
                provider_id=provider_id,
                model_id=model_id,
                action=action,
                status=ModelOperationStatus.FAILED,
                error=ModelError(
                    code="provider_exception",
                    user_message=f"Provider {provider_id} failed during model {action}.",
                    technical_detail=repr(exc),
                    retryable=False,
                    cause=exc.__class__.__name__,
                ),
                ended_at=datetime.now(UTC),
            )
        with self._lock:
            self.last_operation = operation

    def _apply_event(
        self,
        provider_id: str,
        model_id: str,
        action: str,
        event: ModelEvent,
    ) -> None:
        with self._lock:
            current = self.last_operation or _starting_operation(provider_id, model_id, action)
            if event.kind is ModelEventKind.PROGRESS_UPDATED and event.progress is not None:
                self.last_operation = replace(
                    current,
                    status=ModelOperationStatus.RUNNING,
                    progress=event.progress,
                    error=None,
                    ended_at=None,
                )
            elif event.operation is not None and event.kind in {
                ModelEventKind.OPERATION_COMPLETED,
                ModelEventKind.OPERATION_FAILED,
            }:
                self.last_operation = event.operation


def render_index(
    manager: ModelManager,
    *,
    last_operation: ModelOperation | None = None,
    csrf_token: str = "",
) -> str:
    providers = manager.providers()
    operation_active = last_operation is not None and _operation_is_active(last_operation)
    body = [
        "<!doctype html>",
        "<html lang='en'>",
        "<head>",
        "<meta charset='utf-8'>",
        "<meta name='viewport' content='width=device-width, initial-scale=1'>",
        *(_active_operation_refresh_meta(operation_active)),
        "<title>Noema Resource Manager</title>",
        "<style>",
        _CSS,
        "</style>",
        "</head>",
        "<body>",
        "<main>",
        "<header>",
        "<p class='eyebrow'>Resources</p>",
        "<h1>Noema Resource Manager</h1>",
        "<nav aria-label='Resource views'><strong>Models</strong> "
        "<a href='/diagnostics'>Diagnostic</a></nav>",
        _providers_nav_html(providers),
        "</header>",
    ]
    if last_operation is not None:
        body.append(_operation_html(last_operation))
    if not providers:
        body.append("<section><h2>Providers</h2><p>No model provider registered.</p></section>")
    for provider in providers:
        body.append(
            _provider_html(
                manager,
                provider,
                operation_active=operation_active,
                csrf_token=csrf_token,
            )
        )
    body.extend(["</main>", "</body>", "</html>"])
    return "\n".join(body)


def _active_operation_refresh_meta(operation_active: bool) -> list[str]:
    if not operation_active:
        return []
    return ["<meta http-equiv='refresh' content='1'>"]


def _providers_nav_html(providers: list[ProviderDescriptor]) -> str:
    if not providers:
        return ""
    links = " ".join(
        f"<a href='#provider-{html.escape(provider.id)}'>{html.escape(provider.name)}</a>"
        for provider in providers
    )
    return f"<nav aria-label='Providers'>{links}</nav>"


def serve(app: ModelManagerWebApp, *, host: str, port: int) -> None:
    handler = _handler_for(app, allow_latest=host == "127.0.0.1")
    server = HTTPServer((host, port), handler)
    print(f"Noema Resource Manager: http://{host}:{port}")
    server.serve_forever()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the local Noema resource manager GUI.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--ollama-host", default="http://127.0.0.1:11434")
    parser.add_argument("--llamacpp-host", default="http://127.0.0.1:9931")
    parser.add_argument("--diagnostic-history", type=Path, help="Selected historical JSON")
    parser.add_argument("--diagnostic-log", type=Path, help="Selected UTF-8 startup excerpt")
    args = parser.parse_args(argv)

    if args.diagnostic_history is not None and args.host != "127.0.0.1":
        parser.error("Historical diagnostics require --host 127.0.0.1")
    try:
        ollama_provider = OllamaModelProvider(
            host=args.ollama_host,
            diagnostic_history=args.diagnostic_history,
            diagnostic_log=args.diagnostic_log,
        )
    except (OSError, ValueError) as exc:
        parser.error(f"Invalid diagnostic history: {exc}")
    llamacpp_provider = LlamaCppModelProvider(host=args.llamacpp_host)
    manager = ModelManager([ollama_provider, llamacpp_provider])
    serve(ModelManagerWebApp(manager), host=args.host, port=args.port)
    return 0


def _handler_for(
    app: ModelManagerWebApp, *, allow_latest: bool = False
) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/receipt/latest":
                if not allow_latest or not self._latest_allowed():
                    self.send_error(HTTPStatus.FORBIDDEN)
                    return
                self._send_html(render_latest_receipt(css=_CSS), no_store=True)
                return
            if self.path == "/receipt":
                self._send_html(render_receipt(css=_CSS, allow_latest=allow_latest), no_store=True)
                return
            if self.path == "/diagnostics":
                self._send_html(app.diagnostics(), no_store=True)
                return
            if self.path != "/":
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            self._send_html(app.index())

        def _latest_allowed(self) -> bool:
            address = self.server.server_address
            if not isinstance(address, tuple) or len(address) != 2:
                return False
            expected = f"127.0.0.1:{address[1]}"
            return (
                address[0] == "127.0.0.1"
                and self.client_address[0] == "127.0.0.1"
                and self.headers.get("Host") == expected
                and self.headers.get("Origin") in (None, f"http://{expected}")
                and self.headers.get("Sec-Fetch-Site") in (None, "none", "same-origin")
            )

        def do_POST(self) -> None:
            if self.path not in ("/install", "/remove"):
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            if not self._mutation_allowed():
                self.send_error(HTTPStatus.FORBIDDEN)
                return
            if self.headers.get_all("Transfer-Encoding"):
                self.send_error(HTTPStatus.BAD_REQUEST)
                return
            length_header = self._single_header("Content-Length")
            if length_header is None or not length_header.isascii() or not length_header.isdigit():
                self.send_error(HTTPStatus.BAD_REQUEST)
                return
            content_length = int(length_header)
            if content_length > _MAX_MUTATION_BODY_BYTES:
                self.send_error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
                return
            content_type = self._single_header("Content-Type")
            if (
                content_type is None
                or content_type.split(";", 1)[0].strip().lower() != _FORM_CONTENT_TYPE
            ):
                self.send_error(HTTPStatus.UNSUPPORTED_MEDIA_TYPE)
                return
            raw = self.rfile.read(content_length)
            if len(raw) != content_length:
                self.send_error(HTTPStatus.BAD_REQUEST)
                return
            try:
                data = parse_qs(
                    raw.decode("utf-8"),
                    keep_blank_values=True,
                    strict_parsing=True,
                )
            except (UnicodeDecodeError, ValueError):
                self.send_error(HTTPStatus.BAD_REQUEST)
                return
            token_values = data.pop("csrf_token", None)
            if (
                token_values is None
                or len(token_values) != 1
                or not app.csrf_token_matches(token_values[0])
            ):
                self.send_error(HTTPStatus.FORBIDDEN)
                return
            if set(data) != _EXPECTED_FORM_FIELDS:
                self.send_error(HTTPStatus.BAD_REQUEST)
                return
            provider_id = _single_form_value(data.get("provider_id"))
            model_id = _single_form_value(data.get("model_id"))
            if provider_id is None or model_id is None:
                self.send_error(HTTPStatus.BAD_REQUEST)
                return
            if self.path == "/install":
                app.install(provider_id, model_id)
            else:
                app.remove(provider_id, model_id)
            self.send_response(HTTPStatus.SEE_OTHER)
            self.send_header("Location", "/")
            self.end_headers()

        def _single_header(self, name: str) -> str | None:
            values = self.headers.get_all(name)
            if values is None or len(values) != 1:
                return None
            return values[0]

        def _mutation_allowed(self) -> bool:
            address = self.server.server_address
            if not isinstance(address, tuple) or len(address) != 2:
                return False
            host, port = address
            if host != "127.0.0.1" or type(port) is not int or not 1 <= port <= 65535:
                return False
            client = self.client_address
            if not isinstance(client, tuple) or not client or client[0] != "127.0.0.1":
                return False
            expected_host = f"127.0.0.1:{port}"
            return (
                self._single_header("Host") == expected_host
                and self._single_header("Origin") == f"http://{expected_host}"
                and self._single_header("Sec-Fetch-Site") == "same-origin"
            )

        def log_message(self, format: str, *args: object) -> None:
            return

        def _send_html(self, content: str, *, no_store: bool = False) -> None:
            encoded = content.encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(encoded)))
            if no_store:
                self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(encoded)

    return Handler


def _provider_html(
    manager: ModelManager,
    provider: ProviderDescriptor,
    *,
    operation_active: bool,
    csrf_token: str = "",
) -> str:
    try:
        status = manager.provider_status(provider.id)
    except Exception as exc:
        status = ProviderStatus(
            provider_id=provider.id,
            state=ProviderStatusState.UNKNOWN,
            message="Provider status unavailable.",
            error=ModelError(
                code="provider_exception",
                user_message="Provider status unavailable.",
                technical_detail=repr(exc),
                retryable=False,
                cause=exc.__class__.__name__,
            ),
        )
    try:
        models = manager.list_installed(provider.id)
        inventory_unavailable = False
    except Exception:
        models = []
        inventory_unavailable = True
    parts = [
        f"<section id='provider-{html.escape(provider.id)}'>",
        f"<h2>{html.escape(provider.name)}</h2>",
        f"<p>{html.escape(provider.kind)}"
        + (f" · {html.escape(provider.location)}" if provider.location else "")
        + "</p>",
        _status_html(status),
        _capabilities_html(provider),
        _install_panel(
            manager,
            provider,
            operation_active=operation_active,
            csrf_token=csrf_token,
        ),
        "<h3>Installed Models</h3>",
    ]
    if inventory_unavailable:
        parts.append("<p class='error'>Model inventory unavailable.</p>")
    elif models:
        parts.append("<div class='models'>")
        parts.extend(
            _model_html(
                provider,
                model,
                operation_active=operation_active,
                csrf_token=csrf_token,
            )
            for model in models
        )
        parts.append("</div>")
    else:
        parts.append("<p>No installed models reported.</p>")
    parts.append("</section>")
    return "\n".join(parts)


def _status_html(status: ProviderStatus) -> str:
    facts = [
        _fact("Status", status.state.value),
        _fact("Message", status.message),
        _fact("Models", str(status.model_count) if status.model_count is not None else None),
        _fact("Storage", _format_bytes(status.storage_bytes)),
    ]
    lines = ["<dl class='status'>", "".join(fact for fact in facts if fact), "</dl>"]
    if status.error is not None:
        lines.append(f"<p class='error'>{html.escape(status.error.user_message)}</p>")
    return "\n".join(lines)


def _model_html(
    provider: ProviderDescriptor,
    model: ModelDescriptor,
    *,
    operation_active: bool,
    csrf_token: str = "",
) -> str:
    facts = [
        _fact("State", model.state.value),
        _fact("Family", model.family),
        _fact("Parameters", model.parameter_size),
        _fact("Quantization", model.quantization),
        _fact("Context", str(model.context_window) if model.context_window else None),
        _fact("Size", _format_bytes(model.size_bytes)),
    ]
    parts = [
        "<article>",
        f"<h4>{html.escape(model.name)}</h4>",
        "<dl>",
        "".join(fact for fact in facts if fact),
        "</dl>",
    ]
    if provider.capabilities.state("model_removal") is CapabilityState.SUPPORTED:
        parts.extend(
            [
                "<form method='post' action='/remove'>",
                f"<input type='hidden' name='provider_id' value='{html.escape(provider.id)}'>",
                f"<input type='hidden' name='model_id' value='{html.escape(model.id)}'>",
                f"<input type='hidden' name='csrf_token' value='{html.escape(csrf_token)}'>",
                f"<button type='submit'{_disabled_attr(operation_active)}>Uninstall</button>",
                "</form>",
            ]
        )
    parts.append("</article>")
    return "\n".join(parts)


def _starting_operation(provider_id: str, model_id: str, action: str) -> ModelOperation:
    return ModelOperation(
        provider_id=provider_id,
        model_id=model_id,
        action=action,
        status=ModelOperationStatus.RUNNING,
        progress=ModelProgress("Connecting to provider..."),
    )


def _operation_html(operation: ModelOperation) -> str:
    css_class = _operation_css_class(operation)
    title = _operation_title(operation)
    status = _operation_status_label(operation)
    lines = [
        f"<aside class='{css_class}'>",
        "<div class='operation-main'>",
        f"<strong>{html.escape(title)}</strong>",
        f"<code>{html.escape(operation.model_id)}</code>",
        "</div>",
    ]
    if status is not None:
        lines.append(f"<span class='operation-status'>{html.escape(status)}</span>")
    if _operation_is_active(operation) and operation.progress is not None:
        progress = _progress_label(operation)
        lines.append(f"<p>{html.escape(progress)}</p>")
    if operation.error is not None:
        lines.append(f"<p>{html.escape(operation.error.user_message)}</p>")
    lines.append("</aside>")
    return "\n".join(lines)


def _operation_is_active(operation: ModelOperation) -> bool:
    return operation.status in {
        ModelOperationStatus.PENDING,
        ModelOperationStatus.RUNNING,
    }


def _operation_css_class(operation: ModelOperation) -> str:
    if operation.status is ModelOperationStatus.SUCCEEDED:
        return "ok"
    if _operation_is_active(operation):
        return "pending"
    return "error"


def _operation_title(operation: ModelOperation) -> str:
    if operation.action == "install":
        if operation.metadata.get("result") == "already_installed":
            return "Model already installed"
        if operation.status is ModelOperationStatus.SUCCEEDED:
            return "Model installed"
        if operation.status is ModelOperationStatus.FAILED:
            return "Install failed"
        return "Installing model"
    if operation.action == "remove":
        if operation.status is ModelOperationStatus.SUCCEEDED:
            return "Model uninstalled"
        if operation.status is ModelOperationStatus.FAILED:
            return "Uninstall failed"
        return "Uninstalling model"
    return operation.action.replace("_", " ").title()


def _operation_status_label(operation: ModelOperation) -> str | None:
    if operation.status is ModelOperationStatus.SUCCEEDED:
        return None
    labels = {
        ModelOperationStatus.PENDING: "Pending",
        ModelOperationStatus.RUNNING: "Working",
        ModelOperationStatus.FAILED: "Failed",
        ModelOperationStatus.CANCELLED: "Cancelled",
    }
    return labels[operation.status]


def _progress_label(operation: ModelOperation) -> str:
    if operation.progress is None:
        return ""
    parts = [operation.progress.message]
    percent = operation.progress.percent
    if percent is not None:
        parts.append(f"{percent:.0f}%")
    quantities = _progress_quantities(operation)
    if quantities is not None:
        parts.append(quantities)
    return " · ".join(parts)


def _progress_quantities(operation: ModelOperation) -> str | None:
    if operation.progress is None:
        return None
    completed = _format_bytes(operation.progress.completed_bytes)
    total = _format_bytes(operation.progress.total_bytes)
    if completed is None or total is None:
        return None
    return f"{completed} / {total}"


def _install_panel(
    manager: ModelManager,
    provider: ProviderDescriptor,
    *,
    operation_active: bool,
    csrf_token: str = "",
) -> str:
    installation_state = provider.capabilities.state("model_installation")
    if installation_state is not CapabilityState.SUPPORTED:
        if installation_state is CapabilityState.UNSUPPORTED:
            return "<p class='hint'>Model installation is not supported by this provider.</p>"
        return "<p class='hint'>Model installation availability is unknown for this provider.</p>"
    catalog_state = provider.capabilities.state("remote_catalog")
    available_models: list[ModelDescriptor] | None = None
    if catalog_state is CapabilityState.SUPPORTED:
        available_models = _available_models(manager, provider)
    form = _install_form(
        provider,
        available_models or [],
        operation_active=operation_active,
        csrf_token=csrf_token,
    )
    if catalog_state is CapabilityState.SUPPORTED:
        if available_models is None:
            return form + "<p class='error'>Available models unavailable.</p>"
        return form + _available_models_html(available_models)
    if catalog_state is CapabilityState.UNSUPPORTED:
        return form + (
            "<p class='hint'>Remote catalog unavailable for this provider. "
            "Enter a model identifier manually.</p>"
        )
    return form + (
        "<p class='hint'>Remote catalog availability is unknown for this provider. "
        "Enter a model identifier manually.</p>"
    )


def _available_models(
    manager: ModelManager,
    provider: ProviderDescriptor,
) -> list[ModelDescriptor] | None:
    try:
        return manager.list_available(provider.id)
    except Exception:
        return None


def _install_form(
    provider: ProviderDescriptor,
    available_models: list[ModelDescriptor],
    *,
    operation_active: bool,
    csrf_token: str = "",
) -> str:
    list_attribute = (
        f" list='available-models-{html.escape(provider.id)}'" if available_models else ""
    )
    parts = [
        "<form method='post' action='/install' class='install'>",
        f"<input type='hidden' name='provider_id' value='{html.escape(provider.id)}'>",
        f"<input type='hidden' name='csrf_token' value='{html.escape(csrf_token)}'>",
        "<label>Install model</label>",
        f"<input name='model_id'{list_attribute} "
        f"placeholder='{html.escape(_install_placeholder(available_models))}' autocomplete='off'>",
        f"<button type='submit'{_disabled_attr(operation_active)}>Install</button>",
    ]
    if available_models:
        parts.append(f"<datalist id='available-models-{html.escape(provider.id)}'>")
        parts.extend(
            f"<option value='{html.escape(model.id)}'>{html.escape(model.name)}</option>"
            for model in available_models
        )
        parts.append("</datalist>")
    parts.append("</form>")
    return "\n".join(parts)


def _disabled_attr(disabled: bool) -> str:
    return " disabled" if disabled else ""


def _install_placeholder(available_models: list[ModelDescriptor]) -> str:
    return "Search model..." if available_models else "model-id"


def _available_models_html(available_models: list[ModelDescriptor]) -> str:
    if not available_models:
        return "<p class='hint'>No available models reported by this provider.</p>"
    items = "".join(
        f"<li><strong>{html.escape(model.name)}</strong><code>{html.escape(model.id)}</code></li>"
        for model in available_models
    )
    return f"<div class='catalog'><h3>Available Models</h3><ul>{items}</ul></div>"


def _capabilities_html(provider: ProviderDescriptor) -> str:
    if not provider.capabilities.states:
        return ""
    items = [
        f"<li><span>{html.escape(name)}</span><strong>{html.escape(state.value)}</strong></li>"
        for name, state in sorted(provider.capabilities.states.items())
    ]
    return "<ul class='caps'>" + "".join(items) + "</ul>"


def _fact(label: str, value: str | None) -> str:
    if not value:
        return ""
    return f"<dt>{html.escape(label)}</dt><dd>{html.escape(value)}</dd>"


def _format_bytes(value: int | None) -> str | None:
    if value is None:
        return None
    units = ["B", "KB", "MB", "GB", "TB"]
    size = float(value)
    unit = units[0]
    for unit in units:
        if size < 1024 or unit == units[-1]:
            break
        size /= 1024
    return f"{size:.1f} {unit}"


def _single_form_value(values: list[str] | None) -> str | None:
    if values is None or len(values) != 1:
        return None
    value = values[0].strip()
    return value or None


_CSS = """
:root { color-scheme: light dark; font-family: Inter, ui-sans-serif, system-ui, sans-serif; }
body { margin: 0; background: #111; color: #eee; }
main { max-width: 980px; margin: 0 auto; padding: 32px 20px; }
header { margin-bottom: 24px; }
h1, h2, h3, h4 { margin: 0 0 12px; }
.eyebrow { margin: 0 0 4px; color: #aaa; }
nav { display: flex; gap: 8px; margin-top: 12px; }
nav a { color: inherit; }
nav strong { border-bottom: 2px solid #eee; padding-bottom: 4px; }
section { border-top: 1px solid #333; padding: 24px 0; }
.models { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 12px; }
article, aside { border: 1px solid #333; border-radius: 8px; padding: 16px; background: #181818; }
aside {
  margin-bottom: 16px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  align-items: flex-start;
}
aside.ok { border-color: #2f7d46; }
aside.error { border-color: #9b3535; }
aside.pending { border-color: #8a7430; }
aside p { margin: 0; }
.operation-main { display: flex; flex-direction: column; gap: 4px; }
.operation-main code { color: #ddd; }
.operation-status { font-weight: 700; }
.error { color: #ff9a9a; }
.hint { color: #aaa; margin-top: -8px; }
.catalog h3 { margin-top: 16px; }
.catalog ul { display: grid; gap: 8px; padding: 0; list-style: none; }
.catalog li { display: flex; flex-direction: column; gap: 2px; }
.catalog code { color: #aaa; }
dl { display: grid; grid-template-columns: max-content 1fr; gap: 4px 12px; }
dt { color: #aaa; }
dd { margin: 0; }
.caps { display: flex; flex-wrap: wrap; gap: 8px; padding: 0; list-style: none; }
.caps li {
  border: 1px solid #333;
  border-radius: 999px;
  padding: 4px 10px;
  display: flex;
  gap: 8px;
}
form { display: flex; gap: 8px; align-items: end; flex-wrap: wrap; }
.install { margin: 18px 0; }
label { display: block; color: #aaa; }
input {
  min-width: 240px;
  padding: 8px 10px;
  border-radius: 6px;
  border: 1px solid #444;
  background: #111;
  color: #eee;
}
button {
  padding: 8px 12px;
  border-radius: 6px;
  border: 1px solid #555;
  background: #eee;
  color: #111;
  cursor: pointer;
}
"""


if __name__ == "__main__":
    raise SystemExit(main())
