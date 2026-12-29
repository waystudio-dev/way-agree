from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from way_agree import adapters, board, economy, runner


class TestEconomy(unittest.TestCase):
    def test_zero_attempt_call_never_shows_fake_savings(self) -> None:
        state = {
            "call_log": [
                {
                    "round": 1,
                    "attempts": 0,
                    "sent_chars": 0,
                    "baseline_chars": 5000,
                    "actual_tokens_est": 0,
                    "baseline_tokens_est": 1250,
                    "supports_resume": True,
                    "resumed": False,
                    "usage": {},
                }
            ]
        }
        m = economy.compute_metrics(state)
        self.assertEqual(m["baseline_chars"], 0)
        self.assertEqual(m["baseline_tokens_est"], 0)
        self.assertEqual(m["saved_pct"], 0.0)
        self.assertEqual(m["headline_usd"], "$0.00")

    def test_negative_savings_and_headline_usd(self) -> None:
        self.assertEqual(economy.format_usd_headline(0.0005), "< $0.01")
        self.assertEqual(economy.format_usd_headline(-0.0005), "> -$0.01")
        self.assertEqual(economy.format_usd_headline(1.234), "$1.23")
        state = {
            "call_log": [
                {
                    "round": 2,
                    "attempts": 2,
                    "sent_chars": 2600,
                    "baseline_chars": 2000,
                    "actual_tokens_est": 650,
                    "baseline_tokens_est": 500,
                    "supports_resume": True,
                    "resumed": False,
                    "usage": {},
                }
            ]
        }
        m = economy.compute_metrics(state)
        self.assertEqual(m["saved_tokens_est"], -150)
        self.assertEqual(m["saved_pct"], -30.0)
        self.assertLess(m["api_cost_saved_usd"], 0.0)

    def test_chair_call_is_recorded_in_call_log(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "b"
            board.init_board(bdir, title="Chair", brief="Check", seats=["mock-a"])
            runner.run_round(bdir, mode="review", models=["mock-a"])
            fake_chair = adapters.AdapterResult(
                "mock-a", "Architect (Mock)", True, 0, 0.1,
                '{"headline":"OK","next_step":"Ship","tradeoff":"None"}', 120, 30, 1,
            )
            with mock.patch.object(adapters, "run_adapter", return_value=fake_chair):
                runner.build_decision_card(bdir, chair="mock-a")
            st = board.load_state(bdir)
            self.assertTrue(any(c.get("is_chair") for c in st["call_log"]))


if __name__ == "__main__":
    unittest.main()
