from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from noema.lifecycle.models import ModelError, ModelOperation, ModelProgress


class ModelEventKind(StrEnum):
    OPERATION_STARTED = "operation_started"
    PROGRESS_UPDATED = "progress_updated"
    OPERATION_COMPLETED = "operation_completed"
    OPERATION_FAILED = "operation_failed"


@dataclass(frozen=True, slots=True)
class ModelEvent:
    kind: ModelEventKind
    operation: ModelOperation | None = None
    progress: ModelProgress | None = None
    error: ModelError | None = None
