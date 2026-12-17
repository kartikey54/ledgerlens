"""End-to-end accounts-payable run: extract, check, decide, draft, log, meter."""
import datetime
import hashlib
import hmac
import json
import os
import re
import time

from .checks import add_billed, all_checks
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


PENDING = ("needs_approval", "hold", "human_review")
INVOICE_BUDGET_INR = 1.50                   # most AI money one invoice may use; see README
MSME_PAY_DAYS = 45   # MSMED Act s.15 with a written agreement; Income-tax Act s.43B(h) disallows the
                     # expense if a micro or small supplier is paid later than this


def _key_path():
    """Signing key for run anchors. Kept outside the log directory, so whoever can edit
    the log cannot re-sign forged anchors. LEDGERLENS_AUDIT_KEY (hex) wins; otherwise a
    0600 file in ~/.ledgerlens, created on first use."""
    return os.environ.get("LEDGERLENS_AUDIT_KEY_FILE") or os.path.join(os.path.expanduser("~"), ".ledgerlens", "audit.key")


def audit_key(create=True):
    env = os.environ.get("LEDGERLENS_AUDIT_KEY")
    if env:
        return bytes.fromhex(env)
    path = _key_path()
    if os.path.exists(path):
        with open(path) as f:
            return bytes.fromhex(f.read().strip())
    if not create:
        return None
    os.makedirs(os.path.dirname(path), exist_ok=True)
    key = os.urandom(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(key.hex())
    return key


def sign_anchor(key, a):
    body = json.dumps({k: v for k, v in a.items() if k != "sig"}, sort_keys=True, ensure_ascii=False)
    return hmac.new(key, body.encode(), hashlib.sha256).hexdigest()


class AuditLog:
    """Append-only JSONL; each row carries the hash of the previous row.

    The log is never truncated: every run appends a run_start row and its rows to the
    same chain, so the whole history stays verifiable. After a run its head hash is
    appended to runs.jsonl next to the log (the anchor), so a deleted or edited last
    row is also detected.
    """

    def __init__(self, path):
        self.path = path
        self.prev = "0" * 64
        if os.path.exists(path) and os.path.getsize(path):
            ok, bad = verify_chain(path)
            if not ok:
                raise ValueError("audit chain broken at row %d" % bad)
            self.prev = chain_head(path)
        else:
            open(path, "a", encoding="utf-8").close()

    @property
    def head(self):
        return self.prev

    def write(self, row):
        row = dict(row, prev=self.prev, ts=round(time.time(), 3))
        line = json.dumps(row, ensure_ascii=False, sort_keys=True, default=str)
        self.prev = hashlib.sha256(line.encode()).hexdigest()
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(line + "\n")


def chain_head(path):
    prev = "0" * 64
    with open(path, encoding="utf-8") as f:
        for line in f:
            prev = hashlib.sha256(line.rstrip("\n").encode()).hexdigest()
    return prev


def verify_chain(path, anchors=None, key=None):
    """Check every row links to the one before. With anchors (runs.jsonl) also check
    that each anchored head hash is still somewhere in the chain. With key, every anchor
    must also carry a valid HMAC-SHA256 signature (returns (False, -2) if not), so a
    rewritten log with re-computed anchors is caught too."""
    prev, seen = "0" * 64, {"0" * 64}
    with open(path, encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            if json.loads(line)["prev"] != prev:
                return False, n
            prev = hashlib.sha256(line.rstrip("\n").encode()).hexdigest()
            seen.add(prev)
    if anchors and os.path.exists(anchors):
        with open(anchors, encoding="utf-8") as f:
            rows = [json.loads(line) for line in f]
        if any(a["head"] not in seen for a in rows):
            return False, -1
        if key is not None and any(not hmac.compare_digest(a.get("sig") or "", sign_anchor(key, a)) for a in rows):
            return False, -2
    return True, 0


def _row_gstin(r):
    return r.get("supplier_gstin") or (r.get("extracted") or {}).get("supplier_gstin")


def pending_states(audit_path, invoice_no):
    """{supplier_gstin: latest state} for every supplier that sent this invoice number.
    Invoice numbers are only unique per supplier, so state is kept per (GSTIN, number).
    A human decision after a decision closes it."""
    out = {}
    with open(audit_path, encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            if r.get("invoice_no") != invoice_no:
                continue
            g = _row_gstin(r)
            if r.get("event") == "invoice_decided":
                out[g] = r.get("action")
            elif r.get("event") == "human_decision":
                out[g] = "decided:" + r.get("decision", "")
    return out


def pending_state(audit_path, invoice_no, supplier_gstin=None):
    """Latest state of one invoice, or None if never seen. Without a GSTIN the invoice
    number must belong to exactly one supplier."""
    states = pending_states(audit_path, invoice_no)
    if supplier_gstin is not None:
        return states.get(supplier_gstin)
    if len(states) > 1:
        raise ValueError("invoice %s exists for %d suppliers (%s); give the supplier GSTIN"
                         % (invoice_no, len(states), ", ".join(sorted(str(g) for g in states))))
    return next(iter(states.values()), None)


def record_human_decision(audit_path, invoice_no, decision, by, note="", supplier_gstin=None, evidence=None):
    """A person approves or rejects an invoice that is waiting for them; logged on the same chain.
    Refuses unknown invoices and invoices that are not waiting for a person. evidence: extra
    fields for the row (for approve-by-voice: transcript, audio hash, cost)."""
    if decision not in ("approve", "reject"):
        raise ValueError("decision must be approve or reject")
    if not by or not by.strip():
        raise ValueError("say who decided")
    states = pending_states(audit_path, invoice_no)
    if supplier_gstin is None:
        pending_state(audit_path, invoice_no)  # raises if the number is ambiguous
        supplier_gstin = next(iter(states), None)
    state = states.get(supplier_gstin)
    if state is None:
        raise ValueError("invoice %s is not in the audit log" % invoice_no)
    if state not in PENDING:
        raise ValueError("invoice %s is not waiting for a person (state: %s)" % (invoice_no, state))
    log = AuditLog(audit_path)
    log.write(dict(evidence or {}, event="human_decision", invoice_no=invoice_no, supplier_gstin=supplier_gstin,
                   decision=decision, from_state=state, by=by.strip(), note=note))
    anchor(audit_path, log.head, "human_decision")
    return log.head


def anchor(audit_path, head, kind, **extra):
    a = dict(extra, kind=kind, head=head, ts=round(time.time(), 3))
    a["sig"] = sign_anchor(audit_key(), a)
    with open(os.path.join(os.path.dirname(audit_path) or ".", "runs.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(a, ensure_ascii=False) + "\n")


SCRIPTS = [("hi-IN", "\u0900", "\u097F"), ("bn-IN", "\u0980", "\u09FF"), ("gu-IN", "\u0A80", "\u0AFF"),
           ("ta-IN", "\u0B80", "\u0BFF"), ("te-IN", "\u0C00", "\u0C7F"), ("kn-IN", "\u0C80", "\u0CFF")]


def language(text):
    """Language of a document from its script (Devanagari read as Hindi)."""
    counts = [(len(re.findall("[%s-%s]" % (a, b), text)), code) for code, a, b in SCRIPTS]
    n, code = max(counts)
    return code if n >= 5 else "en-IN"


def vendor_note(inv, issues):
    head = ("Dear %s, invoice %s against purchase order %s is on hold." % (
        inv.get("supplier_name") or "Supplier", inv.get("invoice_no"), inv.get("po_no") or "(not quoted)"))
    gst_return = [i for i in issues if i.startswith("not in the supplier's GSTR-2B")]
    rest = [i for i in issues if i not in gst_return]
    if rest:
        head += " Please send a corrected invoice or a credit note for: %s." % "; ".join(rest)
    if gst_return:
        head += (" This invoice does not appear in your GST return (GSTR-1) for the period. Please report it, "
                 "so that we can claim the input tax credit and release payment.")
    return head


def decide(inv, conf, issues):
    if any(i.startswith("duplicate") for i in issues):
        return "reject", "duplicate invoice"
    if conf < 0.99:
        return "human_review", "extraction confidence %.0f%%" % (conf * 100)
    if issues:
        return "hold", "exception: vendor query drafted"
    if (inv.get("total") or 0) > AUTO_APPROVE_LIMIT_INR:
        return "needs_approval", "clean, but above auto-approve limit"
    return "auto_approve", "clean three-way match"


SCAN_EXT = (".pdf", ".png", ".jpg", ".jpeg")


class Budget:
    """Rupee ceiling per invoice. A paid step runs only if its expected cost fits."""

    def __init__(self, limit, sarvam):
        self.limit, self.sarvam, self.n0, self.skipped = limit, sarvam, len(sarvam.calls), []

    @property
    def spent(self):
        return sum(c["inr"] for c in self.sarvam.calls[self.n0:])

    def allow(self, step, expected_inr):
        if self.spent + expected_inr <= self.limit + 1e-9:
            return True
        self.skipped.append(step)
        return False


def load_json(path, default=None):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_master(data_dir):
    master = load_json(os.path.join(data_dir, "master.json"))
    master.setdefault("suppliers", [])
    return master


def load_gstr2b(data_dir):
    """GSTR-2B: the invoices suppliers reported against the buyer's GSTIN. None if absent."""
    rows = load_json(os.path.join(data_dir, "gstr2b.json"))
    if rows is None:
        return None
    return {(r["supplier_gstin"], str(r["invoice_no"]).strip().upper()): r for r in rows}


def msme_pay_by(inv, supplier):
    """Last day to pay a micro or small supplier and keep the tax deduction (s.43B(h))."""
    if not supplier.get("msme"):
        return None
    try:
        d = datetime.date.fromisoformat(str(inv.get("invoice_date") or "")[:10])
    except ValueError:
        return None
    return (d + datetime.timedelta(days=MSME_PAY_DAYS)).isoformat()


def run(data_dir, out_dir, sarvam, budget_inr=INVOICE_BUDGET_INR, investigate_exceptions=True,
        progress=None):
    from .agent import Records, investigate
    from .sarvam import PRICES_INR
    os.makedirs(out_dir, exist_ok=True)
    master = load_master(data_dir)
    buyer = master["buyer_gstin"]
    pos = {p["po_no"]: p for p in master["purchase_orders"]}
    grns = {g["po_no"]: g for g in master["goods_receipts"]}
    suppliers = {s["gstin"]: s for s in master["suppliers"]}
    inbox_path = os.path.join(data_dir, "inbox.json")   # scanned file -> sending supplier, as an AP mailbox knows
    inbox = load_json(inbox_path, {})
    gstr2b = load_gstr2b(data_dir)
    records = Records(master, buyer, gstr2b)
    ex = Extractor(sarvam, buyer)
    audit_path = os.path.join(out_dir, "audit.jsonl")
    log = AuditLog(audit_path)
    run_id = time.strftime("%Y%m%dT%H%M%S") + "-" + sarvam.session[:6]
    log.write({"event": "run_start", "run_id": run_id, "mode": sarvam.mode, "data": os.path.basename(
        os.path.abspath(data_dir)), "budget_inr_per_invoice": budget_inr})
    seen, seen_docs, rows, billed = set(), {}, [], {}
    inv_dir = os.path.join(data_dir, "invoices")
    names = sorted(n for n in os.listdir(inv_dir) if n.endswith(".txt") or n.lower().endswith(SCAN_EXT))
    for k, name in enumerate(names):
        if progress:
            progress(k, len(names), name)
        n_calls, t0 = len(sarvam.calls), time.time()
        bud = Budget(budget_inr, sarvam)
        path = os.path.join(inv_dir, name)
        row = {"file": name, "source": "text", "invoice_no": None, "supplier": None, "language": "en-IN",
               "tier": "none", "llm_attempts": 0, "confidence": 0.0, "total": None, "issues": [],
               "action": "human_review", "reason": "", "vendor_note": None, "finding": None,
               "doc_pages": 0, "budget_skipped": []}
        inv, text = {}, ""
        try:
            if name.lower().endswith(SCAN_EXT):
                row["source"] = "scan"
                sender = suppliers.get(inbox.get(name, ""), {})
                lang = sender.get("language", "en-IN")
                row["language"] = lang
                if bud.allow("document_ai", PRICES_INR["doc-parse"]):
                    off = os.path.join(data_dir, "offline-ocr", name + ".txt")
                    text, pages = sarvam.doc_parse(path, lang, offline_text=_read(off)
                                                   if os.path.exists(off) else "")
                    row["doc_pages"] = pages
                    os.makedirs(os.path.join(out_dir, "ocr"), exist_ok=True)
                    with open(os.path.join(out_dir, "ocr", name + ".md"), "w", encoding="utf-8") as f:
                        f.write(text)
            else:
                text = _read(path)
                row["language"] = language(text)
            row["doc_ms"] = int((time.time() - t0) * 1000)
            t1 = time.time()
            if text.strip():
                inv, tier, conf, info = ex.extract(text)
            else:
                inv, tier, conf, info = {}, "none", 0.0, {"llm_attempts": []}
            row["read_ms"] = int((time.time() - t1) * 1000)
            issues, key = all_checks(inv, pos.get(inv.get("po_no")), grns.get(inv.get("po_no")), buyer, seen,
                                     billed, gstr2b)
            doc_hash = hashlib.sha256(_read(path, binary=True)).hexdigest()
            if doc_hash in seen_docs and not any(i.startswith("duplicate") for i in issues):
                # the very same file again, whatever happened to the first copy (it may still be
                # waiting for a person): never let it through on its own
                issues.insert(0, "duplicate: same document as %s, received earlier" % seen_docs[doc_hash])
            seen_docs.setdefault(doc_hash, name)
            if not text.strip():
                issues = ["document could not be read"]
            action, why = decide(inv, conf, issues)
            sup = suppliers.get(inv.get("supplier_gstin") or "", {})
            lang = sup.get("language") or row["language"]
            row["fields"] = key_fields(inv)
            row.update({"invoice_no": inv.get("invoice_no"), "supplier": inv.get("supplier_name"),
                        "language": lang, "tier": tier, "llm_attempts": len(info["llm_attempts"]),
                        "escalated": len(info["llm_attempts"]) > 1, "confidence": round(conf, 2),
                        "total": inv.get("total"), "issues": issues, "action": action, "reason": why,
                        "supplier_gstin": inv.get("supplier_gstin"), "msme_pay_by": msme_pay_by(inv, sup)})
            t2 = time.time()
            if investigate_exceptions and action in ("hold", "human_review") and text.strip():
                if bud.allow("investigator", 0.15):
                    row["finding"] = investigate(sarvam, records, inv, issues, audit=log, source=text,
                                                 read={"confidence": round(conf, 2), "tier": tier,
                                                       "retried": len(info["llm_attempts"]) > 1},
                                                 msme_pay_by=row["msme_pay_by"])
                    f = row["finding"]
                    if f.get("corrected_ok") and action == "hold":
                        # our own misread, not the supplier's mistake: no supplier query; a person
                        # confirms the corrected reading
                        action, why = "human_review", "our read disagreed with the document; re-read: %s" % (
                            f.get("corrected_recheck") or "see findings")
                        row.update({"action": action, "reason": why})
            row["agent_ms"] = int((time.time() - t2) * 1000)
            if action in ("auto_approve", "needs_approval"):
                seen.add(key)  # held invoices may come back corrected under the same number
                add_billed(billed, inv)  # and count against the PO, so re-billing is caught
            t3 = time.time()
            if action == "hold":
                note = vendor_note(inv, issues)
                if lang != "en-IN":
                    masked_len = len(note)
                    if bud.allow("translate", masked_len / 1000.0 * PRICES_INR["translate"]):
                        note = sarvam.translate(note, target=lang,
                                                keep=(inv.get("supplier_name") or "", inv.get("invoice_no") or ""))
                row["vendor_note"] = note
            row["translate_ms"] = int((time.time() - t3) * 1000)
        except Exception as e:  # one bad invoice or model reply must never stop the batch
            row.update({"action": "human_review", "reason": "processing error: %s" % type(e).__name__,
                        "issues": row["issues"] + ["processing error: %s: %s" % (type(e).__name__, str(e)[:160])]})
        calls = sarvam.calls[n_calls:]
        row.update({"ai_inr": round(sum(c["inr"] for c in calls), 5), "ai_calls": len(calls),
                    "ai_by_api": _by_api(calls), "estimated": any(c.get("estimated") for c in calls),
                    "budget_skipped": bud.skipped, "ms": int((time.time() - t0) * 1000)})
        rows.append(row)
        records.processed.append((inv.get("supplier_gstin"), inv.get("invoice_no"), inv.get("total"), row["action"],
                                  inv.get("po_no")))
        log.write({"event": "invoice_decided", "run_id": run_id,
                   "doc_sha256": hashlib.sha256(_read(path, binary=True)).hexdigest(),
                   "extracted": inv, **row})
    log.write({"event": "run_end", "run_id": run_id, "invoices": len(rows),
               "ai_inr": round(sum(r["ai_inr"] for r in rows), 5)})
    anchor(audit_path, log.head, "run", run_id=run_id, invoices=len(rows))
    return rows, log.head


def _read(path, binary=False):
    with open(path, "rb" if binary else "r", **({} if binary else {"encoding": "utf-8"})) as f:
        return f.read()


def _by_api(calls):
    out = {}
    for c in calls:
        k = c["api"] if c["api"] != "chat" else c.get("purpose", "chat")
        out[k] = round(out.get(k, 0.0) + c["inr"], 5)
    return out


FIELD_KEYS = ("supplier_gstin", "invoice_no", "po_no", "taxable_value", "tax", "total", "n_items")


def key_fields(inv):
    tax = sum((inv.get(k) or 0.0) for k in ("cgst", "sgst", "igst"))
    return {"supplier_gstin": inv.get("supplier_gstin"), "invoice_no": inv.get("invoice_no"),
            "po_no": inv.get("po_no"), "taxable_value": inv.get("taxable_value"), "tax": round(tax, 2),
            "total": inv.get("total"), "n_items": len(inv.get("items") or [])}


def _same(a, b):
    if isinstance(b, (int, float)) and not isinstance(b, bool):
        return isinstance(a, (int, float)) and abs(a - b) < 0.01
    return (a or None) == (b or None)


def accuracy(rows, expected, fields_truth=None):
    """Decisions vs ground truth; with fields_truth also field-level extraction accuracy."""
    hit = sum(expected.get(r["file"], [None])[0] == r["action"] for r in rows)
    out = {"decisions_correct": hit, "decisions_total": len(rows),
           "error_rate": round(1 - hit / float(len(rows)), 3),
           "wrong": [{"file": r["file"], "got": r["action"], "want": expected.get(r["file"], [None])[0]}
                     for r in rows if expected.get(r["file"], [None])[0] != r["action"]]}
    by_action = {}
    for r in rows:
        want = expected.get(r["file"], [None])[0]
        b = by_action.setdefault(want, [0, 0])
        b[0] += want == r["action"]
        b[1] += 1
    out["by_expected_action"] = {k: {"correct": v[0], "total": v[1]} for k, v in by_action.items()}
    if fields_truth:
        tot = ok = 0
        per_src = {}
        for r in rows:
            t = fields_truth.get(r["file"])
            if not t:
                continue
            got = r.get("fields") or {}
            for k in FIELD_KEYS:
                good = _same(got.get(k), t.get(k))
                tot += 1
                ok += good
                ps = per_src.setdefault(r["source"], [0, 0])
                ps[0] += good
                ps[1] += 1
        out["fields_correct"], out["fields_total"] = ok, tot
        out["fields_by_source"] = {k: {"correct": v[0], "total": v[1]} for k, v in per_src.items()}
    return out


def latency_by_tier(rows):
    """Read latency per extraction tier (Document AI, investigation and translation are
    reported separately, not counted in the read)."""
    out = {}
    for r in rows:
        out.setdefault(r["tier"], []).append(r.get("read_ms", 0))
    res = {k: {"n": len(v), "avg_ms": int(sum(v) / len(v)), "p95_ms": _p95(v), "max_ms": max(v)}
           for k, v in out.items()}
    for step in ("doc_ms", "agent_ms", "translate_ms"):
        v = [r[step] for r in rows if r.get(step) and (step != "doc_ms" or r.get("source") == "scan")]
        if v:
            res["step:" + step[:-3]] = {"n": len(v), "avg_ms": int(sum(v) / len(v)), "p95_ms": _p95(v),
                                        "max_ms": max(v)}
    return res


def _p95(v):
    v = sorted(v)
    return v[min(len(v) - 1, int(round(0.95 * (len(v) - 1))))]


def learning_curve(rows, bucket=50):
    """Per block of invoices in arrival order: share read by the LLM, and AI rupees per
    invoice for reading. Shows templates taking over as suppliers are learned."""
    out = []
    for i in range(0, len(rows), bucket):
        b = rows[i:i + bucket]
        read = sum((r.get("ai_by_api") or {}).get(k, 0.0) for r in b for k in ("extract", "extract-retry", "doc-parse"))
        out.append({"from": i + 1, "to": i + len(b),
                    "llm_share": round(sum(r["tier"] == "sarvam-105b" for r in b) / float(len(b)), 3),
                    "read_inr_per_invoice": round(read / len(b), 5),
                    "all_ai_inr_per_invoice": round(sum(r["ai_inr"] for r in b) / len(b), 5)})
    return out


def cost_by_step(rows):
    out = {}
    for r in rows:
        for k, v in (r.get("ai_by_api") or {}).items():
            out[k] = round(out.get(k, 0.0) + v, 5)
    return out


def roi(rows, params=None):
    p = dict(DEFAULT_ROI, **(params or {}))
    n = len(rows)
    rate = p["clerk_cost_inr_per_month"] / p["clerk_hours_per_month"] / 60.0  # INR per minute
    manual = p["manual_minutes_per_invoice"] * rate
    held = sum(r["action"] in ("hold", "human_review", "reject") for r in rows) / float(n)
    approve = sum(r["action"] == "needs_approval" for r in rows) / float(n)
    def spend(r, *keys):
        return sum((r.get("ai_by_api") or {}).get(k, 0.0) for k in keys)
    llm_rows = [r for r in rows if r["tier"] == "sarvam-105b"]
    llm_per_call = (sum(spend(r, "extract", "extract-retry") for r in llm_rows) / len(llm_rows)) if llm_rows else 0.0
    inv_rows = [r for r in rows if r.get("finding")]
    investigate_per = (sum(spend(r, "investigate") for r in inv_rows) / len(inv_rows)) if inv_rows else 0.0
    notes = [r for r in rows if r.get("vendor_note") and r["language"] != "en-IN"]
    translate_per_note = (sum(spend(r, "translate") for r in notes) / len(notes)) if notes else 0.0
    llm_share = len(llm_rows) / float(n)
    doc_ai = p["scanned_share"] * p["pages_per_scanned_invoice"] * DOC_AI_INR_PER_PAGE
    # Projected AI cost per invoice at production mix: LLM reads (run share, falls as layouts
    # are learned) + Document AI for scans + investigator on exceptions + translated notes
    # on non-English exceptions (translation cache hits included, as measured).
    exc = p["exception_rate"] * investigate_per + \
        p["exception_rate"] * p["non_english_exception_share"] * translate_per_note
    ai = llm_share * llm_per_call + doc_ai + exc
    ai_all_llm = llm_per_call + doc_ai + exc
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
        "measured_investigator_inr_per_exception": round(investigate_per, 4),
        "run_llm_read_share": round(llm_share, 3),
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
