"""Standalone zero-LLM citation checker for ANY AI review text (stdin, file, or fixture)."""

from __future__ import annotations

import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import context, referee

SKIP_WALK_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".wayagree", ".wayboard", "dist", "build"}
MAX_WALK_FILES = 2000


def _find_unique_basename(
    root: Path,
    basename: str,
    index_state: Dict[str, Any],
) -> Tuple[Optional[str], Optional[str]]:
    if not index_state.get("built"):
        by_name: Dict[str, List[str]] = {}
        count = 0
        truncated = False
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in sorted(dirnames) if d not in SKIP_WALK_DIRS]
            for fn in sorted(filenames):
                count += 1
                if count > MAX_WALK_FILES:
                    truncated = True
                    break
                full = Path(dirpath) / fn
                try:
                    rel = full.relative_to(root).as_posix()
                except ValueError:
                    continue
                by_name.setdefault(fn, []).append(rel)
            if truncated:
                break
        index_state["built"] = True
        index_state["truncated"] = truncated
        index_state["by_name"] = by_name

    if index_state.get("truncated"):
        return (
            None,
            f"Workspace index truncated at {MAX_WALK_FILES} files; cannot confirm unique match for '{basename}'.",
        )
    matches = index_state["by_name"].get(basename) or []
    return (matches[0], None) if len(matches) == 1 else (None, None)


def _build_lazy_snapshot(
    cited_paths: List[str],
    workdir: Path,
    *,
    include_git_diff: bool = False,
) -> Tuple[Dict[str, Any], Dict[str, str], bool]:
    snapshots: Dict[str, Any] = {}
    uncertain_paths: Dict[str, str] = {}
    if include_git_diff:
        try:
            diff_blk = context.collect_git_diff(workdir, allow_empty=True)
            snapshots.update(diff_blk.get("snapshot_files") or {})
        except Exception:
            pass

    index_state: Dict[str, Any] = {"built": False, "truncated": False, "by_name": {}}
    for raw_p in cited_paths:
        norm = re.sub(r"^(?:a/|b/|\./)+", "", raw_p.replace("\\", "/"))
        if not norm or ".." in Path(norm).parts or norm.startswith("/"):
            continue
        if norm in snapshots:
            continue
        snap, _ = context._snapshot_file(workdir, norm)
        if snap is not None:
            snapshots[norm] = snap
            continue
        if "/" not in norm:
            unique_rel, uncertain_reason = _find_unique_basename(workdir, Path(norm).name, index_state)
            if uncertain_reason:
                uncertain_paths[raw_p] = uncertain_reason
            elif unique_rel and unique_rel not in snapshots:
                snap, _ = context._snapshot_file(workdir, unique_rel)
                if snap is not None:
                    snapshots[unique_rel] = snap
    return snapshots, uncertain_paths, bool(index_state.get("truncated"))


def check_review_text(
    review_text: str,
    workdir: Path | str,
    *,
    snapshot_files: Optional[Dict[str, Any]] = None,
    include_git_diff: bool = False,
    strict_snippets: bool = False,
) -> Dict[str, Any]:
    """Deterministically verify every `file:line` claim in arbitrary AI review text (zero LLM calls)."""
    t0 = time.monotonic()
    root = Path(workdir).expanduser().resolve()
    stripped = referee.strip_fenced_code(review_text or "")

    claims: List[Tuple[str, str]] = []
    cited_paths: List[str] = []
    for idx, line in enumerate(stripped.splitlines(), start=1):
        clean = line.strip()
        if not clean:
            continue
        refs = referee.extract_file_refs(clean)
        if not refs:
            continue
        claims.append((f"L{idx}", clean))
        for p, _ln, _end in refs:
            if p not in cited_paths:
                cited_paths.append(p)

    if snapshot_files is not None:
        snaps = snapshot_files
        uncertain_paths: Dict[str, str] = {}
        index_truncated = False
    else:
        snaps, uncertain_paths, index_truncated = _build_lazy_snapshot(
            cited_paths, root, include_git_diff=include_git_diff
        )

    items = referee.verify_vetoes(
        claims,
        snaps,
        code_access=True,
        allow_uncited=False,
        allow_relocate=True,
        lenient_snippets=not strict_snippets,
        uncertain_paths=uncertain_paths,
    )

    verified = sum(1 for x in items if x["status"] == "VERIFIED")
    relocated = sum(1 for x in items if x["status"] == "RELOCATED")
    unsupported = sum(1 for x in items if x["status"] == "UNSUPPORTED")
    unchecked = sum(1 for x in items if x["status"] == "UNCHECKED")

    return {
        "total": len(items),
        "verified": verified,
        "relocated": relocated,
        "unsupported": unsupported,
        "unchecked": unchecked,
        "index_truncated": index_truncated,
        "elapsed_ms": round((time.monotonic() - t0) * 1000.0, 1),
        "items": items,
    }


def format_check_report(report: Dict[str, Any]) -> str:
    symbols = {
        "VERIFIED": "✓ VERIFIED   ",
        "RELOCATED": "↻ RELOCATED  ",
        "UNSUPPORTED": "✗ KILLED     ",
        "UNCHECKED": "? UNCHECKED  ",
    }
    lines: List[str] = []
    if not report.get("items"):
        lines.append("No `file:line` citations found in input.")
        return "\n".join(lines)

    for item in report["items"]:
        sym = symbols.get(item["status"], item["status"])
        lines.append(f"  {sym} {item['detail']}")
        lines.append(f"                → {item['reason']}")

    lines.append("")
    lines.append(
        f"Summary: {report['total']} citation(s) checked in {report['elapsed_ms']}ms "
        f"— {report['verified']} verified, {report['relocated']} relocated, "
        f"{report['unsupported']} killed, {report['unchecked']} unchecked."
    )
    return "\n".join(lines)
