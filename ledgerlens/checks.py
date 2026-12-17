"""Three-way match (PO, goods receipt, invoice) plus GST, GSTR-2B and duplicate checks."""
from . import gst

PRICE_TOL_PCT = 1.0   # allowed unit price drift vs PO
QTY_TOL = 0          # billed qty may not exceed received qty


def three_way(inv, po, grn, billed=None):
    """billed: {(po_no, sku): [(invoice_no, qty), ...]} for invoices already approved or
    waiting for approval. Catches the same PO and goods receipt billed twice under a new
    invoice number, or split invoices that add up to more than was ordered or received."""
    issues = []
    if not inv.get("po_no"):
        return ["PO number missing on invoice"]
    if po is None:
        return ["PO %s not found" % inv.get("po_no")]
    if po["supplier_gstin"] != inv.get("supplier_gstin"):
        issues.append("supplier on invoice differs from supplier on the purchase order")
    po_lines = {l["sku"]: l for l in po["lines"]}
    received = {l["sku"]: l["qty"] for l in (grn or {}).get("lines", [])}
    if grn is None:
        issues.append("no goods receipt for PO %s yet" % po["po_no"])
    for it in inv.get("items", []):
        pl = po_lines.get(it["sku"])
        if pl is None:
            issues.append("%s is not on the purchase order" % it["sku"])
            continue
        drift = (it["rate"] - pl["rate"]) / pl["rate"] * 100.0
        if drift > PRICE_TOL_PCT:
            issues.append("%s billed at %.2f, purchase order rate %.2f (+%.1f%%)" % (it["sku"], it["rate"], pl["rate"], drift))
        if it["qty"] > pl["qty"]:
            issues.append("%s billed quantity %g exceeds ordered quantity %g" % (it["sku"], it["qty"], pl["qty"]))
        if grn is not None and it["qty"] > received.get(it["sku"], 0) + QTY_TOL:
            issues.append("%s billed quantity %g, received quantity %g" % (it["sku"], it["qty"], received.get(it["sku"], 0)))
            continue
        if it["qty"] > pl["qty"]:
            continue
        prior = (billed or {}).get((po["po_no"], it["sku"])) or []
        before = sum(q for _, q in prior)
        cap = min(pl["qty"], received.get(it["sku"], 0)) if grn is not None else pl["qty"]
        if prior and before + it["qty"] > cap + QTY_TOL:
            issues.append("%s already billed %g on %s; with this invoice %g, more than the %g %s"
                          % (it["sku"], before, ", ".join(str(n) for n, _ in prior), before + it["qty"], cap,
                             "received" if grn is not None and cap < pl["qty"] else "ordered and received"))
    return issues


def add_billed(billed, inv):
    """Record an approved (or approval-pending) invoice's lines against its PO."""
    for it in inv.get("items") or []:
        billed.setdefault((inv.get("po_no"), it["sku"]), []).append((inv.get("invoice_no"), it["qty"]))


def inv_key(inv):
    return (inv.get("supplier_gstin"), str(inv.get("invoice_no", "")).strip().upper())


def gstr2b_check(inv, gstr2b, tol=1.0):
    """Input tax credit check against the buyer's GSTR-2B (what suppliers filed). The buyer
    can claim the GST on an invoice only if the supplier reported it. gstr2b: {(gstin,
    invoice_no): {"taxable_value", "tax"}}; None means no GSTR-2B data, so no check."""
    if gstr2b is None:
        return []
    tax = sum((inv.get(k) or 0.0) for k in ("cgst", "sgst", "igst"))
    rec = gstr2b.get(inv_key(inv))
    if rec is None:
        return ["not in the supplier's GSTR-2B filing: input tax credit of %.2f at risk" % tax]
    if abs(rec["tax"] - tax) > tol:
        return ["GSTR-2B shows tax %.2f for this invoice, the invoice says %.2f" % (rec["tax"], tax)]
    return []


def all_checks(inv, po, grn, buyer_gstin, seen, billed=None, gstr2b=None):
    issues = []
    ok, why = gst.validate_gstin(inv.get("supplier_gstin", ""))
    if not ok:
        issues.append("supplier " + why)
    key = inv_key(inv)
    if key in seen:
        issues.append("duplicate of invoice %s already processed" % inv.get("invoice_no"))
        return issues, key
    issues += three_way(inv, po, grn, billed)
    if inv.get("taxable_value") is None or inv.get("total") is None:
        issues.append("taxable value or total could not be read")
    elif ok and po is not None:
        issues += gst.check_tax(inv, buyer_gstin, po["gst_rate_pct"])
        issues += gstr2b_check(inv, gstr2b)
    return issues, key
