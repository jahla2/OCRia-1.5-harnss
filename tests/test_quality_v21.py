import copy
import tempfile
import unittest
from pathlib import Path
from intelligence.quality import PageEvidence,inspect_row,audit,evaluate_fields
from intelligence.exports import export_csv,export_svg
from intelligence.orchestrator import enrich
from test_intelligence_v2 import synthetic


class QualityTests(unittest.TestCase):
    def test_exact_geometry(self):
        p={"page":1,"text_items":[{"text":"16 Feb 2024 Payment","x":20,"y":50,"width":120,"height":10,"words":[
            {"text":"16","x":20,"y":50,"width":10,"height":8},{"text":"Feb","x":32,"y":50,"width":15,"height":8},
            {"text":"2024","x":49,"y":50,"width":20,"height":8},{"text":"Payment","x":80,"y":50,"width":40,"height":8}]}]}
        idx=PageEvidence(p)
        self.assertEqual(idx.exact("16 Feb 2024",[20,50,140,60],48,62,20)[0],[20,50,69,58])
        self.assertIsNone(idx.exact("16 Feb 2025",[20,50,140,60],48,62,20))
        self.assertIsNone(idx.exact("16 Feb 2024",[20,50,140,60],80,90,20))

    def test_sidecar_words_do_not_conflict_with_native_combined_item(self):
        page={"page":1,"text_items":[{"text":"16 Feb 2024 Payment","x":20,"y":50,"width":120,"height":10}]}
        words=[{"text":"16","x":20,"y":50,"width":10,"height":8},{"text":"Feb","x":32,"y":50,"width":15,"height":8},{"text":"2024","x":49,"y":50,"width":20,"height":8}]
        idx=PageEvidence(page,words)
        match=idx.exact("16 Feb 2024",[20,50,140,60],48,62,20)
        self.assertEqual(match[0],[20,50,69,58])
        self.assertEqual(match[1][0]["kind"],"word_boxes_sidecar")

    def test_missing_invoice_metadata(self):
        row={"fields":{k:{"text":v} for k,v in {"date":"1 Jan 2026","activity":"Invoice # A","invoice_amount":"10.00","balance":"20.00"}.items()}}
        kind,issues,advisory=inspect_row(row,{"date","activity","invoice_amount","balance","reference","due_date"})
        self.assertEqual(kind,"invoice")
        self.assertEqual(issues,[])
        self.assertIn("expected_invoice_reference_missing",advisory)
        self.assertIn("expected_invoice_due_date_missing",advisory)
        row["fields"]["activity"]["text"]="Payment # A"
        row["fields"]["payment"]={"text":"10.00"}
        self.assertNotIn("expected_invoice_reference_missing",inspect_row(row,{"reference"})[2])

    def test_audit_preserves_numbers_and_coarse_review(self):
        native,pages=synthetic()
        for p in pages:
            p["height"]=800
        canonical,_=enrich(native,pages,{"type":"unknown"})
        before=copy.deepcopy(canonical["statements"][0]["validation"])
        audit(canonical,pages,native)
        self.assertEqual(canonical["statements"][0]["validation"],before)
        self.assertTrue(canonical["review_required"])
        self.assertGreater(canonical["quality"]["rows_with_geometry_review"],0)
        self.assertIn("merged_transaction_span_recovered_candidate",canonical["statements"][0]["recovery_events"])
        self.assertFalse(canonical["quality"]["independent_accuracy_verified"])
        snapshot=copy.deepcopy(canonical)
        audit(canonical,pages,native)
        self.assertEqual(canonical,snapshot)
        with self.assertRaises(ValueError):
            audit(canonical,pages,native,{"coordinate_space":"pixels","pages":[]})
        with tempfile.TemporaryDirectory() as tmp:
            self.assertTrue(export_csv(Path(tmp)/"rows.csv",canonical).is_file())
            self.assertEqual(len(export_svg(tmp,canonical,pages)),2)

    def test_independent_labels(self):
        canonical={"statements":[{"rows":[{"fields":{"balance":{"text":"10.00"}}},{"fields":{"balance":{"text":"20.00"}}}]}]}
        score=evaluate_fields(canonical,{"statement_rows":[{"balance":"10.00"}]})
        self.assertEqual(score["field_exact_match"],.5)
        self.assertEqual(score["extra_rows"],1)

    def test_formula_text(self):
        from intelligence.exports import safe_csv
        self.assertEqual(safe_csv("=1+2"),"'=1+2")
        self.assertEqual(safe_csv("10.00"),"10.00")


if __name__=="__main__":
    unittest.main()
