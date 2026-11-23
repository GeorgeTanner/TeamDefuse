"""CRT post-processing: glitch bands, rolling bar, flicker, scale-up, scanlines, vignette.

Everything is drawn at a low logical resolution (960x540) and scaled up with nearest
neighbour, which keeps the Qualcomm CPU happy and gives chunky terminal pixels.
Overlays are pre-rendered once at window size.
"""
from __future__ import annotations

import math
import random

import pygame


class CRT:
    def __init__(self, logical: tuple[int, int], window: tuple[int, int], cfg) -> None:
        self.logical = logical
        self.window = window
        self.cfg = cfg
        self.rng = random.Random()
        lw, lh = logical
        ww, wh = window
        s = min(ww / lw, wh / lh)
        self.scale = s
        self.out_size = (int(lw * s), int(lh * s))
        self.offset = ((ww - self.out_size[0]) // 2, (wh - self.out_size[1]) // 2)
        self.scaled = pygame.Surface(self.out_size).convert()
        self.overlay = self._overlay(bool(cfg.get_path("display.scanlines", True)),
                                     bool(cfg.get_path("display.vignette", True)))
        self.flicker = bool(cfg.get_path("display.flicker", True))
        self.glitch_on = bool(cfg.get_path("display.glitch", True))
        self.noise = [self._noise_frame() for _ in range(4)]

    def _overlay(self, scan: bool, vig: bool) -> pygame.Surface | None:
        """One RGB surface multiplied over the frame: scanlines x vignette.
        A single BLEND_RGB_MULT blit is much cheaper than two per-pixel-alpha blits."""
        if not (scan or vig):
            return None
        w, h = self.out_size
        surf = pygame.Surface((w, h)).convert()
        surf.fill((255, 255, 255))
        if scan:
            period = max(2, round(self.scale))
            for y in range(0, h, period):
                pygame.draw.line(surf, (150, 150, 150), (0, y), (w, y))
                if period >= 3:
                    pygame.draw.line(surf, (215, 215, 215), (0, y + 1), (w, y + 1))
        if vig:
            sw, sh = 160, 90
            small = pygame.Surface((sw, sh))
            for y in range(sh):
                for x in range(sw):
                    dx = (x - sw / 2) / (sw / 2)
                    dy = (y - sh / 2) / (sh / 2)
                    d = math.sqrt(dx * dx * 0.8 + dy * dy)
                    k = 255 - int(max(0.0, min(1.0, (d - 0.55) / 0.75)) ** 1.6 * 235)
                    small.set_at((x, y), (k, k, k))
            surf.blit(pygame.transform.smoothscale(small, (w, h)), (0, 0), special_flags=pygame.BLEND_RGB_MULT)
        return surf

    def _noise_frame(self) -> pygame.Surface:
        sw, sh = 160, 90
        surf = pygame.Surface((sw, sh))
        for y in range(sh):
            for x in range(sw):
                v = self.rng.randint(0, 255)
                surf.set_at((x, y), (v, v, v))
        return surf

    def static(self, target: pygame.Surface, amount: float, frame: int) -> None:
        """Blend TV static over the logical surface (0..1)."""
        if amount <= 0:
            return
        n = pygame.transform.scale(self.noise[frame % len(self.noise)], self.logical)
        n.set_alpha(int(255 * min(1.0, amount)))
        target.blit(n, (0, 0))

    def present(self, src: pygame.Surface, screen: pygame.Surface, glitch: float, now: float) -> None:
        lw, lh = self.logical
        # Rolling brighter band (classic CRT refresh bar)
        y = int((now * 60) % (lh + 120)) - 60
        band = pygame.Rect(0, y, lw, 46)
        src.fill((7, 11, 8), band, special_flags=pygame.BLEND_RGB_ADD)

        # Glitch: horizontally displaced slices, more often as the AI degrades
        if self.glitch_on and glitch > 0 and self.rng.random() < glitch * 0.35:
            for _ in range(self.rng.randint(1, 1 + int(glitch * 4))):
                h = self.rng.randint(2, 6 + int(glitch * 24))
                y0 = self.rng.randint(0, lh - h)
                dx = self.rng.randint(-int(8 + glitch * 40), int(8 + glitch * 40))
                strip = src.subsurface((0, y0, lw, h)).copy()
                src.blit(strip, (dx, y0))

        if self.flicker:
            k = self.rng.randint(0, 6)
            if k:
                src.fill((k, k, k), special_flags=pygame.BLEND_RGB_SUB)

        pygame.transform.scale(src, self.out_size, self.scaled)
        if self.overlay is not None:
            self.scaled.blit(self.overlay, (0, 0), special_flags=pygame.BLEND_RGB_MULT)
        if self.offset != (0, 0):
            screen.fill((0, 0, 0))
        screen.blit(self.scaled, self.offset)
