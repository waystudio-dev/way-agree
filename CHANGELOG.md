# Changelog

All notable changes to **WayAgree** will be documented in this file.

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
