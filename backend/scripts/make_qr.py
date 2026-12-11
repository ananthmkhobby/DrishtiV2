"""
The QR code printed in the box: it opens the parent registration page.

    python scripts/make_qr.py https://app.drishti.example/register            # -> qr/register.svg + qr/register.png
    python scripts/make_qr.py https://app.drishti.example/register --out box  # -> box.svg + box.png

Use the final public https URL: a phone can't open localhost. SVG is for print (any size, stays sharp); PNG is for screens.
High error correction (H) so a scuffed or small print still scans.
"""
import argparse
from pathlib import Path

import segno

ap = argparse.ArgumentParser()
ap.add_argument("url")
ap.add_argument("--out", default="qr/register", help="path without extension")
a = ap.parse_args()

out = Path(a.out)
out.parent.mkdir(parents=True, exist_ok=True)
qr = segno.make(a.url, error="h")
qr.save(f"{out}.svg", scale=10, border=4, dark="#1c2333")
qr.save(f"{out}.png", scale=12, border=4, dark="#1c2333")
print(f"{a.url}\n -> {out}.svg, {out}.png")
