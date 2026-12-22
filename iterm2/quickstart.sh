#!/bin/bash
# One-command download for macOS. A branch, tag or commit can be passed as $1.
set -euo pipefail
umask 077
ref=${1:-main}
shift || true
[[ "$ref" =~ ^[a-zA-Z0-9._/-]+$ ]] || exit 2
base="$HOME/.local/share/statusline-iterm2"
tmp="$(mktemp -d "${TMPDIR:-/tmp}/statusline-iterm2.XXXXXXXX")"
trap 'rm -rf "$tmp"' EXIT
curl -fLsS --retry 2 --proto '=https' --proto-redir '=https' \
    "https://codeload.github.com/alloben812/claude-statusline-limits/zip/$ref" -o "$tmp/source.zip"
ditto -x -k "$tmp/source.zip" "$tmp/src"
src=("$tmp"/src/*/iterm2)
[[ ${#src[@]} == 1 && -f "${src[0]}/install.sh" ]] || { echo 'В этой версии нет расширения iTerm2.' >&2; exit 1; }
bash "${src[0]}/install.sh" --check-only
if [[ ${1:-} = --check-only ]]; then exit 0; fi
mkdir -p "$base"
release="$(mktemp -d "$base/release.XXXXXXXX")"
cp -R "${src[0]}/." "$release/"
# Keep the icons built from this Mac's own apps across updates.
if [[ -f "$base/current/private/StatuslineTree.ttf" ]]; then
    mkdir -p "$release/private"
    cp "$base/current/private/StatuslineTree.ttf" "$release/private/"
fi
bash "$release/install.sh" "$@"
ln -sfn "$release" "$base/current"
echo 'Проверить установку можно командой bash ~/.local/share/statusline-iterm2/current/install.sh --verify'
