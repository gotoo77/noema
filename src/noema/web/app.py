from __future__ import annotations

import argparse
import hmac
import html
import secrets
import socket
import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import BoundedSemaphore, Condition, Event, Lock, Thread
from time import monotonic
from typing import cast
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
from noema.web.icons import render_icon
from noema.web.receipt import render_latest_receipt, render_receipt
from noema.web.shell import (
    CSS as _CSS,
)
from noema.web.shell import (
    confirm_dialog_html,
    index_script_html,
    model_monogram_html,
    monogram_html,
    observed_at_html,
    status_badge_html,
    topbar_html,
)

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

# Web observation bounds. A request waits at most this long for all provider
# observations; work already obtained is kept, incomplete work is reported as
# unavailable. Active workers, pending observations and observations per
# provider are bounded independently. The HTTP server also bounds the number
# of concurrent request threads.
_OBSERVATION_DEADLINE_S = 1.0
_OBSERVATION_MAX_WORKERS = 4
_OBSERVATION_MAX_PENDING = 4
_OBSERVATION_MAX_PER_PROVIDER = 2
_HTTP_MAX_CONCURRENT_REQUESTS = 8


class _Observation:
    __slots__ = ("call", "completed_at", "done", "exception", "key", "result")

    def __init__(self, key: tuple[str, str, int], call: Callable[[], object]) -> None:
        self.key = key
        self.call = call
        self.done = Event()
        self.result: object = None
        self.exception: BaseException | None = None
        self.completed_at: float | None = None


@dataclass(frozen=True, slots=True)
class _ObservationOutcome:
    value: object | None = None
    exception: BaseException | None = None
    timed_out: bool = False
    saturated: bool = False


class _ObservationPool:
    """Bounded daemon-thread pool with single-flight observations by key.

    Keys include a per-provider generation. Invalidating a provider makes
    future submissions use a new generation while already running observations
    remain counted against all bounds. Workers are daemon threads and exit when
    no queued work remains. Closing the pool is non-blocking: queued
    observations are failed immediately and already running calls are left to
    finish in the background. Those calls are not cancelled because urllib
    offers no cancellation mechanism here.
    """

    def __init__(
        self,
        *,
        max_workers: int = _OBSERVATION_MAX_WORKERS,
        max_pending: int = _OBSERVATION_MAX_PENDING,
        max_per_provider: int = _OBSERVATION_MAX_PER_PROVIDER,
    ) -> None:
        self.max_workers = max_workers
        self.max_pending = max_pending
        self.max_per_provider = max_per_provider
        self._condition = Condition()
        self._entries: dict[tuple[str, str, int], _Observation] = {}
        self._queue: deque[_Observation] = deque()
        self._generations: dict[str, int] = {}
        self._worker_count = 0
        self._closed = False

    def submit(
        self,
        provider_id: str,
        facet: str,
        call: Callable[[], object],
    ) -> _Observation | None:
        with self._condition:
            if self._closed:
                return None
            generation = self._generations.get(provider_id, 0)
            key = (provider_id, facet, generation)
            existing = self._entries.get(key)
            if existing is not None:
                return existing
            provider_entries = sum(1 for entry_key in self._entries if entry_key[0] == provider_id)
            if provider_entries >= self.max_per_provider:
                return None
            observation = _Observation(key, call)
            if self._worker_count < self.max_workers:
                self._entries[key] = observation
                self._start_worker_locked(observation)
                return observation
            if len(self._queue) >= self.max_pending:
                return None
            self._entries[key] = observation
            self._queue.append(observation)
            return observation

    def _start_worker_locked(self, observation: _Observation) -> None:
        self._worker_count += 1
        worker = threading.Thread(
            target=self._worker,
            args=(observation,),
            name=f"noema-observe-{self._worker_count}",
            daemon=True,
        )
        worker.start()

    def invalidate(self, provider_id: str) -> None:
        """Move future submissions for a provider to a new generation."""
        with self._condition:
            self._generations[provider_id] = self._generations.get(provider_id, 0) + 1
            retained: deque[_Observation] = deque()
            while self._queue:
                observation = self._queue.popleft()
                if observation.key[0] == provider_id:
                    observation.exception = RuntimeError("observation invalidated")
                    observation.completed_at = monotonic()
                    if self._entries.get(observation.key) is observation:
                        del self._entries[observation.key]
                    observation.done.set()
                else:
                    retained.append(observation)
            self._queue = retained

    def _worker(self, observation: _Observation | None = None) -> None:
        while True:
            with self._condition:
                if self._closed:
                    if observation is not None:
                        observation.exception = RuntimeError("observation pool closed")
                        observation.completed_at = monotonic()
                        if self._entries.get(observation.key) is observation:
                            del self._entries[observation.key]
                        observation.done.set()
                    self._worker_count -= 1
                    return
                if observation is None:
                    if not self._queue:
                        self._worker_count -= 1
                        return
                    observation = self._queue.popleft()
            try:
                observation.result = observation.call()
            except Exception as exc:
                observation.exception = exc
            finally:
                with self._condition:
                    if self._entries.get(observation.key) is observation:
                        del self._entries[observation.key]
                observation.completed_at = monotonic()
                observation.done.set()
            observation = None

    def close(self) -> None:
        """Stop accepting work without waiting for in-flight observations."""
        with self._condition:
            self._closed = True
            while self._queue:
                observation = self._queue.popleft()
                observation.exception = RuntimeError("observation pool closed")
                observation.completed_at = monotonic()
                if self._entries.get(observation.key) is observation:
                    del self._entries[observation.key]
                observation.done.set()


class _BoundedThreadingHTTPServer(ThreadingHTTPServer):
    """Concurrent HTTP server with an explicit cap on request threads."""

    daemon_threads = True
    block_on_close = False

    def __init__(
        self,
        server_address: tuple[str, int],
        request_handler: type[BaseHTTPRequestHandler],
    ) -> None:
        self._request_slots = BoundedSemaphore(_HTTP_MAX_CONCURRENT_REQUESTS)
        super().__init__(server_address, request_handler)

    def process_request(
        self,
        request: socket.socket | tuple[bytes, socket.socket],
        client_address: tuple[str, int],
    ) -> None:
        if not self._request_slots.acquire(blocking=False):
            if isinstance(request, socket.socket):
                self._reject_over_capacity(request)
            else:
                request[1].close()
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self._request_slots.release()
            raise

    def process_request_thread(
        self,
        request: socket.socket | tuple[bytes, socket.socket],
        client_address: tuple[str, int],
    ) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._request_slots.release()

    def _reject_over_capacity(self, request: socket.socket) -> None:
        body = b"Service Unavailable: too many concurrent requests\n"
        response = (
            b"HTTP/1.1 503 Service Unavailable\r\n"
            b"Content-Type: text/plain; charset=utf-8\r\n"
            + f"Content-Length: {len(body)}\r\n".encode("ascii")
            + b"Connection: close\r\n\r\n"
            + body
        )
        try:
            # Consume the rejected request briefly so closing the socket does not
            # reset the connection before the 503 response is read on Windows.
            request.settimeout(0.1)
            request.recv(4096)
        except OSError:
            pass
        try:
            request.sendall(response)
        except OSError:
            pass
        finally:
            self.shutdown_request(request)


class ModelManagerWebApp:
    def __init__(self, manager: ModelManager) -> None:
        self.manager = manager
        self.last_operation: ModelOperation | None = None
        self._lock = Lock()
        self._csrf_token = secrets.token_urlsafe(32)
        self._observation_pool = _ObservationPool()

    def index(self) -> str:
        with self._lock:
            last_operation = self.last_operation
        return _render_index_with_pool(
            self.manager,
            last_operation=last_operation,
            csrf_token=self._csrf_token,
            observation_pool=self._observation_pool,
        )

    def _close(self) -> None:
        self._observation_pool.close()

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
        self._observation_pool.invalidate(provider_id)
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
            self._observation_pool.invalidate(provider_id)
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
                self._observation_pool.invalidate(provider_id)
                self.last_operation = event.operation


def render_index(
    manager: ModelManager,
    *,
    last_operation: ModelOperation | None = None,
    csrf_token: str = "",
) -> str:
    pool = _ObservationPool()
    try:
        return _render_index_with_pool(
            manager,
            last_operation=last_operation,
            csrf_token=csrf_token,
            observation_pool=pool,
        )
    finally:
        pool.close()


def _render_index_with_pool(
    manager: ModelManager,
    *,
    last_operation: ModelOperation | None,
    csrf_token: str,
    observation_pool: _ObservationPool,
) -> str:
    providers = manager.providers()
    observations = _observe_providers(manager, providers, observation_pool)
    operation_active = last_operation is not None and _operation_is_active(last_operation)
    body = [
        "<!doctype html>",
        "<html lang='fr'>",
        "<head>",
        "<meta charset='utf-8'>",
        "<meta name='viewport' content='width=device-width, initial-scale=1'>",
        *(_active_operation_refresh_meta(operation_active)),
        "<title>Noema Resource Manager — NOEMA Precision Control</title>",
        "<script>document.documentElement.classList.add('js');</script>",
        "<style>",
        _CSS,
        "</style>",
        index_script_html(),
        "</head>",
        "<body>",
        "<a class='skip-link' href='#main'>Aller au contenu principal</a>",
        topbar_html("global", in_index=True),
        confirm_dialog_html(),
        "<main class='page' id='main'>",
        "<header class='page-head'>",
        "<p class='eyebrow'>Resources · Noema Resource Manager</p>",
        "<h1>NOEMA Precision Control</h1>",
        "<p class='subtitle'>Supervision locale des providers de modèles, "
        "diagnostics et reçus PROBE. Observations fraîches, bornées et horodatées "
        "uniquement lorsqu'elles sont disponibles.</p>",
        "</header>",
    ]
    if last_operation is not None:
        body.append(_operation_html(last_operation))
    body.append(
        _global_view_html(
            manager,
            providers,
            observations,
            operation_active=operation_active,
            csrf_token=csrf_token,
        )
    )
    body.append("<section id='view-models' class='view is-hidden' data-view='models'>")
    body.append("<header class='page-head'><p class='eyebrow'>NOEMA · Inventaire</p>")
    body.append("<h1>Modèles</h1>")
    body.append(
        "<p class='subtitle'>Héritage A — inventaire dense, recherche locale et gestion "
        "des modèles installés.</p></header>"
    )
    body.append(
        "<div class='toolbar'>"
        "<div class='search'>"
        f"<label for='model-search'>{render_icon('search', size=13)} "
        "Rechercher un modèle ou un provider</label>"
        "<input id='model-search' type='search' placeholder='Filtrer les modèles…' "
        "autocomplete='off'></div>"
        f"{_providers_nav_html(providers)}</div>"
    )
    if not providers:
        body.append(
            "<section class='empty-state'><h2>Providers</h2>"
            "<p>No model provider registered.</p></section>"
        )
    for provider in providers:
        body.append(
            _provider_html(
                manager,
                provider,
                operation_active=operation_active,
                csrf_token=csrf_token,
                status_outcome=observations[(provider.id, "status")],
                inventory_outcome=observations[(provider.id, "inventory")],
            )
        )
    body.extend(["</section>", "</main>", "</body>", "</html>"])
    return "\n".join(body)


def _global_view_html(
    manager: ModelManager,
    providers: list[ProviderDescriptor],
    observations: dict[tuple[str, str], _ObservationOutcome],
    *,
    operation_active: bool,
    csrf_token: str,
) -> str:
    del operation_active, csrf_token
    rows: list[dict[str, object]] = []
    for provider in providers:
        status_outcome = observations[(provider.id, "status")]
        inventory_outcome = observations[(provider.id, "inventory")]
        status = _observed_status(manager, provider, status_outcome)
        models, unavailable, message = _observed_inventory(manager, provider, inventory_outcome)
        rows.append(
            {
                "provider": provider,
                "status": status,
                "status_outcome": status_outcome,
                "models": models,
                "unavailable": unavailable,
                "message": message,
            }
        )
    running = sum(
        1
        for row in rows
        if cast(ProviderStatus, row["status"]).state == ProviderStatusState.RUNNING
        and not cast(_ObservationOutcome, row["status_outcome"]).timed_out
        and not cast(_ObservationOutcome, row["status_outcome"]).saturated
    )
    inventories_available = sum(1 for row in rows if not row["unavailable"])
    observed_models = sum(len(cast(list[ModelDescriptor], row["models"])) for row in rows)
    exhaustive = bool(rows) and inventories_available == len(rows)
    saturated = any(outcome.saturated for outcome in observations.values())
    parts: list[str] = ["<section id='view-global' class='view' data-view='global'>"]
    if saturated:
        parts.append(
            "<div class='alert alert-warn' role='status'>"
            f"{render_icon('triangle-alert', size=15)} "
            "<strong>Capacité d'observation saturée.</strong> "
            "Les observations incomplètes restent affichées comme indisponibles ; "
            "aucun résultat n'est inventé et aucun état n'est transformé en "
            "<code>stopped</code>.</div>"
        )
    parts.append("<div class='metric-grid' aria-label='Indicateurs observés'>")
    parts.append(
        f"<div class='metric'><span class='metric-label'>Providers disponibles</span>"
        f"<span class='metric-value'>{running} / {len(providers)}</span>"
        f"<span class='metric-note'>État <code>running</code> observé</span></div>"
    )
    partial_badge = "" if exhaustive else " <span class='cap unknown'>compte partiel</span>"
    exhaustive_note = "Inventaires complets" if exhaustive else "Total exhaustif : non communiqué"
    parts.append(
        f"<div class='metric'><span class='metric-label'>Modèles observés{partial_badge}</span>"
        f"<span class='metric-value'>{observed_models}</span>"
        f"<span class='metric-note'>{exhaustive_note}</span></div>"
    )
    parts.append(
        f"<div class='metric'><span class='metric-label'>Inventaires disponibles</span>"
        f"<span class='metric-value'>{inventories_available} / {len(providers)}</span>"
        f"<span class='metric-note'>Vide valide ≠ indisponible</span></div>"
    )
    parts.append(
        "<div class='metric'><span class='metric-label'>Échéance d'observation</span>"
        "<span class='metric-value'>1,0 s</span>"
        "<span class='metric-note'>4 workers · 4 en attente · 2/provider · HTTP 8</span></div>"
    )
    parts.append("</div>")
    parts.append(
        "<div class='toolbar'><div class='filter-row' role='group' "
        "aria-label='Sélection de provider'>"
        "<button type='button' class='filter-chip' data-provider-filter='all' "
        "aria-pressed='true'>Tous</button>"
    )
    for row in rows:
        provider = cast(ProviderDescriptor, row["provider"])
        status = cast(ProviderStatus, row["status"])
        parts.append(
            f"<button type='button' class='filter-chip' "
            f"data-provider-filter='{html.escape(provider.id)}' aria-pressed='false'>"
            f"<span class='dot dot-{status.state.value}'></span>"
            f"{html.escape(provider.name)}</button>"
        )
    parts.append("</div></div>")
    if not rows:
        parts.append("<p class='empty-state'>No model provider registered.</p>")
    parts.append("<div class='overview-grid'>")
    for row in rows:
        provider = cast(ProviderDescriptor, row["provider"])
        status = cast(ProviderStatus, row["status"])
        status_outcome = cast(_ObservationOutcome, row["status_outcome"])
        models = cast(list[ModelDescriptor], row["models"])
        unavailable = bool(row["unavailable"])
        message = str(row["message"])
        state = status.state.value
        if status_outcome.saturated:
            state = "saturated"
        parts.append(
            f"<article class='overview-panel' data-provider='{html.escape(provider.id)}' "
            f"data-state='{html.escape(state)}' "
            f"aria-labelledby='overview-{html.escape(provider.id)}'>"
        )
        parts.append(
            "<div class='overview-head'><div class='provider-title'>"
            f"{monogram_html(provider, status)}<div>"
            f"<h2 id='overview-{html.escape(provider.id)}'>{html.escape(provider.name)}</h2>"
            f"<p class='endpoint'>{html.escape(provider.kind)}"
            + (f" · {html.escape(provider.location)}" if provider.location else "")
            + "</p></div></div>"
            f"<div class='provider-state'>{status_badge_html(status, status_outcome)}"
            f"{observed_at_html(status, status_outcome)}</div></div>"
        )
        count_label = "Indisponible" if unavailable else str(len(models))
        exhaustive_label = (
            "Non déterminable (inventaire indisponible)"
            if unavailable
            else "Inventaire complet fourni par le provider"
        )
        storage = _format_bytes(status.storage_bytes)
        parts.append(
            "<div class='overview-body'><dl class='facts'>"
            f"<dt>Statut</dt><dd><code>{html.escape(status.state.value)}</code></dd>"
            f"<dt>Message</dt><dd>{html.escape(status.message or '—')}</dd>"
            f"<dt>Compte observé</dt><dd>{html.escape(count_label)}</dd>"
            f"<dt>Exhaustivité</dt><dd>{html.escape(exhaustive_label)}</dd>"
            + (
                f"<dt>Stockage déclaré</dt><dd>{html.escape(storage)}</dd>"
                "<dt>Portée du stockage</dt>"
                "<dd>Taille déclarée par le provider — pas une mesure de "
                "l'occupation physique du disque ou de la VRAM</dd>"
                if storage
                else ""
            )
            + "</dl>"
            + _capabilities_html(provider)
            + "</div>"
        )
        parts.append("<div class='overview-inventory'><h3>Inventaire observé</h3>")
        if unavailable:
            parts.append(f"<p class='state-unavailable'>{html.escape(message)}</p>")
        elif models:
            parts.append("<ul class='overview-models'>")
            parts.extend(f"<li>{html.escape(model.name)}</li>" for model in models)
            parts.append("</ul>")
        else:
            parts.append("<p>No installed models reported.</p>")
        parts.append("</div>")
        parts.append(
            f"<div class='overview-actions'><a class='btn small' href='#view-models' "
            f"data-open-provider='{html.escape(provider.id)}'>Ouvrir dans Modèles</a></div>"
        )
        parts.append("</article>")
    parts.append("</div>")
    parts.append(
        "<div class='statusbar'><span>Observation locale · échéance 1,0 s · "
        "4 workers / 4 en attente / 2 par provider · serveur HTTP borné à 8 requêtes</span>"
        "<span>NOEMA Precision Control</span></div>"
    )
    parts.append("</section>")
    return "\n".join(parts)


def _observe_providers(
    manager: ModelManager,
    providers: list[ProviderDescriptor],
    pool: _ObservationPool,
) -> dict[tuple[str, str], _ObservationOutcome]:
    deadline = monotonic() + _OBSERVATION_DEADLINE_S
    submitted: dict[tuple[str, str], _Observation | None] = {}
    for provider in providers:
        provider_id = provider.id
        submitted[(provider_id, "status")] = pool.submit(
            provider_id,
            "status",
            partial(manager.provider_status, provider_id),
        )
        submitted[(provider_id, "inventory")] = pool.submit(
            provider_id,
            "inventory",
            partial(manager.list_installed, provider_id),
        )
    outcomes: dict[tuple[str, str], _ObservationOutcome] = {}
    for key, observation in submitted.items():
        if observation is None:
            outcomes[key] = _ObservationOutcome(saturated=True)
            continue
        remaining = deadline - monotonic()
        if remaining > 0:
            observation.done.wait(remaining)
        if (
            not observation.done.is_set()
            or observation.completed_at is None
            or observation.completed_at > deadline
        ):
            outcomes[key] = _ObservationOutcome(timed_out=True)
        elif observation.exception is not None:
            outcomes[key] = _ObservationOutcome(exception=observation.exception)
        else:
            outcomes[key] = _ObservationOutcome(value=observation.result)
    return outcomes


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
    server = _BoundedThreadingHTTPServer((host, port), handler)
    print(f"Noema Resource Manager: http://{host}:{port}")
    try:
        server.serve_forever()
    finally:
        server.server_close()
        app._close()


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
    status_outcome: _ObservationOutcome | None = None,
    inventory_outcome: _ObservationOutcome | None = None,
) -> str:
    status = _observed_status(manager, provider, status_outcome)
    models, inventory_unavailable, inventory_message = _observed_inventory(
        manager,
        provider,
        inventory_outcome,
    )
    parts = [
        f"<section id='provider-{html.escape(provider.id)}'>",
        "<div class='provider-head'>",
        monogram_html(provider, status),
        "<div class='provider-title'><div>",
        f"<h2>{html.escape(provider.name)}</h2>",
        f"<p class='provider-meta'>{html.escape(provider.kind)}"
        + (f" · {html.escape(provider.location)}" if provider.location else "")
        + "</p>",
        "</div></div>",
        f"<div class='provider-state'>{status_badge_html(status, status_outcome)}"
        f"{observed_at_html(status, status_outcome)}</div>",
        "</div>",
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
        parts.append(f"<p class='error'>{html.escape(inventory_message)}</p>")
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


def _observed_status(
    manager: ModelManager,
    provider: ProviderDescriptor,
    outcome: _ObservationOutcome | None,
) -> ProviderStatus:
    if outcome is None:
        try:
            return manager.provider_status(provider.id)
        except Exception as exc:
            return _provider_status_unavailable(provider.id, exc)
    if outcome.saturated:
        return _provider_status_observation_error(
            provider.id,
            message="Provider observation capacity is saturated.",
            code="observation_saturated",
        )
    if outcome.timed_out:
        return _provider_status_observation_error(
            provider.id,
            message="Provider observation timed out.",
            code="observation_timeout",
        )
    if outcome.exception is not None:
        return _provider_status_unavailable(provider.id, outcome.exception)
    return cast(ProviderStatus, outcome.value)


def _provider_status_unavailable(provider_id: str, exc: BaseException) -> ProviderStatus:
    return ProviderStatus(
        provider_id=provider_id,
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


def _provider_status_observation_error(
    provider_id: str,
    *,
    message: str,
    code: str,
) -> ProviderStatus:
    return ProviderStatus(
        provider_id=provider_id,
        state=ProviderStatusState.UNKNOWN,
        message=message,
        error=ModelError(
            code=code,
            user_message=message,
            retryable=True,
        ),
    )


def _observed_inventory(
    manager: ModelManager,
    provider: ProviderDescriptor,
    outcome: _ObservationOutcome | None,
) -> tuple[list[ModelDescriptor], bool, str]:
    if outcome is None:
        try:
            return manager.list_installed(provider.id), False, ""
        except Exception:
            return [], True, "Model inventory unavailable."
    if outcome.saturated:
        return (
            [],
            True,
            "Model inventory unavailable. Observation capacity is saturated.",
        )
    if outcome.timed_out:
        return [], True, "Model inventory unavailable. Observation timed out."
    if outcome.exception is not None:
        return [], True, "Model inventory unavailable."
    return cast(list[ModelDescriptor], outcome.value), False, ""


def _status_html(status: ProviderStatus) -> str:
    facts = [
        _fact("Status", status.state.value),
        _fact("Message", status.message),
        _fact("Models", str(status.model_count) if status.model_count is not None else None),
        _fact("Stockage déclaré (provider)", _format_bytes(status.storage_bytes)),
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
        _fact("Taille déclarée (provider)", _format_bytes(model.size_bytes)),
    ]
    parts = [
        "<article class='model-card'>",
        "<div class='model-head'>",
        model_monogram_html(model.name),
        f"<h4>{html.escape(model.name)}</h4>",
        "</div>",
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
                "<label class='nojs-confirm'>"
                "<input type='checkbox' required> Confirmer le retrait</label>",
                f"<button type='submit'{_disabled_attr(operation_active)}>"
                f"{render_icon('trash-2', size=13)}Uninstall</button>",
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
        f"<li class='cap {html.escape(state.value)}'><span>{html.escape(name)}</span>"
        f"<strong>{html.escape(state.value)}</strong></li>"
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


if __name__ == "__main__":
    raise SystemExit(main())
