from __future__ import annotations

import io
import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from way_agree import board, cli, context, runner, stats


class TestHonestyStats(unittest.TestCase):
    def test_collect_stats_excludes_mock_by_default_and_renders_svg(self) -> None:
        brief, blk, fdir = context.load_fixture_context("fake-citation")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            b1 = root / "b1"
            board.init_board(
                b1, title="Fixture 1", brief=brief, workdir=str(fdir),
                seats=["fixture-a", "fixture-b", "fixture-c"], context_blocks=[blk], code_access=True,
            )
            runner.run_round(b1, mode="review", models=["fixture-a", "fixture-b", "fixture-c"])

            # Default excludes mock/fixture seats
            st_real = stats.collect_stats([root], include_mock=False)
            self.assertEqual(st_real["boards_scanned"], 1)
            self.assertEqual(st_real["rows"], [])

            # Including mock shows Model X (100% fake) and Security (0% fake)
            st_mock = stats.collect_stats([root], include_mock=True)
            by_key = {r["adapter"]: r for r in st_mock["rows"]}
            self.assertEqual(by_key["fixture-b"]["unsupported"], 1)
            self.assertEqual(by_key["fixture-b"]["fake_rate_pct"], 100.0)
            self.assertEqual(by_key["fixture-c"]["verified"], 1)
            self.assertEqual(by_key["fixture-c"]["fake_rate_pct"], 0.0)

            svg_out = root / "honesty.svg"
            buf = io.StringIO()
            err_buf = io.StringIO()
            with redirect_stdout(buf), redirect_stderr(err_buf):
                rc = cli.main(["stats", "--root", str(root), "--include-mock", "--svg", str(svg_out), "--json"])
            self.assertEqual(rc, 0)
            svg_txt = svg_out.read_text(encoding="utf-8")
            self.assertTrue(svg_txt.startswith("<svg"))
            ET.fromstring(svg_txt)
            self.assertIn("WAY // 01 SOFTWARE", svg_txt)
            self.assertIn("Model X (Mock)", svg_txt)
            self.assertIn("100.0%", svg_txt)
            # stdout must be 100% pure valid JSON; SVG_WRITTEN must go to stderr
            parsed = json.loads(buf.getvalue())
            self.assertEqual(parsed["boards_scanned"], 1)
            self.assertIn("SVG_WRITTEN:", err_buf.getvalue())


if __name__ == "__main__":
    unittest.main()
