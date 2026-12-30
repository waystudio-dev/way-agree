"""Deterministic zero-LLM Citation Referee.

Extracts all VETO objections outside fenced code blocks and verifies `file:line`
references and inline quoted code snippets directly against the frozen reviewed
snapshot (`snapshot_files`, supporting both new `lines` and diff `deleted_lines`).

Statuses:
- `VERIFIED`: citation path exists, line/range is in bounds, and every quoted snippet matches nearby source bytes.
- `RELOCATED`: quoted snippet was slightly drifted (within ±15 lines) and auto-relocated to the exact matching line.
- `UNSUPPORTED`: file missing, line/range out of bounds, or any quoted snippet does not match the snapshot.
- `UNCHECKED`: code review VETO omitted a `file:line` citation OR points beyond a truncated snapshot window.
- `TEXT_OBJECTION`: non-code plan review objection (active VETO).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

FENCED_CODE_RE = re.compile(r"(?ms)^[ \t]*(```|~~~)[^\n]*\n.*?^[ \t]*\1[ \t]*$")
VETO_RE = re.compile(
    r"(?m)^\s*(?:(?:[-*]|\d+\.)\s+)?(?:\*\*)?(VETO[A-Z0-9_.\-]*)(?:\*\*)?\s*[:：]\s*(.+?)\s*$"
)
SIGN_RE = re.compile(r"^\s*`?(?:\*\*)?(FINAL_UNANIMOUS_SIGN_OFF|UNANIMOUS_SIGN_OFF)(?:\*\*)?`?\s*$")
EMPTY_VETO_VALS = {"none", "n/a", "na", "null", "0", "无", "没有", "-", "—", "none."}
FILE_LINE_RE = re.compile(
    r"(?<![\w./:@\\])([\w./\-]+\.[A-Za-z][A-Za-z0-9]{0,7})\s*[:：]\s*(\d+)(?:-(\d+))?(?!\d)"
)
NON_CODE_HOST_TLDS = {"com", "org", "net", "edu", "gov", "local", "arpa"}
BACKTICK_RE = re.compile(r"`([^`\n]{2,})`")
SHORT_CODE_HINT_RE = re.compile(r"[()\[\]{}.=+\-*/<>!:]")
GENERIC_RELOC_SNIPPETS = {
    "return true",
    "return false",
    "return none",
    "return 0",
    "return 1",
    "return",
    "pass",
    "break",
    "continue",
    "else:",
    "try:",
    "finally:",
}
GIT_PREFIX_RE = re.compile(r"^(?:a/|b/|\./)+")


def _extract_file_ref_matches(text: str) -> List[Tuple[int, int, str, str, str]]:
    """Return list of (start, end, path, start_line, end_line) for real code citations."""
    out: List[Tuple[int, int, str, str, str]] = []
    src = text or ""
    for m in FILE_LINE_RE.finditer(src):
        prefix = src[: m.start()]
        if prefix.endswith("://") or prefix.endswith("@"):
            continue
        path_str = m.group(1)
        if "/" not in path_str:
            ext = path_str.rsplit(".", 1)[-1].lower()
            if ext in NON_CODE_HOST_TLDS:
                continue
        out.append((m.start(), m.end(), path_str, m.group(2), m.group(3) or ""))
    return out


def extract_file_refs(text: str) -> List[Tuple[str, str, str]]:
    """Extract real code `file:line` references, skipping IPs, versions, URLs, and hostnames."""
    return [(p, ln, end_ln) for _s, _e, p, ln, end_ln in _extract_file_ref_matches(text)]


def strip_fenced_code(text: str) -> str:
    return FENCED_CODE_RE.sub("", text or "")


def _norm_ws(text: str) -> str:
    return " ".join((text or "").split())


def extract_all_vetoes(text: str) -> List[Tuple[str, str]]:
    """Extract all non-empty VETO lines outside fenced code blocks (preserving trailing backticks)."""
    stripped = strip_fenced_code(text)
    out: List[Tuple[str, str]] = []
    for m in VETO_RE.finditer(stripped):
        key = m.group(1).strip()
        val = m.group(2).strip()
        plain = val.strip("`*").strip()
        if plain.lower() in EMPTY_VETO_VALS:
            continue
        out.append((key, val))
    return out


def has_tail_sign_off(text: str) -> bool:
    stripped = strip_fenced_code(text)
    non_empty = [ln for ln in stripped.splitlines() if ln.strip()]
    tail = non_empty[-3:] if len(non_empty) >= 3 else non_empty
    return any(SIGN_RE.match(ln) for ln in tail)


def _match_snapshot_file(cited_path: str, snapshot_files: Dict[str, Any]) -> Optional[tuple[str, Dict[str, Any]]]:
    raw = cited_path.replace("\\", "/")
    norm = GIT_PREFIX_RE.sub("", raw)
    if norm in snapshot_files:
        return norm, snapshot_files[norm]
    # Only fall back to basename matching when the reviewer did NOT specify a directory prefix.
    if "/" not in norm:
        base = Path(norm).name
        matches = [(k, v) for k, v in snapshot_files.items() if Path(k).name == base]
        if len(matches) == 1:
            return matches[0]
    return None


def _extract_snippet_matches(body: str) -> List[Tuple[int, str]]:
    out: List[Tuple[int, str]] = []
    for m in BACKTICK_RE.finditer(body):
        s = m.group(1).strip()
        if not s:
            continue
        if FILE_LINE_RE.fullmatch(s):
            continue
        if len(s) < 6 and not SHORT_CODE_HINT_RE.search(s):
            continue
        out.append((m.start(), s))
    return out


def _extract_code_snippets(body: str) -> List[str]:
    return [s for _pos, s in _extract_snippet_matches(body)]


def _window_for_ref(
    snap_info: Dict[str, Any],
    start_ln: int,
    end_ln: int,
) -> tuple[List[str], bool, Optional[str]]:
    """Return (version_isolated_windows, is_uncaptured, error_reason)."""
    lines_map: Dict[str, str] = snap_info.get("lines") or {}
    deleted_map: Dict[str, str] = snap_info.get("deleted_lines") or {}
    line_count = int(snap_info.get("line_count") or 0)
    deleted_only = bool(snap_info.get("deleted_only", False))
    truncated = bool(snap_info.get("truncated", False))

    if end_ln < start_ln:
        return [], False, f"Invalid line range {start_ln}-{end_ln}."

    if deleted_only:
        max_del = max((int(k) for k in deleted_map.keys()), default=0)
        if start_ln < 1 or end_ln > max_del:
            return [], False, f"{start_ln}-{end_ln} out of range in deleted file (had {max_del} line(s) in diff)."
        win = "\n".join(deleted_map.get(str(i), "") for i in range(max(1, start_ln - 2), min(max_del, end_ln + 2) + 1))
        return [_norm_ws(win)], False, None

    # Allow matching a line strictly inside `deleted_lines` even if new file is shorter.
    in_deleted = all(str(i) in deleted_map for i in range(start_ln, end_ln + 1))
    if not in_deleted and (start_ln < 1 or end_ln > line_count):
        if start_ln == end_ln:
            return [], False, f"line {start_ln} out of range (file has {line_count} lines)."
        return [], False, f"range {start_ln}-{end_ln} out of range (file has {line_count} lines)."

    # Require EVERY cited line in range to be captured when snapshot is truncated (unless fully in deleted_lines).
    if truncated and not in_deleted and not all(str(i) in lines_map for i in range(start_ln, end_ln + 1)):
        label = f"line {start_ln} beyond captured snapshot window." if start_ln == end_ln else f"range {start_ln}-{end_ln} extends beyond captured snapshot window."
        return [], True, label

    lo = max(1, start_ln - 2)
    hi = end_ln + 2
    new_parts: List[str] = []
    del_parts: List[str] = []
    for i in range(lo, hi + 1):
        k = str(i)
        if k in lines_map:
            new_parts.append(lines_map[k])
        if k in deleted_map:
            del_parts.append(deleted_map[k])

    windows: List[str] = []
    new_win = _norm_ws(" ".join(new_parts))
    del_win = _norm_ws(" ".join(del_parts))
    if new_win:
        windows.append(new_win)
    if del_win:
        windows.append(del_win)
    return windows, False, None


def _relocate_snippet(
    snap_info: Dict[str, Any],
    start_ln: int,
    end_ln: int,
    snippets: List[str],
    radius: int = 15,
) -> Optional[int]:
    """Search for a UNIQUE exact match of ALL snippets in `lines` within ±radius lines."""
    if not snippets:
        return None
    lines_map: Dict[str, str] = snap_info.get("lines") or {}
    line_count = int(snap_info.get("line_count") or 0)
    if line_count <= 0 or snap_info.get("deleted_only"):
        return None
    # Wildly out-of-range hallucinations (e.g., line 99 on a 26-line file) MUST stay UNSUPPORTED.
    if start_ln < 1 or start_ln > line_count + 5:
        return None
    if snap_info.get("truncated") and str(min(line_count, end_ln + radius)) not in lines_map:
        return None

    norm_snips = [_norm_ws(s) for s in snippets]
    # Refuse relocating generic boilerplate or very short snippets that match unrelated branches.
    if all(ns.lower() in GENERIC_RELOC_SNIPPETS or len(ns) < 12 for ns in norm_snips):
        return None

    span = max(0, end_ln - start_ln)
    first_ns = norm_snips[0]

    def _find_exact_matches(win_span: int, require_first_line_contributes: bool = False) -> set[int]:
        found: set[int] = set()
        for cand in range(1, line_count + 1):
            hi_ln = min(line_count, cand + win_span)
            win_lines = [lines_map.get(str(i)) for i in range(cand, hi_ln + 1)]
            if any(ln is None for ln in win_lines):
                continue
            win_norm = _norm_ws(" ".join(ln for ln in win_lines if ln is not None))
            if not all(ns in win_norm for ns in norm_snips):
                continue
            if require_first_line_contributes and win_span > 0:
                tail_norm = _norm_ws(" ".join(ln for ln in win_lines[1:] if ln is not None))
                if all(ns in tail_norm for ns in norm_snips):
                    continue
            anchor = cand
            for exact_ln in range(cand, hi_ln + 1):
                txt = lines_map.get(str(exact_ln)) or ""
                if first_ns in _norm_ws(txt):
                    anchor = exact_ln
                    break
            found.add(anchor)
        return found

    matches = _find_exact_matches(span, require_first_line_contributes=(span > 0))
    if not matches and span == 0:
        matches = _find_exact_matches(1, require_first_line_contributes=True)

    # Require a UNIQUE match in the captured file so ambiguous statements never relocate blindly.
    if len(matches) != 1:
        return None
    anchor = next(iter(matches))
    if abs(anchor - start_ln) > radius:
        return None
    return anchor


def _snippet_exists_in_snapshot(snippet: str, snap_info: Dict[str, Any]) -> bool:
    ns = _norm_ws(snippet)
    if not ns:
        return False
    lines_map: Dict[str, str] = snap_info.get("lines") or {}
    deleted_map: Dict[str, str] = snap_info.get("deleted_lines") or {}
    if lines_map:
        full_new = _norm_ws(" ".join(lines_map[k] for k in sorted(lines_map.keys(), key=int)))
        if ns in full_new:
            return True
    if deleted_map:
        full_del = _norm_ws(" ".join(deleted_map[k] for k in sorted(deleted_map.keys(), key=int)))
        if ns in full_del:
            return True
    return False


def verify_vetoes(
    vetoes: List[Tuple[str, str]],
    snapshot_files: Dict[str, Any],
    *,
    code_access: bool,
    allow_uncited: bool = False,
    allow_relocate: bool = True,
    lenient_snippets: bool = False,
    uncertain_paths: Optional[Dict[str, str]] = None,
) -> List[Dict[str, Any]]:
    checks: List[Dict[str, Any]] = []
    uncertain_map = uncertain_paths or {}
    for key, body in vetoes:
        ref_matches = _extract_file_ref_matches(body)
        refs = [(p, ln, end_ln) for _s, _e, p, ln, end_ln in ref_matches]
        formatted_refs = [
            f"{p}:{ln}" if not end_ln else f"{p}:{ln}-{end_ln}"
            for p, ln, end_ln in refs
        ]
        snippet_matches = _extract_snippet_matches(body)
        snippets = [s for _pos, s in snippet_matches]

        if not code_access:
            checks.append(
                {
                    "key": key,
                    "detail": f"{key}: {body}",
                    "status": "TEXT_OBJECTION",
                    "file_refs": formatted_refs,
                    "reason": "Non-code plan review objection.",
                }
            )
            continue

        if not refs:
            checks.append(
                {
                    "key": key,
                    "detail": f"{key}: {body}",
                    "status": "VERIFIED" if allow_uncited else "UNCHECKED",
                    "file_refs": [],
                    "reason": "Allowed without citation." if allow_uncited else "No file:line citation provided.",
                }
            )
            continue

        ref_windows: List[str] = []
        per_ref_windows: List[List[str]] = []
        per_ref_snaps: List[Optional[tuple[str, Dict[str, Any]]]] = []
        matched_snaps: List[tuple[str, Dict[str, Any]]] = []
        verified_refs: List[str] = []
        bad_reason: Optional[str] = None
        uncaptured_reason: Optional[str] = None
        last_verified_ref: Optional[str] = None
        single_match: Optional[tuple[str, Dict[str, Any], int, int]] = None

        for p, ln_str, end_str in refs:
            start_ln = int(ln_str)
            end_ln = int(end_str) if end_str else start_ln
            matched = _match_snapshot_file(p, snapshot_files)
            if matched is None:
                if p in uncertain_map:
                    uncaptured_reason = uncertain_map[p]
                    per_ref_windows.append([])
                    per_ref_snaps.append(None)
                    continue
                bad_reason = f"File '{p}' not found in reviewed snapshot."
                break
            snap_key, snap_info = matched
            win_list, is_uncaptured, err_reason = _window_for_ref(snap_info, start_ln, end_ln)
            if err_reason and not is_uncaptured:
                bad_reason = f"{snap_key}: {err_reason}"
                break
            if is_uncaptured:
                uncaptured_reason = f"{snap_key}: {err_reason}"
                per_ref_windows.append([])
                per_ref_snaps.append(None)
                continue
            ref_windows.extend(win_list)
            per_ref_windows.append(win_list)
            per_ref_snaps.append((snap_key, snap_info))
            matched_snaps.append((snap_key, snap_info))
            last_verified_ref = f"{snap_key}:{start_ln}" if start_ln == end_ln else f"{snap_key}:{start_ln}-{end_ln}"
            verified_refs.append(last_verified_ref)
            if len(refs) == 1:
                single_match = (snap_key, snap_info, start_ln, end_ln)

        if bad_reason:
            checks.append(
                {
                    "key": key,
                    "detail": f"{key}: {body}",
                    "status": "UNSUPPORTED",
                    "file_refs": formatted_refs,
                    "reason": bad_reason,
                }
            )
            continue

        if uncaptured_reason and not ref_windows:
            checks.append(
                {
                    "key": key,
                    "detail": f"{key}: {body}",
                    "status": "UNCHECKED",
                    "file_refs": formatted_refs,
                    "reason": uncaptured_reason,
                }
            )
            continue

        # Bind EVERY snippet strictly to its own owning ref (never borrow another file's window).
        owner_indices: List[int] = []
        for s_pos, _snip in snippet_matches:
            owner: Optional[int] = None
            for idx, (r_start, _r_end, _p, _ln, _end_ln) in enumerate(ref_matches):
                if r_start <= s_pos:
                    owner = idx
                else:
                    break
            owner_indices.append(0 if owner is None else owner)

        missing_snippet: Optional[str] = None
        missing_owner_idx: Optional[int] = None
        for idx, (_s_pos, snip) in enumerate(snippet_matches):
            ns = _norm_ws(snip)
            owner_idx = owner_indices[idx]
            target_windows = per_ref_windows[owner_idx]
            if not target_windows:
                # Owning ref was uncaptured/truncated; do not borrow another ref's window.
                continue
            if not any(ns in w for w in target_windows):
                missing_snippet = snip
                missing_owner_idx = owner_idx
                break

        if missing_snippet is not None:
            if allow_relocate and single_match is not None and not uncaptured_reason:
                snap_key, snap_info, start_ln, end_ln = single_match
                reloc_ln = _relocate_snippet(snap_info, start_ln, end_ln, snippets, radius=15)
                if reloc_ln is not None:
                    checks.append(
                        {
                            "key": key,
                            "detail": f"{key}: {body}",
                            "status": "RELOCATED",
                            "relocated_from": start_ln,
                            "relocated_to": reloc_ln,
                            "file_refs": [f"{snap_key}:{reloc_ln}"],
                            "reason": f"Line drifted: snippet matched at {snap_key}:{reloc_ln} (cited {start_ln}→{reloc_ln}).",
                        }
                    )
                    continue
            if lenient_snippets and matched_snaps and not any(
                _snippet_exists_in_snapshot(missing_snippet, si) for _, si in matched_snaps
            ):
                owner_snap = (
                    per_ref_snaps[missing_owner_idx]
                    if missing_owner_idx is not None and missing_owner_idx < len(per_ref_snaps)
                    else None
                )
                target_label = owner_snap[0] if owner_snap is not None else matched_snaps[0][0]
                checks.append(
                    {
                        "key": key,
                        "detail": f"{key}: {body}",
                        "status": "UNCHECKED",
                        "file_refs": formatted_refs,
                        "reason": f"Quoted snippet `{missing_snippet}` not found in {target_label} (may be a suggested fix rather than existing code).",
                    }
                )
                continue
            checks.append(
                {
                    "key": key,
                    "detail": f"{key}: {body}",
                    "status": "UNSUPPORTED",
                    "file_refs": formatted_refs,
                    "reason": f"Quoted snippet `{missing_snippet}` not found near cited line(s).",
                }
            )
        elif uncaptured_reason:
            checks.append(
                {
                    "key": key,
                    "detail": f"{key}: {body}",
                    "status": "UNCHECKED",
                    "file_refs": formatted_refs,
                    "reason": uncaptured_reason,
                }
            )
        else:
            ref_label = ", ".join(verified_refs) if verified_refs else str(last_verified_ref or "")
            checks.append(
                {
                    "key": key,
                    "detail": f"{key}: {body}",
                    "status": "VERIFIED",
                    "file_refs": formatted_refs,
                    "reason": f"Matched snapshot at {ref_label}.",
                }
            )
    return checks


def evaluate_reply(
    text: str,
    *,
    ok: bool,
    snapshot_files: Dict[str, Any],
    code_access: bool,
    allow_uncited: bool = False,
) -> Dict[str, Any]:
    if not ok:
        first_line = (text or "Execution failed").splitlines()[0][:240]
        return {
            "vote": "ERROR",
            "detail": first_line,
            "citation_checks": [],
            "verified_vetoes": [],
            "relocated_citations": [],
            "rejected_citations": [],
            "unchecked_objections": [],
            "file_refs": [],
        }

    vetoes = extract_all_vetoes(text)
    checks = verify_vetoes(vetoes, snapshot_files, code_access=code_access, allow_uncited=allow_uncited)
    verified = [c for c in checks if c["status"] in ("VERIFIED", "RELOCATED", "TEXT_OBJECTION")]
    relocated = [c for c in checks if c["status"] == "RELOCATED"]
    rejected = [c for c in checks if c["status"] == "UNSUPPORTED"]
    unchecked = [c for c in checks if c["status"] == "UNCHECKED"]

    all_refs: List[str] = []
    for c in checks:
        for r in c["file_refs"]:
            if r not in all_refs:
                all_refs.append(r)

    if verified:
        vote = "VETO"
        detail = verified[0]["detail"]
    elif rejected:
        # Never allow silent SIGN_OFF when an explicit VETO was raised!
        vote = "OPEN"
        detail = f"Rejected {len(rejected)} unsupported citation(s): {rejected[0]['reason']}"
    elif unchecked:
        # Never allow silent SIGN_OFF when an explicit VETO remained unchecked!
        vote = "OPEN"
        detail = unchecked[0]["detail"]
    elif has_tail_sign_off(text):
        vote = "SIGN_OFF"
        detail = "FINAL_UNANIMOUS_SIGN_OFF"
    else:
        vote = "OPEN"
        detail = ""

    return {
        "vote": vote,
        "detail": detail,
        "citation_checks": checks,
        "verified_vetoes": verified,
        "relocated_citations": relocated,
        "rejected_citations": rejected,
        "unchecked_objections": unchecked,
        "file_refs": all_refs,
    }
