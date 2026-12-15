"""Generate placeholder voice WAVs from config/voice_lines.toml using espeak-ng, so you can
hear the pacing before real recordings exist. Existing files are never overwritten.

    sudo apt install espeak-ng
    python tools/make_placeholder_voices.py            # add --force to regenerate placeholders
"""
from __future__ import annotations

from collections import defaultdict
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from teamdefuse.config import ASSET_DIR, CONFIG_DIR, load_config, load_toml  # noqa: E402


def main() -> int:
    exe = shutil.which("espeak-ng") or shutil.which("espeak")
    if not exe:
        print("espeak-ng not found (sudo apt install espeak-ng)")
        return 1
    force = "--force" in sys.argv
    cfg = load_config()
    fmt = {"corp": cfg.get_path("branding.corp"),
           "unit": cfg.get_path("branding.unit_name")}
    out_dir = ASSET_DIR / "voice"
    out_dir.mkdir(parents=True, exist_ok=True)
    marker = out_dir / ".placeholders"
    placeholders = set(marker.read_text().split()) if marker.exists() else set()
    made = 0
    for trig, d in load_toml(CONFIG_DIR / "voice_lines.toml")["lines"].items():
        for v in d.get("variants", []):
            f = v.get("file")
            if not f:
                continue
            path = out_dir / f
            if path.exists() and not (force and f in placeholders):
                continue
            text = v["text"].format_map(defaultdict(str, fmt))
            # Slow, low, flat: a passable "ship computer" until the real voice is recorded.
            subprocess.run([exe, "-v", "en-gb", "-s", "135", "-p", "25", "-a", "160", "-w", str(path), text],
                           check=True)
            placeholders.add(f)
            made += 1
    marker.write_text("\n".join(sorted(placeholders)))
    print(f"generated {made} placeholder lines in {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
