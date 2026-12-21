from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import tab_group_buttons as panel


class Colors(IsolatedAsyncioTestCase):
    def test_labels(self):
        for i, (name, heading) in enumerate(panel.HEADINGS.items(), 1):
            self.assertIn(name.upper(), heading)
            for old in (
                f"{i:02d}   {name.upper()}",
                heading,
                name,
                f"{name.upper()}   ·   {i:02d}",
                panel.legacy_section(i, name, False),
                panel.legacy_section(i, name, True) + panel.ACTIVITY_SEP + "работает",
                panel.section_title(i, name, True, True) + panel.ACTIVITY_SEP + "работает",
                panel.section_title(i, name, False, True),
            ):
                self.assertEqual(panel.plain(SimpleNamespace(name=old, parent_group_id=None)), name)
        self.assertIn(panel.FREE_LABEL, panel.FREE_LABELS)
        self.assertIn("ВНЕ ГРУПП   ·   05   ·   Терминал", panel.FREE_LABELS)
        for name in ("Frontend", "Backend", "Demo"):
            icon, edge, tint = panel.style_for(name)
            for title in (
                name,
                " ↳  " + name,
                " " + icon + "  " + name,
                icon + "  " + name,
                "╰─ " + icon + "  " + name,
                panel.child_title(name),
            ):
                group = SimpleNamespace(name=title, parent_group_id="1")
                self.assertEqual(panel.plain(group), name)
                self.assertEqual(panel.child_title(panel.plain(group)), "\u2003" + icon + "\u2062  " + name)
        self.assertEqual(len({x[1] for x in panel.PALETTE}), 6)

    def test_migrate_five_section_windows(self):
        self.assertEqual(
            panel.STAGES,
            {"Фокус на сегодня": 1, "В работе": 2, "Вычитка": 3, "Очередь": 4, "Пауза": 5},
        )
        for number, title in enumerate(("Фокус на сегодня", "В работе", "Очередь", "Пауза"), 1):
            for band in (
                f"{number:02d}   {title.upper()}",
                f"{title.upper()}   ·   {number:02d}",
                panel.legacy_section(number, title, True),
                "\u2003" + title.upper() + chr(0xF6C60 + (number - 1) * 2),
                title.upper() + chr(0xF6C61 + (number - 1) * 2) + panel.ACTIVITY_SEP + "работает",
            ):
                self.assertEqual(panel.plain(SimpleNamespace(name=band, parent_group_id=None)), title)
        self.assertIn("\u2003ВНЕ ГРУПП\U000f6c69   ·   Терминал", panel.FREE_LABELS)
        self.assertIn("ВНЕ ГРУПП   ·   06   ·   Терминал", panel.FREE_LABELS)
        self.assertTrue(panel.FREE_LABEL.startswith(panel.section_title(6, "Вне групп", True)))
        self.assertEqual(set(panel.SUBTLE), set(panel.STAGES))

    async def test_tree(self):
        for original, name, expected in [
            (None, "Chat", panel.AUTO_TITLE),
            (None, " ", panel.SHELL_TITLE),
            ("Мой проект", "Default", "Мой проект"),
        ]:
            state = {"titleOverrideFormat": original, "currentSession.presentationName": name}
            tab = SimpleNamespace(
                async_get_variable=AsyncMock(side_effect=state.get),
                async_set_title=AsyncMock(side_effect=lambda text: state.update(titleOverrideFormat=text)),
            )
            for lead in (*panel.TAB_LEADS, panel.TAB_LEADS[1]):
                await panel.style_tab_title(tab, lead)
                self.assertEqual(state["titleOverrideFormat"], lead + expected)
            self.assertEqual(tab.async_set_title.await_count, 2)
            await panel.style_tab_title(tab, "")
            self.assertEqual(state["titleOverrideFormat"], original or "")

    async def test_tree_migration(self):
        for old in panel.LEGACY_TAB_LEADS:
            new = panel.TAB_LEADS[0 if "├" in old else 1] + panel.GLYPHS["codex"] + "\u2002"
            for base in ("Тестирование", panel.AUTO_TITLE, panel.SHELL_TITLE):
                tab = SimpleNamespace(
                    async_get_variable=AsyncMock(return_value=old + base), async_set_title=AsyncMock()
                )
                await panel.style_tab_title(tab, new)
                tab.async_set_title.assert_awaited_once_with(new + base)
                self.assertEqual(panel.bare_title(new + base), base)

    @patch("os.path.exists", return_value=True)
    async def test_inline_icon(self, exists):
        profile = SimpleNamespace(icon_mode=2, custom_icon_path=panel.CODEX_ICON)
        session = SimpleNamespace(
            async_get_profile=AsyncMock(return_value=profile),
            async_get_variable=AsyncMock(return_value="1"),
            async_set_variable=AsyncMock(),
            async_set_profile_properties=AsyncMock(),
        )
        with patch.object(panel.os.path, "isfile", return_value=True):
            self.assertEqual(await panel.sync_agent_icon(session, "codex", True), panel.GLYPHS["codex"])
            self.assertEqual(
                str(session.async_set_profile_properties.await_args.args[0].values["Icon"]), "0"
            )
            profile.icon_mode = 0
            session.async_set_profile_properties.reset_mock()
            self.assertEqual(await panel.sync_agent_icon(session, "2.1.346", True), panel.GLYPHS["claude"])
            session.async_set_profile_properties.assert_not_awaited()
            await panel.sync_agent_icon(session, "codex", False)
            self.assertEqual(
                str(session.async_set_profile_properties.await_args.args[0].values["Icon"]), "2"
            )
            profile.icon_mode, profile.custom_icon_path = 2, "/personal.png"
            session.async_set_profile_properties.reset_mock()
            self.assertIsNone(await panel.sync_agent_icon(session, "codex", True))
            session.async_set_profile_properties.assert_not_awaited()

    async def test_tints(self):
        own = panel.style_for("Backend")[2]
        other = panel.style_for("Frontend")[2]
        profile = SimpleNamespace(use_tab_color=True, tab_color=panel.iterm2.Color.from_hex(own))
        s = SimpleNamespace(
            async_get_profile=AsyncMock(return_value=profile),
            async_get_variable=AsyncMock(return_value=None),
            async_set_variable=AsyncMock(),
            async_set_profile_properties=AsyncMock(),
        )
        await panel.tint_session(s, other)
        s.async_set_profile_properties.assert_not_awaited()
        s.async_get_variable.return_value = own
        await panel.tint_session(s, own)
        s.async_set_profile_properties.assert_not_awaited()
        await panel.tint_session(s, None)
        s.async_set_variable.assert_awaited_once_with(panel.TINT_MARK, "")
        s.async_set_profile_properties.assert_awaited_once()

    @patch("os.path.exists", return_value=True)
    async def test_codex_icon(self, exists):
        profile = SimpleNamespace(icon_mode=1, custom_icon_path="")
        s = SimpleNamespace(
            async_get_profile=AsyncMock(return_value=profile), async_set_profile_properties=AsyncMock()
        )
        await panel.sync_agent_icon(s, "codex")
        props = s.async_set_profile_properties.await_args.args[0].values
        self.assertEqual(str(props["Icon"]), "2")
        profile.icon_mode = 2
        profile.custom_icon_path = panel.OLD_CODEX_ICON
        s.async_set_profile_properties.reset_mock()
        await panel.sync_agent_icon(s, "codex")
        s.async_set_profile_properties.assert_awaited_once()
        profile.custom_icon_path = "/other.png"
        s.async_set_profile_properties.reset_mock()
        await panel.sync_agent_icon(s, "zsh")
        s.async_set_profile_properties.assert_not_awaited()
        profile.custom_icon_path = panel.CODEX_ICON
        await panel.sync_agent_icon(s, "zsh")
        self.assertEqual(str(s.async_set_profile_properties.await_args.args[0].values["Icon"]), "1")
