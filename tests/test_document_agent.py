import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from document_agent import analyze, Memory, evaluate, table_info, spatial_order, page_blocks


def block(text,x,y,w=160,h=25,kind="text"):
    return {"kind":kind,"text":text,"bbox":{"x":x,"y":y,"width":w,"height":h}}


def doc():
    return {"pages":[{"page":1,"width":600,"height":800,"blocks":[
        block("Invoice",20,10,560),
        block("First substantial left column paragraph text",20,100),
        block("First substantial right column paragraph text",340,100),
        block("Second substantial left column paragraph text",20,160),
        block("Second substantial right column paragraph text",340,160)
    ]}]}


class AgentTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.cfg={"memory_db":str(Path(self.temp.name)/"memory.db"),"scope":"A"}

    def test_no_mutation_and_proposal(self):
        native=doc()
        original=copy.deepcopy(native)
        result=analyze(native,self.cfg)
        p=result["pages"][0]
        self.assertEqual(native,original)
        self.assertEqual(result["classification"]["type"],"invoice")
        self.assertEqual(p["proposed_order"],["p1:b0","p1:b1","p1:b3","p1:b2","p1:b4"])
        self.assertEqual(p["selected_order"],p["native_order"])
        self.assertEqual(result["ai"]["status"],"skipped")
        scores=evaluate(result,{"reading_order":{"1":p["proposed_order"]}})
        self.assertTrue(scores["pages"][0]["proposed"]["exact"])
        self.assertFalse(scores["pages"][0]["native"]["exact"])

    def test_memory_scope(self):
        first=analyze(doc(),self.cfg)["pages"][0]
        Memory(self.cfg["memory_db"],"A").approve(first["fingerprint"],[0,1,3,2,4])
        self.assertEqual(analyze(doc(),self.cfg)["pages"][0]["order_source"],"approved_memory")
        self.assertEqual(analyze(doc(),dict(self.cfg,scope="B"))["memory"]["hits"],0)
        changed=doc()
        changed["pages"][0]["blocks"][0]["text"]="Different invoice"
        self.assertEqual(analyze(changed,self.cfg)["memory"]["hits"],0)

    def test_table_is_atomic(self):
        native=doc()
        native["pages"][0]["blocks"][1]["kind"]="table"
        p=analyze(native,self.cfg)["pages"][0]
        self.assertEqual(p["proposed_order"],p["native_order"])
        self.assertEqual(len(p["tables"]),1)

    def test_missing_geometry_and_rtl(self):
        native=doc()
        native["pages"][0]["blocks"][1]["text"]="مرحبا "*20
        self.assertIsNone(analyze(native,self.cfg)["pages"][0]["columns"])
        del native["pages"][0]["blocks"][1]["bbox"]
        self.assertIsNone(analyze(native,self.cfg)["pages"][0]["fingerprint"])

    def test_table_cells_preserved(self):
        cell={"text":"56.00","bbox":{"x":100,"y":20,"width":50,"height":10},"colspan":2}
        result=table_info({"header":[],"rows":[[cell]]},"p1:b0")
        self.assertEqual(result["cells"][0]["native_cell"],cell)
        self.assertEqual(result["observed_row_widths"],[2])

    def test_padding_cell_and_source_indices(self):
        cell={"text":"","text_item_indices":[]}
        t=table_info({"rows":[[cell]]},"p1:b0")
        self.assertNotIn("missing_cell_geometry",t["issues"])
        d=doc()
        d["pages"][0]["blocks"][1]["text_item_indices"]=[7,8]
        self.assertEqual(analyze(d,self.cfg)["pages"][0]["blocks"][1]["text_item_indices"],[7,8])

    def test_ai_gated(self):
        with patch("document_agent.local_advice",return_value={"status":"unavailable"}) as ai:
            analyze(doc(),self.cfg)
            ai.assert_not_called()
            result=analyze(doc(),dict(self.cfg,mode="hybrid"))
            ai.assert_not_called()
            self.assertEqual(result["ai"]["status"],"skipped")
            unknown=doc()
            unknown["pages"][0]["blocks"][0]["text"]="Unlabeled document"
            result=analyze(unknown,dict(self.cfg,mode="hybrid"))
            ai.assert_called_once()
            self.assertEqual(result["ai"]["status"],"unavailable")
            self.assertEqual(result["pages"][0]["selected_order"],result["pages"][0]["native_order"])


if __name__=="__main__":
    unittest.main()
