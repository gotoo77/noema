"use strict";

/*
 * Reproducible local browser recipe for the NOEMA web shell.
 * Usage: node tests/web_ui_browser_check.cjs <rendered-html-or-url>
 * Requires Node 22+ (global WebSocket) and a local Chrome/Chromium.
 * It never contacts an inference provider and uses a temporary Chrome profile.
 */

const assert = require("node:assert/strict");
const fs = require("node:fs");
const net = require("node:net");
const os = require("node:os");
const path = require("node:path");
const { spawn, spawnSync } = require("node:child_process");

const CHROME_CANDIDATES = [
  process.env.NOEMA_CHROME,
  process.env.CHROME_PATH,
  "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
  "C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe",
  "/usr/bin/google-chrome",
  "/usr/bin/chromium",
  "/usr/bin/chromium-browser",
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
];

function findChrome() {
  const chrome = CHROME_CANDIDATES.find((candidate) => candidate && fs.existsSync(candidate));
  if (!chrome) throw new Error("Local Chrome/Chromium not found; set NOEMA_CHROME.");
  return chrome;
}

function freePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.listen(0, "127.0.0.1", () => {
      const address = server.address();
      const port = typeof address === "object" && address ? address.port : 0;
      server.close(() => resolve(port));
    });
    server.on("error", reject);
  });
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function openBrowser(chrome, url, { noJs = false } = {}) {
  const port = await freePort();
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), "noema-ui-check-"));
  const args = [
    "--headless=new",
    "--disable-gpu",
    "--no-first-run",
    "--window-size=1440,1000",
    `--remote-debugging-port=${port}`,
    `--user-data-dir=${profile}`,
    noJs ? "about:blank" : url,
  ];
  const proc = spawn(chrome, args, { stdio: "ignore" });
  let pages = null;
  for (let attempt = 0; attempt < 60; attempt += 1) {
    try {
      const response = await fetch(`http://127.0.0.1:${port}/json/list`);
      pages = await response.json();
      if (Array.isArray(pages) && pages.some((item) => item.type === "page")) break;
    } catch (error) {
      // Chrome is still starting.
    }
    await sleep(100);
  }
  if (!pages) throw new Error("Chrome DevTools endpoint did not start.");
  const page = pages.find((item) => item.type === "page");
  const ws = new WebSocket(page.webSocketDebuggerUrl);
  let nextId = 1;
  const pending = new Map();
  ws.onmessage = (event) => {
    const msg = JSON.parse(event.data);
    if (msg.id && pending.has(msg.id)) {
      pending.get(msg.id)(msg);
      pending.delete(msg.id);
    }
  };
  await new Promise((resolve, reject) => {
    ws.onopen = resolve;
    ws.onerror = reject;
  });
  const send = (method, params = {}) =>
    new Promise((resolve, reject) => {
      const id = nextId++;
      pending.set(id, (msg) => {
        if (msg.error) reject(new Error(JSON.stringify(msg.error)));
        else resolve(msg.result);
      });
      ws.send(JSON.stringify({ id, method, params }));
    });
  const evaluate = async (expression) => {
    const result = await send("Runtime.evaluate", {
      expression,
      returnByValue: true,
      awaitPromise: true,
    });
    if (result.exceptionDetails) throw new Error(JSON.stringify(result.exceptionDetails));
    return result.result.value;
  };
  if (noJs) {
    await send("Emulation.setScriptExecutionDisabled", { value: true });
    await send("Page.enable");
    await send("Page.navigate", { url });
  }
  await sleep(700);
  const close = () => {
    try {
      ws.close();
    } catch (error) {
      // Ignore WebSocket close errors during teardown.
    }
    if (process.platform === "win32") {
      spawnSync("taskkill", ["/PID", String(proc.pid), "/T", "/F"], { stdio: "ignore" });
    } else {
      proc.kill("SIGKILL");
    }
    try {
      fs.rmSync(profile, { recursive: true, force: true, maxRetries: 3, retryDelay: 100 });
    } catch (error) {
      // Windows may keep Chrome profile files briefly locked during teardown.
    }
  };
  return { send, evaluate, close };
}

async function main() {
  const target = process.argv[2];
  if (!target) {
    throw new Error("Usage: node tests/web_ui_browser_check.cjs <rendered-html-or-url>");
  }
  if (typeof WebSocket === "undefined") {
    throw new Error("Node 22+ with global WebSocket is required.");
  }
  const url = target.startsWith("http") ? target : "file:///" + path.resolve(target).replace(/\\/g, "/");
  const chrome = findChrome();
  const browser = await openBrowser(chrome, url);
  const { evaluate, send } = browser;
  const report = {};
  try {
    report.defaultView = await evaluate(`({
      globalDisplay: getComputedStyle(document.getElementById("view-global")).display,
      modelsDisplay: getComputedStyle(document.getElementById("view-models")).display,
      active: document.querySelector(".main-nav a[aria-current='page']")?.textContent.trim()
    })`);
    assert.equal(report.defaultView.globalDisplay, "block");
    assert.equal(report.defaultView.modelsDisplay, "none");
    assert.equal(report.defaultView.active, "Vue globale");

    report.singleProvider = await evaluate(`(() => {
      const filter = document.querySelector(".overview-panel")?.getAttribute("data-provider");
      const button = filter ? document.querySelector("[data-provider-filter='" + filter + "']") : null;
      if (!button) return null;
      button.click();
      const grid = document.querySelector(".overview-grid");
      const panel = document.querySelector(".overview-panel[data-provider='" + filter + "']");
      const result = {
        provider: filter,
        gridWidth: Math.round(grid.getBoundingClientRect().width),
        panelWidth: Math.round(panel.getBoundingClientRect().width),
        visiblePanels: Array.from(document.querySelectorAll(".overview-panel")).filter((p) => !p.hidden).length,
        isSingle: grid.classList.contains("is-single")
      };
      document.querySelector("[data-provider-filter='all']").click();
      return result;
    })()`);
    if (report.singleProvider) {
      assert.equal(report.singleProvider.visiblePanels, 1);
      assert.equal(report.singleProvider.isSingle, true);
      assert.ok(Math.abs(report.singleProvider.gridWidth - report.singleProvider.panelWidth) <= 2);
    }

    report.modelsView = await evaluate(`(() => {
      document.querySelector(".main-nav a[href='#view-models']").click();
      return {
        globalDisplay: getComputedStyle(document.getElementById("view-global")).display,
        modelsDisplay: getComputedStyle(document.getElementById("view-models")).display,
        hash: location.hash
      };
    })()`);
    assert.equal(report.modelsView.globalDisplay, "none");
    assert.equal(report.modelsView.modelsDisplay, "block");

    report.search = await evaluate(`(() => {
      const first = document.querySelector("#view-models article.model-card h4");
      const query = first ? first.textContent.slice(0, 4).toLowerCase() : "zzzz";
      const search = document.getElementById("model-search");
      search.value = query;
      search.dispatchEvent(new Event("input", { bubbles: true }));
      const cards = Array.from(document.querySelectorAll("#view-models article.model-card"));
      const visible = cards.filter((card) => !card.hidden).map((card) => card.querySelector("h4")?.textContent);
      return { query, visible };
    })()`);
    assert.ok(report.search.query.length >= 1);
    assert.ok(report.search.visible.length >= 1);
    report.search.visible.forEach((name) => {
      assert.equal(typeof name, "string");
      assert.ok(name.length > 0);
    });

    report.anchor = await evaluate(`(() => {
      const section = document.querySelector("#view-models section[id^='provider-']");
      const providerId = section.getAttribute("id").slice("provider-".length);
      location.hash = "#provider-" + providerId;
      return new Promise((resolve) => setTimeout(() => resolve({
        providerId,
        modelsDisplay: getComputedStyle(document.getElementById("view-models")).display,
        hash: location.hash
      }), 150));
    })()`);
    assert.equal(report.anchor.modelsDisplay, "block");

    report.dialog = await evaluate(`(async () => {
      document.querySelector(".main-nav a[href='#view-models']").click();
      const trigger = document.querySelector("form[action='/remove'] button");
      if (!trigger) return null;
      trigger.focus();
      trigger.click();
      const dialog = document.getElementById("confirm-remove");
      const during = document.activeElement.id;
      document.getElementById("confirm-cancel").click();
      await new Promise((resolve) => setTimeout(resolve, 60));
      return {
        during,
        closedAfterCancel: !dialog.open,
        focusReturnedAfterCancel: document.activeElement === trigger
      };
    })()`);
    if (report.dialog) {
      assert.equal(report.dialog.during, "confirm-cancel");
      assert.equal(report.dialog.closedAfterCancel, true);
      assert.equal(report.dialog.focusReturnedAfterCancel, true);
    }

    report.escape = await evaluate(`(async () => {
      const trigger = document.querySelector("form[action='/remove'] button");
      if (!trigger) return null;
      trigger.focus();
      trigger.click();
      const dialog = document.getElementById("confirm-remove");
      return { opened: dialog.open, active: document.activeElement.id };
    })()`);
    if (report.escape) {
      await send("Input.dispatchKeyEvent", { type: "keyDown", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27, nativeVirtualKeyCode: 27 });
      await send("Input.dispatchKeyEvent", { type: "keyUp", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27, nativeVirtualKeyCode: 27 });
      await sleep(80);
      report.escape.after = await evaluate(`({
        closed: !document.getElementById("confirm-remove").open,
        focusReturned: document.activeElement === document.querySelector("form[action='/remove'] button")
      })`);
      assert.equal(report.escape.after.closed, true);
      assert.equal(report.escape.after.focusReturned, true);
    }

    report.reducedMotion = await (async () => {
      await send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-reduced-motion", value: "reduce" }] });
      await sleep(80);
      return await evaluate(`({
        matches: matchMedia("(prefers-reduced-motion: reduce)").matches,
        transitionDuration: getComputedStyle(document.body).transitionDuration,
        animationDuration: getComputedStyle(document.body).animationDuration
      })`);
    })();
    assert.equal(report.reducedMotion.matches, true);
    assert.notEqual(report.reducedMotion.transitionDuration, "0s");
    assert.notEqual(report.reducedMotion.animationDuration, "0s");

    await evaluate(`sessionStorage.setItem("noema-ui-presentation-v1", JSON.stringify({
      view: "global",
      providerFilter: "stale-provider",
      search: "",
      installValues: {},
      focus: null
    }))`);
    await send("Page.reload", { ignoreCache: true });
    await sleep(700);
    report.staleProviderFilter = await evaluate(`({
      visiblePanels: Array.from(document.querySelectorAll(".overview-panel")).filter((p) => !p.hidden).length,
      totalPanels: document.querySelectorAll(".overview-panel").length,
      allPressed: document.querySelector("[data-provider-filter='all']")?.getAttribute("aria-pressed"),
      stored: sessionStorage.getItem("noema-ui-presentation-v1")
    })`);
    assert.equal(report.staleProviderFilter.visiblePanels, report.staleProviderFilter.totalPanels);
    assert.equal(report.staleProviderFilter.allPressed, "true");
    assert.ok(report.staleProviderFilter.stored.includes('"providerFilter":"all"'));

    report.f4HiddenFocus = await evaluate(`(async () => {
      sessionStorage.setItem("noema-ui-presentation-v1", JSON.stringify({
        view: "global",
        providerFilter: "all",
        search: "",
        installValues: {},
        focus: { id: "model-search", start: 0, end: 0 }
      }));
      location.hash = "#view-global";
      return new Promise((resolve) => setTimeout(() => resolve({
        modelsDisplay: getComputedStyle(document.getElementById("view-models")).display,
        activeId: document.activeElement.id
      }), 150));
    })()`);
    assert.equal(report.f4HiddenFocus.modelsDisplay, "none");
    assert.notEqual(report.f4HiddenFocus.activeId, "model-search");

    report.responsive = [];
    for (const [width, height] of [[1920, 1080], [2560, 1440], [390, 844]]) {
      await send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: width < 500 });
      await sleep(80);
      const measure = await evaluate(`({
        innerWidth,
        scrollWidth: document.documentElement.scrollWidth,
        bodyScrollWidth: document.body.scrollWidth
      })`);
      assert.ok(measure.scrollWidth <= measure.innerWidth);
      assert.ok(measure.bodyScrollWidth <= measure.innerWidth);
      report.responsive.push({ width, height, ...measure });
    }

    report.persistence = await evaluate(`(async () => {
      document.querySelector(".main-nav a[href='#view-models']").click();
      const search = document.getElementById("model-search");
      search.value = "smollm";
      search.dispatchEvent(new Event("input", { bubbles: true }));
      const install = document.querySelector("form[action='/install'] input[name='model_id']");
      if (install) {
        install.value = "qwen3:4b";
        install.dispatchEvent(new Event("input", { bubbles: true }));
      }
      search.focus();
      const filter = document.querySelector("[data-provider-filter='ollama']");
      if (filter) filter.click();
      return { stored: sessionStorage.getItem("noema-ui-presentation-v1") };
    })()`);
    await send("Page.enable");
    await send("Page.reload", { ignoreCache: true });
    await sleep(700);
    report.afterReload = await evaluate(`({
      modelsDisplay: getComputedStyle(document.getElementById("view-models")).display,
      searchValue: document.getElementById("model-search").value,
      installValue: document.querySelector("form[action='/install'] input[name='model_id']")?.value,
      focusedId: document.activeElement.id,
      filterPressed: document.querySelector("[data-provider-filter='ollama']")?.getAttribute("aria-pressed")
    })`);
    assert.equal(report.afterReload.modelsDisplay, "block");
    assert.equal(report.afterReload.searchValue, "smollm");
    assert.equal(report.afterReload.installValue, "qwen3:4b");
    assert.equal(report.afterReload.focusedId, "model-search");
  } finally {
    browser.close();
  }

  const noJsBrowser = await openBrowser(chrome, url, { noJs: true });
  try {
    report.noJs = await noJsBrowser.evaluate(`(() => {
      const checkbox = document.querySelector(".nojs-confirm input[type='checkbox']");
      const form = checkbox ? checkbox.closest("form") : null;
      const before = form ? form.checkValidity() : null;
      if (checkbox) checkbox.checked = true;
      const after = form ? form.checkValidity() : null;
      if (checkbox) checkbox.checked = false;
      return {
        htmlClass: document.documentElement.className,
        globalDisplay: getComputedStyle(document.getElementById("view-global")).display,
        modelsDisplay: getComputedStyle(document.getElementById("view-models")).display,
        requiredConfirm: checkbox ? checkbox.required : null,
        formValidBeforeCheck: before,
        formValidAfterCheck: after
      };
    })()`);
    assert.equal(report.noJs.htmlClass.includes("js"), false);
    assert.equal(report.noJs.modelsDisplay, "block");
    assert.equal(report.noJs.requiredConfirm, true);
    assert.equal(report.noJs.formValidBeforeCheck, false);
    assert.equal(report.noJs.formValidAfterCheck, true);
  } finally {
    noJsBrowser.close();
  }

  console.log(JSON.stringify(report, null, 2));
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
