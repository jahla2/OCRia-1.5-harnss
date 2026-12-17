"""Evidence tests are dependency-free; graph tests use a fake local provider."""
import copy
import unittest
from backend.app.agent_core import Evidence, money


def fixture():
    def item(text,x,y,w=50):
        return {"text":text,"x":x,"y":y,"width":w,"height":9}
    n={"pages":[{"page":1,"width":600,"height":800,
        "text":"STATEMENT\nSupplier: Alpha Ltd\nBALANCE DUE NZD 304.35",
        "text_items":[item("STATEMENT",10,20),item("Supplier: Alpha Ltd",300,40,100),
            item("BALANCE DUE NZD 304.35",350,250,150)],
        "blocks":[{"kind":"heading","text":"STATEMENT","bbox":[10,20,60,29]}]}]}
    def cell(text):
        return {"text":text,"bbox":[10,100,40,110],"colspan":1,"rowspan":1}
    t={"tables":[{"id":"p1:b1","page":1,"kind":"native_table","header":[cell(x) for x in ("Invoice Amount","Payments","Balance NZD")],
        "rows":[[cell(x) for x in row] for row in (("118.40","0.00","118.40"),("94.75","20.00","74.75"),("151.20","40.00","111.20"))],"issues":[]}]}
    m={"document_type":"statement","fields":{"supplier":[{"value":"Alpha Ltd","page":1,"source":{"text_item_index":1},"rule":"explicit_party_label"}]}}
    return n,t,m

class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.n,self.t,self.m=fixture()
        self.e=Evidence(self.n,self.t,self.m)

    def test_original_values_and_no_mutation(self):
        before=copy.deepcopy((self.n,self.t,self.m))
        table=self.e.call("inspect_table",{"table_id":"p1:b1"})
        self.assertEqual(table["rows"][1][1]["text"],"20.00")
        self.assertEqual((self.n,self.t,self.m),before)
        self.assertEqual(table["header"][2]["text"],"Balance NZD")

    def test_grounding_exact_quote(self):
        eid=self.e.call("find_text",{"query":"Alpha Ltd"})[0]["id"]
        result=self.e.call("select_evidence",{"field":"supplier","id":eid,"quote":"Alpha Ltd"})
        self.assertEqual(result["source_value"],"Alpha Ltd")
        self.assertEqual(result["status"],"model_selected_unverified")
        with self.assertRaises(ValueError):
            self.e.call("select_evidence",{"field":"supplier","id":eid,"quote":"Beta Ltd"})

    def test_atomic_batch_selection(self):
        eid=self.e.call("find_text",{"query":"Alpha Ltd"})[0]["id"]
        good={"field":"supplier","id":eid,"quote":"Alpha Ltd"}
        with self.assertRaises(ValueError):
            self.e.call("submit_fields",{"fields":[good,{"field":"customer","id":"invented"}]})
        self.assertEqual(self.e.selected,[])
        self.assertEqual(self.e.call("submit_fields",{"fields":[good]})[0]["source_value"],"Alpha Ltd")

    def test_invalid_tool_and_unexposed_evidence(self):
        for tool,args in [("delete_document",{}),("read_evidence",{"id":"p1:text:1"}),
            ("find_text",{"query":"Alpha","page":999}),("select_evidence",{"field":"amount","id":"invented"})]:
            with self.assertRaises(ValueError):
                self.e.call(tool,args)

    def test_advisory_outstanding_balance(self):
        checks=self.e.call("validate_financials",{})
        self.assertEqual(checks[0]["passed"],3)
        self.assertEqual(checks[0]["calculated_sum"],"304.35")
        self.assertEqual(checks[0]["subtype"],"outstanding_invoice_candidate")
        self.assertTrue(checks[0]["advisory_only"])

    def test_conflicting_total_and_merged_cell(self):
        self.n["pages"][0]["text_items"].append({"text":"TOTAL DUE NZD 999.00"})
        e=Evidence(self.n,self.t,self.m)
        self.assertEqual(e.financial()[0]["subtype"],"undetermined")
        self.t["tables"][0]["rows"][0][0]["colspan"]=2
        self.assertEqual(Evidence(self.n,self.t,self.m).financial(),[])

    def test_region_and_native_order(self):
        self.assertEqual(self.e.call("inspect_layout",{"page":1})["blocks"][0]["text"],"STATEMENT")
        found=self.e.call("get_region",{"page":1,"bbox":[290,30,420,60]})
        self.assertTrue(any(i["text"]=="Supplier: Alpha Ltd" for i in found))
        self.assertNotIn("p1:text:0",[i["id"] for i in found])

    def test_missing_schema_fields_and_money(self):
        o=self.e.overview()
        self.assertIn("customer",o["fields_without_unique_candidate"])
        self.assertNotIn("supplier",o["fields_without_unique_candidate"])
        self.assertIsNone(money("1,2.00"))
        self.assertEqual(str(money("1,234.50")),"1234.50")


    def test_inspect_table_wrong_id_returns_correction(self):
        import json as _json
        from backend.app.spatial_tables import reconstruct_page
        from backend.tests.test_spatial_reconstruction import fixture as sf
        page = sf()
        spatial = {"tables": reconstruct_page(page), "regions": []}
        for t in spatial["tables"]:
            if "region_id" not in t or not t.get("region_id"):
                from backend.app.universal_layout import region_id
                t["region_id"] = region_id(t["page"], t["bbox"])
        for t in spatial["tables"]:
            spatial["regions"].append({"id": t["region_id"], "page": t["page"], "bbox": t["bbox"], "kind": "detected_table"})
        e = Evidence(self.n, self.t, self.m, spatial)
        rid = spatial["regions"][0]["id"]
        try:
            e.call("inspect_table", {"table_id": rid})
            self.fail("Expected ValueError")
        except ValueError as exc:
            result = _json.loads(str(exc))
        self.assertIn("error", result)
        self.assertIn("correction", result)
        self.assertEqual(result["correction"]["tool"], "reconstruct_table")
        self.assertIn("native_table_ids", result)

    def test_inspect_region_returns_evidence_and_candidates(self):
        from backend.app.spatial_tables import reconstruct_page
        from backend.tests.test_spatial_reconstruction import fixture as sf
        page = sf()
        tables = reconstruct_page(page)
        rid = tables[0].get("region_id") or "p1:region:testregion"
        tables[0]["region_id"] = rid
        spatial = {
            "tables": tables,
            "regions": [{"id": rid, "page": tables[0]["page"], "bbox": tables[0]["bbox"], "kind": "detected_table"}]
        }
        e = Evidence(self.n, self.t, self.m, spatial)
        regions = e.call("list_table_regions", {})
        self.assertTrue(any("note" in r for r in regions))
        result = e.call("inspect_region", {"region_id": rid})
        self.assertIn("evidence_sample", result)
        self.assertIn("candidate_ids", result)
        self.assertIn("repair_tools", result)
        missing = e.call("inspect_region", {"region_id": "nonexistent"})
        self.assertIn("error", missing)


class GraphTests(unittest.TestCase):
    def test_automatic_missing_fields_use_internal_prompt(self):
        from backend.app.agent_graph import run
        n,t,m=fixture()
        calls=[]
        def provider(model,messages,timeout):
            calls.append(messages)
            self.assertIn("Automatically extract only these unresolved fields",messages[1]["content"])
            return {"message":{"tool_calls":[{"function":{"name":"submit_fields","arguments":{"fields":[{"field":"supplier","id":"p1:text:1","quote":"Alpha Ltd"}]}}}]}}
        a=run(n,t,m,mode="automatic",provider=provider)
        self.assertTrue(calls)
        self.assertNotIn("supplier",a["requested_fields"])
        self.assertEqual(a["selected"],[])

    def test_automatic_complete_document_skips_model(self):
        from backend.app.agent_graph import run
        from backend.app.agent_improvement import enrich
        n,t,m=fixture()
        for field,value in (("customer","Buyer Ltd"),("currency","NZD"),("document_date","2026-07-31")):
            m["fields"][field]=[{"value":value,"page":1,"source":{"text_item_index":1},"rule":"fixture"}]
        a=run(n,t,enrich(n,m),mode="automatic",provider=lambda *args:self.fail("unexpected model call"))
        self.assertEqual(a["model_status"],"skipped")
        self.assertEqual(a["requested_fields"],[])

    def test_automatic_suggestions_preserve_original(self):
        from backend.app.agent_improvement import suggestions
        m={"fields":{"supplier":[],"unassigned_parties":[{"value":"Alpha Ltd"}]}}
        original=copy.deepcopy(m)
        a={"requested_fields":["supplier"],"selected":[{"field":"supplier","source_value":"Alpha Ltd","evidence":{"id":"p1:text:0","text":"Alpha Ltd","page":1}}]}
        updated,added=suggestions(m,a)
        self.assertEqual(m,original)
        self.assertEqual(updated["fields"]["supplier"][0]["value"],"Alpha Ltd")
        self.assertEqual(len(added),1)

    def test_spatial_task_invokes_model_even_with_complete_metadata(self):
        from backend.app.agent_graph import run
        from backend.app.agent_improvement import enrich
        from backend.app.spatial_tables import reconstruct_page
        from backend.tests.test_spatial_reconstruction import fixture as spatial_fixture
        n,t,m=fixture()
        for field,value in (("customer","Buyer Ltd"),("currency","NZD"),("document_date","2026-07-31")):
            m["fields"][field]=[{"value":value,"page":1,"source":{"text_item_index":1},"rule":"fixture"}]
        m=enrich(n,m)
        p=spatial_fixture();native=copy.deepcopy(n)
        # Preserve original metadata evidence and expose a second page with broken geometry.
        p["page"]=2;native["pages"].append(p)
        spatial={"tables":reconstruct_page(p)}
        tid=spatial["tables"][0]["id"]
        def provider(model,messages,timeout):
            assert "spatial candidates" in messages[1]["content"]
            return {"message":{"tool_calls":[
                {"function":{"name":"reconstruct_table","arguments":{"table_id":tid}}},
                {"function":{"name":"submit_table","arguments":{"table_id":tid}}}]}}
        before=copy.deepcopy(native)
        a=run(native,t,m,mode="automatic",provider=provider,spatial=spatial)
        self.assertEqual(a["requested_fields"],[])
        self.assertEqual(a["selected_tables"],[tid])
        self.assertEqual(a["model_status"],"grounded_selection")
        self.assertEqual(native,before)

    def test_automatic_repairs_region_even_without_candidates(self):
        from backend.app.agent_graph import run
        from backend.app.agent_improvement import enrich
        from backend.app.spatial_tables import reconstruct_page
        from backend.tests.test_spatial_reconstruction import fixture as spatial_fixture
        n,t,m=fixture()
        for field,value in (("customer","Buyer Ltd"),("currency","NZD"),("document_date","2026-07-31")):
            m["fields"][field]=[{"value":value,"page":1,"source":{"text_item_index":1},"rule":"fixture"}]
        m=enrich(n,m)
        p=spatial_fixture();p["page"]=2;n["pages"].append(p)
        candidate=reconstruct_page(p)[0];rid="p2:region:test";candidate["region_id"]=rid
        spatial={"tables":[],"regions":[{"id":rid,"page":2,"bbox":candidate["bbox"],"kind":"unresolved_native_table"}]}
        repair_calls=[]
        def repair(region,strategy,timeout):
            repair_calls.append((region,strategy))
            spatial["tables"].append(candidate)
            return {"status":"reconstructed","candidate_ids":[candidate["id"]]}
        spatial["repair"]=repair
        calls=[]
        def provider(model,messages,timeout):
            calls.append(messages)
            if len(calls)==1:
                self.assertIn(rid,messages[1]["content"])
                names=[("repair_table_region",{"region_id":rid,"strategy":"geometry"})]
            else:
                names=[("validate_table",{"table_id":candidate["id"]}),("reconstruct_table",{"table_id":candidate["id"]}),("submit_table",{"table_id":candidate["id"]})]
            return {"message":{"tool_calls":[{"function":{"name":name,"arguments":args}} for name,args in names]}}
        before=copy.deepcopy(n)
        a=run(n,t,m,mode="automatic",provider=provider,spatial=spatial)
        # Pre-pass 0 may issue a deterministic geometry repair before the model runs;
        # the model may then also call repair again. Assert at least one geometry repair.
        self.assertIn((rid,"geometry"),repair_calls)
        self.assertEqual(a["selected_tables"],[candidate["id"]])
        self.assertEqual(n,before)

    def test_automatic_timeout_keeps_rules(self):
        from backend.app.agent_graph import run
        def timeout(*args):
            raise TimeoutError("local inference timed out")
        a=run(*fixture(),mode="automatic",provider=timeout)
        self.assertEqual(a["model_status"],"timeout")
        self.assertEqual(a["overview"]["document_type"],"statement")
        self.assertEqual(a["financial_checks"][0]["calculated_sum"],"304.35")

    def test_model_tool_loop(self):
        from backend.app.agent_graph import run
        replies=iter([
            {"message":{"tool_calls":[{"function":{"name":"find_text","arguments":{"query":"Alpha Ltd"}}}]}},
            {"message":{"tool_calls":[{"function":{"name":"select_evidence","arguments":{"field":"supplier","id":"p1:text:1","quote":"Alpha Ltd"}}}]}},
            {"message":{"content":"ignored narrative"}}])
        calls=[]
        def provider(model,messages,timeout):
            calls.append(copy.deepcopy(messages))
            return next(replies)
        a=run(*fixture(),prompt="Identify the supplier",mode="agent",provider=provider)
        self.assertEqual(a["selected"][0]["source_value"],"Alpha Ltd")
        self.assertEqual(a["model_tool_calls"],2)
        self.assertEqual(a["model_status"],"grounded_selection")
        self.assertEqual(len(calls),3)
        self.assertEqual(calls[1][-1]["role"],"tool")

    def test_batch_finishes_without_extra_model_call(self):
        from backend.app.agent_graph import run
        calls=[]
        def provider(*args):
            calls.append(1)
            return {"message":{"tool_calls":[{"function":{"name":"submit_fields","arguments":{"fields":[{"field":"supplier","id":"p1:text:1","quote":"Alpha Ltd"}]}}}]}}
        a=run(*fixture(),prompt="Identify supplier",mode="agent",provider=provider)
        self.assertEqual(a["selected"][0]["source_value"],"Alpha Ltd")
        self.assertEqual(len(calls),1)
        self.assertEqual(a["model_status"],"grounded_selection")

    def test_unavailable_model_fallback_and_fast_path(self):
        from backend.app.agent_graph import run
        def offline(*args):
            raise OSError("unavailable")
        a=run(*fixture(),prompt="Identify supplier",mode="agent",provider=offline)
        self.assertEqual(a["model_status"],"unavailable")
        self.assertEqual(a["overview"]["document_type"],"statement")
        b=run(*fixture(),prompt="Find text: Alpha Ltd",mode="fast",provider=offline)
        self.assertEqual(b["model_status"],"skipped")
        self.assertEqual(b["model_rounds"],0)
        self.assertTrue(b["trace"][-1]["observation"])

    def test_tool_budget_and_unsupported_selection(self):
        from backend.app.agent_graph import run
        def provider(*args):
            return {"message":{"tool_calls":[{"function":{"name":"select_evidence","arguments":{"field":"amount","id":"invented"}}}]*20}}
        a=run(*fixture(),prompt="Extract amount",mode="agent",provider=provider)
        from backend.app.agent_settings import settings as agent_settings
        self.assertLessEqual(a["model_tool_calls"],agent_settings()["max_calls"])
        self.assertEqual(a["selected"],[])
        self.assertTrue(any(t["status"]=="rejected" for t in a["trace"]))

if __name__=="__main__":
    unittest.main()
