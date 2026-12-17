"""GSTIN validation and GST arithmetic checks.

A GSTIN is 15 characters: 2-digit state code, 10-character PAN, entity number,
the letter Z, and a check character computed with a base-36 Luhn-style scheme.
"""
import re

CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
GSTIN_RE = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")

STATES = {
    "07": "Delhi", "09": "Uttar Pradesh", "19": "West Bengal", "24": "Gujarat",
    "27": "Maharashtra", "29": "Karnataka", "32": "Kerala", "33": "Tamil Nadu",
    "36": "Telangana",
}


def check_char(first14):
    total = 0
    for i, ch in enumerate(first14):
        v = CHARS.index(ch)
        prod = v * (2 if i % 2 else 1)
        total += prod // 36 + prod % 36
    return CHARS[(36 - total % 36) % 36]


def make_gstin(state, pan, entity="1"):
    body = state + pan + entity + "Z"
    return body + check_char(body)


def validate_gstin(gstin):
    """Return (ok, reason)."""
    g = (gstin or "").strip().upper()
    if not GSTIN_RE.match(g):
        return False, "GSTIN format is invalid"
    if g[:2] not in STATES:
        return False, "unknown state code %s" % g[:2]
    if check_char(g[:14]) != g[14]:
        return False, "GSTIN check digit does not match"
    return True, "ok"


def expected_tax_type(supplier_gstin, buyer_gstin):
    """Same state: CGST + SGST. Different states: IGST."""
    return "CGST+SGST" if supplier_gstin[:2] == buyer_gstin[:2] else "IGST"


def check_tax(inv, buyer_gstin, rate_pct, tol=1.0):
    """Check tax type and amounts on an extracted invoice. Returns list of issues."""
    issues = []
    want = expected_tax_type(inv["supplier_gstin"], buyer_gstin)
    taxable = inv["taxable_value"]
    tax = round(taxable * rate_pct / 100.0, 2)
    if want == "IGST":
        if inv.get("cgst") or inv.get("sgst"):
            issues.append("inter-state supply billed as CGST+SGST; should be IGST")
        elif abs(inv.get("igst", 0) - tax) > tol:
            issues.append("IGST %.2f differs from expected %.2f" % (inv.get("igst", 0), tax))
    else:
        if inv.get("igst"):
            issues.append("intra-state supply billed as IGST; should be CGST+SGST")
        elif abs(inv.get("cgst", 0) + inv.get("sgst", 0) - tax) > tol:
            issues.append("CGST+SGST %.2f differs from expected %.2f"
                          % (inv.get("cgst", 0) + inv.get("sgst", 0), tax))
    total_tax = inv.get("igst", 0) + inv.get("cgst", 0) + inv.get("sgst", 0)
    if abs(taxable + total_tax - inv["total"]) > tol:
        issues.append("invoice total %.2f does not add up (taxable + tax = %.2f)"
                      % (inv["total"], taxable + total_tax))
    return issues
