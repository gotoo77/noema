from __future__ import annotations

import io
from datetime import UTC, datetime

import pytest

from noema import (
    CapabilityState,
    ExecutionMetrics,
    ExecutionStatus,
    PlainTextRenderer,
    RenderStyle,
    ResourceCapabilities,
    ResourceDescriptor,
    ResourceError,
    ResourceEvent,
    ResourceEventKind,
    ResourceExecution,
    ResourceRequest,
    ResourceResponse,
    ResourceSession,
    TerminalRenderer,
    format_compact_metrics,
    format_detailed_metrics,
)


class FakeAdapter:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.requests: list[ResourceRequest] = []

    def descriptor(self) -> ResourceDescriptor:
        return ResourceDescriptor(
            name="Fake",
            kind="deterministic",
            identifier="fake",
            provider="tests",
            location="local",
            capabilities=ResourceCapabilities.from_names(
                supported=("chat", "streaming"),
                unsupported=("vision",),
                unknown=("tools",),
            ),
        )

    def execute(self, request: ResourceRequest, *, on_event=None) -> ResourceExecution:  # type: ignore[no-untyped-def]
        self.requests.append(request)
        metrics = ExecutionMetrics(wall_duration_s=0.542, output_tokens=20, tokens_per_second=40)
        if self.fail:
            error = ResourceError(
                code="timeout",
                user_message="The resource request timed out.",
                technical_detail="simulated",
                retryable=True,
            )
            return ResourceExecution(
                resource=self.descriptor(),
                request=request,
                status=ExecutionStatus.FAILED,
                error=error,
                metrics=metrics,
                started_at=datetime.now(UTC),
                ended_at=datetime.now(UTC),
            )
        if on_event is not None:
            on_event(type("Event", (), {"kind": "metrics_updated", "metrics": metrics})())
        return ResourceExecution(
            resource=self.descriptor(),
            request=request,
            status=ExecutionStatus.SUCCEEDED,
            response=ResourceResponse(content=f"Echo: {request.content}", fragments=("Echo",)),
            metrics=metrics,
            started_at=datetime.now(UTC),
            ended_at=datetime.now(UTC),
        )


class EventMetricsAdapter(FakeAdapter):
    def execute(self, request: ResourceRequest, *, on_event=None) -> ResourceExecution:  # type: ignore[no-untyped-def]
        self.requests.append(request)
        if on_event is not None:
            on_event(
                ResourceEvent(
                    ResourceEventKind.METRICS_UPDATED,
                    metrics=ExecutionMetrics(wall_duration_s=1.2, output_tokens=7),
                )
            )
        return ResourceExecution(
            resource=self.descriptor(),
            request=request,
            status=ExecutionStatus.SUCCEEDED,
            response=ResourceResponse(content="event metrics only"),
            metrics=ExecutionMetrics(),
            started_at=datetime.now(UTC),
            ended_at=datetime.now(UTC),
        )


class ExplodingAdapter(FakeAdapter):
    def execute(self, request: ResourceRequest, *, on_event=None) -> ResourceExecution:  # type: ignore[no-untyped-def]
        del request, on_event
        raise RuntimeError("boom")


def test_descriptor_and_capabilities() -> None:
    descriptor = FakeAdapter().descriptor()

    assert descriptor.capabilities.supports("chat")
    assert descriptor.capabilities.state("vision") is CapabilityState.UNSUPPORTED
    assert descriptor.capabilities.state("tools") is CapabilityState.UNKNOWN
    assert descriptor.to_dict()["name"] == "Fake"


def test_metrics_formatting() -> None:
    metrics = ExecutionMetrics(wall_duration_s=0.542, output_tokens=20, tokens_per_second=40)

    assert format_compact_metrics(metrics) == "542ms · 20 tok · 40 tok/s"
    detailed = format_detailed_metrics(metrics)
    assert "Wall duration: 542ms" in detailed
    assert "Input tokens: unavailable" in detailed


def test_renderer_without_color() -> None:
    stream = io.StringIO()
    renderer = TerminalRenderer(style=None, stream=stream)
    text = renderer.render_response("Bonjour", ExecutionMetrics(output_tokens=1))

    assert "\033[" not in text
    assert "Bonjour" in text


def test_renderer_can_force_color(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NO_COLOR", raising=False)
    renderer = TerminalRenderer(style=RenderStyle(color="always"))

    text = renderer.render_response("Bonjour", ExecutionMetrics(output_tokens=1))

    assert "\033[36mBonjour\033[0m" in text


def test_no_color_overrides_forced_color(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NO_COLOR", "1")
    renderer = TerminalRenderer(style=RenderStyle(color="always"))

    text = renderer.render_response("Bonjour", ExecutionMetrics(output_tokens=1))

    assert "\033[" not in text


def test_plain_renderer_resource() -> None:
    text = PlainTextRenderer().render_resource(FakeAdapter().descriptor())

    assert "Name: Fake" in text
    assert "yes: chat" in text
    assert "no: vision" in text
    assert "unknown: tools" in text


def test_session_success_history_and_commands() -> None:
    output = io.StringIO()
    turns = []
    session = ResourceSession(
        adapter=FakeAdapter(),
        renderer=TerminalRenderer(app_name="Test", stream=output),
        on_turn=turns.append,
    )

    reason = session.run(read_message=_reader(["/help", "/resource", "hello", "/metrics", "/quit"]))

    rendered = output.getvalue()
    assert reason == "quit"
    assert "Test · Fake" in rendered
    assert "Echo: hello" in rendered
    assert "Wall duration: 542ms" in rendered
    assert len(session.history) == 1
    assert turns == session.history
    assert "Session ended: quit" in rendered


def test_session_exit_alias() -> None:
    output = io.StringIO()
    session = ResourceSession(adapter=FakeAdapter(), renderer=TerminalRenderer(stream=output))

    assert session.run(read_message=_reader(["/exit"])) == "quit"
    assert "Session ended: quit" in output.getvalue()


def test_session_eof_exit() -> None:
    output = io.StringIO()
    session = ResourceSession(adapter=FakeAdapter(), renderer=TerminalRenderer(stream=output))

    assert session.run(read_message=_reader([None])) == "eof"
    assert "Session ended: eof" in output.getvalue()


def test_session_keyboard_interrupt_has_clean_exit() -> None:
    output = io.StringIO()
    session = ResourceSession(adapter=FakeAdapter(), renderer=TerminalRenderer(stream=output))

    def interrupt(_timeout_seconds: int) -> str | None:
        raise KeyboardInterrupt

    assert session.run(read_message=interrupt) == "interrupted"
    assert "Session ended: interrupted" in output.getvalue()


def test_session_unknown_command() -> None:
    output = io.StringIO()
    session = ResourceSession(adapter=FakeAdapter(), renderer=TerminalRenderer(stream=output))

    assert not session.handle_command("/wat")
    assert "Commande inconnue: /wat" in output.getvalue()


def test_session_error() -> None:
    output = io.StringIO()
    session = ResourceSession(
        adapter=FakeAdapter(fail=True),
        renderer=TerminalRenderer(stream=output),
    )

    session.submit("timeout")

    rendered = output.getvalue()
    assert "Error" in rendered
    assert "Code: timeout" in rendered
    assert session.history[0].execution.status is ExecutionStatus.FAILED


def test_session_uses_real_metrics_updated_event() -> None:
    output = io.StringIO()
    session = ResourceSession(
        adapter=EventMetricsAdapter(),
        renderer=TerminalRenderer(stream=output),
    )

    session.run(read_message=_reader(["hello", "/metrics", "/quit"]))

    rendered = output.getvalue()
    assert "event metrics only" in rendered
    assert "Wall duration: 1.2s" in rendered
    assert "Output tokens: 7" in rendered


def test_session_catches_adapter_exception() -> None:
    output = io.StringIO()
    session = ResourceSession(
        adapter=ExplodingAdapter(),
        renderer=TerminalRenderer(stream=output),
    )

    turn = session.submit("boom")

    rendered = output.getvalue()
    assert "Error" in rendered
    assert "The resource adapter failed" in rendered
    assert "RuntimeError" not in rendered
    assert turn.execution.status is ExecutionStatus.FAILED
    assert turn.execution.error is not None
    assert turn.execution.error.code == "adapter_exception"


def test_serialization() -> None:
    execution = FakeAdapter().execute(ResourceRequest("hello"))

    data = execution.to_dict()

    assert data["request"]["content"] == "hello"
    assert data["response"]["content"] == "Echo: hello"
    assert data["metrics"]["output_tokens"] == 20


def _reader(values: list[str]):
    items = iter(values)

    def read_message(timeout_seconds: int) -> str | None:
        del timeout_seconds
        return next(items, None)

    return read_message
