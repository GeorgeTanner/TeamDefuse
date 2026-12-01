"""Draws every game screen onto the logical (960x540) surface.

The look is a retro operator terminal: a status bar with the countdown, one scrolling
terminal filling the screen, the current input prompt at its foot, and the cartridge bays in
a footer. No on-screen commentary (the AI is heard, not read) and no solving help: that is
all in the operator manual. When something happens, the terminal prints a burst of system
output (see flavour.py).
"""
from __future__ import annotations

import math
import random

import pygame

from ..game import Game, ModState, Phase, SimonState
from .flavour import Flavour
from .terminal import Terminal
from .theme import BUTTON_COLOURS, Theme

W, H = 960, 540
GLYPHS = "#%&@$*!?/\\<>=+~^"
FONT = 22          # terminal text size
LINE = 21          # terminal line pitch
X0 = 14            # left margin
TOP = 34           # below the status bar
FOOT = 26          # footer height
INPUT = 34         # size of the line being typed


def fmt_time(sec: float) -> str:
    neg = sec < 0
    sec = abs(int(sec))
    s = f"{sec // 60:02d}:{sec % 60:02d}"
    return "+" + s if neg else s


class PromptLine:
    """One line of the prompt block under the scrollback."""

    def __init__(self, text: str, colour, height: int, size: int = FONT, kind: str = "text",
                 cursor: bool = False) -> None:
        self.text, self.colour, self.height, self.size = text, colour, height, size
        self.kind, self.cursor = kind, cursor     # kind: text | big | options


class Renderer:
    def __init__(self, cfg, theme: Theme) -> None:
        self.cfg = cfg
        self.th = theme
        self.rng = random.Random()
        self.corp = str(cfg.get_path("branding.corp", ""))
        self.ai = str(cfg.get_path("branding.ai_name", "AI"))
        self.unit = str(cfg.get_path("branding.unit_name", ""))
        self.timer_visible = bool(cfg.get_path("timer.visible", True)) and bool(cfg.get_path("timer.enabled", True))
        self.ambient = bool(cfg.get_path("display.ambient_log", True))
        self.term = Terminal()
        self.fx = Flavour(self.corp, self.ai, self.unit, self.rng)
        self.frame = 0
        self.last_phase: Phase | None = None
        self.last_now = 0.0
        self.next_noise = 0.0

    # ------------------------------------------------------------------ primitives
    def t(self, surf, s, pos, size=FONT, colour=None, anchor="topleft", glow=True, face="vt"):
        img = self.th.text(s, size, colour or self.th.fg, glow, face)
        r = img.get_rect(**{anchor: pos})
        surf.blit(img, r)
        return r

    def box(self, surf, rect, colour=None, title: str = "", fill=True):
        """Plain terminal frame (used by the facilitator console and simulator help)."""
        rect = pygame.Rect(rect)
        c = colour or self.th.dim
        if fill:
            surf.fill(self.th.panel, rect)
        pygame.draw.rect(surf, c, rect, 1)
        if title:
            img = self.th.text(f" {title} ", 18, c if colour else self.th.fg, False)
            bg = pygame.Rect(rect.left + 14, rect.top - img.get_height() // 2, img.get_width(), img.get_height())
            surf.fill(self.th.bg, bg)
            surf.blit(img, bg)

    def col(self, style: str):
        return self.th.c.get(style, self.th.fg)

    def corrupt(self, s: str, amount: float) -> str:
        if amount <= 0:
            return s
        return "".join(self.rng.choice(GLYPHS) if c != " " and self.rng.random() < amount else c for c in s)

    def blink(self, now: float, rate: float = 1.0) -> bool:
        return (now * rate) % 1.0 < 0.55

    def cursor(self, surf, x: int, y: int, now: float, colour=None, h: int = 18) -> None:
        if self.blink(now, 1.6):
            pygame.draw.rect(surf, colour or self.th.fg, (x + 3, y + 3, max(8, h // 2), h))

    # ----------------------------------------------------------------------- frame
    def draw(self, surf: pygame.Surface, game: Game, audio, now: float, crt=None) -> float:
        """Draw one frame. Returns the glitch amount for the CRT pass."""
        self.frame += 1
        dt = min(0.25, max(0.0, now - self.last_now)) if self.last_now else 0.0
        self.last_now = now
        self.on_phase(game)
        for kind, data in game.take_feed():
            self.on_event(game, kind, data)
        self.tick_ambient(game, now)
        self.term.update(dt)

        ph = game.phase
        simon = game.simon == SimonState.ACTIVE and ph in (Phase.RUNNING, Phase.FINALE)
        if simon:  # the whole terminal runs red, with a slow pulse
            k = 0.08 + 0.05 * (0.5 + 0.5 * math.sin(now * 4))
            surf.fill(tuple(int(c * k) for c in self.th.alert))
        else:
            surf.fill(self.th.bg)

        glitch = [0.03, 0.12, 0.35][min(game.tier, 2)]
        if ph == Phase.BOOT:
            self.draw_boot(surf, game, now)
        elif ph == Phase.STANDBY:
            self.draw_standby(surf, game, now)
        else:
            self.draw_terminal(surf, game, now, simon)
            if game.paused:
                self.draw_paused(surf)
            if simon:
                glitch = max(glitch, 0.25)
            if ph == Phase.WIN:
                glitch = 0.0
            elif ph == Phase.LOSE:
                age = now - game.phase_since
                if crt is not None and age < 3.0:
                    crt.static(surf, 1.0 - age / 3.5, self.frame)
                glitch = 1.0 if age < 3 else 0.2
        return glitch

    # ------------------------------------------------------------------- events
    def on_phase(self, game: Game) -> None:
        if game.phase == self.last_phase:
            return
        old, self.last_phase = self.last_phase, game.phase
        if game.phase == Phase.STANDBY:
            self.term.clear(now=True)
        elif game.phase == Phase.INTRO:
            self.term.clear(now=True)
            self.term.run(self.fx.boot_into_game())
        elif game.phase in (Phase.RUNNING, Phase.FINALE) and old in (None, Phase.STANDBY):
            self.term.clear(now=True)      # display started mid-game (resume after restart)

    def on_event(self, game: Game, kind: str, d: dict) -> None:
        fx, run = self.fx, self.term.run
        if kind == "solved":
            run(fx.solved(d["module"], d["label"], d["cartridge"]))
        elif kind == "denied":
            run(fx.denied(d["banner"], d["attempts"]))
        elif kind == "activated" and d["module"] == "CAPTCHA":
            run(fx.key_inserted())
        elif kind == "captcha":
            run(fx.captcha(d["result"], d["reveal"]))
        elif kind == "strike":
            m = game.modules.get(d["source"])
            run(fx.strike(m.label if m else d["source"], d["penalty"]))
        elif kind == "cartridge":
            run(fx.cartridge(d["slot"], d["n"], d["total"]))
        elif kind == "simon_start":
            run(fx.simon_start())
        elif kind == "simon_end":
            run(fx.simon_end())
        elif kind == "finale":
            run(fx.finale())
        elif kind == "time":
            run(fx.time_warning(d["mark"]))
        elif kind == "overtime":
            run(fx.overtime())
        elif kind == "end":
            run(fx.end(d["win"], d["reason"], game))
        elif kind == "resumed":
            run(fx.resumed())

    def tick_ambient(self, game: Game, now: float) -> None:
        """Quiet background system log while the game runs; alarm chatter during Simon."""
        if game.phase not in (Phase.RUNNING, Phase.FINALE) or game.paused or self.term.busy:
            return
        if now < self.next_noise:
            return
        if game.simon == SimonState.ACTIVE:
            self.term.queue.append(self.fx.simon_noise())
            self.next_noise = now + self.rng.uniform(0.6, 1.6)
        elif self.ambient:
            self.term.queue.append(self.fx.noise(game.tier))
            self.next_noise = now + self.rng.uniform(5, 15) / (1 + game.tier)

    # ----------------------------------------------------------------------- boot
    def draw_boot(self, surf, game: Game, now: float):
        age = now - game.phase_since
        th = self.th
        lines: list[tuple[float, str, str | None]] = [
            (0.0, f"{self.corp} BIOS REV 4.11", None),
            (0.3, "COPYRIGHT 2179  ALL RIGHTS RESERVED", None),
            (0.8, f"MEMORY TEST ... {min(65536, int(age * 30000)):>6}K", "OK" if age > 2.2 else None),
            (1.4, "PHOSPHOR CALIBRATION", "OK" if age > 1.8 else None),
            (2.0, f"LOADING {self.ai} CUSTODIAL INTELLIGENCE", "OK" if age > 3.0 else None),
            (2.6, "CARTRIDGE BAY ACTUATORS", "OK" if age > 3.2 else None),
            (3.2, "ESTABLISHING SUBSYSTEM LINKS:", None),
        ]
        y = 24
        for at, text, status in lines:
            if age < at:
                break
            self.t(surf, text, (X0 + 16, y), FONT, th.fg)
            if status:
                self.t(surf, f"[ {status} ]", (620, y), FONT, th.hi)
            y += LINE + 4
        if age >= 3.4:
            spin = "|/-\\"[int(now * 8) % 4]
            for m in game.bus_modules:
                self.t(surf, f"  {m.name.lower():<12} {'.' * 24}", (X0 + 16, y), FONT, th.dim)
                if m.online:
                    self.t(surf, "[ LINKED ]", (620, y), FONT, th.hi)
                elif age > game.boot_timeout - 2:
                    self.t(surf, "[ NO CARRIER ]", (620, y), FONT, th.alert)
                else:
                    self.t(surf, f"[  {spin}  ]", (620, y), FONT, th.warn)
                y += LINE + 4
        self.cursor(surf, X0 + 14, y, now)

    # -------------------------------------------------------------------- standby
    def draw_standby(self, surf, game: Game, now: float):
        th = self.th
        y = 24
        for text, c in ((f"{self.corp}  ::  {self.ai} OS 4.11", th.hi), (f"UNIT    {self.unit}", th.fg),
                        ("STATUS  SECURE", th.fg), ("", th.fg)):
            self.t(surf, text, (X0 + 16, y), FONT, c)
            y += LINE + 4
        r = self.t(surf, "> AWAITING AUTHORISATION", (X0 + 16, y), FONT, th.fg)
        self.cursor(surf, r.right, y, now)

        # Pre-flight check for the facilitator, dim at the foot of the screen
        y = H - 150
        self.t(surf, "-- PRE-FLIGHT " + "-" * 70, (X0 + 16, y), 20, th.faint, glow=False)
        y += 26
        rows = []
        for m in game.bus_modules:
            if not m.online:
                rows.append((m.name.lower(), "NO CARRIER", th.alert))
            elif m.reported == "FAULT":
                rows.append((m.name.lower(), "CHECK BOARD", th.alert))
            else:
                rows.append((m.name.lower(), "LINKED", th.dim))
        occ = game.hw.slots_occupied()
        rows.append(("bays", "EMPTY" if not any(occ) else
                     "OCCUPIED " + ",".join(str(i + 1) for i, o in enumerate(occ) if o),
                     th.dim if not any(occ) else th.alert))
        tested = now - game.last_dnp_test < 5
        rows.append(("do-not-push", "SIGNAL OK" if tested else "PRESS TO TEST", th.hi if tested else th.faint))
        for i, (name, status, c) in enumerate(rows):
            cx = X0 + 16 + (i % 2) * 440
            cy = y + (i // 2) * 22
            self.t(surf, f"{name:<14}{'.' * 10} {status}", (cx, cy), 20, c, glow=False)
        self.t(surf, "CTRL+SHIFT+M  CONSOLE", (W - 12, H - 8), 16, th.faint, "bottomright", glow=False)

    # ------------------------------------------------------------------- terminal
    def draw_terminal(self, surf, game: Game, now: float, simon: bool):
        th = self.th
        self.status_bar(surf, game, now, simon)
        self.footer(surf, game)
        prompt = self.prompt_block(game, now, simon)
        area_bottom = H - FOOT - 6 - sum(p.height for p in prompt)
        n = max(1, (area_bottom - TOP - 4) // LINE)

        lines = self.term.visible(n)
        y = area_bottom - len(lines) * LINE
        for ln in lines:
            c = th.alert if simon and ln.style in ("fg", "hi", "dim") else self.col(ln.style)
            self.t(surf, ln.text, (X0, y), FONT, c)
            y += LINE
        if self.term.partial is not None and lines:
            w = th.font(FONT).size(lines[-1].text)[0]
            self.cursor(surf, X0 + w, y - LINE, now, th.hi)

        y = area_bottom
        for p in prompt:
            if p.kind == "options":
                self.captcha_options(surf, game, y)
            elif p.kind == "big":
                self.t(surf, p.text, (W // 2, y + p.height // 2), p.size, p.colour, "center")
            else:
                r = self.t(surf, p.text, (X0, y), p.size, p.colour)
                if p.cursor:
                    self.cursor(surf, r.right, y + 4, now, p.colour, p.size - 10)
            y += p.height

    def status_bar(self, surf, game: Game, now: float, simon: bool):
        th = self.th
        alert = simon or game.phase == Phase.LOSE
        c = th.alert if alert else th.fg
        surf.fill(th.panel, (0, 0, W, 28))
        pygame.draw.line(surf, th.alert if alert else th.dim, (0, 28), (W, 28))
        amt = [0.0, 0.03, 0.1][min(game.tier, 2)] if self.rng.random() < 0.3 else 0.0
        self.t(surf, f"{self.corp} :: {self.corrupt(self.ai, amt)} OS 4.11", (X0, 3), FONT, c)
        if not self.timer_visible:
            return
        rem = game.remaining
        if rem < 0 and game.on_zero == "overtime":
            label = f" T-PLUS {fmt_time(-rem)} "
        else:
            label = f" T-MINUS {fmt_time(max(0, rem))} "
        urgent = rem < 300
        if urgent and self.blink(now, 1.5):
            img = th.text(label, 26, th.bg, False)
            r = img.get_rect(topright=(W - 6, 1))
            surf.fill(th.alert, r)
        else:
            img = th.text(label, 26, th.alert if urgent else th.hi, False)
            r = img.get_rect(topright=(W - 6, 1))
        surf.blit(img, r)

    def footer(self, surf, game: Game):
        th = self.th
        y = H - FOOT
        pygame.draw.line(surf, th.faint, (0, y), (W, y))
        x = self.t(surf, "CARTRIDGE BAYS", (X0, y + 4), 20, th.dim, glow=False).right + 14
        for i in range(game.slot_count):
            if game.slot_locked[i]:
                text, c = f"[{i + 1}:LOCKED]", th.hi
            elif game.slots[i]:
                text, c = f"[{i + 1}:SEATING]", th.warn
            else:
                text, c = f"[{i + 1}:------]", th.faint
            x = self.t(surf, text, (x, y + 4), 20, c, glow=False).right + 10
        self.t(surf, f"SESSION {fmt_time(game.t)}", (W - X0, y + 4), 20, th.faint, "topright", glow=False)

    def prompt_block(self, game: Game, now: float, simon: bool) -> list[PromptLine]:
        th = self.th
        ph = game.phase
        rule = PromptLine("-" * 110, th.faint, LINE)
        if ph in (Phase.WIN, Phase.LOSE, Phase.INTRO):
            return []
        if simon:
            text = "SELF-DESTRUCT SEQUENCE ENGAGED" if self.blink(now, 1.2) else ""
            return [PromptLine("-" * 110, th.alert, LINE), PromptLine(text, th.alert, 56, 44, "big")]
        if ph == Phase.FINALE:
            if self.timer_visible:
                rem = game.remaining
                return [rule, PromptLine(fmt_time(max(0, rem)), th.alert if rem < 300 else th.warn, 124, 120, "big")]
            return [rule, PromptLine("MANUAL OVERRIDE", th.warn, 60, 48, "big")]

        radio = game.modules.get("RADIO")
        radio_live = radio is not None and radio.state == ModState.ACTIVE
        captcha_live = game.modules["CAPTCHA"].state == ModState.ACTIVE and game.captcha.key_on
        if captcha_live and (game.focus == "CAPTCHA" or not radio_live) and game.captcha.current is not None:
            out = [rule]
            for ln in th.wrap(f"IDENT> {game.captcha.current.text}", FONT, W - 2 * X0):
                out.append(PromptLine(ln, th.hi, LINE + 2))
            out.append(PromptLine("", th.fg, 2 * (LINE + 6), kind="options"))
            if game.captcha.revealed:
                out.append(PromptLine("FRAGMENTS> " + "   ".join(game.captcha.revealed), th.warn, LINE))
            return out

        if radio_live:
            entry, tag = game.radio, "SIGDEC"
        elif game.modules["PASSWORD"].state == ModState.ACTIVE:
            entry, tag = game.password, "AUTH"
        else:
            return [rule, PromptLine("> ", th.fg, 42, INPUT, cursor=True)]
        out = [rule, PromptLine(f"{tag}> {entry.prompt}", th.fg, LINE + 4)]
        if now < entry.denied_until:
            out.append(PromptLine(f"{tag}> " + ("DENIED" if self.blink(now, 3) else ""), th.alert, 42, INPUT))
        else:
            out.append(PromptLine(f"{tag}> {entry.buffer}", th.hi, 42, INPUT, cursor=True))
        return out

    def captcha_options(self, surf, game: Game, y: int) -> None:
        th = self.th
        q = game.captcha.current
        if q is None:
            return
        colw = (W - 2 * X0) // 2
        for i, opt in enumerate(q.options):
            cx = X0 + 40 + (i % 2) * colw
            cy = y + (i // 2) * (LINE + 6)
            name = game.captcha.buttons[i] if i < len(game.captcha.buttons) else "?"
            surf.fill(BUTTON_COLOURS.get(name.upper(), th.fg), (cx, cy + 3, 16, 16))
            self.t(surf, opt, (cx + 26, cy), FONT, th.fg)

    def draw_paused(self, surf):
        th = self.th
        r = pygame.Rect(W // 2 - 220, H // 2 - 30, 440, 60)
        surf.fill(th.bg, r)
        pygame.draw.rect(surf, th.warn, r, 1)
        self.t(surf, "TRANSMISSION SUSPENDED", r.center, 30, th.warn, "center")
