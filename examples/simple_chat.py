from __future__ import annotations

from datetime import UTC, datetime
from time import perf_counter

from noema import (
    ExecutionMetrics,
    ExecutionStatus,
    ResourceAdapter,
    ResourceCapabilities,
    ResourceDescriptor,
    ResourceError,
    ResourceExecution,
    ResourceRequest,
    ResourceResponse,
    ResourceSession,
    TerminalRenderer,
)


class FakeAdapter(ResourceAdapter):
    def descriptor(self) -> ResourceDescriptor:
        return ResourceDescriptor(
            name="Echo resource",
            kind="deterministic",
            identifier="fake-echo",
            provider="examples",
            location="local",
            capabilities=ResourceCapabilities.from_names(
                supported=("chat", "usage_metrics"),
                unsupported=("vision",),
                unknown=("tools",),
            ),
        )

    def execute(self, request: ResourceRequest, *, on_event=None) -> ResourceExecution:  # type: ignore[no-untyped-def]
        started = datetime.now(UTC)
        start = perf_counter()
        if request.content.lower() == "error":
            error = ResourceError(
                code="simulated_error",
                user_message="The fake resource produced a simulated error.",
                retryable=False,
            )
            return ResourceExecution(
                resource=self.descriptor(),
                request=request,
                status=ExecutionStatus.FAILED,
                error=error,
                metrics=ExecutionMetrics(wall_duration_s=perf_counter() - start),
                started_at=started,
                ended_at=datetime.now(UTC),
            )
        output = f"Echo: {request.content}"
        tokens = len(output.split())
        return ResourceExecution(
            resource=self.descriptor(),
            request=request,
            status=ExecutionStatus.SUCCEEDED,
            response=ResourceResponse(content=output),
            metrics=ExecutionMetrics(
                wall_duration_s=perf_counter() - start,
                output_tokens=tokens,
                tokens_per_second=float(tokens),
            ),
            started_at=started,
            ended_at=datetime.now(UTC),
        )


def main() -> None:
    session = ResourceSession(
        adapter=FakeAdapter(),
        renderer=TerminalRenderer(app_name="Noema example"),
        timeout_seconds=0,
    )
    session.run()


if __name__ == "__main__":
    main()
