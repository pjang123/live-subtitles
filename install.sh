#!/bin/sh
# Installs or updates Live Subtitles on a Mac or Linux. Paste into a terminal:
#
#   curl -LsSf https://raw.githubusercontent.com/pjang123/live-subtitles/main/install.sh | sh
#
# It downloads the app into ~/.local/share/live-subtitles, adds a `live-subtitles` command
# (and a menu entry on Linux, "Live Subtitles" in ~/Applications on a Mac), and starts it.
# Run the same line again to update: your settings (config.yaml in that folder) are kept.
#
# Optional, set before running it (e.g. `curl ... | LIVE_SUBTITLES_NO_START=1 sh`):
#   LIVE_SUBTITLES_NO_START=1                 don't start the app at the end
#   LIVE_SUBTITLES_ARCHIVE=<URL or .tar.gz>   install from somewhere else

set -eu

NAME="Live Subtitles"
COMMAND=live-subtitles
DIR="${XDG_DATA_HOME:-$HOME/.local/share}/live-subtitles"
BIN="$HOME/.local/bin"
ARCHIVE="${LIVE_SUBTITLES_ARCHIVE:-https://github.com/pjang123/live-subtitles/archive/refs/heads/main.tar.gz}"

say() { printf '%s\n' "$*"; }
fail() { printf '\n%s\n' "$*" >&2; exit 1; }

download() {  # download URL FILE
    if command -v curl >/dev/null 2>&1; then
        curl -fLsS "$1" -o "$2"
    elif command -v wget >/dev/null 2>&1; then
        wget -q "$1" -O "$2"
    else
        fail "Please install curl, then run this again."
    fi
}

has_portaudio() {
    for ldconfig in ldconfig /sbin/ldconfig /usr/sbin/ldconfig; do
        if command -v "$ldconfig" >/dev/null 2>&1; then
            "$ldconfig" -p 2>/dev/null | grep -q 'libportaudio\.so\.2' && return 0
        fi
    done
    for lib in /usr/lib/libportaudio.so.2 /usr/lib64/libportaudio.so.2 /usr/lib/*/libportaudio.so.2; do
        [ -e "$lib" ] && return 0
    done
    return 1
}

portaudio_help() {
    if command -v apt-get >/dev/null 2>&1; then cmd="sudo apt install libportaudio2"
    elif command -v dnf >/dev/null 2>&1; then cmd="sudo dnf install portaudio"
    elif command -v pacman >/dev/null 2>&1; then cmd="sudo pacman -S portaudio"
    elif command -v zypper >/dev/null 2>&1; then cmd="sudo zypper install libportaudio2"
    else cmd="(install PortAudio with your package manager)"; fi
    printf '%s\n\n    %s\n\n%s' \
        "$NAME needs PortAudio to use the microphone. Install it with:" "$cmd" \
        "then run the install line again."
}

install_uv() {
    PATH="$BIN:$HOME/.cargo/bin:$PATH"
    export PATH
    if ! command -v uv >/dev/null 2>&1; then
        say "Installing uv (it installs Python and the app's packages)..."
        download https://astral.sh/uv/install.sh "$TMP/uv-install.sh"
        sh "$TMP/uv-install.sh" </dev/null || fail "Couldn't install uv. See https://docs.astral.sh/uv/getting-started/installation/"
    fi
    command -v uv >/dev/null 2>&1 || fail "uv was installed but can't be found. Open a new terminal and run this again."
}

install_files() {
    say "Downloading $NAME..."
    if [ -f "$ARCHIVE" ]; then cp "$ARCHIVE" "$TMP/app.tar.gz"; else download "$ARCHIVE" "$TMP/app.tar.gz"; fi
    mkdir -p "$TMP/x"
    tar -xzf "$TMP/app.tar.gz" -C "$TMP/x"
    set -- "$TMP"/x/*/  # GitHub's archive has one top folder
    src="${1%/}"
    (cd "$src" && find . -type f | sed 's|^\./||' | sort) >"$TMP/new-files"

    mkdir -p "$DIR"
    # Remove files an older version installed that this one no longer has. Only files listed
    # by the installer are touched: config.yaml is never in the list.
    if [ -f "$DIR/.installed-files" ]; then
        sort "$DIR/.installed-files" | comm -23 - "$TMP/new-files" | while IFS= read -r old; do
            case "$old" in "" | /* | *..*) continue ;; esac
            rm -f "$DIR/$old"
        done
    fi
    cp -R "$src"/. "$DIR"/
    cp "$TMP/new-files" "$DIR/.installed-files"
}

quote() { printf "'%s'" "$(printf '%s' "$1" | sed "s/'/'\\\\''/g")"; }

add_command() {
    mkdir -p "$BIN"
    cat >"$BIN/$COMMAND" <<EOF
#!/bin/sh
# Starts $NAME (installed by install.sh). Ctrl+C quits it.
cd $(quote "$DIR") || exit 1
PATH="\$HOME/.local/bin:\$PATH"
exec uv run --no-dev python -m live_subtitles "\$@"
EOF
    chmod +x "$BIN/$COMMAND"

    if [ "$OS" = mac ]; then
        # Double-clicking a .command file opens it in Terminal (which can then use the mic).
        mkdir -p "$HOME/Applications"
        printf '#!/bin/sh\nexec %s\n' "$(quote "$BIN/$COMMAND")" >"$HOME/Applications/$NAME.command"
        chmod +x "$HOME/Applications/$NAME.command"
    else
        apps="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
        mkdir -p "$apps"
        cat >"$apps/$COMMAND.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=$NAME
Comment=Live captions of your speech (for OBS)
Exec="$BIN/$COMMAND"
Terminal=true
Categories=AudioVideo;
EOF
    fi
}

main() {
    case "$(uname -s)" in
    Darwin) OS=mac ;;
    Linux)
        OS=linux
        has_portaudio || fail "$(portaudio_help)"
        ;;
    *) fail "This installer is for macOS and Linux. On Windows, see the README." ;;
    esac
    TMP="$(mktemp -d)"
    trap 'rm -rf "$TMP"' EXIT
    updating=no
    [ -f "$DIR/.installed-files" ] && updating=yes
    install_uv
    install_files
    add_command

    say ""
    if [ "$updating" = yes ]; then say "$NAME is updated."; else say "$NAME is installed."; fi
    say "  Folder:    $DIR"
    if [ "$OS" = mac ]; then
        say "  Start it:  open \"$NAME\" in your Applications folder (in your home folder),"
        say "             or type $COMMAND in Terminal"
    else
        say "  Start it:  \"$NAME\" in your app menu, or type $COMMAND in a terminal"
    fi
    if [ "${LIVE_SUBTITLES_NO_START:-}" = 1 ]; then return; fi
    say ""
    say "Starting it. The first start takes a minute or two (it downloads about 300 MB once);"
    say "then the setup page opens in your browser. Keep this window open while you use the"
    say "app; Ctrl+C quits it."
    if [ "$OS" = mac ]; then say "When macOS asks whether Terminal may use the microphone, click Allow."; fi
    say ""
    rm -rf "$TMP"
    trap - EXIT
    exec "$BIN/$COMMAND" </dev/null
}

main "$@"
