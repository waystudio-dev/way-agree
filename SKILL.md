---
name: way-agree
description: >-
  Local blind multi-AI review and decision workbench across official installed
  AI CLIs (claude, codex, grok, agy; Gemini (optional), prompt-only). Supports
  decision tradeoffs, proposal/draft stress-testing, and code reviews with
  Anonymous Round 2 cross-examination, optional local Citation check, one clear
  Verdict card, and a copyable Handoff brief (AGENT_BRIEF) — zero extra API keys.
---

# WayAgree Skill

Use `way-agree` (or `python3 -m way_agree`) whenever the user wants an independent second opinion across multiple subscribed AI CLIs — for important decisions, proposals/drafts, or code reviews — returning one concise Verdict card and a copyable Handoff brief (`AGENT_BRIEF`) that preserves real disagreements.

## Core Principles

1. **Official read-only CLIs and distinct labs.** Default `auto` selects at most one enforced read-only CLI per provider (up to three seats) and requires at least two distinct AI labs unless `--allow-single-lab` is explicitly requested.
2. **Blind Round 1, Anonymous Round 2.** Gather independent viewpoints first, then anonymize peers as `Proposal A / B / C` to surface assumption flaws without deferring to model identity. Preserve unresolved splits rather than forcing unanimity.
3. **Citation check when code/files are attached.** Verify `file:line` references and inline snippets locally against the frozen snapshot (`VERIFIED` / `RELOCATED` / `UNSUPPORTED` / `UNCHECKED`).
4. **Faithful Handoff brief.** Return the `AGENT_BRIEF` block from `RESOLUTION.md` verbatim so the user's primary AI accounts for unresolved concerns and discarded citations.

## Verdict Display Labels

- `PASS` → `可以推进` / `Ready`
- `DO_NOT_SHIP` → `先别推进` / `Hold` (code/diff context: `先修再发` / `Fix first`)
- `NEEDS_DECISION` → `需你拍板` / `Your call`
- `INCOMPLETE` → `信息不全` / `Incomplete`

## Workflow

```bash
# 1. Check which official local AI CLIs are installed and ready
way-agree doctor --probe

# 2. Run a blind multi-AI review on any important decision
way-agree ask "One-time purchase or monthly subscription for an early product?" --open

# 3. Stress-test a proposal or draft with attached local files
way-agree ask "What assumptions could break this launch plan?" --files "docs/plan.md" --open

# 4. Review code changes against main (committed + staged + unstaged + untracked)
way-agree review --diff main --converge --open

# 5. Standalone Citation check on any pasted or saved AI review
way-agree check --fixture fake-citation
gh pr checkout 123 && gh pr view 123 --comments | way-agree check

# 6. Offline demos (no network, no API keys)
way-agree ask --demo                      # default: non-code pricing decision (Your call)
way-agree ask --demo --demo-preset tech   # tech tradeoff: SQLite vs Postgres (Hold)
way-agree review --fixture fake-citation  # code review with citation check

# 7. Retry a failed seat or reopen a finalized board
way-agree retry --board-dir <BOARD_DIR> --seat codex
way-agree reopen --board-dir <BOARD_DIR> --reason "Updated proposal"
```

Report the `RESOLUTION.md` verdict, the verbatim Handoff brief (`AGENT_BRIEF`), any discarded `UNSUPPORTED` citations, and the `MEETING_BOARD.md` link concisely to the user.
