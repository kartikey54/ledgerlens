"""Exception investigator: Sarvam 105B with tool calls.

When an invoice is held or sent to review, the deterministic checks say *what*
failed. The investigator works out *why* and what the approver should do next.
It calls read-only tools over the company's own records (POs, goods receipts,
GSTIN rules, earlier invoices), then writes a short grounded explanation.

It can recommend; it can never approve, pay or change a decision. Every tool
call goes on the audit chain with its cost.
"""
import json
import re

from . import gst
from .checks import three_way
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
        "name": "prior_invoices", "description": "Invoices from this supplier already processed in this run, with their decisions.",
        "parameters": {"type": "object", "properties": {"supplier_gstin": {"type": "string"}}, "required": ["supplier_gstin"]}}},
]

SYSTEM = (
    "You are the exception investigator in an accounts-payable team in India. An invoice failed "
    "automatic checks (failed_checks). Use the tools to confirm each failed check against the "
    "company's own records and find its cause. Rules: talk only about the failed checks; do not "
    "raise new problems. Only state figures that are in the invoice, the failed checks or a tool "
    "result, and keep quantity and rate apart. Never work out tax type or tax amounts yourself; "
    "call expected_tax. If the PO number is missing, call open_pos_for_supplier and, if exactly one "
    "PO has the same SKUs, quantities and rates, put it in suggested_po. You cannot approve or pay "
    "anything. When done, reply with JSON only: {\"summary\": one or two plain sentences for the "
    "finance approver, \"cause\": short phrase, \"suggested_action\": one of "
    "\"ask_supplier_for_credit_note\", \"ask_supplier_for_corrected_invoice\", \"link_to_po\", "
    "\"reject\", \"approve_after_review\", \"suggested_po\": PO number or null}.")

ACTIONS = {"ask_supplier_for_credit_note", "ask_supplier_for_corrected_invoice", "link_to_po",
           "reject", "approve_after_review"}


class Records:
    """Read-only view of the buyer's records that the tools can see."""

    def __init__(self, master, buyer_gstin):
        self.buyer = buyer_gstin
        self.pos = {p["po_no"]: p for p in master["purchase_orders"]}
        self.grns = {g["po_no"]: g for g in master["goods_receipts"]}
        self.processed = []  # (supplier_gstin, invoice_no, total, action)

    def call(self, name, args):
        args = args if isinstance(args, dict) else {}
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
            return [{"invoice_no": n, "total": t, "action": a} for s, n, t, a in self.processed if s == g]
        return {"error": "unknown tool"}


def _brief(inv, issues, buyer=None):
    return json.dumps({"buyer_gstin": buyer, "buyer_state": gst.STATES.get((buyer or "")[:2]),
                       "invoice": {k: inv.get(k) for k in (
        "supplier_name", "supplier_gstin", "invoice_no", "invoice_date", "po_no", "taxable_value",
        "cgst", "sgst", "igst", "total", "items")}, "failed_checks": issues}, ensure_ascii=False)


def investigate(sarvam, records, inv, issues, audit=None):
    """Return a finding dict: summary, cause, suggested_action, suggested_po, tools_used, inr,
    verified (when a suggested PO was re-checked by the deterministic rules)."""
    n0 = len(sarvam.calls)
    used = []
    if sarvam.offline:
        finding = _offline(sarvam, records, inv, issues, used, audit)
    else:
        finding = _live(sarvam, records, inv, issues, used, audit)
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


def _live(sarvam, records, inv, issues, used, audit):
    evidence = [_brief(inv, issues, records.buyer)]
    finding = _live_loop(sarvam, records, inv, issues, used, audit, evidence)
    bad = grounded(finding.get("summary") or "", " ".join(evidence))
    finding["ungrounded_figures"] = bad
    if bad:
        finding["summary"] += " [check: figures %s are not in the records]" % ", ".join("%g" % b for b in bad)
    return finding


def _live_loop(sarvam, records, inv, issues, used, audit, evidence):
    msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": _brief(inv, issues, records.buyer)}]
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


def _offline(sarvam, records, inv, issues, used, audit):
    """Deterministic stand-in so the demo runs without a key: calls the same tools in a
    fixed order and writes the summary from the rule findings. Cost is estimated."""
    g = inv.get("supplier_gstin") or ""
    plan = [("validate_gstin", {"gstin": g})]
    if inv.get("po_no"):
        plan += [("lookup_po", {"po_no": inv["po_no"]}), ("lookup_goods_receipt", {"po_no": inv["po_no"]})]
    else:
        plan += [("open_pos_for_supplier", {"supplier_gstin": g})]
    results = []
    for name, args in plan:
        r = records.call(name, args)
        used.append(name)
        results.append(r)
        _log(audit, inv, name, args, r, 0.0)
    sarvam.meter_offline_chat(SYSTEM + _brief(inv, issues) + json.dumps(results, ensure_ascii=False),
                              "x" * 240, "investigate")
    suggested_po, action = None, "ask_supplier_for_corrected_invoice"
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
