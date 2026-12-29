from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from way_agree import context


class TestContext(unittest.TestCase):
    def test_diff_main_captures_committed_staged_unstaged_and_untracked(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            subprocess.run(["git", "init", "-b", "main"], cwd=root, check=True, stdout=subprocess.DEVNULL)
            subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)
            a = root / "a.py"
            a.write_text("base = 1\n", encoding="utf-8")
            d = root / "del.py"
            d.write_text("keep_me = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "a.py", "del.py"], cwd=root, check=True)
            subprocess.run(["git", "commit", "-m", "base"], cwd=root, check=True, stdout=subprocess.DEVNULL)

            # Create feature branch with committed change
            subprocess.run(["git", "checkout", "-b", "feat"], cwd=root, check=True, stderr=subprocess.DEVNULL)
            a.write_text("base = 2\n", encoding="utf-8")
            subprocess.run(["git", "add", "a.py"], cwd=root, check=True)
            subprocess.run(["git", "commit", "-m", "feat"], cwd=root, check=True, stdout=subprocess.DEVNULL)

            # Stage a new change (previously missed by `--diff main`!)
            b = root / "staged.py"
            b.write_text("staged_var = 42\n", encoding="utf-8")
            subprocess.run(["git", "add", "staged.py"], cwd=root, check=True)

            # Untracked file + internal `.wayagree/` file (must be excluded!)
            u = root / "new_untracked.py"
            u.write_text("untracked_var = 99\n", encoding="utf-8")
            internal_dir = root / ".wayagree" / "old"
            internal_dir.mkdir(parents=True)
            (internal_dir / "state.json").write_text('{"internal": true}', encoding="utf-8")

            # Delete file that existed on main
            d.unlink()

            diff = context.collect_git_diff(root, base="main")
            self.assertIn("+base = 2", diff["text"])
            self.assertIn("staged_var = 42", diff["text"])
            self.assertIn("untracked_var = 99", diff["text"])
            self.assertNotIn(".wayagree", diff["text"])
            self.assertIn("del.py", diff["snapshot_files"])
            self.assertIn("1", diff["snapshot_files"]["del.py"]["deleted_lines"])
            self.assertIn("staged.py", diff["snapshot_files"])
            self.assertIn("new_untracked.py", diff["snapshot_files"])

    def test_binary_file_skipped_and_coverage_marked_incomplete(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "ok.py").write_text("x = 1\n", encoding="utf-8")
            (root / "blob.bin").write_bytes(b"\x89PNG\x00\x00\x00\x0dIHDR")
            blk = context.collect_files(root, ["*"])
            self.assertFalse(blk["coverage_complete"])
            self.assertNotIn("\x00", blk["text"])
            self.assertTrue(any("blob.bin" in g for g in blk["omitted_items"]))

    def test_empty_diff_raises_without_allow_empty(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            subprocess.run(["git", "init", "-b", "main"], cwd=root, check=True, stdout=subprocess.DEVNULL)
            subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)
            (root / "f.py").write_text("x = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "f.py"], cwd=root, check=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=root, check=True, stdout=subprocess.DEVNULL)

            with self.assertRaises(ValueError):
                context.collect_git_diff(root)
            blk = context.collect_git_diff(root, allow_empty=True)
            self.assertIn("No diff", blk["text"])

    def test_collect_files_blocks_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ValueError):
                context.collect_files(td, ["../etc/passwd"])

    def test_tracked_binary_diff_and_zero_match_files_mark_incomplete(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            subprocess.run(["git", "init", "-b", "main"], cwd=root, check=True, stdout=subprocess.DEVNULL)
            subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)
            blob = root / "asset.bin"
            blob.write_bytes(b"\x89PNG\x00\x00\x01\x02")
            subprocess.run(["git", "add", "asset.bin"], cwd=root, check=True)
            subprocess.run(["git", "commit", "-m", "add bin"], cwd=root, check=True, stdout=subprocess.DEVNULL)
            blob.write_bytes(b"\x89PNG\x00\x00\x09\x08")

            diff = context.collect_git_diff(root)
            self.assertFalse(diff["coverage_complete"])
            self.assertTrue(any("asset.bin" in g and "binary" in g for g in diff["omitted_items"]))

            empty_pat = context.collect_files(root, ["does_not_exist_*.py"])
            self.assertFalse(empty_pat["coverage_complete"])
            self.assertTrue(any("matched 0 files" in g for g in empty_pat["omitted_items"]))


if __name__ == "__main__":
    unittest.main()
