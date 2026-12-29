---
name: way-agree
description: >-
  Run read-only blind multi-AI debates and code/plan reviews across locally installed
  AI CLIs (claude, codex, grok, agy; optional prompt-only gemini) with anonymous
  anti-sycophancy cross-examination, deterministic fake-citation referee, 3-second
  Decision Card, and copyable AGENT_BRIEF handoff — zero extra API keys.
---

# WayAgree Skill

Use `way-agree` (or `python3 -m way_agree`) whenever the user doesn't trust a single AI answer and wants multiple subscribed AI CLIs to debate blindly, cross-examine each other anonymously, and return one honest Decision Card plus an `AGENT_BRIEF` handoff.

## Core Rules

1. **Official CLIs only, strictly read-only, real diversity**: Default `auto` picks at most 1 enforced read-only CLI per provider (up to 3 seats) and requires ≥ 2 distinct labs unless `--allow-single-lab` is explicitly requested.
2. **Blind Round 1 → Anonymous Adversarial Round 2**: Never flatter other proposals; preserve unresolved splits honestly instead of forcing fake consensus.
3. **Evidence-verified code objections**: When code/diff/files are attached, `file:line` citations and inline snippets are verified deterministically against the frozen snapshot (`VERIFIED` / `RELOCATED` / `UNSUPPORTED` / `UNCHECKED`).
4. **Preserve splits on handoff**: Always return the **`AGENT_BRIEF`** from `RESOLUTION.md` verbatim so the executing agent never ignores unresolved objections or killed fake citations.

## Workflow

```bash
# 1. Verify which local AI CLIs are installed and ready
way-agree doctor --probe

# 2. Debate any question, plan, or tradeoff (blind + anonymous cross-exam + live board)
way-agree ask "Should a 50k-user SaaS start with SQLite or Postgres?" --open

# 3. Review code changes against main (committed + staged + unstaged + untracked)
way-agree review --diff main --converge --open

# 4. Zero-LLM citation check on any pasted/saved AI review
way-agree check --fixture fake-citation
gh pr checkout 123 && gh pr view 123 --comments | way-agree check

# 5. Offline demos (zero network, zero API keys)
way-agree ask --demo
way-agree review --fixture fake-citation

# 6. Retry a failed seat or reopen a finalized board
way-agree retry --board-dir <BOARD_DIR> --seat codex
way-agree reopen --board-dir <BOARD_DIR> --reason "Updated proposal"
```

Report the `RESOLUTION.md` verdict (`PASS` / `DO_NOT_SHIP` / `NEEDS_DECISION` / `INCOMPLETE`), the `AGENT_BRIEF` handoff block, any killed `UNSUPPORTED` citations, and the `MEETING_BOARD.md` link plainly to the user.
