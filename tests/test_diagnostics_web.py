import io
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from noema.lifecycle.manager import ModelManager
from noema.providers import OllamaModelProvider
from noema.providers.ollama_snapshot import historical_diagnosis
from noema.web.app import ModelManagerWebApp, _handler_for, main

GET = "noema.providers.ollama_snapshot._get"
HISTORY = {
    "version": "0.40.22",
    "model": "mistral:latest",
    "placement": "100% CPU",
    "server_started_at": "2026-12-13T21:17:28.033+01:00",
    "request_ended_at": "2026-12-13T21:46:44+01:00",
    "cpu_observed_at": "2026-12-13T21:48:09+01:00",
    "generation_tps": 5.82,
    "http_duration_s": 38.71,
}
LOG = (
    'time=2026-12-13T21:17:28.033+01:00 level=INFO source=routes.go:2517 msg="server config"\n'
    "time=2026-12-13T21:17:34.261+01:00 level=INFO source=runner.go:405 "
    'msg="dropping integrated GPU; to enable, set OLLAMA_IGPU_ENABLE=1" '
    'id=0 library=Vulkan description="AMD Radeon 780M Graphics"'
)


def app_for(provider: OllamaModelProvider | None = None) -> ModelManagerWebApp:
    return ModelManagerWebApp(ModelManager([provider or OllamaModelProvider()]))


def test_manual_refresh_and_empty_state():
    app = app_for()
    with patch(GET, side_effect=[{"version": "0.40.22"}, {"models": []}] * 2) as get:
        page = app.diagnostics()
        assert "Aucun modèle chargé" in page
        assert "Disponible" in page
        assert "Cause" not in page
        assert "Exécution passée" not in page
        assert "<details><summary>Détails techniques</summary>" in page
        assert "http-equiv='refresh'" not in page
        assert "href='/diagnostics'>Actualiser" in page
        assert "href='/receipt'>Ouvrir un reçu" in page
        assert "href='/'>Modèles" in page
        app.diagnostics()
    assert [call.args[0] for call in get.call_args_list] == ["/api/version", "/api/ps"] * 2


def test_unavailable_not_empty():
    with patch(GET, side_effect=OSError("offline")):
        page = app_for().diagnostics()
    assert "État indisponible" in page
    assert "Modèles chargés : état indisponible" in page
    assert "Aucun modèle chargé" not in page


def test_partial_version_failure_and_escaping():
    model = {"name": "<script>alert(1)</script>", "size_vram": 0}
    with patch(GET, side_effect=[{}, {"models": [model]}]):
        page = app_for().diagnostics()
    assert "Version indisponible" in page
    assert "Mémoire GPU déclarée : 0.0 Mio" in page
    assert "&lt;script&gt;" in page
    assert "<script>" not in page


def test_unknown_vram():
    with patch(GET, side_effect=[{"version": "0.40.22"}, {"models": [{"name": "m"}]}]):
        page = app_for().diagnostics()
    assert "Mémoire GPU déclarée : Inconnue" in page


@pytest.mark.parametrize(
    "host",
    [
        "http://localhost:11434",
        "http://192.0.2.1:11434",
        "https://127.0.0.1:11434",
        "http://127.0.0.1:bad",
        "http://127.0.0.1:0",
        "http://127.0.0.1:11434/path",
    ],
)
def test_unsupported_host_does_not_fall_back(host):
    with patch(GET) as get:
        page = app_for(OllamaModelProvider(host=host)).diagnostics()
    get.assert_not_called()
    assert "Diagnostic non disponible" in page


def test_custom_loopback_port():
    with patch(GET, side_effect=[{"version": "0.40.22"}, {"models": []}]) as get:
        app_for(OllamaModelProvider(host="http://127.0.0.1:12345")).diagnostics()
    assert [call.args[1] for call in get.call_args_list] == [12345, 12345]


@pytest.mark.parametrize("with_log", [True, False])
def test_history_is_separate_from_live_state(tmp_path: Path, with_log):
    history = tmp_path / "history.json"
    history.write_text(json.dumps(HISTORY), encoding="utf-8")
    log = tmp_path / "server.log"
    log.write_text(LOG, encoding="utf-8")
    provider = OllamaModelProvider(
        diagnostic_history=history,
        diagnostic_log=log if with_log else None,
    )
    with patch(GET, side_effect=[{"version": "0.40.23"}, {"models": []}]):
        page = app_for(provider).diagnostics()
    assert "Aucun modèle chargé" in page
    assert "Exécution passée" in page
    assert "mistral:latest" in page
    assert "Placement observé après : 100% CPU" in page
    assert "Cause inconnue" in page
    assert "Cause probable" not in page
    assert "OLLAMA_IGPU_ENABLE" not in page
    assert "Relevé manuel" in page
    assert "5,82 t/s · 38,71 s (HTTP)" in page
    if with_log:
        assert "Observation dans l'extrait importé" in page
        assert "Lien avec cette requête non établi" in page
        assert "AMD Radeon 780M Graphics" in page
        assert "startup_igpu_exclusion" in page
    else:
        assert "Observation dans l'extrait importé" not in page


def test_no_provider():
    assert "Aucun fournisseur configuré" in ModelManagerWebApp(ModelManager()).diagnostics()


def test_manager_without_diagnostic_facet():
    class InventoryOnly:
        def descriptor(self):
            return OllamaModelProvider().descriptor()

    manager = ModelManager([InventoryOnly()])
    assert manager.diagnostic_snapshot("ollama") is None


def test_index_does_not_collect_diagnostics():
    provider = OllamaModelProvider()
    with (
        patch.object(provider, "_json_request", return_value={"models": []}),
        patch(GET) as get,
    ):
        page = app_for(provider).index()
    get.assert_not_called()
    assert "href='/diagnostics'>Diagnostic" in page


def test_http_route_and_no_store():
    app = app_for()
    handler = object.__new__(_handler_for(app))
    handler.path = "/diagnostics"
    handler.wfile = io.BytesIO()
    with (
        patch.object(app, "diagnostics", return_value="<p>diagnostic</p>") as render,
        patch.object(handler, "send_response") as response,
        patch.object(handler, "send_header") as header,
        patch.object(handler, "end_headers"),
    ):
        handler.do_GET()
    render.assert_called_once_with()
    response.assert_called_once_with(200)
    header.assert_any_call("Cache-Control", "no-store")
    assert handler.wfile.getvalue() == b"<p>diagnostic</p>"


def test_main_starts_existing_server():
    with patch("noema.web.app.serve") as serve:
        assert main([]) == 0
    serve.assert_called_once()
    assert serve.call_args.kwargs == {"host": "127.0.0.1", "port": 8765}


def test_history_cannot_be_served_on_non_loopback():
    with pytest.raises(SystemExit) as exc:
        main(["--host", "0.0.0.0", "--diagnostic-history", "history.json"])
    assert exc.value.code == 2


def test_log_without_history_rejected():
    with pytest.raises(SystemExit) as exc:
        main(["--diagnostic-log", "server.log"])
    assert exc.value.code == 2


@pytest.mark.parametrize(
    "value",
    [True, -1, "5.82", float("nan"), float("inf"), 10**400],
    ids=["bool", "negative", "string", "nan", "infinity", "overflow"],
)
def test_invalid_historical_metrics_not_invented(value):
    report = historical_diagnosis(
        {**HISTORY, "generation_tps": value, "http_duration_s": value}, LOG
    )
    assert "generation_tps" not in report
    assert "http_duration_s" not in report


def test_legacy_reassigned_model_never_establishes_cause():
    report = historical_diagnosis({**HISTORY, "model": "another:latest"}, LOG)
    assert report["diagnosis"]["cause"] == "unknown"
    assert report["diagnosis"]["request_link"] == "not_established"
    assert "OLLAMA_IGPU_ENABLE" not in json.dumps(report)
