"""Cross-project compatibility check of probe.execution-receipt.v1.

The consumer runs in this NOEMA environment. The real PROBE producer runs in
PROBE's own locked environment, selected by PROBE_PYTHON or found in
PROBE_ROOT/.venv. It is skipped unless PROBE_ROOT is set, so NOEMA keeps no
package dependency on PROBE. The Ollama observation is stubbed: no model, GPU
or running Ollama is needed. This test is manual and is not run by CI.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

import noema
import noema.web.latest_receipt
from noema.web.latest_receipt import read_latest_receipt
from noema.web.receipt import render_latest_receipt

PROBE_ROOT = os.environ.get("PROBE_ROOT")
PROBE_PYTHON = os.environ.get("PROBE_PYTHON")
TIMEOUT_S = 120

pytestmark = pytest.mark.skipif(not PROBE_ROOT, reason="PROBE_ROOT is not set")

PRODUCER = """
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import probe_llm_chat
from probe_llm_chat import receipt as receipt_module
from probe_llm_chat.ollama import RunResult

expected_root = Path(os.environ["EXPECTED_PROBE_ROOT"]).resolve()
provenance = {
    "package": str(Path(probe_llm_chat.__file__).resolve()),
    "receipt": str(Path(receipt_module.__file__).resolve()),
}
for value in provenance.values():
    if not Path(value).is_relative_to(expected_root):
        raise SystemExit(f"unexpected module provenance: {value} not under {expected_root}")

stamp = datetime(2026, 12, 23, 12, 0, 0, tzinfo=UTC)
result = RunResult(
    response="",
    model="synthetic:contract",
    total_duration_ns=1_000_000_000,
    eval_count=42,
    eval_duration_ns=500_000_000,
    provider_observation={"done": True, "model": "synthetic:contract"},
    reported_model="synthetic:contract",
)
observed = {
    "source": "/api/ps",
    "status": "observed",
    "request_link": "not_established",
    "model": "synthetic:contract",
    "digest": "a" * 64,
    "size_bytes": 123456,
    "vram_bytes": 0,
    "checked_at": stamp.isoformat(),
}
with patch("probe_llm_chat.receipt.observe_after", return_value=observed):
    receipt_module.write_receipt(
        receipt_module.latest_receipt_path(),
        requested_model="synthetic:contract",
        result=result,
        started_at=stamp,
        ended_at=stamp,
        elapsed_s=1.0,
        replace_latest=True,
    )
print(json.dumps(provenance))
"""


def _probe_python(probe_root: Path) -> Path:
    if PROBE_PYTHON:
        interpreter = Path(PROBE_PYTHON).expanduser().resolve()
        if not interpreter.is_file():
            pytest.fail(f"PROBE_PYTHON does not exist: {interpreter}")
        return interpreter
    for candidate in (
        probe_root / ".venv" / "Scripts" / "python.exe",
        probe_root / ".venv" / "bin" / "python",
    ):
        if candidate.is_file():
            return candidate
    pytest.skip("PROBE virtual environment not found; run uv sync in PROBE or set PROBE_PYTHON")


def _run(
    interpreter: Path, code: str, *, env: dict[str, str], cwd: Path
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(interpreter), "-c", code],
        cwd=cwd,
        env=env,
        text=True,
        capture_output=True,
        check=False,
        timeout=TIMEOUT_S,
    )


def test_probe_producer_is_readable_by_noema(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert PROBE_ROOT is not None
    probe_root = Path(PROBE_ROOT).resolve()
    assert (probe_root / "src" / "probe_llm_chat" / "receipt.py").is_file()
    interpreter = _probe_python(probe_root)

    noema_root = Path(__file__).resolve().parents[1]
    assert probe_root != noema_root
    assert Path(noema.__file__).resolve().is_relative_to(noema_root)
    assert Path(noema.web.latest_receipt.__file__).resolve().is_relative_to(noema_root)

    home = tmp_path / "home"
    home.mkdir()
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env.update({"USERPROFILE": str(home), "HOME": str(home)})
    env["EXPECTED_PROBE_ROOT"] = str(probe_root)

    check = _run(interpreter, "from pathlib import Path; print(Path.home())", env=env, cwd=tmp_path)
    assert check.returncode == 0, check.stderr
    assert Path(check.stdout.strip()) == home

    produced = _run(interpreter, PRODUCER, env=env, cwd=tmp_path)
    assert produced.returncode == 0, produced.stderr
    provenance = json.loads(produced.stdout)
    for module, value in provenance.items():
        assert Path(value).is_relative_to(probe_root), f"{module}: {value}"

    receipt = home / ".noema-receipts" / "latest.json"
    assert receipt.is_file()

    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    assert Path.home() == home

    report = json.loads(read_latest_receipt())
    request = report["request"]
    assert report["schema"] == "probe.execution-receipt.v1"
    assert request["source"] == "/api/generate"
    assert request["status"] == "complete"
    assert request["requested_model"] == "synthetic:contract"
    assert request["reported_model"] == "synthetic:contract"
    assert request["generation_tps"] == pytest.approx(84.0)
    assert report["observed_after"]["status"] == "observed"
    assert report["observed_after"]["model"] == "synthetic:contract"
    assert report["placement_during_request"] == "unknown"
    assert report["cause"] == "unknown"
    assert "synthetic:contract" in render_latest_receipt(css="")
