#!/bin/bash
# Bash 3.2 and macOS tools only. The extension itself uses iTerm's Python runtime.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
root=$PWD
support="$HOME/Library/Application Support/iTerm2"
auto="$support/Scripts/AutoLaunch"
fonts="$HOME/Library/Fonts"
config="$HOME/.config/iterm2"
state="$config/statusline-extension"
scripts=(tab_group_buttons.py tab_progress_outline.py)
files=("${scripts[@]}" StatuslineBands.ttf StatuslineTree.ttf)
mode=install
restart=1
for opt in "$@"; do
    case "$opt" in
        --check-only|--verify|--selftest|--uninstall) mode=$opt ;;
        --no-restart) restart=0 ;;
        *) echo "Неизвестный параметр $opt" >&2; exit 2 ;;
    esac
done
fail() { echo "$*" >&2; exit 1; }
dest() { case "$1" in *.ttf) echo "$fonts/$1";; *) echo "$auto/$1";; esac; }
source_path() {
    case "$1" in
        StatuslineTree.ttf) if [[ -f private/$1 ]]; then echo "private/$1"; else echo "assets/$1"; fi ;;
        *.ttf) echo "assets/$1" ;;
        *) echo "$1" ;;
    esac
}
put() {
    local tmp
    tmp=$(mktemp "$2.XXXXXXXX")
    cp "$1" "$tmp"
    chmod "$3" "$tmp"
    mv -f "$tmp" "$2"
}
python_path() {
    local py
    for py in "$support"/uv/venvs/*/bin/python3 "$HOME"/.config/iterm2/AppSupport/uv/venvs/*/bin/python3; do
        if [[ -x $py ]] && "$py" -IB -c 'import iterm2; assert hasattr(iterm2,"TabGroup")' >/dev/null 2>&1; then
            echo "$py"; return
        fi
    done
    return 1
}
# Without -a, macOS pgrep hides its own ancestors, so a shell inside iTerm2 would not see the app.
running() { [[ $restart = 1 ]] && pgrep -a -x iTerm2 >/dev/null 2>&1; }
stop() {
    local pid
    while read -r pid; do
        [[ -n "$pid" ]] || continue
        case "$(ps -p "$pid" -o command=)" in
            *"$auto/$1"*|*"$HOME/.config/iterm2/AppSupport/Scripts/AutoLaunch/$1"*) kill "$pid" 2>/dev/null || true ;;
        esac
    done < <(pgrep -u "$(id -u)" -f "Scripts/AutoLaunch/$1" || true)
}
launch() {
    local i
    for i in 1 2 3; do
        if osascript -e "tell application id \"com.googlecode.iterm2\" to launch API script named \"AutoLaunch/$1\"" >/dev/null 2>&1; then
            echo "Запущен $1"; return
        fi
        sleep 2
    done
    echo "Запусти вручную в iTerm2 → Scripts → AutoLaunch → $1"
}
api_help() {
    echo "Если iTerm2 спросит, подтверди Download / Install Python Runtime и доступ к Python API."
    echo "Если кнопок нет, включи Settings → General → Magic → Enable Python API и запусти оба скрипта в Scripts → AutoLaunch."
}
[[ $(uname -s) = Darwin ]] || fail "Нужен Mac с iTerm2 3.7.10 или новее."
app=${ITERM_APP:-}
if [[ -z "$app" ]]; then
    for a in "$HOME/Applications/iTerm.app" /Applications/iTerm.app "$HOME/Applications/iTerm2.app" /Applications/iTerm2.app; do
        if [[ -d $a ]]; then app=$a; break; fi
    done
fi
if [[ $mode != --uninstall ]]; then
    [[ -n "$app" && -d "$app" ]] || fail "Не найден iTerm2. Можно указать ITERM_APP=/путь/iTerm.app."
    v=$(/usr/bin/plutil -extract CFBundleShortVersionString raw -o - "$app/Contents/Info.plist")
    awk -v v="$v" 'BEGIN{split(v,a,".");exit !(a[1]>3 || (a[1]==3 && (a[2]>7 || (a[2]==7 && a[3]+0>=10))))}' || fail "Обнови iTerm2 до 3.7.10 или новее."
    echo "iTerm2 $v"
    for f in "${files[@]}"; do
        [[ -s $(source_path "$f") ]] || fail "Неполный комплект, отсутствует $f"
    done
fi
if [[ $mode = --check-only ]]; then
    python_path || api_help
    echo "Проверка завершена, файлы не менялись."; exit 0
fi
if [[ $mode = --verify || $mode = --selftest ]]; then
    for f in "${files[@]}"; do
        cmp -s "$(source_path "$f")" "$(dest "$f")" || fail "Проверь установленный файл $f"
    done
    echo "Скрипты и шрифты совпадают с комплектом."
    if ! py=$(python_path); then api_help; exit 1; fi
    if [[ $mode = --selftest ]]; then exec "$py" -IB selftest.py "$auto/tab_group_buttons.py"; fi
    if running; then
        for f in "${scripts[@]}"; do
            pgrep -u "$(id -u)" -f "Scripts/AutoLaunch/$f" >/dev/null || fail "Не запущен $f. Проверь Scripts → AutoLaunch."
        done
    fi
    echo "OK"; exit 0
fi
if [[ $mode = --uninstall ]]; then
    [[ -f "$state/installed" ]] || fail "Нет сохранённой установки."
    for f in "${files[@]}"; do
        path=$(dest "$f")
        if [[ -e $path ]] && ! cmp -s "$state/current/$f" "$path"; then fail "$path менялся вручную. Сохрани его и убери перед удалением."; fi
    done
    if running; then
        py=$(python_path) || fail "Для очистки открытых вкладок нужен Python Runtime iTerm."
        for f in "${scripts[@]}"; do stop "$f"; done
        "$py" -IB cleanup.py "$state/current/tab_group_buttons.py" || fail "Очистка не завершена. Файлы сохранены."
    fi
    for f in "${files[@]}"; do
        path=$(dest "$f")
        if [[ -f "$state/original/$f" ]]; then
            put "$state/original/$f" "$path" 644
        elif [[ -f "$path" ]]; then
            mv "$path" "$state/$f.removed"
        fi
    done
    mv "$state" "$state-removed-$(date +%Y%m%d-%H%M%S)-$$"
    if running; then for f in "${scripts[@]}"; do if [[ -f "$auto/$f" ]]; then launch "$f"; fi; done; fi
    echo "Расширение снято. Имена проектов и пользовательский конфиг оставлены."
    exit 0
fi

for f in "${files[@]}"; do
    path=$(dest "$f")
    [[ ! -L "$path" && ( ! -e "$path" || -f "$path" ) ]] || fail "Ожидался обычный файл $path"
done
for name in statusline-projects.json tab-subprojects.json; do
    if [[ -f "private/$name" ]]; then
        /usr/bin/plutil -convert xml1 -o - -- "private/$name" >/dev/null || fail "Повреждён $name"
    fi
done
mkdir -p "$auto" "$fonts" "$state/original" "$state/current" "$HOME/Library/Logs"
backup=$(mktemp -d "$state/backup.XXXXXXXX")
for f in "${files[@]}"; do
    path=$(dest "$f")
    if [[ -f "$path" ]]; then
        cp -p "$path" "$backup/$f"
        if [[ ! -e "$state/installed" ]]; then cp -p "$path" "$state/original/$f"; fi
    fi
done
echo "Резервная копия $backup"
if running; then for f in "${scripts[@]}"; do stop "$f"; done; fi
for f in "${files[@]}"; do
    src=$(source_path "$f")
    path=$(dest "$f")
    perm=644; if [[ $f = *.py ]]; then perm=755; fi
    if ! cmp -s "$src" "$path"; then put "$src" "$path" "$perm"; fi
    put "$src" "$state/current/$f" 600
done
for name in statusline-projects.json tab-subprojects.json; do
    if [[ -f "private/$name" && ! -e "$config/$name" && ! -L "$config/$name" ]]; then
        put "private/$name" "$config/$name" 600
    fi
done
touch "$state/installed"
api_help
if running; then
    sleep 1
    for f in "${scripts[@]}"; do launch "$f"; done
else
    echo "Скрипты запустятся вместе с iTerm2."
fi
echo "Файлы установлены. Для удаления выполни bash \"$root/install.sh\" --uninstall"
