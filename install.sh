#!/bin/sh
# Installs or updates Live Subtitles on a Mac or Linux. Paste into a terminal:
#
#   curl -LsSf https://raw.githubusercontent.com/pjang123/live-subtitles/main/install.sh | sh
#
# It asks where to put shortcuts, then downloads the app into ~/.local/share/live-subtitles,
# adds a `live-subtitles` command and starts it. Run the same line again to update: your
# answers and settings (config.yaml in that folder) are kept.
#
# Optional, set before running it, to answer a question without being asked
# (e.g. `curl ... | LIVE_SUBTITLES_DESKTOP=0 sh`):
#   LIVE_SUBTITLES_DESKTOP=1|0                shortcut on the desktop
#   LIVE_SUBTITLES_MENU=1|0                   app menu (Linux) / Launchpad and Applications (Mac)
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

# Questions go to the terminal: this script's own input is the download.
ask() {  # ask "question" y|n -> exit status 0 for yes
    if [ "$2" = y ]; then hint="[Y/n]"; else hint="[y/N]"; fi
    if (: </dev/tty) 2>/dev/null; then
        printf '%s %s ' "$1" "$hint" >/dev/tty
        read -r answer </dev/tty || answer=""
    else
        answer=""
    fi
    case "${answer:-$2}" in [yY]*) return 0 ;; *) return 1 ;; esac
}

saved() {  # an earlier answer, kept in the app folder so an update doesn't ask again
    if [ -f "$DIR/.$1" ]; then cat "$DIR/.$1"; fi
}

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

choose_shortcut() {  # choose_shortcut OVERRIDE SAVED-KEY "question" -> prints yes|no
    case "$1" in 1) echo yes; return ;; 0) echo no; return ;; esac
    previous="$(saved "$2")"
    case "$previous" in yes | no) echo "$previous"; return ;; esac
    if ask "$3" y; then echo yes; else echo no; fi
}

desktop_dir() {  # the desktop folder, or nothing if there is none
    desk=""
    if command -v xdg-user-dir >/dev/null 2>&1; then desk="$(xdg-user-dir DESKTOP 2>/dev/null || true)"; fi
    if [ -z "$desk" ] || [ "$desk" = "$HOME" ]; then desk="$HOME/Desktop"; fi
    if [ -d "$desk" ]; then printf '%s\n' "$desk"; fi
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
}

# Mac: a small app that opens the command in Terminal (which then asks for the microphone).
make_mac_app() {  # make_mac_app PATH.app
    rm -rf "$1"
    mkdir -p "$1/Contents/MacOS" "$1/Contents/Resources"
    cat >"$1/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleName</key><string>$NAME</string>
    <key>CFBundleDisplayName</key><string>$NAME</string>
    <key>CFBundleIdentifier</key><string>io.github.pjang123.$COMMAND</string>
    <key>CFBundleExecutable</key><string>start</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>CFBundleShortVersionString</key><string>1.0</string>
</dict>
</plist>
EOF
    printf '#!/bin/sh\nexec %s\n' "$(quote "$BIN/$COMMAND")" >"$1/Contents/Resources/start.command"
    printf '#!/bin/sh\nexec open -a Terminal "$(dirname "$0")/../Resources/start.command"\n' >"$1/Contents/MacOS/start"
    chmod +x "$1/Contents/Resources/start.command" "$1/Contents/MacOS/start"
}

write_desktop_entry() {  # write_desktop_entry FILE
    cat >"$1" <<EOF
[Desktop Entry]
Type=Application
Name=$NAME
Comment=Live captions of your speech (for OBS)
Exec="$BIN/$COMMAND"
Terminal=true
Categories=AudioVideo;
EOF
}

add_shortcuts() {
    desk="$(desktop_dir)"
    if [ "$OS" = mac ]; then
        rm -f "$HOME/Applications/$NAME.command"  # made by an earlier version of this installer
        if [ "$MENU" = yes ]; then mkdir -p "$HOME/Applications"; make_mac_app "$HOME/Applications/$NAME.app"
        else rm -rf "$HOME/Applications/$NAME.app"; fi
        if [ -n "$desk" ]; then
            if [ "$DESKTOP" = yes ]; then make_mac_app "$desk/$NAME.app"; else rm -rf "$desk/$NAME.app"; fi
        fi
    else
        apps="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
        if [ "$MENU" = yes ]; then mkdir -p "$apps"; write_desktop_entry "$apps/$COMMAND.desktop"
        else rm -f "$apps/$COMMAND.desktop"; fi
        if [ -n "$desk" ]; then
            if [ "$DESKTOP" = yes ]; then
                write_desktop_entry "$desk/$COMMAND.desktop"
                chmod +x "$desk/$COMMAND.desktop"
                # GNOME only starts desktop files marked as trusted.
                if command -v gio >/dev/null 2>&1; then gio set "$desk/$COMMAND.desktop" metadata::trusted true 2>/dev/null || true; fi
            else
                rm -f "$desk/$COMMAND.desktop"
            fi
        fi
    fi
    if [ "$DESKTOP" = yes ] && [ -z "$desk" ]; then say "(No desktop folder found, so no desktop shortcut.)"; fi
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

    if [ "$updating" = yes ]; then say "Updating $NAME in $DIR"; else say "$NAME will be installed in $DIR"; fi
    say ""
    if [ "$OS" = mac ]; then
        [ -n "$(desktop_dir)" ] && say "(macOS may ask whether Terminal can use the Desktop folder for the desktop shortcut.)"
        menu_question="Add it to Launchpad and the Applications folder?"
    else
        menu_question="Add it to the app menu?"
    fi
    DESKTOP="$(choose_shortcut "${LIVE_SUBTITLES_DESKTOP:-}" desktop-shortcut "Add a shortcut to the desktop?")"
    MENU="$(choose_shortcut "${LIVE_SUBTITLES_MENU:-}" menu-shortcut "$menu_question")"
    say ""

    install_uv
    install_files
    printf '%s\n' "$DESKTOP" >"$DIR/.desktop-shortcut"
    printf '%s\n' "$MENU" >"$DIR/.menu-shortcut"
    add_command
    add_shortcuts

    say ""
    if [ "$updating" = yes ]; then say "$NAME is updated."; else say "$NAME is installed."; fi
    say "  Folder:    $DIR"
    places=""
    [ "$DESKTOP" = yes ] && places="the desktop shortcut, "
    if [ "$MENU" = yes ]; then
        if [ "$OS" = mac ]; then places="$places\"$NAME\" in Launchpad, "; else places="$places\"$NAME\" in the app menu, "; fi
    fi
    say "  Start it:  ${places}or type $COMMAND in a terminal"
    say "  To change these answers, see the README (Getting started)."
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
