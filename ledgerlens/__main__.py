"""python3 -m ledgerlens [data_dir] [out_dir]
python3 -m ledgerlens approve <out_dir> <invoice_no> approve|reject <name> [note]"""
import html
import json
import os
import sys

from .pipeline import accuracy, latency_by_tier, record_human_decision, roi, run, verify_chain
from .sarvam import Sarvam

ICON = {"auto_approve": "AUTO", "needs_approval": "APPROVE?", "hold": "HOLD",
        "reject": "REJECT", "human_review": "REVIEW"}


def inr(x):
    return "₹{:,.0f}".format(x)


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "approve":
        out, inv_no, decision, by = sys.argv[2:6]
        head = record_human_decision(os.path.join(out, "audit.jsonl"), inv_no, decision, by,
                                     " ".join(sys.argv[6:]))
        print("logged %s of %s by %s; chain head %s" % (decision, inv_no, by, head[:16]))
        return
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    data = sys.argv[1] if len(sys.argv) > 1 else os.path.join(here, "data")
    out = sys.argv[2] if len(sys.argv) > 2 else os.path.join(here, "out")
    sv = Sarvam()
    rows, head = run(data, out, sv)
    ep = os.path.join(data, "expected.json")
    acc = accuracy(rows, json.load(open(ep))) if os.path.exists(ep) else None
    lat = latency_by_tier(rows)
    params = {}
    rp = os.path.join(data, "roi.json")
    if os.path.exists(rp):
        params = json.load(open(rp))
    r = roi(rows, params)
    ok, bad = verify_chain(os.path.join(out, "audit.jsonl"))

    print("LedgerLens  |  Sarvam mode: %s" % sv.mode)
    print("%-34s %-12s %-6s %-9s %-11s %s" % ("invoice", "tier", "conf", "AI INR", "action", "why"))
    for x in rows:
        print("%-34s %-12s %-6.2f %-9.4f %-11s %s" % (x["file"][:34], x["tier"], x["confidence"],
                                                     x["ai_inr"], ICON[x["action"]], x["reason"]))
        for i in x["issues"]:
            print("    - " + i)
    print("\nAI cost this run: ₹%.4f for %d invoices (%s)" % (sv.total_inr(), len(rows), sv.mode))
    if acc:
        print("Decisions vs ground truth: %d of %d correct (error rate %.1f%%)"
              % (acc["decisions_correct"], acc["decisions_total"], acc["error_rate"] * 100))
    print("Latency by tier: " + ", ".join("%s avg %d ms" % (k, v["avg_ms"]) for k, v in sorted(lat.items())))
    print("Projected AI cost per invoice at production mix (LLM + Document AI for scans + translations): ₹%.4f"
          " (if every invoice used the LLM: ₹%.4f)" % (r["ai_inr_per_invoice"], r["ai_inr_per_invoice_if_every_invoice_used_llm"]))
    print("AI cost per invoice: ₹%.4f   manual cost per invoice: ₹%.2f   with agent (AI + human exceptions): ₹%.2f"
          % (r["ai_inr_per_invoice"], r["manual_inr_per_invoice"], r["cost_with_agent_inr_per_invoice"]))
    print("At %d invoices/month: manual %s, with LedgerLens incl. our fee %s, saving %s, %d hours freed"
          % (r["assumptions"]["invoices_per_month"], inr(r["monthly_manual_inr"]), inr(r["monthly_with_agent_inr"]),
             inr(r["monthly_saving_inr"]), r["hours_freed_per_month"]))
    print("Audit chain: %s" % ("intact" if ok else "BROKEN at row %d" % bad))

    json.dump({"mode": sv.mode, "audit_head": head, "accuracy": acc, "latency_by_tier": lat,
               "measured_run_ai_inr": round(sv.total_inr(), 4), "rows": rows, "roi": r, "calls": sv.calls},
              open(os.path.join(out, "report.json"), "w"), indent=1, ensure_ascii=False)
    write_html(os.path.join(out, "report.html"), rows, r, sv.mode, ok, acc, lat, sv.total_inr())


def write_html(path, rows, r, mode, chain_ok, acc, lat, run_inr):
    e = html.escape
    tr = "".join(
        "<tr><td>{}</td><td>{}</td><td>{}</td><td>{:.2f}</td><td>₹{:.4f}</td><td class='{}'>{}</td><td>{}</td></tr>".format(
            e(x["file"]), e(x["language"]), e(x["tier"]), x["confidence"], x["ai_inr"], x["action"],
            ICON[x["action"]], "<br>".join(e(i) for i in x["issues"]) or "clean")
        for x in rows)
    kpi = [("Measured AI cost, this run", "₹%.2f" % run_inr),
           ("Projected AI / invoice incl. Document AI", "₹%.2f" % r["ai_inr_per_invoice"]),
           ("Manual cost / invoice (assumed)", "₹%.2f" % r["manual_inr_per_invoice"]),
           ("Decision error rate vs ground truth", "%.0f%%" % (acc["error_rate"] * 100) if acc else "n/a"),
           ("Exceptions in this run", "%d%%" % round(r["run_exception_share"] * 100)),
           ("LLM latency avg", "%.1f s" % (lat["sarvam-105b"]["avg_ms"] / 1000.0) if "sarvam-105b" in lat else "n/a"),
           ("Monthly saving @%d" % r["assumptions"]["invoices_per_month"], inr(r["monthly_saving_inr"])),
           ("Hours freed / month", str(r["hours_freed_per_month"]))]
    k = "".join("<div class='k'><b>{}</b><span>{}</span></div>".format(v, e(n)) for n, v in kpi)
    doc = """<!doctype html><meta charset=utf-8><title>LedgerLens run report</title>
<style>body{{font:15px/1.45 -apple-system,Segoe UI,sans-serif;margin:32px;color:#1b1f24}}h1{{font-size:22px}}
.ks{{display:flex;gap:12px;flex-wrap:wrap}}.k{{border:1px solid #d8dde3;border-radius:8px;padding:12px 16px;min-width:150px}}
.k b{{display:block;font-size:22px}}.k span{{color:#5b6570;font-size:13px}}table{{border-collapse:collapse;margin-top:20px;width:100%}}
td,th{{border-bottom:1px solid #e5e8ec;padding:6px 8px;text-align:left;font-size:13px;vertical-align:top}}
.auto_approve{{color:#0a7a3b;font-weight:600}}.hold,.reject{{color:#b42318;font-weight:600}}.needs_approval,.human_review{{color:#9a6700;font-weight:600}}
small{{color:#5b6570}}</style>
<h1>LedgerLens: accounts-payable run</h1><small>Sarvam mode: {mode}. Audit chain: {chain}. Synthetic data.</small>
<div class=ks style="margin-top:16px">{k}</div>
<table><tr><th>Invoice</th><th>Lang</th><th>Tier</th><th>Conf</th><th>AI cost</th><th>Action</th><th>Findings</th></tr>{tr}</table>
<p><small>ROI inputs (editable in data/roi.json): {a}</small></p>""".format(
        mode=e(mode), chain="intact" if chain_ok else "BROKEN", k=k, tr=tr, a=e(json.dumps(r["assumptions"])))
    open(path, "w", encoding="utf-8").write(doc)


if __name__ == "__main__":
    main()
