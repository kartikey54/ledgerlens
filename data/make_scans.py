"""Scan benchmark: month invoices printed and photographed, in all 8 languages.

Picks N invoices per language from data/month (clean ones and ordinary errors; no
duplicates, re-billing or split cases, which depend on earlier invoices), renders each
as a page, then degrades it one of three ways:
  photo   phone photo on a desk: uneven light, tilt, keystone, blur, sensor noise
  hard    the same, more tilt and blur, heavier JPEG compression
  stamp   photo plus a red "RECEIVED" rubber stamp and a pen tick on the page

    python3 data/make_scans.py [per_language]        # writes data/scans/
    SARVAM_API_KEY=... python3 -m ledgerlens data/scans out-scans
"""
import json
import os
import random
import shutil
import sys
import tempfile

from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from render_scans import CHROME_GUESSES, chrome, page_html, phone_photo  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
MONTH = os.path.join(HERE, "month")
OUT = os.path.join(HERE, "scans")
KINDS = ("clean", "price_drift", "over_receipt", "total_error", "wrong_tax_type")
LANGS = ("en", "hi", "mr", "ta", "te", "kn", "bn", "gu")
STYLES = ("photo", "hard", "stamp")


def stamp(path, seed):
    rnd = random.Random(seed)
    img = Image.open(path).convert("RGBA")
    w, h = img.size
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    cx, cy, r = int(w * rnd.uniform(0.55, 0.7)), int(h * rnd.uniform(0.62, 0.72)), int(w * 0.11)
    d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=(190, 30, 40, 150), width=6)
    try:
        font = ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial Bold.ttf", int(r * 0.32))
    except OSError:
        font = ImageFont.load_default()
    d.text((cx, cy), "RECEIVED", fill=(190, 30, 40, 160), font=font, anchor="mm")
    d.line([(int(w * 0.2), int(h * 0.8)), (int(w * 0.23), int(h * 0.83)), (int(w * 0.3), int(h * 0.76))],
           fill=(20, 40, 140, 200), width=5)
    layer = layer.rotate(rnd.uniform(-20, 20), center=(cx, cy))
    Image.alpha_composite(img, layer).convert("RGB").save(path, "JPEG", quality=70)


def hard(png, out, seed):
    """Stronger tilt and blur, heavier compression."""
    from PIL import ImageFilter
    phone_photo(png, out, seed)
    img = Image.open(out)
    img = img.rotate(random.Random(seed).choice([-1, 1]) * 3.0, resample=Image.BICUBIC, fillcolor=(86, 70, 55))
    img = img.filter(ImageFilter.GaussianBlur(0.8))
    img.save(out, "JPEG", quality=50)


def main():
    per = int(sys.argv[1]) if len(sys.argv) > 1 else 3
    binary = next((c for c in CHROME_GUESSES if os.path.exists(c)), None)
    if not binary:
        sys.exit("no Chrome binary found")
    with open(os.path.join(MONTH, "expected.json"), encoding="utf-8") as f:
        expected = json.load(f)
    with open(os.path.join(MONTH, "fields.json"), encoding="utf-8") as f:
        fields = json.load(f)
    with open(os.path.join(MONTH, "master.json"), encoding="utf-8") as f:
        master = json.load(f)
    rnd = random.Random(42)
    picked = []
    for lang in LANGS:
        cands = sorted(n for n in expected if n.split("-")[1] == lang and n.rsplit("-", 1)[1][:-4] in KINDS)
        clean = [n for n in cands if n.endswith("-clean.txt")]
        errs = [n for n in cands if not n.endswith("-clean.txt")]
        picked += rnd.sample(errs, 1) + rnd.sample(clean, per - 1)
    if os.path.exists(OUT):
        shutil.rmtree(OUT)
    for d in ("invoices", "offline-ocr"):
        os.makedirs(os.path.join(OUT, d))
    tmp = tempfile.mkdtemp()
    exp, flds, inbox = {}, {}, {}
    for k, src in enumerate(sorted(picked)):
        style = STYLES[k % len(STYLES)]
        name = src[:-4] + "-" + style + ".jpg"
        with open(os.path.join(MONTH, "invoices", src), encoding="utf-8") as f:
            text = f.read()
        page = os.path.join(tmp, "p.html")
        with open(page, "w", encoding="utf-8") as f:
            f.write(page_html(text))
        png = os.path.join(tmp, "p.png")
        for attempt in range(4):   # headless Chrome sometimes exits early on a busy machine
            try:
                chrome(binary, ["--user-data-dir=" + tempfile.mkdtemp(), "--window-size=794,1060",
                                "--screenshot=" + png, "file://" + page])
                break
            except Exception:
                if attempt == 3:
                    raise
        out = os.path.join(OUT, "invoices", name)
        (hard if style == "hard" else phone_photo)(png, out, k)
        if style == "stamp":
            stamp(out, k)
        with open(os.path.join(OUT, "offline-ocr", name + ".txt"), "w", encoding="utf-8") as f:
            f.write(text)
        exp[name], flds[name] = expected[src], fields[src]
        inbox[name] = next(s["gstin"] for s in master["suppliers"]
                           if s["gstin"] == fields[src]["supplier_gstin"] or s["name"] in text)
        print("rendered", name)
    for n, obj in (("master.json", master), ("expected.json", exp), ("fields.json", flds), ("inbox.json", inbox)):
        with open(os.path.join(OUT, n), "w", encoding="utf-8") as f:
            json.dump(obj, f, indent=1, ensure_ascii=False)
    shutil.copy(os.path.join(MONTH, "gstr2b.json"), os.path.join(OUT, "gstr2b.json"))


if __name__ == "__main__":
    main()
