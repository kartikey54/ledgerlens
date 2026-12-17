# LedgerLens

**Live demo: https://kartikey54.github.io/ledgerlens/** (overview, month dashboard, clickable approval inbox). Demo video (83 s): https://github.com/kartikey54/ledgerlens/releases/download/demo-2026-12-17/ledgerlens-demo.mp4

A Tamil supplier sends a phone photo of an invoice. Cumin is billed at ₹455 a kilo; the purchase order says ₹420. LedgerLens reads the photo with Sarvam Document AI, matches it to the PO and the goods receipt, holds it, lets Sarvam 105B check the records and explain the problem to the approver, and writes to the supplier in Tamil. It takes about 17 seconds and ₹0.94 of AI. A clean invoice from a known supplier costs ₹0.

LedgerLens is an accounts-payable agent for Indian companies. It checks every supplier invoice against the purchase order and the goods receipt, checks the GST, catches a PO billed twice, checks that the supplier has reported the invoice in its GST return, and spends money on AI only where cheaper steps cannot do the job. Every decision carries its rupee cost and a row in a signed, hash-chained audit log.

Built for FORGE 2027 (Great Lakes Institute of Management, powered by Sarvam AI), Track 5: Cost-aware Back-office AI Agents.

![Cost report from the live month](docs/month-report.png)

## What it does

1. **Reads the invoice with the cheapest step that works.** Known English layouts are parsed by rules for free. A new layout or an Indian language goes to Sarvam 105B once, with structured output. LedgerLens then learns that supplier's labels, so the next invoice from them is free again. Scans and phone photos go through Sarvam Document AI first.
2. **Checks it.** Three-way match (PO, goods receipt, invoice); quantities already billed against the same PO by earlier invoices; GSTIN check digit; CGST+SGST vs IGST by state; totals; duplicates; and the buyer's GSTR-2B, so an invoice the supplier never reported (no input tax credit) is caught before payment.
3. **Decides.** Auto-approve, ask a person to approve (above ₹2 lakh), hold with a supplier query, send to human review (unsure read), or reject (duplicate). Invoices from micro and small suppliers carry their 45-day pay-by date (Income-tax Act s.43B(h): pay later and the expense is not deductible that year).
4. **Investigates exceptions, and checks itself first.** For a held invoice, Sarvam 105B gets read-only tools (`lookup_po`, `lookup_goods_receipt`, `open_pos_for_supplier`, `validate_gstin`, `expected_tax`, `prior_invoices`, `gstr2b_lookup`, `reread_source`). Before it blames a supplier for a wrong rate, quantity or total, it re-reads the disputed line from the original document. If that re-read disagrees with what we extracted, and the arithmetic backs the re-read (qty times rate equals the printed amount, or the lines add up to the taxable value), the corrected invoice is re-checked by the rules and the cause is recorded as our own misread, so no supplier is asked to fix our mistake. It can recommend; it cannot approve or pay.
5. **Writes to the supplier in their language** with Sarvam Translate. PO numbers, GSTINs, SKUs and amounts are masked before translation and put back after.
6. **Takes approvals by voice.** An approver says "invoice 2211 approved" in Hindi; Saaras transcribes it; plain rules (not a model) accept it only if there is one approve or reject word and the spoken digits match exactly one invoice waiting for a person. The transcript and the audio's SHA-256 go on the audit chain.
7. **Proves it.** Every decision, tool call and human approval goes on one SHA-256 hash chain. Each run's head hash is anchored in `runs.jsonl` with an HMAC-SHA256 signature made with a key kept outside the log directory (`~/.ledgerlens/audit.key` or `LEDGERLENS_AUDIT_KEY`). Edited rows, deleted rows and a rewritten log with recomputed anchors are all caught: `python3 -m ledgerlens verify <out_dir>`.

## Results on the live Sarvam API (16 and 17 Dec 2026, synthetic data)

**A 500-invoice month** (`data/make_month.py`): 38 suppliers, invoices in English (four layouts), Hindi, Marathi, Tamil, Telugu, Kannada, Bengali and Gujarati, with errors injected at known rates: price drift, short receipt, over-billing, wrong tax type, wrong totals, GSTIN typos, duplicates, missing PO numbers, a PO billed a second time under a new invoice number, legitimate split billing (one PO billed in two halves, which must pass), and invoices missing from the supplier's GST return.

| | |
|---|---|
| Decisions matching ground truth | 496 of 500 (99.2%). All 4 misses went to a person; none was paid automatically |
| By type | holds 100 of 103, human reviews 10 of 10, high-value approvals 40 of 40, duplicates 15 of 15, clean 331 of 332 |
| Extracted fields correct | 3,499 of 3,500 |
| Money controls | 10 of 10 re-billed POs held (₹20.1 lakh); 10 of 10 invoices missing from GSTR-2B held (₹1.59 lakh of input tax credit at risk); 10 split-billed POs passed; 187 MSME invoices dated, 52 of them waiting for a person |
| Invoices that needed an LLM read | 49 of 500. Per block of 50: 44%, 20%, 6%, 10%, 6%, 4%, 4%, 2%, 2%, 0% |
| Total AI spend | ₹25.72, or ₹0.051 per invoice |
| Where it went | Translate ₹15.08 (51 notes, 15 reused from cache), investigator ₹9.88 (114 exceptions, about ₹0.09 each), self-check re-reads ₹0.29, reading ₹0.47 |
| Latency | rules and templates under 5 ms; LLM read 1.8 s avg, 3.3 s p95; investigator 11 s avg, 19 s p95 |
| Prompt tokens served from Sarvam's cache | 76% |

The 4 misses: one English invoice where the model read the unit rate as the taxable value (sent to review, the safe outcome); and three held invoices that the investigator's re-read sent to review instead. One of those re-reads had found a real misread of our own (₹1,074.21 read as 107.421), but the invoice also had a real tax error, so it should have stayed on hold; the other two re-reads misread a column. This run started before the arithmetic check on re-reads existed. Replaying the month's recorded re-reads through the current check (`bench/replay_guard.py`, no API calls) keeps the real misread and refuses the two bad ones, which turns all three into correct holds (`docs/month-live/guard-replay.json`).

**Beyond our own generator.** Two harder sets, run live:

| Set | Decisions | Fields | Wrongly auto-approved | AI per invoice |
|---|---|---|---|---|
| Held-out: 24 invoices whose text was written by a different model (`data/make_heldout.py`), in all 8 languages, in layouts we never wrote: HSN tables, two-page invoices, numbered paragraphs, bilingual labels, e-way bill and IRN lines, thermal-printer style | 24 of 24 | 168 of 168 | 0 | ₹0.126 |
| Scans: 16 month invoices printed and photographed, 2 per language: phone photos, harder tilted and blurred scans, and pages with a rubber stamp and a pen tick (`data/make_scans.py`) | 16 of 16 | 111 of 112 | 0 | ₹0.743 |

Document AI on the scans: 14 of 14 fields in every language except Kannada (13 of 14: one invoice number misread on a hard scan; that invoice was held for other reasons, correctly). ₹0.50 a page, 5.2 s avg, 5.4 s p95. The first live run of the held-out set scored 23 of 24: the investigator's re-read took a row number as a quantity and sent a correct hold to review. That run is kept in `docs/heldout/first-run/`; it is why a re-read now needs the arithmetic to back it.

**Cost-aware, measured: reading tiers vs a model on every invoice** (`bench/ablation.py`, `docs/ablation.json`)

| Reading setup | AI per invoice | A month at 5,000 | Avg / p95 latency | Fields correct |
|---|---|---|---|---|
| Sarvam 105B reads every invoice (estimated from 84 live 105B reads) | ₹0.0118 | ₹59 | 1.8 s / 3.3 s | 99.66% |
| Document AI on every page, then 105B (the row above plus ₹0.50 a page, about 5 s) | ₹0.5118 | ₹2,559 | 6.8 s / 8.3 s | 99.66% |
| LedgerLens tiers (measured on the live month) | ₹0.0009 | ₹5 | 0.18 s / 1.6 s | 99.97% |

Reading is cheap on Sarvam either way. The tiers make it about 13 times cheaper and 10 times faster, and the real saving is not sending text and e-invoices through Document AI. Most of the money goes on exceptions (investigation and translated notes), which is why those run only on the invoices that need them. The free credits ran out before a dedicated "105B on all 500" run, so the first two rows reuse the cost, latency and accuracy of the 105B reads measured in the live runs. Sarvam 105B is the only chat model on the Sarvam API today (sarvam-m and sarvam-30b return "deprecated"), so the routing is between free tiers and 105B, and between reasoning off and on.

**The 19-invoice demo set** (`data/make_data.py`) includes a printed PDF scan, Hindi and Tamil phone photos, a re-billed PO, a split PO and an invoice missing from GSTR-2B. Its live run (`docs/live-run/`, 16 Dec, the first 15 invoices) scored 15 of 15 decisions and 105 of 105 fields for ₹3.91; the four newer cases are covered by the tests and by the live month.

## Why Sarvam

- **Indian languages are the job, not an extra.** Suppliers write in Hindi, Tamil, Marathi and more. Sarvam 105B reads them, Document AI reads Indic scans, Translate writes back, and Saaras understands an approver speaking Hindi.
- **Rupee pricing that is low enough to meter per invoice.** A read costs about one paisa. Cached prompt tokens cost ₹0.25 per million, and Sarvam served 76% of ours from cache.
- **Data stays in India.** For a finance team under DPDP, invoices and supplier data going to an Indian provider is a simpler conversation.

| Sarvam capability | Where LedgerLens uses it | Status | Measured |
|---|---|---|---|
| Sarvam 105B, structured output | Reads new layouts and Indian-language invoices; reasoning off first, on only when validators fail | Live | about ₹0.01 and 1.8 s per read |
| Sarvam 105B, tool calling | Investigates exceptions with 8 read-only tools, including a self-check re-read | Live | about ₹0.09 and 11 s per exception |
| Document AI (Parse) | Scans and phone photos in all 8 languages | Live | ₹0.50 a page, 5.2 s |
| Sarvam Translate | Supplier notes in their language, IDs masked, repeat notes cached | Live | about ₹0.40 a new note, ₹0 from cache |
| Prompt caching | Same session id on every call, fixed system prompts | Live | 76% of prompt tokens cached |
| Saaras (speech to text) | Approve or reject by voice, in Hindi | Live | ₹0.03 and 2.1 s for a 3.5 s clip |
| Bulbul (text to speech) | Made the approval clip in `docs/voice/`; voice notes to suppliers next | Live (clip) | ₹0.12 for 41 characters, 4.8 s |

## Cost-aware by design

Each invoice gets a rupee budget (₹1.50 by default). A paid step runs only if its expected cost fits: Document AI only for scans, the investigator only for exceptions, translation only for suppliers who do not write in English. If the budget is used up, the agent falls back (an English note instead of a translation) and logs it.

One cost story: **₹0 for a clean invoice from a known supplier; about ₹0.1 to ₹0.5 for an exception (investigation plus a translated note); ₹0.051 on average in the live month, where every invoice was text; about ₹0.26 projected when 30% arrive as scans** (Document AI is then the largest line).

## ROI for a company processing 5,000 invoices a month

The inputs are assumptions, kept in one place (`DEFAULT_ROI` in `ledgerlens/pipeline.py`; override with `data/roi.json`).

| Assumption | Value | Basis |
|---|---|---|
| Manual handling per invoice | 12 minutes | APQC, 4,448 organisations: median 11,667 invoices a year per AP employee (about 11 minutes each over 2,112 hours), lower quartile 6,938 (about 18 minutes) ([CFO.com, Dec 2026](https://www.cfo.com/news/how-to-build-ap-capacity-metric-of-the-month/876619/)) |
| AP executive, fully loaded | ₹40,000 a month, 176 hours | assumption |
| Invoices held or reviewed | 20% | assumption; the live month had 23% (114 of 500) |
| Human time on a held invoice, with findings and supplier note ready | 10 minutes | assumption |
| High-value approvals | 10%, 2 minutes each | assumption |
| Scanned invoices needing Document AI | 30%, 1.5 pages each | assumption |
| Our price | ₹6 per invoice | business model |

Result: manual ₹45.45 per invoice vs ₹8.59 with LedgerLens (AI ₹0.26 + human time on exceptions ₹8.33), plus our ₹6 fee. The customer saves about ₹1.54 lakh and 817 staff hours a month, before counting the money the controls protect (re-billing and lost input tax credit), which the month run shows is larger than the staff saving. The saving stays positive even if every invoice became an exception.

## Run it

Python 3.9+, standard library only.

```
python3 data/make_data.py            # 19-invoice demo set; data/render_scans.py re-renders the scans
python3 data/make_month.py           # 500-invoice month, with GSTR-2B
python3 -m ledgerlens                # offline: no API calls, costs estimated
SARVAM_API_KEY=... python3 -m ledgerlens data out-live            # live Sarvam calls
SARVAM_API_KEY=... python3 -m ledgerlens data/month out-month
SARVAM_API_KEY=... python3 -m ledgerlens data/heldout out-heldout
SARVAM_API_KEY=... python3 -m ledgerlens data/scans out-scans
python3 -m ledgerlens approve out-live ASW-2211 approve "finance controller" [--gstin <supplier GSTIN>]
SARVAM_API_KEY=... python3 -m ledgerlens voice-approve out-live docs/voice/approve-2211-hi.wav "finance controller"
python3 -m ledgerlens verify out-live                            # links, anchors and signatures
python3 -m unittest discover -s tests -t .                       # 46 tests
python3 site/build.py                                            # rebuilds the GitHub Pages site in docs/
```

Output: a decision table in the terminal, `report.html` (the dashboard), `report.json`, `audit.jsonl`, `runs.jsonl` and, for scans, the Document AI text in `ocr/`.

`approve` only acts on an invoice that is waiting for a person. It refuses unknown invoices, auto-approved ones and anything already decided, and asks for the supplier GSTIN when two suppliers used the same invoice number.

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
  D & D2 --> E[Checks: 3-way match, already-billed qty, GSTIN, tax type, totals, duplicates, GSTR-2B]
  E --> F{Decide}
  F -- clean --> G[Auto-approve]
  F -- clean, high value --> H[Person approves]
  F -- exception or unsure --> I[Sarvam 105B investigator with tools]
  I --> RR[Re-read disputed line, arithmetic check]
  RR -- our misread --> R[Rules re-check the corrected invoice or suggested PO]
  I --> R
  I --> J[Supplier note, IDs masked, Sarvam Translate]
  F -- duplicate --> L[Reject]
  V[Approver speaks, Saaras] --> H
  E & F & I & H --> M[(Hash chain + HMAC-signed anchors)]
  DA & D & I & J --> N[(Rupee meter and per-invoice budget)]
```

Files: `ledgerlens/extract.py` (tiers, validators, template learning), `agent.py` (investigator, its tools and the self-check), `checks.py` and `gst.py` (three-way match, billed-quantity ledger, GSTR-2B, GSTIN, tax rules), `sarvam.py` (client, cost meter, masking, Document AI, Bulbul, Saaras), `voice.py` (approve by voice), `pipeline.py` (decisions, budget, MSME dates, signed audit log, ROI), `report.py` (dashboard), `bench/` (ablation, guard replay), `site/` (GitHub Pages builder).

## Honest notes

- All data is synthetic. Company names, GSTINs and amounts are made up (GSTINs have valid check digits on purpose, except the ones that should fail). The scans are rendered from that data and made to look like phone photos; real scans will be harder.
- The month and the scan set come from our own generator, which uses one line-item format. The held-out set is there to test that: its layouts were written by a different model, and LedgerLens was not changed for them (the one code change after its first run, the arithmetic check on re-reads, is general). It is still synthetic and small (24 invoices).
- The live month run started before the arithmetic check on re-reads existed; its 496 of 500 is reported as run, and the replay of that check over the recorded re-reads is reported separately.
- Offline mode does not call Sarvam. It uses a fixed label dictionary that covers the synthetic layouts and a scripted stand-in for the investigator, so the offline 100% in the tests proves the checks and decisions, not extraction.
- The investigator is advisory. Its summary is checked for figures that do not appear in the records; one of 114 summaries in the month was flagged this way, and the flag is shown to the approver.
- The audit signatures need the key, which stays on the machine that ran LedgerLens, so the committed `runs.jsonl` files can be checked for links and anchors by anyone and for signatures only by the key holder.
- The GSTR-2B and MSME data are synthetic too. In a real deployment GSTR-2B comes from the GST portal (through a GSP) once a month, and MSME status from the supplier's Udyam registration.
- Under-billing (billing less than received) is not flagged; it is not a payment risk.
- All ₹100 of the free Sarvam credits went on building and measuring this, and they are now used up. No money was spent.

## Plan for the prototype phase (5 to 14 Feb 2027)

1. E-invoices first: for invoices with an IRN and signed QR code (mandatory for B2B suppliers above ₹5 crore turnover), verify the signed QR and read the fields from it, at no AI cost; Document AI and the tiers handle the rest (smaller suppliers, scans, photos).
2. GSTR-2B from the portal through a GSP, and an MSME payment calendar with alerts before day 45.
3. The approval inbox as a working web app (today it is a static demo) with voice approvals, and Bulbul voice notes to suppliers who prefer them.
4. Harder scans: multi-page invoices, handwritten totals, more layouts per language.
5. Tally / Zoho Books export of approved invoices, technical document, business brief and a 3 to 5 minute video.

## License

MIT
