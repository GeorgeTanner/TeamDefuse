"""Game state machine tests: fake clock, simulated boards, recorded announcer. No pygame."""
from __future__ import annotations

import random

import pytest

from teamdefuse import protocol
from teamdefuse.config import load_config
from teamdefuse.game import Game, ModState, Phase, SimonState
from teamdefuse.sim import SimBus, SimHardware


class FakeAnnouncer:
    def __init__(self):
        self.said: list[str] = []
        self.sfx_played: list[str] = []

    def say(self, trigger, priority="normal", tier=0):
        self.said.append(trigger)
        return True

    def sfx(self, name):
        self.sfx_played.append(name)

    def stop_voice(self):
        pass

    def music(self, name):
        self.music_now = name


class Rig:
    def __init__(self, **over):
        base = {"boot": {"min_duration": 1, "module_timeout": 3}, "intro": {"duration": 2},
                "ai": {"red_herrings": False}}
        for k, v in over.items():
            base.setdefault(k, {}).update(v)
        self.cfg = load_config(overrides=base)
        self.bus = SimBus(self.cfg, instant=True)
        self.hw = SimHardware(int(self.cfg.get_path("slots.count")))
        self.ann = FakeAnnouncer()
        self.game = Game(self.cfg, self.bus, self.hw, self.ann, rng=random.Random(1))
        self.now = 100.0

    def tick(self, seconds=0.0, step=0.1):
        end = self.now + seconds
        while True:
            self.bus.poll(self.now)
            self.game.update(self.now)
            if self.now >= end:
                break
            self.now = min(end, self.now + step)

    def to_running(self):
        self.tick(1.5)
        assert self.game.phase == Phase.STANDBY
        assert self.game.start_game()
        self.tick(2.5)
        assert self.game.phase == Phase.RUNNING
        return self.game

    def solve_password(self):
        self.game.password_text(self.game.password.answer)
        self.game.password_submit()
        self.tick(0.1)


@pytest.fixture
def rig():
    return Rig()


def test_boot_waits_for_modules_then_standby(rig):
    rig.tick(0.5)
    assert rig.game.phase == Phase.BOOT
    rig.tick(1.0)
    assert rig.game.phase == Phase.STANDBY
    assert all(m.online for m in rig.game.bus_modules)
    assert "ARM" in rig.bus.mods["SIMON"].sent


def test_boot_timeout_with_missing_module():
    r = Rig()
    r.bus.mods["RADIO"].forced_offline = True
    r.tick(2.0)
    assert r.game.phase == Phase.BOOT
    r.tick(1.5)
    assert r.game.phase == Phase.STANDBY         # never stalls on a dead board


def test_start_activates_password_and_lightboard(rig):
    g = rig.to_running()
    assert g.modules["PASSWORD"].state == ModState.ACTIVE
    assert g.modules["LIGHTBOARD"].state == ModState.ACTIVE
    assert g.modules["RADIO"].state == ModState.LOCKED
    assert rig.bus.mods["LIGHTBOARD"].enabled
    assert not rig.bus.mods["RADIO"].enabled
    assert rig.hw.compartment_locked


def test_password_wrong_then_right(rig):
    g = rig.to_running()
    g.password_text("WRONG")
    g.password_submit()
    assert "password_wrong" in rig.ann.said
    g.password_text("X")                         # locked out during "ACCESS DENIED"
    assert g.password.buffer == ""
    rig.tick(2)
    rig.solve_password()
    assert g.modules["PASSWORD"].state == ModState.SOLVED
    assert not rig.hw.compartment_locked
    assert g.modules["RADIO"].state == ModState.ACTIVE and rig.bus.mods["RADIO"].enabled
    assert g.modules["CAPTCHA"].state == ModState.LOCKED      # waits for the key
    assert g.simon_due == pytest.approx(g.t + g.simon_delay, abs=0.2)


def test_password_is_case_sensitive(rig):
    g = rig.to_running()
    ans = g.password.answer
    g.password_text("aB")
    assert g.password.buffer == "aB"                    # shown exactly as typed
    g.password.buffer = ""
    g.password_text(ans.swapcase())
    g.password_submit()
    assert not g.password.solved                        # wrong case is wrong
    rig.tick(2)
    g.password_text(ans)
    g.password_submit()
    assert g.password.solved


def test_password_accepts_symbols_and_digits(rig):
    g = rig.to_running()
    g.password_text("Anfi3ld!")
    assert g.password.buffer == "Anfi3ld!"
    g.password_text("\x07")                             # control characters ignored
    assert g.password.buffer == "Anfi3ld!"


def test_password_case_insensitive_option():
    r = Rig(password={"case_sensitive": False, "max_length": 24})
    g = r.to_running()
    g.password_text(" ".join(g.password.answer.lower()))
    g.password_submit()
    assert g.password.solved


def test_cartridge_modules_eject_on_solve(rig):
    g = rig.to_running()
    rig.solve_password()
    rig.bus.inject("LIGHTBOARD", "SOLVED")
    rig.tick(0.1)
    assert g.modules["LIGHTBOARD"].state == ModState.SOLVED
    assert "CMD:EJECT" in rig.bus.mods["LIGHTBOARD"].sent
    g.force_solve("CAPTCHA")
    assert rig.hw.ejected == ["CAPTCHA"]


def test_slots_lock_and_finale_then_win(rig):
    g = rig.to_running()
    for _ in range(3):
        rig.hw.insert_next()
        rig.tick(0.6)
    assert rig.hw.locks == [True, True, True]
    assert g.phase == Phase.FINALE
    assert rig.bus.mods["WIRES"].enabled
    rig.bus.inject("WIRES", "STRIKE:BAD")
    rig.tick(0.1)
    assert g.strikes == 1 and g.phase == Phase.FINALE
    rig.bus.inject("WIRES", "SOLVED")
    rig.tick(0.1)
    assert g.phase == Phase.WIN
    assert not rig.bus.mods["WIRES"].enabled


def test_wrong_cut_can_be_fatal():
    r = Rig(finale={"wrong_cut": "lose"})
    g = r.to_running()
    g.force_finale()
    r.bus.inject("WIRES", "STRIKE")
    r.tick(0.1)
    assert g.phase == Phase.LOSE


def test_simon_timer_trigger_no_forfeit(rig):
    g = rig.to_running()
    rig.solve_password()
    rig.tick(g.simon_delay + 0.5)
    assert g.simon == SimonState.ACTIVE and g.simon_mode == "FULL"
    assert "simon_timer" in rig.ann.said
    assert g.penalty == 0
    assert "CMD:START:FULL" in rig.bus.mods["SIMON"].sent
    rig.bus.inject("SIMON", "SOLVED")
    rig.tick(0.1)
    assert g.simon == SimonState.DONE
    assert not g.simon_repeat_pending


def test_do_not_push_forfeit_and_short_repeat(rig):
    g = rig.to_running()
    g.do_not_push()                               # before password: still triggers
    assert g.simon == SimonState.ACTIVE and g.simon_mode == "FULL"
    assert g.penalty == g.simon_forfeit
    assert "simon_button" in rig.ann.said
    g.do_not_push()                               # while active: mocked, no extra forfeit
    assert g.penalty == g.simon_forfeit
    rig.bus.inject("SIMON", "SOLVED")
    rig.tick(0.1)
    assert g.simon_repeat_pending
    rig.solve_password()                          # schedules the repeat
    rig.tick(g.simon_delay + 0.5)
    assert g.simon == SimonState.ACTIVE and g.simon_mode == "SHORT"
    assert "simon_repeat" in rig.ann.said
    rig.bus.inject("SIMON", "SOLVED")
    rig.tick(0.1)
    g.do_not_push()                               # after both runs: another short run
    assert g.simon_mode == "SHORT" and g.penalty == 2 * g.simon_forfeit


def test_simon_skipped_when_board_offline(rig):
    g = rig.to_running()
    rig.bus.toggle_online("SIMON")
    rig.tick(0.1)
    g.do_not_push()
    assert g.simon == SimonState.DONE              # game does not stall


def test_simon_safety_timeout():
    r = Rig(simon={"timeout": 10})
    g = r.to_running()
    g.force_simon()
    r.tick(10.5)
    assert g.simon == SimonState.DONE


def test_do_not_push_ignored_after_game_over(rig):
    g = rig.to_running()
    g.force_win()
    g.do_not_push()
    assert g.simon == SimonState.WAITING


def test_timer_zero_loses():
    r = Rig(timer={"duration": 20})
    g = r.to_running()
    r.tick(21)
    assert g.phase == Phase.LOSE


def test_timer_zero_overtime_keeps_playing():
    r = Rig(timer={"duration": 20, "on_zero": "overtime"})
    g = r.to_running()
    r.tick(21)
    assert g.phase == Phase.RUNNING and g.overtime
    assert "overtime" in r.ann.said


def test_time_warnings_and_pause():
    r = Rig(timer={"duration": 700})
    g = r.to_running()
    r.tick(101)
    assert "time_600" in r.ann.said
    g.toggle_pause()
    t = g.t
    r.tick(30)
    assert g.t == t
    g.toggle_pause()


def test_hints_escalate_per_module():
    r = Rig(hints={"tiers": [10, 20, 30], "cooldown": 1})
    g = r.to_running()
    r.tick(10.5)
    hints = [s for s in r.ann.said if s.startswith("hint_")]
    assert hints and hints[0].endswith("_1")
    r.tick(25)
    hints = [s for s in r.ann.said if s.startswith("hint_")]
    assert any(h.endswith("_3") for h in hints)


def test_progress_resets_hint_clock():
    r = Rig(hints={"tiers": [10, 20, 30], "cooldown": 1})
    g = r.to_running()
    r.solve_password()
    for i in range(1, 4):
        r.tick(6)
        r.bus.inject("RADIO", f"PROG:{i}:9")
    assert not any(s.startswith("hint_radio") for s in r.ann.said)


def test_module_reconnect_resyncs_state(rig):
    g = rig.to_running()
    rig.bus.toggle_online("LIGHTBOARD")
    rig.tick(0.1)
    assert not g.modules["LIGHTBOARD"].online
    rig.bus.mods["LIGHTBOARD"].sent.clear()
    rig.bus.toggle_online("LIGHTBOARD")
    rig.tick(0.1)
    sent = rig.bus.mods["LIGHTBOARD"].sent
    assert "ENABLE" in sent and "ARM" not in sent    # never wipe progress mid-game


def test_solved_from_locked_module_ignored(rig):
    g = rig.to_running()
    rig.bus.inject("RADIO", "SOLVED")             # radio not reachable yet
    rig.tick(0.1)
    assert g.modules["RADIO"].state == ModState.LOCKED


def test_strike_limit_loses():
    r = Rig(strikes={"max": 2})
    g = r.to_running()
    r.bus.inject("LIGHTBOARD", "STRIKE")
    r.bus.inject("LIGHTBOARD", "STRIKE")
    r.tick(0.1)
    assert g.phase == Phase.LOSE


def test_facilitator_force_solve_keeps_flow_consistent(rig):
    g = rig.to_running()
    g.force_solve("RADIO")                         # password auto-solved first
    assert g.modules["PASSWORD"].state == ModState.SOLVED
    assert g.modules["RADIO"].state == ModState.SOLVED
    assert "CMD:SOLVE" in rig.bus.mods["RADIO"].sent
    g.force_solve("WIRES")
    assert g.phase == Phase.WIN


def test_reset_to_standby_releases_locks(rig):
    g = rig.to_running()
    rig.hw.insert_next()
    rig.tick(1)
    g.force_lose()
    g.reset_to_standby()
    assert g.phase == Phase.STANDBY
    assert rig.hw.locks == [False, False, False]
    assert g.t == 0 and g.penalty == 0


def test_snapshot_restore_round_trip(rig):
    g = rig.to_running()
    rig.solve_password()
    rig.bus.inject("LIGHTBOARD", "SOLVED")
    rig.hw.insert_next()
    rig.tick(30)
    snap = g.snapshot()

    r2 = Rig()
    r2.tick(1.5)
    assert r2.game.restore(snap)
    g2 = r2.game
    assert g2.phase == Phase.RUNNING and g2.paused
    assert g2.modules["LIGHTBOARD"].state == ModState.SOLVED
    assert g2.modules["PASSWORD"].state == ModState.SOLVED
    assert r2.hw.locks[0] and not r2.hw.compartment_locked
    assert g2.t == pytest.approx(g.t)


def test_protocol_parse():
    m = protocol.parse(b"PROG:3:7\r\n")
    assert m.kind == "PROG" and m.args == ("3", "7")
    assert protocol.parse(b"\xff\xfe garbage") is None
    assert protocol.parse("") is None
    assert protocol.cmd("start", "FULL").encode() == b"CMD:START:FULL\n"
    assert str(protocol.parse("id:simon:1.2")) == "ID:simon:1.2"


# ------------------------------------------------------------------ manual-driven flow
def test_captcha_starts_only_when_key_turned_after_password(rig):
    g = rig.to_running()
    rig.hw.turn_key()                              # key can't be reached before the password
    rig.tick(0.1)
    assert g.modules["CAPTCHA"].state == ModState.LOCKED
    rig.solve_password()
    assert g.modules["CAPTCHA"].state == ModState.LOCKED
    rig.hw.turn_key()
    rig.tick(0.1)
    assert g.modules["CAPTCHA"].state == ModState.ACTIVE    # and stays on once the key springs back
    assert "captcha_key_on" in rig.ann.said
    assert g.captcha.index == 0                    # the starting turn confirms nothing


def test_radio_passcode_entered_on_numpad(rig):
    g = rig.to_running()
    assert not g.radio_active()                    # not before the password
    assert f"CMD:CODE:{g.radio.answer}" in rig.bus.mods["RADIO"].sent   # Teensy told the code
    rig.solve_password()
    assert g.radio_active()
    g.radio_text("12AB")                           # digits only
    assert g.radio.buffer == "12"
    g.radio_submit()
    assert "radio_wrong" in rig.ann.said
    rig.tick(2)
    g.radio_text(g.radio.answer)
    g.radio_submit()
    assert g.modules["RADIO"].state == ModState.SOLVED
    assert "CMD:EJECT" in rig.bus.mods["RADIO"].sent


def test_simon_pauses_other_puzzles_but_not_the_clock(rig):
    g = rig.to_running()
    rig.solve_password()
    rig.hw.turn_key()
    rig.tick(0.1)
    for n in ("LIGHTBOARD", "RADIO"):
        rig.bus.mods[n].sent.clear()
    g.force_simon()
    assert rig.bus.mods["LIGHTBOARD"].sent[-1] == "DISABLE"
    assert rig.bus.mods["RADIO"].sent[-1] == "DISABLE"
    g.radio_text("1")
    q = g.captcha.current
    rig.hw.button(q.options.index(q.answer))
    rig.hw.turn_key()
    rig.bus.inject("LIGHTBOARD", "STRIKE")
    t0, rem0 = g.t, g.remaining
    rig.tick(5)
    assert g.radio.buffer == "" and g.captcha.index == 0 and g.strikes == 0
    assert g.t > t0 and g.remaining < rem0         # countdown keeps running
    rig.bus.inject("SIMON", "SOLVED")
    rig.tick(0.1)
    assert rig.bus.mods["LIGHTBOARD"].sent[-1] == "ENABLE"
    assert rig.bus.mods["RADIO"].sent[-1] == "ENABLE"
    g.radio_text("1")
    assert g.radio.buffer == "1"


def test_do_not_push_during_simon_is_a_sequence_input(rig):
    g = rig.to_running()
    g.do_not_push()                                # early press: forfeit + Simon now
    assert g.penalty == g.simon_forfeit and g.simon_repeat_pending
    rig.bus.mods["SIMON"].sent.clear()
    g.do_not_push()                                # mid-Simon: forwarded, no forfeit
    assert rig.bus.mods["SIMON"].sent == ["CMD:DNP"]
    assert g.penalty == g.simon_forfeit
    assert g.dnp_presses == 2


def test_hint_clock_ignores_time_spent_in_simon():
    r = Rig(hints={"tiers": [30, 60, 90], "cooldown": 1})
    g = r.to_running()
    r.tick(20)
    g.force_simon()
    r.tick(40)                                     # 60 s since start, 40 of it in Simon
    r.bus.inject("SIMON", "SOLVED")
    r.tick(5)
    assert not any(s.startswith("hint_") for s in r.ann.said)
    r.tick(10)
    assert any(s.startswith("hint_") for s in r.ann.said)


def test_password_history_toggle_and_sort(rig):
    g = rig.to_running()
    for word in ("zeta", "Alpha", "mike", "alpha"):
        g.password_text(word)
        g.password_submit()
        rig.tick(2)
    assert [e for _t, e, *_ in g.password_log] == ["zeta", "Alpha", "mike", "alpha"]
    g.history_key("toggle")                            # Tab: open history
    rig.tick(0.1)
    assert g.history_open and g.history_sort == "time"
    assert [e for _l, e, *_ in g.password_history()] == ["zeta", "Alpha", "mike", "alpha"]
    g.history_key("sort")                              # Up/Down: alphabetical
    rig.tick(0.1)
    assert g.history_sort == "alpha"
    assert [e for _l, e, *_ in g.password_history()] == ["Alpha", "alpha", "mike", "zeta"]
    g.history_key("sort")                              # and back to chronological
    rig.tick(0.1)
    assert g.history_sort == "time"
    g.password_text("x")                               # typing closes the history
    assert not g.history_open
    assert g.captcha.index == 0


def test_captcha_stays_on_through_simon_and_back(rig):
    g = rig.to_running()
    rig.solve_password()
    rig.hw.turn_key()
    rig.tick(0.1)
    g.force_simon()
    rig.hw.button(0)
    rig.hw.turn_key()                                  # frozen during Simon
    rig.tick(0.1)
    assert g.captcha.chain == 0 and g.captcha.index == 0
    rig.bus.inject("SIMON", "SOLVED")
    rig.tick(0.1)
    assert g.modules["CAPTCHA"].state == ModState.ACTIVE   # back on, no new turn needed
    q = g.captcha.current
    rig.hw.button(q.options.index(q.answer))
    rig.hw.turn_key()
    rig.tick(0.1)
    assert g.captcha.index == 1


def test_password_max_length_is_ten(rig):
    g = rig.to_running()
    g.password_text("ABCDEFGHIJKLMNOP")
    assert g.password.buffer == "ABCDEFGHIJ"


def test_repeated_wrong_password_is_not_counted(rig):
    g = rig.to_running()
    for word in ("Falcon", "Hammer"):
        g.password_text(word)
        g.password_submit()
        rig.tick(2)
    assert g.password.attempts == 2
    g.password_text("Falcon")                          # same as before: not counted
    g.password_submit()
    assert g.password.attempts == 2
    assert g.password.denied_until <= g.now            # no ACCESS DENIED lockout
    assert g.now < g.password.repeat_until             # ALREADY ATTEMPTED shown instead
    assert [e for _t, e, *_ in g.password_log] == ["Falcon", "Hammer"]
    rig.tick(1.1)
    g.password_text("falcon")                          # different case is a new entry
    g.password_submit()
    assert g.password.attempts == 3
    rig.tick(2)
    g.password_text(g.password.answer)                 # the answer still works afterwards
    g.password_submit()
    assert g.password.solved


def test_password_history_pages(rig):
    g = rig.to_running()
    for i in range(25):
        g.password_text(f"w{i:02d}")
        g.password_submit()
        rig.tick(2)
    g.history_key("toggle")                            # open: chronological, latest page
    rig.tick(0.1)
    assert g.history_pages() == 2 and g.history_page == 1
    assert [e for _l, e, *_ in g.history_page_rows()] == [f"w{i:02d}" for i in range(20, 25)]
    g.history_key("next")                              # Right: next page (wraps to 1)
    rig.tick(0.1)
    assert g.history_page == 0 and len(g.history_page_rows()) == 20
    g.history_key("sort")                              # A-Z starts on page 1
    rig.tick(0.1)
    assert g.history_sort == "alpha" and g.history_page == 0


def test_radio_passcode_safe_style_on_seven_segment(rig):
    g = rig.to_running()
    lb = rig.bus.mods["LIGHTBOARD"]
    rig.tick(0.1)
    assert lb.seg == ("", False)                   # blank before the password
    rig.solve_password()
    rig.tick(0.1)
    assert lb.seg == ("-----", False)              # radio live: five empty places
    g.radio_text("35")
    rig.tick(0.1)
    assert lb.seg == ("35---", False)
    g.radio_backspace()
    rig.tick(0.1)
    assert lb.seg == ("3----", False)
    g.radio_clear()                                # numpad *
    rig.tick(0.1)
    assert lb.seg == ("-----", False)
    g.radio_text("123456")                         # max five digits, then it checks itself
    assert g.radio.buffer == "12345"
    rig.tick(0.1)
    assert lb.seg == ("12345", False)
    g.radio_text("9")                              # ignored while it checks
    assert g.radio.buffer == "12345"
    rig.tick(0.6)
    assert "radio_wrong" in rig.ann.said and g.radio.attempts == 1
    assert lb.seg == ("Err", True)                 # wrong: Err blinks
    assert g.flash is None or "REJECTED" not in g.flash.text   # nothing on the monitor
    rig.tick(1.6)
    assert lb.seg == ("-----", False)              # and clears
    g.radio_text(g.radio.answer)                   # no ENTER needed
    rig.tick(0.7)
    assert g.modules["RADIO"].state == ModState.SOLVED
    assert lb.seg == ("OPEn", False)
    assert any(s.startswith("CMD:SEG") for s in lb.sent)
    assert not any(s.startswith("CMD:SEG") for s in rig.bus.mods["RADIO"].sent)


def test_seven_segment_resent_after_lightboard_reconnects(rig):
    g = rig.to_running()
    rig.solve_password()
    g.radio_text("47")
    rig.tick(0.1)
    lb = rig.bus.mods["LIGHTBOARD"]
    rig.bus.toggle_online("LIGHTBOARD")            # unplugged
    rig.tick(0.1)
    lb.seg = ("", False)                           # board rebooted: display blank
    g.radio_text("1")
    rig.bus.toggle_online("LIGHTBOARD")            # back
    rig.tick(0.1)
    assert lb.seg == ("471--", False)


def test_enter_checks_a_short_radio_code(rig):
    g = rig.to_running()
    rig.solve_password()
    g.radio_text("12")
    g.radio_submit()
    assert g.radio.attempts == 1 and "radio_wrong" in rig.ann.said


def test_radio_code_comes_only_from_the_pico_keypad(rig):
    g = rig.to_running()
    rig.tick(0.1)
    assert g.numpad_online                                   # the keypad is its own board
    lb = rig.bus.mods["LIGHTBOARD"]
    rig.bus.keypad("4")                                      # before the password: ignored
    rig.tick(0.1)
    assert g.password.buffer == "" and g.radio.buffer == ""
    rig.solve_password()
    for k in ("3", "5", "7", "DEL"):
        rig.bus.keypad(k)
    rig.tick(0.1)
    assert lb.seg == ("35---", False)
    rig.bus.keypad("CLR")                                    # DEL held
    rig.tick(0.1)
    assert lb.seg == ("-----", False)
    rig.bus.keypad("1")
    rig.bus.keypad("ENT")                                    # checks a short code early
    rig.tick(0.1)
    assert g.radio.attempts == 1 and lb.seg == ("Err", True)
    rig.tick(1.6)
    for k in g.radio.answer:
        rig.bus.keypad(k)
    rig.tick(0.7)
    assert g.modules["RADIO"].state == ModState.SOLVED


def test_keypad_link_shown_in_preflight(rig):
    g = rig.game
    rig.tick(0.1)
    assert g.numpad_online
    rig.bus.toggle_online("NUMPAD")
    rig.tick(0.1)
    assert not g.numpad_online


def test_bomb_countdown_beep_speeds_up(rig):
    g = rig.to_running()
    beeps = lambda: sum(1 for s in rig.ann.sfx_played if s.startswith("timer_beep"))  # noqa: E731
    rig.tick(10.0, step=0.05)
    assert beeps() == 0                                   # loud beep waits for the last 10 minutes
    ticks = [x for x in rig.ann.sfx_played if x.startswith("timer_tick")]
    assert 9 <= len(ticks) <= 11                          # background tick meanwhile, alternating
    assert all(a != b for a, b in zip(ticks, ticks[1:])) and set(ticks) == {"timer_tick_1", "timer_tick_2"}
    g.t = g.duration - 500
    rig.tick(0.05, step=0.05)
    n0 = beeps()
    rig.tick(10.0, step=0.05)
    assert 9 <= beeps() - n0 <= 11                       # once a second
    g.t = g.duration - 30                                 # last minute: twice a second
    rig.tick(0.05, step=0.05)
    n1 = beeps()
    rig.tick(5.0, step=0.05)
    assert 9 <= beeps() - n1 <= 11
    g.t = g.duration - 8                                  # last 10 s: four a second, higher
    rig.tick(0.05, step=0.05)
    n2 = beeps()
    rig.tick(2.0, step=0.05)
    assert 7 <= beeps() - n2 <= 9 and rig.ann.sfx_played[-1] == "timer_beep_fast"


def test_countdown_beep_can_start_late_or_be_off():
    r = Rig(timer={"beep_from": 300})
    g = r.to_running()
    g.t = g.duration - 400
    r.ann.sfx_played.clear()
    r.tick(5.0)
    assert not any(s.startswith("timer_beep") for s in r.ann.sfx_played)
    r = Rig(timer={"beep": False})
    g = r.to_running()
    g.t = g.duration - 5
    r.tick(3.0)
    assert not any(s.startswith("timer_beep") for s in r.ann.sfx_played)


def test_suspense_music_in_the_last_ten_minutes(rig):
    g = rig.to_running()
    rig.tick(1.0)
    assert getattr(rig.ann, "music_now", None) is None
    g.t = g.duration - 599
    rig.tick(0.1)
    assert rig.ann.music_now == "suspense"
    g.paused = True
    rig.tick(0.1)
    assert rig.ann.music_now is None                       # paused: music fades out
    g.paused = False
    rig.tick(0.1)
    assert rig.ann.music_now == "suspense"
    g._win()
    rig.tick(0.1)
    assert rig.ann.music_now is None                       # game over: fades out


def test_synth_sounds_resampled_to_the_mixer_rate():
    from teamdefuse.audio import RATE, to_pcm
    one_second = [0.5] * RATE
    assert len(to_pcm(one_second, (RATE, -16, 2))) == RATE * 2 * 2
    assert len(to_pcm(one_second, (44100, -16, 2))) == 44100 * 2 * 2   # same duration at 44.1 kHz
    assert len(to_pcm(one_second, (48000, -16, 1))) == 48000 * 2


def test_background_tick_stops_when_the_loud_beep_starts(rig):
    g = rig.to_running()
    g.t = g.duration - 605
    rig.tick(0.05, step=0.05)
    rig.ann.sfx_played.clear()
    rig.tick(10.0, step=0.05)
    ticks = sum(1 for x in rig.ann.sfx_played if x.startswith("timer_tick"))
    beeps = rig.ann.sfx_played.count("timer_beep")
    assert 4 <= ticks <= 6 and 4 <= beeps <= 6           # one or the other, never both
    r = Rig(timer={"tick": False})
    r.to_running()
    r.tick(5.0)
    assert not any(x.startswith("timer_tick") for x in r.ann.sfx_played)


def test_captcha_and_password_never_interfere(rig):
    g = rig.to_running()
    g.password_text("Falcon")
    g.password_submit()
    rig.tick(2)
    for i in range(4):                                  # CAPTCHA buttons before the password:
        rig.hw.button(i)                                # nothing at all
    rig.hw.turn_key()
    rig.tick(0.1)
    assert not g.history_open and g.password.buffer == "" and g.captcha.index == 0
    assert g.modules["CAPTCHA"].state == ModState.LOCKED
    g.history_key("toggle")                             # history: password keyboard only
    assert g.history_open
    rig.solve_password()
    assert not g.history_open                           # gone with the password
    g.history_key("toggle")
    assert not g.history_open
    rig.hw.button(0)                                    # CAPTCHA not started yet: nothing
    rig.tick(0.1)
    assert not g.history_open and g.captcha.index == 0
    rig.hw.turn_key()
    rig.hw.button(0)
    rig.tick(0.1)
    assert g.captcha.index == 1
    g.password_text("abc")                              # the keyboard never reaches the CAPTCHA
    g.history_key("toggle")
    assert g.captcha.index == 1 and not g.history_open


def test_social_qr_asset_present():
    import pygame
    from teamdefuse.config import ASSET_DIR
    img = pygame.image.load(str(ASSET_DIR / "images" / "qr_social.png"))
    assert img.get_width() == img.get_height() >= 21           # a real QR symbol, 1 px per module


def test_check_char():
    from teamdefuse.puzzles import check_char
    assert check_char("ANFIELD!9", "ANFi3ld!9", 0)
    assert not check_char("ANFIELD!9", "ANFi3ld!9", 3)      # capitals count
    assert not check_char("AN", "ANFi3ld!9", 4)             # past the end of the guess


def test_secret_word_checks_one_character_of_next_entry(rig):
    g = rig.to_running()
    pw = g.password
    assert pw.secrets == ("boomer", "toned", "redwire", "swindon69", "ice_cream", "sugababes", "katy_perry", "johnson", "r2d2")
    before = pw.attempts
    g.password_text("redwire"); g.password_submit()          # third word: character 3
    assert pw.clue_armed == 2 and pw.clue is None
    assert pw.attempts == before and "redwire" not in pw.tried
    assert all(e != "redwire" for _t, e, _c in g.password_log)
    rig.tick(2)
    g.password_text("ANFIELD!9"); g.password_submit()        # F is right: only that one
    assert pw.clue == ((2, True),) and pw.clue_showing(g.now)
    assert pw.clue_armed is None
    assert g.password_log[-1][1:] == ("ANFIELD!9", ((2, True),))
    rig.tick(2)                                              # outlasts the denied lockout
    assert pw.clue_showing(g.now)
    g.password_text("x")                                     # typing clears it
    assert pw.clue is None
    pw.buffer = ""
    g.password_text("Wrong"); g.password_submit()            # only the next entry is checked
    assert pw.clue is None and g.password_log[-1][2] is None
    rig.tick(2)
    g.password_text("ANFi3ld!9"); g.password_submit()
    assert pw.solved


def test_wrong_check_checks_more_characters(rig):
    g = rig.to_running()
    pw = g.password
    g.password_text("boomer"); g.password_submit(); rig.tick(2)      # character 1
    g.password_text("zzzzzzzzz"); g.password_submit()                 # all wrong: 3 checked
    t0 = g.now
    clue = pw.clue
    assert len(clue) == 3 and clue[0] == (0, False) and not any(ok for _p, ok in clue)
    assert len({p for p, _ok in clue}) == 3 and all(p < 9 for p, _ok in clue)
    assert pw.clue_shown(t0) == clue[:1]                              # one at a time
    assert pw.clue_shown(t0 + pw.clue_step) == clue[:2]
    assert pw.clue_shown(t0 + 2 * pw.clue_step) == clue
    assert pw.clue_revealing(t0 + 2.5 * pw.clue_step) and not pw.clue_revealing(t0 + 3 * pw.clue_step)
    st = pw.clue_step
    assert not pw.clue_blink_dark(t0 + 0.2 * st) and pw.clue_blink_dark(t0 + 0.5 * st)   # one slow blink a step
    assert not pw.clue_blink_dark(t0 + 0.8 * st) and pw.clue_blink_dark(t0 + 2.5 * st)
    assert not pw.clue_blink_dark(t0 + 3.5 * st)                                          # then held
    assert pw.clue_until == pytest.approx(t0 + 2 * pw.clue_step + pw.clue_seconds)
    assert g.password_log[-1][2] == clue
    assert g.password_history()[-1][2] == list(clue)
    rig.tick(2)
    pw.rng.seed(1)
    g.password_text("toned"); g.password_submit(); rig.tick(2)       # character 2
    g.password_text("Ax"); g.password_submit()                       # x wrong; then A (pos 0) right
    assert pw.clue == ((1, False), (0, True))


def test_logged_checks_restore_from_old_and_new_snapshots():
    assert Game._saved_checks([2, True]) == ((2, True),)
    assert Game._saved_checks([[0, False], [4, True]]) == ((0, False), (4, True))
    assert Game._saved_checks(None) is None


def test_secret_words_fit_the_password_field(rig):
    g = rig.to_running()
    assert len(g.password.secrets) == len(g.password.answer)       # one word per character
    assert all(len(w) <= g.password.max_length for w in g.password.secrets)


def test_later_clues_never_repeat_a_revealed_character(rig):
    g = rig.to_running()
    pw = g.password
    pw.rng.seed(3)
    g.password_text("boomer"); g.password_submit(); rig.tick(2)      # character 1
    g.password_text("zzzzzzzzz"); g.password_submit(); rig.tick(2)   # all wrong: 3 checked
    first = pw.clue
    shown_wrong = {p for p, _ok in first}
    for seed in range(20):                                           # same wrong entry again, any luck
        pw.rng.seed(seed)
        pw.clue_armed = 0
        pw.tried.clear()
        g.password_text("zzzzzzzzz"); g.password_submit(); rig.tick(2)
        extra = {p for p, _ok in pw.clue[1:]}
        assert not extra & shown_wrong                                # no wasted re-checks
        shown_wrong |= extra


def test_revealed_correct_character_is_not_checked_again(rig):
    g = rig.to_running()
    pw = g.password                                                  # answer ANFi3ld!9
    pw.learn("ANFi3ld!x", ((1, True), (2, True), (3, True), (4, True), (5, True), (6, True), (7, True)))
    pw.clue_armed = 8
    g.password_text("ANFi3ld!x"); g.password_submit()                # 9th wrong; only A (pos 0) is new
    assert pw.clue == ((8, False), (0, True))
    rig.tick(2)
    pw.clue_armed = 8
    g.password_text("bNFi3ld!x"); g.password_submit()                # pos 0 changed: new info, may be checked
    assert pw.clue == ((8, False), (0, False))


def test_clue_memory_restores_from_snapshot(rig):
    g = rig.to_running()
    pw = g.password
    g.password_text("boomer"); g.password_submit(); rig.tick(2)
    g.password_text("zzzzzzzzz"); g.password_submit(); rig.tick(2)
    known = {p: dict(v) for p, v in pw.known.items()}
    snap = g.snapshot()
    r2 = Rig()
    r2.tick(1.5)
    assert r2.game.restore(snap)
    assert r2.game.password.known == known and known


def test_secret_words_work_once(rig):
    g = rig.to_running()
    pw = g.password
    g.password_text("boomer"); g.password_submit(); rig.tick(2)
    g.password_text("Wrong1"); g.password_submit(); rig.tick(2)
    assert g.password_log[-1][2] is not None
    g.password_text("boomer"); g.password_submit()                    # used up
    assert pw.clue_armed is None and pw.repeat_text == "ALREADY USED"
    assert pw.repeat_until > g.now and pw.attempts == 1
    rig.tick(2)
    g.password_text("Wrong2"); g.password_submit()
    assert g.password_log[-1][2] is None


def test_secret_word_while_primed_is_not_used_up(rig):
    g = rig.to_running()
    pw = g.password
    g.password_text("boomer"); g.password_submit(); rig.tick(2)
    g.password_text("toned"); g.password_submit(); rig.tick(2)       # already primed
    assert pw.clue_armed == 0 and "toned" not in pw.secrets_used
    g.password_text("Wrong1"); g.password_submit(); rig.tick(2)
    assert g.password_log[-1][2][0][0] == 0                           # boomer's character
    g.password_text("toned"); g.password_submit()                     # still available
    assert pw.clue_armed == 1


def test_repeat_entry_while_primed_is_refused_and_keeps_the_check(rig):
    g = rig.to_running()
    pw = g.password
    g.password_text("Wrong1"); g.password_submit(); rig.tick(2)
    g.password_text("boomer"); g.password_submit(); rig.tick(2)
    g.password_text("Wrong1"); g.password_submit()                    # tried before
    assert pw.clue is None and pw.clue_armed == 0 and pw.repeat_text == "ALREADY ATTEMPTED"
    assert len(g.password_log) == 1
    rig.tick(2)
    g.password_text("Wrong2"); g.password_submit()                    # the check goes here
    assert pw.clue is not None and g.password_log[-1][1:] == ("Wrong2", pw.clue)
    assert g.password_history()[-1][2] == list(pw.clue)


def test_used_secrets_survive_a_restore(rig):
    g = rig.to_running()
    g.password_text("boomer"); g.password_submit(); rig.tick(2)
    snap = g.snapshot()
    assert snap["secrets_used"] == ["boomer"] and snap["clue_armed"] == 0


def test_captcha_picture_questions_answer_with_button_colours():
    from teamdefuse.puzzles import CaptchaPuzzle
    cp = CaptchaPuzzle.from_config(load_config())
    pics = [q for q in cp.questions if q.pictures]
    assert {bool(q.images) for q in pics} == {True, False}          # both kinds in the demo
    for q in pics:
        assert q.options == cp.buttons[:4] and q.answer in q.options
    from teamdefuse.config import ASSET_DIR
    for q in pics:
        for name in q.images or [q.image]:
            assert (ASSET_DIR / "images" / "captcha" / name).is_file(), name




# ------------------------------------------------------------------- CAPTCHA bank
def _captcha_on(rig, **cfg):
    g = rig.to_running()
    rig.solve_password()
    rig.hw.turn_key()                              # first turn: the CAPTCHA starts
    rig.tick(0.1)
    return g


def _answer(rig, right=True):
    q = rig.game.captcha.current
    i = q.options.index(q.answer) if right else next(i for i, o in enumerate(q.options) if o != q.answer)
    rig.hw.button(i)
    rig.tick(0.1)


def _more_questions(g, n):
    from teamdefuse.puzzles import CaptchaQuestion
    g.captcha.questions = [CaptchaQuestion(f"Q{k}", ["A", "B", "C", "D"], "B") for k in range(n)]


def test_captcha_buttons_answer_and_build_a_chain(rig):
    g = _captcha_on(rig)
    _answer(rig)
    _answer(rig)
    assert g.captcha.index == 2 and g.captcha.chain == 2
    _answer(rig, right=False)                      # wrong: the unbanked chain is lost
    assert g.captcha.index == 3 and g.captcha.chain == 0 and g.captcha.results == [True, True, False]
    assert "2 LOST" in g.flash.text
    rig.hw.turn_key()                              # nothing to bank
    rig.tick(0.1)
    assert g.flash.text == "NOTHING TO BANK" and not g.captcha.scan


def test_captcha_bank_1_aims_a_2x2_scan_on_the_lightboard(rig):
    g = _captcha_on(rig)
    lb = rig.bus.mods["LIGHTBOARD"]
    _answer(rig)
    rig.hw.turn_key()                              # bank 1
    rig.tick(0.1)
    assert g.captcha.scan == "pick" and g.captcha.scan_size == 2 and g.captcha.chain == 0
    assert lb.sent[-1] == "CMD:CURSOR:3:2:2" and lb.lamps.cursor == (3, 2, 2)
    for b in (0, 0, 0, 0, 2, 3, 3):                # RED left x4 (stops at the edge), BLUE up, YELLOW down x2
        rig.hw.button(b)
    rig.tick(0.1)
    assert g.captcha.cursor == [0, 3] and lb.sent[-1] == "CMD:CURSOR:0:3:2"
    assert g.captcha.index == 1                    # buttons moved the cursor, didn't answer
    rig.hw.turn_key()                              # fire
    rig.tick(0.1)
    assert "CMD:PROBE:0:3:2" in lb.sent and g.captcha.scan == "running" and lb.lamps.cursor is None
    rig.hw.button(1)                               # nothing while it runs
    rig.hw.turn_key()
    rig.tick(0.1)
    assert g.captcha.index == 1
    rig.tick(9, step=0.25)
    n = 4 - len(lb.lamps.square(0, 3, 2) & lb.lamps.wrong)
    assert g.captcha.scans == [(0, 3, 2, n)] and g.captcha.scan == ""
    assert any(f"scan A4: {n} of 4" in e.text for e in g.events)


def test_captcha_bank_3_and_4_buy_a_3x3_scan(rig):
    g = _captcha_on(rig)
    _more_questions(g, 10)
    for _ in range(4):
        _answer(rig)
    rig.hw.turn_key()
    rig.tick(0.1)
    assert g.captcha.scan_size == 3 and g.captcha.banks == [4]
    for _ in range(6):
        rig.hw.button(1)                           # GREEN right: a 3x3 stops at column 5
        rig.hw.button(3)
    rig.tick(0.1)
    assert g.captcha.cursor == [5, 4]
    rig.hw.turn_key()
    rig.tick(0.1)
    assert "CMD:PROBE:5:4:3" in rig.bus.mods["LIGHTBOARD"].sent
    rig.tick(12, step=0.25)
    assert g.captcha.scan == "" and g.captcha.scans[0][:3] == (5, 4, 3)


def test_captcha_bank_5_runs_the_fault_scan_and_caps_the_chain(rig):
    g = _captcha_on(rig)
    _more_questions(g, 10)
    for _ in range(5):
        _answer(rig)
    assert g.captcha.full
    _answer(rig)                                   # chain full: must bank first
    assert g.captcha.index == 5 and "BANK" in g.flash.text
    lb = rig.bus.mods["LIGHTBOARD"]
    rig.hw.turn_key()                              # bank 5: runs straight away, no aiming
    rig.tick(0.1)
    assert lb.sent[-1] == "CMD:FAULTS" and g.captcha.scan == "running"
    assert lb.lamps.faults <= lb.lamps.wrong and len(lb.lamps.faults) == 4
    rig.tick(12, step=0.25)
    assert g.captcha.scan == "" and g.captcha.scans == [(3, 2, 0, 4)]


def test_captcha_solved_when_pool_used_and_banked(rig):
    g = _captcha_on(rig)
    g.captcha.questions = g.captcha.questions[:4]
    for k in range(len(g.captcha.questions)):
        _answer(rig, right=k != 1)                 # right, wrong, right, right
    assert g.captcha.pool_done and g.captcha.chain == 2
    assert g.modules["CAPTCHA"].state == ModState.ACTIVE   # chain still to bank
    rig.hw.turn_key()
    rig.tick(0.1)
    rig.hw.turn_key()                              # fire the 2x2
    rig.tick(9, step=0.25)
    assert g.modules["CAPTCHA"].state == ModState.SOLVED


def test_captcha_below_the_pass_mark_restarts_without_banking(rig):
    g = _captcha_on(rig)
    cp = g.captcha
    cp.questions = cp.questions[:4]                # 75% of 4: 3 needed
    assert cp.need == 3
    for k in range(4):
        _answer(rig, right=k < 2)                  # right, right, wrong, wrong: 2/4
    assert g.modules["CAPTCHA"].state == ModState.ACTIVE
    assert cp.round == 2 and cp.index == 0 and cp.results == [] and "RESTARTING" in g.flash.text
    _answer(rig)
    assert cp.chain == 0                           # no chain in later rounds
    rig.hw.turn_key()
    rig.tick(0.1)
    assert g.flash.text == "BANK CLOSED" and not cp.scan
    for _ in range(3):
        _answer(rig)
    assert g.modules["CAPTCHA"].state == ModState.SOLVED


def test_captcha_pass_mark_counts_the_whole_round(rig):
    g = _captcha_on(rig)
    from teamdefuse.puzzles import CaptchaPuzzle
    cp = CaptchaPuzzle.from_config(load_config())
    assert len(cp.questions) == 20 and cp.need == 15


def test_captcha_bank_when_lightboard_solved_gives_nothing(rig):
    g = _captcha_on(rig)
    rig.bus.inject("LIGHTBOARD", "SOLVED")
    rig.tick(0.1)
    _answer(rig)
    rig.hw.turn_key()
    rig.tick(0.1)
    assert g.captcha.scan == "" and g.captcha.chain == 0 and "STABLE" in g.flash.text


def test_captcha_clue_cut_by_simon_is_offered_again(rig):
    g = _captcha_on(rig)
    _answer(rig)
    rig.hw.turn_key()
    rig.tick(0.1)
    rig.hw.turn_key()
    rig.tick(0.5)
    assert g.captcha.scan == "running"
    g._pause_puzzles(True)                         # Simon starts: the board drops the scan
    rig.tick(0.1)
    assert g.captcha.scan == "pick" and g.captcha.scans == []
    g._pause_puzzles(False)
    assert rig.bus.mods["LIGHTBOARD"].sent[-1].startswith("CMD:CURSOR:3:2:2") or \
        "CMD:CURSOR:3:2:2" in rig.bus.mods["LIGHTBOARD"].sent[-3:]


def test_captcha_scan_times_out_without_the_board(rig):
    g = _captcha_on(rig)
    _answer(rig)
    rig.hw.turn_key()
    rig.tick(0.1)
    rig.bus.mods["LIGHTBOARD"].handle = lambda m: []   # board swallows the PROBE
    rig.hw.turn_key()
    rig.tick(0.1)
    assert g.captcha.scan == "running"
    rig.tick(13, step=0.5)
    assert g.captcha.scan == "" and g.captcha.scans == [(3, 2, 2, -1)]


def test_captcha_chain_and_bought_clue_survive_restore(rig):
    import json
    g = _captcha_on(rig)
    _answer(rig)
    _answer(rig)
    _answer(rig)
    rig.hw.turn_key()                              # bank 3: a 3x3 being aimed
    rig.tick(0.1)
    snap = json.loads(json.dumps(g.snapshot()))
    r2 = Rig()
    r2.tick(1.5)
    assert r2.game.restore(snap)
    cp = r2.game.captcha
    assert cp.scan == "pick" and cp.scan_size == 3 and cp.index == 3 and cp.chain == 0


def test_captcha_demo_pool_can_reach_every_bank_tier():
    from teamdefuse.puzzles import BANK_MAX, CaptchaPuzzle
    cp = CaptchaPuzzle.from_config(load_config())
    assert len(cp.questions) >= 4 * BANK_MAX
    assert all(q.answer in q.options for q in cp.questions)


def test_lightboard_lamps_report_reaches_the_game(rig):
    g = rig.to_running()
    rig.bus.inject("LIGHTBOARD", "LAMPS:80000000000001")
    rig.tick(0.1)
    assert g.modules["LIGHTBOARD"].lamps == (1 << 55) | 1
