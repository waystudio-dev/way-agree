"""Honest bilingual token estimation and API-equivalent USD accounting."""

from __future__ import annotations

import math
import os
import re
from typing import Any, Dict

CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\u3000-\u303f\uff00-\uffef]")

DEFAULT_REF_USD_PER_1M = 3.0


def get_reference_rate_usd_per_1m() -> float:
    raw = os.environ.get("WAY_AGREE_REF_USD_PER_1M", "").strip()
    if raw:
        try:
            val = float(raw)
            if val >= 0:
                return val
        except ValueError:
            pass
    return DEFAULT_REF_USD_PER_1M


def estimate_tokens(text: str) -> int:
    """Estimate tokens for mixed CJK/Latin text: ceil(CJK/1.5 + other/4.0)."""
    if not text:
        return 0
    cjk = len(CJK_RE.findall(text))
    non_cjk = len(text) - cjk
    return int(math.ceil((cjk / 1.5) + (non_cjk / 4.0)))


def format_usd_headline(usd: float) -> str:
    if usd == 0:
        return "$0.00"
    if 0 < usd < 0.01:
        return "< $0.01"
    if -0.01 < usd < 0:
        return "> -$0.01"
    return f"-${abs(usd):.2f}" if usd < 0 else f"${usd:.2f}"


def empty_metrics() -> Dict[str, Any]:
    rate = get_reference_rate_usd_per_1m()
    return {
        "actual_chars": 0,
        "baseline_chars": 0,
        "saved_chars": 0,
        "actual_tokens_est": 0,
        "baseline_tokens_est": 0,
        "saved_tokens_est": 0,
        "saved_pct": 0.0,
        "api_cost_saved_usd": 0.0,
        "headline_usd": "$0.00",
        "ref_usd_per_1m": rate,
        "resumed_calls": 0,
        "resumable_round2_calls": 0,
        "total_calls": 0,
        "attempted_calls": 0,
        "usage_reported_calls": 0,
        "total_input_tokens": 0,
        "total_cache_read_tokens": 0,
        "total_output_tokens": 0,
        "formula_note": (
            f"Tokens estimated as ceil(CJK/1.5 + other/4.0); "
            f"saved_pct is token-based; ref API equivalent uses ${rate:.2f}/1M input tokens "
            "(extra API spend on your existing CLI subscriptions is $0)."
        ),
    }


def compute_metrics(state: Dict[str, Any]) -> Dict[str, Any]:
    """Aggregate honest metrics across ALL calls (retries, fallbacks, chair).

    Calls with `attempts == 0` or `sent_chars == 0` contribute ZERO baseline so
    missing/unspawned CLIs never register fake +100% savings.
    """
    rate = get_reference_rate_usd_per_1m()
    actual_chars = 0
    baseline_chars = 0
    actual_tokens_est = 0
    baseline_tokens_est = 0
    resumed_calls = 0
    resumable_round2_calls = 0
    total_calls = 0
    attempted_calls = 0
    usage_reported_calls = 0
    total_input_tokens = 0
    total_cache_read_tokens = 0
    total_output_tokens = 0

    for call in state.get("call_log", []):
        if not isinstance(call, dict):
            continue
        total_calls += 1
        attempts = int(call.get("attempts") or 0)
        ac = int(call.get("sent_chars") or 0)
        at = int(call.get("actual_tokens_est") or 0)

        # CRITICAL: unspawned or zero-byte calls MUST have 0 baseline.
        if attempts <= 0 or ac <= 0:
            bc = 0
            bt = 0
        else:
            attempted_calls += 1
            bc = int(call.get("baseline_chars") or 0)
            bt = int(call.get("baseline_tokens_est") or 0)

        actual_chars += ac
        baseline_chars += bc
        actual_tokens_est += at
        baseline_tokens_est += bt

        if int(call.get("round") or 0) > 1 and call.get("supports_resume") and attempts > 0:
            resumable_round2_calls += 1
        if call.get("resumed"):
            resumed_calls += 1

        usage = call.get("usage") or {}
        if isinstance(usage, dict) and any(
            isinstance(usage.get(k), (int, float)) and usage.get(k) > 0
            for k in ("input_tokens", "cache_read_tokens", "output_tokens")
        ):
            usage_reported_calls += 1
            total_input_tokens += int(usage.get("input_tokens") or 0)
            total_cache_read_tokens += int(usage.get("cache_read_tokens") or 0)
            total_output_tokens += int(usage.get("output_tokens") or 0)

    # Signed values: never clamp negative savings to 0.
    saved_chars = baseline_chars - actual_chars
    saved_tokens_est = baseline_tokens_est - actual_tokens_est
    saved_pct = round((saved_tokens_est / baseline_tokens_est) * 100.0, 1) if baseline_tokens_est > 0 else 0.0
    api_cost_saved_usd = round((saved_tokens_est / 1_000_000.0) * rate, 4)

    return {
        "actual_chars": actual_chars,
        "baseline_chars": baseline_chars,
        "saved_chars": saved_chars,
        "actual_tokens_est": actual_tokens_est,
        "baseline_tokens_est": baseline_tokens_est,
        "saved_tokens_est": saved_tokens_est,
        "saved_pct": saved_pct,
        "api_cost_saved_usd": api_cost_saved_usd,
        "headline_usd": format_usd_headline(api_cost_saved_usd),
        "ref_usd_per_1m": rate,
        "resumed_calls": resumed_calls,
        "resumable_round2_calls": resumable_round2_calls,
        "total_calls": total_calls,
        "attempted_calls": attempted_calls,
        "usage_reported_calls": usage_reported_calls,
        "total_input_tokens": total_input_tokens,
        "total_cache_read_tokens": total_cache_read_tokens,
        "total_output_tokens": total_output_tokens,
        "formula_note": (
            f"Tokens estimated as ceil(CJK/1.5 + other/4.0); "
            f"saved_pct is token-based; ref API equivalent uses ${rate:.2f}/1M input tokens "
            "(extra API spend on your existing CLI subscriptions is $0)."
        ),
    }
