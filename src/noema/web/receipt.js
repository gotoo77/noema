/* Read-only projection of an explicitly selected PROBE v1 receipt. */
"use strict";

const LIMIT = 64 * 1024;
const SCHEMA = "probe.execution-receipt.v1";
const STATUS = {
    complete: "Terminée",
    incomplete: "Réponse incomplète",
    failed: "Échec",
    interrupted: "Interrompue",
};
const AFTER = {
    observed: "Modèle observé",
    unavailable: "Relevé indisponible",
    no_matching_model: "Modèle non retrouvé",
    ambiguous: "Relevé ambigu",
};

function object(value) {
    return value !== null && typeof value === "object" && !Array.isArray(value);
}

function modelName(value) {
    return typeof value === "string" && value.trim() && value.length <= 256 ? value : null;
}

function time(value) {
    return typeof value === "string" && value.length <= 40 &&
        /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?(Z|[+-]\d{2}:\d{2})$/.test(value) &&
        Number.isFinite(Date.parse(value)) ? value : null;
}

function number(value) {
    return typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : null;
}

function count(value) {
    return Number.isSafeInteger(value) && value >= 0 ? value : null;
}

function projectReceipt(raw) {
    if (!object(raw) || raw.schema !== SCHEMA || !object(raw.request)) {
        throw new Error("Format de reçu non pris en charge.");
    }
    const r = raw.request;
    const requested = modelName(r.requested_model);
    const started = time(r.started_at);
    const ended = time(r.ended_at);
    if (r.source !== "/api/generate" || typeof r.status !== "string" ||
        !Object.hasOwn(STATUS, r.status) ||
        !requested || !started || !ended || Date.parse(ended) < Date.parse(started)) {
        throw new Error("Reçu invalide.");
    }
    const complete = r.status === "complete";
    const tokens = complete ? count(r.eval_count) : null;
    const duration = complete ? count(r.eval_duration_ns) : null;
    const rate = tokens !== null && duration > 0 ? tokens / duration * 1e9 : null;
    const request = {
        source: "/api/generate",
        status: r.status,
        requested_model: requested,
        reported_model: modelName(r.reported_model),
        started_at: started,
        ended_at: ended,
        client_duration_s: number(r.client_duration_s),
        eval_count: tokens,
        eval_duration_ns: duration,
        total_duration_ns: complete ? count(r.total_duration_ns) : null,
        generation_tps: number(rate),
    };
    let after = null;
    const a = raw.observed_after;
    if (complete && request.reported_model && object(a)) {
        const checked = time(a.checked_at);
        if (a.source === "/api/ps" && checked && Date.parse(checked) >= Date.parse(ended) &&
            typeof a.status === "string" && Object.hasOwn(AFTER, a.status) &&
            (a.status !== "observed" || a.model === request.reported_model)) {
            after = {
                source: "/api/ps",
                status: a.status,
                checked_at: checked,
                request_link: "not_established",
            };
            if (a.status === "observed") {
                after.model = request.reported_model;
                after.digest = typeof a.digest === "string" &&
                    /^(sha256:)?[0-9a-f]{64}$/i.test(a.digest) ? a.digest : null;
                after.size_bytes = count(a.size_bytes);
                after.vram_bytes = count(a.vram_bytes);
            }
        }
    }
    return {
        schema: SCHEMA,
        request,
        observed_after: after,
        placement_during_request: "unknown",
        cause: "unknown",
    };
}

function format(value, unit) {
    if (value === null || value === undefined) return "Inconnu";
    return value.toLocaleString("fr-FR", {maximumFractionDigits: 2}) + unit;
}

function memory(value) {
    return format(value === null || value === undefined ? null : value / 1048576, " Mio");
}

function present(report) {
    const r = report.request;
    const a = report.observed_after;
    return {
        model: r.reported_model || r.requested_model + " (demandé, non confirmé)",
        status: STATUS[r.status],
        ended: "Fin du relevé : " + new Date(r.ended_at).toLocaleString("fr-FR"),
        rate: format(r.generation_tps, " t/s"),
        tokens: format(r.eval_count, ""),
        client: format(r.client_duration_s, " s"),
        generation: format(r.eval_duration_ns === null ? null : r.eval_duration_ns / 1e9, " s"),
        after_status: a ? AFTER[a.status] : "Aucun relevé exploitable",
        size: a ? memory(a.size_bytes) : "Inconnu",
        vram: a ? memory(a.vram_bytes) : "Inconnu",
        observed: Boolean(a && a.status === "observed"),
        details: JSON.stringify(report, null, 2),
    };
}

function bindReceipt(document) {
    const input = document.getElementById("receipt-file");
    const error = document.getElementById("receipt-error");
    const result = document.getElementById("receipt-result");
    let selection = 0;
    function display(text) {
        let raw;
        try {
            raw = JSON.parse(text.replace(/^\uFEFF/, ""));
        } catch {
            throw new Error("Fichier JSON invalide.");
        }
        const values = present(projectReceipt(raw));
        for (const [key, value] of Object.entries(values)) {
            if (key !== "observed") {
                document.getElementById("receipt-" + key).textContent = value;
            }
        }
        document.getElementById("receipt-memory").hidden = !values.observed;
        document.getElementById("receipt-technical").open = false;
        result.hidden = false;
    }
    function showError(exc) {
        error.textContent = exc instanceof Error ? exc.message : "Lecture du reçu impossible.";
    }
    const initial = document.getElementById("receipt-initial")?.textContent;
    if (initial) {
        try {
            display(initial);
        } catch (exc) {
            showError(exc);
        }
    }
    input.addEventListener("change", async () => {
        const id = ++selection;
        result.hidden = true;
        error.textContent = "";
        document.getElementById("receipt-details").textContent = "";
        const file = input.files[0];
        if (!file) return;
        try {
            if (file.size > LIMIT) throw new Error("Reçu trop volumineux (64 Kio maximum).");
            const text = await file.text();
            if (id !== selection) return;
            display(text);
        } catch (exc) {
            if (id === selection) showError(exc);
        }
    });
}

if (typeof document !== "undefined") bindReceipt(document);
if (typeof module !== "undefined" && module.exports) {
    module.exports = {projectReceipt, present, bindReceipt};
}
