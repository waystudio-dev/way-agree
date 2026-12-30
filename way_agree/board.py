"""Single-source transactional board store with strict state-machine isolation.

`state.json` (protected by cross-process `.wayagree.lock`) is the ONLY authoritative source.
On every commit, WayAgree atomically regenerates:
- `MEETING_BOARD.md`
- `events.jsonl` (from `state["events"]`)
- `RESOLUTION.md` (when `LOCKED`, `FINALIZED`, or `decision_card` exists)
"""

from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from . import economy, referee

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows fallback
    fcntl = None  # type: ignore[assignment]

try:
    import msvcrt
except ImportError:  # pragma: no cover - POSIX
    msvcrt = None  # type: ignore[assignment]

_THREAD_LOCKS: Dict[str, threading.RLock] = {}
_THREAD_LOCKS_GUARD = threading.Lock()


def now_local() -> str:
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def board_dir_path(board_dir: Path | str) -> Path:
    return Path(board_dir).expanduser().resolve()


def state_path(board_dir: Path | str) -> Path:
    return board_dir_path(board_dir) / "state.json"


def board_path(board_dir: Path | str) -> Path:
    return board_dir_path(board_dir) / "MEETING_BOARD.md"


def resolution_path(board_dir: Path | str) -> Path:
    return board_dir_path(board_dir) / "RESOLUTION.md"


def events_path(board_dir: Path | str) -> Path:
    return board_dir_path(board_dir) / "events.jsonl"


def lock_file_path(board_dir: Path | str) -> Path:
    return board_dir_path(board_dir) / ".wayagree.lock"


def _get_thread_lock(bdir: Path) -> threading.RLock:
    key = str(bdir)
    with _THREAD_LOCKS_GUARD:
        lk = _THREAD_LOCKS.get(key)
        if lk is None:
            lk = threading.RLock()
            _THREAD_LOCKS[key] = lk
        return lk


class BoardLock:
    """Re-entrant thread lock paired with a cross-process file lock."""

    def __init__(self, board_dir: Path):
        self.bdir = board_dir
        self._tlock = _get_thread_lock(board_dir)
        self._fh = None

    def __enter__(self) -> "BoardLock":
        self._tlock.acquire()
        try:
            self.bdir.mkdir(parents=True, exist_ok=True)
            self._fh = lock_file_path(self.bdir).open("a+b")
            if fcntl is not None:
                fcntl.flock(self._fh.fileno(), fcntl.LOCK_EX)
            elif msvcrt is not None:  # pragma: no cover - Windows
                self._fh.seek(0)
                msvcrt.locking(self._fh.fileno(), msvcrt.LK_LOCK, 1)
            return self
        except Exception:
            if self._fh is not None:
                self._fh.close()
                self._fh = None
            self._tlock.release()
            raise

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        try:
            if self._fh is not None:
                try:
                    if fcntl is not None:
                        fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)
                    elif msvcrt is not None:  # pragma: no cover - Windows
                        self._fh.seek(0)
                        msvcrt.locking(self._fh.fileno(), msvcrt.LK_UNLCK, 1)
                finally:
                    self._fh.close()
                    self._fh = None
        finally:
            self._tlock.release()


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(content, encoding="utf-8")
    os.replace(tmp, path)


def _read_state_unlocked(bdir: Path) -> Dict[str, Any]:
    sp = state_path(bdir)
    if not sp.exists():
        raise FileNotFoundError(f"Board not initialized: missing {sp}")
    return json.loads(sp.read_text(encoding="utf-8"))


def record_event_in_state(state: Dict[str, Any], event_type: str, payload: Dict[str, Any]) -> None:
    state.setdefault("events", []).append({"ts": now_local(), "type": event_type, **payload})


def _write_state_and_exports_unlocked(bdir: Path, state: Dict[str, Any]) -> None:
    state["updated_at"] = now_local()
    state["metrics"] = economy.compute_metrics(state)
    _atomic_write_text(state_path(bdir), json.dumps(state, ensure_ascii=False, indent=2) + "\n")
    _atomic_write_text(board_path(bdir), render_markdown(state))
    events_jsonl = "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in state.get("events", []))
    _atomic_write_text(events_path(bdir), events_jsonl)
    rp = resolution_path(bdir)
    if state.get("status") in ("LOCKED", "FINALIZED") or state.get("decision_card"):
        _atomic_write_text(rp, render_resolution_md(state))
    elif rp.exists():
        rp.unlink()


@contextlib.contextmanager
def transaction(board_dir: Path | str) -> Iterator[Dict[str, Any]]:
    bdir = board_dir_path(board_dir)
    with BoardLock(bdir):
        state = _read_state_unlocked(bdir)
        yield state
        _write_state_and_exports_unlocked(bdir, state)


def load_state(board_dir: Path | str) -> Dict[str, Any]:
    bdir = board_dir_path(board_dir)
    with BoardLock(bdir):
        return _read_state_unlocked(bdir)


def require_open(state: Dict[str, Any]) -> None:
    status = state.get("status", "OPEN")
    if status in ("LOCKED", "FINALIZED"):
        raise ValueError(f"Board is {status}. Run `way-agree reopen` before making further changes.")


def _pid_is_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        kernel32.GetExitCodeProcess.restype = ctypes.c_int
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_int

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        ERROR_ACCESS_DENIED = 5
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return ctypes.get_last_error() == ERROR_ACCESS_DENIED
        try:
            exit_code = ctypes.c_uint32(0)
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return True
            return exit_code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def is_live_thinking_active(info: Any, stale_after_s: float = 1800.0) -> bool:
    """Return True only if a live THINKING entry is fresh (respecting its timeout_s) and its owning PID is alive."""
    if not isinstance(info, dict) or info.get("status") != "THINKING":
        return False
    ts_epoch = info.get("ts_epoch")
    timeout_s = info.get("timeout_s")
    max_age = stale_after_s
    if isinstance(timeout_s, (int, float)) and timeout_s > 0:
        max_age = max(stale_after_s, float(timeout_s) + 120.0)
    if isinstance(ts_epoch, (int, float)) and (time.time() - float(ts_epoch)) > max_age:
        return False
    pid = info.get("pid")
    if isinstance(pid, int) and pid > 0 and not _pid_is_alive(pid):
        return False
    return True


def merged_snapshot_files(state: Dict[str, Any]) -> Dict[str, Any]:
    """Merge snapshot_files across context blocks without letting `--files` wipe `--diff` deleted_lines."""
    merged: Dict[str, Any] = {}
    for blk in state.get("context_blocks") or []:
        sf = blk.get("snapshot_files")
        if not isinstance(sf, dict):
            continue
        for rel, info in sf.items():
            if not isinstance(info, dict):
                continue
            prev = merged.get(rel)
            if not isinstance(prev, dict):
                merged[rel] = dict(info)
                continue
            combined = dict(prev)
            if info.get("lines"):
                combined["lines"] = info["lines"]
                combined["line_count"] = info.get("line_count", prev.get("line_count", 0))
                combined["truncated"] = bool(info.get("truncated", prev.get("truncated", False)))
                combined["deleted_only"] = bool(info.get("deleted_only", False))
            if info.get("deleted_lines"):
                merged_del = dict(prev.get("deleted_lines") or {})
                merged_del.update(info["deleted_lines"])
                combined["deleted_lines"] = merged_del
            merged[rel] = combined
    return merged


def coverage_gaps(state: Dict[str, Any]) -> List[str]:
    gaps: List[str] = []
    for blk in state.get("context_blocks") or []:
        for item in blk.get("omitted_items") or []:
            if item not in gaps:
                gaps.append(str(item))
        if blk.get("truncated") and not blk.get("omitted_items"):
            gaps.append(f"{blk.get('label') or blk.get('kind')}: truncated")
    cur_ver = int(state.get("resolution_version") or 1)
    for ro in (state.get("rounds") or {}).values():
        if not isinstance(ro, dict):
            continue
        for k, entry in (ro.get("entries") or {}).items():
            if not isinstance(entry, dict):
                continue
            if int(entry.get("resolution_version") or 1) != cur_ver:
                continue
            if entry.get("prompt_clipped"):
                tag = f"{entry.get('author') or k}: prompt truncated for CLI argv limit"
                if tag not in gaps:
                    gaps.append(tag)
    return gaps


def votes_fingerprint(state: Dict[str, Any], round_num: Optional[int] = None) -> str:
    rn = int(round_num) if round_num is not None else latest_round_num(state)
    ro = state.get("rounds", {}).get(str(rn), {}) if rn is not None else {}
    canon_entries = {}
    for k in sorted((ro.get("entries") or {}).keys()):
        e = ro["entries"][k]
        canon_entries[k] = {
            "vote": e.get("vote"),
            "detail": e.get("detail"),
            "ok": e.get("ok"),
            "resolution_version": e.get("resolution_version"),
            "run_id": e.get("run_id"),
        }
    payload = json.dumps(
        {
            "round": rn,
            "resolution_version": state.get("resolution_version", 1),
            "entries": canon_entries,
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def init_board(
    board_dir: Path | str,
    title: str,
    brief: str,
    workdir: Optional[str] = None,
    seats: Optional[List[str]] = None,
    context_blocks: Optional[List[Dict[str, Any]]] = None,
    code_access: bool = False,
    allow_uncited: bool = False,
    anonymous_peer_review: bool = True,
    force: bool = False,
) -> Path:
    bdir = board_dir_path(board_dir)
    clean_brief = (brief or "").strip()
    if not clean_brief:
        raise ValueError("Board brief cannot be empty.")
    clean_title = (title or "").strip() or "Untitled Review"

    with BoardLock(bdir):
        if not force:
            existing = [
                p.name
                for p in (state_path(bdir), board_path(bdir), resolution_path(bdir), events_path(bdir))
                if p.exists()
            ]
            if existing:
                raise FileExistsError(
                    f"Board directory {bdir} already contains {', '.join(existing)}. Pass --force to overwrite."
                )
        ts = now_local()
        git_sha = ""
        for b in (context_blocks or []):
            if b.get("git_sha"):
                git_sha = str(b["git_sha"])
                break
        state: Dict[str, Any] = {
            "version": 3,
            "title": clean_title,
            "brief": clean_brief,
            "created_at": ts,
            "updated_at": ts,
            "workdir": str(Path(workdir).expanduser().resolve()) if workdir else os.getcwd(),
            "git_sha": git_sha,
            "code_access": bool(code_access),
            "allow_uncited": bool(allow_uncited),
            "anonymous_peer_review": bool(anonymous_peer_review),
            "context_blocks": list(context_blocks or []),
            "seats": list(seats or []),
            "human_voters": [],
            "resolution_version": 1,
            "status": "OPEN",
            "locked_at": None,
            "finalized_at": None,
            "resolution_text": "",
            "decision_card": None,
            "sessions": {},
            "live": {},
            "notes": [],
            "rounds": {},
            "call_log": [],
            "events": [],
            "metrics": economy.empty_metrics(),
        }
        record_event_in_state(state, "board_init", {"title": clean_title, "status": "OPEN", "git_sha": git_sha})
        _write_state_and_exports_unlocked(bdir, state)
    return board_path(bdir)


def reopen_board(board_dir: Path | str, reason: str = "") -> Dict[str, Any]:
    """Reopen a LOCKED/FINALIZED board cleanly: clears old Decision Card and increments version."""
    bdir = board_dir_path(board_dir)
    with transaction(bdir) as state:
        new_ver = int(state.get("resolution_version") or 1) + 1
        state["status"] = "OPEN"
        state["locked_at"] = None
        state["finalized_at"] = None
        state["decision_card"] = None
        state["resolution_text"] = ""
        state["resolution_version"] = new_ver
        # Clear live & sessions so in-flight v1 tasks cannot land as v2 votes or reuse stale code context.
        state["live"] = {}
        state["sessions"] = {}
        if reason.strip():
            state.setdefault("notes", []).append(
                {
                    "round": latest_round_num(state) or 1,
                    "author": "Moderator",
                    "text": f"[REOPENED v{new_ver}] {reason.strip()}",
                    "ts": now_local(),
                }
            )
        record_event_in_state(state, "board_reopened", {"resolution_version": new_ver, "reason": reason.strip()})
    return load_state(bdir)


def latest_round_num(state: Dict[str, Any]) -> Optional[int]:
    rounds = state.get("rounds", {})
    if not rounds:
        return None
    return max(int(k) for k in rounds.keys())


def next_round_num(state: Dict[str, Any]) -> int:
    latest = latest_round_num(state)
    return 1 if latest is None else latest + 1


def post_note(
    board_dir: Path | str,
    author: str,
    text: str,
    round_num: Optional[int] = None,
    voter: bool = False,
) -> Dict[str, Any]:
    bdir = board_dir_path(board_dir)
    clean_text = (text or "").strip()
    if not clean_text:
        raise ValueError("Note text cannot be empty.")
    clean_author = (author or "Moderator").strip() or "Moderator"

    with transaction(bdir) as state:
        require_open(state)
        rn = int(round_num) if round_num is not None else (latest_round_num(state) or 1)
        ts = now_local()
        if not voter:
            note = {"round": rn, "author": clean_author, "text": clean_text, "ts": ts}
            state.setdefault("notes", []).append(note)
            record_event_in_state(state, "note_posted", {"round": rn, "author": clean_author})
            return {"kind": "note", **note}

        rk = str(rn)
        ro = state.setdefault("rounds", {}).setdefault(
            rk,
            {
                "round": rn,
                "mode": "manual",
                "delta": "",
                "started_at": ts,
                "workdir": state.get("workdir"),
                "codex_effort": None,
                "resolution_version": state.get("resolution_version", 1),
                "expected_seats": [],
                "entries": {},
                "previous_entries": [],
            },
        )
        seat_key = f"voter:{clean_author.lower().replace(' ', '_')}"
        ev = referee.evaluate_reply(
            clean_text,
            ok=True,
            snapshot_files=merged_snapshot_files(state),
            code_access=bool(state.get("code_access")),
            allow_uncited=bool(state.get("allow_uncited")),
        )
        entry = {
            "seat_key": seat_key,
            "author": clean_author,
            "vote": ev["vote"],
            "detail": ev["detail"],
            "citation_checks": ev["citation_checks"],
            "verified_vetoes": ev["verified_vetoes"],
            "rejected_citations": ev["rejected_citations"],
            "unchecked_objections": ev["unchecked_objections"],
            "file_refs": ev["file_refs"],
            "text": clean_text,
            "ts": ts,
            "source": "internal",
            "elapsed_s": None,
            "resumed": False,
            "ok": True,
            "resolution_version": state.get("resolution_version", 1),
        }
        ro["entries"][seat_key] = entry
        clear_stale_decision_card(state)
        if seat_key not in ro.setdefault("expected_seats", []):
            ro["expected_seats"].append(seat_key)
        # Keep human voters separate from AI adapter `seats` so `auto` never tries to invoke `voter:*`.
        if seat_key not in state.setdefault("human_voters", []):
            state["human_voters"].append(seat_key)
        record_event_in_state(state, "vote_posted", {"round": rn, "author": clean_author, "vote": ev["vote"]})
        return {"kind": "vote", **entry}


def _prompt_header(code_access: bool, *, round_num: int = 1) -> str:
    if code_access:
        if round_num <= 1:
            return (
                "# WayAgree Code Review — Round 1 Blind Review (STRICT READ-ONLY)\n\n"
                "You may inspect files in the workspace to verify claims. "
                "NEVER edit files or run mutating commands.\n"
                "Citation rule: every `VETO_<ITEM>: <file:line> (<quoted code>)` is verified deterministically "
                "against the frozen snapshot. Fake files, out-of-range lines, or mismatched snippets are rejected.\n"
                "To approve with zero objections, end with a standalone line `FINAL_UNANIMOUS_SIGN_OFF`.\n\n"
            )
        return (
            "# WayAgree Code Review — Adversarial Cross-Examination (STRICT READ-ONLY)\n\n"
            "Do NOT flatter or politely echo other proposals. Your job is to verify or refute claims using exact `file:line` evidence.\n"
            "NEVER edit files or run mutating commands. "
            "Every `VETO_<ITEM>: <file:line> (<quoted code>)` is verified deterministically against the frozen snapshot.\n"
            "End with `FINAL_UNANIMOUS_SIGN_OFF` ONLY if no verified blocking flaw remains.\n\n"
        )
    if round_num <= 1:
        return (
            "# WayAgree Blind Debate — Round 1 (READ-ONLY, No Tools)\n\n"
            "Do NOT call tools, do NOT read or write files, and do NOT run commands.\n"
            "Review the brief (and any attached context below) independently and concisely (≤ 250 words). Structure your answer with:\n"
            "1. **Recommendation**: your concrete answer.\n"
            "2. **Key assumption**: the #1 assumption this rests on.\n"
            "3. **Flip condition**: the strongest evidence or constraint that would reverse your answer.\n\n"
            "If you see a concrete objection to the premise itself, write `VETO_<ITEM>: <reason and replacement>`.\n"
            "Do NOT sign off in Round 1 — Round 2 will cross-examine all proposals anonymously.\n\n"
        )
    return (
        "# WayAgree Adversarial Cross-Examination (READ-ONLY, No Tools)\n\n"
        "Do NOT call tools, do NOT read or write files, and do NOT run commands.\n"
        "Anti-sycophancy rule: do NOT flatter, agree politely, or write a summary essay.\n"
        "Proposals below are anonymized (`Proposal A / B / C`) to prevent brand bias.\n"
        "Attack the single sharpest flaw or hidden assumption that would flip a proposal's conclusion "
        "using `VETO_<ITEM>: <sharpest flaw and alternative>`.\n"
        "End with a standalone line `FINAL_UNANIMOUS_SIGN_OFF` ONLY if you find no flaw that reverses the recommendation.\n\n"
    )


def _format_context_blocks(state: Dict[str, Any]) -> str:
    blocks = state.get("context_blocks") or []
    if not blocks:
        return ""
    parts = ["## Attached Context\n"]
    for b in blocks:
        label = b.get("label") or b.get("kind") or "context"
        sha = b.get("sha256") or ""
        tag = f" (sha256:{sha})" if sha else ""
        parts.append(f"### {label}{tag}\n\n{str(b.get('text') or '').strip()}\n")
    return "\n".join(parts) + "\n"


def _format_round_entries(round_obj: Dict[str, Any], *, anonymize: bool = False) -> str:
    entries_map = round_obj.get("entries") or {}
    if not entries_map:
        return "(No replies recorded.)"
    items = sorted(entries_map.items(), key=lambda kv: kv[0]) if anonymize else list(entries_map.items())
    lines: List[str] = []
    for idx, (_sk, e) in enumerate(items):
        label = f"Proposal {chr(ord('A') + idx)}" if (anonymize and idx < 26) else (f"Proposal {idx + 1}" if anonymize else e.get("author", "Seat"))
        lines.append(f"### [{label}] (vote: `{e.get('vote', 'OPEN')}`)\n\n{str(e.get('text') or '').strip()}\n")
        for rej in e.get("rejected_citations") or []:
            lines.append(f"> [REFEREE REJECTED] `{rej.get('key')}` — {rej.get('reason')}\n")
    return "\n".join(lines).strip()


def build_prompt_from_state(
    state: Dict[str, Any],
    round_num: int,
    delta_text: str = "",
    *,
    resuming: bool = False,
    stateless_compact: bool = False,
    code_access: Optional[bool] = None,
) -> tuple[str, int, int]:
    """Build prompt cleanly from structured state (never double-counts delta)."""
    use_code = bool(state.get("code_access") if code_access is None else code_access)
    anonymize_peers = bool(state.get("anonymous_peer_review", True)) and round_num >= 2
    header = _prompt_header(use_code, round_num=round_num)
    brief = str(state.get("brief") or "").strip()
    ctx_text = _format_context_blocks(state)
    delta = (delta_text or "").strip()
    rounds = state.get("rounds", {})
    notes = state.get("notes", [])

    base_parts = [header, f"## Brief\n\n{brief}\n\n"]
    if ctx_text:
        base_parts.append(ctx_text)
    for rk in sorted((k for k in rounds.keys() if int(k) < round_num), key=int):
        base_parts.append(f"## Round {rk} Replies\n\n{_format_round_entries(rounds[rk], anonymize=anonymize_peers)}\n\n")
    prior_notes = [n for n in notes if int(n.get("round") or 0) <= round_num]
    if prior_notes:
        nlines = "\n".join(f"- [{n.get('author')}] (R{n.get('round')}): {n.get('text')}" for n in prior_notes)
        base_parts.append(f"## Moderator Notes\n\n{nlines}\n\n")
    if delta:
        base_parts.append(f"## Round {round_num} Ask\n\n{delta}\n")
    baseline_prompt = "".join(base_parts)

    if round_num <= 1 or (not resuming and not stateless_compact):
        actual_prompt = baseline_prompt
    elif resuming:
        parts = [
            header,
            f"Continuing same session in **Round {round_num}**. Prior background is already in your context.\n\n",
        ]
        prev = rounds.get(str(round_num - 1))
        if prev:
            parts.append(f"## Round {round_num - 1} Replies\n\n{_format_round_entries(prev, anonymize=anonymize_peers)}\n\n")
        new_notes = [n for n in notes if round_num - 1 <= int(n.get("round") or 0) <= round_num]
        if new_notes:
            nlines = "\n".join(f"- [{n.get('author')}] (R{n.get('round')}): {n.get('text')}" for n in new_notes)
            parts.append(f"## Recent Notes\n\n{nlines}\n\n")
        if delta:
            parts.append(f"## Round {round_num} Delta & Ask\n\n{delta}\n")
        actual_prompt = "".join(parts)
    else:
        parts = [header, f"## Brief\n\n{brief}\n\n"]
        if ctx_text:
            parts.append(ctx_text)
        prev = rounds.get(str(round_num - 1))
        if prev:
            parts.append(f"## Round {round_num - 1} Replies\n\n{_format_round_entries(prev, anonymize=anonymize_peers)}\n\n")
        if prior_notes:
            nlines = "\n".join(f"- [{n.get('author')}] (R{n.get('round')}): {n.get('text')}" for n in prior_notes)
            parts.append(f"## Moderator Notes\n\n{nlines}\n\n")
        if delta:
            parts.append(f"## Round {round_num} Delta & Ask\n\n{delta}\n")
        actual_prompt = "".join(parts)

    return actual_prompt, len(actual_prompt), len(baseline_prompt)


def _prev_verified_vetoes_for_seat(state: Dict[str, Any], round_num: int, seat_key: str) -> List[Dict[str, Any]]:
    cur_ver = int(state.get("resolution_version") or 1)
    for rn in range(round_num - 1, 0, -1):
        ro = state.get("rounds", {}).get(str(rn))
        if not ro:
            continue
        entry = (ro.get("entries") or {}).get(seat_key)
        if not entry or int(entry.get("resolution_version") or 1) != cur_ver:
            continue
        return list(entry.get("verified_vetoes") or [])
    return []


def evaluate_consensus(state: Dict[str, Any], round_num: Optional[int] = None) -> Dict[str, Any]:
    """Evaluate consensus strictly against resolution_version, expected roster, and live THINKING state."""
    rn = int(round_num) if round_num is not None else latest_round_num(state)
    cur_ver = int(state.get("resolution_version") or 1)
    if rn is None or str(rn) not in state.get("rounds", {}):
        return {
            "round": None,
            "expected": list(state.get("seats") or []),
            "signed": [],
            "vetoed": [],
            "carried_vetoes": [],
            "rejected_citations": [],
            "unchecked_objections": [],
            "opened": [],
            "errored": [],
            "pending": [],
            "total": len(state.get("seats") or []),
            "can_lock": False,
            "block_reason": "No rounds recorded yet.",
        }

    ro = state["rounds"][str(rn)]
    entries: Dict[str, Dict[str, Any]] = ro.get("entries") or {}
    expected_ordered: List[str] = []
    for k in (
        list(state.get("seats") or [])
        + list(state.get("human_voters") or [])
        + list(ro.get("expected_seats") or [])
        + list(entries.keys())
    ):
        if k not in expected_ordered:
            expected_ordered.append(k)

    live = state.get("live") or {}
    signed: List[str] = []
    vetoed: List[Dict[str, Any]] = []
    carried_vetoes: List[Dict[str, Any]] = []
    rejected_citations: List[Dict[str, Any]] = []
    unchecked_objections: List[Dict[str, Any]] = []
    opened: List[str] = []
    errored: List[str] = []
    pending: List[str] = []

    for seat_key in expected_ordered:
        live_info = live.get(seat_key) or {}
        live_rn = int(live_info.get("round") or 0)
        live_ver = int(live_info.get("resolution_version") or cur_ver)
        if is_live_thinking_active(live_info) and live_rn == rn and live_ver == cur_ver:
            pending.append(live_info.get("author") or seat_key)
            for cv in _prev_verified_vetoes_for_seat(state, rn, seat_key):
                carried_vetoes.append({"seat_key": seat_key, "author": live_info.get("author") or seat_key, **cv})
            continue

        entry = entries.get(seat_key)
        if entry is None or int(entry.get("resolution_version") or 1) != cur_ver:
            label = live_info.get("author") or seat_key
            if live_info.get("status") == "ERROR" and live_rn == rn and live_ver == cur_ver:
                errored.append(label)
            else:
                pending.append(label)
            for cv in _prev_verified_vetoes_for_seat(state, rn, seat_key):
                carried_vetoes.append({"seat_key": seat_key, "author": label, **cv})
            continue

        author = entry.get("author") or seat_key
        for rej in entry.get("rejected_citations") or []:
            rejected_citations.append({"seat_key": seat_key, "author": author, **rej})
        for unc in entry.get("unchecked_objections") or []:
            unchecked_objections.append({"seat_key": seat_key, "author": author, **unc})

        if not entry.get("ok", True) or entry.get("vote") == "ERROR":
            errored.append(author)
            for cv in _prev_verified_vetoes_for_seat(state, rn, seat_key):
                carried_vetoes.append({"seat_key": seat_key, "author": author, **cv})
            continue

        vote = entry.get("vote", "OPEN")
        if vote == "SIGN_OFF":
            signed.append(author)
        elif vote == "VETO":
            vlist = entry.get("verified_vetoes") or []
            if vlist:
                for v in vlist:
                    vetoed.append({"seat_key": seat_key, "author": author, **v})
            else:
                vetoed.append(
                    {
                        "seat_key": seat_key,
                        "author": author,
                        "key": "VETO",
                        "detail": entry.get("detail", ""),
                        "file_refs": entry.get("file_refs") or [],
                        "status": "VERIFIED",
                    }
                )
        else:
            opened.append(author)

    gaps = coverage_gaps(state)
    total = len(expected_ordered)
    if total == 0:
        can_lock, reason = False, "No voting seats configured."
    elif pending:
        can_lock, reason = False, f"{len(pending)} seat(s) pending ({', '.join(pending)})."
    elif errored:
        can_lock, reason = False, f"{len(errored)} seat(s) failed ({', '.join(errored)})."
    elif vetoed or carried_vetoes:
        cnt = len(vetoed) + len(carried_vetoes)
        who = ", ".join(sorted({v["author"] for v in vetoed + carried_vetoes}))
        can_lock, reason = False, f"{cnt} verified objection(s) pending ({who})."
    elif opened:
        can_lock, reason = False, f"{len(opened)} seat(s) still OPEN ({', '.join(opened)})."
    elif gaps:
        can_lock, reason = False, f"Incomplete coverage ({len(gaps)} gap(s)): {gaps[0]}"
    else:
        can_lock, reason = True, ""

    return {
        "round": rn,
        "resolution_version": cur_ver,
        "expected": expected_ordered,
        "signed": signed,
        "vetoed": vetoed,
        "carried_vetoes": carried_vetoes,
        "rejected_citations": rejected_citations,
        "unchecked_objections": unchecked_objections,
        "coverage_gaps": gaps,
        "opened": opened,
        "errored": errored,
        "pending": pending,
        "total": total,
        "can_lock": can_lock,
        "block_reason": reason,
    }


def lock_board(board_dir: Path | str, resolution_text: str = "", *, agent_brief: str = "") -> Dict[str, Any]:
    """Strict unanimous zero-VETO lock (requires OPEN board and complete coverage)."""
    bdir = board_dir_path(board_dir)
    with transaction(bdir) as state:
        require_open(state)
        consensus = evaluate_consensus(state)
        if not consensus["can_lock"]:
            raise ValueError(f"Cannot lock board: {consensus['block_reason']}")
        state["status"] = "LOCKED"
        state["locked_at"] = now_local()
        res_clean = (resolution_text or "").strip() or "Proceed with the reviewed proposal/patch."
        state["resolution_text"] = res_clean
        headline = f"Safe to proceed — all {consensus['total']} seat(s) agreed with zero verified issues."
        brief_txt = (agent_brief or "").strip()
        if not brief_txt:
            agreed_str = ", ".join(consensus["signed"]) if consensus["signed"] else "-"
            brief_txt = "\n".join(
                [
                    "WAYAGREE_HANDOFF | verdict=PASS",
                    f"Topic: {state.get('title', 'Review')}",
                    f"Summary: {headline}",
                    f"Recommended action: {res_clean}",
                    f"Agreed seats: {agreed_str}",
                    "Verify before shipping: run project tests and confirm assumptions still hold.",
                ]
            )
        state["decision_card"] = {
            "verdict": "PASS",
            "headline": headline,
            "next_step": res_clean,
            "tradeoff": "No unresolved blockers remain.",
            "agreed": consensus["signed"],
            "verified_issues": [],
            "disagreements": [],
            "rejected_citations": consensus["rejected_citations"],
            "unchecked_objections": consensus["unchecked_objections"],
            "agent_brief": brief_txt,
        }
        record_event_in_state(
            state,
            "board_locked",
            {"round": consensus["round"], "status": "LOCKED", "signed": len(consensus["signed"]), "total": consensus["total"]},
        )
    return consensus


def clear_stale_decision_card(state: Dict[str, Any]) -> None:
    """Invalidate any persisted OPEN-board decision_card when votes mutate."""
    if state.get("status", "OPEN") == "OPEN" and state.get("decision_card") is not None:
        state["decision_card"] = None
        state["resolution_text"] = ""


def decision_card_is_stale(state: Dict[str, Any]) -> bool:
    card = state.get("decision_card")
    if not isinstance(card, dict):
        return False
    if state.get("status") in ("LOCKED", "FINALIZED"):
        return False
    cur_ver = int(state.get("resolution_version") or 1)
    latest_rn = latest_round_num(state)
    card_ver = card.get("resolution_version")
    card_round = card.get("round")
    card_fp = card.get("votes_fingerprint")
    if card_ver is not None and int(card_ver) != cur_ver:
        return True
    if card_round is not None and latest_rn is not None and int(card_round) != latest_rn:
        return True
    if card_fp and card_fp != votes_fingerprint(state, latest_rn):
        return True
    return False


def finalize_board(board_dir: Path | str, decision_card: Dict[str, Any]) -> Dict[str, Any]:
    """Finalize board with a Decision Card. Rejects closed boards, pending seats, or stale cards."""
    bdir = board_dir_path(board_dir)
    with transaction(bdir) as state:
        if state.get("status") in ("LOCKED", "FINALIZED"):
            raise ValueError(f"Board is {state['status']}. Run `way-agree reopen` before changing resolution.")
        consensus = evaluate_consensus(state)
        active_running = [
            (v.get("author") or k)
            for k, v in (state.get("live") or {}).items()
            if is_live_thinking_active(v)
        ]
        if active_running:
            raise ValueError(f"Cannot finalize while seat(s) are running: {', '.join(active_running)}.")

        card_ver = decision_card.get("resolution_version")
        card_round = decision_card.get("round")
        card_fp = decision_card.get("votes_fingerprint")
        cur_ver = int(state.get("resolution_version") or 1)
        latest_rn = latest_round_num(state)
        cur_fp = votes_fingerprint(state, latest_rn)
        if card_ver is not None and int(card_ver) != cur_ver:
            raise ValueError("Stale decision card: resolution version changed; regenerate card.")
        if card_round is not None and latest_rn is not None and int(card_round) != latest_rn:
            raise ValueError(
                f"Stale decision card: card is for Round {card_round}, but latest round is Round {latest_rn}; regenerate card."
            )
        if card_fp and card_fp != cur_fp:
            raise ValueError("Stale decision card: board votes changed; regenerate card.")

        state["decision_card"] = decision_card
        state["resolution_text"] = str(decision_card.get("next_step") or "").strip()
        if decision_card.get("verdict") == "INCOMPLETE":
            state["status"] = "OPEN"
            state["finalized_at"] = None
            record_event_in_state(state, "board_incomplete", {"round": consensus["round"], "headline": decision_card.get("headline", "")})
        else:
            state["status"] = "FINALIZED"
            state["finalized_at"] = now_local()
            record_event_in_state(
                state,
                "board_finalized",
                {"round": consensus["round"], "status": "FINALIZED", "verdict": decision_card.get("verdict", "")},
            )
    return consensus


def render_markdown(state: Dict[str, Any]) -> str:
    lines: List[str] = [
        f"# WayAgree | {state.get('title', 'Untitled Review')}",
        "",
        f"- **Status**: `{state.get('status', 'OPEN')}` (resolution v{state.get('resolution_version', 1)})",
        f"- **Snapshot**: `{state.get('git_sha') or 'none'}`",
        f"- **Created**: `{state.get('created_at', '')}`",
        f"- **Mode**: `{'read-only code review' if state.get('code_access') else 'read-only text review'}`",
        "",
        "---",
        "",
        "## Brief",
        "",
        str(state.get("brief") or "").strip(),
        "",
    ]

    blocks = state.get("context_blocks") or []
    if blocks:
        lines.append("## Attached Context\n")
        for b in blocks:
            trunc = " (truncated)" if b.get("truncated") else ""
            lines.append(f"- **{b.get('label') or b.get('kind')}** `sha256:{b.get('sha256', '')}`{trunc}")
        lines.append("")

    notes = state.get("notes") or []
    if notes:
        lines.append("## Notes (Non-Voting)\n")
        for n in notes:
            lines.append(f"- **[{n.get('author')}]** (R{n.get('round')} | `{n.get('ts')}`): {n.get('text')}")
        lines.append("")

    for rk in sorted((state.get("rounds") or {}).keys(), key=int):
        ro = state["rounds"][rk]
        lines.append(f"## Round {rk} (`{ro.get('mode', 'review')}` | {ro.get('started_at', '')})\n")
        if ro.get("delta"):
            lines.append("> **Round Ask**:\n>")
            for dl in str(ro["delta"]).splitlines():
                lines.append(f"> {dl}")
            lines.append("")
        for e in (ro.get("entries") or {}).values():
            tags = [f"Round {rk}"]
            if e.get("elapsed_s") is not None:
                tags.append(f"{float(e['elapsed_s']):.1f}s")
            if e.get("resumed"):
                tags.append("resumed")
            tags.append(f"vote: `{e.get('vote', 'OPEN')}`")
            lines.append(f"### [{e.get('author')}] ({' | '.join(tags)})\n")
            lines.append(str(e.get("text") or "").strip())
            for rej in e.get("rejected_citations") or []:
                lines.append(f"\n> **UNSUPPORTED (Killed by Referee)**: `{rej.get('key')}` — {rej.get('reason')}")
            lines.append("")

    card = state.get("decision_card")
    if card:
        lines.append("---\n")
        lines.append("## Decision Card\n")
        lines.append(f"- **Verdict**: `{card.get('verdict', '')}` — {card.get('headline', '')}")
        lines.append(f"- **Next Step**: {card.get('next_step', '')}")
        lines.append(f"- **Trade-off**: {card.get('tradeoff', '')}")
        if card.get("rejected_citations"):
            lines.append("\n### Rejected Fake Citations (`UNSUPPORTED`)\n")
            for r in card["rejected_citations"]:
                lines.append(f"- **{r.get('author')}** `{r.get('key')}`: {r.get('reason')}")
        if card.get("agent_brief"):
            lines.append("\n### Agent Handoff Brief\n")
            lines.append("```text\n" + str(card["agent_brief"]).strip() + "\n```")
        lines.append("")

    m = state.get("metrics") or {}
    lines.append("---\n")
    lines.append("## Cost & Token Receipt\n")
    lines.append("- **Extra API spend**: `$0` (uses your existing CLI subscriptions)")
    lines.append(
        f"- **Estimated resend avoided**: `~{int(m.get('saved_tokens_est') or 0):,}` tokens "
        f"(`{float(m.get('saved_pct') or 0.0):+.1f}%`) | ref API equiv: `{m.get('headline_usd', '$0.00')}`"
    )
    lines.append(
        f"- **Raw chars**: actual `{int(m.get('actual_chars') or 0):,}` vs. "
        f"baseline `{int(m.get('baseline_chars') or 0):,}` | calls: `{int(m.get('total_calls') or 0)}`"
    )
    if m.get("usage_reported_calls"):
        lines.append(
            f"- **CLI-reported tokens** ({m['usage_reported_calls']}/{m['total_calls']} calls): "
            f"input `{int(m.get('total_input_tokens') or 0):,}`, "
            f"cache read `{int(m.get('total_cache_read_tokens') or 0):,}`, "
            f"output `{int(m.get('total_output_tokens') or 0):,}`"
        )
    lines.append("")
    return "\n".join(lines)


def render_resolution_md(state: Dict[str, Any]) -> str:
    card = state.get("decision_card") or {}
    m = state.get("metrics") or {}
    lines = [
        f"# Resolution — {state.get('title', 'Untitled Review')}",
        "",
        f"- **Status**: `{state.get('status', 'OPEN')}`",
        f"- **Verdict**: `{card.get('verdict', 'OPEN')}`",
        f"- **Snapshot**: `{state.get('git_sha') or 'none'}`",
        f"- **Timestamp**: `{state.get('locked_at') or state.get('finalized_at') or state.get('updated_at', '')}`",
        f"- **Resolution Version**: `v{state.get('resolution_version', 1)}`",
        "",
        "## Decision Card",
        "",
        f"- **Verdict**: {card.get('headline', 'Pending.')}",
        f"- **Next Step**: {card.get('next_step', 'Pending.')}",
        f"- **Trade-off**: {card.get('tradeoff', '')}",
        "",
    ]
    if card.get("verified_issues"):
        lines.append("## Verified Issues\n")
        for v in card["verified_issues"]:
            refs = f" (`{', '.join(v['file_refs'])}`)" if v.get("file_refs") else ""
            lines.append(f"- **{v.get('author')}**: {v.get('detail', '')}{refs}")
        lines.append("")
    if card.get("rejected_citations"):
        lines.append("## Rejected Fake Citations (`UNSUPPORTED`)\n")
        for r in card["rejected_citations"]:
            lines.append(f"- **{r.get('author')}** `{r.get('key')}`: {r.get('reason')}")
        lines.append("")
    if card.get("coverage_gaps"):
        lines.append("## Unreviewed / Truncated Context\n")
        for g in card["coverage_gaps"]:
            lines.append(f"- {g}")
        lines.append("")
    if card.get("unchecked_objections"):
        lines.append("## Unchecked Remarks (No `file:line` Citation)\n")
        for u in card["unchecked_objections"]:
            lines.append(f"- **{u.get('author')}**: {u.get('detail', '')}")
        lines.append("")
    if card.get("agent_brief"):
        lines.append("## Agent Handoff Brief\n")
        lines.append("```text\n" + str(card["agent_brief"]).strip() + "\n```\n")
    lines.extend(
        [
            "## Cost & Token Receipt",
            "",
            "- Extra API spend: `$0` (existing CLI subscriptions)",
            f"- Resend avoided (est.): `~{int(m.get('saved_tokens_est') or 0):,}` tokens (`{float(m.get('saved_pct') or 0.0):+.1f}%`)",
            f"- Ref. API equivalent: `{m.get('headline_usd', '$0.00')}`",
            f"- Usage coverage: `{int(m.get('usage_reported_calls') or 0)}/{int(m.get('total_calls') or 0)}` calls",
            "",
        ]
    )
    return "\n".join(lines)
