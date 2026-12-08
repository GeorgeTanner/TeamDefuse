"""CRT post-processing: light scanlines, vignette, rolling bar, flicker, glitch bands, static.

The frame is normally drawn at the monitor's native resolution, so no upscaling happens
and text stays crisp; the effects are kept subtle on purpose (strengths in [display]).
If display.render_scale makes the frame smaller than the window, it is scaled up smoothly.
Overlays are pre-rendered once.
"""
from __future__ import annotations

import math
import random

import pygame


def _strength(v, default: float) -> float:
    """Config value -> 0..1 (accepts old true/false settings)."""
    if isinstance(v, bool):
        return default if v else 0.0
    try:
        return max(0.0, min(1.0, float(v)))
    except (TypeError, ValueError):
        return default


class CRT:
    def __init__(self, logical: tuple[int, int], window: tuple[int, int], cfg) -> None:
        self.logical = logical
        self.window = window
        self.cfg = cfg
        self.rng = random.Random()
        lw, lh = logical
        ww, wh = window
        s = min(ww / lw, wh / lh)
        self.out_size = (round(lw * s), round(lh * s))
        self.native = self.out_size == tuple(logical)
        self.offset = ((ww - self.out_size[0]) // 2, (wh - self.out_size[1]) // 2)
        self.scaled = None if self.native else pygame.Surface(self.out_size).convert()
        self.px = lh / 540                     # native pixels per layout unit
        self.flicker = bool(cfg.get_path("display.flicker", True))
        self.overlay = self._overlay(_strength(cfg.get_path("display.scanlines", 0.18), 0.18),
                                     _strength(cfg.get_path("display.vignette", 0.35), 0.35))
        # Flicker = occasionally use a slightly darker copy of the overlay: same cost as the
        # overlay itself (a full-screen subtract would cost ~10x more at 1080p).
        self.overlay_dim = None
        if self.flicker:
            if self.overlay is None:
                self.overlay = pygame.Surface(self.out_size).convert()
                self.overlay.fill((255, 255, 255))
            self.overlay_dim = self.overlay.copy()
            self.overlay_dim.fill((246, 246, 246), special_flags=pygame.BLEND_RGB_MULT)
        self.glitch_on = bool(cfg.get_path("display.glitch", True))
        self.noise = [self._noise_frame() for _ in range(4)]

    def _overlay(self, scan: float, vig: float) -> pygame.Surface | None:
        """One RGB surface multiplied over the frame: scanlines x vignette.
        A single BLEND_RGB_MULT blit is much cheaper than per-pixel-alpha blits."""
        if scan <= 0 and vig <= 0:
            return None
        w, h = self.out_size
        surf = pygame.Surface((w, h)).convert()
        surf.fill((255, 255, 255))
        if scan > 0:
            period = max(2, round(self.out_size[1] / 540))   # one scanline per layout row
            k = int(255 * (1 - scan))
            for y in range(0, h, period):
                pygame.draw.line(surf, (k, k, k), (0, y), (w, y))
        if vig > 0:
            sw, sh = 160, 90
            small = pygame.Surface((sw, sh))
            for y in range(sh):
                for x in range(sw):
                    dx = (x - sw / 2) / (sw / 2)
                    dy = (y - sh / 2) / (sh / 2)
                    d = math.sqrt(dx * dx * 0.8 + dy * dy)
                    k = 255 - int(max(0.0, min(1.0, (d - 0.6) / 0.7)) ** 1.8 * 255 * vig)
                    small.set_at((x, y), (k, k, k))
            surf.blit(pygame.transform.smoothscale(small, (w, h)), (0, 0), special_flags=pygame.BLEND_RGB_MULT)
        return surf

    def _noise_frame(self) -> pygame.Surface:
        sw, sh = 240, 135
        surf = pygame.Surface((sw, sh))
        for y in range(sh):
            for x in range(sw):
                v = self.rng.randint(0, 255)
                surf.set_at((x, y), (v, v, v))
        return surf

    def static(self, target: pygame.Surface, amount: float, frame: int) -> None:
        """Blend TV static over the frame (0..1)."""
        if amount <= 0:
            return
        n = pygame.transform.scale(self.noise[frame % len(self.noise)], target.get_size())
        n.set_alpha(int(255 * min(1.0, amount)))
        target.blit(n, (0, 0))

    def present(self, src: pygame.Surface, screen: pygame.Surface, glitch: float, now: float) -> None:
        lw, lh = src.get_size()
        px = self.px
        # Faint rolling refresh bar
        y = int((now * 60 * px) % (lh + 120 * px)) - int(60 * px)
        src.fill((4, 7, 5), pygame.Rect(0, y, lw, int(40 * px)), special_flags=pygame.BLEND_RGB_ADD)

        # Glitch: displaced horizontal slices, more often as the AI degrades
        if self.glitch_on and glitch > 0 and self.rng.random() < glitch * 0.35:
            for _ in range(self.rng.randint(1, 1 + int(glitch * 4))):
                h = int(self.rng.randint(2, 6 + int(glitch * 24)) * px)
                y0 = self.rng.randint(0, lh - h)
                dx = int(self.rng.randint(-int(8 + glitch * 40), int(8 + glitch * 40)) * px)
                strip = src.subsurface((0, y0, lw, h)).copy()
                src.blit(strip, (dx, y0))

        out = src
        if not self.native:
            pygame.transform.smoothscale(src, self.out_size, self.scaled)
            out = self.scaled
        overlay = self.overlay
        if self.overlay_dim is not None and self.rng.random() < 0.18:
            overlay = self.overlay_dim
        if overlay is not None:
            out.blit(overlay, (0, 0), special_flags=pygame.BLEND_RGB_MULT)
        if self.offset != (0, 0):
            screen.fill((0, 0, 0))
        screen.blit(out, self.offset)
