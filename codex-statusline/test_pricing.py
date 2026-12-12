"""Offline regression tests. Run python3 -B -m unittest in codex-statusline."""
import io
import json
import os
import sqlite3
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import pricing
import statusline
from usage import History

# The synthetic model deliberately has different cache-write and long rates.
TABLE = """Prices per 1M tokens.
### Standard pricing data
| Model | Short context input | Short context output | Short context cached input | Short context 30m write | Short context 12h write | Long context input | Long context output | Long context cached input | Long context 30m write | Long context 12h write |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| gpt-test | $3 | $12 | $0.25 | $4 | $8 | $7 | $19 | $0.75 | $9 | $18 |

### Fast pricing data
| gpt-fast-only | $6 | $24 | $0.5 | $8 | $16 | $14 | $38 | $1.5 | $18 | $36 |
Short context: ≤272K input tokens. Long context: >272K input tokens.
"""
PRICES = {"gpt-test": [[3, .25, 4, 12], [7, .75, 9, 19]]}
SID = "12345678-1234-1234-1234-123456789abc"


def response(text=TABLE):
    stream = io.BytesIO(text.encode())
    stream.geturl = lambda: pricing.URL
    return stream


class PricingTests(unittest.TestCase):
    def test_astra_and_snapshot_boundary(self):
        usage = dict(input_tokens=272000, cached_input_tokens=100000,
                     cache_write_input_tokens=10000, output_tokens=10000,
                     reasoning_output_tokens=5000)
        for name in ("gpt-6.2-astra", "gpt-6.3-astra", "gpt-6.3-astra-2026-12-12"):
            self.assertAlmostEqual(pricing.estimate(name, usage), 1.836)
            self.assertAlmostEqual(pricing.estimate(name, dict(usage, input_tokens=272001)), 3.472016)
        self.assertIsNone(pricing.estimate("gpt-99-astra", usage))
        self.assertIsNone(pricing.estimate("gpt-6.3-astra", {}))

    def test_only_standard_prices_and_explicit_long_rates(self):
        rates = pricing.parse_standard(TABLE)
        self.assertEqual(rates, PRICES)
        usage = dict(input_tokens=300000, cached_input_tokens=100000,
                     cache_write_input_tokens=100000, output_tokens=100000)
        self.assertAlmostEqual(pricing.estimate("gpt-test", usage, rates), 3.575)

    def test_reject_changed_schema_and_invalid_prices(self):
        for original, invalid in (("### Standard", "### Batch"), ("272K", "512K"),
                                  ("Short context input", "Short context output"),
                                  ("$0.25", "-"), ("$9", "$0"), ("$3", "$NaN")):
            with self.subTest(change=invalid):
                self.assertEqual(pricing.parse_standard(TABLE.replace(original, invalid)), {})

    def test_offline_retry_and_empty_lookup(self):
        with tempfile.TemporaryDirectory() as folder, patch("pricing.urlopen", side_effect=TimeoutError) as get:
            catalog = pricing.Catalog(Path(folder))
            with patch.dict(os.environ, CODEX_STATUSLINE_OFFLINE="1"):
                self.assertFalse(catalog.update(["gpt-test"]))
            with patch.dict(os.environ, CODEX_STATUSLINE_OFFLINE="0"):
                self.assertFalse(catalog.update([]))
                get.assert_not_called()
                self.assertFalse(catalog.update(["gpt-test"]))
                self.assertFalse(catalog.update(["gpt-test"]))
                get.assert_called_once_with(pricing.URL, timeout=5)
            self.assertFalse(catalog.cache.exists())


class HistoryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = self.root / "rollout.jsonl"
        self.now = int(time.time())
        with sqlite3.connect(self.root / "state_5.sqlite") as db:
            db.execute("CREATE TABLE threads (id TEXT, rollout_path TEXT, updated_at INTEGER)")
            db.execute("INSERT INTO threads VALUES (?,?,?)", (SID, str(self.path), int(self.now)))
        self.history = History(self.root)
        self.history.catalog.local = self.root / "rates.json"
        self.append("session_meta", {"id": SID, "creator_user_id": "test"})
        self.append("token_usage_record", dict(model="gpt-test", response_id="one",
                                               usage=dict(input_tokens=100000, output_tokens=0)))

    def append(self, kind, payload):
        stamp = datetime.fromtimestamp(self.now, timezone.utc).isoformat()
        with self.path.open("a") as stream:
            print(json.dumps(dict(type=kind, timestamp=stamp, payload=payload), separators=(",", ":")), file=stream)

    def summary(self):
        return self.history.refresh(SID, self.now)

    def test_hint_then_automatic_repricing_and_restart(self):
        first = self.summary()
        self.assertEqual(first.cost, "—")
        self.assertEqual(first.missing, ("gpt-test",))
        with patch.object(statusline.HISTORY, "get", return_value=first):
            view = statusline.render({"thread": {"id": SID}, "app": {"cli_version": "0.177.4"}})
            self.assertIn("добавь gpt-test в rates.json", json.dumps(view, ensure_ascii=False))
        other = pricing.Catalog(self.root)
        other.local = self.root / "rates.json"
        self.assertNotIn("gpt-test", other.rates())
        with patch("pricing.urlopen", return_value=response()), patch.dict(os.environ, CODEX_STATUSLINE_OFFLINE="0"):
            self.assertTrue(self.history.catalog.update(first.missing))
        self.assertEqual(other.rates()["gpt-test"], PRICES["gpt-test"])
        result = self.summary()
        self.assertEqual((result.cost, result.day, result.week), ("≈$0.30",) * 3)
        self.assertEqual(result.missing, ())
        self.history = History(self.root)
        self.history.catalog.local = self.root / "rates.json"
        self.assertEqual(self.summary(), result)

    def test_changed_page_keeps_known_totals_and_hint(self):
        self.append("token_usage_record", dict(model="gpt-6.3-astra", response_id="two",
                                               usage=dict(input_tokens=100000, output_tokens=0)))
        before = self.summary()
        with patch("pricing.urlopen", return_value=response("<html>maintenance</html>")), \
                patch.dict(os.environ, CODEX_STATUSLINE_OFFLINE="0"):
            self.assertFalse(self.history.catalog.update(before.missing))
        self.assertEqual(self.summary(), before)
        self.assertEqual(before.missing, ("gpt-test",))
        self.assertEqual(before.week, "≥$0.80")

    def test_mixed_history_and_live_local_fix(self):
        self.append("token_usage_record", dict(model="gpt-6.3-astra", response_id="two",
                                               usage=dict(input_tokens=100000, output_tokens=0)))
        self.assertEqual(self.summary().cost, "≥$0.80")
        path = self.history.catalog.local
        path.write_text(json.dumps(PRICES))
        self.assertEqual(self.summary().cost, "≈$1.10")
        for invalid in ("{", '{"gpt-test": [1,2,3]}', '{"gpt-test": [[1,2,3,4],[1,2,3,1e999]]}'):
            path.write_text(invalid)
            self.assertEqual(self.summary().cost, "≈$1.10")
        path.unlink()
        self.assertEqual(self.summary().cost, "≥$0.80")


if __name__ == "__main__":
    unittest.main()
