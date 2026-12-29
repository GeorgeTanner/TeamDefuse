"""Simulated module boards and Uno Q I/O, so the whole game runs on a laptop.

Run with `python -m teamdefuse --sim`. Hold LEFT CTRL and press a key (see SIM_KEYS) to fake
what players would do on the hardware. The simulated boards speak the real protocol, so the
game code path is identical to the hardware build.
"""
from __future__ import annotations

import logging
import random

from . import protocol
from .bus import BusEvent, ModuleBus
from .hardware import Hardware, HwEvent
from .protocol import Message

log = logging.getLogger("sim")


# Seven-segment glyphs, same as the firmware (td_core/SevenSeg.h): bit0 = a ... bit6 = g.
_A, _B, _C, _D, _E, _F, _G = (1 << i for i in range(7))
SEG_GLYPHS = {
    "0": _A | _B | _C | _D | _E | _F, "1": _B | _C, "2": _A | _B | _D | _E | _G,
    "3": _A | _B | _C | _D | _G, "4": _B | _C | _F | _G, "5": _A | _C | _D | _F | _G,
    "6": _A | _C | _D | _E | _F | _G, "7": _A | _B | _C, "8": 127, "9": _A | _B | _C | _D | _F | _G,
    "-": _G, "_": _D, "E": _A | _D | _E | _F | _G, "r": _E | _G, "O": _A | _B | _C | _D | _E | _F,
    "o": _C | _D | _E | _G, "P": _A | _B | _E | _F | _G, "n": _C | _E | _G,
}


def seg_patterns(text: str, digits: int = 6) -> list[int]:
    """Right-aligned segment patterns, like the Lightboard firmware with a 6-digit TM1637."""
    pats = [SEG_GLYPHS.get(c, 0) for c in text[:digits]]
    return [0] * (digits - len(pats)) + pats


def probe_seconds(n: int) -> float:
    """How long the Lightboard's scan of a 2x2 square runs (LightboardLogic::probeDuration)."""
    return 1.2 + 0.5 + (n * 0.7 if n > 0 else 5.0)


def probe_lamps(n: int, t: float) -> list[bool]:
    """The scanned square's lamps (TL, TR, BL, BR) t seconds into a scan, like the firmware:
    a clockwise chase for two turns, a gap, then n flashes of all four (or dark)."""
    if t < 1.2:
        on = [(0, 0), (0, 1), (1, 1), (1, 0)][int(t / 0.15) % 4]     # TL TR BR BL as (row, col)
        return [(r, c) == on for r in (0, 1) for c in (0, 1)]
    f = t - 1.7
    lit = n > 0 and f >= 0 and int(f / 0.7) < n and f % 0.7 < 0.35
    return [lit] * 4


class SimModule:
    def __init__(self, name: str, connect_at: float) -> None:
        self.name = name
        self.connect_at = connect_at
        self.online = False
        self.forced_offline = False
        self.enabled = False
        self.state = "IDLE"
        self.sent: list[str] = []          # every command received, for tests
        self.seg = ("", False)             # seven-segment display (LIGHTBOARD): text, blinking
        self.later: list[tuple[float, str]] = []   # replies due later: (bus time, line)
        self.now = 0.0
        self.probe: tuple[int, int, int, float] | None = None   # LIGHTBOARD scan: x, y, n, started

    def handle(self, m: Message) -> list[str]:
        self.sent.append(str(m))
        k = m.kind
        if k == "WHO":
            return [f"ID:{self.name}:SIM"]
        if k in ("ARM", "RESET"):
            self.enabled, self.state = False, "ARMED"
        elif k == "ENABLE":
            self.enabled, self.state = True, "ACTIVE"
        elif k == "DISABLE":
            self.enabled = False
            if self.state != "SOLVED":
                self.state = "ARMED"
            if self.probe:                     # like the board: DISABLE ends a scan
                self.probe, self.later = None, []
                return [f"STATE:{self.state}", "EVT:PROBE_DONE"]
        elif k == "CMD" and m.arg(0) in ("SEG", "SEGBLINK"):
            self.seg = (m.arg(1), m.arg(0) == "SEGBLINK")
            return []
        elif k == "CMD" and m.arg(0) == "PROBE":
            # No lamp grid in the simulator: a made-up count, and the real board's timing
            try:
                x, y = int(m.arg(1)), int(m.arg(2))
            except ValueError:
                return []
            if not self.enabled or self.state == "SOLVED":
                return ["EVT:PROBE_DONE"]
            n = (x * 3 + y * 5) % 5
            self.probe = (x, y, n, self.now)
            self.later.append((self.now + probe_seconds(n), "EVT:PROBE_DONE"))
            return [f"EVT:PROBE:{n}"]
        elif k == "CMD" and m.arg(0) == "SOLVE":
            self.state = "SOLVED"
        else:
            return []
        return [f"STATE:{self.state}"]


class SimBus(ModuleBus):
    def __init__(self, cfg, instant: bool = False) -> None:
        super().__init__()
        names = [n for n, m in cfg.get_path("modules", {}).items() if m.get("enabled", True)]
        rnd = random.Random(7)
        numpad = str(cfg.get_path("radio.numpad_module", "NUMPAD") or "")
        if numpad:
            names.append(numpad.upper())       # the radio keypad (Pico)
        self.numpad = numpad.upper()
        self.mods = {n: SimModule(n, 0.0 if instant else 1.5 + rnd.random() * 4) for n in names}
        self._t0: float | None = None

    def poll(self, now: float) -> None:
        if self._t0 is None:
            self._t0 = now
        for sm in self.mods.values():
            sm.now = now
            due = [ln for t, ln in sm.later if t <= now]
            if due:
                sm.later = [(t, ln) for t, ln in sm.later if t > now]
                if any(ln == "EVT:PROBE_DONE" for ln in due):
                    sm.probe = None
                if sm.online:
                    for ln in due:
                        self._rx(sm.name, ln)
            if not sm.online and not sm.forced_offline and now - self._t0 >= sm.connect_at:
                sm.online = True
                self.events.put(BusEvent("connected", sm.name))

    def send(self, module: str, message: Message) -> bool:
        sm = self.mods.get(module)
        if not sm or not sm.online:
            return False
        for line in sm.handle(message):
            self._rx(module, line)
        return True

    def _rx(self, module: str, line: str) -> None:
        m = protocol.parse(line)
        if m and m.kind not in ("ID", "HB"):
            self.events.put(BusEvent("message", module, m))

    def online(self, module: str) -> bool:
        return module in self.mods and self.mods[module].online

    def info(self, module: str) -> str:
        sm = self.mods.get(module)
        return "SIM " + (sm.state if sm and sm.online else "NO CARRIER")

    # ---- what a player would do --------------------------------------------------
    def inject(self, module: str, line: str) -> None:
        sm = self.mods.get(module)
        if sm and sm.online:
            if line == "SOLVED":
                sm.state = "SOLVED"
            self._rx(module, line)

    def keypad(self, key: str) -> None:
        """A press on the radio keypad: 0-9, DEL, ENT, or CLR (DEL held)."""
        self.inject(self.numpad, f"EVT:KEY:{key}")

    def toggle_online(self, module: str) -> None:
        sm = self.mods.get(module)
        if not sm:
            return
        if sm.online:
            sm.online, sm.forced_offline = False, True
            self.events.put(BusEvent("lost", module))
        else:
            sm.online, sm.forced_offline = True, False
            self.events.put(BusEvent("connected", module))


class SimHardware(Hardware):
    def __init__(self, slot_count: int) -> None:
        super().__init__(slot_count)
        self.occupied = [False] * slot_count
        self.locks = [False] * slot_count
        self.compartment_locked = True
        self.ejected: list[str] = []

    def set_slot_lock(self, index: int, locked: bool) -> None:
        self.locks[index] = locked

    def set_compartment_locked(self, locked: bool) -> None:
        self.compartment_locked = locked

    def eject(self, module: str) -> None:
        self.ejected.append(module)

    def slots_occupied(self) -> list[bool]:
        return list(self.occupied)

    # ---- player actions ------------------------------------------------------------
    def insert_next(self) -> None:
        for i, occ in enumerate(self.occupied):
            if not occ:
                self.occupied[i] = True
                self.events.put(HwEvent("slot", i, 1))
                return

    def remove_all(self) -> None:
        for i, occ in enumerate(self.occupied):
            if occ and not self.locks[i]:
                self.occupied[i] = False
                self.events.put(HwEvent("slot", i, 0))

    def turn_key(self) -> None:
        """One turn of the spring-return CAPTCHA key: turned, then it springs back."""
        self.events.put(HwEvent("captcha_key", 1))
        self.events.put(HwEvent("captcha_key", 0))

    def button(self, i: int) -> None:
        self.events.put(HwEvent("captcha_button", i))


# LEFT CTRL + key  ->  (description, action(bus, hw, game))
SIM_KEYS: dict[str, tuple[str, object]] = {
    "l": ("Lightboard solved", lambda b, h, g: b.inject("LIGHTBOARD", "SOLVED")),
    "p": ("Radio signal locked (progress +1)",
          lambda b, h, g: b.inject("RADIO", f"PROG:{g.modules['RADIO'].progress[0] + 1}:3")),
    "s": ("Simon solved", lambda b, h, g: b.inject("SIMON", "SOLVED")),
    "a": ("Simon progress +1", lambda b, h, g: b.inject("SIMON", f"PROG:{g.simon_progress[0] + 1}:12")),
    "x": ("Simon strike", lambda b, h, g: b.inject("SIMON", "STRIKE:WRONG")),
    "k": ("CAPTCHA key turn (start / confirm)", lambda b, h, g: h.turn_key()),
    "1": ("CAPTCHA button 1 (red): select", lambda b, h, g: h.button(0)),
    "2": ("CAPTCHA button 2 (green)", lambda b, h, g: h.button(1)),
    "3": ("CAPTCHA button 3 (blue)", lambda b, h, g: h.button(2)),
    "4": ("CAPTCHA button 4 (yellow)", lambda b, h, g: h.button(3)),
    "c": ("Insert cartridge", lambda b, h, g: h.insert_next()),
    "v": ("Remove unlocked cartridges", lambda b, h, g: h.remove_all()),
    "w": ("Correct wires: finale solved", lambda b, h, g: b.inject("WIRES", "SOLVED")),
    "e": ("Wrong wire cut", lambda b, h, g: b.inject("WIRES", "STRIKE:WRONG_WIRE")),
    "d": ("DO NOT PUSH button (or F13)", lambda b, h, g: g.do_not_push()),
    "5": ("Unplug/replug LIGHTBOARD", lambda b, h, g: b.toggle_online("LIGHTBOARD")),
    "6": ("Unplug/replug RADIO", lambda b, h, g: b.toggle_online("RADIO")),
    "7": ("Unplug/replug SIMON", lambda b, h, g: b.toggle_online("SIMON")),
    "8": ("Unplug/replug WIRES", lambda b, h, g: b.toggle_online("WIRES")),
    "9": ("Unplug/replug radio KEYPAD", lambda b, h, g: b.toggle_online(b.numpad)),
}

# Without Ctrl, the keyboard's own numpad stands in for the Pico radio keypad in the
# simulator (it never types into the password): digits, . = DEL, Enter = ENTER,
# * = DEL held (clear).
SIM_KEYPAD_HELP = "NUMPAD = KEYPAD (. DEL, * CLEAR)"
