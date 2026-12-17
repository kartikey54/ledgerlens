# LedgerLens: invoice checks that get cheaper every month (FORGE 2027, Track 5)

**Live demo: https://kartikey54.github.io/ledgerlens/** (overview, live month dashboard, clickable approval inbox). Video (83 s): https://github.com/kartikey54/ledgerlens/releases/download/demo-2026-12-17/ledgerlens-demo.mp4. Code: https://github.com/kartikey54/ledgerlens (46 tests, all evidence in docs/). Deck attached.

A Tamil supplier sends a phone photo of an invoice. Cumin is billed at ₹455 a kilo; the purchase order says ₹420. LedgerLens reads the photo with Sarvam Document AI, matches it to the PO and the goods receipt, holds it, has Sarvam 105B check the records and explain the problem to the approver, and writes to the supplier in Tamil. About 17 seconds and ₹0.94 of AI. A clean invoice from a known supplier costs ₹0.

Run live on the Sarvam API over a synthetic 500-invoice month in 8 languages: 496 of 500 decisions correct and every miss sent to a person, not paid; 10 of 10 re-billed POs and 10 of 10 invoices missing from GSTR-2B held; ₹0.051 of AI per invoice; LLM reads falling from 44% to 0% of invoices as supplier layouts are learned. On 24 held-out invoices whose layouts were written by a different model: 24 of 24.

## 1. Problem statement

Accounts-payable teams at mid-sized Indian companies (manufacturing, FMCG, distribution; ₹100 to 1,000 crore revenue) process thousands of supplier invoices a month. For each one a person keys in the data, matches it to the purchase order and goods receipt, checks the GSTIN and the tax type, and chases the supplier when something is wrong. Invoices arrive as PDFs, scans and phone photos, often in Hindi, Tamil, Marathi or another Indian language.

The money at risk is larger than the staff time:
- **Re-billing and over-billing:** the same PO and goods receipt billed again under a new invoice number.
- **Lost input tax credit:** GST on an invoice the supplier never reported in its return (not in the buyer's GSTR-2B) cannot be claimed.
- **MSME 45-day rule:** under Income-tax Act s.43B(h), a payment to a micro or small supplier made after 45 days is not deductible that year.

Finance leaders also need to know what automation will cost per invoice before they buy it.

Target customer: the CFO or finance controller who owns AP; also CA firms and finance BPOs that run AP for many clients.

## 2. Proposed solution

1. **Read** with the cheapest step that works: rules for known English layouts (free), a template learned for that supplier (free), Sarvam 105B with structured output for new layouts and Indian languages. Scans and photos go through Sarvam Document AI first.
2. **Check:** three-way match; quantities already billed against the same PO; GSTIN check digit; CGST+SGST vs IGST by state; totals; duplicates; GSTR-2B. Each MSME invoice gets its pay-by date.
3. **Decide:** auto-approve clean invoices; a person approves anything above ₹2 lakh; hold exceptions; send unsure reads to review; reject duplicates.
4. **Investigate, and check itself first:** Sarvam 105B gets eight read-only tools over the company's records. Before it blames a supplier for a wrong rate or total, it re-reads the disputed line from the original document. If our reading was wrong and the arithmetic backs the re-read, the corrected invoice is re-checked by the rules and the cause is recorded as our misread, so no supplier is asked to fix our mistake. It can recommend; it cannot approve or pay.
5. **Talk to the supplier in their language** with Sarvam Translate, PO numbers, GSTINs and amounts masked so they are never changed.
6. **Approve by voice:** an approver says "invoice 2211 approved" in Hindi; Saaras transcribes it; plain rules accept it only if it matches exactly one invoice waiting for a person.
7. **Prove it:** every decision, tool call and approval sits on one SHA-256 hash chain whose run heads are signed (HMAC) with a key kept away from the logs; every AI call is metered in rupees.

Why not OCR plus an LLM on every invoice? OCR tools stop at data entry. An LLM on everything costs more each month, not less, does not check its own reading, and has no deterministic money controls. LedgerLens gets cheaper as suppliers repeat, runs the GST and billing controls as rules on every invoice, and shows a measured rupee cost on every decision.

## 3. Technology approach

| Sarvam capability | Use in LedgerLens | Status | Measured (live) |
|---|---|---|---|
| Sarvam 105B, structured output | New layouts and Indian-language invoices; reasoning off first, on only when validators fail | Live | about ₹0.01, 1.8 s per read |
| Sarvam 105B, tool calling | Investigates exceptions with 8 tools, including the self-check re-read | Live | about ₹0.09, 11 s per exception |
| Document AI (Parse) | Scans and phone photos in all 8 languages | Live | ₹0.50 a page, 5.2 s |
| Sarvam Translate | Supplier notes, IDs masked, repeat notes cached | Live | about ₹0.40 a new note |
| Saaras | Approve by voice in Hindi | Live | ₹0.03, 2.1 s |
| Bulbul | Made the approval clip; voice notes to suppliers next | Live (clip) | ₹0.12 |
| Prompt caching | Session affinity, fixed system prompts | Live | 76% of prompt tokens cached |

Everything that does not need a model is plain Python (standard library, no GPU): GSTIN check digit, tax rules, matching, the billed-quantity ledger, GSTR-2B, decisions, budgets and the audit chain. Model output is never trusted raw: numbers are coerced (₹ signs, Indian digit grouping, Indian-script digits), validators check the arithmetic, a failed read is retried once with reasoning on, and any bad reply sends that invoice to a person without stopping the batch.

## 4. Resource efficiency (live Sarvam API, 16 and 17 Dec 2026, synthetic data)

- **500-invoice month:** 496 of 500 decisions, 3,499 of 3,500 fields. ₹25.72 of AI in all (₹0.051 per invoice): translation ₹15.08, investigator ₹9.88 for 114 exceptions, reading ₹0.47. Rules and templates under 5 ms; LLM read 1.8 s avg, 3.3 s p95.
- **Held-out set** (24 invoices written by a different model, 8 languages, unseen layouts): 24 of 24 decisions, 168 of 168 fields, ₹0.13 per invoice.
- **Scans** (16 phone photos, hard scans and stamped pages, 2 per language): 16 of 16 decisions, 111 of 112 fields, ₹0.74 per invoice (Document AI is ₹0.50 of it).
- **Tiers vs a model on every invoice:** reading costs ₹0.0009 per invoice with the tiers, ₹0.012 with 105B on everything, ₹0.51 with Document AI plus 105B on everything; 0.18 s vs 1.8 s vs 6.8 s average.
- **Cost story:** ₹0 for a clean known invoice; about ₹0.1 to ₹0.5 for an exception; ₹0.051 average in the text-only month; about ₹0.26 projected with 30% scans. Each invoice also has a hard rupee budget (₹1.50) with logged fallbacks.

The 4 misses in the month all went to human review. One was a misread; three came from the investigator's re-read, which led to the rule that a re-read overrides a reading only when the arithmetic backs it. Replaying the recorded re-reads through that rule turns those three into correct holds.

## 5. Business case

- Buyer: CFO or finance controller; CA firms and finance BPOs.
- Pricing: ₹6 per processed invoice, with a monthly minimum; volume tiers for BPOs.
- ROI at 5,000 invoices a month: manual ₹45.45 per invoice (12 minutes; APQC's median is about 11 minutes and the lower quartile about 18) vs ₹8.59 with LedgerLens plus the ₹6 fee. The customer saves about ₹1.54 lakh and 817 staff hours a month, before the money the controls protect: in the synthetic month, ₹20 lakh of re-billing and ₹1.59 lakh of input tax credit were held.
- Unit economics: projected AI cost is about 4% of the price.

## 6. Build plan

- Done (Dec 2026): tiers with template learning; Document AI; investigator with tool calling and self-check; billed-quantity ledger, GSTR-2B and MSME dates; masked, cached translation; approve by voice; signed audit chain; live month, held-out and scan benchmarks; static demo site; 46 tests.
- 5 to 8 Feb: e-invoices first (verify the signed QR and IRN, read fields from it at no AI cost); GSTR-2B from the portal through a GSP.
- 9 to 11 Feb: the approval inbox as a working web app with voice approvals; Bulbul voice notes to suppliers; MSME payment calendar with alerts.
- 12 to 14 Feb: harder scans (multi-page, handwritten totals); Tally / Zoho Books export; technical document, business brief and a 3 to 5 minute video.

Built by Kartikey Sharma (solo): 8+ years in infrastructure and platform leadership; led technology at a US$10M+ revenue company; cut US$70K a month of cloud cost. All data in the demo is synthetic.
