"""Update an installed Codex footer. The optional iTerm2 icon uses local app resources."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile


MODULES = ("pricing.py", "usage.py", "statusline.py")


def read_file(path):
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError(f"Ожидался обычный файл по пути {path}")
    return path.read_bytes() if path.exists() else None


def icon_files(folder, resources):
    if not folder.is_dir():
        raise ValueError("Сначала запусти iTerm2 на этом Mac.")
    for name in ("chatgptTemplate@2x.png", "chatgptTemplate.png"):
        source = resources / name
        if source.is_file():
            break
    else:
        raise ValueError("В ChatGPT.app не найден шаблон значка. Для обновления строки убери --iterm.")
    image = source.read_bytes()
    if not image.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("Формат значка ChatGPT не распознан.")
    path = folder / "graphic_chatgpt.png"
    if read_file(path) not in (None, image):
        raise ValueError(f"В iTerm2 уже есть другой значок: {path}")

    files = {path: image}
    for filename, key, value in (("graphic_colors.json", "codex", "#39C5CF"),
                                 ("graphic_icons.json", "chatgpt", ["codex"])):
        path = folder / filename
        raw = read_file(path)
        settings = json.loads(raw) if raw is not None else {}
        if not isinstance(settings, dict):
            raise ValueError(f"Ожидался JSON-объект в {path}")
        if filename == "graphic_icons.json":
            for icon, commands in settings.items():
                if not isinstance(commands, list) or not all(isinstance(s, str) for s in commands):
                    raise ValueError(f"Некорректный список команд в {path}")
                if (icon != key and "codex" in commands) or (icon == key and commands != value):
                    raise ValueError("В iTerm2 уже настроена другая привязка. Для строки убери --iterm.")
        if key not in settings:
            settings[key] = value
            files[path] = (json.dumps(settings, indent=2, ensure_ascii=False) + "\n").encode()
    return files


def restore(path, previous, installed):
    # Do not undo a concurrent edit by the user or the application.
    if read_file(path) != installed:
        return
    if not previous.exists():
        path.unlink()
        return
    with tempfile.TemporaryDirectory(dir=path.parent) as stage:
        temp = Path(stage) / path.name
        shutil.copy2(previous, temp)
        os.replace(temp, path)


def update(directory, icons=None):
    if not all((directory / name).is_file() for name in ("statusline.py", "usage.py")):
        raise ValueError("Установка не найдена. Укажи её папку через --dir или установи строку по README.")
    source = Path(__file__).resolve().parent
    files = {directory / name: (source / name).read_bytes() for name in MODULES}
    if icons:
        files.update(icon_files(*icons))
    original = {path: read_file(path) for path in files}
    changed = {path: data for path, data in files.items() if original[path] != data}
    if not changed:
        return None

    backup = Path(tempfile.mkdtemp(prefix="codex-statusline.backup-", dir=directory.parent))
    for path in changed:
        if original[path] is not None:
            shutil.copy2(path, backup / path.name)
            if read_file(backup / path.name) != original[path]:
                raise OSError(f"Не удалось проверить копию {path}")
    print(f"Папка резервной копии {backup}")
    with ExitStack() as rollback:
        for path, data in changed.items():
            with tempfile.TemporaryDirectory(dir=path.parent) as stage:
                temp = Path(stage) / path.name
                temp.write_bytes(data)
                temp.chmod(0o600)
                if read_file(path) != original[path]:
                    raise OSError(f"Во время обновления файл изменился {path}")
                os.replace(temp, path)
                rollback.callback(restore, path, backup / path.name, data)
            if read_file(path) != data:
                raise OSError(f"Не удалось подтвердить запись {path}")
        rollback.pop_all()
    return backup


def main():
    parser = argparse.ArgumentParser(description="Обновить установленную строку без изменения настроек Codex.")
    parser.add_argument("--dir", type=Path, default=Path.home() / ".local/share/codex-statusline",
                        help="папка с установленным statusline.py")
    parser.add_argument("--iterm", action="store_true", help="добавить значок ChatGPT для codex в iTerm2")
    args = parser.parse_args()
    icons = None
    if args.iterm:
        if sys.platform != "darwin":
            parser.error("--iterm доступен только на macOS")
        apps = (Path("/Applications"), Path.home() / "Applications")
        resources = next((base / "ChatGPT.app/Contents/Resources" for base in apps
                          if (base / "ChatGPT.app/Contents/Resources").is_dir()), None)
        if resources is None:
            parser.error("ChatGPT.app не найден. Для обновления строки убери --iterm.")
        icons = (Path.home() / "Library/Application Support/iTerm2", resources)
    try:
        backup = update(args.dir.expanduser(), icons)
    except (OSError, ValueError) as error:
        sys.exit(f"Обновление остановлено. {error}")
    print("Файлы обновлены. Перезапусти Codex CLI." if backup else "Файлы уже актуальны.")
    if args.iterm:
        print("iTerm2 подхватит значок при следующем запуске.")


if __name__ == "__main__":
    main()
