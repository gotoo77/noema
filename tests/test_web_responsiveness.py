from __future__ import annotations

from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler
from threading import Barrier, Event, Lock, Thread
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.request import urlopen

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
from noema.models import CapabilityState, ResourceCapabilities
from noema.web.app import (
    _HTTP_MAX_CONCURRENT_REQUESTS,
    _OBSERVATION_DEADLINE_S,
    _OBSERVATION_MAX_PENDING,
    _OBSERVATION_MAX_PER_PROVIDER,
    _OBSERVATION_MAX_WORKERS,
    ModelManagerWebApp,
    _BoundedThreadingHTTPServer,
    _Observation,
    _ObservationPool,
    _observe_providers,
    render_index,
)


class BlockingProvider:
    def __init__(
        self,
        provider_id: str,
        *,
        status_wait: Event | None = None,
        inventory_wait: Event | None = None,
        models: list[ModelDescriptor] | None = None,
    ) -> None:
        self.provider_id = provider_id
        self.status_wait = status_wait
        self.inventory_wait = inventory_wait
        self.models = models or []
        self.status_calls = 0
        self.inventory_calls = 0

    def descriptor(self) -> ProviderDescriptor:
        return ProviderDescriptor(
            id=self.provider_id,
            name=self.provider_id.title(),
            kind="test",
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
        self.status_calls += 1
        if self.status_wait is not None:
            self.status_wait.wait(timeout=5)
        return ProviderStatus(
            provider_id=self.provider_id,
            state=ProviderStatusState.RUNNING,
            message=f"{self.provider_id} is reachable.",
        )

    def list_installed(self) -> list[ModelDescriptor]:
        self.inventory_calls += 1
        if self.inventory_wait is not None:
            self.inventory_wait.wait(timeout=5)
        return list(self.models)


def _model(provider_id: str, model_id: str) -> ModelDescriptor:
    return ModelDescriptor(
        id=model_id,
        name=model_id,
        provider_id=provider_id,
        state=ModelState.INSTALLED,
    )


def _section(page: str, provider_id: str) -> str:
    start = page.index(f"<section id='provider-{provider_id}'>")
    end = page.find("<section id='provider-", start + 1)
    return page[start:] if end == -1 else page[start:end]


def _wait_until(condition: object, timeout_s: float = 2.0) -> bool:
    deadline = monotonic() + timeout_s
    while monotonic() < deadline:
        if callable(condition) and condition():
            return True
        sleep(0.005)
    return False


def test_observation_bounds_and_deadline_constants() -> None:
    assert _OBSERVATION_DEADLINE_S == 1.0
    assert _OBSERVATION_MAX_WORKERS == 4
    assert _OBSERVATION_MAX_PENDING == 4
    assert _OBSERVATION_MAX_PER_PROVIDER == 2
    assert _HTTP_MAX_CONCURRENT_REQUESTS == 8


def test_deadline_bounds_page_and_fast_provider_remains_observable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("noema.web.app._OBSERVATION_DEADLINE_S", 0.2)
    release = Event()
    blocked = BlockingProvider("blocked", status_wait=release, inventory_wait=release)
    fast = BlockingProvider(
        "fast",
        models=[_model("fast", "fast:1")],
    )

    try:
        started = monotonic()
        page = render_index(ModelManager([blocked, fast]))
        elapsed = monotonic() - started
    finally:
        release.set()

    assert elapsed >= 0.18
    assert elapsed < 1.0
    assert blocked.status_calls == 1
    assert blocked.inventory_calls == 1
    assert page.index("id='provider-blocked'") < page.index("id='provider-fast'")

    blocked_section = _section(page, "blocked")
    assert "<dt>Status</dt><dd>unknown</dd>" in blocked_section
    assert "Provider observation timed out." in blocked_section
    assert "Model inventory unavailable. Observation timed out." in blocked_section
    assert "No installed models reported." not in blocked_section
    assert "stopped" not in blocked_section.lower()
    assert "Traceback" not in page
    assert "RuntimeError" not in page

    fast_section = _section(page, "fast")
    assert "<dt>Status</dt><dd>running</dd>" in fast_section
    assert "fast:1" in fast_section


def test_status_obtained_before_deadline_is_preserved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("noema.web.app._OBSERVATION_DEADLINE_S", 0.15)
    release = Event()
    provider = BlockingProvider("partial", inventory_wait=release)

    try:
        page = render_index(ModelManager([provider]))
    finally:
        release.set()

    section = _section(page, "partial")
    assert "<dt>Status</dt><dd>running</dd>" in section
    assert "Provider observation timed out." not in section
    assert "Model inventory unavailable. Observation timed out." in section
    assert "No installed models reported." not in section


def test_repeated_concurrent_refreshes_join_inflight_observations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("noema.web.app._OBSERVATION_DEADLINE_S", 0.05)
    release = Event()
    blocked = BlockingProvider(
        "blocked",
        status_wait=release,
        inventory_wait=release,
    )
    fast = BlockingProvider("fast", models=[_model("fast", "fast:1")])
    app = ModelManagerWebApp(ModelManager([blocked, fast]))
    barrier = Barrier(5)
    pages: list[str] = []

    def fetch() -> None:
        barrier.wait(timeout=2)
        pages.append(app.index())

    threads = [Thread(target=fetch, daemon=True) for _ in range(5)]
    try:
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=3)
        assert len(pages) == 5
        assert all("fast:1" in page for page in pages)
        assert blocked.status_calls == 1
        assert blocked.inventory_calls == 1
        assert len(app._observation_pool._entries) <= _OBSERVATION_MAX_PER_PROVIDER
        assert app._observation_pool._worker_count <= _OBSERVATION_MAX_WORKERS
        assert len(app._observation_pool._queue) <= _OBSERVATION_MAX_PENDING
    finally:
        release.set()
        app._close()


def test_observation_pool_saturation_is_explicit_in_render(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("noema.web.app._OBSERVATION_DEADLINE_S", 0.05)
    release = Event()
    providers = [
        BlockingProvider(
            f"p{index}",
            status_wait=release,
            inventory_wait=release,
        )
        for index in range(5)
    ]

    try:
        page = render_index(ModelManager(providers))
    finally:
        release.set()

    assert "Provider observation capacity is saturated." in page
    assert "Model inventory unavailable. Observation capacity is saturated." in page
    positions = [page.index(f"id='provider-p{index}'") for index in range(5)]
    assert positions == sorted(positions)
    assert "Traceback" not in page
    assert "RuntimeError" not in page


def test_observation_pool_bounds_active_and_pending_tasks() -> None:
    pool = _ObservationPool(max_workers=4, max_pending=4, max_per_provider=2)
    release = Event()
    started: list[Event] = []

    def blocking_call(index: int) -> str:
        started[index].set()
        release.wait(timeout=5)
        return f"done-{index}"

    observations = []
    try:
        for index in range(4):
            started.append(Event())
            observation = pool.submit(
                f"provider-{index}",
                "status",
                lambda value=index: blocking_call(value),
            )
            assert observation is not None
            observations.append(observation)
        assert all(event.wait(timeout=2) for event in started)

        # A second facet for an already active provider is allowed (2 per provider),
        # a third one is rejected for that provider.
        second = pool.submit("provider-0", "inventory", lambda: "second")
        assert second is not None
        assert pool.submit("provider-0", "catalog", lambda: "third") is None

        # Fill the remaining three pending slots (one is already used by
        # provider-0 inventory).
        assert second is not None
        for index in range(3):
            observation = pool.submit(
                f"provider-{index + 4}",
                "status",
                lambda value=index: f"pending-{value}",
            )
            assert observation is not None

        # Active = 4, pending = 4: new work is refused explicitly.
        assert pool.submit("provider-9", "status", lambda: "overflow") is None
    finally:
        pool.close()
        release.set()

    assert all(observation.done.wait(timeout=2) for observation in observations)
    for observation in observations:
        assert observation.result is not None


def test_observation_pool_close_does_not_wait_for_running_call() -> None:
    pool = _ObservationPool(max_workers=4, max_pending=4, max_per_provider=2)
    release = Event()
    started = Event()

    def blocked_call() -> str:
        started.set()
        release.wait(timeout=5)
        return "finished"

    observation = pool.submit("provider", "status", blocked_call)
    assert observation is not None
    assert started.wait(timeout=2)

    started_at = monotonic()
    pool.close()
    elapsed = monotonic() - started_at

    assert elapsed < 0.5
    assert pool.submit("provider", "inventory", lambda: "never") is None
    assert not observation.done.is_set()
    release.set()
    assert observation.done.wait(timeout=2)
    assert observation.result == "finished"


def test_bounded_http_server_saturates_and_closes_without_waiting() -> None:
    release = Event()
    all_started = Event()
    lock = Lock()
    active = 0

    class BlockingHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            nonlocal active
            with lock:
                active += 1
                if active >= _HTTP_MAX_CONCURRENT_REQUESTS:
                    all_started.set()
            release.wait(timeout=5)
            body = b"ok"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            return

    server = _BoundedThreadingHTTPServer(("127.0.0.1", 0), BlockingHandler)
    port = server.server_address[1]
    server_thread = Thread(
        target=lambda: server.serve_forever(poll_interval=0.05),
        daemon=True,
    )
    server_thread.start()
    results: list[int] = []

    def client() -> None:
        with urlopen(f"http://127.0.0.1:{port}/", timeout=5) as response:
            results.append(response.status)

    clients = [Thread(target=client, daemon=True) for _ in range(_HTTP_MAX_CONCURRENT_REQUESTS)]
    try:
        for thread in clients:
            thread.start()
        assert all_started.wait(timeout=3)

        with pytest.raises(HTTPError) as exc_info:
            urlopen(f"http://127.0.0.1:{port}/", timeout=3)
        assert exc_info.value.code == 503
        assert b"too many concurrent requests" in exc_info.value.read()

        started_at = monotonic()
        server.shutdown()
        server.server_close()
        elapsed = monotonic() - started_at
        assert elapsed < 1.0
    finally:
        release.set()
        for thread in clients:
            thread.join(timeout=5)
        server_thread.join(timeout=5)

    assert results == [200] * _HTTP_MAX_CONCURRENT_REQUESTS


def test_successful_mutation_invalidates_inflight_observation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("noema.web.app._OBSERVATION_DEADLINE_S", 0.2)

    class FreshnessProvider:
        def __init__(self) -> None:
            self.models = ["old"]
            self.inventory_started = Event()
            self.release_first_inventory = Event()
            self._first_inventory = True

        def descriptor(self) -> ProviderDescriptor:
            return ProviderDescriptor(
                id="fresh",
                name="Fresh",
                kind="test",
                capabilities=ResourceCapabilities(
                    {
                        "model_inventory": CapabilityState.SUPPORTED,
                        "model_inspection": CapabilityState.SUPPORTED,
                        "model_installation": CapabilityState.SUPPORTED,
                        "model_removal": CapabilityState.UNSUPPORTED,
                        "remote_catalog": CapabilityState.UNSUPPORTED,
                        "operation_progress": CapabilityState.SUPPORTED,
                    }
                ),
            )

        def provider_status(self) -> ProviderStatus:
            return ProviderStatus(
                provider_id="fresh",
                state=ProviderStatusState.RUNNING,
                message="fresh is reachable.",
            )

        def list_installed(self) -> list[ModelDescriptor]:
            snapshot = list(self.models)
            if self._first_inventory:
                self._first_inventory = False
                self.inventory_started.set()
                self.release_first_inventory.wait(timeout=5)
            return [
                ModelDescriptor(
                    id=model_id,
                    name=model_id,
                    provider_id="fresh",
                    state=ModelState.INSTALLED,
                )
                for model_id in snapshot
            ]

        def install_model(self, model_id: str, *, on_event: object = None) -> ModelOperation:
            del on_event
            self.models.append(model_id)
            return ModelOperation(
                provider_id="fresh",
                model_id=model_id,
                action="install",
                status=ModelOperationStatus.SUCCEEDED,
            )

    provider = FreshnessProvider()
    app = ModelManagerWebApp(ModelManager([provider]))
    first: dict[str, str] = {}
    first_thread = Thread(target=lambda: first.setdefault("html", app.index()), daemon=True)
    try:
        first_thread.start()
        assert provider.inventory_started.wait(timeout=2)

        app.install("fresh", "new")
        assert _wait_until(
            lambda: (
                app.last_operation is not None
                and app.last_operation.status is ModelOperationStatus.SUCCEEDED
            )
        )

        pool = app._observation_pool
        old_entries = [key for key in pool._entries if key[0] == "fresh"]
        assert old_entries
        assert all(key[2] < pool._generations["fresh"] for key in old_entries)

        second_page = app.index()
        assert "<h4>old</h4>" not in second_page
        assert "Model inventory unavailable. Observation capacity is saturated." in second_page
        assert any(key[0] == "fresh" for key in pool._entries)
    finally:
        provider.release_first_inventory.set()
        first_thread.join(timeout=3)
    assert _wait_until(
        lambda: not app._observation_pool._entries and app._observation_pool._worker_count == 0
    )

    third_page = app.index()
    assert "<h4>old</h4>" in third_page
    assert "<h4>new</h4>" in third_page
    app._close()


def test_invalidation_keeps_active_observations_counted_until_completion() -> None:
    pool = _ObservationPool(max_workers=4, max_pending=4, max_per_provider=2)
    release = Event()
    started = [Event(), Event()]

    def call(index: int) -> int:
        started[index].set()
        release.wait(timeout=5)
        return index

    first = pool.submit("provider", "status", lambda: call(0))
    second = pool.submit("provider", "inventory", lambda: call(1))
    assert first is not None
    assert second is not None
    assert all(event.wait(timeout=2) for event in started)

    pool.invalidate("provider")

    assert len(pool._entries) == 2
    assert all(key[2] == 0 for key in pool._entries)
    assert pool.submit("provider", "status", lambda: "new") is None

    release.set()
    assert first.done.wait(timeout=2)
    assert second.done.wait(timeout=2)
    assert _wait_until(lambda: not pool._entries and pool._worker_count == 0)

    fresh = pool.submit("provider", "status", lambda: "new")
    assert fresh is not None
    assert fresh.done.wait(timeout=2)
    assert fresh.result == "new"
    pool.close()


def test_old_worker_cannot_remove_new_generation_entry() -> None:
    pool = _ObservationPool(max_workers=4, max_pending=4, max_per_provider=2)
    old_release = Event()
    new_release = Event()
    old_started = Event()
    new_started = Event()

    def old_call() -> str:
        old_started.set()
        old_release.wait(timeout=5)
        return "old"

    def new_call() -> str:
        new_started.set()
        new_release.wait(timeout=5)
        return "new"

    old = pool.submit("provider", "status", old_call)
    assert old is not None
    assert old_started.wait(timeout=2)
    pool.invalidate("provider")
    new = pool.submit("provider", "status", new_call)
    assert new is not None
    assert new_started.wait(timeout=2)
    assert old.key != new.key

    old_release.set()
    assert old.done.wait(timeout=2)
    assert pool._entries.get(new.key) is new

    new_release.set()
    assert new.done.wait(timeout=2)
    assert new.result == "new"
    assert _wait_until(lambda: not pool._entries and pool._worker_count == 0)
    pool.close()


def test_startup_burst_keeps_pending_queue_strictly_bounded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pool = _ObservationPool(max_workers=4, max_pending=4, max_per_provider=2)
    assigned: list[_Observation] = []

    def fake_start(observation: _Observation) -> None:
        pool._worker_count += 1
        assigned.append(observation)

    monkeypatch.setattr(pool, "_start_worker_locked", fake_start)

    accepted = [pool.submit(f"provider-{index}", "status", lambda: "ok") for index in range(8)]

    assert all(observation is not None for observation in accepted)
    assert len(assigned) == _OBSERVATION_MAX_WORKERS
    assert len(pool._queue) == _OBSERVATION_MAX_PENDING
    assert pool.submit("overflow", "status", lambda: "no") is None
    pool.close()


@pytest.mark.parametrize(
    ("completed_at", "expected_timed_out"),
    [(0.999, False), (1.0, False), (1.001, True)],
)
def test_completion_after_deadline_is_not_retained(
    monkeypatch: pytest.MonkeyPatch,
    completed_at: float,
    expected_timed_out: bool,
) -> None:
    monkeypatch.setattr("noema.web.app._OBSERVATION_DEADLINE_S", 1.0)
    times = iter([0.0, 0.5, 0.5])
    monkeypatch.setattr("noema.web.app.monotonic", lambda: next(times))

    class StaticPool:
        def submit(
            self,
            provider_id: str,
            facet: str,
            call: object,
        ) -> _Observation:
            observation = _Observation((provider_id, facet, 0), call)  # type: ignore[arg-type]
            observation.completed_at = completed_at
            observation.result = (
                ProviderStatus(provider_id=provider_id, state=ProviderStatusState.RUNNING)
                if facet == "status"
                else []
            )
            observation.done.set()
            return observation

    provider = BlockingProvider("p")
    manager = ModelManager([provider])
    outcomes = _observe_providers(
        manager,
        manager.providers(),
        StaticPool(),  # type: ignore[arg-type]
    )

    assert outcomes[("p", "status")].timed_out is expected_timed_out
    assert outcomes[("p", "inventory")].timed_out is expected_timed_out
    if expected_timed_out:
        assert outcomes[("p", "status")].value is None
    else:
        assert outcomes[("p", "status")].value is not None


def test_concurrent_mutations_keep_single_active_operation() -> None:
    class MutationProvider:
        def __init__(self) -> None:
            self.calls: list[str] = []
            self.started = Event()
            self.release = Event()

        def descriptor(self) -> ProviderDescriptor:
            return ProviderDescriptor(
                id="mut",
                name="Mut",
                kind="test",
                capabilities=ResourceCapabilities(
                    {
                        "model_inventory": CapabilityState.SUPPORTED,
                        "model_installation": CapabilityState.SUPPORTED,
                        "model_removal": CapabilityState.SUPPORTED,
                    }
                ),
            )

        def list_installed(self) -> list[ModelDescriptor]:
            return []

        def provider_status(self) -> ProviderStatus:
            return ProviderStatus(
                provider_id="mut",
                state=ProviderStatusState.RUNNING,
            )

        def install_model(self, model_id: str, *, on_event: object = None) -> ModelOperation:
            del on_event
            self.calls.append(model_id)
            self.started.set()
            self.release.wait(timeout=5)
            return ModelOperation(
                provider_id="mut",
                model_id=model_id,
                action="install",
                status=ModelOperationStatus.SUCCEEDED,
                ended_at=datetime.now(UTC),
            )

        def remove_model(self, model_id: str, *, on_event: object = None) -> ModelOperation:
            del on_event
            return ModelOperation(
                provider_id="mut",
                model_id=model_id,
                action="remove",
                status=ModelOperationStatus.SUCCEEDED,
                ended_at=datetime.now(UTC),
            )

    provider = MutationProvider()
    app = ModelManagerWebApp(ModelManager([provider]))
    barrier = Barrier(5)

    def start_install(index: int) -> None:
        barrier.wait(timeout=2)
        app.install("mut", f"m{index}")

    threads = [Thread(target=start_install, args=(i,), daemon=True) for i in range(5)]
    try:
        for thread in threads:
            thread.start()
        assert provider.started.wait(timeout=2)
        for thread in threads:
            thread.join(timeout=2)
        assert len(provider.calls) == 1
        assert app.last_operation is not None
        assert app.last_operation.status is ModelOperationStatus.RUNNING
    finally:
        provider.release.set()

    assert _wait_until(
        lambda: (
            app.last_operation is not None
            and app.last_operation.status is ModelOperationStatus.SUCCEEDED
        )
    )
    assert len(provider.calls) == 1
