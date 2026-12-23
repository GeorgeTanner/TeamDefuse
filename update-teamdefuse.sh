#!/bin/bash
# Linux/Uno Q version of "Update TeamDefuse.bat": downloads the latest files from GitHub (git pull).
cd "$(dirname "$0")" || exit 1

if ! command -v git >/dev/null 2>&1; then
    echo "Git is not installed. Install it with:  sudo apt install -y git"
    read -r -p "Press Enter to close"
    exit 1
fi

echo "Updating TeamDefuse..."
echo
if ! git pull --ff-only; then
    echo
    echo "------------------------------------------------------------------"
    echo "The update did not finish. Nothing has been changed or lost."
    echo
    echo "If it says \"Your local changes ... would be overwritten\", a file in"
    echo "this folder was edited on this machine. See what changed with:"
    echo "    git status"
    echo "Keep your own settings in config/local.toml instead of editing"
    echo "config/default.toml, so updates never clash with them."
    echo "------------------------------------------------------------------"
    read -r -p "Press Enter to close"
    exit 1
fi

echo
echo "Up to date. Latest change:"
git log -1 --format="  %h  %cd  %s" --date=format:"%d %b %Y %H:%M"
echo
read -r -p "Press Enter to close"
