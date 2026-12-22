import asyncio
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import tab_group_buttons as p


class Activity(IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Obj(group_id="1", parent_group_id=None, name=p.HEADINGS["Очередь"], collapsed=False)
        self.project = Obj(group_id="2", parent_group_id="1", name=p.child_title("Frontend"))
        for g in [self.root, self.project]:
            g.async_set_name = AsyncMock(side_effect=lambda text, group=g: setattr(group, "name", text))
        self.window = Obj(window_id="w", tabs=[], tab_groups=[self.root, self.project])
        self.app = Obj(windows=[self.window], async_refresh=AsyncMock())
        self.tabs = p.Tabs(None, self.app)

    def add(self, job, state):
        data = {"jobName": job, "status": state}
        session = Obj(
            session_id=str(len(self.window.tabs)),
            async_get_variable=AsyncMock(side_effect=data.get),
            async_activate=AsyncMock(),
            async_set_variable=AsyncMock(),
        )
        tab = Obj(
            tab_id=session.session_id,
            current_session=session,
            tab_group_parent=self.root,
            tab_group=self.project,
            sessions=[session],
            async_get_variable=AsyncMock(return_value="Название"),
        )
        self.window.tabs.append(tab)
        return session, data

    async def refresh(self):
        await self.tabs.style_sidebar(activity_only=True)
        self.assertEqual(p.plain(self.project), "Frontend")
        self.assertEqual(p.plain(self.root), "Очередь")

    async def test_transitions(self):
        self.add("zsh", "working")
        _, data = self.add("codex", "idle")
        await self.refresh()
        self.project.async_set_name.assert_not_awaited()
        for state in ("working", "waiting", "background", "error", "done"):
            data["status"] = state
            await self.refresh()
            self.assertIn(p.STATES[state], self.project.name)
            self.assertEqual(self.root.name, p.HEADINGS["Очередь"])
            await self.refresh()
            self.assertEqual(self.project.name.count(p.ACTIVITY_SEP), 1)
        self.root.collapsed = True
        await self.refresh()
        self.assertIn("готово", self.root.name)
        data["status"] = "idle"
        await self.refresh()
        self.assertEqual(self.project.name, p.child_title("Frontend"))
        self.assertEqual(self.root.name, p.HEADINGS["Очередь"])

    async def test_jump(self):
        other, _ = self.add("codex", "working")
        target, _ = self.add("claude", "waiting")
        await self.refresh()
        self.assertIn("ждёт ответа", self.project.name)
        self.assertIn("🟢1", self.project.name)
        self.app.get_session_by_id = lambda sid: [other, target][int(sid)]
        with patch.object(p.iterm2, "Alert") as alert:
            alert.return_value.async_run = AsyncMock(return_value=1000)
            await self.tabs.agent_menu(self.window)
            self.assertIn("Claude", alert.return_value.add_button.call_args_list[0].args[0])
        target.async_activate.assert_awaited_once()
        other.async_activate.assert_not_awaited()

    async def test_first_agent_names_project_emoji_once(self):
        self.tabs.auto_emoji = True
        with tempfile.TemporaryDirectory() as folder, patch.dict(p.PROJECT_COLORS, clear=True):
            config = Path(folder) / "config.json"
            config.write_text('{"workdir": "~"}', encoding="utf8")
            ask = AsyncMock(return_value="🎨")
            with patch.object(p, "CONFIG", config), patch.object(p, "ask_emoji", ask), patch.object(p, "log"):
                await self.refresh()
                ask.assert_not_awaited()
                self.add("claude", "working")
                for _ in range(2):
                    await self.refresh()
                    await asyncio.gather(*self.tabs.tasks)
                ask.assert_awaited_once_with("Frontend", set())
                self.assertIn("🎨", self.project.name)
                data = json.loads(config.read_text(encoding="utf8"))
                self.assertEqual((data["workdir"], data["styles"]["Frontend"][0]), ("~", "🎨"))
                ask.return_value = None
                await self.tabs.name_emoji("Offline")
                self.assertIn(p.style_for("Offline")[0], p.SPARE_EMOJI)
                self.assertNotIn("Offline", json.loads(config.read_text(encoding="utf8"))["styles"])

    def test_emoji_answer_is_checked(self):
        for good in ("🤖", "shell noise\n🛠️\n", "👩‍💻"):
            self.assertEqual(p.clean_emoji(good, set()), good.strip().splitlines()[-1])
        for bad in ("", "Вот: 🤖", "ok", "📁", "🎨", "🤖 🤖"):
            self.assertIsNone(p.clean_emoji(bad, {"🎨"}))

    async def test_npm_claude_counts_as_claude(self):
        self.assertEqual(p.job_glyph("claude.exe"), p.GLYPHS["claude"])
        self.assertEqual(p.agent_name("claude.exe"), "Claude")
        self.assertIsNone(p.job_glyph(None))
        self.add("claude.exe", "working")
        await self.refresh()
        self.assertIn("🟢1", self.project.name)

    async def test_two_projects_live_after_transfer(self):
        second = Obj(group_id="3", parent_group_id="1", name=p.child_title("Clips"))
        second.async_set_name = AsyncMock(side_effect=lambda text: setattr(second, "name", text))
        self.window.tab_groups.append(second)
        self.add("codex", "working")
        _, data = self.add("codex", "working")
        self.add("claude", "working")
        self.add("claude", "done")
        self.window.tabs[2].tab_group = second
        self.root.collapsed = True
        await self.refresh()
        self.assertEqual(self.tabs.running["w"]["Очередь"], {"Frontend": 2, "Clips": 1})
        self.assertIn("🟢2", self.project.name)
        self.assertIn("🟢1", second.name)
        self.assertIn("Front", self.root.name)
        self.assertIn("Clips", self.root.name)
        self.tabs.find = lambda sid: (self.window, self.window.tabs[int(sid)])
        with patch.object(p.iterm2.StatusBarComponent, "async_register", AsyncMock()) as rpc:
            await p.register(None, self.tabs, *next(group for group in p.GROUPS if group[0] == "queue"))
            label = rpc.await_args.args[1]
        self.assertIn("Frontend 2 Clips 1", (await label({}, "0", 1))[0])
        self.window.tabs[1].tab_group = second
        await self.refresh()
        self.assertIn("🟢1", self.project.name)
        self.assertIn("🟢2", second.name)
        self.assertIn("Frontend 1 Clips 2", (await label({}, "0", 2))[0])
        self.assertEqual(p.plain(second), "Clips")
        data["status"] = "done"
        await self.refresh()
        self.assertIn("🟢1", second.name)
        self.assertNotIn("+1", second.name)

    async def test_review_button_counts_agents_after_move(self):
        self.add("codex", "working")
        self.add("claude", "idle")
        self.tabs.find = lambda sid: (self.window, self.window.tabs[int(sid)])
        with patch.object(p.iterm2.StatusBarComponent, "async_register", AsyncMock()) as rpc:
            await p.register(None, self.tabs, *next(group for group in p.GROUPS if group[0] == "review"))
            label = rpc.await_args.args[1]
        await self.refresh()
        self.assertIn("03 Вычитка 0", await label({}, "0", 1))
        self.root.name = p.HEADINGS["Вычитка"]
        self.root.collapsed = True
        await self.tabs.style_sidebar(activity_only=True)
        variants = await label({}, "0", 2)
        self.assertTrue(variants[0].startswith("▸ 03 Вычитка 2"))
        self.assertIn("Frontend 1", variants[0])
        self.assertIn("▸ Выч 🟢", " ".join(variants))
        self.assertEqual(self.tabs.running["w"]["Очередь"], {})
        self.assertEqual(p.plain(self.root), "Вычитка")
        self.assertIn("🟢", self.root.name)
