import io
from unittest.mock import patch

from noema.lifecycle.manager import ModelManager
from noema.web.app import ModelManagerWebApp, _handler_for
from noema.web.receipt import render_receipt


def test_receipt_html_uses_local_file_picker():
    page = render_receipt(css="body {}")
    assert 'id="receipt-file"' in page
    assert 'type="file"' in page
    assert 'id="receipt-result" hidden' in page
    assert "Sources et détails techniques" in page
    assert "probe.execution-receipt.v1" in page
    assert "file.text()" in page
    assert "fetch(" not in page
    assert "localStorage" not in page


def test_receipt_route_never_reads_runtime_and_is_not_cached():
    app = ModelManagerWebApp(ModelManager())
    handler = object.__new__(_handler_for(app))
    handler.path = "/receipt"
    handler.wfile = io.BytesIO()
    with (
        patch.object(app, "diagnostics") as diagnostics,
        patch.object(app, "index") as index,
        patch.object(handler, "send_response") as response,
        patch.object(handler, "send_header") as header,
        patch.object(handler, "end_headers"),
    ):
        handler.do_GET()
    diagnostics.assert_not_called()
    index.assert_not_called()
    response.assert_called_once_with(200)
    header.assert_any_call("Cache-Control", "no-store")
    assert b'id="receipt-file"' in handler.wfile.getvalue()
