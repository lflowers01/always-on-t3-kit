---
name: codebase-design
description: Design and refactor codebases around Ousterhout deep modules, narrow interfaces hiding real complexity, and mechanically enforced module-boundary seams.
---

# Codebase Design

Optimize module boundaries so readers hold less state in their heads and changes stay localized.

## Core Principles

1. **Build deep modules (Ousterhout).**
   - A deep module pairs a small, simple public interface with substantial internal functionality.
   - Avoid shallow modules (pass-through wrappers, 1-line helper classes, excessive indirection) whose interface is nearly as complex as their implementation.
   - Combine tightly coupled steps that share the same hidden representation instead of splitting them along temporal order ("phase 1", "phase 2") when they leak internal formats across the seam.

2. **Keep interfaces narrow and hide real complexity.**
   - Hide retries, caching, serialization, locking, and storage formats inside the owning module.
   - Expose task-level operations and explicit domain types at the boundary rather than leaking raw DB rows, wire payloads, or half-initialized structs.
   - Pull complexity downward: make the module handle edge cases internally so callers stay simple.

3. **Enforce module seams mechanically.**
   - Documented boundaries rot without automated checks. Enforce allowed dependency directions in CI:
     - **JS/TS:** `dependency-cruiser` rules blocking forbidden cross-layer or circular imports.
     - **Python:** `import-linter` contracts (`layers`, `independence`, `forbidden`).
     - **Go / Rust:** `internal/` packages or workspace crate boundaries.
   - Every cross-module call should go through the target module's public entry point, never deep into private internals.

## Design Review Red Flags

- A change to one internal data structure forces edits across 4+ modules.
- Multiple modules re-parse or re-validate the same raw input.
- Pass-through functions forward arguments unchanged through 3+ layers.
- Circular imports or "shared/utils" dumping grounds hide ownership.
