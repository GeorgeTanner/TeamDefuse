#!/bin/bash
# Linux/Uno Q version of "Start TeamDefuse.bat": runs the game with simulated boards, in a window.
# Hold LEFT CTRL in the game for the simulator keys; Ctrl+Shift+M opens the console.
# For the real boards, full screen, run:  python3 -m teamdefuse
cd "$(dirname "$0")" || exit 1
python3 -m teamdefuse --sim --windowed --fast "$@"
status=$?
if [ $status -ne 0 ]; then
    echo
    echo "TeamDefuse stopped with an error - see the message above."
    read -r -p "Press Enter to close"
fi
exit $status
