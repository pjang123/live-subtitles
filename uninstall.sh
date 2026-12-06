#!/bin/sh
# Removes Live Subtitles installed by install.sh. Paste into a terminal:
#
#   curl -LsSf https://raw.githubusercontent.com/pjang123/live-subtitles/main/uninstall.sh | sh
#
# It asks whether to keep your settings, and whether to delete the downloaded speech
# models. uv (the Python package manager) is left installed.
#
# Optional, set before running it (instead of being asked):
#   LIVE_SUBTITLES_KEEP_DATA=1|0       keep settings (default 1)
#   LIVE_SUBTITLES_REMOVE_MODELS=1|0   delete the downloaded models (default 0)

set -eu

NAME="Live Subtitles"
COMMAND=live-subtitles
DIR="${XDG_DATA_HOME:-$HOME/.local/share}/live-subtitles"
HUB="${HF_HUB_CACHE:-${HF_HOME:-$HOME/.cache/huggingface}/hub}"

ask() {  # ask "question" OVERRIDE y|n -> exit status 0 for yes
    case "$2" in 1) return 0 ;; 0) return 1 ;; esac
    if [ "$3" = y ]; then hint="[Y/n]"; else hint="[y/N]"; fi
    if (: </dev/tty) 2>/dev/null; then
        printf '%s %s ' "$1" "$hint" >/dev/tty
        read -r answer </dev/tty || answer=""
    else
        answer=""
    fi
    case "${answer:-$3}" in [yY]*) return 0 ;; *) return 1 ;; esac
}

models() {  # the speech models this app downloads
    [ -d "$HUB" ] || return 0
    for m in "$HUB"/models--onnx-community--whisper-*; do
        [ -d "$m" ] && printf '%s\n' "$m"
    done
    return 0
}

main() {
    if ps -Ao args 2>/dev/null | grep -v grep | grep -q "python.* -m live_subtitles"; then
        printf '%s\n' "$NAME is still running. Quit it first (Ctrl+C in its window), then run this again."
        exit 1
    fi
    keep=no
    if [ -e "$DIR/config.yaml" ]; then
        if ask "Keep your settings (so a later install finds them)?" "${LIVE_SUBTITLES_KEEP_DATA:-}" y; then keep=yes; fi
    fi
    found="$(models)"
    remove_models=no
    if [ -n "$found" ]; then
        size="$(printf '%s\n' "$found" | while IFS= read -r m; do du -sk "$m"; done | awk '{s += $1} END {printf "%d", s / 1024}')"
        if ask "Delete the downloaded speech models ($size MB)?" "${LIVE_SUBTITLES_REMOVE_MODELS:-}" n; then remove_models=yes; fi
    fi

    desk=""
    if command -v xdg-user-dir >/dev/null 2>&1; then desk="$(xdg-user-dir DESKTOP 2>/dev/null || true)"; fi
    if [ -z "$desk" ] || [ "$desk" = "$HOME" ]; then desk="$HOME/Desktop"; fi
    rm -f "$HOME/.local/bin/$COMMAND" "$HOME/Applications/$NAME.command" \
        "${XDG_DATA_HOME:-$HOME/.local/share}/applications/$COMMAND.desktop" "$desk/$COMMAND.desktop"
    rm -rf "$HOME/Applications/$NAME.app" "$desk/$NAME.app"
    if [ -d "$DIR" ]; then
        if [ "$keep" = yes ]; then
            for f in "$DIR"/* "$DIR"/.[!.]*; do
                case "${f##*/}" in config.yaml | "*" | ".[!.]*") ;; *) rm -rf "$f" ;; esac
            done
        else
            rm -rf "$DIR"
        fi
    fi
    if [ "$remove_models" = yes ]; then
        printf '%s\n' "$found" | while IFS= read -r m; do rm -rf "$m"; done
    fi

    printf '\n%s\n' "$NAME is uninstalled."
    if [ "$keep" = yes ]; then printf '%s\n' "Your settings are still in $DIR"; fi
    if [ -n "$found" ] && [ "$remove_models" = no ]; then printf '%s\n' "The speech models are still in $HUB"; fi
    printf '%s\n' "uv is still installed; remove it with 'uv self uninstall' if nothing else uses it."
}

main "$@"
