"""Make the QR code shown on the password screen (assets/images/qr_social.png).

One pixel per QR module, black on white, no quiet zone: the game scales it up crisply and
draws its own margin. Needs segno only here, never on the Uno Q:

    pip install segno
    python tools/make_qr.py [url]
"""
from __future__ import annotations

import sys
from pathlib import Path

import segno

URL = "https://teamdefuse.com/social/"


def main() -> None:
    url = sys.argv[1] if len(sys.argv) > 1 else URL
    out = Path(__file__).resolve().parent.parent / "assets" / "images" / "qr_social.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    qr = segno.make(url, error="m", micro=False)
    qr.save(str(out), scale=1, border=0, dark="black", light="white")
    print(f"{url} -> {out} (version {qr.version}, {qr.symbol_size(border=0)[0]} modules)")


if __name__ == "__main__":
    main()
