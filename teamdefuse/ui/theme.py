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
    def __init__(self, name: str = "green") -> None:
        self.c = PALETTES.get(name, PALETTES["green"])
        self._fonts: dict[tuple[str, int], pygame.font.Font] = {}
        self._cache: OrderedDict = OrderedDict()

    def __getattr__(self, item):  # theme.fg, theme.alert …
        c = self.__dict__.get("c", {})
        if item in c:
            return c[item]
        raise AttributeError(item)

    def font(self, size: int, face: str = "vt") -> pygame.font.Font:
        key = (face, size)
        f = self._fonts.get(key)
        if f is None:
            path = ASSET_DIR / "fonts" / ("VT323-Regular.ttf" if face == "vt" else "ShareTechMono-Regular.ttf")
            try:
                f = pygame.font.Font(str(path), size)
            except (OSError, FileNotFoundError):
                f = pygame.font.SysFont("dejavusansmono,liberationmono,monospace", int(size * 0.8))
            self._fonts[key] = f
        return f

    def text(self, s: str, size: int, colour, glow: bool = True, face: str = "vt") -> pygame.Surface:
        key = (s, size, colour, glow, face)
        surf = self._cache.get(key)
        if surf is not None:
            self._cache.move_to_end(key)
            return surf
        f = self.font(size, face)
        main = f.render(s, False, colour)
        if glow:
            g = tuple(max(0, int(ch * 0.35)) for ch in colour)
            halo = f.render(s, False, g)
            w, h = main.get_size()
            surf = pygame.Surface((w + 4, h + 4), pygame.SRCALPHA)
            for dx, dy in ((0, 2), (4, 2), (2, 0), (2, 4), (1, 1), (3, 3), (1, 3), (3, 1)):
                surf.blit(halo, (dx, dy), special_flags=pygame.BLEND_RGB_MAX)
            surf.blit(main, (2, 2))
        else:
            surf = main
        self._cache[key] = surf
        if len(self._cache) > 600:
            self._cache.popitem(last=False)
        return surf

    def wrap(self, s: str, size: int, width: int, face: str = "vt") -> list[str]:
        key = ("wrap", s, size, width, face)
        hit = self._cache.get(key)
        if hit is None:
            hit = self._cache[key] = self._wrap(s, size, width, face)
        return hit

    def _wrap(self, s: str, size: int, width: int, face: str) -> list[str]:
        f = self.font(size, face)
        lines: list[str] = []
        for para in s.split("\n"):
            cur = ""
            for word in para.split(" "):
                trial = f"{cur} {word}".strip()
                if f.size(trial)[0] <= width or not cur:
                    cur = trial
                else:
                    lines.append(cur)
                    cur = word
            lines.append(cur)
        return lines
