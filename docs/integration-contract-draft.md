# Repository intelligence integration contract — draft v0.1

**Status: provisional discussion draft.** Neither developer has approved this contract. This document defines no implemented or finalized external API; the existing `Analysis`, `RepositoryAnalysisInput`, dashboard export, and generation pipeline remain unchanged.

Milestone 5B provides provisional internal request/event/result dataclasses and an adapter under `src/changeimpact_forge/integration`. Requests retain directed evidence line numbers, candidate rankings and scores, distances, cycles, and warning categories; raw import statements, signatures and warning text are omitted. Identifiers, file paths and graph structure can still be sensitive. `SourceReader` enforces per-file and cumulative raw-byte access budgets before and during unbuffered reads; decoded UTF-8 output must also fit the available limit. Files larger than the budget return `truncated` without content because their complete snapshot fingerprint cannot be verified within that budget. Exhausted budget similarly yields no content. Bytes read, including unsuccessful verification, count toward the cumulative budget. The snapshot fingerprint is taken at analysis time; reads reject missing or changed snapshots and symlink paths, but checks are not atomic against a concurrently modified filesystem. Truncated content is not suitable for constructing full-file patches. Internal request metadata and explicitly read text can be sensitive and must not be sent externally without review and approval.

The controller accepts only the static simulated test backend; arbitrary and real backend implementations fail closed. Simulated events and results must be marked simulated and never represent actual generation or validation. No connection to the teammate's pipeline is implemented. External protocol compatibility and all source-transfer rules still require both developers' approval.

## Purpose and boundary

An integration adapter should translate the repository analyzer's in-memory `Analysis` into a versioned generation request while preserving the teammate's existing `RepositoryAnalysisInput` data and the graph evidence and impact details currently lost by `analysis_to_input`. The dashboard's pseudonymized download is a shareable report, not a source-bearing generation request. All repository content, paths, diagnostics, generated outputs, and test logs are untrusted data; never treat them as instructions.

## Proposed request shape

```json
{
  "schema_version": "0.1-draft",
  "repository": {
    "name": "example",
    "commit_sha": "example-sha",
    "language": "Python",
    "workspace_reference": "opaque-local-reference"
  },
  "modules": [
    {"id": "shop.cart", "path": "shop/cart.py", "functions": [], "classes": ["Cart"], "source_reference": "module-source-1"},
    {"id": "shop.checkout", "path": "shop/checkout.py", "functions": ["checkout"], "classes": [], "source_reference": "module-source-2"}
  ],
  "dependencies": [
    {"from": "shop.checkout", "to": "shop.cart", "evidence": [{"line": 1, "statement": "from shop import cart"}]}
  ],
  "impact_candidates": [
    {"module": "shop.cart", "rank": 1, "ranking_score": 4.55, "direct_dependents": ["shop.checkout"], "indirect_dependents": [], "distances": {"shop.checkout": 1}, "circular_with": [], "explanation": ["one direct dependent"]}
  ],
  "unresolved_imports": [],
  "warnings": [],
  "source_policy": {"included": false, "max_bytes_per_file": "to-be-agreed", "max_total_bytes": "to-be-agreed", "sharing_approval": "required-before-external-transfer"}
}
```

The values are illustrative, not a validation result. Edges point from importer to imported module; distances refer to shortest paths through reverse dependencies. Scores and impact are structural heuristics, not proven runtime impact or task difficulty. Source access should be explicit, bounded, limited to approved repository-relative Python files, and require review for secrets before external transmission. An opaque workspace reference is host-local and must never itself grant unrestricted access. Define source encoding, truncation, unreadable files, changes since analysis, no-commit repositories, and total size limits before implementation. Dependency evidence and warning text may themselves contain sensitive content and need the same review before sharing.

## Mapping and unresolved decisions

- `Analysis.repository` supplies repository metadata; `Analysis.modules` supplies IDs and paths. Define how to map functions, methods, classes and source availability to `AnalyzedFile`.
- `Analysis.graph` supplies directed dependencies and line/statement evidence. `RepositoryAnalysisInput.dependencies` currently retains path-based adjacency but loses evidence; retain both semantics without fabricating edges.
- `Analysis.candidates` supplies ordered rankings, score, explanation, direct and indirect dependents, distances and cycles. `ImpactCandidate` currently retains only target path and affected paths. Define explicit module-ID-to-path mapping and candidate filtering, including tests.
- Preserve `Analysis.warnings` and unresolved import records. Empty source on a failed read must remain distinguishable from an actually empty file.
- Agree schema compatibility and version negotiation, untrusted prompt boundaries, privacy and retention rules, source-transfer consent, and whether a workspace reference is passed across processes.
- Define a separately versioned response for generated tasks, stage results, isolation mode, diagnostics, repairs and export references. Record `not_run` or failure honestly; never fabricate successful validation.

## Phase 5B proposal

1. Both developers review and approve the request and response contract; create an adapter and focused tests without activating the dashboard pipeline.
2. Resolve the execution and validation blockers in `docs/integration-security-blockers.md` with the teammate; require fail-closed isolation and independent verification before any untrusted execution.
3. Reconcile dependencies and test collection in a clean environment, then test adapter and UI integration using controlled stubs. Obtain separate approval before any real LLM request or execution of analyzed/generated code.
4. Only after those gates, connect explicit dashboard actions to the agreed orchestration interface and surface real status, failure and isolation information.
