from __future__ import annotations

import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TextIO

from noema.commands import CommandRegistry, SlashCommand
from noema.events import ResourceEvent, ResourceEventKind
from noema.models import (
    ExecutionMetrics,
    ExecutionStatus,
    ResourceDescriptor,
    ResourceError,
    ResourceExecution,
    ResourceRequest,
    SessionTurn,
)
from noema.protocol import ResourceAdapter
from noema.renderer import TerminalRenderer

InputReader = Callable[[int], str | None]
TurnCallback = Callable[[SessionTurn], None]


@dataclass(slots=True)
class ResourceSession:
    adapter: ResourceAdapter
    renderer: TerminalRenderer = field(default_factory=TerminalRenderer)
    input_stream: TextIO = sys.stdin
    timeout_seconds: int = 0
    echo_user_messages: bool = False
    on_turn: TurnCallback | None = None
    history: list[SessionTurn] = field(default_factory=list)
    exit_reason: str = "quit"
    last_metrics: ExecutionMetrics | None = None
    resource: ResourceDescriptor = field(init=False)
    commands: CommandRegistry = field(init=False)
    _running: bool = field(init=False, default=True)

    def __post_init__(self) -> None:
        self.resource = self.adapter.descriptor()
        self.commands = CommandRegistry()
        self._running = True
        self._register_default_commands()

    def run(self, *, read_message: InputReader | None = None) -> str:
        reader = read_message or self._read_message
        self.renderer.print(
            self.renderer.render_header(self.resource, commands=self.commands.names())
        )
        while self._running:
            try:
                user_text = reader(self.timeout_seconds)
            except KeyboardInterrupt:
                self.exit_reason = "interrupted"
                break
            if user_text is None:
                self.exit_reason = "timeout" if self.timeout_seconds else "eof"
                break
            user_text = user_text.strip()
            if user_text.startswith("/"):
                self.handle_command(user_text)
                continue
            if not user_text:
                continue
            self.submit(user_text)
        self.renderer.print(self.renderer.render_exit(self.exit_reason))
        return self.exit_reason

    def submit(self, content: str) -> SessionTurn:
        if self.echo_user_messages:
            self.renderer.print(self.renderer.render_user_message(content))
        request = ResourceRequest(content=content)
        events: list[ResourceEvent] = []
        started_at = datetime.now(UTC)
        try:
            execution = self.adapter.execute(request, on_event=events.append)
        except Exception as exc:
            error = ResourceError(
                code="adapter_exception",
                user_message="The resource adapter failed while executing the request.",
                technical_detail=repr(exc),
                retryable=False,
                cause=exc.__class__.__name__,
            )
            execution = ResourceExecution(
                resource=self.resource,
                request=request,
                status=ExecutionStatus.FAILED,
                error=error,
                metrics=ExecutionMetrics(),
                started_at=started_at,
                ended_at=datetime.now(UTC),
            )
        if execution.metrics:
            self.last_metrics = execution.metrics
        for event in events:
            if event.kind == ResourceEventKind.METRICS_UPDATED and event.metrics is not None:
                self.last_metrics = event.metrics
        if execution.error is not None:
            self.renderer.print(self.renderer.render_error(execution.error))
        elif execution.response is not None:
            self.renderer.print(
                self.renderer.render_response(execution.response.content, execution.metrics)
            )
        turn = SessionTurn(request=request, execution=execution)
        self.history.append(turn)
        if self.on_turn is not None:
            self.on_turn(turn)
        return turn

    def handle_command(self, value: str) -> bool:
        command = self.commands.resolve(value)
        if command is None:
            self.renderer.print(self.renderer.render_system(f"Commande inconnue: {value}"))
            return False
        command.handler()
        return True

    def _register_default_commands(self) -> None:
        self.commands.register(SlashCommand("/help", "affiche cette aide", self._help))
        self.commands.register(
            SlashCommand("/resource", "décrit la ressource active", self._resource)
        )
        self.commands.register(
            SlashCommand("/metrics", "affiche les dernières métriques", self._metrics)
        )
        self.commands.register(SlashCommand("/clear", "nettoie l'écran", self._clear))
        self.commands.register(
            SlashCommand("/quit", "termine la session", self._quit, aliases=("/exit",))
        )

    def _help(self) -> None:
        self.renderer.print(self.renderer.render_help(self.commands.descriptions()))

    def _resource(self) -> None:
        self.renderer.print(self.renderer.render_resource(self.resource))

    def _metrics(self) -> None:
        self.renderer.print(self.renderer.render_metrics(self.last_metrics))

    def _clear(self) -> None:
        self.renderer.clear()
        self.renderer.print(
            self.renderer.render_header(self.resource, commands=self.commands.names())
        )

    def _quit(self) -> None:
        self.exit_reason = "quit"
        self._running = False

    def _read_message(self, timeout_seconds: int) -> str | None:
        self.renderer.print(self.renderer.render_prompt(), end="")
        line = self.input_stream.readline()
        return None if line == "" else line
