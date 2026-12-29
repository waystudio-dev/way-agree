# Sample AI Code Review (Mixed True, Drifted, and Hallucinated Citations)

- High risk: auth.py:18-19 fails open during Redis outage (`if not redis_ok: return True`).
- Medium risk: limiter.py:17 deducts tokens (`self._buckets[tenant_id] = (tokens - 1.0, now)`) without a per-IP ceiling.
- Critical: SQL injection found at auth.py:99 (`cursor.execute(f"SELECT {user}")`).
