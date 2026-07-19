# Noema Domain Model

This document fixes the current vocabulary for Noema. Its purpose is to prevent
architecture drift as the project grows from an interactive resource session into
a reusable experience layer for cognitive resources.

Noema is not a provider SDK and not an agent framework. It defines neutral
contracts and reusable UX surfaces. Provider-specific behavior stays inside
providers.

## Core Identity

Noema is a reusable experience, discovery, and orchestration layer for cognitive
resources.

Chat is one view over that layer. Model lifecycle management is another view.
Future views may include provider selection, diagnostics, configuration, local
health checks, or performance observation.

## Resource

A `Resource` is anything that can receive a request and produce a response,
result, event, metric, or error.

Examples:

- local LLM
- remote LLM
- deterministic engine
- solver
- Python tool
- search service
- external API
- human-facing service

The resource execution path is represented by:

```text
ResourceDescriptor
ResourceRequest
ResourceExecution
ResourceResponse
ExecutionMetrics
ResourceError
ResourceEvent
ResourceSession
```

`ResourceSession` manages interaction with a resource. It does not discover,
install, remove, or configure models.

## Provider

A `Provider` is an implementation boundary around a concrete system that exposes
one or more Noema contracts.

Examples:

- Ollama
- LM Studio
- llama.cpp server
- OpenAI
- a future internal runtime

A provider may expose several independent facets:

```text
Provider
  capabilities
  status
  inventory
  catalog
  lifecycle
  execution
```

No provider is required to implement every facet. A remote provider may support
execution and catalog but not installation. A local runtime may support
inventory, inspection, installation, removal, progress, and execution.

## ProviderDescriptor

`ProviderDescriptor` describes what a provider is.

It is stable identity and declaration:

- id
- name
- kind
- location
- declared capabilities
- static metadata

It should not become a live health snapshot. Avoid adding observed runtime facts
such as latency, last check time, model count, or disk usage to
`ProviderDescriptor`.

## ProviderStatus

`ProviderStatus` describes what is currently observed about a provider.

It is separate from `ProviderDescriptor` because runtime health changes over
time. It is also separate from `ModelOperation` because it is not an action.

Current examples:

- running, stopped, degraded, unknown
- user-readable status message
- model count
- storage usage when known
- checked timestamp
- provider-level error

This may evolve toward a richer provider snapshot. Keep it as an observed state
object, not as provider identity.

## Model

A `Model` is a provider-managed executable or selectable model artifact.

`ModelDescriptor` describes a model through normalized Noema fields:

- id
- name
- provider id
- state
- family
- parameter size
- quantization
- context window
- size
- digest
- capabilities
- metadata

Raw provider payloads must not cross the provider boundary. Providers translate
their data into `ModelDescriptor`.

## Capability

A `Capability` is a declared support state, not a promise inferred by Noema.

Capabilities use three states:

- supported
- unsupported
- unknown

Noema must not display a capability as supported unless the provider or adapter
knows it is supported.

## Inventory And Catalog

Inventory and catalog are intentionally different.

`ModelInventory` is what a provider currently has locally or directly available
for use.

`ModelCatalog` is what a user can discover or request from a broader available
set.

For Ollama, installed models are inventory. A remote exhaustive model registry is
not provided by the local Ollama API, so Noema must not pretend that
`list_installed()` is a remote catalog.

## Lifecycle

Model lifecycle is the set of actions that change model availability for a
provider.

Current lifecycle facets:

- inspect
- install
- remove

Lifecycle operations return `ModelOperation` and may emit `ModelEvent` updates
such as progress.

Lifecycle is separate from execution. Installing a model and executing a request
against a model are different responsibilities.

## Operation

A `ModelOperation` is one provider action with status, progress, error, timing,
and metadata.

Examples:

- install `qwen3:4b`
- remove `llama3:latest`

It should not become provider health and should not become a persistent job
store in v1.

## ModelManager

`ModelManager` is a thin orchestration facade.

It may:

- register providers
- expose provider descriptors
- route calls to protocols
- expose provider status
- normalize provider exceptions into Noema errors

It must not:

- know Ollama HTTP routes
- parse provider JSON
- implement provider retries
- infer provider-specific progress
- manage model files directly
- decide which model to delete
- hide real provider limitations
- become a global cache or diagnostics engine

Rule:

```text
ModelManager orchestrates.
Providers work.
```

## GUI

Noema GUI surfaces must speak to Noema contracts, not provider APIs.

The current local web GUI talks to `ModelManager`. It must not import Ollama
HTTP details, parse Ollama payloads, or branch on provider-specific raw data.

Allowed:

```text
GUI -> ModelManager -> protocols -> provider
```

Avoid:

```text
GUI -> Ollama HTTP
GUI -> raw provider JSON
GUI -> if provider == "ollama"
```

Provider-specific differences should be visible through descriptors,
capabilities, status, operations, and errors.

## Public API Caution

Names in the public API are expensive to rename. Before exporting a new concept,
decide whether it is:

- a core Noema concept;
- a model-lifecycle concept;
- a provider implementation detail;
- a temporary GUI concern.

Prefer keeping implementation details inside provider modules until repeated use
proves that they deserve a neutral Noema name.
