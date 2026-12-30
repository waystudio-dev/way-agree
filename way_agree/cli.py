"""Command-line interface for WayAgree."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import adapters, board, checker, context, runner, server, stats


def _read_text_arg(text_val: Optional[str], file_val: Optional[str], required: bool = True) -> str:
    if file_val:
        return Path(file_val).expanduser().read_text(encoding="utf-8").strip()
    if text_val:
        return text_val.strip()
    if required:
        raise ValueError("Provide either inline text or a file path.")
    return ""


def _print_tally(state: Dict[str, Any], board_dir: Path | str) -> None:
    c = board.evaluate_consensus(state)
    m = state.get("metrics", {})
    print(f"\n=== WayAgree Tally | Round {c['round']} | status={state.get('status', 'OPEN')} ===")
    print(f"  Board    : {board.board_path(board_dir)}")
    if board.resolution_path(board_dir).exists():
        print(f"  Resolved : {board.resolution_path(board_dir)}")
    print(f"  SIGN_OFF : {len(c['signed'])}/{c['total']} ({', '.join(c['signed']) or '-'})")
    if c["vetoed"] or c["carried_vetoes"]:
        items = list(c["vetoed"]) + list(c["carried_vetoes"])
        print("  VERIFIED : " + "; ".join(f"{v['author']}: {v['detail']}" for v in items))
    if c["rejected_citations"]:
        print("  KILLED   : " + "; ".join(f"{r['author']} ({r['key']}): {r['reason']}" for r in c["rejected_citations"]))
    reloc_items = [
        v for v in (list(c["vetoed"]) + list(c["carried_vetoes"])) if v.get("status") == "RELOCATED"
    ]
    if reloc_items:
        print("  RELOCATED: " + "; ".join(f"{v['author']} ({v['key']}): {v.get('reason', '')}" for v in reloc_items))
    if c["unchecked_objections"]:
        print("  UNCHECKED: " + "; ".join(f"{u['author']}: {u['detail']}" for u in c["unchecked_objections"]))
    if c["errored"]:
        print(f"  ERROR    : {len(c['errored'])} ({', '.join(c['errored'])})")
    if c["pending"]:
        print(f"  PENDING  : {len(c['pending'])} ({', '.join(c['pending'])})")
    print(f"  Lockable : {'YES' if c['can_lock'] else 'NO — ' + c['block_reason']}")

    card = state.get("decision_card")
    if card:
        print(f"\n  [Decision Card | {card.get('verdict', '')}]")
        print(f"    Verdict  : {card.get('headline', '')}")
        print(f"    Next Step: {card.get('next_step', '')}")
        print(f"    Trade-off: {card.get('tradeoff', '')}")
        if card.get("agent_brief"):
            print("    Handoff  : see RESOLUTION.md (or copy Handoff brief in web board)")

    print(
        f"\n  Receipt  : Extra API spend $0 (subscriptions) | "
        f"~{int(m.get('saved_tokens_est') or 0):,} resent tokens avoided ({float(m.get('saved_pct') or 0.0):+.1f}%) | "
        f"ref API equiv {m.get('headline_usd', '$0.00')}"
    )
    if m.get("total_calls"):
        print(
            f"  Details  : actual={int(m.get('actual_chars') or 0):,} chars, "
            f"baseline={int(m.get('baseline_chars') or 0):,} chars, "
            f"usage={int(m.get('usage_reported_calls') or 0)}/{int(m.get('total_calls') or 0)} calls"
        )


def _cli_progress(event: Dict[str, Any]) -> None:
    kind = event.get("event")
    if kind == "thinking":
        print(f"  [THINKING] {event['author']} (round {event['round']})", flush=True)
    elif kind in ("done", "error"):
        tag = "RESUMED" if event.get("resumed") else "COLD"
        status = event.get("vote", "OPEN") if kind == "done" else "ERROR"
        rej = f" [killed {event['rejected']} fake ref]" if event.get("rejected") else ""
        print(f"  [{status:<8}] {event['author']} ({event['elapsed_s']:.1f}s, {tag}){rej}", flush=True)


def _exit_code_for_verdict(verdict: str) -> int:
    if verdict == "PASS":
        return 0
    if verdict == "DO_NOT_SHIP":
        return 2
    if verdict == "NEEDS_DECISION":
        return 3
    return 1


def _exit_code_for_run(results: List[Dict[str, Any]], consensus: Dict[str, Any]) -> int:
    if not results:
        return 1
    ok_count = sum(1 for r in results if r.get("ok"))
    if ok_count == 0:
        return 1
    if ok_count < len(results):
        return 3
    if consensus.get("vetoed") or consensus.get("carried_vetoes"):
        return 2
    if not consensus.get("can_lock"):
        return 3
    return 0


def _collect_context_args(args: argparse.Namespace, workdir: str) -> List[Dict[str, Any]]:
    blocks: List[Dict[str, Any]] = []
    if getattr(args, "diff", None) is not None:
        base = None if args.diff == "__WORKTREE__" else args.diff
        blocks.append(context.collect_git_diff(workdir, base=base, allow_empty=bool(getattr(args, "allow_empty_diff", False))))
    if getattr(args, "files", None):
        patterns = [p.strip() for p in args.files.split(",") if p.strip()]
        if patterns:
            blocks.append(context.collect_files(workdir, patterns))
    return blocks


def cmd_doctor(args: argparse.Namespace) -> int:
    items = adapters.probe_adapters(timeout_s=args.timeout) if args.probe else adapters.detect_adapters()
    print("WayAgree CLI Doctor" + (" (live probe)" if args.probe else ""))
    print("-" * 82)
    ready_count = 0
    for a in items:
        if args.probe:
            st = str(a.get("probe_status"))
            if st == "AUTH_OK":
                ready_count += 1
        else:
            st = "INSTALLED" if a["installed"] else "missing"
            if a["installed"] and a["read_only_level"] == "enforced":
                ready_count += 1
        resume = "resume" if a["supports_resume"] else "stateless"
        ro = a["read_only_level"]
        loc = a["path"] or "-"
        extra = f" ({a['probe_elapsed_s']}s)" if args.probe and a.get("probe_elapsed_s") is not None else ""
        print(f"{a['key']:<8} | {st:<19} | {resume:<9} | ro:{ro:<8} | {a['display_name']:<21} | {loc}{extra}")
    print("-" * 82)
    print(f"Real CLIs ready: {'YES' if ready_count > 0 else 'NO'}")
    return 0 if ready_count > 0 else 1


def cmd_init(args: argparse.Namespace) -> int:
    workdir = str(Path(args.workdir).expanduser().resolve()) if args.workdir else os.getcwd()
    brief = _read_text_arg(args.brief, args.brief_file, required=True)
    ctx_blocks = _collect_context_args(args, workdir)
    seats = None
    if args.seats and args.seats != "auto":
        seats = runner.resolve_models([args.seats], include_prompt_only=args.include_prompt_only)
    bp = board.init_board(
        args.board_dir,
        title=args.title,
        brief=brief,
        workdir=workdir,
        seats=seats,
        context_blocks=ctx_blocks,
        code_access=bool(ctx_blocks or args.code_access),
        allow_uncited=args.allow_uncited,
        force=args.force,
    )
    print(f"INITIALIZED_BOARD: {bp}")
    return 0


def cmd_ask(args: argparse.Namespace) -> int:
    if args.demo:
        if args.chair and not adapters.get_spec(args.chair).is_mock:
            raise ValueError("--demo is strictly offline and cannot use a real external --chair adapter.")
        preset = getattr(args, "demo_preset", "pricing") or "pricing"
        workdir = str(Path(args.workdir).expanduser().resolve()) if args.workdir else os.getcwd()
        ctx_blocks: List[Dict[str, Any]] = []
        if preset == "tech":
            question = args.question or "Should a 50k-user SaaS start with SQLite or Postgres?"
            models = ["demo-a", "demo-b", "demo-c"]
            default_title = "Demo Debate: SQLite vs Postgres"
        else:
            question = args.question or "新产品早期定价：一次性买断还是按月订阅？"
            models = ["price-a", "price-b", "price-c"]
            default_title = "示例决策：新产品早期定价"
        if args.board_dir:
            bdir = Path(args.board_dir).expanduser().resolve()
        else:
            bdir = Path(tempfile.mkdtemp(prefix="way_agree_ask_demo_"))
        force = True if not args.board_dir else args.force
        title = args.title or default_title
    else:
        question = _read_text_arg(args.question, args.question_file, required=True)
        if not question:
            raise ValueError("Question cannot be empty.")
        workdir = str(Path(args.workdir).expanduser().resolve()) if args.workdir else os.getcwd()
        ctx_blocks = _collect_context_args(args, workdir)
        models = runner.resolve_models([args.models], include_prompt_only=args.include_prompt_only)
        runner.validate_council_diversity(models, allow_single_lab=args.allow_single_lab)
        if args.board_dir:
            bdir = Path(args.board_dir).expanduser().resolve()
        else:
            stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
            bdir = Path(workdir) / ".wayagree" / f"ask_{stamp}"
        force = args.force
        lines_q = question.splitlines()
        title = args.title or (lines_q[0][:64].strip() if lines_q else "Multi-AI Debate") or "Multi-AI Debate"

    has_diff = (not args.demo) and (getattr(args, "diff", None) is not None)
    strict_code_review = (not args.demo) and bool(getattr(args, "code_review", False) or has_diff)
    board.init_board(
        bdir,
        title=title,
        brief=question,
        workdir=workdir,
        seats=models,
        context_blocks=ctx_blocks,
        code_access=strict_code_review,
        allow_uncited=not strict_code_review,
        anonymous_peer_review=True,
        force=force,
    )
    if not args.json:
        print(f"Debate board: {board.board_path(bdir)}", flush=True)

    srv = None
    if args.open:
        srv, url = server.start_server_background(bdir, port=args.port, open_browser=True)
        if not args.json:
            print(f"Live viewer : {url}", flush=True)

    finished = False
    rc = 1
    try:
        out = runner.converge_meeting(
            bdir,
            max_rounds=args.max_rounds,
            models=models,
            include_prompt_only=args.include_prompt_only,
            chair=args.chair,
            strict=args.strict,
            workdir=workdir,
            codex_effort=args.codex_effort,
            timeout=args.timeout,
            on_update=None if args.json else _cli_progress,
        )
        card = out.get("decision_card") or {}
        if args.json:
            print(
                json.dumps(
                    {
                        "outcome": out.get("outcome"),
                        "round": out.get("round"),
                        "board_path": str(board.board_path(bdir)),
                        "resolution_path": out.get("resolution_path", ""),
                        "decision_card": card,
                        "metrics": out.get("metrics") or {},
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            _print_tally(board.load_state(bdir), bdir)
            if card.get("agent_brief"):
                print("\n--- AGENT_BRIEF (Handoff brief for your primary AI) ---")
                print(card["agent_brief"])
                print("-------------------------------------------------------")

        if out.get("outcome") == "LOCKED":
            rc = 0
        elif out.get("outcome") in ("INCOMPLETE", "OPEN_STRICT_BLOCKED"):
            rc = 1
        else:
            rc = _exit_code_for_verdict(card.get("verdict", ""))
        finished = True

        if srv is not None:
            if not args.json:
                print("\nViewer still running. Press Ctrl+C to exit.")
            while True:
                time.sleep(0.5)
    except KeyboardInterrupt:
        adapters.terminate_active_subprocesses()
        if finished:
            return rc
        if not args.json:
            print("\nInterrupted.")
        return 130
    finally:
        if srv is not None:
            adapters.terminate_active_subprocesses()
            srv.shutdown()
            srv.server_close()
    return rc


def cmd_review(args: argparse.Namespace) -> int:
    if args.fixture:
        brief, blk, fdir = context.load_fixture_context(args.fixture)
        workdir = str(fdir)
        ctx_blocks = [blk]
        models = ["fixture-a", "fixture-b", "fixture-c"]
        title = args.title or f"Fixture: {args.fixture}"
        if args.board_dir:
            bdir = Path(args.board_dir).expanduser().resolve()
        else:
            bdir = Path(tempfile.mkdtemp(prefix=f"way_agree_{args.fixture}_"))
        force = True if not args.board_dir else args.force
    else:
        workdir = str(Path(args.workdir).expanduser().resolve()) if args.workdir else os.getcwd()
        if args.board_dir:
            bdir = Path(args.board_dir).expanduser().resolve()
        else:
            stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
            bdir = Path(workdir) / ".wayagree" / f"review_{stamp}"
        ctx_blocks = _collect_context_args(args, workdir)
        if not ctx_blocks:
            ctx_blocks.append(context.collect_git_diff(workdir, base=None, allow_empty=args.allow_empty_diff))
        brief = args.brief or (
            "Review the attached code changes for real bugs, security risks, concurrency issues, "
            "and broken assumptions. Cite exact `file:line` (`quoted code`) for every VETO."
        )
        models = runner.resolve_models([args.models], include_prompt_only=args.include_prompt_only)
        runner.validate_council_diversity(models, allow_single_lab=args.allow_single_lab)
        title = args.title or f"Code Review ({Path(workdir).name})"
        force = args.force

    board.init_board(
        bdir,
        title=title,
        brief=brief,
        workdir=workdir,
        seats=models,
        context_blocks=ctx_blocks,
        code_access=True,
        allow_uncited=args.allow_uncited,
        force=force,
    )
    print(f"Review board: {board.board_path(bdir)}", flush=True)

    srv = None
    if args.open:
        srv, url = server.start_server_background(bdir, port=args.port, open_browser=True)
        print(f"Live viewer : {url}", flush=True)

    finished = False
    rc = 1
    try:
        if args.converge:
            out = runner.converge_meeting(
                bdir,
                max_rounds=args.max_rounds,
                models=models,
                include_prompt_only=args.include_prompt_only,
                chair=args.chair,
                strict=args.strict,
                workdir=workdir,
                codex_effort=args.codex_effort,
                timeout=args.timeout,
                on_update=_cli_progress,
            )
            _print_tally(board.load_state(bdir), bdir)
            card = out.get("decision_card") or {}
            if out.get("outcome") == "LOCKED":
                rc = 0
            elif out.get("outcome") in ("INCOMPLETE", "OPEN_STRICT_BLOCKED"):
                rc = 1
            else:
                rc = _exit_code_for_verdict(card.get("verdict", ""))
        else:
            res = runner.run_round(
                bdir,
                mode="review",
                models=models,
                include_prompt_only=args.include_prompt_only,
                workdir=workdir,
                codex_effort=args.codex_effort,
                timeout=args.timeout,
                on_update=_cli_progress,
            )
            if args.strict:
                try:
                    board.lock_board(bdir)
                    rc = 0
                except ValueError as exc:
                    print(f"STRICT_LOCK_REFUSED: {exc}", file=sys.stderr)
                    rc = 1
            else:
                card = runner.build_decision_card(bdir, round_num=res["round"], chair=args.chair, timeout=args.timeout)
                board.finalize_board(bdir, card)
                rc = _exit_code_for_verdict(card["verdict"])
            _print_tally(board.load_state(bdir), bdir)
        finished = True

        if srv is not None:
            print("\nViewer still running. Press Ctrl+C to exit.")
            while True:
                time.sleep(0.5)
    except KeyboardInterrupt:
        adapters.terminate_active_subprocesses()
        if finished:
            return rc
        print("\nInterrupted.")
        return 130
    finally:
        if srv is not None:
            adapters.terminate_active_subprocesses()
            srv.shutdown()
            srv.server_close()
    return rc


def cmd_note(args: argparse.Namespace) -> int:
    text = _read_text_arg(args.text, args.text_file, required=True)
    out = board.post_note(args.board_dir, author=args.author, text=text, round_num=args.round, voter=args.voter)
    if out["kind"] == "vote":
        print(f"VOTED: author={out['author']} round={args.round or 'latest'} vote={out['vote']}")
    else:
        print(f"NOTE_ADDED: author={out['author']} round={out['round']} (non-voting)")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    delta = _read_text_arg(args.delta, args.delta_file, required=False)
    models = [m.strip() for m in args.models.split(",") if m.strip()]
    print(f"Starting round (mode={args.mode}, models={','.join(models)})...", flush=True)
    res = runner.run_round(
        args.board_dir,
        round_num=args.round,
        mode=args.mode,
        models=models,
        include_prompt_only=args.include_prompt_only,
        workdir=args.workdir,
        delta=delta,
        codex_effort=args.codex_effort,
        timeout=args.timeout,
        on_update=_cli_progress,
    )
    _print_tally(board.load_state(args.board_dir), args.board_dir)
    return _exit_code_for_run(res["results"], res["consensus"])


def cmd_retry(args: argparse.Namespace) -> int:
    res = runner.retry_seat(args.board_dir, args.seat, round_num=args.round, timeout=args.timeout, on_update=_cli_progress)
    _print_tally(board.load_state(args.board_dir), args.board_dir)
    return 0 if (res["entry"] and res["entry"].get("ok")) else 1


def cmd_converge(args: argparse.Namespace) -> int:
    models = [m.strip() for m in args.models.split(",") if m.strip()] if args.models else None
    out = runner.converge_meeting(
        args.board_dir,
        max_rounds=args.max_rounds,
        models=models,
        include_prompt_only=args.include_prompt_only,
        chair=args.chair,
        strict=args.strict,
        workdir=args.workdir,
        codex_effort=args.codex_effort,
        timeout=args.timeout,
        on_update=_cli_progress,
    )
    _print_tally(board.load_state(args.board_dir), args.board_dir)
    if out["outcome"] == "LOCKED":
        return 0
    if out["outcome"] in ("INCOMPLETE", "OPEN_STRICT_BLOCKED"):
        return 1
    return _exit_code_for_verdict(out["decision_card"].get("verdict", ""))


def cmd_status(args: argparse.Namespace) -> int:
    state = board.load_state(args.board_dir)
    if args.json:
        print(
            json.dumps(
                {
                    "status": state.get("status"),
                    "git_sha": state.get("git_sha"),
                    "consensus": board.evaluate_consensus(state),
                    "metrics": state.get("metrics"),
                    "decision_card": state.get("decision_card"),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    if not state.get("rounds"):
        print(f"BOARD EMPTY: {board.board_path(args.board_dir)}")
        return 0
    _print_tally(state, args.board_dir)
    return 0


def cmd_lock(args: argparse.Namespace) -> int:
    res_text = _read_text_arg(args.resolution, args.resolution_file, required=False)
    try:
        board.lock_board(args.board_dir, resolution_text=res_text)
    except ValueError as exc:
        print(f"LOCK_REFUSED: {exc}", file=sys.stderr)
        return 1
    _print_tally(board.load_state(args.board_dir), args.board_dir)
    print("STATUS: LOCKED")
    return 0


def cmd_finalize(args: argparse.Namespace) -> int:
    card = runner.build_decision_card(args.board_dir, chair=args.chair, timeout=args.timeout)
    board.finalize_board(args.board_dir, card)
    st = board.load_state(args.board_dir)
    _print_tally(st, args.board_dir)
    return _exit_code_for_verdict(card["verdict"])


def cmd_reopen(args: argparse.Namespace) -> int:
    board.reopen_board(args.board_dir, reason=args.reason or "")
    print(f"REOPENED: {board.board_path(args.board_dir)}")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    server.serve_board(args.board_dir, port=args.port, open_browser=args.open, read_only=args.read_only)
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    if args.fixture:
        _brief, blk, fdir = context.load_fixture_context(args.fixture)
        sample_path = fdir / "sample_review.md"
        if not sample_path.is_file():
            raise FileNotFoundError(f"Fixture '{args.fixture}' has no sample_review.md.")
        text = sample_path.read_text(encoding="utf-8")
        report = checker.check_review_text(
            text,
            fdir,
            snapshot_files=blk["snapshot_files"],
            strict_snippets=args.strict_snippets,
        )
    else:
        if args.file and args.file != "-":
            text = Path(args.file).expanduser().read_text(encoding="utf-8")
        else:
            if sys.stdin.isatty():
                raise ValueError("Pass a review file path, pipe stdin, or use --fixture fake-citation.")
            text = sys.stdin.read()
        workdir = str(Path(args.workdir).expanduser().resolve()) if args.workdir else os.getcwd()
        report = checker.check_review_text(
            text,
            workdir,
            include_git_diff=args.diff,
            strict_snippets=args.strict_snippets,
        )

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(checker.format_check_report(report))
    if report["unsupported"] > 0:
        return 2
    if report["unchecked"] > 0:
        return 3
    return 0


def cmd_stats(args: argparse.Namespace) -> int:
    roots = args.root if args.root else [os.getcwd()]
    data = stats.collect_stats(roots, include_mock=args.include_mock)
    if args.svg:
        svg_path = Path(args.svg).expanduser().resolve()
        svg_path.parent.mkdir(parents=True, exist_ok=True)
        svg_path.write_text(stats.render_stats_svg(data), encoding="utf-8")
        print(f"SVG_WRITTEN: {svg_path}", file=sys.stderr)
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(stats.format_stats_table(data))
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    brief, blk, fdir = context.load_fixture_context("fake-citation")
    bdir = Path(args.board_dir).expanduser().resolve() if args.board_dir else Path(tempfile.mkdtemp(prefix="way_agree_demo_"))
    board.init_board(
        bdir,
        title="Demo: Auth & Rate-Limit Review",
        brief=brief,
        workdir=str(fdir),
        seats=["mock-a", "mock-b", "mock-c"],
        context_blocks=[blk],
        code_access=True,
        force=args.force,
    )
    print(f"Demo board: {board.board_path(bdir)}")
    print("\n--- Round 1 (review, mock panel) ---", flush=True)
    runner.run_round(bdir, mode="review", models=["mock-a", "mock-b", "mock-c"], on_update=_cli_progress)
    _print_tally(board.load_state(bdir), bdir)

    print("\n--- Round 2 (vote, resumed) ---", flush=True)
    runner.run_round(
        bdir,
        mode="vote",
        models=["mock-a", "mock-b", "mock-c"],
        delta="Follow-up confirmation: verify auth.py:18 fail-open fix plan and finalize.",
        on_update=_cli_progress,
    )
    board.lock_board(bdir, resolution_text="Change auth.py:18 fail-open to fail-closed before merging.")
    _print_tally(board.load_state(bdir), bdir)

    if not args.no_serve:
        server.serve_board(bdir, port=args.port, open_browser=args.open)
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="way-agree",
        description="Local blind multi-AI review and decision workbench across official CLIs, with anonymous cross-examination and optional citation verification.",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_doc = sub.add_parser("doctor", help="Detect locally installed AI CLIs")
    p_doc.add_argument("--probe", action="store_true")
    p_doc.add_argument("--timeout", type=int, default=25)
    p_doc.set_defaults(func=cmd_doctor)

    p_init = sub.add_parser("init", help="Initialize a new review board")
    p_init.add_argument("--board-dir", required=True)
    p_init.add_argument("--title", required=True)
    p_init.add_argument("--brief")
    p_init.add_argument("--brief-file")
    p_init.add_argument("--workdir")
    p_init.add_argument("--seats", default="auto")
    p_init.add_argument("--diff", nargs="?", const="__WORKTREE__")
    p_init.add_argument("--files")
    p_init.add_argument("--allow-empty-diff", action="store_true")
    p_init.add_argument("--code-access", action="store_true")
    p_init.add_argument("--allow-uncited", action="store_true")
    p_init.add_argument("--include-prompt-only", action="store_true")
    p_init.add_argument("--force", action="store_true")
    p_init.set_defaults(func=cmd_init)

    p_ask = sub.add_parser("ask", help="One-command blind multi-AI debate for any question, plan, or code")
    p_ask.add_argument("question", nargs="?", help="Question or decision prompt to debate")
    p_ask.add_argument("--question-file", help="Read question from a file")
    p_ask.add_argument("--title", help="Optional board title")
    p_ask.add_argument("--diff", nargs="?", const="__WORKTREE__")
    p_ask.add_argument("--files", help="Comma-separated file patterns to attach")
    p_ask.add_argument(
        "--code-review",
        action="store_true",
        help="Enable strict code-review mode with file:line citation verification",
    )
    p_ask.add_argument("--allow-empty-diff", action="store_true")
    p_ask.add_argument("--models", default="auto", help="Comma-separated seats (default: auto, max 1 per lab up to 3)")
    p_ask.add_argument("--include-prompt-only", action="store_true")
    p_ask.add_argument("--allow-single-lab", action="store_true", help="Allow running with only 1 AI provider")
    p_ask.add_argument("--max-rounds", type=int, default=2)
    p_ask.add_argument("--chair")
    p_ask.add_argument("--strict", action="store_true")
    p_ask.add_argument("--codex-effort", choices=["low", "medium", "high", "xhigh"])
    p_ask.add_argument("--timeout", type=int, default=210)
    p_ask.add_argument("--board-dir")
    p_ask.add_argument("--workdir")
    p_ask.add_argument("--port", type=int, default=8765)
    p_ask.add_argument("--open", action="store_true")
    p_ask.add_argument("--demo", action="store_true", help="Run a zero-network 2-round offline decision demo")
    p_ask.add_argument(
        "--demo-preset",
        choices=["pricing", "tech"],
        default="pricing",
        help="Offline demo topic: pricing (default, non-code decision) or tech (SQLite vs Postgres)",
    )
    p_ask.add_argument("--json", action="store_true")
    p_ask.add_argument("--force", action="store_true")
    p_ask.set_defaults(func=cmd_ask)

    p_rev = sub.add_parser("review", help="One-command code diff or offline fixture review")
    p_rev.add_argument("--fixture", help="Run built-in offline fixture (e.g. fake-citation)")
    p_rev.add_argument("--diff", nargs="?", const="__WORKTREE__")
    p_rev.add_argument("--files")
    p_rev.add_argument("--allow-empty-diff", action="store_true")
    p_rev.add_argument("--title")
    p_rev.add_argument("--brief")
    p_rev.add_argument("--board-dir")
    p_rev.add_argument("--workdir")
    p_rev.add_argument("--models", default="auto")
    p_rev.add_argument("--include-prompt-only", action="store_true")
    p_rev.add_argument("--allow-single-lab", action="store_true", help="Allow running with only 1 AI provider")
    p_rev.add_argument("--allow-uncited", action="store_true")
    p_rev.add_argument("--converge", action="store_true")
    p_rev.add_argument("--max-rounds", type=int, default=2)
    p_rev.add_argument("--chair")
    p_rev.add_argument("--strict", action="store_true")
    p_rev.add_argument("--codex-effort", choices=["low", "medium", "high", "xhigh"])
    p_rev.add_argument("--timeout", type=int, default=210)
    p_rev.add_argument("--port", type=int, default=8765)
    p_rev.add_argument("--open", action="store_true")
    p_rev.add_argument("--force", action="store_true")
    p_rev.set_defaults(func=cmd_review)

    p_note = sub.add_parser("note", aliases=["post"], help="Add a non-voting note (or --voter to cast a vote)")
    p_note.add_argument("--board-dir", required=True)
    p_note.add_argument("--round", type=int)
    p_note.add_argument("--author", default="Moderator")
    p_note.add_argument("--text")
    p_note.add_argument("--text-file")
    p_note.add_argument("--voter", action="store_true")
    p_note.set_defaults(func=cmd_note)

    p_run = sub.add_parser("run", help="Run a concurrent read-only AI round")
    p_run.add_argument("--board-dir", required=True)
    p_run.add_argument("--round", type=int)
    p_run.add_argument("--mode", choices=["review", "vote"], default="review")
    p_run.add_argument("--models", default="auto")
    p_run.add_argument("--include-prompt-only", action="store_true")
    p_run.add_argument("--workdir")
    p_run.add_argument("--delta")
    p_run.add_argument("--delta-file")
    p_run.add_argument("--codex-effort", choices=["low", "medium", "high", "xhigh"])
    p_run.add_argument("--timeout", type=int, default=210)
    p_run.set_defaults(func=cmd_run)

    p_retry = sub.add_parser("retry", help="Retry a single seat on its original round settings")
    p_retry.add_argument("--board-dir", required=True)
    p_retry.add_argument("--seat", required=True)
    p_retry.add_argument("--round", type=int)
    p_retry.add_argument("--timeout", type=int, default=210)
    p_retry.set_defaults(func=cmd_retry)

    p_conv = sub.add_parser("converge", help="Run evidence-based rounds and build Decision Card")
    p_conv.add_argument("--board-dir", required=True)
    p_conv.add_argument("--max-rounds", type=int, default=2)
    p_conv.add_argument("--models")
    p_conv.add_argument("--include-prompt-only", action="store_true")
    p_conv.add_argument("--chair")
    p_conv.add_argument("--strict", action="store_true")
    p_conv.add_argument("--workdir")
    p_conv.add_argument("--codex-effort", choices=["low", "medium", "high", "xhigh"])
    p_conv.add_argument("--timeout", type=int, default=210)
    p_conv.set_defaults(func=cmd_converge)

    p_st = sub.add_parser("status", help="Show tally, decision card, and receipt")
    p_st.add_argument("--board-dir", required=True)
    p_st.add_argument("--json", action="store_true")
    p_st.set_defaults(func=cmd_status)

    p_lock = sub.add_parser("lock", help="Strict unanimous zero-VETO lock")
    p_lock.add_argument("--board-dir", required=True)
    p_lock.add_argument("--resolution")
    p_lock.add_argument("--resolution-file")
    p_lock.set_defaults(func=cmd_lock)

    p_fin = sub.add_parser("finalize", help="Finalize with a 3-line Decision Card")
    p_fin.add_argument("--board-dir", required=True)
    p_fin.add_argument("--chair")
    p_fin.add_argument("--timeout", type=int, default=120)
    p_fin.set_defaults(func=cmd_finalize)

    p_re = sub.add_parser("reopen", help="Reopen a locked or finalized board as a new version")
    p_re.add_argument("--board-dir", required=True)
    p_re.add_argument("--reason")
    p_re.set_defaults(func=cmd_reopen)

    p_srv = sub.add_parser("serve", help="Start token-protected local 127.0.0.1 web board")
    p_srv.add_argument("--board-dir", required=True)
    p_srv.add_argument("--port", type=int, default=8765)
    p_srv.add_argument("--open", action="store_true")
    p_srv.add_argument("--read-only", action="store_true")
    p_srv.set_defaults(func=cmd_serve)

    p_chk = sub.add_parser("check", help="Standalone deterministic citation check for any AI review (file, stdin, or fixture)")
    p_chk.add_argument("file", nargs="?", help="Review markdown/text file (omit or '-' for stdin)")
    p_chk.add_argument("--fixture", help="Run built-in fixture review (e.g. fake-citation)")
    p_chk.add_argument("--workdir", help="Repository directory to verify citations against")
    p_chk.add_argument("--diff", action="store_true", help="Also verify deleted lines from current git diff")
    p_chk.add_argument(
        "--strict-snippets",
        action="store_true",
        help="Treat snippets not found anywhere in the cited file as UNSUPPORTED instead of UNCHECKED",
    )
    p_chk.add_argument("--json", action="store_true")
    p_chk.set_defaults(func=cmd_check)

    p_stats = sub.add_parser("stats", help="Local AI citation honesty scoreboard from past boards")
    p_stats.add_argument("--root", action="append", help="Directory to scan for WayAgree state.json files (repeatable)")
    p_stats.add_argument("--include-mock", action="store_true", help="Include mock/fixture seats")
    p_stats.add_argument("--svg", help="Write a monochrome SVG scoreboard card to this path")
    p_stats.add_argument("--json", action="store_true")
    p_stats.set_defaults(func=cmd_stats)

    p_demo = sub.add_parser("demo", help="Run a zero-network 2-round mock review demo")
    p_demo.add_argument("--board-dir")
    p_demo.add_argument("--port", type=int, default=8765)
    p_demo.add_argument("--open", action="store_true")
    p_demo.add_argument("--no-serve", action="store_true")
    p_demo.add_argument("--force", action="store_true")
    p_demo.set_defaults(func=cmd_demo)

    return ap


def main(argv: Optional[List[str]] = None) -> int:
    if os.name == "nt":
        for stream in (sys.stdin, sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                try:
                    stream.reconfigure(encoding="utf-8", errors="replace")
                except Exception:
                    pass
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (FileExistsError, FileNotFoundError, OSError, RuntimeError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
