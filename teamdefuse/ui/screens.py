"""Draws every game screen onto the logical (960x540) surface, as a retro operator terminal.

Page-based: each situation (access control, signal decryption, identity verification,
self-destruct, manual override, ...) is a page that clears the screen and types itself in,
character by character. Events append a few typed lines to the current page. A pinned
header (two centred lines) and a live status line (cartridges + countdown) sit at the top;
the input prompt appears under the text once typing has finished.

No on-screen commentary (the AI is heard, not read) and no solving help: that is all in the
operator manual. Wording lives in flavour.py.
"""
from __future__ import annotations

import random

import pygame

from ..game import Game, ModState, Phase, SimonState
from .flavour import Flavour
from .terminal import Line, Terminal
from .theme import BUTTON_COLOURS, Theme

W, H = 960, 540
FONT = 28          # all terminal text
LINE = 30          # line pitch
X0 = 56            # left margin
Y0 = 22            # top margin
ROWS = (H - Y0 - 12) // LINE
BIG = 120          # finale countdown


def fmt_time(sec: float) -> str:
    neg = sec < 0
    sec = abs(int(sec))
    s = f"{sec // 60:02d}:{sec % 60:02d}"
    return "+" + s if neg else s


class Renderer:
    def __init__(self, cfg, theme: Theme) -> None:
        self.cfg = cfg
        self.th = theme
        self.rng = random.Random()
        self.corp = str(cfg.get_path("branding.corp", ""))
        self.ai = str(cfg.get_path("branding.ai_name", "AI"))
        self.timer_visible = bool(cfg.get_path("timer.visible", True)) and bool(cfg.get_path("timer.enabled", True))
        self.mono = bool(cfg.get_path("branding.monochrome", True))
        self.term = Terminal(wrap=lambda s: theme.wrap(s, FONT, W - 2 * X0))
        self.fx = Flavour(cfg, self.term, self.rng)
        self.frame = 0
        self.key: str | None = None
        self.last_now = 0.0
        self.next_alarm = 0.0

    # ------------------------------------------------------------------ primitives
    def t(self, surf, s, pos, size=FONT, colour=None, anchor="topleft", glow=True, face="vt"):
        img = self.th.text(s, size, colour or self.th.fg, glow, face)
        r = img.get_rect(**{anchor: pos})
        surf.blit(img, r)
        return r

    def box(self, surf, rect, colour=None, title: str = "", fill=True):
        """Plain frame for the facilitator console and simulator help overlays."""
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
        if self.mono and style in ("warn", "alert"):
            style = "hi"                      # single-phosphor look: emphasis by brightness
        return self.th.c.get(style, self.th.fg)

    def blink(self, now: float, rate: float = 1.0) -> bool:
        return (now * rate) % 1.0 < 0.55

    def cursor(self, surf, x: int, y: int, now: float) -> None:
        if self.blink(now, 1.8):
            pygame.draw.rect(surf, self.th.hi, (x + 2, y + 3, 14, FONT - 4))

    # ----------------------------------------------------------------------- frame
    def draw(self, surf: pygame.Surface, game: Game, audio, now: float, crt=None) -> float:
        """Draw one frame. Returns the glitch amount for the CRT pass."""
        self.frame += 1
        dt = min(0.25, max(0.0, now - self.last_now)) if self.last_now else 0.0
        self.last_now = now
        for kind, data in game.take_feed():
            self.on_event(game, kind, data)
        key = self.page_key(game)
        if key != self.key:
            self.open_page(game, key)
        if key == "simon" and not self.term.busy and now >= self.next_alarm:
            self.fx.simon_alarm()
            self.next_alarm = now + self.rng.uniform(2.5, 5.0)
        self.term.update(dt)

        surf.fill(self.th.bg)
        glitch = [0.02, 0.1, 0.3][min(game.tier, 2)]
        if game.phase == Phase.BOOT:
            self.draw_boot(surf, game, now)
            return glitch
        self.draw_page(surf, game, now)
        if game.paused:
            self.inverse_bar(surf, "TRANSMISSION SUSPENDED", H // 2 - 15)
        if key == "simon":
            glitch = max(glitch, 0.2)
        elif game.phase == Phase.WIN:
            glitch = 0.0
        elif game.phase == Phase.LOSE:
            age = now - game.phase_since
            if crt is not None and age < 3.0:
                crt.static(surf, 1.0 - age / 3.5, self.frame)
            glitch = 1.0 if age < 3 else 0.15
        return glitch

    # ------------------------------------------------------------------- pages
    def page_key(self, game: Game) -> str | None:
        ph = game.phase
        if ph == Phase.BOOT:
            return None
        if ph in (Phase.STANDBY, Phase.INTRO):
            return ph.value.lower()
        if ph in (Phase.WIN, Phase.LOSE):
            return ph.value.lower()
        if game.simon == SimonState.ACTIVE:
            return "simon"
        if ph == Phase.FINALE:
            return "finale"
        radio = game.modules.get("RADIO")
        radio_live = radio is not None and radio.state == ModState.ACTIVE
        captcha_live = game.modules["CAPTCHA"].state == ModState.ACTIVE and game.captcha.key_on
        if captcha_live and (game.focus == "CAPTCHA" or not radio_live) and game.captcha.current is not None:
            return f"captcha:{game.captcha.index}"
        if radio_live:
            return "radio"
        if game.modules["PASSWORD"].state == ModState.ACTIVE:
            return "password"
        return "idle"

    def open_page(self, game: Game, key: str | None) -> None:
        self.key = key
        self.term.open_page(lambda: self.build_page(game, key))

    def build_page(self, game: Game, key: str | None) -> None:
        fx = self.fx
        if key == "standby":
            fx.page_standby()
        elif key == "intro":
            fx.page_intro()
        elif key == "password":
            fx.page_password(game.password.prompt)
        elif key == "radio":
            fx.page_radio(game.radio.prompt)
        elif key and key.startswith("captcha"):
            fx.page_captcha(game)
        elif key == "idle":
            fx.page_idle()
        elif key == "simon":
            fx.page_simon()
        elif key == "finale":
            fx.page_finale()
        elif key in ("win", "lose"):
            fx.page_end(game, key == "win")

    def on_event(self, game: Game, kind: str, d: dict) -> None:
        fx = self.fx
        if kind == "solved" and d["module"] != "WIRES":
            fx.solved(d["module"], d.get("attempt", ""), d["cartridge"])
        elif kind == "denied":
            fx.denied(d.get("attempt", ""), d["banner"])
        elif kind == "activated" and d["module"] == "CAPTCHA":
            fx.key_inserted()
        elif kind == "captcha":
            fx.captcha(d["result"], d.get("button", ""), d.get("option", ""), d["reveal"])
        elif kind == "strike":
            m = game.modules.get(d["source"])
            fx.strike(m.label if m else d["source"], d["penalty"])
        elif kind == "cartridge":
            fx.cartridge(d["slot"], d["n"], d["total"])
        elif kind == "simon_end":
            fx.simon_end()
        elif kind == "time":
            fx.time_warning(d["mark"])
        elif kind == "overtime":
            fx.overtime()
        elif kind == "resumed":
            fx.resumed()

    # ------------------------------------------------------------------- drawing
    def draw_line(self, surf, ln: Line, y: int, now: float) -> pygame.Rect | None:
        if ln.blink and not self.blink(now, 1.2):
            return None
        th = self.th
        if ln.inverse:
            img = th.text(f" {ln.text} ", FONT, th.bg, False)
            r = img.get_rect(midtop=(W // 2, y)) if ln.center else img.get_rect(topleft=(X0, y))
            surf.fill(self.col(ln.style), r.inflate(8, 0))
            surf.blit(img, r)
            return r
        c = self.col(ln.style)
        if ln.swatch:  # CAPTCHA answer: button colour, then the option
            surf.fill(BUTTON_COLOURS.get(ln.swatch.upper(), th.fg), (X0 + 4, y + 5, 20, 20))
            return self.t(surf, ln.text, (X0 + 40, y), FONT, c)
        if ln.center:
            return self.t(surf, ln.text, (W // 2, y), FONT, c, "midtop")
        return self.t(surf, ln.text, (X0, y), FONT, c)

    def inverse_bar(self, surf, text: str, y: int) -> None:
        img = self.th.text(f"  {text}  ", FONT, self.th.bg, False)
        r = img.get_rect(midtop=(W // 2, y))
        surf.fill(self.th.hi, r)
        surf.blit(img, r)

    def draw_page(self, surf, game: Game, now: float) -> None:
        big = self.key == "finale" and self.timer_visible
        head, body = self.term.visible(ROWS - (4 if big else 1))
        y = Y0
        for ln in head:
            self.draw_line(surf, ln, y, now)
            y += LINE
        if self.key != "standby" and self.term.has_header():
            self.status_line(surf, game, Y0 + 2 * LINE, now)
        last = None
        for ln in body:
            last = (self.draw_line(surf, ln, y, now), y)
            y += LINE
        if self.term.partial is not None:
            if last and last[0] is not None:
                self.cursor(surf, last[0].right, last[1], now)
            return
        if self.term.busy:
            return
        self.draw_prompt(surf, game, y, now)

    def draw_prompt(self, surf, game: Game, y: int, now: float) -> None:
        key = self.key or ""
        if key in ("intro", "simon", "win", "lose"):
            return
        if key == "finale":
            if self.timer_visible:
                rem = max(0.0, game.remaining)
                if rem >= 60 or self.blink(now, 2):
                    self.t(surf, fmt_time(rem), (W // 2, y + 10), BIG, self.th.hi, "midtop")
            return
        text = "> "
        entry = game.radio if key == "radio" else game.password if key == "password" else None
        if entry is not None:
            if now < entry.denied_until:
                return
            text += entry.buffer
        r = self.t(surf, text, (X0, y), FONT, self.th.hi)
        self.cursor(surf, r.right, y, now)

    def status_line(self, surf, game: Game, y: int, now: float) -> None:
        th = self.th
        x = self.t(surf, "CARTRIDGES SEATED:", (X0, y), FONT, th.fg).right + 10
        for i in range(game.slot_count):
            r = pygame.Rect(x, y + 6, 18, 18)
            if game.slot_locked[i]:
                surf.fill(th.hi, r)
            else:
                pygame.draw.rect(surf, th.warn if game.slots[i] and not self.mono else th.dim, r, 2)
            x += 30
        if not self.timer_visible:
            return
        rem = game.remaining
        label = f"T-PLUS {fmt_time(-rem)}" if rem < 0 and game.on_zero == "overtime" else \
            f"T-MINUS {fmt_time(max(0, rem))}"
        if rem < 300 and self.blink(now, 1.2):
            img = th.text(f" {label} ", FONT, th.bg, False)
            r = img.get_rect(topright=(W - X0, y))
            surf.fill(th.hi, r)
            surf.blit(img, r)
        else:
            self.t(surf, label, (W - X0, y), FONT, th.hi, "topright")

    # ----------------------------------------------------------------------- boot
    def draw_boot(self, surf, game: Game, now: float):
        age = now - game.phase_since
        th = self.th
        lines: list[tuple[float, str, str | None]] = [
            (0.0, f"{self.corp} BIOS REV 4.11", None),
            (0.4, f"MEMORY TEST {min(65536, int(age * 30000)):>6}K", "OK" if age > 2.2 else None),
            (1.4, "PHOSPHOR CALIBRATION", "OK" if age > 1.8 else None),
            (2.0, f"LOADING {self.ai}", "OK" if age > 3.0 else None),
            (2.6, "CARTRIDGE BAY ACTUATORS", "OK" if age > 3.2 else None),
            (3.2, "SUBSYSTEM LINKS:", None),
        ]
        y = Y0
        for at, text, status in lines:
            if age < at:
                break
            # type each line in as it appears
            shown = text[: int((age - at) * 60)]
            self.t(surf, shown, (X0, y), FONT, th.fg)
            if status:
                self.t(surf, status, (W - X0, y), FONT, th.hi, "topright")
            y += LINE
        if age >= 3.4:
            spin = "|/-\\"[int(now * 8) % 4]
            for m in game.bus_modules:
                self.t(surf, f"  {m.name}", (X0, y), FONT, th.dim)
                if m.online:
                    status = "LINKED"
                elif age > game.boot_timeout - 2:
                    status = "NO CARRIER"
                else:
                    status = spin
                self.t(surf, status, (W - X0, y), FONT, th.hi, "topright")
                y += LINE
        self.cursor(surf, X0, y, now)
