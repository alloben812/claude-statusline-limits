"""A Codex statusline provider using newline-delimited MCP over stdio."""

import json
import os
import re
import sys
import time
from pathlib import Path

from usage import History


URI = "ui://codex-gradient/footer"
TOOL = {
    "name": "statusline",
    "title": "Codex · Градиент",
    "description": "Show context, rate limits and estimated API token costs for this thread.",
    "inputSchema": {"type": "object", "properties": {}},
    "_meta": {
        "openai/ui": {"entrypoints": [{"type": "statusline", "resourceUri": URI}]}
    },
}


HISTORY = History(Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser().resolve())
MUTED, LIGHT, BLUE, MINT, LILAC = "#9399A3", "#CBD1D9", "#83AEFF", "#46CCB4", "#DA87D8"
STOPS = ((0, (0, 206, 148)), (40, (155, 218, 75)), (65, (249, 203, 74)),
         (85, (251, 145, 83)), (100, (255, 92, 109)))
PARTIAL = " ▏▎▍▌▋▊▉█"


def text(value, color=LIGHT, bold=False):
    props = {"color": color}
    if bold:
        props["weight"] = "bold"
    return {"type": "text", "props": props, "children": [str(value)]}


def inline(*children):
    return {"type": "text", "props": {"preserveWhitespace": True}, "children": list(children)}


def row(children):
    return {"type": "row", "props": {"gap": 2, "wrap": "wrap"}, "children": children}


def gradient(pct):
    pct = min(100, max(0, pct))
    for (left, a), (right, b) in zip(STOPS, STOPS[1:]):
        if pct <= right:
            part = (pct - left) / (right - left)
            return "#" + "".join(f"{round(x + (y - x) * part):02X}" for x, y in zip(a, b))


def meter(pct, cells):
    fill = round(min(100, max(0, pct)) * cells * 8 / 100)
    parts = []
    for i in range(cells):
        level = min(8, max(0, fill - 8 * i))
        if not level:
            parts.append(text("░" * (cells - i), "#555C67"))
            break
        parts.append(text(PARTIAL[level], gradient((i + .5) * 100 / cells)))
    parts.extend([" ", text(f"{pct:.0f}%", gradient(pct), True)])
    return parts


def tokens(n):
    for divisor, suffix in ((1000000000, "B"), (1000000, "M"), (1000, "k")):
        if n >= divisor:
            return f"{n / divisor:.1f}".removesuffix(".0") + suffix
    return str(int(n))


def duration(seconds):
    minutes = max(0, int(seconds)) // 60
    days, hours = divmod(minutes // 60, 24)
    if days:
        return f"{days}д {hours}ч"
    if hours:
        return f"{hours}ч {minutes % 60}м"
    return f"{minutes}м" if minutes else "<1м"


def clean(value, size=32):
    value = " ".join("".join(c if c.isprintable() else " " for c in str(value)).split())
    return value if len(value) <= size else value[:size - 1] + "…"


def label(minutes):
    if minutes is None:
        return "лимит"
    if minutes and minutes % 1440 == 0:
        return f"{minutes // 1440}д"
    if minutes and minutes % 60 == 0:
        return f"{minutes // 60}ч"
    return f"{minutes}м"


def limits(account, now):
    items = []
    snapshots = sorted(account.get("rate_limits") or [], key=lambda s: s.get("limit_id") != "codex")
    for snap in snapshots:
        scope = snap.get("limit_name") or snap.get("limit_id") or ""
        prefix = "" if scope.lower() in ("", "codex") else clean(scope, 20) + " "
        for key in ("primary_limit", "secondary_limit"):
            window = snap.get(key) or {}
            pct = window.get("used_percent")
            if pct is None:
                continue
            title = text(prefix + label(window.get("window_minutes")) + " ", MUTED)
            reset = window.get("resets_at")
            if reset is not None and reset <= now:
                items.append(inline(title, text("обновляется", MUTED)))
            else:
                parts = meter(pct, 7)
                if reset is not None:
                    parts.append(text(" ↻ " + duration(reset - now), MUTED))
                items.append(inline(title, *parts))
            if len(items) == 4:
                return items
    return items


def render(state):
    thread = state.get("thread") or {}
    model = thread.get("model") or {}
    name = clean(model.get("display_name") or model.get("id") or "Codex")
    version = re.match(r"(\d+)\.(\d+)", (state.get("app") or {}).get("cli_version", ""))
    if not version or tuple(map(int, version.groups())) < (0, 174):
        return name

    now = time.time()
    usage = thread.get("usage") or {}
    ctx = usage.get("context") or {}
    hist = HISTORY.get(thread.get("id"))
    cwd = (thread.get("workspace") or {}).get("cwd", "")
    title = thread.get("name") or Path(cwd).name
    top = [text(name, BLUE, True)]
    if title:
        top.append(text(clean(title), MINT))
    used, size, pct = ctx.get("used_tokens"), ctx.get("context_window_size"), ctx.get("used_percentage")
    if pct is None and size and used is not None:
        pct = 100 * used / size
    if pct is not None:
        parts = [text("ctx ", MUTED), *meter(pct, 12)]
        if used is not None and size:
            parts.append(text(f"  {tokens(used)}/{tokens(size)}", MUTED))
        top.append(inline(*parts))
    top.extend(limits(state.get("account") or {}, now))
    details = []
    if hist and hist.cost:
        details.append(inline(text("API ", MUTED), text(hist.cost, LIGHT, True)))
    elif (usage.get("total") or {}).get("total_input_tokens") == 0 and not (usage.get("total") or {}).get("output_tokens"):
        details.append(inline(text("API ", MUTED), text("≈$0.00")))
    else:
        pending = thread.get("id") and HISTORY.result[0] != thread["id"]
        details.append(inline(text("API ", MUTED), text("…" if pending else "—", MUTED)))

    if hist:
        if hist.missing:
            name = clean(hist.missing[0], 48)
            more = f" +{len(hist.missing) - 1}" if len(hist.missing) > 1 else ""
            if HISTORY.catalog.checking:
                details.append(text(f"ищу тариф {name}…", MUTED))
            else:
                details.append(text(f"нет цены · добавь {name}{more} в rates.json", "#F9CB4A"))
        for caption, value in (("сегодня", hist.day), ("7д", hist.week)):
            if value:
                details.append(inline(text(caption + " ", MUTED), text(value)))
        if hist.cache is not None:
            details.append(inline(text("кэш ", MUTED), text(tokens(hist.cache))))
        seconds = hist.seconds
        if hist.started and (thread.get("agent") or {}).get("state") in ("working", "thinking", "waiting"):
            seconds += max(0, now - hist.started)
        if seconds > 0:
            details.append(inline(text("в работе ", MUTED), text(duration(seconds))))
    mode = (thread.get("permissions") or {}).get("display_name")
    if mode:
        details.append(text(clean(mode, 24), MUTED))
    rows = [row(top), row(details)]
    if hist and (hist.available is not None or hist.skills):
        count = str(len(hist.skills))
        if hist.available is not None:
            count += f"/{hist.available}"
        skill_items = [text("skills " + count, MUTED)]
        names = list(reversed(hist.skills))
        if names:
            shown = ", ".join(clean(s, 32) for s in names[:4])
            if len(names) > 4:
                shown += f" +{len(names) - 4}"
            skill_items.append(text(shown, LILAC))
        rows.append(row(skill_items))
    return {"type": "col", "props": {"gap": 0}, "children": rows}


def respond(method, params):
    if method == "initialize":
        return {
            "protocolVersion": "2025-06-18",
            "capabilities": {"tools": {}, "resources": {}},
            "serverInfo": {"name": "codex-gradient", "version": "1.0"},
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": [TOOL]}
    if method == "tools/call":
        if params.get("name") != TOOL["name"]:
            raise ValueError("Unknown tool name")
        return {
            "content": [{"type": "text", "text": f"The statusline resource is {URI}."}]
        }
    if method == "resources/list":
        return {
            "resources": [
                {"name": "footer", "uri": URI, "mimeType": "application/json"}
            ]
        }
    if method == "resources/templates/list":
        return {"resourceTemplates": []}
    if method == "resources/read":
        if params.get("uri") != URI:
            raise ValueError("Unknown resource URI")
        state = params.get("_meta", {}).get("com.openai/codex-statusline-state", {})
        return {
            "contents": [
                {
                    "uri": URI,
                    "mimeType": "application/json",
                    "text": json.dumps(render(state), ensure_ascii=False),
                }
            ]
        }
    raise KeyError(method)


def main():
    for line in sys.stdin.buffer:
        reply = {"jsonrpc": "2.0", "id": None}
        try:
            request = json.loads(line)
            if not isinstance(request, dict) or not isinstance(
                request.get("method"), str
            ):
                reply["error"] = {"code": -32600, "message": "Invalid request"}
            elif "id" not in request:
                continue
            else:
                reply["id"] = request["id"]
                reply["result"] = respond(request["method"], request.get("params", {}))
        except json.JSONDecodeError:
            reply["error"] = {"code": -32700, "message": "Parse error"}
        except KeyError:
            reply["error"] = {"code": -32601, "message": "Method not found"}
        except (TypeError, ValueError, AttributeError):
            reply["error"] = {"code": -32602, "message": "Invalid parameters"}
        print(json.dumps(reply), flush=True)


if __name__ == "__main__":
    main()
