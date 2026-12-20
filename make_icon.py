"""Draws PoE Stash Sorter's icon from Dan's chosen design D1 (assets/icon_draft_D1.svg): dark bronze
frame, gold "Stash" plaque, a PoE-style stash grid with real item footprints, gold "Sort" plate.
Font: Cinzel 700 (assets/fonts, SIL OFL).

The SVG is rendered by headless Chrome (Edge as a fallback) (vector, so every size is drawn crisp) - 1024 px for the
big sizes and the tile picture, and a version without the words for 16-32 px (5 px letters are mush).
Writes sorter.ico (16-256) and assets/app_poe-stash-sorter.png (the Workshop tile picture, 512 px).
Run on Windows from the repo root: python make_icon.py   (needs Pillow)"""
import base64
import re
import subprocess
import tempfile
import time
from pathlib import Path

from PIL import Image, ImageFilter

ROOT = Path(__file__).resolve().parent
SVG = ROOT / "assets" / "icon_draft_D1.svg"
FONT = ROOT / "assets" / "fonts" / "Cinzel.ttf"
BROWSERS = [r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"]


def svg_source(words: bool) -> str:
    s = SVG.read_text("utf-8")
    s = re.sub(r"<!--.*?-->", "", s, flags=re.S)
    if not words:
        s = re.sub(r"<text[^>]*>.*?</text>", "", s, flags=re.S)
    return s


def render(words: bool, size: int) -> Image.Image:
    browser = next(b for b in BROWSERS if Path(b).is_file())
    font = base64.b64encode(FONT.read_bytes()).decode()
    svg = svg_source(words).replace("<svg ", f'<svg width="{size}" height="{size}" ', 1)
    html = f"""<!doctype html><html><head><style>
@font-face {{ font-family: Cinzel; src: url(data:font/ttf;base64,{font}); font-weight: 400 900; }}
html, body {{ margin: 0; padding: 0; background: transparent; overflow: hidden; }}
svg {{ display: block; }}
</style></head><body>{svg}</body></html>"""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        page, out = Path(td) / "icon.html", Path(td) / "icon.png"
        page.write_text(html, "utf-8")
        subprocess.run([browser, "--headless", "--disable-gpu", "--no-sandbox", f"--user-data-dir={Path(td) / 'profile'}",
                        "--no-first-run", "--hide-scrollbars", "--force-device-scale-factor=1",
                        "--default-background-color=00000000", f"--window-size={size},{size}",
                        f"--screenshot={out.as_posix()}", page.as_uri()], check=True, capture_output=True, timeout=60)
        for _ in range(100):                      # the browser finishes writing after its launcher exits
            if out.is_file() and out.stat().st_size > 0:
                time.sleep(0.5)
                break
            time.sleep(0.2)
        return Image.open(out).convert("RGBA").crop((0, 0, size, size))


def shrink(big: Image.Image, n: int) -> Image.Image:
    im = big.resize((n, n), Image.LANCZOS)
    if n <= 64:
        im = im.filter(ImageFilter.UnsharpMask(radius=0.6, percent=60, threshold=1))
    return im


def main():
    big = render(True, 1024)
    plain = render(False, 1024)
    big.resize((512, 512), Image.LANCZOS).save(ROOT / "assets" / "app_poe-stash-sorter.png")
    sizes = [256, 128, 64, 48, 32, 24, 16]
    frames = [shrink(big if n >= 48 else plain, n) for n in sizes]
    frames[0].save(ROOT / "sorter.ico", sizes=[(n, n) for n in sizes], append_images=frames[1:])
    big.resize((256, 256), Image.LANCZOS).save(ROOT / "assets" / "icon256.png")
    print("wrote sorter.ico, assets/app_poe-stash-sorter.png, assets/icon256.png")


if __name__ == "__main__":
    main()
