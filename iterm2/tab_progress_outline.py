#!/usr/bin/env python3
"""Бегущая обводка вкладки, пока агент работает.

iTerm рисует обводку вкладки по сигналу прогресса OSC 9;4. Claude Code шлёт его
один раз в начале хода, а iTerm прячет индикатор без обновлений, поэтому обводка
гаснет почти сразу. Скрипт раз в 3 секунды повторяет сигнал «работаю» каждой
сессии в статусе working и снимает обводку, когда статус меняется (done,
waiting, idle, background). Статус вкладкам Claude Code ставят хуки Claude Code
Integration iTerm, Codex сообщает его iTerm сам; скрипт статус только читает.
Сессии без статуса агента он не трогает.

  python3 tab_progress_outline.py --dry   показать, что будет сделано, ничего не меняя
"""

import asyncio
import logging
import os
import sys

import iterm2

WORKING = {"working"}
INTERVAL = 3.0
START = b"\x1b]9;4;3;0\x07"  # индикатор без процентов: бегущая обводка
STOP = b"\x1b]9;4;0;0\x07"
LOG_PATH = os.path.expanduser("~/Library/Logs/iterm-tab-progress-outline.log")

log = logging.getLogger("tab_progress_outline")


def decide(status, lit):
    """start: повторить сигнал, stop: снять свою обводку, None: не трогать."""
    if status in WORKING:
        return "start"
    if lit:
        return "stop"
    return None


async def sessions(app):
    await app.async_refresh()
    for window in app.windows:
        for tab in window.tabs:
            for session in tab.sessions:
                yield tab, session


async def tick(app, lit):
    seen = set()
    async for _, session in sessions(app):
        sid = session.session_id
        seen.add(sid)
        try:
            action = decide(await session.async_get_variable("status"), sid in lit)
            if action == "start":
                await session.async_inject(START)
                lit.add(sid)
            elif action == "stop":
                await session.async_inject(STOP)
                lit.discard(sid)
        except iterm2.RPCException:
            # Сессию закрыли во время прохода: обычное дело, остальные сессии проход не теряют.
            lit.discard(sid)
    lit.intersection_update(seen)


async def dry(connection):
    app = await iterm2.async_get_app(connection)
    async for tab, session in sessions(app):
        status = await session.async_get_variable("status")
        title = (await tab.async_get_variable("title") or "")[:40]
        print(f"{tab.tab_id:>4} {str(status):<11} {decide(status, False) or '-':<6} {title}")


async def main(connection):
    app = await iterm2.async_get_app(connection)
    lit = set()
    log.info("запущен, интервал %s с", INTERVAL)
    while True:
        try:
            await tick(app, lit)
        except Exception:
            log.exception("проход")
        await asyncio.sleep(INTERVAL)


if __name__ == "__main__":
    if "--dry" in sys.argv:
        iterm2.run_until_complete(dry)
    else:
        logging.basicConfig(
            filename=LOG_PATH, level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
        )
        iterm2.run_forever(main)
