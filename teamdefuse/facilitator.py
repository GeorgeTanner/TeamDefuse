"""Facilitator console (CTRL+SHIFT+M). Number/letter keys run overrides so the game can
never stall. Optional PIN in [facilitator].pin."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable

import pygame

from .game import IN_GAME, Game, ModState, Phase, SimonState
from . import BUILD
from .hardware import HwEvent

log = logging.getLogger("facilitator")


@dataclass
class Action:
    key: str
    label: str
    run: Callable[[], None]
    when: Callable[[], bool]


class Facilitator:
    def __init__(self, game: Game, cfg, on_quit: Callable[[], None], on_resume: Callable[[], bool],
                 can_resume: Callable[[], bool], audio=None,
                 set_name: Callable[[str], None] | None = None, get_name: Callable[[], str] | None = None) -> None:
        self.game = game
        self.set_name = set_name
        self.get_name = get_name or (lambda: "")
        self.name_mode = False
        self.name_buf = ""
        self.pin = str(cfg.get_path("facilitator.pin", "") or "")
        self.open = False
        self.authed = False
        self.pin_buf = ""
        self.audio = audio
        self.message = ""
        self.confirm: Action | None = None
        self.last_key = ""     # shown in the console, to diagnose keys that seem to do nothing
        self.peek = False      # console shrunk to a strip so the game screen is visible
        g = game
        ig = lambda: g.phase in IN_GAME  # noqa: E731
        self.actions = [
            Action("S", "START GAME", g.start_game, lambda: g.phase == Phase.STANDBY),
            Action("N", "SET TEAM / COMPANY NAME", self._start_name, lambda: g.phase not in IN_GAME and set_name is not None),
            Action("I", "SKIP INTRO", g.skip_intro, lambda: g.phase == Phase.INTRO),
            Action("V", "RESUME LAST SESSION", on_resume, lambda: g.phase == Phase.STANDBY and can_resume()),
            Action("P", "PAUSE / RESUME", g.toggle_pause, ig),
            Action("1", "SOLVE: ACCESS CONTROL", lambda: g.force_solve("PASSWORD"), ig),
            Action("2", "SOLVE: POWER GRID", lambda: g.force_solve("LIGHTBOARD"), ig),
            Action("3", "SOLVE: SIGNAL DECRYPT", lambda: g.force_solve("RADIO"), ig),
            Action("4", "SOLVE: IDENT VERIFY", lambda: g.force_solve("CAPTCHA"), ig),
            Action("5", "TRIGGER SELF-DESTRUCT", g.force_simon, lambda: ig() and g.simon != SimonState.ACTIVE),
            Action("6", "COMPLETE SELF-DESTRUCT", lambda: g.force_solve("SIMON"), lambda: g.simon == SimonState.ACTIVE),
            Action("7", "SKIP TO FINALE", g.force_finale, lambda: g.phase == Phase.RUNNING),
            Action("H", "PLAY HINT NOW", g.hint_now, ig),
            Action("EQUALS", "+60 SECONDS", lambda: g.adjust_time(60), ig),
            Action("MINUS", "-60 SECONDS", lambda: g.adjust_time(-60), ig),
            Action("W", "FORCE WIN", g.force_win, ig),
            Action("L", "FORCE LOSE", g.force_lose, ig),
            Action("R", "RESET TO STANDBY", g.reset_to_standby, lambda: g.phase != Phase.BOOT),
            Action("U", "RELEASE ALL LOCKS", g.unlock_all, lambda: g.phase not in IN_GAME),
            Action("K", "CAPTCHA KEY TURN", self._captcha_key, lambda: True),
            Action("Z", "CAPTCHA BTN 1 (RED)", lambda: self._captcha_button(0), lambda: True),
            Action("X", "CAPTCHA BTN 2 (GREEN)", lambda: self._captcha_button(1), lambda: True),
            Action("C", "CAPTCHA BTN 3 (BLUE)", lambda: self._captcha_button(2), lambda: True),
            Action("B", "CAPTCHA BTN 4 (YELLOW)", lambda: self._captcha_button(3), lambda: True),
            Action("A", "MUTE / UNMUTE", self._mute, lambda: audio is not None),
            Action("Q", "QUIT PROGRAM", on_quit, lambda: g.phase not in IN_GAME),
        ]
        self.dangerous = {"W", "L", "R", "Q", "7"}

    # CAPTCHA controls, so the facilitator can drive that screen (and the password history,
    # which buttons 1-3 open, sort and page) without the physical key and buttons. The key is
    # spring-return: [K] is one turn.
    CAPTCHA_KEYS = {"K", "Z", "X", "C", "B"}

    def _captcha_key(self) -> str:
        """One turn of the spring-return key (turn and release)."""
        g = self.game
        m = g.modules["CAPTCHA"]
        before, q, sel = m.state, g.captcha.index, g.captcha.selected
        g.on_hw_event(HwEvent("captcha_key", 1))       # applied now, so the message is right
        g.on_hw_event(HwEvent("captcha_key", 0))
        if g.phase not in IN_GAME:
            return "KEY TURNED - NO EFFECT UNTIL A GAME IS RUNNING ([S])"
        if g.inputs_frozen:
            return "KEY TURNED - NO EFFECT: INPUTS FROZEN (PAUSED / SELF-DESTRUCT)"
        if before == ModState.LOCKED:
            if m.state == ModState.ACTIVE:
                return "KEY TURNED - CAPTCHA STARTED: [Z][X][C][B] SELECT, [K] CONFIRM"
            return "KEY TURNED - NO EFFECT: CAPTCHA STARTS ONCE ACCESS CONTROL IS SOLVED ([1])"
        if before == ModState.SOLVED:
            return "KEY TURNED - IDENT VERIFY ALREADY SOLVED"
        if sel is None:
            return "KEY TURNED - NOTHING SELECTED: [Z][X][C][B] FIRST"
        ok = g.captcha.index > q
        return f"KEY TURNED - QUESTION {q + 1}: {'CORRECT' if ok else 'WRONG'}"

    def _captcha_button(self, i: int) -> str:
        g = self.game
        label = f"BTN {i + 1}"
        if g.phase not in IN_GAME:
            return f"{label}: NO EFFECT - START A GAME FIRST ([S])"
        if g.inputs_frozen:
            return f"{label}: NO EFFECT - INPUTS FROZEN (PAUSED / SELF-DESTRUCT)"
        if g.modules["CAPTCHA"].state == ModState.ACTIVE:
            g.on_hw_event(HwEvent("captcha_button", i))
            q = g.captcha.current
            opt = q.options[i] if q and i < len(q.options) else "?"
            return f"{label}: SELECTED {opt} - [K] TURN KEY TO CONFIRM"
        if i > 2:
            return f"{label}: ONLY ANSWERS CAPTCHA - TURN THE KEY ([K]) AFTER ACCESS CONTROL"
        g.on_hw_event(HwEvent("captcha_button", i))
        sort = "A-Z" if g.history_sort == "alpha" else "TIME"
        page = f", PAGE {g.history_page + 1}/{g.history_pages()}"
        return f"{label}: PASSWORD HISTORY {'OPEN' if g.history_open else 'CLOSED'} ({sort}{page})"

    def _mute(self) -> None:
        if self.audio:
            self.audio.set_muted(not self.audio.muted)

    def toggle(self) -> None:
        self.open = not self.open
        self.peek = False
        self.pin_buf = ""
        self.confirm = None
        self.message = ""
        if not self.pin:
            self.authed = True
        elif not self.open:
            self.authed = False

    def _start_name(self) -> None:
        self.name_mode = True
        self.name_buf = self.get_name()

    def _name_key(self, ev: pygame.event.Event) -> None:
        """Typing the team/company name shown as TEAMDEFUSE // <NAME>."""
        if ev.key == pygame.K_ESCAPE:
            self.name_mode = False
            self.message = "NAME UNCHANGED"
        elif ev.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            self.name_mode = False
            if self.set_name:
                self.set_name(self.name_buf)
            self.message = f"NAME SET: {self.name_buf.upper() or '(NONE)'}"
        elif ev.key == pygame.K_BACKSPACE:
            self.name_buf = self.name_buf[:-1]
        elif ev.unicode and (ev.unicode.isalnum() or ev.unicode in " &-.'") and len(self.name_buf) < 28:
            self.name_buf += ev.unicode.upper()

    def handle_key(self, ev: pygame.event.Event) -> None:
        if self.name_mode:
            self._name_key(ev)
            return
        if ev.key == pygame.K_ESCAPE:
            self.toggle()
            return
        if ev.key == pygame.K_TAB and self.authed:
            self.peek = not self.peek
            return
        if not self.authed:
            if ev.key == pygame.K_RETURN:
                if self.pin_buf == self.pin:
                    self.authed = True
                else:
                    self.message = "PIN REJECTED"
                self.pin_buf = ""
            elif ev.unicode.isdigit():
                self.pin_buf += ev.unicode
            return
        name = self._key_name(ev)
        self.last_key = name or f"#{ev.key}"
        if self.confirm:
            if name == "Y" or ev.key == pygame.K_RETURN:
                self._run(self.confirm)
            else:
                self.message = "CANCELLED"
            self.confirm = None
            return
        for a in self.actions:
            if a.key == name and a.when():
                if a.key in self.dangerous:
                    self.confirm = a
                    self.message = f"CONFIRM {a.label}?  [Y] YES"
                else:
                    self._run(a)
                return
        if len(name) == 1:
            self.message = f"[{name}] DOES NOTHING HERE"

    @staticmethod
    def _key_name(ev: pygame.event.Event) -> str:
        """Action letter for a key press. Uses the key name, falling back to the typed
        character, so letters work whatever the keyboard layout or platform reports."""
        name = pygame.key.name(ev.key).upper()
        if len(name) != 1 or not name.isalnum():
            uni = (getattr(ev, "unicode", "") or "").upper()
            if len(uni) == 1 and uni.isalnum():
                name = uni
            elif pygame.K_a <= ev.key <= pygame.K_z:
                name = chr(ev.key).upper()
        return {"=": "EQUALS", "-": "MINUS", "[+]": "EQUALS", "[-]": "MINUS", "+": "EQUALS"}.get(name, name)

    def _run(self, a: Action) -> None:
        log.info("facilitator: %s", a.label)
        try:
            res = a.run()
            self.message = res if isinstance(res, str) else f"OK: {a.label}"
        except Exception as e:  # noqa: BLE001 – a console action must never crash the game
            log.exception("facilitator action failed")
            self.message = f"FAILED: {e}"
        if a.key in ("S", "R", "V", "Q"):
            self.open = False
        if a.key == "N":
            self.message = "TYPE NAME, [ENTER] SAVE, [ESC] CANCEL"
        if a.key in self.CAPTCHA_KEYS:
            self.peek = True           # get out of the way so the screen can be seen

    # ---------------------------------------------------------------------------------
    def draw(self, surf: pygame.Surface, r, now: float) -> None:
        th = r.th
        g = self.game
        if self.peek and self.authed:
            self._draw_peek(surf, r)
            return
        rect = pygame.Rect(470, 20, 476, 500)
        r.shade(surf, rect, 225)
        r.box(surf, rect, th.warn, title=f"FACILITATOR CONSOLE  {BUILD}", fill=False)
        x, y = rect.left + 16, rect.top + 18
        if not self.authed:
            r.t(surf, "ENTER PIN:  " + "*" * len(self.pin_buf), (x, y + 20), 26, th.warn)
            if self.message:
                r.t(surf, self.message, (x, y + 60), 22, th.alert)
            return
        rem = f"{int(g.remaining // 60)}:{int(abs(g.remaining) % 60):02d}"
        due = f"{g.simon_due - g.t:.0f}s" if g.simon_due is not None else "-"
        lines = [
            f"PHASE {g.phase.value}{'  (PAUSED)' if g.paused else ''}   T {g.t:.0f}s   LEFT {rem}",
            f"STRIKES {g.strikes}  PENALTY {g.penalty:.0f}s  AI TIER {g.tier}",
            f"SIMON {g.simon.value} runs {g.simon_runs} next {due}  repeat {'Y' if g.simon_repeat_pending else 'N'}",
        ]
        for m in g.bus_modules:
            rep = f"[{m.reported}]" if m.reported else ""
            prog = f"{m.progress[0]}/{m.progress[1]}" if m.progress[1] else ""
            lines.append(f"{m.name:<10} {m.state.value:<7} {rep:<9} {prog:<6} {g.bus.info(m.name)[:16]}")
        sel = g.captcha.selected
        cap = f"{g.captcha.index}/{len(g.captcha.questions)}" + (f" SEL {sel + 1}" if sel is not None else "")
        keypad = "" if not g.numpad_module else ("  KEYPAD OK" if g.numpad_online else "  KEYPAD NO LINK")
        lines.append(f"ANSWERS  PW {g.password.answer}  RADIO {g.radio.answer}  CAPTCHA {cap}{keypad}")
        if g.phase == Phase.STANDBY:   # pre-flight check before a session
            occ = g.hw.slots_occupied()
            bays = "EMPTY" if not any(occ) else "OCCUPIED " + ",".join(str(i + 1) for i, o in enumerate(occ) if o)
            dnp = "OK" if now - g.last_dnp_test < 10 else "PRESS TO TEST"
            faults = [m.name for m in g.bus_modules if not m.online or m.reported == "FAULT"]
            if g.numpad_module and not g.numpad_online:
                faults.append(g.numpad_module)
            lines.append(f"PRE-FLIGHT  BAYS {bays}  DNP {dnp}  " + (f"CHECK {','.join(faults)}" if faults else "BOARDS OK"))
        lines.append(f"NAME     TEAMDEFUSE // {self.get_name() or '(NOT SET)'}")
        for ln in lines:
            r.t(surf, ln, (x, y), 18, th.fg, glow=False)
            y += 18
        if self.name_mode:
            y += 6
            cur = "_" if (now * 2) % 1 < 0.5 else " "
            r.t(surf, f"NEW NAME: {self.name_buf}{cur}", (x, y), 22, th.warn, glow=False)
            y += 22
        y += 8
        r.hline(surf, th.dim, x, rect.right - 16, y)
        y += 8
        col = 0
        for a in self.actions:
            if not a.when():
                continue
            key = {"EQUALS": "=", "MINUS": "-"}.get(a.key, a.key)
            r.t(surf, f"[{key}] {a.label}", (x + col * 226, y), 18, th.hi if a.key in self.dangerous else th.fg, glow=False)
            col ^= 1
            if col == 0:
                y += 20
        if self.message:
            r.t(surf, self.message, (x, rect.bottom - 30), 20, th.warn, glow=False)
        r.t(surf, "[TAB] PEEK   [ESC] CLOSE", (rect.right - 16, rect.bottom - 30), 18, th.dim, "topright", glow=False)
        if self.last_key:
            r.t(surf, f"LAST KEY {self.last_key}", (rect.right - 16, rect.bottom - 50), 16, th.dim, "topright", glow=False)

    def _draw_peek(self, surf: pygame.Surface, r) -> None:
        """Console shrunk to one strip along the bottom edge; all its keys still work."""
        th = r.th
        rect = pygame.Rect(0, 516, 960, 24)
        r.shade(surf, rect, 235)
        r.hline(surf, th.warn, 0, 960, rect.top)
        r.t(surf, "CONSOLE  [K] TURN KEY   [Z] RED  [X] GREEN  [C] BLUE  [B] YELLOW",
            (10, rect.top + 4), 16, th.warn, glow=False)
        r.t(surf, f"KEY {self.last_key or '-'}   [TAB] FULL  [ESC] CLOSE", (950, rect.top + 4), 16, th.dim, "topright", glow=False)
        if self.message:
            w = r.th.width(self.message, 16)
            box = pygame.Rect(0, rect.top - 24, int(w) + 20, 24)
            r.shade(surf, box, 235)
            r.t(surf, self.message, (10, box.top + 4), 16, th.hi, glow=False)
