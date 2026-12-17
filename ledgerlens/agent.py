"""Exception investigator: Sarvam 105B with tool calls.

When an invoice is held or sent to review, the deterministic checks say *what*
failed. The investigator works out *why* and what the approver should do next.
It calls read-only tools over the company's own records (POs, goods receipts,
GSTIN rules, earlier invoices), then writes a short grounded explanation.

It can recommend; it can never approve, pay or change a decision. Every tool
call goes on the audit chain with its cost.

Before it blames a supplier it must rule out its own misreading: reread_source
shows the original document lines for the disputed item and reads them again with
reasoning on. If the re-read disagrees with what we extracted, the corrected
invoice is re-checked by the rules and the cause is recorded as our extraction
error, so no supplier gets asked to fix a mistake that was ours.
"""
import json
import re

from . import gst
from .checks import gstr2b_check, three_way
from .extract import to_num
from .sarvam import parse_json_object

MAX_TURNS = 5

TOOLS = [
    {"type": "function", "function": {
        "name": "lookup_po", "description": "Get a purchase order by number: supplier GSTIN, GST rate, lines with SKU, qty and agreed rate.",
        "parameters": {"type": "object", "properties": {"po_no": {"type": "string"}}, "required": ["po_no"]}}},
    {"type": "function", "function": {
        "name": "lookup_goods_receipt", "description": "Get what the warehouse actually received against a PO (SKU and qty).",
        "parameters": {"type": "object", "properties": {"po_no": {"type": "string"}}, "required": ["po_no"]}}},
    {"type": "function", "function": {
        "name": "open_pos_for_supplier", "description": "List purchase orders raised to this supplier GSTIN. Use it when the PO number is missing or wrong.",
        "parameters": {"type": "object", "properties": {"supplier_gstin": {"type": "string"}}, "required": ["supplier_gstin"]}}},
    {"type": "function", "function": {
        "name": "validate_gstin", "description": "Check a GSTIN's format, state code and check digit.",
        "parameters": {"type": "object", "properties": {"gstin": {"type": "string"}}, "required": ["gstin"]}}},
    {"type": "function", "function": {
        "name": "expected_tax", "description": "The correct tax type (CGST+SGST or IGST), GST rate, tax amount and total for a taxable value billed against a PO. Rate and supplier come from the PO.",
        "parameters": {"type": "object", "properties": {"po_no": {"type": "string"},
                                                         "taxable_value": {"type": "number"}},
                       "required": ["po_no", "taxable_value"]}}},
    {"type": "function", "function": {
        "name": "prior_invoices", "description": "Invoices from this supplier already processed in this run, with their PO and decisions.",
        "parameters": {"type": "object", "properties": {"supplier_gstin": {"type": "string"}}, "required": ["supplier_gstin"]}}},
    {"type": "function", "function": {
        "name": "reread_source", "description": "Show the original document lines for one item (by SKU) or one field (taxable_value, cgst, sgst, igst, total), and read them again carefully. Use it before blaming the supplier for a wrong rate, quantity, tax or total: the mistake may be in our reading.",
        "parameters": {"type": "object", "properties": {"sku_or_field": {"type": "string"}}, "required": ["sku_or_field"]}}},
    {"type": "function", "function": {
        "name": "gstr2b_lookup", "description": "What the supplier reported for this invoice in their GST filing (the buyer's GSTR-2B): taxable value and tax, or not filed.",
        "parameters": {"type": "object", "properties": {"supplier_gstin": {"type": "string"}, "invoice_no": {"type": "string"}},
                       "required": ["supplier_gstin", "invoice_no"]}}},
]

FIELD_LABELS = {"taxable_value": ("taxable", "sub total", "assessable", "कर योग्य", "करपात्र"),
                "cgst": ("cgst", "central"), "sgst": ("sgst", "state tax", "state gst"),
                "igst": ("igst", "integrated"), "total": ("total", "payable", "invoice value", "कुल", "एकूण")}

SYSTEM = (
    "You are the exception investigator in an accounts-payable team in India. An invoice failed "
    "automatic checks (failed_checks). Use the tools to confirm each failed check against the "
    "company's own records and find its cause. Rules: talk only about the failed checks; do not "
    "raise new problems. Only state figures that are in the invoice, the failed checks or a tool "
    "result, and keep quantity and rate apart. Never work out tax type or tax amounts yourself; "
    "call expected_tax. If the PO number is missing, call open_pos_for_supplier and, if exactly one "
    "PO has the same SKUs, quantities and rates, put it in suggested_po. Our reading of the document "
    "can be wrong: if read.confidence is below 1, or read.retried is true, or a failed check is about "
    "a rate, quantity, tax or total, call reread_source for every SKU or field listed in reread_first "
    "before you blame the supplier. If the re-read differs from the extracted invoice, the cause is our "
    "extraction error: say so, use suggested_action fix_extraction_and_recheck, and do not ask the "
    "supplier for anything. If an invoice is not in GSTR-2B, the supplier must report it in their "
    "GST return before the buyer can claim the tax. You cannot approve or pay anything. When done, "
    "reply with JSON only: {\"summary\": one or two plain sentences for the "
    "finance approver, \"cause\": short phrase, \"suggested_action\": one of "
    "\"ask_supplier_for_credit_note\", \"ask_supplier_for_corrected_invoice\", \"link_to_po\", "
    "\"fix_extraction_and_recheck\", \"ask_supplier_to_file_gstr1\", "
    "\"reject\", \"approve_after_review\", \"suggested_po\": PO number or null}.")

ACTIONS = {"ask_supplier_for_credit_note", "ask_supplier_for_corrected_invoice", "link_to_po",
           "fix_extraction_and_recheck", "ask_supplier_to_file_gstr1", "reject", "approve_after_review"}

REREAD_SYSTEM = (
    "You check one reading of an Indian invoice. You get the original document lines for one item or "
    "field. Digits may be in an Indian script and use Indian grouping (1,00,000.50). Read the numbers "
    "exactly as printed, digit by digit. Reply with JSON only: {\"qty\": number or null, \"rate\": "
    "number or null, \"amount\": number or null, \"quote\": the line as printed}.")
REREAD_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["qty", "rate", "amount", "quote"],
                 "properties": {"qty": {"type": ["number", "null"]}, "rate": {"type": ["number", "null"]},
                                "amount": {"type": ["number", "null"]}, "quote": {"type": "string"}}}


class Records:
    """Read-only view of the buyer's records that the tools can see."""

    def __init__(self, master, buyer_gstin, gstr2b=None):
        self.buyer = buyer_gstin
        self.pos = {p["po_no"]: p for p in master["purchase_orders"]}
        self.grns = {g["po_no"]: g for g in master["goods_receipts"]}
        self.gstr2b = gstr2b
        self.processed = []  # (supplier_gstin, invoice_no, total, action, po_no)
        self.reread = None   # set per invoice by investigate(): fn(sku_or_field) -> dict

    def call(self, name, args):
        args = args if isinstance(args, dict) else {}
        if name == "reread_source":
            if self.reread is None:
                return {"error": "no source document"}
            return self.reread(str(args.get("sku_or_field", "")).strip())
        if name == "gstr2b_lookup":
            if self.gstr2b is None:
                return {"error": "no GSTR-2B data loaded"}
            rec = self.gstr2b.get((str(args.get("supplier_gstin", "")).strip().upper(),
                                   str(args.get("invoice_no", "")).strip().upper()))
            return dict(rec, filed=True) if rec else {"filed": False}
        if name == "lookup_po":
            return self.pos.get(str(args.get("po_no", "")).strip()) or {"error": "PO not found"}
        if name == "lookup_goods_receipt":
            return self.grns.get(str(args.get("po_no", "")).strip()) or {"error": "no goods receipt"}
        if name == "open_pos_for_supplier":
            g = str(args.get("supplier_gstin", "")).strip().upper()
            return [{"po_no": p["po_no"], "lines": p["lines"]} for p in self.pos.values()
                    if p["supplier_gstin"] == g] or {"error": "no POs for this supplier"}
        if name == "validate_gstin":
            g = str(args.get("gstin", "")).strip().upper()
            ok, why = gst.validate_gstin(g)
            return {"ok": ok, "reason": why, "state": gst.STATES.get(g[:2], "unknown")}
        if name == "expected_tax":
            po = self.pos.get(str(args.get("po_no", "")).strip())
            if po is None:
                return {"error": "PO not found"}
            try:
                tv = float(args["taxable_value"])
            except (KeyError, TypeError, ValueError):
                return {"error": "need po_no and taxable_value"}
            rate = po["gst_rate_pct"]
            kind = gst.expected_tax_type(po["supplier_gstin"], self.buyer)
            tax = round(tv * rate / 100.0, 2)
            return {"tax_type": kind, "gst_rate_pct": rate, "tax": tax, "total": round(tv + tax, 2)}
        if name == "prior_invoices":
            g = str(args.get("supplier_gstin", "")).strip().upper()
            return [{"invoice_no": n, "total": t, "action": a, "po_no": p} for s, n, t, a, p in self.processed if s == g]
        return {"error": "unknown tool"}


def _brief(inv, issues, buyer=None, read=None, msme_pay_by=None):
    b = {"buyer_gstin": buyer, "buyer_state": gst.STATES.get((buyer or "")[:2]),
         "invoice": {k: inv.get(k) for k in (
             "supplier_name", "supplier_gstin", "invoice_no", "invoice_date", "po_no", "taxable_value",
             "cgst", "sgst", "igst", "total", "items")}, "failed_checks": issues}
    if read:
        b["read"] = read
    if msme_pay_by:
        b["msme_supplier_pay_by"] = msme_pay_by
    return json.dumps(b, ensure_ascii=False)


def _is_item(key, inv=None):
    k = key.strip().upper()
    return k.startswith("SKU-") or any(str(i.get("sku", "")).upper() == k for i in (inv or {}).get("items") or [])


def source_lines(source, key, inv=None):
    """Lines of the original document that hold one item (by code) or one total/tax field.
    An item printed over two lines (code on one, numbers on the next) gets both."""
    lines = [l.strip() for l in (source or "").splitlines() if l.strip()]
    k = key.strip()
    if _is_item(k, inv):
        out = []
        for n, l in enumerate(lines):
            if re.search(r"(?<![A-Z0-9-])%s(?![0-9])" % re.escape(k.upper()), l.upper()):
                out.append(l)
                if n + 1 < len(lines) and len(re.findall(r"\d", lines[n + 1].translate(_DIG))) >= 3 and \
                        not any(str(i.get("sku", "")).upper() in lines[n + 1].upper() for i in (inv or {}).get("items") or []):
                    out.append(lines[n + 1])
        return out
    labels = FIELD_LABELS.get(k.lower(), (k.lower(),))
    hits = [l for l in lines if any(x in l.lower() for x in labels) and re.search(r"\d", l.translate(_DIG))]
    if k.lower() == "total":
        # the amount payable is the last total line; never a sub total
        hits = [l for l in hits if "sub" not in l.lower()][-1:] or hits[-1:]
    return hits


_DIG = {z + d: ord("0") + d for z in (0x0966, 0x09E6, 0x0AE6, 0x0BE6, 0x0C66, 0x0CE6) for d in range(10)}


def _offline_reread(lines):
    """Deterministic stand-in: 'SKU | desc | qty | rate' or 'label: amount'."""
    if not lines:
        return {"qty": None, "rate": None, "amount": None, "quote": ""}
    parts = [p.strip() for p in lines[0].split("|")]
    if len(parts) >= 4:
        return {"qty": to_num(parts[2]), "rate": to_num(parts[3]), "amount": None, "quote": lines[0]}
    tail = lines[0].split(":")[-1]
    return {"qty": None, "rate": None, "amount": to_num(tail), "quote": lines[0]}


def make_reread(sarvam, inv, source):
    """Returns (reread function for the tool, list of disagreements it found)."""
    disagreements = []
    done = set()

    def reread(key):
        done.add(key.upper())
        lines = source_lines(source, key, inv)
        if not lines:
            return {"error": "%s not found in the document" % key}
        if sarvam.offline:
            got = _offline_reread(lines)
            sarvam.meter_offline_chat(REREAD_SYSTEM + "\n".join(lines), json.dumps(got), "reread")
        else:
            got = sarvam.chat_json(REREAD_SYSTEM, "\n".join(lines[:4]), lambda u: {}, schema=REREAD_SCHEMA,
                                   effort="medium", max_tokens=1500, purpose="reread") or {}
            got = {k: (to_num(got.get(k)) if k != "quote" else str(got.get(k) or "")) for k in
                   ("qty", "rate", "amount", "quote")}
        out = {"document_lines": lines[:4], "reread": got}
        diff = None
        if _is_item(key, inv):
            item = next((i for i in inv.get("items") or [] if i.get("sku", "").upper() == key.upper()), None)
            if item:
                diff = {f: {"extracted": item.get(f), "reread": got.get(f)} for f in ("qty", "rate")
                        if got.get(f) is not None and item.get(f) is not None and abs(got[f] - item[f]) > 0.005}
        elif key.lower() in FIELD_LABELS and got.get("amount") is not None and inv.get(key.lower()) is not None:
            if abs(got["amount"] - inv[key.lower()]) > 0.005:
                diff = {"amount": {"extracted": inv[key.lower()], "reread": got["amount"]}}
        out["matches_extracted"] = not diff
        if diff:
            out["differences"] = diff
            # A re-read can misread too. It overrides our extraction only when the arithmetic
            # backs it and does not back what we extracted.
            why = _arith_backs(inv, key, diff, lines)
            if why:
                out["verified_by"] = why
                disagreements.append((key if _is_item(key, inv) else key.lower(), diff))
            else:
                out["verified_by"] = None
                out["note"] = "re-read not backed by the arithmetic; extracted values kept"
        return out
    reread.done = done
    return reread, disagreements


def _close(a, b, tol=1.0):
    return a is not None and b is not None and abs(a - b) <= tol


def _arith_backs(inv, key, diff, lines):
    """Why the re-read values are right and the extracted ones are not, or None."""
    trial = corrected(inv, [(key if _is_item(key, inv) else key.lower(), diff)])
    if _is_item(key, inv):
        nums = {round(float(m.replace(",", "")), 2) for m in re.findall(r"\d[\d,]*(?:\.\d+)?", " ".join(lines).translate(_DIG))}
        old = next(i for i in inv["items"] if i.get("sku", "").upper() == key.upper())
        new = next(i for i in trial["items"] if i.get("sku", "").upper() == key.upper())
        amt = lambda it: round((it.get("qty") or 0) * (it.get("rate") or 0), 2)  # noqa: E731
        # the product must equal a printed amount that is not just the qty or rate itself
        amounts = {n for n in nums if not any(_close(n, v, 0.005) for v in (new.get("qty"), new.get("rate"),
                                                                         old.get("qty"), old.get("rate")))}
        if any(_close(amt(new), n, 0.05) for n in amounts) and not any(_close(amt(old), n, 0.05) for n in amounts):
            return "qty x rate matches the printed line amount"
        lines_sum = lambda v: sum((i.get("qty") or 0) * (i.get("rate") or 0) for i in v.get("items") or [])  # noqa: E731
        if _close(lines_sum(trial), inv.get("taxable_value")) and not _close(lines_sum(inv), inv.get("taxable_value")):
            return "corrected lines add up to the taxable value"
        return None
    tax = lambda v: sum((v.get(k) or 0.0) for k in ("cgst", "sgst", "igst"))  # noqa: E731
    ok = lambda v: _close((v.get("taxable_value") or 0) + tax(v), v.get("total"))  # noqa: E731
    if ok(trial) and not ok(inv):
        return "taxable value plus tax now equals the total"
    lines_sum = sum((i.get("qty") or 0) * (i.get("rate") or 0) for i in inv.get("items") or [])
    if key.lower() == "taxable_value" and _close(trial.get("taxable_value"), lines_sum) and \
            not _close(inv.get("taxable_value"), lines_sum):
        return "taxable value now equals the sum of the lines"
    return None


def corrected(inv, disagreements):
    """The invoice with re-read values put in place of the extracted ones."""
    fixed = json.loads(json.dumps(inv))
    for key, diff in disagreements:
        if _is_item(key, inv):
            for it in fixed.get("items") or []:
                if it.get("sku", "").upper() == key.upper():
                    for f, v in diff.items():
                        it[f] = v["reread"]
        else:
            fixed[key] = diff["amount"]["reread"]
    return fixed


def _needs_reread(issues, read):
    risky = any(w in i for i in issues for w in ("billed at", "billed quantity", "differs", "does not add up",
                                                 "GSTR-2B shows"))
    return bool(read) and (read.get("confidence", 1) < 0.99 or read.get("retried")) or risky


def investigate(sarvam, records, inv, issues, audit=None, source=None, read=None, msme_pay_by=None):
    """Return a finding dict: summary, cause, suggested_action, suggested_po, tools_used, inr,
    verified (when a suggested PO was re-checked by the deterministic rules), and
    extraction_error / corrected_recheck when a re-read shows the mistake was ours."""
    n0 = len(sarvam.calls)
    used = []
    reread, disagreements = make_reread(sarvam, inv, source) if source else (None, [])
    records.reread = reread
    try:
        if sarvam.offline:
            finding = _offline(sarvam, records, inv, issues, used, audit, read)
        else:
            finding = _live(sarvam, records, inv, issues, used, audit, read, msme_pay_by)
        if reread and _needs_reread(issues, read):
            # guard: whatever the model chose to re-read, every disputed item gets re-read
            for key in [k for k in _disputed(inv, issues, read) if k.upper() not in reread.done]:
                r = records.call("reread_source", {"sku_or_field": key})
                used.append("reread_source")
                _log(audit, inv, "reread_source", {"sku_or_field": key, "by": "guard"}, r, 0.0)
    finally:
        records.reread = None
    if disagreements:
        fixed = corrected(inv, disagreements)
        po = records.pos.get(fixed.get("po_no"))
        left = three_way(fixed, po, records.grns.get(fixed.get("po_no"))) if po else ["PO not found"]
        if po and fixed.get("taxable_value") is not None and fixed.get("total") is not None:
            left += gst.check_tax(fixed, records.buyer, po["gst_rate_pct"]) + gstr2b_check(fixed, records.gstr2b)
        what = "; ".join("%s %s" % (k, ", ".join("%s %g -> %g" % (f, v["extracted"], v["reread"])
                                                  for f, v in d.items())) for k, d in disagreements)
        finding["extraction_error"] = what
        finding["corrected_recheck"] = ("with the re-read values (%s) the invoice passes every check" % what) \
            if not left else ("re-read (%s), still fails: %s" % (what, "; ".join(left)))
        finding["corrected_ok"] = not left
        if not left:
            finding["cause"] = "our extraction error (%s); the invoice itself is correct" % what
            finding["suggested_action"] = "fix_extraction_and_recheck"
    finding["tools_used"] = used
    finding["inr"] = round(sum(c["inr"] for c in sarvam.calls[n0:]), 5)
    finding["estimated"] = sarvam.offline
    # Never trust a suggested PO: re-run the deterministic match against it.
    po_no = finding.get("suggested_po")
    if po_no and po_no in records.pos and po_no != inv.get("po_no"):
        trial = dict(inv, po_no=po_no)
        left = three_way(trial, records.pos[po_no], records.grns.get(po_no))
        if trial.get("supplier_gstin") and trial.get("taxable_value") is not None and trial.get("total") is not None:
            left += gst.check_tax(trial, records.buyer, records.pos[po_no]["gst_rate_pct"])
        finding["verified"] = ("matches %s cleanly" % po_no) if not left else \
            ("still fails against %s: %s" % (po_no, "; ".join(left)))
    return finding


_NUM_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _numbers(text):
    out = set()
    for m in _NUM_RE.findall(text):
        try:
            out.add(round(float(m.replace(",", "")), 2))
        except ValueError:
            pass
    return out


def grounded(summary, evidence_text):
    """Figures in the summary must come from the records (or be a difference of two of them,
    such as an overcharge). Returns the figures that do not."""
    known = _numbers(evidence_text)
    diffs = {round(abs(a - b), 2) for a in known for b in known} if len(known) < 400 else set()
    return sorted(n for n in _numbers(summary) if n not in known and n not in diffs and n >= 10)


def _log(audit, inv, name, args, result, inr):
    if audit is not None:
        audit.write({"event": "agent_tool_call", "invoice_no": inv.get("invoice_no"), "tool": name,
                     "args": args, "result": result, "inr": round(inr, 6)})


def _disputed(inv, issues, read=None):
    """What to re-read: the SKUs and fields named in the failed checks. A low-confidence
    read with no specific failure gets every line and the total re-read."""
    keys = []
    skus = [str(it.get("sku")) for it in inv.get("items") or [] if it.get("sku")]
    for i in issues:
        m = next((s for s in skus if i.startswith(s + " ")), None)
        if m and m not in keys:
            keys.append(m)
        elif "does not add up" in i:
            keys += [k for k in ("taxable_value", "total") if k not in keys]
        elif ("differs" in i and "GST" in i) or "GSTR-2B shows" in i:
            for k in ("taxable_value", "cgst", "sgst", "igst"):
                if inv.get(k) and k not in keys:
                    keys.append(k)
    if not keys and read and (read.get("confidence", 1) < 0.99 or read.get("retried")):
        keys = [i["sku"] for i in inv.get("items") or [] if i.get("sku")] + ["total"]
    return keys


def _live(sarvam, records, inv, issues, used, audit, read=None, msme_pay_by=None):
    brief = json.loads(_brief(inv, issues, records.buyer, read, msme_pay_by))
    if records.reread and _needs_reread(issues, read):
        brief["reread_first"] = _disputed(inv, issues, read)
    evidence = [json.dumps(brief, ensure_ascii=False)]
    finding = _live_loop(sarvam, records, inv, issues, used, audit, evidence)
    bad = grounded(finding.get("summary") or "", " ".join(evidence))
    finding["ungrounded_figures"] = bad
    if bad:
        finding["summary"] += " [check: figures %s are not in the records]" % ", ".join("%g" % b for b in bad)
    return finding


def _live_loop(sarvam, records, inv, issues, used, audit, evidence):
    msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": evidence[0]}]
    for _ in range(MAX_TURNS):
        msg = sarvam.chat_tools(msgs, TOOLS)
        if not msg:
            return {"summary": "Investigator unavailable; findings above are from the rule checks.",
                    "cause": None, "suggested_action": None, "suggested_po": None}
        inr = msg.pop("_inr", 0.0)
        calls = msg.get("tool_calls") or []
        if not calls:
            if (msg.get("content") or "").strip():
                return _final(msg["content"])
            break  # reasoning used the whole token budget: ask once more, reasoning off
        msgs.append({"role": "assistant", "content": msg.get("content"), "tool_calls": calls})
        for i, tc in enumerate(calls):
            fn = tc.get("function") or {}
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except ValueError:
                args = {}
            result = records.call(fn.get("name"), args)
            evidence.append(json.dumps(result, ensure_ascii=False))
            used.append(fn.get("name"))
            _log(audit, inv, fn.get("name"), args, result, inr if i == 0 else 0.0)
            msgs.append({"role": "tool", "tool_call_id": tc.get("id"),
                         "content": json.dumps(result, ensure_ascii=False)})
    msgs.append({"role": "user", "content": "Stop calling tools. Reply with the JSON now."})
    msg = sarvam.chat_tools(msgs, TOOLS, effort="none")
    msg.pop("_inr", None)
    return _final((msg or {}).get("content") or "")


def _final(text):
    v = parse_json_object(text)
    if not v and '"summary"' in text:
        # a reply cut off mid-JSON: keep the fields that did arrive
        for k in ("summary", "cause", "suggested_action", "suggested_po"):
            m = re.search(r'"%s"\s*:\s*"((?:[^"\\]|\\.)*)"' % k, text)
            if m:
                v[k] = m.group(1).replace('\\"', '"')
    act = v.get("suggested_action")
    po = v.get("suggested_po")
    return {"summary": str(v.get("summary") or text.strip()[:400] or "No explanation returned."),
            "cause": v.get("cause"),
            "suggested_action": act if act in ACTIONS else None,
            "suggested_po": po.strip() if isinstance(po, str) and po.strip() else None}


def _offline(sarvam, records, inv, issues, used, audit, read=None):
    """Deterministic stand-in so the demo runs without a key: calls the same tools in a
    fixed order and writes the summary from the rule findings. Cost is estimated."""
    g = inv.get("supplier_gstin") or ""
    plan = [("validate_gstin", {"gstin": g})]
    if inv.get("po_no"):
        plan += [("lookup_po", {"po_no": inv["po_no"]}), ("lookup_goods_receipt", {"po_no": inv["po_no"]})]
    else:
        plan += [("open_pos_for_supplier", {"supplier_gstin": g})]
    if records.reread and _needs_reread(issues, read):
        plan = [("reread_source", {"sku_or_field": k}) for k in _disputed(inv, issues, read)] + plan
    results = []
    for name, args in plan:
        r = records.call(name, args)
        used.append(name)
        results.append(r)
        _log(audit, inv, name, args, r, 0.0)
    sarvam.meter_offline_chat(SYSTEM + _brief(inv, issues) + json.dumps(results, ensure_ascii=False),
                              "x" * 240, "investigate")
    suggested_po, action = None, "ask_supplier_for_corrected_invoice"
    if any(i.startswith("not in the supplier's GSTR-2B") for i in issues):
        action = "ask_supplier_to_file_gstr1"
    if not inv.get("po_no"):
        skus = {i["sku"] for i in inv.get("items") or []}
        cands = [p for p in (results[-1] if isinstance(results[-1], list) else [])
                 if skus and skus <= {l["sku"] for l in p["lines"]}]
        if len(cands) == 1:
            suggested_po, action = cands[0]["po_no"], "link_to_po"
    elif any("billed at" in i or "received" in i for i in issues):
        action = "ask_supplier_for_credit_note"
    summary = "Rule checks found: %s." % "; ".join(issues) if issues else "Low-confidence read."
    if suggested_po:
        summary += " The SKUs match open %s for this supplier." % suggested_po
    return {"summary": summary + " (offline stand-in for the Sarvam 105B investigator)",
            "cause": issues[0] if issues else None, "suggested_action": action, "suggested_po": suggested_po}
