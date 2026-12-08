"""Draws every game screen as a retro operator terminal.

Layout is designed on a 960x540 grid (W, H, FONT, LINE... below) but everything is drawn at
the screen's native resolution: coordinates are scaled by `self.s` (2.0 on a 1080p
monitor) and text is rendered antialiased at that size, so it is crisp, not pixel-doubled.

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

W, H = 960, 540     # layout grid; the real surface is W*s x H*s
FONT = 28          # all terminal text
LINE = 30          # line pitch
X0 = 56            # left margin
TIMER = 84         # countdown size: alone in a band across the top of every page
BAND = 112         # height of that band (layout units)
Y0 = BAND + 10     # terminal text starts under the band
ROWS = (H - Y0 - 12) // LINE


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
        self.timer_visible = bool(cfg.get_path("timer.visible", True)) and bool(cfg.get_path("timer.enabled", True))
        self.mono = bool(cfg.get_path("branding.monochrome", True))
        self.term = Terminal(wrap=lambda s: theme.wrap(s, FONT, W - 2 * X0))
        self.fx = Flavour(cfg, self.term, self.rng)
        self.frame = 0
        self.key: str | None = None
        self.last_now = 0.0
        self.next_alarm = 0.0
        self.s = theme.scale

    # ------------------------------------------------------------------ primitives
    # All take layout-grid coordinates and draw at native resolution.
    def P(self, v: float) -> int:
        return int(round(v * self.s))

    def R(self, rect) -> pygame.Rect:
        r = pygame.Rect(rect)
        return pygame.Rect(self.P(r.x), self.P(r.y), self.P(r.w), self.P(r.h))

    def L(self, r: pygame.Rect) -> pygame.Rect:
        """Native rect back to layout units."""
        return pygame.Rect(int(r.x / self.s), int(r.y / self.s), int(r.w / self.s), int(r.h / self.s))

    def t(self, surf, s, pos, size=FONT, colour=None, anchor="topleft", glow=True, face="vt"):
        img = self.th.text(s, size, colour or self.th.fg, glow, face)
        r = img.get_rect(**{anchor: (self.P(pos[0]), self.P(pos[1]))})
        surf.blit(img, r)
        return self.L(r)

    def fill(self, surf, colour, rect) -> None:
        surf.fill(colour, self.R(rect))

    def outline(self, surf, colour, rect, width: int = 1) -> None:
        pygame.draw.rect(surf, colour, self.R(rect), max(1, self.P(width)))

    def hline(self, surf, colour, x0, x1, y) -> None:
        pygame.draw.line(surf, colour, (self.P(x0), self.P(y)), (self.P(x1), self.P(y)), max(1, self.P(1)))

    def shade(self, surf, rect, alpha: int = 225) -> None:
        r = self.R(rect)
        sh = pygame.Surface(r.size, pygame.SRCALPHA)
        sh.fill((0, 0, 0, alpha))
        surf.blit(sh, r)

    def box(self, surf, rect, colour=None, title: str = "", fill=True):
        """Plain frame for the facilitator console and simulator help overlays."""
        rect = pygame.Rect(rect)
        c = colour or self.th.dim
        if fill:
            self.fill(surf, self.th.panel, rect)
        self.outline(surf, c, rect)
        if title:
            img = self.th.text(f" {title} ", 18, c if colour else self.th.fg, False)
            bg = img.get_rect(midleft=(self.P(rect.left + 14), self.P(rect.top)))
            surf.fill(self.th.bg, bg)
            surf.blit(img, bg)

    def inverse_text(self, surf, text: str, pos, colour, anchor="midtop", size=FONT, pad=4) -> pygame.Rect:
        """Dark text on a lit bar (inverse video)."""
        img = self.th.text(text, size, self.th.bg, False)
        r = img.get_rect(**{anchor: (self.P(pos[0]), self.P(pos[1]))})
        surf.fill(colour, r.inflate(self.P(pad * 2), self.P(2)))
        surf.blit(img, r)
        return self.L(r)

    def col(self, style: str):
        if self.mono and style in ("warn", "alert"):
            style = "hi"                      # single-phosphor look: emphasis by brightness
        return self.th.c.get(style, self.th.fg)

    def blink(self, now: float, rate: float = 1.0) -> bool:
        return (now * rate) % 1.0 < 0.55

    def cursor(self, surf, x: int, y: int, now: float) -> None:
        if self.blink(now, 1.8):
            self.fill(surf, self.th.hi, (x + 3, y + 3, 13, FONT - 5))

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
        self.draw_timer(surf, game, now)
        self.draw_page(surf, game, now)
        if game.paused:
            self.inverse_text(surf, "  TRANSMISSION SUSPENDED  ", (W // 2, H // 2 - 15), self.th.hi)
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
            if ln.center:
                return self.inverse_text(surf, f" {ln.text} ", (W // 2, y), self.col(ln.style))
            return self.inverse_text(surf, f" {ln.text} ", (X0, y), self.col(ln.style), "topleft")
        c = self.col(ln.style)
        if ln.swatch:  # CAPTCHA answer: button colour, then the option
            self.fill(surf, BUTTON_COLOURS.get(ln.swatch.upper(), th.fg), (X0 + 4, y + 6, 20, 20))
            return self.t(surf, ln.text, (X0 + 40, y), FONT, c)
        if ln.center:
            return self.t(surf, ln.text, (W // 2, y), FONT, c, "midtop")
        return self.t(surf, ln.text, (X0, y), FONT, c)

    def draw_page(self, surf, game: Game, now: float) -> None:
        no_prompt = self.key in ("intro", "simon", "win", "lose")
        head, body = self.term.visible(ROWS if no_prompt else ROWS - 1)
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
        text = "> "
        entry = game.radio if key == "radio" else game.password if key == "password" else None
        if entry is not None:
            if now < entry.denied_until:
                return
            text += entry.buffer
        r = self.t(surf, text, (X0, y), FONT, self.th.hi)
        self.cursor(surf, r.right, y, now)

    def status_line(self, surf, game: Game, y: int, now: float) -> None:
        """>> CARTRIDGES SEATED [#][#][ ]  (live, on the row reserved in the page header)"""
        th = self.th
        x = self.t(surf, ">> CARTRIDGES SEATED", (X0, y), FONT, th.fg).right + 14
        for i in range(game.slot_count):
            r = (x, y + 6, 18, 18)
            if game.slot_locked[i]:
                self.fill(surf, th.hi, r)
            else:
                self.outline(surf, th.warn if game.slots[i] and not self.mono else th.dim, r, 2)
            x += 30

    def draw_timer(self, surf, game: Game, now: float) -> None:
        """The countdown, large and alone, centred across the top of every page."""
        if not self.timer_visible:
            return
        th = self.th
        if game.phase == Phase.STANDBY:
            rem, live = game.duration, False          # armed but not counting yet
        else:
            rem, live = game.remaining, game.phase in (Phase.RUNNING, Phase.FINALE)
        # Counts down to 00:00; with timer.on_zero = "overtime" it then counts up as +MM:SS.
        label = fmt_time(rem) if rem < 0 and game.on_zero == "overtime" else fmt_time(max(0.0, rem))
        y = (BAND - TIMER) // 2 + 4
        if live and 0 < rem < 300:                     # last five minutes: inverse, blinking
            if self.blink(now, 1.2):
                self.inverse_text(surf, f" {label} ", (W // 2, y), th.hi, "midtop", TIMER, pad=10)
            else:
                self.t(surf, label, (W // 2, y), TIMER, th.hi, "midtop")
        else:
            self.t(surf, label, (W // 2, y), TIMER, th.hi if live else th.dim, "midtop")
        self.hline(surf, th.faint, X0, W - X0, BAND)

    # ----------------------------------------------------------------------- boot
    def draw_boot(self, surf, game: Game, now: float):
        age = now - game.phase_since
        th = self.th
        lines: list[tuple[float, str, str | None]] = [
            (0.0, "BIOS REV 4.11", None),
            (0.4, f"MEMORY TEST {min(65536, int(age * 30000)):>6}K", "OK" if age > 2.2 else None),
            (1.4, "PHOSPHOR CALIBRATION", "OK" if age > 1.8 else None),
            (2.0, "LOADING CORE", "OK" if age > 3.0 else None),
            (2.6, "CARTRIDGE BAY ACTUATORS", "OK" if age > 3.2 else None),
            (3.2, "SUBSYSTEM LINKS:", None),
        ]
        y = 22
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
