"""Remove only extension-owned decorations from live sessions on uninstall."""

import importlib.util
import json
import sys

import iterm2

spec = importlib.util.spec_from_file_location("installed_panel", sys.argv[1])
panel = importlib.util.module_from_spec(spec)
spec.loader.exec_module(panel)


async def clean_session(session):
    mark = await session.async_get_variable(panel.BAR_MARK)
    if mark:
        enabled, original = json.loads(mark)
        profile = await session.async_get_profile()
        layout = profile.all_properties.get("Status Bar Layout", {})
        keep = []
        for item in layout.get("components", []):
            ident = panel.item_id(item)
            if not ident or ident in original or not ident.startswith(panel.ID_PREFIX + "."):
                keep.append(item)
        props = iterm2.LocalWriteOnlyProfile()
        props._simple_set("Status Bar Layout", {**layout, "components": keep})
        props.set_status_bar_enabled(enabled)
        await session.async_set_profile_properties(props)
        await session.async_set_variable(panel.BAR_MARK, "")
    await panel.tint_session(session, None)
    if await session.async_get_variable(panel.INLINE_MARK):
        await panel.sync_agent_icon(session, "zsh")


async def main(connection):
    app = await iterm2.async_get_app(connection)
    for window in app.windows:
        if await window.async_get_variable(panel.TEST_WINDOW_VAR):
            continue
        roots = {
            g.group_id
            for g in window.tab_groups
            if not g.parent_group_id and panel.plain(g) in panel.STAGES
        }
        for group in window.tab_groups:
            if group.group_id in roots or group.parent_group_id in roots:
                await group.async_set_name(panel.plain(group))
        for tab in window.tabs:
            await panel.style_tab_title(tab, "")
            if await tab.async_get_variable(panel.FREE_MARK):
                if await tab.async_get_variable("title") in panel.FREE_LABELS:
                    await tab.async_set_title("")
                await tab.async_set_variable(panel.FREE_MARK, "")
            for session in tab.sessions:
                await clean_session(session)
    await panel.setup_sidebar(connection, restore=True)


if __name__ == "__main__":
    iterm2.run_until_complete(main)
