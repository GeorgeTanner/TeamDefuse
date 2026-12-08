"""The operator: an emoji-style face with big eyes that watch the screen.

Drawn from vector primitives in phosphor green, so it is crisp at any size and needs no
image files. It replaces on-screen AI text: the AI is heard, the face reacts.

The pupils glance around on their own (quick saccades between random points), and the
renderer can point them somewhere (`look`, a direction in -1..1): at the console while the
team is typing, up at the timer when it gets urgent.

Moods:
    idle     relaxed smile, looking around, blinks
    wave     friendly smile with the odd wink              (standby)
    happy    eyes closed in a grin, sparkles               (solve, cartridge seated)
    worried  raised brows, wobbly mouth, sweat drop        (wrong code, strike)
    panic    huge pupils darting, open mouth, sweat, shake (self-destruct)
    tense    narrowed eyes, frown, flat mouth              (finale, last 5 minutes)
    cheer    big open grin, bouncing                       (win)
    dead     X eyes, flat mouth                            (lose)
"""
from __future__ import annotations

import math
import random


def _saccade(now: float, period: float, spread: float = 1.0) -> tuple[float, float]:
    """Stateless glance: hold a random point, then snap quickly to the next."""
    b = int(now / period)
    frac = (now / period) - b

    def target(i: int) -> tuple[float, float]:
        rnd = random.Random(i * 7919)
        a = rnd.uniform(0, 2 * math.pi)
        d = rnd.uniform(0.15, 1.0) * spread
        return math.cos(a) * d, math.sin(a) * d * 0.7

    p0, p1 = target(b - 1), target(b)
    k = min(1.0, frac / 0.08)                 # 80 ms snap, like a real eye movement
    return p0[0] + (p1[0] - p0[0]) * k, p0[1] + (p1[1] - p0[1]) * k


def draw(r, surf, cx: float, cy: float, R: float, mood: str, now: float,
         look: tuple[float, float] | None = None) -> None:
    """Draw the face centred on (cx, cy) with radius R (layout units)."""
    th = r.th
    fg, bg, hi, dim = th.fg, th.bg, th.hi, th.dim
    lw = max(1.6, R * 0.055)

    # whole-face motion
    if mood == "cheer":
        cy -= abs(math.sin(now * 5.0)) * R * 0.18
    elif mood == "panic":
        cx += math.sin(now * 31) * R * 0.04
        cy += math.sin(now * 23) * R * 0.03
    else:
        cy += math.sin(now * 1.8) * R * 0.025

    # face
    r.circle(surf, th.panel, (cx, cy), R, 0)
    r.circle(surf, fg, (cx, cy), R, lw)

    # where the eyes point
    if look is not None and mood not in ("dead", "panic"):
        lx, ly = look
        jx, jy = _saccade(now, 0.9, 0.15)      # tiny jitter while watching
        lx, ly = lx + jx, ly + jy
    elif mood == "panic":
        lx, ly = _saccade(now, 0.35, 1.0)      # darting
    elif mood == "worried":
        lx, ly = _saccade(now, 1.6, 0.6)
        ly = 0.5 + ly * 0.3                    # glancing down
    else:
        lx, ly = _saccade(now, 2.2, 1.0)
    n = math.hypot(lx, ly)
    if n > 1:
        lx, ly = lx / n, ly / n

    # eyes
    ew, eh = R * 0.30, R * 0.38                # half-width / half-height of each eye
    ey = cy - R * 0.14
    blink = (now % 4.1) < 0.12 and mood not in ("panic", "dead")
    wink = mood == "wave" and (now % 6.0) < 0.35
    for side in (-1, 1):
        ex = cx + side * R * 0.36
        rect = (ex - ew, ey - eh, 2 * ew, 2 * eh)
        if mood == "dead":
            s = ew * 0.75
            r.line(surf, fg, (ex - s, ey - s), (ex + s, ey + s), lw * 1.2)
            r.line(surf, fg, (ex - s, ey + s), (ex + s, ey - s), lw * 1.2)
            continue
        if mood in ("happy", "cheer"):         # ^ ^ closed, smiling eyes
            r.arc(surf, fg, (ex - ew * 0.8, ey - eh * 0.2, ew * 1.6, eh * 1.2),
                  math.radians(20), math.radians(160), lw * 1.3)
            continue
        if blink or (wink and side == 1):
            r.line(surf, fg, (ex - ew * 0.8, ey + eh * 0.1), (ex + ew * 0.8, ey + eh * 0.1), lw * 1.2)
            continue
        # eye white + outline
        pygame_ellipse(r, surf, hi if mood != "tense" else dim, rect)
        pygame_ellipse(r, surf, bg, (rect[0] + lw * 0.6, rect[1] + lw * 0.6,
                                     rect[2] - lw * 1.2, rect[3] - lw * 1.2))
        # pupil
        pr = R * (0.17 if mood == "panic" else 0.13)
        px = ex + lx * (ew - pr - lw)
        py = ey + ly * (eh - pr - lw)
        r.circle(surf, hi, (px, py), pr, 0)
        r.circle(surf, bg, (px - pr * 0.35, py - pr * 0.35), pr * 0.3, 0)   # glint
        if mood == "tense":                    # heavy upper lids: narrowed eyes
            r.fill(surf, th.panel, (ex - ew - 1, ey - eh - 1, 2 * ew + 2, eh * 0.85))
            r.line(surf, fg, (ex - ew, ey - eh * 0.15), (ex + ew, ey - eh * 0.15), lw * 1.2)

    # brows (inner end raised = worried/panic, inner end lowered = tense/angry)
    by = ey - eh - R * 0.07
    bw = ew * 0.65
    for side in (-1, 1):
        bx = cx + side * R * 0.36
        inner, outer = bx - side * bw, bx + side * bw
        if mood in ("worried", "panic"):
            lift = R * (0.06 if mood == "panic" else 0.02)
            r.line(surf, fg, (inner, by - lift - R * 0.07), (outer, by - lift + R * 0.03), lw)
        elif mood == "tense":
            r.line(surf, fg, (inner, by + R * 0.09), (outer, by - R * 0.02), lw * 1.2)

    # mouth
    my = cy + R * 0.42
    mw = R * 0.36
    if mood in ("idle", "wave"):
        r.arc(surf, fg, (cx - mw, my - R * 0.22, 2 * mw, R * 0.3), math.radians(200), math.radians(340), lw)
    elif mood == "happy":
        r.arc(surf, fg, (cx - mw * 1.1, my - R * 0.3, 2.2 * mw, R * 0.42), math.radians(190), math.radians(350), lw * 1.2)
    elif mood == "cheer":                       # open D-shaped grin
        pts = [(cx - mw * 1.1, my - R * 0.1)]
        for i in range(13):
            a = math.radians(180 + 180 * i / 12)
            pts.append((cx + math.cos(a) * mw * 1.1, my - R * 0.1 - math.sin(a) * R * 0.32))
        r.polygon(surf, hi, pts)
    elif mood == "panic":
        o = R * 0.14 + abs(math.sin(now * 9)) * R * 0.04
        r.circle(surf, bg, (cx, my), o, 0)
        r.circle(surf, fg, (cx, my), o, lw)
    elif mood == "worried":
        pts = [(cx - mw + i * mw / 3, my + (R * 0.04 if i % 2 else -R * 0.04)) for i in range(7)]
        for a, b in zip(pts, pts[1:]):
            r.line(surf, fg, a, b, lw)
    elif mood == "dead":
        r.line(surf, fg, (cx - mw * 0.8, my), (cx + mw * 0.8, my), lw * 1.2)
    else:  # tense
        r.line(surf, fg, (cx - mw * 0.7, my + R * 0.02), (cx + mw * 0.7, my - R * 0.02), lw * 1.2)

    # extras
    if mood in ("worried", "panic"):           # sweat drop sliding down the temple
        t = (now * (1.6 if mood == "panic" else 0.8)) % 1.0
        dx, dy = cx + R * 0.78, cy - R * 0.45 + t * R * 0.5
        s = R * 0.09
        r.polygon(surf, hi, [(dx, dy - s * 1.8), (dx - s, dy), (dx + s, dy)])
        r.circle(surf, hi, (dx, dy + s * 0.2), s, 0)
    if mood == "happy":
        for i, (sx, sy) in enumerate(((-1.25, -0.8), (1.25, -0.6), (1.15, 0.75))):
            s = R * (0.07 + 0.05 * abs(math.sin(now * 5 + i)))
            p = (cx + sx * R, cy + sy * R)
            r.line(surf, hi, (p[0] - s, p[1]), (p[0] + s, p[1]), lw * 0.8)
            r.line(surf, hi, (p[0], p[1] - s), (p[0], p[1] + s), lw * 0.8)


def pygame_ellipse(r, surf, colour, rect) -> None:
    import pygame
    pygame.draw.ellipse(surf, colour, r.R(rect))
