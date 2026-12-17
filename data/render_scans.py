"""Render the scan invoices of the demo set as a printed PDF and phone photos.

    python3 data/render_scans.py [chrome_binary]

Needs a Chrome or Chromium binary (headless) and Pillow. Output goes to data/invoices/.
The text printed on each page is data/offline-ocr/<file>.txt.
"""
import glob
import html
import os
import random
import subprocess
import sys
import tempfile

from PIL import Image, ImageDraw, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
CHROME_GUESSES = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    os.path.expanduser("~/Library/Caches/ms-playwright/chromium-1255/chrome-mac-arm64/"
                       "Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"),
]

CSS = """
@page { size: A4; margin: 0 }
body { margin: 0; background: #fff; font-family: "Helvetica Neue", Arial, "Kohinoor Devanagari",
       "Tamil Sangam MN", "Noto Sans Tamil", "Noto Sans Devanagari", sans-serif; color: #1c1c1c }
.page { width: 794px; min-height: 1000px; padding: 56px 60px; box-sizing: border-box }
h1 { font-size: 26px; letter-spacing: .04em; margin: 0 0 6px; border-bottom: 3px solid #333; padding-bottom: 10px }
.top { font-size: 13px; color: #555; margin-bottom: 18px }
.kv { font-size: 16px; line-height: 1.75 }
table { width: 100%; border-collapse: collapse; margin: 16px 0 }
th, td { border: 1px solid #888; padding: 7px 9px; font-size: 15px; text-align: left }
th { background: #eee }
td.n { text-align: right }
.tot { font-size: 16px; line-height: 1.8; text-align: right; margin-top: 8px }
.tot b { font-size: 19px }
.sig { margin-top: 70px; font-size: 13px; color: #555; text-align: right }
"""


def page_html(text):
    lines = [l for l in text.splitlines() if l.strip()]
    title, rest = lines[0], lines[1:]
    head, items, tail, seen_items = [], [], [], False
    for l in rest:
        if l.startswith("SKU-"):
            items.append([c.strip() for c in l.split("|")])
            seen_items = True
        elif l.endswith(":") or l == "----":
            continue
        elif seen_items:
            tail.append(l)
        else:
            head.append(l)
    rows = "".join("<tr><td>%s</td><td>%s</td><td class=n>%s</td><td class=n>%s</td></tr>"
                   % tuple(html.escape(c) for c in it) for it in items)
    kv = "".join("<div>%s</div>" % html.escape(l) for l in head)
    tot = "".join(("<div><b>%s</b></div>" if i == len(tail) - 1 else "<div>%s</div>") % html.escape(l)
                  for i, l in enumerate(tail))
    return ("<!doctype html><meta charset=utf-8><style>%s</style><div class=page><h1>%s</h1>"
            "<div class=top>Original for recipient</div><div class=kv>%s</div>"
            "<table><tr><th>SKU</th><th>Description</th><th>Qty</th><th>Rate</th></tr>%s</table>"
            "<div class=tot>%s</div><div class=sig>Authorised signatory</div></div>"
            % (CSS, html.escape(title), kv, rows, tot))


def chrome(binary, args):
    subprocess.run([binary, "--headless", "--disable-gpu", "--no-sandbox", "--hide-scrollbars"] + args,
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)


def phone_photo(png, out, seed):
    """Make a clean render look like a phone photo of a printed page on a desk."""
    rnd = random.Random(seed)
    img = Image.open(png).convert("RGB")
    w, h = img.size
    # uneven lighting
    shade = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(shade)
    for i in range(0, w, 4):
        d.line([(i, 0), (i, h)], fill=int(40 * i / w))
    img = Image.composite(Image.new("RGB", (w, h), (120, 110, 95)), img, shade.point(lambda v: v // 2))
    # paper on a desk, slightly rotated
    desk = Image.new("RGB", (int(w * 1.15), int(h * 1.12)), (86, 70, 55))
    desk.paste(img, (int(w * 0.07), int(h * 0.05)))
    desk = desk.rotate(rnd.uniform(-3.5, 3.5), resample=Image.BICUBIC, expand=False, fillcolor=(86, 70, 55))
    # keystone (phone not held flat)
    W, H = desk.size
    dx = int(W * 0.03)
    desk = desk.transform((W, H), Image.QUAD, (dx, 0, 0, H, W, H, W - dx, 0), resample=Image.BICUBIC)
    desk = desk.filter(ImageFilter.GaussianBlur(0.9))
    # sensor noise
    noise = Image.effect_noise((W, H), 18).convert("RGB")
    desk = Image.blend(desk, noise, 0.06)
    desk = desk.resize((int(W * 0.8), int(H * 0.8)), Image.LANCZOS)
    desk.save(out, "JPEG", quality=68)


def main():
    binary = sys.argv[1] if len(sys.argv) > 1 else next((c for c in CHROME_GUESSES if os.path.exists(c)), None)
    if not binary:
        sys.exit("no Chrome binary found; pass its path")
    tmp = tempfile.mkdtemp()
    for i, src in enumerate(sorted(glob.glob(os.path.join(HERE, "offline-ocr", "*.txt")))):
        name = os.path.basename(src)[:-4]
        page = os.path.join(tmp, name + ".html")
        open(page, "w", encoding="utf-8").write(page_html(open(src, encoding="utf-8").read()))
        out = os.path.join(HERE, "invoices", name)
        if name.endswith(".pdf"):
            chrome(binary, ["--no-pdf-header-footer", "--print-to-pdf=" + out, "file://" + page])
        else:
            png = os.path.join(tmp, name + ".png")
            chrome(binary, ["--window-size=794,1060", "--screenshot=" + png, "file://" + page])
            phone_photo(png, out, seed=i)
        print("rendered", name)


if __name__ == "__main__":
    main()
