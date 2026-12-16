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

    def test_delete_processed_document_and_checkpoint(self):
        service=FakeProcessing(self.store)
        self.assertEqual(self.run_worker(service)["status"],"awaiting_review")
        original=self.store.original(self.did).parent
        artifacts=self.store.artifacts(self.jid)
        (artifacts/"images").mkdir()
        (artifacts/"images"/"logo.png").write_bytes(b"fixture")
        (artifacts/"native.json").write_text("{}",encoding="utf-8")
        outside=self.root/"outside.pdf"
        outside.write_bytes(b"keep")
        response=self.client.delete(f"/api/documents/{self.did}")
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json()["status"],"deleted")
        self.assertFalse(original.exists())
        self.assertFalse(artifacts.exists())
        self.assertTrue(outside.is_file())
        self.assertEqual(self.client.get(f"/api/jobs/{self.jid}").status_code,404)
        self.assertEqual(self.client.get(f"/api/sessions/{self.sid}/documents").json(),[])
        with self.store.connection() as c:
            for table in ("jobs","results","decisions","events","pending_deletions"):
                self.assertEqual(c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0],0)
        with SqliteSaver.from_conn_string(str(self.store.checkpoints)) as saver:
            self.assertIsNone(saver.get_tuple({"configurable":{"thread_id":self.jid}}))

    def test_delete_session_blocked_while_active_then_cleans_only_scope(self):
        from document_agent import Memory
        self.assertEqual(self.client.delete(f"/api/sessions/{self.sid}").status_code,409)
        self.assertEqual(self.run_worker(FakeProcessing(self.store))["status"],"awaiting_review")
        other=self.store.create_session({"entity":"Other","supplier":"Other","currency":"NZD","period_start":"2026-01-01","period_end":"2026-01-31"})
        Memory(self.store.memory,self.sid).approve("a"*64,[0])
        Memory(self.store.memory,other["id"]).approve("a"*64,[1])
        second=self.client.post(f"/api/sessions/{self.sid}/documents",files={"file":("second.pdf",b"%PDF-1.4\nsecond","application/pdf")}).json()
        untouched=self.client.post(f"/api/sessions/{other['id']}/documents",files={"file":("other.pdf",b"%PDF-1.4\nother","application/pdf")}).json()
        second_folder=self.store.original(second["id"]).parent
        other_path=self.store.original(untouched["id"])
        response=self.client.delete(f"/api/sessions/{self.sid}")
        self.assertEqual(response.json()["status"],"deleted")
        self.assertEqual(response.json()["documents_deleted"],2)
        self.assertFalse(second_folder.exists())
        self.assertTrue(other_path.is_file())
        self.assertEqual(Memory(self.store.memory,other["id"]).get("a"*64),[1])
        self.assertIsNone(Memory(self.store.memory,self.sid).get("a"*64))
        self.assertEqual([s["id"] for s in self.client.get("/api/sessions").json()],[other["id"]])

    def test_cleanup_failure_is_retryable(self):
        from unittest.mock import patch
        self.assertEqual(self.run_worker(FakeProcessing(self.store))["status"],"awaiting_review")
        folder=self.store.original(self.did).parent
        with patch("backend.app.deletion.shutil.rmtree",side_effect=PermissionError("locked")):
            result=self.client.delete(f"/api/documents/{self.did}").json()
        self.assertEqual(result["status"],"cleanup_pending")
        self.assertTrue(folder.exists())
        self.assertEqual(self.client.get("/api/deletions").json()[0]["id"],result["cleanup_id"])
        retry=self.client.post(f"/api/deletions/{result['cleanup_id']}/retry").json()
        self.assertEqual(retry["status"],"deleted")
        self.assertFalse(folder.exists())
        self.assertEqual(self.client.get("/api/deletions").json(),[])

    def test_session_absorbs_pending_document_cleanup(self):
        from unittest.mock import patch
        self.assertEqual(self.run_worker(FakeProcessing(self.store))["status"],"awaiting_review")
        folder=self.store.original(self.did).parent
        with patch("backend.app.deletion.shutil.rmtree",side_effect=PermissionError("locked")):
            result=self.client.delete(f"/api/documents/{self.did}").json()
        self.assertEqual(result["status"],"cleanup_pending")
        self.assertTrue(folder.exists())
        response=self.client.delete(f"/api/sessions/{self.sid}")
        self.assertEqual(response.json()["status"],"deleted")
        self.assertEqual(response.json()["documents_deleted"],1)
        self.assertFalse(folder.exists())
        self.assertEqual(self.client.get("/api/deletions").json(),[])

    def test_optional_session_name_and_multiple_vendors(self):
        unnamed=self.client.post("/api/sessions",json={})
        self.assertEqual(unnamed.status_code,201)
        self.assertTrue(unnamed.json()["name"].startswith("Session "))
        self.assertEqual(unnamed.json()["currency"],"")
        named=self.client.post("/api/sessions",json={"name":"Mixed batch"})
        self.assertEqual(named.status_code,201)
        sid=named.json()["id"]
        records=[]
        from backend.app.metadata import extract
        for i,(vendor,currency) in enumerate((("Alpha Ltd","NZD"),("Beta Ltd","USD"))):
            d=self.client.post(f"/api/sessions/{sid}/documents",files={"file":(f"{i}.pdf",f"%PDF-1.4\n{i}".encode(),"application/pdf")}).json()
            j=self.client.post("/api/jobs",json={"document_id":d["id"]}).json()
            import json
            self.assertEqual(json.loads(j["config_json"])["agent"]["scope"],d["id"])
            candidate=extract({"pages":[{"page":1,"text":f"Supplier: {vendor}\nCurrency: {currency}"}]},{"classification":{"type":"statement"}})
            self.store.save_result(j["id"],"a"*64,"b"*64,{"classification":{"type":"statement"}},{},metadata=candidate)
            with self.store.connection() as c:
                c.execute("UPDATE jobs SET status='awaiting_review' WHERE id=?",(j["id"],))
            url=f"/api/jobs/{j['id']}/metadata"
            result=self.client.get(url).json()
            self.assertEqual(result["candidates"]["fields"]["supplier"][0]["value"],vendor)
            self.assertEqual(result["verified"],{})
            body={"revision_hash":"a"*64,"version":0,"actor":"Reviewer","confirmed":True,"supplier":vendor,"currency":currency}
            saved=self.client.put(url,json=body)
            self.assertEqual(saved.status_code,200)
            self.assertEqual(saved.json()["verified"]["currency"],currency)
            self.assertEqual(self.client.put(url,json=body).status_code,409)
            records.append((d,j))
        docs=self.client.get(f"/api/sessions/{sid}/documents").json()
        self.assertEqual({x["verified_metadata"]["supplier"] for x in docs},{"Alpha Ltd","Beta Ltd"})
        self.assertEqual({x["verified_metadata"]["currency"] for x in docs},{"NZD","USD"})
        self.assertEqual(self.client.delete(f"/api/documents/{records[0][0]['id']}").json()["status"],"deleted")
        self.assertEqual(self.client.get(f"/api/jobs/{records[0][1]['id']}/metadata").status_code,404)
        self.assertEqual(len(self.client.get(f"/api/sessions/{sid}/documents").json()),1)

    def test_agent_analysis_persistence_and_deletion(self):
        import json
        from unittest.mock import patch
        from backend.app.agent_service import latest
        service=FakeProcessing(self.store)
        self.assertEqual(self.run_worker(service)["status"],"awaiting_review")
        native=self.store.artifacts(self.jid)/"native.json"
        native.write_text(json.dumps({"pages":[{"page":1,"width":595,"height":842,
            "text":"STATEMENT\nSupplier: Alpha Ltd","text_items":[{"text":"Supplier: Alpha Ltd","x":10,"y":20,"width":100,"height":8}]}]}),encoding="utf-8")
        with self.store.connection() as c:
            c.execute("UPDATE results SET native_sha256=? WHERE job_id=?",(hashlib.sha256(native.read_bytes()).hexdigest(),self.jid))
        url=f"/api/jobs/{self.jid}/agent-analysis"
        from backend.app.agent_service import execute,pending_automatic
        self.assertEqual(pending_automatic(self.store),self.jid)
        self.assertIsNone(self.client.get(url).json()["automatic"])
        with patch("backend.app.agent_graph.ollama_chat",side_effect=OSError("offline")):
            execute(self.store,self.jid,kind="automatic")
        a=self.client.get(url)
        self.assertEqual(a.status_code,200)
        automatic=a.json()["automatic"]
        self.assertEqual(automatic["analysis"]["model_status"],"unavailable")
        self.assertIsNone(pending_automatic(self.store))
        self.assertTrue(self.client.get(f"/api/jobs/{self.jid}/metadata").json()["automatic_analysis_ready"])
        self.assertEqual(self.client.get(url).json()["automatic"]["id"],automatic["id"])
        response=self.client.post(url,json={"prompt":"Find text: Alpha Ltd","mode":"fast"})
        self.assertEqual(response.status_code,201)
        run=response.json()
        self.assertEqual(run["analysis"]["model_tool_calls"],0)
        self.assertEqual(latest(Store(self.root),self.jid,"prompt")["id"],run["id"])
        self.assertEqual(self.client.get(url).json()["latest_prompt"]["id"],run["id"])
        self.assertEqual(self.client.post(url,json={"prompt":"Delete document","mode":"fast"}).status_code,422)
        self.assertEqual(self.client.delete(f"/api/documents/{self.did}").json()["status"],"deleted")
        with self.store.connection() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM agent_runs WHERE job_id=?",(self.jid,)).fetchone()[0],0)

    def test_spatial_artifact_api_preserves_native_and_financial_revision(self):
        import json
        from unittest.mock import patch
        from backend.app.agent_service import execute,pending_automatic
        from backend.tests.test_spatial_reconstruction import fixture
        self.assertEqual(self.run_worker(FakeProcessing(self.store))["status"],"awaiting_review")
        artifact=self.store.artifacts(self.jid)/"native.json"
        artifact.write_text(json.dumps({"pages":[fixture()]}),encoding="utf-8")
        original=artifact.read_bytes()
        with self.store.connection() as c:
            c.execute("UPDATE results SET native_sha256=? WHERE job_id=?",(hashlib.sha256(original).hexdigest(),self.jid))
        before=self.store.result(self.jid)
        with patch("backend.app.agent_graph.ollama_chat",side_effect=OSError("offline")):
            automatic=execute(self.store,self.jid,kind="automatic")
        self.assertEqual(self.store.result(self.jid),before)
        self.assertEqual(artifact.read_bytes(),original)
        base=f"/api/jobs/{self.jid}"
        page=self.client.get(base+"/pages/1/content").json()
        self.assertTrue(page["automatic_analysis_ready"])
        self.assertEqual(page["reconstructed_tables"][0]["rows"][1][0]["text"],"03/07/24")
        self.assertEqual(page["blocks"][0]["rows"][0][0]["text"],"29/07/24 03/07/24 INVOICE")
        tables=self.client.get(base+"/source-tables").json()
        self.assertTrue(tables["reconstructed_tables"])
        self.assertEqual(self.client.get(base+"/graphics/invalid").status_code,404)
        # An unavailable model gets one delayed retry, never an immediate loop.
        self.assertIsNone(pending_automatic(self.store))
        with self.store.connection() as c:
            c.execute("UPDATE agent_runs SET created_at='2000-01-01T00:00:00+00:00' WHERE id=?",(automatic["id"],))
        self.assertEqual(pending_automatic(self.store),self.jid)
        with patch("backend.app.agent_graph.ollama_chat",side_effect=OSError("offline")):
            retried=execute(self.store,self.jid,kind="automatic")
        self.assertNotEqual(retried["id"],automatic["id"])
        self.assertEqual(retried["analysis"]["retry_attempt"],1)
        self.assertIsNone(pending_automatic(self.store))

    def test_hard_approval_blocker(self):
        from backend.app.policy import approval_blockers
        self.assertIn("unsupported_statement",approval_blockers({"classification":{"type":"invoice"}}))

if __name__=="__main__":
    unittest.main()
