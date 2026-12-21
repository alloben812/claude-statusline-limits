#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
export ITERM_APP=${ITERM_APP:-"$HOME/Applications/iTerm.app"}
[[ -d $ITERM_APP ]] || export ITERM_APP=/Applications/iTerm.app
export HOME="$tmp/Empty Home"
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
export TMPDIR="$tmp"
mkdir -p "$HOME"
auto="$HOME/Library/Application Support/iTerm2/Scripts/AutoLaunch"
fonts="$HOME/Library/Fonts"
config="$HOME/.config/iterm2"
bash install.sh --check-only
test ! -e "$auto"
bash install.sh --no-restart
cmp "$auto/tab_group_buttons.py" tab_group_buttons.py
cmp "$fonts/StatuslineBands.ttf" assets/StatuslineBands.ttf
test ! -e "$config/statusline-projects.json"
test ! -e "$config/tab-subprojects.json"
echo '{"В работе":["Demo"],"Вычитка":["Docs"],"Очередь":["API"]}' > "$tmp/tab-subprojects.json"
echo '{"styles":{"Docs":["📝","#28796C","#17342F"]}}' > "$tmp/statusline-projects.json"
cp "$tmp/tab-subprojects.json" "$tmp/statusline-projects.json" "$config/"
bash install.sh --no-restart
cmp "$tmp/tab-subprojects.json" "$config/tab-subprojects.json"
cmp "$tmp/statusline-projects.json" "$config/statusline-projects.json"
bash install.sh --uninstall --no-restart
test ! -e "$auto/tab_group_buttons.py"
test ! -e "$fonts/StatuslineTree.ttf"
cmp "$tmp/tab-subprojects.json" "$config/tab-subprojects.json"
cmp "$tmp/statusline-projects.json" "$config/statusline-projects.json"
echo 'original' > "$auto/tab_group_buttons.py"
bash install.sh --no-restart
bash install.sh --uninstall --no-restart
grep -qx original "$auto/tab_group_buttons.py"
echo 'Clean install, update, rollback and restore OK'
