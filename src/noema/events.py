from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from noema.models import ExecutionMetrics, ResourceError


class ResourceEventKind(StrEnum):
    EXECUTION_STARTED = "execution_started"
    OUTPUT_DELTA = "output_delta"
    METRICS_UPDATED = "metrics_updated"
    EXECUTION_COMPLETED = "execution_completed"
    EXECUTION_FAILED = "execution_failed"


@dataclass(frozen=True, slots=True)
class ResourceEvent:
    kind: ResourceEventKind
    text: str | None = None
    metrics: ExecutionMetrics | None = None
    error: ResourceError | None = None


ExecutionStarted = ResourceEvent(ResourceEventKind.EXECUTION_STARTED)
