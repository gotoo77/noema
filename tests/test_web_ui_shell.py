from __future__ import annotations

from noema.lifecycle.manager import ModelManager
from noema.lifecycle.models import (
    ModelDescriptor,
    ModelState,
    ProviderDescriptor,
    ProviderStatus,
    ProviderStatusState,
)
from noema.models import CapabilityState, ResourceCapabilities
from noema.web import render_index
from noema.web.diagnostics import render_diagnostics
from noema.web.receipt import render_receipt


class ShellProvider:
    def __init__(
        self,
        provider_id: str,
        name: str | None = None,
        *,
        models: list[ModelDescriptor] | None = None,
        inventory_error: Exception | None = None,
        status_error: Exception | None = None,
    ) -> None:
        self.provider_id = provider_id
        self.name = name or provider_id.title()
        self.models = models or []
        self.inventory_error = inventory_error
        self.status_error = status_error

    def descriptor(self) -> ProviderDescriptor:
        return ProviderDescriptor(
            id=self.provider_id,
            name=self.name,
            kind="local-model-runtime",
            location=f"http://127.0.0.1:9000/{self.provider_id}",
            capabilities=ResourceCapabilities(
                {
                    "model_inventory": CapabilityState.SUPPORTED,
                    "model_inspection": CapabilityState.SUPPORTED,
                    "model_installation": CapabilityState.SUPPORTED,
                    "model_removal": CapabilityState.SUPPORTED,
                    "remote_catalog": CapabilityState.UNSUPPORTED,
                    "operation_progress": CapabilityState.SUPPORTED,
                }
            ),
        )

    def provider_status(self) -> ProviderStatus:
        if self.status_error is not None:
            raise self.status_error
        return ProviderStatus(
            provider_id=self.provider_id,
            state=ProviderStatusState.RUNNING,
            message=f"{self.provider_id} is reachable.",
        )

    def list_installed(self) -> list[ModelDescriptor]:
        if self.inventory_error is not None:
            raise self.inventory_error
        return list(self.models)


def _model(provider_id: str, model_id: str) -> ModelDescriptor:
    return ModelDescriptor(
        id=model_id,
        name=model_id,
        provider_id=provider_id,
        state=ModelState.INSTALLED,
    )


def _global_section(page: str) -> str:
    start = page.index("id='view-global'")
    end = page.index("id='view-models'", start + 1)
    return page[start:end]


def test_shell_exposes_four_spaces_and_defaults_to_global_view() -> None:
    provider = ShellProvider("demo", models=[_model("demo", "demo:1")])

    page = render_index(ModelManager([provider]))

    assert "<html lang='fr'>" in page
    assert "NOEMA Precision Control" in page
    assert "Vue globale" in page
    assert "Modèles" in page
    assert "Diagnostics" in page
    assert "Reçus PROBE" in page
    assert "id='view-global'" in page
    assert "id='view-models' class='view' data-view='models' hidden" in page
    assert "data-provider-filter='all'" in page
    assert "confirm-remove" in page
    assert "Retirer ce modèle ?" in page
    assert page.index("id='provider-demo'") > page.index("id='view-models'")


def test_global_view_distinguishes_partial_counts_and_missing_timestamps() -> None:
    available = ShellProvider("available", models=[_model("available", "a:1")])
    unavailable = ShellProvider(
        "unavailable",
        inventory_error=RuntimeError("boom raw detail"),
        status_error=RuntimeError("status boom raw detail"),
    )

    page = render_index(ModelManager([available, unavailable]))
    global_section = _global_section(page)

    assert "Modèles observés" in global_section
    assert "compte partiel" in global_section
    assert "Total exhaustif : non communiqué" in global_section
    assert "1 / 2" in global_section
    assert "Model inventory unavailable." in global_section
    assert "Horodatage non affiché — observation incomplète" in global_section
    assert "Observé 20" in global_section
    assert "status boom raw detail" not in page
    assert "boom raw detail" not in page
    assert "RuntimeError" not in page


def test_all_inventories_observed_marks_total_exhaustive() -> None:
    first = ShellProvider("first", models=[_model("first", "first:1")])
    second = ShellProvider("second")

    page = render_index(ModelManager([first, second]))
    global_section = _global_section(page)

    assert "compte partiel" not in global_section
    assert "Total exhaustif : non communiqué" not in global_section
    assert "Inventaires complets" in global_section


def test_shell_escapes_provider_names() -> None:
    provider = ShellProvider("evil", "<b>Evil</b>", models=[_model("evil", "evil:1")])

    page = render_index(ModelManager([provider]))

    assert "&lt;b&gt;Evil&lt;/b&gt;" in page
    assert "<b>Evil</b>" not in page


def test_diagnostics_and_receipt_pages_use_shared_noema_shell() -> None:
    provider = ShellProvider("demo")

    diagnostics = render_diagnostics(ModelManager([provider]), css="")
    receipt = render_receipt(css="")

    for page in (diagnostics, receipt):
        assert "NOEMA" in page
        assert "PRECISION CONTROL" in page
        assert "Vue globale" in page
        assert "PRECISION CONTROL" in page
    assert "href='/'>Modèles</a>" in diagnostics
    assert "href='/diagnostics'>Actualiser</a>" in diagnostics
    assert "href='/receipt'>Ouvrir un reçu</a>" in diagnostics
    assert 'id="receipt-result" hidden' in receipt
    assert "fetch(" not in receipt
    assert "localStorage" not in receipt
