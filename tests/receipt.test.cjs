"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const {projectReceipt, present, bindReceipt} = require("../src/noema/web/receipt.js");

function fixture() {
    return {
        schema: "probe.execution-receipt.v1",
        request: {
            source: "/api/generate",
            requested_model: "gemma3:4b",
            reported_model: "gemma3:4b",
            status: "complete",
            started_at: "2026-12-13T21:42:17.629499+00:00",
            ended_at: "2026-12-13T21:43:17.787646+00:00",
            client_duration_s: 60.154710499999965,
            eval_count: 513,
            eval_duration_ns: 53985188000,
            total_duration_ns: 60122670600,
            generation_tps: 9.502606529776278,
        },
        observed_after: {
            source: "/api/ps",
            status: "observed",
            request_link: "not_established",
            model: "gemma3:4b",
            digest: "68ceab7e468a31c988b44d5a4984a0e21f58c4f7158c6ce29c1804babac38df7",
            size_bytes: 2888784936,
            vram_bytes: 0,
            checked_at: "2026-12-13T21:43:17.788682+00:00",
        },
        placement_during_request: "unknown",
        cause: "unknown",
    };
}

test("BMAX receipt projects real metrics deterministically", () => {
    const report = projectReceipt(fixture());
    assert.deepEqual(report, projectReceipt(fixture()));
    assert.equal(report.request.eval_count, 513);
    assert.ok(Math.abs(report.request.generation_tps - 9.502606529776278) < 1e-10);
    assert.equal(present(report).rate, "9,5 t/s");
    assert.equal(present(report).vram, "0 Mio");
    assert.equal(present(report).client, "60,15 s");
    assert.equal(report.observed_after.request_link, "not_established");
    assert.equal(report.placement_during_request, "unknown");
    assert.equal(report.cause, "unknown");
});

test("claimed cause, placement, link and speed cannot raise confidence", () => {
    const raw = fixture();
    raw.request.generation_tps = 9999;
    raw.placement_during_request = "GPU";
    raw.cause = "confirmed";
    raw.observed_after.request_link = "confirmed";
    raw.observed_after.digest = "a".repeat(64);
    raw.instance_id = "same-port-same-version";
    const report = projectReceipt(raw);
    assert.equal(report.cause, "unknown");
    assert.equal(report.placement_during_request, "unknown");
    assert.equal(report.observed_after.request_link, "not_established");
    assert.equal(report.observed_after.digest, "a".repeat(64));
    assert.ok(report.request.generation_tps < 10);
    assert.equal(report.instance_id, undefined);
});

test("different name or earlier timestamp cannot supply an after observation", () => {
    for (const patch of [
        {model: "another:latest"},
        {checked_at: "2026-12-13T21:42:17Z"},
        {status: ["observed"]},
    ]) {
        const raw = fixture();
        Object.assign(raw.observed_after, patch);
        const report = projectReceipt(raw);
        assert.equal(report.observed_after, null);
        assert.equal(report.request.eval_count, 513);
    }
});

test("unloaded or unavailable model preserves execution metrics", () => {
    for (const status of ["no_matching_model", "unavailable", "ambiguous"]) {
        const raw = fixture();
        raw.observed_after.status = status;
        const report = projectReceipt(raw);
        assert.equal(report.observed_after.status, status);
        assert.equal(report.observed_after.vram_bytes, undefined);
        assert.equal(report.request.eval_count, 513);
        assert.equal(present(report).observed, false);
    }
});

test("incomplete or interrupted execution has no final metrics", () => {
    for (const status of ["incomplete", "interrupted", "failed"]) {
        const raw = fixture();
        raw.request.status = status;
        const report = projectReceipt(raw);
        assert.equal(report.request.eval_count, null);
        assert.equal(report.request.generation_tps, null);
        assert.equal(report.observed_after, null);
        assert.equal(report.request.client_duration_s, raw.request.client_duration_s);
    }
});

test("missing reported model never substitutes requested identity", () => {
    const raw = fixture();
    raw.request.reported_model = null;
    const report = projectReceipt(raw);
    assert.equal(report.request.reported_model, null);
    assert.equal(report.observed_after, null);
    assert.match(present(report).model, /demandé, non confirmé/);
});

test("invalid metrics and memory are unknown rather than zero", () => {
    const raw = fixture();
    raw.request.eval_count = true;
    raw.request.eval_duration_ns = -1;
    raw.request.total_duration_ns = Infinity;
    raw.observed_after.vram_bytes = "0";
    raw.observed_after.size_bytes = -1;
    const report = projectReceipt(raw);
    assert.equal(report.request.generation_tps, null);
    assert.equal(report.request.total_duration_ns, null);
    assert.equal(report.observed_after.vram_bytes, null);
    assert.equal(report.observed_after.size_bytes, null);
    assert.equal(present(report).vram, "Inconnu");
});

test("private extras do not enter projection or displayed details", () => {
    const raw = fixture();
    raw.request.prompt = "PRIVATE";
    raw.request.response = "PRIVATE";
    raw.observed_after.log = "PRIVATE";
    raw.authorization = "PRIVATE";
    assert.ok(!present(projectReceipt(raw)).details.includes("PRIVATE"));
});

test("invalid structure is rejected", () => {
    assert.throws(() => projectReceipt(null));
    assert.throws(() => projectReceipt({schema: "other", request: {}}));
    for (const patch of [
        {source: "/api/chat"},
        {status: ["complete"]},
        {status: "constructor"},
        {started_at: "2026-12-13T22:42:17"},
        {ended_at: "2026-12-12T21:43:17Z"},
    ]) {
        const raw = fixture();
        Object.assign(raw.request, patch);
        assert.throws(() => projectReceipt(raw));
    }
});

function mockDom(initial = "") {
    const nodes = new Map();
    const document = {
        getElementById(id) {
            if (!nodes.has(id)) nodes.set(id, {textContent: "", hidden: false});
            return nodes.get(id);
        },
    };
    const input = document.getElementById("receipt-file");
    let change;
    input.addEventListener = (event, handler) => {
        assert.equal(event, "change");
        change = handler;
    };
    document.getElementById("receipt-initial").textContent = initial;
    bindReceipt(document);
    return {
        node: id => document.getElementById("receipt-" + id),
        select: file => {
            input.files = file ? [file] : [];
            return change();
        },
    };
}

test("local file selection displays text and clears previous result on error", async () => {
    const ui = mockDom();
    const raw = fixture();
    raw.request.reported_model = "<script>alert(1)</script>";
    raw.observed_after.model = raw.request.reported_model;
    await ui.select({size: 123, text: async () => JSON.stringify(raw)});
    assert.equal(ui.node("model").textContent, raw.request.reported_model);
    assert.equal(ui.node("result").hidden, false);
    assert.equal(ui.node("technical").open, false);
    await ui.select({size: 1, text: async () => "{"});
    assert.equal(ui.node("result").hidden, true);
    assert.equal(ui.node("details").textContent, "");
    assert.match(ui.node("error").textContent, /JSON invalide/);
    await ui.select({size: 65537, text: async () => assert.fail("must not read")});
    assert.match(ui.node("error").textContent, /volumineux/);
});

test("slower earlier file cannot replace more recent selection", async () => {
    const ui = mockDom();
    let resolve;
    const first = ui.select({size: 1, text: () => new Promise(r => { resolve = r; })});
    await ui.select({size: 1, text: async () => "{"});
    resolve(JSON.stringify(fixture()));
    await first;
    assert.equal(ui.node("result").hidden, true);
    assert.match(ui.node("error").textContent, /JSON invalide/);
});

test("shared receipt uses the same projection without choosing a file", () => {
    const raw = fixture();
    raw.request.prompt = "PRIVATE";
    const ui = mockDom(JSON.stringify(raw));
    assert.equal(ui.node("model").textContent, "gemma3:4b");
    assert.equal(ui.node("rate").textContent, "9,5 t/s");
    assert.equal(ui.node("result").hidden, false);
    assert.ok(ui.node("ended").textContent.includes("2026"));
    assert.ok(!ui.node("details").textContent.includes("PRIVATE"));
});
