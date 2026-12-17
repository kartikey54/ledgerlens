import json
import os
import shutil
import tempfile
import unittest

from ledgerlens import gst
from ledgerlens.extract import Extractor, parse_with_labels, RULE_LABELS, confidence
from ledgerlens.pipeline import run, roi, verify_chain, record_human_decision
from ledgerlens.sarvam import Sarvam, llm_cost

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(HERE, "data")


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
        cls.expected = json.load(open(os.path.join(DATA, "expected.json")))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out)

    def test_every_decision_and_tier_matches_ground_truth(self):
        got = {r["file"]: [r["action"], r["tier"]] for r in self.rows}
        self.assertEqual(got, {k: list(v) for k, v in self.expected.items()})

    def test_free_tiers_cost_nothing(self):
        for r in self.rows:
            if r["tier"] in ("rules", "template") and r["action"] != "hold":
                self.assertEqual(r["ai_inr"], 0)

    def test_template_learned_after_first_llm_call(self):
        tiers = [r["tier"] for r in self.rows if r["file"].startswith(("06", "07"))]
        self.assertEqual(tiers, ["sarvam-105b", "template"])

    def test_hindi_exception_gets_translated_note(self):
        r = next(r for r in self.rows if r["file"].startswith("09"))
        self.assertIn("hi-IN", r["vendor_note"])

    def test_audit_chain_detects_tampering(self):
        path = os.path.join(self.out, "audit.jsonl")
        self.assertEqual(verify_chain(path), (True, 0))
        lines = open(path).read().splitlines()
        self.assertIn("\"hold\"", lines[1])
        lines[1] = lines[1].replace("\"hold\"", "\"auto_approve\"")
        tampered = os.path.join(self.out, "tampered.jsonl")
        open(tampered, "w").write("\n".join(lines) + "\n")
        self.assertFalse(verify_chain(tampered)[0])

    def test_human_decision_extends_the_chain(self):
        path = os.path.join(self.out, "audit2.jsonl")
        shutil.copy(os.path.join(self.out, "audit.jsonl"), path)
        head = record_human_decision(path, "ASW-2211", "approve", "finance controller")
        self.assertEqual(verify_chain(path), (True, 0))
        self.assertNotEqual(head, self.head)
        self.assertIn("human_decision", open(path, encoding="utf-8").read().splitlines()[-1])

    def test_failed_llm_call_goes_to_human_review(self):
        class Down(Sarvam):
            def _post(self, path, body):
                raise OSError("network down")
        out = tempfile.mkdtemp()
        try:
            rows, _ = run(DATA, out, Down(api_key="x", offline=False))
            r = next(r for r in rows if r["file"].startswith("06"))
            self.assertEqual(r["action"], "human_review")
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


if __name__ == "__main__":
    unittest.main()
