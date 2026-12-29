# WayAgree

[![CI](https://github.com/waystudio-dev/way-agree/actions/workflows/ci.yml/badge.svg)](https://github.com/waystudio-dev/way-agree/actions/workflows/ci.yml)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-2D6DF6)
![Zero Dependencies](https://img.shields.io/badge/dependencies-0-10B981)
[![License: MIT](https://img.shields.io/badge/license-MIT-F4F5F6)](LICENSE)

**Don't trust one AI? Let the ones you already pay for debate blindly, cross-examine anonymously, and hand back one honest Decision Card — zero extra API keys.**

> 中文简介：信不过单个 AI？一条命令，拉起你**已经付费的 Claude / Codex / Grok / Antigravity** 各自盲答、匿名互批（不准拍马屁），**不吐 3000 字长文，只给你一张看清共识与分歧的 3 秒结论卡 + 一键交接摘要**；审代码时后台自动拦截胡编的行号，额外 API 花费 **\$0**。

![WayAgree Live Decision Board](docs/board-preview.png)

---

## Try It in 5 Seconds (Offline, Zero API Keys)

Requires **Python 3.10+**, zero third-party dependencies.

```bash
git clone https://github.com/waystudio-dev/way-agree.git
cd way-agree

# 1. Watch a 2-round blind debate with anonymous cross-examination & preserved split
python3 -m way_agree ask --demo

# 2. Watch a hallucinated code citation get killed deterministically (no LLM judge)
python3 -m way_agree review --fixture fake-citation
```

You get a crisp Decision Card (`PASS` / `DO_NOT_SHIP` / `NEEDS_DECISION` / `INCOMPLETE`) plus a copyable **`AGENT_BRIEF`** handoff block that preserves unresolved disagreements — never forcing fake unanimous agreement.

---

## How It Works (Why It Beats "Just Ask One More AI")

1. **Uses subscriptions you already pay for (`$0` extra API bills)** — invokes the official read-only `claude`, `codex`, `grok`, and `agy` CLIs (`gemini` is prompt-only and opt-in). Refuses to pretend 1 provider talking to itself is a multi-AI debate (requires ≥ 2 distinct AI labs unless `--allow-single-lab` is passed). See [SECURITY.md](SECURITY.md).
2. **Blind Round 1 → Anonymous Adversarial Round 2** — Round 1 collects independent answers (recommendation, key assumption, flip condition). Round 2 hides model names (`Proposal A / B / C`), forbids polite flattery, and asks each seat to attack the sharpest flaw that would reverse the conclusion.
3. **Deterministic zero-LLM citation referee (for code reviews)** — verifies every cited `file:line` and inline snippet against the frozen snapshot before Round 2 (`VERIFIED` / `RELOCATED` ±15 lines unique match / `UNSUPPORTED` killed / `UNCHECKED` beyond 2,000-line cap).
4. **3-second Decision Card + `AGENT_BRIEF` handoff** — no 3,000-word chairman essay smoothing away real splits. One copyable block carries the verdict, unresolved objections, ignored fake citations, and verification step straight back into your active coding agent.
5. **Minimal bilingual live board (`中 / EN`)** — token-protected `127.0.0.1` web viewer with real-time SSE updates, 1-click Agent Handoff copy, and an honest token/resend receipt.

---

## Install & Everyday Commands

```bash
# Install cleanly (use pipx on PEP 668 Homebrew Python)
pipx install -e .

# Check which local AI CLIs are installed and authenticated
way-agree doctor --probe

# Ask ANY decision / architecture / plan question and watch the live board
way-agree ask "Should a 50k-user SaaS start with SQLite or Postgres?" --open

# Attach files or a git diff to a debate
way-agree ask "Any race conditions in this cache layer?" --files "src/cache/*.py" --open

# Multi-AI read-only code review (committed + staged + unstaged + untracked vs. main)
way-agree review --diff main --converge --open

# Bonus: 0.1ms standalone zero-LLM citation check on ANY AI review text
way-agree check --fixture fake-citation
pbpaste | way-agree check
gh pr checkout 123 && gh pr view 123 --comments | way-agree check
```

Honesty note on `check`: a real `file:line` does not prove a bug is real — `check` gates citations, not conclusions. Lines beyond the 2,000-line snapshot cap or unknown suggested snippets are marked `UNCHECKED` (exit code `3`); pass `--strict-snippets` to reject missing snippets outright.

---

## Exit Codes (CI-Friendly)

| Code | Meaning |
| --- | --- |
| `0` | `PASS` / `LOCKED` (`ask`/`review`/`converge`/`run`), all citations verified (`check`), or healthy `doctor --probe` |
| `1` | `INCOMPLETE`, runtime error, all seats failed (`run`), or `--strict` lock refused |
| `2` | `DO_NOT_SHIP` (verified blocking objection remains), or `UNSUPPORTED` fake citation found (`check`) |
| `3` | `NEEDS_DECISION` (open remarks / partial coverage / failed subset in `run`), or `UNCHECKED` citation (`check`) |

---

## Use as an Agent Skill

Bundled [SKILL.md](SKILL.md) lets you call WayAgree directly inside Claude Code, Codex, or Antigravity whenever you want a second opinion without leaving your chat. The skill hands back the exact **`AGENT_BRIEF`** so unresolved disagreements never get silently dropped.

---

## License

[MIT](LICENSE)
