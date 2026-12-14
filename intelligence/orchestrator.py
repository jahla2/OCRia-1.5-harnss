"""V2 intelligence orchestration; conservative candidate reconstruction."""
from .semantic import clean, header_candidate, REQUIRED
from .geometry import schema_for,recover,continuation_matches
from .financial import validate,amount


def enrich(native,pages,classification):
    native_pages={p["page"]:p for p in native["pages"]}
    tables=[]
    chains=[]
    active=None
    prior_page=None
    evidence=[]
    for page in pages:
        n=page["page"]
        for table in page["tables"]:
            header_row,tagged=header_candidate(table["cells"])
            table["semantic_header"]=[{"role":role,"text":clean(c["text"]),"row":c["row"],"cell":c["cell"]}
                                      for role,c in tagged]
            if tagged and not table["header"]:
                table["issues"]=sorted(set(table["issues"]+["header_recovered_from_body"]))
            schema=schema_for(table,page["width"])
            if schema:
                evidence.append({"id":table["block_id"],"type":"statement","reason":"transaction_header_schema"})
                result=recover(table,schema,page,native_pages[n])
                if result:
                    active={"tables":[result],"schema":schema}
                    chains.append(active)
                    prior_page=n
                    tables.append(result)
            elif active and prior_page==n-1 and continuation_matches(table,active["schema"],page["width"]):
                result=recover(table,active["schema"],page,native_pages[n],True)
                if result:
                    prev=active["tables"][-1]["rows"][-1]
                    first=result["rows"][0]
                    p,b=amount(prev,"balance"),amount(first,"balance")
                    d,c=amount(first,"invoice_amount"),amount(first,"payment")
                    if p is not None and b is not None and (d is not None or c is not None) and p+(d or 0)-(c or 0)==b:
                        active["tables"].append(result)
                        prior_page=n
                        tables.append(result)
                    else:
                        page["issues"].append("continuation_balance_mismatch")
            # Retain original table and diagnostics even if no recovery is possible.
        page["issues"]=sorted(set(page["issues"]))
    if evidence:
        classification={"type":"statement","source":"semantic_table_schema","evidence":evidence}
    out=[]
    for chain in chains:
        rows=[r for t in chain["tables"] for r in t["rows"]]
        validation=validate(rows)
        out.append({"schema":chain["schema"],"table_ids":[t["block_id"] for t in chain["tables"]],
                    "rows":rows,"validation":validation,
                    "review_required":validation["status"]!="consistent" or any(r["issues"] for r in rows)
                    or any(t["issues"] for t in chain["tables"])})
    # Compact output: source references point to immutable native JSON or original table cells.
    canonical={"schema_version":2,"classification":classification,"coordinate_space":"top-left PDF points",
               "statements":out,"native_source":"native.json",
               "table_candidates":[{"block_id":t["block_id"],"page":t["page"],
                                    "inherited_schema":t["inherited_schema"],"issues":t["issues"],
                                    "row_count":len(t["rows"])} for t in tables],
               "review_required":any(s["review_required"] for s in out)}
    return canonical,classification
