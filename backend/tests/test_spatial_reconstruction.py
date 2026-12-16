import copy
import json
import tempfile
import unittest
from pathlib import Path
from backend.app.spatial_tables import reconstruct_page
from backend.app.visual_evidence import analyze_spatial
from backend.app.agent_core import Evidence
from backend.app.agent_settings import settings,options,DEFAULT


def item(text,x,y,w=25,h=8):
    return {"text":text,"x":x,"y":y,"width":w,"height":h}


def fixture():
    headings=[("DATE",20,25),("TRANSACTION",70,65),("REFERENCE",155,55),
              ("DEBIT",240,27),("CREDIT",305,33),("VALUE",365,28),("Reference",430,50),("Balance",520,40)]
    native=[item(t,x,100,w) for t,x,w in headings]
    for y,(d,typ,ref,debit,credit,value) in enumerate([
            ("29/07/24","CR. NOTE","M001","", "$2,091.16","$2,091.16"),
            ("03/07/24","INVOICE","M002","$994.75","","0.00"),
            ("09/08/24","CASH RECPT","35930","","$994.75","0.00")],start=1):
        yy=100+15*y
        native.extend([item(d,20,yy,36),item(typ,70,yy,53),item(ref,155,yy,32),
                       item("CR. NOTE "+ref,425,yy,70),item(value,515,yy,38)])
        if debit:native.append(item(debit,240,yy,33))
        if credit:native.append(item(credit,303,yy,39))
        native.append(item(value,365,yy,38))
    # The parser has incorrectly merged two source rows; preserve it verbatim.
    return {"page":1,"width":600,"height":800,"text_items":native,
            "blocks":[{"kind":"merged_table","header":[{"text":"DATE"},{"text":"TRANSACTION REFERENCE"}],
                       "rows":[[{"text":"29/07/24 03/07/24 INVOICE"},{"text":"CR. NOTE"}]]}]}


class SpatialTests(unittest.TestCase):
    def test_two_digit_dates_value_column_and_remittance(self):
        page=fixture();before=copy.deepcopy(page)
        tables=reconstruct_page(page)
        self.assertEqual(len(tables),2)
        t,rem=tables
        self.assertEqual([c["text"] for c in t["header"]],["DATE","TRANSACTION","REFERENCE","DEBIT","CREDIT","VALUE"])
        self.assertEqual(t["columns"][-1]["role"],"value")
        self.assertEqual([c["text"] for c in t["rows"][1]],["03/07/24","INVOICE","M002","$994.75","","0.00"])
        self.assertEqual(rem["role"],"remittance_candidate")
        self.assertEqual(rem["rows"][1][0]["text"],"CR. NOTE M002")
        self.assertEqual(page,before)
        for row in t["rows"]:
            for c in row:
                for e in c.get("evidence",[]):
                    self.assertEqual(e["text"],page["text_items"][e["source"]["text_item_index"]]["text"])

    def test_distinct_values_are_not_merged_or_fabricated(self):
        page=fixture()
        page["text_items"].append(item("$10.00",240,130,25))
        t=reconstruct_page(page)[0]
        self.assertEqual(t["rows"][1][3]["text"],"")
        self.assertIsNone(t["rows"][1][3]["bbox"])
        self.assertIn("ambiguous_source_items",t["issues"])
        self.assertTrue(t["review_required"])
        self.assertIn("$10.00",[c["text"] for r in t["unassigned"] for c in r["items"]])

    def test_multifragment_union_and_no_split_of_merged_source(self):
        page=fixture();page["text_items"]=[t for t in page["text_items"] if not (t["text"]=="CASH RECPT" and t["x"]==70)]
        page["text_items"].extend([item("CASH",70,145,20),item("RECPT",92,145,23)])
        t=reconstruct_page(page)[0]
        c=t["rows"][2][1]
        self.assertEqual(c["text"],"CASH RECPT")
        self.assertEqual(c["bbox"],[70.,145.,115.,153.])
        self.assertEqual(c["geometry_status"],"fragment_union")
        self.assertEqual(len(c["source"]["text_item_indices"]),2)

    def test_tool_reconstruct_then_submit_verified_candidate_id(self):
        page=fixture();spatial={"tables":reconstruct_page(page)}
        e=Evidence({"pages":[page]},{"tables":[]},{"fields":{}},spatial)
        tid=spatial["tables"][0]["id"]
        with self.assertRaises(ValueError):
            e.call("submit_table",{"table_id":tid})
        self.assertEqual(e.call("reconstruct_table",{"table_id":tid})["rows"],3)
        self.assertEqual(e.call("submit_table",{"table_id":tid})["status"],"model_selected_candidate")
        with self.assertRaises(ValueError):
            e.call("submit_table",{"table_id":"invented"})

    def test_settings_gpu_auto_and_model_allowlist(self):
        s=settings()
        self.assertNotIn("num_gpu",options(s))
        self.assertIn("qwen3.5:9b",s["allowed_models"])
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"config.json"
            p.write_text(json.dumps({"studio_agent":{"model":"unknown"}}))
            with self.assertRaises(ValueError):settings(p)
            p.write_text(json.dumps({"studio_agent":{"num_gpu":0}}))
            self.assertEqual(options(settings(p))["num_gpu"],0)

    def test_vector_candidate_and_targeted_word_recovery(self):
        try:
            import fitz
        except ImportError:
            self.skipTest("PyMuPDF unavailable")
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);path=root/"example.pdf"
            doc=fitz.open();p=doc.new_page(width=600,height=800)
            p.draw_rect(fitz.Rect(15,15,35,45),color=None,fill=(0,0,0))
            p.draw_rect(fitz.Rect(36,15,56,45),color=None,fill=(0,0,0))
            # Native geometry lacks clean words; source digital PDF does contain them.
            for text,x,y,w in [("DATE",20,100,25),("TRANSACTION",70,100,65),("REFERENCE",155,100,55),
                               ("DEBIT",240,100,27),("CREDIT",305,100,33),("VALUE",365,100,28)]:
                p.insert_text((x,y+8),text,fontsize=8)
            for yy,dte,ref,val in [(115,"29/07/24","M001","15.00"),(130,"30/07/24","M002","20.00")]:
                for text,x in [(dte,20),("INVOICE",70),(ref,155),(val,240),(val,365)]:
                    p.insert_text((x,yy+8),text,fontsize=8)
            doc.save(path);doc.close()
            native={"pages":[{"page":1,"width":600,"height":800,"text_items":[],
                              "blocks":[{"kind":"merged_table","rows":[]}]}]}
            original=path.read_bytes()
            out=analyze_spatial(native,path,root/"artifacts")
            self.assertEqual(out["tables"][0]["source_kind"],"pdf_words")
            self.assertEqual(out["tables"][0]["rows"][1][0]["text"],"30/07/24")
            self.assertEqual(out["diagnostics"][0]["status"],"selected")
            self.assertTrue(out["logo_candidates"])
            img=root/"artifacts"/"spatial_images"/out["logo_candidates"][0]["file"]
            self.assertTrue(img.read_bytes().startswith(b"\x89PNG"))
            self.assertEqual(path.read_bytes(),original)

    def test_rotated_or_dimension_mismatch_does_not_crop(self):
        try:
            import fitz
        except ImportError:
            self.skipTest("PyMuPDF unavailable")
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"p.pdf"
            doc=fitz.open();doc.new_page(width=600,height=800).set_rotation(90);doc.save(path);doc.close()
            result=analyze_spatial({"pages":[fixture()]},path,Path(d))
            self.assertEqual(result["logo_candidates"],[])
            self.assertEqual(result["diagnostics"][0]["status"],"dimension_or_rotation_mismatch")


if __name__=="__main__":
    unittest.main()
