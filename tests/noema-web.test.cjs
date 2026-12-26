"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");

const ui = require("../src/noema/web/index.js");

function memoryStorage() {
  const values = new Map();
  return {
    getItem(key) {
      return values.has(key) ? values.get(key) : null;
    },
    setItem(key, value) {
      values.set(key, String(value));
    },
  };
}

test("provider and model initials are stable and readable", () => {
  assert.equal(ui.initials("Ollama"), "OL");
  assert.equal(ui.initials("llama.cpp"), "LC");
  assert.equal(ui.initials("qwen3:4b"), "QW");
  assert.equal(ui.initials("smollm2:360m"), "SM");
  assert.equal(ui.initials("llama3.2:3b"), "L2");
  assert.equal(ui.initials(""), "?");
});

test("stable tone class is deterministic and bounded", () => {
  const first = ui.toneClass("ollama");
  const second = ui.toneClass("ollama");
  assert.equal(first, second);
  assert.match(first, /^tone-[0-4]$/);
});

test("stale provider filters normalize to all while valid filters are preserved", () => {
  const providers = ["ollama", "llamacpp"];
  assert.equal(ui.normalizeProviderFilter("ollama", providers), "ollama");
  assert.equal(ui.normalizeProviderFilter("llamacpp", providers), "llamacpp");
  assert.equal(ui.normalizeProviderFilter("stale-provider", providers), "all");
  assert.equal(ui.normalizeProviderFilter("", providers), "all");
  assert.equal(ui.normalizeProviderFilter("all", providers), "all");
  assert.equal(ui.normalizeProviderFilter(null, providers), "all");
  assert.equal(ui.normalizeProviderFilter("ollama", []), "all");
});

test("provider anchors resolve to the models view with the anchor", () => {
  assert.deepEqual(ui.viewForHash("#provider-ollama", "global"), {
    view: "models",
    anchor: "provider-ollama",
  });
  assert.deepEqual(ui.viewForHash("#view-models", "global"), {
    view: "models",
    anchor: null,
  });
  assert.deepEqual(ui.viewForHash("#view-global", "models"), {
    view: "global",
    anchor: null,
  });
  assert.deepEqual(ui.viewForHash("", "models"), { view: "models", anchor: null });
  assert.deepEqual(ui.viewForHash("", null), { view: "global", anchor: null });
});

test("presentation state round-trips through local storage", () => {
  const storage = memoryStorage();
  const state = {
    view: "models",
    providerFilter: "ollama",
    search: "qwen",
    installValues: { ollama: "qwen3:4b" },
    focus: { id: "model-search", start: 2, end: 4 },
  };

  ui.savePresentationState(storage, state);

  assert.deepEqual(ui.loadPresentationState(storage), state);
});

test("invalid or absent presentation state falls back to defaults", () => {
  const storage = memoryStorage();
  assert.deepEqual(ui.loadPresentationState(storage), {
    view: "global",
    providerFilter: "all",
    search: "",
    installValues: {},
    focus: null,
  });
  storage.setItem("noema-ui-presentation-v1", "{invalid json");
  assert.deepEqual(ui.loadPresentationState(storage), {
    view: "global",
    providerFilter: "all",
    search: "",
    installValues: {},
    focus: null,
  });
});

test("presentation state sanitizes unknown fields", () => {
  const storage = memoryStorage();
  storage.setItem(
    "noema-ui-presentation-v1",
    JSON.stringify({
      view: "unknown",
      providerFilter: "",
      search: 42,
      installValues: { ollama: "qwen3:4b", bad: 1 },
      focus: { id: "model-search" },
    })
  );

  assert.deepEqual(ui.loadPresentationState(storage), {
    view: "global",
    providerFilter: "all",
    search: "",
    installValues: { ollama: "qwen3:4b" },
    focus: { id: "model-search" },
  });
});
