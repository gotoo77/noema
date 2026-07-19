from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass
from typing import TextIO

from noema.metrics import format_compact_metrics, format_detailed_metrics
from noema.models import CapabilityState, ExecutionMetrics, ResourceDescriptor, ResourceError

ANSI_RESET = "\033[0m"
ANSI_COLORS = {
    "cyan": "36",
    "green": "32",
    "red": "31",
    "yellow": "33",
    "bold": "1",
}


@dataclass(frozen=True, slots=True)
class RenderStyle:
    width: int | None = None
    color: str = "auto"
    response_color: str = "cyan"
    error_color: str = "red"


class TerminalRenderer:
    def __init__(
        self,
        *,
        app_name: str = "Noema",
        style: RenderStyle | None = None,
        stream: TextIO | None = None,
        debug: bool = False,
    ) -> None:
        self.app_name = app_name
        self.style = style or RenderStyle()
        self.stream = stream or sys.stdout
        self.debug = debug

    def render_header(
        self,
        resource: ResourceDescriptor,
        *,
        commands: list[str] | None = None,
    ) -> str:
        line = self._line()
        subtitle = self._resource_subtitle(resource)
        commands_text = "  ".join(commands or ["/help", "/resource", "/metrics", "/clear", "/quit"])
        return "\n".join(
            ["", line, f"{self.app_name} · {resource.name}", subtitle, commands_text, line]
        )

    def render_user_message(self, content: str) -> str:
        return "\n".join(["", "You", f"> {content}"])

    def render_response(self, content: str, metrics: ExecutionMetrics | None = None) -> str:
        lines = ["", "Resource", "", self._color(content.rstrip(), self.style.response_color)]
        if metrics is not None:
            lines.extend(["", self._line(width=28), format_compact_metrics(metrics)])
        return "\n".join(lines)

    def render_metrics(self, metrics: ExecutionMetrics | None, *, detailed: bool = True) -> str:
        body = "Aucune métrique disponible."
        if metrics is not None:
            body = format_detailed_metrics(metrics) if detailed else format_compact_metrics(metrics)
        return "\n".join(["", "System", body])

    def render_error(self, error: ResourceError) -> str:
        lines = [
            "",
            self._color("Error", self.style.error_color),
            error.user_message,
            "",
            f"Code: {error.code}",
            f"Retryable: {'yes' if error.retryable else 'no'}",
        ]
        if self.debug:
            if error.technical_detail:
                lines.append(f"Detail: {error.technical_detail}")
            if error.cause:
                lines.append(f"Cause: {error.cause}")
        return "\n".join(lines)

    def render_help(self, commands: dict[str, str]) -> str:
        width = max((len(command) for command in commands), default=0)
        lines = ["", "System"]
        lines.extend(
            f"{command.ljust(width)}  {description}" for command, description in commands.items()
        )
        return "\n".join(lines)

    def render_resource(self, resource: ResourceDescriptor) -> str:
        lines = [
            "",
            "Resource",
            f"Name: {resource.name}",
            f"Kind: {resource.kind}",
        ]
        if resource.provider:
            lines.append(f"Provider: {resource.provider}")
        if resource.location:
            lines.append(f"Location: {resource.location}")
        if resource.identifier:
            lines.append(f"Identifier: {resource.identifier}")
        if resource.capabilities.states:
            lines.extend(["", "Capabilities"])
            for name, state in sorted(resource.capabilities.states.items()):
                marker = {
                    CapabilityState.SUPPORTED: "yes",
                    CapabilityState.UNSUPPORTED: "no",
                    CapabilityState.UNKNOWN: "unknown",
                }[state]
                lines.append(f"{marker}: {name}")
        return "\n".join(lines)

    def render_system(self, message: str) -> str:
        return "\n".join(["", "System", message])

    def render_prompt(self) -> str:
        return "\nYou\n> "

    def render_exit(self, reason: str) -> str:
        return f"Session ended: {reason}"

    def print(self, text: str, *, end: str = "\n") -> None:
        print(text, end=end, file=self.stream)

    def clear(self) -> None:
        if self.stream.isatty():
            self.print("\033[2J\033[H", end="")

    def _resource_subtitle(self, resource: ResourceDescriptor) -> str:
        parts = [
            part for part in [resource.provider, resource.location, resource.identifier] if part
        ]
        return " · ".join(parts) if parts else resource.kind

    def _line(self, *, width: int | None = None) -> str:
        resolved = width or self.style.width or min(shutil.get_terminal_size((80, 20)).columns, 80)
        return "-" * max(20, resolved)

    def _color(self, text: str, color: str) -> str:
        if not self._should_color():
            return text
        code = ANSI_COLORS.get(color)
        return f"\033[{code}m{text}{ANSI_RESET}" if code else text

    def _should_color(self) -> bool:
        if os.environ.get("NO_COLOR") is not None:
            return False
        if self.style.color == "always":
            return True
        if self.style.color == "never":
            return False
        return self.stream.isatty()


class PlainTextRenderer(TerminalRenderer):
    def __init__(self, *, app_name: str = "Noema", stream: TextIO | None = None) -> None:
        super().__init__(app_name=app_name, style=RenderStyle(color="never"), stream=stream)
