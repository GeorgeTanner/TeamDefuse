"""Draws every game screen: the original boxed CRT layout.

Laid out on a 960x540 grid but drawn at the monitor's native resolution: every coordinate
goes through the scaling helpers below and text is rendered antialiased, so it is crisp.

Screen rules carried over from the design notes:
  * the header reads TEAMDEFUSE // <team or company name> (set before the session);
  * no AI text on screen (the AI is heard); a SYSTEM TRACE panel types random code
    whenever the players do something (codefeed.py);
  * no solving help (everything is in the operator manual): no lengths, letter feedback,
    progress bars or instructions.
"""
from __future__ import annotations

import logging
import math
import random

import pygame
from pygame import gfxdraw

from ..config import ASSET_DIR
from ..game import Game, ModState, Phase, SimonState
from .codefeed import CodeFeed
from ..puzzles import BANK_MAX, CLUE_NAMES, bank_clue
from .theme import BUTTON_COLOURS, Theme

W, H = 960, 540
ORDER = ["PASSWORD", "LIGHTBOARD", "RADIO", "CAPTCHA", "SIMON", "WIRES"]
GLYPHS = "#%&@$*!?/\\<>=+~^"
CONSOLE = pygame.Rect(326, 178, 622, 350)
BRAND = "TEAMDEFUSE"
log = logging.getLogger(__name__)


def _mix(a, b, t: float):
    """Colour a blended towards b by t (0..1)."""
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))

INTRO_LINES = [
    ("INCOMING TRANSMISSION", "warn"),
    ("", "fg"),
    ("CONTAINMENT FAULT DETECTED.", "fg"),
    ("DETONATION SEQUENCE ARMED.", "fg"),
    ("ALL CREW TO STATIONS.", "fg"),
    ("", "fg"),
    ("OPERATOR AUTHORISATION REQUIRED.", "hi"),
]

# events from the game -> operator mood (seconds it lasts)
# how many lines of trace each event types (purely decorative code)
# how much each event speeds up the (purely decorative) trace typing; it eases back down
ENERGY = {"secret": 1.0, "clue": 1.0, "key": 0.2, "repeat": 0.3, "history": 0.4, "solved": 2.0, "cartridge": 1.2, "denied": 0.8, "strike": 0.9, "captcha": 0.6,
          "progress": 0.3, "dnp": 0.8, "simon_start": 1.8, "simon_end": 1.0, "finale": 2.0,
          "activated": 0.5, "time": 0.3, "start": 1.0, "end": 2.0, "resumed": 0.6}


def fmt_time(sec: float) -> str:
    neg = sec < 0
    sec = abs(int(sec))
    s = f"{sec // 60:02d}:{sec % 60:02d}"
    return "+" + s if neg else s


class Renderer:
    def __init__(self, cfg, theme: Theme) -> None:
        self.cfg = cfg
        self.th = theme
        self.s = theme.scale
        self.rng = random.Random()
        self.client = str(cfg.get_path("branding.client", "") or "").strip().upper()
        self.timer_visible = bool(cfg.get_path("timer.visible", True)) and bool(cfg.get_path("timer.enabled", True))
        self.frame = 0
        self._buffers = ("", "")
        self.feed = CodeFeed(cps=float(cfg.get_path("display.trace_speed", 4.0)),
                            per_key=float(cfg.get_path("display.trace_per_key", 12.0)))
        self._qr = None           # QR code for the password screen: module matrix
        self._qr_tried = False
        self._qr_cache: dict = {}
        self.qr_style = str(cfg.get_path("display.qr_style", "dots"))
        self.wrong_style = str(cfg.get_path("password.wrong_style", "ghost"))
        self._pic_cache: dict = {}  # CAPTCHA picture tiles, scaled
        self._radar_lamps: dict[int, tuple[bool, float]] = {}   # lamp -> (shown on, when the sweep last passed)
        self._radar_angle: float | None = None
        self._typed = 0           # characters typed on the intro screen (typing sound)
        self._chars = 0

    # ------------------------------------------------------------------ scaling helpers
    # Everything below takes layout-grid coordinates (floats allowed) and draws natively.
    def P(self, v: float) -> int:
        return int(round(v * self.s))

    def pt(self, p) -> tuple[int, int]:
        return (self.P(p[0]), self.P(p[1]))

    def R(self, rect) -> pygame.Rect:
        x, y, w, h = (rect.x, rect.y, rect.w, rect.h) if isinstance(rect, pygame.Rect) else rect
        return pygame.Rect(self.P(x), self.P(y), max(1, self.P(w)), max(1, self.P(h)))

    def L(self, r: pygame.Rect) -> pygame.Rect:
        """Native rect back to layout units."""
        return pygame.Rect(int(r.x / self.s), int(r.y / self.s), int(r.w / self.s), int(r.h / self.s))

    def lw(self, w: float) -> int:
        return max(1, int(round(w * self.s)))

    def t(self, surf, s, pos, size=22, colour=None, anchor="topleft", glow=True, face="vt"):
        img = self.th.text(s, size, colour or self.th.fg, glow, face)
        r = img.get_rect(**{anchor: self.pt(pos)})
        surf.blit(img, r)
        return self.L(r)

    def fill(self, surf, colour, rect) -> None:
        surf.fill(colour, self.R(rect))

    def outline(self, surf, colour, rect, width: float = 1) -> None:
        pygame.draw.rect(surf, colour, self.R(rect), self.lw(width))

    def line(self, surf, colour, a, b, width: float = 1) -> None:
        pygame.draw.line(surf, colour, self.pt(a), self.pt(b), self.lw(width))

    def hline(self, surf, colour, x0, x1, y) -> None:
        self.line(surf, colour, (x0, y), (x1, y), 1)

    def circle(self, surf, colour, c, radius: float, width: float = 0) -> None:
        pygame.draw.circle(surf, colour, self.pt(c), max(1, self.P(radius)), 0 if width == 0 else self.lw(width))

    @staticmethod
    def aa_disc(surf, colour, x: int, y: int, r: int, ring: int = 0) -> None:
        """A smooth (antialiased) circle in native pixels: filled, or a ring `ring` px wide."""
        if ring <= 0:
            gfxdraw.filled_circle(surf, x, y, r, colour)
            gfxdraw.aacircle(surf, x, y, r, colour)
            return
        pygame.draw.circle(surf, colour, (x, y), r, ring)     # solid band, then smooth edges
        gfxdraw.aacircle(surf, x, y, r, colour)
        if ring > 1:
            gfxdraw.aacircle(surf, x, y, r - ring + 1, colour)

    def aa_polygon(self, surf, colour, pts) -> None:
        nat = [self.pt(p) for p in pts]
        gfxdraw.filled_polygon(surf, nat, colour)
        gfxdraw.aapolygon(surf, nat, colour)

    def arc(self, surf, colour, rect, a0: float, a1: float, width: float = 1) -> None:
        pygame.draw.arc(surf, colour, self.R(rect), a0, a1, self.lw(width))

    def polygon(self, surf, colour, pts, width: float = 0) -> None:
        pygame.draw.polygon(surf, colour, [self.pt(p) for p in pts], 0 if width == 0 else self.lw(width))

    def rounded(self, surf, fill, border, rect, radius: float, width: float) -> None:
        rr = self.R(rect)
        pygame.draw.rect(surf, fill, rr, 0, self.P(radius))
        pygame.draw.rect(surf, border, rr, self.lw(width), self.P(radius))

    def shade(self, surf, rect, alpha: int = 225) -> None:
        r = self.R(rect)
        sh = pygame.Surface(r.size, pygame.SRCALPHA)
        sh.fill((0, 0, 0, alpha))
        surf.blit(sh, r)

    # ------------------------------------------------------------------ primitives
    def box(self, surf, rect, colour=None, title: str = "", fill=True, corners=True):
        rect = pygame.Rect(rect)
        c = colour or self.th.dim
        if fill:
            self.fill(surf, self.th.panel, rect)
        self.outline(surf, c, rect, 1)
        if corners:
            n = 8
            hc = self.th.fg if colour is None else colour
            for (x, y), (dx, dy) in (((rect.left, rect.top), (1, 1)), ((rect.right - 1, rect.top), (-1, 1)),
                                     ((rect.left, rect.bottom - 1), (1, -1)), ((rect.right - 1, rect.bottom - 1), (-1, -1))):
                self.line(surf, hc, (x, y), (x + n * dx, y), 2)
                self.line(surf, hc, (x, y), (x, y + n * dy), 2)
        if title:
            img = self.th.text(f" {title} ", 18, c if colour else self.th.fg, False)
            bg = img.get_rect(midleft=self.pt((rect.left + 14, rect.top)))
            surf.fill(self.th.bg, bg)
            surf.blit(img, bg)

    def bar(self, surf, rect, frac, colour=None, segments=20):
        rect = pygame.Rect(rect)
        self.outline(surf, self.th.faint, rect, 1)
        inner = rect.inflate(-4, -4)
        n = max(1, segments)
        gap = 2
        sw = (inner.width - gap * (n - 1)) / n
        lit = int(round(max(0.0, min(1.0, frac)) * n))
        for i in range(n):
            self.fill(surf, (colour or self.th.fg) if i < lit else self.th.faint,
                      (inner.left + i * (sw + gap), inner.top, max(1, sw), inner.height))

    def hazard(self, surf, rect, colour, phase: float = 0.0):
        rect = pygame.Rect(rect)
        self.fill(surf, self.th.bg, rect)
        prev = surf.get_clip()
        surf.set_clip(self.R(rect))
        step = 28
        off = int(phase * step) % step
        for x in range(rect.left - rect.height - step + off, rect.right + step, step):
            pts = [(x, rect.bottom), (x + 14, rect.bottom), (x + 14 + rect.height, rect.top), (x + rect.height, rect.top)]
            self.polygon(surf, colour, pts)
        surf.set_clip(prev)

    def corrupt(self, s: str, amount: float) -> str:
        if amount <= 0:
            return s
        return "".join(self.rng.choice(GLYPHS) if c != " " and self.rng.random() < amount else c for c in s)

    def blink(self, now: float, rate: float = 1.0) -> bool:
        return (now * rate) % 1.0 < 0.55

    def emblem(self, surf, centre, r, colour):
        cx, cy = centre
        for k, rr in enumerate((r, r * 0.72)):
            pts = [(cx + rr * math.cos(a), cy + rr * math.sin(a))
                   for a in (math.radians(-90 + 120 * i) for i in range(3))]
            self.polygon(surf, colour, pts, 2 if k == 0 else 1)
        self.circle(surf, colour, (cx, cy + 4), r * 0.2, 2)
        self.line(surf, colour, (cx - r * 1.4, cy + r * 0.62), (cx + r * 1.4, cy + r * 0.62), 1)

    def title(self) -> str:
        return f"{BRAND} // {self.client}" if self.client else BRAND

    def set_client(self, name: str) -> None:
        self.client = name.strip().upper()

    def take_chars(self) -> int:
        """Characters typed since the last call (drives the typing tick sound)."""
        n, self._chars = self._chars, 0
        return n

    # ----------------------------------------------------------------------- frame
    def draw(self, surf: pygame.Surface, game: Game, audio, now: float, crt=None) -> float:
        """Draw one frame. Returns the glitch amount for the CRT pass."""
        self.frame += 1
        self.update_feed(game, now)
        surf.fill(self.th.bg)
        ph = game.phase
        glitch = [0.04, 0.15, 0.4][min(game.tier, 2)]
        if ph != Phase.INTRO:
            self._typed = 0
        if ph == Phase.BOOT:
            self.draw_boot(surf, game, now)
        elif ph == Phase.STANDBY:
            self.draw_standby(surf, game, now)
        elif ph == Phase.INTRO:
            self.draw_intro(surf, game, now)
        elif ph in (Phase.RUNNING, Phase.FINALE):
            if game.simon == SimonState.ACTIVE:
                self.draw_simon(surf, game, now)
                glitch = max(glitch, 0.3)
            elif ph == Phase.FINALE:
                self.draw_finale(surf, game, now)
                glitch = max(glitch, 0.2)
            else:
                self.draw_running(surf, game, now)
            if game.paused:
                self.draw_paused(surf, now)
        elif ph == Phase.WIN:
            self.draw_result(surf, game, now, win=True)
            glitch = 0.0
        elif ph == Phase.LOSE:
            age = now - game.phase_since
            self.draw_result(surf, game, now, win=False)
            if crt is not None and age < 3.0:
                crt.static(surf, 1.0 - age / 3.5, self.frame)
            glitch = 1.0 if age < 3 else 0.25
        if game.flash and ph in (Phase.RUNNING, Phase.FINALE) and not game.paused \
                and game.simon != SimonState.ACTIVE:
            self.draw_flash(surf, game, now)
        return glitch

    # --------------------------------------------------------------------- operator
    def update_feed(self, game: Game, now: float) -> None:
        """The trace types continuously; player activity speeds it up for a while."""
        bufs = (game.password.buffer, game.radio.buffer)
        if bufs != self._buffers:                 # a keystroke at the password / radio console
            self._buffers = bufs
            self.feed.keystroke()
        for kind, _data in game.take_feed():
            self.feed.poke(ENERGY.get(kind, 0.0))
        self.feed.update(now)

    def draw_feed(self, surf, rect, now: float, title: str = "SYSTEM TRACE", size: int = 17) -> None:
        """Trace panel: newest line at the bottom, brightest; older lines fade."""
        th = self.th
        rect = pygame.Rect(rect)
        self.box(surf, rect, title=title)
        inner = rect.inflate(-24, -22)
        pitch = size + 2
        n = max(1, inner.height // pitch)
        lines = self.feed.visible(n + 1 + math.ceil(self.feed.scroll))   # rows sliding out of the top
        prev = surf.get_clip()
        surf.set_clip(self.R(inner))
        y = inner.bottom - len(lines) * pitch + self.feed.scroll * pitch   # smooth glide up
        for i, ln in enumerate(lines):
            age = len(lines) - 1 - i
            col = th.hi if age == 0 else th.fg if age < 3 else th.dim
            self.t(surf, ln, (inner.left, y), size, col, glow=age == 0)
            y += pitch
        if lines and self.blink(now, 2):
            last_w = th.width(lines[-1], size)
            self.fill(surf, th.hi, (inner.left + last_w + 2, y - pitch + 3, 7, size - 4))
        elif not lines and self.blink(now, 2):
            self.fill(surf, th.hi, (inner.left, inner.bottom - pitch + 3, 7, size - 4))
        surf.set_clip(prev)

    # ------------------------------------------------------------------------ boot
    def draw_boot(self, surf, game: Game, now: float):
        age = now - game.phase_since
        th = self.th
        lines: list[tuple[float, str, str | None]] = [
            (0.0, f"{BRAND} BIOS REV 4.11", None),
            (0.3, "COPYRIGHT 2179  ALL RIGHTS RESERVED", None),
            (0.8, f"MEMORY TEST ... {min(65536, int(age * 30000)):>6}K", "OK" if age > 2.2 else None),
            (1.4, "PHOSPHOR CALIBRATION", "OK" if age > 1.8 else None),
            (2.0, "LOADING CORE SYSTEMS", "OK" if age > 3.0 else None),
            (2.6, "CARTRIDGE BAY ACTUATORS", "OK" if age > 3.2 else None),
            (3.2, "ESTABLISHING SUBSYSTEM LINKS:", None),
        ]
        y = 40
        self.t(surf, BRAND, (40, y), 34, th.hi)
        y += 50
        for at, text, status in lines:
            if age < at:
                break
            self.t(surf, text, (40, y), 22, th.fg)
            if status:
                self.t(surf, f"[ {status} ]", (620, y), 22, th.hi)
            y += 26
        if age >= 3.4:
            spin = "|/-\\"[int(now * 8) % 4]
            for m in game.bus_modules:
                dots = "." * max(2, 30 - len(m.label))
                self.t(surf, f"  {m.label} {dots}", (40, y), 22, th.dim)
                if m.online:
                    self.t(surf, "[ LINKED ]", (620, y), 22, th.hi)
                elif age > game.boot_timeout - 2:
                    self.t(surf, "[ NO CARRIER ]", (620, y), 22, th.alert)
                else:
                    self.t(surf, f"[  {spin}  ]", (620, y), 22, th.warn)
                y += 26
            if game.numpad_module:
                label = "RADIO KEYPAD"
                self.t(surf, f"  {label} {'.' * (30 - len(label))}", (40, y), 22, th.dim)
                if game.numpad_online:
                    self.t(surf, "[ LINKED ]", (620, y), 22, th.hi)
                elif age > game.boot_timeout - 2:
                    self.t(surf, "[ NO CARRIER ]", (620, y), 22, th.alert)
                else:
                    self.t(surf, f"[  {spin}  ]", (620, y), 22, th.warn)
                y += 26
        if self.blink(now, 2):
            self.t(surf, "_", (40, y + 4), 22, th.fg)

    # --------------------------------------------------------------------- standby
    def draw_standby(self, surf, game: Game, now: float):
        th = self.th
        pulse = 0.5 + 0.5 * math.sin(now * 1.6)
        col = tuple(int(a + (b - a) * pulse) for a, b in zip(th.dim, th.fg))
        self.emblem(surf, (W // 2, 120), 52, col)
        self.t(surf, BRAND, (W // 2, 200), 40, th.hi, "midtop")
        if self.client:
            self.t(surf, self.client, (W // 2, 242), 24, th.fg, "midtop")
        self.t(surf, "STATUS: SECURE", (W // 2, 284), 28, th.fg, "midtop")
        if self.blink(now, 0.8):
            self.t(surf, "AWAITING AUTHORISATION", (W // 2, 318), 28, th.warn, "midtop")

        # Pre-flight check for the facilitator
        checks = []
        for m in game.bus_modules:
            ok = m.online and m.reported != "FAULT"
            checks.append((m.label, ok, "NO CARRIER" if not m.online else ("CHECK BOARD" if m.reported == "FAULT" else "LINKED")))
        if game.numpad_module:          # the radio keypad (Pico): an input device, not a puzzle
            checks.append(("RADIO KEYPAD", game.numpad_online, "LINKED" if game.numpad_online else "NO CARRIER"))
        rows = (len(checks) + 1) // 2
        r = pygame.Rect(150, 380, 660, rows * 24 + 56)
        self.box(surf, r, title="PRE-FLIGHT CHECK")
        x, y = r.left + 20, r.top + 18
        for i, (label, ok, status) in enumerate(checks):
            cx = x + (i % 2) * 320
            cy = y + (i // 2) * 24
            self.t(surf, f"{label:<16}", (cx, cy), 20, th.fg, glow=False)
            self.t(surf, status, (cx + 190, cy), 20, th.hi if ok else th.alert, glow=False)
        y += rows * 24 + 4
        occ = game.hw.slots_occupied()
        slots_ok = not any(occ)
        self.t(surf, "CARTRIDGE BAYS", (x, y), 20, th.fg, glow=False)
        self.t(surf, "EMPTY" if slots_ok else f"OCCUPIED: {', '.join(str(i + 1) for i, o in enumerate(occ) if o)}",
               (x + 190, y), 20, th.hi if slots_ok else th.alert, glow=False)
        tested = now - game.last_dnp_test < 5
        self.t(surf, "DO-NOT-PUSH", (x + 320, y), 20, th.fg, glow=False)
        self.t(surf, "SIGNAL OK" if tested else "PRESS TO TEST", (x + 510, y), 20, th.hi if tested else th.dim, glow=False)
        self.t(surf, "CTRL+SHIFT+M  CONSOLE", (W - 12, H - 8), 16, th.faint, "bottomright", glow=False)

    # ----------------------------------------------------------------------- intro
    def draw_intro(self, surf, game: Game, now: float):
        th = self.th
        self.hazard(surf, (0, 0, W, 14), th.warn, now * 0.5)
        self.t(surf, self.title(), (W // 2, 40), 34, th.warn, "midtop")
        # system briefing typed in, character by character (no AI text)
        age = now - game.phase_since
        budget = int(age * 32)
        y = 120
        typed = 0
        for text, style in INTRO_LINES:
            if budget <= 0:
                break
            shown = text[:budget]
            budget -= len(text) + 6           # short pause between lines
            typed += len(shown)
            self.t(surf, shown, (80, y), 30, th.c.get(style, th.fg))
            y += 38
        if typed > self._typed:
            self._chars += typed - self._typed
        self._typed = typed
        if self.blink(now, 2):
            self.t(surf, "_", (80, y), 30, th.fg)
        left = max(0.0, game.intro_duration - age)
        self.bar(surf, (80, 470, 800, 18), 1 - left / max(1, game.intro_duration), th.dim, 40)
        self.t(surf, "ARMING SEQUENCE", (80, 448), 20, th.dim, glow=False)
        self.hazard(surf, (0, H - 14, W, 14), th.warn, -now * 0.5)

    # --------------------------------------------------------------------- running
    def header(self, surf, game: Game, now: float, alert=False):
        th = self.th
        c = th.alert if alert else th.fg
        self.fill(surf, th.panel, (0, 0, W, 30))
        self.line(surf, c, (0, 30), (W, 30), 1)
        self.t(surf, self.title(), (12, 4), 22, c)
        links = sum(1 for m in game.bus_modules if m.online)
        total = len(game.bus_modules)
        self.t(surf, f"LINK {links}/{total}", (W - 12, 4), 22, c if links == total else th.warn, "topright")
        self.t(surf, f"SESSION {fmt_time(game.t)}", (W - 140, 4), 22, th.dim, "topright")

    def draw_running(self, surf, game: Game, now: float):
        self.header(surf, game, now)
        self.draw_subsystems(surf, game, now, pygame.Rect(12, 46, 300, 262))
        self.draw_bays(surf, game, now, pygame.Rect(12, 322, 300, 78))
        self.draw_feed(surf, (12, 414, 300, 114), now)
        self.draw_timer(surf, game, now, pygame.Rect(326, 46, 622, 118))
        # One console at a time. (The radio passcode has no console: it is typed on the
        # numpad and shown on the seven-segment display on the Lightboard.)
        captcha_live = game.modules["CAPTCHA"].state == ModState.ACTIVE    # stays on once the key turned
        if game.history_open and game.modules["PASSWORD"].state == ModState.ACTIVE:
            self.draw_history(surf, game, now, CONSOLE)
        elif captcha_live:
            self.draw_captcha(surf, game, now, CONSOLE)
        elif game.modules["PASSWORD"].state == ModState.ACTIVE:
            self.draw_code_entry(surf, now, CONSOLE, game.password, "ACCESS CONTROL", "ACCESS DENIED")
        else:
            self.draw_idle(surf, now, CONSOLE)

    def draw_subsystems(self, surf, game: Game, now: float, r: pygame.Rect):
        th = self.th
        self.box(surf, r, title="SUBSYSTEMS")
        y = r.top + 18
        for name in ORDER:
            m = game.modules.get(name)
            if not m:
                continue
            if m.state == ModState.SOLVED:
                tag, col = "COMPLETE", th.hi
            elif m.state == ModState.ACTIVE:
                tag, col = "ACTIVE", th.warn if self.blink(now, 0.7) else th.fg
            else:
                tag, col = "LOCKED", th.faint
            if name == "SIMON" and game.simon == SimonState.WAITING:
                tag, col = "STANDBY", th.dim
            label_col = th.fg if m.state != ModState.LOCKED else th.dim
            self.t(surf, m.label, (r.left + 14, y), 22, label_col)
            self.t(surf, tag, (r.right - 14, y), 20, col, "topright")
            if not m.ok:
                self.t(surf, "NO LINK", (r.right - 100, y + 2), 16, th.alert, "topright", glow=False)
            y += 40

    def draw_bays(self, surf, game: Game, now: float, r: pygame.Rect):
        th = self.th
        self.box(surf, r, title="CARTRIDGE BAYS")
        n = game.slot_count
        bw = (r.width - 28 - (n - 1) * 10) // n
        for i in range(n):
            b = pygame.Rect(r.left + 14 + i * (bw + 10), r.top + 18, bw, 46)
            if game.slot_locked[i]:
                self.fill(surf, th.dim, b)
                self.outline(surf, th.hi, b, 1)
                self.t(surf, "LOCKED", b.center, 20, th.bg, "center", glow=False)
            elif game.slots[i]:
                self.outline(surf, th.warn, b, 2)
                self.t(surf, "SEATING", b.center, 18, th.warn, "center")
            else:
                self.outline(surf, th.faint, b, 1)
                self.t(surf, f"BAY {i + 1}", b.center, 18, th.dim, "center", glow=False)

    def draw_timer(self, surf, game: Game, now: float, r: pygame.Rect, big=86):
        th = self.th
        rem = game.remaining
        urgent = game.timer_enabled and rem < 300
        col = th.alert if urgent else th.fg
        self.box(surf, r, th.alert if urgent else None, title="DETONATION" if self.timer_visible else "STATUS")
        if self.timer_visible:
            if rem < 0:
                label = "OVERRIDE  " + fmt_time(rem) if game.on_zero == "overtime" else "00:00"
            else:
                label = fmt_time(rem)
            if not (urgent and rem < 60 and not self.blink(now, 2)):
                w = self.th.width(label, big, "timer")
                size = big if w <= r.width - 40 else max(12, int(big * (r.width - 40) / w))
                self.t(surf, label, (r.centerx, r.centery + 4), size, col, "center", face="timer")
            if game.penalty > 0:
                self.t(surf, f"PENALTIES -{fmt_time(game.penalty)}", (r.right - 12, r.bottom - 6), 18, th.warn,
                       "bottomright", glow=False)
            if game.strikes:
                self.t(surf, f"ERRORS {game.strikes}", (r.left + 12, r.bottom - 6), 18, th.warn, "bottomleft",
                       glow=False)
        else:
            self.t(surf, "DEVICE ARMED", (r.centerx, r.centery), 56, col, "center")

    def draw_code_entry(self, surf, now: float, r: pygame.Rect, entry, title: str, denied_text: str):
        """Password entry. Shows only what was typed (no length or letter
        feedback): every clue is in the operator manual."""
        th = self.th
        denied = now < entry.denied_until
        repeat = now < getattr(entry, "repeat_until", 0.0)
        self.box(surf, r, th.alert if denied else None, title=title)
        qr_bottom = self.draw_qr(surf, r)
        if qr_bottom is not None:      # top right; everything else moves down to clear it
            top = max(r.top + 106, qr_bottom - 44)
        else:
            top = r.top + (r.height - 190) // 2
        self.t(surf, entry.prompt, (r.left + 24, top), 30, th.fg)
        field = pygame.Rect(r.left + 24, top + 54, r.width - 48, 70)
        self.outline(surf, th.alert if denied else th.warn if repeat else th.dim, field, 2)
        if entry.clue_showing(now):           # after a secret word: the checked character
            shown = entry.clue_shown(now)
            off = {p for p, ok in shown if not ok} if entry.clue_blink_dark(now) else set()
            self.draw_marked(surf, entry.last_attempt.strip(), (field.left + 16, field.centery), 50, th.hi,
                             shown, blink_off=off)
        elif now < getattr(entry, "secret_until", 0.0):
            msg = "ANALYSIS PRIMED"
            self.t(surf, msg, field.center, 30, th.hi, "center", face="timer")
        elif denied:
            if self.blink(now, 3):
                self.t(surf, denied_text, field.center, 50, th.alert, "center")
        elif repeat:
            msg = getattr(entry, "repeat_text", "ALREADY ATTEMPTED")
            size = min(30, int(30 * (field.width - 40) / max(1.0, self.th.width(msg, 30, "timer"))))
            self.t(surf, msg, field.center, size, th.warn, "center", face="timer")
        else:
            s = entry.buffer + ("_" if self.blink(now, 2) else " ")
            self.t(surf, s, (field.left + 16, field.centery), 50, th.hi, "midleft", face="entry")
        self.t(surf, f"ATTEMPTS LOGGED: {entry.attempts}", (r.left + 24, top + 160), 14, th.dim, glow=False,
               face="timer")

    def draw_marked(self, surf, text: str, pos, size: int, colour, checks, anchor: str = "midleft",
                    face: str = "entry", blink_off=frozenset()):
        """text drawn like self.t, plus each (index, correct) in checks: a right one is spaced
        out from its neighbours and filled green; a wrong one is drawn in password.wrong_style
        ("ghost": just faded, in place, no box). blink_off: drawn plain for that blink frame.
        An index past the end of the text gets a placeholder where that character would go."""
        if not checks:
            self.t(surf, text, pos, size, colour, anchor, face=face)
            return
        th = self.th
        marks = {i: ok for i, ok in checks}
        ghost = self._wrong_style() == "ghost"
        boxed = {i for i, ok in marks.items() if ok or not ghost}   # spaced out and boxed
        cell = th.width("M", size, face)                 # monospace
        pad = max(3, size // 10)                         # letter to outline
        gap = max(3, size // 8)                          # outline to the next letter
        n = max(len(text), max(marks) + 1)
        width = sum(th.width(c, size, face) for c in text) + cell * (n - len(text)) \
            + len(boxed) * 2 * (pad + gap)
        img = th.text(text or " ", size, colour, True, face)
        whole = self.L(img.get_rect(**{anchor: self.pt(pos)}))
        o = max(1, round(th.scale * 0.6)) / th.scale if th.glow > 0 else 0
        top, h = whole.top + o, whole.height - 2 * o
        if anchor.endswith("right"):                     # keep the anchor where it was
            x = whole.right - o - width
        elif anchor in ("center", "midtop", "midbottom"):
            x = whole.centerx - width / 2
        else:
            x = whole.left + o
        run_start, run = x, ""

        def flush():
            if run:
                self.t(surf, run, (run_start - o, top - o), size, colour, "topleft", face=face)

        for i in range(n):
            ch = text[i] if i < len(text) else ""
            cw = th.width(ch, size, face) if ch else cell
            if i not in marks:
                if not run:
                    run_start = x
                run += ch
                x += cw
                continue
            flush(); run = ""
            lit = i not in blink_off
            if i not in boxed:                           # ghost: faded in place
                faded = lit
                self.t(surf, ch or "_", (x - o, top - o), size, th.dim if faded else colour, "topleft",
                       glow=not faded, face=face)
                x += cw
                continue
            x += gap
            box = pygame.Rect(round(x), round(top), round(cw + 2 * pad), round(h))
            if marks[i]:
                self._mark_right(surf, box, ch, x + pad, top, o, size, colour, face, lit)
            else:
                self._mark_wrong(surf, box, ch, x + pad, top, o, size, colour, face, lit)
            x += cw + 2 * pad + gap
        flush()

    WRONG_STYLES = ("ghost", "slash", "cross", "strike")

    def _wrong_style(self) -> str:
        return self.wrong_style if self.wrong_style in self.WRONG_STYLES else "ghost"

    def _mark_right(self, surf, box, ch, x, top, o, size, colour, face, lit):
        """Right: green fill, dark letter."""
        th = self.th
        if lit:
            self.fill(surf, th.fg, box)
            if ch:
                self.t(surf, ch, (x, top), size, th.bg, "topleft", glow=False, face=face)
        elif ch:
            self.t(surf, ch, (x - o, top - o), size, colour, "topleft", face=face)
        self.outline(surf, th.hi, box, 2)

    def _mark_wrong(self, surf, box, ch, x, top, o, size, colour, face, lit):
        """Wrong, boxed styles (password.wrong_style; "ghost" is drawn in draw_marked): "cross"
        an X over the letter, "slash" one diagonal, "strike" a line through the middle.
        Unlit (blinking): just the outlined letter."""
        th = self.th
        style = self._wrong_style()
        lw = max(1.0, size / 24)
        inset = 3
        faded = lit and style in ("slash", "strike")
        if ch:
            self.t(surf, ch, (x - o, top - o), size, th.dim if faded else colour, "topleft",
                   glow=not faded, face=face)
        if lit and style == "cross":
            self.line(surf, th.hi, (box.left + inset, box.top + inset), (box.right - inset, box.bottom - inset), lw)
            self.line(surf, th.hi, (box.right - inset, box.top + inset), (box.left + inset, box.bottom - inset), lw)
        elif lit and style == "slash":
            self.line(surf, th.hi, (box.right - inset, box.top + inset), (box.left + inset, box.bottom - inset), lw)
        elif lit and style == "strike":
            self.line(surf, th.hi, (box.left + inset, box.centery), (box.right - inset, box.centery), lw)
        self.outline(surf, th.hi, box, 2)

    QR_MODULE = 4           # layout px per QR module (about 4 cm across on the 14" monitor)
    QR_STYLES = ("panel", "framed", "inverse", "led", "dots")

    def _qr_matrix(self):
        """assets/images/qr_social.png, one pixel per module (made by tools/make_qr.py)."""
        if not self._qr_tried:
            self._qr_tried = True
            try:
                src = pygame.image.load(str(ASSET_DIR / "images" / "qr_social.png"))
            except (pygame.error, FileNotFoundError):
                return None
            n = src.get_width()
            self._qr = [[src.get_at((x, y)).r < 128 for x in range(n)] for y in range(n)]
        return self._qr

    def _qr_surface(self, style: str):
        """The code as a native-size surface. Every module is the same whole number of
        native pixels so phones read it cleanly."""
        key = ("qr", style)
        if key in self._qr_cache:
            return self._qr_cache[key]
        mat = self._qr_matrix()
        if mat is None:
            return None
        th, n = self.th, len(mat)
        m = max(2, int(round(self.QR_MODULE * self.s)))
        quiet = 2
        size = (n + 2 * quiet) * m
        surf = pygame.Surface((size, size))

        def finder(x, y):     # the three big corner squares
            return (x < 7 and y < 7) or (x >= n - 7 and y < 7) or (x < 7 and y >= n - 7)

        if style in ("panel", "framed"):          # dark modules on a lit panel
            surf.fill(th.hi if style == "panel" else th.fg)
            for y in range(n):
                for x in range(n):
                    if mat[y][x]:
                        surf.fill(th.bg, ((x + quiet) * m, (y + quiet) * m, m, m))
        else:                                     # lit modules on the dark screen
            surf.fill(th.panel)
            for y in range(n):
                for x in range(n):
                    px, py = (x + quiet) * m, (y + quiet) * m
                    if style == "inverse":
                        if mat[y][x]:
                            surf.fill(th.fg, (px, py, m, m))
                    elif style == "led":          # dot-matrix: every cell lit or barely glowing
                        unlit = tuple((a + b) // 2 for a, b in zip(th.panel, th.faint))
                        g = max(1, m // 8)
                        surf.fill(th.fg if mat[y][x] else unlit, (px, py, m - g, m - g))
                    elif style == "dots":
                        if mat[y][x]:
                            if finder(x, y):
                                surf.fill(th.fg, (px, py, m, m))
                            else:
                                pygame.draw.circle(surf, th.fg, (px + m // 2, py + m // 2), max(1, m * 9 // 20))
        self._qr_cache[key] = surf
        return surf

    def draw_qr(self, surf, r: pygame.Rect):
        """QR code (teamdefuse.com/social) in the console's top-right corner. Returns its
        bottom edge (layout units), or None when there is no code."""
        style = self.qr_style if self.qr_style in self.QR_STYLES else "dots"
        qr = self._qr_surface(style)
        if qr is None:
            return None
        box = qr.get_rect(topright=self.pt((r.right - 20, r.top + 18)))
        surf.blit(qr, box)
        lb = self.L(box)
        if style == "panel":
            return lb.bottom
        # framed: corner brackets like every other panel, and a caption underneath
        frame = lb.inflate(8, 8)
        self.box(surf, frame, fill=False)
        if style in ("inverse", "led", "dots"):
            self.outline(surf, self.th.dim, frame, 1)
        self.t(surf, "SCAN // SOCIAL UPLINK", (frame.centerx, frame.bottom + 4), 13, self.th.dim, "midtop",
               glow=False)
        return frame.bottom + 20

    def draw_captcha(self, surf, game: Game, now: float, r: pygame.Rect):
        """The CAPTCHA as an identity scan with a bank, like a TV quiz: a radar on the left (one
        ring segment per question: right / wrong / current / to come) above the bank ladder;
        the question and answers on the right (picture questions as a grid, like an online
        CAPTCHA). The clues themselves only ever appear on the Lightboard."""
        th = self.th
        cp = game.captcha
        n = len(cp.questions)
        rnd = f"ROUND {cp.round}  //  " if cp.round > 1 else ""
        self.box(surf, r, title=f"IDENTITY SCAN  //  {rnd}QUESTION {min(cp.index + 1, n)} OF {n}"
                                f"  //  {cp.score} OF {cp.need} VERIFIED")
        c = (r.left + 118, r.top + 102)
        lb = game.modules.get(game.scan_module)
        self._radar(surf, c, 70, now, cp, lb.lamps if lb is not None else None)
        ladder = pygame.Rect(r.left + 22, r.top + 194, 192, r.height - 208)
        self._bank_ladder(surf, cp, now, ladder)
        if not cp.can_bank:
            self._bank_closed(surf, ladder)
        x0 = r.left + 250
        if cp.scanning:
            self._draw_clue(surf, cp, now, pygame.Rect(x0, r.top + 26, r.right - 24 - x0, r.height - 48))
            return
        q = cp.current
        by = r.bottom - 22
        if q is None:                                     # questions used up, chain to bank
            self.t(surf, "NO QUESTIONS LEFT", (x0, r.top + 40), 26, th.hi)
            self.t(surf, f"TURN KEY TO BANK {cp.chain}", (x0, by), 18,
                   th.warn if self.blink(now, 1.0) else th.dim, "bottomleft")
            return
        if cp.full:
            self.t(surf, "CHAIN FULL", (x0, r.top + 40), 30, th.warn)
            self.t(surf, "BANK IT TO BUY THE FAULT SCAN", (x0, r.top + 80), 18, th.fg, glow=False)
            self.t(surf, "TURN KEY TO BANK 5", (x0, by), 18, th.warn if self.blink(now, 0.8) else th.dim,
                   "bottomleft")
            return
        if q.pictures:
            x0 = r.left + 232
            self._captcha_pictures(surf, cp, q, now, pygame.Rect(x0, r.top + 22, r.right - 20 - x0, r.height - 62))
        else:
            self._captcha_list(surf, cp, q, pygame.Rect(x0, r.top + 28, r.right - 24 - x0, r.height - 60))
        prompt = "PRESS A BUTTON TO ANSWER"
        if cp.chain:
            prompt += f"  //  KEY = BANK {cp.chain}"
        elif not cp.can_bank:
            prompt += "  //  BANK CLOSED"
        self.t(surf, prompt, (x0, by), 18, th.dim, "bottomleft", glow=False)

    def _bank_ladder(self, surf, cp, now: float, area: pygame.Rect):
        """Five rungs, 1 at the bottom: lit up to the current chain. Rungs 1, 3 and 5 name the
        clue that banking there buys (the best rung reached counts)."""
        th = self.th
        self.t(surf, "BANK", (area.left, area.top - 2), 13, th.dim, glow=False, face="timer")
        h = (area.height - 18) / BANK_MAX
        best = bank_clue(cp.chain)
        closed = not cp.can_bank
        for k in range(1, BANK_MAX + 1):
            y = area.bottom - k * h
            rung = pygame.Rect(area.left, y + 2, area.width, h - 4)
            on = k <= cp.chain
            label = {1: 2, 3: 3, 5: 0}.get(k)
            if on:
                self.fill(surf, th.warn if k == cp.chain else _mix(th.panel, th.warn, 0.45), rung)
            else:
                self.outline(surf, th.faint, rung, 1)
            col = th.bg if on else th.dim
            self.t(surf, str(k), (rung.left + 10, rung.centery), 18, th.faint if closed else col, "midleft",
                   glow=False)
            if label is not None and not closed:
                buys = best == label and cp.chain > 0
                self.t(surf, CLUE_NAMES[label], (rung.right - 8, rung.centery), 14,
                       col if not buys else th.bg, "midright", glow=False, face="timer")

    def _bank_closed(self, surf, area: pygame.Rect):
        th = self.th
        self.fill(surf, th.panel, (area.left + 20, area.centery - 20, area.width - 40, 56))
        self.t(surf, "BANK CLOSED", (area.centerx, area.centery), 22, th.alert, "center")
        self.t(surf, "FIRST ROUND ONLY", (area.centerx, area.centery + 24), 13, th.dim, "center", glow=False,
               face="timer")

    def _draw_clue(self, surf, cp, now: float, area: pygame.Rect):
        """A bought clue being aimed or run. Nothing about the result is shown here: the
        players have to watch the Lightboard."""
        th = self.th
        name = CLUE_NAMES[cp.scan_size]
        self.t(surf, "CLUE BOUGHT", (area.left, area.top), 14, th.dim, glow=False, face="timer")
        self.t(surf, name, (area.left, area.top + 18), 34, th.hi)
        by = area.bottom
        if cp.scan == "running":
            self.t(surf, "TRANSMITTING TO LIGHTBOARD", (area.left, area.top + 78), 20, th.fg)
            self.t(surf, "WATCH THE LIGHTBOARD", (area.left, by), 20, th.warn if self.blink(now, 0.6) else th.dim,
                   "bottomleft")
            return
        if not cp.scan_size:                           # a fault scan cut short by Simon
            self.t(surf, "TURN KEY TO RUN IT", (area.left, by), 20, th.warn if self.blink(now, 1.0) else th.dim,
                   "bottomleft")
            return
        self.t(surf, "AIM THE BLINKING SQUARE", (area.left, area.top + 74), 20, th.fg)
        self.t(surf, "ON THE LIGHTBOARD", (area.left, area.top + 98), 20, th.fg)
        ly = area.top + 142
        dirs = ((-1, 0, "LEFT"), (1, 0, "RIGHT"), (0, -1, "UP"), (0, 1, "DOWN"))
        for i, (dx, dy, word) in enumerate(dirs):
            bname = cp.buttons[i] if i < len(cp.buttons) else "?"
            col = BUTTON_COLOURS.get(bname.upper(), th.fg)
            x = area.left + (i % 2) * 160
            y = ly + (i // 2) * 34
            self.circle(surf, col, (x + 10, y), 9)
            ax = x + 36
            tip = (ax + dx * 8, y + dy * 8)
            base = ((ax - dx * 6 - dy * 7, y - dy * 6 - dx * 7), (ax - dx * 6 + dy * 7, y - dy * 6 + dx * 7))
            self.polygon(surf, th.fg, (tip, *base))
            self.t(surf, word, (ax + 18, y), 16, th.fg, "midleft", glow=False)
        self.t(surf, "TURN KEY TO SCAN", (area.left, by), 20, th.warn if self.blink(now, 1.2) else th.dim,
               "bottomleft")

    def _radar(self, surf, c, rad, now: float, cp, lamps: int | None):
        """A radar sweep over the Lightboard: its 56 lamps in green (empty circle = off), each
        refreshed only as the sweep passes over it, glowing brightest just after. The five
        segments round it are the bank: one lit per right answer in the current chain."""
        th = self.th
        cx, cy = self.pt(c)                             # everything below on whole native pixels
        rpx = self.P(rad)
        for k in (1.0, 0.7, 0.4):                       # the radar background
            self.aa_disc(surf, th.faint, cx, cy, round(rpx * k), ring=1)
        surf.fill(th.faint, (cx - rpx, cy, 2 * rpx + 1, 1))
        surf.fill(th.faint, (cx, cy - rpx, 1, 2 * rpx + 1))
        a = now * 2.2                                   # clockwise on screen (y grows down)
        two_pi = 2 * math.pi
        # The sweep: a filled wedge fading behind the arm (drawn first, the lamps go on top)
        steps, tail = 16, 0.9
        for k in range(steps, 0, -1):
            a0, a1 = a - tail * k / steps, a - tail * (k - 1) / steps
            col = _mix(th.panel, th.fg, 0.38 * (1 - (k - 1) / steps) ** 1.6)
            self.polygon(surf, col, [c] + [(c[0] + rad * math.cos(t), c[1] + rad * math.sin(t))
                                           for t in (a0, (a0 + a1) / 2, a1)])   # (inner seams: no AA)
        prev = self._radar_angle
        swept = two_pi if prev is None or a < prev or a - prev >= two_pi else a - prev
        self._radar_angle = a
        # The lamp grid on an even native pitch so every gap is identical, centred on the hub
        pitch = 2 * round(self.P(13.2) / 2)
        lr = max(3, round(pitch * 0.34))
        for i in range(56):
            col, row = i % 8, i // 8
            px, py = cx + (2 * col - 7) * pitch // 2, cy + (row - 3) * pitch
            ang = math.atan2(py - cy, px - cx)
            if (ang - (prev or 0.0)) % two_pi <= swept:   # the sweep passed it: show its state now
                self._radar_lamps[i] = (bool(lamps is not None and lamps >> i & 1), now)
            on, t = self._radar_lamps.get(i, (False, now))
            if on:
                glow = 0.55 + 0.45 * math.exp(-(now - t) * 1.2)
                self.aa_disc(surf, _mix(th.panel, th.fg, glow), px, py, lr)
            else:
                self.aa_disc(surf, _mix(th.panel, th.fg, 0.4), px, py, lr, ring=max(1, round(self.s)))
        ex, ey = cx + rpx * math.cos(a), cy + rpx * math.sin(a)          # the arm
        pygame.draw.line(surf, th.fg, (cx, cy), (round(ex), round(ey)), self.lw(1.5))
        pygame.draw.aaline(surf, th.fg, (cx, cy), (ex, ey))
        # The bank: five segments clockwise from the top, lit up to the current chain
        seg = two_pi / BANK_MAX
        r0, r1 = rad + 6, rad + 11
        for i in range(BANK_MAX):
            if not cp.can_bank:
                colr = _mix(th.panel, th.faint, 0.6)
            elif i < cp.chain:
                colr = th.warn if cp.full and self.blink(now, 0.8) else th.fg
            else:
                colr = th.faint
            # a solid band (thick pygame arcs leave holes), clockwise from the top
            t0, t1 = -math.pi / 2 + i * seg + 0.05, -math.pi / 2 + (i + 1) * seg - 0.05
            ts = [t0 + (t1 - t0) * j / 24 for j in range(25)]
            pts = [(c[0] + r1 * math.cos(t), c[1] + r1 * math.sin(t)) for t in ts] + \
                  [(c[0] + r0 * math.cos(t), c[1] + r0 * math.sin(t)) for t in reversed(ts)]
            self.aa_polygon(surf, colr, pts)

    def _captcha_list(self, surf, cp, q, area: pygame.Rect):
        """A text question: the answers as a list of lamps in the button colours."""
        th = self.th
        y = area.top
        for line in th.wrap(q.text, 26, area.width):
            self.t(surf, line, (area.left, y), 26, th.hi)
            y += 30
        y += 14
        for i, opt in enumerate(q.options):
            name = cp.buttons[i] if i < len(cp.buttons) else "?"
            col = BUTTON_COLOURS.get(name.upper(), th.fg)
            row = pygame.Rect(area.left, y + i * 44, area.width, 36)
            self.circle(surf, col, (row.left + 14, row.centery), 10)
            self.t(surf, opt, (row.left + 38, row.centery), 28, th.fg, "midleft")

    def _captcha_pictures(self, surf, cp, q, now: float, area: pygame.Rect):
        """A picture question, like an online CAPTCHA: a header bar with the question, then a
        2x2 grid of pictures (one per button, or one picture cut into four squares). Each tile
        has its button colour along the top."""
        th = self.th
        lines = th.wrap(q.text, 22, area.width - 24)[:2]
        head = pygame.Rect(area.left, area.top, area.width, 22 + 24 * len(lines))
        self.fill(surf, th.fg, head)
        self.t(surf, "SELECT THE TILE", (head.left + 12, head.top + 6), 13, th.bg, glow=False, face="timer")
        for k, line in enumerate(lines):
            self.t(surf, line, (head.left + 12, head.top + 20 + 24 * k), 22, th.bg, glow=False)
        gap = 6
        grid = pygame.Rect(area.left, head.bottom + gap, area.width, area.bottom - head.bottom - gap)
        tw, tt = (grid.width - gap) // 2, (grid.height - gap) // 2
        tiles = [pygame.Rect(grid.left + (i % 2) * (tw + gap), grid.top + (i // 2) * (tt + gap), tw, tt)
                 for i in range(min(4, len(q.options)))]
        for i, tile in enumerate(tiles):
            name = cp.buttons[i] if i < len(cp.buttons) else "?"
            col = BUTTON_COLOURS.get(name.upper(), th.fg)
            self.fill(surf, th.bg, tile)
            pic = self._captcha_tile(q, i, tile.size, grid.size, (tw, tt), gap)
            if pic is not None:
                surf.blit(pic, self.R(tile))
            else:
                self.fill(surf, th.faint, tile)
                self.t(surf, "NO IMAGE", tile.center, 16, th.dim, "center", glow=False)
            self.fill(surf, col, (tile.left, tile.top, tile.width, 6))

    def _captcha_tile(self, q, i: int, size, grid_size, tile_size, gap: int):
        """Picture i of a question, scaled (and cropped) to fill size, in native pixels. With
        one split picture, tile i is its i-th square (left to right, top to bottom)."""
        key = (q.text, i, tuple(size))
        if key in self._pic_cache:
            return self._pic_cache[key]
        out = None
        try:
            if q.images:
                if i < len(q.images):
                    out = self._cover(self._load_pic(q.images[i]), self.R((0, 0, *size)).size)
            else:
                whole = self._cover(self._load_pic(q.image), self.R((0, 0, *grid_size)).size)
                tw, tt = self.R((0, 0, *tile_size)).size
                g = self.P(gap)
                sq = whole.subsurface((i % 2) * (tw + g), (i // 2) * (tt + g), tw, tt)
                out = pygame.transform.smoothscale(sq, self.R((0, 0, *size)).size)
        except (pygame.error, FileNotFoundError, ValueError) as e:
            log.warning("captcha picture %s: %s", q.images[i] if q.images and i < len(q.images) else q.image, e)
            out = None
        self._pic_cache[key] = out
        return out

    @staticmethod
    def _load_pic(name: str) -> pygame.Surface:
        path = ASSET_DIR / "images" / "captcha" / name
        return pygame.image.load(str(path)).convert() if pygame.display.get_surface() \
            else pygame.image.load(str(path))

    @staticmethod
    def _cover(img: pygame.Surface, size) -> pygame.Surface:
        """Scale to fill size, cropping the overflow evenly (like CSS object-fit: cover)."""
        w, h = size
        k = max(w / img.get_width(), h / img.get_height())
        s = pygame.transform.smoothscale(img, (max(w, round(img.get_width() * k)), max(h, round(img.get_height() * k))))
        x, y = (s.get_width() - w) // 2, (s.get_height() - h) // 2
        return s.subsurface((x, y, w, h)).copy()

    def draw_history(self, surf, game: Game, now: float, r: pygame.Rect):
        """Previous password entries in two columns of ten, chronological or alphabetical.
        Keyboard: Tab close, Up/Down sort, Left/Right page."""
        th = self.th
        alpha = game.history_sort == "alpha"
        pages = game.history_pages()
        title = "ACCESS LOG  //  " + ("A-Z" if alpha else "CHRONOLOGICAL")
        self.box(surf, r, title=title + (f"  //  PAGE {game.history_page + 1}/{pages}" if pages > 1 else ""))
        rows = game.history_page_rows()
        per_col = game.HISTORY_PER_PAGE // 2
        size = 22
        top, bottom = r.top + 22, r.bottom - 48
        pitch = (bottom - top) // per_col
        if not rows:
            self.t(surf, "NO ENTRIES LOGGED", (r.centerx, (top + bottom) // 2), 30, th.dim, "center")
        else:
            col_w = (r.width - 48) // 2
            label_w = max(self.th.width(left, size) for left, _e, _c in rows) if any(l for l, _e, _c in rows) else 0
            for i, (left, entry, checks) in enumerate(rows):
                x = r.left + 24 + (i // per_col) * (col_w + 12)
                y = top + (i % per_col) * pitch
                if left:
                    self.t(surf, left, (x, y), size, th.dim, glow=False)
                ex = x + (label_w + 14 if label_w else 0)
                self.draw_marked(surf, entry, (ex, y), size, th.hi, checks, "topleft")
            if len(rows) > per_col:   # rule between the columns
                cx = r.left + 24 + col_w + 2
                self.line(surf, th.faint, (cx, top), (cx, top + per_col * pitch - 6), 1)
        # which key does what (on the password keyboard)
        hints = "[TAB] CLOSE   [UP/DOWN] SORT" + ("   [LEFT/RIGHT] PAGE" if pages > 1 else "")
        self.t(surf, hints, (r.left + 24, r.bottom - 37), 20, th.dim, glow=False)
        self.t(surf, f"{len(game.password_log)} ATTEMPTS", (r.right - 24, r.bottom - 37), 20, th.dim,
               "topright", glow=False)

    def draw_idle(self, surf, now: float, r: pygame.Rect):
        th = self.th
        self.box(surf, r, title="TERMINAL")
        if self.blink(now, 0.8):
            self.t(surf, "AWAITING INPUT", (r.centerx, r.centery - 14), 40, th.dim, "center")
        self.t(surf, "REFER TO OPERATOR MANUAL", (r.centerx, r.centery + 30), 22, th.faint, "center", glow=False)

    # ----------------------------------------------------------------------- simon
    def draw_simon(self, surf, game: Game, now: float):
        th = self.th
        pulse = 0.5 + 0.5 * math.sin(now * 6)
        surf.fill(tuple(int(c * 0.25 * pulse) for c in th.alert))
        self.hazard(surf, (0, 0, W, 22), th.alert, now)
        self.hazard(surf, (0, 392, W, 14), th.alert, -now)
        self.t(surf, "SELF-DESTRUCT SEQUENCE", (W // 2, 46), 64, th.alert, "midtop")
        self.t(surf, "ENGAGED" if self.blink(now, 1.5) else "", (W // 2, 112), 64, th.hi, "midtop")
        mode = "ABBREVIATED " if game.simon_mode == "SHORT" else ""
        self.t(surf, f"{mode}CONTAINMENT BREACH IMMINENT", (W // 2, 196), 30, th.warn, "midtop")
        done, total = game.simon_progress
        self.bar(surf, (130, 250, 700, 30), done / total if total else 0, th.alert, 24)
        self.t(surf, f"ABORT CODES ACCEPTED  {done}/{total or '?'}", (W // 2, 290), 24, th.fg, "midtop")
        if self.timer_visible:
            self.t(surf, fmt_time(game.remaining), (W // 2, 330), 44, th.alert, "midtop", face="timer")
        self.draw_feed(surf, (12, 418, W - 24, 110), now, size=19)

    # ---------------------------------------------------------------------- finale
    def draw_finale(self, surf, game: Game, now: float):
        th = self.th
        self.header(surf, game, now, alert=True)
        self.hazard(surf, (0, 31, W, 12), th.warn, now * 0.6)
        self.t(surf, "MANUAL OVERRIDE AUTHORISED", (W // 2, 58), 44, th.warn, "midtop")
        self.t(surf, "REFER TO OPERATOR MANUAL", (W // 2, 106), 26, th.fg, "midtop")
        self.draw_timer(surf, game, now, pygame.Rect(180, 148, 600, 170), big=132)
        m = game.modules.get("WIRES")
        if m and not m.online:
            self.t(surf, "OVERRIDE PANEL: NO LINK", (W // 2, 340), 22, th.alert, "midtop")
        self.hazard(surf, (0, 394, W, 10), th.warn, -now * 0.6)
        self.draw_feed(surf, (12, 418, W - 24, 110), now, size=19)

    # ---------------------------------------------------------------------- result
    def draw_result(self, surf, game: Game, now: float, win: bool):
        th = self.th
        col = th.hi if win else th.alert
        if win:
            self.emblem(surf, (W // 2, 70), 36, th.fg)
            self.t(surf, "DETONATION ABORTED", (W // 2, 112), 64, col, "midtop")
            who = self.client or "CREW"
            self.t(surf, f"CONTAINMENT RESTORED  //  {who} PERFORMANCE LOGGED", (W // 2, 178), 24, th.fg, "midtop")
        else:
            self.hazard(surf, (0, 0, W, 16), th.alert, now)
            self.t(surf, "CONTAINMENT FAILURE", (W // 2, 60), 68, col, "midtop")
            self.t(surf, game.result_reason.upper(), (W // 2, 132), 28, th.warn, "midtop")
            self.t(surf, "SIMULATION TERMINATED", (W // 2, 168), 24, th.fg, "midtop")
        r = pygame.Rect(120, 220, 720, 300)
        self.box(surf, r, title="MISSION LOG")
        stats = (f"TIME {fmt_time(game.t)}    PENALTIES {fmt_time(game.penalty)}    "
                 f"ERRORS {game.strikes}    REMAINING {fmt_time(max(0, game.remaining))}")
        self.t(surf, stats, (r.centerx, r.top + 16), 22, th.hi, "midtop")
        skip = ("link", "cartridge released", "cartridge seated", "paused", "resumed", "instability",
                "key turned")
        evs = [e for e in game.events if not any(k in e.text.lower() for k in skip)][-12:]
        for i, e in enumerate(evs):
            cx = r.left + 24 + (i // 6) * 350
            cy = r.top + 52 + (i % 6) * 38
            self.t(surf, fmt_time(e.t), (cx, cy), 20, th.dim, glow=False)
            for j, ln in enumerate(th.wrap(e.text.upper(), 20, 270)[:2]):
                self.t(surf, ln, (cx + 62, cy + j * 17), 20, th.fg, glow=False)

    # ------------------------------------------------------------------- overlays
    def draw_flash(self, surf, game: Game, now: float):
        th = self.th
        f = game.flash
        col = {"ok": th.hi, "warn": th.warn, "alert": th.alert}.get(f.style, th.fg)
        r = pygame.Rect(0, 0, int(th.width(f.text, 44)) + 44, 64)
        r.center = (W // 2, 360) if game.phase == Phase.FINALE else CONSOLE.center
        self.fill(surf, th.bg, r)
        self.outline(surf, col, r, 2)
        self.t(surf, f.text, r.center, 44, col, "center")

    def draw_paused(self, surf, now: float):
        th = self.th
        r = pygame.Rect(230, 200, 500, 120)
        self.fill(surf, th.bg, r)
        self.box(surf, r, th.warn)
        self.t(surf, "TRANSMISSION SUSPENDED", r.center, 40, th.warn, "center")
