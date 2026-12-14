import unittest
from intelligence.orchestrator import enrich
from intelligence.semantic import clean,split_transactions
from intelligence.financial import money,validate
from decimal import Decimal
from unittest.mock import patch
from document_agent import analyze
import tempfile
from pathlib import Path


def cell(r,c,text,x,y,w):
    return {"row":r,"cell":c,"text":text,"bbox_xyxy":[x,y,x+w,y+8] if text else None}


def synthetic():
    headings=["Date","Activity","Reference","Due Date","Invoice Amount","Payments","Balance NZD"]
    cols=[(20,35),(80,60),(210,50),(280,50),(350,70),(450,40),(510,50)]
    cells=[cell(0,i,s,x,30,w) for i,(s,(x,w)) in enumerate(zip(headings,cols))]
    cells+= [cell(1,0,"1 Jan 2026",20,50,50),cell(1,1,"Opening Balance",80,50,70),cell(1,6,"100.00",530,50,30)]
    cells+= [cell(2,0,"<u>2 Jan 2026 Invoice # A1</u>",20,70,145),cell(2,4,"25.00",395,70,25),cell(2,6,"125.00",530,70,30)]
    span=cell(3,0,"3 Jan 2026 Payment on Invoice # A1 4 Jan 2026 Payment on Invoice # A2",20,90,170)
    span["bbox_xyxy"][3]=118
    cells+=[span,cell(3,5,"10.00",465,90,25),cell(3,6,"115.00",530,90,30),
            cell(4,5,"5.00",470,110,20),cell(4,6,"110.00",530,110,30)]
    t1={"block_id":"p1:b0","header":[],"cells":cells,"issues":[]}
    t2={"block_id":"p2:b0","header":[],"cells":[cell(0,0,"20.00",395,40,25),cell(0,2,"130.00",530,40,30),
        cell(1,1,"10.00",465,60,25),cell(1,2,"120.00",530,60,30)],"issues":[]}
    pages=[{"page":1,"width":600,"tables":[t1],"issues":[]},{"page":2,"width":600,"tables":[t2],"issues":[]}]
    def item(text,x,y,w):
        return {"text":text,"x":x,"y":y,"width":w,"height":8}
    native={"pages":[{"page":1,"text_items":[]},{"page":2,"text_items":[
        item("5 Jan 2026",20,40,50),item("Invoice # A3",80,40,65),
        item("6 Jan 2026",20,60,50),item("Payment on Invoice # A3",80,60,125)]}]}
    return native,pages


class V2Tests(unittest.TestCase):
    def test_recovery_and_arithmetic(self):
        native,pages=synthetic()
        out,kind=enrich(native,pages,{"type":"unknown"})
        self.assertEqual(kind["type"],"statement")
        stmt=out["statements"][0]
        self.assertEqual(len(stmt["schema"]["columns"]),7)
        self.assertEqual(len(stmt["rows"]),6)
        self.assertEqual(stmt["validation"]["passed"],5)
        self.assertEqual(stmt["validation"]["closing_balance"],"120.00")
        self.assertEqual(stmt["rows"][3]["fields"]["activity"]["text"],"Payment on Invoice # A2")
        self.assertEqual(stmt["rows"][4]["fields"]["date"]["text"],"5 Jan 2026")
        self.assertEqual(len(stmt["table_ids"]),2)

    def test_mismatch_does_not_link(self):
        native,pages=synthetic()
        pages[1]["tables"][0]["cells"][1]["text"]="131.00"
        out,_=enrich(native,pages,{"type":"unknown"})
        self.assertEqual(len(out["statements"][0]["table_ids"]),1)
        self.assertIn("continuation_balance_mismatch",pages[1]["issues"])

    def test_ambiguous_split_abstains(self):
        native,pages=synthetic()
        pages[0]["tables"][0]["cells"][13]["text"]="3 Jan 2026 Payment on Invoice # A1 4 Jan 2026 Payment on Invoice # A2 5 Jan 2026 Payment on Invoice # A3"
        out,_=enrich(native,pages,{"type":"unknown"})
        self.assertIn("ambiguous_merged_transaction_span",out["table_candidates"][0]["issues"])
        self.assertTrue(out["review_required"])
        self.assertEqual(len(split_transactions("3 Jan 2026 Payment A 4 Jan 2026 Payment B")),2)

    def test_fragmented_page_text(self):
        native,pages=synthetic()
        native["pages"][1]["text_items"]=[{"text":text,"x":x,"y":40,"width":w,"height":8} for text,x,w in
            [("5",20,5),("Jan",28,12),("2026",43,23),("Invoice",80,30),("#",113,4),("A3",120,10)]]
        out,_=enrich(native,pages,{"type":"unknown"})
        fields=out["statements"][0]["rows"][4]["fields"]
        self.assertEqual(fields["date"]["text"],"5 Jan 2026")
        self.assertEqual(fields["activity"]["text"],"Invoice # A3")
        self.assertEqual(fields["date"]["source"]["text_item_indices"],[0,1,2])

    def test_summary_arithmetic(self):
        native,pages=synthetic()
        pages[1]["tables"].append({"block_id":"p2:b4","header":[],"issues":[],"cells":[
            cell(0,0,"Overdue",300,700,40),cell(0,1,"Current",380,700,40),cell(0,2,"Total NZD Due",470,700,80),
            cell(1,0,"50.00",300,720,40),cell(1,1,"70.00",380,720,40),cell(1,2,"120.00",470,720,40)]})
        out,_=enrich(native,pages,{"type":"unknown"})
        self.assertEqual(out["financial_summary_checks"][0]["sum_status"],"pass")
        self.assertEqual(out["financial_summary_checks"][0]["closing_balance_status"],"pass")

    def test_semantic_memory_is_scoped(self):
        from document_agent import Memory
        from intelligence.geometry import schema_for
        native,pages=synthetic()
        pages[0]["fingerprint"]="a"*64
        schema=schema_for(pages[0]["tables"][0],600)
        with tempfile.TemporaryDirectory() as tmp:
            db=Path(tmp)/"memory.db"
            mem=Memory(db,"A")
            mem.approve_schema("a"*64,"p1:b0",schema)
            out,_=enrich(native,pages,{"type":"unknown"},mem)
            self.assertEqual(out["semantic_memory_hits"],1)
            self.assertIsNone(Memory(db,"B").get_schema("a"*64,"p1:b0"))

    def test_exact_money_and_markup(self):
        self.assertEqual(clean("<u>Invoice # A</u>"),"Invoice # A")
        self.assertEqual(money("(1,234.56)"),Decimal("-1234.56"))
        self.assertIsNone(money("12,34.56"))

    def test_structural_flags_do_not_trigger_ai_for_known_type(self):
        page={"page":1,"width":600,"height":800,"blocks":[{"kind":"text","text":"Invoice","bbox":{"x":20,"y":10,"width":100,"height":10}},
            {"kind":"grid_fallback","text":"x","bbox":{"x":20,"y":100,"width":100,"height":10}}]}
        with tempfile.TemporaryDirectory() as tmp,patch("document_agent.local_advice") as ai:
            result=analyze({"pages":[page]},{"mode":"hybrid","memory_db":str(Path(tmp)/"m.db")})
            ai.assert_not_called()
            self.assertEqual(result["ai"]["reason"],"structural_review_not_semantic_ambiguity")


if __name__=="__main__":
    unittest.main()
