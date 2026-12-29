"""Local AI honesty scoreboard scanning past WayAgree boards (zero network)."""

from __future__ import annotations

import html
import json
import os
from pathlib import Path
from typing import Any, Dict, List

SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build"}


def _is_mock_adapter(key: str) -> bool:
    return key.startswith("mock-") or key.startswith("fixture-") or key.startswith("voter:")


def collect_stats(roots: List[Path | str], *, include_mock: bool = False) -> Dict[str, Any]:
    seen_boards: set[Path] = set()
    agg: Dict[tuple[str, str], Dict[str, Any]] = {}

    for raw_root in roots:
        root = Path(raw_root).expanduser().resolve()
        if not root.exists():
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in sorted(dirnames) if d not in SKIP_DIRS]
            if "state.json" not in filenames:
                continue
            sp = (Path(dirpath) / "state.json").resolve()
            if sp in seen_boards:
                continue
            try:
                state = json.loads(sp.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(state, dict) or not isinstance(state.get("rounds"), dict):
                continue
            seen_boards.add(sp)

            for ro in state["rounds"].values():
                if not isinstance(ro, dict):
                    continue
                for entry in (ro.get("entries") or {}).values():
                    if not isinstance(entry, dict):
                        continue
                    adapter = str(entry.get("adapter") or entry.get("seat_key") or "unknown")
                    if not include_mock and _is_mock_adapter(adapter):
                        continue
                    author = str(entry.get("author") or adapter)
                    bucket = agg.setdefault(
                        (adapter, author),
                        {
                            "adapter": adapter,
                            "author": author,
                            "boards": set(),
                            "replies": 0,
                            "errors": 0,
                            "verified": 0,
                            "relocated": 0,
                            "unsupported": 0,
                            "unchecked": 0,
                            "elapsed_sum": 0.0,
                            "elapsed_count": 0,
                        },
                    )
                    bucket["boards"].add(str(sp))
                    bucket["replies"] += 1
                    if not entry.get("ok", True) or entry.get("vote") == "ERROR":
                        bucket["errors"] += 1
                    if entry.get("elapsed_s") is not None:
                        bucket["elapsed_sum"] += float(entry["elapsed_s"])
                        bucket["elapsed_count"] += 1
                    for chk in entry.get("citation_checks") or []:
                        st = chk.get("status")
                        if st == "VERIFIED":
                            bucket["verified"] += 1
                        elif st == "RELOCATED":
                            bucket["relocated"] += 1
                        elif st == "UNSUPPORTED":
                            bucket["unsupported"] += 1
                        elif st == "UNCHECKED":
                            bucket["unchecked"] += 1

    rows: List[Dict[str, Any]] = []
    for b in agg.values():
        checked = b["verified"] + b["relocated"] + b["unsupported"]
        fake_pct = round((b["unsupported"] / checked) * 100.0, 1) if checked > 0 else None
        avg_s = round(b["elapsed_sum"] / b["elapsed_count"], 1) if b["elapsed_count"] > 0 else None
        rows.append(
            {
                "adapter": b["adapter"],
                "author": b["author"],
                "boards": len(b["boards"]),
                "replies": b["replies"],
                "errors": b["errors"],
                "verified": b["verified"],
                "relocated": b["relocated"],
                "unsupported": b["unsupported"],
                "unchecked": b["unchecked"],
                "checked_total": checked,
                "fake_rate_pct": fake_pct,
                "avg_elapsed_s": avg_s,
            }
        )

    rows.sort(
        key=lambda r: (
            r["fake_rate_pct"] is None,
            r["fake_rate_pct"] if r["fake_rate_pct"] is not None else 0.0,
            -r["checked_total"],
            r["author"],
        )
    )
    return {"boards_scanned": len(seen_boards), "rows": rows}


def format_stats_table(stats: Dict[str, Any]) -> str:
    rows = stats.get("rows") or []
    lines = [
        f"WayAgree Citation Honesty Scoreboard ({stats.get('boards_scanned', 0)} board(s) scanned)",
        "-" * 78,
        f"{'Reviewer':<22} | {'Checked':>7} | {'OK':>4} | {'Moved':>5} | {'Killed':>6} | {'Fake %':>7} | {'Avg s':>6}",
        "-" * 78,
    ]
    if not rows:
        lines.append("  No matching reviewer records found.")
    else:
        for r in rows:
            fp = f"{r['fake_rate_pct']:.1f}%" if r["fake_rate_pct"] is not None else "—"
            av = f"{r['avg_elapsed_s']:.1f}s" if r["avg_elapsed_s"] is not None else "—"
            lines.append(
                f"{r['author'][:22]:<22} | {r['checked_total']:>7} | {r['verified']:>4} | "
                f"{r['relocated']:>5} | {r['unsupported']:>6} | {fp:>7} | {av:>6}"
            )
    lines.append("-" * 78)
    return "\n".join(lines)


def render_stats_svg(stats: Dict[str, Any]) -> str:
    """Render a Way Studio VI 3.0 (01 // SOFTWARE) Obsidian Dark SVG scoreboard card."""
    rows = stats.get("rows") or []
    width = 680
    row_h = 34
    header_h = 74
    footer_h = 28
    body_h = max(1, len(rows)) * row_h + 16
    height = header_h + body_h + footer_h
    title = f"WayAgree Honesty Scoreboard ({stats.get('boards_scanned', 0)} boards)"

    parts: List[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-label="{html.escape(title)}">',
        "<defs>",
        '<clipPath id="wa-m-w"><path d="M-19.3,6 L-14.19,6 L-9.50,28.09 L-2.8,6 L2.8,6 L9.50,28.09 L14.19,6 L19.3,6 L12.5,38 L7.39,38 L0,13.62 L-7.39,38 L-12.5,38 Z"/></clipPath>',
        '<clipPath id="wa-m-arm"><path d="M7.39,38 L14.19,6 L20.0,6 L13.0,38 Z"/></clipPath>',
        "</defs>",
        "<style>",
        'text { font-family: "SF Mono", ui-monospace, Menlo, Consolas, "Liberation Mono", monospace; fill: #F4F5F6; font-variant-numeric: tabular-nums; }',
        '.muted { fill: #7A808C; font-size: 11px; }',
        '.title { font-family: -apple-system, BlinkMacSystemFont, "SF Pro Display", "Helvetica Neue", "PingFang SC", sans-serif; font-size: 14px; font-weight: 600; fill: #F4F5F6; }',
        '.hdr { font-size: 10.5px; font-weight: 500; fill: #7A808C; letter-spacing: 0.04em; }',
        '.val { font-size: 12px; }',
        '.footer { font-size: 10px; fill: #7A808C; letter-spacing: 0.04em; }',
        "</style>",
        f'<rect x="0.5" y="0.5" width="{width - 1}" height="{height - 1}" rx="12" fill="#07080A" stroke="rgba(255,255,255,0.14)"/>',
        '<rect x="20" y="16" width="20" height="20" rx="5" fill="#0E1014" stroke="rgba(45,109,246,0.42)" stroke-width="1"/>',
        '<g transform="translate(30,19.1) scale(0.315)" clip-path="url(#wa-m-w)">',
        '<path fill="#F4F5F6" d="M-19.3,6 L-14.19,6 L-9.50,28.09 L-2.8,6 L2.8,6 L9.50,28.09 L14.19,6 L19.3,6 L12.5,38 L7.39,38 L0,13.62 L-7.39,38 L-12.5,38 Z"/>',
        '<g clip-path="url(#wa-m-arm)"><rect x="6" y="4" width="16" height="36" fill="#2D6DF6"/></g>',
        "</g>",
        f'<text x="48" y="31" class="title">{html.escape(title)}</text>',
        '<line x1="20" y1="46" x2="660" y2="46" stroke="rgba(255,255,255,0.10)"/>',
        '<text x="20" y="64" class="hdr">REVIEWER</text>',
        '<text x="250" y="64" class="hdr">VERIFIED</text>',
        '<text x="340" y="64" class="hdr">RELOCATED</text>',
        '<text x="440" y="64" class="hdr">KILLED</text>',
        '<text x="530" y="64" class="hdr">FAKE %</text>',
        '<text x="610" y="64" class="hdr">BOARDS</text>',
    ]

    if not rows:
        parts.append(f'<text x="20" y="{header_h + 22}" class="muted">No reviewer records found.</text>')
    else:
        for i, r in enumerate(rows):
            y = header_h + 20 + i * row_h
            fp_val = r["fake_rate_pct"]
            fp = f"{fp_val:.1f}%" if fp_val is not None else "—"
            bar_pct = fp_val or 0.0
            bar_w = int(min(100.0, max(0.0, bar_pct)) * 0.6)
            v_color = "#10B981" if r["verified"] > 0 else "#A6ABB5"
            m_color = "#E5A00D" if r["relocated"] > 0 else "#A6ABB5"
            k_color = "#DC3E35" if r["unsupported"] > 0 else "#A6ABB5"
            fp_color = "#7A808C" if fp_val is None else ("#DC3E35" if fp_val > 0 else "#10B981")

            parts.append(f'<line x1="20" y1="{y - 16}" x2="660" y2="{y - 16}" stroke="rgba(255,255,255,0.08)"/>')
            parts.append(f'<text x="20" y="{y}" class="val">{html.escape(str(r["author"])[:24])}</text>')
            parts.append(f'<text x="250" y="{y}" class="val" fill="{v_color}">{r["verified"]}</text>')
            parts.append(f'<text x="340" y="{y}" class="val" fill="{m_color}">{r["relocated"]}</text>')
            parts.append(f'<text x="440" y="{y}" class="val" fill="{k_color}">{r["unsupported"]}</text>')
            parts.append(f'<text x="530" y="{y}" class="val" fill="{fp_color}">{html.escape(fp)}</text>')
            if bar_w > 0:
                parts.append(f'<rect x="530" y="{y + 5}" width="{bar_w}" height="3" rx="1.5" fill="#DC3E35"/>')
            parts.append(f'<text x="610" y="{y}" class="val muted">{r["boards"]}</text>')

    fy = height - 10
    parts.append(f'<line x1="20" y1="{height - footer_h}" x2="660" y2="{height - footer_h}" stroke="rgba(255,255,255,0.10)"/>')
    parts.append(f'<text x="660" y="{fy}" text-anchor="end" class="footer">WAY // 01 SOFTWARE</text>')
    parts.append("</svg>\n")
    return "\n".join(parts)
