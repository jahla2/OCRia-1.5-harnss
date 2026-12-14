"""V2 intelligence orchestration; conservative candidate reconstruction."""
from .semantic import clean, header_candidate, REQUIRED
from .geometry import schema_for,recover,continuation_matches,alignment_diagnostics,valid_schema
import sqlite3
from .financial import validate,amount,summary_checks


def enrich(native,pages,classification,memory=None):
    native_pages={p["page"]:p for p in native["pages"]}
    tables=[]
    chains=[]
    active=None
    prior_page=None
    evidence=[]
    generic=[]
    memory_hits=0
    for page in pages:
        n=page["page"]
        for table in page["tables"]:
            header_row,tagged=header_candidate(table["cells"])
            table["semantic_header"]=[{"role":role,"text":clean(c["text"]),"row":c["row"],"cell":c["cell"]}
                                      for role,c in tagged]
            if tagged and not table["header"]:
                table["issues"]=sorted(set(table["issues"]+["header_recovered_from_body"]))
            table["alignment_diagnostics"]=alignment_diagnostics(table,tagged,page["width"],header_row) if tagged else []
            generic.append({"page":n,"block_id":table["block_id"],"semantic_header":table["semantic_header"],
                            "alignment_diagnostics":table["alignment_diagnostics"],"native_row_widths":table.get("observed_row_widths",[]),
                            "issues":table["issues"]})
            schema=schema_for(table,page["width"])
            source="transaction_header_schema"
            try:
                approved=memory.get_schema(page.get("fingerprint"),table["block_id"]) if memory else None
            except (sqlite3.Error,ValueError,TypeError):
                approved=None
                page["issues"].append("semantic_memory_unavailable")
            # Reuse only exact scoped fingerprints and compatible roles. Fresh evidence takes precedence.
            if schema and valid_schema(approved):
                current={c["role"]:c for c in schema["columns"]}
                if set(current)=={c["role"] for c in approved["columns"]} and all(abs(current[c["role"]]["anchor"]-c["anchor"])<=.01 for c in approved["columns"]):
                    schema={**schema,"columns":approved["columns"]}
                    source="approved_schema_and_current_header"
                    memory_hits+=1
            if schema:
                table["semantic_columns"]=schema["columns"]
                evidence.append({"id":table["block_id"],"type":"statement","reason":source})
                result=recover(table,schema,page,native_pages[n])
                if result:
                    active={"tables":[result],"schema":schema}
                    chains.append(active)
                    prior_page=n
                    tables.append(result)
                else:
                    page["issues"].append("statement_row_recovery_failed")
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
    summaries=summary_checks(pages,out)
    # Compact output: source references point to immutable native JSON or original table cells.
    canonical={"schema_version":2,"classification":classification,"coordinate_space":"top-left PDF points",
               "statements":out,"native_source":"native.json","native_tables":generic,
               "semantic_memory_hits":memory_hits,"financial_summary_checks":summaries,
               "table_candidates":[{"block_id":t["block_id"],"page":t["page"],
                                    "inherited_schema":t["inherited_schema"],"issues":t["issues"],
                                    "row_count":len(t["rows"])} for t in tables],
               "review_required":classification["type"]=="unknown" or any(s["review_required"] for s in out)
               or any(p["issues"] for p in pages) or (classification["type"]=="statement" and not out)
               or any(s.get("sum_status")=="mismatch" or s.get("closing_balance_status")=="mismatch" for s in summaries)}
    return canonical,classification
