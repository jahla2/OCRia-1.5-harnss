"""Loopback-only Ollama tool protocol; independent of graph and worker."""
import json
import urllib.request
from .agent_settings import settings,options

def tool(name,description,properties=None,required=None):
    return {"type":"function","function":{"name":name,"description":description,
            "parameters":{"type":"object","properties":properties or {},"required":required or [],"additionalProperties":False}}}

S={"type":"string"}
I={"type":"integer"}
TOOLS=[
    tool("inspect_document","Get document type, schema fields and grounded metadata candidates"),
    tool("list_tables","List actual table IDs, source column headings and row counts"),
    tool("find_text","Find exact text in the current document",{"query":S,"page":I},["query"]),
    tool("inspect_table","Read up to four original rows starting at offset",{"table_id":S,"offset":I},["table_id"]),
    tool("inspect_layout","Read native layout blocks in source order, 12 blocks per call",{"page":I,"offset":I},["page"]),
    tool("get_region","Read native evidence inside a top-left PDF point rectangle [x1,y1,x2,y2]",{"page":I,"bbox":{"type":"array","items":{"type":"number"},"minItems":4,"maxItems":4}},["page","bbox"]),
    tool("read_evidence","Read a previously exposed evidence ID",{"id":S},["id"]),
    tool("validate_financials","Advisory invoice-minus-payment checks using original source cells"),
    tool("list_table_regions","List detected and unresolved table region IDs with linked candidate IDs where available; check note field for which tool to call next"),
    tool("inspect_region","Read bounded observed evidence and linked candidate IDs for a known region_id",{"region_id":S},["region_id"]),
    tool("repair_table_region","Actually rerun deterministic geometry/alignment or targeted local OCR for a known region. Returns candidate IDs; no model coordinates or invented text.",{"region_id":S,"strategy":{"type":"string","enum":["geometry","alignment","ocr"]}},["region_id","strategy"]),
    tool("validate_table","Check candidate cell evidence, duplicate assignments and unresolved items",{"table_id":S},["table_id"]),
    tool("inspect_columns","Inspect observed column intervals and reconstruction issues for a derived table candidate",{"table_id":S},["table_id"]),
    tool("reconstruct_table","Retrieve a deterministic row/column repair candidate and its source evidence sample; no original values are modified",{"table_id":S},["table_id"]),
    tool("submit_table","Select a previously inspected reconstruction candidate for display; does not approve financial results",{"table_id":S},["table_id"]),
    tool("inspect_logo_candidates","Inspect header graphic candidates cropped from the original PDF; not confirmed logos"),
    tool("select_evidence","Select an exposed ID for a requested field. Optional quote must be an exact contiguous substring of the evidence.",{"field":S,"id":S,"quote":S},["field","id"]),
    tool("submit_fields","Finish with up to eight grounded field selections in one batch",{"fields":{"type":"array","minItems":1,"maxItems":8,"items":{"type":"object","properties":{"field":S,"id":S,"quote":S},"required":["field","id"],"additionalProperties":False}}},["fields"]),
    tool("verify_column_assignments","Check every token bbox vs column cut x-values for a reconstruction candidate. Returns cut positions, correct/borderline/unassigned counts, per-column token counts, overlap_count, overlap_summary (grouped by column pair with avg_overlap_px), and overlapping_tokens list (each entry: row, col, text, bbox, crossed_cuts, center_x, assigned_col, neighbor_col, overlap_px).",{"table_id":S},["table_id"]),
    tool("suggest_column_cuts","Analyze token center_x distribution to suggest improved column cut positions by finding zero-density gaps. Returns suggested cut list and token count.",{"table_id":S},["table_id"]),
    tool("apply_column_correction","Re-build a reconstruction candidate with new column cut x-positions. Accepts the existing table_id and a cuts list (≥3 floats). Returns new_table_id or error.",{"table_id":S,"cuts":{"type":"array","minItems":3,"items":{"type":"number"}}},["table_id","cuts"]),
    tool("detect_row_issues","Find structural row problems: multi-line rows (multiple distinct baselines in a band), sparse rows (many empty cells), row count vs expected, and tokens that may be misclassified row separators.",{"table_id":S},["table_id"]),
    tool("inspect_reconstruction_rows","Read up to 6 rows of a reconstruction candidate starting at offset; use for paginated inspection of large reconstructed tables",{"table_id":S,"offset":I},["table_id"]),
    tool("verify_cell_visual","Send a table region image to the vision model for OCR correction. Renders the region bbox from the original PDF and asks the model to correct OCR errors. Returns corrected rows as text. Use after repair_table_region when cell text looks wrong or garbled.",{"region_id":S},["region_id"]),
    tool("classify_document","Set the document type after reasoning from document_layout items. MUST be called when document_type is unknown before selecting any fields.",
         {"document_type":{"type":"string","enum":["statement","invoice","credit_note","purchase_order","receipt","unknown"]},"reasoning":S},["document_type"]),
    tool("validate_candidate","Inspect a candidate evidence item in context before selecting. Returns parsed value, nearby layout items, and whether it is inside a table row. Use for document_date to confirm it is a header date not a transaction row date.",
         {"field":S,"id":S},["field","id"]),
    tool("reject_candidate","Remove a bad candidate value (OCR artifact, address fragment, wrong entity) from the candidate list so it is not promoted to the output.",
         {"field":S,"value":S,"reason":S},["field","value","reason"]),
]

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None

def ollama_chat(model,messages,timeout,config=None):
    cfg=config or settings()
    if model not in cfg["allowed_models"]:
        raise ValueError("Model not allowed")
    payload={"model":model,"messages":messages,"tools":TOOLS,"stream":False,"think":cfg["think"],
             "keep_alive":cfg["keep_alive"],"options":options(cfg)}
    req=urllib.request.Request("http://127.0.0.1:11434/api/chat",data=json.dumps(payload).encode("utf-8"),
                               headers={"Content-Type":"application/json"},method="POST")
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
    with opener.open(req,timeout=timeout) as response:
        raw=response.read(512*1024+1)
    if len(raw)>512*1024:
        raise ValueError("Model response too large")
    return json.loads(raw)
