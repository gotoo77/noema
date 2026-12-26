"""Local receipt viewer with manual import and explicit shared-receipt reading."""

import html
from pathlib import Path

from noema.web.latest_receipt import read_latest_receipt


def render_receipt(
    *,
    css: str,
    allow_latest: bool = False,
    initial_receipt: str = "",
    message: str = "",
    notice: str = "",
) -> str:
    from noema.web.shell import topbar_html

    script = Path(__file__).with_name("receipt.js").read_text(encoding="utf-8")
    latest = ""
    if allow_latest:
        latest = (
            '<p><a class="receipt-open" href="/receipt/latest">Dernier reçu PROBE partagé</a></p>'
        )
    picker_label = "Ouvrir un autre reçu" if allow_latest else "Ouvrir un reçu"
    initial_notice = f"<p>{html.escape(notice)}</p>" if notice else ""
    embedded = initial_receipt.replace("<", "\\u003c")
    initial_message = html.escape(message)
    return f"""<!doctype html>
<html lang="fr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>NOEMA - Reçu d'exécution</title>
<style>
{css}
pre {{ white-space: pre-wrap; overflow-wrap: anywhere; }}
.receipt-picker {{ max-width: 100%; box-sizing: border-box; min-width: 0; }}
</style>
</head>
<body>
<a class="skip-link" href="#main">Aller au contenu principal</a>
{topbar_html("receipt", in_index=False)}
<main class="page" id="main">
<header class="page-head">
<p class="eyebrow">NOEMA · Traçabilité</p>
<h1>Reçu d'exécution</h1>
<p class="subtitle">
Consultation locale d'un reçu PROBE. Aucun envoi externe ni nouvelle sauvegarde.
</p>
</header>
<section class="overview-panel">
{latest}
{initial_notice}
<label for="receipt-file">{picker_label}</label>
<input id="receipt-file" class="receipt-picker" type="file" accept=".json,application/json">
<p class="hint">Lecture locale. Aucun envoi externe ni nouvelle sauvegarde.</p>
<p id="receipt-error" class="error" role="alert">{initial_message}</p>
</section>
<section id="receipt-result" hidden class="overview-panel" aria-live="polite">
<h2 id="receipt-model"></h2>
<p id="receipt-status"></p>
<p id="receipt-ended"></p>
<h3>Pendant la requête</h3>
<div class="receipt-grid">
<article><span>Débit de génération</span><strong id="receipt-rate"></strong></article>
<article><span>Tokens générés</span><strong id="receipt-tokens"></strong></article>
<article><span>Durée côté client</span><strong id="receipt-client"></strong></article>
<article><span>Durée de génération</span><strong id="receipt-generation"></strong></article>
</div>
<h3>Observé après la requête</h3>
<p id="receipt-after_status"></p>
<dl id="receipt-memory" hidden>
<dt>Mémoire du modèle</dt><dd id="receipt-size"></dd>
<dt>Mémoire GPU déclarée</dt><dd id="receipt-vram"></dd>
</dl>
<p>Placement pendant la requête : <strong>inconnu</strong></p>
<p>Cause du placement : <strong>inconnue</strong></p>
<details id="receipt-technical">
<summary>Sources et détails techniques</summary>
<p>Reçu importé, non authentifié. Le relevé ultérieur ne prouve pas le placement initial.</p>
<pre id="receipt-details"></pre>
</details>
</section>
</main><script type="application/json" id="receipt-initial">{embedded}</script>
<script>{script}</script></body></html>"""


def render_latest_receipt(*, css: str) -> str:
    try:
        initial = read_latest_receipt()
    except FileNotFoundError:
        return render_receipt(css=css, allow_latest=True, notice="Aucun reçu PROBE partagé.")
    except (OSError, ValueError, RecursionError):
        return render_receipt(css=css, allow_latest=True, message="Reçu partagé illisible.")
    return render_receipt(css=css, allow_latest=True, initial_receipt=initial)
