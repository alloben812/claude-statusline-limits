#!/usr/bin/env python3
"""iTerm2 status bar: workflow groups, projects and live agent activity.

The script runs from AutoLaunch. User configuration stays in ~/.config/iterm2.
See README.md for installation and recovery.
"""

import asyncio
import base64
import datetime
import itertools
import json
import os
import re
import shlex
import shutil
import tempfile
import traceback
import zlib
from pathlib import Path
from types import SimpleNamespace

import iterm2
from iterm2.profile import IconMode

# Ключ, имя группы в панели вкладок, короткая подпись кнопки, цвет.
GROUPS = (
    ("focus", "Фокус на сегодня", "Фокус", "#F778BA"),
    ("work", "В работе", "Работа", "#58A6FF"),
    ("review", "Вычитка", "Вычитка", "#FFB45E"),
    ("queue", "Очередь", "Очередь", "#A371F7"),
    ("pause", "Пауза", "Пауза", "#8B949E"),
    ("none", "Без группы", "Вне групп", None),
)
# Optional user configuration. No personal project names or executable paths ship with the extension.
CONFIG = Path.home() / ".config/iterm2/statusline-projects.json"
STATE = Path.home() / ".config/iterm2/statusline-extension"


def configuration():
    if not CONFIG.exists():
        return {}
    data = json.loads(CONFIG.read_text(encoding="utf8"))
    if not isinstance(data, dict) or not isinstance(data.get("workdir", "~"), str):
        raise ValueError(f"Check workdir in {CONFIG}")
    if not all(isinstance(data.get(k, {}), dict) for k in ("agents", "styles")):
        raise ValueError(f"Expected agents and styles to be objects in {CONFIG}")
    for name, argv in data.get("agents", {}).items():
        if (
            not name
            or not name.isprintable()
            or not isinstance(argv, list)
            or not argv
            or not all(isinstance(arg, str) and arg and arg.isprintable() for arg in argv)
        ):
            raise ValueError(f"Invalid agent in {CONFIG}")
    return data


try:
    CONFIG_DATA = configuration()
except (ValueError, OSError) as error:
    print(f"Using defaults. Check {CONFIG}: {error}")
    CONFIG_DATA = {}
WORKDIR = Path(CONFIG_DATA.get("workdir", "~")).expanduser()
if not WORKDIR.is_absolute() or not WORKDIR.is_dir():
    WORKDIR = Path.home()
AGENTS = CONFIG_DATA.get("agents", {})
AUTO_BAR = CONFIG_DATA.get("auto_bar", True)
TAB_TINT = CONFIG_DATA.get("tab_tint", True)
AUTO_EMOJI = CONFIG_DATA.get("auto_emoji", True)
OLD_CODEX_ICON = os.path.expanduser("~/Library/Application Support/iTerm2/graphic_chatgpt_live.png")
CODEX_ICON = os.path.expanduser("~/Library/Application Support/iTerm2/graphic_chatgpt_green.png")
LOG_PATH = os.path.expanduser("~/Library/Logs/iterm-tab-groups.log")
MEMORY_PATH = os.path.expanduser("~/.config/iterm2/tab-subprojects.json")
PLACEHOLDER_VAR = "user.subprojectPlaceholder"  # служебные вкладки прежних версий
TEST_WINDOW_VAR = "user.tabGroupsTest"
SHELLS = {"zsh", "-zsh", "bash", "-bash", "sh", "fish"}  # служебную вкладку с ними можно закрыть
PROJECTS_VAR = "user.tabProjectsByStatus"
ID_PREFIX = "local.alloben.iterm"
VERSION_VAR = "user.tabGroupsVersion"
SETTLE_SECONDS = 0.3
SUBGROUP_SHADE = 0.4  # насколько темнее цвет подпроекта, чем цвет группы


# Local presentation. The menu, route map and disk storage keep the original names.
SECTION_FONT = os.path.expanduser("~/Library/Fonts/StatuslineBands.ttf")
USE_SECTIONS = os.path.isfile(SECTION_FONT)
# Use new code points so a cached five-section font cannot draw the wrong heading.
BAND_BASE = 0xF6C70


def section_title(number, title, compact=False, decorated=USE_SECTIONS, *, base=BAND_BASE):
    # Keep the underlying Cyrillic text searchable. The final glyph draws
    # the title and number together, with space for an agent when compact.
    if not decorated:
        return f"{title.upper()}   ·   {number:02d}"
    return "\u2003" + title.upper() + chr(base + 2 * (number - 1) + int(compact))


def legacy_section(number, title, compact):
    base = 0xF5D50 + 3 * (number - 1)
    return chr(base) + title.upper() + chr(base + (2 if compact else 1))


def section_aliases(number, title):
    # Restored windows may still have the numbering and glyphs used before Вычитка.
    yield f"{number:02d}   {title.upper()}"
    yield section_title(number, title, decorated=False)
    for compact in (False, True):
        yield legacy_section(number, title, compact)
        for base in (BAND_BASE, 0xF6C60, 0xF5D60):
            band = section_title(number, title, compact, True, base=base)
            yield band
            yield band.lstrip()


STAGES = {title: i for i, (_, title, _, color) in enumerate(GROUPS, 1) if color}
HEADINGS = {title: section_title(i, title) for title, i in STAGES.items()}
LABELS = {
    label: title
    for title, number in (*STAGES.items(), ("Очередь", 3), ("Пауза", 4))
    for label in section_aliases(number, title)
}
# Center the project glyph between the status edge and iTerm's fixed icon column.
PROJECT_INSET = "\u2003"
LEGACY_PROJECT_LEAD = "╰─ "
LEGACY_TAB_LEADS = tuple("\u2003" * n + branch + "─\u2002" for n in (1, 3) for branch in ("├", "└")) + (
    "\u2009├─\u2002",
    "\u2009╰─\u2002",
)
TAB_LEADS = ("\u2003\u2003├─\u2009", "\u2003\u2003╰─\u2009")
ICON_FONT = os.path.expanduser("~/Library/Fonts/StatuslineTree.ttf")
INLINE_MARK = "user.itermTreeInlineIcon"
# New code points on each redraw of the icons, so a running iTerm2 cannot show cached ones.
GLYPHS = {"codex": "\U000f6c44", "claude": "\U000f6c45", "zsh": "\U000f6c46"}
OLD_GLYPHS = tuple("\U000f5d40\U000f5d41\U000f5d42\U000f6c40\U000f6c41\U000f6c42")


def job_glyph(job):
    # The npm package of Claude Code names its native binary claude.exe on macOS too.
    job = (job or "").removesuffix(".exe")
    # iTerm reports the executable version for native Claude Code installs.
    if (
        job
        and all(part.isdigit() for part in job.split("."))
        and os.path.isfile(os.path.expanduser("~/.local/share/claude/versions/" + job))
    ):
        job = "claude"
    for argv in AGENTS.values():
        if os.path.basename(argv[0]) == job:
            return GLYPHS.get(job, GLYPHS["zsh"])
    return GLYPHS.get(job)


def agent_name(job):
    glyph = job_glyph(job)
    if glyph in AGENT_NAMES:
        return AGENT_NAMES[glyph]
    for name, argv in AGENTS.items():
        if isinstance(argv, list) and argv and os.path.basename(argv[0]) == job:
            return name
    return None


AUTO_TITLE = r"\(currentSession.presentationName)"
SHELL_TITLE = r"\(currentSession.jobName) \(currentSession.presentationName)"
SUBTLE = {
    "Фокус на сегодня": "#62384F",
    "В работе": "#294664",
    "Вычитка": "#614329",
    "Очередь": "#493D67",
    "Пауза": "#3D444D",
}
PALETTE = [
    ("📁", "#28796C", "#17342F"),
    ("📁", "#975256", "#40282E"),
    ("📁", "#906B37", "#3C301F"),
    ("📁", "#3F7498", "#192F42"),
    ("📁", "#8062AC", "#352449"),
    ("📁", "#698052", "#263620"),
]
PROJECT_COLORS = CONFIG_DATA.get("styles", {})


def style_for(name):
    style = PROJECT_COLORS.get(name)
    if (
        isinstance(style, (list, tuple))
        and len(style) == 3
        and isinstance(style[0], str)
        and 0 < len(style[0]) <= 12
        and style[0].isprintable()
        and all(isinstance(c, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", c) for c in style[1:])
    ):
        return style
    return PALETTE[zlib.crc32(name.encode("utf8")) % len(PALETTE)]


# Used when Claude Code is missing or does not answer.
SPARE_EMOJI = "🚀 🧭 🧪 🎯 🧩 🔭 🌿 🎨 🔧 📚 🎬 🏔️ ⚙️ 🧵 🪁 🛰️ 🍀 🔑 📐 🎲".split()
BANNED_EMOJI = {"📁", "📂", "🗂️", "💻", "🖥️", "🟢", "🟡", "🔴"}
EMOJI_RULES = (
    "Подбери одно эмодзи, которое по смыслу подходит названию рабочего проекта. "
    "Не используй занятые, папки, ноутбуки и цветные кружки. Ответь только одним эмодзи."
)


def clean_emoji(text, used):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    icon = lines[-1] if lines else ""
    if not 0 < len(icon) <= 8 or not icon.replace("\u200d", "").isprintable():
        return None
    if ord(icon[0]) < 0x2190 or any(c.isalnum() or c.isspace() for c in icon):
        return None
    return None if icon in used or icon in BANNED_EMOJI else icon


async def ask_emoji(name, used):
    """One small Claude Code call without tools, hooks, project rules or a saved session."""
    argv = ["claude", "-p", "--model", "haiku", "--setting-sources", "", "--strict-mcp-config"]
    argv += ["--tools", "", "--no-session-persistence", "--system-prompt", EMOJI_RULES]
    # The login shell supplies the same PATH and certificates as an ordinary tab.
    process = await asyncio.create_subprocess_exec(
        "/bin/zsh",
        "-lic",
        shlex.join(argv),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        cwd=tempfile.gettempdir(),
        start_new_session=True,
    )
    prompt = f"Проект: {name}\nУже заняты: {' '.join(sorted(used)) or 'нет'}"
    try:
        out, _ = await asyncio.wait_for(process.communicate(prompt.encode("utf8")), timeout=60)
    except asyncio.TimeoutError:
        process.kill()
        return None
    return clean_emoji(out.decode("utf8", "replace"), used) if process.returncode == 0 else None


TINT_MARK = "user.localProjectTint"

# Keep activity out of project IDs, route history, menus and saved names.
ACTIVITY_SEP = "\u2063\u2002·\u2002"
STATES = {
    "waiting": "ждёт ответа",
    "error": "ошибка",
    "working": "работает",
    "background": "в фоне",
    "done": "готово",
    "idle": "простаивает",
}
AGENT_NAMES = {GLYPHS["codex"]: "Codex", GLYPHS["claude"]: "Claude"}


def activity_label(rows):
    # A finished turn is not another running worker. Count only like states.
    selected = [(glyph, state) for _, _, glyph, state in rows if state in STATES and state != "idle"]
    if not selected:
        return ""
    state = next(s for s in STATES if any(st == s for _, st in selected))
    agents = [g for g, st in selected if st == state]
    icons = " ".join(
        g if g not in AGENT_NAMES or os.path.isfile(ICON_FONT) else AGENT_NAMES[g]
        for g in dict.fromkeys(agents)
    )
    label = STATES[state]
    if len(agents) > 1:
        label = {"working": "работают", "waiting": "ждут ответа"}.get(state, label)
        if state != "working":
            label += f" ×{len(agents)}"
    return ACTIVITY_SEP + icons + "  " + label


def running_projects(rows):
    """Current location of each running session, never its remembered route."""
    counts = {}
    for tab, _, _, state in rows:
        if state != "working":
            continue
        group = sub_group(tab)
        key = plain(group) if group else None
        counts[key] = counts.get(key, 0) + 1
    return counts


def project_summary(counts, verbose=False):
    if not counts:
        return ""
    parts = []
    for name, count in counts.items():
        icon = style_for(name)[0] if name else "▤"
        if verbose:
            part = name or "Без проекта"
        elif icon == "📁":
            part = name[:5]
        else:
            part = icon
        parts.append(f"{part} {count}")
    return "🟢 " + " ".join(parts)


def collapsed_label(rows):
    summary = project_summary(running_projects(rows))
    if not summary:
        return activity_label(rows)
    attention = "🟡" if any(r[3] == "waiting" for r in rows) else ""
    if any(r[3] == "error" for r in rows):
        attention += "🔴"
    return ACTIVITY_SEP + attention + summary


async def window_agents(window):
    async def read(tab, session):
        try:
            job = await session.async_get_variable("jobName")
            name = agent_name(job)
            if name:
                glyph = job_glyph(job) if job_glyph(job) in AGENT_NAMES else name
                state = await session.async_get_variable("status")
                return tab, session, glyph, (state or "").lower()
        except iterm2.RPCException:
            return None  # tab closed during refresh

    rows = await asyncio.gather(*(read(t, s) for t in window.tabs for s in t.sessions))
    return [row for row in rows if row]


def group_rows(rows):
    buckets = {}
    for row in rows:
        tab = row[0]
        for g in (top_group(tab), sub_group(tab)):
            if g is not None:
                buckets.setdefault(g.group_id, []).append(row)
    return buckets


def plain(group):
    name = group.name.partition(ACTIVITY_SEP)[0]
    if group.parent_group_id:
        text = name.lstrip().removeprefix(LEGACY_PROJECT_LEAD)
        if "\u2062  " in text:
            return text.split("\u2062  ", 1)[1]
        for marker in ["↳", "📁", *(style_for(n)[0] for n in PROJECT_COLORS)]:
            if text.startswith(marker + "  "):
                return text[len(marker) + 2 :]
        return name
    return LABELS.get(name, name)


def child_title(name, running=0):
    marker = style_for(name)[0]
    if running:
        marker = f"🟢{running}  " + marker
    return PROJECT_INSET + marker + "\u2062  " + name


def bare_title(text):
    for prefix in TAB_LEADS + LEGACY_TAB_LEADS:
        if text.startswith(prefix):
            rest = text[len(prefix) :]
            if (
                rest[:1] in GLYPHS.values() or rest[:1] in OLD_GLYPHS
            ) and rest[1:2] == "\u2002":
                return rest[2:]
            return rest
    return text


async def style_tab_title(tab, lead):
    # Keep interpolations live. Do not turn a spinner or an agent title into static text.
    raw = await tab.async_get_variable("titleOverrideFormat") or ""
    base = bare_title(raw)
    if lead:
        if base in FREE_LABELS and await tab.async_get_variable(FREE_MARK):
            await tab.async_set_variable(FREE_MARK, "")
            base = ""
        if not base:
            name = await tab.async_get_variable("currentSession.presentationName")
            base = SHELL_TITLE if name and not name.strip() else AUTO_TITLE
        target = lead + base
    elif raw != base:
        target = "" if base in (AUTO_TITLE, SHELL_TITLE) else base
    else:
        return
    if target != raw:
        await tab.async_set_title(target)


def same_rgb(actual, wanted):
    return actual is not None and all(
        abs(getattr(actual, c) - getattr(wanted, c)) <= 1.5 for c in ("red", "green", "blue")
    )


async def tint_session(session, tint):
    """Set a session-local accent. Leave user-selected tab colours intact."""
    last = await session.async_get_variable(TINT_MARK)
    if not tint and not last:
        return
    profile = await session.async_get_profile()
    if profile.use_tab_color and not last:
        return
    if last and (not profile.use_tab_color or not same_rgb(profile.tab_color, iterm2.Color.from_hex(last))):
        await session.async_set_variable(TINT_MARK, "")
        return
    if tint == last:
        return
    settings = iterm2.LocalWriteOnlyProfile()
    if tint:
        settings.set_tab_color(iterm2.Color.from_hex(tint))
    settings.set_use_tab_color(bool(tint))
    await session.async_set_profile_properties(settings)
    await session.async_set_variable(TINT_MARK, tint or "")


FREE_LABEL = section_title(len(GROUPS), "Вне групп", compact=True) + "   ·   Терминал"
FREE_LABELS = {
    label + "   ·   Терминал"
    for number in (5, len(GROUPS))
    for label in section_aliases(number, "Вне групп")
}
FREE_MARK = "user.localFreeTabTitle"


def top_group(tab):
    """Группа верхнего уровня, в которой стоит вкладка, напрямую или через подпроект."""
    if tab is None:
        return None
    return tab.tab_group_parent or tab.tab_group


def group_name(tab):
    group = top_group(tab)
    return plain(group) if group is not None else None


def sub_group(tab):
    group = tab.tab_group if tab is not None else None
    return group if group is not None and group.parent_group_id else None


def find_top(window, name):
    return next((g for g in window.tab_groups if plain(g) == name and not g.parent_group_id), None)


def subgroups(window, top):
    if window is None or top is None:
        return []
    return [g for g in window.tab_groups if g.parent_group_id == top.group_id]


def members(window, group):
    return [t for t in window.tabs if t.tab_group is not None and t.tab_group.group_id == group.group_id]


def tab_session(tab):
    session = tab.current_session
    return session.session_id if session is not None else None


def size(window, group, skip=frozenset()):
    return sum(1 for t in members(window, group) if tab_session(t) not in skip)


def group_color(status):
    return next((color for _, title, _, color in GROUPS if title == status and color), None)


def shade(color_hex):
    code = color_hex.lstrip("#")[:6]
    rgb = [int(code[i : i + 2], 16) for i in (0, 2, 4)]
    return iterm2.Color.from_hex("#" + "".join(f"{round(c * (1 - SUBGROUP_SHADE)):02X}" for c in rgb))


class Memory:
    """Имена подпроектов по статусам: {"В работе": ["Проект 1", ...]}.

    Подпроект попадает сюда, как только появляется в любом окне. Переименование и перенос
    в другой статус отслеживаются по идентификатору подгруппы. Убирает имя только удаление.
    Удалённое имя попадает в список DELETED_KEY своего статуса: вкладка с таким подпроектом
    при первом входе в этот статус не создаст его заново. Подпроект с тем же именем,
    созданный вручную, снимает запрет.
    """

    DELETED_KEY = "_удалены"

    def __init__(self, path):
        self.path = path
        self.seen = {}
        try:
            with open(path, encoding="utf-8") as file:
                data = json.load(file)
            self.data = {
                k: [n for n in v if isinstance(n, str)] for k, v in data.items() if isinstance(v, list)
            }
            deleted = data.get(self.DELETED_KEY, {})
            self.deleted = (
                {k: [n for n in v if isinstance(n, str)] for k, v in deleted.items() if isinstance(v, list)}
                if isinstance(deleted, dict)
                else {}
            )
        except (OSError, ValueError, AttributeError):
            self.data, self.deleted = {}, {}

    def save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        temporary = self.path + ".tmp"
        payload = dict(self.data)
        if self.deleted:
            payload[self.DELETED_KEY] = self.deleted
        with open(temporary, "w", encoding="utf-8") as file:
            json.dump(payload, file, ensure_ascii=False, indent=2)
        os.replace(temporary, self.path)

    def names(self, status):
        return list(self.data.get(status, []))

    def add(self, status, name):
        names = self.data.setdefault(status, [])
        if name in names:
            return False
        names.append(name)
        if name in self.deleted.get(status, []):
            self.deleted[status].remove(name)
            if not self.deleted[status]:
                del self.deleted[status]
        return True

    def is_deleted(self, status, name):
        return name in self.deleted.get(status, [])

    def forget(self, status, name):
        """Удаление подпроекта командой: имя уходит из памяти и попадает в список удалённых."""
        self.remove(status, name)
        if not self.is_deleted(status, name):
            self.deleted.setdefault(status, []).append(name)
        return True

    def remove(self, status, name):
        names = self.data.get(status, [])
        if name not in names:
            return False
        names.remove(name)
        if not names:
            del self.data[status]
        return True

    def sync(self, windows):
        changed = False
        for window in windows:
            tops = {
                g.group_id: plain(g)
                for g in window.tab_groups
                if not g.parent_group_id and plain(g) in STAGES
            }
            for group in window.tab_groups:
                if group.parent_group_id not in tops:
                    continue
                place = (tops[group.parent_group_id], plain(group))
                old = self.seen.get(group.group_id)
                if old is not None and old != place:
                    changed = self.remove(*old) or changed
                self.seen[group.group_id] = place
                changed = self.add(*place) or changed
        if changed:
            self.save()


def log(message):
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as file:
            file.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} {message}\n")
    except OSError:
        pass


def logged(handler, what):
    """Обработчик щелчка, который пишет в журнал вызов и ошибку."""

    async def wrapper(session_id):
        log(f"щелчок: {what}")
        try:
            await handler(session_id)
        except Exception:  # noqa: BLE001 — ошибка щелчка не должна ронять скрипт
            log(f"ошибка: {what}\n{traceback.format_exc()}")

    return wrapper


def codex_icon():
    if not os.path.exists(CODEX_ICON):
        return None
    profile = iterm2.LocalWriteOnlyProfile()
    profile.set_icon_mode(IconMode.CUSTOM)
    profile.set_custom_icon_path(CODEX_ICON)
    return profile


async def sync_agent_icon(session, job, nested=False):
    profile = await session.async_get_profile()
    managed = profile.icon_mode == IconMode.CUSTOM.value and profile.custom_icon_path in (
        OLD_CODEX_ICON,
        CODEX_ICON,
    )
    automatic = profile.icon_mode == IconMode.AUTOMATIC.value
    hidden = profile.icon_mode == IconMode.NONE.value
    owned = hidden and await session.async_get_variable(INLINE_MARK)
    glyph = job_glyph(job) if nested and os.path.isfile(ICON_FONT) else None
    if glyph and (managed or automatic or owned):
        if not hidden:
            settings = iterm2.LocalWriteOnlyProfile()
            settings.set_icon_mode(IconMode.NONE)
            await session.async_set_variable(INLINE_MARK, "1")
            await session.async_set_profile_properties(settings)
        return glyph
    if owned:
        settings = codex_icon() if job == "codex" else None
        if settings is None:
            settings = iterm2.LocalWriteOnlyProfile()
            settings.set_icon_mode(IconMode.AUTOMATIC)
            settings.set_custom_icon_path("")
        await session.async_set_profile_properties(settings)
        await session.async_set_variable(INLINE_MARK, "")
    elif job == "codex" and (automatic or (managed and profile.custom_icon_path == OLD_CODEX_ICON)):
        icon = codex_icon()
        if icon:
            await session.async_set_profile_properties(icon)
    elif job and job != "codex" and managed:
        settings = iterm2.LocalWriteOnlyProfile()
        settings.set_icon_mode(IconMode.AUTOMATIC)
        settings.set_custom_icon_path("")
        await session.async_set_profile_properties(settings)


async def style_tab(tab, lead):
    # The native icon slot sits before the entire title. Use the color glyph
    # inside the title only for recognized jobs, preserving personal icons.
    for session in tab.sessions:
        job = await session.async_get_variable("jobName")
        glyph = await sync_agent_icon(session, job, bool(lead) and len(tab.sessions) == 1)
        if glyph:
            lead += glyph + "\u2002"
    await style_tab_title(tab, lead)


async def watch_agent_icons(connection, tabs):
    # Observe command changes, including a manual start in an existing shell.
    seen = {}
    while True:
        try:
            async with iterm2.VariableMonitor(
                connection, iterm2.VariableScopes.SESSION, "jobName", "all"
            ) as monitor:
                while True:
                    sessions = [s for w in tabs.windows() for t in w.tabs for s in t.sessions]
                    jobs = await asyncio.gather(
                        *(s.async_get_variable("jobName") for s in sessions), return_exceptions=True
                    )
                    live = {s.session_id: job for s, job in zip(sessions, jobs) if isinstance(job, str)}
                    if live != seen:
                        async with tabs.lock:
                            await tabs.app.async_refresh()
                            await tabs.style_sidebar()
                        seen = live
                    try:
                        await asyncio.wait_for(monitor.async_get(), timeout=12)
                        await asyncio.sleep(0.2)
                    except asyncio.TimeoutError:
                        pass
        except Exception as error:
            log(f"ошибка наблюдения за значками: {error}")
            await asyncio.sleep(15)


LAUNCHERS = (
    ("claude_new", "＋ Claude", "#E8825A", ["claude"]),
    ("claude_resume", "↺ Claude", "#E8825A", ["claude", "--resume"]),
    ("codex_new", "＋ Codex", "#39C5CF", ["codex"]),
    ("codex_resume", "↺ Codex", "#39C5CF", ["codex", "resume"]),
    ("other", "＋ Агент", "#93D7AC", None),
)


def launch_command(argv, folder):
    if (
        not isinstance(argv, list)
        or not argv
        or not all(isinstance(x, str) and x and not any(ord(c) < 32 for c in x) for x in argv)
    ):
        raise ValueError("Укажи программу и аргументы без управляющих символов")
    # Pass argv literally even when the directory contains shell metacharacters.
    start = "cd -- " + shlex.quote(str(folder)) + " && " + shlex.join(argv)
    return "/bin/zsh -lic " + shlex.quote(start + "; exec /bin/zsh -il")


async def open_agent_tab(window, argv):
    await window.async_create_tab(command=launch_command(argv, WORKDIR))


async def other_agent(connection, window):
    menu = iterm2.Alert("Запустить агента", "Новая вкладка в " + str(WORKDIR), window.window_id)
    choices = {**{"Claude": ["claude"], "Codex": ["codex"]}, **AGENTS}
    for name in choices:
        menu.add_button(name)
    menu.add_button("Добавить команду…")
    menu.add_button("Отмена")
    index = await menu.async_run(connection) - 1000
    if 0 <= index < len(choices):
        await open_agent_tab(window, list(choices.values())[index])
    elif index == len(choices):
        line = await iterm2.TextInputAlert(
            "Добавить и запустить локальный CLI",
            "Введи команду установленного агента. Она сохранится в меню. Не вводи ключи и пароли.",
            "my-agent --model small",
            "",
            window.window_id,
        ).async_run(connection)
        if not line or not line.strip():
            return
        try:
            argv = shlex.split(line)
            launch_command(argv, WORKDIR)
            name = os.path.basename(argv[0])
            if not name:
                raise ValueError("Нужно имя исполняемого файла")
            data = configuration()
            data.setdefault("agents", {})[name] = argv
            save_json(CONFIG, data)
            AGENTS[name] = argv
            await open_agent_tab(window, argv)
        except (OSError, ValueError) as error:
            await iterm2.Alert("Не удалось добавить команду", str(error), window.window_id).async_run(
                connection
            )


def save_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(f.name, path)


def bar_item(component, rpc, color, group=False):
    # Serialize only this component's registration. No exported profile or GUID.
    registration = iterm2.api_pb2.RPCRegistrationRequest
    r = registration(name=rpc, role=registration.STATUS_BAR_COMPONENT)
    r.arguments.add(name="knobs")
    if group:
        for key, path in [("session_id", "id"), ("version", VERSION_VAR + "?")]:
            r.arguments.add(name=key)
            r.defaults.add(name=key, path=path)
    component.set_fields_in_proto(r.status_bar_component_attributes)
    rgb = {
        key + " Component": int(color[j : j + 2], 16) / 255
        for key, j in (("Red", 1), ("Green", 3), ("Blue", 5))
    }
    rgb.update({"Color Space": "sRGB", "Alpha Component": 1})
    return {
        "class": "iTermStatusBarRPCProvidedTextComponent",
        "configuration": {
            "knobs": {"base: priority": 5, "base: compression resistance": 1, "shared text color": rgb},
            "registration request v2": base64.b64encode(r.SerializeToString()).decode("ascii"),
        },
    }


def item_id(item):
    try:
        raw = item["configuration"]["registration request v2"]
        r = iterm2.api_pb2.RPCRegistrationRequest.FromString(base64.b64decode(raw))
        return r.status_bar_component_attributes.unique_identifier
    except Exception:
        return None


def merged_layout(layout, items):
    # Insert missing buttons next to their workflow neighbours on upgrade.
    # Keep the user's existing components, their settings and their relative order.
    components = list(layout.get("components", []))
    ids = [item_id(c) for c in components]
    stages = [f"{ID_PREFIX}.tab-group.{key}" for key, *_ in GROUPS]
    for item in items:
        ident = item_id(item)
        if ident in ids:
            continue
        position = len(ids)
        if ident in stages:
            index = stages.index(ident)
            before = next((key for key in stages[index + 1 :] if key in ids), None)
            after = next((key for key in reversed(stages[:index]) if key in ids), None)
            if before:
                position = ids.index(before)
            elif after:
                position = ids.index(after) + 1
        components.insert(position, item)
        ids.insert(position, ident)
    return {**layout, "components": components}


BAR_MARK = "user.statuslineBar"
PREFS = {"TabViewType": 2, "HideTab": False, "StatusBarPosition": 0, "LeftTabBarWidth": 312}


async def setup_sidebar(connection, restore=False):
    saved = STATE / "preferences.json"
    if not restore and (not CONFIG_DATA.get("sidebar", True) or saved.exists()):
        return
    if restore and not saved.exists():
        return
    current = {k: await iterm2.async_get_preference(connection, SimpleNamespace(value=k)) for k in PREFS}
    if restore:
        previous = json.loads(saved.read_text())
        for key, value in previous.items():
            if key in PREFS and current[key] == PREFS[key]:
                await iterm2.async_set_preference(connection, key, value)
        saved.unlink()
    else:
        changed = {k: v for k, v in current.items() if PREFS[k] != v}
        save_json(saved, changed)
        for key in changed:
            await iterm2.async_set_preference(connection, key, PREFS[key])


async def setup_bar(session, items):
    # Only the session's copy is changed. Existing profile components stay in order.
    profile = await session.async_get_profile()
    layout = profile.all_properties.get("Status Bar Layout") or {}
    new = merged_layout(layout, items)
    if new == layout and profile.status_bar_enabled:
        return
    if not await session.async_get_variable(BAR_MARK):
        await session.async_set_variable(
            BAR_MARK,
            json.dumps(
                [
                    bool(profile.status_bar_enabled),
                    [item_id(c) for c in layout.get("components", []) if item_id(c)],
                ]
            ),
        )
    props = iterm2.LocalWriteOnlyProfile()
    props._simple_set("Status Bar Layout", new)
    props.set_status_bar_enabled(True)
    await session.async_set_profile_properties(props)


class TabProjects:
    """Запоминаем маршрут на самой вкладке. Заголовки и процессы могут меняться."""

    SOURCE = "_source"

    def __init__(self):
        self.choices = {}
        self.last = {}
        self.saved = {}

    def choice(self, tab, status, memory=None):
        """Подпроект, куда вернётся вкладка в статусе. С memory отбрасывает удалённые имена."""
        if tab is None or status is None:
            return None
        choices = self.choices.get(tab.tab_id, {})
        if status in choices:
            name = choices[status] or None
            if name and memory is not None and name not in memory.names(status):
                return None
            return name
        name = choices.get(choices.get(self.SOURCE)) or None
        if name and memory is not None and memory.is_deleted(status, name):
            return None
        return name

    def discard_closed(self, active):
        for key in set(self.choices) - active:
            self.choices.pop(key, None)
            self.saved.pop(key, None)
            self.last.pop(key, None)

    async def load(self, tab):
        key = tab.tab_id
        if key not in self.choices:
            raw = await tab.async_get_variable(PROJECTS_VAR)
            try:
                data = json.loads(raw) if isinstance(raw, str) else raw
            except ValueError:
                data = None
            items = data.items() if isinstance(data, dict) else ()
            current = {
                s: n for s, n in items if (group_color(s) or s == self.SOURCE) and isinstance(n, str)
            }
            self.choices[key] = current
            self.saved[key] = current.copy()
        return self.choices[key]

    async def observe(self, tab, memory, renames=None):
        """При входе в корень нового статуса вернуть цель. Явный выбор приоритетнее."""
        key = tab.tab_id
        choices = await self.load(tab)
        status = group_name(tab)
        sub = sub_group(tab)
        project = plain(sub) if sub is not None else None
        if key not in self.last:
            self.last[key] = (status, project)
            if project and group_color(status) and choices.get(status) != project:
                choices[status] = project
                choices[self.SOURCE] = status
                await tab.async_set_variable(PROJECTS_VAR, json.dumps(choices, ensure_ascii=False))
                self.saved[key] = choices.copy()
            return None
        previous, old_project = self.last[key]
        for saved_status, name in list(choices.items()):
            if saved_status == self.SOURCE or not name:
                continue
            if renames:
                name = renames.get((saved_status, name), name)
            if name in memory.names(saved_status):
                choices[saved_status] = name
            else:
                # Подпроект удалён: статус для вкладки снова как непосещённый. Само имя
                # не воскреснет, его держит список удалённых в памяти.
                choices.pop(saved_status)
        target = None
        if group_color(status):
            if project:
                choices[status] = project
                choices[self.SOURCE] = status
            elif previous == status and old_project:
                # Пустое значение означает сознательный выход. Отсутствие ключа
                # означает первый вход в статус, когда переносим тег с вкладкой.
                if renames:
                    old_project = renames.get((status, old_project), old_project)
                if old_project in memory.names(status):
                    choices[status] = ""
                else:
                    choices.pop(status, None)  # вкладка вышла, потому что подпроект удалён
            elif previous != status:
                target = self.choice(tab, status)
                if target and status not in choices and memory.is_deleted(status, target):
                    target = None
        if not choices.get(choices.get(self.SOURCE)):
            choices.pop(self.SOURCE, None)
        if choices != self.saved[key]:
            await tab.async_set_variable(PROJECTS_VAR, json.dumps(choices, ensure_ascii=False))
            self.saved[key] = choices.copy()
        if not target:
            self.last[key] = (status, project)
        return target


class Tabs:
    def __init__(self, connection, app, memory_path=MEMORY_PATH, scope=None):
        self.connection = connection
        self.app = app
        # scope: идентификаторы окон, с которыми работает экземпляр. None означает все окна.
        # Тесты передают одно тестовое окно, чтобы не задеть рабочие вкладки.
        self.scope = scope
        self.version = itertools.count(1)
        self.tasks = set()
        self.bar_items = []
        self.bar_ready = set()
        self.running = {}
        self.memory = Memory(memory_path)
        self.projects = TabProjects()
        self.placeholders = {}  # session_id заглушки → имя подпроекта
        self.live = {}  # group_id подпроекта → (window_id, статус, имя) на прошлом проходе
        self.lock = asyncio.Lock()
        self.auto_emoji = False  # main() turns it on, tests never call a model
        self.emoji_lock = asyncio.Lock()
        self.emoji_seen = set()
        self.ignored = set()  # окна с TEST_WINDOW_VAR

    def windows(self):
        if self.scope is not None:
            return [w for w in self.app.windows if w.window_id in self.scope]
        return [w for w in self.app.windows if w.window_id not in self.ignored]

    async def find_test_windows(self):
        ignored = set()
        for window in self.app.windows:
            try:
                if await window.async_get_variable(TEST_WINDOW_VAR):
                    ignored.add(window.window_id)
            except Exception:  # noqa: BLE001 — окно могло закрыться
                pass
        self.ignored = ignored

    def find(self, session_id):
        session = self.app.get_session_by_id(session_id)
        if session is None:
            return None, None
        return self.app.get_window_and_tab_for_session(session)

    def spawn(self, coro):
        # Меню ждёт человека; обработчик щелчка возвращается сразу, чтобы iTerm не ждал его.
        task = asyncio.create_task(coro)
        self.tasks.add(task)
        task.add_done_callback(self.finished)

    def finished(self, task):
        self.tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            error = task.exception()
            log(
                "ошибка в меню подпроектов\n"
                + "".join(traceback.format_exception(type(error), error, error.__traceback__))
            )

    async def name_emoji(self, name):
        """Pick the icon once, when the first agent appears in a project without a style."""
        async with self.emoji_lock:
            used = {style_for(n)[0] for n in PROJECT_COLORS}
            icon = None
            try:
                icon = await ask_emoji(name, used)
            except OSError as error:
                log(f"эмодзи: {error}")
            saved = icon is not None
            if not icon:
                spare = [e for e in SPARE_EMOJI if e not in used] or SPARE_EMOJI
                icon = spare[zlib.crc32(name.encode("utf8")) % len(spare)]
            style = [icon, *style_for(name)[1:]]
            if saved:
                # A spare icon stays in memory only, so the next start asks again.
                try:
                    data = configuration()
                    style = data.setdefault("styles", {}).setdefault(name, style)
                    save_json(CONFIG, data)
                except (OSError, ValueError) as error:
                    log(f"эмодзи не сохранено: {error}")
            PROJECT_COLORS[name] = style
            log(f"эмодзи проекта {name}: {style[0]}{'' if saved else ' (запасное)'}")

    async def bump(self, sessions):
        version = next(self.version)
        await asyncio.gather(
            *(s.async_set_variable(VERSION_VAR, version) for s in sessions),
            return_exceptions=True,
        )

    async def load_placeholders(self):
        for window in self.windows():
            for tab in window.tabs:
                for session in tab.sessions:
                    try:
                        name = await session.async_get_variable(PLACEHOLDER_VAR)
                    except Exception:  # noqa: BLE001
                        name = None
                    if name:
                        self.placeholders[session.session_id] = name

    async def redraw_all(self):
        # Сразу после события iTerm ещё может отдать старую раскладку.
        await asyncio.sleep(SETTLE_SECONDS)
        async with self.lock:
            await self.app.async_refresh()
            await self.find_test_windows()
            self.bar_ready.intersection_update(
                s.session_id for w in self.windows() for t in w.tabs for s in t.sessions
            )
            try:
                await self.sync_projects()
            except Exception:
                log(f"ошибка памяти вкладок\n{traceback.format_exc()}")
            try:
                await self.close_placeholders()
            except Exception:  # noqa: BLE001 — сбой уборки не должен ронять перерисовку
                log(f"ошибка при закрытии служебных вкладок\n{traceback.format_exc()}")
            await self.app.async_refresh()
            try:
                self.memory.sync(self.windows())
            except OSError:
                log(f"не удалось сохранить память подпроектов\n{traceback.format_exc()}")
            try:
                await self.style_sidebar()
            except Exception:
                log(f"ошибка оформления панели\n{traceback.format_exc()}")
            self.live = {
                g.group_id: (w.window_id, find_status(w, g), plain(g))
                for w in self.windows()
                for g in w.tab_groups
                if g.parent_group_id
            }
        await self.bump([s for w in self.windows() for t in w.tabs for s in t.sessions])

    async def sync_projects(self):
        renames = {}
        for window in self.windows():
            for group in window.tab_groups:
                old = self.live.get(group.group_id)
                if old and old[1] == find_status(window, group) and old[2] != plain(group):
                    renames[(old[1], old[2])] = plain(group)
        self.memory.sync(self.windows())
        tabs = [
            tab
            for w in self.windows()
            for tab in w.tabs
            if tab_session(tab) is not None and tab_session(tab) not in self.placeholders
        ]
        self.projects.discard_closed({tab.tab_id for tab in tabs})
        for tab in tabs:
            try:
                status = group_name(tab)
                if status is not None and status not in STAGES:
                    continue
                target = await self.projects.observe(tab, self.memory, renames)
                if target:
                    await self.restore_project(tab.tab_id, status, target)
            except Exception:  # Закрытие одной вкладки не прерывает обработку остальных.
                log(f"ошибка привязки вкладки\n{traceback.format_exc()}")

    async def restore_project(self, tab_id, status, name):
        # Пока шёл запрос, пользователь мог перетащить вкладку прямо в другой подпроект.
        await self.app.async_refresh()
        tab = self.app.get_tab_by_id(tab_id)
        if (
            tab is None
            or sub_group(tab)
            or group_name(tab) != status
            or tab_session(tab) in self.placeholders
            or self.projects.choice(tab, status) != name
        ):
            return
        window, _ = self.find(tab_session(tab))
        top = top_group(tab)
        target = next((g for g in subgroups(window, top) if plain(g) == name), None)
        if target is None:
            await window.async_create_tab_group(child_title(name), [tab], self.sub_color(top), parent=top)
        else:
            await tab.async_add_to_tab_group(target)
            if target.collapsed:
                await target.async_set_collapsed(False)
        await self.app.async_refresh()
        tab = self.app.get_tab_by_id(tab_id)
        if tab is not None and sub_group(tab):
            await self.projects.observe(tab, self.memory)

    async def close_placeholders(self):
        for window in self.windows():
            for tab in window.tabs:
                session_id = tab_session(tab)
                if session_id not in self.placeholders:
                    continue
                name = self.placeholders.get(session_id)
                try:
                    job = await tab.current_session.async_get_variable("jobName")
                except Exception:  # noqa: BLE001 — вкладка могла закрыться
                    job = None
                if len(tab.sessions) == 1 and job in SHELLS:
                    log(f"закрыта служебная вкладка: {name}")
                    await self.close_placeholder(tab)
                else:
                    # В служебной вкладке что-то запущено: оставляем её, снимаем пометку.
                    self.placeholders.pop(session_id, None)
                    await tab.current_session.async_set_variable(PLACEHOLDER_VAR, "")
                    log(f"служебная вкладка {name} занята ({job}), оставлена как обычная")

    async def close_placeholder(self, tab):
        self.placeholders.pop(tab_session(tab), None)
        await tab.async_close(force=True)

    async def paint_groups(self):
        colors = {title: color for _, title, _, color in GROUPS if color}
        for window in self.windows():
            for group in window.tab_groups:
                if not group.parent_group_id and plain(group) in colors:
                    await group.async_set_color(iterm2.Color.from_hex(colors[plain(group)]))

    async def watch_activity(self):
        # Re-read session state on notifications. The timeout also covers missed events.
        while True:
            try:
                async with iterm2.VariableMonitor(
                    self.connection, iterm2.VariableScopes.SESSION, "status", "all"
                ) as monitor:
                    while True:
                        try:
                            await asyncio.wait_for(monitor.async_get(), timeout=6)
                            await asyncio.sleep(0.15)
                        except asyncio.TimeoutError:
                            pass
                        async with self.lock:
                            await self.app.async_refresh()
                            await self.style_sidebar(activity_only=True)
            except Exception as error:
                log(f"ошибка обновления статусов агентов: {error}")
                await asyncio.sleep(3)

    async def style_sidebar(self, activity_only=False):
        # Change only managed status trees. No extra or placeholder tabs.
        windows = list(self.windows())
        live_windows = {w.window_id for w in windows}
        self.running = {key: value for key, value in self.running.items() if key in live_windows}
        for window in windows:
            rows = await window_agents(window) if self.scope is None else []
            activity = group_rows(rows)
            current = {
                name: running_projects([r for r in rows if group_name(r[0]) == name])
                for name in (*STAGES, None)
            }
            changed = self.running.get(window.window_id) != current
            self.running[window.window_id] = current
            groups = window.tab_groups
            roots = {g.group_id: plain(g) for g in groups if not g.parent_group_id and plain(g) in HEADINGS}
            for g in groups:
                if g.group_id in roots:
                    status = roots[g.group_id]
                    suffix = collapsed_label(activity.get(g.group_id, [])) if g.collapsed else ""
                    title = section_title(STAGES[status], status, compact=bool(suffix)) + suffix
                    if g.name != title:
                        await g.async_set_name(title)
                elif g.parent_group_id in roots:
                    status = roots[g.parent_group_id]
                    items = activity.get(g.group_id, [])
                    count = sum(r[3] == "working" for r in items)
                    name = plain(g)
                    if self.auto_emoji and items and name not in PROJECT_COLORS and name not in self.emoji_seen:
                        self.emoji_seen.add(name)
                        self.spawn(self.name_emoji(name))
                    title = child_title(plain(g), count) + activity_label(items)
                    if g.name != title:
                        await g.async_set_name(title)
                    if activity_only:
                        continue
                    # iTerm rounds some RGB components down by one on readback.
                    style = style_for(plain(g))
                    wanted = iterm2.Color.from_hex(style[1] if style else SUBTLE[status])
                    if not same_rgb(g.color, wanted):
                        await g.async_set_color(wanted)
            if changed and self.scope is None and self.bar_items:
                await self.bump([s for t in window.tabs for s in t.sessions])
            if self.scope is None and not activity_only:
                updates = []
                if AUTO_BAR and self.bar_items:
                    for tab in window.tabs:
                        for session in tab.sessions:
                            if session.session_id not in self.bar_ready:
                                try:
                                    await setup_bar(session, self.bar_items)
                                    self.bar_ready.add(session.session_id)
                                except Exception as error:
                                    log(f"панель: {error}")
                tabs = list(window.tabs)
                for i, tab in enumerate(tabs):
                    sub = sub_group(tab)
                    managed = sub and sub.parent_group_id in roots
                    style = style_for(plain(sub)) if managed else None
                    lead = ""
                    if managed:
                        sibling = sub_group(tabs[i + 1]) if i + 1 < len(tabs) else None
                        lead = (
                            TAB_LEADS[0] if sibling and sibling.group_id == sub.group_id else TAB_LEADS[1]
                        )
                    updates.append(style_tab(tab, lead))
                    updates.extend(tint_session(s, style[2] if style and TAB_TINT else None) for s in tab.sessions)
                results = await asyncio.gather(*updates, return_exceptions=True)
                for result in results:
                    if isinstance(result, Exception):
                        log(f"ошибка оформления вкладки: {result}")
                await self.style_free_tabs(window, bool(roots))

    async def style_free_tabs(self, window, mixed):
        # Ungrouped sessions must stay genuinely ungrouped. Only label an unnamed
        # local shell; never overwrite an agent's or the user's own title.
        for tab in window.tabs:
            session = tab.current_session
            if session is None:
                continue
            title = await tab.async_get_variable("title")
            if title not in FREE_LABELS and not (mixed and not tab.tab_group and title == "Default"):
                continue
            if title in FREE_LABELS and not await tab.async_get_variable(FREE_MARK):
                continue
            should_label = (
                mixed
                and not tab.tab_group
                and len(tab.sessions) == 1
                and await session.async_get_variable("jobName") in SHELLS
            )
            if should_label and title != FREE_LABEL:
                await tab.async_set_variable(FREE_MARK, "1")
                await tab.async_set_title(FREE_LABEL)
            elif not should_label and title in FREE_LABELS:
                await tab.async_set_title("")
                await tab.async_set_variable(FREE_MARK, "")

    def sub_color(self, top):
        if plain(top) in SUBTLE:
            return iterm2.Color.from_hex(SUBTLE[plain(top)])
        return shade(top.color.hex) if top.color else None

    async def move(self, session_id, name, color):
        """Shortcut buttons preserve the last project of the target stage."""
        async with self.lock:
            await self.app.async_refresh()
            window, tab = self.find(session_id)
            if tab is None or group_name(tab) == name:
                return
            if tab_session(tab) not in self.placeholders:
                await self.projects.observe(tab, self.memory)
            project = self.projects.choice(tab, name, self.memory)
            await self.place(window, [tab], name, project)
        await self.redraw_all()

    async def place(self, window, tabs, status, project):
        """Move a snapshot of tabs under the layout lock. Explicit choices win over history."""
        if status is not None and status not in STAGES:
            raise ValueError("Неизвестный статус")
        ids = [t.tab_id for t in tabs]
        if not ids:
            return
        wid = window.window_id

        async def refresh():
            await self.app.async_refresh()
            current = self.app.get_window_by_id(wid)
            live = {t.tab_id: t for t in current.tabs} if current else {}
            if not all(i in live for i in ids):
                raise RuntimeError("Состав окна изменился. Проверь вкладки и повтори перенос.")
            return current, [live[i] for i in ids]

        if status is None:
            project = None
            for _ in range(2):
                grouped = [t for t in tabs if t.tab_group]
                if not grouped:
                    break
                for tab in grouped:
                    await tab.async_remove_from_tab_group()
                window, tabs = await refresh()
        else:
            top = find_top(window, status)
            if top is None:
                await window.async_create_tab_group(
                    HEADINGS[status], tabs, iterm2.Color.from_hex(group_color(status))
                )
                window, tabs = await refresh()
                top = find_top(window, status)
            if top is None:
                raise RuntimeError("iTerm не создал раздел")
            if top.collapsed:
                await top.async_set_collapsed(False)
            child = next((g for g in subgroups(window, top) if plain(g) == project), None)
            if child and child.collapsed:
                await child.async_set_collapsed(False)
            destination = child or top
            for tab in tabs:
                if not tab.tab_group or tab.tab_group.group_id != destination.group_id:
                    await tab.async_add_to_tab_group(destination)
            if project and child is None:
                window, tabs = await refresh()
                top = find_top(window, status)
                await window.async_create_tab_group(
                    child_title(project), tabs, self.sub_color(top), parent=top
                )
            window, tabs = await refresh()
        # Keep status blocks in workflow order. Never pass a stale list to async_set_tabs.
        rank = list(STAGES)
        ordered = sorted(
            window.tabs, key=lambda t: rank.index(group_name(t)) if group_name(t) in rank else len(rank)
        )
        if [t.tab_id for t in ordered] != [t.tab_id for t in window.tabs]:
            await window.async_set_tabs(ordered)
            window, tabs = await refresh()
        for tab in tabs:
            actual = plain(sub_group(tab)) if sub_group(tab) else None
            if group_name(tab) != status or actual != project:
                raise RuntimeError("iTerm не подтвердил перенос. Проверь текущее расположение.")
        if project and self.memory.add(status, project):
            self.memory.save()
        for tab in tabs:
            choices = await self.projects.load(tab)
            if status:
                choices[status] = project or ""
                if project:
                    choices[self.projects.SOURCE] = status
                await tab.async_set_variable(PROJECTS_VAR, json.dumps(choices, ensure_ascii=False))
                self.projects.saved[tab.tab_id] = choices.copy()
            self.projects.last[tab.tab_id] = (status, project)
        log(f"перенос подтверждён, вкладок {len(tabs)}, статус {status or 'вне групп'}")

    async def choose(self, window, title, detail, choices):
        start = 0
        while True:
            alert = iterm2.Alert(title, detail, window.window_id)
            page = choices[start : start + 7]
            for text in page:
                alert.add_button(text)
            if len(choices) > 7:
                alert.add_button("Далее…" if start + 7 < len(choices) else "В начало…")
            alert.add_button("Отмена")
            index = await alert.async_run(self.connection) - 1000
            if 0 <= index < len(page):
                return start + index
            if index != len(page) or len(choices) <= 7:
                return None
            start = start + 7 if start + 7 < len(choices) else 0

    async def transfer_menu(self, session_id):
        await self.app.async_refresh()
        window, tab = self.find(session_id)
        if not tab:
            return
        source = sub_group(tab)
        actions = ["Только этот чат"]
        if source:
            actions.append(f"Весь проект «{plain(source)}» ({len(members(window, source))})")
        others = [
            t for t in window.tabs if t.tab_id != tab.tab_id and tab_session(t) not in self.placeholders
        ]
        groups = [g for g in window.tab_groups if g.parent_group_id and find_status(window, g) in STAGES]
        if others:
            actions.append("Другой чат…")
        if groups:
            actions.append("Другой проект…")
        idx = await self.choose(window, "Что перенести?", await self.tab_title(tab), actions)
        if idx is None:
            return
        whole = actions[idx].startswith(("Весь проект", "Другой проект"))
        if actions[idx] == "Другой чат…":
            labels = [
                f"{group_name(t) or 'Вне групп'} › {plain(sub_group(t)) + ' › ' if sub_group(t) else ''}{(await self.tab_title(t))[:40]}"
                for t in others
            ]
            i = await self.choose(window, "Выбери чат", "Вкладки этого окна", labels)
            if i is None:
                return
            tab = others[i]
            source = sub_group(tab)
        elif actions[idx] == "Другой проект…":
            i = await self.choose(
                window,
                "Выбери проект",
                "Все его вкладки в этом разделе переедут вместе",
                [f"{find_status(window, g)} › {plain(g)} ({len(members(window, g))})" for g in groups],
            )
            if i is None:
                return
            source = groups[i]
            tab = members(window, source)[0]
        moving = members(window, source) if whole else [tab]
        snapshot = [t.tab_id for t in moving]
        name = plain(source) if source else None
        old = group_name(tab)
        stages = [s for s in STAGES if not whole or s != old] + [None]
        detail = f"{old or 'Вне групп'} › {name or 'Без проекта'} · вкладок {len(moving)}"
        destinations = []
        for stage in stages:
            if not stage:
                destinations.append("Вне групп" + (" · снять группировку" if whole else ""))
                continue
            match = whole and any(plain(g) == name for g in subgroups(window, find_top(window, stage)))
            destinations.append(stage + (" · объединить" if match else ""))
        i = await self.choose(window, "Куда перенести?", detail, destinations)
        if i is None:
            return
        status = stages[i]
        if not whole and status:
            top = find_top(window, status)
            available = self.project_names(window, top) if top else self.memory.names(status)
            targets = list(dict.fromkeys(([name] if name else []) + available))
            options = targets + ["Без проекта", "Новый подпроект…"]
            j = await self.choose(window, status, "Выбери проект для чата", options)
            if j is None:
                return
            if j == len(targets) + 1:
                name = await iterm2.TextInputAlert(
                    "Новый подпроект", status, "Название", "", window.window_id
                ).async_run(self.connection)
                name = (name or "").strip()
                if not name:
                    return
            else:
                name = targets[j] if j < len(targets) else None
        async with self.lock:
            await self.app.async_refresh()
            current = self.app.get_window_by_id(window.window_id)
            by_id = {t.tab_id: t for t in current.tabs} if current else {}
            if not all(k in by_id for k in snapshot):
                raise RuntimeError("Одна из вкладок закрыта. Повтори выбор.")
            selected = [by_id[k] for k in snapshot]
            if whole:
                group = sub_group(selected[0])
                if (
                    not group
                    or group.group_id != source.group_id
                    or plain(group) != name
                    or group_name(selected[0]) != old
                    or {t.tab_id for t in members(current, group)} != set(snapshot)
                ):
                    raise RuntimeError("Проект изменился. Повтори выбор.")
            await self.place(current, selected, status, name)
        await self.redraw_all()

    async def run_transfer(self, session_id, shortcut=None):
        try:
            if shortcut is None:
                await self.transfer_menu(session_id)
            else:
                await self.move(session_id, *shortcut)
        except Exception as error:
            log("ошибка переноса\n" + traceback.format_exc())
            await self.redraw_all()
            await iterm2.Alert("Перенос не завершён", str(error)).async_run(self.connection)

    async def tab_title(self, tab):
        try:
            return bare_title(await tab.async_get_variable("title") or "") or "вкладка"
        except Exception:  # noqa: BLE001 — подпись в меню не должна ломать меню
            return "вкладка"

    def project_names(self, window, top):
        live = [plain(s) for s in subgroups(window, top)]
        return live + [n for n in self.memory.names(plain(top)) if n not in live]

    async def agent_menu(self, window):
        rows = await window_agents(window)
        priority = list(STATES)
        rows.sort(key=lambda r: priority.index(r[3]) if r[3] in STATES else len(priority))
        alert = iterm2.Alert(
            "Агенты окна",
            "Выбери чат для перехода." if rows else "В этом окне нет активных сессий Codex и Claude.",
            window.window_id,
        )
        for tab, _, glyph, state in rows:
            project = sub_group(tab)
            where = group_name(tab) or "Вне групп"
            if project:
                where += " › " + plain(project)
            title = (await self.tab_title(tab)).split(" | ")[0][:28]
            alert.add_button(
                f"{AGENT_NAMES.get(glyph, glyph)} · {STATES.get(state, 'нет статуса')} · {where} › {title}"
            )
        alert.add_button("Отмена")
        index = await alert.async_run(self.connection) - 1000
        if 0 <= index < len(rows):
            await self.app.async_refresh()
            target = self.app.get_session_by_id(rows[index][1].session_id)
            if target is not None:
                await target.async_activate(select_tab=True, order_window_front=True)

    async def sub_menu(self, session_id):
        await self.app.async_refresh()
        window, tab = self.find(session_id)
        top = top_group(tab)
        if top is None:
            return
        here = sub_group(tab)
        title = await self.tab_title(tab)
        skip = set(self.placeholders)
        live = subgroups(window, top)
        options = []
        for group in live:
            if here is None or group.group_id != here.group_id:
                count = size(window, group, skip)
                options.append((f"В «{plain(group)}» ({count or 'пусто'})", "join", group.group_id))
        options += [
            (f"В «{n}» (пусто)", "revive", n)
            for n in self.memory.names(plain(top))
            if n not in {plain(g) for g in live}
        ]
        options.append(("⇄ Перенести чат или проект…", "transfer", None))
        options.append(("Новый подпроект…", "new", None))
        options.append(("Агенты окна…", "agents", None))
        if here is not None:
            options.append((f"Убрать из «{plain(here)}» (подпроект останется)", "lift", None))
            count = size(window, here, skip)
            if count > 1:
                options.append(
                    (
                        f"Вернуть все {count} вкладки из «{plain(here)}» в «{plain(top)}»",
                        "dissolve",
                        here.group_id,
                    )
                )
        if self.project_names(window, top):
            options.append(("Удалить подпроект…", "delete", None))
        options.append(("Отмена", None, None))
        where = f"{plain(top)} › {plain(here)}" if here is not None else plain(top)
        alert = iterm2.Alert(
            f"Подпроекты в «{plain(top)}»", f"Вкладка «{title}» сейчас: {where}.", window.window_id
        )
        for text, _, _ in options:
            alert.add_button(text)
        index = await alert.async_run(self.connection) - 1000
        if not 0 <= index < len(options) or options[index][1] is None:
            return
        _, action, target_id = options[index]

        if action == "transfer":
            await self.run_transfer(session_id)
            return
        if action == "agents":
            await self.agent_menu(window)
            return
        if action == "delete":
            await self.delete_menu(session_id, window, top)
            return
        new_name = None
        if action == "revive":
            action, new_name = "new", target_id
        elif action == "new":
            new_name = await iterm2.TextInputAlert(
                f"Новый подпроект в «{plain(top)}»",
                f"Вкладка «{title}» переедет в него.",
                "Название подпроекта",
                "",
                window.window_id,
            ).async_run(self.connection)
            new_name = (new_name or "").strip()
            if not new_name:
                return

        await self.apply(session_id, action, target_id, new_name)

    async def delete_menu(self, session_id, window, top):
        names = self.project_names(window, top)
        alert = iterm2.Alert(
            f"Удалить подпроект в «{plain(top)}»",
            f"Вкладки из подпроекта останутся в «{plain(top)}».",
            window.window_id,
        )
        for name in names:
            alert.add_button(f"Удалить «{name}»")
        alert.add_button("Отмена")
        index = await alert.async_run(self.connection) - 1000
        if 0 <= index < len(names):
            await self.delete_subproject(session_id, plain(top), names[index])

    async def delete_subproject(self, session_id, status, name):
        async with self.lock:
            self.memory.forget(status, name)
            self.memory.save()
            await self.app.async_refresh()
            for window in self.windows():
                for group in subgroups(window, find_top(window, status)):
                    if plain(group) != name:
                        continue
                    self.live.pop(group.group_id, None)
                    self.memory.seen.pop(group.group_id, None)
                    for tab in members(window, group):
                        if tab_session(tab) in self.placeholders:
                            await self.close_placeholder(tab)
                        else:
                            await tab.async_remove_from_tab_group()
            log(f"удалён подпроект: {status} › {name}")
        await self.redraw_all()

    async def apply(self, session_id, action, target_id=None, new_name=None):
        # Пока открыто меню, раскладка могла измениться: берём свежие объекты.
        await self.app.async_refresh()
        window, tab = self.find(session_id)
        top = top_group(tab)
        if top is None:
            return
        if action == "lift":
            if sub_group(tab) is not None:
                await tab.async_remove_from_tab_group()
        elif action == "dissolve":
            group = next((g for g in window.tab_groups if g.group_id == target_id), None)
            for member in members(window, group) if group is not None else []:
                if tab_session(member) not in self.placeholders:
                    await member.async_remove_from_tab_group()
        elif action == "join":
            target = next((s for s in subgroups(window, top) if s.group_id == target_id), None)
            if target is not None:
                await tab.async_add_to_tab_group(target)
        elif action == "new":
            same = next((s for s in subgroups(window, top) if plain(s) == new_name), None)
            if same is not None:
                await tab.async_add_to_tab_group(same)
            else:
                await window.async_create_tab_group(
                    child_title(new_name), [tab], self.sub_color(top), parent=top
                )
        await self.redraw_all()

    async def watch_layout(self):
        async with iterm2.LayoutChangeMonitor(self.connection) as monitor:
            while True:
                await monitor.async_get()
                await self.redraw_all()

    async def watch_focus(self):
        async with iterm2.FocusMonitor(self.connection) as monitor:
            while True:
                update = await monitor.async_get_next_update()
                if update.selected_tab_changed:
                    tab = self.app.get_tab_by_id(update.selected_tab_changed.tab_id)
                    if tab is not None:
                        await self.bump(tab.sessions)
                elif update.active_session_changed:
                    session = self.app.get_session_by_id(update.active_session_changed.session_id)
                    if session is not None:
                        await self.bump([session])


def find_status(window, group):
    parent = next((g for g in window.tab_groups if g.group_id == group.parent_group_id), None)
    return plain(parent) if parent is not None else None


def group_label(window, tab, name, short, dot, remembered=(), skip=frozenset(), return_to=None):
    """Варианты подписи кнопки группы, от подробного к короткому.

    remembered: подпроекты статуса из памяти; skip: сессии-заглушки, их не считаем.
    """
    if window is None:
        return f"{dot} {short} 0"
    count = sum(1 for t in window.tabs if group_name(t) == name and tab_session(t) not in skip)
    current = tab is not None and group_name(tab) == name
    base = f"{'▸ ' if current else ''}{dot} {short} {count}"
    if name is None:
        return base
    subs = subgroups(window, find_top(window, name))
    empty = [n for n in remembered if n not in {plain(s) for s in subs}]
    total = len(subs) + len(empty)
    if not current:
        if return_to:
            return [f"{base} › ↩ {return_to}", base]
        return [f"{base} · подпр. {total}", base] if total else base
    if not total:
        return [f"{base} › ＋", base]
    here = sub_group(tab)
    marked = [
        f"{'▸' if here is not None and s.group_id == here.group_id else ''}{plain(s)} {size(window, s, skip)}"
        for s in subs
    ] + [f"{n} 0" for n in empty]
    brief = f"{plain(here)} {size(window, here, skip)}" if here is not None else f"подпр. {total}"
    return [f"{base} › " + " · ".join(marked), f"{base} › {brief}", base]


async def register(connection, tabs, key, title, short, color):
    name = None if key == "none" else title
    dot = f"{next(i for i, row in enumerate(GROUPS, 1) if row[0] == key):02d}"
    short = {"work": "В работе"}.get(key, short)

    async def label(knobs, session_id=iterm2.Reference("id"), version=iterm2.Reference(VERSION_VAR + "?")):
        window, tab = tabs.find(session_id)
        variants = group_label(
            window,
            tab,
            name,
            short,
            dot,
            tabs.memory.names(name) if name else (),
            frozenset(tabs.placeholders),
            tabs.projects.choice(tab, name, tabs.memory),
        )

        # Leave room for all counters and the agent launchers.
        brief = variants[-1] if isinstance(variants, list) else variants
        tiny = brief.replace(short, {"work": "Работа", "none": "Вне"}.get(key, short))
        choices = list(variants) if isinstance(variants, list) else [brief]
        counts = tabs.running.get(window.window_id, {}).get(name) if window else None
        if counts:
            # In a narrow status bar keep project identities ahead of total tab counts.
            compact = project_summary(counts)
            here = "▸ " if tab and group_name(tab) == name else ""
            return list(
                dict.fromkeys(
                    [
                        brief + "  " + project_summary(counts, verbose=True),
                        brief + "  " + compact,
                        here + short + " " + compact,
                        here
                        + {"work": "Р", "review": "Выч", "none": "Вне"}.get(key, short[0])
                        + " "
                        + compact,
                        here + short + " 🟢" + str(sum(counts.values())),
                    ]
                )
            )
        return list(dict.fromkeys(choices + [tiny, tiny.replace(dot + " ", "")]))

    label.__name__ = f"tab_group_label_{key}"
    component = iterm2.StatusBarComponent(
        short_description=f"Группа: {title}",
        detailed_description=f"Число вкладок в группе «{title}»; щелчок переносит вкладку в неё, "
        "щелчок по своей группе открывает подпроекты",
        knobs=[],
        exemplar=f"▸ ● {short} 12",
        update_cadence=None,
        identifier=f"{ID_PREFIX}.tab-group.{key}",
    )

    async def on_click(session_id):
        await tabs.app.async_refresh()
        _, tab = tabs.find(session_id)
        if name is not None and tab is not None and group_name(tab) == name:
            log(f"меню подпроектов: {name}")
            tabs.spawn(tabs.sub_menu(session_id))
            return
        if tab is not None and name is None and group_name(tab) is None:
            tabs.spawn(tabs.run_transfer(session_id))
        else:
            tabs.spawn(tabs.run_transfer(session_id, (name, color)))

    await component.async_register(
        connection, iterm2.StatusBarRPC(label), onclick=logged(on_click, f"группа {short}")
    )
    tabs.bar_items.append(bar_item(component, label.__name__, color or "#80DDD4", True))


async def register_transfer(connection, tabs):
    async def transfer_label(knobs):
        return ["⇄ Перенос", "⇄"]

    component = iterm2.StatusBarComponent(
        short_description="Перенести чат или проект",
        detailed_description="Перенос чата или всех вкладок проекта в другой раздел",
        knobs=[],
        exemplar="⇄ Перенос",
        update_cadence=None,
        identifier=ID_PREFIX + ".transfer",
    )

    async def click(session_id):
        tabs.spawn(tabs.run_transfer(session_id))

    await component.async_register(
        connection, iterm2.StatusBarRPC(transfer_label), onclick=logged(click, "перенос")
    )
    item = bar_item(component, "transfer_label", "#FFD071")
    item["configuration"]["knobs"]["base: priority"] = 10
    tabs.bar_items.append(item)


async def register_launcher(connection, tabs, key, title, color, command):
    async def label(knobs):
        return title

    label.__name__ = f"ai_launcher_label_{key}"
    component = iterm2.StatusBarComponent(
        short_description=f"Запуск: {title}",
        detailed_description=(
            "Выбрать или добавить локального агента"
            if command is None
            else "Запустить в новой вкладке " + shlex.join(command)
        ),
        knobs=[],
        exemplar=title,
        update_cadence=None,
        identifier=f"{ID_PREFIX}.ai.{key}",
    )

    async def on_click(session_id):
        window, _ = tabs.find(session_id)
        window = window or tabs.app.current_terminal_window
        if command:
            await open_agent_tab(window, command)
        else:
            tabs.spawn(other_agent(connection, window))

    await component.async_register(
        connection, iterm2.StatusBarRPC(label), onclick=logged(on_click, f"запуск {title}")
    )
    path = os.pathsep.join(
        [os.environ.get("PATH", ""), "/opt/homebrew/bin", "/usr/local/bin", str(Path.home() / ".local/bin")]
    )
    if command is None or shutil.which(command[0], path=path):
        tabs.bar_items.append(bar_item(component, label.__name__, color))


async def main(connection):
    tabs = Tabs(connection, await iterm2.async_get_app(connection))
    tabs.auto_emoji = AUTO_EMOJI
    try:
        await setup_sidebar(connection)
    except Exception as error:
        log(f"настройка панели вкладок: {error}")
    await tabs.load_placeholders()
    for key, title, short, color in GROUPS:
        await register(connection, tabs, key, title, short, color)
    await register_transfer(connection, tabs)
    for key, title, color, command in LAUNCHERS:
        await register_launcher(connection, tabs, key, title, color, command)
    await tabs.paint_groups()
    await tabs.redraw_all()
    await asyncio.gather(
        tabs.watch_layout(), tabs.watch_focus(), watch_agent_icons(connection, tabs), tabs.watch_activity()
    )


if __name__ == "__main__":
    iterm2.run_forever(main)
