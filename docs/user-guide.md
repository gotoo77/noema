# NOEMA User Guide

This guide covers only features that exist in the current code. Future
ambitions are listed separately at the end.

## Installation and startup

NOEMA requires Python 3.11 or newer.

As a library:

```bash
uv add noema
```

For local development:

```bash
uv sync --extra dev
```

Start the Noema Resource Manager web interface:

```bash
uv run noema-models
```

or, without the entry point:

```bash
uv run python -m noema.web.app
```

Options:

```text
--host HOST                  default 127.0.0.1
--port PORT                  default 8765
--ollama-host OLLAMA_HOST    default http://127.0.0.1:11434
--llamacpp-host LLAMACPP_HOST
                               default http://127.0.0.1:9931
--diagnostic-history PATH    selected historical JSON (requires --host 127.0.0.1)
--diagnostic-log PATH        selected UTF-8 startup excerpt
```

Then open <http://127.0.0.1:8765/>.

## Model management

The home page (`/`) renders every registered provider simultaneously, with a
provider anchor navigation and a separate section per provider. `noema-models`
registers `OllamaModelProvider` first and `LlamaCppModelProvider` second. Each
provider section is observed independently: status, capabilities, inventory and
only the actions actually supported.

- For Ollama (`--ollama-host`), the install form (`POST /install`) starts
  `ollama pull` for a model name and remove actions (`POST /remove`) start
  `ollama rm`. Operation status, progress and readable errors are shown for the
  last operation.
- For llama.cpp (`--llamacpp-host`, default `http://127.0.0.1:9931`), the
  single-model server is observed read-only: no install form and no remove
  action are rendered because `model_installation` and `model_removal` are
  `UNSUPPORTED`.
- Installation and removal forms are rendered only when the corresponding
  capability is `SUPPORTED`. Both `UNSUPPORTED` and `UNKNOWN` hide the form,
  and direct `POST /install` or `POST /remove` requests are still rejected by
  `ModelManager` with `unsupported_operation`.
- `/diagnostics` keeps the Ollama-specific diagnostic view. Providers without a
  diagnostic snapshot, including llama.cpp, display
  `Diagnostic non disponible pour ce fournisseur.`

Operations run in a background thread and their state is kept in memory. The
Ollama provider must be reachable at the configured `--ollama-host` and the
llama.cpp provider at the configured `--llamacpp-host`.

The web interface uses the NOEMA Precision Control shell with four spaces:
`Vue globale` (default provider supervision cockpit), `Modèles` (dense inventory,
local search and model management), `Diagnostics` and `Reçus PROBE`. Provider
selection and model filtering are local actions that do not query providers.

- The `Modèles` view and the essential management forms remain reachable without
  JavaScript. With JavaScript disabled, a removal requires ticking an explicit
  confirmation checkbox before the existing `POST /remove` form can be submitted;
  with JavaScript enabled, the modal confirmation is used instead.
  Historical `#provider-<id>` anchors open the `Modèles` view and reach the
  provider.
- Presentation state (selected view, provider filter, search, current install
  input and relevant focus) is kept in local `sessionStorage` across refreshes
  and returns from mutations. A remembered provider filter that no longer
  matches any configured provider is normalized back to `Tous` before the first
  render. It never re-executes a mutation or reopens a confirmation dialog
  automatically.
- Switching between `Vue globale` and `Modèles` replaces the current history
  entry (`history.replaceState`): tabs do not create intermediate browser
  Back/Forward entries. Direct `#view-models` / `#view-global` /
  `#provider-<id>` hashes still take priority over the remembered view.
- A missing metadata field is omitted, a partial model count is never presented
  as an exhaustive total, and a status timestamp (`Statut observé à ...`) is
  shown only when the status observation completed without error. Inventories
  do not inherit the status timestamp.
- Model sizes and provider storage values are labelled as provider-declared
  sizes; they are not a measurement of physical disk or VRAM usage.
- The offline Lucide icon subset is vendored from the Studio heritage with its
  ISC notice in `src/noema/web/LICENSE-lucide.txt` (no CDN or runtime download).

The web observation bounds and HTTP concurrency cap described below are
unchanged.

`POST /install` and `POST /remove` only accept same-machine browser forms: the
server must be bound to `127.0.0.1`, the client must be loopback, `Host` must
be `127.0.0.1:<port>`, `Origin` must be `http://127.0.0.1:<port>`,
`Sec-Fetch-Site` must be `same-origin`, and the form must contain the
per-process CSRF token rendered in the page. Requests with missing, duplicated
or contradictory headers (including any `Transfer-Encoding` header), an absent
or invalid token, a non-form content type, or a body larger than 4 KiB are
rejected before any mutation. This protects
against cross-origin browser requests to the local interface; it is not general
authentication and does not defend against a local process that can read the
page or connect directly to the port.

### Web multi-provider field qualification (Q01)

Manual qualification outside CI on Windows native with Python 3.13.9, Ollama
0.40.26 and llama.cpp b13368 (CUDA 13.5, RTX 5060). llama.cpp loaded the
existing Ollama SmolLM2 360M F16 GGUF blob directly as `noema-smoke` with an
effective context of 2048 tokens; no inference was run and no model was
downloaded, copied, installed or removed. The weight SHA-256 was unchanged.

Automated observations (HTTP responses and rendered HTML):

- Scenario A (Ollama and llama.cpp available): both provider sections were
  rendered, Ollama and llama.cpp were independently `running`, Ollama listed
  its 8 installed models matching `/api/tags`, llama.cpp listed only
  `noema-smoke` matching `/v1/models`, anchor navigation linked both sections,
  Ollama kept install/remove actions, llama.cpp had no install/remove action,
  llama.cpp displayed `Context = 2048` and `Size = 690.2 MB` without invented
  metadata, and `/diagnostics` showed the Ollama diagnostic plus the generic
  unavailable message for llama.cpp.
- Scenario B (only the recipe llama.cpp server stopped): llama.cpp became
  `unknown` with the message `llama.cpp refused the connection.`, its inventory
  showed `Model inventory unavailable.` (not `No installed models reported.`),
  Ollama remained `running` with its 8 models and actions, no raw technical
  detail was rendered, and `stopped` was never displayed for llama.cpp.
- Measured `GET /` response times:
  - Scenario A: 0.207 s, 0.101 s, 0.115 s on the first run; 0.113 s, 0.149 s,
    0.119 s after restarting llama.cpp.
  - Scenario B: 4.156 s, 4.186 s, 4.195 s.
  - `GET /diagnostics`: 0.004 s to 0.008 s.
  - Direct calls with llama.cpp stopped: `provider_status()` 2.089 s and
    `list_installed()` 2.031 s, explaining the sequential page delay.
- Reference evidence kept locally: HTML/JSON files and PNG screenshots for
  scenarios A and B in the qualification evidence directory
  `C:\Users\gotoo77\AppData\Local\Temp\noema-p03-c02-q01\`.

Human visual observations (manual review of the running page, distinct from the
automated checks above): the reviewer confirmed the simultaneous display of
Ollama and llama.cpp, each provider's own inventory, and that actions are
conditioned on provider capabilities.

Observed ergonomic limits (recorded, not corrected in P03-C02-C01):

- provider sections are stacked vertically; with many Ollama models the
  llama.cpp section is far below the fold;
- the provider anchor navigation is not sticky and shows no provider status;
- there is no active provider selection, filtering or tabs;
- provider states are displayed as raw text without dedicated colors or badges;
- labels mix French and English;
- in scenario B during Q01 (before P00-C01 bounded concurrent observations)
  the whole page waited about 4.2 s before rendering because llama.cpp was
  queried synchronously before the page was sent;
- llama.cpp has no dedicated `/diagnostics` content beyond the generic
  unavailable message.

### Web observation bounds

`GET /` launches provider status and inventory observations concurrently through
a bounded daemon-thread pool:

- global web observation deadline: **1.0 s** (`_OBSERVATION_DEADLINE_S`);
  results already obtained before the deadline are kept, and incomplete
  observations are rendered as `UNKNOWN` with `Provider observation timed out.`
  and inventory `Model inventory unavailable. Observation timed out.` — never
  `STOPPED` and never an empty inventory;
- maximum 4 active observations, 4 pending observations and 2 observations per
  provider; repeated requests join an identical in-flight observation instead of
  starting another call;
- a mutation for a provider invalidates in-flight/pending observations for that
  provider so subsequent requests use a new generation and never reuse a
  pre-mutation observation. Invalidated calls that are already running are not
  cancelled and remain counted against the bounds; if no capacity remains, the
  page reports an unavailable observation;
- saturation is explicit in the page: `Provider observation capacity is
  saturated.` and `Model inventory unavailable. Observation capacity is
  saturated.`;
- the HTTP server is concurrent with a cap of **8** concurrent request threads
  (`_HTTP_MAX_CONCURRENT_REQUESTS`); extra requests receive HTTP 503
  `Service Unavailable: too many concurrent requests`;
- the deadline bounds the wait only. Residual provider calls are **not**
  cancelled: they continue in daemon threads until the provider returns or a
  blocking socket operation reaches the provider timeout (llama.cpp default
  5 s, Ollama default 3600 s). These `urllib` timeouts are per blocking socket
  operation, not an absolute total-duration guarantee. Pool closure is
  non-blocking and does not wait for them.

### Web responsiveness field qualification (P00-Q01)

Manual qualification outside CI on Windows native (Python 3.13.9, Ollama
0.40.26, llama.cpp b13368 CUDA 13.5, RTX 5060, candidate
`b095f7eee4f054e04fee1ebc0289d41711600ec8`, base
`aff16c1d23c380ced22c6ecc0625cab76664dac9`). Evidence is preserved locally in
`I:\dev\_qualifications\noema\web-responsiveness-p00-q01\` (`README.md`,
`MANIFEST.json`, `checksums.sha256`, `evidence/`).

Scenario results (all PASS):

- **A — nominal** (Ollama and llama.cpp available): 10 sequential `GET /`, all
  HTTP 200. Each page showed Ollama `running` with its 8 models and llama.cpp
  `running` with `noema-smoke`, `Context = 2048`, `Size = 690.2 MB`; anchors,
  capability-gated actions and `/diagnostics` were present. `GET /`: min
  0.065505 s, median 0.070748 s, mean 0.091404 s, max 0.251582 s (target mean
  <= 0.250 s).
- **B — llama.cpp unavailable** (only the temporary llama-server stopped): 10
  `GET /`, all HTTP 200, max 1.045162 s (target <= 1.2 s). Every page showed
  llama.cpp `unknown` (`Provider observation timed out.` or `llama.cpp refused
  the connection.`), `Model inventory unavailable.`, and never `stopped`, never
  `No installed models reported.`, with no raw technical detail; Ollama stayed
  `running` with its 8 models. `GET /`: min 0.971272 s, median 1.010820 s,
  mean 1.008865 s, max 1.045162 s.
- **C — HTTP independence**: while one `GET /` was waiting (1.054910 s),
  `GET /diagnostics` returned HTTP 200 in 0.023199 s (23.199 ms; target <=
  0.500 s), with confirmed temporal overlap and the index request still running
  when diagnostics completed.
- **D — 5 concurrent refreshes** via `http.client.HTTPConnection`: all HTTP 200
  in 1.020498-1.022196 s, with llama.cpp `unknown` / inventory unavailable and
  Ollama `running`. Web process OS threads: 3 before, 10 during, 3 after
  settling. The exact number of provider calls in flight is not inferred from
  HTTP latency; single-flight and bounds are qualified by the deterministic
  candidate tests.
- **E — recovery**: after restarting llama-server, `/health` returned HTTP 200
  in 1.512 s and 10 sequential `GET /` all showed Ollama `running` (8 models)
  and llama.cpp `running` (`noema-smoke`), with no stale timeout, `unknown` or
  `stopped` state. `GET /`: min 0.062287 s, median 0.074806 s, mean 0.077318 s,
  max 0.108991 s.

Comparison with P03-C02-Q01:

- Scenario B mean fell from 4.179 s to 1.008865 s: absolute reduction
  3.170135 s, **75.86 %** relative reduction.
- Scenario A mean fell from 0.134 s (6 historical measures) to 0.091404 s:
  absolute reduction 0.042596 s, 31.79 % relative reduction. Historical A
  samples were fewer and taken under different process/cache conditions.

Properties observed on the field: coexistence, independent statuses, exact
inventories, capability-gated actions, diagnostics, A/B/C/D/E HTTP latencies,
HTTP overlap, recovery, OS thread count and model-blob integrity.

Properties qualified only by deterministic candidate tests (no instrumentation
was added to the candidate): exact single-flight / provider-call counts, strict
4-worker / 4-pending / 2-per-provider bounds, generation invalidation after
mutation, inclusive `completed_at` boundary, non-blocking pool/server close and
HTTP 503 saturation beyond 8 concurrent requests.

Residual limits: calls still running at the 1.0 s deadline are not cancelled
and continue until the provider returns or a blocking socket operation reaches
its timeout (llama.cpp 5 s, Ollama 3600 s by default); the deadline bounds the
wait only. Under full HTTP saturation (8 request threads) every route receives
the same plain-text HTTP 503. Q01 was run manually on this local Windows machine
and is not executed by CI.

### NOEMA Precision Control field qualification (UX-P01-Q01)

Manual qualification outside CI on Windows native with Python 3.13.9, Ollama
0.40.26 and llama.cpp b13368 (CUDA 13.5, RTX 5060) for candidate
`3bb4a2b9cf91fe0702c1a292c9543e1f9ed40516` (PR #8, base
`be8e44cb5956847293f41fff795ddb5edca168e1`). The existing SmolLM2 360M F16
GGUF blob was loaded directly as `noema-smoke` (effective context 2048) without
inference, download, copy or model mutation. Durable evidence is preserved in
`I:\dev\_qualifications\noema\ux-p01-q01\` (`README.md`, `MANIFEST.json`,
`checksums.sha256`, `evidence/`).

Automated results (all PASS):

- A — Ollama and llama.cpp available: 10 sequential `GET /`, all HTTP 200;
  min 0.060695 s, median 0.064342 s, mean **0.065317 s**, max 0.072881 s
  (target mean <= 0.250 s).
- B — llama.cpp unavailable: 10 `GET /`, all HTTP 200; min 0.911391 s,
  median 1.011782 s, mean 0.997897 s, max **1.031895 s** (target <= 1.2 s).
  Ollama stayed `running` with its 8 models; llama.cpp became `unknown` with
  inventory unavailable, never `stopped`, never a fabricated empty inventory,
  and no raw technical detail.
- C — HTTP independence: while one `GET /` was in progress for 1.052360 s,
  `GET /diagnostics` returned HTTP 200 in **0.044427 s** (target <= 0.5 s),
  with confirmed temporal overlap.
- D — 5 concurrent `GET /` refreshes: all HTTP 200 in 1.008588-1.024843 s;
  web process OS threads went from 3 to 10 during the burst and back to 3 after
  settling. A complementary 10-request burst returned 8 x HTTP 200 and
  2 x HTTP 503, matching the explicit HTTP concurrency cap of 8.
- E — recovery after restarting llama.cpp: 10 `GET /`, all HTTP 200; min
  0.060607 s, median 0.066904 s, mean **0.071140 s**, max 0.104426 s; both
  providers `running` and `noema-smoke` visible again with no stale state.

Browser recipe executed: `node tests/web_ui_browser_check.cjs http://127.0.0.1:8879/`
(exit 0). It checked the four spaces, local search/filtering, single-provider
panel expansion, historical `#provider-*` anchor, `sessionStorage` persistence
and focus restoration, stale filter normalization, no-JavaScript fallback with
required native confirmation, reduced-motion rule, responsive layouts at
1920x1080, 2560x1440 and 390x844 without horizontal overflow, and removal
dialog cancellation/Escape with focus return. No real mutation was performed.

The visual human review accepted the NOEMA Precision Control interface. One
non-blocking reserve was recorded: the absence of real model-family icons from
LLM Lab Studio. Follow-up improvements are tracked in
[NOEMA-UX-P02-POLISH](https://github.com/gotoo77/noema/issues/9), which is not
implemented in UX-P01. The original C01 mandate file
`NOEMA-UX-P01-C01.md` was absent from the environment and remains a documentary
limit that cannot be verified.

### Provider observation semantics

- `ModelManager.list_installed()` and `ModelManager.list_available()` raise
  `ValueError` when the provider does not implement the corresponding facet.
  Only an empty list returned by a provider that implements the facet is a
  valid empty observation.
- `ModelManager.diagnostic_snapshot()` returns `None` when no usable
  diagnostic is available: unsupported diagnostic facet, invalid diagnostic
  configuration, or failed provider observation. `None` never means that the
  provider is healthy or that the observed state is empty.
- `OllamaModelProvider.provider_status()` reports `RUNNING` for a valid
  inventory, `DEGRADED` for an HTTP error or an invalid/incomplete response,
  `UNKNOWN` for a refused, timed-out, or interrupted connection without
  enough evidence to conclude the provider is stopped, and `STOPPED` only when
  the provider is established stopped.
- A removal failure does not create a new "unconfirmed" state: `remove_model()`
  reports transport or HTTP failures as a failed operation with the generic
  message `Ollama could not remove model <id>.`. The web interface never
  presents such a removal as successful.

## llama.cpp provider (read-only, single-model)

`LlamaCppModelProvider` (`noema.providers.llamacpp`) targets a single-model
`llama-server -m model.gguf` instance at `http://127.0.0.1:9931` by default,
with a configurable short `timeout_s` (5 seconds by default).

Supported facets:

- `descriptor()`: provider id `llamacpp`, kind `local-model-runtime` ;
- `provider_status()`: `GET /health` ;
- `list_installed()`: `GET /v1/models` ;
- `inspect_model(model_id)`: `GET /v1/models` then `GET /props`.

Only these read-only endpoints are used: `GET /health`, `GET /v1/models` and
`GET /props`. The provider never calls `/models/load`, `/models/unload`,
`POST /models`, `DELETE /models`, `/models?reload=1`, `/props?model=...` or any
inference endpoint. Model loading is not installation, and unloading is not
removal: `model_installation`, `model_removal`, `remote_catalog` and
`operation_progress` are declared `UNSUPPORTED`, and the catalog, installer,
remover and diagnostic reporter facets are not implemented.

Observation rules:

- `/health` HTTP 200 with `{"status":"ok"}` is `RUNNING`; HTTP errors
  (including 503 while loading) and invalid/incomplete HTTP responses are
  `DEGRADED`; refused, timed-out or interrupted connections are `UNKNOWN`.
- A valid `{"data": []}` response is a valid empty inventory. An invalid
  response or malformed model entry is an error, never an empty inventory.
- The single-model endpoint may return at most one model. More than one is
  rejected as an invalid single-model response.
- `context_window` is the configured/effective context from
  `GET /props` (`default_generation_settings.n_ctx`) or `/v1/models`
  `meta.n_ctx`, never the training context `meta.n_ctx_train`. When unknown it
  stays `None`.
  - Provider comparison: the existing Ollama provider maps `context_window`
    from `model_info.*.context_length` in `POST /api/show`, which may describe
    the training context. The llama.cpp provider deliberately maps the
    effective configured context instead. The two providers may therefore
    report different `context_window` values for the same model until the
    Ollama mapping is aligned in a separate change.
- `inspect_model()` verifies that `/props` `model_alias` matches the
  `/v1/models` identity (or `model_path` when `model_alias` is absent) before
  returning the inspected descriptor.
- Unknown optional metadata is left `None`; raw provider payloads are not
  exposed in `ModelDescriptor.metadata`.
- `size_bytes` comes from `/v1/models` `meta.size`, the model size reported by
  llama.cpp. This is the tensor-data size reported by llama.cpp as `file size`
  and `CUDA0 model buffer size`, not the physical GGUF file size on disk, which
  also includes the GGUF header, metadata and alignment. For SmolLM2 360M F16,
  `size_bytes` is `723767040` (690.24 MiB) while the GGUF file is `725553792`
  bytes (691.94 MiB), a difference of `1786752` bytes. `size_bytes` must not be
  used as an exact on-disk footprint. It stays `None` when absent or invalid.

Limits: this first increment does not cover llama.cpp router mode, dynamic
load/unload, model installation/removal, provider-neutral diagnostics, or
registration in the `noema-models` web interface.

Field qualification (manual, outside CI): on Windows native with Python 3.13.9,
CUDA 13.5 and an NVIDIA GeForce RTX 5060 8 GiB, llama.cpp b13368 (commit
`7b923e60af99239b876f33c192b736623ab573cf`) loaded the existing Ollama SmolLM2
360M F16 GGUF blob directly, without copy or conversion. All 33/33 layers were
loaded on CUDA0, the effective context was 2048 tokens, the read-only methods
and the three GET endpoints were verified, `provider_status()` became `UNKNOWN`
after the server stopped, and the weight SHA-256 was unchanged. No inference or
benchmark was run. WSL execution remains unqualified.

## Ollama diagnostic

`/diagnostics` shows a compact, read-only view:

- **Maintenant**: the Ollama version observed through `/api/version`, and the
  loaded models observed through `/api/ps`, including the GPU memory Ollama
  declares for each. `Actualiser` reloads the page.
- **Historical evidence** (optional): when `--diagnostic-history` and
  `--diagnostic-log` are supplied, a selected historical report and a startup
  log excerpt can be shown.

The iGPU exclusion diagnosis is deliberately bounded: it only recognizes log
lines from **Ollama 0.40.22**. With any other Ollama version it reports an
unknown cause. It also never attributes a cause to a specific request: the
request link is `not_established`.

## Reading receipts

PROBE can write an execution receipt for one `probe ask` invocation. NOEMA
offers two read-only views:

- `/receipt`: open any local receipt JSON with the file picker. The browser
  validates and projects it; the file is never uploaded or saved.
- `/receipt/latest`: the last receipt shared by PROBE at
  `~/.noema-receipts/latest.json`. The link is shown only when the server is
  bound to `127.0.0.1`; the route additionally requires a loopback client, a
  matching `Host` header and absent or same-origin `Origin` /
  `Sec-Fetch-Site`.

The receipt view displays the model, status, generation rate, token count,
client and generation durations, and the later Ollama observation. Placement
during the request and its cause are always displayed as unknown.

Limits enforced by the reader:

- at most 65 536 bytes (64 KiB) per receipt, inclusive (server and browser);
- exact schema `probe.execution-receipt.v1`;
- symlinked receipt paths are rejected;
- the receipt is not authenticated.

The full field contract is in
[execution-receipt-contract.md](integrations/execution-receipt-contract.md).

## Windows and Linux commands

The commands are identical on both systems:

```bash
uv sync --extra dev
uv run noema-models
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run mypy
node --test tests/receipt.test.cjs    # JavaScript receipt tests
```

Only the shell differs for environment variables, for example:

```powershell
# Windows PowerShell
$env:PROBE_ROOT = 'I:\dev\probe'; uv run pytest tests/test_probe_contract.py
```

```bash
# Linux
PROBE_ROOT=../probe uv run pytest tests/test_probe_contract.py
```

The cross-project test is manual and is not run by the current CI. It needs a
PROBE checkout with its own locked environment (`uv sync --extra dev` in
PROBE). The producer runs with `PROBE_PYTHON` if set, otherwise
`PROBE_ROOT/.venv/Scripts/python.exe` (Windows) or
`PROBE_ROOT/.venv/bin/python` (Linux); the consumer runs in the current NOEMA
environment.

## Known limits

- Running `python -m noema.web.app` prints a `RuntimeWarning` because
  `noema.web` imports `app` before the module is executed as `__main__`. The
  app still starts; this is a known reserve.
- The iGPU diagnostic only applies to Ollama 0.40.22 logs. On other versions
  the cause remains unknown.
- The interface mixes French and English labels (for example the English
  `Models` navigation entry next to French pages). This UX inconsistency is a
  known reserve.
- The receipt view renders with JavaScript; without it only the raw embedded
  JSON is visible.
- The web server is concurrent (bounded to 8 request threads), has no
  authentication, and keeps operation state in memory. It is intended for local
  use.
- Provider rendering is logically independent and its wait is bounded by the
  1.0 s web observation deadline (see "Web observation bounds"). Calls that are
  still running at the deadline are not cancelled and may continue in daemon
  threads until the provider returns or a blocking socket operation reaches the
  provider timeout (Ollama default 3600 s, llama.cpp default 5 s). `urllib`
  timeouts are not absolute total-duration guarantees. In Q01, before this
  change, `GET /` took about 0.10-0.21 s with both providers available versus
  4.16-4.20 s with llama.cpp unavailable.
- Known timestamp anomaly for unsupported operations: when `ModelManager`
  rejects `install_model()` or `remove_model()` on a provider without that
  capability, the returned `FAILED` `ModelOperation` with code
  `unsupported_operation` can have `ended_at` slightly earlier than
  `started_at`. Observed during llama.cpp qualification: install `started_at`
  `2026-12-26T14:13:31.254703+00:00`, `ended_at`
  `2026-12-26T14:13:31.254618+00:00`; remove `started_at`
  `2026-12-26T14:13:31.256534+00:00`, `ended_at`
  `2026-12-26T14:13:31.256472+00:00`. This is recorded as-is; no functional
  correction is part of P03-C01.
- Noema v1 is text-first and in-memory; see the README for the full V1 limits.

## Available now vs future ambitions

Available now:

- model inventory, install and remove through the resource manager;
- Ollama diagnostic view with version, loaded models and optional historical
  evidence;
- receipt viewer for manually selected files and for the shared latest receipt.

Future ambitions mentioned in the architecture documents, not implemented:

- provider selection and configuration views;
- storage management, parallel installs and asynchronous APIs;
- a plugin system, persistent history, YAML configuration, remote telemetry
  and a full-screen terminal UI.
