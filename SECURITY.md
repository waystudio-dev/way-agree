# Security & Compliance

## Official CLIs Only — Zero Credential Access

WayAgree **only invokes unmodified official CLI binaries** installed on your machine (`claude`, `codex`, `gemini`, `grok`, and optional `agy`).

- Never reads, extracts, stores, forwards, or proxies OAuth tokens, cookies, or API keys.
- Never sends your code or reviews to any WayAgree server — all state stays local inside your chosen board directory.
- Optional `agy` (Antigravity CLI) support invokes only the official `agy -p` headless interface. Users are responsible for complying with each provider's terms of service.

## Read-Only Enforcement Matrix

Default `--models auto` only selects adapters with **`enforced`** read-only flags. Prompt-only adapters must be explicitly requested (or enabled with `--include-prompt-only`).

| Adapter | Read-Only Level | Mechanism |
| --- | --- | --- |
| `claude` | `enforced` | `--permission-mode plan`, stdin prompt, `--allowedTools Read,Grep,Glob` (code) or strict disallow list (text) |
| `codex` | `enforced` | `-s read-only`, `--no-read-memories`, `--no-subagents`, re-asserts `sandbox_mode="read-only"` on resume, isolated temp output file |
| `grok` | `enforced` | `--sandbox strict`, `--disallowed-tools bash,write,edit,search_replace,hashline_edit` |
| `agy` | `enforced` | `--mode plan` + minimal read-only `--settings` JSON (excludes `rg`, `git diff`, `git log`, `git show`, `git branch`) |
| `gemini` | `prompt` | Prompt-level read-only constraint only; excluded from default `auto` |

## Local Web Board (`127.0.0.1`)

- Binds strictly to `127.0.0.1`.
- Generates a fresh random token per run (`?token=...`).
- Validates `Host` (`127.0.0.1:<port>` / `localhost:<port>`), `Origin` (when present), `X-WayAgree-Token` / `?token=`, and `Content-Type: application/json` on every `POST /api/*` request.
- Supports `--read-only` to disable all mutating endpoints.
