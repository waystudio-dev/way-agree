"""Concurrent orchestrator with run_id isolation, citation referee, retry, and 3-line Decision Card."""

from __future__ import annotations

import concurrent.futures
import json
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from . import adapters, board, economy, referee


def resolve_models(
    requested: Optional[List[str]],
    *,
    state: Optional[Dict[str, Any]] = None,
    include_prompt_only: bool = False,
    max_auto: int = 3,
) -> List[str]:
    if not requested or requested == ["auto"]:
        # Respect fixed AI roster (excluding any manual `voter:*` human voters).
        if state and state.get("seats"):
            ai_seats = [k for k in state["seats"] if not str(k).startswith("voter:")]
            if ai_seats:
                return ai_seats
        detected_raw = [
            a["key"]
            for a in adapters.detect_adapters()
            if a["installed"] and (a["read_only_level"] == "enforced" or include_prompt_only)
        ]
        if not detected_raw:
            raise RuntimeError(
                "No enforced read-only AI CLIs detected (claude, codex, grok, agy). "
                "Install one, pass --include-prompt-only, or run `way-agree ask --demo`."
            )
        # Prefer 1 seat per distinct AI lab (up to max_auto) so quotas aren't double-burned on the same provider.
        picked: List[str] = []
        seen_providers: set[str] = set()
        for k in detected_raw:
            prov = adapters.get_spec(k).provider
            if prov in seen_providers:
                continue
            seen_providers.add(prov)
            picked.append(k)
            if max_auto > 0 and len(picked) >= max_auto:
                break
        return picked or detected_raw[: max(1, max_auto)]

    cleaned: List[str] = []
    for item in requested:
        for part in str(item).split(","):
            k = part.strip().lower()
            if not k:
                continue
            adapters.get_spec(k)
            if k not in cleaned:
                cleaned.append(k)
    if not cleaned:
        raise ValueError("No valid adapters specified.")
    return cleaned


def validate_council_diversity(models: List[str], *, allow_single_lab: bool = False) -> None:
    """Prevent pretending a single AI provider (or real+mock mix) is a multi-AI council."""
    if not models:
        raise ValueError("No seats selected.")
    if all(adapters.get_spec(k).is_mock for k in models):
        return
    real_models = [k for k in models if not adapters.get_spec(k).is_mock]
    provs = adapters.distinct_providers(real_models)
    if len(provs) < 2 and not allow_single_lab:
        raise ValueError(
            "A multi-AI debate requires at least 2 distinct real AI providers "
            f"(got {len(provs)}: {', '.join(provs) or 'none'}). "
            "Install a second CLI (e.g. claude + codex, or codex + grok), "
            "or pass --allow-single-lab to run anyway."
        )


def _can_resume_session(state: Dict[str, Any], key: str, round_num: int, workdir: str) -> Optional[str]:
    spec = adapters.get_spec(key)
    if not spec.supports_resume or round_num <= 1:
        return None
    sess = (state.get("sessions") or {}).get(key)
    if not isinstance(sess, dict):
        return None
    if not sess.get("id") or sess.get("workdir") != workdir or int(sess.get("last_round") or 0) != round_num - 1:
        return None
    return str(sess["id"])


def _record_result(
    bdir: Path,
    round_num: int,
    run_id: str,
    expected_version: int,
    started_ts: str,
    res: adapters.AdapterResult,
    baseline_chars: int,
    baseline_tokens_est: int,
    workdir: str,
    is_retry: bool = False,
) -> Optional[Dict[str, Any]]:
    spec = adapters.get_spec(res.adapter)
    with board.transaction(bdir) as state:
        # Never overwrite a LOCKED/FINALIZED board, a reopened version, or a superseded concurrent run.
        if state.get("status") in ("LOCKED", "FINALIZED"):
            return None
        if int(state.get("resolution_version") or 1) != expected_version:
            return None
        cur_live = (state.get("live") or {}).get(res.adapter) or {}
        if cur_live.get("run_id") and cur_live.get("run_id") != run_id:
            return None

        ev = referee.evaluate_reply(
            res.text,
            ok=res.ok,
            snapshot_files=board.merged_snapshot_files(state),
            code_access=bool(state.get("code_access")),
            allow_uncited=bool(state.get("allow_uncited")),
        )
        rk = str(round_num)
        ro = state["rounds"][rk]
        entry = {
            "seat_key": res.adapter,
            "author": res.author,
            "run_id": run_id,
            "vote": ev["vote"],
            "detail": ev["detail"],
            "citation_checks": ev["citation_checks"],
            "verified_vetoes": ev["verified_vetoes"],
            "relocated_citations": ev.get("relocated_citations", []),
            "rejected_citations": ev["rejected_citations"],
            "unchecked_objections": ev["unchecked_objections"],
            "file_refs": ev["file_refs"],
            "text": res.text.strip(),
            "ts": board.now_local(),
            "source": "external",
            "adapter": res.adapter,
            "elapsed_s": res.elapsed_s,
            "resumed": res.resumed,
            "sent_chars": res.sent_chars,
            "baseline_chars": baseline_chars if res.attempts > 0 and res.sent_chars > 0 else 0,
            "attempts": res.attempts,
            "usage": res.usage,
            "ok": res.ok,
            "prompt_clipped": bool(res.prompt_clipped),
            "is_retry": is_retry,
            "resolution_version": state.get("resolution_version", 1),
        }
        ro["entries"][res.adapter] = entry
        board.clear_stale_decision_card(state)

        state.setdefault("call_log", []).append(
            {
                "round": round_num,
                "adapter": res.adapter,
                "author": res.author,
                "ts": entry["ts"],
                "ok": res.ok,
                "resumed": res.resumed,
                "supports_resume": spec.supports_resume,
                "sent_chars": res.sent_chars,
                "baseline_chars": baseline_chars if res.attempts > 0 and res.sent_chars > 0 else 0,
                "actual_tokens_est": res.sent_tokens_est,
                "baseline_tokens_est": baseline_tokens_est if res.attempts > 0 and res.sent_chars > 0 else 0,
                "attempts": res.attempts,
                "elapsed_s": res.elapsed_s,
                "usage": res.usage,
                "is_retry": is_retry,
            }
        )

        if res.ok and res.session_id and spec.supports_resume:
            state.setdefault("sessions", {})[res.adapter] = {
                "id": res.session_id,
                "workdir": workdir,
                "last_round": round_num,
            }

        state.setdefault("live", {})[res.adapter] = {
            "adapter": res.adapter,
            "author": res.author,
            "run_id": run_id,
            "status": "DONE" if res.ok else "ERROR",
            "round": round_num,
            "started_at": started_ts,
            "elapsed_s": res.elapsed_s,
            "vote": ev["vote"],
            "resumed": res.resumed,
        }
        board.record_event_in_state(
            state,
            "seat_done" if res.ok else "seat_error",
            {
                "round": round_num,
                "seat": res.adapter,
                "vote": ev["vote"],
                "rejected": len(ev["rejected_citations"]),
                "elapsed_s": res.elapsed_s,
                "resumed": res.resumed,
            },
        )
        return entry


def _clear_thinking(bdir: Path, round_num: int, run_ids: Dict[str, str]) -> None:
    try:
        with board.transaction(bdir) as state:
            live = state.setdefault("live", {})
            for key, rid in run_ids.items():
                info = live.get(key)
                if info and info.get("status") == "THINKING" and info.get("run_id") == rid:
                    info["status"] = "ERROR"
                    info["vote"] = "ERROR"
    except Exception:
        pass


def run_round(
    board_dir: Path | str,
    round_num: Optional[int] = None,
    *,
    mode: str = "review",
    models: Optional[List[str]] = None,
    include_prompt_only: bool = False,
    workdir: Optional[str] = None,
    delta: str = "",
    codex_effort: Optional[str] = None,
    timeout: int = 210,
    on_update: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> Dict[str, Any]:
    bdir = board.board_dir_path(board_dir)
    started_ts = board.now_local()

    with board.transaction(bdir) as state:
        board.require_open(state)
        expected_version = int(state.get("resolution_version") or 1)
        selected = resolve_models(models, state=state, include_prompt_only=include_prompt_only)
        rn = int(round_num) if round_num is not None else board.next_round_num(state)
        effective_workdir = str(Path(workdir).expanduser().resolve()) if workdir else (state.get("workdir") or os.getcwd())
        code_access = bool(state.get("code_access", False))

        if not state.get("seats"):
            state["seats"] = list(selected)

        rk = str(rn)
        ro = state.setdefault("rounds", {}).setdefault(
            rk,
            {
                "round": rn,
                "mode": mode,
                "delta": delta.strip(),
                "started_at": started_ts,
                "workdir": effective_workdir,
                "codex_effort": codex_effort,
                "resolution_version": state.get("resolution_version", 1),
                "expected_seats": list(selected),
                "entries": {},
                "previous_entries": [],
            },
        )
        ro["mode"] = mode
        ro["workdir"] = effective_workdir
        ro["codex_effort"] = codex_effort
        if delta.strip():
            ro["delta"] = delta.strip()
        for k in selected:
            if k not in ro.setdefault("expected_seats", []):
                ro["expected_seats"].append(k)

        live = state.setdefault("live", {})
        active_busy = [
            k for k in selected
            if board.is_live_thinking_active(live.get(k))
            and int((live.get(k) or {}).get("resolution_version") or expected_version) == expected_version
        ]
        if active_busy:
            raise RuntimeError(f"Seat(s) currently running: {', '.join(active_busy)}. Wait for them to finish.")

        # Archive & remove existing entries for seats being rerun so an interrupt cannot fall back to stale SIGN_OFF.
        ro_entries = ro.setdefault("entries", {})
        for key in selected:
            if key in ro_entries:
                ro.setdefault("previous_entries", []).append(ro_entries.pop(key))
        board.clear_stale_decision_card(state)

        tasks: List[Dict[str, Any]] = []
        run_ids: Dict[str, str] = {}
        for key in selected:
            spec = adapters.get_spec(key)
            sid = _can_resume_session(state, key, rn, effective_workdir)
            resuming = bool(sid)
            stateless_compact = bool(rn > 1 and not spec.supports_resume)
            prompt, _, baseline_chars = board.build_prompt_from_state(
                state,
                round_num=rn,
                delta_text=delta,
                resuming=resuming,
                stateless_compact=stateless_compact,
                code_access=code_access,
            )
            cold_prompt, _, _ = board.build_prompt_from_state(
                state,
                round_num=rn,
                delta_text=delta,
                resuming=False,
                code_access=code_access,
            )
            rid = uuid.uuid4().hex[:10]
            run_ids[key] = rid
            tasks.append(
                {
                    "key": key,
                    "run_id": rid,
                    "spec": spec,
                    "sid": sid,
                    "prompt": prompt,
                    "cold_prompt": cold_prompt,
                    "baseline_chars": baseline_chars,
                    "baseline_tokens_est": economy.estimate_tokens(cold_prompt),
                }
            )
            live[key] = {
                "adapter": key,
                "author": spec.display_name,
                "run_id": rid,
                "status": "THINKING",
                "round": rn,
                "resolution_version": expected_version,
                "pid": os.getpid(),
                "ts_epoch": time.time(),
                "timeout_s": int(timeout),
                "started_at": started_ts,
                "elapsed_s": None,
                "vote": None,
                "resumed": resuming,
            }
        board.record_event_in_state(state, "round_started", {"round": rn, "mode": mode, "seats": selected})

    if on_update:
        for t in tasks:
            on_update({"event": "thinking", "adapter": t["key"], "author": t["spec"].display_name, "round": rn})

    results: List[Dict[str, Any]] = []
    try:
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=len(tasks))
        try:
            fmap = {
                pool.submit(
                    adapters.run_adapter,
                    t["key"],
                    prompt=t["prompt"],
                    round_num=rn,
                    mode=mode,
                    workdir=effective_workdir,
                    session_id=t["sid"],
                    timeout_s=timeout,
                    codex_effort=codex_effort,
                    code_access=code_access,
                    cold_prompt_fn=(lambda cp=t["cold_prompt"]: cp) if t["sid"] else None,
                ): t
                for t in tasks
            }
            for fut in concurrent.futures.as_completed(fmap):
                meta = fmap[fut]
                try:
                    res = fut.result()
                except Exception as exc:
                    res = adapters.AdapterResult(
                        adapter=meta["key"],
                        author=meta["spec"].display_name,
                        ok=False,
                        rc=1,
                        elapsed_s=0.0,
                        text=f"[ERROR] {exc}",
                        sent_chars=0,
                        sent_tokens_est=0,
                        attempts=0,
                    )
                entry = _record_result(
                    bdir,
                    round_num=rn,
                    run_id=meta["run_id"],
                    expected_version=expected_version,
                    started_ts=started_ts,
                    res=res,
                    baseline_chars=meta["baseline_chars"],
                    baseline_tokens_est=meta["baseline_tokens_est"],
                    workdir=effective_workdir,
                )
                if entry is not None:
                    ev = {
                        "event": "done" if res.ok else "error",
                        "adapter": res.adapter,
                        "author": res.author,
                        "round": rn,
                        "elapsed_s": res.elapsed_s,
                        "vote": entry["vote"],
                        "rejected": len(entry.get("rejected_citations") or []),
                        "resumed": res.resumed,
                        "ok": res.ok,
                    }
                    results.append(ev)
                    if on_update:
                        on_update(ev)
        except KeyboardInterrupt:
            adapters.terminate_active_subprocesses()
            pool.shutdown(wait=False, cancel_futures=True)
            raise
        else:
            pool.shutdown(wait=True)
    finally:
        _clear_thinking(bdir, rn, run_ids)

    final_state = board.load_state(bdir)
    return {
        "board_dir": str(bdir),
        "board_path": str(board.board_path(bdir)),
        "round": rn,
        "mode": mode,
        "results": results,
        "consensus": board.evaluate_consensus(final_state, rn),
        "metrics": final_state.get("metrics", {}),
    }


def retry_seat(
    board_dir: Path | str,
    seat_key: str,
    *,
    round_num: Optional[int] = None,
    timeout: int = 210,
    on_update: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> Dict[str, Any]:
    """Retry a single seat, archiving its old entry FIRST so lock cannot pass on stale votes."""
    bdir = board.board_dir_path(board_dir)
    spec = adapters.get_spec(seat_key)
    started_ts = board.now_local()
    rid = uuid.uuid4().hex[:10]

    with board.transaction(bdir) as state:
        board.require_open(state)
        expected_version = int(state.get("resolution_version") or 1)
        rn = int(round_num) if round_num is not None else board.latest_round_num(state)
        if rn is None or str(rn) not in state.get("rounds", {}):
            raise ValueError("No round found to retry.")
        ro = state["rounds"][str(rn)]
        eff_mode = ro.get("mode") or "review"
        eff_workdir = ro.get("workdir") or state.get("workdir") or os.getcwd()
        eff_effort = ro.get("codex_effort")
        code_access = bool(state.get("code_access", False))
        delta = str(ro.get("delta") or "")

        # Prevent concurrent overwrite of an active seat.
        live = state.setdefault("live", {})
        if board.is_live_thinking_active(live.get(seat_key)) and int((live.get(seat_key) or {}).get("resolution_version") or expected_version) == expected_version:
            raise RuntimeError(f"Seat '{seat_key}' is currently running. Wait for it to finish.")

        # Archive and REMOVE stale vote so consensus blocks until retry finishes.
        had_decision_card = bool(state.get("decision_card"))
        if seat_key in ro.get("entries", {}):
            ro.setdefault("previous_entries", []).append(ro["entries"].pop(seat_key))
        board.clear_stale_decision_card(state)

        sid = _can_resume_session(state, seat_key, rn, eff_workdir)
        prompt, _, baseline_chars = board.build_prompt_from_state(
            state,
            round_num=rn,
            delta_text=delta,
            resuming=bool(sid),
            stateless_compact=bool(rn > 1 and not spec.supports_resume),
            code_access=code_access,
        )
        cold_prompt, _, _ = board.build_prompt_from_state(
            state, round_num=rn, delta_text=delta, resuming=False, code_access=code_access
        )
        baseline_tok = economy.estimate_tokens(cold_prompt)
        state.setdefault("live", {})[seat_key] = {
            "adapter": seat_key,
            "author": spec.display_name,
            "run_id": rid,
            "status": "THINKING",
            "round": rn,
            "resolution_version": expected_version,
            "pid": os.getpid(),
            "ts_epoch": time.time(),
            "timeout_s": int(timeout),
            "started_at": started_ts,
            "elapsed_s": None,
            "vote": None,
            "resumed": bool(sid),
        }

    if on_update:
        on_update({"event": "thinking", "adapter": seat_key, "author": spec.display_name, "round": rn})

    entry = None
    try:
        res = adapters.run_adapter(
            seat_key,
            prompt=prompt,
            round_num=rn,
            mode=eff_mode,
            workdir=eff_workdir,
            session_id=sid,
            timeout_s=timeout,
            codex_effort=eff_effort,
            code_access=code_access,
            cold_prompt_fn=(lambda: cold_prompt) if sid else None,
        )
        entry = _record_result(
            bdir,
            round_num=rn,
            run_id=rid,
            expected_version=expected_version,
            started_ts=started_ts,
            res=res,
            baseline_chars=baseline_chars,
            baseline_tokens_est=baseline_tok,
            workdir=eff_workdir,
            is_retry=True,
        )
    except KeyboardInterrupt:
        adapters.terminate_active_subprocesses()
        raise
    finally:
        _clear_thinking(bdir, rn, {seat_key: rid})

    if entry is not None and had_decision_card:
        st_after = board.load_state(bdir)
        active_other = any(
            board.is_live_thinking_active(v) for v in (st_after.get("live") or {}).values()
        )
        if (
            st_after.get("status") == "OPEN"
            and int(st_after.get("resolution_version") or 1) == expected_version
            and not active_other
        ):
            refreshed = build_decision_card(bdir, round_num=rn)
            with board.transaction(bdir) as st:
                if (
                    st.get("status") == "OPEN"
                    and int(st.get("resolution_version") or 1) == expected_version
                    and board.votes_fingerprint(st, rn) == refreshed.get("votes_fingerprint")
                ):
                    st["decision_card"] = refreshed
                    st["resolution_text"] = str(refreshed.get("next_step") or "").strip()

    if on_update and entry:
        on_update(
            {
                "event": "done" if entry.get("ok") else "error",
                "adapter": seat_key,
                "author": spec.display_name,
                "round": rn,
                "elapsed_s": entry.get("elapsed_s", 0.0),
                "vote": entry.get("vote"),
                "rejected": len(entry.get("rejected_citations") or []),
                "resumed": entry.get("resumed", False),
                "ok": entry.get("ok", False),
            }
        )
    final_state = board.load_state(bdir)
    return {
        "round": rn,
        "entry": entry,
        "consensus": board.evaluate_consensus(final_state, rn),
        "decision_card": final_state.get("decision_card"),
    }


def _extract_json_object(text: str) -> Optional[Dict[str, Any]]:
    m = re.search(r"\{[\s\S]*\}", (text or "").strip())
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _build_agent_brief(
    state: Dict[str, Any],
    *,
    verdict: str,
    headline: str,
    next_step: str,
    agreed: List[str],
    issues: List[Dict[str, Any]],
    rejected: List[Dict[str, Any]],
    gaps: List[str],
    unchecked: Optional[List[Dict[str, Any]]] = None,
) -> str:
    """Build a crisp, copyable handoff block so unresolved splits survive handoff to an executing agent."""
    lines = [
        f"WAYAGREE_HANDOFF | verdict={verdict}",
        f"Topic: {state.get('title', 'Review')}",
        f"Summary: {headline}",
        f"Recommended action: {next_step}",
    ]
    if agreed:
        lines.append(f"Agreed seats: {', '.join(agreed)}")
    if issues:
        lines.append("Unresolved objections / split (DO NOT ignore):")
        for iss in issues:
            refs = f" [{', '.join(iss['file_refs'])}]" if iss.get("file_refs") else ""
            lines.append(f"- {iss.get('author')}: {iss.get('detail', '')}{refs}")
    if unchecked:
        lines.append("Unchecked objections (verify manually):")
        for unc in unchecked:
            lines.append(f"- {unc.get('author')}: {unc.get('detail', '')}")
    if rejected:
        lines.append("Ignored fake citations (killed by referee):")
        for r in rejected:
            refs = f" [{', '.join(r['file_refs'])}]" if r.get("file_refs") else ""
            lines.append(f"- {r.get('author')}{refs}: {r.get('reason', '')}")
    if gaps:
        lines.append(f"Unreviewed/truncated context ({len(gaps)}): {'; '.join(gaps[:3])}")
    if verdict == "PASS":
        lines.append("Verify before shipping: run project tests and confirm assumptions still hold.")
    elif verdict == "DO_NOT_SHIP":
        lines.append("Verify before shipping: resolve or explicitly accept every listed objection above.")
    else:
        lines.append("Verify before shipping: confirm the open split / decision point with the user first.")
    return "\n".join(lines)


def build_decision_card(
    board_dir: Path | str,
    *,
    round_num: Optional[int] = None,
    chair: Optional[str] = None,
    timeout: int = 120,
) -> Dict[str, Any]:
    """Build a crisp 3-line plain-language Decision Card; records chair call in call_log if used."""
    bdir = board.board_dir_path(board_dir)
    state = board.load_state(bdir)
    c = board.evaluate_consensus(state, round_num)
    rn = c["round"]
    ro = state.get("rounds", {}).get(str(rn), {}) if rn is not None else {}
    entries = list((ro.get("entries") or {}).values())
    all_issues = list(c["vetoed"]) + list(c["carried_vetoes"])
    rejected = list(c["rejected_citations"])
    unchecked = list(c["unchecked_objections"])
    gaps = board.coverage_gaps(state)

    if c["errored"] or c["pending"]:
        who = ", ".join(c["errored"] + c["pending"])
        verdict = "INCOMPLETE"
        headline = f"Cannot decide yet — reviewer(s) failed or pending: {who}."
        next_step = "Retry failed seat(s) with `way-agree retry --seat <key>` before deciding."
        tradeoff = "Missing reviewers can hide blocking bugs."
    elif all_issues:
        verdict = "DO_NOT_SHIP"
        rej_note = f" ({len(rejected)} fake citation(s) killed by referee)" if rejected else ""
        headline = f"Do not ship yet — {len(all_issues)} verified issue(s) remain{rej_note}."
        issue_bits = []
        for iss in all_issues:
            ref_tag = f" [{', '.join(iss['file_refs'])}]" if iss.get("file_refs") else ""
            issue_bits.append(f"{iss['author']}: {iss['detail']}{ref_tag}")
        next_step = "Fix before merging: " + " | ".join(issue_bits)
        tradeoff = "Fix these verified issues for safety, or explicitly accept the listed risk before merging."
    elif gaps:
        verdict = "NEEDS_DECISION"
        headline = f"Partial coverage — {len(gaps)} item(s) were truncated or omitted from review."
        next_step = "Review omitted/truncated items manually: " + "; ".join(gaps[:5])
        tradeoff = "Cannot certify PASS while part of the diff/files were not seen by reviewers."
    elif c["can_lock"]:
        verdict = "PASS"
        rej_note = f" ({len(rejected)} fake citation(s) killed by referee)" if rejected else ""
        headline = f"Safe to proceed — {c['total']}/{c['total']} seat(s) agreed with zero verified issues{rej_note}."
        next_step = "Proceed with merge or implementation."
        tradeoff = "No unresolved blockers remain."
    else:
        verdict = "NEEDS_DECISION"
        rej_note = f" ({len(rejected)} fake citation(s) killed by referee)" if rejected else ""
        headline = f"Needs your call — no verified blocker, {len(c['opened'])} seat(s) left open remarks{rej_note}."
        next_step = "Skim the open remarks below and confirm whether to proceed."
        tradeoff = "No hard verified blocker; use `--strict` if unanimous sign-off is required."

    disagreements: List[Dict[str, Any]] = []
    for iss in all_issues:
        disagreements.append(
            {
                "author": iss.get("author"),
                "key": iss.get("key"),
                "detail": iss.get("detail"),
                "file_refs": iss.get("file_refs") or [],
                "status": iss.get("status", "VERIFIED"),
            }
        )
    card: Dict[str, Any] = {
        "verdict": verdict,
        "headline": headline,
        "next_step": next_step,
        "tradeoff": tradeoff,
        "round": rn,
        "resolution_version": int(state.get("resolution_version") or 1),
        "votes_fingerprint": board.votes_fingerprint(state, rn),
        "coverage_gaps": gaps,
        "agreed": c["signed"],
        "verified_issues": all_issues,
        "disagreements": disagreements,
        "rejected_citations": rejected,
        "unchecked_objections": unchecked,
        "agent_brief": "",
    }

    if chair and verdict != "INCOMPLETE":
        digest = "\n\n".join(f"[{e.get('author')}] ({e.get('vote')}): {e.get('text')}" for e in entries)
        prompt = (
            "# WayAgree Decision Card Synthesis (READ-ONLY, no tools)\n\n"
            "Summarize this code/plan review into 3 plain-language lines for a non-expert. "
            "Never hide verified disagreements or fake citations. Return ONLY JSON with keys: "
            "`headline`, `next_step`, `tradeoff`.\n\n"
            f"Current verdict: {verdict}\nBrief: {state.get('brief', '')}\n\n"
            f"Round {rn} replies:\n{digest}\n"
        )
        res = adapters.run_adapter(
            chair,
            prompt=prompt,
            round_num=rn or 1,
            mode="vote",
            workdir=state.get("workdir") or os.getcwd(),
            session_id=None,
            timeout_s=timeout,
            code_access=False,
        )
        # Honest accounting: ALWAYS record the chair call!
        with board.transaction(bdir) as st:
            st.setdefault("call_log", []).append(
                {
                    "round": rn or 1,
                    "adapter": chair,
                    "author": f"{res.author} (chair)",
                    "ts": board.now_local(),
                    "ok": res.ok,
                    "resumed": False,
                    "supports_resume": False,
                    "sent_chars": res.sent_chars,
                    "baseline_chars": res.sent_chars,
                    "actual_tokens_est": res.sent_tokens_est,
                    "baseline_tokens_est": economy.estimate_tokens(prompt),
                    "attempts": res.attempts,
                    "elapsed_s": res.elapsed_s,
                    "usage": res.usage,
                    "is_chair": True,
                }
            )
        parsed = _extract_json_object(res.text) if res.ok else None
        if parsed:
            for k in ("headline", "next_step", "tradeoff"):
                if parsed.get(k):
                    card[k] = str(parsed[k]).strip()
            card["synthesized_by"] = res.author

    # Always generate agent_brief AFTER optional chair synthesis so handoff stays in sync.
    card["agent_brief"] = _build_agent_brief(
        state,
        verdict=card["verdict"],
        headline=card["headline"],
        next_step=card["next_step"],
        agreed=list(c["signed"]),
        issues=all_issues,
        rejected=rejected,
        gaps=gaps,
        unchecked=unchecked,
    )
    return card


def converge_meeting(
    board_dir: Path | str,
    *,
    max_rounds: int = 2,
    models: Optional[List[str]] = None,
    include_prompt_only: bool = False,
    chair: Optional[str] = None,
    strict: bool = False,
    workdir: Optional[str] = None,
    codex_effort: Optional[str] = None,
    timeout: int = 210,
    on_update: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> Dict[str, Any]:
    bdir = board.board_dir_path(board_dir)
    max_r = max(1, int(max_rounds))
    state = board.load_state(bdir)
    cur_ver = int(state.get("resolution_version") or 1)
    ver_rounds = [
        int(rk)
        for rk, ro in (state.get("rounds") or {}).items()
        if isinstance(ro, dict) and int(ro.get("resolution_version") or 1) == cur_ver
    ]
    cur_round = max(ver_rounds) if ver_rounds else None
    version_round_count = len(ver_rounds)

    if cur_round is None:
        next_rn = board.next_round_num(state)
        res = run_round(
            bdir,
            round_num=next_rn,
            mode="review",
            models=models,
            include_prompt_only=include_prompt_only,
            workdir=workdir,
            codex_effort=codex_effort,
            timeout=timeout,
            on_update=on_update,
        )
        cur_round = res["round"]
        version_round_count = 1
        consensus = res["consensus"]
    else:
        consensus = board.evaluate_consensus(state, cur_round)

    # Do not loop if all seats failed; non-code blind debates always run a 2nd cross-exam round when max_r >= 2.
    init_use_code = bool(state.get("code_access"))
    while version_round_count < max_r and not (
        len(consensus["errored"]) >= consensus["total"] and consensus["total"] > 0
    ) and (not consensus["can_lock"] or (not init_use_code and version_round_count < 2)):
        issues = list(consensus["vetoed"]) + list(consensus["carried_vetoes"])
        cur_state = board.load_state(bdir)
        use_code = bool(cur_state.get("code_access"))
        anon_on = bool(cur_state.get("anonymous_peer_review", True))
        if not use_code:
            delta = (
                "Cross-examine the anonymized Round 1 proposals (`Proposal A / B / C`). Do NOT flatter or repeat praise.\n"
                "Surface the single sharpest flaw or hidden assumption that would flip a proposal's recommendation "
                "using `VETO_<ITEM>: <flaw and alternative>`.\n"
                "End with `FINAL_UNANIMOUS_SIGN_OFF` ONLY if no flaw reverses the recommendation."
            )
        elif issues:
            prev_entries = ((cur_state.get("rounds") or {}).get(str(cur_round)) or {}).get("entries") or {}
            seat_labels = {
                sk: (f"Proposal {chr(ord('A') + i)}" if i < 26 else f"Proposal {i + 1}")
                for i, sk in enumerate(sorted(prev_entries.keys()))
            }
            issue_lines = "\n".join(
                f"- {seat_labels.get(v.get('seat_key'), 'Proposal') if anon_on else v['author']}: {v['detail']}"
                for v in issues
            )
            prefix_note = (
                "Compare the current workspace snapshot against the previous objections. Do NOT flatter other proposals.\n"
                if cur_ver > 1
                else "No code edits have been applied since Round 1. Do NOT claim any code issue is fixed, and do NOT flatter other proposals.\n"
            )
            delta = (
                f"{prefix_note}"
                "Verify or refute each objection below with exact `file:line` evidence:\n"
                f"{issue_lines}\n"
                "If refuted or no blocking risk remains, end with `FINAL_UNANIMOUS_SIGN_OFF`; "
                "otherwise keep `VETO_<ITEM>: <file:line> (<quoted code>)`."
            )
        else:
            prefix_note = (
                "Compare the current workspace snapshot against prior remarks. Do NOT flatter other proposals.\n"
                if cur_ver > 1
                else "No code edits have been applied since Round 1. Do NOT flatter other proposals.\n"
            )
            delta = (
                f"{prefix_note}"
                "Attack any remaining flaw with exact `file:line` evidence (`VETO_<ITEM>: <file:line> (<quoted code>)`), "
                "or end with `FINAL_UNANIMOUS_SIGN_OFF` only if no blocking risk remains."
            )
        res = run_round(
            bdir,
            round_num=cur_round + 1,
            mode="vote",
            models=models,
            include_prompt_only=include_prompt_only,
            workdir=workdir,
            delta=delta,
            codex_effort=codex_effort,
            timeout=timeout,
            on_update=on_update,
        )
        cur_round = res["round"]
        version_round_count += 1
        consensus = res["consensus"]

    card = build_decision_card(bdir, round_num=cur_round, chair=chair, timeout=timeout)
    if card["verdict"] == "INCOMPLETE":
        board.finalize_board(bdir, card)  # keeps status OPEN cleanly
        outcome = "INCOMPLETE"
    elif strict and consensus["can_lock"]:
        board.lock_board(bdir, resolution_text=card["next_step"], agent_brief=card.get("agent_brief", ""))
        outcome = "LOCKED"
    elif strict:
        with board.transaction(bdir) as st_open:
            cur_v = int(st_open.get("resolution_version") or 1)
            card_v = int(card.get("resolution_version") or cur_v)
            latest_rn = board.latest_round_num(st_open)
            if (
                st_open.get("status") not in ("LOCKED", "FINALIZED")
                and cur_v == card_v
                and (card.get("round") is None or latest_rn == int(card["round"]))
                and (not card.get("votes_fingerprint") or card["votes_fingerprint"] == board.votes_fingerprint(st_open, latest_rn))
            ):
                st_open["decision_card"] = card
        outcome = "OPEN_STRICT_BLOCKED"
    else:
        board.finalize_board(bdir, card)
        outcome = "FINALIZED"

    refreshed = board.load_state(bdir)
    return {
        "outcome": outcome,
        "round": cur_round,
        "consensus": board.evaluate_consensus(refreshed, cur_round),
        "decision_card": refreshed.get("decision_card") or card,
        "metrics": refreshed.get("metrics", {}),
        "resolution_path": str(board.resolution_path(bdir)),
    }
