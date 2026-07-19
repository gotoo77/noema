from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

CommandHandler = Callable[[], None]


@dataclass(frozen=True, slots=True)
class SlashCommand:
    name: str
    description: str
    handler: CommandHandler
    aliases: tuple[str, ...] = ()


class CommandRegistry:
    def __init__(self) -> None:
        self._commands: dict[str, SlashCommand] = {}
        self._aliases: dict[str, str] = {}

    def register(self, command: SlashCommand) -> None:
        self._commands[command.name] = command
        for alias in command.aliases:
            self._aliases[alias] = command.name

    def resolve(self, value: str) -> SlashCommand | None:
        name = value.strip().split(maxsplit=1)[0]
        canonical = self._aliases.get(name, name)
        return self._commands.get(canonical)

    def descriptions(self) -> dict[str, str]:
        return {name: command.description for name, command in self._commands.items()}

    def names(self) -> list[str]:
        return list(self._commands)
