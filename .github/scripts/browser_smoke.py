"""Headless Chromium UI smoke test for WayAgree (CI only, zero runtime dependency)."""

from __future__ import annotations

import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

from way_agree import cli, server


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="wayagree_browser_") as tmp:
        bdir = Path(tmp)
        rc = cli.main(["ask", "--demo", "--board-dir", str(bdir)])
        assert rc == 3, f"Expected exit code 3 from pricing demo decision, got {rc}"

        srv, url = server.start_server_background(bdir, port=0, open_browser=False)
        parsed = urlsplit(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"

        page_errors: list[str] = []
        console_errors: list[str] = []
        http_errors: list[str] = []

        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="en-US")
                context.grant_permissions(["clipboard-read", "clipboard-write"], origin=origin)
                page = context.new_page()

                page.on("pageerror", lambda err: page_errors.append(str(err)))
                page.on(
                    "console",
                    lambda msg: console_errors.append(msg.text) if msg.type == "error" else None,
                )
                page.on(
                    "response",
                    lambda resp: http_errors.append(f"{resp.status} {resp.url}") if resp.status >= 400 else None,
                )

                page.goto(url, wait_until="domcontentloaded", timeout=15000)
                page.wait_for_selector("#decision-panel:not(.hidden)", timeout=10000)
                page.wait_for_function(
                    "() => (document.getElementById('dc-headline')?.textContent || '').trim().length > 0",
                    timeout=10000,
                )

                dc_index_en_init = page.locator("#dc-index").inner_text().strip()
                dc_verdict_en = page.locator("#dc-verdict").inner_text().strip()
                handoff_en_init = page.locator("#lbl-handoff-title").inner_text().strip()
                assert dc_index_en_init == "Verdict", f"Unexpected initial EN dc-index: {dc_index_en_init!r}"
                assert dc_verdict_en == "Your call", f"Unexpected initial EN dc-verdict: {dc_verdict_en!r}"
                assert handoff_en_init == "Handoff brief", f"Unexpected initial EN handoff title: {handoff_en_init!r}"

                roster_count = page.locator("#roster .roster-row").count()
                assert roster_count == 3, f"Expected 3 roster rows, got {roster_count}"

                entry_count = page.locator("#rounds-container article.entry").count()
                assert entry_count >= 3, f"Expected >=3 round entries, got {entry_count}"

                # Switch to Chinese and verify live i18n update
                page.locator('#lang-toggle button[data-lang="zh"]').click()
                dc_index_zh = page.locator("#dc-index").inner_text().strip()
                dc_verdict_zh = page.locator("#dc-verdict").inner_text().strip()
                handoff_zh = page.locator("#lbl-handoff-title").inner_text().strip()
                brief_summary_zh = page.locator("#lbl-brief-summary").inner_text().strip()
                assert dc_index_zh == "裁决结论", f"Unexpected ZH dc-index: {dc_index_zh!r}"
                assert dc_verdict_zh == "需你拍板", f"Unexpected ZH dc-verdict: {dc_verdict_zh!r}"
                assert handoff_zh == "交接摘要", f"Unexpected ZH handoff title: {handoff_zh!r}"
                assert brief_summary_zh == "讨论背景与附件范围", f"Unexpected ZH brief summary: {brief_summary_zh!r}"

                # Switch back to English
                page.locator('#lang-toggle button[data-lang="en"]').click()
                dc_index_back = page.locator("#dc-index").inner_text().strip()
                assert dc_index_back == "Verdict", f"Unexpected restored EN dc-index: {dc_index_back!r}"

                # Expand AGENT_BRIEF drawer and test clipboard copy
                page.locator("#handoff-details summary").click()
                brief_text = page.locator("#agent-brief-text").inner_text()
                assert "WAYAGREE_HANDOFF" in brief_text, f"Missing WAYAGREE_HANDOFF in brief: {brief_text!r}"

                page.locator("#btn-copy-brief").click()
                page.wait_for_timeout(150)
                copied = page.evaluate("() => navigator.clipboard.readText()")
                assert "WAYAGREE_HANDOFF" in copied, f"Clipboard missing WAYAGREE_HANDOFF: {copied!r}"

                # Expand brief & scope disclosure
                page.locator("#brief-details summary").click()
                brief_body = page.locator("#brief-body")
                assert brief_body.is_visible(), "Expected #brief-body to be visible after toggle"
                assert brief_body.inner_text().strip(), "Expected #brief-body to be non-empty"

                overflow_probe_js = """() => {
                  const sw = document.documentElement.scrollWidth;
                  const iw = window.innerWidth;
                  const offenders = [];
                  if (sw > iw + 2) {
                    for (const el of document.querySelectorAll('*')) {
                      const r = el.getBoundingClientRect();
                      if (r.right > iw + 2) {
                        const cls = typeof el.className === 'string' ? el.className.trim().replace(/\\s+/g, '.') : '';
                        offenders.push(`${el.tagName.toLowerCase()}${el.id ? '#' + el.id : ''}${cls ? '.' + cls : ''}(right=${Math.round(r.right)})`);
                        if (offenders.length >= 8) break;
                      }
                    }
                  }
                  return { ok: sw <= iw + 2, sw, iw, offenders };
                }"""

                # Desktop horizontal overflow check (1440x900)
                d_res = page.evaluate(overflow_probe_js)
                assert d_res["ok"], f"Horizontal overflow at 1440x900: scrollWidth={d_res['sw']} innerWidth={d_res['iw']} offenders={d_res['offenders']}"

                # Mobile horizontal overflow check (390x844)
                page.set_viewport_size({"width": 390, "height": 844})
                page.wait_for_timeout(200)
                m_res = page.evaluate(overflow_probe_js)
                assert m_res["ok"], f"Horizontal overflow at 390x844: scrollWidth={m_res['sw']} innerWidth={m_res['iw']} offenders={m_res['offenders']}"

                assert not page_errors, f"Page errors: {page_errors}"
                assert not console_errors, f"Console errors: {console_errors}"
                assert not http_errors, f"HTTP errors: {http_errors}"

                browser.close()
        finally:
            srv.shutdown()
            srv.server_close()

    print("BROWSER_UI_E2E_OK")


if __name__ == "__main__":
    main()
