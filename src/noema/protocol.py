from __future__ import annotations

from collections.abc import Callable
from typing import Protocol

from noema.events import ResourceEvent
from noema.models import ResourceDescriptor, ResourceExecution, ResourceRequest

ResourceEventCallback = Callable[[ResourceEvent], None]


class ResourceAdapter(Protocol):
    def descriptor(self) -> ResourceDescriptor:
        raise NotImplementedError

    def execute(
        self,
        request: ResourceRequest,
        *,
        on_event: ResourceEventCallback | None = None,
    ) -> ResourceExecution:
        raise NotImplementedError
