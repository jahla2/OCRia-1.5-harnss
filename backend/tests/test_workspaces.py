"""No OCR or LangGraph needed for workspace storage and metadata unit tests."""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from contextlib import closing
from backend.app.db import Store
from backend.app.metadata import extract,iso


class WorkspaceTests(unittest.TestCase):
    def test_additive_migration_preserves_legacy_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            with closing(sqlite3.connect(root/"studio.sqlite3")) as c, c:
                c.executescript("""
                    CREATE TABLE sessions(id TEXT PRIMARY KEY,entity TEXT NOT NULL,supplier TEXT NOT NULL,
                    currency TEXT NOT NULL,period_start TEXT NOT NULL,period_end TEXT NOT NULL,created_at TEXT NOT NULL);
                    INSERT INTO sessions VALUES('old','Entity','Old vendor','NZD','2024-01-01','2024-01-31','2024-02-01');
                """)
            store=Store(root)
            self.assertEqual(store.session("old")["name"],"Old vendor")
            self.assertEqual(store.session("old")["currency"],"NZD")
            new=store.create_session({})
            self.assertTrue(new["name"].startswith("Session "))
            self.assertEqual(new["supplier"],"")
            self.assertEqual(new["currency"],"")
            self.assertEqual(Store(root).session(new["id"])["name"],new["name"])

    def test_candidate_roles_and_dates(self):
        native={"pages":[{"page":1,"text":"Supplier: Alpha Ltd\nCustomer: Buyer LLC\nCurrency: NZD\nAs At\n31 July 2026\nStatement Period: 1 July 2026 to 31 July 2026\nOther Ltd\n$12.00"}]}
        result=extract(native,{"classification":{"type":"statement"},"statements":[{"rows":[{"fields":{"date":{"text":"15 Jul 2026"}}}]}]})
        fields=result["fields"]
        self.assertEqual(fields["supplier"][0]["value"],"Alpha Ltd")
        self.assertEqual(fields["customer"][0]["value"],"Buyer LLC")
        self.assertEqual(fields["currency"][0]["value"],"NZD")
        self.assertEqual(fields["document_date"][0]["value"],"2026-07-31")
        self.assertEqual(fields["period_start"][0]["value"],"2026-07-01")
        self.assertEqual(fields["unassigned_parties"][0]["value"],"Other Ltd")
        self.assertEqual(result["observed_transaction_dates"]["earliest"],"2026-07-15")
        self.assertEqual(result["status"],"unverified")

    def test_ambiguous_values_not_guessed(self):
        result=extract({"pages":[{"page":1,"text":"Other Ltd\nInvoice date: 05/06/2026\nTotal $100.00"}]}, {})
        self.assertEqual(result["fields"]["supplier"],[])
        self.assertEqual(result["fields"]["currency"],[])
        self.assertEqual(result["fields"]["document_date"],[])
        self.assertIsNone(result["observed_transaction_dates"])
        self.assertEqual(iso("31/07/2026"),"2026-07-31")
        self.assertEqual(iso("07/31/2026"),"2026-07-31")
        self.assertIsNone(iso("31/02/2026"))

if __name__=="__main__":
    unittest.main()
