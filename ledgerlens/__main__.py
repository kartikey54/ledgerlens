"""python3 -m ledgerlens [data_dir] [out_dir]
python3 -m ledgerlens approve <out_dir> <invoice_no> approve|reject <name> [note] [--gstin <supplier GSTIN>]
python3 -m ledgerlens verify <out_dir>
python3 -m ledgerlens voice-note <out_dir> <invoice_no>
python3 -m ledgerlens voice-approve <out_dir> <audio.wav> <name>"""
import json
import os
import sys

from .pipeline import (accuracy, audit_key, cost_by_step, latency_by_tier, learning_curve, load_json,
                       record_human_decision, roi, run, verify_chain)
from .report import controls, inr, write_html
from .sarvam import Sarvam

LABEL = {"auto_approve": "AUTO", "needs_approval": "NEEDS APPROVAL", "hold": "HOLD",
         "reject": "REJECT", "human_review": "REVIEW"}


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "approve":
        if len(sys.argv) < 6:
            sys.exit(__doc__)
        args = sys.argv[2:]
        gstin = None
        if "--gstin" in args:
            k = args.index("--gstin")
            gstin = args[k + 1] if k + 1 < len(args) else None
            args = args[:k] + args[k + 2:]
        out, inv_no, decision, by = args[:4]
        try:
            head = record_human_decision(os.path.join(out, "audit.jsonl"), inv_no, decision, by,
                                         " ".join(args[4:]), supplier_gstin=gstin)
        except ValueError as e:
            sys.exit("refused: %s" % e)
        print("logged %s of %s by %s; chain head %s (anchored in runs.jsonl)" % (decision, inv_no, by, head[:16]))
        return
    if len(sys.argv) > 3 and sys.argv[1] in ("voice-note", "voice-approve"):
        from .voice import approve_by_voice, voice_note
        sv, out = Sarvam(), sys.argv[2]
        if sys.argv[1] == "voice-note":
            rep = load_json(os.path.join(out, "report.json"))
            row = next((r for r in rep["rows"] if r["invoice_no"] == sys.argv[3] and r.get("vendor_note")), None)
            if row is None:
                sys.exit("no supplier note for %s in %s" % (sys.argv[3], out))
            os.makedirs(os.path.join(out, "voice"), exist_ok=True)
            path = os.path.join(out, "voice", "%s-%s.wav" % (sys.argv[3].replace("/", "_"), row["language"]))
            ok = voice_note(sv, row["vendor_note"], row["language"], path)
            c = sv.calls[-1]
            print(json.dumps({"ok": ok, "file": path, "language": row["language"], "chars": c.get("chars"),
                              "inr": round(c["inr"], 4), "ms": c["ms"], "mode": sv.mode}, ensure_ascii=False))
        else:
            try:
                res = approve_by_voice(sv, os.path.join(out, "audit.jsonl"), sys.argv[3], " ".join(sys.argv[4:]))
            except ValueError as e:
                sys.exit("refused: %s" % e)
            print(json.dumps(dict(res, ms=sv.calls[-1]["ms"]), ensure_ascii=False))
        return
    if len(sys.argv) > 2 and sys.argv[1] == "verify":
        key = audit_key(create=False)
        ok, bad = verify_chain(os.path.join(sys.argv[2], "audit.jsonl"), os.path.join(sys.argv[2], "runs.jsonl"), key)
        why = {-1: "an anchored head is missing (rows deleted or rewritten)",
               -2: "an anchor signature is missing or wrong (anchors rewritten)"}.get(bad, "row %d" % bad)
        print("audit chain %s%s" % ("intact" if ok else "BROKEN: " + why,
                                    "" if key else " (no signing key here: links and anchors checked, signatures not)"))
        sys.exit(0 if ok else 1)
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    data = sys.argv[1] if len(sys.argv) > 1 else os.path.join(here, "data")
    out = sys.argv[2] if len(sys.argv) > 2 else os.path.join(here, "out")
    sv = Sarvam()
    quiet = os.environ.get("LEDGERLENS_QUIET")
    prog = (lambda k, n, name: print("  [%d/%d] %s" % (k + 1, n, name), file=sys.stderr)) \
        if os.environ.get("LEDGERLENS_PROGRESS") else None
    rows, head = run(data, out, sv, progress=prog)
    ep, fp = os.path.join(data, "expected.json"), os.path.join(data, "fields.json")
    acc = accuracy(rows, load_json(ep), load_json(fp)) if os.path.exists(ep) else None
    lat = latency_by_tier(rows)
    r = roi(rows, load_json(os.path.join(data, "roi.json"), {}))
    steps = cost_by_step(rows)
    ok, bad = verify_chain(os.path.join(out, "audit.jsonl"), os.path.join(out, "runs.jsonl"), audit_key())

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
    print("Audit chain: %s, head %s, anchors signed" % ("intact" if ok else "BROKEN at row %d" % bad, head[:16]))
    c = controls(rows)
    print("Controls: %d re-billed POs held; GST credit at risk %s on %d invoices; %d MSME invoices waiting; "
          "%d of %d self-check re-reads found our own misread" % (
              c["rebilling_held"], inr(c["itc_at_risk_inr"]), c["gstr2b_flagged"], c["msme_waiting"],
              c["misreads_caught"], c["rereads"]))

    curve = learning_curve(rows) if len(rows) >= 100 else None
    if curve:
        print("LLM read share by block of 50: " + " ".join("%d%%" % round(c["llm_share"] * 100) for c in curve))
    report = {"mode": sv.mode, "learning_curve": curve, "audit_head": head, "accuracy": acc, "latency_by_tier": lat,
              "cost_by_step": steps, "measured_run_ai_inr": round(sv.total_inr(), 4), "rows": rows, "roi": r,
              "controls": controls(rows),
              "calls": sv.calls}
    with open(os.path.join(out, "report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, indent=1, ensure_ascii=False)
    write_html(os.path.join(out, "report.html"), report, chain_ok=ok)


if __name__ == "__main__":
    main()
