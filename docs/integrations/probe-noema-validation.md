# Probe As Noema Consumer

This report treats Probe as the first real consumer of Noema. The goal is not to
maximize code reuse. The goal is to validate whether Noema's public contracts are
actually reusable without making Noema absorb Probe's product identity.

Invariant:

```text
Probe must become thinner.
Noema must not become Probe.
```

## Current Integration State

Probe already depends on Noema through its project dependency:

```text
noema @ file:///home/gduval/dev/noema
```

Probe's interactive chat path already uses:

- `ResourceSession`
- `TerminalRenderer`
- `ResourceDescriptor`
- `ResourceRequest`
- `ResourceExecution`
- `ResourceResponse`
- `ResourceError`
- `ExecutionMetrics`
- `SlashCommand`

This means Noema is already used for the generic session loop, slash command
surface, terminal rendering, resource description, error presentation, and
metrics model in Probe chat.

## Responsibility Audit

| Responsibility | Current owner | Recommended owner | Reason |
| --- | --- | --- | --- |
| Interactive chat loop | Noema via `ResourceSession` | Noema | Stable Noema concept: resource session. Already reused. |
| Default chat commands | Noema | Noema | `/help`, `/resource`, `/metrics`, `/clear`, and `/quit` are generic session commands. |
| Probe `/model` command | Probe extension over Noema | Probe | It exposes Probe's active Ollama model, not a generic Noema command yet. |
| Terminal chat rendering | Noema via `TerminalRenderer` | Noema | Stable Noema concept: terminal UX for resource execution. Already reused. |
| Resource descriptor | Probe adapter using Noema model | Shared | Probe owns concrete values; Noema owns the descriptor shape. |
| Chat execution result | Probe adapter using Noema model | Shared | Probe owns Ollama call and prompt assembly; Noema owns execution/response/error/metrics contracts. |
| Metrics formatting | Noema | Noema | Stable Noema concept. Probe now delegates compact formatting and duration formatting to Noema. |
| Provider error presentation | Noema shape, Probe mapping | Shared | Probe maps Ollama runtime failures into `ResourceError`; Noema renders them. |
| Ollama generation HTTP call | Probe | Probe for now | Noema does not yet expose a generic execution provider for Ollama. Do not move until a repeated consumer needs it. |
| Ollama model listing for Probe CLI | Probe | Probe for now | Probe's `models` command is a local convenience. Noema lifecycle may inform this later, but it is not yet the same concept. |
| Prompt discovery and selection | Probe | Probe | Probe-specific workspace and prompt library behavior. |
| Prompt rendering for conversation history | Probe | Probe | Probe's assistant behavior and French prompt framing are product-specific. |
| Run persistence | Probe | Probe | Probe owns run archive format and workspace layout. |
| Characterization campaigns | Probe | Probe | This is Probe's domain behavior, not Noema infrastructure. |
| `run` and `ask` one-shot commands | Probe | Missing Noema abstraction candidate | They duplicate parts of execution rendering/metrics handling, but Noema does not yet provide a one-shot runner API. Observe before extracting. |
| Legacy `chat_render.py` helpers | Probe | Candidate removal | Some helpers appear obsolete after `ResourceSession` adoption. Remove only after checking external imports and tests. |
| Response prefix and color policy | Probe | Probe | `model> response` and Probe color options are product language, not a generic Noema contract. |

## Migration Performed

Probe now delegates duplicated duration and compact metrics formatting to Noema:

- `format_seconds()` delegates to `noema.metrics.format_duration()`
- `format_brief_metrics()` delegates to `noema.metrics.format_compact_metrics()`

This migration is justified because metrics and duration formatting are already
stable Noema concepts and are used by `TerminalRenderer`.

## Non-Migrations

Noema should not absorb Probe's prompt workspace, prompt rendering, run storage,
characterization workflow, or local product vocabulary merely because some code
looks reusable.

Similarity is not enough. A responsibility should move to Noema only when it
represents the same Noema concept across consumers.

## Open Observations

`run` and `ask` are the next useful pressure point. They are resource executions
without a persistent interactive session. If Probe and another consumer both need
the same shape, Noema may need a small one-shot execution helper.

Do not add that helper speculatively. First observe:

- whether the same execution/reporting flow appears outside Probe;
- whether `TerminalRenderer` should render one-shot executions differently from
  interactive turns;
- whether saving outputs remains application-owned.

## Success Criterion

Noema succeeds when Probe can remove generic infrastructure while keeping its own
identity:

- Probe keeps prompts, characterization, persistence, model choice, and adapter
  behavior.
- Noema provides session loop, resource contracts, command framework, metrics,
  errors, and reusable rendering.

If future consumers need contradictory changes, Noema should stay small and
neutral rather than becoming a Probe-specific framework.
