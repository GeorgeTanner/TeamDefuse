"""End-to-end: the real module firmware (compiled natively against an Arduino mock) talking
to the real Uno Q code (SerialBus + Game) over pseudo-terminals.

Each firmware process exposes its "USB serial" as a pty; MCP23017 input pins are driven
through a small text file. This checks the protocol on both sides together: ID handshake,
DIFF/ARM/ENABLE, PROG/STRIKE/SOLVED/EVT, STATE:FAULT and CMD handling.
"""
from __future__ import annotations

import random
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from teamdefuse.bus import SerialBus
from teamdefuse.config import load_config
from teamdefuse.game import Game, ModState, Phase, SimonState
from teamdefuse.protocol import cmd
from teamdefuse.sim import SimHardware

NATIVE = Path(__file__).resolve().parent.parent / "firmware" / "test" / "native"

pytestmark = pytest.mark.skipif(not (shutil.which("make") and shutil.which("g++")),
                                reason="needs make + g++ to build the firmware natively")


class Announcer:
    def __init__(self):
        self.said, self.sfx_played = [], []

    def say(self, trigger, priority="normal", tier=0):
        self.said.append(trigger)
        return True

    def sfx(self, name):
        self.sfx_played.append(name)

    def stop_voice(self):
        pass


class Board:
    """One firmware process + its pin file. pins[addr] = raw 16-bit GPIO value (1 = HIGH)."""

    def __init__(self, name: str, tmp: Path, pins: dict[int, int]):
        self.pins = dict(pins)
        self.pin_file = tmp / f"{name}.pins"
        self.write_pins()
        self.proc = subprocess.Popen([str(NATIVE / f"{name}_native"), str(tmp / f"ttyTD_{name}"), str(self.pin_file)],
                                     stdout=subprocess.PIPE, text=True)
        self.proc.stdout.readline()     # pty ready

    def write_pins(self):
        tmp = self.pin_file.with_suffix(".tmp")
        tmp.write_text("".join(f"{a:x} {v:04x}\n" for a, v in self.pins.items()))
        tmp.replace(self.pin_file)

    def set_bit(self, bit: int, high: bool):
        addr, b = 0x20 + bit // 16, bit % 16
        self.pins[addr] = (self.pins[addr] | (1 << b)) if high else (self.pins[addr] & ~(1 << b))
        self.write_pins()

    def stop(self):
        self.proc.terminate()
        self.proc.wait(timeout=5)


@pytest.fixture(scope="module")
def rig(tmp_path_factory):
    subprocess.run(["make", "-s", "-C", str(NATIVE)], check=True)
    tmp = tmp_path_factory.mktemp("fw")
    boards = {
        "simon": Board("simon", tmp, {a: 0xFFFF for a in (0x20, 0x21, 0x22, 0x23)}),  # buttons released (one MCP per board)
        "lightboard": Board("lightboard", tmp, {0x20: 0xFFFF, 0x21: 0xFFFF, 0x22: 0xFFFF}),
        "wires": Board("wires", tmp, {0x20: 0x0000, 0x21: 0x0000, 0x22: 0x0000}),    # all intact
        "numpad": Board("numpad", tmp, {}),                                           # radio keypad (Pico)
    }
    cfg = load_config(overrides={
        "serial": {"port_globs": [str(tmp / "ttyTD_*")], "scan_interval": 0.2, "heartbeat_timeout": 3.0},
        "boot": {"min_duration": 0.2, "module_timeout": 8},
        "intro": {"duration": 0.1},
        "modules": {"RADIO": {"enabled": False}},
        "ai": {"red_herrings": False},
        "hints": {"enabled": False},
    })
    bus = SerialBus(cfg)
    hw = SimHardware(3)
    game = Game(cfg, bus, hw, Announcer(), rng=random.Random(1))

    def run(seconds: float = 0.0, until=None, timeout: float = 5.0):
        end = time.monotonic() + (timeout if until else seconds)
        while time.monotonic() < end:
            now = time.monotonic()
            bus.poll(now)
            game.update(now)
            if until and until():
                return True
            time.sleep(0.01)
        return until is None

    yield game, boards, run
    bus.stop()
    for b in boards.values():
        b.stop()


def test_boot_handshake_finds_every_board(rig):
    game, boards, run = rig
    assert run(until=lambda: game.phase == Phase.STANDBY, timeout=10)
    for name in ("SIMON", "LIGHTBOARD", "WIRES"):
        assert game.modules[name].online, name
    assert game.numpad_online                     # the radio keypad links up too
    assert run(until=lambda: all(game.modules[n].reported == "ARMED" for n in ("SIMON", "LIGHTBOARD", "WIRES")))


def test_unreset_wire_shows_fault_in_standby(rig):
    game, boards, run = rig
    boards["wires"].set_bit(3, True)                       # wire 3 still cut from last game
    assert run(until=lambda: game.modules["WIRES"].reported == "FAULT")
    boards["wires"].set_bit(3, False)                      # facilitator re-clamps it
    assert run(until=lambda: game.modules["WIRES"].reported == "ARMED")


def test_lightboard_puzzle_solved_by_flipping_switches(rig):
    game, boards, run = rig
    assert game.start_game()
    game.skip_intro()
    run(0.3)
    assert game.phase == Phase.RUNNING
    assert run(until=lambda: game.modules["LIGHTBOARD"].reported == "ACTIVE")
    # Puzzle for DIFF 2 (firmware/lightboard/config.h): toggles (0,0) (2,1) (4,3) (6,2) (1,5)
    tbit = lambda x, y: (y // 2) * 16 + (8 if y % 2 else 0) + x   # TOGGLE_INPUT: odd rows GPA, even rows GPB
    for x, y in ((0, 0), (2, 1), (4, 3), (6, 2)):
        boards["lightboard"].set_bit(tbit(x, y), False)    # toggle closes to GND
        run(0.4)
    assert game.modules["LIGHTBOARD"].state == ModState.ACTIVE
    assert 0 < game.modules["LIGHTBOARD"].progress[0] < 56
    boards["lightboard"].set_bit(tbit(1, 5), False)
    assert run(until=lambda: game.modules["LIGHTBOARD"].state == ModState.SOLVED)
    assert game.modules["LIGHTBOARD"].progress == (56, 56)


def test_simon_starts_on_do_not_push_and_reports(rig):
    game, boards, run = rig
    game.do_not_push()
    assert game.simon == SimonState.ACTIVE
    assert run(until=lambda: game.simon_progress == (0, 8))      # DIFF 2 full run = 8 rounds
    game._send("SIMON", cmd("SOLVE"))                             # firmware reports SOLVED itself
    assert run(until=lambda: game.simon == SimonState.DONE)


def test_wires_finale_strike_then_win(rig):
    game, boards, run = rig
    game.force_finale()
    assert game.phase == Phase.FINALE
    assert run(until=lambda: game.modules["WIRES"].reported == "ACTIVE")
    boards["wires"].set_bit(9, True)                       # not in the rule
    assert run(until=lambda: game.strikes == 1)
    assert "evt_cut" in game.ann.sfx_played
    for w in (5, 11, 18, 2):                               # DIFF 2 rule, in order
        boards["wires"].set_bit(w, True)
        run(0.3)
    assert run(until=lambda: game.phase == Phase.WIN)
    assert game.strikes == 1
