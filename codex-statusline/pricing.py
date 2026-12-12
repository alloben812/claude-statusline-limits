"""Standard text rates in USD per million tokens. No session data leaves Codex."""
import json
import os
import re
import tempfile
import time
from http.client import HTTPException
from pathlib import Path
from urllib.request import urlopen

URL = "https://developers.openai.com/api/docs/pricing.md"
MODEL = re.compile(r"[a-z0-9][a-z0-9._-]{0,95}")
MAX_BYTES = 1024 * 1024


def standard(incoming, hit, outgoing):
    # Built-in models share the same write and long-context multipliers.
    return [[incoming, hit, incoming * 1.25, outgoing],
            [incoming * 2, hit * 2, incoming * 2.5, outgoing * 1.5]]


RATES = {
    "gpt-6.3-astra": standard(8, .4, 40),
    "gpt-6.2-astra": standard(8, .4, 40), "gpt-6.2-sol": standard(2, .1, 10),
    "gpt-6-astra": standard(10, 1, 50), "gpt-6.1-sol": standard(2, .1, 10),
    "gpt-6.1-terra": standard(1, .05, 5), "gpt-6-luna": standard(.1, .01, .5),
    "gpt-6-sol": standard(2, .2, 10), "gpt-5.6-sol": standard(5, .5, 30),
    "gpt-5.6-terra": standard(2, .2, 12), "gpt-5.6-luna": standard(.2, .02, 1.2),
}


def model_id(model):
    return re.sub(r"-\d{4}-\d\d-\d\d$", "", model or "")


def estimate(model, usage, rates=RATES):
    prices = rates.get(model_id(model))
    if not prices or usage.get("input_tokens") is None or usage.get("output_tokens") is None:
        return None
    total = usage["input_tokens"]
    cached = min(total, usage.get("cached_input_tokens") or 0)
    written = min(total - cached, usage.get("cache_write_input_tokens") or 0)
    # Codex reports a single write count. Use the 30-minute price.
    incoming, hit, write, outgoing = prices[1 if total > 272000 else 0]
    inputs = (total - cached - written) * incoming + cached * hit + written * write
    outputs = usage["output_tokens"] * outgoing  # includes reasoning tokens
    return (inputs + outputs) / 1_000_000


def valid(prices):
    return (isinstance(prices, list) and len(prices) == 2 and
            all(isinstance(row, list) and len(row) == 4 and
                all(type(n) in (int, float) and 0 < n < 1_000_000 for n in row)
                for row in prices))


def parse_standard(markdown):
    """Accept only the documented Standard table, never Fast, Batch or adjacent tables."""
    if "Prices per 1M tokens." not in markdown or "Long context: >272K input tokens." not in markdown:
        return {}
    rows = markdown.splitlines()
    if rows.count("### Standard pricing data") != 1:
        return {}
    table = rows[rows.index("### Standard pricing data") + 1:]
    header = ["Model"] + [f"{size} context {key}" for size in ("Short", "Long")
                         for key in ("input", "output", "cached input", "30m write", "12h write")]

    def cells(line):
        return [cell.strip() for cell in line.strip().strip("|").split("|")]

    if len(table) < 3 or cells(table[0]) != header or cells(table[1]) != ["---"] * len(header):
        return {}
    result = {}
    for line in table[2:]:
        fields = cells(line)
        if len(fields) != len(header) or fields[0] == "Model":
            break
        name = fields[0]
        if not MODEL.fullmatch(name):
            continue
        if name in result:
            return {}
        values = [fields[i] for i in (1, 3, 4, 2, 6, 8, 9, 7)]
        if all(re.fullmatch(r"\$[0-9]+(?:\.[0-9]+)?", v) for v in values):
            numbers = [float(v[1:]) for v in values]
            prices = [numbers[:4], numbers[4:]]
            if valid(prices):
                result[name] = prices
    return result


def read_rates(path):
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            return None
        data = json.loads(raw)
        if isinstance(data, dict) and all(MODEL.fullmatch(k) and valid(v) for k, v in data.items()):
            return data
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError):
        pass
    return None


class Catalog:
    def __init__(self, root):
        self.cache = root / "cache" / "codex-gradient-rates-v1.json"
        self.local = Path(__file__).with_name("rates.json")
        self.downloaded = {}
        self.overrides = {}
        self.next_check = 0
        self.checking = False

    def rates(self):
        # Other terminal windows share the cache. Keep memory-only rates too.
        self.downloaded.update(read_rates(self.cache) or {})
        # Retain the last good values while the user is editing the file.
        local = read_rates(self.local)
        if local is not None:
            self.overrides = local
        return {**self.downloaded, **RATES, **self.overrides}

    def update(self, missing):
        if not missing or os.getenv("CODEX_STATUSLINE_OFFLINE") == "1" or time.monotonic() < self.next_check:
            return False
        self.checking = True
        try:
            with urlopen(URL, timeout=5) as response:
                if response.geturl() != URL:
                    return False
                data = response.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                return False
            found = parse_standard(data.decode("utf-8"))
        except (OSError, HTTPException, ValueError):
            return False
        finally:
            self.checking = False
            self.next_check = time.monotonic() + 3600
        if not found.keys() & set(missing):
            return False
        self.downloaded = {**found, **self.downloaded, **(read_rates(self.cache) or {})}
        try:
            self.cache.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=self.cache.parent) as folder:
                temp = Path(folder) / self.cache.name
                temp.write_text(json.dumps(self.downloaded), encoding="utf-8")
                os.replace(temp, self.cache)
        except OSError:
            pass  # In-memory pricing still works for read-only profiles.
        return True
