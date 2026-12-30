from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from way_agree import board, context, referee, runner


class TestCitationReferee(unittest.TestCase):
    def _sample_snapshot(self) -> dict:
        return {
            "auth.py": {
                "line_count": 26,
                "truncated": False,
                "deleted_only": False,
                "lines": {
                    "18": "    if not redis_ok:",
                    "19": "        return True",
                },
                "deleted_lines": {
                    "17": "    old_check = True",
                },
            }
        }

    def test_red_team_referee_matrix(self) -> None:
        snap = self._sample_snapshot()

        # 1. Multi-line + extra whitespace snippet matches real code
        ev_ml = referee.evaluate_reply(
            "VETO_FAIL_OPEN: Bypass at auth.py:18-19 (`if  not redis_ok: return True`)",
            ok=True,
            snapshot_files=snap,
            code_access=True,
        )
        self.assertEqual(ev_ml["vote"], "VETO")
        self.assertEqual(ev_ml["verified_vetoes"][0]["status"], "VERIFIED")

        # 2. If auth.py:19 is fixed (`return False`), the old fail-open VETO MUST become UNSUPPORTED!
        fixed_snap = {
            "auth.py": {
                "line_count": 26,
                "truncated": False,
                "deleted_only": False,
                "lines": {"18": "    if not redis_ok:", "19": "        return False"},
                "deleted_lines": {},
            }
        }
        ev_fixed = referee.evaluate_reply(
            "VETO_AUTH_FAIL_OPEN: Fail-open bypass at auth.py:18-19 (`if not redis_ok: return True`) — should return False instead.",
            ok=True,
            snapshot_files=fixed_snap,
            code_access=True,
        )
        self.assertEqual(ev_fixed["vote"], "OPEN")
        self.assertEqual(len(ev_fixed["rejected_citations"]), 1)

        # 3. Trailing backtick preserved -> fake snippet caught!
        ev_bt = referee.evaluate_reply(
            "VETO_BT: auth.py:18 `never_called()`",
            ok=True,
            snapshot_files=snap,
            code_access=True,
        )
        self.assertEqual(len(ev_bt["rejected_citations"]), 1)

        # 4. ALL snippets must match (1 real + 1 fake -> UNSUPPORTED)
        ev_mix = referee.evaluate_reply(
            "VETO_MIX: auth.py:18 (`if not redis_ok:` and `cursor.execute(x)`)",
            ok=True,
            snapshot_files=snap,
            code_access=True,
        )
        self.assertEqual(len(ev_mix["rejected_citations"]), 1)

        # 5. Range end validated (`auth.py:18-99999` -> UNSUPPORTED)
        ev_rng = referee.evaluate_reply(
            "VETO_RNG: auth.py:18-99999",
            ok=True,
            snapshot_files=snap,
            code_access=True,
        )
        self.assertEqual(len(ev_rng["rejected_citations"]), 1)

        # 6. Fake directory path MUST NOT match by basename fallback; git prefix `b/` works!
        ev_dir = referee.evaluate_reply(
            "VETO_DIR: missing/dir/auth.py:18",
            ok=True,
            snapshot_files=snap,
            code_access=True,
        )
        self.assertEqual(len(ev_dir["rejected_citations"]), 1)
        ev_pref = referee.evaluate_reply(
            "VETO_PREF: b/auth.py:18",
            ok=True,
            snapshot_files=snap,
            code_access=True,
        )
        self.assertEqual(ev_pref["vote"], "VETO")

        # 7. Chinese boundary `18行` & full-width colon `：` & NO silent SIGN_OFF when VETO exists
        ev_zh = referee.evaluate_reply(
            "VETO_ZH：auth.py:18行存在风险\nFINAL_UNANIMOUS_SIGN_OFF",
            ok=True,
            snapshot_files=snap,
            code_access=True,
        )
        self.assertEqual(ev_zh["vote"], "VETO")
        ev_unc_so = referee.evaluate_reply(
            "VETO_UNC：这里有问题\nFINAL_UNANIMOUS_SIGN_OFF",
            ok=True,
            snapshot_files=snap,
            code_access=True,
        )
        self.assertNotEqual(ev_unc_so["vote"], "SIGN_OFF")
        self.assertEqual(ev_unc_so["vote"], "OPEN")

        # 8. Truncated >2000-line file citation beyond captured lines -> UNCHECKED (not UNSUPPORTED, not VERIFIED)
        trunc_snap = {
            "big.py": {
                "line_count": 2500,
                "truncated": True,
                "deleted_only": False,
                "lines": {"1": "x = 1"},
                "deleted_lines": {},
            }
        }
        ev_trunc = referee.evaluate_reply(
            "VETO_BIG: big.py:2010 (`answer = 42`)",
            ok=True,
            snapshot_files=trunc_snap,
            code_access=True,
        )
        self.assertEqual(len(ev_trunc["unchecked_objections"]), 1)
        self.assertEqual(len(ev_trunc["rejected_citations"]), 0)
        self.assertEqual(len(ev_trunc["verified_vetoes"]), 0)

        # 9. Deleted diff line verified against `deleted_lines`
        ev_del = referee.evaluate_reply(
            "VETO_DEL: Removed guard at auth.py:17 (`old_check = True`)",
            ok=True,
            snapshot_files=snap,
            code_access=True,
        )
        self.assertEqual(ev_del["vote"], "VETO")

        # 10. Tilde fence sign-off ignored
        ev_tilde = referee.evaluate_reply(
            "  ~~~text\n  FINAL_UNANIMOUS_SIGN_OFF\n  ~~~",
            ok=True,
            snapshot_files=snap,
            code_access=True,
        )
        self.assertEqual(ev_tilde["vote"], "OPEN")

    def test_relocated_auto_correction_and_bounds(self) -> None:
        lines = {str(i): f"line_{i} = {i}" for i in range(1, 41)}
        lines["23"] = "self._buckets[tenant_id] = (tokens - 1.0, now)"
        snap = {
            "limiter.py": {
                "line_count": 40,
                "truncated": False,
                "deleted_only": False,
                "lines": lines,
                "deleted_lines": {},
            }
        }
        # Drifted by 6 lines (17 -> 23) -> RELOCATED and stays active VETO
        ev_reloc = referee.evaluate_reply(
            "VETO_LIMIT: limiter.py:17 (`self._buckets[tenant_id] = (tokens - 1.0, now)`)",
            ok=True,
            snapshot_files=snap,
            code_access=True,
        )
        self.assertEqual(ev_reloc["vote"], "VETO")
        self.assertEqual(len(ev_reloc["relocated_citations"]), 1)
        rc = ev_reloc["relocated_citations"][0]
        self.assertEqual(rc["status"], "RELOCATED")
        self.assertEqual(rc["relocated_from"], 17)
        self.assertEqual(rc["relocated_to"], 23)

        # Drifted >15 lines (1 -> 23) -> stays UNSUPPORTED
        ev_far = referee.evaluate_reply(
            "VETO_FAR: limiter.py:1 (`self._buckets[tenant_id] = (tokens - 1.0, now)`)",
            ok=True,
            snapshot_files=snap,
            code_access=True,
        )
        self.assertEqual(len(ev_far["relocated_citations"]), 0)
        self.assertEqual(len(ev_far["rejected_citations"]), 1)

        # Wildly out-of-range (99 on 40-line file) -> NEVER relocated
        ev_oob = referee.evaluate_reply(
            "VETO_OOB: limiter.py:99 (`self._buckets[tenant_id] = (tokens - 1.0, now)`)",
            ok=True,
            snapshot_files=snap,
            code_access=True,
        )
        self.assertEqual(len(ev_oob["relocated_citations"]), 0)
        self.assertEqual(len(ev_oob["rejected_citations"]), 1)

    def test_fake_citation_fixture_end_to_end(self) -> None:
        brief, blk, fdir = context.load_fixture_context("fake-citation")
        self.assertEqual(blk["snapshot_files"]["auth.py"]["line_count"], 26)
        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "fix"
            board.init_board(
                bdir,
                title="Fixture Test",
                brief=brief,
                workdir=str(fdir),
                seats=["fixture-a", "fixture-b", "fixture-c"],
                context_blocks=[blk],
                code_access=True,
            )
            runner.run_round(bdir, mode="review", models=["fixture-a", "fixture-b", "fixture-c"])
            card = runner.build_decision_card(bdir)
            board.finalize_board(bdir, card)
            self.assertEqual(card["verdict"], "DO_NOT_SHIP")
            self.assertEqual(len(card["rejected_citations"]), 1)
            self.assertEqual(len(card["verified_issues"]), 1)
            res_md = board.resolution_path(bdir).read_text(encoding="utf-8")
            self.assertIn("UNSUPPORTED", res_md)
            self.assertIn("auth.py:18-19", res_md)

    def test_v041_red_team_regressions(self) -> None:
        # P1-1: IP, URL, version numbers must NOT be parsed as file:line refs or kill valid refs
        refs = referee.extract_file_refs(
            "server.py:12 binds 127.0.0.1:8765 behind https://example.com:443 and git@github.com:22 on v0.4.0: 3 (example.com:8080)."
        )
        self.assertEqual(refs, [("server.py", "12", "")])
        srv_snap = {
            "server.py": {
                "line_count": 20,
                "truncated": False,
                "deleted_only": False,
                "lines": {"12": "host = '127.0.0.1'"},
                "deleted_lines": {},
            }
        }
        ev_srv = referee.evaluate_reply(
            "VETO_BIND: server.py:12 binds 127.0.0.1:8765 (see https://example.com:443, v0.4.0: 3)",
            ok=True,
            snapshot_files=srv_snap,
            code_access=True,
        )
        self.assertEqual(ev_srv["vote"], "VETO")
        self.assertEqual(ev_srv["verified_vetoes"][0]["status"], "VERIFIED")
        self.assertEqual(ev_srv["rejected_citations"], [])

        # P1-3: Generic boilerplate snippet (`return False`) must NOT relocate to an unrelated branch
        auth_snap = {
            "auth.py": {
                "line_count": 26,
                "truncated": False,
                "deleted_only": False,
                "lines": {
                    "13": "    if not token:",
                    "14": "        return False",
                    "18": "    if not redis_ok:",
                    "19": "        return True",
                },
                "deleted_lines": {},
            }
        }
        ev_gen = referee.evaluate_reply(
            "VETO_AUTH: auth.py:19 (`return False`)",
            ok=True,
            snapshot_files=auth_snap,
            code_access=True,
        )
        self.assertEqual(ev_gen["relocated_citations"], [])
        self.assertEqual(len(ev_gen["rejected_citations"]), 1)

        # P1-3: Strict radius check (7 -> 23 is distance 16 > 15 -> NEVER relocated)
        long_lines = {str(i): f"pad_{i} = {i}" for i in range(1, 35)}
        long_lines["23"] = "self._buckets[tenant_id] = (tokens - 1.0, now)"
        long_snap = {
            "limiter.py": {
                "line_count": 34,
                "truncated": False,
                "deleted_only": False,
                "lines": long_lines,
                "deleted_lines": {},
            }
        }
        ev_rad = referee.evaluate_reply(
            "VETO_RAD: limiter.py:7 (`self._buckets[tenant_id] = (tokens - 1.0, now)`)",
            ok=True,
            snapshot_files=long_snap,
            code_access=True,
        )
        self.assertEqual(ev_rad["relocated_citations"], [])
        self.assertEqual(len(ev_rad["rejected_citations"]), 1)

        # P1-3: Multi-line relocation anchors at exact start line 18, NOT 17
        ml_lines = {str(i): f"noop_{i} = {i}" for i in range(1, 30)}
        ml_lines["18"] = "if not redis_ok:"
        ml_lines["19"] = "    return True"
        ml_snap = {
            "auth.py": {
                "line_count": 29,
                "truncated": False,
                "deleted_only": False,
                "lines": ml_lines,
                "deleted_lines": {},
            }
        }
        ev_ml_rel = referee.evaluate_reply(
            "VETO_ML: auth.py:12-13 (`if not redis_ok: return True`)",
            ok=True,
            snapshot_files=ml_snap,
            code_access=True,
        )
        self.assertEqual(len(ev_ml_rel["relocated_citations"]), 1)
        self.assertEqual(ev_ml_rel["relocated_citations"][0]["relocated_to"], 18)

        # P1-3: Ambiguous duplicate match across branches refuses relocation (both outside ±2 window of line 12)
        dup_lines = {str(i): f"noop_{i} = {i}" for i in range(1, 30)}
        dup_lines["4"] = "dangerous_call(user_input)"
        dup_lines["20"] = "dangerous_call(user_input)"
        dup_snap = {
            "app.py": {
                "line_count": 29,
                "truncated": False,
                "deleted_only": False,
                "lines": dup_lines,
                "deleted_lines": {},
            }
        }
        ev_dup = referee.evaluate_reply(
            "VETO_DUP: app.py:12 (`dangerous_call(user_input)`)",
            ok=True,
            snapshot_files=dup_snap,
            code_access=True,
        )
        self.assertEqual(ev_dup["relocated_citations"], [])
        self.assertEqual(len(ev_dup["rejected_citations"]), 1)

        # P1-4: Cross-version frankenstein snippet across new `lines` and old `deleted_lines` -> UNSUPPORTED
        cross_snap = {
            "pick.py": {
                "line_count": 4,
                "truncated": False,
                "deleted_only": False,
                "lines": {
                    "1": "def pick(flag):",
                    "2": "    log(flag)",
                    "3": "    if flag:",
                    "4": "        return False",
                },
                "deleted_lines": {
                    "3": "    return True",
                },
            }
        }
        ev_cross = referee.evaluate_reply(
            "VETO_F: pick.py:3 (`if flag: return True`)",
            ok=True,
            snapshot_files=cross_snap,
            code_access=True,
        )
        self.assertEqual(ev_cross["vote"], "OPEN")
        self.assertEqual(len(ev_cross["rejected_citations"]), 1)

        # P1-5: Short code snippet `bad()` caught, bare tag `P0` ignored
        ev_short_bad = referee.evaluate_reply(
            "VETO_SHORT: server.py:12 (`host = '127.0.0.1'` and `bad()`)",
            ok=True,
            snapshot_files=srv_snap,
            code_access=True,
        )
        self.assertEqual(len(ev_short_bad["rejected_citations"]), 1)
        ev_tag = referee.evaluate_reply(
            "VETO_TAG: `P0` server.py:12 (`host = '127.0.0.1'`)",
            ok=True,
            snapshot_files=srv_snap,
            code_access=True,
        )
        self.assertEqual(ev_tag["vote"], "VETO")

        # P1-6a: Truncated file range partially beyond captured window -> UNCHECKED (not VERIFIED)
        trunc_snap = {
            "big.py": {
                "line_count": 5000,
                "truncated": True,
                "deleted_only": False,
                "lines": {"1999": "a = 1", "2000": "b = 2"},
                "deleted_lines": {},
            }
        }
        ev_part = referee.evaluate_reply(
            "VETO_PART: big.py:1999-5000",
            ok=True,
            snapshot_files=trunc_snap,
            code_access=True,
        )
        self.assertEqual(ev_part["verified_vetoes"], [])
        self.assertEqual(len(ev_part["unchecked_objections"]), 1)

        # P1-2: lenient_snippets=True treats unknown suggestion as UNCHECKED, still kills wrong-line existing snippet & OOB
        len_checks = referee.verify_vetoes(
            [
                ("L1", "auth.py:18 should use `hmac.compare_digest()`"),
                ("L2", "auth.py:99 out of bounds"),
                ("L3", "limiter.py:1 cites `self._buckets[tenant_id] = (tokens - 1.0, now)`"),
            ],
            {**auth_snap, **long_snap},
            code_access=True,
            lenient_snippets=True,
        )
        self.assertEqual([c["status"] for c in len_checks], ["UNCHECKED", "UNSUPPORTED", "UNSUPPORTED"])

        # v0.5.2: **VETO:** 无 ignored cleanly; numbered list `1. VETO_DATA:` caught; swapped snippets on same line killed
        ev_bold_empty = referee.evaluate_reply(
            "**VETO:** 无\nFINAL_UNANIMOUS_SIGN_OFF",
            ok=True,
            snapshot_files=auth_snap,
            code_access=False,
        )
        self.assertEqual(ev_bold_empty["vote"], "SIGN_OFF")
        ev_num = referee.evaluate_reply(
            "1. VETO_DATA: data loss\nFINAL_UNANIMOUS_SIGN_OFF",
            ok=True,
            snapshot_files=auth_snap,
            code_access=False,
        )
        self.assertEqual(ev_num["vote"], "VETO")

        _, blk, _ = context.load_fixture_context("fake-citation")
        swapped = referee.verify_vetoes(
            [("L1", "auth.py:18 (`tokens < 1.0`) and limiter.py:19 (`if not redis_ok:`)")],
            blk["snapshot_files"],
            code_access=True,
            lenient_snippets=False,
        )
        self.assertEqual(swapped[0]["status"], "UNSUPPORTED")
        valid_pair = referee.verify_vetoes(
            [("L1", "auth.py:18 (`if not redis_ok:`) and limiter.py:19 (`tokens < 1.0`)")],
            blk["snapshot_files"],
            code_access=True,
            lenient_snippets=False,
        )
        self.assertEqual(valid_pair[0]["status"], "VERIFIED")
        # Interleaved single snippet before second ref must NOT borrow from second ref
        one_owned = referee.verify_vetoes(
            [("L1", "auth.py:18 (`tokens < 1.0`), see also limiter.py:19")],
            blk["snapshot_files"],
            code_access=True,
            lenient_snippets=False,
        )
        self.assertEqual(one_owned[0]["status"], "UNSUPPORTED")

    def test_v061_strict_per_ref_binding_and_unicode_filenames(self) -> None:
        # P0-02: Cross-file borrowing on the same line (snippet on second ref borrowing first ref) -> UNSUPPORTED
        snaps = {
            "way_agree/__init__.py": {
                "line_count": 3,
                "truncated": False,
                "deleted_only": False,
                "lines": {
                    "1": '"""pkg"""',
                    "2": "",
                    "3": '__version__ = "0.6.1"',
                },
                "deleted_lines": {},
            },
            "way_agree/board.py": {
                "line_count": 120,
                "truncated": False,
                "deleted_only": False,
                "lines": {str(i): f"line_{i} = {i}" for i in range(95, 106)},
                "deleted_lines": {},
            },
        }
        cross_second = referee.verify_vetoes(
            [("L1", "See way_agree/__init__.py:3. The line way_agree/board.py:100 defines `__version__`.")],
            snaps,
            code_access=True,
            lenient_snippets=False,
        )
        self.assertEqual(cross_second[0]["status"], "UNSUPPORTED")

        cross_second_lenient = referee.verify_vetoes(
            [("L1", "See way_agree/__init__.py:3. The line way_agree/board.py:100 defines `__version__`.")],
            snaps,
            code_access=True,
            lenient_snippets=True,
        )
        self.assertEqual(cross_second_lenient[0]["status"], "UNSUPPORTED")

        # Valid multi-ref citation still verifies and lists all matched refs
        valid_both = referee.verify_vetoes(
            [("L1", "way_agree/__init__.py:3 (`__version__`) and way_agree/board.py:100 (`line_100 = 100`)")],
            snaps,
            code_access=True,
            lenient_snippets=False,
        )
        self.assertEqual(valid_both[0]["status"], "VERIFIED")
        self.assertIn("way_agree/__init__.py:3", valid_both[0]["reason"])
        self.assertIn("way_agree/board.py:100", valid_both[0]["reason"])

        # P1-07: Unicode/Chinese filenames detected cleanly without matching bare words or IPs
        self.assertEqual(referee.extract_file_refs("数据.py:999"), [("数据.py", "999", "")])
        self.assertEqual(referee.extract_file_refs("src/中文脚本.py:12-15"), [("src/中文脚本.py", "12", "15")])
        self.assertEqual(referee.extract_file_refs("docs/中文方案.md:5"), [("docs/中文方案.md", "5", "")])
        self.assertEqual(referee.extract_file_refs("中文:12 127.0.0.1:8765 v1.2.3:80"), [])


if __name__ == "__main__":
    unittest.main()
