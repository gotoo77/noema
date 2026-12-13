import io
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from noema.lifecycle.manager import ModelManager
from noema.web.app import ModelManagerWebApp, _handler_for
from noema.web.latest_receipt import latest_receipt_path, read_latest_receipt
from noema.web.receipt import render_latest_receipt, render_receipt

MODULE = "noema.web.latest_receipt"
RECEIPT = {
    "schema": "probe.execution-receipt.v1",
    "request": {
        "source": "/api/generate",
        "status": "complete",
        "requested_model": "demo",
        "reported_model": "demo",
        "started_at": "2026-12-13T21:42:17Z",
        "ended_at": "2026-12-13T21:43:17Z",
        "client_duration_s": 60,
        "eval_count": 513,
        "eval_duration_ns": 53985188000,
        "total_duration_ns": 60122670600,
        "prompt": "PRIVATE",
        "response": "PRIVATE",
    },
    "observed_after": {
        "source": "/api/ps",
        "status": "observed",
        "checked_at": "2026-12-13T21:43:18Z",
        "model": "demo",
        "vram_bytes": 0,
        "log": "PRIVATE",
    },
    "cause": "confirmed",
    "placement_during_request": "GPU",
}


def test_stable_path_uses_home(tmp_path: Path):
    with patch.object(Path, "home", return_value=tmp_path):
        assert latest_receipt_path() == tmp_path / ".noema-receipts" / "latest.json"


def test_latest_projects_only_metadata(tmp_path: Path):
    path = tmp_path / "latest.json"
    path.write_text(json.dumps(RECEIPT), encoding="utf-8")
    with patch(f"{MODULE}.latest_receipt_path", return_value=path):
        text = read_latest_receipt()
    assert "PRIVATE" not in text
    report = json.loads(text)
    assert report["request"]["eval_count"] == 513
    assert report["cause"] == "unknown"
    assert report["placement_during_request"] == "unknown"
    assert report["observed_after"]["vram_bytes"] == 0


def test_missing_receipt_is_not_an_error_traceback(tmp_path: Path):
    with patch(f"{MODULE}.latest_receipt_path", return_value=tmp_path / "missing.json"):
        page = render_latest_receipt(css="")
    assert "Aucun reçu PROBE partagé." in page
    assert 'id="receipt-result" hidden' in page


@pytest.mark.parametrize(
    "data",
    [b"invalid", b"[]", b'{"schema":"other"}', b"x" * 65537],
    ids=["invalid-json", "array", "wrong-schema", "oversized"],
)
def test_invalid_receipt_is_not_displayed(tmp_path: Path, data: bytes):
    path = tmp_path / "latest.json"
    path.write_bytes(data)
    with patch(f"{MODULE}.latest_receipt_path", return_value=path):
        page = render_latest_receipt(css="")
    assert "Reçu partagé illisible." in page


def test_embedded_data_cannot_close_script():
    page = render_receipt(
        css="", allow_latest=True, initial_receipt='{"model":"</script><script>bad</script>"}'
    )
    assert "</script><script>bad" not in page
    assert "\\u003c/script>" in page


@pytest.mark.parametrize(
    "allowed,host,peer,origin,site,expected",
    [
        (True, "127.0.0.1:8765", "127.0.0.1", None, "same-origin", 200),
        (False, "127.0.0.1:8765", "127.0.0.1", None, None, 403),
        (True, "other.test:8765", "127.0.0.1", None, None, 403),
        (True, "127.0.0.1:8765", "192.0.2.1", None, None, 403),
        (True, "127.0.0.1:8765", "127.0.0.1", "http://other.test", None, 403),
        (True, "127.0.0.1:8765", "127.0.0.1", None, "cross-site", 403),
    ],
)
def test_latest_route_checks_local_access(allowed, host, peer, origin, site, expected):
    app = ModelManagerWebApp(ModelManager())
    handler = object.__new__(_handler_for(app, allow_latest=allowed))
    handler.path = "/receipt/latest"
    handler.server = SimpleNamespace(server_address=("127.0.0.1", 8765))
    handler.client_address = (peer, 12345)
    handler.headers = {"Host": host, "Origin": origin, "Sec-Fetch-Site": site}
    handler.wfile = io.BytesIO()
    with (
        patch("noema.web.app.render_latest_receipt", return_value="receipt") as render,
        patch.object(handler, "send_response") as response,
        patch.object(handler, "send_error") as error,
        patch.object(handler, "send_header") as header,
        patch.object(handler, "end_headers"),
    ):
        handler.do_GET()
    if expected == 200:
        render.assert_called_once()
        response.assert_called_once_with(200)
        header.assert_any_call("Cache-Control", "no-store")
        assert handler.wfile.getvalue() == b"receipt"
    else:
        render.assert_not_called()
        error.assert_called_once_with(403)


@pytest.mark.parametrize(
    "address",
    ["local.sock", b"local.sock", ("::1", 8765, 0, 0), ("0.0.0.0", 8765)],
    ids=["unix-string", "unix-bytes", "ipv6", "non-loopback"],
)
def test_latest_rejects_non_ipv4_loopback_server(address):
    app = ModelManagerWebApp(ModelManager())
    handler = object.__new__(_handler_for(app, allow_latest=True))
    handler.path = "/receipt/latest"
    handler.server = SimpleNamespace(server_address=address)
    handler.client_address = ("127.0.0.1", 12345)
    handler.headers = {"Host": "127.0.0.1:8765"}
    with (
        patch("noema.web.app.render_latest_receipt") as render,
        patch.object(handler, "send_error") as error,
    ):
        handler.do_GET()
    render.assert_not_called()
    error.assert_called_once_with(403)
