#!/bin/sh
# Optional dependency: verify the exact release before making it executable.
set -eu
umask 077
cd "$(dirname "$0")/../gateway_live"
target=gpt-load-macos-arm64
digest=f038b77047bcf0c98c1ffccb260613dfcba1349af564cb2130d1cee0d4a00241
verify() { printf '%s  %s\n' "$digest" "$1" | shasum -a 256 -c -; }
if [ "$#" -eq 2 ] && [ "$1" = "--verify" ]; then verify "$2"; exit 0; fi
[ "$#" -eq 0 ] || { echo 'Usage: sh tools/gateway.sh [--verify /absolute/path]' >&2; exit 2; }
[ "$(uname -sm)" = "Darwin arm64" ] || { echo 'Requires Apple Silicon macOS' >&2; exit 1; }
if [ -e "$target" ] || [ -L "$target" ]; then
    [ -f "$target" ] && [ ! -L "$target" ] && [ -x "$target" ] || exit 1
    verify "$target"
    exit 0
fi
tmp=$(mktemp "./.gateway-download.XXXXXXXX")
trap 'rm -f "$tmp"' EXIT
curl -fsSL --proto '=https' --proto-redir '=https' --max-time 300 -o "$tmp" "https://github.com/tbphp/gpt-load/releases/download/v2.0.0-rc.72/$target"
verify "$tmp"
chmod 700 "$tmp"
ln "$tmp" "$target"
