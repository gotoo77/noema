# Noema

Noema is a small Python library for building a consistent terminal UX around cognitive resources.

A cognitive resource can be a local LLM, a remote LLM, a deterministic engine, a solver, a Python tool, a search service, an external API, or a human-facing resource. Noema models the neutral flow:

```text
Resource -> Request -> Execution -> Response -> Metrics -> Error
```

Noema is not an agent framework, provider SDK, workflow engine, database, benchmark suite, full-screen TUI, or telemetry system. It provides a lightweight reusable UX layer.

The working direction is broader than chat: Noema is a reusable experience, discovery, and orchestration layer for cognitive resources. Chat is one view. Model lifecycle management is another.

The project vocabulary is tracked in
[docs/architecture/noema-domain-model.md](docs/architecture/noema-domain-model.md).
Product experience principles are tracked in
[docs/ux/ux-principles.md](docs/ux/ux-principles.md).
Probe's role as the first Noema consumer is tracked in
[docs/integrations/probe-noema-validation.md](docs/integrations/probe-noema-validation.md).

## Install

```bash
uv add noema
```

For local development:

```bash
uv sync --extra dev
uv run pytest
```

## Example

```bash
uv run python examples/simple_chat.py
```

The example uses a deterministic fake adapter and demonstrates the session header, slash commands, metrics, and simulated errors.

## Minimal Adapter

```python
from noema import (
    ExecutionMetrics,
    ExecutionStatus,
    ResourceDescriptor,
    ResourceExecution,
    ResourceRequest,
    ResourceResponse,
)


class EchoAdapter:
    def descriptor(self) -> ResourceDescriptor:
        return ResourceDescriptor(name="Echo", kind="deterministic", provider="local")

    def execute(self, request: ResourceRequest, *, on_event=None) -> ResourceExecution:
        return ResourceExecution(
            resource=self.descriptor(),
            request=request,
            response=ResourceResponse(content=f"Echo: {request.content}"),
            metrics=ExecutionMetrics(output_tokens=2),
            status=ExecutionStatus.SUCCEEDED,
        )
```

## Public API

The stable v1 surface is exported from `noema`:

- `ResourceDescriptor`, `ResourceCapabilities`, `CapabilityState`
- `ResourceRequest`, `ResourceResponse`, `ResourceExecution`, `ExecutionMetrics`, `ResourceError`
- `ResourceAdapter`, `ResourceEvent`, `ResourceEventKind`
- `ResourceSession`
- `TerminalRenderer`, `PlainTextRenderer`, `RenderStyle`
- metrics formatting helpers

## Probe Integration

Probe should keep its domain behavior and provider calls in Probe. Noema provides the generic session, commands, rendering, metrics formatting, and error presentation. Probe supplies an Ollama adapter, application name, timeout, CLI flags, and persistence.

## Model Lifecycle

Noema also includes a first provider-neutral model lifecycle slice. It is separate from `ResourceSession`: execution adapters run requests, while lifecycle providers discover, inspect, install, and remove models.

The manager stays intentionally thin: it registers providers, exposes capabilities and status, routes operations, and normalizes provider exceptions. Provider-specific work such as HTTP, JSON parsing, retries, progress interpretation, cache, and storage details belongs in providers, not in `ModelManager`.

The lifecycle contracts are composable:

- `ModelInventory`
- `ModelCatalog`
- `ModelInspector`
- `ModelInstaller`
- `ModelRemover`

Ollama is implemented as one provider behind those contracts. `LlamaCppModelProvider` (`noema.providers.llamacpp`) is a read-only single-model provider for llama.cpp server (`http://127.0.0.1:9931` by default): it implements provider status, model inventory and model inspection, and declares installation, removal, remote catalog and diagnostics unsupported. No lifecycle object exposes raw provider responses.

Provider runtime state is represented separately as `ProviderStatus`. It is not a model and not an operation: it reports whether a provider is reachable, how many models it currently reports, storage usage when known, and user-readable provider errors.

```python
from noema.lifecycle import ModelManager
from noema.providers import OllamaModelProvider

manager = ModelManager([OllamaModelProvider()])
models = manager.list_installed("ollama")
operation = manager.install_model("ollama", "qwen3:4b")
```

The first local resource manager GUI can be launched with:

```bash
uv run noema-models
```

It shows registered providers, installed models, an install form, remove actions, operation status, progress, and readable errors. The web layer talks to `ModelManager`, not to Ollama APIs.

The current GUI opens on the specialized Models view. The product shell is named
Noema Resource Manager because models are one cognitive resource type, not the
root Noema concept.

## V1 Limits

Noema v1 is synchronous, in-memory, text-first, and intentionally small. It does not include a remote model catalog, compatibility recommendations, advanced storage management, parallel installs, async APIs, a plugin system, persistent history, YAML configuration, remote telemetry, or a full-screen terminal UI.

The model leaves room for Delibra-style usage later: multiple resources, multiple executions, progress events, errors, metrics, and productions can be represented without coupling Noema to Delibra protocols.
