"""Unified git diff, workspace file collector, dual-version snapshot builder, and fixture loader."""

from __future__ import annotations

import hashlib
import re
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

FIXTURES_DIR = Path(__file__).parent / "fixtures"
HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
MAX_SNAPSHOT_LINES = 2000
MAX_FILE_READ_BYTES = 2 * 1024 * 1024
MAX_UNTRACKED_FILES = 20
MAX_UNTRACKED_LINES = 200
INTERNAL_DIRS = {".wayagree", ".wayboard", ".git"}


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()[:12]


def _truncate(text: str, max_chars: int) -> tuple[str, bool, int]:
    original = len(text)
    if original <= max_chars:
        return text, False, original
    clipped = text[:max_chars]
    marker = f"\n\n... [TRUNCATED: showing {max_chars} of {original} chars] ...\n"
    return clipped + marker, True, original


def _is_internal_path(rel_path: str) -> bool:
    parts = Path(rel_path).parts
    return any(p in INTERNAL_DIRS for p in parts)


def _read_text_bounded(path: Path) -> tuple[Optional[str], Optional[str]]:
    """Read up to MAX_FILE_READ_BYTES, returning (text, skip_reason)."""
    try:
        size = path.stat().st_size
    except OSError as exc:
        return None, f"unreadable ({exc})"
    if size > MAX_FILE_READ_BYTES:
        return None, f"file exceeds {MAX_FILE_READ_BYTES // 1024}KB read cap"
    try:
        with path.open("rb") as f:
            raw = f.read(MAX_FILE_READ_BYTES + 1)
    except OSError as exc:
        return None, f"unreadable ({exc})"
    if len(raw) > MAX_FILE_READ_BYTES:
        return None, f"file exceeds {MAX_FILE_READ_BYTES // 1024}KB read cap"
    if b"\x00" in raw[:4096]:
        return None, "binary file skipped"
    return raw.decode("utf-8", errors="replace"), None


def _snapshot_file(root: Path, rel_path: str) -> tuple[Optional[Dict[str, Any]], Optional[str]]:
    try:
        full = (root / rel_path).resolve()
        full.relative_to(root)
    except (ValueError, OSError):
        return None, "outside workspace"
    if not full.is_file():
        return None, "not a regular file"
    text, skip = _read_text_bounded(full)
    if skip is not None or text is None:
        return None, skip
    all_lines = text.splitlines()
    limited = all_lines[:MAX_SNAPSHOT_LINES]
    return {
        "line_count": len(all_lines),
        "truncated": len(all_lines) > MAX_SNAPSHOT_LINES,
        "deleted_only": False,
        "lines": {str(i + 1): ln for i, ln in enumerate(limited)},
        "deleted_lines": {},
    }, None


def _parse_deleted_lines(diff_text: str) -> tuple[List[str], Dict[str, Dict[str, str]], List[str]]:
    """Parse unified diff to collect touched new files, deleted lines map, and fully deleted files."""
    touched: List[str] = []
    deleted_map: Dict[str, Dict[str, str]] = {}
    deleted_files: List[str] = []
    old_file: Optional[str] = None
    new_file: Optional[str] = None
    active_key: Optional[str] = None
    old_ln = 0

    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            old_file = None
            new_file = None
            active_key = None
            continue
        if line.startswith("--- "):
            raw = line[4:].strip()
            old_file = None if raw == "/dev/null" else raw.removeprefix("a/")
            continue
        if line.startswith("+++ "):
            raw = line[4:].strip()
            if raw == "/dev/null":
                new_file = None
                if old_file:
                    active_key = old_file
                    if old_file not in deleted_files:
                        deleted_files.append(old_file)
            else:
                new_file = raw.removeprefix("b/")
                active_key = new_file
                if new_file not in touched:
                    touched.append(new_file)
            continue
        hm = HUNK_RE.match(line)
        if hm:
            old_ln = int(hm.group(1))
            continue
        if active_key and line.startswith("-") and not line.startswith("---"):
            deleted_map.setdefault(active_key, {})[str(old_ln)] = line[1:]
            old_ln += 1
        elif active_key and line.startswith(" "):
            old_ln += 1
    return touched, deleted_map, deleted_files


BINARY_DIFF_RE = re.compile(r"^Binary files (?:a/(.+?)|/dev/null) and (?:b/(.+?)|/dev/null) differ$")


def _parse_binary_diff_files(diff_text: str) -> List[str]:
    """Detect tracked/staged/unstaged binary file diffs reported by git."""
    binaries: List[str] = []
    cur_diff_path: Optional[str] = None
    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            parts = line.split()
            if len(parts) >= 4:
                p_new = parts[3].removeprefix("b/")
                p_old = parts[2].removeprefix("a/")
                cur_diff_path = p_new if p_new != "/dev/null" else p_old
            else:
                cur_diff_path = None
            continue
        bm = BINARY_DIFF_RE.match(line)
        if bm:
            rel = bm.group(2) or bm.group(1) or cur_diff_path
            if rel and rel not in binaries:
                binaries.append(rel)
            continue
        if line.strip() == "GIT binary patch" and cur_diff_path and cur_diff_path not in binaries:
            binaries.append(cur_diff_path)
    return binaries


def _git_run(args: List[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-c", "core.quotepath=false", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )


def _git_meta(wdir: Path) -> tuple[str, bool]:
    sha_proc = _git_run(["rev-parse", "--short", "HEAD"], wdir)
    sha = sha_proc.stdout.strip() if sha_proc.returncode == 0 and sha_proc.stdout.strip() else "unborn"
    st_proc = _git_run(["status", "--porcelain"], wdir)
    dirty = bool(st_proc.returncode == 0 and st_proc.stdout.strip())
    return sha, dirty


def collect_git_diff(
    workdir: str | Path,
    base: Optional[str] = None,
    max_chars: int = 60000,
    allow_empty: bool = False,
) -> Dict[str, Any]:
    """Collect unified diff (committed + staged + unstaged + untracked) and dual-version snapshot."""
    wdir = Path(workdir).expanduser().resolve()
    sha, dirty = _git_meta(wdir)
    sections: List[str] = []
    touched_files: List[str] = []
    all_deleted_lines: Dict[str, Dict[str, str]] = {}
    deleted_files: List[str] = []
    omitted_items: List[str] = []

    def _merge_diff_output(hdr: str, out: str) -> None:
        sections.append(f"{hdr}\n{out}")
        t, dmap, dfiles = _parse_deleted_lines(out)
        for fn in t:
            if fn not in touched_files:
                touched_files.append(fn)
        for fn in dfiles:
            if fn not in deleted_files:
                deleted_files.append(fn)
        for k, v in dmap.items():
            all_deleted_lines.setdefault(k, {}).update(v)
        for bf in _parse_binary_diff_files(out):
            if _is_internal_path(bf):
                continue
            item = f"{bf}: binary diff skipped"
            if item not in omitted_items:
                omitted_items.append(item)

    if base:
        mb_proc = _git_run(["merge-base", base, "HEAD"], wdir)
        ref = mb_proc.stdout.strip() if mb_proc.returncode == 0 and mb_proc.stdout.strip() else base
        diff_proc = _git_run(["diff", "--no-color", "--no-ext-diff", ref, "--"], wdir)
        if diff_proc.returncode != 0:
            raise RuntimeError(f"git diff failed: {(diff_proc.stderr or diff_proc.stdout).strip()[:300]}")
        out = diff_proc.stdout.strip()
        if out:
            _merge_diff_output(f"# git diff {base} (committed + staged + unstaged)", out)
        label = f"git diff {base} (committed + staged + unstaged)"
    else:
        for cmd_args, hdr in (
            (["diff", "--no-color", "--no-ext-diff", "--cached", "--"], "# git diff --cached (staged)"),
            (["diff", "--no-color", "--no-ext-diff", "--"], "# git diff (unstaged)"),
        ):
            p = _git_run(cmd_args, wdir)
            if p.returncode != 0:
                raise RuntimeError(f"git diff failed: {(p.stderr or p.stdout).strip()[:300]}")
            out = p.stdout.strip()
            if out:
                _merge_diff_output(hdr, out)
        label = "git diff (staged + unstaged + untracked)"

    # Build snapshot_files for touched + deleted files
    snapshot_files: Dict[str, Any] = {}
    for rel in touched_files:
        if _is_internal_path(rel):
            continue
        snap, skip = _snapshot_file(wdir, rel)
        if snap is None:
            if skip:
                omitted_items.append(f"{rel}: {skip}")
            continue
        if snap.get("truncated"):
            omitted_items.append(f"{rel}: snapshot truncated at {MAX_SNAPSHOT_LINES} lines")
        if rel in all_deleted_lines:
            snap["deleted_lines"] = all_deleted_lines[rel]
        snapshot_files[rel] = snap

    for rel in deleted_files:
        if rel in snapshot_files or _is_internal_path(rel):
            continue
        dlines = all_deleted_lines.get(rel) or {}
        if dlines:
            snapshot_files[rel] = {
                "line_count": 0,
                "truncated": False,
                "deleted_only": True,
                "lines": {},
                "deleted_lines": dlines,
            }

    # Untracked non-ignored files (explicitly excluding .wayagree/, .wayboard/, .git/)
    untracked_proc = _git_run(["ls-files", "--others", "--exclude-standard"], wdir)
    untracked_all = [
        ln.strip()
        for ln in untracked_proc.stdout.splitlines()
        if ln.strip() and not _is_internal_path(ln.strip())
    ] if untracked_proc.returncode == 0 else []

    if len(untracked_all) > MAX_UNTRACKED_FILES:
        for extra in untracked_all[MAX_UNTRACKED_FILES:]:
            omitted_items.append(f"{extra}: omitted (>{MAX_UNTRACKED_FILES} untracked files)")

    untracked_sections: List[str] = []
    for rel in untracked_all[:MAX_UNTRACKED_FILES]:
        snap, skip = _snapshot_file(wdir, rel)
        if snap is None:
            if skip:
                omitted_items.append(f"{rel}: {skip}")
            continue
        snapshot_files[rel] = snap
        if snap["line_count"] > MAX_UNTRACKED_LINES:
            omitted_items.append(f"{rel}: untracked preview truncated at {MAX_UNTRACKED_LINES}/{snap['line_count']} lines")
        numbered = "\n".join(f"L{k}: {v}" for k, v in list(snap["lines"].items())[:MAX_UNTRACKED_LINES])
        untracked_sections.append(f"### New untracked file: {rel}\n```\n{numbered}\n```")
    if untracked_sections:
        sections.append("\n\n".join(untracked_sections))

    raw = "\n\n".join(sections).strip()
    if not raw:
        if not allow_empty:
            raise ValueError("No git changes detected (empty diff). Make changes or pass --allow-empty-diff.")
        raw = "(No diff changes detected.)"

    clipped, truncated, orig_len = _truncate(raw, max_chars)
    if truncated:
        omitted_items.append(f"diff output truncated ({max_chars}/{orig_len} chars)")

    return {
        "kind": "git_diff",
        "label": label,
        "base": base,
        "git_sha": sha,
        "dirty": dirty,
        "text": clipped,
        "truncated": truncated,
        "original_chars": orig_len,
        "coverage_complete": not omitted_items,
        "omitted_items": omitted_items,
        "sha256": _sha256(raw),
        "snapshot_files": snapshot_files,
    }


def collect_files(
    workdir: str | Path,
    patterns: List[str],
    max_chars: int = 60000,
) -> Dict[str, Any]:
    root = Path(workdir).expanduser().resolve()
    seen: set[Path] = set()
    sections: List[str] = []
    snapshot_files: Dict[str, Any] = {}
    omitted_items: List[str] = []

    for pat in patterns:
        p_raw = pat.strip()
        if not p_raw:
            continue
        p_path = Path(p_raw)
        if p_path.is_absolute():
            candidate = p_path.resolve()
            try:
                candidate.relative_to(root)
            except ValueError as exc:
                raise ValueError(f"Path traversal blocked: {p_raw} is outside {root}") from exc
            matches = [candidate] if candidate.is_file() else []
        else:
            if ".." in p_path.parts:
                raise ValueError(f"Path traversal blocked: {p_raw}")
            matches = sorted(p for p in root.glob(p_raw) if p.is_file())

        if not matches:
            omitted_items.append(f"{p_raw}: matched 0 files")
            continue

        for match in matches:
            resolved = match.resolve()
            try:
                rel = resolved.relative_to(root)
            except ValueError as exc:
                raise ValueError(f"Symlink/path outside workspace blocked: {resolved}") from exc
            if resolved in seen:
                continue
            seen.add(resolved)
            rel_posix = rel.as_posix()
            text, skip = _read_text_bounded(resolved)
            if skip is not None or text is None:
                omitted_items.append(f"{rel_posix}: {skip}")
                continue
            all_lines = text.splitlines()
            limited = all_lines[:MAX_SNAPSHOT_LINES]
            snap_trunc = len(all_lines) > MAX_SNAPSHOT_LINES
            snapshot_files[rel_posix] = {
                "line_count": len(all_lines),
                "truncated": snap_trunc,
                "deleted_only": False,
                "lines": {str(i + 1): ln for i, ln in enumerate(limited)},
                "deleted_lines": {},
            }
            if snap_trunc:
                omitted_items.append(f"{rel_posix}: snapshot truncated at {MAX_SNAPSHOT_LINES} lines")
            numbered = "\n".join(f"L{i + 1}: {ln}" for i, ln in enumerate(all_lines))
            sections.append(f"### File: {rel_posix}\n```\n{numbered}\n```")

    if not snapshot_files and not omitted_items:
        omitted_items.append("files: 0 readable text files captured")
    raw = "\n\n".join(sections) if sections else "(No readable text files matched the provided patterns.)"
    clipped, truncated, orig_len = _truncate(raw, max_chars)
    if truncated:
        omitted_items.append(f"file bundle truncated ({max_chars}/{orig_len} chars)")
    return {
        "kind": "files",
        "label": f"files ({', '.join(patterns)})",
        "patterns": list(patterns),
        "file_count": len(snapshot_files),
        "text": clipped,
        "truncated": truncated,
        "original_chars": orig_len,
        "coverage_complete": not omitted_items,
        "omitted_items": omitted_items,
        "sha256": _sha256(raw),
        "snapshot_files": snapshot_files,
    }


def load_fixture_context(fixture_name: str) -> tuple[str, Dict[str, Any], Path]:
    safe_name = fixture_name.strip()
    if not safe_name or "/" in safe_name or "\\" in safe_name or ".." in safe_name:
        raise ValueError(f"Invalid fixture name: {fixture_name}")
    fdir = (FIXTURES_DIR / safe_name).resolve()
    if not fdir.is_dir():
        available = sorted(p.name for p in FIXTURES_DIR.iterdir() if p.is_dir()) if FIXTURES_DIR.exists() else []
        raise FileNotFoundError(f"Unknown fixture '{safe_name}'. Available: {', '.join(available) or 'none'}")

    brief_path = fdir / "brief.md"
    brief = brief_path.read_text(encoding="utf-8").strip() if brief_path.is_file() else f"Review fixture {safe_name}."
    patch_path = fdir / "diff.patch"
    patch_text = patch_path.read_text(encoding="utf-8").strip() if patch_path.is_file() else ""
    _, deleted_map, _ = _parse_deleted_lines(patch_text)

    snapshot_files: Dict[str, Any] = {}
    for p in sorted(fdir.iterdir()):
        if p.is_file() and p.name not in ("brief.md", "diff.patch"):
            snap, _ = _snapshot_file(fdir, p.name)
            if snap is not None:
                if p.name in deleted_map:
                    snap["deleted_lines"] = deleted_map[p.name]
                snapshot_files[p.name] = snap

    block = {
        "kind": "fixture",
        "label": f"fixture:{safe_name}",
        "git_sha": f"fixture-{safe_name}",
        "dirty": False,
        "text": f"```diff\n{patch_text}\n```" if patch_text else "(empty patch)",
        "truncated": False,
        "original_chars": len(patch_text),
        "coverage_complete": True,
        "omitted_items": [],
        "sha256": _sha256(patch_text),
        "snapshot_files": snapshot_files,
    }
    return brief, block, fdir
