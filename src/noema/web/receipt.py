"""Local receipt viewer; the selected file never leaves the browser."""

from pathlib import Path


def render_receipt(*, css: str) -> str:
    script = Path(__file__).with_name("receipt.js").read_text(encoding="utf-8")
    return f"""<!doctype html>
<html lang="fr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>NOEMA - Reçu d'exécution</title>
<style>
{css}
[hidden] {{ display: none !important; }}
.receipt-grid {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 12px;
}}
.receipt-grid span {{ display: block; color: #aaa; }}
.receipt-grid strong {{ font-size: 1.4rem; }}
pre {{ white-space: pre-wrap; overflow-wrap: anywhere; }}
summary {{ cursor: pointer; }}
.receipt-picker {{ max-width: 100%; box-sizing: border-box; min-width: 0; }}
</style>
</head>
<body><main>
<header>
<h1>NOEMA</h1>
<nav aria-label="Vues">
<a href="/">Modèles</a>
<a href="/diagnostics">Diagnostic</a>
<strong>Reçu d'exécution</strong>
</nav>
</header>
<section>
<label for="receipt-file">Ouvrir un reçu</label>
<input id="receipt-file" class="receipt-picker" type="file" accept=".json,application/json">
<p>Lecture locale uniquement. Aucun envoi ni sauvegarde.</p>
<p id="receipt-error" class="error" role="alert"></p>
</section>
<section id="receipt-result" hidden aria-live="polite">
<h2 id="receipt-model"></h2>
<p id="receipt-status"></p>
<h3>Pendant la requête</h3>
<div class="receipt-grid">
<article><span>Débit de génération</span><strong id="receipt-rate"></strong></article>
<article><span>Tokens générés</span><strong id="receipt-tokens"></strong></article>
<article><span>Durée côté client</span><strong id="receipt-client"></strong></article>
<article><span>Durée de génération</span><strong id="receipt-generation"></strong></article>
</div>
<h3 style="margin-top:24px">Observé après la requête</h3>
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
</main><script>{script}</script></body></html>"""
