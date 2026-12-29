"""Render every screen headlessly to PNGs (no monitor needed). Also a full-flow smoke test.

    python tools/screenshots.py [out_dir]
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pygame  # noqa: E402

from teamdefuse.app import App, parse_args  # noqa: E402


def main() -> None:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "screenshots")
    out.mkdir(parents=True, exist_ok=True)
    app = App(parse_args(["--sim", "--windowed", "--size", "1920x1080", "--fast"]))
    app.snaps.path = out / "snapshot.json"
    app.renderer.set_client("ACME LOGISTICS")          # demo team / company name
    g, bus, hw = app.game, app.bus, app.hw
    t = [1000.0]

    def run(seconds: float, step: float = 1 / 30):
        end = t[0] + seconds
        while t[0] < end:
            t[0] += step
            app.step(t[0])

    def shot(name: str):
        pygame.image.save(app.screen, str(out / f"{name}.png"))
        print("saved", name)

    app.audio.start_ambience()
    run(1.2); shot("01_boot_early")
    run(2.6); shot("02_boot_links")
    run(6.0); shot("03_standby")
    g.start_game(); run(2.0); shot("04_intro_typing")
    run(2.5)
    assert g.phase.value == "RUNNING", g.phase
    run(3); g.password_text("Anf"); run(0.5); shot("05_password_typing")
    app.handle_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_KP9, unicode="9", mod=0))
    app.handle_event(pygame.event.Event(pygame.TEXTINPUT, text="9"))
    assert g.password.buffer == "Anf", "the radio keypad must not reach the password"
    g.password.buffer = ""; g.password_text("Falcon"); g.password_submit(); run(1.0); shot("06_access_denied")
    # a few wrong guesses for the history; secret words check one character of the next one
    g.password.rng.seed(0)                       # the extra checks are random: fixed for the shots
    for w in ("boomer", "Hammer", "anfield", "Bravo7", "redwire", "ANField!"):
        run(0.6); g.password_text(w); g.password_submit(); run(1.1)
    logged = [c for *_x, c in g.password_log][-4:]
    assert logged[0][0] == (0, False) and len(logged[0]) == 3 and logged[1:] == [None, None, ((2, True),)]
    kb = lambda k: app.handle_event(pygame.event.Event(pygame.KEYDOWN, key=k, unicode="", mod=0))  # noqa: E731
    for i in range(4):
        hw.button(i)                                         # CAPTCHA buttons: nothing before the password
    hw.turn_key(); run(0.3)
    assert not g.history_open and g.modules["CAPTCHA"].state.value == "LOCKED"
    kb(pygame.K_TAB); run(0.5); shot("06b_history_chronological")   # password keyboard: Tab
    kb(pygame.K_DOWN); run(0.5); shot("06c_history_alphabetical")   # Up/Down: sort
    kb(pygame.K_TAB); run(0.3)
    key = lambda k, u="": app.fac.handle_key(pygame.event.Event(pygame.KEYDOWN, key=k, unicode=u, mod=0))  # noqa: E731
    app.fac.toggle(); key(pygame.K_z, "z"); run(0.5); shot("06d_console_peek")   # console button 1: no effect yet
    assert not g.history_open and app.fac.peek and "NO EFFECT" in app.fac.message
    key(pygame.K_ESCAPE); run(0.3)
    assert not app.fac.open
    g.password_text("Falcon"); g.password_submit(); run(0.3); shot("06e_already_attempted")   # repeat: not counted
    run(1.0)
    g.password_text("toned"); g.password_submit(); run(0.5); shot("06f_secret_primed")     # secret word
    # character 2 is wrong, so more are checked: wrong, wrong, then a green one (seeded)
    run(1.2); g.password.rng.seed(1); g.password_text("Anfield!8"); g.password_submit()
    assert g.password.clue == ((1, False), (2, False), (7, True))

    def lit(after):                              # a frame with the blinking ones lit
        run(after)
        while g.password.clue_blink_dark(g.now):
            run(1 / 30)
    lit(0.2); shot("06g_check_1_wrong")
    lit(1.2); shot("06h_check_2_wrong")
    run(2.4); shot("06i_check_3_right")
    assert g.password.clue_showing(g.now)
    run(1.5); g.password_text("ANFi3ld!9"); g.password_submit(); run(1.4); shot("07_granted_typing")
    def press(k, text=""):                       # a real key through the app, as pygame sends it
        app.handle_event(pygame.event.Event(pygame.KEYDOWN, key=k, unicode=text, mod=0))
        if text:
            app.handle_event(pygame.event.Event(pygame.TEXTINPUT, text=text))
    run(6)
    press(pygame.K_4, "4"); press(pygame.K_RETURN); run(0.2)
    assert g.radio.buffer == "", "the keyboard must not reach the radio code"
    press(pygame.K_KP4, "4"); press(pygame.K_KP7, "7"); run(0.4); shot("08_radio_entry")   # sim keypad: "47---"
    assert g.radio.buffer == "47" and bus.mods["LIGHTBOARD"].seg == ("47---", False)
    lbs = bus.mods["LIGHTBOARD"]
    def lamp_shot(name, at):                     # the Lightboard (sim overlay) at a moment of a clue
        run(at); shot(name)
    hw.turn_key(); run(0.3)                                                  # start the CAPTCHA
    hw.button(1); run(2.2); shot("09_captcha")                              # q1 right: chain 1, q2 asked
    hw.button(2); run(2.2)                                                   # q2 right: chain 2
    shot("09b_captcha_pictures")                                             # q3: pictures, chain 2
    hw.button(2); run(2.2)                                                   # q3 right: chain 3
    hw.turn_key(); run(0.4); shot("09d_bank_aim")                            # bank 3: aim a 3x3 on the board
    hw.button(0); hw.button(3); run(0.2)                                      # left, down
    hw.turn_key(); lamp_shot("09e_clue_running", 0.6)                        # the 3x3 chase on the board
    assert "CMD:PROBE:2:3:3" in lbs.sent, (lbs.sent[-3:], g.captcha.index, g.captcha.chain, g.captcha.results, g.captcha.scan, g.modules["CAPTCHA"].state, g.simon)
    run(9); assert g.captcha.scan == ""
    hw.button(0); run(0.3); shot("09c_captcha_split_picture")               # q4 wrong: nothing to bank
    run(2)
    def right():                                 # answer the current question right
        q = g.captcha.current
        hw.button(q.options.index(q.answer)); run(0.4)
    for _ in range(5):
        right()
    assert g.captcha.full
    hw.turn_key(); lamp_shot("09f_fault_scan_sweep", 1.4)                    # bank 5: the sweep
    assert lbs.sent[-1] == "CMD:FAULTS"
    run(9)
    while g.captcha.current is not None:
        right()
        if g.captcha.full:
            hw.turn_key(); run(10.5)
    hw.turn_key(); run(0.3); hw.turn_key(); run(9)                          # bank the rest, fire
    assert g.modules["CAPTCHA"].state.value == "SOLVED", (g.captcha.index, g.captcha.chain, g.captcha.scan)
    bus.inject("LIGHTBOARD", "SOLVED"); run(4)
    hw.insert_next(); hw.insert_next(); run(4); shot("10_two_cartridges")
    g.do_not_push(); run(9); shot("11_simon")
    bus.inject("SIMON", "SOLVED"); run(4)
    g.t = 1500; g.tier = 1; run(1); shot("12_unstable")
    if g.simon.value == "ACTIVE":
        bus.inject("SIMON", "SOLVED"); run(4)
    g.radio.buffer = ""; g.radio_text(g.radio.answer); g.radio_submit(); run(5); hw.insert_next(); run(1.5)
    assert g.phase.value == "FINALE", g.phase
    run(5); bus.inject("WIRES", "STRIKE:X"); run(3); shot("13_finale")
    app.fac.toggle(); run(0.2); shot("14_facilitator")
    app.fac.toggle()
    bus.inject("WIRES", "SOLVED"); run(6); shot("15_win")
    run(8); shot("15b_mission_log")
    g.reset_to_standby(); run(1)
    g.start_game(); run(8); g.force_lose(); run(0.6); shot("16_lose_static"); run(6); shot("17_lose")
    app.show_sim_help = True; g.reset_to_standby(); run(0.5); shot("18_sim_help")
    print("flow OK")


if __name__ == "__main__":
    main()
