"""Field-level evidence and transaction readiness. No inferred coordinates or amounts."""
from collections import Counter, defaultdict
from bisect import bisect_left,bisect_right
import math
import re
from .semantic import clean
from .financial import money


def rect(obj):
    try:
        x,y,w,h=(float(obj[k]) for k in ("x","y","width","height"))
        b=[x,y,x+w,y+h]
        return b if w>0 and h>0 and all(math.isfinite(v) for v in b) else None
    except (KeyError,ValueError,TypeError,OverflowError):
        return None


def valid(b):
    return isinstance(b,(list,tuple)) and len(b)==4 and all(isinstance(v,(int,float)) and math.isfinite(v) for v in b) and b[2]>b[0] and b[3]>b[1]


def center(b):
    return (b[1]+b[3])/2


def union(boxes):
    return [min(b[0] for b in boxes),min(b[1] for b in boxes),max(b[2] for b in boxes),max(b[3] for b in boxes)]


def contained(b,outer,tol=2):
    return b[0]>=outer[0]-tol and b[1]>=outer[1]-tol and b[2]<=outer[2]+tol and b[3]<=outer[3]+tol


class PageEvidence:
    """Index native items/words once. Sidecar words are matched by text AND geometry,
    never assumed to have the same item indices as a separately parsed native file."""
    def __init__(self,page,sidecar=None):
        self.page=page["page"]
        self.tokens=[]
        seen=set()
        def add(obj,source):
            if not isinstance(obj,dict):
                return
            b=rect(obj)
            t=clean(obj.get("text"))
            if not t or not b:
                return
            key=(source["kind"],t,tuple(round(v,2) for v in b))
            if key not in seen:
                seen.add(key)
                self.tokens.append({"text":t,"bbox":b,"source":source})
        for i,item in enumerate(page.get("text_items") or []):
            if not isinstance(item,dict):
                continue
            words=item.get("words") or []
            if words:
                for j,w in enumerate(words):
                    add(w,{"kind":"native_word","page":self.page,"text_item_index":i,"word_index":j})
            else:
                add(item,{"kind":"native_text_item","page":self.page,"text_item_index":i})
        for i,w in enumerate(sidecar or []):
            add(w,{"kind":"word_boxes_sidecar","page":self.page,"word_index":i})
        self.tokens.sort(key=lambda t:center(t["bbox"]))
        self.ys=[center(t["bbox"]) for t in self.tokens]

    def exact(self,text,outer,lo,hi,anchor=None):
        """Return a unique exact normalized string match in a real row band.
        A shared source cell is never divided by proportional coordinates."""
        target=clean(text)
        if not target or not valid(outer):
            return None
        candidates=[t for t in self.tokens[bisect_left(self.ys,lo):bisect_right(self.ys,hi)]
                    if contained(t["bbox"],outer,3) and t["bbox"][1]>=lo-3 and t["bbox"][3]<=hi+3]
        # Search independent evidence layers to avoid overlapping a full native
        # text item with its component sidecar words. Prefer native evidence.
        for kinds in ({"native_word","native_text_item"},{"word_boxes_sidecar"}):
            layer=sorted((t for t in candidates if t["source"]["kind"] in kinds),key=lambda t:t["bbox"][0])
            matches=[]
            for i,t in enumerate(layer):
                if anchor is not None and abs(t["bbox"][0]-anchor)>12:
                    continue
                parts=[]
                for u in layer[i:i+min(64,len(target)+1)]:
                    if parts and u["bbox"][0]<parts[-1]["bbox"][2]-2:
                        break
                    parts.append(u)
                    joined=clean(" ".join(p["text"] for p in parts))
                    if joined==target:
                        matches.append(parts[:])
                        break
                    if not target.startswith(joined+" "):
                        break
            if len(matches)>1:
                return None
            if len(matches)==1:
                return union([t["bbox"] for t in matches[0]]),[t["source"] for t in matches[0]]
        return None


def tx_kind(fields):
    activity=clean(fields.get("activity",{}).get("text")).casefold()
    if re.match(r"^opening balance\b",activity):
        return "opening_balance"
    if re.match(r"^closing balance\b",activity):
        return "closing_balance"
    if re.match(r"^(payment|receipt)\b",activity):
        return "payment"
    if re.match(r"^(invoice|tax invoice)\b",activity):
        return "invoice"
    if re.match(r"^credit note\b",activity):
        return "credit_note"
    if re.match(r"^debit note\b",activity):
        return "debit_note"
    return "other"


def present(fields,key):
    return bool(clean(fields.get(key,{}).get("text")))


def inspect_row(row,roles):
    fields=row["fields"]
    kind=tx_kind(fields)
    issues=[]
    advisory=[]
    required={"date","activity","balance"}
    if kind=="invoice":
        required.add("invoice_amount")
        # Expected only when declared in the table schema. May be legitimately blank.
        for role in ("reference","due_date"):
            if role in roles and not present(fields,role):
                advisory.append("expected_invoice_"+role+"_missing")
    elif kind=="payment":
        required.add("payment")
    elif kind not in ("opening_balance","closing_balance"):
        if not (present(fields,"invoice_amount") or present(fields,"payment")):
            issues.append("missing_transaction_amount")
    for role in sorted(required):
        if not present(fields,role):
            issues.append("missing_required_"+role)
    for role in ("balance","invoice_amount","payment"):
        if present(fields,role) and money(fields[role]["text"]) is None:
            issues.append("invalid_money_"+role)
    if kind=="invoice" and present(fields,"payment") and money(fields["payment"]["text"]) not in (None,0):
        advisory.append("invoice_has_payment_value")
    if kind=="payment" and present(fields,"invoice_amount") and money(fields["invoice_amount"]["text"]) not in (None,0):
        advisory.append("payment_has_invoice_value")
    if kind=="opening_balance" and any(money(fields.get(k,{}).get("text")) not in (None,0) for k in ("invoice_amount","payment")):
        issues.append("opening_balance_has_transaction_amount")
    return kind,sorted(set(issues)),sorted(set(advisory))


RECOVERY_EVENTS={"merged_transaction_span_recovered_candidate","header_recovered_from_body"}


def audit(canonical,pages,native,word_boxes=None):
    side={p["page"]:p.get("words",[]) for p in (word_boxes or {}).get("pages",[])}
    if word_boxes is not None and (word_boxes.get("coordinate_space")!="top-left PDF points" or set(side)!={p["page"] for p in native["pages"]}):
        raise ValueError("Word-box sidecar coordinate space or page selection does not match native JSON")
    indices={p["page"]:PageEvidence(p,side.get(p["page"])) for p in native["pages"]}
    counts=Counter()
    for statement in canonical["statements"]:
        roles={c["role"] for c in statement["schema"]["columns"]}
        columns={c["role"]:c for c in statement["schema"]["columns"]}
        widths={p["page"]:p["width"] for p in pages}
        by_page=defaultdict(list)
        for row in statement["rows"]:
            by_page[row["page"]].append(row)
        finance={c["row_id"]:c["status"] for c in statement["validation"]["checks"]}
        for n,rows in by_page.items():
            rows.sort(key=lambda r:r["y"])
            for i,row in enumerate(rows):
                y=row["y"]
                lo=(rows[i-1]["y"]+y)/2 if i else y-8
                hi=(rows[i+1]["y"]+y)/2 if i+1<len(rows) else y+8
                kind,issues,advisory=inspect_row(row,roles)
                row["transaction_type"]=kind
                row["financial_status"]=finance.get(row["id"],"opening_balance" if kind=="opening_balance" else "not_checked")
                row["issues"]=sorted(set(row["issues"]+issues))
                row["advisories"]=advisory
                coarse=False
                recovered=False
                for role,field in row["fields"].items():
                    b=field.get("source_bbox",field.get("bbox"))
                    if field.get("derived_from_span"):
                        recovered=True
                        # The original cell/source span is always retained.
                        field["source_bbox"]=b
                        anchor=columns.get(role,{}).get("anchor")
                        anchor=anchor*widths[n] if anchor is not None else None
                        match=indices[n].exact(field["text"],b,lo,hi,anchor)
                        if match:
                            field["bbox"],field["geometry_sources"]=match
                            field["evidence_status"]="exact_text_geometry_match"
                        else:
                            field["bbox"]=b
                            field.pop("geometry_sources",None)
                            field["evidence_status"]="shared_source_span"
                            coarse=True
                    elif field.get("derived_from_fragments"):
                        recovered=True
                        field["evidence_status"]="source_fragment_union"
                    else:
                        field["evidence_status"]="native_cell_or_item" if valid(b) else "missing_geometry"
                    counts[field["evidence_status"]]+=1
                if any(f["evidence_status"]=="missing_geometry" for f in row["fields"].values()):
                    row["issues"].append("missing_field_geometry")
                row["recovery_status"]="recovered" if recovered else "native"
                row["geometry_review_required"]=coarse
                row["status"]=("failed" if row["financial_status"]=="mismatch" else
                    "review_required" if row["issues"] or advisory or coarse or row["financial_status"] in ("unverifiable","no_prior_balance","not_checked") else
                    "recovered" if recovered else "validated")
        table_ids=set(statement["table_ids"])
        problems=[v for t in canonical["table_candidates"] if t["block_id"] in table_ids for v in t["issues"] if v not in RECOVERY_EVENTS]
        statement["recovery_events"]=sorted({v for t in canonical["table_candidates"] if t["block_id"] in table_ids for v in t["issues"] if v in RECOVERY_EVENTS})
        statement["unresolved_table_issues"]=sorted(set(problems))
        statement["row_status_counts"]=dict(Counter(r["status"] for r in statement["rows"]))
        statement["review_required"]=bool(problems or statement["validation"]["status"]!="consistent" or
                                         any(r["status"] in ("failed","review_required") for r in statement["rows"]))
        statement["status"]=("failed" if statement["validation"]["mismatches"] else "review_required" if statement["review_required"]
                             else "recovered" if statement["recovery_events"] or any(r["recovery_status"]=="recovered" for r in statement["rows"]) else "validated")
    for t in canonical["table_candidates"]:
        t["recovery_events"]=[i for i in t["issues"] if i in RECOVERY_EVENTS]
        t["unresolved_issues"]=[i for i in t["issues"] if i not in RECOVERY_EVENTS]
        t["status"]="review_required" if t["unresolved_issues"] else "recovered" if t["recovery_events"] or t["inherited_schema"] else "validated"
    native_issues=[i for p in pages for t in p["tables"] for i in t["issues"] if i not in RECOVERY_EVENTS]
    page_issues=[i for p in pages for i in p["issues"] if i!="table_structure_review"]
    # A page-level table flag can originate from native cell issues. Preserve those.
    summary_failure=any(s.get("sum_status")=="mismatch" or s.get("closing_balance_status")=="mismatch" for s in canonical["financial_summary_checks"])
    failed=summary_failure or any(s["status"]=="failed" for s in canonical["statements"])
    unsupported=canonical["classification"]["type"]!="statement" or not canonical["statements"]
    review=bool(failed or unsupported or native_issues or page_issues or any(s["review_required"] for s in canonical["statements"]))
    canonical["review_required"]=review
    canonical["status"]="failed" if failed else "review_required" if review else "recovered" if any(s["status"]=="recovered" for s in canonical["statements"]) else "validated"
    # Confidence: validated rows / total rows, penalised by page/table issues
    all_rows=[r for s in canonical["statements"] for r in s["rows"]]
    validated_rows=sum(1 for r in all_rows if r["status"]=="validated")
    total_rows=len(all_rows)
    base_confidence=(validated_rows/total_rows) if total_rows else 0.0
    issue_penalty=0.05*(len(page_issues)+len(native_issues))
    confidence=round(max(0.0,min(1.0,base_confidence-issue_penalty)),4)
    canonical["confidence"]=confidence
    canonical["quality"]={"field_evidence_counts":dict(counts),
        "row_status_counts":dict(Counter(r["status"] for s in canonical["statements"] for r in s["rows"])),
        "rows_with_geometry_review":sum(r["geometry_review_required"] for s in canonical["statements"] for r in s["rows"]),
        "rows_with_metadata_advisories":sum(bool(r["advisories"]) for s in canonical["statements"] for r in s["rows"]),
        "unresolved_page_issues":sorted(set(page_issues)),
        "unresolved_native_table_issues":sorted(set(native_issues)),
        "coverage":"statement_transactions" if not unsupported else "not_supported_for_financial_validation",
        "independent_accuracy_verified":False}
    canonical["agent_revision"]="2.1"
    return canonical


def evaluate_fields(canonical,truth):
    """Independent human labels in reading order; missing/extra rows are penalized.
    IDs are not required. Aligning by position intentionally penalizes shifted rows."""
    expected=truth.get("statement_rows")
    if expected is None:
        return None
    if not isinstance(expected,list) or not all(isinstance(r,dict) and r and all(isinstance(k,str) and isinstance(v,str) for k,v in r.items()) for r in expected):
        raise ValueError("statement_rows must contain nonempty objects of role:string labels")
    actual=[r["fields"] for s in canonical["statements"] for r in s["rows"]]
    total=correct=0
    per_role=defaultdict(lambda:{"correct":0,"total":0})
    for i,ref in enumerate(expected):
        hypothesis=actual[i] if i<len(actual) else {}
        for role,value in ref.items():
            match=bool(i<len(actual) and clean(hypothesis.get(role,{}).get("text"))==clean(value))
            total+=1
            correct+=int(match)
            per_role[role]["total"]+=1
            per_role[role]["correct"]+=int(match)
    extra=max(0,len(actual)-len(expected))
    extra_fields=sum(len(row) for row in actual[len(expected):])
    return {"expected_rows":len(expected),"actual_rows":len(actual),"missing_rows":max(0,len(expected)-len(actual)),
            "extra_rows":extra,"labeled_fields":total,"correct_labeled_fields":correct,"extra_row_fields":extra_fields,
            "field_exact_match":correct/(total+extra_fields) if total+extra_fields else None,
            "per_role":dict(per_role),"alignment":"row_position","scope":"only explicitly labeled fields; include blank labels to test empty cells"}
