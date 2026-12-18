---
name: domain-modeling
description: Establish ubiquitous domain language in GLOSSARY.md and record durable architectural choices using a strict 3-part ADR bar (context, decision, irreversible consequences).
---

# Domain Modeling

Keep domain concepts consistent across code, tests, docs, and UI, and record only durable architectural commitments.

## 1. Ubiquitous Language (`GLOSSARY.md`)

Maintain a single `GLOSSARY.md` in the repo root (or `docs/GLOSSARY.md`) whenever a project has non-trivial domain terms or state machines:

- **One term per concept:** Pick one canonical name and use it identically in types, function names, database columns, API fields, tests, and UI copy.
- **Ban synonyms:** Explicitly list deprecated or disallowed aliases next to each canonical term (for example, `Lease`, not `Token` or `SessionTicket`).
- **State invariants and boundaries:** For each core term, write a 1-2 line definition, its lifecycle states or key invariants, and one non-example if two terms are easily confused.
- **Update rule:** Update `GLOSSARY.md` in the same commit that introduces, splits, or renames a core domain entity.

## 2. Strict 3-Part ADR Bar

Write an Architecture Decision Record (`docs/adr/NNNN-short-title.md`) only for decisions that are costly to reverse (storage engines, auth/trust boundaries, public wire protocols, concurrency models, major framework choices). Skip ADRs for local or easily reversible refactors.

Every ADR must contain exactly three substantive sections:

1. **Context:** The concrete technical constraints, scale/latency targets, and operational forces driving the decision today.
2. **Decision:** The exact choice made and the scope it covers, stated in plain declarative terms.
3. **Irreversible Consequences:** What becomes hard or expensive to undo once shipped (data migration cost, lock-in, compatibility commitments, operational burden) and any exit path if one exists.

## Check Before Shipping

- Do code symbols, schema fields, and docs use the exact terms in `GLOSSARY.md`?
- Does every new ADR clearly state what is irreversible, rather than padding with generic pros/cons?
