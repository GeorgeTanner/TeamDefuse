"""TeamDefuse game state machine.

All game rules live here. It never touches pygame, serial or GPIO directly: inputs arrive
as method calls (module messages, hardware events, key presses, facilitator actions) and
outputs go through three small interfaces (bus, hardware, announcer). That keeps it fully
testable with a fake clock.

Time: `self.t` is the game clock: seconds the game has actually been running (excludes
pauses, intro, standby). Penalties do not move `t`; they are added to `self.penalty` and
reduce the remaining time.
"""
from __future__ import annotations

import logging
import math
import random
from dataclasses import dataclass, field
from enum import Enum
from typing import Protocol

from . import protocol
from .bus import BusEvent, ModuleBus
from .hardware import Hardware, HwEvent
from .protocol import Message
from .puzzles import CLUE_NAMES, CaptchaPuzzle, CodeEntry

log = logging.getLogger("game")



def square_name(x: int, y: int) -> str:
    """A Lightboard 2x2 square by its top left lamp: columns A-H, rows 1-7 (e.g. D3)."""
    return f"{chr(ord('A') + x)}{y + 1}"

class Phase(str, Enum):
    BOOT = "BOOT"
    STANDBY = "STANDBY"
    INTRO = "INTRO"
    RUNNING = "RUNNING"
    FINALE = "FINALE"
    WIN = "WIN"
    LOSE = "LOSE"


IN_GAME = (Phase.RUNNING, Phase.FINALE)


class ModState(str, Enum):
    LOCKED = "LOCKED"     # not yet reachable by players
    ACTIVE = "ACTIVE"
    SOLVED = "SOLVED"


class SimonState(str, Enum):
    WAITING = "WAITING"   # not triggered yet
    ACTIVE = "ACTIVE"
    DONE = "DONE"


class Announcer(Protocol):
    def say(self, trigger: str, priority: str = "normal", tier: int = 0) -> bool: ...
    def sfx(self, name: str) -> None: ...
    def stop_voice(self) -> None: ...


@dataclass
class Module:
    name: str
    label: str
    local: bool                 # handled on the Uno Q itself (no module board)
    cartridge: bool = False
    eject: str = "module"
    state: ModState = ModState.LOCKED
    online: bool = False
    progress: tuple[int, int] = (0, 0)
    reported: str = ""          # last STATE: the board reported
    lamps: int | None = None    # LAMPS: the board's lamp pattern (Lightboard), if it reports one
    activated_at: float = 0.0
    solved_at: float | None = None
    last_progress: float = 0.0
    hints_given: int = 0
    strikes: int = 0

    @property
    def ok(self) -> bool:
        return self.local or self.online


LABELS = {
    "PASSWORD": "ACCESS CONTROL",
    "LIGHTBOARD": "POWER GRID",
    "RADIO": "SIGNAL DECRYPT",
    "CAPTCHA": "IDENT VERIFY",
    "SIMON": "SELF-DESTRUCT",
    "WIRES": "MANUAL OVERRIDE",
}


@dataclass
class Flash:
    text: str
    style: str          # "ok" | "warn" | "alert" | "info"
    until: float


@dataclass
class LogEntry:
    t: float
    text: str


class Game:
    def __init__(self, cfg, bus: ModuleBus, hw: Hardware, announcer: Announcer,
                 rng: random.Random | None = None) -> None:
        self.cfg = cfg
        self.bus = bus
        self.hw = hw
        self.ann = announcer
        self.rng = rng or random.Random()

        g = cfg.get_path
        self.duration = float(g("timer.duration", 2700))
        self.timer_enabled = bool(g("timer.enabled", True))
        self.on_zero = str(g("timer.on_zero", "lose"))
        # Bomb-timer beep: once a second, every half second in the last minute, four times a
        # second in the last 10 s. Starts when beep_from seconds are left (big = whole game).
        self.beep = bool(g("timer.beep", True))
        self.beep_from = float(g("timer.beep_from", 600))
        self.tick = bool(g("timer.tick", True))           # background tick until then
        self.music_from = float(g("timer.music_from", 600))   # suspense music, last 10 min
        self._music: str | None = None
        self.strike_penalty = float(g("strikes.penalty_seconds", 30))
        self.max_strikes = int(g("strikes.max", 0))
        self.tiers = [float(x) for x in g("ai.instability_tiers", [900, 1800])]
        self.hint_tiers = [float(x) for x in g("hints.tiers", [90, 180, 300])]
        self.hint_cooldown = float(g("hints.cooldown", 60))
        self.hints_enabled = bool(g("hints.enabled", True))
        self.red_herrings = bool(g("ai.red_herrings", True))
        self.rh_gap = (float(g("ai.red_herring_min_gap", 150)), float(g("ai.red_herring_max_gap", 300)))
        self.simon_delay = float(g("simon.auto_trigger_after", 240))
        self.simon_forfeit = float(g("simon.forfeit_seconds", 60))
        self.simon_timeout = float(g("simon.timeout", 300))
        self.simon_skip_offline = bool(g("simon.skip_if_offline", True))
        self.slot_count = int(g("slots.count", 3))
        self.lock_delay = float(g("slots.lock_delay", 0.4))
        self.wrong_cut = str(g("finale.wrong_cut", "strike"))
        self.boot_min = float(g("boot.min_duration", 7))
        self.boot_timeout = float(g("boot.module_timeout", 20))
        self.intro_duration = float(g("intro.duration", 16))

        self.modules: dict[str, Module] = {}
        self.modules["PASSWORD"] = Module("PASSWORD", LABELS["PASSWORD"], local=True)
        self.modules["CAPTCHA"] = Module("CAPTCHA", LABELS["CAPTCHA"], local=True, cartridge=True, eject="local")
        for name, mc in (g("modules", {}) or {}).items():
            if not mc.get("enabled", True):
                continue
            self.modules[name] = Module(name, LABELS.get(name, name), local=False,
                                        cartridge=bool(mc.get("cartridge", False)),
                                        eject=str(mc.get("eject", "module")))

        self.feed: list[tuple[str, dict]] = []   # events for the terminal display
        self.phase = Phase.BOOT
        self.phase_since = 0.0          # wall clock
        self.now = 0.0                  # wall clock (monotonic), last update
        self.paused = False
        # The radio passcode is shown on a seven-segment display wired to this module's board.
        self.seg_module = str(cfg.get_path("radio.display_module", "LIGHTBOARD") or "")
        self.seg_check_delay = float(cfg.get_path("radio.check_delay", 0.5))
        # The radio passcode is typed ONLY on the Pico keypad (its own board on the bus), never
        # the keyboard; the keypad never reaches the password.
        self.numpad_module = str(cfg.get_path("radio.numpad_module", "NUMPAD") or "")
        self.numpad_online = False
        self.seg_sent: tuple[str, bool] | None = None
        self._new_game_state()

    # ======================================================================== state
    def _new_game_state(self) -> None:
        self.t = 0.0
        self.penalty = 0.0
        self.strikes = 0
        self.tier = 0
        self.password = CodeEntry.password(self.cfg)
        self.radio = CodeEntry.radio(self.cfg)
        self.radio_check_at: float | None = None   # safe-style: all digits in -> check shortly
        # every password submitted: (game time, text, check) - check is (pos, correct) when a
        # secret word had one character checked, else None
        self.password_log: list[tuple[float, str, tuple | None]] = []
        self.history_open = False           # console shows the password history instead
        self.history_sort = "time"          # "time" (chronological) | "alpha" (alphabetical)
        self.history_page = 0               # which page of HISTORY_PER_PAGE entries is shown
        self.captcha_available = False      # password solved: the key can now start the CAPTCHA
        self.focus = "RADIO"                # which console has the screen when both are live
        self.captcha = CaptchaPuzzle.from_config(self.cfg)
        self.scan_until: float | None = None     # game time a running Lightboard scan gives up
        self._scan_result = -1                   # EVT:PROBE:<n> of the running scan
        self.simon = SimonState.WAITING
        self.simon_mode = ""
        self.simon_runs = 0
        self.simon_started = 0.0
        self.simon_due: float | None = None
        self.simon_repeat_pending = False
        self.simon_progress = (0, 0)
        self.slots = [False] * self.slot_count
        self.slot_locked = [False] * self.slot_count
        self._pending_locks: dict[int, float] = {}
        self.events: list[LogEntry] = []
        self.flash: Flash | None = None
        self.last_hint_t = -1e9
        self.next_herring = 0.0
        self.warned: set[int] = set()
        self.overtime = False
        self._beep_slot: tuple[float, int] | None = None
        self.result_reason = ""
        self.dnp_presses = 0
        self.last_dnp_test = -1e9
        for m in self.modules.values():
            m.state = ModState.LOCKED
            m.progress = (0, 0)
            m.activated_at = m.last_progress = 0.0
            m.solved_at = None
            m.hints_given = m.strikes = 0

    # ======================================================================= helpers
    @property
    def remaining(self) -> float:
        return self.duration - self.t - self.penalty

    @property
    def bus_modules(self) -> list[Module]:
        return [m for m in self.modules.values() if not m.local]

    @property
    def cartridges_inserted(self) -> int:
        return sum(self.slots)

    def mod(self, name: str) -> Module | None:
        return self.modules.get(name)

    def _say(self, trigger: str, priority: str = "normal") -> None:
        self.ann.say(trigger, priority, self.tier)

    def _flash(self, text: str, style: str = "info", seconds: float = 3.0) -> None:
        self.flash = Flash(text, style, self.now + seconds)

    def _emit(self, kind: str, **data) -> None:
        """Queue an event for the display (the terminal prints output for it)."""
        self.feed.append((kind, data))
        del self.feed[:-200]

    def take_feed(self) -> list[tuple[str, dict]]:
        out, self.feed = self.feed, []
        return out

    def _log(self, text: str) -> None:
        log.info("[%s t=%.0f] %s", self.phase.value, self.t, text)
        if self.phase in IN_GAME or self.phase in (Phase.WIN, Phase.LOSE):
            self.events.append(LogEntry(self.t, text))

    def _send(self, name: str, message: Message) -> None:
        m = self.modules.get(name)
        if m and not m.local:
            self.bus.send(name, message)

    def _arm(self, name: str) -> None:
        """Send the configured difficulty, then ARM (module resets to a fresh puzzle)."""
        diff = self.cfg.get_path(f"modules.{name}.difficulty")
        if diff:
            self._send(name, protocol.msg("DIFF", int(diff)))
        if name == "RADIO":
            self._send(name, protocol.cmd("CODE", self.radio.answer))
        self._send(name, protocol.ARM)

    def _set_phase(self, phase: Phase) -> None:
        log.info("phase %s -> %s", self.phase.value, phase.value)
        self.phase = phase
        self.phase_since = self.now

    # ===================================================================== main tick
    def update(self, now: float) -> None:
        if not self.now:                 # first tick: boot screen starts now
            self.phase_since = now
        dt = max(0.0, now - self.now) if self.now else 0.0
        self.now = now
        if self.flash and now >= self.flash.until:
            self.flash = None

        for ev in self.bus.drain():
            self.on_bus_event(ev)
        for ev in self.hw.drain():
            self.on_hw_event(ev)

        for i, at in list(self._pending_locks.items()):
            if now >= at:
                del self._pending_locks[i]
                self._lock_slot(i)

        if self.phase == Phase.BOOT:
            all_up = all(m.online for m in self.bus_modules) and (self.numpad_online or not self.numpad_module)
            age = now - self.phase_since
            if age >= self.boot_min and (all_up or age >= self.boot_timeout):
                self._enter_standby()
        elif self.phase == Phase.INTRO:
            if now - self.phase_since >= self.intro_duration:
                self._begin_running()
        elif self.phase in IN_GAME and not self.paused:
            self.t += dt
            self._tick_game()

        if self.radio_check_at is not None and now >= self.radio_check_at:
            self.radio_check_at = None
            self.radio_submit()
        self._sync_seg()
        self._sync_music()

    def _tick_game(self) -> None:
        if self.captcha.scan == "running" and self.scan_until is not None and self.t >= self.scan_until:
            log.warning("Lightboard scan: no PROBE_DONE from the board, carrying on")
            self._scan_finished()
        # Instability rises with time
        tier = sum(1 for x in self.tiers if self.t >= x)
        if tier > self.tier:
            self.tier = tier
            self._say(f"instability_{tier}", "low")
            self._log(f"AI instability level {tier}")

        # Timer warnings / zero
        if self.timer_enabled:
            rem = self.remaining
            for mark in (600, 300, 60):
                if rem <= mark and mark not in self.warned and self.duration > mark:
                    self.warned.add(mark)
                    self._say(f"time_{mark}", "high")
                    self._emit("time", mark=mark)
            self._tick_beep(rem)
            if rem <= 0 and not self.overtime:
                self.overtime = True
                if self.on_zero == "lose":
                    self._lose("TIME EXPIRED")
                    return
                if self.on_zero == "overtime":
                    self._say("overtime", "high")
                    self._emit("overtime")
                    self._log("Overtime")

        # Simon: auto trigger / repeat / safety timeout
        if self.simon == SimonState.ACTIVE:
            if self.simon_timeout and self.t - self.simon_started >= self.simon_timeout:
                self._log("Self-destruct sequence timed out (auto-complete)")
                self._simon_complete(forced=True)
        elif self.simon_due is not None and self.t >= self.simon_due and self.phase == Phase.RUNNING:
            # (auto triggers never interrupt the finale; the DO NOT PUSH button still can)
            if self.simon_runs == 0:
                self.simon_due = None
                self._trigger_simon("FULL", reason="timer")
            elif self.simon_repeat_pending:
                self.simon_due = None
                self.simon_repeat_pending = False
                self._trigger_simon("SHORT", reason="repeat")
            else:
                self.simon_due = None

        if self.simon != SimonState.ACTIVE:
            self._tick_hints()
            self._tick_herrings()

    def _sync_music(self) -> None:
        want = None
        if self.phase in IN_GAME and not self.paused and self.timer_enabled \
                and 0 < self.remaining <= self.music_from:
            want = "suspense"
        if want != self._music:
            self._music = want
            music = getattr(self.ann, "music", None)
            if music:
                music(want)

    def _tick_beep(self, rem: float) -> None:
        if rem <= 0:
            return
        loud = self.beep and rem <= self.beep_from
        if not loud and not self.tick:
            return
        # Before the loud beep: a background tick every second, the beep, then a slightly lower one.
        step = 0.25 if rem <= 10 else 0.5 if rem <= 60 else 1.0
        slot = (step if loud else -1.0, math.ceil(rem / step))   # changes at each step
        if slot != self._beep_slot:
            first = self._beep_slot is None
            self._beep_slot = slot
            if first:
                return
            if loud:
                self.ann.sfx("timer_beep_fast" if rem <= 10 else "timer_beep")
            else:                                  # the beep, then the same slightly lower
                self.ann.sfx("timer_tick_2" if slot[1] % 2 else "timer_tick_1")

    # ======================================================================== hints
    def _tick_hints(self) -> None:
        if not self.hints_enabled or self.t - self.last_hint_t < self.hint_cooldown:
            return
        best, best_stuck = None, -1.0
        for m in self.modules.values():
            waiting_key = m.name == "CAPTCHA" and self.captcha_available and m.state == ModState.LOCKED
            if (m.state != ModState.ACTIVE and not waiting_key) or m.hints_given >= len(self.hint_tiers) \
                    or m.name == "SIMON":
                continue
            stuck = self.t - max(m.activated_at, m.last_progress)
            if stuck >= self.hint_tiers[m.hints_given] and stuck > best_stuck:
                best, best_stuck = m, stuck
        if best:
            best.hints_given += 1
            self.last_hint_t = self.t
            self._say(f"hint_{best.name.lower()}_{best.hints_given}", "normal")
            log.info("hint %s #%d (stuck %.0fs)", best.name, best.hints_given, best_stuck)

    def _tick_herrings(self) -> None:
        if not self.red_herrings or self.tier < 1:
            return
        if self.next_herring == 0.0:
            self.next_herring = self.t + self.rng.uniform(*self.rh_gap)
        elif self.t >= self.next_herring:
            self.next_herring = self.t + self.rng.uniform(*self.rh_gap)
            self._say("red_herring", "low")

    # ================================================================ phase changes
    def _enter_standby(self) -> None:
        self._set_phase(Phase.STANDBY)
        self.paused = False
        for m in self.bus_modules:
            self._arm(m.name)
            self._send(m.name, protocol.DISABLE)
        self.hw.set_compartment_locked(True)
        for i in range(self.slot_count):
            self.hw.set_slot_lock(i, False)
        self._say("standby", "low")

    def start_game(self) -> bool:
        if self.phase != Phase.STANDBY:
            return False
        self._new_game_state()
        occupied = self.hw.slots_occupied()
        if any(occupied):
            log.warning("starting with cartridges still in slots: %s", occupied)
        self.slots = [False] * self.slot_count   # ignore leftovers; facilitator was warned
        for m in self.bus_modules:
            self._arm(m.name)
            self._send(m.name, protocol.DISABLE)
        self.hw.set_compartment_locked(True)
        self._set_phase(Phase.INTRO)
        self._emit("start")
        self.ann.stop_voice()
        self._say("intro", "critical")
        return True

    def skip_intro(self) -> None:
        if self.phase == Phase.INTRO:
            self.ann.stop_voice()
            self._begin_running()

    def _begin_running(self) -> None:
        self._set_phase(Phase.RUNNING)
        self.t = 0.0
        self._log("Session started")
        self._activate("PASSWORD")
        self._activate("LIGHTBOARD")

    def _activate(self, name: str) -> None:
        m = self.modules.get(name)
        if not m or m.state != ModState.LOCKED:
            return
        m.state = ModState.ACTIVE
        m.activated_at = m.last_progress = self.t
        self._emit("activated", module=name, label=m.label)
        if not m.local:
            self._send(name, protocol.ENABLE)

    def _enter_finale(self) -> None:
        if self.phase != Phase.RUNNING:
            return
        self._set_phase(Phase.FINALE)
        self._log("All cartridges seated - manual override unlocked")
        self._emit("finale")
        self._say("finale", "critical")
        self.ann.sfx("alarm")
        self._activate("WIRES")
        if "WIRES" not in self.modules:
            log.warning("no WIRES module configured; finale can only be won by facilitator")
        elif not self.modules["WIRES"].online:
            log.error("WIRES module offline at finale – facilitator must force win")

    def _end(self, phase: Phase, reason: str, trigger: str) -> None:
        if self.phase not in IN_GAME:
            return
        self.result_reason = reason
        self._log(f"{'MISSION COMPLETE' if phase == Phase.WIN else 'MISSION FAILED'}: {reason}")
        self._set_phase(phase)
        self._emit("end", win=phase == Phase.WIN, reason=reason)
        self.paused = False
        if self.simon == SimonState.ACTIVE:
            self.simon = SimonState.DONE
        for m in self.bus_modules:
            self._send(m.name, protocol.DISABLE)
        self.ann.stop_voice()
        self._say(trigger, "critical")
        self.ann.sfx("win" if phase == Phase.WIN else "explosion")

    def _win(self, reason: str = "Detonation aborted") -> None:
        self._end(Phase.WIN, reason, "win")

    def _lose(self, reason: str) -> None:
        self._end(Phase.LOSE, reason, "lose")

    def reset_to_standby(self) -> None:
        """Facilitator: end whatever is happening and get the box ready for the next team."""
        self.ann.stop_voice()
        self._new_game_state()
        for m in self.bus_modules:
            self._send(m.name, protocol.RESET)
        self._enter_standby()

    # ================================================================== strikes etc
    def _strike(self, source: str, reason: str = "") -> None:
        self.strikes += 1
        m = self.modules.get(source)
        if m:
            m.strikes += 1
        if self.strike_penalty:
            self.penalty += self.strike_penalty
        self._log(f"Strike ({LABELS.get(source, source)}{': ' + reason if reason else ''})")
        self.ann.sfx("strike")
        self._flash("PENALTY  -%ds" % self.strike_penalty if self.strike_penalty else "ERROR", "alert", 2.5)
        self._emit("strike", source=source, reason=reason, penalty=self.strike_penalty)
        if self.max_strikes and self.strikes >= self.max_strikes:
            self._lose("Too many errors")
            return
        self._say(f"strike_{source.lower()}" if source in ("SIMON", "WIRES") else "strike", "normal")

    def _module_solved(self, name: str, forced: bool = False) -> None:
        m = self.modules.get(name)
        if not m or m.state == ModState.SOLVED or self.phase not in IN_GAME:
            return
        if name == "WIRES":
            m.state = ModState.SOLVED
            m.solved_at = self.t
            self._emit("solved", module=name, label=m.label, forced=forced, cartridge=False, attempt="")
            self._win("Manual override complete" + (" (facilitator)" if forced else ""))
            return
        m.state = ModState.SOLVED
        m.solved_at = self.t
        self._log(f"{m.label} solved" + (" (facilitator)" if forced else ""))
        self.ann.sfx("solved")
        self._flash(f"{m.label}: COMPLETE", "ok", 3.0)
        typed = {"PASSWORD": self.password, "RADIO": self.radio}.get(name)
        self._emit("solved", module=name, label=m.label, forced=forced, cartridge=m.cartridge,
                   attempt="" if forced or typed is None else typed.last_attempt)

        if name == "PASSWORD":
            self.history_open = False        # the history belongs to the password: gone now
            self.hw.set_compartment_locked(False)
            self._say("password_granted", "high")
            self._activate("RADIO")          # passcode entry on the numpad starts now
            self.captcha_available = True     # CAPTCHA starts when its key is turned
            self.modules["CAPTCHA"].activated_at = self.modules["CAPTCHA"].last_progress = self.t
            if self.simon_due is None:
                self.simon_due = self.t + self.simon_delay
        else:
            self._say(f"solved_{name.lower()}", "high")

        if m.cartridge:
            if m.eject == "local":
                self.hw.eject(name)
            else:
                self._send(name, protocol.cmd("EJECT"))
            self._log(f"Cartridge released by {m.label}")
        if forced and not m.local:
            self._send(name, protocol.cmd("SOLVE"))

    # ======================================================================= Simon
    def do_not_push(self) -> None:
        if self.phase == Phase.STANDBY:
            self.last_dnp_test = self.now
            self.ann.sfx("blip")
            return
        if self.phase not in IN_GAME or self.paused:
            return
        self.dnp_presses += 1
        self._emit("dnp")
        if "SIMON" not in self.modules:
            return
        if self.simon == SimonState.ACTIVE:
            # Part of the Simon sequence: the board judges it (right step or strike).
            self._send("SIMON", protocol.cmd("DNP"))
            self.ann.sfx("blip")
            return
        self.penalty += self.simon_forfeit
        self._log(f"DO NOT PUSH pressed (-{self.simon_forfeit:.0f}s)")
        if self.simon_runs == 0:
            self.simon_repeat_pending = True
            self._trigger_simon("FULL", reason="button")
        else:
            self._trigger_simon("SHORT", reason="button")

    def force_simon(self) -> None:
        """Facilitator: trigger Simon now without forfeit."""
        if self.phase in IN_GAME and self.simon != SimonState.ACTIVE:
            self._trigger_simon("FULL" if self.simon_runs == 0 else "SHORT", reason="facilitator")

    def _trigger_simon(self, mode: str, reason: str) -> None:
        m = self.modules.get("SIMON")
        if m is None:
            return
        self.simon_runs += 1
        voice = {"button": "simon_button", "timer": "simon_timer", "repeat": "simon_repeat",
                 "facilitator": "simon_timer"}[reason]
        if not m.online and self.simon_skip_offline:
            self._log(f"Self-destruct sequence skipped – SIMON offline ({reason})")
            self.simon = SimonState.DONE
            return
        self.simon = SimonState.ACTIVE
        self.simon_mode = mode
        self.simon_started = self.t
        self.simon_progress = (0, 0)
        m.state = ModState.ACTIVE
        m.activated_at = m.last_progress = self.t
        self._log(f"Self-destruct sequence {mode.lower()} ({reason})")
        self._emit("simon_start", mode=mode, reason=reason)
        self._pause_puzzles(True)
        self.ann.stop_voice()
        self._say(voice, "critical")
        self.ann.sfx("alarm")
        self._send("SIMON", protocol.ENABLE)
        self._send("SIMON", protocol.cmd("START", mode))

    def _simon_complete(self, forced: bool = False) -> None:
        if self.simon != SimonState.ACTIVE:
            return
        self.simon = SimonState.DONE
        m = self.modules["SIMON"]
        m.state = ModState.SOLVED
        m.solved_at = self.t
        self._send("SIMON", protocol.DISABLE)
        self._pause_puzzles(False)
        self._log("Self-destruct sequence aborted" + (" (forced)" if forced else ""))
        self.ann.sfx("solved")
        self._flash("SELF-DESTRUCT ABORTED", "ok", 3.0)
        self._emit("simon_end", forced=forced)
        self._say("simon_solved", "high")
        # Button-triggered first run: a short repeat comes back later.
        # (If the password isn't solved yet, simon_due is set when it is.)
        if self.simon_repeat_pending and self.simon_due is not None:
            self.simon_due = max(self.simon_due, self.t + 60)

    @property
    def simon_running(self) -> bool:
        return self.simon == SimonState.ACTIVE

    def _pause_puzzles(self, pause: bool) -> None:
        """Simon freezes every other puzzle: boards are disabled, typing and CAPTCHA buttons
        are ignored, hints stay silent. The countdown keeps running. On resume, hint clocks
        are shifted so Simon time doesn't count as 'stuck'."""
        if pause and self.captcha.scan == "running":
            self.captcha.scan = "pick"          # the board drops the scan on DISABLE: offer it again
            self.scan_until = None
        if not pause and self.captcha.scan == "pick":
            self._send_cursor()
        for m in self.modules.values():
            if m.name == "SIMON" or m.state != ModState.ACTIVE:
                continue
            if not m.local:
                self._send(m.name, protocol.DISABLE if pause else protocol.ENABLE)
            if not pause:
                m.last_progress += self.t - self.simon_started
        if not pause:
            self.last_hint_t = self.t

    # =================================================================== slots
    def _slot_changed(self, i: int, inserted: bool) -> None:
        if not (0 <= i < self.slot_count):
            return
        if self.slot_locked[i] and not inserted:
            log.warning("slot %d reports removal while locked – check sensor/solenoid", i)
        self.slots[i] = inserted
        if self.phase not in IN_GAME:
            return
        if inserted and not self.slot_locked[i]:
            self._pending_locks[i] = self.now + self.lock_delay
            self.ann.sfx("insert")
        elif not inserted:
            self._pending_locks.pop(i, None)

    def _lock_slot(self, i: int) -> None:
        if not self.slots[i] or self.phase not in IN_GAME:
            return
        self.slot_locked[i] = True
        self.hw.set_slot_lock(i, True)
        self.ann.sfx("clunk")
        n = sum(self.slot_locked)
        self._log(f"Cartridge seated in slot {i + 1} ({n}/{self.slot_count})")
        self._flash(f"CARTRIDGE {n}/{self.slot_count} SEATED", "ok", 2.5)
        self._emit("cartridge", slot=i, n=n, total=self.slot_count)
        if n >= self.slot_count:
            self._enter_finale()
        else:
            self._say("cartridge_in", "normal")

    # ======================================================================= inputs
    def on_bus_event(self, ev: BusEvent) -> None:
        if self.numpad_module and ev.module == self.numpad_module:
            self._numpad_event(ev)
            return
        m = self.modules.get(ev.module)
        if m is None:
            return
        if ev.kind == "connected":
            m.online = True
            if ev.module == self.seg_module:
                self.seg_sent = None             # show the passcode display again
            self._resync(m)
            if self.phase in IN_GAME:
                self._log(f"{m.label} link restored")
        elif ev.kind == "lost":
            m.online = False
            if self.phase in IN_GAME:
                self._log(f"{m.label} link LOST")
        elif ev.kind == "message" and ev.message is not None:
            self.on_module_message(m, ev.message)

    def _resync(self, m: Module) -> None:
        """A board (re)connected: bring it back in line with what the game thinks.

        Mid-game we never re-ARM: if only the USB link blipped, the board kept its puzzle
        state and ARM would wipe the team's progress. A board that really rebooted is
        already in its fresh armed state.
        """
        if self.phase not in IN_GAME:
            self._arm(m.name)
            self._send(m.name, protocol.DISABLE)
            return
        diff = self.cfg.get_path(f"modules.{m.name}.difficulty")
        if diff:
            self._send(m.name, protocol.msg("DIFF", int(diff)))
        if m.name == self.scan_module and self.captcha.scan == "pick":
            self._send_cursor()                       # a rebooted board lost the cursor
        if m.state == ModState.SOLVED:
            self._send(m.name, protocol.cmd("SOLVE"))
        elif m.state == ModState.ACTIVE:
            if self.simon_running and m.name != "SIMON":
                self._send(m.name, protocol.DISABLE)      # paused by Simon
            else:
                self._send(m.name, protocol.ENABLE)
            if m.name == "SIMON" and self.simon_running:
                self._send(m.name, protocol.cmd("START", self.simon_mode))
        else:
            self._send(m.name, protocol.DISABLE)

    def on_module_message(self, m: Module, msg: Message) -> None:
        k = msg.kind
        if k == "STATE":
            m.reported = msg.arg(0).upper()
            return
        if self.phase not in IN_GAME or self.paused:
            return
        if k == "LAMPS":
            try:
                m.lamps = int(msg.arg(0), 16) & ((1 << 56) - 1)
            except ValueError:
                pass
            return
        if k == "PROG":
            try:
                prog = (int(msg.arg(0)), int(msg.arg(1)))
            except ValueError:
                return
            if prog[0] > m.progress[0]:
                m.last_progress = self.t
                self.ann.sfx("progress")
            self._emit("progress", module=m.name)
            m.progress = prog
            if m.name == "SIMON":
                self.simon_progress = prog
        elif k == "SOLVED":
            if m.name == "SIMON":
                self._simon_complete()
            elif m.state == ModState.ACTIVE:
                self._module_solved(m.name)
            else:
                log.warning("%s reported SOLVED while %s – ignored", m.name, m.state.value)
        elif k == "STRIKE":
            if m.state != ModState.ACTIVE or (self.simon_running and m.name != "SIMON"):
                return
            if m.name == "WIRES" and self.wrong_cut == "lose":
                self._lose("Wrong wire severed")
            else:
                self._strike(m.name, msg.arg(0))
        elif k == "EVT" and m.name == self.scan_module and msg.arg(0) in ("PROBE", "PROBE_DONE"):
            if self.captcha.scan != "running":
                return                            # a scan cut short by Simon, already re-offered
            if msg.arg(0) == "PROBE":
                try:
                    n = int(msg.arg(1))
                except ValueError:
                    n = -1
                self._scan_result = n
                cp = self.captcha
                if cp.scan_size:
                    self._log(f"Lightboard scan {square_name(*cp.cursor)}: {n} of {cp.scan_size ** 2} lamps correct")
                else:
                    self._log(f"Lightboard fault scan: {n} wrong lamps shown")
            else:
                self._scan_finished()
        elif k == "EVT":
            self.ann.sfx(f"evt_{msg.arg(0).lower()}")

    def on_hw_event(self, ev: HwEvent) -> None:
        if ev.kind == "slot":
            self._slot_changed(ev.a, bool(ev.b))
        elif ev.kind == "captcha_key":
            # Spring-return keyswitch: only the turn (1) matters, the release (0) does nothing.
            # First turn (after the password) starts the CAPTCHA, which then stays on; every
            # later turn banks the chain of right answers (or fires an aimed clue).
            if not ev.a or self.phase not in IN_GAME:
                return
            m = self.modules["CAPTCHA"]
            if self.captcha_available and m.state == ModState.LOCKED:
                self._activate_captcha()
            elif m.state == ModState.ACTIVE:
                self.captcha_bank()
        elif ev.kind == "captcha_button":
            # The buttons belong to the CAPTCHA only: they do nothing until it has started.
            if self.modules["CAPTCHA"].state == ModState.ACTIVE:
                self.captcha_select(ev.a)

    def _activate_captcha(self) -> None:
        self._activate("CAPTCHA")
        self._log("Identity verification key turned")
        self.focus = "CAPTCHA"
        self.ann.sfx("key")
        if not self.simon_running:
            self._say("captcha_key_on", "normal")

    def _captcha_live(self) -> bool:
        return self.phase in IN_GAME and not self.inputs_frozen and \
            self.modules["CAPTCHA"].state == ModState.ACTIVE

    @property
    def scan_module(self) -> str:
        return str(self.cfg.get_path("captcha.scan_module", "LIGHTBOARD") or "").upper()

    def _scan_possible(self) -> bool:
        """Banked answers buy a Lightboard clue, if the Lightboard is still being played."""
        m = self.modules.get(self.scan_module)
        return bool(self.cfg.get_path("captcha.lightboard_scan", True)) and m is not None and \
            not m.local and m.state == ModState.ACTIVE and m.online

    def _check_captcha_done(self) -> None:
        """End of a round: passed (75% right by default) solves it, otherwise it restarts."""
        cp = self.captcha
        if self.modules["CAPTCHA"].state != ModState.ACTIVE:
            return
        score, n = cp.score, len(cp.questions)
        res = cp.end_round()
        if res == "passed":
            self._log(f"CAPTCHA passed: {score}/{n} right")
            self._module_solved("CAPTCHA")
        elif res == "restart":
            self._log(f"CAPTCHA failed: {score}/{n} right, {cp.need} needed - restarting (round {cp.round}, no banking)")
            self.ann.sfx("error")
            self._flash(f"{score}/{n} VERIFIED // {cp.need} REQUIRED // RESTARTING", "warn", 3.5)
            self.modules["CAPTCHA"].progress = (0, n)
            self._emit("captcha_restart", score=score, need=cp.need, round=cp.round)

    def _send_cursor(self) -> None:
        """Show (or clear) the aiming cursor on the Lightboard itself."""
        cp = self.captcha
        if cp.scan == "pick" and cp.scan_size:
            self._send(self.scan_module, protocol.cmd("CURSOR", cp.cursor[0], cp.cursor[1], cp.scan_size))
        else:
            self._send(self.scan_module, protocol.cmd("CURSOR", 0, 0, 0))

    def _scan_finished(self) -> None:
        self.captcha.scan_done(self._scan_result)
        self._scan_result = -1
        self.scan_until = None
        self._emit("captcha_scan", done=True)
        if self.captcha.pool_done and self.captcha.chain:
            self._flash("TURN KEY TO BANK", "warn", 2.0)
        self._check_captcha_done()

    def _scan_fire(self) -> None:
        """Run the bought clue on the Lightboard: the aimed square, or the fault scan."""
        cp = self.captcha
        x, y = cp.cursor
        if not self._scan_possible():
            self._flash("LIGHTBOARD STABLE // NO CLUE NEEDED", "info", 2.0)
            cp.scan = ""
            self._scan_finished()
            return
        cp.scan = "running"
        self._scan_result = -1
        self.scan_until = self.t + float(self.cfg.get_path("captcha.scan_timeout", 12.0))
        if cp.scan_size:
            self._send(self.scan_module, protocol.cmd("PROBE", x, y, cp.scan_size))
            self._log(f"Lightboard {cp.scan_size}x{cp.scan_size} scan at {square_name(x, y)}")
        else:
            self._send(self.scan_module, protocol.cmd("FAULTS"))
            self._log("Lightboard fault scan")
        self.ann.sfx("key")
        self._emit("captcha_scan", x=x, y=y, size=cp.scan_size)

    def captcha_bank(self) -> None:
        """The key turned while the CAPTCHA is on: bank the chain, or fire an aimed clue."""
        if not self._captcha_live():
            return
        self.focus = "CAPTCHA"
        self.history_open = False
        cp = self.captcha
        if cp.scan == "pick":
            self._scan_fire()
            return
        if cp.scan == "running":
            return
        chain = cp.chain
        clue = cp.bank()
        if clue is None:
            self.ann.sfx("key")
            self._flash("NOTHING TO BANK" if cp.can_bank else "BANK CLOSED", "warn", 1.2)
            return
        self.ann.sfx("progress")
        self._log(f"CAPTCHA: {chain} banked -> {CLUE_NAMES[clue]}")
        self._emit("captcha_bank", chain=chain, clue=clue)
        if not self._scan_possible():
            self._flash("LIGHTBOARD STABLE", "info", 1.5)
            cp.scan = ""
            self._check_captcha_done()
        elif clue == 0:
            self._flash(f"{chain} BANKED", "ok", 1.5)
            self._scan_fire()
        else:
            self._flash(f"{chain} BANKED", "ok", 1.5)
            self._send_cursor()

    captcha_confirm = captcha_bank       # older name: the key

    def captcha_select(self, button: int) -> None:
        """A coloured button: answers the question, or moves an aimed clue's cursor."""
        if not self._captcha_live():
            return
        self.history_open = False
        self.focus = "CAPTCHA"
        cp = self.captcha
        if cp.scan == "pick":
            if cp.move(button):
                self.ann.sfx("blip")
                self._send_cursor()
            return
        if cp.scan:
            return
        if cp.full:
            self.ann.sfx("key")
            self._flash("CHAIN FULL // BANK IT", "warn", 1.5)
            return
        q = cp.current
        if q is None:
            return
        before = cp.chain
        res = cp.answer(button)
        if res is None:
            return
        answer = dict(button=cp.buttons[button] if button < len(cp.buttons) else "?",
                      option=q.options[button] if button < len(q.options) else "")
        m = self.modules["CAPTCHA"]
        m.progress = (cp.index, len(cp.questions))
        if res == "wrong":
            lost = before
            self.ann.sfx("error")
            self._flash("IDENTITY MISMATCH" + (f" // {lost} LOST" if lost else ""), "warn", 1.6)
            self._emit("captcha", result="wrong", reveal="", lost=lost, **answer)
            self._say("captcha_wrong", "low")
        else:
            m.last_progress = self.t
            self.ann.sfx("progress")
            self._emit("captcha", result="correct", chain=cp.chain,
                       reveal=cp.revealed[-1] if q.reveal else "", **answer)
            self._flash("CHAIN FULL" if cp.full else f"VERIFIED // CHAIN {cp.chain}",
                        "ok", 1.6)
            self._say("captcha_correct", "low")
            if q.reveal:
                self._log(f"CAPTCHA reveal: {q.reveal}")
        if cp.pool_done and cp.chain:
            self._flash("NO QUESTIONS LEFT // TURN KEY TO BANK", "warn", 3.0)
        self._check_captcha_done()

    def captcha_press(self, button: int) -> None:
        """A button press (answers straight away)."""
        self.captcha_select(button)


    # ---------------------------------------------------------------- code entry
    # Password (keyboard) before the compartment opens, radio passcode (Pico keypad, never the keyboard) after.
    @property
    def inputs_frozen(self) -> bool:
        return self.paused or self.simon_running

    def password_active(self) -> bool:
        return self.phase == Phase.RUNNING and not self.inputs_frozen and \
            self.modules["PASSWORD"].state == ModState.ACTIVE

    def radio_active(self) -> bool:
        m = self.modules.get("RADIO")
        return m is not None and self.phase in IN_GAME and not self.inputs_frozen and m.state == ModState.ACTIVE

    def password_text(self, text: str) -> None:
        if self.password_active():
            self.history_open = False           # typing brings the entry field back
            if self.password.type_text(text, self.now):
                self.ann.sfx("key")

    def password_backspace(self) -> None:
        if self.password_active():
            self.history_open = False
            if self.password.backspace(self.now):
                self.ann.sfx("key")

    def password_submit(self) -> None:
        if not self.password_active():
            return
        self.history_open = False
        res = self.password.submit(self.now)
        if res == "secret":              # not an attempt; one character of the next entry is checked
            self.ann.sfx("progress")
            self._emit("secret", attempt=self.password.last_attempt)
            self._log("Password analysis primed")
            self._say("password_secret", "low")
            return
        if res == "primed":              # a check is already waiting: this word isn't used up
            self.ann.sfx("blip")
            self._emit("secret", attempt=self.password.last_attempt, primed=True)
            return
        if self.password.clue is not None:
            self._emit("clue", attempt=self.password.last_attempt,
                       checks=[list(c) for c in self.password.clue])
        if res == "repeat":
            self.ann.sfx("blip")
            self._emit("repeat", attempt=self.password.last_attempt)
            return
        if res is not None:
            self.password_log.append((self.t, self.password.last_attempt, self.password.last_check))
        if res is True:
            self._module_solved("PASSWORD")
        elif res is False:
            # with a checked character up, that is the feedback: no banner over it
            self._denied(self.password, "ACCESS DENIED", "password_wrong",
                         flash=self.password.clue is None)

    # ---------------------------------------------------------- password history
    HISTORY_PER_PAGE = 20                   # two columns of ten

    def history_key(self, action: str) -> None:
        """Password history, from the password keyboard and only while the password is
        active: "toggle" shows/hides it, "sort" switches chronological / A-Z, "next" and
        "prev" turn the page. (The CAPTCHA key and buttons never touch it.)"""
        if not self.password_active():
            return
        if action == "toggle":
            self.history_open = not self.history_open
            if self.history_open:
                self._history_first_page()
        elif action == "sort":
            if self.history_open:
                self.history_sort = "alpha" if self.history_sort == "time" else "time"
            self.history_open = True
            self._history_first_page()
        elif action in ("next", "prev"):
            if not self.history_open:
                self.history_open = True
                self._history_first_page()
            else:
                step = 1 if action == "next" else -1
                self.history_page = (self.history_page + step) % self.history_pages()
        else:
            return
        self.ann.sfx("blip")
        self._emit("history", open=self.history_open, sort=self.history_sort, page=self.history_page)

    def history_pages(self) -> int:
        n = len(self.password_history())
        return max(1, -(-n // self.HISTORY_PER_PAGE))

    def _history_first_page(self) -> None:
        # Chronological opens on the latest entries; A-Z at the start of the alphabet.
        self.history_page = self.history_pages() - 1 if self.history_sort == "time" else 0

    def history_page_rows(self) -> list[tuple[str, str, list]]:
        rows = self.password_history()
        self.history_page = min(self.history_page, self.history_pages() - 1)
        start = self.history_page * self.HISTORY_PER_PAGE
        return rows[start:start + self.HISTORY_PER_PAGE]

    def password_history(self) -> list[tuple[str, str, list]]:
        """Rows for the history view as (left, entry, checks): checks are the (pos, correct)
        characters checked by secret words, filled green when right, red when wrong.
        Chronological: every attempt in order, "#03 02:14". Alphabetical: each distinct
        entry once (case-insensitive order), with how many times it was tried."""
        if self.history_sort == "alpha":
            counts: dict[str, int] = {}
            checks: dict[str, list] = {}
            for _t, text, check in self.password_log:
                counts[text] = counts.get(text, 0) + 1
                for c in check or ():
                    if c not in checks.setdefault(text, []):
                        checks[text].append(c)
            rows = sorted(counts.items(), key=lambda kv: (kv[0].casefold(), kv[0]))
            return [(f"x{n}" if n > 1 else "", text, checks.get(text, [])) for text, n in rows]
        return [(f"#{i + 1:02d} {int(t) // 60:02d}:{int(t) % 60:02d}", text, list(check or ()))
                for i, (t, text, check) in enumerate(self.password_log)]

    # ------------------------------------------------- radio passcode (seven-segment)
    # Entered on the Pico keypad like a safe: digits fill the display, and once all of them are
    # in it checks itself (ENTER checks early). Wrong: "Err" blinks and it clears. Nothing
    # about it is shown on the monitor; the Uno Q sends the display text to the board.
    def radio_text(self, digits: str) -> None:
        if not self.radio_active() or self.radio_check_at is not None:
            return
        self.history_open = False
        if self.radio.type_text(digits, self.now):
            self.focus = "RADIO"
            self.ann.sfx("key")
            if len(self.radio.buffer) >= self.radio.max_length:
                self.radio_check_at = self.now + self.seg_check_delay

    def radio_backspace(self) -> None:
        if self.radio_active() and self.radio.backspace(self.now):
            self.radio_check_at = None
            self.focus = "RADIO"
            self.ann.sfx("key")

    def radio_clear(self) -> None:
        if self.radio_active() and self.radio.buffer and self.radio.accepting(self.now):
            self.radio.buffer = ""
            self.radio_check_at = None
            self.ann.sfx("key")

    def radio_submit(self) -> None:
        if not self.radio_active():
            return
        self.radio_check_at = None
        self.focus = "RADIO"
        res = self.radio.submit(self.now)
        if res is True:
            self._module_solved("RADIO")
        elif res is False:
            self._denied(self.radio, "KEY REJECTED", "radio_wrong", flash=False)

    # The Pico keypad (3x4: 0-9, DEL, ENTER) sends EVT:KEY:<0-9|DEL|ENT|CLR>. CLR is sent
    # when DEL is held down.
    def _numpad_event(self, ev: BusEvent) -> None:
        if ev.kind in ("connected", "lost"):
            self.numpad_online = ev.kind == "connected"
            if self.phase in IN_GAME:
                self._log(f"KEYPAD link {'restored' if self.numpad_online else 'LOST'}")
            return
        msg = ev.message
        if ev.kind == "message" and msg is not None and msg.kind == "EVT" and msg.arg(0).upper() == "KEY":
            self.numpad_key(msg.arg(1).upper())

    def numpad_key(self, key: str) -> None:
        if key.isdigit() and len(key) == 1:
            self.radio_text(key)
        elif key == "DEL":
            self.radio_backspace()
        elif key == "ENT":
            self.radio_submit()
        elif key == "CLR":
            self.radio_clear()

    def seg_display(self) -> tuple[str, bool]:
        """(text, blinking) for the passcode display."""
        m = self.modules.get("RADIO")
        if m is None or self.phase not in IN_GAME:
            return ("", False)
        if m.state == ModState.SOLVED:
            return ("OPEn", False)
        if m.state != ModState.ACTIVE:
            return ("", False)
        if self.now < self.radio.denied_until:
            return ("Err", True)
        n = self.radio.max_length
        return (self.radio.buffer[:n] + "-" * (n - len(self.radio.buffer)), False)

    def _sync_seg(self) -> None:
        if not self.seg_module or self.seg_module not in self.modules:
            return
        want = self.seg_display()
        if want == self.seg_sent:
            return
        text, blink = want
        if self.bus.send(self.seg_module, protocol.cmd("SEGBLINK" if blink else "SEG", text)):
            self.seg_sent = want          # offline: try again next tick

    def _denied(self, entry: CodeEntry, banner: str, trigger: str, flash: bool = True) -> None:
        self.ann.sfx("error")
        if flash:
            self._flash(banner, "alert", entry.lockout)
        self._emit("denied", banner=banner, attempts=entry.attempts, attempt=entry.last_attempt)
        n = entry.attempts
        self._say(f"{trigger}_many" if n >= 5 and n % 3 == 2 else trigger, "low")

    # ================================================================ facilitator
    def force_solve(self, name: str) -> None:
        if self.phase not in IN_GAME:
            return
        if name == "SIMON":
            if self.simon == SimonState.ACTIVE:
                self._simon_complete(forced=True)
            return
        m = self.modules.get(name)
        if not m:
            return
        if m.state == ModState.LOCKED:
            # Make sure earlier stages are done so the flow stays consistent.
            if name in ("CAPTCHA", "RADIO") and self.modules["PASSWORD"].state != ModState.SOLVED:
                self.force_solve("PASSWORD")
            if name == "WIRES":
                self.force_finale()
            self._activate(name)
        if name == "PASSWORD":
            self.password.force_solve()
        if name == "CAPTCHA":
            self.captcha.force_solve()
            self.scan_until = None
            self._send_cursor()
        if name == "RADIO":
            self.radio.force_solve()
        self._module_solved(name, forced=True)

    def force_finale(self) -> None:
        if self.phase == Phase.RUNNING:
            self._log("Finale forced by facilitator")
            self._enter_finale()

    def force_win(self) -> None:
        self._win("Facilitator override")

    def force_lose(self) -> None:
        self._lose("Facilitator override")

    def adjust_time(self, seconds: float) -> None:
        """Positive = give the team more time."""
        self.penalty -= seconds
        if self.remaining > 0:
            self.overtime = False
        self._log(f"Facilitator {'added' if seconds > 0 else 'removed'} {abs(seconds):.0f}s")

    def toggle_pause(self) -> None:
        if self.phase in IN_GAME:
            self.paused = not self.paused
            self._log("Paused" if self.paused else "Resumed")

    def hint_now(self) -> None:
        """Facilitator: play the next hint for the most-stuck active module."""
        if self.phase not in IN_GAME:
            return
        saved = self.hint_tiers, self.hint_cooldown
        self.hint_tiers, self.hint_cooldown = [0.0] * len(saved[0]), 0.0
        try:
            self._tick_hints()
        finally:
            self.hint_tiers, self.hint_cooldown = saved

    def unlock_all(self) -> None:
        """Maintenance: release every lock so the box can be reset."""
        for i in range(self.slot_count):
            self.hw.set_slot_lock(i, False)
            self.slot_locked[i] = False
        self.hw.set_compartment_locked(False)
        log.info("facilitator: all locks released")

    # ================================================================ persistence
    def snapshot(self) -> dict:
        return {
            "phase": self.phase.value, "t": self.t, "penalty": self.penalty, "strikes": self.strikes,
            "modules": {n: {"state": m.state.value, "hints": m.hints_given} for n, m in self.modules.items()},
            "captcha_index": self.captcha.index,
            "captcha_scan": self.captcha.scan_size if self.captcha.scan else None,
            "captcha_chain": self.captcha.chain,
            "captcha_results": self.captcha.results,
            "captcha_round": self.captcha.round,
            "captcha_scans": self.captcha.scans,
            "password_log": self.password_log[-200:],
            "secrets_used": sorted(self.password.secrets_used),
            "clue_armed": self.password.clue_armed,
            "simon": self.simon.value, "simon_runs": self.simon_runs, "simon_due": self.simon_due,
            "simon_repeat_pending": self.simon_repeat_pending,
            "slot_locked": self.slot_locked, "warned": sorted(self.warned),
            "events": [(e.t, e.text) for e in self.events][-60:],
        }

    @staticmethod
    def _saved_checks(c):
        """A logged check from a snapshot: [[pos, ok], ...], or [pos, ok] from older builds."""
        if not c:
            return None
        if isinstance(c[0], (int, float)):
            return ((int(c[0]), bool(c[1])),)
        return tuple((int(p), bool(ok)) for p, ok in c)

    def restore(self, snap: dict) -> bool:
        """Resume a session after a crash/power cut. Only from STANDBY."""
        if self.phase != Phase.STANDBY or snap.get("phase") not in (Phase.RUNNING.value, Phase.FINALE.value):
            return False
        self._new_game_state()
        self.t = float(snap["t"])
        self.penalty = float(snap["penalty"])
        self.strikes = int(snap["strikes"])
        self.tier = sum(1 for x in self.tiers if self.t >= x)
        self.warned = set(snap.get("warned", []))
        self.events = [LogEntry(t, txt) for t, txt in snap.get("events", [])]
        self.password_log = [(float(e[0]), str(e[1]), self._saved_checks(e[2] if len(e) > 2 else None))
                             for e in snap.get("password_log", [])]
        self.password.attempts = len(self.password_log)
        self.password.tried = {self.password.key(txt) for _t, txt, _c in self.password_log}
        for _t, txt, checks in self.password_log:       # what earlier clues already revealed
            self.password.learn(txt.strip(), checks)
        self.password.secrets_used = set(snap.get("secrets_used", []))
        armed = snap.get("clue_armed")
        self.password.clue_armed = int(armed) if armed is not None else None
        for n, d in snap["modules"].items():
            if n in self.modules:
                m = self.modules[n]
                m.state = ModState(d["state"])
                m.hints_given = int(d.get("hints", 0))
                m.activated_at = m.last_progress = self.t
        for _ in range(int(snap.get("captcha_index", 0))):
            if not self.captcha.pool_done:
                q = self.captcha.current
                if q and q.reveal:
                    self.captcha.revealed.append(q.reveal)
                self.captcha.index += 1
        self.captcha.scans = [tuple(int(v) for v in s) for s in snap.get("captcha_scans", [])]
        self.captcha.chain = int(snap.get("captcha_chain", 0))
        self.captcha.results = [bool(v) for v in snap.get("captcha_results", [])]
        self.captcha.round = int(snap.get("captcha_round", 1))
        size = snap.get("captcha_scan")
        if size is not None and size is not False:
            self.captcha.scan = "pick"          # a bought clue that hadn't run yet
            self.captcha.scan_size = 2 if size is True else int(size)
        if self.modules["PASSWORD"].state == ModState.SOLVED:
            self.password.force_solve()
            self.captcha_available = True
        if "RADIO" in self.modules and self.modules["RADIO"].state == ModState.SOLVED:
            self.radio.force_solve()
        self.simon = SimonState(snap.get("simon", "WAITING"))
        self.simon_runs = int(snap.get("simon_runs", 0))
        self.simon_repeat_pending = bool(snap.get("simon_repeat_pending", False))
        self.simon_due = snap.get("simon_due")
        if self.simon == SimonState.ACTIVE:      # re-run an interrupted sequence 30 s after resume
            self.simon = SimonState.WAITING
            if self.simon_runs <= 1:
                self.simon_runs = 0
            else:
                self.simon_repeat_pending = True
            self.simon_due = self.t + 30
        self.slot_locked = list(snap.get("slot_locked", self.slot_locked))[: self.slot_count]
        self.slots = list(self.slot_locked)
        self._set_phase(Phase(snap["phase"]))
        self.paused = True                      # facilitator un-pauses when the team is ready
        for i, locked in enumerate(self.slot_locked):
            self.hw.set_slot_lock(i, locked)
        self.hw.set_compartment_locked(self.modules["PASSWORD"].state != ModState.SOLVED)
        for m in self.bus_modules:
            self._resync(m)
        self._log("Session resumed after restart")
        self._emit("resumed")
        return True
