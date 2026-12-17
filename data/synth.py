"""Shared helpers for the synthetic data: invoice layouts in English and seven Indian
languages, and money arithmetic. All companies, GSTINs and amounts are made up."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from ledgerlens.gst import make_gstin  # noqa: E402,F401

# label order: title, supplier, supplier gstin, buyer gstin, invoice no, invoice date,
#              po no, items, taxable value, cgst, sgst, igst, total
LAYOUTS = {
    "en-std": ["TAX INVOICE", "Supplier", "Supplier GSTIN", "Buyer GSTIN", "Invoice No", "Invoice Date",
               "PO No", "Items", "Taxable Value", "CGST", "SGST", "IGST", "Total"],
    "en-b": ["INVOICE", "Vendor", "GST No.", "Billed to GST", "Bill #", "Dated", "Your order ref", "----",
             "Sub Total", "Central Tax", "State Tax", "Integrated Tax", "Grand Total"],
    "en-c": ["Tax Invoice (Original for Recipient)", "Seller", "Seller GSTIN", "Recipient GSTIN", "Inv. No.",
             "Inv. Date", "Order No.", "Particulars", "Assessable Value", "CGST Amt", "SGST Amt", "IGST Amt",
             "Amount Payable"],
    "en-d": ["BILL OF SUPPLY CUM TAX INVOICE", "M/s", "GSTIN/UIN of Supplier", "GSTIN of Buyer", "Bill No",
             "Bill Date", "Buyer's Order No.", "Description of Goods", "Taxable Amt", "Central GST",
             "State GST", "Integrated GST", "Invoice Value"],
    "hi": ["कर बीजक", "आपूर्तिकर्ता", "आपूर्तिकर्ता जीएसटीआईएन", "क्रेता जीएसटीआईएन", "बीजक संख्या",
           "बीजक दिनांक", "क्रय आदेश संख्या", "वस्तुएँ", "कर योग्य मूल्य", "सीजीएसटी", "एसजीएसटी", "आईजीएसटी",
           "कुल राशि"],
    "mr": ["कर बीजक", "पुरवठादार", "पुरवठादार जीएसटीआयएन", "खरेदीदार जीएसटीआयएन", "बीजक क्रमांक",
           "बीजक दिनांक", "खरेदी आदेश क्रमांक", "वस्तू", "करपात्र मूल्य", "सीजीएसटी", "एसजीएसटी", "आयजीएसटी",
           "एकूण रक्कम"],
    "ta": ["வரி விலைப்பட்டியல்", "வழங்குநர்", "வழங்குநர் ஜிஎஸ்டிஐஎன்", "வாங்குபவர் ஜிஎஸ்டிஐஎன்",
           "விலைப்பட்டியல் எண்", "விலைப்பட்டியல் தேதி", "கொள்முதல் ஆணை எண்", "பொருட்கள்",
           "வரிக்குட்பட்ட மதிப்பு", "சிஜிஎஸ்டி", "எஸ்ஜிஎஸ்டி", "ஐஜிஎஸ்டி", "மொத்தத் தொகை"],
    "te": ["పన్ను ఇన్‌వాయిస్", "సరఫరాదారు", "సరఫరాదారు జీఎస్టీఐఎన్", "కొనుగోలుదారు జీఎస్టీఐఎన్",
           "ఇన్‌వాయిస్ సంఖ్య", "ఇన్‌వాయిస్ తేదీ", "కొనుగోలు ఆర్డర్ సంఖ్య", "వస్తువులు",
           "పన్ను విధించదగిన విలువ", "సీజీఎస్టీ", "ఎస్జీఎస్టీ", "ఐజీఎస్టీ", "మొత్తం"],
    "kn": ["ತೆರಿಗೆ ಸರಕುಪಟ್ಟಿ", "ಪೂರೈಕೆದಾರ", "ಪೂರೈಕೆದಾರ ಜಿಎಸ್‌ಟಿಐಎನ್", "ಖರೀದಿದಾರ ಜಿಎಸ್‌ಟಿಐಎನ್",
           "ಸರಕುಪಟ್ಟಿ ಸಂಖ್ಯೆ", "ಸರಕುಪಟ್ಟಿ ದಿನಾಂಕ", "ಖರೀದಿ ಆದೇಶ ಸಂಖ್ಯೆ", "ವಸ್ತುಗಳು",
           "ತೆರಿಗೆಗೆ ಒಳಪಡುವ ಮೌಲ್ಯ", "ಸಿಜಿಎಸ್‌ಟಿ", "ಎಸ್‌ಜಿಎಸ್‌ಟಿ", "ಐಜಿಎಸ್‌ಟಿ", "ಒಟ್ಟು ಮೊತ್ತ"],
    "bn": ["কর চালান", "সরবরাহকারী", "সরবরাহকারীর জিএসটিআইএন", "ক্রেতার জিএসটিআইএন", "চালান নম্বর",
           "চালানের তারিখ", "ক্রয় আদেশ নম্বর", "পণ্য", "করযোগ্য মূল্য", "সিজিএসটি", "এসজিএসটি", "আইজিএসটি",
           "মোট পরিমাণ"],
    "gu": ["કર ભરતિયું", "સપ્લાયર", "સપ્લાયર જીએસટીઆઈએન", "ખરીદનાર જીએસટીઆઈએન", "ભરતિયા નંબર",
           "ભરતિયા તારીખ", "ખરીદ ઓર્ડર નંબર", "વસ્તુઓ", "કરપાત્ર મૂલ્ય", "સીજીએસટી", "એસજીએસટી", "આઈજીએસટી",
           "કુલ રકમ"],
}
LANG_CODE = {"en": "en-IN", "hi": "hi-IN", "mr": "mr-IN", "ta": "ta-IN", "te": "te-IN", "kn": "kn-IN",
             "bn": "bn-IN", "gu": "gu-IN"}
# Indian-script digits, used on some invoices for amounts
DIGIT_ZERO = {"hi": 0x0966, "mr": 0x0966, "bn": 0x09E6, "gu": 0x0AE6, "ta": 0x0BE6, "te": 0x0C66, "kn": 0x0CE6}


def money(lines, gst_pct, inter, tax_override=None):
    taxable = round(sum(q * r for _, _, q, r in lines), 2)
    tax = round(taxable * gst_pct / 100.0, 2)
    if tax_override is not None:
        inter = tax_override
    if inter:
        return taxable, 0.0, 0.0, tax, round(taxable + tax, 2)
    return taxable, round(tax / 2, 2), round(tax / 2, 2), 0.0, round(taxable + tax, 2)


def indian(x):
    """1234567.5 -> '12,34,567.50' (Indian digit grouping)."""
    s = "%.2f" % x
    whole, frac = s.split(".")
    neg = whole.startswith("-")
    whole = whole.lstrip("-")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join(groups + [tail])
    return ("-" if neg else "") + whole + "." + frac


def native_digits(s, lang):
    z = DIGIT_ZERO.get(lang)
    if not z:
        return s
    return "".join(chr(z + int(c)) if c.isdigit() and c.isascii() else c for c in s)


def render(layout, name, gstin, buyer, inv_no, date, po, lines, gst_pct, inter, *, wrong_tax_type=False,
           drop_po=False, total_delta=0.0, fmt="plain", digits=None, header=None, footer=None):
    """Return (invoice text, truth fields). fmt: plain | indian | rs (amount style)."""
    L = LAYOUTS[layout]
    t, c, sg, i, tot = money(lines, gst_pct, inter, tax_override=(not inter) if wrong_tax_type else None)
    lang = layout.split("-")[0]

    def amt(x):
        s = indian(x) if fmt == "indian" else "%.2f" % x
        if fmt == "rs":
            s = "Rs. " + s
        if fmt == "inr":
            s = "₹ " + indian(x)
        return native_digits(s, lang) if digits else s

    out = []
    if header:
        out.append(header)
    out += [L[0], "%s: %s" % (L[1], name), "%s: %s" % (L[2], gstin), "%s: %s" % (L[3], buyer),
            "%s: %s" % (L[4], inv_no), "%s: %s" % (L[5], date)]
    if not drop_po:
        out.append("%s: %s" % (L[6], po))
    out.append(L[7] if L[7] == "----" else L[7] + ":")
    out += ["%s | %s | %g | %s" % (s, d, q, ("%.2f" % r) if fmt != "indian" else indian(r)) for s, d, q, r in lines]
    if L[7] == "----":
        out.append("----")
    out.append("%s: %s" % (L[8], amt(t)))
    if i:
        out.append("%s @%d%%: %s" % (L[11], gst_pct, amt(i)))
    else:
        out += ["%s @%g%%: %s" % (L[9], gst_pct / 2.0, amt(c)), "%s @%g%%: %s" % (L[10], gst_pct / 2.0, amt(sg))]
    out.append("%s: %s" % (L[12], amt(tot + total_delta)))
    if footer:
        out.append(footer)
    truth = {"supplier_gstin": gstin, "invoice_no": inv_no, "po_no": None if drop_po else po,
             "taxable_value": t, "tax": round(c + sg + i, 2), "total": round(tot + total_delta, 2),
             "n_items": len(lines)}
    return "\n".join(out) + "\n", truth
