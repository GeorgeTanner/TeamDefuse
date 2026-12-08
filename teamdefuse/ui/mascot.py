"""The operator: a small line-drawn mascot (headset, jumpsuit) who reacts to the game.

Drawn from vector primitives in phosphor green, so it stays crisp at any resolution and
needs no image files. It replaces on-screen AI text: the AI is heard, the operator is seen.

Moods:
    idle     thumbs up, gentle bob, blinks
    happy    both arms up, sparkles             (solve, cartridge seated, code accepted)
    worried  hand behind head, sweat drop       (wrong code, strike, wrong answer)
    panic    arms flailing, open mouth, jitter  (self-destruct running)
    tense    arms folded tight, flat mouth      (finale)
    cheer    jumping, arms up, big grin         (win)
    dead     X eyes, smoke                      (lose)
    wave     waving                             (standby)
"""
from __future__ import annotations

import math


def draw(r, surf, cx: float, feet: float, mood: str, now: float, scale: float = 1.0) -> None:
    """Draw the operator standing on (cx, feet), in layout units. `r` is the Renderer
    (its line/circle/arc helpers scale to native resolution)."""
    th = r.th
    fg, bg, dim = th.fg, th.bg, th.dim
    k = scale
    lw = 2.2 * k

    # body motion
    bob = math.sin(now * 2.2) * 1.2 * k
    dx = 0.0
    if mood == "cheer":
        bob = -abs(math.sin(now * 5.0)) * 9 * k
    elif mood == "panic":
        bob = math.sin(now * 17) * 1.5 * k
        dx = math.sin(now * 23) * 1.5 * k
    elif mood == "dead":
        bob = 0.0
    x0, y0 = cx + dx, feet + bob

    def P(x, y):
        return (x0 + x * k, y0 + y * k)

    # legs + shoes
    r.line(surf, fg, P(-6, -28), P(-9, -2), lw)
    r.line(surf, fg, P(6, -28), P(9, -2), lw)
    r.line(surf, fg, P(-14, -1), P(-7, -1), lw)
    r.line(surf, fg, P(7, -1), P(14, -1), lw)

    # jumpsuit
    r.rounded(surf, bg, fg, (x0 - 13 * k, y0 - 58 * k, 26 * k, 31 * k), 6 * k, lw)
    r.line(surf, dim, P(-12, -35), P(12, -35), lw * 0.7)          # belt
    r.circle(surf, fg, P(-5, -50), 2.2 * k, 0)                     # badge
    r.line(surf, dim, P(3, -56), P(3, -37), lw * 0.6)              # zip

    # arms (shoulders at y -54)
    L, R = P(-12, -53), P(12, -53)
    if mood in ("happy", "cheer"):
        for side in (-1, 1):
            hand = P(side * 24, -78 + math.sin(now * 8 + side) * 2)
            r.line(surf, fg, P(side * 12, -53), hand, lw)
            r.circle(surf, fg, hand, 3 * k, 0)
    elif mood == "panic":
        for side in (-1, 1):
            a = math.sin(now * 14 + side * 1.7) * 0.6
            hand = (P(side * 12, -53)[0] + side * 16 * k * math.cos(a),
                    P(side * 12, -53)[1] - 22 * k * abs(math.cos(a)) - 6 * k)
            r.line(surf, fg, P(side * 12, -53), hand, lw)
            r.circle(surf, fg, hand, 3 * k, 0)
    elif mood == "worried":
        r.line(surf, fg, L, P(-17, -34), lw)                          # left arm down
        r.circle(surf, fg, P(-17, -33), 3 * k, 0)
        r.line(surf, fg, R, P(22, -66), lw)                           # right hand behind head
        r.line(surf, fg, P(22, -66), P(14, -82), lw)
        r.circle(surf, fg, P(14, -82), 3 * k, 0)
    elif mood == "tense":
        r.line(surf, fg, L, P(-15, -42), lw)
        r.line(surf, fg, P(-15, -42), P(8, -44), lw)                  # folded across chest
        r.line(surf, fg, R, P(15, -46), lw)
        r.line(surf, fg, P(15, -46), P(-8, -48), lw)
    elif mood == "dead":
        r.line(surf, fg, L, P(-16, -30), lw)
        r.line(surf, fg, R, P(16, -30), lw)
    elif mood == "wave":
        r.line(surf, fg, L, P(-17, -34), lw)
        r.circle(surf, fg, P(-17, -33), 3 * k, 0)
        a = math.sin(now * 6) * 0.45
        elbow = P(26, -58)
        hand = (elbow[0] + 7 * k + 6 * k * math.sin(a), elbow[1] - 14 * k * math.cos(a))
        r.line(surf, fg, R, elbow, lw)
        r.line(surf, fg, elbow, hand, lw)
        r.circle(surf, fg, hand, 3.2 * k, 0)
    else:  # idle: thumbs up
        r.line(surf, fg, L, P(-17, -34), lw)
        r.circle(surf, fg, P(-17, -33), 3 * k, 0)
        r.line(surf, fg, R, P(22, -46), lw)
        r.line(surf, fg, P(22, -46), P(23, -60), lw)
        r.circle(surf, fg, P(23, -61), 3.4 * k, 0)
        r.line(surf, fg, P(23, -63), P(23, -70), lw)                  # thumb

    # head
    hc = P(0, -74)
    r.circle(surf, bg, hc, 15.5 * k, 0)
    r.circle(surf, fg, hc, 15.5 * k, lw)
    # headset: band, ear cups, mic
    r.arc(surf, fg, (hc[0] - 18 * k, hc[1] - 19 * k, 36 * k, 36 * k), math.radians(15), math.radians(165), lw)
    r.circle(surf, fg, P(-16.5, -73), 4 * k, 0)
    r.circle(surf, fg, P(16.5, -73), 4 * k, 0)
    r.line(surf, fg, P(-15, -69), P(-7, -63), lw * 0.8)
    r.circle(surf, fg, P(-6, -63), 1.8 * k, 0)

    # face
    blink = (now % 3.7) < 0.13
    ey = -77
    if mood == "dead":
        for ex in (-6, 6):
            r.line(surf, fg, P(ex - 3, ey - 3), P(ex + 3, ey + 3), lw * 0.8)
            r.line(surf, fg, P(ex - 3, ey + 3), P(ex + 3, ey - 3), lw * 0.8)
    elif mood in ("happy", "cheer"):
        for ex in (-6, 6):                                             # ^ ^ eyes
            r.line(surf, fg, P(ex - 3, ey + 1), P(ex, ey - 2), lw * 0.8)
            r.line(surf, fg, P(ex, ey - 2), P(ex + 3, ey + 1), lw * 0.8)
    elif blink and mood not in ("panic",):
        for ex in (-6, 6):
            r.line(surf, fg, P(ex - 3, ey), P(ex + 3, ey), lw * 0.8)
    else:
        er = 3.0 if mood == "panic" else 2.2
        for ex in (-6, 6):
            r.circle(surf, fg, P(ex, ey), er * k, 0)
    if mood == "worried":                                              # raised brows
        r.line(surf, fg, P(-9, -83), P(-3, -85), lw * 0.7)
        r.line(surf, fg, P(3, -85), P(9, -83), lw * 0.7)
    if mood == "tense":                                                # frown brows
        r.line(surf, fg, P(-9, -84), P(-3, -82), lw * 0.7)
        r.line(surf, fg, P(3, -82), P(9, -84), lw * 0.7)

    my = -68
    if mood in ("happy", "cheer", "idle", "wave"):
        w = 7 if mood != "cheer" else 8
        r.arc(surf, fg, (x0 - w * k, y0 + (my - 7) * k, 2 * w * k, 9 * k), math.radians(200), math.radians(340), lw * 0.8)
    elif mood == "panic":
        r.circle(surf, fg, P(0, my + 1), 3.2 * k, lw * 0.8)
    elif mood == "worried":
        pts = [P(-5, my), P(-2, my - 1.5), P(1, my), P(4, my - 1.5)]
        for a, b in zip(pts, pts[1:]):
            r.line(surf, fg, a, b, lw * 0.7)
    else:
        r.line(surf, fg, P(-4, my), P(4, my), lw * 0.8)

    # extras
    if mood == "happy":
        for i, (sx, sy) in enumerate(((-30, -90), (30, -84), (-26, -58))):
            s = 3 + 2 * abs(math.sin(now * 5 + i))
            c = P(sx, sy)
            r.line(surf, th.hi, (c[0] - s * k, c[1]), (c[0] + s * k, c[1]), lw * 0.7)
            r.line(surf, th.hi, (c[0], c[1] - s * k), (c[0], c[1] + s * k), lw * 0.7)
    elif mood == "worried":
        c = P(19, -86 + (now * 12) % 8)                                # sweat drop
        r.polygon(surf, th.hi, [(c[0], c[1] - 4 * k), (c[0] - 2.5 * k, c[1] + 1 * k), (c[0] + 2.5 * k, c[1] + 1 * k)])
        r.circle(surf, th.hi, (c[0], c[1] + 1.2 * k), 2.5 * k, 0)
    elif mood == "dead":
        for i in range(3):                                             # smoke wisps
            t = (now * 0.8 + i / 3) % 1.0
            base = P(-8 + i * 8, -91 - t * 12)
            for j in range(3):
                a = (base[0] + math.sin(now * 3 + i + j) * 3 * k, base[1] - j * 4 * k)
                b = (base[0] + math.sin(now * 3 + i + j + 1) * 3 * k, base[1] - (j + 1) * 4 * k)
                r.line(surf, dim, a, b, lw * 0.7)
