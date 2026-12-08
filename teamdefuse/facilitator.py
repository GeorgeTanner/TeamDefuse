"""Facilitator console (CTRL+SHIFT+M). Number/letter keys run overrides so the game can
never stall. Optional PIN in [facilitator].pin."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable

import pygame

from .game import IN_GAME, Game, Phase, SimonState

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
            Action("A", "MUTE / UNMUTE", self._mute, lambda: audio is not None),
            Action("Q", "QUIT PROGRAM", on_quit, lambda: g.phase not in IN_GAME),
        ]
        self.dangerous = {"W", "L", "R", "Q", "7"}

    def _mute(self) -> None:
        if self.audio:
            self.audio.set_muted(not self.audio.muted)

    def toggle(self) -> None:
        self.open = not self.open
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
        name = pygame.key.name(ev.key).upper()
        name = {"=": "EQUALS", "-": "MINUS", "[+]": "EQUALS", "[-]": "MINUS"}.get(name, name)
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

    def _run(self, a: Action) -> None:
        log.info("facilitator: %s", a.label)
        try:
            a.run()
            self.message = f"OK: {a.label}"
        except Exception as e:  # noqa: BLE001 – a console action must never crash the game
            log.exception("facilitator action failed")
            self.message = f"FAILED: {e}"
        if a.key in ("S", "R", "V", "Q"):
            self.open = False
        if a.key == "N":
            self.message = "TYPE NAME, [ENTER] SAVE, [ESC] CANCEL"

    # ---------------------------------------------------------------------------------
    def draw(self, surf: pygame.Surface, r, now: float) -> None:
        th = r.th
        g = self.game
        rect = pygame.Rect(470, 20, 476, 500)
        r.shade(surf, rect, 225)
        r.box(surf, rect, th.warn, title="FACILITATOR CONSOLE", fill=False)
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
        cap = f"{g.captcha.index}/{len(g.captcha.questions)}" + (" KEY IN" if g.captcha.key_on else "")
        lines.append(f"ANSWERS  PW {g.password.answer}  RADIO {g.radio.answer}  CAPTCHA {cap}")
        if g.phase == Phase.STANDBY:   # pre-flight check before a session
            occ = g.hw.slots_occupied()
            bays = "EMPTY" if not any(occ) else "OCCUPIED " + ",".join(str(i + 1) for i, o in enumerate(occ) if o)
            dnp = "OK" if now - g.last_dnp_test < 10 else "PRESS TO TEST"
            faults = [m.name for m in g.bus_modules if not m.online or m.reported == "FAULT"]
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
        r.t(surf, "[ESC] CLOSE", (rect.right - 16, rect.bottom - 30), 18, th.dim, "topright", glow=False)
