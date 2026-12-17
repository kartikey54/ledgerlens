"""Generate the synthetic demo set: 19 invoices (English, Hindi, Tamil; text, scanned PDF
and phone photos). All companies and numbers are made up.

    python3 data/make_data.py          # text invoices, master data, ground truth
    python3 data/render_scans.py       # PDF / photo versions of the scan invoices (needs Chrome)
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from synth import LAYOUTS, make_gstin, render  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
BUYER = make_gstin("27", "AABCE1234F")          # Example Foods Pvt Ltd, Maharashtra
# key: (name, GSTIN, preferred language for supplier notes)
SUP = {
    "A": ("Shree Ganesh Packaging Pvt Ltd", make_gstin("27", "AAKCS4821M"), "en-IN"),
    "B": ("Kaveri Spice Traders", make_gstin("33", "AAPFK7310Q"), "ta-IN"),
    "C": ("Deccan Industrial Supplies", make_gstin("29", "AAHCD2093L"), "en-IN"),
    "D": ("अग्रवाल स्टील वर्क्स", make_gstin("09", "AAJFA5561R"), "hi-IN"),
    "E": ("Navrang Labels", make_gstin("24", "AAGFN8844K")[:14] + "0", "gu-IN"),
}
if SUP["E"][1] == make_gstin("24", "AAGFN8844K"):
    SUP["E"] = (SUP["E"][0], SUP["E"][1][:14] + "1", SUP["E"][2])   # make sure the check digit is wrong

POS = [
    {"po_no": "PO-4410", "s": "A", "gst": 18, "lines": [("SKU-CB10", "Corrugated box 10in", 500, 18.50), ("SKU-TP48", "Packing tape 48mm", 200, 32.00)]},
    {"po_no": "PO-4411", "s": "A", "gst": 18, "lines": [("SKU-CB12", "Corrugated box 12in", 400, 24.00)]},
    {"po_no": "PO-4413", "s": "A", "gst": 18, "lines": [("SKU-TP72", "Packing tape 72mm", 600, 41.00)]},
    {"po_no": "PO-4412", "s": "A", "gst": 18, "lines": [("SKU-CB16", "Corrugated box 16in", 300, 31.00), ("SKU-SW20", "Stretch wrap 20in", 40, 410.00)]},
    {"po_no": "PO-4420", "s": "B", "gst": 5, "lines": [("SKU-TUR1", "Turmeric powder 1kg", 300, 180.00)]},
    {"po_no": "PO-4421", "s": "B", "gst": 5, "lines": [("SKU-CHL1", "Chilli powder 1kg", 250, 210.00)]},
    {"po_no": "PO-4422", "s": "B", "gst": 5, "lines": [("SKU-COR1", "Coriander powder 1kg", 200, 150.00)]},
    {"po_no": "PO-4423", "s": "B", "gst": 5, "lines": [("SKU-CUM1", "Cumin seed 1kg", 100, 420.00)]},
    {"po_no": "PO-4430", "s": "C", "gst": 18, "lines": [("SKU-BRG6", "Bearing 6204", 120, 145.00), ("SKU-BLT8", "V-belt B48", 60, 310.00)]},
    {"po_no": "PO-4431", "s": "C", "gst": 18, "lines": [("SKU-GLV2", "Nitrile gloves box", 80, 260.00)]},
    {"po_no": "PO-4440", "s": "D", "gst": 18, "lines": [("SKU-SS304", "SS304 sheet 2mm", 40, 5200.00)]},
    {"po_no": "PO-4441", "s": "D", "gst": 18, "lines": [("SKU-SSP25", "SS pipe 25mm", 150, 640.00)]},
    {"po_no": "PO-4442", "s": "D", "gst": 18, "lines": [("SKU-SSF50", "SS flange 50mm", 100, 850.00)]},
    {"po_no": "PO-4443", "s": "D", "gst": 18, "lines": [("SKU-SSR12", "SS rod 12mm", 200, 310.00)]},
    {"po_no": "PO-4450", "s": "E", "gst": 12, "lines": [("SKU-LBL5", "Printed labels roll", 100, 95.00)]},
]
# Micro and small suppliers (Udyam registered): must be paid within 45 days (s.43B(h)).
MSME = {"B", "D"}
# Goods receipts: what actually arrived at the warehouse.
RECEIVED = {"PO-4431": {"SKU-GLV2": 70}}


def master():
    pos, grns = [], []
    for p in POS:
        pos.append({"po_no": p["po_no"], "supplier_gstin": SUP[p["s"]][1], "gst_rate_pct": p["gst"],
                    "lines": [{"sku": s, "desc": d, "qty": q, "rate": r} for s, d, q, r in p["lines"]]})
        rec = RECEIVED.get(p["po_no"], {})
        grns.append({"po_no": p["po_no"], "lines": [{"sku": s, "qty": rec.get(s, q)} for s, _, q, _ in p["lines"]]})
    sups = [{"name": n, "gstin": g, "language": lang, "msme": k in MSME} for k, (n, g, lang) in SUP.items()]
    return {"buyer": "Example Foods Pvt Ltd", "buyer_gstin": BUYER, "suppliers": sups,
            "purchase_orders": pos, "goods_receipts": grns}


def L(po_no, **qty_or_rate):
    p = next(p for p in POS if p["po_no"] == po_no)
    return [(s, d, qty_or_rate.get(s + "_qty", q), qty_or_rate.get(s + "_rate", r)) for s, d, q, r in p["lines"]]


def inv(layout, s, inv_no, date, po, lines, gst, **kw):
    name, g, _ = SUP[s]
    if layout == "en-b":
        kw.setdefault("header", "DECCAN INDUSTRIAL SUPPLIES  |  Peenya Industrial Area")
        kw.setdefault("footer", "Thank you for your business")
    return render(layout, name, g, BUYER, inv_no, date, po, lines, gst, g[:2] != BUYER[:2], **kw)


INVOICES = {
    "01-ganesh-clean.txt": inv("en-std", "A", "SGP/26-27/1187", "2026-11-04", "PO-4410", L("PO-4410"), 18),
    "02-ganesh-price-drift.txt": inv("en-std", "A", "SGP/26-27/1203", "2026-11-09", "PO-4411", L("PO-4411", **{"SKU-CB12_rate": 26.40}), 18),
    "03-ganesh-duplicate.txt": inv("en-std", "A", "SGP/26-27/1187", "2026-11-04", "PO-4410", L("PO-4410"), 18),
    "04-kaveri-igst-clean.txt": inv("en-std", "B", "KST-0931", "2026-11-05", "PO-4420", L("PO-4420"), 5),
    "05-kaveri-wrong-tax-type.txt": inv("en-std", "B", "KST-0948", "2026-11-12", "PO-4421", L("PO-4421"), 5, wrong_tax_type=True),
    "06-deccan-new-layout.txt": inv("en-b", "C", "DIS/7781", "2026-11-06", "PO-4430", L("PO-4430"), 18, fmt="rs"),
    "07-deccan-short-receipt.txt": inv("en-b", "C", "DIS/7802", "2026-11-14", "PO-4431", L("PO-4431"), 18, fmt="rs"),
    "08-agarwal-hindi-high-value.txt": inv("hi", "D", "ASW-2211", "2026-11-07", "PO-4440", L("PO-4440"), 18),
    "09-agarwal-hindi-total-error.txt": inv("hi", "D", "ASW-2230", "2026-11-15", "PO-4441", L("PO-4441"), 18, total_delta=900.0),
    "10-navrang-bad-gstin.txt": inv("en-std", "E", "NL-118", "2026-11-08", "PO-4450", L("PO-4450"), 12),
    "11-ganesh-no-po.txt": inv("en-std", "A", "SGP/26-27/1219", "2026-11-16", "PO-4411", L("PO-4411"), 18, drop_po=True),
    "12-kaveri-tamil-over-po.txt": inv("ta", "B", "KST-0957", "2026-11-17", "PO-4422", L("PO-4422", **{"SKU-COR1_qty": 220}), 5, fmt="indian"),
    # scans: the text below is what is printed on the page; the pipeline only sees the PDF / photo
    "13-ganesh-scanned.pdf": inv("en-std", "A", "SGP/26-27/1236", "2026-11-18", "PO-4412", L("PO-4412"), 18),
    "14-agarwal-hindi-photo.jpg": inv("hi", "D", "ASW-2244", "2026-11-19", "PO-4442", L("PO-4442"), 18),
    "15-kaveri-tamil-photo.jpg": inv("ta", "B", "KST-0962", "2026-11-20", "PO-4423", L("PO-4423", **{"SKU-CUM1_rate": 455.00}), 5, fmt="indian"),
    # the same PO and goods receipt as 06, billed again under a new invoice number
    "16-deccan-rebill.txt": inv("en-b", "C", "DIS/7815", "2026-11-21", "PO-4430", L("PO-4430"), 18, fmt="rs"),
    # one PO billed in two halves: legitimate split delivery, both should pass
    "17-ganesh-part-1.txt": inv("en-std", "A", "SGP/26-27/1241", "2026-11-21", "PO-4413", L("PO-4413", **{"SKU-TP72_qty": 300}), 18),
    "18-ganesh-part-2.txt": inv("en-std", "A", "SGP/26-27/1252", "2026-11-24", "PO-4413", L("PO-4413", **{"SKU-TP72_qty": 300}), 18),
    # clean, but the supplier has not reported it in its GST return (not in GSTR-2B)
    "19-agarwal-hindi-not-filed.txt": inv("hi", "D", "ASW-2259", "2026-11-25", "PO-4443", L("PO-4443"), 18),
}
NOT_FILED = {"19-agarwal-hindi-not-filed.txt"}

EXPECTED = {
    "01-ganesh-clean.txt": ("auto_approve", "rules"),
    "02-ganesh-price-drift.txt": ("hold", "rules"),
    "03-ganesh-duplicate.txt": ("reject", "rules"),
    "04-kaveri-igst-clean.txt": ("auto_approve", "rules"),
    "05-kaveri-wrong-tax-type.txt": ("hold", "rules"),
    "06-deccan-new-layout.txt": ("auto_approve", "sarvam-105b"),
    "07-deccan-short-receipt.txt": ("hold", "template"),
    "08-agarwal-hindi-high-value.txt": ("needs_approval", "sarvam-105b"),
    "09-agarwal-hindi-total-error.txt": ("hold", "template"),
    "10-navrang-bad-gstin.txt": ("hold", "rules"),
    "11-ganesh-no-po.txt": ("human_review", "sarvam-105b"),
    "12-kaveri-tamil-over-po.txt": ("hold", "sarvam-105b"),
    "13-ganesh-scanned.pdf": ("auto_approve", "rules"),
    "14-agarwal-hindi-photo.jpg": ("auto_approve", "template"),
    "15-kaveri-tamil-photo.jpg": ("hold", "template"),
    "16-deccan-rebill.txt": ("hold", "template"),
    "17-ganesh-part-1.txt": ("auto_approve", "rules"),
    "18-ganesh-part-2.txt": ("auto_approve", "rules"),
    "19-agarwal-hindi-not-filed.txt": ("hold", "template"),
}
SCANS = [n for n in INVOICES if not n.endswith(".txt")]


def offline_lexicon():
    """Every label used by the synthetic layouts, for the offline stand-in only."""
    fields = {1: "supplier_name", 2: "supplier_gstin", 3: "buyer_gstin", 4: "invoice_no", 5: "invoice_date",
              6: "po_no", 8: "taxable_value", 9: "cgst", 10: "sgst", 11: "igst", 12: "total"}
    lex = {}
    for labels in LAYOUTS.values():
        for i, f in fields.items():
            lex[" ".join(labels[i].split()).lower()] = f
    return lex


if __name__ == "__main__":
    d = os.path.join(HERE, "invoices")
    ocr = os.path.join(HERE, "offline-ocr")
    for x in (d, ocr):
        os.makedirs(x, exist_ok=True)
        for f in os.listdir(x):
            if f.endswith(".txt"):
                os.remove(os.path.join(x, f))
    fields = {}
    for name, (text, truth) in INVOICES.items():
        fields[name] = truth
        if name in SCANS:
            # what Document AI should read off the page; used only in offline mode
            open(os.path.join(ocr, name + ".txt"), "w", encoding="utf-8").write(text)
        else:
            open(os.path.join(d, name), "w", encoding="utf-8").write(text)
    json.dump(master(), open(os.path.join(HERE, "master.json"), "w"), indent=1, ensure_ascii=False)
    # GSTR-2B: what suppliers reported against our GSTIN (one invoice missing on purpose)
    seen2b, gstr2b = set(), []
    for name, (text, truth) in INVOICES.items():
        k = (truth["supplier_gstin"], truth["invoice_no"])
        if name in NOT_FILED or k in seen2b:
            continue
        seen2b.add(k)
        gstr2b.append({"supplier_gstin": k[0], "invoice_no": k[1], "taxable_value": truth["taxable_value"],
                       "tax": truth["tax"], "period": "2026-11"})
    json.dump(gstr2b, open(os.path.join(HERE, "gstr2b.json"), "w"), indent=1, ensure_ascii=False)
    json.dump(EXPECTED, open(os.path.join(HERE, "expected.json"), "w"), indent=1)
    json.dump(fields, open(os.path.join(HERE, "fields.json"), "w"), indent=1, ensure_ascii=False)
    # the AP mailbox knows which supplier sent each scan
    inbox = {n: SUP[{"ganesh": "A", "agarwal": "D", "kaveri": "B"}[n.split("-")[1]]][1] for n in SCANS}
    json.dump(inbox, open(os.path.join(HERE, "inbox.json"), "w"), indent=1)
    json.dump(offline_lexicon(), open(os.path.join(HERE, "..", "ledgerlens", "offline_lexicon.json"), "w"),
              indent=0, ensure_ascii=False, sort_keys=True)
    print("wrote %d invoices (%d scans to render)" % (len(INVOICES), len(SCANS)))
