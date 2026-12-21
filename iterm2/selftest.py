#!/usr/bin/env python3
"""Самопроверка статусов и подпроектов вкладок iTerm2.

Открывает отдельное окно с пометкой TEST_WINDOW_VAR (установленный скрипт кнопок такие окна
пропускает и продолжает работать), сразу возвращает фокус в прежнее окно, гоняет сценарии
только в тестовом окне с временным файлом памяти и в конце закрывает окно. Рабочие вкладки,
настоящая память подпроектов и журнал не меняются.

Запуск Python-ом iTerm:
  bash install.sh --selftest
По умолчанию проверяется установленный скрипт из AutoLaunch. Код выхода 0, если всё прошло.
"""

import asyncio
import hashlib
import importlib.util
import os
import sys
import tempfile

import iterm2

sys.dont_write_bytecode = True  # не оставлять __pycache__ рядом с проверяемым скриптом

SCRIPT = (
    sys.argv[1]
    if len(sys.argv) > 1
    else os.path.expanduser("~/Library/Application Support/iTerm2/Scripts/AutoLaunch/tab_group_buttons.py")
)
spec = importlib.util.spec_from_file_location("tab_group_buttons_under_test", SCRIPT)
tgb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tgb)

with open(SCRIPT, "rb") as _file:
    print("проверяется", SCRIPT, "SHA-256", hashlib.sha256(_file.read()).hexdigest(), flush=True)
TMP = tempfile.mkdtemp(prefix="iterm-podproekty-selftest-")
tgb.LOG_PATH = os.path.join(TMP, "log.txt")
MEM = os.path.join(TMP, "memory.json")
fails = []
total = [0]


def check(condition, message):
    total[0] += 1
    print("OK  " if condition else "FAIL", message, flush=True)
    if not condition:
        fails.append(message)


def read(path):
    try:
        with open(path, encoding="utf-8") as file:
            return file.read()
    except OSError:
        return None


async def scenarios(connection, app, wid):
    T = tgb.Tabs(connection, app, MEM, scope={wid})

    def W():
        return app.get_window_by_id(wid)

    def tab_of(s):
        return app.get_window_and_tab_for_session(app.get_session_by_id(s))[1]

    def loc(s):
        t = tab_of(s)
        g = tgb.sub_group(t)
        return (tgb.group_name(t), tgb.plain(g) if g else None)

    def sub(status, name):
        w = W()
        return next((g for g in tgb.subgroups(w, tgb.find_top(w, status)) if tgb.plain(g) == name), None)

    async def settle():
        await T.redraw_all()
        await T.redraw_all()

    async def button(s, status):
        await T.move(s, status, tgb.group_color(status))
        await settle()

    async def drag_status(s, status):
        await app.async_refresh()
        await tab_of(s).async_add_to_tab_group(tgb.find_top(W(), status))
        await settle()

    async def drag_sub(s, status, name):
        await app.async_refresh()
        await tab_of(s).async_add_to_tab_group(sub(status, name))
        await settle()

    def label(s, status, short):
        return tgb.group_label(
            W(),
            tab_of(s),
            status,
            short,
            "●",
            T.memory.names(status),
            frozenset(T.placeholders),
            T.projects.choice(tab_of(s), status, T.memory),
        )

    s = [t.current_session.session_id for t in W().tabs]
    check(len(s) == 5, "0. в тестовом окне пять вкладок")

    await button(s[0], "В работе")
    await button(s[1], "В работе")
    await button(s[2], "В работе")
    await T.apply(s[0], "new", new_name="AI")
    await T.apply(s[1], "new", new_name="AI")
    await T.apply(s[2], "new", new_name="Docs")
    await settle()
    check(
        loc(s[0]) == ("В работе", "AI")
        and loc(s[1]) == ("В работе", "AI")
        and loc(s[2]) == ("В работе", "Docs"),
        "0. подготовка: AI из двух вкладок, Docs из одной",
    )

    await button(s[0], "Очередь")
    check(
        loc(s[0]) == ("Очередь", "AI"),
        "1. первый перенос кнопкой в «Очередь»: подпроект AI пришёл с вкладкой",
    )
    check(loc(s[1]) == ("В работе", "AI"), "1. вторая вкладка AI осталась на месте")

    await button(s[1], "Очередь")
    check(loc(s[1]) == ("Очередь", "AI"), "2. вторая вкладка пришла в «Очередь › AI»")
    check(sub("В работе", "AI") is None, "2. пустой «В работе › AI» убран из панели слева")
    check("AI" in T.memory.names("В работе"), "2. имя AI осталось в памяти статуса")
    text = label(s[2], "В работе", "Работа")[0]
    check(
        text.startswith("▸ ● Работа 1 › ")
        and sorted(text.split(" › ")[1].split(" · ")) == ["AI 0", "▸Docs 1"],
        f"2. строка сверху показывает пустой AI с нулём: {text}",
    )
    check(len(W().tabs) == 5, "2. служебных вкладок не появилось")

    await drag_status(s[0], "В работе")
    check(
        loc(s[0]) == ("В работе", "AI"),
        "3. мышью в корень «В работе»: подпроект AI вернулся вместе с вкладкой",
    )

    await button(s[3], "Очередь")
    check(loc(s[3]) == ("Очередь", None), "4. вкладка без подпроекта осталась в корне «Очереди»")
    await T.apply(s[3], "new", new_name="Other")
    await settle()
    await drag_sub(s[1], "Очередь", "Other")
    check(loc(s[1]) == ("Очередь", "Other"), "4. мышью в другой подпроект: выбор сменился на Other")
    await button(s[1], "В работе")
    check(loc(s[1]) == ("В работе", "AI"), "4. кнопкой в «В работе»: вернулась в свой AI")
    await button(s[1], "Очередь")
    check(loc(s[1]) == ("Очередь", "Other"), "4. кнопкой в «Очередь»: вернулась в свой Other")
    text = label(s[1], "В работе", "Работа")[0]
    check("↩ AI" in text, f"4. подсказка возврата на кнопке статуса: {text}")

    await T.apply(s[1], "lift")
    await settle()
    check(loc(s[1]) == ("Очередь", None), "5. «Убрать из Other»: вкладка в корне «Очереди»")
    await button(s[1], "В работе")
    await button(s[1], "Очередь")
    check(loc(s[1]) == ("Очередь", None), "5. после круга вернулась в корень «Очереди»")
    await button(s[1], "В работе")
    check(loc(s[1]) == ("В работе", "AI"), "5. в «В работе» выбор AI не тронут")

    await sub("В работе", "AI").async_set_name("AI-2")
    await settle()
    await button(s[0], "Пауза")
    check(
        loc(s[0]) == ("Пауза", "AI-2"), "6. после переименования первый перенос в «Паузу» несёт новое имя"
    )
    await button(s[0], "В работе")
    check(loc(s[0]) == ("В работе", "AI-2"), "6. обратно в «В работе › AI-2»")

    await T.delete_subproject(s[0], "В работе", "AI-2")
    await settle()
    check(
        sub("В работе", "AI-2") is None and loc(s[0]) == ("В работе", None),
        "7. удалён AI-2: вкладки в корне",
    )
    await button(s[0], "Пауза")
    await button(s[0], "В работе")
    check(loc(s[0]) == ("В работе", None), "7. удалённый подпроект не воскрес по старому маршруту")

    await button(s[2], None)
    check(
        loc(s[2]) == (None, None)
        and sub("В работе", "Docs") is None
        and "Docs" in T.memory.names("В работе"),
        "8. «Вне групп»: Docs убран слева и остался в памяти",
    )
    await button(s[2], "В работе")
    check(loc(s[2]) == ("В работе", "Docs"), "8. обратно: Docs вернулся вместе с вкладкой")

    odd = "Цена $5 \"x\" 'y' 100% `z`"
    await button(s[4], "В работе")
    await T.apply(s[4], "new", new_name=odd)
    await settle()
    await button(s[4], "Очередь")
    check(loc(s[4]) == ("Очередь", odd), "9. имя с $, кавычками и % переносится без искажений")

    before = {x: loc(x) for x in s}
    T = T2 = tgb.Tabs(connection, app, MEM, scope={wid})  # «перезапуск» скрипта
    await T2.load_placeholders()
    await settle()
    check({x: loc(x) for x in s} == before, "10. после перезапуска вкладки остались на местах")
    await button(s[2], "Очередь")
    check(loc(s[2]) == ("Очередь", "Docs"), "10. маршрут пережил перезапуск: Docs переехал в «Очередь»")

    await button(s[3], "Очередь")
    await T.apply(s[3], "new", new_name="X")
    await settle()
    await button(s[3], "В работе")
    await T.apply(s[3], "new", new_name="Y")
    await settle()
    await T.delete_subproject(s[3], "Очередь", "X")
    await settle()
    await button(s[3], "Очередь")
    check(loc(s[3]) == ("Очередь", "Y"), "11. после удаления «Очередь › X» вкладка принесла туда свой Y")
    await T.delete_subproject(s[3], "Очередь", "Y")
    await settle()
    await button(s[3], "В работе")
    await button(s[3], "Пауза")
    await T.delete_subproject(s[3], "Пауза", "Y")
    await settle()
    await button(s[3], "В работе")
    await button(s[3], "Пауза")
    check(loc(s[3]) == ("Пауза", None), "11. удалённый в «Паузе» Y не создался заново")
    await button(s[3], "В работе")
    text = label(s[3], "Пауза", "Пауза")
    text = text[0] if isinstance(text, list) else text
    check("↩ Y" not in text, f"11. подсказка «↩» не обещает удалённый Y: {text}")
    await button(s[3], "Пауза")
    await T.apply(s[3], "new", new_name="Y")
    await settle()
    check(not T.memory.is_deleted("Пауза", "Y"), "11. созданный вручную Y снял запрет")
    await button(s[3], "В работе")
    await button(s[3], "Пауза")
    check(loc(s[3]) == ("Пауза", "Y"), "11. после снятия запрета вкладка возвращается в новый «Пауза › Y»")

    await drag_status(s[2], "Пауза")
    check(
        loc(s[2]) == ("Пауза", "Docs"), "11. первый вход в «Паузу» перетаскиванием на заголовок принёс Docs"
    )

    # Select destinations through the actual menu logic with automatic answers.
    async def transfer(sid, *answers):
        prompts = iter(answers)

        async def choose(window, title, detail, items):
            prefix = next(prompts)
            return next(i for i, item in enumerate(items) if item.startswith(prefix))

        T.choose = choose
        await T.transfer_menu(sid)
        await settle()

    await transfer(s[0], "Только этот", "Очередь", "Без проекта")
    check(loc(s[0]) == ("Очередь", None), "12. явный выбор корня побеждает историю")
    for j, status in [(0, "Очередь"), (1, "Очередь"), (2, "Пауза")]:
        await T.place(W(), [tab_of(s[j])], status, "Build")
        await settle()
    untouched = loc(s[3])
    await transfer(s[0], "Весь проект", "Пауза")
    check(
        all(loc(x) == ("Пауза", "Build") for x in s[:3]) and loc(s[3]) == untouched,
        "12. весь проект из очереди добавлен к существующему проекту на паузе",
    )
    check(len(tgb.members(W(), sub("Пауза", "Build"))) == 3, "12. три чата в одной подгруппе")
    await transfer(s[0], "Весь проект", "Фокус")
    check(all(loc(x) == ("Фокус на сегодня", "Build") for x in s[:3]), "12. перенос в новый раздел")
    await transfer(s[0], "Только этот", "Очередь", "Build")
    check(
        loc(s[0]) == ("Очередь", "Build") and loc(s[1]) == ("Фокус на сегодня", "Build"),
        "12. перенос одного чата",
    )
    await transfer(s[1], "Весь проект", "Вне групп")
    check(all(loc(x) == (None, None) for x in s[1:3]), "12. снятие группировки без закрытия вкладок")
    await transfer(s[1], "Только этот", "Фокус", "Build")
    check(loc(s[1]) == ("Фокус на сегодня", "Build"), "12. возврат из вне групп")

    await button(s[1], "Вычитка")
    check(loc(s[1]) == ("Вычитка", "Build"), "12. кнопка «Вычитка» сохраняет проект")
    await transfer(s[0], "Весь проект", "Вычитка")
    check(
        all(loc(x) == ("Вычитка", "Build") for x in s[:2]),
        "12. перенос проекта в «Вычитку» объединяет вкладки",
    )
    await button(s[1], "Фокус на сегодня")
    check(loc(s[1]) == ("Фокус на сегодня", "Build"), "12. из «Вычитки» можно вернуться в свой проект")
    await transfer(s[1], "Только этот", "Вычитка", "Build")
    check(len(tgb.members(W(), sub("Вычитка", "Build"))) == 2, "12. чат добавлен в «Вычитку» через меню")

    # служебные вкладки прежней версии: пустая оболочка закрывается, занятая остаётся
    await app.get_session_by_id(s[1]).async_send_text("sleep 120\n")
    await asyncio.sleep(2)
    await tab_of(s[4]).current_session.async_set_variable(tgb.PLACEHOLDER_VAR, "старая")
    await tab_of(s[1]).current_session.async_set_variable(tgb.PLACEHOLDER_VAR, "занятая")
    T3 = tgb.Tabs(connection, app, MEM, scope={wid})
    await T3.load_placeholders()
    await T3.redraw_all()
    await app.async_refresh()
    check(
        app.get_session_by_id(s[4]) is None, "12. служебная вкладка с пустой оболочкой закрыта при запуске"
    )
    busy = app.get_session_by_id(s[1])
    check(
        busy is not None and not await busy.async_get_variable(tgb.PLACEHOLDER_VAR),
        "12. занятая служебная вкладка оставлена, пометка снята",
    )
    check(len(W().tabs) == 4, "12. другие вкладки на месте")


async def main(connection):
    app = await iterm2.async_get_app(connection)
    previous = app.current_terminal_window
    real_memory = read(tgb.MEMORY_PATH)
    window = await iterm2.Window.async_create(connection)
    await window.async_set_variable(tgb.TEST_WINDOW_VAR, True)
    for _ in range(4):
        await window.async_create_tab()
    for tab in window.tabs:
        await tab.async_set_title("тест подпроектов")
    if previous is not None:
        await previous.async_activate()
    try:
        await scenarios(connection, app, window.window_id)
    except Exception as error:  # noqa: BLE001 — сбой сценария тоже результат проверки
        check(False, f"сценарий прерван: {error!r}")
    finally:
        await app.async_refresh()
        test_window = app.get_window_by_id(window.window_id)
        if test_window is not None:
            await test_window.async_close(force=True)
        if previous is not None:
            await previous.async_activate()
    check(read(tgb.MEMORY_PATH) == real_memory, "13. настоящая память подпроектов не изменилась")
    print(
        f"ИТОГ: {total[0] - len(fails)} из {total[0]}",
        "все проверки прошли" if not fails else f"провалено: {fails}",
    )


iterm2.run_until_complete(main)
sys.exit(1 if fails else 0)
