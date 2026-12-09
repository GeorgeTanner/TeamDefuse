"""Render every operator mood (after its animation settles) to one PNG.
    python tools/mascot_sheet.py [out.png]"""
import os
import sys
from pathlib import Path

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import pygame  # noqa: E402

from teamdefuse.config import load_config  # noqa: E402
from teamdefuse.ui import mascot  # noqa: E402
from teamdefuse.ui.screens import Renderer  # noqa: E402
from teamdefuse.ui.theme import Theme  # noqa: E402

MOODS = ["idle", "wave", "happy", "worried", "panic", "tense", "cheer", "dead"]


def main() -> None:
    out = sys.argv[1] if len(sys.argv) > 1 else "operator_moods.png"
    pygame.init()
    pygame.display.set_mode((8, 8))
    th = Theme("green", 2.0, 0.3)
    r = Renderer(load_config(), th)
    cell = 170
    surf = pygame.Surface((int(cell * 4 * 2), int(cell * 2 * 2)))
    surf.fill(th.bg)
    for i, m in enumerate(MOODS):
        face = mascot.Face(seed=i)
        t = 10.0
        for _ in range(90):                      # let the pose settle (3 s at 30 fps)
            t += 1 / 30
            face.update(t, m)
        cx, cy = cell * (i % 4) + cell / 2, cell * (i // 4) + cell / 2 - 12
        face.draw(r, surf, cx, cy, 52, m, t + 0.3)
        r.t(surf, m.upper(), (cx, cy + 74), 18, th.dim, "midtop", glow=False)
    pygame.image.save(surf, out)
    print("saved", out)


if __name__ == "__main__":
    main()
