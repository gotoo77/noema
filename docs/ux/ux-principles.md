# Noema UX Principles

This document captures product experience principles for Noema. It is not an
architecture document and not an API contract. Its purpose is to keep Noema's
interfaces aligned with the domain model while making user-facing behavior clear,
honest, and trustworthy.

## Product Direction

Noema is a resource experience layer, not only a model tool.

The root user-facing concept is `Resource`. Models are one specialized resource
type. The interface should introduce broad concepts before specialized ones:

```text
Resources
  Models
  OCR
  Speech
  Search
  Solvers
  Tools
```

Do not expose future resource categories before they exist. Leave the navigation
ready for them.

## Feedback

A user action must produce visible feedback immediately.

For long operations, the interface must react before the provider emits its first
progress event. A minimal local state such as "Connecting to provider..." is
better than silence.

Long operations must never appear to freeze the page. Disable repeated actions
while an operation is active, show that the request was accepted, and transition
to provider progress when it arrives.

## Language

The interface should describe user actions and outcomes, not internal states.

Prefer:

- Model installed
- Model already installed
- Installing model
- Uninstalling model
- Install failed

Avoid making users interpret raw domain statuses such as:

- running
- succeeded
- failed

Domain states remain useful internally. User-facing labels should translate them
into natural product language.

## Provider Honesty

Provider limitations must be explained, not hidden.

A missing provider capability is not necessarily an error. If a provider does not
support a remote catalog, say so and give the user the right manual path.

Provider-scoped failures must not be presented as global resource truth. If
Ollama cannot install a model identifier, say that it was not found in Ollama,
not that the resource cannot exist anywhere.

Do not invent data to make the interface feel complete. In particular, inventory
and catalog are different:

- inventory is what the provider currently has;
- catalog is what the provider can discover or request from a broader set.

## Operation Semantics

Successful operations can have different product meanings.

An operation may succeed because work was performed. It may also succeed because
no work was required. The UI should distinguish these outcomes when the provider
can report them.

Examples:

- Model installed
- Model already installed
- Model uninstalled

Do not add new domain states prematurely for every product nuance. Prefer a local
presentation mapping until repeated cases prove a shared domain concept.

## Progressive Disclosure

Show operational facts at the level where they help the user decide what to do.

Provider status should be easy to scan: provider name, running state, location,
model count, and storage usage are primary. Low-level capability declarations are
useful, but may belong behind provider details once they compete with common
tasks.

The default view should optimize for the current task. Detailed diagnostics can
exist without dominating the first screen.

## Consistency

Use symmetric vocabulary for symmetric actions.

If the interface says "Install", the inverse should be "Uninstall", not a vague
verb such as "Remove". Use explicit labels when an operation has storage or local
machine consequences.

Specialized views should remain aligned with the resource shell:

```text
Noema Resource Manager
  Models
    Install model
    Installed Models
```

This keeps the current experience honest while preserving room for future
resource types.
