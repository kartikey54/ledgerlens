"""python3 -m ledgerlens [data_dir] [out_dir]
python3 -m ledgerlens approve <out_dir> <invoice_no> approve|reject <name> [note]"""
import json
import os
import sys

from .pipeline import (accuracy, cost_by_step, latency_by_tier, learning_curve, record_human_decision, roi, run,
                       verify_chain)
from .report import inr, write_html
from .sarvam import Sarvam

LABEL = {"auto_approve": "AUTO", "needs_approval": "NEEDS APPROVAL", "hold": "HOLD",
         "reject": "REJECT", "human_review": "REVIEW"}


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "approve":
        if len(sys.argv) < 6:
            sys.exit(__doc__)
        out, inv_no, decision, by = sys.argv[2:6]
        try:
            head = record_human_decision(os.path.join(out, "audit.jsonl"), inv_no, decision, by,
                                         " ".join(sys.argv[6:]))
        except ValueError as e:
            sys.exit("refused: %s" % e)
        print("logged %s of %s by %s; chain head %s (anchored in runs.jsonl)" % (decision, inv_no, by, head[:16]))
        return
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    data = sys.argv[1] if len(sys.argv) > 1 else os.path.join(here, "data")
    out = sys.argv[2] if len(sys.argv) > 2 else os.path.join(here, "out")
    sv = Sarvam()
    quiet = os.environ.get("LEDGERLENS_QUIET")
    prog = (lambda k, n, name: print("  [%d/%d] %s" % (k + 1, n, name), file=sys.stderr)) \
        if os.environ.get("LEDGERLENS_PROGRESS") else None
    rows, head = run(data, out, sv, progress=prog)
    ep, fp = os.path.join(data, "expected.json"), os.path.join(data, "fields.json")
    acc = accuracy(rows, json.load(open(ep)), json.load(open(fp, encoding="utf-8")) if os.path.exists(fp) else None) \
        if os.path.exists(ep) else None
    lat = latency_by_tier(rows)
    params = {}
    rp = os.path.join(data, "roi.json")
    if os.path.exists(rp):
        params = json.load(open(rp))
    r = roi(rows, params)
    steps = cost_by_step(rows)
    ok, bad = verify_chain(os.path.join(out, "audit.jsonl"), os.path.join(out, "runs.jsonl"))

    if not quiet:
        print("LedgerLens  |  Sarvam mode: %s" % sv.mode)
        print("%-30s %-6s %-12s %-5s %-8s %-14s %s" % ("invoice", "lang", "tier", "conf", "AI INR", "action", "why"))
        for x in rows:
            print("%-30s %-6s %-12s %-5.2f %-8.4f %-14s %s" % (x["file"][:30], x["language"][:5], x["tier"],
                                                              x["confidence"], x["ai_inr"], LABEL[x["action"]], x["reason"]))
            for i in x["issues"]:
                print("    - " + i)
            if x.get("finding"):
                print("    investigator: " + x["finding"]["summary"][:200])
                if x["finding"].get("verified"):
                    print("    re-checked: " + x["finding"]["verified"])
    print("\nAI cost this run: ₹%.4f for %d invoices (%s)" % (sv.total_inr(), len(rows), sv.mode))
    print("By step: " + ", ".join("%s ₹%.4f" % kv for kv in sorted(steps.items())))
    if acc:
        print("Decisions vs ground truth: %d of %d correct (error rate %.1f%%)"
              % (acc["decisions_correct"], acc["decisions_total"], acc["error_rate"] * 100))
        if "fields_total" in acc:
            print("Extracted fields vs ground truth: %d of %d" % (acc["fields_correct"], acc["fields_total"]))
    print("Read latency by tier: " + ", ".join("%s avg %d ms" % (k, v["avg_ms"]) for k, v in sorted(lat.items())))
    print("Projected AI cost per invoice at production mix: ₹%.4f; manual ₹%.2f; with agent (AI + human exceptions) ₹%.2f"
          % (r["ai_inr_per_invoice"], r["manual_inr_per_invoice"], r["cost_with_agent_inr_per_invoice"]))
    print("At %d invoices/month: manual %s, with LedgerLens incl. our fee %s, saving %s, %d hours freed"
          % (r["assumptions"]["invoices_per_month"], inr(r["monthly_manual_inr"]), inr(r["monthly_with_agent_inr"]),
             inr(r["monthly_saving_inr"]), r["hours_freed_per_month"]))
    print("Audit chain: %s, head %s" % ("intact" if ok else "BROKEN at row %d" % bad, head[:16]))

    curve = learning_curve(rows) if len(rows) >= 100 else None
    if curve:
        print("LLM read share by block of 50: " + " ".join("%d%%" % round(c["llm_share"] * 100) for c in curve))
    report = {"mode": sv.mode, "learning_curve": curve, "audit_head": head, "accuracy": acc, "latency_by_tier": lat,
              "cost_by_step": steps, "measured_run_ai_inr": round(sv.total_inr(), 4), "rows": rows, "roi": r,
              "calls": sv.calls}
    json.dump(report, open(os.path.join(out, "report.json"), "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    write_html(os.path.join(out, "report.html"), report, chain_ok=ok)


if __name__ == "__main__":
    main()
