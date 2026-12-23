#!/bin/bash
# Linux/Uno Q version of "Start TeamDefuse.bat": runs the game with simulated boards, FULL SCREEN.
# Add --windowed for a 1280x720 window instead (e.g. ./start-teamdefuse.sh --windowed).
# To exit full screen: Ctrl+Shift+M opens the facilitator console, then Q quits (not mid-game).
# Hold LEFT CTRL in the game for the simulator keys; Ctrl+Shift+M opens the console.
# For the real boards, full screen, run:  python3 -m teamdefuse
cd "$(dirname "$0")" || exit 1
python3 -m teamdefuse --sim --fast "$@"
status=$?
if [ $status -ne 0 ]; then
    echo
    echo "TeamDefuse stopped with an error - see the message above."
    read -r -p "Press Enter to close"
fi
exit $status
