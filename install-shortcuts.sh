#!/bin/bash
# Puts three TeamDefuse shortcuts on the desktop (and in the app menu):
#   TeamDefuse folder  - opens this folder
#   Start TeamDefuse   - runs the game full screen (start-teamdefuse.sh)
#   Update TeamDefuse  - downloads the latest version (update-teamdefuse.sh)
# Run once:  ./install-shortcuts.sh    (safe to run again, e.g. after moving the folder)
cd "$(dirname "$0")" || exit 1
DIR="$(pwd)"
DESKTOP="$(xdg-user-dir DESKTOP 2>/dev/null || echo "$HOME/Desktop")"
MENU="$HOME/.local/share/applications"
mkdir -p "$DESKTOP" "$MENU"
chmod +x start-teamdefuse.sh update-teamdefuse.sh

make() {  # file name, title, Exec, terminal?, icon
    cat > "$MENU/$1" <<DESK
[Desktop Entry]
Type=Application
Name=$2
Exec=$3
Path=$DIR
Terminal=$4
Icon=$DIR/assets/images/$5
Categories=Game;
DESK
    cp "$MENU/$1" "$DESKTOP/$1"
    chmod +x "$MENU/$1" "$DESKTOP/$1"
    # Let the desktop run it on double-click without an "untrusted" warning
    gio set "$DESKTOP/$1" metadata::trusted true 2>/dev/null
    if command -v sha256sum >/dev/null; then   # XFCE's version of the same thing
        gio set -t string "$DESKTOP/$1" metadata::xfce-exe-checksum \
            "$(sha256sum "$DESKTOP/$1" | cut -d' ' -f1)" 2>/dev/null
    fi
}

make teamdefuse-start.desktop  "Start TeamDefuse"  "\"$DIR/start-teamdefuse.sh\""  false icon_run.png
make teamdefuse-update.desktop "Update TeamDefuse" "\"$DIR/update-teamdefuse.sh\"" true  icon_update.png
make teamdefuse-folder.desktop "TeamDefuse folder" "xdg-open \"$DIR\""              false icon_folder.png

echo "Shortcuts added to $DESKTOP and the app menu."
echo "If double-clicking one shows a warning, right-click it and choose"
echo "\"Allow Launching\" (or \"Trust\" / \"Mark as executable\") once."
