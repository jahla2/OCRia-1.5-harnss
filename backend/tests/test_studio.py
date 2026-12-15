"""Synthetic V3 integration tests. No real customer documents or OCR inference."""
import hashlib
import tempfile
import unittest
from pathlib import Path
from fastapi.testclient import TestClient
from backend.app.db import Store,Conflict
from backend.app.main import create_app
from backend.app.processing import configuration
from backend.app.workflows import SqliteSaver,compile_graph,run_claimed

class FakeProcessing:
    def __init__(self,store):
        self.store=store
        self.ocr_calls=0
    def ocr(self,jid):
        self.ocr_calls+=1
    def intelligence(self,jid):
        canonical={"classification":{"type":"statement"},"status":"review_required",
                   "quality":{"unresolved_page_issues":[],"unresolved_native_table_issues":[]},
                   "table_candidates":[],"statements":[{"validation":{"status":"consistent"},"rows":[{"issues":[]}]}]}
        self.store.save_result(jid,"a"*64,"b"*64,canonical,{"ocr_seconds":.1})
        return "a"*64

class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.store=Store(self.root)
        self.client=TestClient(create_app(self.root),base_url="http://127.0.0.1:8000")
        self.addCleanup(self.client.close)
        session=self.client.post("/api/sessions",json={"entity":"Test entity","supplier":"Test supplier","currency":"NZD",
                   "period_start":"2026-01-01","period_end":"2026-01-31"})
        self.assertEqual(session.status_code,201)
        self.sid=session.json()["id"]
        # Signature-only synthetic upload, never passed to real OCR.
        self.upload=lambda:self.client.post(f"/api/sessions/{self.sid}/documents",files={"file":("fixture.pdf",b"%PDF-1.4\nsynthetic","application/pdf")})
        doc=self.upload().json()
        self.did=doc["id"]
        self.jid=self.client.post("/api/jobs",json={"document_id":self.did}).json()["id"]

    def run_worker(self,service):
        with SqliteSaver.from_conn_string(str(self.store.checkpoints)) as saver:
            graph=compile_graph(self.store,service,saver)
            return run_claimed(graph,self.store,self.store.claim())

    def test_upload_dedup_and_queue_idempotency(self):
        second=self.upload()
        self.assertTrue(second.json()["duplicate_upload"])
        self.assertEqual(second.json()["id"],self.did)
        self.assertEqual(self.client.post("/api/jobs",json={"document_id":self.did}).json()["id"],self.jid)

    def test_checkpoint_review_restart_and_approval(self):
        service=FakeProcessing(self.store)
        self.assertEqual(self.run_worker(service)["status"],"awaiting_review")
        self.assertEqual(service.ocr_calls,1)
        body={"revision_hash":"c"*64,"decision":"approve","actor":"reviewer","reason":"Checked source","confirmed":True}
        self.assertEqual(self.client.post(f"/api/jobs/{self.jid}/decision",json=body).status_code,409)
        body["revision_hash"]="a"*64
        self.assertEqual(self.client.post(f"/api/jobs/{self.jid}/decision",json=body).status_code,202)
        # Fresh checkpointer and graph simulates process restart.
        self.assertEqual(self.run_worker(service)["status"],"approved")
        self.assertEqual(service.ocr_calls,1)
        self.assertEqual(self.client.post(f"/api/jobs/{self.jid}/decision",json=body).status_code,409)

    def test_atomic_claim_and_operator_recovery(self):
        self.assertEqual(self.store.claim()["id"],self.jid)
        self.assertIsNone(self.store.claim())
        self.assertEqual(self.store.recover_stopped_worker(),1)
        self.assertEqual(self.store.claim()["id"],self.jid)

    def test_cross_origin_and_invalid_file(self):
        self.assertEqual(self.client.get("/health",headers={"Origin":"https://evil.example"}).status_code,403)
        bad=self.client.post(f"/api/sessions/{self.sid}/documents",files={"file":("bad.pdf",b"not pdf","application/pdf")})
        self.assertEqual(bad.status_code,415)

    def test_verify_page_completeness(self):
        from backend.app.processing import verify_native,expected_pages
        from pypdf import PdfWriter
        file=self.root/"two-pages.pdf"
        writer=PdfWriter()
        writer.add_blank_page(width=595,height=842)
        writer.add_blank_page(width=595,height=842)
        with file.open("wb") as stream:
            writer.write(stream)
        self.assertEqual(expected_pages(file,10),2)
        native={"pages":[{"page":1,"text_items":[]}]}
        with self.assertRaises(ValueError):
            verify_native(native,10,2)
        native["pages"].append({"page":2,"text_items":[]})
        verify_native(native,10,2)

    def test_exclusive_worker_lock(self):
        from backend.app.locking import exclusive_worker
        with exclusive_worker(self.root/"worker.lock"):
            with self.assertRaises(RuntimeError):
                with exclusive_worker(self.root/"worker.lock"):
                    pass
        with exclusive_worker(self.root/"worker.lock"):
            pass

    def test_page_geometry_integrity(self):
        import json
        service=FakeProcessing(self.store)
        self.assertEqual(self.run_worker(service)["status"],"awaiting_review")
        native=self.store.artifacts(self.jid)/"native.json"
        native.write_text(json.dumps({"pages":[{"page":1,"width":595,"height":842,"text_items":[]}]}),encoding="utf-8")
        url=f"/api/jobs/{self.jid}/pages"
        self.assertEqual(self.client.get(url).status_code,409)
        # Synthetic setup only: align fixture metadata with the actual file hash.
        with self.store.connection() as c:
            c.execute("UPDATE results SET native_sha256=? WHERE job_id=?",(hashlib.sha256(native.read_bytes()).hexdigest(),self.jid))
        response=self.client.get(url)
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json(),{"coordinate_space":"top-left PDF points","pages":[{"page":1,"width":595,"height":842}]})

    def test_full_document_content_and_image_paths(self):
        from backend.app.document_content import document_page,image_file
        from backend.app.db import Missing
        folder=self.root/"artifacts-test"
        (folder/"images").mkdir(parents=True)
        (folder/"images"/"logo.png").write_bytes(b"synthetic raster")
        native={"pages":[{"page":1,"width":595,"height":842,"text":"HEADER\nBODY\nFOOTER","text_items":[{"text":"HEADER"},{"text":"FOOTER"}],"blocks":[{"kind":"text","text":"BODY"}]}],"images":[{"id":"p1_i0","page":1,"name":"logo.png","path":"images/logo.png"},{"id":"p1_i1","page":1,"duplicate_of":"p1_i0"},{"page":1,"path":"../../secret.txt"}]}
        result=document_page(native,folder,1)
        self.assertEqual(result["text"],"HEADER\nBODY\nFOOTER")
        self.assertEqual(len(result["text_items"]),2)
        self.assertTrue(result["images"][0]["available"])
        self.assertTrue(result["images"][1]["available"])
        self.assertFalse(result["images"][2]["available"])
        self.assertNotIn("path",result["images"][0])
        with self.assertRaises(Missing):
            image_file(folder,native["images"],2)
        with self.assertRaises(Missing):
            document_page(native,folder,2)

    def test_studio_full_profile(self):
        cfg=configuration(self.store,self.sid)
        for name in ("extract_images","extract_blocks","extract_vector_graphics","extract_annotations","extract_form_fields","extract_structure_tree","extract_content_bounds","extract_text_metadata","keep_headers_footers","preserve_small_text"):
            self.assertTrue(cfg[name])
        self.assertEqual(cfg["dpi"],250)
        self.assertFalse(cfg["word_boxes"])

    def test_hard_approval_blocker(self):
        from backend.app.policy import approval_blockers
        self.assertIn("unsupported_statement",approval_blockers({"classification":{"type":"invoice"}}))

if __name__=="__main__":
    unittest.main()
