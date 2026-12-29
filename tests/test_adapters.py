from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from way_agree import adapters, runner


class TestAdapters(unittest.TestCase):
    def test_agy_allowlist_hardened_and_auto_excludes_gemini(self) -> None:
        allow = adapters.DEFAULT_AGY_READONLY_SETTINGS["permissions"]["allow"]
        for risky in ("command(rg)", "command(git diff)", "command(git log)", "command(git show)", "command(git branch)"):
            self.assertNotIn(risky, allow)

        fake_detected = [
            {"key": "codex", "installed": True, "read_only_level": "enforced"},
            {"key": "gemini", "installed": True, "read_only_level": "prompt"},
        ]
        with mock.patch.object(adapters, "detect_adapters", return_value=fake_detected):
            self.assertEqual(runner.resolve_models(["auto"]), ["codex"])
            self.assertEqual(runner.resolve_models(["auto"], include_prompt_only=True), ["codex", "gemini"])

    def test_multi_lab_diversity_guard_and_auto_cap(self) -> None:
        fake_detected = [
            {"key": "claude", "installed": True, "read_only_level": "enforced"},
            {"key": "agy", "installed": True, "read_only_level": "enforced"},
            {"key": "codex", "installed": True, "read_only_level": "enforced"},
            {"key": "grok", "installed": True, "read_only_level": "enforced"},
        ]
        with mock.patch.object(adapters, "detect_adapters", return_value=fake_detected):
            picked = runner.resolve_models(["auto"])
            # Must NOT pick both claude and agy (both anthropic); 3 distinct labs max!
            self.assertEqual(picked, ["claude", "codex", "grok"])
            self.assertEqual(len(adapters.distinct_providers(picked)), 3)

        # Single-lab council rejected unless explicitly overridden
        with self.assertRaises(ValueError):
            runner.validate_council_diversity(["claude", "agy"])
        # Mixed real + mock seat MUST NOT bypass 2-lab diversity guard
        with self.assertRaises(ValueError):
            runner.validate_council_diversity(["codex", "demo-a"])
        runner.validate_council_diversity(["claude", "agy"], allow_single_lab=True)
        runner.validate_council_diversity(["claude", "codex"])
        # Demo/mock seats always allowed
        runner.validate_council_diversity(["demo-a", "demo-b"])

    def test_grok_argv_clip_sets_prompt_clipped(self) -> None:
        huge = "中" * 40_000
        def fake_sub(cmd, cwd=None, stdin_text=None, timeout_s=60.0):
            return 0, json.dumps({"text": "ok"}), "", False

        with mock.patch.object(adapters, "find_binary", return_value="/usr/bin/grok"), \
             mock.patch.object(adapters, "_run_subprocess", side_effect=fake_sub):
            res = adapters._run_grok(adapters.ADAPTER_SPECS["grok"], huge, "/tmp", "review", 30, False)
        self.assertTrue(res.ok)
        self.assertTrue(res.prompt_clipped)

    def test_claude_adapter_no_name_error_on_ok_and_timeout(self) -> None:
        with mock.patch.object(adapters, "find_binary", return_value="/usr/bin/claude"), \
             mock.patch.object(adapters, "_run_subprocess", return_value=(0, '{"result":"OK"}', "", False)):
            res_ok = adapters._run_claude(adapters.ADAPTER_SPECS["claude"], "hi", "/tmp", None, 30, False)
        self.assertTrue(res_ok.ok)
        self.assertEqual(res_ok.text, "OK")
        self.assertFalse(res_ok.prompt_clipped)

        with mock.patch.object(adapters, "find_binary", return_value="/usr/bin/claude"), \
             mock.patch.object(adapters, "_run_subprocess", return_value=(124, "", "timeout", True)):
            res_to = adapters._run_claude(adapters.ADAPTER_SPECS["claude"], "hi", "/tmp", None, 30, False)
        self.assertFalse(res_to.ok)
        self.assertEqual(res_to.rc, 124)

    def test_argv_clip_guard(self) -> None:
        huge = "A" * 150_000
        clipped = adapters._clip_for_argv(huge, max_bytes=96_000)
        self.assertLessEqual(len(clipped.encode("utf-8")), 96_000)
        self.assertIn("PROMPT_CLIPPED_FOR_ARGV_LIMIT", clipped)

    def test_missing_binary_reports_zero_attempts(self) -> None:
        with mock.patch.object(adapters, "find_binary", return_value=None):
            res = adapters._run_codex(adapters.ADAPTER_SPECS["codex"], "prompt", "/tmp", "review", None, 30, None)
        self.assertFalse(res.ok)
        self.assertEqual(res.attempts, 0)
        self.assertEqual(res.sent_chars, 0)
        self.assertEqual(res.sent_tokens_est, 0)

    def test_codex_resume_has_sandbox_readonly_and_accumulates_fallback(self) -> None:
        calls = []

        def fake_sub(cmd, cwd=None, stdin_text=None, timeout_s=60.0):
            calls.append(cmd)
            out_p = Path(cmd[cmd.index("-o") + 1])
            if "resume" in cmd:
                return 1, "", "expired", False
            out_p.write_text("ok", encoding="utf-8")
            return 0, "session id: 12345678-1234-1234-1234-1234567890ab\n", "", False

        with mock.patch.object(adapters, "find_binary", return_value="/usr/bin/codex"), \
             mock.patch.object(adapters, "_run_subprocess", side_effect=fake_sub):
            res = adapters._run_codex(
                adapters.ADAPTER_SPECS["codex"], "DELTA", "/tmp", "vote", "old-12345678", 30, None, cold_prompt_fn=lambda: "COLD_FULL"
            )
        self.assertTrue(res.ok)
        self.assertIn('sandbox_mode="read-only"', calls[0])
        self.assertEqual(res.attempts, 2)
        self.assertEqual(res.sent_chars, len("DELTA") + len("COLD_FULL"))
        self.assertFalse(Path(calls[0][calls[0].index("-o") + 1]).exists())


if __name__ == "__main__":
    unittest.main()
