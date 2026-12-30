# TeamDefuse – main controller (Arduino Uno Q, Linux side)

Game state machine, CRT-style screen, AI voice and sound for the TeamDefuse bomb-defusal box.
Python 3.8+ with pygame (on Python < 3.11 also `pip install tomli`). It runs on the Uno Q's Debian side and on any laptop with simulated
inputs.

On Windows, double-click **`Start TeamDefuse.bat`** to run it on your PC (simulated boards,
in a window), and **`Update TeamDefuse.bat`** to download the latest files (git pull).
On Linux or the Uno Q, use **`./start-teamdefuse.sh`** (full screen; add `--windowed` for a window) and **`./update-teamdefuse.sh`** in the same way. Run **`./install-shortcuts.sh`** once to put Start, Update and folder shortcuts on the desktop. To flash a Nano R4 plugged into the Uno Q: **`./flash-nano.sh simon`** (also `simon_toggle_test`, `lightboard`, `lightboard_bench_test`, `wires`, `list`, `monitor`).
(they are executable; in the file manager choose "Run" or "Run in terminal").
From a terminal:

```
python -m teamdefuse --sim --windowed --fast      # laptop: everything simulated
python -m teamdefuse                              # Uno Q: real boards, fullscreen
python -m pytest                                  # game rules, serial handshake, firmware end-to-end
make -C firmware/test                             # module firmware logic tests
python tools/screenshots.py screenshots/          # render every screen to PNG, headless
```

## Laptop quick start

```
pip install -r requirements.txt
python -m teamdefuse --sim --windowed --fast
```

* **F1** lists the simulator keys. Hold **Left Ctrl** and press a letter to act as a player:
  `L` solves the Lightboard, `K` turns the CAPTCHA key, `1`–`4` press the CAPTCHA
  buttons, `C` inserts a cartridge, `D` presses DO NOT PUSH, `S` solves Simon, `W` solves the
  finale, `5`–`9` unplug or replug a board (`9` = radio keypad).
* Type the password on the keyboard (default `ANFi3ld!9`, case-sensitive, any characters) and press Enter. The radio passcode
  (default `35711`) can't be typed on the keyboard: in the game it comes only from the Pico
  keypad. In the simulator, the keyboard's **numpad** stands in for that keypad (digits, Enter,
  `.` = DEL, `*` = DEL held, i.e. clear), and it never types into the password. The code shows
  in the "SIM 7-SEG" box on screen, not on the monitor. See Radio below.
* The facilitator console shows the current answers.
* **Ctrl+Shift+M** opens the facilitator console. **Ctrl+Shift+Enter** starts the game or
  skips the intro.

## Layout

| Path | What |
|---|---|
| `teamdefuse/game.py` | **All game rules.** Phases BOOT → STANDBY → INTRO → RUNNING → FINALE → WIN/LOSE. Has no pygame or serial code, so it is fully unit-tested. |
| `teamdefuse/protocol.py` | Q ↔ module line protocol (the full spec is in the docstring). |
| `teamdefuse/bus.py` | USB serial discovery. Boards are trusted only after `ID:<NAME>`, heartbeat timeout marks them offline, and they reconnect at any time. |
| `teamdefuse/hardware.py` | Uno Q I/O (slots, locks, latch, CAPTCHA) through the Arduino Bridge. |
| `teamdefuse/puzzles.py` | Password and CAPTCHA logic (handled on the Q). |
| `teamdefuse/audio.py` | AI voice queue with priorities, instability tiers, subtitles, synthesised placeholder SFX and ambience. |
| `teamdefuse/ui/` | `screens.py` (all screens; laid out on a 960×540 grid, drawn at native resolution), `codefeed.py` (the random code for the SYSTEM TRACE panel), `theme.py` (antialiased text), `crt.py` (light scanlines, vignette, flicker, glitch, static). |
| `teamdefuse/facilitator.py` | Override console. |
| `teamdefuse/sim.py` | Simulated boards and I/O. They use the real protocol, so the game takes the same code path as on hardware. |
| `config/default.toml` | Every tunable. Put your overrides in `config/local.toml` (git-ignored). |
| `config/voice_lines.toml` | Script for the AI: triggers, 2–4 variants each, file names. |
| `firmware/teamdefuse_q_io/` | STM32 sketch for the Uno Q: slot sensors, lock solenoids, latch, CAPTCHA, ejector. |
| `firmware/simon`, `lightboard`, `wires` | Nano R4 module sketches + shared `TeamDefuse` library: see `firmware/README.md`. |

## Game flow as implemented

1. **BOOT** shows a BIOS-style screen and waits for every enabled board to announce its ID.
   After `boot.module_timeout` it continues without missing boards.
2. **STANDBY** shows a pre-flight check for the facilitator: board links, cartridge bays empty,
   and a DO NOT PUSH test. Start the game from the console with `S`.
3. **INTRO** plays the AI briefing, then the clock starts. Password and Lightboard are enabled.
   Every clue lives in the **operator manual**, so the screen gives no solving help. The
   display is the boxed green-CRT layout: header `TEAMDEFUSE // <TEAM OR COMPANY NAME>`
   (set `branding.client`, or type it before a session in the facilitator console with
   `N`), subsystems, cartridge bays, the detonation timer and one console. No AI text on
   screen (the AI is heard); a SYSTEM TRACE panel types out endless C-style firmware
   source, hackertyper style: slowly when calm (`display.trace_speed`) and faster in
   direct proportion to how fast the players type (`display.trace_per_key`), gliding
   smoothly between speeds; bigger moments (solves, cartridges) count as a flurry of keys.
   It is purely decorative
   * **QR code:** the password screen shows a QR code (top right) for
     `https://teamdefuse.com/social/`. To change the link, run
     `python tools/make_qr.py <url>` (needs `pip install segno`, on a PC only).
   * **Secret words** (`password.secrets`, typed exactly in lower case) aren't counted as
     attempts. The screen shows "ANALYSIS PRIMED", and one character of the **next** entry
     is checked: the Nth word in the list checks character N. It's filled green if right,
     faded out if wrong (capitals count). While wrong, another random character is checked, up
     to 3 (`password.clue_max`): each is revealed in turn (`clue_step`), with the wrong ones
     blinking once. It stays up for `password.clue_seconds` or until typing, and the marks stay
     on that entry in the password history. Each word works **once** a game ("ALREADY
     USED" after that). While a check is waiting, a password already tried is refused
     ("ALREADY ATTEMPTED") and the check waits for a new one; another secret word isn't
     used up (the screen shows "ANALYSIS PRIMED" again).
   * **Password history:** every password submitted is logged. On the password keyboard,
     **Tab** shows / hides the list on the console, **Up/Down** switches between chronological
     (numbered, timestamped) and A-Z (each entry once, with how often it was tried), and
     **Left/Right** turn the page. Typing closes it. It exists only while the password is
     active.
   * **The password and the CAPTCHA never interfere:** the CAPTCHA key and buttons do
     nothing until the password is solved, and the keyboard never reaches the CAPTCHA.
4. **Password solved:** the compartment latch releases and Simon is scheduled
   `simon.auto_trigger_after` seconds later.
   * **Radio** starts now. The Teensy plays the signals; the team decodes the Morse and punches
     the passcode (`radio.code`, up to 5 digits) into the 3×4 radio keypad, like a safe. The
     keypad is a Raspberry Pi Pico on the bus (`firmware/numpad`, ID `NUMPAD`). It is the only
     way to enter the code: the keyboard has no effect on it, and the keypad has no effect on
     the password. The monitor shows
     nothing: the code appears on the TM1637 7-segment display on the Lightboard Nano
     (`radio.display_module`), which the Q drives with `CMD:SEG:<text>` / `CMD:SEGBLINK:<text>`.
     * Empty shows `-----`; digits fill in from the left.
     * After the 5th digit the code is checked automatically (`radio.check_delay`, 0.5 s).
       Enter checks a shorter code early.
     * DEL deletes a digit; holding DEL (0.8 s) clears the whole code.
     * Wrong: `Err` blinks for `radio.attempt_lockout` seconds, then it clears. Right: `OPEn`.
     The code is sent to the Teensy at every ARM (`CMD:CODE:<digits>`).
   * **CAPTCHA** is a quiz with a bank, like a TV quiz. It has a spring-return key (the
     **bank** key) and four coloured buttons.
     * The first turn after the password starts it, and it then **stays on** until it's
       solved. During Simon it is hidden and frozen; it comes back by itself afterwards.
     * **A button answers the question straight away.** Each question is asked once. Right
       answers build a **chain** (up to 5); a wrong answer loses the chain that isn't banked.
     * **Turning the key banks the chain** and buys a clue. The clue appears **only on the
       Lightboard**; the screen never shows a result:

       | Banked | Clue |
       |---|---|
       | 1–2 | **2×2 scan.** Rings of light ripple out from the middle of the Lightboard, then it goes dark except a blinking 2×2 cursor (see `docs/lightboard_2x2_bank.gif`, and `lightboard_2x2_none_right.gif`); it stays dark until the scan ends. The buttons move it (red left, green right, blue up, yellow down); the key fires it. Its four lamps chase round clockwise twice, like a loading circle, then all four flash once for each lamp that's right, or stay dark for 5 s if none are. |
       | 3–4 | **3×3 scan.** The same with a 3×3 square (the chase goes round its edge; up to 9 flashes). See `docs/lightboard_3x3_bank.gif`. |
       | 5 | **Fault scan.** No aiming: the whole board lights, rings ripple out from the middle and turn into rain, and the last drops land on (up to) 4 wrong lamps, which then blink. The chain stops at 5, so it must be banked. See `docs/lightboard_fault_scan.gif`. |

     * The screen shows the question (text answers as lamps in the button colours, or a
       picture grid), the score, the bank ladder, and a **radar of the Lightboard**: its 56
       lamps in green (an empty circle is off), each refreshed only as the sweep passes over
       it. The five segments round it are the bank: one lights per right answer in the
       current chain (they blink amber when it's full, and go dark once the bank is closed). The Lightboard reports its lamps
       with `LAMPS:<hex>`; the radar never shows the clue animations.
     * **Passing:** a round ends when every question has been asked and nothing is left to
       bank. With at least 75% right (`captcha.pass_ratio`; 15 of the 20 demo questions) it's
       solved and the cartridge ejects. Otherwise it **restarts** from the first question,
       and the bank is **closed** from then on: banking only works the first time through.
       The demo has 20 questions, 16 of them PLACEHOLDER text questions in
       `config/default.toml`.
     * No clue if the Lightboard is already solved. A clue cut short by Simon is offered
       again afterwards. `captcha.lightboard_scan = false` turns clues off.
     * **Picture questions** look like online CAPTCHAs: a "SELECT THE TILE" bar and a 2x2
       grid of pictures, one per button (top left red, top right green, bottom left blue,
       bottom right yellow). Use `images = [4 files]` for one picture per tile, or
       `image = "file"` for one picture cut into four squares; the answer is the button
       colour. Pictures go in `assets/images/captcha/` (the ones there are placeholders).
     * In the simulator a **SIM LIGHTBOARD** panel (bottom left) shows the clues, with a
       made-up set of wrong lamps.
5. **Simon (self-destruct):**
   * **DO NOT PUSH** before Simon has run: forfeit, full run now, and a shorter punishment
     run comes back at the scheduled time.
   * **Timer fires first:** full run with no forfeit and the "praise" line.
   * **Pressed after Simon has run:** forfeit and another short run.
   * **During Simon, DO NOT PUSH is part of the sequence:** a step where every lamp lights
     steadily means "press DO NOT PUSH". Pressing it on any other step is a strike. No forfeit.
   * **Simon pauses every other puzzle:** their boards are disabled (Lightboard goes dark;
     switches flipped meanwhile don't count), typing and CAPTCHA buttons are ignored, hints
     stay silent. The countdown keeps running.
   * An offline Simon board is skipped, and `simon.timeout` auto-completes a run, so it can
     never stall.
6. **Solving** Lightboard, Radio or CAPTCHA ejects a cartridge (`CMD:EJECT`, or the Q's own
   ejector for CAPTCHA). Each inserted cartridge locks after `slots.lock_delay`.
7. **All slots locked:** FINALE. The Wires board is enabled. A wrong cut is a strike or an
   instant loss (`finale.wrong_cut`).
8. **WIN/LOSE** shows the mission log (times for the debrief). The facilitator presses `R` to
   reset: locks release, boards are re-armed, back to STANDBY.

**AI behaviour:**
* **Hints:** each active module escalates through hint 1/2/3 after 90/180/300 s without
  progress, pointing the team back to the relevant part of the manual. A `PROG:` report
  resets that module's clock; time spent in Simon doesn't count. CAPTCHA's clock starts when
  the password opens the compartment, even before the key goes in. Global cooldown between
  hints.
* **Instability:** rises at `ai.instability_tiers`. Glitches get heavier, tier-1/2 voice
  variants take over, and red herrings start.
* **Timer:** `timer.on_zero` can be `lose`, `overtime` or `nothing`, and `timer.visible = false`
  hides the countdown. Until then a background tick sounds every second, alternating the countdown beep and the same beep slightly lower
  (`timer.tick`). In the last 10 minutes the louder bomb countdown beep takes over (`timer.beep`,
  `timer.beep_from = 600`): every second, twice a second in the last minute and four times a
  second (higher) in the last 10 s. Suspense music fades in at the same point
  (`timer.music_from`, `audio.music_volume`) and fades out on pause, win or lose. The music
  is a generated placeholder loop: put a real track at `assets/sfx/suspense.ogg` to replace it. Both are left open until playtesting.

**Reliability:**
* A crash is caught per frame and logged. systemd restarts the process if it exits.
* The game snapshot is saved every 5 s. After a power cut, STANDBY → console `V` resumes the
  session paused, with the locks restored.
* Logs go to `~/.local/state/teamdefuse/logs/`.

## Facilitator console (Ctrl+Shift+M)

| Key | Action |
|---|---|
| `S` / `I` / `V` | Start / skip intro / resume after crash |
| `P` | Pause (freezes clock, hints and Simon timer) |
| `1`–`4` | Force-solve Access Control / Power Grid / Signal / Ident (earlier stages are solved first so the flow stays consistent) |
| `5` / `6` | Trigger / complete self-destruct |
| `7` | Skip to finale |
| `H` | Play the next hint now |
| `=` / `-` | ±60 s |
| `W` / `L` | Force win / lose |
| `R` | Reset to standby |
| `U` | Release all locks (maintenance) |
| `K` | CAPTCHA key: one turn (starts the CAPTCHA, then confirms the selected answer) |
| `Z` / `X` / `C` / `B` | CAPTCHA buttons 1–4 (red / green / blue / yellow). While the CAPTCHA is on they select an answer; otherwise they do nothing. Each press says on screen what it did, or why it did nothing |
| `Tab` | Peek: shrink the console to a strip at the bottom so the screen is visible (keys still work). Using a CAPTCHA key peeks automatically |
| `A` | Mute |
| `Q` | Quit (not allowed mid-game) |

Dangerous keys ask for `Y`. Set `facilitator.pin` to require a PIN.

## Module protocol (summary)

The full spec is in `teamdefuse/protocol.py`. ASCII lines at 115200 baud, fields separated
by `:`.

* **Board → Q:** `ID:SIMON:1.0`, `HB`, `STATE:ACTIVE`, `PROG:3:12`, `SOLVED`, `STRIKE:reason`,
  `EVT:name:data`, `LOG:text`
* **Q → board:** `WHO`, `HB`, `RESET`, `ARM`, `ENABLE`, `DISABLE`, `DIFF:n`,
  `CMD:START:FULL|SHORT`, `CMD:EJECT`, `CMD:SOLVE`

When a board reconnects mid-game, the Q re-sends its state (`ARM`, then `ENABLE` or
`CMD:SOLVE`), so a USB glitch never loses a solve.

## Deploying on the Uno Q

```
sudo apt install python3-pygame python3-serial python3-tomli espeak-ng
git clone <this repo> ~/teamdefuse && cd ~/teamdefuse
python3 tools/make_placeholder_voices.py           # optional: robotic placeholder voice
cp deploy/teamdefuse.service ~/.config/systemd/user/ && systemctl --user enable --now teamdefuse
```

* Add the user to the `dialout` group for `/dev/ttyACM*`.
* Flash `firmware/teamdefuse_q_io` to the Q's MCU from App Lab or the Arduino IDE.
* **8BitDo Super Buttons:** program the DO NOT PUSH button to send **F13**. Players can't type
  F13 by accident. Change it under `keys.do_not_push`.
* **Audio** goes to the default ALSA/Pulse sink. Select the USB-C 3.5 mm adapter as the default
  output.
* **Sharpness and performance:** frames are drawn at the monitor's native resolution
  (`display.render_scale = "native"`) with antialiased text, so everything is crisp. The CRT
  look (scanlines, vignette, glow, flicker) is kept light and tunable in `[display]`; set
  `glow = 0` for razor-sharp text. A frame takes ~5 ms on a laptop. If the Q can't hold
  30 fps at 1080p, try these in order:
  1. Set `display.render_scale = 1.5` (or `1.0`): fewer pixels, smoothly scaled up.
  2. Set `display.fps = 25`.
  3. Set `display.scanlines`/`vignette` to `0`.

## Open items / to verify on hardware

* **Arduino Bridge API.** `BridgeHardware` and the STM32 sketch assume the App Lab Bridge API:
  `Bridge.provide/call` in Python, and `Bridge.provide/notify` with `Arduino_RouterBridge.h`
  on the MCU. Check both names against the installed versions. Also check that a plain Python
  process can import `arduino.app_utils` outside an App Lab app. If it can't, the fallback is a
  small USB "Q-IO" board that uses the same serial protocol. Without the Bridge the game logs
  an error and runs with slots/CAPTCHA disabled (facilitator overrides still work).
* **Pin numbers** in the sketch are placeholders. Also check that lock polarity
  (`LOCK_ACTIVE_HIGH`) and the latch pulse match your solenoids.
* **Placeholder content:** CAPTCHA questions, the password, hint text and red herrings.
* **Undecided rules:** the forfeit amount, strike penalty and timer behaviour are config values
  waiting for playtesting.
