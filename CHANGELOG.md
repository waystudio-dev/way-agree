# Changelog

All notable changes to **WayAgree** will be documented in this file.

## [0.6.1] - 2026-12-30

### Fixed
- **Strict per-citation inline snippet binding** (`way_agree/referee.py`): removed the cross-file heuristic so every quoted snippet is strictly verified against its owning `file:line` citation, blocking same-line cross-file evidence borrowing in both strict and lenient modes.
- **Unicode / Chinese filename citations** (`way_agree/referee.py`, `way_agree/cli.py`): updated `FILE_LINE_RE` to match Unicode word characters (e.g. `数据.py:999`) without false-matching bare words or IPs, and added Windows UTF-8 reconfiguration for `sys.stdin`.
- **Moderator Notes in stateless Round 2+ prompts** (`way_agree/board.py`): included `## Moderator Notes` on the `stateless_compact` prompt path used by Grok and Gemini, and bounded `resuming` notes to `[round_num - 1, round_num]`.
- **Stale `INCOMPLETE` decision card invalidation** (`way_agree/board.py`, `way_agree/runner.py`, `way_agree/server.py`): added `clear_stale_decision_card()` and `decision_card_is_stale()` so vote mutations/retries clear outdated cards, successful `retry_seat()` rebuilds the latest `decision_card` while keeping `status=OPEN`, and `server.build_snapshot()` hides stale cards.
- **Ordinary document attachments stay in anonymous debate mode** (`way_agree/board.py`, `way_agree/cli.py`): decoupled `code_access` from `bool(context_blocks)` so `ask --files README.md` preserves Blind Round 1 and Anonymous Round 2 peer review; added explicit `--code-review` on `ask` (while `review` and `ask --diff` keep strict citation checking enabled).
- **Read-only boundary alignment** (`README.md`, `docs/privacy.html`): clarified that default auto-selected CLIs (`claude`, `codex`, `grok`, `agy`) enforce read-only mode via CLI/sandbox flags, while optional `gemini` uses prompt-level read-only guidance only when explicitly enabled.

### Added
- Website social share metadata and icons (`docs/index.html`, `docs/assets/og-agree.jpg`, `docs/assets/apple-touch-icon.png`).

## [0.6.0] - 2026-12-30

### Changed
- **Repositioned as a universal local decision workbench** (`Don't leave important calls to one AI.` / `重要的判断，别只问一个 AI。`), giving equal weight to **Decisions**, **Proposals & drafts**, and **Code & change review** rather than framing the product purely as a code-review tool.
- **Non-code default offline demo**: `way-agree ask --demo` now runs a pricing tradeoff decision (`One-time purchase vs Subscription` → `NEEDS_DECISION` / `Your call`, exit code `3`). The original `SQLite vs Postgres` demo remains available via `--demo-preset tech` (exit code `2`).
- **Unified terminology & 4-state verdict labels** across CLI, web workbench, README, SKILL, and standalone website: `Handoff brief` / `交接摘要`, `Ready` / `可以推进`, `Hold` / `先别推进` (code context: `Fix first` / `先修再发`), `Your call` / `需你拍板`, and `Incomplete` / `信息不全`.
- **Way Studio craft upgrade for the local web workbench (`way_agree/web/`)**: smoked-glass Obsidian cards with zero harsh colored borders, official `W / AGREE` emblem, sliding segmented toggles, monochrome provider icons, fixed sticky header/sidebar, and mobile 390px topbar polish.
- **Standalone static product website (`docs/`)**: bilingual EN/中文 showcase covering Overview, How, Cases (3-state interactive switcher), and Start, plus privacy page, 404, `_headers`, and updated 2× Retina workbench previews (`2560×1640`).
- Synced `tests/` and `.github/scripts/browser_smoke.py` + `.github/workflows/ci.yml` to the new demo presets and labels.

## [0.5.2] - 2026-12-30

### Added
- **Universal debate command (`way-agree ask`)** with offline 2-round demo (`--demo`), file/diff attachment (`--files`, `--diff`), and live local board (`--open`).
- **Multi-lab diversity guard**: default `auto` picks at most 1 seat per AI lab (up to 3 distinct providers) and refuses single-lab panels unless `--allow-single-lab` is passed.
- **Anti-sycophancy blind debate protocol**: Round 1 collects independent blind positions; Round 2 anonymizes peers as `Proposal A / B / C` and forbids flattery.
- **Deterministic zero-LLM citation referee (`way-agree check` & code reviews)**: validates `file:line` and inline snippets against the frozen snapshot (`VERIFIED`, `RELOCATED` within ±15 lines, `UNSUPPORTED` killed, `UNCHECKED` beyond 2,000-line cap).
- **3-second Decision Card & `AGENT_BRIEF` handoff**: preserves unresolved disagreements in `state.json`, `RESOLUTION.md`, `MEETING_BOARD.md`, CLI output, and 1-click copy in the web board.
- **Minimal bilingual live web board (`中 / EN`)** on `127.0.0.1` with token protection, Host/Origin validation, SSE live updates, and Way Studio VI 3.0 Obsidian Dark styling.
- **Cross-OS GitHub Actions CI**: Linux (Python 3.10–3.13), macOS, and Windows unit + fake-subprocess E2E tests, clean-room wheel install checks from empty directories, and headless Chromium Desktop + Mobile UI E2E tests.

### Fixed
- **Windows PID liveness check** (`way_agree/board.py`): replaced `os.kill(pid, 0)` (which sends `CTRL_C_EVENT` on Windows) with native Win32 `OpenProcess` / `GetExitCodeProcess`.
- **Windows port collision auto-increment** (`way_agree/server.py`): disabled `allow_reuse_address` on Windows and handled `WSAEADDRINUSE` so colliding local servers automatically advance ports.
- **Windows UTF-8 CLI output** (`way_agree/cli.py`): reconfigured `stdout` / `stderr` to UTF-8 on `os.name == "nt"`.
- **Mobile 390px layout** (`way_agree/web/app.css`): fixed horizontal overflow and tightened narrow-screen spacing.
- Closed all multi-AI audit findings around `claude` adapter clipping, concurrent `THINKING` guards, stale rerun cleanup, interleaved citation snippet binding, and `reopen` → `converge` version tracking.
