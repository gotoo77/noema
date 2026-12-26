# ruff: noqa: E501 -- embedded CSS and JavaScript
"""Shared visual shell for the NOEMA local resource manager."""

from __future__ import annotations

from datetime import UTC
from html import escape

from noema.lifecycle.models import ProviderDescriptor, ProviderStatus

LOGO_MARK = (
    "<svg class='brand-logo' viewBox='0 0 32 32' aria-hidden='true'>"
    "<path d='M16 2.5 28 9.2v13.6L16 29.5 4 22.8V9.2z' fill='none' "
    "stroke='currentColor' stroke-width='1.8'/>"
    "<path d='M11 21.5v-11l10 11v-11' fill='none' stroke='currentColor' "
    "stroke-width='2.2' stroke-linecap='round' stroke-linejoin='round'/></svg>"
)

STATE_LABELS = {
    "running": "Disponible",
    "degraded": "Dégradé",
    "unknown": "Inconnu",
    "stopped": "Arrêté",
}

CSS = """
:root {
  --bg: #0a0e12;
  --panel: #0f151b;
  --surface: #131b23;
  --surface-2: #18222c;
  --border: #22303c;
  --text: #dbe4ee;
  --muted: #93a1ad;
  --accent: #7aa2ff;
  --accent-ink: #081426;
  --ok: #35d0a5;
  --warn: #f2b25c;
  --error: #ef6b73;
  --think: #b79cff;
  --radius: 12px;
  --mono: "DejaVu Sans Mono", Consolas, monospace;
}
* { box-sizing: border-box; }
html { color-scheme: dark; }
body {
  margin: 0;
  background:
    radial-gradient(900px 420px at 18% -10%, #13263a 0, transparent 70%),
    radial-gradient(700px 360px at 100% 0%, #121f2b 0, transparent 70%),
    var(--bg);
  color: var(--text);
  font: 14px/1.45 "Inter", "Segoe UI", system-ui, sans-serif;
  min-height: 100vh;
}
button, input, select, textarea { font: inherit; color: inherit; }
button { cursor: pointer; }
button:disabled { opacity: .55; cursor: not-allowed; }
:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.skip-link {
  position: absolute; left: -999px; top: 8px; z-index: 80;
  background: var(--accent); color: var(--accent-ink);
  padding: 8px 12px; border-radius: 7px; font-weight: 700;
}
.skip-link:focus { left: 12px; }
.topbar {
  display: flex; flex-wrap: wrap; align-items: center; gap: 18px;
  padding: 12px 24px; background: rgb(15 21 27 / 94%);
  border-bottom: 1px solid var(--border); position: sticky; top: 0; z-index: 20;
  backdrop-filter: blur(8px);
}
.brand { display: flex; align-items: center; gap: 10px; min-width: 205px; }
.brand-logo { width: 34px; height: 34px; color: var(--accent); flex: 0 0 34px; }
.brand strong { display: block; font-size: 17px; letter-spacing: .14em; }
.brand span { display: block; color: var(--accent); font-size: 10px; letter-spacing: .16em; font-weight: 700; }
.main-nav { display: flex; flex-wrap: wrap; gap: 4px; align-items: center; }
.main-nav a {
  color: var(--muted); text-decoration: none; padding: 7px 11px;
  border: 1px solid transparent; border-radius: 8px;
  display: inline-flex; align-items: center; gap: 6px;
}
.main-nav a:hover { color: var(--text); background: var(--surface); }
.main-nav a[aria-current="page"] {
  color: var(--text); background: var(--surface);
  border-color: var(--border); box-shadow: inset 0 -2px 0 var(--accent);
}
.topbar-status { margin-left: auto; display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.topbar-chip {
  display: inline-flex; align-items: center; gap: 6px;
  border: 1px solid var(--border); background: var(--surface);
  border-radius: 999px; padding: 4px 10px; color: var(--muted); font-size: 11px;
}
.page { max-width: 1520px; margin: 0 auto; padding: 22px 24px 38px; }
.page-head { margin-bottom: 16px; }
.eyebrow {
  margin: 0 0 2px; color: var(--accent); font-size: 11px;
  letter-spacing: .14em; text-transform: uppercase; font-weight: 700;
}
h1 { margin: 0; font-size: 26px; letter-spacing: -.01em; }
h2 { margin: 0 0 10px; font-size: 18px; }
h3 { margin: 16px 0 8px; font-size: 14px; }
h4 { margin: 0 0 8px; font-size: 14px; overflow-wrap: anywhere; }
.subtitle { margin: 4px 0 0; color: var(--muted); font-size: 13px; max-width: 900px; }
.muted { color: var(--muted); }
.hint { color: var(--muted); font-size: 11px; margin: 6px 0 0; }
.error { color: var(--error); }
.warning { color: var(--warn); }
.view[hidden] { display: none !important; }
.section-head {
  display: flex; flex-wrap: wrap; justify-content: space-between;
  gap: 10px; align-items: baseline; margin: 18px 0 10px;
}
.section-head h2 { margin: 0; }
.section-head span { color: var(--muted); font-size: 12px; }
.metric-grid {
  display: grid; grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px; margin: 14px 0 16px;
}
.metric {
  background: linear-gradient(180deg, #141d27, var(--surface));
  border: 1px solid var(--border); border-radius: var(--radius);
  padding: 12px 14px; min-height: 92px; position: relative; overflow: hidden;
}
.metric::after {
  content: ""; position: absolute; inset: auto 0 0 0;
  height: 2px; background: var(--accent); opacity: .75;
}
.metric-label {
  color: var(--muted); font-size: 10px; text-transform: uppercase;
  letter-spacing: .1em;
}
.metric-value {
  display: block; font-size: 26px; font-weight: 800;
  margin-top: 4px; font-variant-numeric: tabular-nums;
}
.metric-note { display: block; color: var(--muted); font-size: 11px; margin-top: 3px; }
.alert {
  border-radius: var(--radius); padding: 11px 13px; margin: 0 0 14px;
  border: 1px solid; font-size: 13px;
}
.alert-warn { border-color: #6b4f26; background: #241b10; color: #ffd69c; }
.alert-info { border-color: #2b446b; background: #101b2b; color: #c8dbff; }
.alert-error { border-color: #5e2c31; background: #1c1114; color: #ffc3c7; }
.toolbar {
  display: flex; flex-wrap: wrap; gap: 12px;
  align-items: end; justify-content: space-between; margin: 12px 0;
}
.search { display: flex; flex-direction: column; gap: 4px; min-width: min(380px, 100%); }
.search label { color: var(--muted); font-size: 11px; }
.search input, input[type="text"], input[type="search"] {
  background: var(--surface); color: var(--text);
  border: 1px solid var(--border); border-radius: 8px;
  padding: 8px 11px; min-width: 220px;
}
.search input:focus { border-color: var(--accent); outline: none; box-shadow: 0 0 0 2px rgb(122 162 255 / 25%); }
.filter-row { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
.filter-chip {
  border: 1px solid var(--border); background: var(--surface); color: var(--muted);
  border-radius: 999px; padding: 5px 10px; font-size: 12px;
  display: inline-flex; align-items: center; gap: 6px;
}
.filter-chip[aria-pressed="true"] { color: var(--text); border-color: var(--accent); background: #13243a; }
.dot { width: 8px; height: 8px; border-radius: 50%; display: inline-block; background: var(--muted); flex: 0 0 8px; }
.dot-running, .dot-ok { background: var(--ok); }
.dot-degraded, .dot-warn { background: var(--warn); }
.dot-unknown { background: var(--muted); }
.dot-stopped, .dot-error, .dot-saturated { background: var(--error); }
.btn {
  border: 1px solid var(--border); background: var(--surface); color: var(--text);
  border-radius: 8px; padding: 7px 11px; display: inline-flex; align-items: center; gap: 6px;
}
.btn:hover { border-color: var(--accent); }
.btn.primary, button.primary { background: var(--accent); border-color: var(--accent); color: var(--accent-ink); font-weight: 700; }
.btn.danger, button.danger { color: var(--error); border-color: #6d3339; background: #1d1215; }
.btn.small { padding: 4px 8px; font-size: 12px; }
.overview-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; align-items: start; }
.overview-panel, .provider-card, .diagnostic-card, section[id^="provider-"] {
  background: var(--panel); border: 1px solid var(--border);
  border-radius: var(--radius); padding: 15px 16px;
}
aside { margin-bottom: 14px; }
aside.ok, aside.error, aside.pending {
  border: 1px solid var(--border); border-radius: var(--radius);
  padding: 13px 15px; background: var(--surface);
  display: flex; flex-direction: column; gap: 6px; align-items: flex-start;
}
aside.ok { border-color: #1d5145; background: #0c211c; }
aside.error { border-color: #5e2c31; background: #1c1114; }
aside.pending { border-color: var(--accent); background: linear-gradient(90deg, #0d1c2d, #0f1824); }
aside p { margin: 0; font-size: 12px; }
.operation-main { display: flex; gap: 8px; align-items: center; }
.operation-status { font-weight: 700; font-size: 12px; }
.operation-main code { color: var(--muted); }
.overview-panel[data-state="running"] { box-shadow: inset 0 3px 0 var(--ok); }
.overview-panel[data-state="degraded"] { box-shadow: inset 0 3px 0 var(--warn); }
.overview-panel[data-state="unknown"] { box-shadow: inset 0 3px 0 var(--muted); }
.overview-panel[data-state="stopped"], .overview-panel[data-state="saturated"] { box-shadow: inset 0 3px 0 var(--error); }
.overview-panel[hidden] { display: none !important; }
.provider-head, .overview-head {
  display: flex; flex-wrap: wrap; justify-content: space-between;
  gap: 10px; align-items: flex-start; margin-bottom: 10px;
}
.provider-title { display: flex; gap: 10px; align-items: center; min-width: 0; }
.provider-title h2 { margin: 0; font-size: 17px; }
.provider-title h3 { margin: 0; font-size: 15px; }
.endpoint, .provider-meta {
  margin: 2px 0 0; color: var(--muted); font-size: 11px;
  font-family: var(--mono); overflow-wrap: anywhere;
}
.monogram {
  width: 40px; height: 40px; border-radius: 10px; display: grid; place-items: center;
  font-weight: 800; font-size: 17px; background: var(--surface-2);
  border: 1px solid var(--border); flex: 0 0 40px;
}
.monogram.ok { color: var(--ok); border-color: #1d5145; background: #0c211c; }
.monogram.warn { color: var(--warn); border-color: #61491f; background: #211a10; }
.monogram.unknown { color: var(--muted); }
.monogram.bad { color: var(--error); border-color: #5e2c31; background: #1f1114; }
.provider-state { display: flex; flex-direction: column; align-items: flex-end; gap: 4px; }
.status-badge {
  display: inline-flex; align-items: center; gap: 6px; border-radius: 999px;
  padding: 3px 10px; font-size: 11px; font-weight: 700;
  border: 1px solid; white-space: nowrap;
}
.status-badge code { font: inherit; opacity: .8; font-weight: 400; }
.state-running { color: var(--ok); background: #0c211c; border-color: #1d5145; }
.state-degraded { color: var(--warn); background: #241b10; border-color: #61491f; }
.state-unknown { color: var(--muted); background: var(--surface-2); border-color: var(--border); }
.state-saturated, .state-stopped { color: var(--error); background: #1f1114; border-color: #5e2c31; }
.observed-at { color: var(--muted); font-size: 10px; font-family: var(--mono); display: block; text-align: right; }
.overview-body { display: grid; grid-template-columns: minmax(0, 1.1fr) minmax(0, 1fr); gap: 10px 18px; }
.facts, dl.status {
  display: grid; grid-template-columns: max-content 1fr;
  gap: 3px 12px; margin: 0; font-size: 12px;
}
.facts dt, dl.status dt { color: var(--muted); }
.facts dd, dl.status dd { margin: 0; overflow-wrap: anywhere; }
.caps { display: flex; flex-wrap: wrap; gap: 5px; margin: 0; padding: 0; list-style: none; }
.cap {
  font-size: 10px; border-radius: 999px; padding: 2px 7px;
  border: 1px solid var(--border); background: var(--surface); color: var(--muted);
  display: inline-flex; gap: 4px; align-items: center;
}
.cap.supported, .cap.is-supported { color: var(--accent); border-color: #2b446b; }
.cap.unsupported { color: var(--muted); }
.cap.unknown { color: var(--think); border-color: #43385e; }
.overview-inventory { margin-top: 12px; padding-top: 10px; border-top: 1px solid var(--border); }
.overview-models { list-style: none; padding: 0; margin: 6px 0 0; display: flex; flex-wrap: wrap; gap: 5px; }
.overview-models li {
  font-size: 11px; border: 1px solid var(--border); border-radius: 999px;
  padding: 2px 7px; background: var(--surface); color: var(--text);
}
.state-unavailable {
  margin: 6px 0 0; padding: 9px 11px; border-radius: 8px;
  border: 1px dashed #5e2c31; background: #1c1114; color: #ffc3c7; font-size: 12px;
}
.overview-actions { margin-top: 10px; }
.overview-actions a { text-decoration: none; }
.provider-card { margin-bottom: 14px; }
.provider-card > dl.status { margin: 10px 0; }
.models { display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 10px; }
article.model-card {
  border: 1px solid var(--border); border-radius: 10px;
  padding: 12px; background: var(--surface);
}
article.model-card dl { display: grid; grid-template-columns: max-content 1fr; gap: 3px 10px; margin: 0 0 10px; font-size: 12px; }
article.model-card dt { color: var(--muted); }
article.model-card dd { margin: 0; overflow-wrap: anywhere; }
.model-card form { margin: 0; }
.catalog { margin-top: 10px; padding: 10px 12px; border: 1px solid var(--border); border-radius: 10px; background: var(--surface); }
.catalog h3 { margin: 0 0 6px; }
.catalog ul { display: grid; gap: 4px; padding: 0; list-style: none; margin: 0; }
.catalog li { display: flex; gap: 8px; align-items: baseline; font-size: 12px; }
.catalog code { color: var(--muted); }
.install {
  display: flex; flex-wrap: wrap; gap: 8px; align-items: end;
  margin: 12px 0; padding: 10px 12px; border: 1px dashed var(--border); border-radius: 10px;
}
.install label { display: block; color: var(--muted); font-size: 11px; width: 100%; }
.install input { flex: 1 1 220px; min-width: 0; }
.provider-card > form { margin: 12px 0; }
.op-panel {
  border: 1px solid var(--accent); background: linear-gradient(90deg, #0d1c2d, #0f1824);
  border-radius: var(--radius); padding: 13px 15px; margin-bottom: 16px;
}
.op-panel.ok { border-color: #1d5145; background: #0c211c; }
.op-panel.error { border-color: #5e2c31; background: #1c1114; }
.op-panel.pending { border-color: var(--accent); }
.op-main { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 8px; align-items: center; }
.op-main code { color: var(--muted); }
.op-status { font-weight: 700; font-size: 12px; }
.op-panel p { margin: 6px 0 0; font-size: 12px; }
.dialog {
  background: var(--panel); color: var(--text); border: 1px solid var(--border);
  border-radius: 14px; padding: 20px; width: min(480px, 92vw);
  box-shadow: 0 20px 60px rgb(0 0 0 / 55%);
}
.dialog::backdrop { background: rgb(0 0 0 / 65%); }
.dialog h2 { margin: 0 0 8px; font-size: 18px; }
.dialog p { color: var(--muted); margin: 0 0 14px; }
.dialog-actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 16px; }
.subnav { display: flex; flex-wrap: wrap; gap: 10px; margin: 10px 0 14px; }
.subnav a, .subnav strong { color: var(--text); }
.subnav a { padding: 5px 9px; border: 1px solid var(--border); border-radius: 7px; text-decoration: none; background: var(--surface); }
.subnav a:hover { border-color: var(--accent); }
.diagnostic-card { margin-bottom: 14px; }
.diagnostic-card h2 { margin-top: 0; }
.diagnostic-card pre { white-space: pre-wrap; overflow-wrap: anywhere; }
details { margin-top: 10px; }
summary { cursor: pointer; color: var(--accent); }
.receipt-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 12px; }
.receipt-grid article { background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 10px 12px; }
.receipt-grid span { display: block; color: var(--muted); font-size: 10px; text-transform: uppercase; letter-spacing: .08em; }
.receipt-grid strong { font-size: 1.3rem; }
.receipt-picker { max-width: 100%; min-width: 0; }
.receipt-open { display: inline-block; padding: 7px 11px; border-radius: 7px; background: var(--accent); color: var(--accent-ink); text-decoration: none; font-weight: 700; }
.empty-state { color: var(--muted); padding: 14px; border: 1px dashed var(--border); border-radius: 10px; }
.statusbar {
  display: flex; flex-wrap: wrap; gap: 12px; justify-content: space-between;
  margin-top: 18px; padding-top: 12px; border-top: 1px solid var(--border);
  color: var(--muted); font-size: 11px;
}
@media (max-width: 1180px) {
  .overview-grid { grid-template-columns: 1fr; }
  .metric-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 760px) {
  .topbar { position: static; padding: 12px 14px; }
  .page { padding: 16px 14px 28px; }
  .metric-grid { grid-template-columns: 1fr; }
  .overview-body { grid-template-columns: 1fr; }
  .provider-state { align-items: flex-start; }
  .observed-at { text-align: left; }
  .search input { min-width: 0; width: 100%; }
}
@media (prefers-reduced-motion: reduce) {
  *, *::before, *::after {
    animation-duration: .01ms !important;
    animation-iteration-count: 1 !important;
    transition-duration: .01ms !important;
    scroll-behavior: auto !important;
  }
}
"""


def topbar_html(active: str, *, in_index: bool) -> str:
    prefix = "" if in_index else "/"
    links = [
        ("global", "Vue globale", "Vue globale", f"{prefix}#view-global"),
        ("models", "Modèles", "Modèles (Models)", f"{prefix}#view-models"),
        ("diagnostics", "Diagnostics", "Diagnostics", "/diagnostics"),
        ("receipt", "Reçus PROBE", "Reçus PROBE", "/receipt"),
    ]
    items: list[str] = []
    for key, label, aria, href in links:
        current = " aria-current='page'" if key == active else ""
        aria_attr = f" aria-label='{escape(aria)}'" if aria != label else ""
        items.append(f"<a href='{href}'{aria_attr}{current}>{escape(label)}</a>")
    return (
        "<header class='topbar'>"
        f"<div class='brand'>{LOGO_MARK}"
        "<div><strong>NOEMA</strong><span>PRECISION CONTROL</span></div></div>"
        f"<nav class='main-nav' aria-label='Navigation principale'>{''.join(items)}</nav>"
        "<div class='topbar-status'>"
        "<span class='topbar-chip'><span class='dot dot-ok'></span>Observation locale</span>"
        "</div>"
        "</header>"
    )


def monogram_html(provider: ProviderDescriptor, status: ProviderStatus) -> str:
    letter = (provider.name or provider.id or "?").strip()[:1].upper() or "?"
    tone = (
        "ok"
        if status.state.value == "running"
        else "warn"
        if status.state.value == "degraded"
        else "unknown"
    )
    return f"<div class='monogram {tone}' aria-hidden='true'>{escape(letter)}</div>"


def status_badge_html(status: ProviderStatus, outcome: object | None) -> str:
    saturated = bool(getattr(outcome, "saturated", False))
    timed_out = bool(getattr(outcome, "timed_out", False))
    state = status.state.value
    if saturated:
        css = "state-saturated"
        label = "Saturation"
    elif timed_out:
        css = "state-unknown"
        label = "Délai dépassé"
    else:
        css = f"state-{state}"
        label = STATE_LABELS.get(state, state)
    return (
        f"<span class='status-badge {css}'>"
        f"<span class='dot dot-{state}'></span>{escape(label)} "
        f"<code>{escape(state)}</code></span>"
    )


def observed_at_html(status: ProviderStatus, outcome: object | None) -> str:
    error_code = status.error.code if status.error is not None else None
    incomplete = outcome is not None and (
        bool(getattr(outcome, "timed_out", False))
        or bool(getattr(outcome, "saturated", False))
        or getattr(outcome, "exception", None) is not None
    )
    if incomplete or error_code in {
        "provider_exception",
        "observation_timeout",
        "observation_saturated",
    }:
        return "<span class='observed-at'>Horodatage non affiché — observation incomplète</span>"
    try:
        stamp = status.checked_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
    except (AttributeError, ValueError):
        return "<span class='observed-at'>Horodatage non affiché</span>"
    return f"<span class='observed-at'>Observé {escape(stamp)}</span>"


def confirm_dialog_html() -> str:
    return (
        "<dialog id='confirm-remove' class='dialog' aria-labelledby='confirm-title'>"
        "<h2 id='confirm-title'>Retirer ce modèle ?</h2>"
        "<p id='confirm-text'>Cette action sera soumise au serveur local après confirmation.</p>"
        "<div class='dialog-actions'>"
        "<button type='button' class='btn' id='confirm-cancel'>Annuler</button>"
        "<button type='button' class='btn danger' id='confirm-ok'>Confirmer le retrait</button>"
        "</div></dialog>"
    )


def index_script_html() -> str:
    return """<script>
(function () {
  "use strict";
  function onReady() {
    const globalView = document.getElementById("view-global");
    const modelsView = document.getElementById("view-models");
    const navLinks = Array.from(document.querySelectorAll(".main-nav a"));
    const dialog = document.getElementById("confirm-remove");
    const pending = { form: null };
    function showView(view) {
      const models = view === "models";
      if (globalView) globalView.hidden = models;
      if (modelsView) modelsView.hidden = !models;
      navLinks.forEach((link) => {
        const href = link.getAttribute("href") || "";
        const isModels = href.endsWith("#view-models");
        const isGlobal = href.endsWith("#view-global");
        const active = models ? isModels : isGlobal;
        if (active) link.setAttribute("aria-current", "page");
        else link.removeAttribute("aria-current");
      });
    }
    function applyHash() {
      const hash = window.location.hash || "";
      showView(hash === "#view-models" || hash === "#models" ? "models" : "global");
    }
    navLinks.forEach((link) => {
      const href = link.getAttribute("href") || "";
      if (href.startsWith("#view-")) {
        link.addEventListener("click", (event) => {
          event.preventDefault();
          const view = href.endsWith("#view-models") ? "models" : "global";
          if (window.history && window.history.replaceState) {
            window.history.replaceState(null, "", view === "models" ? "#view-models" : "#view-global");
          }
          showView(view);
        });
      }
    });
    window.addEventListener("hashchange", applyHash);
    applyHash();

    const providerFilters = Array.from(document.querySelectorAll("[data-provider-filter]"));
    const overviewPanels = Array.from(document.querySelectorAll(".overview-panel"));
    providerFilters.forEach((button) => {
      button.addEventListener("click", () => {
        const target = button.getAttribute("data-provider-filter") || "all";
        providerFilters.forEach((other) => other.setAttribute("aria-pressed", other === button ? "true" : "false"));
        overviewPanels.forEach((panel) => {
          panel.hidden = target !== "all" && panel.getAttribute("data-provider") !== target;
        });
      });
    });

    const search = document.getElementById("model-search");
    if (search) {
      search.addEventListener("input", () => {
        const query = (search.value || "").trim().toLowerCase();
        document.querySelectorAll("#view-models section[id^='provider-']").forEach((section) => {
          const cards = Array.from(section.querySelectorAll("article.model-card"));
          let visibleCards = 0;
          cards.forEach((card) => {
            const match = !query || card.textContent.toLowerCase().includes(query);
            card.hidden = !match;
            if (match) visibleCards += 1;
          });
          const providerMatch = !query || section.textContent.toLowerCase().includes(query) || visibleCards > 0;
          section.hidden = !providerMatch;
        });
      });
    }

    document.querySelectorAll("form[action='/remove']").forEach((form) => {
      form.addEventListener("submit", (event) => {
        if (form.getAttribute("data-confirmed") === "1") return;
        event.preventDefault();
        pending.form = form;
        const dialogText = document.getElementById("confirm-text");
        if (dialogText) dialogText.textContent = "Confirmer le retrait de ce modèle via le serveur local ?";
        if (dialog && typeof dialog.showModal === "function") {
          dialog.showModal();
          const cancel = document.getElementById("confirm-cancel");
          if (cancel) cancel.focus();
        }
      });
    });
    const cancel = document.getElementById("confirm-cancel");
    if (cancel) cancel.addEventListener("click", () => dialog && dialog.close());
    const ok = document.getElementById("confirm-ok");
    if (ok) ok.addEventListener("click", () => {
      const form = pending.form;
      pending.form = null;
      if (dialog) dialog.close();
      if (form) { form.setAttribute("data-confirmed", "1"); form.submit(); }
    });
    if (dialog) dialog.addEventListener("close", () => { pending.form = null; });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", onReady);
  else onReady();
})();
</script>"""
