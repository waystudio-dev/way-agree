from __future__ import annotations

import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from way_agree import adapters, board, cli

CODEX_SHIM = """#!{python}
import json, os, sys, time
from pathlib import Path

for _s in (sys.stdin, sys.stdout):
    if hasattr(_s, "reconfigure"):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

args = sys.argv[1:]
prompt = sys.stdin.read()
log_dir = Path(os.environ["WA_SHIM_LOG_DIR"])
out_file = args[args.index("-o") + 1] if "-o" in args else None
is_resume = "resume" in args
ts_ns = time.time_ns()

(log_dir / f"codex_{{os.getpid()}}_{{ts_ns}}.json").write_text(
    json.dumps({{"tool": "codex", "ts_ns": ts_ns, "argv": args, "prompt": prompt, "resume": is_resume}}, ensure_ascii=False),
    encoding="utf-8",
)

if not is_resume:
    text = (
        "Recommendation: Start with Postgres to avoid a migration later.\\n"
        "Key assumption: Team expects steady multi-tenant growth past 50k users.\\n"
        "Flip condition: Single-node prototype with zero concurrent writes.\\n"
        "VERDICT: SIGN_OFF"
    )
else:
    text = (
        "Cross-exam: Proposal A and Proposal B underestimate operational overhead of day-1 migrations, "
        "while SQLite WAL still caps concurrent writers.\\n"
        "VERDICT: SIGN_OFF"
    )

if out_file:
    Path(out_file).write_text(text, encoding="utf-8")
print("session id: 11111111-2222-3333-4444-555555555555")
"""

CLAUDE_SHIM = """#!{python}
import json, os, sys, time
from pathlib import Path

for _s in (sys.stdin, sys.stdout):
    if hasattr(_s, "reconfigure"):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

args = sys.argv[1:]
prompt = sys.stdin.read()
log_dir = Path(os.environ["WA_SHIM_LOG_DIR"])
is_resume = "--resume" in args
ts_ns = time.time_ns()

(log_dir / f"claude_{{os.getpid()}}_{{ts_ns}}.json").write_text(
    json.dumps({{"tool": "claude", "ts_ns": ts_ns, "argv": args, "prompt": prompt, "resume": is_resume}}, ensure_ascii=False),
    encoding="utf-8",
)

if not is_resume:
    result = (
        "Recommendation: Start with SQLite (WAL mode) for faster iteration.\\n"
        "Key assumption: Writes fit comfortably on one host for the first 12 months.\\n"
        "Flip condition: Multi-region active-active writes or >200 sustained write TPS.\\n"
        "VETO: Do not add managed Postgres complexity before measuring write contention.\\n"
        "VERDICT: VETO"
    )
else:
    result = (
        "Cross-exam: Postgres proposals ignore backup/failover cost on a tiny team.\\n"
        "VETO: Still blocking day-1 Postgres without a demonstrated write bottleneck.\\n"
        "VERDICT: VETO"
    )

print(json.dumps({{"session_id": "claude-sid-001", "result": result}}))
"""

GROK_SHIM = """#!{python}
import json, os, sys, time
from pathlib import Path

for _s in (sys.stdin, sys.stdout):
    if hasattr(_s, "reconfigure"):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

args = sys.argv[1:]
prompt = args[args.index("-p") + 1] if "-p" in args else ""
log_dir = Path(os.environ["WA_SHIM_LOG_DIR"])
ts_ns = time.time_ns()

(log_dir / f"grok_{{os.getpid()}}_{{ts_ns}}.json").write_text(
    json.dumps({{"tool": "grok", "ts_ns": ts_ns, "argv": args, "prompt": prompt}}, ensure_ascii=False),
    encoding="utf-8",
)

if "Proposal A" in prompt or "Proposal B" in prompt:
    text = (
        "Cross-exam: Keep the schema portable so either SQLite or Postgres stays viable.\\n"
        "VERDICT: SIGN_OFF"
    )
else:
    text = (
        "Recommendation: Start with Postgres using standard SQL migrations.\\n"
        "Key assumption: Managed Postgres removes most ops friction.\\n"
        "Flip condition: Strictly local/embedded single-user deployment.\\n"
        "VERDICT: SIGN_OFF"
    )

print(json.dumps({{"text": text}}))
"""


def _write_exec(bin_dir: Path, name: str, content: str) -> Path:
    if os.name == "nt":
        py_path = bin_dir / f"{name}.py"
        py_path.write_text(content, encoding="utf-8")
        return py_path
    path = bin_dir / name
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


class TestCliE2E(unittest.TestCase):
    def test_ask_two_round_subprocess_e2e(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            log_dir = root / "logs"
            log_dir.mkdir()
            board_dir = root / "board"

            shim_map = {
                "codex": _write_exec(bin_dir, "codex", CODEX_SHIM.format(python=sys.executable)),
                "claude": _write_exec(bin_dir, "claude", CLAUDE_SHIM.format(python=sys.executable)),
                "grok": _write_exec(bin_dir, "grok", GROK_SHIM.format(python=sys.executable)),
            }

            def fake_find_binary(name: str, extra_dirs: tuple[str, ...] = ()) -> str | None:
                candidate = shim_map.get(name)
                return str(candidate) if candidate and candidate.is_file() else None

            shim_paths = {str(p) for p in shim_map.values()}
            orig_run_sub = adapters._run_subprocess

            def fake_run_sub(cmd, **kwargs):
                if os.name == "nt" and cmd and str(cmd[0]) in shim_paths:
                    cmd = [sys.executable, *cmd]
                return orig_run_sub(cmd, **kwargs)

            buf = io.StringIO()
            with mock.patch.dict(os.environ, {"WA_SHIM_LOG_DIR": str(log_dir)}), \
                 mock.patch.object(adapters, "find_binary", side_effect=fake_find_binary), \
                 mock.patch.object(adapters, "_run_subprocess", side_effect=fake_run_sub), \
                 redirect_stdout(buf):
                rc = cli.main(
                    [
                        "ask",
                        "Should we start with SQLite or Postgres?",
                        "--models",
                        "codex,claude,grok",
                        "--board-dir",
                        str(board_dir),
                        "--workdir",
                        str(root),
                        "--json",
                    ]
                )

            payload = json.loads(buf.getvalue())
            self.assertIn(rc, (2, 3))
            self.assertIn(payload["decision_card"]["verdict"], ("DO_NOT_SHIP", "NEEDS_DECISION"))
            self.assertTrue(payload["decision_card"].get("agent_brief"))

            records = [
                json.loads(p.read_text(encoding="utf-8"))
                for p in sorted(log_dir.glob("*.json"))
            ]
            codex_calls = sorted([r for r in records if r["tool"] == "codex"], key=lambda r: r["ts_ns"])
            claude_calls = sorted([r for r in records if r["tool"] == "claude"], key=lambda r: r["ts_ns"])
            grok_calls = sorted([r for r in records if r["tool"] == "grok"], key=lambda r: r["ts_ns"])

            self.assertEqual(len(codex_calls), 2)
            self.assertEqual(len(claude_calls), 2)
            self.assertEqual(len(grok_calls), 2)

            # Codex Round 1 read-only flags & Round 2 resume re-assertion
            c1 = codex_calls[0]["argv"]
            self.assertIn("-s", c1)
            self.assertEqual(c1[c1.index("-s") + 1], "read-only")
            self.assertIn("--no-read-memories", c1)
            self.assertIn("--no-subagents", c1)
            self.assertIn("-o", c1)
            c2 = codex_calls[1]["argv"]
            self.assertIn("resume", c2)
            self.assertIn("11111111-2222-3333-4444-555555555555", c2)
            self.assertIn('sandbox_mode="read-only"', c2)

            # Claude Round 1 plan/json flags & Round 2 resume
            cl1 = claude_calls[0]["argv"]
            self.assertIn("--permission-mode", cl1)
            self.assertEqual(cl1[cl1.index("--permission-mode") + 1], "plan")
            self.assertIn("--output-format", cl1)
            self.assertEqual(cl1[cl1.index("--output-format") + 1], "json")
            cl2 = claude_calls[1]["argv"]
            self.assertIn("--resume", cl2)
            self.assertEqual(cl2[cl2.index("--resume") + 1], "claude-sid-001")

            # Grok strict sandbox & disallowed tools
            for g in grok_calls:
                ga = g["argv"]
                self.assertIn("--sandbox", ga)
                self.assertEqual(ga[ga.index("--sandbox") + 1], "strict")
                self.assertIn("--disallowed-tools", ga)

            # Round 2 prompts must anonymize peers as Proposal A / Proposal B without leaking names
            for r2 in (codex_calls[1], claude_calls[1], grok_calls[1]):
                p = r2["prompt"]
                self.assertIn("Proposal A", p)
                self.assertIn("Proposal B", p)
                self.assertNotIn("Codex", p)
                self.assertNotIn("Claude Code", p)
                self.assertNotIn("Grok", p)

            # Persisted artifacts
            state_file = board.state_path(board_dir)
            res_file = board.resolution_path(board_dir)
            board_file = board.board_path(board_dir)
            self.assertTrue(state_file.is_file())
            self.assertTrue(res_file.is_file())
            self.assertTrue(board_file.is_file())

            state = json.loads(state_file.read_text(encoding="utf-8"))
            self.assertIn("decision_card", state)
            self.assertIn("disagreements", state["decision_card"])
            self.assertTrue(state["decision_card"].get("agent_brief"))

            res_md = res_file.read_text(encoding="utf-8")
            board_md = board_file.read_text(encoding="utf-8")
            self.assertIn("WAYAGREE_HANDOFF", res_md)
            self.assertIn("Decision Card", board_md)

    def test_cli_demo_and_fixture_subprocesses(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent
        env = dict(os.environ)
        env["PYTHONPATH"] = str(repo_root)
        env["PYTHONUTF8"] = "1"
        with tempfile.TemporaryDirectory() as tmp:
            demo = subprocess.run(
                [sys.executable, "-m", "way_agree", "ask", "--demo", "--json"],
                cwd=tmp,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
            self.assertEqual(demo.returncode, 3, msg=demo.stderr)
            demo_data = json.loads(demo.stdout)
            self.assertEqual(demo_data["decision_card"]["verdict"], "NEEDS_DECISION")
            self.assertTrue(demo_data["decision_card"].get("agent_brief"))

            tech = subprocess.run(
                [sys.executable, "-m", "way_agree", "ask", "--demo", "--demo-preset", "tech", "--json"],
                cwd=tmp,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
            self.assertEqual(tech.returncode, 2, msg=tech.stderr)
            tech_data = json.loads(tech.stdout)
            self.assertEqual(tech_data["decision_card"]["verdict"], "DO_NOT_SHIP")
            self.assertTrue(tech_data["decision_card"].get("agent_brief"))

            fix = subprocess.run(
                [sys.executable, "-m", "way_agree", "review", "--fixture", "fake-citation"],
                cwd=tmp,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
            self.assertEqual(fix.returncode, 2, msg=fix.stderr)
            self.assertTrue("KILLED" in fix.stdout or "VERIFIED" in fix.stdout, msg=fix.stdout)


if __name__ == "__main__":
    unittest.main()
