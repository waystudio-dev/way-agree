from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from way_agree import board, context, runner, server


class TestWebServer(unittest.TestCase):
    def _req(self, url: str, method: str = "GET", payload: dict | None = None, headers: dict | None = None, raw_body: bytes | None = None):
        hdrs = dict(headers or {})
        data = raw_body
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, resp.read().decode("utf-8")
        except urllib.error.HTTPError as err:
            try:
                return err.code, err.read().decode("utf-8")
            finally:
                err.close()

    def test_security_and_fixture_serving(self) -> None:
        brief, blk, fdir = context.load_fixture_context("fake-citation")
        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "board"
            board.init_board(
                bdir, title="Fixture Web", brief=brief, workdir=str(fdir),
                seats=["fixture-a", "fixture-b", "fixture-c"], context_blocks=[blk], code_access=True,
            )
            srv = server.create_server(bdir, port=0, auth_token="tok-abc")
            base = f"http://127.0.0.1:{srv.server_address[1]}"
            hdr = {"X-WayAgree-Token": "tok-abc"}
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            try:
                self.assertEqual(self._req(f"{base}/api/state")[0], 403)
                for svg_path in ("/way-mark.svg", "/way-wordmark.svg"):
                    with urllib.request.urlopen(f"{base}{svg_path}", timeout=5) as resp:
                        self.assertEqual(resp.status, 200)
                        self.assertIn("image/svg+xml", resp.headers.get("Content-Type", ""))
                        self.assertIn("<svg", resp.read().decode("utf-8"))
                self.assertEqual(self._req(f"{base}/api/state", headers={**hdr, "Host": "evil.test"})[0], 403)
                self.assertEqual(self._req(f"{base}/api/note", "POST", {"text": "x"}, headers={**hdr, "Origin": "https://evil.test"})[0], 403)
                self.assertEqual(self._req(f"{base}/api/note", "POST", raw_body=b"{}", headers={**hdr, "Content-Type": "text/plain"})[0], 415)
                self.assertEqual(self._req(f"{base}/api/round", "POST", {"round": "bad"}, headers=hdr)[0], 400)
                self.assertFalse(srv.round_running)

                code, _ = self._req(f"{base}/api/round", "POST", {"mode": "review", "models": "fixture-a,fixture-b,fixture-c"}, headers=hdr)
                self.assertEqual(code, 202)
                for _ in range(50):
                    _, st_txt = self._req(f"{base}/api/state", headers=hdr)
                    st = json.loads(st_txt)
                    if not st["round_running"]:
                        break
                    time.sleep(0.05)

                code, body = self._req(f"{base}/api/finalize", "POST", {}, headers=hdr)
                self.assertEqual(code, 200)
                dc = json.loads(body)["decision_card"]
                self.assertEqual(dc["verdict"], "DO_NOT_SHIP")
                self.assertEqual(len(dc["rejected_citations"]), 1)

                code, res_md = self._req(f"{base}/api/resolution.md?token=tok-abc")
                self.assertEqual(code, 200)
                self.assertIn("UNSUPPORTED", res_md)

                # Once FINALIZED, starting another round MUST be rejected cleanly
                self.assertEqual(self._req(f"{base}/api/round", "POST", {"mode": "vote"}, headers=hdr)[0], 400)
            finally:
                srv.shutdown()
                srv.server_close()

    def test_port_collision_auto_increments(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "board"
            board.init_board(bdir, title="Port Test", brief="Check")
            s1 = server.create_server(bdir, port=0, auth_token="t1")
            p1 = s1.server_address[1]
            s2 = None
            try:
                s2 = server.create_server(bdir, port=p1, auth_token="t2")
                self.assertNotEqual(s2.server_address[1], p1)
                self.assertGreater(s2.server_address[1], p1)
            finally:
                s1.server_close()
                if s2 is not None:
                    s2.server_close()

    def test_server_blocks_concurrent_round_when_live_seat_thinking(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "board"
            board.init_board(bdir, title="LiveRace", brief="Check", seats=["mock-a"])
            with board.transaction(bdir) as st:
                st["live"]["mock-a"] = {
                    "adapter": "mock-a",
                    "author": "Architect (Mock)",
                    "status": "THINKING",
                    "round": 1,
                    "pid": __import__("os").getpid(),
                    "ts_epoch": time.time(),
                }
            srv = server.create_server(bdir, port=0, auth_token="tok-live")
            base = f"http://127.0.0.1:{srv.server_address[1]}"
            hdr = {"X-WayAgree-Token": "tok-live"}
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            try:
                code, st_txt = self._req(f"{base}/api/state", headers=hdr)
                self.assertEqual(code, 200)
                self.assertTrue(json.loads(st_txt)["round_running"])
                code_r, _ = self._req(f"{base}/api/round", "POST", {"mode": "vote"}, headers=hdr)
                self.assertEqual(code_r, 409)
            finally:
                srv.shutdown()
                srv.server_close()

    def test_snapshot_hides_stale_incomplete_decision_card(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "board"
            board.init_board(bdir, title="StaleCard", brief="Check", seats=["mock-a"])
            runner.run_round(bdir, round_num=2, mode="vote", models=["mock-a"])
            # Inject a stale INCOMPLETE card with a mismatched votes_fingerprint
            with board.transaction(bdir) as st:
                st["decision_card"] = {
                    "verdict": "INCOMPLETE",
                    "headline": "stale",
                    "round": 2,
                    "resolution_version": 1,
                    "votes_fingerprint": "0000000000000000",
                }
            snap = server.build_snapshot(bdir)
            self.assertTrue(snap["consensus"]["can_lock"])
            self.assertIsNone(snap["decision_card"])


if __name__ == "__main__":
    unittest.main()
