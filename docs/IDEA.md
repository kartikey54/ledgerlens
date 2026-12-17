# LedgerLens: a cost-aware accounts-payable agent (FORGE 2027, Track 5)

Working proof of concept: https://github.com/kartikey54/ledgerlens (live-tested against the Sarvam API on 16 Dec 2026). Deck: docs/deck/LedgerLens-FORGE2027-deck.pdf

## 1. Problem statement

Accounts-payable teams at mid-sized Indian companies (manufacturing, FMCG, distribution; ₹100 to 1,000 crore revenue) process thousands of supplier invoices a month. For each one a person keys in the data, matches it to the purchase order and the warehouse goods receipt, checks the supplier's GSTIN and whether CGST+SGST or IGST applies, checks the totals, and chases the supplier when something is wrong. Layouts differ by supplier and many invoices arrive in Hindi or another Indian language.

Most of this is checking, not judgement, and it is slow. Mistakes are expensive: paying for goods that never arrived, duplicate payments, and wrong GST that puts input tax credit at risk. AI tools that send every invoice to an LLM make the running cost hard to predict, so finance leaders struggle to prove ROI.

Target customer: the CFO or finance controller who owns AP, and CA firms and finance BPOs that run AP for many clients.

## 2. Proposed solution

LedgerLens is an agent that runs the whole AP check, end to end, and only spends on AI when cheaper steps cannot do the job:

1. Read the invoice with the cheapest reader that works: rules for known English layouts (free), then a template learned for that supplier (free), then Sarvam 105B for new layouts and Indian-language invoices. After one LLM read, LedgerLens learns the supplier's labels, so its next invoice is free again.
2. Check: three-way match (PO, goods receipt, invoice, with a 1% price tolerance), GSTIN check digit, tax type by state, totals, duplicates.
3. Decide: auto-approve clean invoices; send high-value invoices (above ₹2 lakh) to a human for approval; hold exceptions; send low-confidence reads to human review; reject duplicates.
4. Explain: draft the vendor query for held invoices and translate it into the supplier's language with Sarvam Translate.
5. Prove: every decision goes into a SHA-256 hash-chained audit log with the document hash and extracted fields, and every AI call is metered in rupees.

## 3. Technology approach

- Sarvam 105B (chat completions, JSON output) for extraction of unseen layouts and Indian-language invoices. Live now.
- Sarvam Translate for vendor queries in the supplier's language. Live now.
- Sarvam Document AI (Parse API) for scanned and photographed invoices. Prototype phase.
- Deterministic Python for everything that does not need a model: GSTIN mod-36 check digit, tax rules, matching, decisions, audit chain. Standard library only, one small container, no GPU.
- Human-in-the-loop for high-value, low-confidence and exception invoices; each human approval or rejection is logged on the same audit chain. 13 unit tests, including ground truth for all 11 demo decisions, tamper detection, and API failure falling back to human review.

## 4. Resource efficiency (measured on the live Sarvam API, 11 synthetic invoices)

- 11 of 11 decisions matched the ground truth. 3 of 11 invoices needed an LLM call; 8 were read by rules or learned templates at ₹0 in under 1 ms.
- Sarvam 105B extraction: about 270 to 310 input and 250 to 300 output tokens per call, ₹0.007 to ₹0.011, 1.4 to 2.7 s.
- Translating one vendor query to Hindi: about ₹0.39 and 2 s.
- Total AI cost for the run: ₹0.41. Compute: a single small CPU container; no GPU.
- Where the money goes: the LLM is cheap (about ₹0.01 even if every invoice used it). The real drivers are Document AI for scans (₹0.50 a page) and translation, so both run only when needed: Document AI only when there is no text layer, translation only for held invoices from non-English suppliers. Projected AI cost at a production mix (30% scanned, 1.5 pages; 20% held, 30% of those non-English): about ₹0.25 per invoice.
- The tiers also keep reads instant, keep working when the API is slow or down (a failed call sends the invoice to a human), and keep most decisions deterministic for audit.
- Prices used: Sarvam's published rates (105B ₹10 in / ₹25 out per million tokens, ₹0.25 cached input; Translate ₹2 per 1,000 characters; Document AI ₹0.50 per page).

## 5. Business case

- Buyer: CFO or finance controller; CA firms and finance BPOs.
- Pricing: ₹6 per processed invoice, with a monthly minimum; volume tiers for BPOs.
- ROI at 5,000 invoices a month (assumptions, editable in one file: 12 minutes manual per invoice, ₹40,000 a month AP executive, 20% of invoices held at 10 minutes each, 10% high-value approvals at 2 minutes): manual ₹2,27,273 a month; with LedgerLens ₹41,667 of human time + about ₹1,250 of AI + ₹30,000 fee. The customer saves about ₹1,54,000 and 817 staff hours a month, and still saves money even if every invoice became an exception.
- Unit economics: projected AI cost is about 4% of our ₹6 price per invoice.
- Why better than today: generic OCR tools stop at data entry, and LLM-first tools make the per-invoice bill hard to predict. LedgerLens completes the whole check, puts a measured rupee cost and an audit row on every decision, and writes to suppliers in their own language.

## 6. Build plan (prototype phase, 5 to 14 Feb 2027)

- Done: core agent, three tiers, checks, decisions, audit log, cost meter, live Sarvam 105B and Translate calls, 11 tests.
- 5 to 7 Feb: Sarvam Document AI for scanned invoices in English, Hindi and Tamil; field confidence and source line for every value.
- 8 to 9 Feb: approval inbox web page with the audit trail; mask IDs before translation; prompt caching.
- 10 to 11 Feb: 500-invoice synthetic month; cost, latency and accuracy dashboard per tier.
- 12 to 13 Feb: hosted demo, Tally / Zoho Books export, technical documentation, business brief.
- 14 Feb: 3 to 5 minute demo video and submission.

Built by Kartikey Sharma (solo): 8+ years in infrastructure and platform leadership; led technology at a US$10M+ revenue company; cut US$70K a month of cloud cost. All data in the demo is synthetic.
