from __future__ import annotations

from noema.models import ExecutionMetrics


def format_duration(value: float | None) -> str:
    if value is None:
        return "unavailable"
    if value < 1:
        return f"{value * 1000:.0f}ms"
    if value < 60:
        return f"{value:.1f}s"
    minutes, seconds = divmod(value, 60)
    return f"{int(minutes)}m{seconds:04.1f}s"


def format_compact_metrics(metrics: ExecutionMetrics) -> str:
    parts = []
    if metrics.wall_duration_s is not None:
        parts.append(format_duration(metrics.wall_duration_s))
    if metrics.output_tokens is not None:
        parts.append(f"{metrics.output_tokens} tok")
    if metrics.tokens_per_second is not None:
        parts.append(f"{metrics.tokens_per_second:.0f} tok/s")
    if metrics.cost is not None:
        currency = metrics.currency or "USD"
        parts.append(f"{metrics.cost:.4f} {currency}")
    return " · ".join(parts) if parts else "Metrics unavailable"


def format_detailed_metrics(metrics: ExecutionMetrics) -> str:
    lines = [
        f"Wall duration: {format_duration(metrics.wall_duration_s)}",
        f"Provider duration: {format_duration(metrics.provider_duration_s)}",
        f"Input tokens: {_format_optional_int(metrics.input_tokens)}",
        f"Output tokens: {_format_optional_int(metrics.output_tokens)}",
        f"Speed: {_format_speed(metrics.tokens_per_second)}",
        f"Retries: {metrics.retries}",
        f"Cost: {_format_cost(metrics)}",
    ]
    if metrics.cache_hit is not None:
        lines.append(f"Cache hit: {'yes' if metrics.cache_hit else 'no'}")
    return "\n".join(lines)


def _format_optional_int(value: int | None) -> str:
    return str(value) if value is not None else "unavailable"


def _format_speed(value: float | None) -> str:
    return f"{value:.0f} tok/s" if value is not None else "unavailable"


def _format_cost(metrics: ExecutionMetrics) -> str:
    if metrics.cost is None:
        return "unavailable"
    return f"{metrics.cost:.4f} {metrics.currency or 'USD'}"
