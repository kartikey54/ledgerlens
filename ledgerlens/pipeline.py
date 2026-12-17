"""End-to-end accounts-payable run: extract, check, decide, draft, log, meter."""
import hashlib
import json
import os
import re
import time

from .checks import all_checks
from .extract import Extractor

AUTO_APPROVE_LIMIT_INR = 200000.0   # above this a human approves, even when clean

# ROI assumptions. Every one is an input, not a measurement; change them in roi.json.
DEFAULT_ROI = {
    "invoices_per_month": 5000,
    "manual_minutes_per_invoice": 12.0,     # key-in, match, GST check, file
    "clerk_cost_inr_per_month": 40000.0,    # fully loaded AP executive
    "clerk_hours_per_month": 176.0,
    "exception_rate": 0.20,                 # share of invoices held or sent to review
    "approval_rate": 0.10,                  # share above the auto-approve limit
    "exception_minutes": 10.0,              # human time on a held invoice (findings and vendor note ready)
    "approval_minutes": 2.0,                # human time on a high-value approval
    "price_inr_per_invoice": 6.0,           # what we would charge (business model)
    "scanned_share": 0.30,                  # invoices that arrive as scans and need Document AI
    "pages_per_scanned_invoice": 1.5,
    "non_english_exception_share": 0.30,    # held invoices whose supplier gets a translated note
}
DOC_AI_INR_PER_PAGE = 0.50                  # Sarvam Document AI Parse API, published rate


class AuditLog:
    """Append-only JSONL; each row carries the hash of the previous row.

    A new run starts a new log file; resume=True appends to an existing log
    (for example human decisions after the run). head is the hash of the last row,
    saved in report.json so a deleted or edited last row is also detected.
    """

    def __init__(self, path, resume=False):
        self.path = path
        self.prev = "0" * 64
        if resume and os.path.exists(path):
            ok, bad = verify_chain(path)
            if not ok:
                raise ValueError("audit chain broken at row %d" % bad)
            self.prev = chain_head(path)
        else:
            open(path, "w", encoding="utf-8").close()

    @property
    def head(self):
        return self.prev

    def write(self, row):
        row = dict(row, prev=self.prev, ts=round(time.time(), 3))
        line = json.dumps(row, ensure_ascii=False, sort_keys=True)
        self.prev = hashlib.sha256(line.encode()).hexdigest()
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(line + "\n")


def chain_head(path):
    prev = "0" * 64
    with open(path, encoding="utf-8") as f:
        for line in f:
            prev = hashlib.sha256(line.rstrip("\n").encode()).hexdigest()
    return prev


def record_human_decision(audit_path, invoice_no, decision, by, note=""):
    """A person approves or rejects a held / high-value invoice; logged on the same chain."""
    if decision not in ("approve", "reject"):
        raise ValueError("decision must be approve or reject")
    log = AuditLog(audit_path, resume=True)
    log.write({"event": "human_decision", "invoice_no": invoice_no, "decision": decision,
               "by": by, "note": note})
    return log.head


def verify_chain(path):
    prev = "0" * 64
    with open(path, encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            if json.loads(line)["prev"] != prev:
                return False, n
            prev = hashlib.sha256(line.rstrip("\n").encode()).hexdigest()
    return True, 0


def language(text):
    return "hi-IN" if re.search(r"[\u0900-\u097F]", text) else "en-IN"


def vendor_note(inv, issues):
    return ("Dear %s, invoice %s against %s is on hold. Please send a corrected invoice or a "
            "credit note for: %s." % (inv.get("supplier_name") or "Supplier", inv.get("invoice_no"),
                                       inv.get("po_no"), "; ".join(issues)))


def decide(inv, conf, issues):
    if any(i.startswith("duplicate") for i in issues):
        return "reject", "duplicate invoice"
    if conf < 0.99:
        return "human_review", "extraction confidence %.0f%%" % (conf * 100)
    if issues:
        return "hold", "exception: vendor query drafted"
    if inv["total"] > AUTO_APPROVE_LIMIT_INR:
        return "needs_approval", "clean, but above auto-approve limit"
    return "auto_approve", "clean three-way match"


def run(data_dir, out_dir, sarvam):
    os.makedirs(out_dir, exist_ok=True)
    master = json.load(open(os.path.join(data_dir, "master.json")))
    buyer = master["buyer_gstin"]
    pos = {p["po_no"]: p for p in master["purchase_orders"]}
    grns = {g["po_no"]: g for g in master["goods_receipts"]}
    ex = Extractor(sarvam, buyer)
    log = AuditLog(os.path.join(out_dir, "audit.jsonl"))
    seen, rows = set(), []
    inv_dir = os.path.join(data_dir, "invoices")
    for name in sorted(os.listdir(inv_dir)):
        text = open(os.path.join(inv_dir, name), encoding="utf-8").read()
        n_calls, t0 = len(sarvam.calls), time.time()
        inv, tier, conf = ex.extract(text)
        issues, key = all_checks(inv, pos.get(inv.get("po_no")), grns.get(inv.get("po_no")), buyer, seen)
        action, why = decide(inv, conf, issues)
        if action in ("auto_approve", "needs_approval"):
            seen.add(key)  # held invoices may come back corrected under the same number
        note = None
        if action == "hold":
            note = vendor_note(inv, issues)
            lang = language(text)
            if lang != "en-IN":
                note = sarvam.translate(note, target=lang)
        calls = sarvam.calls[n_calls:]
        row = {"file": name, "invoice_no": inv.get("invoice_no"), "supplier": inv.get("supplier_name"),
               "language": language(text), "tier": tier, "confidence": round(conf, 2),
               "total": inv.get("total"), "issues": issues, "action": action, "reason": why,
               "vendor_note": note, "ai_inr": round(sum(c["inr"] for c in calls), 5),
               "ai_calls": len(calls), "estimated": any(c.get("estimated") for c in calls),
               "ms": int((time.time() - t0) * 1000)}
        rows.append(row)
        log.write({"event": "invoice_decided", "doc_sha256": hashlib.sha256(text.encode()).hexdigest(),
                   "extracted": inv, **row})
    return rows, log.head


def accuracy(rows, expected):
    """Share of decisions (and tiers) that match the ground truth file."""
    hit = sum(expected.get(r["file"], [None])[0] == r["action"] for r in rows)
    return {"decisions_correct": hit, "decisions_total": len(rows),
            "error_rate": round(1 - hit / float(len(rows)), 3)}


def latency_by_tier(rows):
    out = {}
    for r in rows:
        out.setdefault(r["tier"], []).append(r["ms"])
    return {k: {"n": len(v), "avg_ms": int(sum(v) / len(v)), "max_ms": max(v)} for k, v in out.items()}


def roi(rows, params=None):
    p = dict(DEFAULT_ROI, **(params or {}))
    n = len(rows)
    rate = p["clerk_cost_inr_per_month"] / p["clerk_hours_per_month"] / 60.0  # INR per minute
    manual = p["manual_minutes_per_invoice"] * rate
    held = sum(r["action"] in ("hold", "human_review", "reject") for r in rows) / float(n)
    approve = sum(r["action"] == "needs_approval" for r in rows) / float(n)
    llm_calls = [r for r in rows if r["tier"] == "sarvam-105b"]
    llm_per_call = (sum(r["ai_inr"] for r in llm_calls) / len(llm_calls)) if llm_calls else 0.0
    notes = [r for r in rows if r.get("vendor_note") and r["language"] != "en-IN"]
    translate_per_note = (sum(r["ai_inr"] for r in notes) / len(notes)) if notes else 0.0
    llm_share = len(llm_calls) / float(n)
    doc_ai = p["scanned_share"] * p["pages_per_scanned_invoice"] * DOC_AI_INR_PER_PAGE
    # Projected AI cost per invoice at production mix: LLM reads (run share, falls as layouts
    # are learned) + Document AI for scans + translated notes on non-English exceptions.
    ai = (llm_share * llm_per_call + doc_ai
          + p["exception_rate"] * p["non_english_exception_share"] * translate_per_note)
    ai_all_llm = llm_per_call + doc_ai + p["exception_rate"] * p["non_english_exception_share"] * translate_per_note
    # The demo set is built to be exception-heavy; ROI uses the assumed real-world rates.
    human = (p["exception_rate"] * p["exception_minutes"] + p["approval_rate"] * p["approval_minutes"]) * rate
    agent = ai + human
    vol = p["invoices_per_month"]
    return {
        "assumptions": p,
        "invoices_in_run": n,
        "run_exception_share": round(held, 3),
        "run_approval_share": round(approve, 3),
        "measured_llm_inr_per_call": round(llm_per_call, 4),
        "measured_translate_inr_per_note": round(translate_per_note, 4),
        "projected_doc_ai_inr_per_invoice": round(doc_ai, 4),
        "ai_inr_per_invoice_if_every_invoice_used_llm": round(ai_all_llm, 4),
        # exception rate at which the customer's saving reaches zero (can exceed 1.0)
        "break_even_exception_rate": round((manual - ai - p["price_inr_per_invoice"]
                                            - p["approval_rate"] * p["approval_minutes"] * rate)
                                           / (p["exception_minutes"] * rate), 2),
        "ai_share_of_price_pct": round(ai / p["price_inr_per_invoice"] * 100, 1),
        "auto_share": round(sum(r["action"] == "auto_approve" for r in rows) / float(n), 3),
        "ai_inr_per_invoice": round(ai, 4),
        "human_inr_per_invoice_with_agent": round(human, 2),
        "manual_inr_per_invoice": round(manual, 2),
        "cost_with_agent_inr_per_invoice": round(agent, 2),
        "monthly_manual_inr": round(manual * vol),
        "monthly_with_agent_inr": round((agent + p["price_inr_per_invoice"]) * vol),
        "monthly_saving_inr": round((manual - agent - p["price_inr_per_invoice"]) * vol),
        "hours_freed_per_month": round((p["manual_minutes_per_invoice"] - human / rate) * vol / 60.0),
    }
