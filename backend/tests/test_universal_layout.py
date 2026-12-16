import tempfile
import unittest
from pathlib import Path
from backend.app.universal_layout import reconstruct_layout, tokens_from_page
from backend.app.visual_evidence import analyze_spatial
from backend.app.agent_core import Evidence


def word(text,x,y,w=20,h=7):
    return {"text":text,"bbox":[x,y,x+w,y+h]}


def ruled_page():
    # Adjacent independently ruled regions; no mandatory financial headers.
    words=[]
    for y,vals in [(25,("Product","Qty","Price")),(40,("Cable","2","15.00")),(49,("Clip","10","2.50")),(58,("Tape","1","4.00"))]:
        for x,s in zip((15,112,160),vals):
            words.append(word(s,x,y,35 if x==15 else 22))
    for y,vals in [(25,("Code","Status")),(40,("ABC","Ready")),(49,("DEF","Hold")),(58,("GHI","Ready"))]:
        for x,s in zip((220,270),vals):
            words.append(word(s,x,y,25))
    # Vertical rules have no interior row lines in the body.
    lines=[]
    for xs in ((10,100,150,200),(212,260,305)):
        for x in xs:
            lines.append((x,20,x,120))
        for y in (20,35,120):
            lines.append((xs[0],y,xs[-1],y))
    return {"page":1,"width":330,"height":200,"text_items":words},lines


class UniversalLayoutTests(unittest.TestCase):
    def test_adjacent_generic_tables_and_short_rows(self):
        page,lines=ruled_page()
        result=reconstruct_layout(page,tokens_from_page(page),lines)
        self.assertEqual(len(result),2)
        a,b=result
        self.assertEqual([c["text"] for c in a["header"]],["Product","Qty","Price"])
        self.assertEqual([[c["text"] for c in row] for row in a["rows"]],[["Cable","2","15.00"],["Clip","10","2.50"],["Tape","1","4.00"]])
        self.assertEqual([c["text"] for c in b["header"]],["Code","Status"])
        self.assertEqual(len(b["rows"]),3)
        self.assertEqual(len(a["columns"]),3)
        self.assertLess(a["bbox"][2],b["bbox"][0])

    def test_borderless_unknown_headers_and_blank_cell(self):
        p={"page":1,"width":300,"height":200,"text_items":[]}
        for y,seq in [(25,("Widget","Units","Zone")),(40,("A-01","2","North")),(55,("A-02","","East")),(70,("A-03","12","South"))]:
            p["text_items"] += [word(s,x,y,25) for x,s in zip((20,120,230),seq) if s]
        a=reconstruct_layout(p,tokens_from_page(p),[])[0]
        self.assertEqual(len(a["columns"]),3)
        self.assertEqual([c["text"] for c in a["rows"][1]],["A-02","","East"])
        self.assertIsNone(a["rows"][1][1]["bbox"])
        self.assertTrue(a["review_required"])

    def test_multiword_cell_and_exact_source_evidence(self):
        page,lines=ruled_page()
        page["text_items"]=[w for w in page["text_items"] if w["text"]!="Cable"]
        page["text_items"] += [word("Power",15,40,24),word("Cable",42,40,23)]
        a=reconstruct_layout(page,tokens_from_page(page),lines)[0]
        self.assertEqual(a["rows"][0][0]["text"],"Power Cable")
        self.assertEqual(a["rows"][0][0]["bbox"],[15,40,65,47])
        self.assertEqual(len(a["rows"][0][0]["evidence"]),2)

    def test_no_fake_split_of_merged_text(self):
        p,lines=ruled_page()
        p["text_items"]=[w for w in p["text_items"] if w["text"] not in ("Cable","Clip","Tape")]
        p["text_items"].append(word("Cable Clip Tape",15,40,55,25))
        a=reconstruct_layout(p,tokens_from_page(p),lines)[0]
        self.assertTrue(a["review_required"])
        self.assertIn("ambiguous_source_items",a["issues"])
        self.assertIn("Cable Clip Tape",[v["text"] for r in a["unassigned"] for v in r["items"]])
        self.assertFalse(any("Cable Clip Tape"==v["text"] for r in a["rows"] for v in r))

    def test_real_digital_pdf_dense_rows_and_repair(self):
        import pymupdf
        p,lines=ruled_page()
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"x.pdf"
            doc=pymupdf.open();page=doc.new_page(width=330,height=200)
            for x,y,a,b in lines:page.draw_line((x,y),(a,b),width=.4)
            for w in p["text_items"]:
                page.insert_text((w["bbox"][0],w["bbox"][1]+6),w["text"],fontsize=6)
            doc.save(path);doc.close()
            native={"pages":[{"page":1,"width":330,"height":200,"text_items":[],"blocks":[{"kind":"merged_table","rows":[]}]}]}
            result=analyze_spatial(native,path,Path(d))
            self.assertEqual(len(result["tables"]),2)
            self.assertEqual(result["tables"][0]["rows"][1][1]["text"],"10")
            e=Evidence(native,{"tables":[]},{"fields":{}},result)
            region=e.call("list_table_regions",{})[0]
            out=e.call("repair_table_region",{"region_id":region["id"],"strategy":"geometry"})
            self.assertIn(out["status"],("reconstructed","reconstructed_no_improvement"))
            self.assertTrue(out["candidate_ids"])
            with self.assertRaises(ValueError):
                e.call("repair_table_region",{"region_id":"fake","strategy":"geometry"})

    def test_native_nested_words_are_used_without_guessing_coordinates(self):
        p,lines=ruled_page()
        p["text_items"]=[w for w in p["text_items"] if w["text"] not in ("Cable","Clip","Tape")]
        p["text_items"].append({"text":"Cable Clip Tape","bbox":[15,40,50,65],"words":[word("Cable",15,40),word("Clip",15,49),word("Tape",15,58)]})
        a=reconstruct_layout(p,tokens_from_page(p),lines)[0]
        self.assertEqual([r[0]["text"] for r in a["rows"]],["Cable","Clip","Tape"])
        self.assertIn("word_index",a["rows"][0][0]["source"])

    def test_failed_reconstruction_exposes_region_and_ocr_can_repair(self):
        import pymupdf
        from unittest.mock import patch
        p,lines=ruled_page()
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"scan.pdf"
            doc=pymupdf.open();doc.new_page(width=330,height=200);doc.save(path);doc.close()
            native={"pages":[{"page":1,"width":330,"height":200,"text_items":[],"blocks":[{"kind":"merged_table","bbox":[10,20,200,120],"rows":[]}]}]}
            result=analyze_spatial(native,path,Path(d))
            self.assertFalse(result["tables"])
            e=Evidence(native,{"tables":[]},{"fields":{}},result)
            region=e.call("list_table_regions",{})[0]
            self.assertEqual(region["kind"],"unresolved_native_table")
            with patch("backend.app.visual_evidence.crop_words",return_value=p["text_items"]) as ocr:
                reply=e.call("repair_table_region",{"region_id":region["id"],"strategy":"ocr"})
                self.assertEqual(reply["status"],"reconstructed")
                tid=reply["candidate_ids"][0]
                self.assertEqual(e.call("validate_table",{"table_id":tid})["duplicate_evidence"],0)
                self.assertTrue(e.call("reconstruct_table",{"table_id":tid})["sample"])
                self.assertEqual(e.call("submit_table",{"table_id":tid})["status"],"model_selected_candidate")
                self.assertEqual(e.call("repair_table_region",{"region_id":region["id"],"strategy":"ocr"})["status"],"repair_budget_reached")
                self.assertEqual(ocr.call_count,1)

    def test_dense_statement_11_rows_two_regions_right_aligned_values(self):
        import pymupdf
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"statement.pdf"
            doc=pymupdf.open();page=doc.new_page(width=600,height=800)
            main=[20,70,146,218,282,346,413];stub=[421,527,583]
            for xs in (main,stub):
                for x in xs:page.draw_line((x,150),(x,710),width=.4)
                for y in (150,164,710):page.draw_line((xs[0],y),(xs[-1],y),width=.4)
            for xs,labels in ((main,["DATE","TRANSACTION","REFERENCE","DEBIT","CREDIT","VALUE"]),(stub,["Reference","Balance"])):
                for x,t in zip(xs,labels):page.insert_text((x+3,159),t,fontsize=6)
            for i in range(11):
                y=174+i*8
                vals=[f"{i+1:02d}/08/24","CASH RECPT" if i%3==0 else "INVOICE",f"R{i:05d}",
                      "" if i%3==0 else "994.75","-972.90" if i%3==0 else "", "0.00" if i%3==0 else "994.75"]
                for j,t in enumerate(vals):
                    if not t:continue
                    x=main[j]+3 if j<3 else main[j+1]-3-pymupdf.get_text_length(t,fontsize=6)
                    page.insert_text((x,y),t,fontsize=6)
                page.insert_text((424,y),vals[1]+" "+vals[2],fontsize=6)
                page.insert_text((580-pymupdf.get_text_length(vals[-1],fontsize=6),y),vals[-1],fontsize=6)
            doc.save(path);doc.close()
            native={"pages":[{"page":1,"width":600,"height":800,"text_items":[{"text":"DATE TRANSACTION REFERENCE","bbox":[20,150,218,164]}],"blocks":[{"kind":"merged_table","rows":[]}]}]}
            result=analyze_spatial(native,path,Path(d))
            a,b=result["tables"]
            self.assertEqual([c["text"] for c in a["header"]],["DATE","TRANSACTION","REFERENCE","DEBIT","CREDIT","VALUE"])
            self.assertEqual(len(a["rows"]),11)
            self.assertEqual(len(b["rows"]),11)
            self.assertEqual([c["text"] for c in a["rows"][0]],["01/08/24","CASH RECPT","R00000","","-972.90","0.00"])
            self.assertEqual([c["text"] for c in a["rows"][10]],["11/08/24","INVOICE","R00010","994.75","","994.75"])
            self.assertEqual(b["role"],"remittance_candidate")
            self.assertFalse(a["unassigned"])
            for row in a["rows"]:
                for c in row:
                    if c["bbox"]:self.assertTrue(c["evidence"])


if __name__=="__main__": unittest.main()
