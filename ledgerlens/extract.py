"""Tiered invoice extraction: cheapest step that works wins.

Tier 1  rules        English labels we know              cost 0
Tier 2  template     labels learned for this supplier    cost 0
Tier 3  Sarvam 105B  any layout, any Indian language     metered

After a tier-3 extraction, the supplier's labels are learned so its next
invoice is handled by tier 2 for free.
"""
import json
import re

SCALARS = ["supplier_name", "supplier_gstin", "buyer_gstin", "invoice_no", "invoice_date",
           "po_no", "taxable_value", "cgst", "sgst", "igst", "total"]
REQUIRED = ["supplier_gstin", "invoice_no", "po_no", "taxable_value", "total"]
NUMERIC = {"taxable_value", "cgst", "sgst", "igst", "total"}

RULE_LABELS = {
    "supplier": "supplier_name", "supplier gstin": "supplier_gstin",
    "buyer gstin": "buyer_gstin", "invoice no": "invoice_no", "invoice date": "invoice_date",
    "po no": "po_no", "taxable value": "taxable_value", "cgst": "cgst", "sgst": "sgst",
    "igst": "igst", "total": "total",
}

# Used only by the offline stand-in for Sarvam 105B (see README, "Honest notes").
OFFLINE_LEXICON = dict(RULE_LABELS, **{
    "आपूर्तिकर्ता": "supplier_name", "आपूर्तिकर्ता जीएसटीआईएन": "supplier_gstin",
    "क्रेता जीएसटीआईएन": "buyer_gstin", "बीजक संख्या": "invoice_no",
    "बीजक दिनांक": "invoice_date", "क्रय आदेश संख्या": "po_no",
    "कर योग्य मूल्य": "taxable_value", "सीजीएसटी": "cgst", "एसजीएसटी": "sgst",
    "आईजीएसटी": "igst", "कुल राशि": "total",
    "vendor": "supplier_name", "gst no.": "supplier_gstin", "billed to gst": "buyer_gstin",
    "bill #": "invoice_no", "dated": "invoice_date", "your order ref": "po_no",
    "sub total": "taxable_value", "central tax": "cgst", "state tax": "sgst",
    "integrated tax": "igst", "grand total": "total",
})

GSTIN_ANY = re.compile(r"\b[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]\b")
ITEM_RE = re.compile(r"^\s*(SKU-[A-Z0-9]+)\s*\|\s*([^|]+?)\s*\|\s*([\d.,]+)\s*\|\s*([\d.,]+)\s*$")


def _num(s):
    m = re.search(r"-?[\d,]+(?:\.\d+)?", s.replace("₹", ""))
    return float(m.group(0).replace(",", "")) if m else None


def _norm_label(lbl):
    lbl = re.sub(r"@\s*[\d.]+\s*%", "", lbl)
    return re.sub(r"\s+", " ", lbl).strip().lower()


def parse_with_labels(text, labels):
    out, items = {}, []
    for line in text.splitlines():
        m = ITEM_RE.match(line)
        if m:
            items.append({"sku": m.group(1), "desc": m.group(2), "qty": _num(m.group(3)),
                          "rate": _num(m.group(4))})
            continue
        if ":" not in line:
            continue
        lbl, val = line.split(":", 1)
        field = labels.get(_norm_label(lbl))
        if field and field not in out:
            val = val.strip()
            out[field] = _num(val) if field in NUMERIC else val
    for f in ("cgst", "sgst", "igst"):
        out.setdefault(f, 0.0)
    out["items"] = items
    return out


def confidence(inv):
    """Share of checks passed: required fields present, items present, lines add up."""
    checks = [inv.get(f) not in (None, "") for f in REQUIRED]
    checks.append(bool(inv.get("items")))
    if inv.get("items") and inv.get("taxable_value"):
        s = sum((i.get("qty") or 0) * (i.get("rate") or 0) for i in inv["items"])
        checks.append(abs(s - inv["taxable_value"]) <= 1.0)
    else:
        checks.append(False)
    return sum(checks) / float(len(checks))


def learn_template(text, inv):
    """Map this document's raw labels to fields, from a trusted extraction."""
    tmpl = {}
    for line in text.splitlines():
        if ":" not in line or ITEM_RE.match(line):
            continue
        lbl, val = line.split(":", 1)
        for f in SCALARS:
            v = inv.get(f)
            if v in (None, "", 0, 0.0) or f in tmpl.values():
                continue
            hit = (abs((_num(val) or -1) - v) < 0.01) if f in NUMERIC else (str(v).strip() == val.strip())
            if hit:
                tmpl[_norm_label(lbl)] = f
                break
    return tmpl


SYSTEM = ("You extract fields from Indian GST invoices in any language. Reply with one JSON "
          "object only, keys: " + ", ".join(SCALARS) + ", items (list of sku, desc, qty, rate). "
          "Numbers as numbers. Copy identifiers exactly. Use null when a field is absent.")


class Extractor:
    def __init__(self, sarvam, buyer_gstin, min_conf=0.99):
        self.sarvam = sarvam
        self.buyer_gstin = buyer_gstin
        self.min_conf = min_conf
        self.templates = {}  # supplier GSTIN -> label map

    def supplier_hint(self, text):
        for g in GSTIN_ANY.findall(text):
            if g != self.buyer_gstin:
                return g
        return None

    def extract(self, text):
        """Return (invoice dict, tier name, confidence)."""
        inv = parse_with_labels(text, RULE_LABELS)
        c = confidence(inv)
        if c >= self.min_conf:
            return inv, "rules", c
        hint = self.supplier_hint(text)
        if hint in self.templates:
            inv = parse_with_labels(text, self.templates[hint])
            c = confidence(inv)
            if c >= self.min_conf:
                return inv, "template", c
        inv = self.sarvam.chat_json(SYSTEM, text,
                                    offline_fn=lambda t: parse_with_labels(t, OFFLINE_LEXICON))
        if not isinstance(inv, dict):
            inv = {}
        for f in ("cgst", "sgst", "igst"):
            inv[f] = inv.get(f) or 0.0
        inv["items"] = [i for i in (inv.get("items") or [])
                        if isinstance(i, dict) and i.get("sku") and i.get("qty") is not None
                        and i.get("rate") is not None]
        c = confidence(inv)
        if c >= self.min_conf and inv.get("supplier_gstin"):
            self.templates[inv["supplier_gstin"]] = learn_template(text, inv)
        return inv, "sarvam-105b", c


def dumps(inv):
    return json.dumps(inv, ensure_ascii=False, sort_keys=True)
