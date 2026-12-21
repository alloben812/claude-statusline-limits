import shlex
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import tab_group_buttons as p


class Portable(IsolatedAsyncioTestCase):
    async def test_bar(self):
        t = SimpleNamespace(bar_items=[])
        with (
            patch.object(p.iterm2.StatusBarComponent, "async_register", AsyncMock()),
            patch.object(p.shutil, "which", return_value=None),
        ):
            for args in p.GROUPS:
                await p.register(None, t, *args)
            await p.register_transfer(None, t)
            for args in p.LAUNCHERS:
                await p.register_launcher(None, t, *args)
        self.assertEqual(len(t.bar_items), len(p.GROUPS) + 2)
        original = {"components": [{"class": "user-clock"}], "custom": 42}
        result = p.merged_layout(original, t.bar_items)
        self.assertEqual(len(result["components"]), len(t.bar_items) + 1)
        self.assertEqual(p.merged_layout(result, t.bar_items), result)
        self.assertEqual(result["components"][0], original["components"][0])
        self.assertEqual(result["custom"], 42)
        self.assertEqual(p.item_id(result["components"][-1]), p.ID_PREFIX + ".ai.other")

    async def test_upgrade_inserts_review_without_replacing_profile_items(self):
        t = SimpleNamespace(bar_items=[])
        with patch.object(p.iterm2.StatusBarComponent, "async_register", AsyncMock()):
            for args in p.GROUPS:
                await p.register(None, t, *args)
        keys = ["focus", "work", "review", "queue", "pause", "none"]
        ids = [p.ID_PREFIX + ".tab-group." + key for key in keys]
        self.assertEqual([p.item_id(item) for item in t.bar_items], ids)
        clock = {"class": "user-clock"}
        previous = [i for i in t.bar_items if p.item_id(i) != ids[2]]
        previous[1] = {**previous[1], "custom": True}
        old = {"components": [clock, *previous, clock], "custom": 7}
        layout = p.merged_layout(old, t.bar_items)
        self.assertEqual(layout["components"], [clock, *previous[:2], t.bar_items[2], *previous[2:], clock])
        self.assertEqual(old["components"], [clock, *previous, clock])
        self.assertEqual(p.merged_layout(layout, t.bar_items), layout)

    def test_command(self):
        args = ["agent", "--model", "a b; exit", "$(test)"]
        cmd = p.launch_command(args, Path("/a b/c'd"))
        self.assertEqual(shlex.split(shlex.split(cmd)[2].split(" && ")[1].split("; exec")[0]), args)
        with self.assertRaises(ValueError):
            p.launch_command(["x\ny"], Path.home())
        with patch.dict(p.AGENTS, {"Other": ["my-cli"]}):
            self.assertEqual(p.agent_name("my-cli"), "Other")

    async def test_sidebar_restore(self):
        prefs = {k: None for k in p.PREFS}

        async def get(c, k):
            return prefs[k.value]

        async def put(c, k, v):
            prefs[k] = v

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(p, "STATE", Path(tmp)),
            patch.object(p.iterm2, "async_get_preference", get),
            patch.object(p.iterm2, "async_set_preference", put),
        ):
            await p.setup_sidebar(None)
            self.assertEqual(prefs, p.PREFS)
            prefs["LeftTabBarWidth"] = 255
            await p.setup_sidebar(None)
            await p.setup_sidebar(None, restore=True)
            self.assertEqual(prefs["LeftTabBarWidth"], 255)
            self.assertIsNone(prefs["TabViewType"])

    async def test_new_session_layout(self):
        props = {"Status Bar Layout": {"components": []}}
        session = SimpleNamespace(
            async_get_profile=AsyncMock(
                return_value=SimpleNamespace(all_properties=props, status_bar_enabled=False)
            ),
            async_get_variable=AsyncMock(return_value=None),
            async_set_variable=AsyncMock(),
            async_set_profile_properties=AsyncMock(),
        )
        await p.setup_bar(session, [{"class": "clock"}])
        values = session.async_set_profile_properties.await_args.args[0].values
        self.assertEqual(p.json.loads(values["Status Bar Layout"]), {"components": [{"class": "clock"}]})
        self.assertTrue(p.json.loads(values["Show Status Bar"]))

    def test_custom_styles(self):
        with patch.dict(p.PROJECT_COLORS, {"demo": ["🎨", "#008877", "#334455"]}):
            label = p.child_title("demo")
            self.assertIn("🎨", label)
        self.assertEqual(p.plain(SimpleNamespace(name=label, parent_group_id="root")), "demo")
