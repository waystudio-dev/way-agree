# WayAgree

[![CI](https://github.com/waystudio-dev/way-agree/actions/workflows/ci.yml/badge.svg)](https://github.com/waystudio-dev/way-agree/actions/workflows/ci.yml)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-2D6DF6)
![Zero Dependencies](https://img.shields.io/badge/dependencies-0-10B981)
[![License: MIT](https://img.shields.io/badge/license-MIT-F4F5F6)](LICENSE)

**Don't leave important calls to one AI.**
A local blind review and decision workbench across the official AI CLIs you already subscribe to. Each model answers independently, reviews peers anonymously, preserves real disagreements, and returns one concise Verdict card plus a copyable Handoff brief — with zero extra API keys.

> **中文简介**：重要的判断，别只问一个 AI。**WayAgree** 是一个运行在你本机的跨 AI 独立复核与决策工作台：用一条命令把已订阅的 **Claude、Codex、Grok、Antigravity**（以及可选的 **Gemini**）放到同一张桌子上。首轮独立盲答，次轮匿名互审，保留真实分歧，最终给你一张清晰的裁决卡和一段可直接贴回主力 AI 的交接摘要，额外接口费用为 **\$0**。

![WayAgree Local Workbench Preview](docs/board-preview.png)

- **Multi-provider blind review.** Collects independent Blind Round 1 answers before anonymizing peers (`Proposal A / B / C`) for Anonymous Round 2. Minority concerns remain visible instead of being smoothed into artificial agreement.
- **Built for real decisions, not just code.** Weigh product and pricing tradeoffs, stress-test proposals or drafts, or review code changes. `ask --files` preserves Blind Round 1 and Anonymous Round 2 for documents and drafts; `review` (or `ask --diff` / `ask --code-review`) enables the local Citation check verifying referenced files and line numbers before Round 2.
- **Uses subscriptions you already pay for.** Runs locally across unmodified official CLIs (`claude`, `codex`, `grok`, `agy`, and optional `gemini`), paired with a local web board. Default auto-selected seats enforce read-only mode via CLI/sandbox flags; optional `gemini` uses prompt-level read-only guidance only when explicitly enabled. No extra API keys, no credential harvesting, and no external WayAgree server.

---

## Three Ways People Use WayAgree

| Scenario | What you bring | What you get |
| --- | --- | --- |
| **Decisions** | Pricing, roadmap, partnership, or resource tradeoffs (`way-agree ask "<question>"`) | Each seat's recommendation, key assumption, and flip condition — plus a clear `Your call` / `Ready` / `Hold` verdict |
| **Proposals & drafts** | Plans, PRDs, research reports, or important writing (`way-agree ask "<prompt>" --files "*.md"`) | Anonymous assumption critiques and blind spots surfaced before others ask them |
| **Code & change review** | Git diffs or source files (`way-agree review --diff main`) | Verified code objections with local Citation check discarding nonexistent files or out-of-range lines |

---

## Try It in 5 Seconds (Offline)

Requires **Python 3.10+** with zero third-party runtime dependencies.

```bash
git clone https://github.com/waystudio-dev/way-agree.git
cd way-agree

# 1. Default non-code decision demo (One-time purchase vs Subscription -> Your call)
python3 -m way_agree ask --demo

# 2. Technical tradeoff demo (SQLite vs Postgres -> Hold)
python3 -m way_agree ask --demo --demo-preset tech

# 3. Code review fixture showing local Citation check on a nonexistent line
python3 -m way_agree review --fixture fake-citation
```

Each run writes a Verdict card (`Ready` / `Hold` / `Your call` / `Incomplete`), a full `MEETING_BOARD.md`, and a copyable Handoff brief (`AGENT_BRIEF`) in `RESOLUTION.md`.

---

## Everyday Usage

```bash
# Install cleanly (recommended with pipx on Homebrew/managed Python environments)
pipx install -e .

# Check which official local AI CLIs are installed and ready
way-agree doctor --probe

# Start a blind multi-AI review on any important decision
way-agree ask "One-time purchase or monthly subscription for an early product?" --open

# Stress-test a proposal or draft by attaching local documents
way-agree ask "What assumptions could break this launch plan?" --files "docs/plan.md" --open

# Review code changes against main (committed + staged + unstaged + untracked)
way-agree review --diff main --converge --open

# Standalone Citation check on any pasted or saved AI review
way-agree check --fixture fake-citation
pbpaste | way-agree check
gh pr checkout 123 && gh pr view 123 --comments | way-agree check
```

---

## Technical Details

### How the Protocol Works

1. **Provider diversity by default.** Default `--models auto` selects at most one enforced read-only CLI per provider (up to three seats) and requires at least two distinct AI labs unless `--allow-single-lab` is explicitly passed. Optional `gemini` is prompt-level read-only only and must be explicitly enabled (see [SECURITY.md](SECURITY.md) for the full read-only matrix).
2. **Blind Round 1, Anonymous Round 2.** Round 1 gathers independent recommendations, key assumptions, and flip conditions. Round 2 replaces model names with `Proposal A / B / C` and asks each seat to examine the assumptions most likely to reverse the conclusion. `ask --files` keeps this full two-round debate for ordinary documents and drafts.
3. **Citation check (in code-review mode).** In `review`, `ask --diff`, or `ask --code-review`, every cited `file:line` and inline snippet is checked locally against the frozen snapshot with zero LLM involvement (each inline snippet bound strictly to its own citation):
   - `VERIFIED`: file, line, and snippet match the snapshot.
   - `RELOCATED`: unique snippet match relocated within ±15 lines.
   - `UNSUPPORTED`: nonexistent file or out-of-range line (discarded from blocking votes).
   - `UNCHECKED`: lines beyond the 2,000-line snapshot cap or suggested snippets not yet present in the file. Pass `--strict-snippets` to reject missing snippets outright.
4. **Local bilingual web board (`中 / EN`).** Binds strictly to `127.0.0.1` with a fresh random session token per run, `Host`/`Origin` checks, live SSE updates, one-click Handoff brief copy, and a transparent token/resend receipt.

Note on `check`: confirming that a `file:line` exists does not confirm a bug is real — `check` verifies citations, not conclusions.

### Verdict Labels & Exit Codes (CI-Friendly)

Internal enum values and exit codes stay stable across all scenarios:

| Internal Enum | Display (General / Code) | Exit Code | Meaning |
| --- | --- | --- | --- |
| `PASS` | `可以推进` / `Ready` | `0` | Agreed with zero verified blockers (or all citations verified in `check`) |
| `INCOMPLETE` | `信息不全` / `Incomplete` | `1` | Seat failed or pending, runtime error, or `--strict` lock refused |
| `DO_NOT_SHIP` | `先别推进` / `Hold` *(code: `先修再发` / `Fix first`)* | `2` | Verified blocking objection remains (or `UNSUPPORTED` citation in `check`) |
| `NEEDS_DECISION` | `需你拍板` / `Your call` | `3` | No hard blocker, open remarks or partial coverage remain (or `UNCHECKED` in `check`) |

### Installation Note (PEP 668)

On Homebrew or Debian/Ubuntu systems that enforce PEP 668 externally managed Python environments, prefer `pipx install -e .` or a dedicated virtual environment rather than `pip install` into system Python.

### Use as an Agent Skill

Bundled [SKILL.md](SKILL.md) lets Claude Code, Codex, or Antigravity invoke WayAgree directly from an active session and return the exact Handoff brief (`AGENT_BRIEF`) without dropping unresolved concerns.

---

## License

[MIT](LICENSE) · Crafted by [Way Studio](https://waystudio.dev/software)
