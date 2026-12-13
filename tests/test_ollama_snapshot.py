import json
from pathlib import Path
from unittest.mock import patch

import pytest

from noema.providers.ollama_snapshot import _get, collect_current, historical_diagnosis, main

HISTORY = {
    "version": "0.40.22",
    "model": "mistral:latest",
    "placement": "100% CPU",
    "server_started_at": "2026-12-13T21:17:28.033+01:00",
    "request_ended_at": "2026-12-13T21:46:44+01:00",
    "cpu_observed_at": "2026-12-13T21:48:09+01:00",
}
LOG = (
    'time=2026-12-13T21:17:28.033+01:00 level=INFO source=routes.go:2517 msg="server config"\n'
    "time=2026-12-13T21:17:34.261+01:00 level=INFO source=runner.go:405 "
    'msg="dropping integrated GPU; to enable, set OLLAMA_IGPU_ENABLE=1" '
    'id=0 library=Vulkan description="AMD Radeon 780M Graphics"'
)
MODULE = "noema.providers.ollama_snapshot"


def test_empty_is_not_unavailable():
    with patch(f"{MODULE}._get", side_effect=[{"version": "0.40.22"}, {"models": []}]) as get:
        current = collect_current()
    assert current["version"]["value"] == "0.40.22"
    assert current["loaded_models"]["value"] == []
    assert current["loaded_models"]["status"] == "observed"
    assert [call.args[0] for call in get.call_args_list] == ["/api/version", "/api/ps"]


@pytest.mark.parametrize("bad", [{}, {"models": None}, {"models": [1]}, OSError("offline")])
def test_unavailable_is_not_empty(bad):
    with patch(f"{MODULE}._get", side_effect=[{"version": "0.40.22"}, bad]):
        current = collect_current()
    assert current["loaded_models"]["value"] is None
    assert current["loaded_models"]["status"] == "unavailable"


def test_loaded_model_whitelisted():
    model = {
        "name": "mistral",
        "size": 500,
        "size_vram": 0,
        "context_length": True,
        "secret": "x",
    }
    with patch(f"{MODULE}._get", side_effect=[{}, {"models": [model]}]):
        current = collect_current()
    assert current["version"]["status"] == "unavailable"
    assert current["loaded_models"]["value"] == [
        {"name": "mistral", "size_bytes": 500, "vram_bytes": 0, "context_length": None}
    ]


@pytest.mark.parametrize("excerpt, code", [(LOG, "igpu_excluded"), ("", "unknown_cause")])
def test_historical(excerpt, code):
    result = historical_diagnosis(HISTORY, excerpt)
    assert result["diagnosis"]["code"] == code
    assert result["observation"]["source"] == "manual"
    assert result["observation"]["model"] == "mistral:latest"
    json.dumps(result)


def test_reject_other_placement():
    with pytest.raises(ValueError):
        historical_diagnosis({**HISTORY, "placement": "GPU"}, LOG)


def test_no_history(capsys):
    with patch(f"{MODULE}.collect_current", return_value={}):
        assert main([]) == 0
    assert json.loads(capsys.readouterr().out)["historical"] is None


def test_live_version_never_replaces_historical_version(tmp_path: Path, capsys):
    history = tmp_path / "history.json"
    history.write_text(json.dumps({**HISTORY, "version": "0.40.23"}), encoding="utf-8")
    log = tmp_path / "server.log"
    log.write_text(LOG, encoding="utf-8")
    with patch(f"{MODULE}._get", side_effect=[{"version": "0.40.22"}, {"models": []}]):
        assert main(["--history", str(history), "--log", str(log)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["current"]["loaded_models"]["value"] == []
    assert report["historical"]["diagnosis"]["code"] == "unknown_cause"


def test_missing_log_preserves_history(tmp_path: Path, capsys):
    history = tmp_path / "history.json"
    history.write_text(json.dumps(HISTORY), encoding="utf-8")
    with patch(f"{MODULE}.collect_current", return_value={}):
        assert main(["--history", str(history), "--log", str(tmp_path / "missing")]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["historical"]["log_status"] == "unavailable"
    assert report["historical"]["diagnosis"]["code"] == "unknown_cause"


@pytest.mark.parametrize(
    "status,payload,valid",
    [
        (200, b'{"version":"0.40.22"}', True),
        (503, b"{}", False),
        (200, b"[]", False),
        (200, b"not json", False),
        (200, b"x" * (1024 * 1024 + 1), False),
    ],
    ids=["valid", "http-error", "non-object", "invalid-json", "oversized"],
)
def test_http_get_contract(status, payload, valid):
    with patch(f"{MODULE}.HTTPConnection") as connect:
        connection = connect.return_value
        response = connection.getresponse.return_value
        response.status = status
        response.read.return_value = payload
        if valid:
            assert _get("/api/version", 11434) == {"version": "0.40.22"}
        else:
            with pytest.raises(ValueError):
                _get("/api/version", 11434)
        connect.assert_called_once_with("127.0.0.1", 11434, timeout=3)
        connection.request.assert_called_once_with("GET", "/api/version")
        connection.close.assert_called_once()


@pytest.mark.parametrize("history", [None, {}, {**HISTORY, "model": ""}])
def test_invalid_history(history):
    with pytest.raises(ValueError):
        historical_diagnosis(history, LOG)


def test_log_requires_history():
    with pytest.raises(SystemExit) as exc:
        main(["--log", "server.log"])
    assert exc.value.code == 2


def test_invalid_history_file(tmp_path: Path):
    path = tmp_path / "history.json"
    path.write_text("invalid JSON", encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        main(["--history", str(path)])
    assert exc.value.code == 2


def test_oversized_log(tmp_path: Path, capsys):
    history = tmp_path / "history.json"
    history.write_text(json.dumps(HISTORY), encoding="utf-8")
    log = tmp_path / "server.log"
    log.write_bytes(b"x" * (1024 * 1024 + 1))
    with patch(f"{MODULE}.collect_current", return_value={}):
        assert main(["--history", str(history), "--log", str(log)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["historical"]["log_status"] == "unavailable"
    assert report["historical"]["diagnosis"]["code"] == "unknown_cause"
