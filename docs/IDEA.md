# LedgerLens: a cost-aware accounts-payable agent on Sarvam AI (FORGE 2027, Track 5)

A Tamil supplier sends a phone photo of an invoice. Cumin is billed at ₹455 a kilo; the purchase order says ₹420. LedgerLens reads the photo with Sarvam Document AI, matches it to the PO and the goods receipt, holds it, has Sarvam 105B check the records and explain the problem to the approver, and writes to the supplier in Tamil. About 17 seconds and ₹0.94 of AI. A clean invoice from a known supplier costs ₹0.

Measured on the live Sarvam API over a synthetic 500-invoice month in 8 languages: 497 of 500 decisions correct, every exception caught, ₹0.035 of AI per invoice, and LLM reads falling from 42% to 2% of invoices as supplier layouts are learned.

Working code: https://github.com/kartikey54/ledgerlens (33 tests, all evidence in docs/). Deck attached.

## 1. Problem statement

Accounts-payable teams at mid-sized Indian companies (manufacturing, FMCG, distribution; ₹100 to 1,000 crore revenue) process thousands of supplier invoices a month. For each one a person keys in the data, matches it to the purchase order and the goods receipt, checks the supplier's GSTIN and whether CGST+SGST or IGST applies, checks the totals, and chases the supplier when something is wrong. Invoices arrive as PDFs, scans and phone photos, in every layout, often in Hindi, Tamil, Marathi or another Indian language.

Most of this is checking, not judgement, and mistakes are expensive: paying for goods that never arrived, duplicate payments, and wrong GST that puts input tax credit at risk. Finance leaders also need to know what automation will cost per invoice before they buy it.

Target customer: the CFO or finance controller who owns AP; also CA firms and finance BPOs that run AP for many clients.

## 2. Proposed solution

LedgerLens runs the whole AP check end to end and spends on AI only where cheaper steps cannot do the job:

1. Read: rules for known English layouts (free); a template learned for that supplier (free); Sarvam 105B with structured output for new layouts and Indian languages, after which the supplier's labels are learned. Scans and photos go through Sarvam Document AI first.
2. Check: three-way match (PO, goods receipt, invoice), GSTIN check digit, tax type by state, totals, duplicates.
3. Decide: auto-approve clean invoices; a person approves anything above ₹2 lakh; hold exceptions; send unsure reads to review; reject duplicates.
4. Investigate: for each exception, Sarvam 105B uses six read-only tools (PO, goods receipt, open POs for the supplier, GSTIN check, expected tax, earlier invoices) and writes a short explanation for the approver. For a missing PO number it finds the matching PO, and the rules re-check that match. It can recommend; it cannot approve or pay.
5. Talk to the supplier in their language: Sarvam Translate, with PO numbers, GSTINs and amounts masked so they are never transliterated.
6. Prove: every decision, tool call and human approval sits on one SHA-256 hash chain, anchored per run; every AI call is metered in rupees.

## 3. Technology approach

| Sarvam capability | Use in LedgerLens | Status | Measured |
|---|---|---|---|
| Sarvam 105B, structured output | Reads new layouts and Indian-language invoices; reasoning off first, on only when validators reject the read | Live | ₹0.006 to ₹0.008, 1.5 s per read |
| Sarvam 105B, tool calling | Investigates held invoices | Live | about ₹0.08, 9 s per exception |
| Document AI (Parse) | Scanned PDFs and phone photos (English, Hindi, Tamil) | Live | ₹0.50 a page, about 5 s |
| Sarvam Translate | Supplier notes in 7 Indian languages, IDs masked, repeat notes cached | Live | about ₹0.37 a new note |
| Prompt caching | Session affinity and fixed system prompts | Live | 73% of prompt tokens cached |
| Bulbul and Saaras | Voice notes to suppliers; approve by voice in Hindi | Prototype phase | |

Why Sarvam: Indian-language invoices and supplier conversations are the job, not an extra; rupee pricing is low enough to meter per invoice; and finance data staying with an Indian provider makes DPDP conversations simpler.

Everything that does not need a model is plain Python (standard library only, one small container, no GPU): GSTIN mod-36 check digit, tax rules, matching, decisions, budgets, audit chain. Model output is never trusted raw: numbers are coerced (₹ signs, Indian digit grouping, Indian-script digits, nulls), validators check line items and tax arithmetic, a failed read is retried once with reasoning on and merged with the first, and one bad reply sends that invoice to a person without stopping the batch.

## 4. Resource efficiency (live Sarvam API, 16 Dec 2026, synthetic data)

500-invoice month, 38 suppliers, English and 7 Indian languages, errors injected at known rates:
- 497 of 500 decisions correct; 83 of 83 holds, 10 of 10 reviews and 40 of 40 high-value approvals caught; 3,499 of 3,500 fields correct.
- 51 of 500 invoices needed an LLM read. Per block of 50 invoices the LLM share fell 42%, 18%, 8% ... 2% as supplier layouts were learned.
- Total AI ₹17.67 (₹0.035 per invoice): translation ₹9.32 (18 of 43 notes reused from cache at ₹0), investigator ₹7.93 for 95 exceptions, reading ₹0.43.
- Latency: rules and templates under 5 ms; LLM read 1.7 s avg, 1.9 s p95; investigator 9 s avg.
- The 3 misses were all safe-side except one (an exact re-send of an invoice still waiting for review was auto-approved). Fixed: exact copies of any earlier document are now rejected; validators check tax arithmetic; failed reads are retried and merged. A live re-run of the first 80 invoices, which contain all three cases: 80 of 80.

15-invoice demo set including a scanned PDF and Hindi and Tamil phone photos: 15 of 15 decisions and 105 of 105 fields, ₹3.91 in all.

Cost control: each invoice has a rupee budget (₹1.50). Document AI runs only for scans, the investigator only for exceptions, translation only for non-English suppliers; if the budget is spent the agent falls back and logs it. Projected AI at a production mix (30% scans, 20% exceptions): about ₹0.26 per invoice.

## 5. Business case

- Buyer: CFO or finance controller; CA firms and finance BPOs.
- Pricing: ₹6 per processed invoice, with a monthly minimum; volume tiers for BPOs.
- ROI at 5,000 invoices a month (assumptions, editable in one file: 12 minutes manual per invoice, ₹40,000 a month AP executive, 20% exceptions at 10 minutes, 10% approvals at 2 minutes): manual ₹2,27,273 a month; with LedgerLens about ₹41,667 of human time, ₹1,300 of AI and a ₹30,000 fee. The customer saves about ₹1.54 lakh and 817 staff hours a month, and still saves if every invoice became an exception.
- Unit economics: projected AI cost is about 4% of the price.
- Why better: OCR tools stop at data entry, and LLM-on-every-invoice tools make the bill hard to predict. LedgerLens completes the check, explains exceptions from the company's own records, writes to suppliers in their language, and puts a measured rupee cost and an audit row on every decision.

## 6. Build plan

- Done (Dec 2026): tiers with template learning, Document AI for scans, investigator with tool calling, masked and cached translation in 7 languages, per-invoice budgets, anchored audit chain, guarded human approvals, 500-invoice live benchmark, 33 tests.
- 5 to 8 Feb: approval inbox web page with findings and audit trail; hosted demo.
- 9 to 10 Feb: Bulbul voice notes to suppliers; approve by voice with Saaras.
- 11 to 12 Feb: harder scans (multi-page, handwritten totals, more layouts per language); Tally / Zoho Books export.
- 13 to 14 Feb: technical document, business brief, 3 to 5 minute demo video, submission.

Built by Kartikey Sharma (solo): 8+ years in infrastructure and platform leadership; led technology at a US$10M+ revenue company; cut US$70K a month of cloud cost. All data in the demo is synthetic.
