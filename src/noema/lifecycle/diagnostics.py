"""Internal experimental diagnostic contract for the resource manager."""

from __future__ import annotations

from typing import Generic, NotRequired, Protocol, TypedDict, TypeVar, runtime_checkable

T = TypeVar("T")


class Observation(TypedDict, Generic[T]):
    observed_at: str
    source: str
    value: T | None
    status: str


class LoadedModel(TypedDict):
    name: str
    size_bytes: int | None
    vram_bytes: int | None
    context_length: int | None


class CurrentSnapshot(TypedDict):
    version: Observation[str]
    loaded_models: Observation[list[LoadedModel]]


class Diagnosis(TypedDict):
    code: str
    certainty: str
    action: str
    device: str | None
    observed_at: str | None
    evidence: str | None
    request_link: str
    cause: str


class HistoricalReport(TypedDict):
    observation: dict[str, str]
    diagnosis: Diagnosis
    log_status: NotRequired[str]
    generation_tps: NotRequired[float]
    http_duration_s: NotRequired[float]


class DiagnosticSnapshot(TypedDict):
    current: CurrentSnapshot
    historical: HistoricalReport | None


@runtime_checkable
class DiagnosticReporter(Protocol):
    def diagnostic_snapshot(self) -> DiagnosticSnapshot | None: ...
