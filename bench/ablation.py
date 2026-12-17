"""Ablation: what the reading tiers save, from live runs.

Setups compared on reading only (checks, investigation and translation are the same in
every setup):
  1. Sarvam 105B reads every invoice.
  2. Document AI on every page, then 105B.
  3. LedgerLens: rules, then learned supplier templates, then 105B only when needed.

Row 3 is measured on the full live month. Rows 1 and 2 use the per-read cost, latency
and field accuracy of every 105B read measured in the live runs (month, held-out set and
scans), applied to every invoice. The free Sarvam credits ran out before a dedicated
"105B on all 500" run, so this is an estimate from real reads, and it flatters the
baseline: those reads were of new layouts and Indian languages, the same kind of text
the baseline would see, and their accuracy is reused as is.

    python3 bench/ablation.py docs/month-live/report.json docs/heldout/report.json docs/scans/report.json > docs/ablation.json
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from ledgerlens.pipeline import DOC_AI_INR_PER_PAGE, FIELD_KEYS, _p95, _same, load_json  # noqa: E402

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
TRUTH = {"month-live": "data/month/fields.json", "heldout": "data/heldout/fields.json", "scans": "data/scans/fields.json"}


def main():
    reports = sys.argv[1:]
    month = load_json(reports[0])
    llm_inr, llm_ms, ok, tot, n_reads = [], [], 0, 0, 0
    for p in reports:
        rep = load_json(p)
        truth = load_json(os.path.join(ROOT, TRUTH[os.path.basename(os.path.dirname(p))]))
        for r in rep["rows"]:
            if r["tier"] != "sarvam-105b":
                continue
            n_reads += 1
            llm_inr.append(sum((r.get("ai_by_api") or {}).get(k, 0.0) for k in ("extract", "extract-retry")))
            llm_ms.append(r.get("read_ms", 0))
            for k in FIELD_KEYS:
                ok += _same((r.get("fields") or {}).get(k), truth[r["file"]].get(k))
                tot += 1
    rows = month["rows"]
    m = len(rows)
    per, acc = sum(llm_inr) / n_reads, ok / float(tot)
    avg_ms, p95 = int(sum(llm_ms) / n_reads), _p95(llm_ms)
    doc_ms = 5000
    tier_inr = sum(sum((r.get("ai_by_api") or {}).get(k, 0.0) for k in ("extract", "extract-retry")) for r in rows) / m
    tier_ms = [r.get("read_ms", 0) for r in rows]
    a = month["accuracy"]
    out = {"invoices": m, "measured_105b_reads": n_reads, "rows": [
        {"setup": "Sarvam 105B reads every invoice", "how": "estimated from %d live 105B reads" % n_reads,
         "inr_per_invoice": round(per, 4), "inr_per_month_5000": round(per * 5000, 2), "avg_ms": avg_ms, "p95_ms": p95,
         "field_accuracy": round(acc, 4)},
        {"setup": "Document AI on every page, then 105B", "how": "estimated: the row above plus Rs 0.50 a page and about 5 s",
         "inr_per_invoice": round(per + DOC_AI_INR_PER_PAGE, 4), "inr_per_month_5000": round((per + DOC_AI_INR_PER_PAGE) * 5000, 2),
         "avg_ms": avg_ms + doc_ms, "p95_ms": p95 + doc_ms, "field_accuracy": round(acc, 4)},
        {"setup": "LedgerLens tiers", "how": "measured on the live month (%d invoices)" % m,
         "inr_per_invoice": round(tier_inr, 4), "inr_per_month_5000": round(tier_inr * 5000, 2),
         "avg_ms": int(sum(tier_ms) / m), "p95_ms": _p95(tier_ms),
         "field_accuracy": round(a["fields_correct"] / float(a["fields_total"]), 4),
         "llm_reads": sum(r["tier"] == "sarvam-105b" for r in rows)}],
        "note": "Reading only. Checks, investigation and translation are the same in every setup."}
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
