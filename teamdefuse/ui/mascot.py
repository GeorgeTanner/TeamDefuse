"""The operator: an original retro-cartoon character (1950s rubber-hose style) who reacts to
the game. Head with side-parted hair, ears, a radio headset and boom mic, shirt collar;
big expressive eyes, brows and mouth.

Animation is smooth because nothing snaps: every feature (gaze, eyelids, brows, mouth
shape, head tilt, squash, the thumbs-up hand...) has its own state that eases toward the
target pose of the current mood. Blinks, glances and breathing run on their own. While an
AI voice line is playing the mouth moves, so the operator is the face of the AI.

Drawn with vector shapes on a supersampled canvas and scaled down smoothly, so every edge
is anti-aliased and it stays crisp at any size. Phosphor-green palette from the theme.

Moods: idle, wave, happy, worried, panic, tense, cheer, dead (see POSES).
"""
from __future__ import annotations

import math
import random

import pygame

SS = 2              # supersampling factor
CANVAS = 2.9        # canvas side, in head radii

# Target pose for each mood. Every value is eased toward, never jumped to.
BASE = dict(curve=0.35, open=0.0, width=1.0, lid=0.12, squint=0.0, brow_y=0.0, brow_tilt=0.0,
            blush=0.0, sweat=0.0, hand=0.0, pupil=1.0, eye=1.0, tilt=0.0, dead=0.0)
POSES = {
    "idle":    {},
    "wave":    dict(curve=0.6, open=0.25, squint=0.2, brow_y=-0.6, blush=0.4, hand=1.0, tilt=0.06),
    "happy":   dict(curve=0.95, open=0.55, squint=0.55, brow_y=-0.5, blush=1.0, hand=1.0, lid=0.0),
    "worried": dict(curve=-0.45, open=0.08, width=0.8, lid=0.05, brow_y=-0.3, brow_tilt=-1.0, sweat=1.0),
    "panic":   dict(curve=-0.3, open=0.9, width=0.6, lid=0.0, brow_y=-1.0, brow_tilt=-0.7, sweat=1.0,
                    pupil=0.55, eye=1.15),
    "tense":   dict(curve=-0.25, width=0.75, lid=0.38, brow_y=0.5, brow_tilt=0.9),
    "cheer":   dict(curve=1.0, open=0.95, squint=0.75, brow_y=-0.8, blush=1.0, hand=1.0, width=1.1, lid=0.0),
    "dead":    dict(curve=-0.3, open=0.25, width=0.7, lid=0.0, dead=1.0, tilt=0.15),
}
SPEED = dict(hand=5.0, dead=4.0, sweat=4.0)   # ease rates (1/s); default 8


def _lerp(a, b, t):
    return a + (b - a) * t


def _mix(c1, c2, t):
    return tuple(int(_lerp(a, b, t)) for a, b in zip(c1, c2))


def _bez(p0, p1, p2, n=14):
    return [((1 - t) ** 2 * p0[0] + 2 * (1 - t) * t * p1[0] + t * t * p2[0],
             (1 - t) ** 2 * p0[1] + 2 * (1 - t) * t * p1[1] + t * t * p2[1])
            for t in (i / n for i in range(n + 1))]


def _ell(cx, cy, rx, ry, n=40):
    return [(cx + rx * math.cos(2 * math.pi * i / n), cy + ry * math.sin(2 * math.pi * i / n)) for i in range(n)]


class Face:
    def __init__(self, seed: int | None = None) -> None:
        self.rng = random.Random(seed)
        self.p = dict(BASE)
        self.look = [0.0, 0.0]
        self.look_target = [0.0, 0.0]
        self.next_glance = 0.0
        self.blink_at = 2.0
        self.last = None
        self._canvas: dict[int, pygame.Surface] = {}

    # ------------------------------------------------------------------ animation
    def update(self, now: float, mood: str, look=None, speaking: bool = False) -> None:
        dt = 0.0 if self.last is None else max(0.0, min(0.1, now - self.last))
        self.last = now
        target = dict(BASE, **POSES.get(mood, {}))
        if speaking and mood not in ("dead",):
            # lip flap while an AI voice line plays
            target["open"] = 0.12 + 0.4 * abs(math.sin(now * 11.0) * math.sin(now * 7.3 + 1))
            target["width"] = min(target["width"], 0.9)
        target["tilt"] += self.look[0] * 0.06
        for k, v in target.items():
            rate = SPEED.get(k, 8.0)
            self.p[k] += (v - self.p[k]) * (1 - math.exp(-dt * rate))

        # where to look: given direction, or natural glances
        if look is not None and mood not in ("panic", "dead"):
            self.look_target = [look[0], look[1]]
        elif now >= self.next_glance:
            if mood == "panic":
                hold, spread = self.rng.uniform(0.25, 0.5), 1.0
            else:
                hold, spread = self.rng.uniform(1.2, 3.2), 0.85
            a = self.rng.uniform(0, 2 * math.pi)
            d = spread * math.sqrt(self.rng.random())
            self.look_target = [math.cos(a) * d, math.sin(a) * d * 0.7]
            if mood == "worried":
                self.look_target[1] = 0.6
            if self.rng.random() < 0.3 and mood not in ("panic",):
                self.look_target = [0.0, 0.0]          # back to the room
            self.next_glance = now + hold
        lrate = 16.0 if mood == "panic" else 9.0
        for i in (0, 1):
            self.look[i] += (self.look_target[i] - self.look[i]) * (1 - math.exp(-dt * lrate))

        if now >= self.blink_at + 0.2:
            self.blink_at = now + self.rng.uniform(2.2, 5.5)

    def blink(self, now: float) -> float:
        t = now - self.blink_at
        return math.sin(math.pi * t / 0.18) if 0 <= t < 0.18 else 0.0

    # ------------------------------------------------------------------ drawing
    def draw(self, r, surf, cx: float, cy: float, R: float, mood: str, now: float,
             look=None, speaking: bool = False) -> None:
        self.update(now, mood, look, speaking)
        th = r.th
        p = self.p
        u = R * r.s * SS
        side = max(8, int(u * CANVAS))
        canvas = self._canvas.get(side)
        if canvas is None:
            canvas = self._canvas[side] = pygame.Surface((side, side), pygame.SRCALPHA)
        canvas.fill((0, 0, 0, 0))
        c0 = side / 2

        # whole-head motion: breathing squash, bounce, shake, tilt
        sq = 0.012 * math.sin(now * 1.6)
        ox = oy = 0.0
        if mood == "cheer":
            b = abs(math.sin(now * 5.0))
            oy -= b * 0.12
            sq += (b - 0.5) * 0.05
        if mood == "panic":
            ox += math.sin(now * 33) * 0.025
            oy += math.sin(now * 27) * 0.015
        sx, sy = 1 - sq * 0.5, 1 + sq
        ca, sa = math.cos(p["tilt"]), math.sin(p["tilt"])

        def T(x, y):
            x, y = x * sx, y * sy
            x, y = x * ca - y * sa, x * sa + y * ca
            return (c0 + (x + ox) * u, c0 + (y + oy - 0.08) * u)

        def poly(col, pts):
            if len(pts) >= 3:
                pygame.draw.polygon(canvas, col, [T(*q) for q in pts])

        def stroke(col, pts, w, closed=False):
            px = [T(*q) for q in pts]
            wpx = max(1, int(w * u))
            pygame.draw.lines(canvas, col, closed, px, wpx)
            for q in ([px[0], px[-1]] if not closed else []):   # round caps
                pygame.draw.circle(canvas, col, q, wpx / 2)

        bg, panel, faint, dim, fg, hi = th.bg, th.panel, th.faint, th.dim, th.fg, th.hi
        skin = _mix(panel, faint, 0.65)
        lw = 0.045
        fx, fy = self.look[0] * 0.07, self.look[1] * 0.05     # features follow the gaze a little

        # ---- shoulders, neck and collar (behind the head)
        body = [(-1.0, 1.6), (-0.95, 1.22)] + _bez((-0.95, 1.22), (-0.7, 0.98), (-0.28, 0.98), 10) \
            + _bez((0.28, 0.98), (0.7, 0.98), (0.95, 1.22), 10) + [(1.0, 1.6)]
        poly(dim, body)
        stroke(fg, body[1:-1], lw)
        poly(skin, [(-0.2, 0.7), (0.2, 0.7), (0.21, 1.1), (-0.21, 1.1)])
        stroke(fg, [(-0.2, 0.75), (-0.21, 1.06)], lw)
        stroke(fg, [(0.2, 0.75), (0.21, 1.06)], lw)
        for s in (-1, 1):
            col = [(s * 0.21, 0.98), (s * 0.02, 1.2), (s * 0.4, 1.17)]
            poly(hi, col)
            stroke(fg, col, lw, closed=True)

        # ---- ears
        for s in (-1, 1):
            ear = _ell(s * 0.84, 0.08, 0.13, 0.2, 24)
            poly(skin, ear)
            stroke(fg, ear, lw, closed=True)

        # ---- head
        head = []
        for i in range(64):
            a = 2 * math.pi * i / 64
            x, y = math.cos(a) * 0.84, math.sin(a) * 0.96
            if y > 0:
                x *= 1 - 0.17 * y * y
            head.append((x, y))
        poly(skin, head)
        stroke(fg, head, lw * 1.2, closed=True)

        # ---- hair: side part with a swept fringe
        top = [(math.cos(a) * 0.88, math.sin(a) * 1.0)
               for a in (math.radians(185 + i * 170 / 30) for i in range(31))]
        line = _bez((0.86, -0.3), (0.45, -0.56), (-0.05, -0.7)) + _bez((-0.05, -0.7), (-0.5, -0.82), (-0.87, -0.3))[1:]
        hair = top + line
        poly(dim, hair)
        stroke(fg, hair, lw, closed=True)
        stroke(fg, _bez((0.28, -0.86), (0.05, -0.8), (-0.08, -0.66)), lw * 0.7)   # shine / part
        stroke(fg, _bez((0.55, -0.7), (0.35, -0.6), (0.2, -0.52)), lw * 0.6)

        # ---- eyes
        dead = p["dead"] > 0.5
        blink = self.blink(now) if mood not in ("panic", "dead") else 0.0
        ey = -0.07 + fy
        rx, ry = 0.19 * p["eye"], 0.23 * p["eye"]
        for s in (-1, 1):
            ex = s * 0.3 + fx
            if dead:
                k = 0.13
                stroke(fg, [(ex - k, ey - k), (ex + k, ey + k)], lw * 1.3)
                stroke(fg, [(ex - k, ey + k), (ex + k, ey - k)], lw * 1.3)
                continue
            white = _ell(ex, ey, rx, ry, 40)
            poly(hi, white)
            ir = 0.105 * (0.8 + 0.2 * p["pupil"])
            ix = ex + self.look[0] * (rx - ir - 0.01)
            iy = ey + self.look[1] * (ry - ir - 0.01)
            iris = _ell(ix, iy, ir, ir, 28)
            poly(dim, iris)
            stroke(fg, iris, lw * 0.6, closed=True)
            pr = 0.055 * p["pupil"]
            poly(bg, _ell(ix, iy, pr, pr, 20))
            poly(hi, _ell(ix - 0.035, iy - 0.04, 0.025, 0.025, 12))
            # upper lid (blink + mood), lower lid (smile squint)
            lid = max(p["lid"], blink)
            if lid > 0.01:
                ly = ey - ry + 2 * ry * lid
                poly(skin, [(x, min(y, ly)) for x, y in white])
                half = rx * math.sqrt(max(0.0, 1 - ((ly - ey) / ry) ** 2))
                if half > 0.01:
                    stroke(fg, _bez((ex - half, ly), (ex, ly + 0.03 * (1 - lid)), (ex + half, ly), 8), lw)
            if p["squint"] > 0.01:
                lo = ey + ry - 2 * ry * 0.6 * p["squint"]
                poly(skin, [(x, max(y, lo)) for x, y in white])
                half = rx * math.sqrt(max(0.0, 1 - ((lo - ey) / ry) ** 2))
                if half > 0.01:
                    stroke(fg, _bez((ex - half, lo), (ex, lo - 0.035), (ex + half, lo), 8), lw * 0.8)
            stroke(fg, white, lw, closed=True)

        # ---- brows
        for s in (-1, 1):
            base = -0.42 + p["brow_y"] * 0.07 + fy
            inner = (s * 0.12 + fx, base + p["brow_tilt"] * 0.08)
            outer = (s * 0.5 + fx, base - p["brow_tilt"] * 0.02 + 0.02)
            mid = ((inner[0] + outer[0]) / 2, min(inner[1], outer[1]) - 0.05)
            stroke(fg, _bez(inner, mid, outer, 10), 0.06)

        # ---- nose
        stroke(fg, _bez((0.03 + fx * 1.2, 0.08 + fy), (0.12 + fx, 0.25 + fy), (-0.03 + fx, 0.23 + fy), 10), lw * 0.9)

        # ---- cheeks (cartoon hatching when happy)
        if p["blush"] > 0.25:
            k = p["blush"]
            for s in (-1, 1):
                for j in range(3):
                    x0 = s * 0.52 + (j - 1) * 0.06 + fx * 0.5
                    stroke(dim, [(x0 - 0.025 * k, 0.33 + fy), (x0 + 0.025 * k, 0.24 + fy)], lw * 0.7)

        # ---- mouth
        mx, my = fx * 0.8, 0.47 + fy * 0.6
        w = 0.3 * p["width"]
        c, o = p["curve"], p["open"]
        L, Rr = (mx - w, my - c * 0.09), (mx + w, my - c * 0.09)
        upper = _bez(L, (mx, my + c * 0.07 - o * 0.05), Rr, 16)
        lower = _bez(Rr, (mx, my + c * 0.1 + o * 0.42 + 0.02), L, 16)
        if o < 0.06:
            stroke(fg, _bez(L, (mx, my + c * 0.085), Rr, 16), lw * 1.1)
        else:
            poly(bg, upper + lower)
            if o > 0.3:                                       # teeth
                d = min(0.07, o * 0.09)
                teeth = upper + [(x, y + d) for x, y in upper[::-1]]
                poly(hi, teeth)
            if o > 0.45:                                      # tongue
                mid_low = lower[len(lower) // 2]
                tw = w * 0.5
                tongue = [q for q in lower if abs(q[0] - mx) < tw]
                if len(tongue) >= 3:
                    tongue = tongue + [(mx - tw * 0.8, mid_low[1] - 0.1 * o),
                                       (mx, mid_low[1] - 0.16 * o), (mx + tw * 0.8, mid_low[1] - 0.1 * o)][::-1]
                    poly(dim, tongue)
            stroke(fg, upper + lower, lw * 1.1, closed=True)
        for q in (L, Rr):                                     # dimples
            pygame.draw.circle(canvas, fg, T(*q), max(1, lw * 0.6 * u))

        # ---- headset: band, ear cups, boom mic
        band = [(math.cos(a) * 0.97, math.sin(a) * 1.12 - 0.02)
                for a in (math.radians(192 + i * 156 / 30) for i in range(31))]
        stroke(fg, band, 0.1)
        stroke(dim, band, 0.055)
        for s in (-1, 1):
            cup = _ell(s * 0.9, 0.06, 0.13, 0.21, 28)
            poly(dim, cup)
            stroke(fg, cup, lw, closed=True)
        boom = _bez((-0.86, 0.22), (-0.78, 0.62), (-0.36, 0.56), 14)
        stroke(fg, boom, 0.045)
        tip = _ell(-0.33, 0.56, 0.06, 0.045, 16)
        poly(dim, tip)
        stroke(fg, tip, lw * 0.8, closed=True)

        # ---- sweat drop
        if p["sweat"] > 0.3:
            t = (now * (1.4 if mood == "panic" else 0.7)) % 1.0
            k = p["sweat"] * 0.07
            dx, dy = 0.74, -0.42 + t * 0.35
            drop = [(dx, dy - k * 1.8)] + [(dx + k * math.cos(a), dy + k * math.sin(a))
                                          for a in (math.radians(-20 + i * 220 / 12) for i in range(13))]
            poly(hi, drop)

        # ---- thumbs-up hand rising from the bottom right
        if p["hand"] > 0.03:
            h = p["hand"]
            hx = 1.02
            hy = 1.55 - 0.78 * h + 0.03 * math.sin(now * 3)
            cuff = [(hx - 0.17, hy + 0.14), (hx + 0.17, hy + 0.14), (hx + 0.17, hy + 0.32), (hx - 0.17, hy + 0.32)]
            poly(hi, cuff)
            stroke(fg, cuff, lw, closed=True)
            fist = _ell(hx, hy, 0.2, 0.17, 30)
            poly(skin, fist)
            stroke(fg, fist, lw, closed=True)
            for j in range(3):
                stroke(fg, [(hx - 0.02, hy - 0.08 + j * 0.07), (hx + 0.17, hy - 0.08 + j * 0.07)], lw * 0.7)
            thumb = _ell(hx - 0.06, hy - 0.24, 0.065, 0.14, 20)
            poly(skin, thumb)
            stroke(fg, thumb, lw, closed=True)

        # ---- smooth downscale (anti-aliasing) and place
        out = int(side / SS)
        img = pygame.transform.smoothscale(canvas, (out, out))
        surf.blit(img, img.get_rect(center=r.pt((cx, cy))))
