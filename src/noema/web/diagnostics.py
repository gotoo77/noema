"""Compact diagnostic view over normalized Noema observations."""

from __future__ import annotations

import html
import json

from noema.lifecycle.diagnostics import DiagnosticSnapshot, HistoricalReport
from noema.lifecycle.manager import ModelManager


def render_diagnostics(manager: ModelManager, *, css: str) -> str:
    from noema.web.shell import topbar_html

    parts = [
        "<!doctype html><html lang='fr'><head><meta charset='utf-8'>",
        "<meta name='viewport' content='width=device-width, initial-scale=1'>",
        "<title>NOEMA - Diagnostic</title><style>",
        css,
        "</style></head><body>",
        "<a class='skip-link' href='#main'>Aller au contenu principal</a>",
        topbar_html("diagnostics", in_index=False),
        "<main class='page' id='main'><header class='page-head'>",
        "<p class='eyebrow'>NOEMA · Observabilité</p>",
        "<h1>Diagnostics</h1>",
        "<nav class='subnav' aria-label='Actions diagnostic'>",
        "<a href='/'>Modèles</a>",
        "<a href='/diagnostics'>Actualiser</a>",
        "<a href='/receipt'>Ouvrir un reçu</a>",
        "</nav></header>",
    ]
    providers = manager.providers()
    if not providers:
        parts.append("<p class='empty-state'>Aucun fournisseur configuré.</p>")
    for provider in providers:
        parts.append(f"<section class='diagnostic-card'><h2>{html.escape(provider.name)}</h2>")
        try:
            snapshot = manager.diagnostic_snapshot(provider.id)
        except Exception:
            snapshot = None
        if snapshot is None:
            parts.append("<p>Diagnostic non disponible pour ce fournisseur.</p>")
        else:
            parts.extend(_snapshot_html(snapshot))
        parts.append("</section>")
    parts.append("</main></body></html>")
    return "\n".join(parts)


def _snapshot_html(snapshot: DiagnosticSnapshot) -> list[str]:
    current = snapshot["current"]
    version = current["version"]["value"]
    models = current["loaded_models"]["value"]
    parts = ["<h3>Maintenant</h3>"]
    if version is not None:
        parts.append(f"<p><strong>Disponible</strong> · {html.escape(version)}</p>")
    elif models is not None:
        parts.append("<p><strong>Disponible</strong> · Version indisponible</p>")
    else:
        parts.append("<p><strong>État indisponible</strong></p>")
    if models is None:
        parts.append("<p>Modèles chargés : état indisponible.</p>")
    elif not models:
        parts.append("<p>Aucun modèle chargé.</p>")
    else:
        for model in models:
            parts.append(f"<article><strong>{html.escape(model['name'])}</strong>")
            parts.append(f"<p>Mémoire GPU déclarée : {_memory(model['vram_bytes'])}</p>")
            parts.append("</article>")
    historical = snapshot["historical"]
    if historical is not None:
        parts.extend(_historical_html(historical))
    details = html.escape(json.dumps(snapshot, ensure_ascii=False, indent=2))
    parts.extend(
        [
            "<details><summary>Détails techniques</summary>",
            f"<pre>{details}</pre></details>",
        ]
    )
    return parts


def _memory(value: int | None) -> str:
    if value is None:
        return "Inconnue"
    return f"{value / (1024 * 1024):.1f} Mio"


def _historical_html(report: HistoricalReport) -> list[str]:
    observation = report["observation"]
    diagnosis = report["diagnosis"]
    model = html.escape(observation["model"])
    placement = html.escape(observation["placement"])
    date = html.escape(observation["request_ended_at"])
    parts = [
        "<h3>Exécution passée</h3>",
        f"<p>{model}</p>",
        f"<p>Placement observé après : {placement}</p>",
        f"<p class='hint'>{date} · Relevé manuel</p>",
    ]
    metrics = []
    if "generation_tps" in report:
        metrics.append(f"{report['generation_tps']:.2f} t/s")
    if "http_duration_s" in report:
        metrics.append(f"{report['http_duration_s']:.2f} s (HTTP)")
    if metrics:
        parts.append(f"<p><strong>{' · '.join(metrics).replace('.', ',')}</strong></p>")
    parts.append("<p>Cause inconnue.</p>")
    if diagnosis["code"] == "igpu_excluded" and diagnosis["certainty"] == "observed_in_excerpt":
        device = html.escape(diagnosis["device"] or "GPU intégré")
        parts.extend(
            [
                "<aside class='pending'>",
                "<strong>Observation dans l'extrait importé</strong>",
                f"<p>{device} écarté au démarrage observé.</p>",
                "<p>Lien avec cette requête non établi.</p>",
                "</aside>",
            ]
        )
    return parts
