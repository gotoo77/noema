# Execution Receipt Contract `probe.execution-receipt.v1`

This document describes the receipt contract that PROBE produces and NOEMA
consumes. It is derived from the implementations and tests in both projects.
It states no guarantee that the code does not enforce.

- Producer: `probe_llm_chat.receipt.write_receipt` (PROBE).
- Consumer: `noema.web.latest_receipt.read_latest_receipt` and the receipt view
  (NOEMA).
- Shared medium: one local JSON file, `~/.noema-receipts/latest.json`.
- No package dependency links the two projects. NOEMA does not import PROBE,
  and PROBE does not import NOEMA's receipt modules.

## Responsibilities

| Responsibility | PROBE | NOEMA |
| --- | --- | --- |
| Produce the receipt | Yes, only when `probe ask` is given `--receipt` or `--latest-receipt` | No |
| Publish `latest.json` atomically | Yes, for `--latest-receipt` | No |
| Read `latest.json` | No | Yes, `/receipt/latest` only |
| Authenticate the receipt | No | No |
| Establish request/observation link | Never: `request_link` is `not_established` | Never |
| Infer GPU placement or cause | Never: fields are `unknown` | Never: fields are forced to `unknown` |

## Structure

```json
{
  "schema": "probe.execution-receipt.v1",
  "request": {
    "source": "/api/generate",
    "requested_model": "qwen3:4b",
    "reported_model": "qwen3:4b",
    "status": "complete",
    "started_at": "2026-12-23T13:27:35.435501+00:00",
    "ended_at": "2026-12-23T13:27:35.841328+00:00",
    "client_duration_s": 0.40573179999955755,
    "eval_count": 67,
    "eval_duration_ns": 270502000,
    "total_duration_ns": 359081300,
    "generation_tps": 247.68763262378837
  },
  "observed_after": {
    "source": "/api/ps",
    "status": "observed",
    "request_link": "not_established",
    "model": "smollm2:360m",
    "digest": "297281b699fc51376006233ca400cd664c4f7b80ed88a47ef084f1e4b089803b",
    "size_bytes": 1119365365,
    "vram_bytes": 1119365365,
    "checked_at": "2026-12-23T13:27:35.842665+00:00"
  },
  "placement_during_request": "unknown",
  "cause": "unknown"
}
```

## Field semantics

### `request`

- `source`: always `/api/generate`; NOEMA rejects any other value.
- `requested_model`: the model name given to PROBE.
- `reported_model`: the model name returned by Ollama, or `null` when Ollama
  did not report one. It is never replaced by the requested name.
- `status`: `complete`, `incomplete`, `failed` or `interrupted`.
  - `complete`: a result exists and Ollama reported `done: true`.
  - `incomplete`: a result exists but `done` was not true.
  - `failed`: no result, generation raised an error.
  - `interrupted`: no result, generation was interrupted (`Ctrl+C`).
- `started_at`, `ended_at`: ISO-8601 timestamps with UTC offset, converted to
  UTC by PROBE. NOEMA's browser projection requires `ended_at >= started_at`.
- `client_duration_s`: wall-clock duration measured by PROBE around the
  request (`time.perf_counter`).
- `eval_count`, `eval_duration_ns`, `total_duration_ns`: copied from Ollama
  only when the request is `complete` and the value is a non-negative integer;
  otherwise `null`.
- `generation_tps`: computed by PROBE as
  `eval_count / (eval_duration_ns / 1e9)` when both are present, the duration
  is non-zero and the result is finite; otherwise `null`.

### `observed_after`

Present only when the request is `complete` and Ollama reported a model;
otherwise `null`.

- `source`: always `/api/ps`.
- `status`:
  - `observed`: exactly one loaded model matches the reported model name.
  - `no_matching_model`: Ollama answered but no entry matched.
  - `ambiguous`: more than one entry matched.
  - `unavailable`: Ollama could not be queried (connection, HTTP or shape
    error), or the model was not reported.
- `request_link`: always `not_established`. This is a later observation, not
  proof of placement during the request.
- `model`, `digest`, `size_bytes`, `vram_bytes`: present only for `observed`.
  `digest` is `null` if Ollama did not return a non-empty string;
  `size_bytes`/`vram_bytes` are `null` unless Ollama returned a non-negative
  integer. These values are declared by Ollama at observation time.
- `checked_at`: always set, even when the observation failed.

### Top-level attribution

- `placement_during_request`: always `unknown`.
- `cause`: always `unknown`.

## Provenance

| Data | Origin |
| --- | --- |
| `started_at`, `ended_at`, `client_duration_s` | Measured by PROBE |
| `eval_count`, `eval_duration_ns`, `total_duration_ns` | Reported by Ollama in `/api/generate` |
| `reported_model` | Reported by Ollama |
| `generation_tps` | Calculated by PROBE from Ollama counters |
| `observed_after.*` | Ollama `/api/ps`, read after the request by PROBE |
| `placement_during_request`, `cause` | Never observed: `unknown` |

NOEMA does not measure anything. It validates, projects and renders. Its
browser view recalculates the generation rate from `eval_count` and
`eval_duration_ns`; it does not trust the stored `generation_tps` field.

## Unknown, absent and zero

- `null` means unknown or not applicable: no reported model, no metrics for an
  incomplete request, no observation, no digest.
- A missing key is not a zero. NOEMA's JSON projection keeps a key only when it
  is present and is `null`, a string, an integer or a float (booleans are
  excluded); the browser view displays `null` as `Inconnu`.
- `0` is a real value when Ollama reported it, for example `vram_bytes: 0`
  (no VRAM declared) or `eval_count: 0`. It is displayed as `0`, never as
  `Inconnu`. A zero `eval_duration_ns` yields `generation_tps: null` because the
  rate is undefined.

## Publication and read limit

- `--latest-receipt` writes to the fixed path `~/.noema-receipts/latest.json`.
  PROBE refuses any other path for atomic replacement, creates the directory
  with mode `0o700`, refuses a symlinked directory or target, writes a
  temporary file in the same directory, then replaces the target. The
  temporary file is removed on failure.
  - On POSIX systems `0o700` restricts the directory to the owner.
  - On Windows the mode argument does not enforce POSIX permissions: access
    is governed by the NTFS ACL inherited from the user profile. Do not treat
    `0o700` as a privacy guarantee on Windows.
- `--receipt PATH` performs exclusive creation (`open("x")`): the file must
  not exist and its parent directory must already exist.
- PROBE has no receipt size cap. NOEMA reads at most **65 536 bytes
  (64 KiB), inclusive** (`64 * 1024`, server and browser). Exactly
  65 536 bytes is accepted; 65 537 bytes or more is rejected with
  `receipt too large`.

## Errors and locking

- On generation failure, PROBE still writes the receipt (`failed` or
  `interrupted`) and re-raises the error.
- If the receipt cannot be written after a successful generation, PROBE prints
  `[probe] impossible d'écrire le reçu.` and exits with code 1; the response is
  still displayed.
- On Windows, an open handle that does not share delete access makes the atomic
  replacement fail with `PermissionError` (`WinError 5`, `errno 13`). The
  previous `latest.json` is preserved and no temporary file remains.
- NOEMA reports:
  - no file: `Aucun reçu PROBE partagé.`;
  - unreadable, oversized or invalid receipt: `Reçu partagé illisible.`;
  - a symlinked file or directory is rejected before reading.
- `/receipt/latest` is only served when the server is bound to `127.0.0.1`,
  the client is loopback, the `Host` header matches, and `Origin` /
  `Sec-Fetch-Site` are absent or same-origin.

## Compatibility and evolution

- The exact schema string `probe.execution-receipt.v1` is required by NOEMA's
  server-side and browser-side validation. Any other string is rejected.
- NOEMA projects a whitelist, so additional producer fields are ignored rather
  than displayed. Removing or reinterpreting an existing field, or changing the
  meaning of `status`, requires a new schema identifier and a coordinated
  consumer update.
- A receipt must remain valid JSON, at most 65 536 bytes (inclusive), with an
  object `request`, a known `status`, a `/api/generate` source, and parseable
  timestamps with an offset.
- The browser view additionally requires model names of at most 256
  characters and a digest matching 64 hexadecimal characters (optional
  `sha256:` prefix) when present.
- The two repositories stay independent: the compatibility test lives in
  NOEMA and is opt-in through an external PROBE checkout.

## Cross-project compatibility test

`tests/test_probe_contract.py` runs the real PROBE producer in a subprocess
(with `observe_after` stubbed, so no Ollama is needed) and the real NOEMA
consumer in-process. It is **manual**: the current CI workflows do not run it,
because CI has no PROBE checkout.

Prerequisites:

- a PROBE checkout at the qualified commit, with its own locked environment
  installed (`uv sync --extra dev` in PROBE);
- NOEMA's environment for the consumer (`uv sync --extra dev` in NOEMA);
- `PROBE_ROOT` pointing to the PROBE checkout.

Interpreter selection: the producer runs with PROBE's locked environment
interpreter, `PROBE_PYTHON` if set, otherwise `PROBE_ROOT/.venv/Scripts/python.exe`
(Windows) or `PROBE_ROOT/.venv/bin/python` (Linux). The test skips when no such
interpreter exists. The consumer always runs in the current NOEMA environment.
The producer subprocess verifies that `probe_llm_chat` and its receipt module are
imported from the PROBE checkout, the consumer verifies that NOEMA modules come
from this NOEMA checkout, and both roots must differ.

```bash
# Linux
PROBE_ROOT=../probe uv run pytest tests/test_probe_contract.py

# Windows PowerShell
$env:PROBE_ROOT = 'I:\dev\probe'; uv run pytest tests/test_probe_contract.py
```

Subprocesses have a 120-second timeout. The test verifies `Path.home()` inside
the isolated HOME before any receipt is written, and it asserts that the user's
real receipt directory is untouched.
