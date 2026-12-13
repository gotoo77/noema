"""Read the single explicitly shared local receipt, with a bounded projection."""

from __future__ import annotations

import json
from pathlib import Path

_LIMIT = 64 * 1024
_REQUEST = (
    "source",
    "status",
    "requested_model",
    "reported_model",
    "started_at",
    "ended_at",
    "client_duration_s",
    "eval_count",
    "eval_duration_ns",
    "total_duration_ns",
    "generation_tps",
)
_AFTER = ("source", "status", "checked_at", "model", "digest", "size_bytes", "vram_bytes")


def latest_receipt_path() -> Path:
    return Path.home() / ".noema-receipts" / "latest.json"


def _fields(value: object, keys: tuple[str, ...]) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValueError("invalid receipt section")
    return {
        key: value[key]
        for key in keys
        if key in value and (value[key] is None or type(value[key]) in (str, int, float))
    }


def read_latest_receipt() -> str:
    path = latest_receipt_path()
    if path.parent.is_symlink() or path.is_symlink():
        raise ValueError("invalid receipt path")
    if not path.is_file():
        raise FileNotFoundError("no shared receipt")
    with path.open("rb") as stream:
        data = stream.read(_LIMIT + 1)
    if len(data) > _LIMIT:
        raise ValueError("receipt too large")
    raw = json.loads(data)
    if not isinstance(raw, dict) or raw.get("schema") != "probe.execution-receipt.v1":
        raise ValueError("invalid receipt schema")
    after = raw.get("observed_after")
    report = {
        "schema": "probe.execution-receipt.v1",
        "request": _fields(raw.get("request"), _REQUEST),
        "observed_after": _fields(after, _AFTER) if after is not None else None,
        "placement_during_request": "unknown",
        "cause": "unknown",
    }
    return json.dumps(report, ensure_ascii=True, allow_nan=False)
