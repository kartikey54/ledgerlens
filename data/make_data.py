"""Generate the synthetic invoice set. All companies and numbers are made up.

    python3 data/make_data.py
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from ledgerlens.gst import make_gstin  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
BUYER = make_gstin("27", "AABCE1234F")          # Example Foods Pvt Ltd, Maharashtra
SUP = {
    "A": ("Shree Ganesh Packaging Pvt Ltd", make_gstin("27", "AAKCS4821M")),
    "B": ("Kaveri Spice Traders", make_gstin("33", "AAPFK7310Q")),
    "C": ("Deccan Industrial Supplies", make_gstin("29", "AAHCD2093L")),
    "D": ("अग्रवाल स्टील वर्क्स", make_gstin("09", "AAJFA5561R")),
    "E": ("Navrang Labels", make_gstin("24", "AAGFN8844K")[:14] + "0"),
}
if SUP["E"][1] == make_gstin("24", "AAGFN8844K"):
    SUP["E"] = (SUP["E"][0], SUP["E"][1][:14] + "1")   # make sure the check digit is wrong

POS = [
    {"po_no": "PO-4410", "s": "A", "gst": 18, "lines": [("SKU-CB10", "Corrugated box 10in", 500, 18.50), ("SKU-TP48", "Packing tape 48mm", 200, 32.00)]},
    {"po_no": "PO-4411", "s": "A", "gst": 18, "lines": [("SKU-CB12", "Corrugated box 12in", 400, 24.00)]},
    {"po_no": "PO-4420", "s": "B", "gst": 5, "lines": [("SKU-TUR1", "Turmeric powder 1kg", 300, 180.00)]},
    {"po_no": "PO-4421", "s": "B", "gst": 5, "lines": [("SKU-CHL1", "Chilli powder 1kg", 250, 210.00)]},
    {"po_no": "PO-4430", "s": "C", "gst": 18, "lines": [("SKU-BRG6", "Bearing 6204", 120, 145.00), ("SKU-BLT8", "V-belt B48", 60, 310.00)]},
    {"po_no": "PO-4431", "s": "C", "gst": 18, "lines": [("SKU-GLV2", "Nitrile gloves box", 80, 260.00)]},
    {"po_no": "PO-4440", "s": "D", "gst": 18, "lines": [("SKU-SS304", "SS304 sheet 2mm", 40, 5200.00)]},
    {"po_no": "PO-4441", "s": "D", "gst": 18, "lines": [("SKU-SSP25", "SS pipe 25mm", 150, 640.00)]},
    {"po_no": "PO-4450", "s": "E", "gst": 12, "lines": [("SKU-LBL5", "Printed labels roll", 100, 95.00)]},
]
# Goods receipts: what actually arrived at the warehouse.
RECEIVED = {"PO-4431": {"SKU-GLV2": 70}}


def master():
    pos, grns = [], []
    for p in POS:
        pos.append({"po_no": p["po_no"], "supplier_gstin": SUP[p["s"]][1], "gst_rate_pct": p["gst"],
                    "lines": [{"sku": s, "desc": d, "qty": q, "rate": r} for s, d, q, r in p["lines"]]})
        rec = RECEIVED.get(p["po_no"], {})
        grns.append({"po_no": p["po_no"], "lines": [{"sku": s, "qty": rec.get(s, q)} for s, _, q, _ in p["lines"]]})
    return {"buyer": "Example Foods Pvt Ltd", "buyer_gstin": BUYER, "purchase_orders": pos, "goods_receipts": grns}


def money(lines, gst, inter, tax_override=None):
    taxable = round(sum(q * r for _, _, q, r in lines), 2)
    tax = round(taxable * gst / 100.0, 2)
    if tax_override is not None:
        inter = tax_override
    if inter:
        return taxable, 0.0, 0.0, tax, round(taxable + tax, 2)
    return taxable, round(tax / 2, 2), round(tax / 2, 2), 0.0, round(taxable + tax, 2)


def english(s, inv_no, date, po, lines, gst, wrong_tax_type=False, drop_po=False, total_delta=0.0):
    name, g = SUP[s]
    inter = g[:2] != BUYER[:2]
    t, c, sg, i, tot = money(lines, gst, inter, tax_override=(not inter) if wrong_tax_type else None)
    out = ["TAX INVOICE", "Supplier: " + name, "Supplier GSTIN: " + g, "Buyer GSTIN: " + BUYER,
           "Invoice No: " + inv_no, "Invoice Date: " + date]
    if not drop_po:
        out.append("PO No: " + po)
    out.append("Items:")
    out += ["%s | %s | %g | %.2f" % l for l in lines]
    out.append("Taxable Value: %.2f" % t)
    if i:
        out.append("IGST @%d%%: %.2f" % (gst, i))
    else:
        out += ["CGST @%g%%: %.2f" % (gst / 2.0, c), "SGST @%g%%: %.2f" % (gst / 2.0, sg)]
    out.append("Total: %.2f" % (tot + total_delta))
    return "\n".join(out) + "\n"


def messy(s, inv_no, date, po, lines, gst):
    name, g = SUP[s]
    t, c, sg, i, tot = money(lines, gst, g[:2] != BUYER[:2])
    out = ["DECCAN INDUSTRIAL SUPPLIES  |  Peenya Industrial Area", "Vendor: " + name, "GST No.: " + g,
           "Billed to GST: " + BUYER, "Bill #: " + inv_no, "Dated: " + date, "Your order ref: " + po,
           "----"]
    out += ["%s | %s | %g | %.2f" % l for l in lines]
    out += ["----", "Sub Total: %.2f" % t, "Integrated Tax @%d%%: %.2f" % (gst, i),
            "Grand Total: Rs. %.2f" % tot, "Thank you for your business"]
    return "\n".join(out) + "\n"


def hindi(s, inv_no, date, po, lines, gst, total_delta=0.0):
    name, g = SUP[s]
    t, c, sg, i, tot = money(lines, gst, g[:2] != BUYER[:2])
    out = ["कर बीजक", "आपूर्तिकर्ता: " + name, "आपूर्तिकर्ता जीएसटीआईएन: " + g, "क्रेता जीएसटीआईएन: " + BUYER,
           "बीजक संख्या: " + inv_no, "बीजक दिनांक: " + date, "क्रय आदेश संख्या: " + po, "वस्तुएँ:"]
    out += ["%s | %s | %g | %.2f" % l for l in lines]
    out += ["कर योग्य मूल्य: %.2f" % t, "आईजीएसटी @%d%%: %.2f" % (gst, i), "कुल राशि: %.2f" % (tot + total_delta)]
    return "\n".join(out) + "\n"


def L(po_no, **qty_or_rate):
    p = next(p for p in POS if p["po_no"] == po_no)
    return [(s, d, qty_or_rate.get(s + "_qty", q), qty_or_rate.get(s + "_rate", r)) for s, d, q, r in p["lines"]]


INVOICES = {
    "01-ganesh-clean.txt": english("A", "SGP/26-27/1187", "2026-11-04", "PO-4410", L("PO-4410"), 18),
    "02-ganesh-price-drift.txt": english("A", "SGP/26-27/1203", "2026-11-09", "PO-4411", L("PO-4411", **{"SKU-CB12_rate": 26.40}), 18),
    "03-ganesh-duplicate.txt": english("A", "SGP/26-27/1187", "2026-11-04", "PO-4410", L("PO-4410"), 18),
    "04-kaveri-igst-clean.txt": english("B", "KST-0931", "2026-11-05", "PO-4420", L("PO-4420"), 5),
    "05-kaveri-wrong-tax-type.txt": english("B", "KST-0948", "2026-11-12", "PO-4421", L("PO-4421"), 5, wrong_tax_type=True),
    "06-deccan-new-layout.txt": messy("C", "DIS/7781", "2026-11-06", "PO-4430", L("PO-4430"), 18),
    "07-deccan-short-receipt.txt": messy("C", "DIS/7802", "2026-11-14", "PO-4431", L("PO-4431"), 18),
    "08-agarwal-hindi-high-value.txt": hindi("D", "ASW-2211", "2026-11-07", "PO-4440", L("PO-4440"), 18),
    "09-agarwal-hindi-total-error.txt": hindi("D", "ASW-2230", "2026-11-15", "PO-4441", L("PO-4441"), 18, total_delta=900.0),
    "10-navrang-bad-gstin.txt": english("E", "NL-118", "2026-11-08", "PO-4450", L("PO-4450"), 12),
    "11-ganesh-no-po.txt": english("A", "SGP/26-27/1219", "2026-11-16", "PO-4411", L("PO-4411"), 18, drop_po=True),
}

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
}

if __name__ == "__main__":
    d = os.path.join(HERE, "invoices")
    os.makedirs(d, exist_ok=True)
    for f in os.listdir(d):
        os.remove(os.path.join(d, f))
    for name, text in INVOICES.items():
        open(os.path.join(d, name), "w", encoding="utf-8").write(text)
    json.dump(master(), open(os.path.join(HERE, "master.json"), "w"), indent=1, ensure_ascii=False)
    json.dump(EXPECTED, open(os.path.join(HERE, "expected.json"), "w"), indent=1)
    print("wrote %d invoices" % len(INVOICES))
