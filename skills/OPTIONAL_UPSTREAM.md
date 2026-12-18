# Optional Upstream Skills

To keep `always-on-t3-kit` lean (21 core skills) and strictly MIT compatible, third-party skill collections and copyleft skills are not vendored in this repository. Install any of the upstream packs below directly into `~/.agents/skills/` if you want them.

## Engineering Principles & Review Packs

| Pack / Skills | License | Upstream |
| --- | --- | --- |
| `pstack` (`architect`, `arena`, `babysit`, `benchmark-checklist`, `blast-radius`, `correct`, `how`, `interrogate`, `ketchup`, `recall`, `show-me-your-work`, `typescript-best-practices`, `why`, and the 17 `principle-*` skills) | MIT | https://github.com/cursor/plugins and https://github.com/michael-denyer/pstack-claude |
| `superpowers` (`brainstorming`, `writing-plans`, `executing-plans`, `subagent-driven-development`, `dispatching-parallel-agents`, `using-git-worktrees`, `finishing-a-development-branch`, `systematic-debugging`, `test-driven-development`, `verification-before-completion`, `requesting-code-review`, `receiving-code-review`) | MIT | https://github.com/obra/superpowers |
| Additional `ponytail` helpers (`ponytail-audit`, `ponytail-debt`, `ponytail-gain`, `ponytail-help`) | MIT | Upstream `ponytail` skill distribution |

## UI / Design Polish

| Skill | License | Upstream |
| --- | --- | --- |
| `impeccable` | Apache-2.0 | https://github.com/pbakaus/impeccable |
| `frontend-design` | Apache-2.0 | https://github.com/anthropics/skills |

## Anthropic Official Skills (Documents & API)

| Skills | License | Upstream |
| --- | --- | --- |
| `claude-api`, `docx`, `pptx`, `xlsx`, `pdf`, `mcp-builder`, `webapp-testing`, `skill-creator`, `discernment-nudge` | Apache-2.0 | https://github.com/anthropics/skills |

## Formal Verification (Copyleft - Install Separately)

> **License Note:** `formal-verify` is licensed under **GPL-3.0-only**, which is copyleft and intentionally excluded from this MIT-licensed starter kit. Install it directly from upstream into your local `~/.agents/skills/` directory if you want TLA+/TLC, Lean 4, and Kani workflows.

| Skill | License | Upstream |
| --- | --- | --- |
| `formal-verify` | GPL-3.0-only | https://github.com/michael-denyer/agent-formal-verify |
