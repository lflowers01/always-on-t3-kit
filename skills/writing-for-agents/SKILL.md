---
name: writing-for-agents
description: Write and edit concise, high-adherence agent instructions, SKILL.md files, AGENTS.md rules, and system prompts by managing context load vs cognitive load.
---

# Writing for Agents

Write instructions that change agent behavior reliably with minimal context cost.

## Core Principles

1. **Manage context load vs cognitive load.**
   - Context load is raw token count injected on every turn (frontmatter descriptions, always-loaded rule files).
   - Cognitive load is competing rules, ambiguity, buried conditions, and duplicated constraints. High cognitive load degrades adherence faster than token count alone.
   - Keep passive frontmatter descriptions short and sharply scoped to trigger conditions; move detailed workflows into the body or referenced docs.

2. **Use context pointers over inline duplication.**
   - Store each canonical rule, command, or schema in one place and point to its exact path or CLI command.
   - Never paste copies of shared rules across multiple skills or `AGENTS.md` files; copies drift and create contradictory instructions.

3. **Lead with concrete verbs, not negation.**
   - State the required action first (`Run pytest`, `Write to docs/spec.md`, `Return the commit SHA`) instead of listing what to avoid (`Don't forget to test`, `Avoid vague output`).
   - Reserve explicit prohibitions (`Never ...`, `Do not ...`) for hard safety, security, or irreversible boundaries.

4. **Prune sentence-level no-ops.**
   - Test every sentence: "If I delete this line, what concrete mistake will the agent make?"
   - Cut filler preambles, motivational slogans, generic quality platitudes ("write clean, maintainable code"), and restatements of adjacent bullets.

## Pre-Save Audit

- Frontmatter `description` names concrete triggers and stays compact.
- Manual-only slash skills include `disable-model-invocation: true` so they add zero passive routing noise.
- Every rule lives in one canonical home with pointers elsewhere.
- Each remaining sentence specifies an observable check, decision boundary, or command.
