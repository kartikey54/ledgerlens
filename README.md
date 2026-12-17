# LedgerLens

A Tamil supplier sends a phone photo of an invoice. Cumin is billed at ₹455 a kilo; the purchase order says ₹420. LedgerLens reads the photo with Sarvam Document AI, matches it to the PO and the goods receipt, holds it, lets Sarvam 105B check the records and explain the problem to the approver, and writes to the supplier in Tamil. It takes about 17 seconds and ₹0.94 of AI. A clean invoice from a known supplier costs ₹0.

LedgerLens is an accounts-payable agent for Indian companies. It checks every supplier invoice against the purchase order and the goods receipt, checks the GST, and spends money on AI only where cheaper steps cannot do the job. Every decision carries its rupee cost and a row in a tamper-evident audit log.

Built for FORGE 2027 (Great Lakes Institute of Management, powered by Sarvam AI), Track 5: Cost-aware Back-office AI Agents.

![Cost report from the live run](docs/report.png)

## What it does

1. **Reads the invoice with the cheapest step that works.** Known English layouts are parsed by rules for free. A new layout or an Indian language goes to Sarvam 105B once, with structured output (JSON schema). LedgerLens then learns that supplier's labels, so the next invoice from them is free again. Scans and phone photos go through Sarvam Document AI first.
2. **Checks it.** Three-way match (PO, goods receipt, invoice), GSTIN check digit, CGST+SGST vs IGST by state, totals, duplicates.
3. **Decides.** Auto-approve, ask a person to approve (above ₹2 lakh), hold with a supplier query, send to human review (unsure read), or reject (duplicate).
4. **Investigates exceptions.** For a held invoice, Sarvam 105B gets read-only tools (`lookup_po`, `lookup_goods_receipt`, `open_pos_for_supplier`, `validate_gstin`, `expected_tax`, `prior_invoices`) and writes a short explanation for the approver. When the PO number is missing it finds the matching PO, and the rules re-check that match before anyone sees it. It can recommend; it cannot approve or pay.
5. **Writes to the supplier in their language** with Sarvam Translate. PO numbers, GSTINs, SKUs and amounts are masked before translation and put back after, so they never get transliterated.
6. **Proves it.** Every decision, tool call and human approval goes on one SHA-256 hash chain. Each run's head hash is anchored in `runs.jsonl`, so edits and deleted rows are both caught.

## Results on the live Sarvam API (16 Dec 2026, synthetic data)

**A 500-invoice month** (`data/make_month.py`): 38 suppliers, invoices in English (four layouts), Hindi, Marathi, Tamil, Telugu, Kannada, Bengali and Gujarati, with errors injected at known rates (price drift, short receipt, over-billing, wrong tax type, wrong totals, GSTIN typos, duplicates, missing PO numbers).

| | |
|---|---|
| Decisions matching ground truth | 497 of 500 (99.4%) |
| Exceptions caught (held, review, approval) | 83 of 83 held, 10 of 10 review, 40 of 40 approvals |
| Extracted fields correct | 3,499 of 3,500 |
| Invoices that needed an LLM read | 51 of 500. Per block of 50: 42%, 18%, 8%, 10%, 6%, 2%, 6%, 2%, 6%, 2% |
| Total AI spend | ₹17.67, or ₹0.035 per invoice |
| Where it went | Translate ₹9.32 (43 notes, 18 reused from cache), investigator ₹7.93 (95 exceptions, about ₹0.08 each), reading ₹0.43 |
| Latency | rules and templates under 5 ms; LLM read 1.7 s avg, 1.9 s p95; investigator 9 s avg, 14 s p95 |
| Prompt tokens served from Sarvam's cache | 73% |

![Learning curve from the 500-invoice month](docs/month-report.png)

The 3 misses, and what changed: a Marathi invoice where the model read ₹1,645.50 as 164.55 (sent to human review, which is the safe outcome); an exact re-send of that same invoice, which was then auto-approved because the first copy was still waiting for review; and one English invoice where the model dropped the IGST line (held, also safe). Fixes: an exact copy of any earlier document is now rejected whatever happened to the first copy; the validator now checks the tax arithmetic too; and when the first read fails validation, a second read with reasoning on is merged field by field with the first. A live re-run of the first 80 invoices, which hold all three cases, then scored 80 of 80 decisions and 560 of 560 fields (`docs/month-live/recheck-first-80/`). Model readings vary from run to run, which is why these validators and the retry exist.

**The 15-invoice demo set** (`data/make_data.py`), including a printed PDF scan and two phone photos (Hindi and Tamil):

| | |
|---|---|
| Decisions and extracted fields | 15 of 15, 105 of 105 (scans included) |
| Document AI | 3 pages, ₹0.50 a page, about 5 s each; the Hindi and Tamil photos were then read by learned templates at ₹0 |
| Sarvam 105B read | ₹0.006 to ₹0.008 per call, about 1.5 s; about 90% of each prompt was a cache hit |
| Investigator | 8 exceptions, ₹0.52 in all, 1 to 4 tool calls each |
| Vendor notes | Tamil, Hindi and Gujarati, about ₹0.37 and 2 s each |
| Total | ₹3.91 for 15 invoices |

Evidence: `docs/live-run/` (report, OCR output, audit log with a logged human approval) and `docs/month-live/`.

## Why Sarvam

- **Indian languages are the job, not an extra.** Suppliers write in Hindi, Tamil, Marathi and more. Sarvam 105B reads them, Document AI reads Indic scans, and Translate writes back in 22 languages.
- **Rupee pricing that is low enough to meter per invoice.** A read costs under one paisa. Cached prompt tokens cost ₹0.25 per million, and Sarvam served 73% of ours from cache.
- **Data stays in India.** For a finance team under DPDP, invoices and supplier data going to an Indian provider is a simpler conversation.

| Sarvam capability | Where LedgerLens uses it | Status | Measured |
|---|---|---|---|
| Sarvam 105B, structured output | Reads new layouts and Indian-language invoices; reasoning off first, on only when validators fail | Live | ₹0.006 to ₹0.008 and 1.5 s per read |
| Sarvam 105B, tool calling | Investigates held invoices with 6 read-only tools | Live | about ₹0.08 and 9 s per exception |
| Document AI (Parse) | Scanned PDFs and phone photos, English, Hindi, Tamil | Live | ₹0.50 a page, about 5 s |
| Sarvam Translate | Supplier notes in their language, IDs masked, repeat notes cached | Live | about ₹0.37 a new note, ₹0 for a cache hit |
| Prompt caching | Same session id on every call, fixed system prompts | Live | 73% of prompt tokens cached in the month run |
| Bulbul (speech) and Saaras (speech to text) | Voice note to the supplier; approve by voice | Planned for the prototype phase | |

## Cost-aware by design

Each invoice gets a rupee budget (₹1.50 by default). A paid step runs only if its expected cost fits: Document AI only for scans, the investigator only for exceptions, translation only for suppliers who do not write in English. If the budget is used up, the agent falls back (an English note instead of a translation) and logs that it did.

The reads are already cheap, so the money is in the exception path: translation and investigation. Two things keep that down. Notes with the same kind of problem share one translation, because the IDs and amounts are masked out (18 of 43 notes in the month cost nothing). And the investigator runs only on the 19% of invoices that are exceptions.

Projected AI cost at a production mix (30% scans at 1.5 pages, 20% exceptions, 30% of those to non-English suppliers): about ₹0.26 per invoice, 4% of our price.

## ROI for a company processing 5,000 invoices a month

These inputs are assumptions, not measurements. They live in one place (`DEFAULT_ROI` in `ledgerlens/pipeline.py`; override with `data/roi.json`).

| Assumption | Value |
|---|---|
| Manual handling per invoice | 12 minutes |
| AP executive, fully loaded | ₹40,000 a month, 176 hours |
| Invoices held or reviewed | 20% (the month run had 19%) |
| Human time on a held invoice, with findings and supplier note ready | 10 minutes |
| High-value approvals | 10%, 2 minutes each |
| Scanned invoices needing Document AI | 30%, 1.5 pages each |
| Our price | ₹6 per invoice |

Result: manual ₹45.45 per invoice vs ₹8.60 with LedgerLens (AI ₹0.26 + human time on exceptions ₹8.33), plus our ₹6 fee. The customer saves about ₹1.54 lakh and 817 staff hours a month. The saving stays positive even if every invoice became an exception.

## Run it

Python 3.9+, standard library only.

```
python3 data/make_data.py            # 15-invoice demo set (text); data/render_scans.py re-renders the scans
python3 data/make_month.py           # 500-invoice month
python3 -m ledgerlens                # offline: no API calls, costs estimated
SARVAM_API_KEY=... python3 -m ledgerlens data out-live            # live Sarvam calls
SARVAM_API_KEY=... python3 -m ledgerlens data/month out-month
python3 -m ledgerlens approve out-live ASW-2211 approve "finance controller"
python3 -m unittest discover -s tests -t .                       # 33 tests
```

Output: a decision table in the terminal, `report.html` (the dashboard above), `report.json`, `audit.jsonl`, `runs.jsonl` and, for scans, the Document AI text in `ocr/`.

`approve` only acts on an invoice that is waiting for a person (needs approval, held, or in review). It refuses unknown invoices, auto-approved ones and anything already decided.

## Architecture

```mermaid
flowchart LR
  S[Scan or photo] --> DA[Sarvam Document AI]
  T[Text or e-invoice] --> B
  DA --> B{Rules}
  B -- confident --> E
  B -- not sure --> C{Learned supplier template}
  C -- confident --> E
  C -- not sure --> D[Sarvam 105B read, reasoning off]
  D -- validators fail --> D2[Re-read, reasoning on, merge]
  D & D2 -- learns labels --> C
  D & D2 --> E[Checks: 3-way match, GSTIN, tax type, totals, duplicates]
  E --> F{Decide}
  F -- clean --> G[Auto-approve]
  F -- clean, high value --> H[Person approves]
  F -- exception or unsure --> I[Sarvam 105B investigator with tools]
  I --> R[Rules re-check any suggested PO]
  I --> J[Supplier note, IDs masked, Sarvam Translate]
  F -- duplicate --> L[Reject]
  E & F & I & H --> M[(Hash-chained audit log + anchors)]
  DA & D & I & J --> N[(Rupee meter and per-invoice budget)]
```

Files: `ledgerlens/extract.py` (tiers, validators, template learning), `agent.py` (investigator and its tools), `checks.py` and `gst.py` (three-way match, GSTIN, tax rules), `sarvam.py` (client, cost meter, masking, Document AI), `pipeline.py` (decisions, budget, audit log, ROI), `report.py` (dashboard).

## Honest notes

- All data is synthetic. Company names, GSTINs and amounts are made up (GSTINs have valid check digits on purpose, except the ones that should fail). The scans are rendered from that data and made to look like phone photos; real scans will be harder.
- The synthetic invoices share one line-item format, which makes them easier to read than real ones. The month tests layouts, languages, number formats and error handling, not every layout in the wild.
- Offline mode does not call Sarvam. It uses a fixed label dictionary that covers the synthetic layouts and a scripted stand-in for the investigator, so the offline 100% in the tests proves the checks and decisions, not extraction. The live numbers above are the real test.
- The investigator is advisory. Its summary is checked for figures that do not appear in the records; one of 95 summaries in the month was flagged this way, and the flag is shown to the approver.
- Under-billing (billing less than received) is not flagged; it is not a payment risk.
- About ₹45 of the ₹100 free Sarvam credits went on building and measuring this. No money was spent.

## Plan for the prototype phase (5 to 14 Feb 2027)

1. Approval inbox: a small web page where a finance user approves, edits or rejects, with the investigator's findings and the audit trail beside each invoice. Hosted demo.
2. Voice: a Bulbul voice note for suppliers who prefer it, and approve-by-voice in Hindi with Saaras.
3. Harder scans: multi-page invoices, handwritten totals, and more layouts per language.
4. Tally / Zoho Books export of approved invoices.
5. 3 to 5 minute demo video, technical document and business brief.

## License

MIT
