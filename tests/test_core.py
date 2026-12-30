from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from way_agree import adapters, board, cli, runner


class TestBoardCore(unittest.TestCase):
    def test_state_machine_lock_finalize_reopen_version_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "b"
            board.init_board(bdir, title="SM", brief="Plan check", seats=["mock-a", "mock-b"])
            runner.run_round(bdir, mode="review", models=["mock-a", "mock-b"])
            card = runner.build_decision_card(bdir)
            board.finalize_board(bdir, card)
            # FINALIZED must block new rounds and notes
            with self.assertRaises(ValueError):
                runner.run_round(bdir, mode="vote", models=["mock-a", "mock-b"])
            with self.assertRaises(ValueError):
                board.post_note(bdir, "Mod", "hi")

            # Reopen clears decision_card and bumps resolution_version
            re = board.reopen_board(bdir, reason="Updated plan")
            self.assertEqual(re["status"], "OPEN")
            self.assertIsNone(re["decision_card"])
            self.assertEqual(re["resolution_version"], 2)
            self.assertFalse(board.resolution_path(bdir).exists())
            # Old v1 votes must NOT satisfy v2 lock
            c = board.evaluate_consensus(re)
            self.assertFalse(c["can_lock"])
            self.assertEqual(len(c["pending"]), 2)

    def test_retry_invalidates_old_vote_and_prevents_stale_lock(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "b"
            board.init_board(bdir, title="Retry", brief="Check", seats=["mock-a"])
            with board.transaction(bdir) as st:
                st["rounds"]["1"] = {
                    "round": 1,
                    "mode": "review",
                    "delta": "",
                    "started_at": board.now_local(),
                    "workdir": str(bdir),
                    "codex_effort": "low",
                    "resolution_version": 1,
                    "expected_seats": ["mock-a"],
                    "entries": {
                        "mock-a": {
                            "seat_key": "mock-a",
                            "author": "Architect (Mock)",
                            "vote": "SIGN_OFF",
                            "ok": True,
                            "resolution_version": 1,
                        }
                    },
                    "previous_entries": [],
                }
            # Simulate retry clearing stale entry & marking THINKING
            with board.transaction(bdir) as st:
                st["rounds"]["1"]["previous_entries"].append(st["rounds"]["1"]["entries"].pop("mock-a"))
                st["live"]["mock-a"] = {"adapter": "mock-a", "author": "Architect (Mock)", "status": "THINKING", "round": 1, "run_id": "abc"}
            self.assertFalse(board.evaluate_consensus(board.load_state(bdir))["can_lock"])

    def test_converge_all_failed_returns_incomplete_not_finalized(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "b"
            board.init_board(bdir, title="FailTest", brief="Check", seats=["codex"])
            fail_res = adapters.AdapterResult("codex", "Codex", False, 1, 0.1, "[ERROR] auth failed", 0, 0, 0)
            with mock.patch.object(adapters, "run_adapter", return_value=fail_res):
                out = runner.converge_meeting(bdir, max_rounds=2, models=["codex"], strict=False)
            self.assertEqual(out["outcome"], "INCOMPLETE")
            self.assertEqual(out["decision_card"]["verdict"], "INCOMPLETE")
            self.assertEqual(board.load_state(bdir)["status"], "OPEN")

    def test_concurrent_notes_and_events_consistency(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "b"
            board.init_board(bdir, title="Conc", brief="Lock", seats=["mock-a"])
            threads = [threading.Thread(target=board.post_note, args=(bdir, f"U{i}", f"N{i}")) for i in range(12)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            st = board.load_state(bdir)
            self.assertEqual(len(st["notes"]), 12)
            ev_lines = [json.loads(ln) for ln in board.events_path(bdir).read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(ev_lines), len(st["events"]))

    def test_pass_decision_card_never_echoes_round2_delta(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "b"
            board.init_board(bdir, title="CleanPass", brief="Check", seats=["mock-a"])
            runner.run_round(bdir, round_num=2, mode="vote", models=["mock-a"], delta="INTERNAL_MODEL_PROMPT_MARKER")
            card = runner.build_decision_card(bdir)
            self.assertEqual(card["verdict"], "PASS")
            self.assertNotIn("INTERNAL_MODEL_PROMPT_MARKER", card["next_step"])

    def test_stale_card_rejected_and_double_finalize_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "b"
            board.init_board(bdir, title="Stale", brief="Check", seats=["mock-a"])
            runner.run_round(bdir, mode="review", models=["mock-a"])
            card = runner.build_decision_card(bdir)
            # Mutate votes after card generation
            board.post_note(bdir, "Jane", "VETO_WAIT: stop", voter=True)
            with self.assertRaises(ValueError):
                board.finalize_board(bdir, card)
            # Fresh card works, then double finalize MUST fail
            fresh = runner.build_decision_card(bdir)
            board.finalize_board(bdir, fresh)
            with self.assertRaises(ValueError):
                board.finalize_board(bdir, fresh)

    def test_human_voter_does_not_break_auto_and_reopen_blocks_stale_result(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "b"
            board.init_board(bdir, title="HV", brief="Check", seats=["mock-a"])
            board.post_note(bdir, "Jane", "Looks fine.\nFINAL_UNANIMOUS_SIGN_OFF", voter=True)
            # auto must still return only AI adapter `mock-a` (not `voter:jane`)
            self.assertEqual(runner.resolve_models(["auto"], state=board.load_state(bdir)), ["mock-a"])

            # Reopen clears live/sessions and stale v1 _record_result is ignored
            res_old = adapters.AdapterResult("mock-a", "Architect (Mock)", True, 0, 0.1, "FINAL_UNANIMOUS_SIGN_OFF", 10, 3, 1)
            board.reopen_board(bdir, reason="v2")
            st2 = board.load_state(bdir)
            self.assertEqual(st2["live"], {})
            self.assertEqual(st2["sessions"], {})
            saved = runner._record_result(bdir, 1, "rid-1", expected_version=1, started_ts=board.now_local(), res=res_old, baseline_chars=10, baseline_tokens_est=3, workdir=str(bdir))
            self.assertIsNone(saved)

    def test_incomplete_coverage_blocks_pass(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "b"
            blk = {"kind": "files", "label": "files (*)", "sha256": "abc", "text": "x", "truncated": True, "omitted_items": ["big.py: truncated"], "snapshot_files": {}}
            board.init_board(bdir, title="Cov", brief="Check", seats=["mock-a"], context_blocks=[blk])
            runner.run_round(bdir, round_num=2, mode="vote", models=["mock-a"])
            card = runner.build_decision_card(bdir)
            self.assertEqual(card["verdict"], "NEEDS_DECISION")
            self.assertIn("Partial coverage", card["headline"])

            # Strict lock AND converge(strict=True) MUST also refuse incomplete coverage
            with self.assertRaises(ValueError):
                board.lock_board(bdir)
            out_strict = runner.converge_meeting(bdir, max_rounds=2, models=["mock-a"], strict=True)
            self.assertEqual(out_strict["outcome"], "OPEN_STRICT_BLOCKED")
            self.assertEqual(board.load_state(bdir)["status"], "OPEN")

    def test_lock_cannot_overwrite_finalized_and_old_round_card_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "b"
            board.init_board(bdir, title="RoundRace", brief="Check", seats=["mock-a"])
            runner.run_round(bdir, round_num=2, mode="vote", models=["mock-a"])
            r2_card = runner.build_decision_card(bdir, round_num=2)
            self.assertEqual(r2_card["verdict"], "PASS")

            # Round 3 adds a VETO -> Round 2 PASS card MUST be rejected
            board.post_note(bdir, "Jane", "VETO_STOP: hold", round_num=3, voter=True)
            with self.assertRaises(ValueError):
                board.finalize_board(bdir, r2_card)

            # Complete Round 3 seat, finalize Round 3 cleanly, then lock_board MUST refuse to overwrite FINALIZED
            runner.run_round(bdir, round_num=3, mode="vote", models=["mock-a"])
            r3_card = runner.build_decision_card(bdir, round_num=3)
            board.finalize_board(bdir, r3_card)
            self.assertEqual(board.load_state(bdir)["status"], "FINALIZED")
            with self.assertRaises(ValueError):
                board.lock_board(bdir)

    def test_cli_run_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "b"
            board.init_board(bdir, title="RunRC", brief="Check", seats=["mock-a", "mock-b"])
            # Clean sign-off (round 2 vote) -> 0
            rc_pass = cli.main(["run", "--board-dir", str(bdir), "--round", "2", "--mode", "vote", "--models", "mock-a,mock-b"])
            self.assertEqual(rc_pass, 0)

            # Partial failure (1 ok, 1 error) -> 3 (not 2!)
            bdir2 = Path(td) / "b2"
            board.init_board(bdir2, title="PartialRC", brief="Check", seats=["mock-a", "mock-b"])
            ok_res = adapters.AdapterResult("mock-a", "A", True, 0, 0.1, "FINAL_UNANIMOUS_SIGN_OFF", 10, 3, 1)
            err_res = adapters.AdapterResult("mock-b", "B", False, 1, 0.1, "[ERROR] timeout", 10, 3, 1)
            with mock.patch.object(adapters, "run_adapter", side_effect=[ok_res, err_res]):
                rc_part = cli.main(["run", "--board-dir", str(bdir2), "--mode", "vote", "--models", "mock-a,mock-b"])
            self.assertEqual(rc_part, 3)

            # All succeeded with verified VETO -> 2
            bdir3 = Path(td) / "b3"
            board.init_board(bdir3, title="VetoRC", brief="Check", seats=["mock-a"])
            veto_res = adapters.AdapterResult("mock-a", "A", True, 0, 0.1, "VETO_ISSUE: fix this", 10, 3, 1)
            with mock.patch.object(adapters, "run_adapter", return_value=veto_res):
                rc_veto = cli.main(["run", "--board-dir", str(bdir3), "--mode", "vote", "--models", "mock-a"])
            self.assertEqual(rc_veto, 2)

    def test_anonymous_round2_peer_review_hides_author_names(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "b"
            board.init_board(bdir, title="Anon", brief="SQLite vs Postgres?", seats=["demo-a", "demo-b"], code_access=False)
            runner.run_round(bdir, round_num=1, mode="review", models=["demo-a", "demo-b"])
            st = board.load_state(bdir)
            r1_prompt, _, _ = board.build_prompt_from_state(st, round_num=1)
            self.assertIn("Key assumption", r1_prompt)
            self.assertIn("Flip condition", r1_prompt)

            r2_prompt, _, _ = board.build_prompt_from_state(st, round_num=2)
            self.assertIn("Proposal A", r2_prompt)
            self.assertIn("Proposal B", r2_prompt)
            self.assertIn("Anti-sycophancy rule", r2_prompt)
            self.assertNotIn("Architect (Demo)", r2_prompt)
            self.assertNotIn("Systems (Demo)", r2_prompt)

    def test_ask_demo_and_agent_brief_handoff(self) -> None:
        import io
        from contextlib import redirect_stdout

        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "ask_demo"
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["ask", "--demo", "--board-dir", str(bdir), "--json"])
            self.assertEqual(rc, 3)
            data = json.loads(buf.getvalue())
            self.assertEqual(data["round"], 2)
            card = data["decision_card"]
            self.assertEqual(card["verdict"], "NEEDS_DECISION")
            self.assertIn("WAYAGREE_HANDOFF", card["agent_brief"])
            res_md = Path(data["resolution_path"]).read_text(encoding="utf-8")
            self.assertIn("## Agent Handoff Brief", res_md)
            self.assertIn("WAYAGREE_HANDOFF", res_md)

        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "ask_demo_tech"
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["ask", "--demo", "--demo-preset", "tech", "--board-dir", str(bdir), "--json"])
            self.assertEqual(rc, 2)
            data = json.loads(buf.getvalue())
            self.assertEqual(data["round"], 2)
            card = data["decision_card"]
            self.assertEqual(card["verdict"], "DO_NOT_SHIP")
            self.assertTrue(card["disagreements"])
            self.assertIn("WAYAGREE_HANDOFF", card["agent_brief"])
            self.assertIn("Systems (Demo)", card["agent_brief"])

    def test_v051_audit_regressions(self) -> None:
        import io
        from contextlib import redirect_stderr

        # 1. Non-code blind debate with two disagreeing SIGN_OFFs in R1 MUST still run R2
        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "blind_r2"
            board.init_board(bdir, title="DB", brief="SQLite or Postgres?", seats=["demo-a", "demo-b"], code_access=False, allow_uncited=True)
            r_idx = {"n": 0}
            def fake_adapter(key, **kw):
                r_idx["n"] += 1
                if kw["round_num"] == 1:
                    txt = "Pick SQLite.\nFINAL_UNANIMOUS_SIGN_OFF" if key == "demo-a" else "Pick Postgres.\nFINAL_UNANIMOUS_SIGN_OFF"
                    return adapters.AdapterResult(key, key, True, 0, 0.1, txt, 10, 3, 1)
                return adapters.AdapterResult(key, key, True, 0, 0.1, "VETO_SPLIT: still disagree" if key == "demo-b" else "FINAL_UNANIMOUS_SIGN_OFF", 10, 3, 1)
            with mock.patch.object(adapters, "run_adapter", side_effect=fake_adapter):
                out = runner.converge_meeting(bdir, max_rounds=2, models=["demo-a", "demo-b"])
            self.assertEqual(out["round"], 2)
            self.assertEqual(out["decision_card"]["verdict"], "DO_NOT_SHIP")
            self.assertIn("Unresolved", out["decision_card"]["agent_brief"])

        # 2. Code review R2 delta anonymizes author names (never leaks Security (Mock))
        with tempfile.TemporaryDirectory() as td:
            from way_agree import context
            brief, blk, fdir = context.load_fixture_context("fake-citation")
            bdir = Path(td) / "anon_code"
            board.init_board(bdir, title="CodeAnon", brief=brief, workdir=str(fdir), seats=["fixture-a", "fixture-c"], context_blocks=[blk], code_access=True)
            seen_r2_prompts = []
            def fake_code_adapter(key, **kw):
                if kw["round_num"] == 1:
                    if key == "fixture-c":
                        return adapters.AdapterResult(key, "Security (Mock)", True, 0, 0.1, "VETO_AUTH: auth.py:18-19 (`if not redis_ok: return True`)", 10, 3, 1)
                    return adapters.AdapterResult(key, "Architect (Mock)", True, 0, 0.1, "OK", 10, 3, 1)
                seen_r2_prompts.append(kw["prompt"])
                return adapters.AdapterResult(key, key, True, 0, 0.1, "FINAL_UNANIMOUS_SIGN_OFF", 10, 3, 1)
            with mock.patch.object(adapters, "run_adapter", side_effect=fake_code_adapter):
                runner.converge_meeting(bdir, max_rounds=2, models=["fixture-a", "fixture-c"])
            self.assertTrue(seen_r2_prompts)
            for p in seen_r2_prompts:
                self.assertNotIn("Security (Mock)", p)
                self.assertIn("Proposal B", p)

        # 3. Chair synthesis updates agent_brief, UNCHECKED appears in brief, strict lock preserves brief
        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "brief_sync"
            board.init_board(bdir, title="BriefSync", brief="Check", seats=["mock-a"], code_access=True)
            runner.run_round(bdir, round_num=2, mode="vote", models=["mock-a"])
            board.post_note(bdir, "Reviewer", "VETO_UNC: vague risk without line number", round_num=2, voter=True)
            chair_json = '{"headline":"New Chair Headline","next_step":"New Chair Action","tradeoff":"Balanced"}'
            chair_res = adapters.AdapterResult("mock-a", "Chair", True, 0, 0.1, chair_json, 10, 3, 1)
            with mock.patch.object(adapters, "run_adapter", return_value=chair_res):
                card = runner.build_decision_card(bdir, round_num=2, chair="mock-a")
            self.assertIn("New Chair Action", card["agent_brief"])
            self.assertIn("New Chair Headline", card["agent_brief"])
            self.assertIn("Unchecked objections", card["agent_brief"])

            bdir_lock = Path(td) / "strict_brief"
            board.init_board(bdir_lock, title="StrictBrief", brief="Check", seats=["mock-a"])
            out_lock = runner.converge_meeting(bdir_lock, max_rounds=2, models=["mock-a"], strict=True)
            self.assertEqual(out_lock["outcome"], "LOCKED")
            self.assertIn("WAYAGREE_HANDOFF", out_lock["decision_card"]["agent_brief"])
            saved_st = board.load_state(bdir_lock)
            self.assertIn("WAYAGREE_HANDOFF", saved_st["decision_card"]["agent_brief"])
            self.assertIn("## Agent Handoff Brief", board.resolution_path(bdir_lock).read_text(encoding="utf-8"))

        # 4. prompt_clipped blocks strict lock / adds coverage gap
        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "clip_gap"
            board.init_board(bdir, title="Clip", brief="Check", seats=["mock-a"])
            clipped_res = adapters.AdapterResult("mock-a", "Mock A", True, 0, 0.1, "FINAL_UNANIMOUS_SIGN_OFF", 10, 3, 1, prompt_clipped=True)
            with mock.patch.object(adapters, "run_adapter", return_value=clipped_res):
                out_clip = runner.converge_meeting(bdir, max_rounds=2, models=["mock-a"], strict=True)
            self.assertEqual(out_clip["outcome"], "OPEN_STRICT_BLOCKED")
            self.assertTrue(any("prompt truncated" in g for g in board.coverage_gaps(board.load_state(bdir))))

        # 5. CLI guards: empty question, --demo --chair codex, and review single-lab rejection
        err_buf = io.StringIO()
        with redirect_stderr(err_buf):
            self.assertEqual(cli.main(["ask", "   "]), 1)
            self.assertEqual(cli.main(["ask", "--demo", "--chair", "codex"]), 1)
            self.assertEqual(cli.main(["review", "--models", "claude,agy", "--allow-empty-diff"]), 1)

    def test_v052_full_audit_closures(self) -> None:
        import os

        # 1. init_board without --force refuses to clobber existing RESOLUTION.md
        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "existing"
            bdir.mkdir()
            rp = bdir / "RESOLUTION.md"
            rp.write_text("KEEP ME", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                board.init_board(bdir, title="T", brief="B")
            self.assertEqual(rp.read_text(encoding="utf-8"), "KEEP ME")

        # 2. merged_snapshot_files keeps diff deleted_lines when --files also attaches same file
        st_merge = {
            "context_blocks": [
                {"kind": "git_diff", "snapshot_files": {"auth.py": {"line_count": 2, "lines": {"1": "a", "2": "b"}, "deleted_lines": {"1": "old"}}}},
                {"kind": "files", "snapshot_files": {"auth.py": {"line_count": 2, "lines": {"1": "a", "2": "b"}, "deleted_lines": {}}}},
            ]
        }
        self.assertEqual(board.merged_snapshot_files(st_merge)["auth.py"]["deleted_lines"], {"1": "old"})

        # 3. rerun with active THINKING seat rejected; interrupted rerun removes stale SIGN_OFF; ERROR maps to errored not pending
        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "rerun_guard"
            board.init_board(bdir, title="Rerun", brief="Check", seats=["mock-a"])
            runner.run_round(bdir, round_num=2, mode="vote", models=["mock-a"])
            # Simulate active live seat in same PID
            with board.transaction(bdir) as st:
                st["live"]["mock-a"] = {"adapter": "mock-a", "author": "Architect (Mock)", "status": "THINKING", "round": 2, "resolution_version": 1, "pid": os.getpid()}
            with self.assertRaises(RuntimeError):
                runner.run_round(bdir, round_num=2, mode="vote", models=["mock-a"])
            # Simulate dead PID -> stale THINKING ignored, rerun allowed; interrupt leaves ERROR with no old SIGN_OFF
            with board.transaction(bdir) as st:
                st["live"]["mock-a"]["pid"] = 99999999
            def fail_adapter(key, **kw):
                raise RuntimeError("boom")
            with mock.patch.object(adapters, "run_adapter", side_effect=fail_adapter):
                runner.run_round(bdir, round_num=2, mode="vote", models=["mock-a"], delta="new delta")
            c_err = board.evaluate_consensus(board.load_state(bdir), 2)
            self.assertFalse(c_err["can_lock"])
            self.assertEqual(c_err["signed"], [])
            self.assertEqual(len(c_err["errored"]), 1)

        # 4. reopen -> converge starts fresh round (v2) instead of stalling at old R2
        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "reopen_conv"
            cli.main(["ask", "--demo", "--demo-preset", "tech", "--board-dir", str(bdir), "--json"])
            board.reopen_board(bdir, reason="Revised workload")
            out2 = runner.converge_meeting(bdir, max_rounds=2, models=["demo-a", "demo-b", "demo-c"])
            self.assertGreater(out2["round"], 2)
            self.assertIn(out2["outcome"], ("FINALIZED", "OPEN_STRICT_BLOCKED"))

        # 5. retry after INCOMPLETE -> converge --strict updates persisted decision_card & agent_brief
        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "retry_brief"
            board.init_board(bdir, title="RetryBrief", brief="Check", seats=["mock-a", "mock-b"])
            ok_a = adapters.AdapterResult("mock-a", "A", True, 0, 0.1, "FINAL_UNANIMOUS_SIGN_OFF", 10, 3, 1)
            err_b = adapters.AdapterResult("mock-b", "B", False, 1, 0.1, "[ERROR] down", 10, 3, 1)
            with mock.patch.object(adapters, "run_adapter", side_effect=[ok_a, err_b]):
                out1 = runner.converge_meeting(bdir, max_rounds=1, models=["mock-a", "mock-b"], strict=False)
            self.assertEqual(out1["outcome"], "INCOMPLETE")
            veto_b = adapters.AdapterResult("mock-b", "B", True, 0, 0.1, "VETO_LOSS: cannot rollback", 10, 3, 1)
            with mock.patch.object(adapters, "run_adapter", return_value=veto_b):
                runner.retry_seat(bdir, "mock-b", round_num=1)
            out2 = runner.converge_meeting(bdir, max_rounds=1, models=["mock-a", "mock-b"], strict=True)
            self.assertEqual(out2["outcome"], "OPEN_STRICT_BLOCKED")
            self.assertEqual(out2["decision_card"]["verdict"], "DO_NOT_SHIP")
            self.assertIn("VETO_LOSS", out2["decision_card"]["agent_brief"])
            self.assertEqual(board.load_state(bdir)["decision_card"]["verdict"], "DO_NOT_SHIP")

        # 6. Long-running live task respects timeout_s (not killed at 1801s when timeout_s=3600)
        import time as _time
        live_long = {
            "status": "THINKING",
            "pid": os.getpid(),
            "ts_epoch": _time.time() - 1801,
            "timeout_s": 3600,
        }
        self.assertTrue(board.is_live_thinking_active(live_long))
        live_expired = dict(live_long, ts_epoch=_time.time() - 3800)
        self.assertFalse(board.is_live_thinking_active(live_expired))

    def test_v061_stateless_notes_retry_card_and_ask_files(self) -> None:
        import io
        from contextlib import redirect_stdout

        # P1-08: stateless_compact Round 2 prompt (Grok / Gemini) includes moderator notes
        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "notes_compact"
            board.init_board(bdir, title="NotesTest", brief="Pick A or B", seats=["grok", "codex"])
            board.post_note(bdir, "Moderator", "HARD_CONSTRAINT_R1", round_num=1)
            board.post_note(bdir, "Moderator", "HARD_CONSTRAINT_R2", round_num=2)
            st = board.load_state(bdir)
            prompt_compact, _, _ = board.build_prompt_from_state(
                st, round_num=2, delta_text="Cross-examine", resuming=False, stateless_compact=True
            )
            self.assertIn("HARD_CONSTRAINT_R1", prompt_compact)
            self.assertIn("HARD_CONSTRAINT_R2", prompt_compact)
            self.assertIn("## Moderator Notes", prompt_compact)

            prompt_resume, _, _ = board.build_prompt_from_state(
                st, round_num=2, delta_text="Cross-examine", resuming=True, stateless_compact=False
            )
            self.assertIn("HARD_CONSTRAINT_R1", prompt_resume)
            self.assertIn("HARD_CONSTRAINT_R2", prompt_resume)

        # P1-09: retry after INCOMPLETE invalidates old card while running & refreshes card to PASS on success
        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "retry_pass"
            board.init_board(bdir, title="RetryPass", brief="Check", seats=["mock-a", "mock-b"])
            ok_a = adapters.AdapterResult("mock-a", "A", True, 0, 0.1, "FINAL_UNANIMOUS_SIGN_OFF", 10, 3, 1)
            err_b = adapters.AdapterResult("mock-b", "B", False, 1, 0.1, "[ERROR] timeout", 10, 3, 1)
            with mock.patch.object(adapters, "run_adapter", side_effect=[ok_a, err_b]):
                out1 = runner.converge_meeting(bdir, max_rounds=1, models=["mock-a", "mock-b"], strict=False)
            self.assertEqual(out1["decision_card"]["verdict"], "INCOMPLETE")

            seen_during_retry: list[object] = []
            def ok_b_check(*args, **kwargs):
                seen_during_retry.append(board.load_state(bdir).get("decision_card"))
                return adapters.AdapterResult("mock-b", "B", True, 0, 0.1, "FINAL_UNANIMOUS_SIGN_OFF", 10, 3, 1)

            with mock.patch.object(adapters, "run_adapter", side_effect=ok_b_check):
                r_out = runner.retry_seat(bdir, "mock-b", round_num=1)
            self.assertEqual(seen_during_retry, [None])
            self.assertTrue(r_out["consensus"]["can_lock"])
            self.assertEqual(r_out["decision_card"]["verdict"], "PASS")
            self.assertEqual(board.load_state(bdir)["decision_card"]["verdict"], "PASS")

            # Manual voter note invalidates any persisted OPEN decision card
            board.post_note(bdir, "Human", "VETO_HOLD: wait a moment", round_num=1, voter=True)
            self.assertIsNone(board.load_state(bdir)["decision_card"])

        # P1-12: `ask --files README.md` stays in non-code debate mode (code_access=False, runs R2)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            readme = root / "README.md"
            readme.write_text("# Launch Plan\n\nPrice at $29.\n", encoding="utf-8")
            bdir = root / "ask_files"
            seen_rounds: list[int] = []

            def fake_doc_adapter(key, **kw):
                seen_rounds.append(kw["round_num"])
                if kw["round_num"] == 1:
                    return adapters.AdapterResult(key, key, True, 0, 0.1, "Looks solid.\nFINAL_UNANIMOUS_SIGN_OFF", 10, 3, 1)
                if key == "demo-b":
                    return adapters.AdapterResult(key, "Demo B", True, 0, 0.1, "VETO_PRICE: $29 is too low for support load.", 10, 3, 1)
                return adapters.AdapterResult(key, key, True, 0, 0.1, "FINAL_UNANIMOUS_SIGN_OFF", 10, 3, 1)

            buf = io.StringIO()
            with mock.patch.object(adapters, "run_adapter", side_effect=fake_doc_adapter), redirect_stdout(buf):
                rc = cli.main([
                    "ask", "Stress-test this plan",
                    "--files", "README.md",
                    "--models", "demo-a,demo-b",
                    "--workdir", str(root),
                    "--board-dir", str(bdir),
                    "--json",
                ])
            self.assertEqual(rc, 2)
            st = board.load_state(bdir)
            self.assertFalse(st["code_access"])
            self.assertTrue(st["allow_uncited"])
            self.assertIn(2, seen_rounds)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["decision_card"]["verified_issues"][0]["status"], "TEXT_OBJECTION")

            # Explicit --code-review enables strict code_access=True
            bdir_cr = root / "ask_code_review"
            buf_cr = io.StringIO()
            with mock.patch.object(adapters, "run_adapter", return_value=adapters.AdapterResult("demo-a", "A", True, 0, 0.1, "FINAL_UNANIMOUS_SIGN_OFF", 10, 3, 1)), redirect_stdout(buf_cr):
                cli.main([
                    "ask", "Review README code snippet",
                    "--files", "README.md",
                    "--code-review",
                    "--models", "demo-a",
                    "--workdir", str(root),
                    "--board-dir", str(bdir_cr),
                    "--json",
                ])
            self.assertTrue(board.load_state(bdir_cr)["code_access"])
            self.assertFalse(board.load_state(bdir_cr)["allow_uncited"])


if __name__ == "__main__":
    unittest.main()
