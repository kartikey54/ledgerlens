"""Generate a synthetic month of accounts payable: 500 invoices from 38 suppliers in
English (four layouts) and seven Indian languages, with errors injected at known rates,
including re-billing of an already billed PO, legitimate split billing and invoices the
supplier never reported in its GST return (missing from GSTR-2B).

    python3 data/make_month.py            # writes data/month/
    python3 -m ledgerlens data/month out-month

Deterministic (fixed seed). All companies, GSTINs and amounts are made up.
"""
import json
import os
import random
import string
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from synth import LANG_CODE, make_gstin, render  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "month")
BUYER = make_gstin("27", "AABCE1234F")
N_INVOICES = 500
SEED = 20261201

# name, state code, layout, how often they invoice (weight)
SUPPLIERS = [
    ("Shree Ganesh Packaging Pvt Ltd", "27", "en-std", 6), ("Sahyadri Polymers LLP", "27", "en-std", 4),
    ("Konkan Cold Chain Pvt Ltd", "27", "en-std", 3), ("Pune Fasteners and Tools", "27", "en-std", 4),
    ("Malabar Coconut Products", "32", "en-std", 2), ("Chennai Corrugators Pvt Ltd", "33", "en-std", 3),
    ("Hyderabad Agro Inputs", "36", "en-std", 2), ("Bengal Jute Mills Co", "19", "en-std", 2),
    ("Surat Poly Films Pvt Ltd", "24", "en-std", 3), ("Delhi Office Mart", "07", "en-std", 2),
    ("Deccan Industrial Supplies", "29", "en-b", 4), ("Mysore Sandal Labels", "29", "en-c", 2),
    ("Nashik Grape Exports", "27", "en-d", 3), ("Kochi Marine Foods", "32", "en-c", 2),
    ("Ahmedabad Chemicals Corp", "24", "en-d", 3), ("Noida Electricals", "09", "en-b", 2),
    ("Vizag Steel Traders", "36", "en-c", 2),
    ("अग्रवाल स्टील वर्क्स", "09", "hi", 4), ("शर्मा पैकेजिंग उद्योग", "07", "hi", 3),
    ("गुप्ता ट्रेडिंग कंपनी", "09", "hi", 3), ("लक्ष्मी मसाला भंडार", "07", "hi", 2),
    ("कानपुर लेदर हाउस", "09", "hi", 2),
    ("पाटील कृषी उद्योग", "27", "mr", 3), ("देशमुख प्लास्टिक्स", "27", "mr", 2),
    ("कोल्हापूर गूळ भांडार", "27", "mr", 2),
    ("காவேரி மசாலா வர்த்தகர்கள்", "33", "ta", 3), ("முருகன் ஜவுளி ஆலை", "33", "ta", 2),
    ("சென்னை எஃகு நிறுவனம்", "33", "ta", 2), ("மதுரை அரிசி ஆலை", "33", "ta", 2),
    ("శ్రీ వెంకటేశ్వర ట్రేడర్స్", "36", "te", 2), ("గోదావరి ఆగ్రో ఫుడ్స్", "36", "te", 2),
    ("హైదరాబాద్ ప్లాస్టిక్స్", "36", "te", 2),
    ("ಕಾವೇರಿ ಕಾಫಿ ಎಸ್ಟೇಟ್ಸ್", "29", "kn", 2), ("ಮೈಸೂರು ರೇಷ್ಮೆ ಮಳಿಗೆ", "29", "kn", 2),
    ("দুর্গা জুট ট্রেডার্স", "19", "bn", 2), ("কলকাতা প্যাকেজিং হাউস", "19", "bn", 2),
    ("પટેલ કેમિકલ્સ", "24", "gu", 2), ("રાજકોટ એન્જિનિયરિંગ વર્ક્સ", "24", "gu", 2),
]
GOODS = ["Corrugated box", "Packing tape", "Stretch wrap", "PET bottle 1L", "HDPE drum", "Label roll",
         "Bearing", "V-belt", "Nitrile gloves", "SS sheet", "SS pipe", "Hex bolt M10", "Jute bag",
         "Turmeric powder", "Chilli powder", "Coriander powder", "Cumin seed", "Basmati rice 25kg",
         "Jaggery block", "Coconut oil 15L", "Cotton yarn", "Silk thread", "Coffee beans 1kg",
         "Caustic soda", "Citric acid", "LED panel", "Copper wire", "Cold room panel"]
GST_RATES = [5, 12, 18, 18, 18]
# error kind -> share of invoices (one kind at most per invoice)
ERRORS = [("price_drift", 0.04), ("over_receipt", 0.04), ("over_po", 0.02), ("wrong_tax_type", 0.02),
          ("total_error", 0.03), ("gstin_typo", 0.015), ("duplicate", 0.03), ("missing_po", 0.02),
          ("high_value", 0.08), ("rebill", 0.02), ("split", 0.02), ("not_in_2b", 0.02)]
MSME_SHARE = 0.35   # suppliers that are micro or small enterprises (45-day payment rule)


def main():
    rnd = random.Random(SEED)
    os.makedirs(os.path.join(OUT, "invoices"), exist_ok=True)
    for f in os.listdir(os.path.join(OUT, "invoices")):
        os.remove(os.path.join(OUT, "invoices", f))
    sups = []
    for k, (name, state, layout, w) in enumerate(SUPPLIERS):
        pan = "".join(rnd.choice(string.ascii_uppercase) for _ in range(3)) + rnd.choice("CF") + \
            rnd.choice(string.ascii_uppercase) + "%04d" % rnd.randint(1000, 9999) + rnd.choice(string.ascii_uppercase)
        lang = layout.split("-")[0]
        catalog = []
        for g in rnd.sample(GOODS, 3):
            catalog.append(("SKU-%s%02d" % ("".join(rnd.choice(string.ascii_uppercase) for _ in range(3)), k),
                            g, round(rnd.uniform(15, 2500), 2)))
        sups.append({"name": name, "gstin": make_gstin(state, pan), "layout": layout, "weight": w,
                     "language": LANG_CODE[lang], "gst": rnd.choice(GST_RATES), "catalog": catalog,
                     "prefix": "".join(c for c in rnd.choice(["INV", "TI", "BL", "GST", "S"]) if c) + str(k),
                     "fmt": rnd.choice(["plain", "indian", "rs", "inr"]) if lang == "en" else rnd.choice(["plain", "indian"]),
                     "digits": lang in ("hi", "mr", "bn") and rnd.random() < 0.5, "n": 0,
                     "msme": rnd.random() < MSME_SHARE})
    weights = [s["weight"] for s in sups]
    # assign one error kind (or none) to each invoice slot, at the target rates
    kinds = []
    for kind, share in ERRORS:
        kinds += [kind] * int(round(share * N_INVOICES))
    kinds += [None] * (N_INVOICES - len(kinds))
    rnd.shuffle(kinds)

    pos, grns, invoices, expected, fields, issued = [], [], [], {}, {}, []
    billable, deferred, not_filed = [], [], set()   # approved POs; second halves of split POs
    for i in range(N_INVOICES):
        day = 2 + (i * 28) // N_INVOICES            # 2 Nov to 29 Nov, in order
        date = "2026-11-%02d" % day
        kind = kinds[i]
        if kind in ("duplicate", "rebill") and not (issued if kind == "duplicate" else billable):
            kind = None
        if kind is None and deferred and deferred[0][0] <= i:
            _, sk, po_no, lines = deferred.pop(0)     # second half of a split PO arrives
            sup = sups[sk]
            sup["n"] += 1
            text, truth = _render(sup, "%s/%d" % (sup["prefix"], 100 + sup["n"]), date, po_no, lines, {})
            fname = "m%03d-%s-%s.txt" % (i + 1, sup["layout"], "split2")
            invoices.append((fname, text))
            fields[fname] = truth
            expected[fname] = ("auto_approve", None)
            issued.append((text, truth, sk))
            continue
        if kind == "rebill":
            sk, po_no, lines = rnd.choice(billable)    # same PO and goods receipt, billed again
            sup = sups[sk]
            sup["n"] += 1
            text, truth = _render(sup, "%s/%d" % (sup["prefix"], 100 + sup["n"]), date, po_no, lines, {})
            fname = "m%03d-%s-%s.txt" % (i + 1, sup["layout"], "rebill")
            invoices.append((fname, text))
            fields[fname] = truth
            expected[fname] = ("hold", None)
            continue
        if kind == "duplicate":
            src = rnd.choice(issued)                  # a clean invoice comes in again
            text, truth, sup_k = src
            sup = sups[sup_k]
            fname = "m%03d-%s-%s.txt" % (i + 1, sup["layout"], "duplicate")
            invoices.append((fname, text))
            expected[fname] = ("reject", None)
            fields[fname] = truth
            continue
        sk = rnd.choices(range(len(sups)), weights)[0]
        sup = sups[sk]
        sup["n"] += 1
        po_no = "PO-%05d" % (51000 + i)
        n_lines = rnd.choice([1, 1, 2, 2, 3])
        lines = []
        for sku, desc, rate in rnd.sample(sup["catalog"], min(n_lines, len(sup["catalog"]))):
            qty = rnd.choice([10, 20, 25, 40, 50, 60, 80, 100, 120, 150, 200, 250, 300, 400, 500])
            lines.append([sku, desc, qty, rate])
        taxable = sum(q * r for _, _, q, r in lines)
        if kind == "high_value":
            while taxable * (1 + sup["gst"] / 100.0) <= 210000:
                lines[0][2] *= 2
                taxable = sum(q * r for _, _, q, r in lines)
        elif taxable * (1 + sup["gst"] / 100.0) > 190000:
            # keep ordinary invoices under the auto-approve limit
            for l in lines:
                l[2] = max(1, int(l[2] * 150000 / (taxable * (1 + sup["gst"] / 100.0))))
            taxable = sum(q * r for _, _, q, r in lines)
        if kind == "split":
            for l in lines:
                l[2] = max(2, l[2] - l[2] % 2)
            taxable = sum(q * r for _, _, q, r in lines)
        po_lines = [{"sku": s, "desc": d, "qty": q, "rate": r} for s, d, q, r in lines]
        received = {s: q for s, _, q, _ in lines}
        billed = [tuple(l) for l in lines]
        kw = {}
        gstin = sup["gstin"]
        if kind == "price_drift":
            s, d, q, r = billed[0]
            billed[0] = (s, d, q, round(r * rnd.choice([1.03, 1.05, 1.08, 1.12]), 2))
        elif kind == "over_receipt":
            received[billed[0][0]] = int(billed[0][2] * 0.8)
        elif kind == "over_po":
            s, d, q, r = billed[0]
            billed[0] = (s, d, q + rnd.choice([5, 10, 20]), r)
            po_lines[0]["qty"] = q
        elif kind == "wrong_tax_type":
            kw["wrong_tax_type"] = True
        elif kind == "total_error":
            kw["total_delta"] = rnd.choice([100.0, 500.0, 900.0, -250.0])
        elif kind == "gstin_typo":
            body = list(gstin)
            p = rnd.choice([3, 4, 5, 6])
            body[p] = rnd.choice([c for c in string.ascii_uppercase if c != body[p]])
            gstin = "".join(body)
        elif kind == "missing_po":
            kw["drop_po"] = True
        elif kind == "split":
            billed = [(s, d, q // 2, r) for s, d, q, r in billed]
            deferred.append((i + rnd.randint(3, 40), sk, po_no, billed))
            deferred.sort(key=lambda x: x[0])
        pos.append({"po_no": po_no, "supplier_gstin": sup["gstin"], "gst_rate_pct": sup["gst"], "lines": po_lines})
        grns.append({"po_no": po_no, "lines": [{"sku": s, "qty": received[s]} for s in received]})
        inv_no = "%s/%d" % (sup["prefix"], 100 + sup["n"])
        text, truth = _render(sup, inv_no, date, po_no, billed, kw, gstin)
        fname = "m%03d-%s-%s.txt" % (i + 1, sup["layout"], {"split": "split1"}.get(kind, kind or "clean"))
        invoices.append((fname, text))
        fields[fname] = truth
        if kind is None:
            expected[fname] = ("auto_approve", None)
            issued.append((text, truth, sk))
            billable.append((sk, po_no, billed))
        elif kind == "high_value":
            expected[fname] = ("needs_approval", None)
            issued.append((text, truth, sk))
            billable.append((sk, po_no, billed))
        elif kind == "split":
            expected[fname] = ("auto_approve", None)
            issued.append((text, truth, sk))
        elif kind == "not_in_2b":
            expected[fname] = ("hold", None)
            not_filed.add(fname)
        elif kind == "missing_po":
            expected[fname] = ("human_review", None)
        else:
            expected[fname] = ("hold", None)

    for fname, text in invoices:
        with open(os.path.join(OUT, "invoices", fname), "w", encoding="utf-8") as f:
            f.write(text)
    master = {"buyer": "Example Foods Pvt Ltd", "buyer_gstin": BUYER,
              "suppliers": [{"name": s["name"], "gstin": s["gstin"], "language": s["language"], "msme": s["msme"]}
                            for s in sups],
              "purchase_orders": pos, "goods_receipts": grns}
    # GSTR-2B: what suppliers reported against our GSTIN. A supplier files under its real
    # GSTIN, so an invoice with a mistyped GSTIN does not match its filing either.
    real = {s["gstin"] for s in sups}
    gstr2b, seen2b = [], set()
    for fname, _ in invoices:
        t = fields[fname]
        k = (t["supplier_gstin"], t["invoice_no"])
        if fname in not_filed or k in seen2b or t["supplier_gstin"] not in real:
            continue
        seen2b.add(k)
        gstr2b.append({"supplier_gstin": k[0], "invoice_no": k[1], "taxable_value": t["taxable_value"],
                       "tax": t["tax"], "period": "2026-11"})
    for name, obj in (("master.json", master), ("expected.json", expected), ("fields.json", fields),
                      ("gstr2b.json", gstr2b)):
        with open(os.path.join(OUT, name), "w", encoding="utf-8") as f:
            json.dump(obj, f, indent=1, ensure_ascii=False)
    mix = {}
    for a, _ in expected.values():
        mix[a] = mix.get(a, 0) + 1
    langs = {}
    for s in sups:
        langs[s["language"]] = langs.get(s["language"], 0) + s["n"]
    print("wrote %d invoices from %d suppliers; expected decisions %s; invoices by language %s"
          % (len(invoices), len(sups), mix, langs))


def _render(sup, inv_no, date, po_no, lines, kw, gstin=None):
    lang = sup["layout"].split("-")[0]
    header = None if lang != "en" or sup["layout"] == "en-std" else sup["name"].upper()
    return render(sup["layout"], sup["name"], gstin or sup["gstin"], BUYER, inv_no, date, po_no, lines, sup["gst"],
                  sup["gstin"][:2] != BUYER[:2], fmt=sup["fmt"], digits=sup["digits"], header=header, **kw)


if __name__ == "__main__":
    main()
