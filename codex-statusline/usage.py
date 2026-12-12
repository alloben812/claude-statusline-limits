"""Local Codex request accounting. All prices are Standard USD per million tokens."""
import json
import os
import re
import sqlite3
import threading
import time
from collections import namedtuple
from datetime import datetime
from itertools import chain
from pathlib import Path

# Input, cached input, output. https://developers.openai.com/api/docs/pricing
RATES = {
    "gpt-6.2-astra": (8, .4, 40), "gpt-6.2-sol": (2, .1, 10),
    "gpt-6-astra": (10, 1, 50), "gpt-6.1-sol": (2, .1, 10),
    "gpt-6.1-terra": (1, .05, 5), "gpt-6-luna": (.1, .01, .5),
    "gpt-6-sol": (2, .2, 10), "gpt-5.6-sol": (5, .5, 30),
    "gpt-5.6-terra": (2, .2, 12), "gpt-5.6-luna": (.2, .02, 1.2),
}
WEEK = 7 * 86400
UUID = re.compile(r"[0-9a-fA-F-]{36}")
ROOT = re.compile(r"^- `(r\d+)` = `([^`]+)`$", re.M)
SKILL = re.compile(r"^- ([^:\n]+(?::[^:\s]+)?): [^\n]*?\(file: ([^\n]+?/SKILL\.md)\)\s*$", re.M)
CAT_SKILL = re.compile(r"""^\s*cat\s+['"]?([^"'\n;&|]+?/SKILL\.md)['"]?\s*$""", re.M)
Bill = namedtuple("Bill", "key timestamp cost")
Summary = namedtuple("Summary", "cost day week skills available seconds started cache")


def estimate(model, usage):
    rates = RATES.get(re.sub(r"-\d{4}-\d\d-\d\d$", "", model or ""))
    if not rates or usage.get("input_tokens") is None or usage.get("output_tokens") is None:
        return None
    total = usage["input_tokens"]
    cached = min(total, usage.get("cached_input_tokens") or 0)
    written = min(total - cached, usage.get("cache_write_input_tokens") or 0)
    incoming, hit, outgoing = rates
    # Rollouts give one cache-write count. Use the published 30-minute tariff.
    inputs = (total - cached - written) * incoming + cached * hit + written * incoming * 1.25
    outputs = usage["output_tokens"] * outgoing  # includes reasoning tokens
    if total > 272000:
        inputs *= 2
        outputs *= 1.5
    return (inputs + outputs) / 1_000_000


def stamp(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()


class Session:
    def __init__(self, sid, detailed):
        self.sid = sid
        self.detailed = detailed
        self.offset = 0
        self.inode = None
        self.scope = None
        self.model = None
        self.records = {}
        self.native_usage = False
        self.legacy = {}
        self.latest_cache = None
        self.catalog = {}
        self.skills = {}
        self.durations = {}
        self.started = None

    def read(self, path):
        with path.open("rb") as stream:
            stat = os.fstat(stream.fileno())
            if self.inode != stat.st_ino or stat.st_size < self.offset:
                self.__init__(self.sid, self.detailed)
                self.inode = stat.st_ino
            stream.seek(self.offset)
            for line in stream:
                if not line.endswith(b"\n"):
                    break
                self.offset += len(line)
                # Avoid decoding large tool outputs, image payloads and conversation text.
                head = line[:240]
                accounting = any(key in head for key in (
                    b'"session_meta"', b'"turn_context"', b'"token_usage_record"', b'"token_count"'))
                detail = self.detailed and (any(key in head for key in (
                    b'"task_started"', b'"task_complete"', b'"turn_aborted"')) or
                    (b'"response_item"' in head and
                     (b'"role":"developer"' in head or b'<skill>' in line[:600])) or
                    (b'"item_completed"' in head and b'"CommandExecution"' in line[:550]))
                if accounting or detail:
                    try:
                        self.consume(json.loads(line))
                    except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
                        continue

    def consume(self, event):
        kind, data = event["type"], event["payload"]
        if kind == "session_meta":
            if data.get("id") == self.sid:
                self.scope = (data.get("creator_account_id"), data.get("creator_user_id"))
        elif kind == "turn_context":
            self.model = data.get("model")
        elif kind == "token_usage_record":
            # This format logs each response before its UI token_count event.
            # UI totals may reset at compaction. Keep only pre-migration legacy entries.
            self.native_usage = True
            total = (data.get("thread_token_usage") or {}).get("total_tokens")
            if total is not None:
                self.legacy.pop((self.sid, total), None)
            if data.get("thread_id", self.sid) != self.sid:
                return
            usage = data["usage"]
            key = data.get("response_id") or (self.sid, event.get("ordinal", event["timestamp"]))
            model = data.get("model") or self.model
            self.records[key] = Bill(key, stamp(event["timestamp"]), estimate(model, usage))
            self.latest_cache = usage.get("cached_input_tokens")
        elif kind == "event_msg":
            action = data.get("type")
            if action == "token_count" and not self.native_usage:
                info = data.get("info") or {}
                last = info.get("last_token_usage") or {}
                total = (info.get("total_token_usage") or {}).get("total_tokens")
                if last and total:
                    key = (self.sid, total)
                    self.legacy.setdefault(key, Bill(key, stamp(event["timestamp"]), estimate(self.model, last)))
                    self.latest_cache = last.get("cached_input_tokens")
            elif self.detailed and action == "task_started":
                self.started = data.get("started_at") or stamp(event["timestamp"])
            elif self.detailed and action in ("task_complete", "turn_aborted"):
                length = data.get("duration_ms")
                if length is None and self.started:
                    length = 1000 * (stamp(event["timestamp"]) - self.started)
                if length is not None:
                    self.durations[data.get("turn_id") or event["timestamp"]] = max(0, length) / 1000
                self.started = None
            elif self.detailed and action == "item_completed":
                item = data.get("item") or {}
                if item.get("type") == "CommandExecution" and item.get("exit_code") == 0:
                    for cmd in item.get("parsed_cmd", []):
                        if cmd.get("type") == "read":
                            self.skill_path(cmd.get("path", ""))
                        elif cmd.get("type") == "unknown":
                            for path in CAT_SKILL.findall(cmd.get("cmd", "")):
                                self.skill_path(path)
        elif self.detailed and kind == "response_item" and data.get("type") == "message":
            for part in data.get("content", []):
                body = part.get("text", "")
                if data.get("role") == "developer" and "### Available skills" in body:
                    roots = dict(ROOT.findall(body))
                    for name, path in SKILL.findall(body.split("### Available skills", 1)[1]):
                        alias, _, tail = path.partition("/")
                        full = os.path.join(roots[alias], tail) if alias in roots else path
                        self.catalog[os.path.expanduser(full)] = name
                if body.lstrip().startswith("<skill>"):
                    for path in re.findall(r"<path>([^<]+/SKILL\.md)</path>", body[:1200]):
                        self.skill_path(path)

    def skill_path(self, path):
        if path.endswith("/SKILL.md"):
            name = self.catalog.get(os.path.expanduser(path)) or Path(path).parent.name
            self.skills[name] = None

    def bills(self):
        return chain(self.records.values(), self.legacy.values())


def money(bills):
    if not bills:
        return None
    known = [b.cost for b in bills if b.cost is not None]
    if not known:
        return None
    return ("≥" if len(known) < len(bills) else "≈") + "${:,.2f}".format(sum(known))


class History:
    """Follow append-only rollouts off the MCP polling thread."""
    def __init__(self, root):
        self.root = root
        self.sessions = {}
        self.selected = ""
        self.result = (None, None)
        self.wake = threading.Event()
        self.worker = None

    def get(self, sid):
        if not UUID.fullmatch(sid or ""):
            return None
        if self.selected != sid:
            self.selected = sid
            self.wake.set()
        if self.worker is None:
            self.worker = threading.Thread(target=self.run, daemon=True)
            self.worker.start()
        key, summary = self.result
        return summary if key == sid else None

    def run(self):
        while True:
            self.wake.clear()
            sid = self.selected
            try:
                self.result = (sid, self.refresh(sid, time.time()))
            except (OSError, ValueError, sqlite3.Error):
                self.result = (sid, None)
            self.wake.wait(2)

    def refresh(self, sid, now):
        cutoff = now - WEEK
        db = self.root / "state_5.sqlite"
        with sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=.2) as conn:
            rows = conn.execute("SELECT id, rollout_path FROM threads WHERE updated_at >= ? OR id = ?",
                                (int(cutoff), sid)).fetchall()
        files = dict(rows)
        if sid not in files:
            return None
        # Include older conversations when they are resumed within the rolling week.
        self.sessions = {key: s for key, s in self.sessions.items() if key in files}
        for key, filename in files.items():
            session = self.sessions.get(key)
            if session is None or (key == sid and not session.detailed):
                session = self.sessions[key] = Session(key, key == sid)
            try:
                session.read(Path(filename))
            except OSError:
                continue
        current = self.sessions[sid]
        if current.scope is None:
            return None
        recent = {}
        for session in self.sessions.values():
            if session.scope == current.scope:
                recent.update((b.key, b) for b in session.bills() if cutoff <= b.timestamp <= now)
        midnight = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        available = set(current.catalog.values()) | current.skills.keys()
        return Summary(money(list(current.bills())), money([b for b in recent.values() if b.timestamp >= midnight]),
                       money(list(recent.values())), tuple(current.skills), len(available) if current.catalog else None,
                       sum(current.durations.values()), current.started, current.latest_cache)
