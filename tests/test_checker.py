from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from way_agree import checker, cli, context


class TestStandaloneChecker(unittest.TestCase):
    def test_check_fixture_sample_review(self) -> None:
        _, blk, fdir = context.load_fixture_context("fake-citation")
        sample = (fdir / "sample_review.md").read_text(encoding="utf-8")
        report = checker.check_review_text(sample, fdir, snapshot_files=blk["snapshot_files"])
        self.assertEqual(report["total"], 3)
        self.assertEqual(report["verified"], 1)
        self.assertEqual(report["relocated"], 1)
        self.assertEqual(report["unsupported"], 1)
        statuses = [item["status"] for item in report["items"]]
        self.assertEqual(statuses, ["VERIFIED", "RELOCATED", "UNSUPPORTED"])

    def test_cli_check_fixture_exit_code_and_json(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["check", "--fixture", "fake-citation", "--json"])
        self.assertEqual(rc, 2)
        parsed = json.loads(buf.getvalue())
        self.assertEqual(parsed["verified"], 1)
        self.assertEqual(parsed["relocated"], 1)
        self.assertEqual(parsed["unsupported"], 1)

    def test_all_verified_exits_zero_and_traversal_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "ok.py").write_text("alpha = 1\nbeta = 2\n", encoding="utf-8")
            good_md = root / "good.md"
            good_md.write_text("- Looks fine at ok.py:1 (`alpha = 1`).\n", encoding="utf-8")
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["check", str(good_md), "--workdir", str(root)])
            self.assertEqual(rc, 0)

            rep = checker.check_review_text("- Bad ref ../secret.py:1", root)
            self.assertEqual(rep["unsupported"], 1)

    def test_suggested_fix_unchecked_exit_3_and_strict_exit_2(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "auth.py").write_text("if token == expected:\n    return True\n", encoding="utf-8")
            review = root / "review.md"
            review.write_text("- Suggestion: auth.py:1 should switch to `hmac.compare_digest()`.\n", encoding="utf-8")

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc_lenient = cli.main(["check", str(review), "--workdir", str(root), "--json"])
            self.assertEqual(rc_lenient, 3)
            data = json.loads(buf.getvalue())
            self.assertEqual(data["unchecked"], 1)
            self.assertEqual(data["unsupported"], 0)

            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                rc_strict = cli.main(["check", str(review), "--workdir", str(root), "--strict-snippets", "--json"])
            self.assertEqual(rc_strict, 2)
            data2 = json.loads(buf2.getvalue())
            self.assertEqual(data2["unsupported"], 1)

    def test_large_repo_truncated_index_marks_duplicate_basename_unchecked(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            d1 = root / "a_first"
            d2 = root / "z_last"
            d1.mkdir()
            d2.mkdir()
            (d1 / "dup.py").write_text("alpha = 1\n", encoding="utf-8")
            (d2 / "dup.py").write_text("alpha = 2\n", encoding="utf-8")
            filler_dir = root / "m_filler"
            filler_dir.mkdir()
            for i in range(2005):
                (filler_dir / f"f_{i:04d}.txt").write_text("", encoding="utf-8")

            rep = checker.check_review_text("- See dup.py:1 (`alpha = 1`)", root)
            self.assertTrue(rep["index_truncated"])
            self.assertEqual(rep["verified"], 0)
            self.assertEqual(rep["unsupported"], 0)
            self.assertEqual(rep["unchecked"], 1)

    def test_v061_cross_file_and_chinese_filename_cli(self) -> None:
        # P0-02 exact CLI repro on repo root
        repo_root = Path(__file__).resolve().parent.parent
        cross_line = "See way_agree/__init__.py:3. The line way_agree/board.py:100 defines `__version__`."
        rep_cross = checker.check_review_text(cross_line, repo_root, strict_snippets=True)
        self.assertEqual(rep_cross["unsupported"], 1)
        self.assertEqual(rep_cross["verified"], 0)

        # P1-07: missing Chinese filename -> UNSUPPORTED (rc 2); existing -> VERIFIED (rc 0)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "数据.py").write_text("总量 = 42\n", encoding="utf-8")

            bad_md = root / "bad.md"
            bad_md.write_text("数据.py:999\n", encoding="utf-8")
            buf_bad = io.StringIO()
            with redirect_stdout(buf_bad):
                rc_bad = cli.main(["check", str(bad_md), "--workdir", str(root), "--strict-snippets", "--json"])
            self.assertEqual(rc_bad, 2)
            self.assertEqual(json.loads(buf_bad.getvalue())["unsupported"], 1)

            ok_md = root / "ok.md"
            ok_md.write_text("数据.py:1 (`总量 = 42`)\n", encoding="utf-8")
            buf_ok = io.StringIO()
            with redirect_stdout(buf_ok):
                rc_ok = cli.main(["check", str(ok_md), "--workdir", str(root), "--strict-snippets", "--json"])
            self.assertEqual(rc_ok, 0)
            self.assertEqual(json.loads(buf_ok.getvalue())["verified"], 1)


if __name__ == "__main__":
    unittest.main()
