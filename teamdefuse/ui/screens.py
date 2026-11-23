"""Draws every game screen onto the logical (960x540) surface."""
from __future__ import annotations

import math
import random

import pygame

from ..game import Game, ModState, Phase, SimonState
from .theme import BUTTON_COLOURS, Theme

W, H = 960, 540
ORDER = ["PASSWORD", "LIGHTBOARD", "RADIO", "CAPTCHA", "SIMON", "WIRES"]
GLYPHS = "#%&@$*!?/\\<>=+~^"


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
        self.unit = str(cfg.get_path("branding.unit_name", ""))
        self.timer_visible = bool(cfg.get_path("timer.visible", True)) and bool(cfg.get_path("timer.enabled", True))
        self.frame = 0

    # ------------------------------------------------------------------ primitives
    def t(self, surf, s, pos, size=22, colour=None, anchor="topleft", glow=True, face="vt"):
        img = self.th.text(s, size, colour or self.th.fg, glow, face)
        r = img.get_rect(**{anchor: pos})
        surf.blit(img, r)
        return r

    def box(self, surf, rect, colour=None, title: str = "", fill=True, corners=True):
        rect = pygame.Rect(rect)
        c = colour or self.th.dim
        if fill:
            surf.fill(self.th.panel, rect)
        pygame.draw.rect(surf, c, rect, 1)
        if corners:
            L = 8
            hc = self.th.fg if colour is None else colour
            for (x, y), (dx, dy) in (((rect.left, rect.top), (1, 1)), ((rect.right - 1, rect.top), (-1, 1)),
                                     ((rect.left, rect.bottom - 1), (1, -1)), ((rect.right - 1, rect.bottom - 1), (-1, -1))):
                pygame.draw.line(surf, hc, (x, y), (x + L * dx, y), 2)
                pygame.draw.line(surf, hc, (x, y), (x, y + L * dy), 2)
        if title:
            img = self.th.text(f" {title} ", 18, c if colour else self.th.fg, False)
            bg = pygame.Rect(rect.left + 14, rect.top - img.get_height() // 2, img.get_width(), img.get_height())
            surf.fill(self.th.bg, bg)
            surf.blit(img, bg)

    def bar(self, surf, rect, frac, colour=None, segments=20):
        rect = pygame.Rect(rect)
        pygame.draw.rect(surf, self.th.faint, rect, 1)
        inner = rect.inflate(-4, -4)
        n = max(1, segments)
        gap = 2
        sw = (inner.width - gap * (n - 1)) / n
        lit = int(round(max(0.0, min(1.0, frac)) * n))
        for i in range(n):
            r = pygame.Rect(inner.left + i * (sw + gap), inner.top, max(1, sw), inner.height)
            surf.fill((colour or self.th.fg) if i < lit else self.th.faint, r)

    def hazard(self, surf, rect, colour, phase: float = 0.0):
        rect = pygame.Rect(rect)
        surf.fill(self.th.bg, rect)
        prev = surf.get_clip()
        surf.set_clip(rect)
        step = 28
        off = int(phase * step) % step
        for x in range(rect.left - rect.height - step + off, rect.right + step, step):
            pts = [(x, rect.bottom), (x + 14, rect.bottom), (x + 14 + rect.height, rect.top), (x + rect.height, rect.top)]
            pygame.draw.polygon(surf, colour, pts)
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
            pygame.draw.polygon(surf, colour, pts, 2 if k == 0 else 1)
        pygame.draw.circle(surf, colour, (cx, cy + 4), int(r * 0.2), 2)
        pygame.draw.line(surf, colour, (cx - r * 1.4, cy + r * 0.62), (cx + r * 1.4, cy + r * 0.62), 1)

    # ----------------------------------------------------------------------- frame
    def draw(self, surf: pygame.Surface, game: Game, audio, now: float, crt=None) -> float:
        """Draw one frame. Returns the glitch amount for the CRT pass."""
        self.frame += 1
        surf.fill(self.th.bg)
        ph = game.phase
        glitch = [0.04, 0.15, 0.4][min(game.tier, 2)]
        if ph == Phase.BOOT:
            self.draw_boot(surf, game, now)
        elif ph == Phase.STANDBY:
            self.draw_standby(surf, game, now)
        elif ph == Phase.INTRO:
            self.draw_intro(surf, game, audio, now)
        elif ph in (Phase.RUNNING, Phase.FINALE):
            if game.simon == SimonState.ACTIVE:
                self.draw_simon(surf, game, audio, now)
                glitch = max(glitch, 0.3)
            elif ph == Phase.FINALE:
                self.draw_finale(surf, game, audio, now)
                glitch = max(glitch, 0.2)
            else:
                self.draw_running(surf, game, audio, now)
            if game.paused:
                self.draw_paused(surf, now)
        elif ph == Phase.WIN:
            self.draw_result(surf, game, audio, now, win=True)
            glitch = 0.0
        elif ph == Phase.LOSE:
            age = now - game.phase_since
            self.draw_result(surf, game, audio, now, win=False)
            if crt is not None and age < 3.0:
                crt.static(surf, 1.0 - age / 3.5, self.frame)
            glitch = 1.0 if age < 3 else 0.25
        if game.flash and ph in (Phase.RUNNING, Phase.FINALE) and not game.paused:
            self.draw_flash(surf, game, now)
        return glitch

    # ------------------------------------------------------------------------ boot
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
        y = 40
        self.t(surf, self.corp, (40, y), 34, th.hi)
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
        if self.blink(now, 2):
            self.t(surf, "_", (40, y + 4), 22, th.fg)

    # --------------------------------------------------------------------- standby
    def draw_standby(self, surf, game: Game, now: float):
        th = self.th
        pulse = 0.5 + 0.5 * math.sin(now * 1.6)
        col = tuple(int(a + (b - a) * pulse) for a, b in zip(th.dim, th.fg))
        self.emblem(surf, (W // 2, 120), 52, col)
        self.t(surf, self.corp, (W // 2, 200), 40, th.hi, "midtop")
        self.t(surf, self.unit, (W // 2, 242), 24, th.dim, "midtop")
        self.t(surf, "STATUS: SECURE", (W // 2, 284), 28, th.fg, "midtop")
        if self.blink(now, 0.8):
            self.t(surf, "AWAITING AUTHORISATION", (W // 2, 318), 28, th.warn, "midtop")

        # Pre-flight check for the facilitator
        r = pygame.Rect(150, 380, 660, 104)
        self.box(surf, r, title="PRE-FLIGHT CHECK")
        x, y = r.left + 20, r.top + 18
        for i, m in enumerate(game.bus_modules):
            cx = x + (i % 2) * 320
            cy = y + (i // 2) * 24
            ok = m.online and m.reported != "FAULT"
            status = "NO CARRIER" if not m.online else ("CHECK BOARD" if m.reported == "FAULT" else "LINKED")
            self.t(surf, f"{m.label:<16}", (cx, cy), 20, th.fg, glow=False)
            self.t(surf, status, (cx + 190, cy), 20, th.hi if ok else th.alert, glow=False)
        y += ((len(game.bus_modules) + 1) // 2) * 24 + 4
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
    def draw_intro(self, surf, game: Game, audio, now: float):
        th = self.th
        self.hazard(surf, (0, 0, W, 14), th.warn, now * 0.5)
        self.t(surf, f"INCOMING TRANSMISSION // {self.ai}", (W // 2, 40), 34, th.warn, "midtop")
        cur = audio.voice.current if audio else None
        text = cur.text if cur and cur.trigger == "intro" else ""
        if cur and text:
            frac = min(1.0, (now - cur.start) / max(0.1, cur.duration * 0.85))
            shown = text[: int(len(text) * frac)]
        else:
            shown = text
        y = 120
        for line in self.th.wrap(shown, 30, 800):
            self.t(surf, line, (80, y), 30, th.fg)
            y += 36
        if self.blink(now, 2):
            self.t(surf, "_", (80, y), 30, th.fg)
        left = max(0.0, game.intro_duration - (now - game.phase_since))
        self.bar(surf, (80, 470, 800, 18), 1 - left / max(1, game.intro_duration), th.dim, 40)
        self.t(surf, "ARMING SEQUENCE", (80, 448), 20, th.dim, glow=False)
        self.hazard(surf, (0, H - 14, W, 14), th.warn, -now * 0.5)

    # --------------------------------------------------------------------- running
    def header(self, surf, game: Game, now: float, alert=False):
        th = self.th
        c = th.alert if alert else th.fg
        surf.fill(th.panel, (0, 0, W, 30))
        pygame.draw.line(surf, c, (0, 30), (W, 30), 1)
        amt = [0.0, 0.02, 0.08][min(game.tier, 2)] if self.rng.random() < 0.3 else 0.0
        self.t(surf, self.corp + "  //  " + self.corrupt(self.ai, amt), (12, 4), 22, c)
        links = sum(1 for m in game.bus_modules if m.online)
        total = len(game.bus_modules)
        status = f"LINK {links}/{total}"
        self.t(surf, status, (W - 12, 4), 22, c if links == total else th.warn, "topright")
        self.t(surf, f"SESSION {fmt_time(game.t)}", (W - 140, 4), 22, th.dim, "topright")

    def draw_running(self, surf, game: Game, audio, now: float):
        th = self.th
        self.header(surf, game, now)
        self.draw_subsystems(surf, game, now, pygame.Rect(12, 46, 300, 262))
        self.draw_bays(surf, game, now, pygame.Rect(12, 322, 300, 78))
        self.draw_timer(surf, game, now, pygame.Rect(326, 46, 622, 118))
        console = pygame.Rect(326, 178, 622, 222)
        if game.modules["CAPTCHA"].state == ModState.ACTIVE and game.captcha.key_on:
            self.draw_captcha(surf, game, now, console)
        elif game.modules["PASSWORD"].state == ModState.ACTIVE:
            self.draw_password(surf, game, now, console)
        else:
            self.draw_directives(surf, game, now, console)
        self.draw_transcript(surf, audio, now, pygame.Rect(12, 414, 936, 114))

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
            done, total = m.progress
            if total and m.state == ModState.ACTIVE:
                self.bar(surf, (r.left + 14, y + 24, r.width - 28, 8), done / total, th.dim, 16)
            y += 40

    def draw_bays(self, surf, game: Game, now: float, r: pygame.Rect):
        th = self.th
        self.box(surf, r, title="CARTRIDGE BAYS")
        n = game.slot_count
        bw = (r.width - 28 - (n - 1) * 10) // n
        for i in range(n):
            b = pygame.Rect(r.left + 14 + i * (bw + 10), r.top + 18, bw, 46)
            if game.slot_locked[i]:
                surf.fill(th.dim, b)
                pygame.draw.rect(surf, th.hi, b, 1)
                self.t(surf, "LOCKED", b.center, 20, th.bg, "center", glow=False)
            elif game.slots[i]:
                pygame.draw.rect(surf, th.warn, b, 2)
                self.t(surf, "SEATING", b.center, 18, th.warn, "center")
            else:
                pygame.draw.rect(surf, th.faint, b, 1)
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
                self.t(surf, label, (r.centerx, r.centery + 4), big, col, "center")
            if game.penalty > 0:
                self.t(surf, f"PENALTIES -{fmt_time(game.penalty)}", (r.right - 12, r.bottom - 6), 18, th.warn, "bottomright", glow=False)
            if game.strikes:
                self.t(surf, f"ERRORS {game.strikes}", (r.left + 12, r.bottom - 6), 18, th.warn, "bottomleft", glow=False)
        else:
            self.t(surf, "DEVICE ARMED", (r.centerx, r.centery), 56, col, "center")

    def draw_password(self, surf, game: Game, now: float, r: pygame.Rect):
        th = self.th
        pw = game.password
        denied = now < pw.denied_until
        self.box(surf, r, th.alert if denied else None, title="ACCESS CONTROL")
        self.t(surf, pw.prompt, (r.left + 24, r.top + 24), 28, th.fg)
        field = pygame.Rect(r.left + 24, r.top + 74, r.width - 48, 64)
        pygame.draw.rect(surf, th.alert if denied else th.dim, field, 2)
        if denied:
            if self.blink(now, 3):
                self.t(surf, "ACCESS DENIED", field.center, 48, th.alert, "center")
        else:
            if pw.show_length:
                n = max(pw.target_len, len(pw.buffer.replace(" ", "")))
                chars = list(pw.buffer.replace(" ", "")) + ["_"] * (n - len(pw.buffer.replace(" ", "")))
                s = " ".join(chars[:n])
            else:
                s = pw.buffer + ("_" if self.blink(now, 2) else " ")
            self.t(surf, s, (field.left + 16, field.centery), 46, th.hi, "midleft")
        if pw.feedback:
            self.t(surf, "LAST MATCH:  " + " ".join(pw.feedback), (r.left + 24, r.top + 150), 24, th.warn)
        self.t(surf, f"ATTEMPTS LOGGED: {pw.attempts}", (r.left + 24, r.bottom - 12), 20, th.dim, "bottomleft", glow=False)
        self.t(surf, "[ENTER] SUBMIT   [BKSP] CORRECT", (r.right - 24, r.bottom - 12), 20, th.dim, "bottomright", glow=False)

    def draw_captcha(self, surf, game: Game, now: float, r: pygame.Rect):
        th = self.th
        cp = game.captcha
        q = cp.current
        self.box(surf, r, title=f"IDENTITY VERIFICATION {cp.index + 1}/{len(cp.questions)}")
        if q is None:
            return
        y = r.top + 22
        for line in th.wrap(q.text, 28, r.width - 48):
            self.t(surf, line, (r.left + 24, y), 28, th.hi)
            y += 30
        y += 8
        colw = (r.width - 48) // 2
        for i, opt in enumerate(q.options):
            cx = r.left + 24 + (i % 2) * colw
            cy = y + (i // 2) * 40
            name = cp.buttons[i] if i < len(cp.buttons) else "?"
            sw = pygame.Rect(cx, cy + 4, 26, 26)
            surf.fill(BUTTON_COLOURS.get(name.upper(), th.fg), sw)
            pygame.draw.rect(surf, th.hi, sw, 1)
            self.t(surf, opt, (cx + 38, cy), 28, th.fg)
        if cp.revealed:
            self.t(surf, "DECRYPTED: " + "  |  ".join(cp.revealed), (r.left + 24, r.bottom - 10), 18, th.warn, "bottomleft", glow=False)

    def draw_directives(self, surf, game: Game, now: float, r: pygame.Rect):
        th = self.th
        self.box(surf, r, title="PRIORITY DIRECTIVES")
        items = []
        for name, text in (("LIGHTBOARD", "STABILISE POWER GRID"), ("RADIO", "DECRYPT INBOUND SIGNAL"),
                           ("CAPTCHA", "VERIFY CREW IDENTITY")):
            m = game.modules.get(name)
            if m:
                items.append((text, m.state == ModState.SOLVED, m.state == ModState.LOCKED))
        n = sum(game.slot_locked)
        items.append((f"SEAT CARTRIDGES  {n}/{game.slot_count}", n >= game.slot_count, False))
        y = r.top + 22
        for text, done, locked in items:
            mark = "[X]" if done else "[ ]"
            col = th.dim if done else (th.faint if locked else th.fg)
            self.t(surf, f"{mark}  {text}", (r.left + 24, y), 28, col)
            if done:
                fw = th.font(28).size(f"{mark}  {text}")[0]
                pygame.draw.line(surf, th.dim, (r.left + 70, y + 16), (r.left + 26 + fw, y + 16), 2)
            y += 36
        if game.captcha.revealed:
            self.t(surf, "SWITCHBOARD KEY: " + "  |  ".join(game.captcha.revealed), (r.left + 24, r.bottom - 10),
                   18, th.warn, "bottomleft", glow=False)

    def draw_transcript(self, surf, audio, now: float, r: pygame.Rect):
        th = self.th
        self.box(surf, r, title=f"{self.ai} //")
        if audio is None:
            return
        tr = audio.voice.transcript
        cur = audio.voice.current
        lines: list[tuple[str, tuple]] = []
        for sp in tr[-4:]:
            if sp is cur:
                frac = min(1.0, (now - sp.start) / max(0.1, sp.duration * 0.85))
                text = sp.text[: int(len(sp.text) * frac)]
                col = th.hi
            else:
                text, col = sp.text, th.dim
            for ln in th.wrap("> " + text, 22, r.width - 40):
                lines.append((ln, col))
        y = r.bottom - 12
        for ln, col in reversed(lines[-4:]):
            self.t(surf, ln, (r.left + 18, y), 22, col, "bottomleft")
            y -= 24
        if cur and self.blink(now, 2):
            pygame.draw.rect(surf, th.hi, (r.right - 24, r.bottom - 26, 10, 16))

    # ----------------------------------------------------------------------- simon
    def draw_simon(self, surf, game: Game, audio, now: float):
        th = self.th
        pulse = 0.5 + 0.5 * math.sin(now * 6)
        tint = tuple(int(c * 0.25 * pulse) for c in th.alert)
        surf.fill(tint)
        self.hazard(surf, (0, 0, W, 22), th.alert, now)
        self.hazard(surf, (0, 392, W, 14), th.alert, -now)
        self.t(surf, "SELF-DESTRUCT SEQUENCE", (W // 2, 46), 64, th.alert, "midtop")
        self.t(surf, "ENGAGED" if self.blink(now, 1.5) else "", (W // 2, 112), 64, th.hi, "midtop")
        mode = "ABBREVIATED " if game.simon_mode == "SHORT" else ""
        self.t(surf, f"{mode}ALL HANDS  //  MATCH YOUR SYMBOL", (W // 2, 196), 30, th.warn, "midtop")
        done, total = game.simon_progress
        self.bar(surf, (130, 250, 700, 30), done / total if total else 0, th.alert, 24)
        self.t(surf, f"ABORT CODES ACCEPTED  {done}/{total or '?'}", (W // 2, 290), 24, th.fg, "midtop")
        if self.timer_visible:
            self.t(surf, fmt_time(game.remaining), (W // 2, 330), 44, th.alert, "midtop")
        self.draw_transcript(surf, audio, now, pygame.Rect(12, 414, 936, 114))

    # ---------------------------------------------------------------------- finale
    def draw_finale(self, surf, game: Game, audio, now: float):
        th = self.th
        self.header(surf, game, now, alert=True)
        self.hazard(surf, (0, 31, W, 12), th.warn, now * 0.6)
        self.t(surf, "MANUAL OVERRIDE AUTHORISED", (W // 2, 58), 44, th.warn, "midtop")
        self.t(surf, "SEVER THE CORRECT CONTROL LINES  //  ALL CREW", (W // 2, 106), 26, th.fg, "midtop")
        self.draw_timer(surf, game, now, pygame.Rect(180, 148, 600, 170), big=132)
        m = game.modules.get("WIRES")
        if m and m.progress[1]:
            self.bar(surf, (180, 334, 600, 22), m.progress[0] / m.progress[1], th.warn, 30)
            self.t(surf, f"LINES CLEARED {m.progress[0]}/{m.progress[1]}", (W // 2, 360), 22, th.fg, "midtop")
        elif m and not m.online:
            self.t(surf, "OVERRIDE PANEL: NO LINK", (W // 2, 340), 22, th.alert, "midtop")
        self.hazard(surf, (0, 394, W, 10), th.warn, -now * 0.6)
        self.draw_transcript(surf, audio, now, pygame.Rect(12, 414, 936, 114))

    # ---------------------------------------------------------------------- result
    def draw_result(self, surf, game: Game, audio, now: float, win: bool):
        th = self.th
        col = th.hi if win else th.alert
        if win:
            self.emblem(surf, (W // 2, 70), 36, th.fg)
            self.t(surf, "DETONATION ABORTED", (W // 2, 112), 64, col, "midtop")
            self.t(surf, "CONTAINMENT RESTORED  //  CREW PERFORMANCE LOGGED", (W // 2, 178), 24, th.fg, "midtop")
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
        skip = ("link", "cartridge released", "cartridge seated", "paused", "resumed", "instability")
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
        img = th.text(f.text, 44, col)
        r = img.get_rect(center=(W // 2 + 162, 290)).inflate(40, 24)
        r.clamp_ip(pygame.Rect(326, 178, 622, 222))
        surf.fill(th.bg, r)
        pygame.draw.rect(surf, col, r, 2)
        surf.blit(img, img.get_rect(center=r.center))

    def draw_paused(self, surf, now: float):
        th = self.th
        r = pygame.Rect(230, 200, 500, 120)
        surf.fill(th.bg, r)
        self.box(surf, r, th.warn)
        self.t(surf, "TRANSMISSION SUSPENDED", r.center, 40, th.warn, "center")
