"""Colours, fonts and cached text rendering for the phosphor-terminal look."""
from __future__ import annotations

from collections import OrderedDict

import pygame

from ..config import ASSET_DIR

PALETTES = {
    "green": dict(
        bg=(3, 10, 6), panel=(6, 20, 11), faint=(16, 52, 28), dim=(34, 120, 62),
        fg=(90, 255, 130), hi=(190, 255, 205), warn=(255, 190, 50), alert=(255, 64, 48),
        glow=(20, 90, 40),
    ),
    "amber": dict(
        bg=(10, 6, 2), panel=(22, 13, 3), faint=(60, 36, 6), dim=(150, 92, 10),
        fg=(255, 176, 20), hi=(255, 225, 150), warn=(255, 240, 140), alert=(255, 70, 40),
        glow=(90, 55, 5),
    ),
}

BUTTON_COLOURS = {
    "RED": (230, 50, 40), "GREEN": (60, 220, 90), "BLUE": (60, 130, 255),
    "YELLOW": (250, 210, 40), "WHITE": (230, 230, 230), "ORANGE": (255, 140, 30),
}


class Theme:
    """Fonts and text rendering. Sizes are given in layout units (the 960x540 design grid);
    text is rendered at `scale` times that, i.e. at the screen's native resolution, with
    antialiasing, so it stays crisp on the 14" monitor."""

    def __init__(self, name: str = "green", scale: float = 1.0, glow: float = 0.3) -> None:
        self.c = PALETTES.get(name, PALETTES["green"])
        self.scale = scale
        self.glow = glow                  # 0 = none; 0.3 = faint phosphor bloom
        self._fonts: dict[tuple[str, int], pygame.font.Font] = {}
        self._cache: OrderedDict = OrderedDict()

    def __getattr__(self, item):  # theme.fg, theme.alert …
        c = self.__dict__.get("c", {})
        if item in c:
            return c[item]
        raise AttributeError(item)

    def font(self, size: int, face: str = "vt") -> pygame.font.Font:
        px = max(6, round(size * self.scale))
        key = (face, px)
        f = self._fonts.get(key)
        if f is None:
            path = ASSET_DIR / "fonts" / ("VT323-Regular.ttf" if face == "vt" else "ShareTechMono-Regular.ttf")
            try:
                f = pygame.font.Font(str(path), px)
            except (OSError, FileNotFoundError):
                f = pygame.font.SysFont("dejavusansmono,liberationmono,monospace", int(px * 0.8))
            self._fonts[key] = f
        return f

    def text(self, s: str, size: int, colour, glow: bool = True, face: str = "vt") -> pygame.Surface:
        """Native-resolution text surface (with per-pixel alpha)."""
        key = (s, size, colour, glow, face)
        surf = self._cache.get(key)
        if surf is not None:
            self._cache.move_to_end(key)
            return surf
        f = self.font(size, face)
        main = self._render(f, s, colour)
        if glow and self.glow > 0 and s.strip():
            # Thin bloom: a dim copy nudged one native pixel each way, under crisp text.
            g = tuple(int(ch * self.glow) for ch in colour)
            halo = self._render(f, s, g)
            o = max(1, round(self.scale * 0.6))
            w, h = main.get_size()
            surf = pygame.Surface((w + 2 * o, h + 2 * o), pygame.SRCALPHA)
            for dx, dy in ((0, o), (2 * o, o), (o, 0), (o, 2 * o)):
                surf.blit(halo, (dx, dy), special_flags=pygame.BLEND_RGBA_MAX)
            surf.blit(main, (o, o))
        else:
            surf = main
        self._cache[key] = surf
        if len(self._cache) > 800:
            self._cache.popitem(last=False)
        return surf

    @staticmethod
    def _render(f: pygame.font.Font, s: str, colour) -> pygame.Surface:
        """Render text exactly as typed. The font would merge pairs like "fi" / "fl" into a
        single ligature glyph, which must not happen for passwords: such strings are
        rendered in pieces split between the letters and joined (monospace, so widths add up)."""
        parts, start = [], 0
        for i in range(1, len(s)):
            if s[i - 1] == "f" and s[i] in "filt":
                parts.append(s[start:i])
                start = i
        if not parts:
            return f.render(s, True, colour)
        parts.append(s[start:])
        imgs = [f.render(p, True, colour) for p in parts]
        out = pygame.Surface((sum(i.get_width() for i in imgs), max(i.get_height() for i in imgs)), pygame.SRCALPHA)
        x = 0
        for img in imgs:
            out.blit(img, (x, 0))
            x += img.get_width()
        return out

    def width(self, s: str, size: int, face: str = "vt") -> float:
        """Text width in layout units."""
        return self.font(size, face).size(s)[0] / self.scale

    def wrap(self, s: str, size: int, width: int, face: str = "vt") -> list[str]:
        key = ("wrap", s, size, width, face)
        hit = self._cache.get(key)
        if hit is None:
            hit = self._cache[key] = self._wrap(s, size, width, face)
        return hit

    def _wrap(self, s: str, size: int, width: int, face: str) -> list[str]:
        lines: list[str] = []
        for para in s.split("\n"):
            cur = ""
            for word in para.split(" "):
                trial = f"{cur} {word}".strip()
                if self.width(trial, size, face) <= width or not cur:
                    cur = trial
                else:
                    lines.append(cur)
                    cur = word
            lines.append(cur)
        return lines
