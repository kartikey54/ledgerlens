"""Three-way match (PO, goods receipt, invoice) plus GST and duplicate checks."""
from . import gst

PRICE_TOL_PCT = 1.0   # allowed unit price drift vs PO
QTY_TOL = 0          # billed qty may not exceed received qty


def three_way(inv, po, grn):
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
    return issues


def all_checks(inv, po, grn, buyer_gstin, seen):
    issues = []
    ok, why = gst.validate_gstin(inv.get("supplier_gstin", ""))
    if not ok:
        issues.append("supplier " + why)
    key = (inv.get("supplier_gstin"), str(inv.get("invoice_no", "")).strip().upper())
    if key in seen:
        issues.append("duplicate of invoice %s already processed" % inv.get("invoice_no"))
    issues += three_way(inv, po, grn)
    if inv.get("taxable_value") is None or inv.get("total") is None:
        issues.append("taxable value or total could not be read")
    elif ok and po is not None:
        issues += gst.check_tax(inv, buyer_gstin, po["gst_rate_pct"])
    return issues, key
