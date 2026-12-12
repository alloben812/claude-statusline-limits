#!/usr/bin/python3
"""Select the footer in the Codex user configuration through its local config API."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading


def install():
    codex = shutil.which("codex") or str(Path.home() / ".local/bin/codex")
    provider = Path(__file__).resolve().with_name("statusline.py")
    if not all(provider.with_name(name).is_file() for name in ("statusline.py", "usage.py", "pricing.py")):
        raise ValueError("Положи установщик рядом со statusline.py, usage.py и pricing.py.")
    changes = {
        "features.tui_extensions_statusline": True,
        "mcp_servers.codex-gradient.command": sys.executable,
        "mcp_servers.codex-gradient.args": ["-B", "-u", str(provider)],
        "tui.status_line_provider": {"server": "codex-gradient", "tool": "statusline"},
    }
    edits = [{"keyPath": key, "value": value, "mergeStrategy": "replace"} for key, value in changes.items()]
    with subprocess.Popen([codex, "app-server", "--stdio"], cwd=str(Path.home()),
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as proc:
        timer = threading.Timer(30, proc.kill)
        timer.start()
        try:
            def send(packet):
                proc.stdin.write(json.dumps(packet) + "\n")
                proc.stdin.flush()

            def call(request_id, method, params):
                send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
                for line in proc.stdout:
                    reply = json.loads(line)
                    if reply.get("id") == request_id:
                        if "error" in reply:
                            raise ValueError(reply["error"].get("message", str(reply["error"])))
                        return reply["result"]
                raise ValueError("Codex закрыл соединение до подтверждения записи.")

            call(1, "initialize", {"clientInfo": {"name": "gradient-footer-setup", "version": "1.0"}})
            send({"jsonrpc": "2.0", "method": "initialized"})
            call(2, "config/batchWrite", {"edits": edits})
            result = call(3, "config/read", {})["config"]
            server = result["mcp_servers"]["codex-gradient"]
            if (result["tui"]["status_line_provider"] != changes["tui.status_line_provider"]
                    or not result["features"]["tui_extensions_statusline"]
                    or server["command"] != sys.executable or server["args"] != changes["mcp_servers.codex-gradient.args"]):
                raise ValueError("Прочитанные настройки Codex отличаются от сохранённых.")
        finally:
            timer.cancel()
            proc.terminate()


if __name__ == "__main__":
    try:
        install()
    except (ValueError, OSError, KeyError) as exc:
        sys.exit(f"Не удалось включить строку Codex. {exc}")
    print("Градиентная строка включена. Перезапусти Codex CLI.")
