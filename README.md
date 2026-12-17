# LedgerLens

An accounts-payable agent that checks every supplier invoice against the purchase order and the goods receipt, checks the GST, and only spends money on AI when the cheap checks cannot do the job. It shows what each invoice cost to process.

Built for FORGE 2027 (Great Lakes Institute of Management, powered by Sarvam AI), Track 5: Cost-aware Back-office AI Agents.

## The story

A mid-sized Indian company gets thousands of supplier invoices a month. Some are clean PDFs in English. Some are in Hindi. Every supplier lays its invoice out differently. An accounts-payable team keys each one in, matches it to the PO and the warehouse receipt, checks that the GST is right, and chases the supplier when it is not.

Most of that work is checking, not judgement. So LedgerLens does the checking and keeps people for the judgement:

1. It reads the invoice with the cheapest step that works. Known English layouts are parsed by rules for free. A new layout or another language goes to Sarvam 105B once. LedgerLens then learns that supplier's layout, so the next invoice from them is free again.
2. It runs a three-way match (PO, goods receipt, invoice), validates the GSTIN check digit, checks CGST+SGST vs IGST by state, checks the totals and catches duplicates.
3. It decides: auto-approve, ask a human to approve (high value), hold with a vendor query, send to human review (low confidence), or reject (duplicate).
4. For a held invoice it drafts the vendor query and translates it into the supplier's language with Sarvam Translate.
5. Every decision goes into a hash-chained audit log, and every AI call is metered in rupees.

## Run it

Python 3.9+, standard library only.

```
python3 data/make_data.py          # synthetic POs, receipts and 11 invoices (English + Hindi)
python3 -m ledgerlens              # offline: costs are estimated from published prices
SARVAM_API_KEY=... python3 -m ledgerlens data out-live   # live calls to Sarvam
python3 -m unittest discover -s tests -t .
```

Output: a decision table in the terminal, `out/report.html` (cost dashboard), `out/report.json`, `out/audit.jsonl`.

## Measured on 2026-12-16 (live Sarvam API, 11 synthetic invoices)

| | |
|---|---|
| Decisions correct vs ground truth (`data/expected.json`) | 11 of 11 in live mode |
| Invoices that needed an LLM call | 3 of 11 (new layout, Hindi, missing PO) |
| Sarvam 105B extraction, per call | about 270 to 310 input and 250 to 300 output tokens, ₹0.007 to ₹0.011, 1.4 to 2.7 s |
| Rules and learned-template reads | ₹0, under 1 ms |
| Vendor query translated to Hindi | about ₹0.39 and 2 s per note |
| Total AI cost for the run | ₹0.41 |

The live run's report and hash-chained audit log (including one logged human approval) are in `docs/live-run/`. The unit tests run offline (see Honest notes), so the live 11 of 11 is the result that counts.

### Where the AI money actually goes

Sarvam 105B is cheap: reading every invoice with it would cost about ₹0.01. So the tiers are not mainly about LLM cost. They keep reads instant, keep the agent working if the API is slow or down, and keep most decisions fully deterministic for audit. The real cost drivers are Document AI for scans (₹0.50 a page) and translation (₹0.39 a note), so LedgerLens uses Document AI only when an invoice has no text layer and translates only notes to non-English suppliers on held invoices. Projected AI cost at a production mix (30% scanned at 1.5 pages, 20% held, 30% of those non-English): about ₹0.25 per invoice, 4% of our price.

![Cost report from the live run](docs/report.png)

## ROI for a company processing 5,000 invoices a month

These inputs are assumptions, not measurements. They are in one place (`DEFAULT_ROI` in `ledgerlens/pipeline.py`, override with `data/roi.json`) so a buyer can put in their own numbers.

| Assumption | Value |
|---|---|
| Manual handling per invoice | 12 minutes |
| AP executive, fully loaded | ₹40,000 a month, 176 hours |
| Invoices held or reviewed | 20% (the demo set is deliberately harder: 64%) |
| Human time on a held invoice, with findings and vendor note ready | 10 minutes |
| High-value approvals | 10%, 2 minutes each |
| Our price | ₹6 per invoice |
| Scanned invoices needing Document AI | 30%, 1.5 pages each |

Result: manual ₹45.45 per invoice vs ₹8.58 with LedgerLens (projected AI ₹0.25 + human exceptions ₹8.33), plus our ₹6 fee. The customer saves about ₹1.54 lakh and 817 staff hours a month. The saving stays positive even if every invoice became an exception (break-even exception rate 101%).

Human approval: `python3 -m ledgerlens approve out ASW-2211 approve "finance controller"` appends a `human_decision` row to the same audit chain.

## Architecture

```mermaid
flowchart LR
  A[Invoice: text, PDF or scan] --> B{Tier 1: rules}
  B -- confident --> E
  B -- not sure --> C{Tier 2: learned supplier template}
  C -- confident --> E
  C -- not sure --> D[Tier 3: Sarvam 105B JSON extraction]
  D -- learns layout --> C
  D --> E[Checks: 3-way match, GSTIN, tax type, totals, duplicates]
  E --> F{Decide}
  F -- clean, low value --> G[Auto-approve]
  F -- clean, high value --> H[Human approval]
  F -- exception --> I[Hold + vendor query]
  I --> J[Sarvam Translate to supplier's language]
  F -- low confidence --> K[Human review]
  F -- duplicate --> L[Reject]
  E & F --> M[(Hash-chained audit log)]
  D & J --> N[(Cost meter in INR)]
```

Files: `ledgerlens/extract.py` (tiers and template learning), `checks.py` (three-way match), `gst.py` (GSTIN check digit, tax rules), `sarvam.py` (client and cost meter), `pipeline.py` (decisions, audit log, ROI), `__main__.py` (CLI and HTML report).

## Honest notes

- All data is synthetic. Company names, GSTINs and amounts are made up (the GSTINs have valid check digits on purpose, except the one that should fail).
- Invoices in this proof of concept are text, as if already read from the PDF. Scanned PDFs through Sarvam Document AI are the first item in the prototype phase.
- Offline mode does not call Sarvam. It uses a fixed label dictionary as a stand-in so the demo runs anywhere, and it reports the cost the live call would have had, marked "estimated". The measured numbers above are from live mode.
- Offline mode reads Hindi and the new layout with a fixed label dictionary written for this demo set, so the offline 11 of 11 in the tests proves the checks and decisions, not extraction. Live mode is the real extraction test.
- Under-billing (billing less than received) is not flagged; it is not a payment risk.
- Sarvam Translate currently transliterates IDs such as "PO-4441" into Devanagari. The prototype will mask IDs before translation and restore them after.

## Plan for the prototype phase (5 to 14 Feb 2027)

1. Sarvam Document AI for scanned and photographed invoices (English, Hindi, Tamil), with field-level confidence and the source line for every value.
2. Approval inbox: a small web page where a finance user approves, edits or rejects, with the audit trail beside each invoice.
3. Live cost dashboard over a 500-invoice synthetic month, with latency and cost per tier.
4. Prompt caching of the fixed system prompt (Sarvam bills cached input at ₹0.25 per million tokens vs ₹10).
5. Tally / Zoho Books export of approved invoices.

## License

MIT
