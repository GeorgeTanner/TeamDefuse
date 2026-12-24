#!/bin/bash
# Compile and upload firmware to an Arduino Nano R4 plugged into this machine (works on the Uno Q).
#
#   ./flash-nano.sh simon               compile + upload firmware/simon
#   ./flash-nano.sh simon_toggle_test   the Simon Says bench test (toggle each LED)
#   ./flash-nano.sh lightboard | wires  the other Nano modules
#   ./flash-nano.sh simon /dev/ttyACM1  pick the port yourself (if several Nanos are plugged in)
#   ./flash-nano.sh list                show connected boards and their ports
#   ./flash-nano.sh monitor [port]      serial monitor at 115200 (Ctrl+C to quit)
#
# First run downloads arduino-cli and the Nano R4 board package (needs internet, a few minutes).
cd "$(dirname "$0")" || exit 1
FQBN=arduino:renesas_uno:nanor4

finish() { echo; read -rp "Press Enter to close..." _; exit "$1"; }

case "$1" in ""|-h|--help) sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;; esac

# --- arduino-cli ---------------------------------------------------------------
CLI=$(command -v arduino-cli || true)
[ -z "$CLI" ] && [ -x "$HOME/.local/bin/arduino-cli" ] && CLI="$HOME/.local/bin/arduino-cli"
if [ -z "$CLI" ]; then
    echo "Installing arduino-cli into ~/.local/bin ..."
    mkdir -p "$HOME/.local/bin"
    curl -fsSL https://raw.githubusercontent.com/arduino/arduino-cli/master/install.sh \
        | BINDIR="$HOME/.local/bin" sh || { echo "Could not download arduino-cli (internet?)"; finish 1; }
    CLI="$HOME/.local/bin/arduino-cli"
fi
if ! "$CLI" core list 2>/dev/null | grep -q '^arduino:renesas_uno'; then
    echo "Installing the Nano R4 board package (first time only) ..."
    "$CLI" core update-index && "$CLI" core install arduino:renesas_uno || finish 1
fi

find_port() {   # prints the port of the single connected Nano R4
    local ports
    ports=$("$CLI" board list 2>/dev/null | grep -i 'nanor4\|nano r4' | awk '{print $1}')
    local n; n=$(echo "$ports" | grep -c .)
    if [ "$n" -eq 0 ]; then   # not recognised by name: fall back to a lone USB serial port
        ports=$(ls /dev/ttyACM* 2>/dev/null)
        n=$(echo "$ports" | grep -c .)
        [ "$n" -eq 1 ] && echo "Using $ports (the only USB serial port)" >&2
    fi
    if [ "$n" -eq 0 ]; then
        echo "No Nano R4 found. Connected boards:" >&2; "$CLI" board list >&2
        echo "Check the cable carries data, or double-tap the Nano's reset button and try again." >&2
        return 1
    elif [ "$n" -gt 1 ]; then
        echo "More than one board connected:" >&2; echo "$ports" >&2
        echo "Add the port at the end, e.g.  ./flash-nano.sh simon /dev/ttyACM1" >&2
        return 1
    fi
    echo "$ports"
}

case "$1" in
    list) "$CLI" board list; finish 0 ;;
    monitor)
        PORT=${2:-$(find_port)} || finish 1
        echo "Serial monitor on $PORT (Ctrl+C to quit)"
        "$CLI" monitor -p "$PORT" -c baudrate=115200
        exit 0 ;;
esac

SKETCH="firmware/$1"; [ -d "$SKETCH" ] || SKETCH="$1"
[ -d "$SKETCH" ] || { echo "No sketch folder called '$1' (try: simon, simon_toggle_test, lightboard, wires)"; finish 1; }
PORT=${2:-$(find_port)} || finish 1

echo "Compiling $SKETCH ..."
"$CLI" compile --fqbn "$FQBN" --libraries firmware/libraries "$SKETCH" || finish 1
echo "Uploading to $PORT ..."
if ! "$CLI" upload --fqbn "$FQBN" -p "$PORT" "$SKETCH"; then
    echo
    echo "Upload failed."
    echo "If it said LIBUSB_ERROR_ACCESS, Linux needs permission for the Nano's upload mode."
    echo "Run these once, then unplug and replug the Nano:"
    echo "    echo 'SUBSYSTEMS==\"usb\", ATTRS{idVendor}==\"2341\", MODE=\"0666\"' | sudo tee /etc/udev/rules.d/60-arduino.rules"
    echo "    sudo udevadm control --reload-rules && sudo udevadm trigger"
    echo "If it said 'permission denied' on /dev/ttyACM..., run once, then reboot:"
    echo "    sudo usermod -aG dialout \$USER"
    finish 1
fi
echo "Done. To watch its output:  ./flash-nano.sh monitor"
finish 0
