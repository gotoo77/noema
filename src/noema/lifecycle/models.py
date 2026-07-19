from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, cast
from uuid import uuid4

from noema.models import JsonObject, JsonValue, ResourceCapabilities


class ModelState(StrEnum):
    INSTALLED = "installed"
    AVAILABLE = "available"
    INSTALLING = "installing"
    REMOVING = "removing"
    UNKNOWN = "unknown"


class ModelOperationStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ProviderStatusState(StrEnum):
    RUNNING = "running"
    STOPPED = "stopped"
    DEGRADED = "degraded"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class ProviderDescriptor:
    id: str
    name: str
    kind: str
    location: str | None = None
    available: bool = True
    status_message: str | None = None
    capabilities: ResourceCapabilities = field(default_factory=ResourceCapabilities)
    metadata: JsonObject = field(default_factory=dict)

    def to_dict(self) -> JsonObject:
        return _json_dataclass(self)


@dataclass(frozen=True, slots=True)
class ModelDescriptor:
    id: str
    name: str
    provider_id: str
    state: ModelState = ModelState.UNKNOWN
    family: str | None = None
    parameter_size: str | None = None
    quantization: str | None = None
    context_window: int | None = None
    size_bytes: int | None = None
    digest: str | None = None
    modified_at: str | None = None
    capabilities: ResourceCapabilities = field(default_factory=ResourceCapabilities)
    metadata: JsonObject = field(default_factory=dict)

    def to_dict(self) -> JsonObject:
        return _json_dataclass(self)


@dataclass(frozen=True, slots=True)
class ModelProgress:
    message: str
    completed_bytes: int | None = None
    total_bytes: int | None = None

    @property
    def percent(self) -> float | None:
        if not self.completed_bytes or not self.total_bytes:
            return None
        return min(100.0, (self.completed_bytes / self.total_bytes) * 100)

    def to_dict(self) -> JsonObject:
        return _json_dataclass(self)


@dataclass(frozen=True, slots=True)
class ModelError:
    code: str
    user_message: str
    technical_detail: str | None = None
    retryable: bool = False
    cause: str | None = None
    metadata: JsonObject = field(default_factory=dict)

    def to_dict(self) -> JsonObject:
        return _json_dataclass(self)


@dataclass(frozen=True, slots=True)
class ProviderStatus:
    provider_id: str
    state: ProviderStatusState
    message: str | None = None
    model_count: int | None = None
    storage_bytes: int | None = None
    checked_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    error: ModelError | None = None
    metadata: JsonObject = field(default_factory=dict)

    def to_dict(self) -> JsonObject:
        return _json_dataclass(self)


@dataclass(frozen=True, slots=True)
class ModelOperation:
    provider_id: str
    model_id: str
    action: str
    status: ModelOperationStatus
    id: str = field(default_factory=lambda: uuid4().hex)
    progress: ModelProgress | None = None
    error: ModelError | None = None
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    ended_at: datetime | None = None
    metadata: JsonObject = field(default_factory=dict)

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
