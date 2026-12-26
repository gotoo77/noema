"use strict";

const STORAGE_KEY = "noema-ui-presentation-v1";

function defaultState() {
  return {
    view: "global",
    providerFilter: "all",
    search: "",
    installValues: {},
    focus: null,
  };
}

function getStorage(windowObject) {
  try {
    return windowObject && windowObject.sessionStorage ? windowObject.sessionStorage : null;
  } catch (error) {
    return null;
  }
}

function loadPresentationState(storage) {
  if (!storage) return defaultState();
  try {
    const raw = storage.getItem(STORAGE_KEY);
    if (!raw) return defaultState();
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object") return defaultState();
    const state = defaultState();
    if (parsed.view === "global" || parsed.view === "models") state.view = parsed.view;
    if (typeof parsed.providerFilter === "string" && parsed.providerFilter) {
      state.providerFilter = parsed.providerFilter;
    }
    if (typeof parsed.search === "string") state.search = parsed.search;
    if (parsed.installValues && typeof parsed.installValues === "object") {
      for (const [key, value] of Object.entries(parsed.installValues)) {
        if (typeof value === "string") state.installValues[key] = value;
      }
    }
    if (parsed.focus && typeof parsed.focus === "object") state.focus = parsed.focus;
    return state;
  } catch (error) {
    return defaultState();
  }
}

function savePresentationState(storage, state) {
  if (!storage) return;
  try {
    storage.setItem(STORAGE_KEY, JSON.stringify(state));
  } catch (error) {
    // Presentation continuity is best effort; the app remains usable without storage.
  }
}

function initials(value) {
  const text = String(value || "").split(":", 1)[0];
  const parts = text.split(/[^A-Za-z0-9]+/).filter(Boolean);
  if (parts.length >= 2) {
    return (parts[0][0] + parts[1][0]).toUpperCase();
  }
  const compact = parts.join("");
  return (compact.slice(0, 2) || "?").toUpperCase();
}

function toneClass(value) {
  let hash = 0;
  for (const char of String(value || "")) {
    hash = (hash * 31 + char.codePointAt(0)) >>> 0;
  }
  return `tone-${hash % 5}`;
}

function normalizeProviderFilter(providerFilter, availableProviderIds) {
  if (
    typeof providerFilter !== "string" ||
    !providerFilter ||
    providerFilter === "all"
  ) {
    return "all";
  }
  return Array.isArray(availableProviderIds) && availableProviderIds.includes(providerFilter)
    ? providerFilter
    : "all";
}

function viewForHash(hash, storedView) {
  const value = String(hash || "");
  if (value === "#view-models" || value === "#models") {
    return { view: "models", anchor: null };
  }
  if (value.startsWith("#provider-")) {
    return { view: "models", anchor: value.slice(1) };
  }
  if (value === "#view-global") {
    return { view: "global", anchor: null };
  }
  return { view: storedView === "models" ? "models" : "global", anchor: null };
}

function bindIndex(documentObject, windowObject) {
  const storage = getStorage(windowObject);
  const saved = loadPresentationState(storage);
  const globalView = documentObject.getElementById("view-global");
  const modelsView = documentObject.getElementById("view-models");
  const navLinks = Array.from(documentObject.querySelectorAll(".main-nav a"));
  const filterButtons = Array.from(documentObject.querySelectorAll("[data-provider-filter]"));
  const overviewPanels = Array.from(documentObject.querySelectorAll(".overview-panel"));
  const overviewGrid = documentObject.querySelector(".overview-grid");
  const search = documentObject.getElementById("model-search");
  const dialog = documentObject.getElementById("confirm-remove");
  const pending = { form: null, trigger: null, restoreFocus: true };
  const availableProviderIds = filterButtons.map(
    (button) => button.getAttribute("data-provider-filter") || ""
  );
  let currentView = saved.view;
  let currentProviderFilter = normalizeProviderFilter(
    saved.providerFilter,
    availableProviderIds
  );

  function installForms() {
    return Array.from(documentObject.querySelectorAll("form[action='/install']"));
  }

  function providerIdForForm(form) {
    const field = form.querySelector("input[name='provider_id']");
    return field ? field.value : "";
  }

  function focusState() {
    const element = documentObject.activeElement;
    if (!element) return null;
    if (element.id === "model-search") {
      return {
        id: "model-search",
        start: element.selectionStart,
        end: element.selectionEnd,
      };
    }
    if (element.matches && element.matches("[data-provider-filter]")) {
      return {
        id: "provider-filter",
        value: element.getAttribute("data-provider-filter"),
      };
    }
    const form = element.closest ? element.closest("form[action='/install']") : null;
    if (form && element.name === "model_id") {
      return {
        id: "install",
        provider: providerIdForForm(form),
        start: element.selectionStart,
        end: element.selectionEnd,
      };
    }
    return null;
  }

  function snapshotState() {
    const installValues = {};
    installForms().forEach((form) => {
      const providerId = providerIdForForm(form);
      const field = form.querySelector("input[name='model_id']");
      if (providerId && field && field.value) installValues[providerId] = field.value;
    });
    let providerFilter = currentProviderFilter;
    if (
      providerFilter !== "all" &&
      !filterButtons.some(
        (button) => button.getAttribute("data-provider-filter") === providerFilter
      )
    ) {
      providerFilter = "all";
    }
    return {
      view: currentView,
      providerFilter,
      search: search ? search.value : "",
      installValues,
      focus: focusState(),
    };
  }

  function persist() {
    savePresentationState(storage, snapshotState());
  }

  function showView(view) {
    currentView = view === "models" ? "models" : "global";
    if (globalView) globalView.classList.toggle("is-hidden", currentView === "models");
    if (modelsView) modelsView.classList.toggle("is-hidden", currentView !== "models");
    navLinks.forEach((link) => {
      const href = link.getAttribute("href") || "";
      const isModels = href.endsWith("#view-models");
      const isGlobal = href.endsWith("#view-global");
      const active = currentView === "models" ? isModels : isGlobal;
      if (active) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    });
  }

  function applyProviderFilter(target) {
    currentProviderFilter = target || "all";
    filterButtons.forEach((button) => {
      const active = button.getAttribute("data-provider-filter") === currentProviderFilter;
      button.setAttribute("aria-pressed", active ? "true" : "false");
      button.classList.toggle("is-active", active);
    });
    let visible = 0;
    overviewPanels.forEach((panel) => {
      const show =
        currentProviderFilter === "all" ||
        panel.getAttribute("data-provider") === currentProviderFilter;
      panel.hidden = !show;
      if (show) visible += 1;
    });
    if (overviewGrid) {
      overviewGrid.classList.toggle("is-single", currentProviderFilter !== "all" && visible === 1);
    }
  }

  function applySearch() {
    if (!search) return;
    const query = (search.value || "").trim().toLowerCase();
    documentObject.querySelectorAll("#view-models section[id^='provider-']").forEach((section) => {
      const cards = Array.from(section.querySelectorAll("article.model-card"));
      let visibleCards = 0;
      cards.forEach((card) => {
        const match = !query || card.textContent.toLowerCase().includes(query);
        card.hidden = !match;
        if (match) visibleCards += 1;
      });
      const header = section.querySelector(".provider-head");
      const providerText = (header ? header.textContent : section.textContent).toLowerCase();
      const providerMatches = !query || providerText.includes(query) || visibleCards > 0;
      section.hidden = !providerMatches;
    });
  }

  function restoreInstallValues(values) {
    installForms().forEach((form) => {
      const providerId = providerIdForForm(form);
      const field = form.querySelector("input[name='model_id']");
      if (field && typeof values[providerId] === "string") field.value = values[providerId];
    });
  }

  function restoreFocus(focus) {
    if (!focus) return;
    let target = null;
    if (focus.id === "model-search") {
      target = search;
    } else if (focus.id === "provider-filter") {
      target =
        filterButtons.find(
          (button) => button.getAttribute("data-provider-filter") === focus.value
        ) || null;
    } else if (focus.id === "install") {
      const form = installForms().find((item) => providerIdForForm(item) === focus.provider);
      target = form ? form.querySelector("input[name='model_id']") : null;
    }
    if (!target || (target.closest && target.closest("[hidden], .is-hidden"))) return;
    target.focus();
    if (
      typeof focus.start === "number" &&
      typeof target.setSelectionRange === "function"
    ) {
      try {
        target.setSelectionRange(focus.start, typeof focus.end === "number" ? focus.end : focus.start);
      } catch (error) {
        // Some input types do not support selection ranges.
      }
    }
  }

  navLinks.forEach((link) => {
    const href = link.getAttribute("href") || "";
    if (!href.startsWith("#view-")) return;
    link.addEventListener("click", (event) => {
      event.preventDefault();
      const view = href.endsWith("#view-models") ? "models" : "global";
      if (windowObject.history && windowObject.history.replaceState) {
        // Tabs replace the current entry: no intermediate Back/Forward entry.
        windowObject.history.replaceState(null, "", view === "models" ? "#view-models" : "#view-global");
      }
      showView(view);
      persist();
    });
  });

  windowObject.addEventListener("hashchange", () => {
    const resolved = viewForHash(windowObject.location.hash || "", currentView);
    showView(resolved.view);
    if (resolved.anchor) {
      const target = documentObject.getElementById(resolved.anchor);
      if (target) target.scrollIntoView();
    }
    persist();
  });

  filterButtons.forEach((button) => {
    button.addEventListener("click", () => {
      applyProviderFilter(button.getAttribute("data-provider-filter") || "all");
      persist();
    });
  });

  if (search) {
    search.addEventListener("input", () => {
      applySearch();
      persist();
    });
  }

  documentObject.querySelectorAll("form[action='/install'] input[name='model_id']").forEach((field) => {
    field.addEventListener("input", persist);
  });

  documentObject.addEventListener("focusin", (event) => {
    if (
      event.target &&
      (event.target.id === "model-search" ||
        event.target.name === "model_id" ||
        (event.target.matches && event.target.matches("[data-provider-filter]")))
    ) {
      persist();
    }
  });

  const nojsLabels = Array.from(documentObject.querySelectorAll("form[action='/remove'] .nojs-confirm"));
  nojsLabels.forEach((label) => {
    const checkbox = label.querySelector("input[type='checkbox']");
    if (checkbox) checkbox.required = false;
    label.hidden = true;
  });

  documentObject.querySelectorAll("form[action='/remove']").forEach((form) => {
    form.addEventListener("submit", (event) => {
      if (form.getAttribute("data-confirmed") === "1") return;
      event.preventDefault();
      pending.form = form;
      pending.trigger = event.submitter || documentObject.activeElement;
      pending.restoreFocus = true;
      const dialogText = documentObject.getElementById("confirm-text");
      if (dialogText) {
        dialogText.textContent =
          "Confirmer le retrait de ce modèle via le serveur local ?";
      }
      if (dialog && typeof dialog.showModal === "function") {
        dialog.showModal();
        const cancel = documentObject.getElementById("confirm-cancel");
        if (cancel) cancel.focus();
      }
    });
  });

  function restoreTriggerFocus() {
    const trigger = pending.trigger;
    const restoreFocus = pending.restoreFocus;
    pending.form = null;
    pending.trigger = null;
    pending.restoreFocus = true;
    if (restoreFocus && trigger && typeof trigger.focus === "function") {
      trigger.focus();
    }
  }

  const cancel = documentObject.getElementById("confirm-cancel");
  if (cancel) {
    cancel.addEventListener("click", () => {
      if (dialog) dialog.close();
      restoreTriggerFocus();
    });
  }
  const ok = documentObject.getElementById("confirm-ok");
  if (ok) {
    ok.addEventListener("click", () => {
      const form = pending.form;
      pending.form = null;
      pending.restoreFocus = false;
      if (dialog) dialog.close();
      if (form) {
        form.setAttribute("data-confirmed", "1");
        persist();
        form.submit();
      }
    });
  }
  if (dialog) {
    dialog.addEventListener("cancel", (event) => {
      event.preventDefault();
      if (dialog.open) dialog.close();
      restoreTriggerFocus();
    });
    dialog.addEventListener("close", restoreTriggerFocus);
  }

  applyProviderFilter(currentProviderFilter);
  if (search) search.value = saved.search || "";
  applySearch();
  restoreInstallValues(saved.installValues || {});
  const resolved = viewForHash(windowObject.location.hash || "", saved.view);
  showView(resolved.view);
  if (resolved.anchor) {
    const target = documentObject.getElementById(resolved.anchor);
    if (target) target.scrollIntoView();
  }
  restoreFocus(saved.focus);
  persist();
}

if (typeof document !== "undefined") {
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", () => bindIndex(document, window));
  } else {
    bindIndex(document, window);
  }
}
if (typeof module !== "undefined" && module.exports) {
  module.exports = {
    initials,
    toneClass,
    normalizeProviderFilter,
    viewForHash,
    loadPresentationState,
    savePresentationState,
  };
}
