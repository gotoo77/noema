"""M0-X04: one-shot local observations, with optional historical evidence."""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from datetime import UTC, datetime
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from typing import Any, cast

from noema.lifecycle.diagnostics import CurrentSnapshot, Diagnosis, HistoricalReport
from noema.providers.ollama_diagnostics import diagnose_igpu_exclusion

_LIMIT = 1024 * 1024


def _get(path: str, port: int) -> dict[str, Any]:
    connection = HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError("unexpected HTTP status")
        data = response.read(_LIMIT + 1)
        if len(data) > _LIMIT:
            raise ValueError("response too large")
        result = json.loads(data)
        if not isinstance(result, dict):
            raise ValueError("expected JSON object")
        return result
    finally:
        connection.close()


def _optional_size(value: object) -> int | None:
    return value if type(value) is int and value >= 0 else None


def collect_current(*, port: int = 11434) -> CurrentSnapshot:
    """Independent timestamped observations; unavailable is not empty."""
    current: dict[str, object] = {}
    for key, path in (("version", "/api/version"), ("loaded_models", "/api/ps")):
        value: object = None
        try:
            body = _get(path, port)
            if key == "version":
                version = body.get("version")
                if not isinstance(version, str) or not version.strip():
                    raise ValueError("invalid version")
                value = version
            else:
                models = body.get("models")
                if not isinstance(models, list):
                    raise ValueError("invalid models")
                loaded = []
                for model in models:
                    if not isinstance(model, dict) or not isinstance(model.get("name"), str):
                        raise ValueError("invalid model")
                    loaded.append(
                        {
                            "name": model["name"],
                            "size_bytes": _optional_size(model.get("size")),
                            "vram_bytes": _optional_size(model.get("size_vram")),
                            "context_length": _optional_size(model.get("context_length")),
                        }
                    )
                value = loaded
        except (OSError, HTTPException, ValueError):
            pass
        current[key] = {
            "observed_at": datetime.now(UTC).isoformat(),
            "source": path,
            "value": value,
            "status": "observed" if value is not None else "unavailable",
        }
    return cast(CurrentSnapshot, current)


def _read(path: Path) -> str:
    with path.open("rb") as stream:
        data = stream.read(_LIMIT + 1)
    if len(data) > _LIMIT:
        raise ValueError("file too large")
    return data.decode("utf-8-sig")


def _optional_metric(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not 0 <= value < float("inf"):
        return None
    try:
        return float(value)
    except OverflowError:
        return None


def historical_diagnosis(history: object, log_excerpt: str) -> HistoricalReport:
    """Explicitly attested historical CPU observation, never inferred from live state."""
    if not isinstance(history, dict) or history.get("placement") != "100% CPU":
        raise ValueError("historical CPU-only observation required")
    fields = ("version", "model", "server_started_at", "request_ended_at", "cpu_observed_at")
    values: dict[str, str] = {}
    for field in fields:
        value = history.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"missing historical field: {field}")
        values[field] = value
    result = diagnose_igpu_exclusion(
        version=values["version"],
        log_excerpt=log_excerpt,
        server_started_at=datetime.fromisoformat(values["server_started_at"]),
        request_ended_at=datetime.fromisoformat(values["request_ended_at"]),
        cpu_observed_at=datetime.fromisoformat(values["cpu_observed_at"]),
    )
    diagnostic = asdict(result)
    if result.observed_at is not None:
        diagnostic["observed_at"] = result.observed_at.isoformat()
    report: HistoricalReport = {
        "observation": {**values, "placement": "100% CPU", "source": "manual"},
        "diagnosis": cast(Diagnosis, diagnostic),
    }
    tps = _optional_metric(history.get("generation_tps"))
    duration = _optional_metric(history.get("http_duration_s"))
    if tps is not None:
        report["generation_tps"] = tps
    if duration is not None:
        report["http_duration_s"] = duration
    return report


def load_history(history: Path | None, log: Path | None) -> HistoricalReport | None:
    """Read only explicitly selected local files, once per invocation."""
    if history is None:
        if log is not None:
            raise ValueError("--log requires --history")
        return None
    excerpt = ""
    log_status = "not_provided"
    if log is not None:
        try:
            excerpt = _read(log)
            log_status = "provided"
        except (OSError, ValueError):
            log_status = "unavailable"
    historical = historical_diagnosis(json.loads(_read(history)), excerpt)
    historical["log_status"] = log_status
    return historical


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", type=Path, help="Explicit historical observation JSON")
    parser.add_argument("--log", type=Path, help="Selected UTF-8 Ollama startup excerpt")
    args = parser.parse_args(argv)
    try:
        historical = load_history(args.history, args.log)
    except (OSError, ValueError) as exc:
        parser.error(f"invalid history: {exc}")
    print(json.dumps({"current": collect_current(), "historical": historical}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
