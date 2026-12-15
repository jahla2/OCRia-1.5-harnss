import unittest
from backend.app.source_tables import source_tables
from backend.app.metadata import extract

def item(t,x,y,w):
    return {"text":t,"x":x,"y":y,"width":w,"height":8}

class SourceViewTests(unittest.TestCase):
    def test_native_table_verbatim(self):
        n={"pages":[{"page":1,"blocks":[{"kind":"table","header":[{"text":"Invoice Amount"},{"text":"Payments"},{"text":"Balance NZD"}],"rows":[[{"text":"1,234.00"},{"text":"0.00"},{"text":"1,234.00"}],[{"text":""},{"text":"20.00","colspan":2}]]}]}]}
        t=source_tables(n)["tables"][0]
        self.assertEqual([c["text"] for c in t["header"]],["Invoice Amount","Payments","Balance NZD"])
        self.assertEqual([c["text"] for c in t["rows"][0]],["1,234.00","0.00","1,234.00"])
        self.assertEqual(t["rows"][1][0]["text"],"")
        self.assertEqual(t["rows"][1][1]["colspan"],2)

    def test_geometry_no_financial_inference(self):
        h=[item(t,x,100,w) for t,x,w in [("Date",10,30),("Activity",90,40),("Reference",220,45),("Due Date",310,45),("Invoice Amount",400,65),("Payments",500,45),("Balance NZD",590,65)]]
        values=[item(t,x,120,w) for t,x,w in [("01 May 2026",10,65),("Invoice A1",90,60),("REF-1",220,30),("31 May 2026",310,65),("125.75",430,35),("0.00",520,20),("125.75",620,35)]]
        n={"pages":[{"page":1,"width":700,"text_items":h+values+[item("TOTAL",10,140,50)]}]}
        t=source_tables(n)["tables"][0]
        self.assertEqual(t["kind"],"source_geometry")
        self.assertEqual([c["text"] for c in t["header"]],[i["text"] for i in h])
        self.assertEqual(len(t["rows"]),1)
        self.assertEqual(t["rows"][0][-1]["text"],"125.75")

    def test_metadata_spatial_and_multi_column(self):
        n={"pages":[{"page":1,"width":600,"height":800,"text":"STATEMENT     Alpha Ltd\nAs At     25 July 2026\nBuyer Ltd       Balance NZD\nPAYMENT ADVICE\nTo: Alpha Ltd","text_items":[item("Alpha Ltd",300,30,100),item("Buyer Ltd",30,70,100),item("As At",180,40,30),item("25 July 2026",180,52,80)]}]}
        f=extract(n,{})["fields"]
        self.assertEqual(f["supplier"][0]["value"],"Alpha Ltd")
        self.assertEqual(f["customer"][0]["value"],"Buyer Ltd")
        self.assertEqual(f["document_date"][0]["value"],"2026-07-25")
        self.assertEqual(f["currency"][0]["value"],"NZD")

if __name__=="__main__":
    unittest.main()
