"""Held-out set: 24 invoices whose text was written by a different model (gpt-6-sol via an
OpenAI-compatible endpoint), not by synth.py. LedgerLens was not tuned on them.

This script fixes every value (supplier, GSTIN, invoice and PO numbers, lines, tax, total)
and the ground truth. The other model only chooses the layout and wording: HSN columns,
two-page invoices with repeated headers, amounts in words, mixed-script labels, numbered
paragraphs instead of tables, e-way bill and IRN lines, units, and so on. Each text is
checked to contain the fixed values before it is kept.

    LLM_BASE=http://127.0.0.1:8317/v1 LLM_KEY=... python3 data/make_heldout.py
The generated files are committed, so nobody needs the endpoint to re-run the benchmark.
"""
import json
import os
import random
import re
import string
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from synth import indian, make_gstin, money  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "heldout")
BUYER = make_gstin("27", "AABCE1234F")
MODEL = os.environ.get("LLM_MODEL", "gpt-6-sol")
LANGS = [("en", "English"), ("en", "English"), ("en", "English"), ("hi", "Hindi"), ("mr", "Marathi"),
         ("ta", "Tamil"), ("te", "Telugu"), ("kn", "Kannada"), ("bn", "Bengali"), ("gu", "Gujarati")]
CODES = {"en": "en-IN", "hi": "hi-IN", "mr": "mr-IN", "ta": "ta-IN", "te": "te-IN", "kn": "kn-IN",
         "bn": "bn-IN", "gu": "gu-IN"}
STATES = {"en": "29", "hi": "09", "mr": "27", "ta": "33", "te": "36", "kn": "29", "bn": "19", "gu": "24"}
STYLES = [
    "a table with columns Sr, Item code, Description, HSN, Qty, Unit, Rate, Amount",
    "two pages: repeat the supplier header and 'Page 1 of 2' / 'Page 2 of 2', items split across pages, totals on page 2",
    "items as numbered paragraphs (not a table), then the totals, then the amount in words and bank details",
    "labels written in both the local language and English (for example 'बीजक संख्या / Invoice No')",
    "an e-way bill number, vehicle number, transporter name and an IRN line (64 hex characters) near the top",
    "a compact thermal-printer style with short labels like 'Inv#', 'Dt', 'PO', 'Taxable', 'Grand Tot'",
]
KINDS = ["clean"] * 12 + ["price_drift"] * 3 + ["over_receipt"] * 3 + ["wrong_tax_type"] * 2 + \
        ["total_error"] * 2 + ["missing_po"] * 2
EXPECT = {"clean": "auto_approve", "price_drift": "hold", "over_receipt": "hold", "wrong_tax_type": "hold",
          "total_error": "hold", "missing_po": "human_review"}
GOODS = ["Corrugated box 5 ply", "BOPP tape 48mm", "Turmeric powder", "SS304 sheet 1.5mm", "Cotton yarn 40s",
         "Citric acid", "LED panel 2x2", "Copper wire 2.5 sq mm", "Jute bag 50kg", "Basmati rice 25kg"]


def chat(prompt):
    body = {"model": MODEL, "messages": [{"role": "user", "content": prompt}], "temperature": 0.9}
    req = urllib.request.Request(os.environ["LLM_BASE"].rstrip("/") + "/chat/completions",
                                 data=json.dumps(body).encode(), method="POST", headers={
                                     "Content-Type": "application/json",
                                     "Authorization": "Bearer " + os.environ["LLM_KEY"]})
    with urllib.request.urlopen(req, timeout=180) as r:
        return json.loads(r.read().decode())["choices"][0]["message"]["content"]


_DIG = {z + d: ord("0") + d for z in (0x0966, 0x09E6, 0x0AE6, 0x0BE6, 0x0C66, 0x0CE6) for d in range(10)}


def numbers(text):
    out = set()
    for m in re.findall(r"\d[\d,]*(?:\.\d+)?", text.translate(_DIG)):
        try:
            out.add(round(float(m.replace(",", "")), 2))
        except ValueError:
            pass
    return out


def main():
    rnd = random.Random(20261217)
    kinds = KINDS[:]
    rnd.shuffle(kinds)
    os.makedirs(os.path.join(OUT, "invoices"), exist_ok=True)
    pos, grns, sups, expected, fields, gstr2b = [], [], [], {}, {}, []
    for i, kind in enumerate(kinds):
        lang, lname = LANGS[i % len(LANGS)]
        style = STYLES[i % len(STYLES)]
        pan = "".join(rnd.choice(string.ascii_uppercase) for _ in range(3)) + "F" + rnd.choice(string.ascii_uppercase) \
            + "%04d" % rnd.randint(1000, 9999) + rnd.choice(string.ascii_uppercase)
        gstin = make_gstin(STATES[lang], pan)
        name = "Held-out Supplier %02d" % (i + 1)
        gst = rnd.choice([5, 12, 18])
        lines = []
        for k, g in enumerate(rnd.sample(GOODS, rnd.choice([1, 2, 3]))):
            lines.append(["HX%02d-%d" % (i + 1, k + 1), g, rnd.choice([20, 40, 60, 100, 150, 250]),
                          round(rnd.uniform(40, 1800), 2)])
        while sum(q * r for _, _, q, r in lines) * (1 + gst / 100.0) > 190000:   # keep under the approval limit
            for l in lines:
                l[2] = max(5, l[2] // 2)
        po_no = "PO-9%04d" % (i + 1)
        po_lines = [{"sku": s, "desc": d, "qty": q, "rate": r} for s, d, q, r in lines]
        received = {s: q for s, _, q, _ in lines}
        billed = [list(l) for l in lines]
        inter = gstin[:2] != BUYER[:2]
        tax_inter = inter
        delta = 0.0
        if kind == "price_drift":
            billed[0][3] = round(billed[0][3] * 1.07, 2)
        elif kind == "over_receipt":
            received[billed[0][0]] = int(billed[0][2] * 0.8)
        elif kind == "wrong_tax_type":
            tax_inter = not inter
        elif kind == "total_error":
            delta = 500.0
        t, c, sg, ig, tot = money([tuple(b) for b in billed], gst, tax_inter)
        tot = round(tot + delta, 2)
        inv_no = "HO/%s/%03d" % (lang.upper(), 400 + i)
        date = "2026-12-%02d" % (1 + i)
        pos.append({"po_no": po_no, "supplier_gstin": gstin, "gst_rate_pct": gst, "lines": po_lines})
        grns.append({"po_no": po_no, "lines": [{"sku": s, "qty": q} for s, q in received.items()]})
        sups.append({"name": name, "gstin": gstin, "language": CODES[lang], "msme": False})
        spec = {"supplier_name": name, "supplier_gstin": gstin, "buyer": "Example Foods Pvt Ltd",
                "buyer_gstin": BUYER, "invoice_no": inv_no, "invoice_date": date,
                "po_no": None if kind == "missing_po" else po_no,
                "lines": [{"item_code": s, "description": d, "qty": q, "rate": "%.2f" % r, "amount": "%.2f" % (q * r)}
                          for s, d, q, r in billed],
                "taxable_value": "%.2f" % t, "gst_rate_pct": gst,
                "taxes": ({"IGST": "%.2f" % ig} if ig else {"CGST": "%.2f" % c, "SGST": "%.2f" % sg}),
                "invoice_total": "%.2f" % tot}
        prompt = (
            "Write the plain-text content of one GST tax invoice from an Indian supplier, as it would look "
            "when copied out of a PDF. Labels and headings in %s%s. Layout: %s. Use exactly these values and "
            "no others (do not recompute or round anything, do not add round-off, discounts, freight or extra "
            "charges; print the invoice total exactly as given even if it looks wrong; write each item code "
            "exactly as given; amounts may use Indian digit grouping like 1,23,456.50). %s"
            "Return only the invoice text, no commentary, no markdown fences.\n\n%s" % (
                lname, " (keep GSTINs, item codes and PO numbers in Latin letters)" if lang != "en" else "",
                style, "There is no purchase order number on this invoice; do not print one. "
                if kind == "missing_po" else "", json.dumps(spec, ensure_ascii=False, indent=1)))
        for attempt in range(3):
            text = chat(prompt).strip().strip("`")
            d = numbers(text)
            need = [gstin, inv_no] + ([po_no] if kind != "missing_po" else []) + [s for s, _, _, _ in billed]
            amounts = [round(t, 2), round(tot, 2)] + [round(r, 2) for _, _, _, r in billed]
            if all(n in text for n in need) and all(a in d for a in amounts) and \
                    (kind != "missing_po" or po_no not in text):
                break
            miss = [n for n in need if n not in text] + [a for a in amounts if a not in d]
            print("  retry %s (missing %s)" % (inv_no, miss), file=sys.stderr)
            if os.environ.get("HELDOUT_DEBUG"):
                print(text, file=sys.stderr)
        else:
            raise SystemExit("could not get a faithful rendering for " + inv_no)
        fname = "h%02d-%s-%s.txt" % (i + 1, lang, kind)
        with open(os.path.join(OUT, "invoices", fname), "w", encoding="utf-8") as f:
            f.write(text + "\n")
        expected[fname] = (EXPECT[kind], None)
        fields[fname] = {"supplier_gstin": gstin, "invoice_no": inv_no,
                         "po_no": None if kind == "missing_po" else po_no, "taxable_value": t,
                         "tax": round(c + sg + ig, 2), "total": tot, "n_items": len(billed)}
        gstr2b.append({"supplier_gstin": gstin, "invoice_no": inv_no, "taxable_value": t,
                       "tax": round(c + sg + ig, 2), "period": "2026-12"})
        print("wrote %s (%s)" % (fname, style[:40]), file=sys.stderr)
    master = {"buyer": "Example Foods Pvt Ltd", "buyer_gstin": BUYER, "suppliers": sups,
              "purchase_orders": pos, "goods_receipts": grns,
              "generated_by": {"text": MODEL, "values_and_truth": "data/make_heldout.py"}}
    for n, obj in (("master.json", master), ("expected.json", expected), ("fields.json", fields),
                   ("gstr2b.json", gstr2b)):
        with open(os.path.join(OUT, n), "w", encoding="utf-8") as f:
            json.dump(obj, f, indent=1, ensure_ascii=False)


if __name__ == "__main__":
    main()
