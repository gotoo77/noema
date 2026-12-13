"""Experimental Ollama 0.40.22 diagnostic; no collection or UI."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

_START = re.compile(r'^time=(\S+) level=INFO source=routes\.go:\d+ msg="server config"(?: |$)')
_EXCLUSION = re.compile(
    r'^time=(\S+) level=INFO source=runner\.go:\d+ '
    r'msg="dropping integrated GPU; to enable, set OLLAMA_IGPU_ENABLE=1" '
    r'[^\n]*\blibrary=Vulkan\b[^\n]*\bdescription="([^"\n]+)"(?: |$)'
)


@dataclass(frozen=True)
class IgpuDiagnosis:
    code: Literal["igpu_excluded", "unknown_cause"]
    certainty: Literal["probable", "unknown"]
    action: Literal["check_igpu_setting", "check_evidence"]
    device: str | None = None
    observed_at: datetime | None = None
    evidence: str | None = None


_UNKNOWN = IgpuDiagnosis("unknown_cause", "unknown", "check_evidence")


def _timestamp(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.utcoffset() is not None else None


def diagnose_igpu_exclusion(
    *,
    version: str,
    log_excerpt: str,
    server_started_at: datetime,
    request_ended_at: datetime,
    cpu_observed_at: datetime,
) -> IgpuDiagnosis:
    """Interpret a selected startup excerpt for a historical CPU placement.

    The caller must supply independently attributed startup and request times,
    and a CPU-only observation for that same model after the request. This is
    not a live state check. Chronology alone cannot prove instance identity.
    Only the tested log format is recognized; uncertainty is never promoted
    to a confirmed explanation of the request.
    """
    if version != "0.40.22":
        return _UNKNOWN
    times = (server_started_at, request_ended_at, cpu_observed_at)
    if any(value.utcoffset() is None for value in times):
        return _UNKNOWN
    if not server_started_at <= request_ended_at <= cpu_observed_at:
        return _UNKNOWN

    starts = []
    exclusions = []
    for line in log_excerpt.splitlines():
        if match := _START.match(line):
            starts.append(_timestamp(match[1]))
        if match := _EXCLUSION.match(line):
            exclusions.append((_timestamp(match[1]), match[2], line))
    if starts != [server_started_at] or len(exclusions) != 1:
        return _UNKNOWN
    observed_at, device, evidence = exclusions[0]
    if observed_at is None or not server_started_at <= observed_at <= request_ended_at:
        return _UNKNOWN
    return IgpuDiagnosis(
        "igpu_excluded", "probable", "check_igpu_setting", device, observed_at, evidence
    )
