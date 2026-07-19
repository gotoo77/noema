from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, cast
from uuid import uuid4

JsonValue = None | bool | int | float | str | list["JsonValue"] | dict[str, "JsonValue"]
JsonObject = dict[str, JsonValue]


class CapabilityState(StrEnum):
    SUPPORTED = "supported"
    UNSUPPORTED = "unsupported"
    UNKNOWN = "unknown"


class ExecutionStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ResponseStatus(StrEnum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True, slots=True)
class ResourceCapabilities:
    states: dict[str, CapabilityState] = field(default_factory=dict)

    def state(self, name: str) -> CapabilityState:
        return self.states.get(name, CapabilityState.UNKNOWN)

    def supports(self, name: str) -> bool:
        return self.state(name) is CapabilityState.SUPPORTED

    @classmethod
    def from_names(
        cls,
        *,
        supported: list[str] | tuple[str, ...] = (),
        unsupported: list[str] | tuple[str, ...] = (),
        unknown: list[str] | tuple[str, ...] = (),
    ) -> ResourceCapabilities:
        states: dict[str, CapabilityState] = {}
        states.update(dict.fromkeys(supported, CapabilityState.SUPPORTED))
        states.update(dict.fromkeys(unsupported, CapabilityState.UNSUPPORTED))
        states.update(dict.fromkeys(unknown, CapabilityState.UNKNOWN))
        return cls(states)

    def to_dict(self) -> JsonObject:
        return {name: state.value for name, state in sorted(self.states.items())}


@dataclass(frozen=True, slots=True)
class ResourceDescriptor:
    name: str
    kind: str
    identifier: str | None = None
    provider: str | None = None
    location: str | None = None
    capabilities: ResourceCapabilities = field(default_factory=ResourceCapabilities)
    metadata: JsonObject = field(default_factory=dict)

    def to_dict(self) -> JsonObject:
        return {
            "name": self.name,
            "kind": self.kind,
            "identifier": self.identifier,
            "provider": self.provider,
            "location": self.location,
            "capabilities": self.capabilities.to_dict(),
            "metadata": self.metadata,
        }


@dataclass(frozen=True, slots=True)
class ResourceRequest:
    content: str
    id: str = field(default_factory=lambda: uuid4().hex)
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    metadata: JsonObject = field(default_factory=dict)

    def to_dict(self) -> JsonObject:
        return _json_dataclass(self)


@dataclass(frozen=True, slots=True)
class ResourceError:
    code: str
    user_message: str
    technical_detail: str | None = None
    retryable: bool = False
    cause: str | None = None
    metadata: JsonObject = field(default_factory=dict)

    def to_dict(self) -> JsonObject:
        return _json_dataclass(self)


@dataclass(frozen=True, slots=True)
class ResourceResponse:
    content: str
    content_type: str = "text/plain"
    status: ResponseStatus = ResponseStatus.SUCCEEDED
    fragments: tuple[str, ...] = ()
    error: ResourceError | None = None
    metadata: JsonObject = field(default_factory=dict)

    def to_dict(self) -> JsonObject:
        return _json_dataclass(self)


@dataclass(frozen=True, slots=True)
class ExecutionMetrics:
    wall_duration_s: float | None = None
    provider_duration_s: float | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    tokens_per_second: float | None = None
    cost: float | None = None
    currency: str | None = None
    retries: int = 0
    cache_hit: bool | None = None
    metadata: JsonObject = field(default_factory=dict)

    def to_dict(self) -> JsonObject:
        return _json_dataclass(self)


@dataclass(frozen=True, slots=True)
class ResourceExecution:
    resource: ResourceDescriptor
    request: ResourceRequest
    response: ResourceResponse | None = None
    metrics: ExecutionMetrics = field(default_factory=ExecutionMetrics)
    status: ExecutionStatus = ExecutionStatus.PENDING
    error: ResourceError | None = None
    id: str = field(default_factory=lambda: uuid4().hex)
    started_at: datetime | None = None
    ended_at: datetime | None = None

    def to_dict(self) -> JsonObject:
        return _json_dataclass(self)


@dataclass(frozen=True, slots=True)
class SessionTurn:
    request: ResourceRequest
    execution: ResourceExecution

    def to_dict(self) -> JsonObject:
        return _json_dataclass(self)


def _json_dataclass(value: object) -> JsonObject:
    return cast(JsonObject, _json_value(asdict(value)))  # type: ignore[call-overload]


def _json_value(value: Any) -> JsonValue:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, StrEnum):
        return value.value
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_json_value(item) for item in value]
    return cast(JsonValue, value)
