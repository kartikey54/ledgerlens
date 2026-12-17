import hashlib
import json
import os
import shutil
import tempfile
import unittest

from ledgerlens import gst
from ledgerlens.agent import Records, investigate
from ledgerlens.extract import (Extractor, RULE_LABELS, coerce, confidence, parse_with_labels, to_num,
                                validate)
from ledgerlens.pipeline import (AuditLog, audit_key, language, pending_state, record_human_decision, roi, run,
                                 vendor_note, verify_chain)
from ledgerlens.sarvam import Sarvam, llm_cost, mask, parse_json_object, unmask

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(HERE, "data")
# tests sign anchors with a throwaway key, never the user's ~/.ledgerlens key
_KEYDIR = tempfile.mkdtemp()
os.environ["LEDGERLENS_AUDIT_KEY_FILE"] = os.path.join(_KEYDIR, "audit.key")
os.environ.pop("LEDGERLENS_AUDIT_KEY", None)


def _readf(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def _writef(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


class GstTests(unittest.TestCase):
    def test_check_digit_roundtrip(self):
        g = gst.make_gstin("27", "AABCE1234F")
        self.assertEqual(gst.validate_gstin(g), (True, "ok"))
        bad = g[:14] + ("0" if g[14] != "0" else "1")
        self.assertFalse(gst.validate_gstin(bad)[0])

    def test_known_public_format_rejects_garbage(self):
        self.assertFalse(gst.validate_gstin("27ABC")[0])
        self.assertFalse(gst.validate_gstin("99AABCE1234F1Z5")[0])

    def test_tax_type(self):
        self.assertEqual(gst.expected_tax_type("27X", "27Y"), "CGST+SGST")
        self.assertEqual(gst.expected_tax_type("33X", "27Y"), "IGST")


class CostTests(unittest.TestCase):
    def test_llm_cost_uses_published_rates(self):
        # 1M input + 1M output on sarvam-105b = INR 10 + 25
        self.assertAlmostEqual(llm_cost(1_000_000, 1_000_000), 35.0)
        # cached input is billed at INR 0.25 per 1M
        self.assertAlmostEqual(llm_cost(1_000_000, 0, cached_tokens=1_000_000), 0.25)


class PipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = tempfile.mkdtemp()
        cls.rows, cls.head = run(DATA, cls.out, Sarvam(offline=True))
        cls.expected = json.loads(_readf(os.path.join(DATA, "expected.json")))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out)

    def row(self, prefix):
        return next(r for r in self.rows if r["file"].startswith(prefix))

    def test_every_decision_and_tier_matches_ground_truth(self):
        got = {r["file"]: [r["action"], r["tier"]] for r in self.rows}
        self.assertEqual(got, {k: list(v) for k, v in self.expected.items()})

    def test_free_tiers_cost_nothing(self):
        for r in self.rows:
            if r["tier"] in ("rules", "template") and r["action"] == "auto_approve" and r["source"] == "text":
                self.assertEqual(r["ai_inr"], 0)

    def test_template_learned_after_first_llm_call(self):
        tiers = [r["tier"] for r in self.rows if r["file"].startswith(("06", "07"))]
        self.assertEqual(tiers, ["sarvam-105b", "template"])

    def test_notes_go_out_in_the_suppliers_language(self):
        self.assertIn("hi-IN", self.row("09")["vendor_note"])
        self.assertIn("ta-IN", self.row("12")["vendor_note"])
        self.assertIn("gu-IN", self.row("10")["vendor_note"])
        self.assertNotIn("translation", self.row("02")["vendor_note"])   # English supplier

    def test_scans_go_through_document_ai(self):
        for p in ("13", "14", "15"):
            r = self.row(p)
            self.assertEqual(r["source"], "scan")
            self.assertEqual(r["doc_pages"], 1)
            self.assertIn("doc-parse", r["ai_by_api"])

    def test_held_invoices_are_investigated_with_tools(self):
        for r in self.rows:
            if r["action"] in ("hold", "human_review"):
                self.assertTrue(r["finding"]["tools_used"])
        self.assertIn("agent_tool_call", _readf(os.path.join(self.out, "audit.jsonl")))

    def test_missing_po_is_matched_and_rechecked_by_rules(self):
        f = self.row("11")["finding"]
        self.assertEqual(f["suggested_po"], "PO-4411")
        self.assertEqual(f["verified"], "matches PO-4411 cleanly")

    def test_audit_chain_detects_tampering(self):
        path = os.path.join(self.out, "audit.jsonl")
        self.assertEqual(verify_chain(path, os.path.join(self.out, "runs.jsonl")), (True, 0))
        lines = _readf(path).splitlines()
        i = next(n for n, l in enumerate(lines) if "\"hold\"" in l and "invoice_decided" in l)
        lines[i] = lines[i].replace("\"hold\"", "\"auto_approve\"")
        tampered = os.path.join(self.out, "tampered.jsonl")
        _writef(tampered, "\n".join(lines) + "\n")
        self.assertFalse(verify_chain(tampered)[0])

    def test_truncated_log_fails_against_anchor(self):
        d = tempfile.mkdtemp()
        try:
            run(DATA, d, Sarvam(offline=True))
            path = os.path.join(d, "audit.jsonl")
            lines = _readf(path).splitlines()
            _writef(path, "\n".join(lines[:-3]) + "\n")
            self.assertTrue(verify_chain(path)[0])                                  # chain alone looks fine
            self.assertFalse(verify_chain(path, os.path.join(d, "runs.jsonl"))[0])  # anchor catches it
        finally:
            shutil.rmtree(d)

    def test_runs_append_to_one_chain(self):
        d = tempfile.mkdtemp()
        try:
            run(DATA, d, Sarvam(offline=True))
            run(DATA, d, Sarvam(offline=True))
            text = _readf(os.path.join(d, "audit.jsonl"))
            self.assertEqual(text.count("\"run_start\""), 2)
            self.assertEqual(verify_chain(os.path.join(d, "audit.jsonl"), os.path.join(d, "runs.jsonl")), (True, 0))
        finally:
            shutil.rmtree(d)

    def test_human_decision_only_for_invoices_waiting_for_a_person(self):
        path = os.path.join(self.out, "audit2.jsonl")
        shutil.copy(os.path.join(self.out, "audit.jsonl"), path)
        self.assertEqual(pending_state(path, "ASW-2211"), "needs_approval")
        head = record_human_decision(path, "ASW-2211", "approve", "finance controller")
        self.assertEqual(verify_chain(path), (True, 0))
        self.assertNotEqual(head, self.head)
        with self.assertRaises(ValueError):          # already decided
            record_human_decision(path, "ASW-2211", "approve", "finance controller")
        with self.assertRaises(ValueError):          # unknown invoice
            record_human_decision(path, "NO-SUCH-1", "approve", "finance controller")
        with self.assertRaises(ValueError):          # auto-approved, nobody needs to act
            record_human_decision(path, "KST-0931", "reject", "finance controller")

    def test_rebilling_the_same_po_is_held(self):
        r = self.row("16-")
        self.assertEqual(r["action"], "hold")
        self.assertTrue(any("already billed 120 on DIS/7781" in i for i in r["issues"]))

    def test_split_billing_within_the_po_passes(self):
        self.assertEqual(self.row("17-")["action"], "auto_approve")
        self.assertEqual(self.row("18-")["action"], "auto_approve")

    def test_invoice_missing_from_gstr2b_is_held_with_a_gst_return_note(self):
        r = self.row("19-")
        self.assertEqual(r["issues"], ["not in the supplier's GSTR-2B filing: input tax credit of 11160.00 at risk"])
        self.assertIn("GSTR-1", vendor_note({"invoice_no": "X"}, r["issues"]))

    def test_msme_suppliers_get_a_45_day_pay_by_date(self):
        self.assertEqual(self.row("19-")["msme_pay_by"], "2027-01-09")      # 25 Nov + 45 days
        self.assertIsNone(self.row("01-")["msme_pay_by"])                    # not an MSME

    def test_signed_anchors_catch_a_rewritten_log(self):
        d = tempfile.mkdtemp()
        try:
            run(DATA, d, Sarvam(offline=True))
            path, anchors = os.path.join(d, "audit.jsonl"), os.path.join(d, "runs.jsonl")
            key = audit_key()
            self.assertEqual(verify_chain(path, anchors, key), (True, 0))
            # an attacker edits a decision, re-hashes the whole chain and rewrites the anchor
            rows = [json.loads(l) for l in _readf(path).splitlines()]
            prev, out = "0" * 64, []
            for r in rows:
                if r.get("file", "").startswith("02-"):
                    r["action"] = "auto_approve"
                r["prev"] = prev
                line = json.dumps(r, ensure_ascii=False, sort_keys=True, default=str)
                prev = hashlib.sha256(line.encode()).hexdigest()
                out.append(line)
            _writef(path, "\n".join(out) + "\n")
            a = json.loads(_readf(anchors).splitlines()[0])
            a["head"] = prev
            _writef(anchors, json.dumps(a) + "\n")
            self.assertEqual(verify_chain(path, anchors), (True, 0))           # unsigned check is fooled
            self.assertEqual(verify_chain(path, anchors, key), (False, -2))    # the signature is not
        finally:
            shutil.rmtree(d)

    def test_same_invoice_number_from_two_suppliers_needs_the_gstin(self):
        d = tempfile.mkdtemp()
        try:
            path = os.path.join(d, "audit.jsonl")
            log = AuditLog(path)
            for g in ("27AAAAA0000A1Z5", "33BBBBB1111B1Z5"):
                log.write({"event": "invoice_decided", "invoice_no": "INV-1", "supplier_gstin": g, "action": "hold"})
            with self.assertRaises(ValueError):
                pending_state(path, "INV-1")
            record_human_decision(path, "INV-1", "approve", "controller", supplier_gstin="33BBBBB1111B1Z5")
            self.assertEqual(pending_state(path, "INV-1", "33BBBBB1111B1Z5"), "decided:approve")
            self.assertEqual(pending_state(path, "INV-1", "27AAAAA0000A1Z5"), "hold")
        finally:
            shutil.rmtree(d)

    def test_failed_llm_call_goes_to_human_review(self):
        class Down(Sarvam):
            def _post(self, path, body):
                raise OSError("network down")
        out = tempfile.mkdtemp()
        try:
            rows, _ = run(DATA, out, Down(api_key="x", offline=False))
            self.assertEqual(next(r for r in rows if r["file"].startswith("06"))["action"], "human_review")
        finally:
            shutil.rmtree(out)

    def test_bad_model_replies_never_crash_the_batch(self):
        replies = [{"supplier_gstin": "29AAHCD2093L1Z8", "po_no": "PO-4430", "invoice_no": "X",
                    "taxable_value": None, "total": "42,480.00", "items": [{"sku": "SKU-BRG6", "qty": "5"}]},
                   {"po_no": "PO-4440", "taxable_value": "₹ 2,08,000.00", "total": "२४५४४०", "items": "oops"},
                   "not even a dict", None]

        class Weird(Sarvam):
            def chat_json(self, *a, **k):
                return replies.pop(0) if replies else {}

            def chat_tools(self, *a, **k):
                return {"content": "not json at all"}
        out = tempfile.mkdtemp()
        try:
            rows, _ = run(DATA, out, Weird(api_key="x", offline=False))
            self.assertEqual(len(rows), 19)
            for r in rows:
                if r["tier"] == "sarvam-105b":
                    self.assertEqual(r["action"], "human_review")
        finally:
            shutil.rmtree(out)

    def test_one_broken_invoice_does_not_stop_the_run(self):
        d = tempfile.mkdtemp()
        try:
            shutil.copytree(DATA, os.path.join(d, "data"))
            with open(os.path.join(d, "data", "invoices", "00-broken.pdf"), "wb") as f:
                f.write(b"%PDF-garbage")
            os.remove(os.path.join(d, "data", "inbox.json"))
            rows, _ = run(os.path.join(d, "data"), os.path.join(d, "out"), Sarvam(offline=True))
            self.assertEqual(len(rows), 20)
            self.assertEqual(rows[0]["action"], "human_review")
        finally:
            shutil.rmtree(d)

    def test_resent_copy_of_an_invoice_waiting_for_review_is_rejected(self):
        d = tempfile.mkdtemp()
        try:
            shutil.copytree(DATA, os.path.join(d, "data"))
            inv = os.path.join(d, "data", "invoices")
            shutil.copy(os.path.join(inv, "11-ganesh-no-po.txt"), os.path.join(inv, "20-ganesh-no-po-again.txt"))
            rows, _ = run(os.path.join(d, "data"), os.path.join(d, "out"), Sarvam(offline=True))
            self.assertEqual(rows[-1]["action"], "reject")
            self.assertIn("same document as 11-ganesh-no-po.txt", rows[-1]["issues"][0])
        finally:
            shutil.rmtree(d)

    def test_budget_gate_skips_paid_steps(self):
        out = tempfile.mkdtemp()
        try:
            rows, _ = run(DATA, out, Sarvam(offline=True), budget_inr=0.05)
            r = next(r for r in rows if r["file"].startswith("12"))
            self.assertIn("translate", r["budget_skipped"])
            self.assertNotIn("translation", r["vendor_note"])   # English note sent instead
            self.assertLessEqual(r["ai_inr"], 0.05)
        finally:
            shutil.rmtree(out)

    def test_roi_is_positive_and_honest_about_inputs(self):
        r = roi(self.rows)
        self.assertGreater(r["monthly_saving_inr"], 0)
        self.assertIn("exception_rate", r["assumptions"])
        self.assertLess(r["ai_inr_per_invoice"], 1.0)


class ExtractTests(unittest.TestCase):
    def test_low_confidence_when_lines_do_not_add_up(self):
        text = "Invoice No: 1\nPO No: PO-1\nSupplier GSTIN: X\nSKU-A | a | 2 | 10\nTaxable Value: 25\nTotal: 25\n"
        self.assertLess(confidence(parse_with_labels(text, RULE_LABELS)), 0.99)

    def test_numbers_are_coerced(self):
        self.assertEqual(to_num("₹ 1,23,456.50"), 123456.5)
        self.assertEqual(to_num("Rs. 5"), 5.0)
        self.assertEqual(to_num("१२३४.५"), 1234.5)        # Devanagari digits
        self.assertEqual(to_num("௧௦௦"), 100.0)             # Tamil digits
        self.assertIsNone(to_num(None))
        self.assertIsNone(to_num(True))
        inv = coerce({"taxable_value": "1,000.00", "total": None, "items": [{"sku": "SKU-A", "qty": "2", "rate": "500"}]})
        self.assertEqual(inv["taxable_value"], 1000.0)
        self.assertIsNone(inv["total"])
        self.assertEqual(inv["items"][0]["qty"], 2.0)
        self.assertIn("total is missing", validate(inv))

    def test_document_ai_html_tables_are_read(self):
        md = ("## TAX INVOICE\n\nSupplier GSTIN: 27AAKCS4821M1ZW\n\nInvoice No: A-1\n\nPO No: PO-1\n\n"
              "<table><tr><td>SKU</td><td>Description</td><td>Qty</td><td>Rate</td></tr>"
              "<tr><td>SKU-CB16</td><td>Box</td><td>300</td><td>31.00</td></tr></table>\n\n"
              "Taxable Value: 9300.00\n\nTotal: 10974.00\n")
        inv = parse_with_labels(md, RULE_LABELS)
        self.assertEqual(inv["items"], [{"sku": "SKU-CB16", "desc": "Box", "qty": 300.0, "rate": 31.0}])
        self.assertEqual(confidence(inv), 1.0)

    def test_retry_with_reasoning_only_when_validators_fail(self):
        calls = []

        class Fake(Sarvam):
            def chat_json(self, system, user, offline_fn, schema=None, effort="none", **k):
                calls.append(effort)
                if effort == "none":   # first read drops a line item
                    return {"supplier_gstin": "29AAHCD2093L1Z8", "invoice_no": "B-1", "po_no": "PO-4430",
                            "taxable_value": 36000, "total": 42480, "items": [{"sku": "SKU-BRG6", "qty": 120, "rate": 145}]}
                return {"supplier_gstin": "29AAHCD2093L1Z8", "invoice_no": "B-1", "po_no": "PO-4430",
                        "taxable_value": 36000, "total": 42480, "igst": 6480,
                        "items": [{"sku": "SKU-BRG6", "qty": 120, "rate": 145}, {"sku": "SKU-BLT8", "qty": 60, "rate": 310}]}
        ex = Extractor(Fake(api_key="x", offline=False), "27AABCE1234F1Z5")
        inv, tier, conf, info = ex.extract(_readf(os.path.join(DATA, "invoices", "06-deccan-new-layout.txt")))
        self.assertEqual(calls, ["none", "medium"])
        self.assertEqual(conf, 1.0)
        self.assertEqual(len(info["llm_attempts"]), 2)


    def test_two_readings_are_merged_when_each_misses_a_field(self):
        base = {"supplier_gstin": "29AAHCD2093L1Z8", "invoice_no": "B-1", "po_no": "PO-4430",
                "taxable_value": 36000, "total": 42480,
                "items": [{"sku": "SKU-BRG6", "qty": 120, "rate": 145}, {"sku": "SKU-BLT8", "qty": 60, "rate": 310}]}

        class Fake(Sarvam):
            def chat_json(self, system, user, offline_fn, schema=None, effort="none", **k):
                # first reading misses the total, second misses the IGST line
                return dict(base, igst=6480, total=None) if effort == "none" else dict(base, igst=None)
        ex = Extractor(Fake(api_key="x", offline=False), "27AABCE1234F1Z5")
        inv, tier, conf, info = ex.extract("Vendor: x\n")
        self.assertEqual((inv["igst"], inv["total"]), (6480, 42480))


class LanguageTests(unittest.TestCase):
    def test_script_detection(self):
        self.assertEqual(language("कुल राशि: 100 रुपये"), "hi-IN")
        self.assertEqual(language("மொத்தத் தொகை: 100"), "ta-IN")
        self.assertEqual(language("Total: 100"), "en-IN")

    def test_ids_and_amounts_survive_translation(self):
        note = "Dear X, invoice KST-0957 against purchase order PO-4422 is on hold: SKU-COR1 billed quantity 220, total 1,14,180.00 (+8.3%)."
        masked, vals = mask(note, ("X", "KST-0957"))
        for v in ("PO-4422", "SKU-COR1", "220", "1,14,180.00", "+8.3%"):
            self.assertNotIn(v, masked)
            self.assertIn(v, vals)
        self.assertEqual(unmask(masked, vals), note)

    def test_same_kind_of_note_is_translated_once(self):
        s = Sarvam(offline=True)
        s.translate("Dear A, invoice I-1 against purchase order PO-1 is on hold: total 100.00.", "ta-IN", keep=("A", "I-1"))
        out = s.translate("Dear B, invoice I-2 against purchase order PO-2 is on hold: total 250.00.", "ta-IN", keep=("B", "I-2"))
        self.assertTrue(s.calls[-1].get("cache_hit"))
        self.assertEqual(s.calls[-1]["inr"], 0.0)
        self.assertIn("PO-2", out)
        self.assertIn("250.00", out)

    def test_json_in_fences_or_with_trailing_text(self):
        self.assertEqual(parse_json_object('```json\n{"a": 1}\n```'), {"a": 1})
        self.assertEqual(parse_json_object('Here you go {"a": {"b": 2}} thanks'), {"a": {"b": 2}})
        self.assertEqual(parse_json_object("no json"), {})


class VoiceTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.path = os.path.join(self.d, "audit.jsonl")
        log = AuditLog(self.path)
        log.write({"event": "invoice_decided", "invoice_no": "ASW-2211", "supplier_gstin": "09X", "action": "needs_approval"})
        log.write({"event": "invoice_decided", "invoice_no": "KST-0931", "supplier_gstin": "33Y", "action": "auto_approve"})

    def tearDown(self):
        shutil.rmtree(self.d)

    def test_hindi_approval_with_devanagari_digits_finds_the_invoice(self):
        from ledgerlens.voice import intent
        self.assertEqual(intent("इनवॉइस २२११ मंज़ूर है", self.path), ("approve", ("09X", "ASW-2211")))

    def test_spoken_digits_from_speech_to_text(self):
        from ledgerlens.voice import intent
        # what Saaras actually returned for the Bulbul clip in docs/voice
        self.assertEqual(intent("इनवॉइस दो दो एक एक मंज़ूर है, फाइनेंस कंट्रोलर।", self.path),
                         ("approve", ("09X", "ASW-2211")))

    def test_unclear_or_unknown_voice_commands_are_refused(self):
        from ledgerlens.voice import intent
        for t in ("इनवॉइस 2211 के बारे में बात करनी है",      # neither approve nor reject
                  "approve invoice 0931",                       # auto-approved, nobody is waiting on it
                  "approve and reject 2211",                    # both
                  "approve it"):                                # no number
            with self.assertRaises(ValueError):
                intent(t, self.path)


class AgentTests(unittest.TestCase):
    def test_cut_off_json_reply_still_gives_a_summary(self):
        from ledgerlens.agent import _final
        f = _final('{"summary": "Rate is 10% above PO-4411.", "cause": "price", "suggested_action": "ask_supp')
        self.assertEqual(f["summary"], "Rate is 10% above PO-4411.")
        self.assertEqual(f["cause"], "price")

    def test_investigator_tools_read_only_records(self):
        master = json.loads(_readf(os.path.join(DATA, "master.json")))
        rec = Records(master, master["buyer_gstin"])
        self.assertEqual(rec.call("lookup_po", {"po_no": "PO-4410"})["po_no"], "PO-4410")
        self.assertIn("error", rec.call("lookup_po", {"po_no": "PO-0000"}))
        t = rec.call("expected_tax", {"po_no": "PO-4420", "taxable_value": 1000})
        self.assertEqual((t["tax_type"], t["gst_rate_pct"], t["total"]), ("IGST", 5, 1050.0))

    def test_summary_figures_must_come_from_records(self):
        from ledgerlens.agent import grounded
        ev = '{"total": 114180.0, "expected": 113280.0, "rate": 24.0}'
        self.assertEqual(grounded("Total 1,14,180.00 is 900.00 over 113280.", ev), [])
        self.assertEqual(grounded("Expected total is 11904.00.", ev), [11904.0])

    def test_investigator_catches_its_own_misread(self):
        # the m011 case: the model read 1,645.50 as 164.55; the document and the PO agree
        source = ("बीजक क्रमांक: S22/101\nखरेदी आदेश क्रमांक: PO-51010\nवस्तू:\n"
                  "SKU-QAN22 | Coconut oil 15L | 10 | 1,645.50\nSKU-XNJ22 | Turmeric powder | 150 | 206.01\n"
                  "करपात्र मूल्य: 47,356.50\nसीजीएसटी @9%: 4,262.09\nएसजीएसटी @9%: 4,262.09\nएकूण रक्कम: 55,880.67\n")
        buyer = gst.make_gstin("27", "AABCE1234F")
        sup = gst.make_gstin("27", "VMXFO4987I")
        master = {"purchase_orders": [{"po_no": "PO-51010", "supplier_gstin": sup, "gst_rate_pct": 18, "lines": [
            {"sku": "SKU-QAN22", "qty": 10, "rate": 1645.5}, {"sku": "SKU-XNJ22", "qty": 150, "rate": 206.01}]}],
            "goods_receipts": [{"po_no": "PO-51010", "lines": [{"sku": "SKU-QAN22", "qty": 10},
                                                               {"sku": "SKU-XNJ22", "qty": 150}]}]}
        inv = {"supplier_gstin": sup, "invoice_no": "S22/101", "po_no": "PO-51010", "taxable_value": 47356.5,
               "cgst": 4262.09, "sgst": 4262.09, "igst": 0.0, "total": 55880.67,
               "items": [{"sku": "SKU-QAN22", "qty": 10.0, "rate": 164.55}, {"sku": "SKU-XNJ22", "qty": 150.0, "rate": 206.01}]}
        f = investigate(Sarvam(offline=True), Records(master, buyer), inv, ["extraction confidence 86%"],
                        source=source, read={"confidence": 0.86, "retried": True})
        self.assertIn("reread_source", f["tools_used"])
        self.assertEqual(f["suggested_action"], "fix_extraction_and_recheck")
        self.assertIn("rate 164.55 -> 1645.5", f["extraction_error"])
        self.assertIn("passes every check", f["corrected_recheck"])

    def test_a_wrong_reread_does_not_override_a_consistent_extraction(self):
        from ledgerlens.agent import make_reread

        class Misreader(Sarvam):   # a re-read that confuses the columns, as seen live on the held-out set
            def chat_json(self, *a, **k):
                return {"qty": 50, "rate": 60, "amount": 1193.17, "quote": "x"}
        inv = {"taxable_value": 71590.2, "items": [{"sku": "HX05-1", "qty": 60.0, "rate": 1193.17}]}
        reread, dis = make_reread(Misreader(api_key="x", offline=False), inv,
                                  "HX05-1 | Jute bag 50kg | 60 | 1193.17 | 71590.20\nTaxable: 71590.20")
        out = reread("HX05-1")
        self.assertFalse(out["matches_extracted"])
        self.assertIsNone(out["verified_by"])
        self.assertEqual(dis, [])

    def test_real_supplier_error_is_not_explained_away(self):
        rows = {r["file"]: r for r in run(DATA, tempfile.mkdtemp(), Sarvam(offline=True))[0]}
        f = rows["02-ganesh-price-drift.txt"]["finding"]
        self.assertIn("reread_source", f["tools_used"])                 # it checked its own read first
        self.assertNotIn("extraction_error", f)                         # the document really says 26.40
        self.assertEqual(rows["02-ganesh-price-drift.txt"]["action"], "hold")

    def test_live_tool_loop_logs_each_call(self):
        turns = [{"tool_calls": [{"id": "c1", "function": {"name": "lookup_po", "arguments": "{\"po_no\": \"PO-4410\"}"}}], "_inr": 0.01},
                 {"content": "{\"summary\": \"Rate is above the PO.\", \"cause\": \"price\", \"suggested_action\": \"ask_supplier_for_credit_note\", \"suggested_po\": null}", "_inr": 0.01}]

        class Fake(Sarvam):
            def chat_tools(self, *a, **k):
                return dict(turns.pop(0))

        class Log:
            rows = []

            def write(self, r):
                self.rows.append(r)
        master = json.loads(_readf(os.path.join(DATA, "master.json")))
        log = Log()
        f = investigate(Fake(api_key="x", offline=False), Records(master, master["buyer_gstin"]),
                        {"invoice_no": "I-1", "po_no": "PO-4410"}, ["price"], audit=log)
        self.assertEqual(f["suggested_action"], "ask_supplier_for_credit_note")
        self.assertEqual(f["tools_used"], ["lookup_po"])
        self.assertEqual(log.rows[0]["tool"], "lookup_po")


if __name__ == "__main__":
    unittest.main()
