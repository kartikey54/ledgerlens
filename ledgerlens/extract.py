"""Tiered invoice extraction: cheapest step that works wins.

Tier 1  rules        English labels we know              cost 0
Tier 2  template     labels learned for this supplier    cost 0
Tier 3  Sarvam 105B  any layout, Indian languages       metered
        first try: reasoning off (fast, cheap); if the validators reject the
        answer, one retry with reasoning on and the validator's findings.

After a tier-3 extraction, the supplier's labels are learned so its next
invoice is handled by tier 2 for free.

Everything a model returns is coerced and validated before any check runs:
numbers may come back as strings, with rupee signs, Indian digit grouping or
Indian-script digits, or as null.
"""
import json
import os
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

# Used only by the offline stand-in for Sarvam 105B (see README, "Honest notes"): every
# label the synthetic layouts use. Live mode never reads this file.
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "offline_lexicon.json"), encoding="utf-8") as _f:
    OFFLINE_LEXICON = dict(RULE_LABELS, **json.load(_f))

GSTIN_ANY = re.compile(r"\b[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]\b")
ITEM_RE = re.compile(r"^\s*(SKU-[A-Z0-9]+)\s*\|\s*([^|]+?)\s*\|\s*([\d.,]+)\s*\|\s*([\d.,]+)\s*$")


# Indian-script digits -> ASCII (Devanagari, Bengali, Gujarati, Tamil, Telugu, Kannada)
_DIGITS = {}
for _zero in (0x0966, 0x09E6, 0x0AE6, 0x0BE6, 0x0C66, 0x0CE6):
    for _d in range(10):
        _DIGITS[_zero + _d] = ord("0") + _d


def _num(s):
    s = str(s).translate(_DIGITS).replace("₹", " ")
    m = re.search(r"-?\d[\d,]*(?:\.\d+)?", s)
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", ""))
    except ValueError:
        return None


def to_num(v):
    """Coerce a model's number: 1000, "1,00,000.00", "₹ 5", "५००", None -> float or None."""
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    return _num(v)


def to_str(v):
    if v is None or isinstance(v, (dict, list)):
        return None
    v = str(v).strip()
    return v or None


def coerce(raw):
    """Turn whatever the model returned into a well-typed invoice dict."""
    raw = raw if isinstance(raw, dict) else {}
    inv = {}
    for f in SCALARS:
        inv[f] = to_num(raw.get(f)) if f in NUMERIC else to_str(raw.get(f))
    for f in ("cgst", "sgst", "igst"):
        inv[f] = inv[f] or 0.0
    if inv.get("supplier_gstin"):
        inv["supplier_gstin"] = inv["supplier_gstin"].replace(" ", "").upper()
    items = []
    for i in raw.get("items") or []:
        if not isinstance(i, dict):
            continue
        sku, qty, rate = to_str(i.get("sku")), to_num(i.get("qty")), to_num(i.get("rate"))
        if sku and qty is not None and rate is not None:
            items.append({"sku": sku, "desc": to_str(i.get("desc")) or "", "qty": qty, "rate": rate})
    inv["items"] = items
    return inv


def validate(inv):
    """Plain-language findings a retry can act on. Empty list = looks right."""
    out = [("%s is missing" % f) for f in REQUIRED if inv.get(f) in (None, "")]
    if not inv.get("items"):
        out.append("no line items")
    elif inv.get("taxable_value") is not None:
        s = sum(i["qty"] * i["rate"] for i in inv["items"])
        if abs(s - inv["taxable_value"]) > 1.0:
            out.append("line items add up to %.2f but taxable_value is %.2f" % (s, inv["taxable_value"]))
    if inv.get("taxable_value") is not None and inv.get("total") is not None:
        tax = (inv.get("cgst") or 0) + (inv.get("sgst") or 0) + (inv.get("igst") or 0)
        if abs(inv["taxable_value"] + tax - inv["total"]) > 1.0:
            # may be a real error on the invoice; one re-read tells a misread from a wrong invoice
            out.append("taxable_value %.2f plus tax %.2f is not the total %.2f; check every tax line"
                       % (inv["taxable_value"], tax, inv["total"]))
    return out


def _norm_label(lbl):
    lbl = re.sub(r"@\s*[\d.]+\s*%", "", lbl)
    return re.sub(r"\s+", " ", lbl).strip().lower()


def _html_tables(text):
    """Document AI returns tables as HTML inside its markdown: one line per row."""
    if "<tr" not in text:
        return text

    def row(m):
        cells = [re.sub(r"<[^>]+>", "", c).strip() for c in
                 re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", m.group(0), re.S)]
        return "\n" + " | ".join(cells) + "\n"
    text = re.sub(r"<tr[^>]*>.*?</tr>", row, text, flags=re.S)
    return re.sub(r"</?(table|thead|tbody|tfoot)[^>]*>", "", text)


def clean_lines(text):
    """Normalise plain text and Document AI markdown into 'label: value' and item lines."""
    out = []
    text = _html_tables(text)
    for line in text.splitlines():
        line = line.replace("**", "").replace("__", "").strip()
        line = re.sub(r"^#+\s*", "", line)
        line = re.sub(r"^[-*]\s+", "", line)
        if line.startswith("|") and line.endswith("|") and len(line) > 1:
            cells = [c.strip() for c in line.strip("|").split("|")]
            if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                continue  # table separator row
            cells = [c for c in cells if c != ""]
            if len(cells) == 2 and not cells[0].upper().startswith("SKU-"):
                line = "%s: %s" % (cells[0].rstrip(":"), cells[1])
            else:
                line = " | ".join(cells)
        out.append(line)
    return out


def parse_with_labels(text, labels):
    out, items = {}, []
    for line in clean_lines(text):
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
    tv = to_num(inv.get("taxable_value"))
    if inv.get("items") and tv:
        s = sum((to_num(i.get("qty")) or 0) * (to_num(i.get("rate")) or 0) for i in inv["items"])
        checks.append(abs(s - tv) <= 1.0)
    else:
        checks.append(False)
    return sum(checks) / float(len(checks))


def unknown_tax_lines(text, labels):
    """Tax lines ('X @9%: ...') whose label the template has never seen. A template that
    learned only IGST must not silently read a CGST+SGST invoice as zero tax."""
    for line in clean_lines(text):
        if ":" in line and re.search(r"@\s*[\d.]+\s*%", line.split(":", 1)[0]):
            if _norm_label(line.split(":", 1)[0]) not in labels:
                return True
    return False


def learn_template(text, inv):
    """Map this document's raw labels to fields, from a trusted extraction."""
    tmpl = {}
    for line in clean_lines(text):
        if ":" not in line or ITEM_RE.match(line):
            continue
        lbl, val = line.split(":", 1)
        for f in SCALARS:
            v = inv.get(f)
            if v in (None, "", 0, 0.0) or f in tmpl.values():
                continue
            hit = (abs((_num(val) if _num(val) is not None else -1) - v) < 0.01) if f in NUMERIC \
                else (str(v).strip() == val.strip())
            if hit:
                tmpl[_norm_label(lbl)] = f
                break
    return tmpl


SYSTEM = ("You read Indian GST invoices in English or any Indian language and return their fields "
          "as JSON. Copy identifiers (GSTINs, invoice and PO numbers, SKUs) exactly as printed, in "
          "Latin characters. Convert numbers to plain decimals. Use null when a field is absent; "
          "never guess a PO number.")

_NUM = {"type": ["number", "null"]}
_STR = {"type": ["string", "null"]}
SCHEMA = {
    "type": "object",
    "properties": dict({f: (_NUM if f in NUMERIC else _STR) for f in SCALARS}, items={
        "type": "array", "items": {"type": "object", "properties": {
            "sku": {"type": "string"}, "desc": {"type": "string"},
            "qty": {"type": "number"}, "rate": {"type": "number"}},
            "required": ["sku", "desc", "qty", "rate"], "additionalProperties": False}}),
    "required": SCALARS + ["items"],
    "additionalProperties": False,
}


class Extractor:
    """extract() returns (invoice, tier, confidence, info). info says which LLM
    attempts ran (effort levels) and what the validators found."""

    def __init__(self, sarvam, buyer_gstin, min_conf=0.99, always_llm=False):
        self.sarvam = sarvam
        self.buyer_gstin = buyer_gstin
        self.min_conf = min_conf
        self.always_llm = always_llm  # ablation baseline: skip the free tiers
        self.templates = {}  # supplier GSTIN -> label map

    def supplier_hint(self, text):
        for g in GSTIN_ANY.findall(text):
            if g != self.buyer_gstin:
                return g
        return None

    def extract(self, text):
        info = {"llm_attempts": []}
        inv = parse_with_labels(text, RULE_LABELS)
        c = confidence(inv)
        if c >= self.min_conf and not self.always_llm:
            return inv, "rules", c, info
        hint = self.supplier_hint(text)
        if hint in self.templates and not self.always_llm:
            inv = parse_with_labels(text, self.templates[hint])
            c = confidence(inv)
            if c >= self.min_conf and not unknown_tax_lines(text, self.templates[hint]):
                return inv, "template", c, info
        offline = lambda t: parse_with_labels(t, OFFLINE_LEXICON)  # noqa: E731
        # Attempt 1: reasoning off. Cheap and about 1 to 2 s.
        inv = coerce(self.sarvam.chat_json(SYSTEM, text, offline, schema=SCHEMA, effort="none"))
        problems = validate(inv)
        info["llm_attempts"].append({"effort": "none", "problems": problems})
        # A missing PO number is usually really missing; re-reading will not find it.
        fixable = [p for p in problems if p != "po_no is missing"]
        if fixable and not self.sarvam.offline:
            # Attempt 2: reasoning on, told exactly what failed. Only for answers that
            # did not pass the validators.
            retry = (text + "\n\nA first reading of this invoice failed these checks: "
                     + "; ".join(problems) + ". Read it again carefully. Amounts may use Indian digit "
                     "grouping (1,23,456.50 is 123456.50; 1,645.50 is 1645.50) or Indian-script digits. "
                     "Check that qty times rate of every line adds up to the taxable value.")
            inv2 = coerce(self.sarvam.chat_json(SYSTEM, retry, offline, schema=SCHEMA, effort="medium",
                                                purpose="extract-retry"))
            p2 = validate(inv2)
            info["llm_attempts"].append({"effort": "medium", "problems": p2})
            # Two readings: keep whichever passes more checks, also trying each one with its
            # empty fields filled from the other (one read often misses a single tax line).
            cands = [(inv, problems), (inv2, p2)]
            for a, b in ((inv, inv2), (inv2, inv)):
                m = dict(a)
                for f in SCALARS:
                    if m.get(f) in (None, 0.0) and b.get(f) not in (None, 0.0):
                        m[f] = b[f]
                cands.append((m, validate(m)))
            inv, problems = min(cands, key=lambda c: len(c[1]))
        c = confidence(inv)
        if c >= self.min_conf and inv.get("supplier_gstin"):
            # extend, not replace: a supplier's next invoice may use labels this one did not
            g = inv["supplier_gstin"]
            self.templates[g] = dict(self.templates.get(g, {}), **learn_template(text, inv))
        return inv, "sarvam-105b", c, info
