# TeamDefuse module firmware

There is one sketch per Nano R4 module board. All three share the `TeamDefuse` library: the
Uno Q link protocol, drivers, and the puzzle logic.

| Sketch | Board ID | Hardware |
|---|---|---|
| `simon/` | `SIMON` | 24 lamp buttons in 4 groups of 6; 4 chained group boards, each 1× MCP23017 (0x20–0x23) + 1× TPIC6B595 (12 V LEDs) – wiring guide rev E |
| `lightboard/` | `LIGHTBOARD` | 56 lamps in 8×7; 42 toggles; 3× MCP23017, 7× TPIC6B595; ejector solenoid |
| `wires/` | `WIRES` | up to 48 wires on 3× MCP23017; optional cover lock |
| `numpad/` | `NUMPAD` | **Raspberry Pi Pico**: 3×4 matrix keypad for the radio passcode |
| `teamdefuse_q_io/` | – | runs on the Uno Q's own STM32, not a Nano (see the main README) |

The Radio module (Teensy 4.1) isn't written yet. It will use the same library, since the
`td_core` part is plain C++. The passcode itself is checked on the Uno Q (typed on the
radio keypad, shown on the Lightboard's 7-segment display); the Teensy only needs to broadcast the Morse for the code it receives in
`CMD:CODE:<digits>`, and report `PROG` when a signal is locked.

## Layout

```
libraries/TeamDefuse/src/
  td_core/        plain C++, no Arduino headers; unit-tested on a laptop
    Link.h        protocol: ID handshake, HB, ARM/ENABLE/DISABLE/DIFF/CMD, STATE, PROG...
    Core.h        event queue, 64-bit debouncer, RNG
    SimonLogic.h  LightboardLogic.h  WiresLogic.h  Keypad.h  SevenSeg.h
  hw/Hardware.h   MCP23017, TPIC6B595 chain, serial adapter, solenoid pulse, status LED
<module>/config.h pins, wiring tables, puzzles/rules  <- the only file you normally edit
<module>/<module>.ino   glue: inputs -> logic -> lamps, events -> Uno Q
test/             laptop tests (logic) and test/native (sketches built against an Arduino mock)
```

## Building and flashing

**Arduino IDE:**
1. Set File › Preferences › *Sketchbook location* to this `firmware/` folder. The IDE then
   finds `libraries/TeamDefuse` automatically.
2. Install the Arduino UNO R4 Boards core (`arduino:renesas_uno`). It covers the Nano R4.
3. Open `simon/simon.ino`, choose the Nano R4, and upload.

**Radio keypad (Pico):** in Board Manager, add the URL
`https://github.com/earlephilhower/arduino-pico/releases/download/global/package_rp2040_index.json`
(File › Preferences › Additional boards manager URLs), install *Raspberry Pi Pico/RP2040*,
then open `numpad/numpad.ino`, choose *Raspberry Pi Pico* and upload (hold BOOTSEL while
plugging in the first time).

**arduino-cli:**
```bash
arduino-cli compile --libraries firmware/libraries -b <nano-r4-fqbn> firmware/simon
```
Run `arduino-cli board listall nano` to get the FQBN.

> I couldn't compile against the real Renesas core here; the sketches were only
> compile-checked against an Arduino mock. Watch the first real build for core-specific
> differences: `Serial`/`WDT` types, `Wire.requestFrom` overloads, and `analogWrite` on the
> G pin. If `WDT.h` is missing for your board, set `TD_USE_WDT 0` in `config.h`.

## Testing without hardware

```bash
make -C firmware/test
```
This runs the puzzle and protocol unit tests (1030 checks, built with the ASan/UBSan
sanitizers).

```bash
python -m pytest tests/test_firmware_interop.py
```
This builds each sketch natively and runs it on a pseudo-terminal against the real Uno Q
Python code, playing a full game end to end.

## Bench testing a real board (no Uno Q needed)

Open Serial Monitor at 115200 with the line ending set to *Newline*. The board prints
`ID:<NAME>:1.0` and `HB` every 500 ms. Type:

| Command | Effect |
|---|---|
| `CMD:DEBUG:1` | logs every input change (`LOG:BTN:n`, `LOG:TOGGLE:t:v`, `LOG:WIRE:w:v`): use this to check wiring and mapping |
| `CMD:TEST` | lamp chase through every output in order (Simon, Lightboard) |
| `ARM` then `ENABLE` | starts the puzzle (Simon also needs `CMD:START:FULL`) |
| `DIFF:1`..`3` | difficulty, applied at the next `ARM` |
| `CMD:EJECT` | fires the Lightboard ejector |
| `CMD:SEG:12345` | shows text on the Lightboard 7-seg (`CMD:SEG:` blanks it, `CMD:SEGBLINK:Err` blinks) |
| `CMD:SEGTEST` | lights each 7-seg digit in turn, left to right: use this to fix `SEG_DIGIT_MAP` |
| `CMD:SOLVE` | forces the solved state |
| `CMD:CURSOR:3:2:2` / `CMD:PROBE:3:2:2` / `CMD:FAULTS` | Lightboard CAPTCHA clues: aim a 2×2 (or `:3` 3×3) square with top left lamp column 3, row 2 (0-based), scan it, or show up to 4 wrong lamps |

**Status LED:**
* **Slow blink:** OK.
* **Fast blink:** FAULT. The `LOG:` line says why: a missing expander, a bad symbol table, a
  bad rule, or wires not reset.
* **Double blink:** the Uno Q has gone silent for more than 5 s.

## How each puzzle behaves

### Simon Says (`SIMON`)

* **The twist:** each of the 12 symbols is on exactly two buttons, on different panels. When
  a button lights, the player holding the other copy of that symbol must press theirs.
  Pressing the lit button itself is a strike. `SYMBOL_OF` in `config.h` is checked at boot;
  if it breaks the rule, the board reports `STATE:FAULT` and won't start.
* **DO NOT PUSH steps:** some steps light every lamp, steadily. The answer is the DO NOT
  PUSH button (wired to the Uno Q, which forwards it as `CMD:DNP`). Pressing it on a normal
  step, or a button on a DNP step, is a strike (`STRIKE:WRONG_BUTTON:24` for the button). A
  DNP step is never first and never twice in a row; how many per run is set by `DIFF`.
  The error flash is a fast blink, so it can't be mistaken for a DNP cue.
* **Rounds:** Classic Simon. Round *r* replays the first *r* steps, then the players
  reproduce them.
  * A wrong press is a strike: every lamp flashes, then the round replays.
  * 12 s with no press: the round replays, with no strike.
* **`DIFF`** sets the speed and length:

  | DIFF | Rounds (full / short) | Lamp on / gap | DNP steps (full / short) |
  |---|---|---|---|
  | 1 | 6 / 3 | 700 / 300 ms | 1 / 1 |
  | 2 | 8 / 4 | 550 / 220 ms | 1 / 1 |
  | 3 | 10 / 5 | 430 / 170 ms | 2 / 1 |

* **Reports:** `PROG:<round>:<total>` after each completed round.
* **Solved:** a chase-and-flash animation.
* **Repeats:** `CMD:START` while a run is in progress is ignored. After `SOLVED`, a new
  `ENABLE` + `CMD:START:SHORT` runs again (the repeat).

### Lightboard (`LIGHTBOARD`)

* **Grid:** each toggle inverts the 4 lamps around it. Lamps = start pattern XOR the effect of
  every toggle flipped **since the game was enabled**. Where the last team left the switches
  doesn't matter, so the switches never need resetting.
* **Puzzles:** a puzzle is the set of toggles to flip (`PUZZLES` in `config.h`, one per
  `DIFF`). It is always solvable, and it is the only solution, so the clue stickers can
  point at exact switches. Set `RANDOM_PUZZLE` only if the clues don't depend on a fixed
  puzzle.
* **Paused by Simon:** the Uno Q sends `DISABLE`; lamps go dark and any flips made while
  paused are ignored, so the board resumes exactly where it was on `ENABLE`.
* **CAPTCHA clues** (the Q sends these when the players bank answers; the result is only
  ever shown on the lamps):
  * `CMD:CURSOR:<x>:<y>:<size>`: when it first appears, rings of light ripple out from the
    middle of the board (2.4 s); then the board goes dark except the size×size square (2 or 3)
    whose top left lamp is (x, y), which blinks while the players aim. Moving it restarts
    the blink. Size 0 clears it. Animation: `docs/lightboard_2x2_bank.gif`.
  * `CMD:PROBE:<x>:<y>:<size>`: that square's outer lamps chase clockwise for two turns,
    0.5 s dark, then the whole square flashes once per lamp in it that matches the target,
    or stays dark for 5 s if none do.
  * `CMD:FAULTS`: the whole board lights, rings ripple out from the middle and
    turn into rain (drops falling down the columns); the last drops land on (up to) 4
    wrong lamps, picked at random, which stay lit for 0.5 s and then blink 6 times.
  * The rest of the board stays dark from aiming until the scan ends, then shows as normal. Reports `EVT:PROBE:<n>` at the
    start and `EVT:PROBE_DONE` at the end (also when `DISABLE` or solving cuts it short;
    straight away if it can't run). Timings: `PROBE_*`, `CURSOR_*`, `FAULT_*`, `RIPPLE_*`, `RAIN_*` in
    `LightboardLogic.h`.
* **Lamp report:** `LAMPS:<14 hex digits>` (bit i = lamp row × 8 + col) whenever the
  puzzle's lamps change (at most every 200 ms) and every 2 s anyway. It's the puzzle state
  only, never the clue animations, and feeds the radar on the CAPTCHA screen.
* **Reports:** `PROG:<lamps correct>:56`, at most every 300 ms. This feeds the hint clock
  and the facilitator console only; players never see it.
* **Solved:** all lamps flash for 3 s, then stay lit. The Q then sends `CMD:EJECT`.
* **Radio 7-segment display:** a TM1637 module (6 digits assumed) on **D2 = DIO, D3 = CLK**,
  5 V and GND. The board only shows what the Q sends (`CMD:SEG` / `CMD:SEGBLINK`),
  right-aligned; the Q does all the code entry and checking. It works whether or not the
  Lightboard puzzle is enabled. In `config.h`:
  * `SEG_DRIVER`: `SEG_TM1637` (also `SEG_MAX7219`, or `SEG_NONE` for no display).
  * `SEG_DIGITS`, `SEG_BRIGHTNESS` (0–7).
  * `SEG_DIGIT_MAP`: many 6-digit TM1637 boards are wired 2,1,0,5,4,3. If `CMD:SEGTEST`
    doesn't light the digits left to right, change this. For a 4-digit module, set
    `SEG_DIGITS 4` and map `{0,1,2,3}`. A 4-digit display can't show 5 digits, so use 6.

### Radio keypad (`NUMPAD`, Raspberry Pi Pico)

* **The only input for the radio passcode.** It sends `EVT:KEY:<0-9|DEL|ENT|CLR>` on every
  press; the Uno Q decides what to do with it (it's ignored until the radio is live). It is
  not a puzzle: it shows as RADIO KEYPAD in the boot screen and pre-flight check, and the
  facilitator console shows KEYPAD OK / NO LINK.
* **Wiring:** rows R1–R4 on GP2–GP5, columns C1–C3 on GP6–GP8 (a common membrane keypad's
  7 pins, left to right, are R1 R2 R3 R4 C1 C2 C3). No resistors needed: columns use the
  internal pull-ups. Change `ROW_PINS` / `COL_PINS` in `config.h`.
* **Keys:** `KEYMAP` in `config.h`. The bottom row `* 0 #` is DEL, 0, ENTER. Holding DEL
  for `HOLD_CLEAR_MS` (800 ms) also sends CLR. `CMD:DEBUG:1` logs `LOG:KEY:<row>:<col>` for
  each press, so you can check the wiring in Serial Monitor.

### Cut-the-wire (`WIRES`)

* **Fitted wires:** `WIRES_FITTED` channels are used and the rest are ignored.
* **Rules:** a rule is a list of wires to cut, ordered or not (`RULES` in `config.h`, one per
  `DIFF`).
  * Cutting any other wire is a strike: `STRIKE:WRONG_WIRE:n`, once per wire.
  * In an ordered rule, a listed wire cut out of turn is a strike (`STRIKE:WRONG_ORDER:n`),
    but it still counts, so the puzzle stays solvable.
* **Debounce:** 80 ms, and cuts latch: a wire that touches again is still cut.
* **Faults:** when not enabled (standby, or before the finale), any cut wire is reported as
  `STATE:FAULT`, with `LOG:WIRES_CUT:3,7`. The Q's pre-flight screen shows "CHECK BOARD".
  Re-clamping the segment clears it.
* **Early cuts:** wires already cut when the finale enables are judged straight away, with
  no order strike.
* **Reports:** `EVT:CUT:n` for every cut while enabled. The Q plays a snip sound for each.

## Hardware notes

* **TPIC6B595:**
  * Put a 10 kΩ pull-up from **G** to 5 V so lamps stay dark while the Nano boots or is
    being flashed.
  * Tie SRCLR to 5 V.
  * SPI runs at 1 MHz, and the pattern is re-sent every 500 ms in case of noise on long
    lamp cables.
* **MCP23017:** all inputs use the internal pull-ups, read 200×/s.
  * With long switch runs, add 4.7 kΩ external I²C pull-ups and consider 100 kHz:
    `Wire.setClock` in `setup()`.
  * A chip that stops answering puts the board into FAULT, and it retries every 2 s. It
    never hangs.
* **Ejector and lock solenoids:** drive them through a logic-level MOSFET with a flyback
  diode. Ejectors are pulsed (400 ms) and never held.
* **Watchdog:** a 2 s hardware watchdog resets the board if the loop ever stalls. The Uno Q
  sees it reconnect and re-syncs it without wiping progress.
