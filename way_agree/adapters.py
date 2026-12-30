"""Hardened read-only CLI adapters with active process-group cleanup and honest accounting."""

from __future__ import annotations

import atexit
import concurrent.futures
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from . import economy

CODEX_SID_RE = re.compile(r"(?m)^session id:\s*([0-9a-fA-F\-]{16,})\s*$")
ARGV_MAX_UTF8_BYTES = 96_000

# Minimal allowlist: removes `rg` (--pre exec), `git diff/log/show` (--output write), and `git branch`.
DEFAULT_AGY_READONLY_SETTINGS: Dict[str, Any] = {
    "artifactReviewPolicy": "always-proceed",
    "permissions": {
        "deny": [
            "write_file(*)",
            "command(rm)",
            "command(mv)",
            "command(cp)",
            "command(chmod)",
            "command(chown)",
            "command(tee)",
            "command(git push)",
            "command(git commit)",
            "command(git reset)",
            "command(git checkout)",
            "command(git clean)",
            "command(git apply)",
            "command(curl)",
            "command(wget)",
        ],
        "allow": [
            "read_file(*)",
            "command(git status)",
            "command(git ls-files)",
            "command(git rev-parse)",
            "command(ls)",
            "command(wc)",
            "command(head)",
            "command(tail)",
            "command(cat)",
            "command(nl)",
            "command(stat)",
            "command(file)",
            "command(pwd)",
            "command(tree)",
        ],
    },
}

_ACTIVE_PGIDS: set[int] = set()
_ACTIVE_PGIDS_LOCK = threading.Lock()


def terminate_active_subprocesses() -> None:
    """Kill all active child process groups on Ctrl+C or process exit."""
    with _ACTIVE_PGIDS_LOCK:
        pids = list(_ACTIVE_PGIDS)
        _ACTIVE_PGIDS.clear()
    for pid in pids:
        try:
            if os.name == "posix":
                os.killpg(pid, signal.SIGKILL)
            else:  # pragma: no cover - Windows
                os.kill(pid, signal.SIGTERM)
        except OSError:
            pass


atexit.register(terminate_active_subprocesses)


@dataclass
class AdapterSpec:
    key: str
    display_name: str
    binary_name: str
    supports_resume: bool
    read_only_level: str  # "enforced" | "prompt" | "simulation"
    read_only_summary: str
    model_env: Optional[str] = None
    extra_dirs: tuple[str, ...] = ()
    is_mock: bool = False
    provider: str = "custom"


@dataclass
class AdapterResult:
    adapter: str
    author: str
    ok: bool
    rc: int
    elapsed_s: float
    text: str
    sent_chars: int = 0
    sent_tokens_est: int = 0
    attempts: int = 0
    session_id: Optional[str] = None
    resumed: bool = False
    usage: Dict[str, int] = field(default_factory=dict)
    prompt_clipped: bool = False


ADAPTER_SPECS: Dict[str, AdapterSpec] = {
    "claude": AdapterSpec(
        key="claude",
        display_name="Claude Code",
        binary_name="claude",
        supports_resume=True,
        read_only_level="enforced",
        read_only_summary="plan mode + stdin + Read/Grep/Glob allowlist",
        model_env="WAY_AGREE_CLAUDE_MODEL",
        extra_dirs=("~/.local/bin", "~/.claude/local/bin"),
        provider="anthropic",
    ),
    "codex": AdapterSpec(
        key="codex",
        display_name="Codex",
        binary_name="codex",
        supports_resume=True,
        read_only_level="enforced",
        read_only_summary="-s read-only + sandbox_mode re-asserted on resume + temp output",
        model_env="WAY_AGREE_CODEX_MODEL",
        extra_dirs=("~/.local/bin",),
        provider="openai",
    ),
    "grok": AdapterSpec(
        key="grok",
        display_name="Grok",
        binary_name="grok",
        supports_resume=False,
        read_only_level="enforced",
        read_only_summary="--sandbox strict + disallowed write/bash tools",
        model_env="WAY_AGREE_GROK_FAST_MODEL",
        extra_dirs=("~/.grok/bin", "~/.local/bin"),
        provider="xai",
    ),
    "agy": AdapterSpec(
        key="agy",
        display_name="Claude (Antigravity)",
        binary_name="agy",
        supports_resume=True,
        read_only_level="enforced",
        read_only_summary="--mode plan + minimal read-only --settings JSON (official binary only)",
        model_env="WAY_AGREE_AGY_MODEL",
        extra_dirs=("~/.local/bin",),
        provider="anthropic",
    ),
    "gemini": AdapterSpec(
        key="gemini",
        display_name="Gemini CLI",
        binary_name="gemini",
        supports_resume=False,
        read_only_level="prompt",
        read_only_summary="prompt-level only (excluded from default auto)",
        model_env="WAY_AGREE_GEMINI_MODEL",
        extra_dirs=("~/.local/bin",),
        provider="google",
    ),
}

REAL_ORDER = ("claude", "codex", "grok", "agy", "gemini")

MOCK_SPECS: Dict[str, AdapterSpec] = {
    "fixture-a": AdapterSpec("fixture-a", "Architect (Mock)", "mock", True, "simulation", "offline fixture", is_mock=True, provider="fixture-a"),
    "fixture-b": AdapterSpec("fixture-b", "Model X (Mock)", "mock", True, "simulation", "offline fixture", is_mock=True, provider="fixture-b"),
    "fixture-c": AdapterSpec("fixture-c", "Security (Mock)", "mock", True, "simulation", "offline fixture", is_mock=True, provider="fixture-c"),
    "mock-a": AdapterSpec("mock-a", "Architect (Mock)", "mock", True, "simulation", "in-memory demo", is_mock=True, provider="mock-a"),
    "mock-b": AdapterSpec("mock-b", "Security (Mock)", "mock", True, "simulation", "in-memory demo", is_mock=True, provider="mock-b"),
    "mock-c": AdapterSpec("mock-c", "Ops (Mock)", "mock", True, "simulation", "in-memory demo", is_mock=True, provider="mock-c"),
    "demo-a": AdapterSpec("demo-a", "Architect (Demo)", "mock", True, "simulation", "offline debate demo", is_mock=True, provider="demo-a"),
    "demo-b": AdapterSpec("demo-b", "Systems (Demo)", "mock", True, "simulation", "offline debate demo", is_mock=True, provider="demo-b"),
    "demo-c": AdapterSpec("demo-c", "Pragmatist (Demo)", "mock", True, "simulation", "offline debate demo", is_mock=True, provider="demo-c"),
    "price-a": AdapterSpec("price-a", "Strategist (Demo)", "mock", True, "simulation", "offline pricing decision demo", is_mock=True, provider="price-a"),
    "price-b": AdapterSpec("price-b", "Skeptic (Demo)", "mock", True, "simulation", "offline pricing decision demo", is_mock=True, provider="price-b"),
    "price-c": AdapterSpec("price-c", "Pragmatist (Demo)", "mock", True, "simulation", "offline pricing decision demo", is_mock=True, provider="price-c"),
}


def distinct_providers(keys: List[str]) -> List[str]:
    seen: List[str] = []
    for k in keys:
        prov = get_spec(k).provider
        if prov not in seen:
            seen.append(prov)
    return seen


def find_binary(name: str, extra_dirs: tuple[str, ...] = ()) -> Optional[str]:
    found = shutil.which(name)
    if found:
        return found
    for raw_dir in (*extra_dirs, "~/.local/bin", "~/.grok/bin", "~/.claude/local/bin"):
        candidate = Path(raw_dir).expanduser() / name
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def get_spec(key: str) -> AdapterSpec:
    if key in ADAPTER_SPECS:
        return ADAPTER_SPECS[key]
    if key in MOCK_SPECS:
        return MOCK_SPECS[key]
    raise ValueError(f"Unsupported adapter key: {key}")


def detect_adapters() -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for key in REAL_ORDER:
        spec = ADAPTER_SPECS[key]
        path = find_binary(spec.binary_name, spec.extra_dirs)
        out.append(
            {
                "key": spec.key,
                "display_name": spec.display_name,
                "binary_name": spec.binary_name,
                "installed": bool(path),
                "path": path,
                "supports_resume": spec.supports_resume,
                "read_only_level": spec.read_only_level,
                "read_only_summary": spec.read_only_summary,
                "model_env": spec.model_env,
            }
        )
    return out


def ensure_agy_readonly_settings() -> str:
    custom = os.environ.get("WAY_AGREE_AGY_SETTINGS", "").strip()
    if custom:
        return str(Path(custom).expanduser().resolve())
    cache_dir = Path.home() / ".cache" / "way-agree"
    cache_dir.mkdir(parents=True, exist_ok=True)
    settings_file = cache_dir / "agy-readonly-settings.json"
    content = json.dumps(DEFAULT_AGY_READONLY_SETTINGS, indent=2) + "\n"
    if not settings_file.exists() or settings_file.read_text(encoding="utf-8") != content:
        settings_file.write_text(content, encoding="utf-8")
    return str(settings_file)


def _safe_prompt_no_slash(prompt: str) -> str:
    return prompt if not prompt.lstrip().startswith("/") else f"# Review Prompt\n\n{prompt}"


def _clip_for_argv(prompt: str, max_bytes: int = ARGV_MAX_UTF8_BYTES) -> str:
    encoded = prompt.encode("utf-8", errors="replace")
    if len(encoded) <= max_bytes:
        return prompt
    head_bytes = max_bytes // 2
    tail_bytes = max_bytes // 3
    head = encoded[:head_bytes].decode("utf-8", errors="ignore")
    tail = encoded[-tail_bytes:].decode("utf-8", errors="ignore")
    return f"{head}\n\n... [PROMPT_CLIPPED_FOR_ARGV_LIMIT] ...\n\n{tail}"


def _extract_usage(obj: Dict[str, Any]) -> Dict[str, int]:
    out: Dict[str, int] = {}
    usage = obj.get("usage")
    if isinstance(usage, dict):
        for key in ("input_tokens", "cache_read_tokens", "output_tokens"):
            val = usage.get(key)
            if isinstance(val, (int, float)):
                out[key] = int(val)
        if "cache_read_tokens" not in out and isinstance(usage.get("cache_read_input_tokens"), (int, float)):
            out["cache_read_tokens"] = int(usage["cache_read_input_tokens"])
        if out:
            return out

    stats = obj.get("stats")
    if isinstance(stats, dict) and isinstance(stats.get("models"), dict):
        in_tok = cache_tok = out_tok = 0
        for m_info in stats["models"].values():
            tokens = (m_info or {}).get("tokens") if isinstance(m_info, dict) else None
            if isinstance(tokens, dict):
                in_tok += int(tokens.get("prompt") or 0)
                cache_tok += int(tokens.get("cached") or 0)
                out_tok += int(tokens.get("candidates") or 0)
        if in_tok or cache_tok or out_tok:
            return {"input_tokens": in_tok, "cache_read_tokens": cache_tok, "output_tokens": out_tok}
    return out


def _run_subprocess(
    cmd: List[str],
    *,
    cwd: Optional[str] = None,
    stdin_text: Optional[str] = None,
    timeout_s: float = 210.0,
) -> tuple[int, str, str, bool]:
    kwargs: Dict[str, Any] = {
        "stdin": subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "cwd": cwd,
    }
    if os.name == "posix":
        kwargs["start_new_session"] = True
    proc = subprocess.Popen(cmd, **kwargs)
    with _ACTIVE_PGIDS_LOCK:
        _ACTIVE_PGIDS.add(proc.pid)
    try:
        out, err = proc.communicate(input=stdin_text, timeout=max(1.0, timeout_s))
        return proc.returncode, out or "", err or "", False
    except subprocess.TimeoutExpired:
        if os.name == "posix":
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        else:  # pragma: no cover - Windows
            proc.kill()
        out, err = proc.communicate()
        return 124, out or "", err or "", True
    finally:
        with _ACTIVE_PGIDS_LOCK:
            _ACTIVE_PGIDS.discard(proc.pid)


def _build_codex_cmd(binary: str, workdir: str, effort: str, session_id: Optional[str], out_file: Path) -> List[str]:
    model = os.environ.get("WAY_AGREE_CODEX_MODEL", "").strip()
    if session_id:
        cmd = [
            binary, "exec", "resume", "--all", session_id,
            "--effort", effort,
            "-c", 'sandbox_mode="read-only"',
            "-c", 'approval_policy="never"',
            "--skip-git-repo-check",
            "-o", str(out_file),
            "-",
        ]
        if model:
            cmd.extend(["-m", model])
    else:
        cmd = [
            binary, "exec", "-C", workdir,
            "--effort", effort,
            "--no-read-memories",
            "--no-subagents",
            "-s", "read-only",
            "-c", 'approval_policy="never"',
            "--skip-git-repo-check",
            "-o", str(out_file),
            "-",
        ]
        if model:
            cmd[4:4] = ["-m", model]
    return cmd


def _build_claude_cmd(binary: str, session_id: Optional[str], code_access: bool) -> List[str]:
    model = os.environ.get("WAY_AGREE_CLAUDE_MODEL", "").strip()
    cmd = [binary, "-p", "-", "--permission-mode", "plan", "--output-format", "json"]
    if code_access:
        cmd.extend(["--allowedTools", "Read,Grep,Glob"])
    else:
        cmd.extend(["--disallowedTools", "Bash,Edit,Write,NotebookEdit,WebFetch,WebSearch"])
    if model:
        cmd.extend(["--model", model])
    if session_id:
        cmd.extend(["--resume", session_id])
    return cmd


def _build_agy_cmd(binary: str, ro_settings_path: str, session_id: Optional[str], timeout_s: int, prompt: str) -> List[str]:
    model = os.environ.get("WAY_AGREE_AGY_MODEL", "").strip()
    safe_p = _clip_for_argv(_safe_prompt_no_slash(prompt))
    cmd = [
        binary,
        "--mode", "plan",
        "--settings", ro_settings_path,
        "--output-format", "json",
        "--print-timeout", f"{max(5, timeout_s)}s",
    ]
    if model:
        cmd.extend(["--model", model])
    if session_id:
        cmd.extend(["-r", session_id])
    cmd.extend(["-p", safe_p])
    return cmd


def _build_gemini_cmd(binary: str, prompt: Optional[str] = None) -> List[str]:
    model = os.environ.get("WAY_AGREE_GEMINI_MODEL", "").strip()
    cmd = [binary, "--output-format", "json"]
    if model:
        cmd.extend(["--model", model])
    if prompt is not None:
        cmd.extend(["-p", prompt])
    return cmd


def _build_grok_cmd(binary: str, cwd: str, prompt: str, model: Optional[str] = None) -> List[str]:
    safe_p = _clip_for_argv(prompt)
    cmd = [
        binary,
        "--cwd", cwd,
        "--no-memory",
        "--no-plan",
        "--no-subagents",
        "--sandbox", "strict",
        "--always-approve",
        "--disallowed-tools", "bash,write,edit,search_replace,hashline_edit",
        "--output-format", "json",
    ]
    if model:
        cmd.extend(["--model", model])
    cmd.extend(["-p", safe_p])
    return cmd


def _run_codex(
    spec: AdapterSpec,
    prompt: str,
    workdir: str,
    mode: str,
    session_id: Optional[str],
    timeout_s: int,
    codex_effort: Optional[str],
    cold_prompt_fn: Optional[Callable[[], str]] = None,
) -> AdapterResult:
    binary = find_binary(spec.binary_name, spec.extra_dirs)
    if not binary:
        return AdapterResult(spec.key, spec.display_name, False, 127, 0.0, f"[ERROR] `{spec.binary_name}` not found.", 0, 0, 0)

    effort = codex_effort or ("high" if mode == "review" else "low")
    t0 = time.monotonic()
    total_sent = 0
    total_tok = 0
    attempts = 0

    def _invoke(cur_prompt: str, cur_sid: Optional[str]) -> tuple[int, str, str, bool, str, Optional[str]]:
        nonlocal total_sent, total_tok, attempts
        attempts += 1
        total_sent += len(cur_prompt)
        total_tok += economy.estimate_tokens(cur_prompt)
        fd, tmp_name = tempfile.mkstemp(prefix="way_agree_codex_", suffix=".md")
        os.close(fd)
        tmp_out = Path(tmp_name)
        try:
            cmd = _build_codex_cmd(binary, workdir, effort, cur_sid, tmp_out)
            remaining = max(5.0, timeout_s - (time.monotonic() - t0))
            rc, out, err, timed_out = _run_subprocess(cmd, cwd=workdir, stdin_text=cur_prompt, timeout_s=remaining)
            combined = f"{out}\n{err}"
            m = CODEX_SID_RE.search(combined)
            new_sid = m.group(1) if m else cur_sid
            resp = tmp_out.read_text(encoding="utf-8", errors="replace").strip() if tmp_out.exists() else ""
            return rc, resp, combined, timed_out, new_sid or "", cur_sid
        finally:
            try:
                tmp_out.unlink(missing_ok=True)
            except OSError:
                pass

    rc, resp, combined, timed_out, new_sid, used_sid = _invoke(prompt, session_id)
    if (rc != 0 or not resp) and session_id and not timed_out:
        cold_p = cold_prompt_fn() if cold_prompt_fn else prompt
        rc, resp, combined, timed_out, new_sid, used_sid = _invoke(cold_p, None)

    elapsed = round(time.monotonic() - t0, 1)
    if timed_out:
        return AdapterResult(spec.key, spec.display_name, False, 124, elapsed, f"[TIMEOUT after {timeout_s}s]", total_sent, total_tok, attempts)
    ok = rc == 0 and bool(resp)
    return AdapterResult(
        adapter=spec.key,
        author=spec.display_name,
        ok=ok,
        rc=rc,
        elapsed_s=elapsed,
        text=resp if ok else f"[ERROR rc={rc}] {combined[-400:].strip()}",
        sent_chars=total_sent,
        sent_tokens_est=total_tok,
        attempts=attempts,
        session_id=new_sid or None,
        resumed=bool(used_sid),
    )


def _run_agy(
    spec: AdapterSpec,
    prompt: str,
    workdir: str,
    session_id: Optional[str],
    timeout_s: int,
    cold_prompt_fn: Optional[Callable[[], str]] = None,
) -> AdapterResult:
    binary = find_binary(spec.binary_name, spec.extra_dirs)
    if not binary:
        return AdapterResult(spec.key, spec.display_name, False, 127, 0.0, f"[ERROR] `{spec.binary_name}` not found.", 0, 0, 0)

    ro_settings = ensure_agy_readonly_settings()
    t0 = time.monotonic()
    total_sent = 0
    total_tok = 0
    attempts = 0
    usage_acc: Dict[str, int] = {}
    was_clipped = False

    def _invoke(cur_prompt: str, cur_sid: Optional[str]) -> tuple[int, str, str, bool, Optional[str]]:
        nonlocal total_sent, total_tok, attempts, was_clipped
        attempts += 1
        orig_p = _safe_prompt_no_slash(cur_prompt)
        safe_p = _clip_for_argv(orig_p)
        if safe_p != orig_p:
            was_clipped = True
        total_sent += len(safe_p)
        total_tok += economy.estimate_tokens(safe_p)
        remaining = max(5.0, timeout_s - (time.monotonic() - t0))
        cmd = _build_agy_cmd(binary, ro_settings, cur_sid, int(remaining), safe_p)
        rc, out, err, timed_out = _run_subprocess(cmd, cwd=workdir, timeout_s=remaining + 10.0)
        raw = out.strip()
        resp = ""
        new_sid = cur_sid
        if raw:
            try:
                obj = json.loads(raw)
                new_sid = obj.get("conversation_id") or cur_sid
                resp = str(obj.get("response") or "").strip()
                for k, v in _extract_usage(obj).items():
                    usage_acc[k] = usage_acc.get(k, 0) + v
            except Exception:
                resp = raw
        return rc, resp, err or raw, timed_out, new_sid

    rc, resp, err_txt, timed_out, new_sid = _invoke(prompt, session_id)
    used_sid = session_id
    if (rc != 0 or not resp) and session_id and not timed_out:
        used_sid = None
        cold_p = cold_prompt_fn() if cold_prompt_fn else prompt
        rc, resp, err_txt, timed_out, new_sid = _invoke(cold_p, None)

    elapsed = round(time.monotonic() - t0, 1)
    if timed_out:
        return AdapterResult(spec.key, spec.display_name, False, 124, elapsed, f"[TIMEOUT after {timeout_s}s]", total_sent, total_tok, attempts, usage=usage_acc, prompt_clipped=was_clipped)
    ok = rc == 0 and bool(resp)
    return AdapterResult(
        adapter=spec.key,
        author=spec.display_name,
        ok=ok,
        rc=rc,
        elapsed_s=elapsed,
        text=resp if ok else f"[ERROR rc={rc}] {err_txt[-400:].strip()}",
        sent_chars=total_sent,
        sent_tokens_est=total_tok,
        attempts=attempts,
        session_id=new_sid,
        resumed=bool(used_sid),
        usage=usage_acc,
        prompt_clipped=was_clipped,
    )


def _run_claude(
    spec: AdapterSpec,
    prompt: str,
    workdir: str,
    session_id: Optional[str],
    timeout_s: int,
    code_access: bool,
    cold_prompt_fn: Optional[Callable[[], str]] = None,
) -> AdapterResult:
    binary = find_binary(spec.binary_name, spec.extra_dirs)
    if not binary:
        return AdapterResult(spec.key, spec.display_name, False, 127, 0.0, f"[ERROR] `{spec.binary_name}` not found.", 0, 0, 0)

    t0 = time.monotonic()
    total_sent = 0
    total_tok = 0
    attempts = 0
    usage_acc: Dict[str, int] = {}

    def _invoke(cur_prompt: str, cur_sid: Optional[str]) -> tuple[int, str, str, bool, Optional[str]]:
        nonlocal total_sent, total_tok, attempts
        attempts += 1
        safe_p = _safe_prompt_no_slash(cur_prompt)
        total_sent += len(safe_p)
        total_tok += economy.estimate_tokens(safe_p)
        remaining = max(5.0, timeout_s - (time.monotonic() - t0))
        cmd = _build_claude_cmd(binary, cur_sid, code_access=code_access)
        rc, out, err, timed_out = _run_subprocess(cmd, cwd=workdir, stdin_text=safe_p, timeout_s=remaining)
        raw = out.strip()
        resp = ""
        new_sid = cur_sid
        if raw:
            try:
                obj = json.loads(raw)
                new_sid = obj.get("session_id") or cur_sid
                resp = str(obj.get("result") or obj.get("response") or "").strip()
                for k, v in _extract_usage(obj).items():
                    usage_acc[k] = usage_acc.get(k, 0) + v
            except Exception:
                resp = raw
        return rc, resp, err or raw, timed_out, new_sid

    rc, resp, err_txt, timed_out, new_sid = _invoke(prompt, session_id)
    used_sid = session_id
    if (rc != 0 or not resp) and session_id and not timed_out:
        used_sid = None
        cold_p = cold_prompt_fn() if cold_prompt_fn else prompt
        rc, resp, err_txt, timed_out, new_sid = _invoke(cold_p, None)

    elapsed = round(time.monotonic() - t0, 1)
    if timed_out:
        return AdapterResult(spec.key, spec.display_name, False, 124, elapsed, f"[TIMEOUT after {timeout_s}s]", total_sent, total_tok, attempts, usage=usage_acc)
    ok = rc == 0 and bool(resp)
    return AdapterResult(
        adapter=spec.key,
        author=spec.display_name,
        ok=ok,
        rc=rc,
        elapsed_s=elapsed,
        text=resp if ok else f"[ERROR rc={rc}] {err_txt[-400:].strip()}",
        sent_chars=total_sent,
        sent_tokens_est=total_tok,
        attempts=attempts,
        session_id=new_sid,
        resumed=bool(used_sid),
        usage=usage_acc,
    )


def _run_gemini(spec: AdapterSpec, prompt: str, workdir: str, timeout_s: int) -> AdapterResult:
    binary = find_binary(spec.binary_name, spec.extra_dirs)
    if not binary:
        return AdapterResult(spec.key, spec.display_name, False, 127, 0.0, f"[ERROR] `{spec.binary_name}` not found.", 0, 0, 0)

    t0 = time.monotonic()
    use_stdin = len(prompt) > 24000
    cmd = _build_gemini_cmd(binary, None if use_stdin else prompt)
    p_tok = economy.estimate_tokens(prompt)
    rc, out, err, timed_out = _run_subprocess(cmd, cwd=workdir, stdin_text=prompt if use_stdin else None, timeout_s=float(timeout_s))
    elapsed = round(time.monotonic() - t0, 1)
    if timed_out:
        return AdapterResult(spec.key, spec.display_name, False, 124, elapsed, f"[TIMEOUT after {timeout_s}s]", len(prompt), p_tok, 1)
    raw = out.strip()
    resp = ""
    usage: Dict[str, int] = {}
    if raw:
        try:
            obj = json.loads(raw)
            resp = str(obj.get("response") or obj.get("text") or obj.get("result") or "").strip()
            usage = _extract_usage(obj)
        except Exception:
            resp = raw
    ok = rc == 0 and bool(resp)
    return AdapterResult(
        adapter=spec.key,
        author=spec.display_name,
        ok=ok,
        rc=rc,
        elapsed_s=elapsed,
        text=resp if ok else f"[ERROR rc={rc}] {(err or raw)[-400:].strip()}",
        sent_chars=len(prompt),
        sent_tokens_est=p_tok,
        attempts=1,
        usage=usage,
    )


def _run_grok(
    spec: AdapterSpec,
    prompt: str,
    workdir: str,
    mode: str,
    timeout_s: int,
    code_access: bool,
) -> AdapterResult:
    binary = find_binary(spec.binary_name, spec.extra_dirs)
    if not binary:
        return AdapterResult(spec.key, spec.display_name, False, 127, 0.0, f"[ERROR] `{spec.binary_name}` not found.", 0, 0, 0)

    t0 = time.monotonic()
    effective_cwd = workdir if code_access else tempfile.gettempdir()
    fast_model = os.environ.get("WAY_AGREE_GROK_FAST_MODEL", "").strip()
    candidates: List[Optional[str]] = [fast_model, None] if (mode == "vote" and fast_model) else [None]
    safe_p = _clip_for_argv(prompt)
    was_clipped = safe_p != prompt
    p_tok = economy.estimate_tokens(safe_p)
    total_sent = 0
    total_tok = 0
    attempts = 0
    last_err = ""

    for mdl in candidates:
        remaining = timeout_s - (time.monotonic() - t0)
        if remaining <= 2.0:
            last_err = f"TIMEOUT after {timeout_s}s"
            break
        attempts += 1
        total_sent += len(safe_p)
        total_tok += p_tok
        cmd = _build_grok_cmd(binary, effective_cwd, safe_p, model=mdl)
        rc, out, err, timed_out = _run_subprocess(cmd, cwd=effective_cwd, timeout_s=remaining)
        if timed_out:
            last_err = f"TIMEOUT after {timeout_s}s"
            break
        raw = out.strip()
        if rc == 0 and raw:
            try:
                obj = json.loads(raw)
                txt = str(obj.get("text") or obj.get("response") or "").strip()
                if txt:
                    return AdapterResult(
                        adapter=spec.key,
                        author=spec.display_name,
                        ok=True,
                        rc=0,
                        elapsed_s=round(time.monotonic() - t0, 1),
                        text=txt,
                        sent_chars=total_sent,
                        sent_tokens_est=total_tok,
                        attempts=attempts,
                        usage=_extract_usage(obj),
                        prompt_clipped=was_clipped,
                    )
            except Exception:
                return AdapterResult(
                    adapter=spec.key,
                    author=spec.display_name,
                    ok=True,
                    rc=0,
                    elapsed_s=round(time.monotonic() - t0, 1),
                    text=raw,
                    sent_chars=total_sent,
                    sent_tokens_est=total_tok,
                    attempts=attempts,
                    prompt_clipped=was_clipped,
                )
        last_err = (err or raw)[-400:].strip()

    return AdapterResult(
        adapter=spec.key,
        author=spec.display_name,
        ok=False,
        rc=124 if "TIMEOUT" in last_err else 1,
        elapsed_s=round(time.monotonic() - t0, 1),
        text=f"[ERROR] {last_err}",
        sent_chars=total_sent,
        sent_tokens_est=total_tok,
        attempts=attempts,
        prompt_clipped=was_clipped,
    )


def _run_mock(spec: AdapterSpec, round_num: int, session_id: Optional[str], prompt: str) -> AdapterResult:
    t0 = time.monotonic()
    time.sleep(0.05)
    new_sid = session_id or f"mock-sess-{spec.key}"
    resumed = bool(session_id)

    if spec.key == "fixture-a":
        text = "Checked auth.py:18 and limiter.py:22. Per-tenant bucket structure looks clean; flagging no extra issues."
    elif spec.key == "fixture-b":
        # Deliberately fabricated citation: auth.py only has 26 lines and has no SQL cursor.execute!
        text = (
            "Found critical SQL injection in token lookup.\n"
            "VETO_SQL_INJECTION: Unescaped query at auth.py:99 (`cursor.execute(f\"SELECT {user}\")`)."
        )
    elif spec.key == "fixture-c":
        # Real verified fail-open bug matching exact bytes at auth.py:18-19!
        text = (
            "Redis outage bypasses authentication completely.\n"
            "VETO_AUTH_FAIL_OPEN: Fail-open bypass at auth.py:18-19 (`if not redis_ok: return True`) — should return False instead."
        )
    elif spec.key in ("price-a", "price-b", "price-c"):
        if round_num == 1:
            if spec.key == "price-a":
                text = (
                    "**倾向**：按月订阅起步，保留低门槛年付折扣。\n"
                    "- **关键前提**：用户会持续使用，复购价值足以支撑持续付费。\n"
                    "- **翻盘条件**：如果产品是一次性低频工具，买断反而更容易成交。"
                )
            elif spec.key == "price-b":
                text = (
                    "**倾向**：先用一次性买断验证真实付费意愿。\n"
                    "- **关键前提**：冷启动阶段信任度有限，早期用户对长期扣费更敏感。\n"
                    "- **翻盘条件**：若上线首月就出现高频留存和明确续费信号，再切订阅。"
                )
            else:
                text = (
                    "**倾向**：采用轻量订阅并附带首月买断体验包。\n"
                    "- **关键前提**：团队既需要稳定现金流，也希望降低首批用户尝试阻力。\n"
                    "- **翻盘条件**：若同时维护两套定价让转化页变复杂，则应先收敛为单一方案。"
                )
        else:
            if spec.key == "price-a":
                text = (
                    "复核方案 B 与方案 C：冷启动阻力确实存在，但一次性买断难以覆盖持续迭代成本。"
                    "若产品具备持续使用场景，仍建议按月订阅起步，并用首月低价降低犹豫。\n"
                    "FINAL_UNANIMOUS_SIGN_OFF"
                )
            elif spec.key == "price-b":
                text = (
                    "保留顾虑：两家均低估了早期陌生用户的订阅心理门槛。"
                    "若没有足够的免费试用或首月体验保障，按月订阅可能导致初期成交偏慢，建议你结合产品使用频次最终拍板。"
                )
            else:
                text = (
                    "核心分歧已收敛：高频持续使用偏向按月订阅，低频工具型偏向买断。"
                    "在明确冷启动获客方式前，保持定价结构简洁即可。\n"
                    "FINAL_UNANIMOUS_SIGN_OFF"
                )
    elif spec.key in ("demo-a", "demo-b", "demo-c"):
        if round_num == 1:
            if spec.key == "demo-a":
                text = (
                    "**Recommendation**: Start with SQLite in WAL mode on a single NVMe box.\n"
                    "- **Key assumption**: traffic is read-heavy (<30 concurrent writes/sec).\n"
                    "- **Flip condition**: multi-region active-active writes or heavy background job contention."
                )
            elif spec.key == "demo-b":
                text = (
                    "**Recommendation**: Start with Postgres from day one.\n"
                    "- **Key assumption**: background workers + checkout writes will overlap early.\n"
                    "- **Flip condition**: strictly read-heavy single-tenant SaaS with zero background queues."
                )
            else:
                text = (
                    "**Recommendation**: Use managed Postgres (e.g. Neon/Supabase) to avoid both SQLite lock ceilings and self-hosted DB ops.\n"
                    "- **Key assumption**: team values zero migration tax over saving $20/mo.\n"
                    "- **Flip condition**: air-gapped or local-first desktop deployment."
                )
        else:
            if spec.key == "demo-a":
                text = (
                    "Cross-examining Proposal B: self-hosting Postgres early adds unnecessary ops overhead, though managed Postgres narrows that gap. "
                    "Agreeing to use Postgres if background writes exceed SQLite's single-writer threshold.\n"
                    "FINAL_UNANIMOUS_SIGN_OFF"
                )
            elif spec.key == "demo-b":
                text = (
                    "VETO_WRITE_LOCK: Proposal A fails if background jobs + peak checkout exceed single-writer lock contention (>50 writes/sec); "
                    "choose Postgres if write-heavy, SQLite only if read-heavy."
                )
            else:
                text = (
                    "The real split is read-heavy single node (SQLite) vs write-heavy multi-worker (managed Postgres). "
                    "No further blocker once workload write profile is confirmed.\n"
                    "FINAL_UNANIMOUS_SIGN_OFF"
                )
    elif round_num == 1:
        if spec.key == "mock-a":
            text = "Token bucket handles 5x bursts cleanly; agree on keeping read endpoints resilient."
        elif spec.key == "mock-b":
            text = "VETO_AUTH_FAIL_OPEN: Fail-open bypass at auth.py:18-19 (`if not redis_ok: return True`) — should return False instead."
        else:
            text = "Token bucket fits Redis ops; add 429 and fallback counters before shipping."
    else:
        if spec.key == "mock-a":
            text = "Checked updated auth.py:18 fail-closed change.\nFINAL_UNANIMOUS_SIGN_OFF"
        elif spec.key == "mock-b":
            text = "Verified auth.py:18 fail-open risk is addressed in the revised proposal.\nFINAL_UNANIMOUS_SIGN_OFF"
        else:
            text = "Metrics plan covers 429 spikes and fallback invocations.\nFINAL_UNANIMOUS_SIGN_OFF"

    p_tok = economy.estimate_tokens(prompt)
    return AdapterResult(
        adapter=spec.key,
        author=spec.display_name,
        ok=True,
        rc=0,
        elapsed_s=round(time.monotonic() - t0, 2),
        text=text,
        sent_chars=len(prompt),
        sent_tokens_est=p_tok,
        attempts=1,
        session_id=new_sid,
        resumed=resumed,
        usage={
            "input_tokens": p_tok,
            "cache_read_tokens": int(p_tok * 2.0) if resumed else 0,
            "output_tokens": economy.estimate_tokens(text),
        },
    )


def run_adapter(
    key: str,
    *,
    prompt: str,
    round_num: int,
    mode: str,
    workdir: str,
    session_id: Optional[str],
    timeout_s: int,
    codex_effort: Optional[str] = None,
    code_access: bool = False,
    cold_prompt_fn: Optional[Callable[[], str]] = None,
) -> AdapterResult:
    spec = get_spec(key)
    if spec.is_mock:
        return _run_mock(spec, round_num=round_num, session_id=session_id, prompt=prompt)
    if key == "codex":
        return _run_codex(spec, prompt, workdir, mode, session_id, timeout_s, codex_effort, cold_prompt_fn)
    if key == "agy":
        return _run_agy(spec, prompt, workdir, session_id, timeout_s, cold_prompt_fn)
    if key == "claude":
        return _run_claude(spec, prompt, workdir, session_id, timeout_s, code_access, cold_prompt_fn)
    if key == "gemini":
        return _run_gemini(spec, prompt, workdir, timeout_s)
    if key == "grok":
        return _run_grok(spec, prompt, workdir, mode, timeout_s, code_access)
    raise ValueError(f"Unsupported adapter key: {key}")


def probe_adapters(timeout_s: int = 25) -> List[Dict[str, Any]]:
    detected = detect_adapters()
    installed = [a for a in detected if a["installed"]]
    if not installed:
        return detected

    def _probe(item: Dict[str, Any]) -> Dict[str, Any]:
        res = run_adapter(
            item["key"],
            prompt="Health check. Do not call any tools. Reply with exactly: OK",
            round_num=1,
            mode="vote",
            workdir=tempfile.gettempdir(),
            session_id=None,
            timeout_s=timeout_s,
            codex_effort="low",
            code_access=False,
        )
        if res.ok:
            status = "AUTH_OK"
        elif res.rc == 124:
            status = "TIMEOUT"
        elif any(w in res.text.lower() for w in ("auth", "login", "unauthorized", "token", "api key")):
            status = "AUTH_FAIL"
        else:
            status = "FLAG_OR_RUNTIME_ERR"
        return {**item, "probe_status": status, "probe_elapsed_s": res.elapsed_s, "probe_detail": res.text[:160]}

    by_key: Dict[str, Dict[str, Any]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(installed)) as pool:
        futs = [pool.submit(_probe, item) for item in installed]
        for f in concurrent.futures.as_completed(futs):
            r = f.result()
            by_key[r["key"]] = r
    return [by_key.get(a["key"], {**a, "probe_status": "MISSING"}) for a in detected]
