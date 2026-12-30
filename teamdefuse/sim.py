"""Simulated module boards and Uno Q I/O, so the whole game runs on a laptop.

Run with `python -m teamdefuse --sim`. Hold LEFT CTRL and press a key (see SIM_KEYS) to fake
what players would do on the hardware. The simulated boards speak the real protocol, so the
game code path is identical to the hardware build.
"""
from __future__ import annotations

import logging
import math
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


class SimLamps:
    """The Lightboard's lamps for the simulator, with the firmware's CAPTCHA clue animations
    (LightboardLogic.h: cursor, probe, faults). The puzzle itself isn't simulated: a fixed
    made-up set of lamps is wrong (lit; the target is all off)."""
    COLS, ROWS = 8, 7
    STEP, TURNS, GAP, ON, OFF, NONE = 0.15, 2, 0.5, 0.35, 0.35, 5.0
    CURSOR_BLINK, FAULT_LIT, FAULT_SHOW, FAULT_BLINKS = 0.3, 0.6, 4, 6
    RAIN_OVERLAP, RAIN, RAIN_SPEED, RAIN_TAIL, RAIN_DROPS, RAIN_DROPS_UNTIL = 0.6, 2.0, 10, 2, 14, 1.0
    RAIN_LAND_FROM, RAIN_LAND_STEP = 0.5, 0.22
    RIPPLE, RIPPLE_FADE, RIPPLE_SPEED, RIPPLE_GAP, RIPPLE_WIDTH = 2.4, 0.3, 50, 26, 9   # tenths of a lamp (speed: per s)
    RING = {2: [(0, 0), (1, 0), (1, 1), (0, 1)],
            3: [(0, 0), (1, 0), (2, 0), (2, 1), (2, 2), (1, 2), (0, 2), (0, 1)]}

    def __init__(self, seed: int = 5) -> None:
        rnd = random.Random(seed)
        self.wrong = set(rnd.sample([(c, r) for r in range(self.ROWS) for c in range(self.COLS)], 9))
        self.cursor: tuple[int, int, int] | None = None     # x, y, size
        self.cursor_at = 0.0
        self.cursor_sweep_at = 0.0
        self.probe: tuple[int, int, int, int, float] | None = None   # x, y, size (0 faults), n, start
        self.faults: set = set()
        self.rain: list = []
        self.rnd = rnd

    @staticmethod
    def square(x, y, size):
        return {(x + c, y + r) for r in range(size) for c in range(size)}

    @classmethod
    def duration(cls, n: int, size: int) -> float:
        flash = cls.ON + cls.OFF
        if size == 0:
            return cls.FAULT_LIT + cls.RIPPLE - cls.RAIN_OVERLAP + cls.RAIN + cls.GAP + cls.FAULT_BLINKS * flash
        return cls.STEP * len(cls.RING[size]) * cls.TURNS + cls.GAP + (n * flash if n > 0 else cls.NONE)

    def start_probe(self, x, y, size, now) -> int:
        n = size * size - len(self.square(x, y, size) & self.wrong)
        self.cursor = None
        self.probe = (x, y, size, n, now)
        return n

    def start_faults(self, now) -> int:
        self.faults = set(self.rnd.sample(sorted(self.wrong), min(self.FAULT_SHOW, len(self.wrong))))
        self.rain = [(self.rnd.randrange(self.COLS), self.rnd.uniform(0, self.RAIN_DROPS_UNTIL))
                     for _ in range(self.RAIN_DROPS)]
        self.cursor = None
        self.probe = (0, 0, 0, len(self.faults), now)
        return len(self.faults)

    def bits(self) -> int:
        """The puzzle's lamps as LAMPS: reports them (bit = row * 8 + col)."""
        return sum(1 << (r * self.COLS + c) for c, r in self.wrong)

    def done_at(self) -> float | None:
        if not self.probe:
            return None
        _x, _y, size, n, t0 = self.probe
        return t0 + self.duration(n, size)

    @classmethod
    def _flashes(cls, n, f) -> bool:
        return f >= 0 and int(f / (cls.ON + cls.OFF)) < n and f % (cls.ON + cls.OFF) < cls.ON

    def lit(self, now: float) -> set:
        on = set(self.wrong)
        if self.probe:
            x, y, size, n, t0 = self.probe
            t = now - t0
            if size == 0:
                if t < self.FAULT_LIT:
                    return {(c, r) for r in range(self.ROWS) for c in range(self.COLS)}
                t -= self.FAULT_LIT
                lit = self.ripple(t) if t < self.RIPPLE else set()
                start = self.RIPPLE - self.RAIN_OVERLAP
                if t < start:
                    return lit
                t -= start
                if t < self.RAIN:
                    return lit | self.rain_lamps(t)
                t -= self.RAIN
                if t < self.GAP:
                    return set(self.faults)          # landed: the wrong lamps hold, then blink
                return set(self.faults) if self._flashes(self.FAULT_BLINKS, t - self.GAP) else set()
            sq = self.square(x, y, size)
            on = set()                               # the rest of the board stays dark
            ring = self.RING[size]
            chase = self.STEP * len(ring) * self.TURNS
            if t < chase:
                dx, dy = ring[int(t / self.STEP) % len(ring)]
                on.add((x + dx, y + dy))
            elif self._flashes(n, t - chase - self.GAP):
                on |= sq
            return on
        if self.cursor:                          # aiming: ripple, then only the cursor blinks
            if now - self.cursor_sweep_at < self.RIPPLE:
                return self.ripple(now - self.cursor_sweep_at)
            x, y, size = self.cursor
            return self.square(x, y, size) if int((now - self.cursor_at) / self.CURSOR_BLINK) % 2 == 0 else set()
        return on

    def drop(self, col: int, start: float, t: float, land: int | None = None) -> set:
        """One rain drop (LightboardLogic::drop): head plus tail; a landing drop stops on
        row `land` and its tail drains into it."""
        if t < start:
            return set()
        head = int((t - start) * self.RAIN_SPEED)
        out = set()
        for r in range(head - self.RAIN_TAIL, head + 1):
            if r < 0:
                continue
            if land is not None and r >= land:
                out.add((col, land))
            elif r < self.ROWS:
                out.add((col, r))
        return out

    def rain_lamps(self, t: float) -> set:
        out = set()
        for col, start in self.rain:
            out |= self.drop(col, start, t)
        for k, (c, r) in enumerate(sorted(self.faults, key=lambda p: p[1] * self.COLS + p[0])):
            out |= self.drop(c, self.RAIN_LAND_FROM + self.RAIN_LAND_STEP * k, t, land=r)
        return out

    def ripple(self, t: float) -> set:
        """Rings of light spreading out from the middle of the board (LightboardLogic::rippleLamps)."""
        if t + self.RIPPLE_FADE >= self.RIPPLE:
            return set()
        front = int(t * 1000 * self.RIPPLE_SPEED / 1000)        # tenths of a lamp, like the firmware
        out = set()
        for r in range(self.ROWS):
            for c in range(self.COLS):
                x = front - int(math.hypot(c - 3.5, r - 3.0) * 10 + 0.5)
                if x > 0 and x % self.RIPPLE_GAP < self.RIPPLE_WIDTH:
                    out.add((c, r))
        return out

    def set_cursor(self, x: int, y: int, size: int, now: float) -> None:
        if size not in (2, 3):
            self.cursor = None
            return
        if self.cursor is None:
            self.cursor_sweep_at = now           # newly shown: ripple across the board first
        self.cursor, self.cursor_at = (x, y, size), now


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
        self.lamps = SimLamps() if name == "LIGHTBOARD" else None
        self.lamps_at = 0.0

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
            if self.lamps and self.lamps.probe:   # like the board: DISABLE ends a scan
                self.lamps.probe, self.later = None, []
                return [f"STATE:{self.state}", "EVT:PROBE_DONE"]
        elif k == "CMD" and m.arg(0) in ("SEG", "SEGBLINK"):
            self.seg = (m.arg(1), m.arg(0) == "SEGBLINK")
            return []
        elif k == "CMD" and m.arg(0) in ("PROBE", "FAULTS", "CURSOR") and self.lamps:
            lamps = self.lamps
            try:
                args = [int(m.arg(i)) for i in (1, 2, 3) if m.arg(i) != ""]
            except ValueError:
                return []
            if m.arg(0) == "CURSOR":
                lamps.set_cursor(*(args + [0, 0, 0])[:3], self.now)
                return []
            if not self.enabled or self.state == "SOLVED":
                return ["EVT:PROBE_DONE"]
            if m.arg(0) == "FAULTS":
                n = lamps.start_faults(self.now)
            else:
                x, y, size = (args + [2])[:3] if len(args) >= 2 else (0, 0, 0)
                if size not in (2, 3) or x + size > SimLamps.COLS or y + size > SimLamps.ROWS:
                    return ["EVT:PROBE_DONE"]
                n = lamps.start_probe(x, y, size, self.now)
            self.later = [(lamps.done_at(), "EVT:PROBE_DONE")]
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
            if sm.lamps and sm.online and sm.state in ("ACTIVE", "SOLVED") and now >= sm.lamps_at:
                sm.lamps_at = now + 2.0                     # like the board: every 2 s
                bits = (1 << 56) - 1 if sm.state == "SOLVED" else sm.lamps.bits()
                self._rx(sm.name, f"LAMPS:{bits:014X}")
            due = [ln for t, ln in sm.later if t <= now]
            if due:
                sm.later = [(t, ln) for t, ln in sm.later if t > now]
                if any(ln == "EVT:PROBE_DONE" for ln in due) and sm.lamps:
                    sm.lamps.probe = None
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
